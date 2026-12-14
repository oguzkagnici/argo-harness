import asyncio
import json

import httpx
import pytest

from argo.config import load_config
from argo.core.agent import Agent
from argo.core.types import Message
from argo.llm.client import LLMClient, LLMError
from benchmarks.provider_capacity import run


@pytest.fixture
def named(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ARGO_API_KEY", "default-secret")
    monkeypatch.setenv("REVIEW_TOKEN", "review-secret")
    config = tmp_path / ".argo" / "config.toml"
    config.parent.mkdir(exist_ok=True)
    config.write_text("""
[providers.reviewer]
base_url = "https://review.test/v1"
env_key = "REVIEW_TOKEN"
max_concurrency = 1

[models]
cheap = "provider://reviewer/org/small"
router = "review"
""")
    return load_config({"workspace": tmp_path, "base_url": "https://main.test/v1", "model": "strong",
                        "wire_api": "chat"})


async def test_capacity_and_wire_matrix():
    assert [row["peak_total"] for row in (await run())["rows"]] == [2, 1]


async def test_reviewer_selects_named_endpoint_and_releases_cancelled_slot(named, monkeypatch):
    cfg = Agent(named)._reviewer_cfg()
    assert cfg.provider.model == named.cheap_model
    assert named.provider.model == "strong"
    assert "review-secret" not in str(cfg.public())
    entered = asyncio.Event()
    clients = []

    async def handle(request):
        assert str(request.url) == "https://review.test/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer review-secret"
        assert json.loads(request.content)["model"] == "org/small"
        if not entered.is_set():
            entered.set()
            await asyncio.Event().wait()
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]})

    factory = httpx.AsyncClient

    def client(**kwargs):
        instance = factory(transport=httpx.MockTransport(handle), **kwargs)
        clients.append(instance)
        return instance

    monkeypatch.setattr(httpx, "AsyncClient", client)
    async with LLMClient(cfg) as llm:
        task = asyncio.create_task(llm.chat([]))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        result = await asyncio.wait_for(llm.chat([Message("user", "review")]), 2)
        assert result.message.content == "ok" and result.model == named.cheap_model
    assert len(clients) == 2 and all(client.is_closed for client in clients)


async def test_missing_connection_or_key_fails_closed(named, monkeypatch):
    monkeypatch.delenv("REVIEW_TOKEN")
    async with LLMClient(named) as llm:
        with pytest.raises(LLMError, match="Missing credential"):
            await llm.chat([], model=named.cheap_model)
        with pytest.raises(LLMError, match="configured provider"):
            await llm.collect_stream([], model="provider://unknown/org/model")
