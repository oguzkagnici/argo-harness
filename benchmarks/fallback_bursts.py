"""Managed dispatch under concurrent faults, with in-process HTTP and a virtual clock."""
import asyncio
import json
from functools import partial
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from argo.config import ArgoConfig, ProviderConfig
from argo.connections import managed_turn
from argo.core.types import Message
from argo.llm import capacity, health
from argo.llm.client import LLMClient, LLMError


async def trial(status, fallback, *, probe=False, repeated=False):
    with tempfile.TemporaryDirectory() as folder:
        cfg = ArgoConfig(data_dir=Path(folder), providers={
            name: ProviderConfig(base_url=f"https://{name}.invalid/v1", max_concurrency=4, capacity_group=name)
            for name in ("primary", "alternate")})
        selection = dict(name="custom:primary", model="test")
        if fallback:
            selection["fallback"] = dict(name="custom:alternate", model="test")
        state = {}
        bursts = []
        clock = SimpleNamespace(time=lambda: 1000 + second)

        async def send(request):
            primary = request.url.host == "primary.invalid"
            attempts["primary" if primary else "alternate"] += 1
            if primary and (second == 0 or (repeated and second == 31)):
                # Hold responses until all admitted primary requests have arrived.
                await barrier.wait()
                if status != 200:
                    return httpx.Response(status, headers={"retry-after": "30"}, request=request)
            return httpx.Response(200, request=request, json={
                "model": "test", "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
                "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})

        async def turn():
            active = managed_turn(cfg, selection, state)
            try:
                async with LLMClient(active) as client:
                    result = await client.chat([Message("user", "ping")], role="coordinator", max_tokens=8)
                    return result.message.content == "ok"
            except LLMError as exc:
                if exc.status not in (status, 429):
                    raise
                return False

        client = partial(httpx.AsyncClient, transport=httpx.MockTransport(send))
        with patch.object(capacity, "time", clock), patch.object(health, "time", clock), \
                patch.object(httpx, "AsyncClient", client):
            for second in (0, 1, 31, 32):
                barrier = asyncio.Barrier(1 if probe and second == 31 else 4)
                attempts = dict(primary=0, alternate=0)
                async with asyncio.timeout(15):
                    results = await asyncio.gather(*(turn() for _ in range(4)))
                if probe and (second == 0 or (repeated and second == 31)):
                    # Simulate a local half-open gate alongside the existing SQLite cooldown.
                    state[("custom:primary", "test")]["open_until"] = clock.time() + 30
                if any(s.get("active") or s.get("reserved") or s.get("probing") for s in state.values()):
                    raise AssertionError("Unreleased admission")
                bursts.append(dict(second=second, success=sum(results), **attempts))
        return dict(status=status, fallback=fallback, bursts=bursts,
                    **{k: sum(b[k] for b in bursts) for k in ("primary", "alternate", "success")})


async def run():
    rows = [await trial(s, f) for s in (200, 429, 503, 401) for f in (False, True)]
    followup = []
    for repeated in (False, True):
        for fallback in (False, True):
            for probe in (False, True):
                row = await trial(429, fallback, probe=probe, repeated=repeated)
                followup.append(dict(row, repeated=repeated, probe=probe))
    return dict(protocol="eb6447e", rows=rows, followup_protocol="9c40194", followup=followup)


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), indent=2))
