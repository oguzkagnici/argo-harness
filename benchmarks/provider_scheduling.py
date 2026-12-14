"""Offline admission and fallback checks through real chat and agent paths."""
import asyncio
import json
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

from argo.config import ProviderConfig, load_config
from argo.core.agent import Agent
from argo.core.types import Message, ToolResult
from argo.llm.capacity import CapacityExceeded, Reservation
from argo.llm.client import LLMClient, LLMError
from argo.tools.base import ToolRegistry


def admit(root, critical=False, now=100):
    provider = ProviderConfig(rpm=3, reserve_rpm=1)
    with patch("argo.llm.capacity.time", Mock(time=lambda: now)):
        try:
            Reservation(root, provider, 10, critical).acquire()
        except CapacityExceeded:
            return False
        return True


def contention(root):
    with ProcessPoolExecutor(max_workers=4) as workers:
        admitted = sum(workers.map(admit, [root] * 12))
    assert admitted == 2 and admit(root, True) and not admit(root, True)
    assert not admit(root, True, 159) and admit(root, False, 160)
    return dict(workers=4, background_attempts=12, admitted=admitted, reserved_admitted=1,
                recovered_at_seconds=60)


class Interrupted(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n'
        raise httpx.ReadTimeout("interrupted")


class EffectAgent(Agent):
    def _build_registry(self):
        registry = ToolRegistry(self.tool_ctx)

        async def record(ctx):
            with (self.cfg.workspace / "effects").open("a") as f:
                f.write("recorded\n")
            return ToolResult("recorded")

        registry.add("record", "record once", {"type": "object", "properties": {}}, record)
        return registry


async def failures(root):
    cfg = load_config({"workspace": root, "data_dir": root, "model": "first",
                       "wire_api": "chat", "base_url": "https://a.test"})
    cfg.models.embedding_model = cfg.models.rerank_model = ""
    cfg.router_policy = cfg.review_policy = "off"
    cfg.provider = ProviderConfig(base_url="https://a.test", model="first", wire_api="chat", capacity_group="a")
    cfg.providers = {"b": ProviderConfig(base_url="https://b.test", capacity_group="b", wire_api="chat")}
    cfg.roles = {"coordinator": ["first", "provider://b/second"]}
    clock = Mock()
    clock.time.return_value = 100
    hits = []
    mode = "limited"

    async def serve(request):
        data = json.loads(request.content)
        host = request.url.host[0]
        hits.append(host)
        assert data["model"] == ("first" if host == "a" else "second")
        if host == "a":
            if mode == "limited":
                return httpx.Response(429, headers={"Retry-After": "5"})
            if mode == "timeout":
                raise httpx.ConnectTimeout("offline")
            if mode == "partial":
                return httpx.Response(200, stream=Interrupted())
            if mode == "effect":
                if any(m["role"] == "tool" for m in data["messages"]):
                    return httpx.Response(503)
                call = {"type": "function", "id": "effect", "function": {"name": "record", "arguments": "{}"}}
                return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "tool_calls": [call]}}]})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]})

    factory = httpx.AsyncClient
    transport = httpx.MockTransport(serve)
    messages = [Message("user", "hello")]
    with patch("argo.llm.capacity.time", clock), patch.object(
        httpx, "AsyncClient", side_effect=lambda **kw: factory(transport=transport, **kw)
    ):
        async with LLMClient(cfg) as llm:
            for now in [100, 104, 105]:
                clock.time.return_value = now
                if now == 105:
                    mode = "ok"
                response = await llm.chat(messages, role="coordinator")
                assert response.model == ("first" if now == 105 else "provider://b/second")
            assert hits == list("abba")
            mode = "timeout"
            await llm.chat(messages, role="coordinator")
            assert hits == list("abbaab")
            mode = "partial"
            pieces = []
            try:
                async for delta in llm.stream_chat(messages, role="coordinator"):
                    pieces.append(delta.text)
            except LLMError:
                assert pieces == ["first"]
            else:
                raise AssertionError("stream interruption hidden")
            assert hits == list("abbaaba")
            mode = "effect"
            async with EffectAgent(cfg, llm=llm, max_iterations=4, mcp_servers=[]) as agent:
                result = await agent.run("record once", stream=False)
                assert result.output == "ok", result.output
            assert hits[7:] == list("aab")
            assert (root / "effects").read_text() == "recorded\n"
    return dict(cooldown_hosts=hits[:4], timeout_hosts=hits[4:6], interrupted_hosts=hits[6:7],
                after_tool_scenario=hits[7:], effects=1)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps({"contention": contention(Path(tmp)), "failures": asyncio.run(failures(Path(tmp)))}, indent=2))
