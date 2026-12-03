"""Server auth: HTML trace pages honour multi-key mode; /healthz does not leak details anonymously."""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from argo.config import ArgoConfig  # noqa: E402
from argo.core.quota import KeyLimit  # noqa: E402
from argo.daemon import GoalQueue  # noqa: E402
from argo.server import create_app  # noqa: E402


def make_cfg(tmp_path: Path) -> ArgoConfig:
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "d", session_dir=tmp_path / "s",
                     index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                     spool_dir=tmp_path / "p")
    cfg.ensure_dirs()
    return cfg


def test_multi_key_mode_protects_trace_pages(tmp_path):
    app = create_app(make_cfg(tmp_path), api_keys={"k1": KeyLimit()})
    c = TestClient(app)
    assert c.get("/trace").status_code == 401
    assert c.get("/v1/sessions").status_code == 401
    assert c.get("/trace", headers={"Authorization": "Bearer k1"}).status_code == 200
    assert c.get("/trace?key=k1").status_code == 200
    assert c.get("/trace?key=wrong").status_code == 401


def test_healthz_hides_details_from_anonymous(tmp_path):
    app = create_app(make_cfg(tmp_path), api_keys={"k1": KeyLimit()})
    c = TestClient(app)
    anon = c.get("/healthz")
    assert anon.status_code == 200
    body = anon.json()
    assert body["ok"] is True
    assert "model" not in body and "workspace" not in body
    authed = c.get("/healthz", headers={"Authorization": "Bearer k1"}).json()
    assert authed["ok"] is True and "model" in authed and "workspace" in authed


def test_healthz_single_key_mode(tmp_path):
    app = create_app(make_cfg(tmp_path), require_key="secret")
    c = TestClient(app)
    assert "model" not in c.get("/healthz").json()
    assert "model" in c.get("/healthz", headers={"Authorization": "Bearer secret"}).json()


def test_goal_controls_require_auth_and_report_conflicts(tmp_path):
    cfg = make_cfg(tmp_path)
    queue = GoalQueue(cfg.data_dir / "daemon.sqlite")
    gid = queue.enqueue("control from API")
    base = f"/v1/goals/{gid}"
    headers = {"Authorization": "Bearer secret"}
    with TestClient(create_app(cfg, require_key="secret")) as client:
        assert client.post(base + "/pause").status_code == 401
        assert client.post("/v1/goals/unknown/pause", headers=headers).status_code == 404
        assert client.post(base + "/pause", headers=headers).json()["status"] == "paused"
        assert client.post(base + "/resume", headers=headers).json()["status"] == "pending"
        queue.claim_next("worker")
        assert client.post(base + "/pause", headers=headers).json()["pause_requested"] == 1
        assert client.post(base + "/resume", headers=headers).status_code == 409
        assert "checkpoint" not in client.get("/v1/goals", headers=headers).json()["goals"][0]
        assert client.get(base + "/history").status_code == 401
        assert client.get("/v1/goals/unknown/history", headers=headers).status_code == 404
        assert client.get(base + "/history?limit=101", headers=headers).status_code == 422
        page = client.get(base + "/history?limit=1", headers=headers).json()
        assert page["goal"]["pause_waiting_for"] == "safe_boundary"
        assert page["events"][0]["kind"] == "pause_requested"
        older = client.get(base + f"/history?before={page['next_before']}", headers=headers).json()
        assert older["events"][0]["kind"] == "claimed"
