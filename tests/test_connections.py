import json

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from argo.config import ArgoConfig, ProviderConfig, load_config
from argo.connections import select
from argo.core.types import Message
from argo.llm.client import LLMClient
from argo.server import create_app
from argo.tools import web
from argo.tools.base import ToolContext


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deep-token")
    monkeypatch.setenv("OTHER_API_KEY", "other-token")
    return ArgoConfig(data_dir=tmp_path, workspace=tmp_path,
                      provider=ProviderConfig(api_key="main-token"),
                      providers={"local": ProviderConfig(base_url="https://other.test/v1", env_key="OTHER_API_KEY",
                                                         rpm=5, capacity_group="shared")},
                      roles={"coordinator": ["fallback"]}, cheap_model="old-cheap", router_policy="review")


@pytest.mark.parametrize("name,host,key", [("DeepSeek", "api.deepseek.com", "deep-token"),
                                            ("custom:local", "other.test", "other-token")])
async def test_operator_route(config, name, host, key):
    seen = []

    def respond(request):
        seen.append(request.url.host)
        assert request.headers["Authorization"] == "Bearer " + key
        assert json.loads(request.content)["model"] == "org/chosen"
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})

    selected = select(config, {"name": name, "model": "org/chosen"})
    assert not selected.roles and not selected.cheap_model and not selected.providers
    assert selected.data_dir == config.data_dir
    if name == "custom:local":
        assert selected.provider.rpm == 5 and selected.provider.capacity_group == "shared"
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as transport:
        client = LLMClient(selected, client=transport)
        await client.chat([Message("user", "test")], role="coordinator")
        assert await client.embed(["test"]) == []
    assert seen == [host]
    assert config.provider.api_key == "main-token" and config.roles


def test_operator_access_and_fail_closed(config, monkeypatch):
    with pytest.raises(ValueError):
        create_app(config, manage_connections=True)
    headers = {"Authorization": "Bearer secret"}
    app = create_app(config, require_key="secret", manage_connections=True)
    local = TestClient(app, client=("127.0.0.1", 2001))
    assert local.get("/v1/projects").status_code == 401
    local.headers.update(headers)
    catalog = local.get("/v1/projects")
    assert all(k not in catalog.text for k in ("other.test", "OTHER_API_KEY", "deep-token", "main-token", "other-token"))
    assert any(row["name"] == "custom:local" for row in catalog.json()["management"]["providers"])
    selection = {"name": "DeepSeek", "model": "model"}
    for remote in [TestClient(app), TestClient(create_app(config, require_key="secret"), client=("::1", 12))]:
        remote.headers.update(headers)
        assert remote.get("/v1/projects").json()["management"] is None
        assert remote.post("/v1/agent", json={"task": "test", "connection": selection}).status_code == 403
        assert remote.post("/v1/subscriptions/rename", json={}).status_code == 403
    for bad in (None, {}, {**selection, "base_url": "https://other.test"},
                {**selection, "model": "provider://local/other"}, {**selection, "name": "unknown"}):
        assert local.post("/v1/agent", json={"task": "test", "connection": bad}).status_code == 400
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    with pytest.raises(HTTPException) as err:
        select(config, selection)
    assert err.value.status_code == 409


@pytest.mark.parametrize("failure", [False, True])
async def test_exa_lite(tmp_path, monkeypatch, failure):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("EXA_API_KEY", "exa-secret")
    monkeypatch.setenv("ARGO_SEARCH_PROVIDER", "exa")
    cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path})
    assert "exa-secret" not in str(cfg.public())
    requests = []

    def respond(request):
        requests.append(request)
        if failure:
            return httpx.Response(307, headers={"location": "https://unrelated.test"})
        return httpx.Response(200, json={"results": [{"title": "Test", "url": "https://example.com",
                                                     "highlights": ["one", "two"]}]})

    async def fallback(query, n):
        return [{"title": "fallback", "url": "https://fallback.test", "snippet": "safe"}]

    monkeypatch.setattr(web, "_ddg", fallback)
    monkeypatch.setattr(web, "_client", lambda timeout, follow: httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=follow))
    result = await web._web_search(ToolContext(cfg=cfg), "question", 2)
    assert len(requests) == 1 and str(requests[0].url) == "https://api.exa.ai/search"
    assert requests[0].headers["x-api-key"] == "exa-secret"
    assert json.loads(requests[0].content) == {"type": "lite", "query": "question", "numResults": 2,
                                              "contents": {"highlights": True}}
    assert not result.metadata["trusted"] and "exa-secret" not in result.content
    assert result.metadata["provider"] == ("duckduckgo" if failure else "exa")
    if not failure:
        assert "one two" in result.content


def test_cost_cap_needs_prices(config):
    config.max_run_cost_usd = 1
    selection = {"name": "DeepSeek", "model": "chosen"}
    with pytest.raises(HTTPException) as err:
        select(config, selection)
    assert err.value.status_code == 409
    config.model_prices["chosen"] = {"input": 1, "output": 2}
    assert select(config, selection).max_run_cost_usd == 1


async def test_rate_headers_and_explicit_alternate(config, monkeypatch):
    from argo.connections import managed_turn
    from argo.llm.client import LLMError

    observations = {}
    primary = {"name": "DeepSeek", "model": "chosen"}
    alternate = {"name": "custom:local", "model": "backup"}
    cfg = managed_turn(config, dict(primary, fallback=alternate), observations)
    seen = []

    async def chat(self, messages, tools, **kwargs):
        seen.append(kwargs["model"])
        if len(seen) == 1:
            raise LLMError("limited", 429)
        from argo.core.types import LLMResponse, Usage
        return LLMResponse(message=Message("assistant", "ok"), usage=Usage())

    monkeypatch.setattr(LLMClient, "_chat", chat)
    async with LLMClient(cfg) as client:
        client._observe_limits(httpx.Response(429, headers={"x-ratelimit-remaining-requests": "0",
                                                           "x-ratelimit-remaining-tokens": "broken",
                                                           "authorization": "private"}))
        sample = observations["DeepSeek", "chosen"]
        assert sample["requests"] == 0 and set(sample) == {"observed_at", "requests"}
        await client.chat([Message("user", "hi")], role="coordinator")
        assert seen == ["chosen", "backup"]

        async def partial(self, messages, tools, **kwargs):
            from argo.llm.client import StreamDelta
            seen.append(kwargs["model"])
            yield StreamDelta(text="in progress")
            raise LLMError("late", 429)

        monkeypatch.setattr(LLMClient, "_stream_chat", partial)
        with pytest.raises(LLMError):
            async for _ in client._route([], [], {"role": "coordinator"}, streaming=True):
                pass
        assert seen == ["chosen", "backup", "chosen"]


def test_saved_selection_and_review(config, monkeypatch):
    from argo.projects import Projects
    from argo.core.session import Session
    from argo.reviews import review_api

    def desktop():
        return TestClient(create_app(config, require_key="secret", manage_connections=True),
                          client=("127.0.0.1", 1), headers={"Authorization": "Bearer secret"})

    root = Projects(config)
    project = root.create("A")["id"]
    sid = Session.create(root.scope(project)).id
    other = root.create("B")["id"]
    conn = {"name": "DeepSeek", "model": "chosen"}
    local = desktop()
    assert local.post("/v1/project-route?project_id=" + project, json={"connection": conn}).is_success
    local = desktop()
    assert local.get("/v1/projects?project_id=" + project).json()["management"]["saved"] == conn
    assert local.get("/v1/projects?project_id=" + other).json()["management"]["saved"] is None
    for url in ("https://github.com.evil/a/b/pull/1", "https://gitlab.com/../x/-/merge_requests/2"):
        with pytest.raises(HTTPException):
            review_api(url)
    assert "group%2Fteam%2Frepo" in review_api("https://gitlab.com/group/team/repo/-/merge_requests/2")[1]

    async def fake(self, url):
        assert url == "https://api.github.com/repos/org/repo/pulls/1"
        return httpx.Response(200, request=httpx.Request("GET", url),
                              json={"state": "open", "head": {"sha": "abcdef1"}})

    monkeypatch.setattr(httpx.AsyncClient, "get", fake)
    result = local.post("/v1/review-status?project_id=" + project,
                        json={"session": sid, "url": "https://github.com/org/repo/pull/1"})
    assert result.json()["review"]["state"] == "Merge pending"
    assert local.get("/v1/sessions/" + sid + "?project_id=" + project).json()["session"]["review"]["head"] == "abcdef1"
