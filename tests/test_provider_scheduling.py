import json

import httpx
import pytest

from argo.config import ArgoConfig, ProviderConfig, load_config
from argo.core.types import Message
from argo.llm.client import LLMClient, LLMError
from benchmarks.provider_scheduling import contention, failures


def test_capacity_across_processes(tmp_path):
    contention(tmp_path)


async def test_failover_integrity(tmp_path):
    await failures(tmp_path)


@pytest.mark.parametrize("settings", [
    "[provider]\nrpm=-1", "[provider]\nreserve_rpm=1", "[provider]\ntpm=true",
    '[provider]\ncapabilities=["unknown"]', '[roles]\nreviewer=["provider://missing/model"]',
    '[roles]\nother=["a"]', '[roles]\nengineer=["a","a"]', '[roles]\nutility=[]',
    '[provider]\ncapacity_group="a"\nrpm=1\n[providers.a]\nbase_url="https://a.test"',
])
def test_invalid_route_config(tmp_path, monkeypatch, settings):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".argo").mkdir()
    (tmp_path / ".argo/config.toml").write_text(settings)
    with pytest.raises(ValueError):
        load_config({"workspace": tmp_path})


async def test_token_reservations_reconcile_and_block(tmp_path):
    cfg = ArgoConfig(data_dir=tmp_path, provider=ProviderConfig(tpm=100, wire_api="chat"))
    hits = []

    async def handle(request):
        hits.append(json.loads(request.content)["max_tokens"])
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 10}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        llm = LLMClient(cfg, client)
        for _ in range(2):
            await llm.chat([], max_tokens=70)
        with pytest.raises(LLMError, match="token limit"):
            await llm.chat([], max_tokens=70)
    assert hits == [70, 70]


@pytest.mark.parametrize("feature", ["images", "tools", "stream"])
async def test_capability_filter(tmp_path, feature):
    primary = ProviderConfig(capabilities=(), wire_api="chat")
    cfg = ArgoConfig(data_dir=tmp_path, provider=primary, roles={"researcher": ["small", "provider://b/full"]},
                     providers={"b": ProviderConfig(base_url="https://b.test", capacity_group="b", wire_api="chat")})
    message = Message("user", "hello", images=["https://image.test"] if feature == "images" else [])
    async with LLMClient(cfg) as llm:
        # No eligible destination may be contacted.
        cfg.providers["b"].capabilities = ()
        send = llm.collect_stream if feature == "stream" else llm.chat
        with pytest.raises(LLMError, match="capabilities"):
            await send([message], [{}] if feature == "tools" else None, role="researcher")


async def test_no_fallback_on_invalid_request(tmp_path):
    cfg = ArgoConfig(data_dir=tmp_path, roles={"utility": ["first", "second"]})
    hits = []

    async def handle(request):
        hits.append(json.loads(request.content)["model"])
        return httpx.Response(400)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(LLMError) as error:
            await LLMClient(cfg, client).chat([], role="utility")
    assert error.value.status == 400 and hits == ["first"]


async def test_role_preferences_and_reserve(tmp_path, monkeypatch):
    from argo.core.agent import Agent
    from argo.core.events import EventBus

    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".argo").mkdir()
    (tmp_path / ".argo/config.toml").write_text("""
[provider]
rpm=2
reserve_rpm=1
[roles]
researcher=["reader"]
engineer=["writer"]
reviewer=["judge"]
utility=["summary"]
""")
    cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path, "wire_api": "chat"})
    cfg.models.embedding_model = cfg.models.rerank_model = ""
    hits = []
    events = EventBus()

    async def handle(request):
        payload = json.loads(request.content)
        assert "role" not in payload and "ticket" not in payload
        hits.append(payload["model"])
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        llm = LLMClient(cfg, client)
        async with Agent(cfg, depth=1, llm=llm, allow_tools={"read_file"}, mcp_servers=[], events=events) as reader:
            assert (await reader.run("read", stream=False)).output == "ok"
            await reader.ctxmgr.make_handoff(reader.messages)
        async with Agent(cfg, depth=1, llm=llm, mcp_servers=[], events=events) as writer:
            assert (await writer.run("write", stream=False)).output == "ok"
            assert writer._reviewer_cfg(tmp_path / "child").workspace == tmp_path / "child"
        assert hits == ["reader", "writer"]
        assert any(e.type == "model_route" and e.data.get("role") == "utility"
                   and e.data["reason"] == "request limit" for e in events.history)
