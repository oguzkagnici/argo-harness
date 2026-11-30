"""Server auth: HTML trace pages honour multi-key mode; /healthz does not leak details anonymously."""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from argo.config import ArgoConfig  # noqa: E402
from argo.core.quota import KeyLimit  # noqa: E402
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
