"""Desktop ledger reconciliation and reversible memory replay. No provider calls."""
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile

from fastapi.testclient import TestClient

from argo.config import ArgoConfig
from argo.memory.store import MemoryStore, _hash
from argo.projects import Projects
from argo.server import create_app


def fixture(root):
    cfg = ArgoConfig(workspace=root, data_dir=root / "data", session_dir=root / "sessions",
                     model_prices={"flash": {"input": 1, "output": 3}})
    registry = Projects(cfg)
    key = registry.create("Release")["id"]
    scope = registry.scope(key)
    scope.session_dir.mkdir()
    first = dict(type="usage", usage_id="first", prompt=800, completion=200, total=1000,
                 provider_label="custom:atlas", model="flash")
    backup = dict(type="usage", usage_id="backup", prompt=300, completion=100, total=400,
                  provider_label="custom:harbor", model="provider://alternate/flash")
    legacy = dict(type="usage", model="legacy", total=120)
    for i, (title, rows) in enumerate([("Prepare release", [first, first, backup]),
                                      ("Review manifest", [first, legacy]), ("New chat", [])]):
        path = scope.session_dir / f"job{i}.jsonl"
        path.write_text("".join(json.dumps(event) + "\n" for event in
                                [dict(type="run_start", task=title), *rows]))
        os.utime(path, (10-i, 10-i))
    return cfg, scope, key


def run(root):
    cfg, scope, key = fixture(root)
    app = create_app(cfg, require_key="fixture")
    client = TestClient(app, client=("127.0.0.1", 11))
    params = dict(project_id=key)
    dashboard = "/v1/usage/dashboard"
    inspect = "/v1/memory/inspect"
    change = "/v1/memory/change"
    assert client.get(dashboard).status_code == client.post(change, json={}).status_code == 401
    client.headers["Authorization"] = "Bearer fixture"
    assert not client.get(dashboard).json()["sessions"]
    baseline = [client.get(f"/v1/sessions/job{i}", params=params).json()["session"]["tokens"]
                for i in range(2)]
    assert baseline == [1400, 1120]
    view = client.get(dashboard, params=params).json()
    assert [r["tokens"] for r in view["sessions"]] == [1400, 120, 0]
    assert {r["label"]: r["tokens"] for r in view["providers"]} == {
        "custom:atlas": 1000, "custom:harbor": 400, "Unattributed": 120}
    assert {r["label"]: r["tokens"] for r in view["models"]} == {
        "flash": 1000, "provider://alternate/flash": 400, "legacy": 120}
    total = view["total"]
    assert total["tokens"] == 1520 and total["calls"] == 3 and total["unpriced"] == 1
    assert abs(total["priced_usd"] - 0.002) < 1e-10

    def notes():
        return {r["id"]: r for r in client.get(inspect, params=params).json()["items"]}

    with closing(MemoryStore(scope.memory_db)) as store:
        def add(text):
            return asyncio.run(store.add(text, title="Release checks", source="Session", source_ref="job0"))
        item = add("Check manifest")
        store.update(item, embedding=b"old")
        clipped = add("z" * 2001)
        old = add("superseded")
        store.supersede(old, item)
        assert not notes()[clipped]["revision"] and not notes()[old].get("revision")
        def write(action, revision, expected=200, ident=item, **extra):
            response = client.post(change, params=params,
                                   json=dict(action=action, id=ident, revision=revision, **extra))
            assert response.status_code == expected, response.text
            return response.json().get("revision")
        start = notes()[item]["revision"]
        for invalid in (clipped, old):
            write("archive", start, 409, invalid)
        body = dict(action="archive", id=item, revision=start)
        assert client.post(change, json=body).status_code == 409
        remote = TestClient(app, client=("192.0.2.1", 1), headers={"Authorization": "Bearer fixture"})
        assert remote.post(change, params=params, json=body).status_code == 403
        revision = write("edit", start, title="Build", text="Build manifest")
        write("archive", start, 409)
        row = store.db.execute("SELECT * FROM memory_items WHERE id=?", (item,)).fetchone()
        assert row["hash"] == _hash("Build manifest") and row["embedding"] is None
        assert row["source_ref"] == "job0" and row["text"] == "Build manifest"
        undone = write("edit", revision, title="Release checks", text="Check manifest")
        assert store.get(item).text == "Check manifest"
        archived = write("archive", undone)
        assert store.get(item).status == "archived"
        restored = write("restore", archived)
        assert store.get(item).status == "active"
        store.update(item, title="Newer")
        write("edit", restored, 409, text="obsolete", title="Old")
        assert store.get(item).title == "Newer"
        archived = write("archive", notes()[item]["revision"])
        add("Check manifest")
        write("restore", archived, 409)
        active = add("Next task")
        old_revision = notes()[active]["revision"]
        store._set_meta("active_generation", "1")
        write("archive", old_revision, 409, active)
        assert not notes()
    return dict(protocol="dfa64a4", session_tokens=baseline, total=total, providers=view["providers"],
                memory=["edit", "undo", "archive", "restore"], conflicts_rejected=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        print(json.dumps(run(Path(root)), indent=2))
