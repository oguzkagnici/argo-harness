from fastapi.testclient import TestClient

from argo.config import ArgoConfig
from argo.core.session import Session
from argo.projects import Projects
from argo.server import create_app


def test_project_scope(tmp_path):
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions")
    cfg.provider.api_key = "private-provider-secret"
    client = TestClient(create_app(cfg, require_key="fixture"))
    api = "/v1/projects"
    assert client.get(api).status_code == client.post(api, json={"name": "A"}).status_code == 401
    client.headers["Authorization"] = "Bearer fixture"
    assert cfg.provider.api_key not in client.get(api).text
    assert client.post(api, json={"name": "  "}).status_code == 400
    key = client.post(api, json={"name": "A"}).json()["id"]
    assert client.post(api, json={"name": " a "}).status_code == 409
    other = client.post(api, json={"name": "B"}).json()["id"]
    registry = Projects(cfg)
    a, b = registry.scope(key), registry.scope(other)
    assert len({cfg.memory_db, a.memory_db, b.memory_db}) == 3
    assert cfg.data_dir == a.data_dir == b.data_dir
    assert cfg.workspace == a.workspace == b.workspace
    session = Session.create(a)
    session.record("run_start", task="release notes")
    path = f"/v1/sessions/{session.id}"
    assert client.get(path, params={"project_id": key}).status_code == 200
    for scope in ("", other, "../A"):
        params = {"project_id": scope}
        assert "release notes" not in client.get("/v1/sessions", params=params).text
        assert client.get(path, params=params).status_code == 404
        assert client.post("/v1/agent", params=params, json={
            "session_id": session.id, "task": "continue"}).status_code == 404
    b.session_dir.symlink_to(a.session_dir, target_is_directory=True)
    assert client.get(path, params={"project_id": other}).status_code == 409
    cfg.workspace = tmp_path / "different"
    assert Projects(cfg).list() == []
