import json

import httpx
import pytest

from argo.config import load_config
from argo.core.agent import Agent
from argo.core.types import LLMResponse, Message, ToolCall, ToolResult, Usage
from argo.llm.client import LLMClient, LLMError, StreamDelta
from argo.tools.base import ToolRegistry


def overflow():
    return LLMError("provider rejected the request", 400, '{"error":{"code":"context_length_exceeded"}}')


@pytest.mark.parametrize("wire_api", ["chat", "responses"])
async def test_stream_errors_preserve_overflow_code(tmp_path, wire_api):
    cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path, "wire_api": wire_api})
    error = {"code": "context_length_exceeded", "message": "too much input"}
    frame = ({"error": error} if wire_api == "chat" else
             {"type": "response.failed", "response": {"error": error}})
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=f"data: {json.dumps(frame)}\n\n"))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(LLMError) as caught:
            await LLMClient(cfg, client=client).collect_stream([Message("user", "question")])
    assert caught.value.context_overflow


@pytest.mark.parametrize("mode", ["recover", "retry_also_overflows", "unrelated", "already_streamed"])
async def test_overflow_retry_preserves_latest_tool_result_and_does_not_repeat_effect(tmp_path, mode):
    old_output = "historical detail " * 650
    effect_path = tmp_path / "effect.txt"

    class FixtureAgent(Agent):
        def _build_registry(self):
            registry = ToolRegistry(self.tool_ctx)

            def effect(_ctx):
                with effect_path.open("a") as file:
                    file.write("committed\n")
                return ToolResult("receipt-417")

            registry.add("get_history", "Read history", {}, lambda _ctx: ToolResult(old_output), read_only=True)
            registry.add("place_order", "Apply fixture effect", {}, effect)
            return registry

    class Provider:
        calls = 0

        async def embed(self, texts):
            return []

        async def chat(self, messages, tools, on_delta=None, **kwargs):
            self.calls += 1
            if self.calls < 3:
                name = "get_history" if self.calls == 1 else "place_order"
                response = Message("assistant", tool_calls=[ToolCall(f"call-{self.calls}", name, "{}")])
            elif self.calls == 3:
                assert messages[-1].content == "receipt-417"
                assert any(message.content == old_output for message in messages)
                if mode == "unrelated":
                    raise LLMError("provider unavailable", 429, "rate limit")
                if mode == "already_streamed":
                    await on_delta(StreamDelta(text="partial answer"))
                raise overflow()
            else:
                assert self.calls == 4
                assert messages[-1].tool_call_id == "call-2" and messages[-1].content == "receipt-417"
                assert messages[-2].tool_calls[0].id == "call-2"
                assert any("elided during compaction" in (message.content or "") for message in messages)
                if mode == "retry_also_overflows":
                    raise overflow()
                response = Message("assistant", content="finished")
            return LLMResponse(message=response, usage=Usage())

        collect_stream = chat

    cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path / "data"})
    cfg.models.context_window = 128_000
    cfg.models.embedding_model = ""
    cfg.compaction_enabled = True
    deltas = []
    provider = Provider()
    async with FixtureAgent(cfg, llm=provider, on_delta=deltas.append if mode == "already_streamed" else None) as agent:
        result = await agent.run("Process the request")

    assert provider.calls == (4 if mode in {"recover", "retry_also_overflows"} else 3)
    assert result.stop_reason == ("final" if mode == "recover" else "error")
    assert result.iterations == 3 and result.tool_calls == 2
    assert effect_path.read_text() == "committed\n"
    assert len(deltas) == int(mode == "already_streamed")


async def test_overflow_uses_summary_when_pruning_cannot_help(tmp_path):
    from argo.core.context import ContextManager

    class Summarizer:
        calls = 0

        async def chat(self, messages, tools, **kwargs):
            self.calls += 1
            return LLMResponse(message=Message("assistant", "Earlier task context"), usage=Usage())

    cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path / "data"})
    summarizer = Summarizer()
    manager = ContextManager(cfg, llm=summarizer)
    messages = [
        Message("system", "system instructions"),
        *[Message("user", "older user material " * 200) for _ in range(6)],
        Message("assistant", tool_calls=[ToolCall("action", "write_file", "{}")]),
        Message("tool", "committed once", tool_call_id="action"),
    ]
    smaller = await manager.recover_overflow(messages)
    assert summarizer.calls == 1
    assert smaller is not messages and smaller[-2:] == messages[-2:]
    assert "Earlier task context" in smaller[1].content
    assert manager._visible_size(smaller) < manager._visible_size(messages)

    cfg.compaction_enabled = False
    assert await manager.recover_overflow(messages) is messages
    assert summarizer.calls == 1


async def test_overflow_without_a_smaller_prompt_has_no_retry_candidate(tmp_path):
    from argo.core.context import ContextManager

    cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path / "data"})
    messages = [Message("system", "system"), Message("user", "one request")]
    assert await ContextManager(cfg).recover_overflow(messages) is messages
