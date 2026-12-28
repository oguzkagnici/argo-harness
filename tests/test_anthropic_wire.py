"""Offline unit tests for the official Anthropic Messages API transport."""
import json

import httpx
import pytest

from argo.config import ArgoConfig, ModelConfig, ProviderConfig, load_config
from argo.core.types import Message, ToolCall
from argo.llm.anthropic import (
    ANTHROPIC_VERSION,
    anthropic_headers,
    anthropic_tool_choice,
    anthropic_tools,
    messages_to_anthropic,
    parse_anthropic,
    usage_from_anthropic,
)
from argo.llm.client import LLMClient, LLMError


def _cfg(api_key: str = "sk-ant-test") -> ArgoConfig:
    return ArgoConfig(
        provider=ProviderConfig(
            base_url="https://api.anthropic.com/v1",
            api_key=api_key,
            model="claude-sonnet-4-20250514",
            wire_api="anthropic",
        ),
        models=ModelConfig(max_output_tokens=1024, temperature=0.1),
    )


def test_headers_use_official_api_key_without_cli_spoofing():
    headers = anthropic_headers("sk-ant-test")
    assert headers == {
        "Content-Type": "application/json",
        "anthropic-version": ANTHROPIC_VERSION,
        "x-api-key": "sk-ant-test",
    }
    lower = {k.lower(): v.lower() for k, v in headers.items()}
    assert "authorization" not in lower
    assert "user-agent" not in lower
    assert "anthropic-beta" not in lower
    assert not any("claude-code" in k or "claude-cli" in v for k, v in lower.items())


def test_message_and_tool_conversion():
    messages = [
        Message("system", "Be concise."),
        Message("system", "Use tools when helpful."),
        Message("user", "Inspect files", images=["data:image/png;base64,AAAA", "https://example.com/a.png"]),
        Message("user", "Also check tests"),
        Message("assistant", "Checking", tool_calls=[ToolCall(id="call_1", name="read", arguments='{"path":"a.py"}')]),
        Message("tool", "contents of a.py", tool_call_id="call_1"),
        Message("tool", "test ok", tool_call_id="call_2"),
        Message("user", "Ignored internal", internal=True),
    ]
    system, items = messages_to_anthropic(messages)
    assert system == "Be concise.\n\nUse tools when helpful."
    assert len(items) == 3
    assert items[0]["role"] == "user"
    assert items[0]["content"][1]["source"] == {"type": "base64", "media_type": "image/png", "data": "AAAA"}
    assert items[0]["content"][2]["source"] == {"type": "url", "url": "https://example.com/a.png"}
    assert items[0]["content"][3] == {"type": "text", "text": "Also check tests"}
    assert items[1]["role"] == "assistant"
    assert items[1]["content"][1] == {"type": "tool_use", "id": "call_1", "name": "read", "input": {"path": "a.py"}}
    assert items[2]["role"] == "user"
    assert len(items[2]["content"]) == 2
    assert items[2]["content"][0]["type"] == "tool_result"
    assert items[2]["content"][1]["tool_use_id"] == "call_2"

    tools = anthropic_tools([{"type": "function", "function": {"name": "read", "description": "d", "parameters": {"type": "object"}}}])
    assert tools == [{"name": "read", "description": "d", "input_schema": {"type": "object"}}]
    assert anthropic_tool_choice("auto") == {"type": "auto"}
    assert anthropic_tool_choice("required") == {"type": "any"}
    assert anthropic_tool_choice({"type": "function", "function": {"name": "read"}}) == {"type": "tool", "name": "read"}


def test_parse_and_usage():
    data = {
        "model": "claude-sonnet-4-20250514",
        "stop_reason": "tool_use",
        "content": [
            {"type": "thinking", "thinking": "Let me look."},
            {"type": "text", "text": "Opening file."},
            {"type": "tool_use", "id": "toolu_1", "name": "read", "input": {"path": "README.md"}},
        ],
        "usage": {"input_tokens": 100, "output_tokens": 25, "cache_read_input_tokens": 40},
    }
    msg, finish = parse_anthropic(data)
    assert finish == "tool_calls"
    assert msg.content == "Opening file."
    assert msg.reasoning == "Let me look."
    assert msg.tool_calls == [ToolCall(id="toolu_1", name="read", arguments='{"path": "README.md"}')]
    usage = usage_from_anthropic(data["usage"])
    assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens, usage.cached_tokens) == (140, 25, 165, 40)


async def test_client_chat_and_stream_anthropic():
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert str(request.url) == "https://api.anthropic.com/v1/messages"
        assert request.headers["x-api-key"] == "sk-ant-test"
        assert request.headers["anthropic-version"] == ANTHROPIC_VERSION
        assert "authorization" not in request.headers
        assert "anthropic-beta" not in request.headers
        payload = json.loads(request.content)
        if not payload.get("stream"):
            assert payload["system"] == "sys"
            assert payload["max_tokens"] == 1024
            assert payload["stop_sequences"] == ["DONE"]
            return httpx.Response(
                200,
                headers={"anthropic-ratelimit-requests-remaining": "17"},
                json={
                    "model": "claude-sonnet-4-20250514",
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "hi there"}],
                    "usage": {"input_tokens": 12, "output_tokens": 3},
                },
            )
        events = [
            {"type": "message_start", "message": {"model": "claude-sonnet-4-20250514", "usage": {"input_tokens": 10}}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hmm"}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Hel"}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "lo"}},
            {"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "t1", "name": "ls"}},
            {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '{"dir":"."}'}},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 8}},
            {"type": "message_stop"},
        ]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        return httpx.Response(200, text=body)

    cfg = _cfg()
    cfg.provider.rate_snapshot = {}
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client = LLMClient(cfg, client=transport)
        resp = await client.chat([Message("system", "sys"), Message("user", "hello")], stop="DONE")
        assert resp.message.content == "hi there"
        assert resp.finish_reason == "stop"
        assert resp.usage.total_tokens == 15
        assert cfg.provider.rate_snapshot["requests"] == 17

        texts, reasons = [], []
        final = None
        async for delta in client.stream_chat([Message("user", "list")]):
            if delta.text:
                texts.append(delta.text)
            if delta.reasoning:
                reasons.append(delta.reasoning)
            if delta.done:
                final = delta.final
        assert "".join(texts) == "Hello"
        assert "".join(reasons) == "hmm"
        assert final is not None and final.finish_reason == "tool_calls"
        assert final.message.tool_calls == [ToolCall(id="t1", name="ls", arguments='{"dir":"."}')]
        assert final.usage.prompt_tokens == 10 and final.usage.completion_tokens == 8


async def test_stream_anthropic_error_and_truncation():
    def err_respond(request: httpx.Request) -> httpx.Response:
        frame = {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}
        return httpx.Response(200, text=f"data: {json.dumps(frame)}\n\n")

    def trunc_respond(request: httpx.Request) -> httpx.Response:
        frame = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "part"}}
        return httpx.Response(200, text=f"data: {json.dumps(frame)}\n\n")

    async with httpx.AsyncClient(transport=httpx.MockTransport(err_respond)) as t1:
        with pytest.raises(LLMError):
            await LLMClient(_cfg(), client=t1).collect_stream([Message("user", "hi")])
    async with httpx.AsyncClient(transport=httpx.MockTransport(trunc_respond)) as t2:
        with pytest.raises(LLMError):
            await LLMClient(_cfg(), client=t2).collect_stream([Message("user", "hi")])


def test_config_accepts_anthropic_and_scopes_env_key(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ARGO_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    argo_dir = tmp_path / ".argo"
    argo_dir.mkdir()
    (argo_dir / "config.toml").write_text(
        '[providers.claude]\nbase_url = "https://api.anthropic.com/v1"\nwire_api = "anthropic"\nenv_key = "ANTHROPIC_API_KEY"\n'
    )
    chat_cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path, "wire_api": "chat"})
    assert chat_cfg.provider.api_key == ""
    assert chat_cfg.providers["claude"].wire_api == "anthropic"
    ant_cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path, "wire_api": "anthropic"})
    assert ant_cfg.provider.api_key == "sk-ant-env"


def test_anthropic_isolates_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("ARGO_BASE_URL", "ARGO_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "other-provider")
    monkeypatch.setenv("LLM_API_KEY", "other-provider")
    opts = dict(wire_api="anthropic", workspace=tmp_path)
    assert not load_config(opts).provider.api_key
    monkeypatch.setenv("ANTHROPIC_API_KEY", "native-only")
    native = load_config(opts)
    assert native.provider.base_url == "https://api.anthropic.com/v1"
    assert native.provider.api_key == "native-only"
    assert "native-only" not in repr(native.provider)
    assert not native.models.embedding_model and not native.models.rerank_model
    directory = tmp_path / ".argo"
    directory.mkdir(exist_ok=True)
    (directory / "config.toml").write_text('[provider]\nenv_key = "ANTHROPIC_API_KEY"\n')
    assert not load_config(dict(opts, base_url="https://gateway.invalid/v1")).provider.api_key


def test_cache_write_and_read_are_both_input():
    usage = usage_from_anthropic(dict(input_tokens=3, output_tokens=2, cache_read_input_tokens=5,
                                      cache_creation_input_tokens=7))
    assert (usage.prompt_tokens, usage.cached_tokens, usage.total_tokens) == (15, 5, 17)


@pytest.mark.parametrize("reason,stop", [("end_turn", False), (None, True)])
async def test_stream_requires_complete_termination(reason, stop):
    frames = [{"type": "message_start", "message": {}},
              {"type": "message_delta", "delta": {"stop_reason": reason}}]
    if stop:
        frames.append({"type": "message_stop"})
    body = "".join("data: " + json.dumps(frame) + "\n\n" for frame in frames)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=body))) as http:
        with pytest.raises(LLMError):
            await LLMClient(_cfg(), client=http).collect_stream([Message("user", "test")])


@pytest.mark.parametrize("args,reason", [('{"path":', "tool_use"), ('{}', "max_tokens")])
async def test_partial_tool_call_never_dispatches(args, reason):
    frames = [{"type": "message_start", "message": {}},
              {"type": "content_block_start", "index": 0,
               "content_block": {"type": "tool_use", "id": "t1", "name": "read"}},
              {"type": "content_block_delta", "index": 0,
               "delta": {"type": "input_json_delta", "partial_json": args}},
              {"type": "message_delta", "delta": {"stop_reason": reason}},
              {"type": "message_stop"}]
    body = "".join("data: " + json.dumps(frame) + "\n\n" for frame in frames)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=body))) as http:
        with pytest.raises(LLMError):
            await LLMClient(_cfg(), client=http).collect_stream([Message("user", "test")])


async def test_cancel_anthropic_stream_closes_transport_once():
    closed = []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"a"}}\n\n'
            raise AssertionError("Unexpected read after cancellation")

        async def aclose(self):
            closed.append(True)

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=Body()))) as http:
        stream = LLMClient(_cfg(), client=http).stream_chat([Message("user", "test")])
        assert (await anext(stream)).text == "a"
        await stream.aclose()
        assert closed == [True]
