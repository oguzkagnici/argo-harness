"""Per-key server quotas: 401s, 429s, accounting, and persistence (no model, no network)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

httpx = pytest.importorskip("httpx")
from argo.config import ArgoConfig  # noqa: E402
from argo.core.quota import KeyLimit, QuotaTracker, parse_keys_file  # noqa: E402
from argo.server import create_app  # noqa: E402

A = "key-a"
B = "key-b"


def make_app(tmp_path, keys, quota_path=None):
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions",
                     index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                     spool_dir=tmp_path / "p")
    cfg.ensure_dirs()
    return create_app(cfg, api_keys=keys, quota_path=quota_path)


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture
def stub_agent(monkeypatch):
    import argo.server as server_mod

    usage = SimpleNamespace(prompt_tokens=4, completion_tokens=3, total_tokens=7, cached_tokens=0,
                            reasoning_tokens=0,
                            as_dict=lambda: {"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7,
                                             "cached_tokens": 0, "reasoning_tokens": 0})
    result = SimpleNamespace(output="ok", session_id="s1", stop_reason="final", iterations=1,
                             usage=usage, files=[], plan=[], compactions=0, resets=0)

    class StubAgent:
        def __init__(self, cfg, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def run(self, task, session=None, stream=False):
            return result

        async def close(self):
            pass

    monkeypatch.setattr(server_mod, "Agent", StubAgent)
    return result


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


@pytest.mark.asyncio
async def test_request_limit_returns_429_with_headers(tmp_path, stub_agent):
    app = make_app(tmp_path, {A: KeyLimit(max_requests=1), B: KeyLimit()})
    async with client_for(app) as client:
        first = await client.post("/v1/agent", json={"task": "x"}, headers=auth(A))
        assert first.status_code == 200
        second = await client.post("/v1/agent", json={"task": "x"}, headers=auth(A))
        assert second.status_code == 429
        assert second.headers["x-ratelimit-remaining"] == "0"
        assert second.headers["x-ratelimit-kind"] == "requests"
        assert "quota" in second.json()["detail"]
        # another key is unaffected
        assert (await client.post("/v1/agent", json={"task": "x"}, headers=auth(B))).status_code == 200


@pytest.mark.asyncio
async def test_token_budget_is_charged_per_run(tmp_path, stub_agent):
    app = make_app(tmp_path, {A: KeyLimit(max_tokens=7)})
    async with client_for(app) as client:
        assert (await client.post("/v1/agent", json={"task": "x"}, headers=auth(A))).status_code == 200
        blocked = await client.post("/v1/agent", json={"task": "x"}, headers=auth(A))
        assert blocked.status_code == 429 and blocked.headers["x-ratelimit-kind"] == "tokens"
        snap = (await client.get("/v1/quota", headers=auth(A))).json()
        assert snap["tokens"] == 7 and snap["requests"] == 1 and snap["remaining"]["tokens"] == 0


@pytest.mark.asyncio
async def test_unknown_and_missing_keys_are_401(tmp_path, stub_agent):
    app = make_app(tmp_path, {A: KeyLimit()})
    async with client_for(app) as client:
        assert (await client.post("/v1/agent", json={"task": "x"}, headers=auth("nope"))).status_code == 401
        assert (await client.post("/v1/agent", json={"task": "x"})).status_code == 401


@pytest.mark.asyncio
async def test_usage_persists_across_restarts(tmp_path, stub_agent):
    path = tmp_path / "usage.json"
    app = make_app(tmp_path, {A: KeyLimit(max_requests=1)}, quota_path=path)
    async with client_for(app) as client:
        assert (await client.post("/v1/agent", json={"task": "x"}, headers=auth(A))).status_code == 200
    assert path.exists()
    restarted = make_app(tmp_path, {A: KeyLimit(max_requests=1)}, quota_path=path)
    async with client_for(restarted) as client:
        assert (await client.post("/v1/agent", json={"task": "x"}, headers=auth(A))).status_code == 429


@pytest.mark.asyncio
async def test_tool_call_budget_is_charged_per_run(tmp_path, stub_agent):
    stub_agent.tool_calls = 5
    app = make_app(tmp_path, {A: KeyLimit(max_tool_calls=5)})
    async with client_for(app) as client:
        assert (await client.post("/v1/agent", json={"task": "x"}, headers=auth(A))).status_code == 200
        blocked = await client.post("/v1/agent", json={"task": "x"}, headers=auth(A))
        assert blocked.status_code == 429 and blocked.headers["x-ratelimit-kind"] == "tool_calls"
        snap = (await client.get("/v1/quota", headers=auth(A))).json()
        assert snap["tool_calls"] == 5


def test_keys_file_parsing_and_unlimited_snapshot(tmp_path):
    f = tmp_path / "keys.txt"
    f.write_text("# comment\nk1\nk2,1000,5\nk3,,7,9\n")
    keys = parse_keys_file(f)
    assert keys["k1"] == KeyLimit()
    assert (keys["k2"].max_tokens, keys["k2"].max_requests) == (1000, 5)
    assert (keys["k3"].max_tokens, keys["k3"].max_requests, keys["k3"].max_tool_calls) == (0, 7, 9)

    tracker = QuotaTracker({"k": KeyLimit()})
    tracker.check("k")  # unlimited never raises
    tracker.charge("k", tokens=10)
    snap = tracker.snapshot("k")
    assert snap["tokens"] == 10 and snap["limits"]["max_tokens"] == 0
