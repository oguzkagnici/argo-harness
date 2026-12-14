"""Exercise concurrent named providers through Argo's real wire adapters with synthetic HTTP."""
from __future__ import annotations

import asyncio
from collections import Counter
import json
from unittest.mock import patch

import httpx

from argo.config import ArgoConfig, ProviderConfig
from argo.core.types import Message
from argo.llm.client import LLMClient


def reply(wire: str, stream: bool) -> httpx.Response:
    function = {"name": "inspect", "arguments": '{"id":7}'}
    if wire == "responses":
        item = {"type": "function_call", "call_id": "call7", **function}
        body = {"output": [item], "status": "completed"}
        event = {"type": "response.completed", "response": body}
    else:
        call = {"type": "function", "id": "call7", "function": function}
        message = {"role": "assistant", "tool_calls": [call]}
        body = {"choices": [{"message": message, "finish_reason": "tool_calls"}]}
        event = {"choices": [{"delta": message, "finish_reason": "tool_calls"}]}
    if stream:
        return httpx.Response(200, text=f"data: {json.dumps(event)}\n\n")
    return httpx.Response(200, json=body)


async def measure(shared: bool) -> dict:
    providers = {
        name: ProviderConfig(base_url=f"https://{name}.test/v1", wire_api=wire, api_key=f"fixture-{name}",
                             capacity_group="shared" if shared else name, max_concurrency=1)
        for name, wire in (("a", "chat"), ("b", "responses"))
    }
    cfg = ArgoConfig(providers=providers)
    active = Counter()
    peak = Counter()
    total_peak = 0
    arrivals = []
    both_started = asyncio.Event()

    async def serve(request: httpx.Request) -> httpx.Response:
        nonlocal total_peak
        name = request.url.host.split(".")[0]
        connection = providers[name]
        data = json.loads(request.content)
        path = "/responses" if connection.wire_api == "responses" else "/chat/completions"
        assert str(request.url) == connection.base_url + path
        assert request.headers["Authorization"] == f"Bearer fixture-{name}"
        assert data["model"] == "org/model"
        stream = data.get("stream", False)
        arrivals.append((name, stream))
        active[name] += 1
        peak[name] = max(peak[name], active[name])
        total_peak = max(total_peak, sum(active.values()))
        if active["a"] and active["b"]:
            both_started.set()
        try:
            if not shared:
                await asyncio.wait_for(both_started.wait(), timeout=2)
            await asyncio.sleep(0)
            return reply(connection.wire_api, stream)
        finally:
            active[name] -= 1

    http_client = httpx.AsyncClient
    transport = httpx.MockTransport(serve)
    with patch("argo.llm.client.httpx.AsyncClient", side_effect=lambda **kw: http_client(transport=transport, **kw)):
        async with LLMClient(cfg) as llm:
            async def request(name: str, stream: bool) -> None:
                selector = f"provider://{name}/org/model"
                send = llm.collect_stream if stream else llm.chat
                response = await send([Message("user", "Inspect record 7")], model=selector)
                assert response.model == selector
                call, = response.message.tool_calls
                assert (call.id, call.name, call.args()) == ("call7", "inspect", {"id": 7})

            expected = [(name, stream) for name in providers for stream in (False, True)]
            await asyncio.gather(*(request(*args) for args in expected))
    assert sorted(arrivals) == expected
    assert peak == {"a": 1, "b": 1} and total_peak == (1 if shared else 2)
    return {"shared": shared, "verified_requests": len(arrivals), "peak_by_provider": dict(peak),
            "peak_total": total_peak}


async def run() -> dict:
    return {"benchmark": "provider-capacity", "schema_version": 1, "transport": "mock",
            "rows": [await measure(shared) for shared in (False, True)]}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), indent=2))
