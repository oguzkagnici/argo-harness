import json
import os

from fastapi.testclient import TestClient

from argo import server
from argo.config import ArgoConfig
from argo.projects import Projects


def test_monitor_reuses_only_unchanged_project_rows(tmp_path, monkeypatch):
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions")
    projects = Projects(cfg)
    project = projects.create("Other")["id"]
    path = cfg.session_dir / "same.jsonl"
    other = projects.scope(project).session_dir / path.name
    for p, title in [(path, "First"), (other, "Other")]:
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps(dict(type="run_start", task=title)) + "\n")
    reads = []
    load = server.load_events

    def count(p, **kw):
        reads.append(p)
        return load(p, **kw)

    monkeypatch.setattr(server, "load_events", count)
    with TestClient(server.create_app(cfg)) as client:
        def rows(project_id=""):
            response = client.get("/v1/sessions", params={"monitor": True, "project_id": project_id})
            response.raise_for_status()
            return response.json()["data"]

        assert rows()[0]["goal"] == rows()[0]["goal"] == "First"
        assert rows(project)[0]["goal"] == "Other"
        assert reads == [path, other]
        with path.open("a") as out:
            out.write('{"type":"tool","name":"read_file","is_error":true}\n')
            out.write('{"type":"tool","name":"edit_file","result":"private"}\n')
            out.write('{"type":"run_end","stop_reason":"final"}\n')
        row = rows()[0]
        assert row["progress"] == dict(stop="final", action="edit_file", error=False)
        assert "private" not in str(row)
        assert "progress" not in client.get("/v1/sessions").json()["data"][0]
        with path.open("a") as out:
            out.write('{"type":"run_start","task":"New"}\n{"type":"tool"')
        assert rows()[0]["progress"] == dict(stop="", action="", error=False)
        with path.open("a") as out:
            out.write(',"name":"unrecognized","is_error":true}\n')
        assert rows()[0]["progress"] == dict(stop="", action="tool", error=True)
        path.write_text('{"type":"run_start","task":"A"}\n')
        assert rows()[0]["goal"] == "A"
        replacement = path.with_suffix(".tmp")
        replacement.write_text(path.read_text().replace('"A"', '"B"'))
        os.utime(replacement, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns))
        replacement.replace(path)
        assert rows()[0]["goal"] == "B"
        path.unlink()
        path.symlink_to(other)
        assert rows() == []


def test_monitor_rechecks_version_after_concurrent_append(tmp_path, monkeypatch):
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path)
    path = tmp_path / "race.jsonl"
    path.write_text('{"type":"run_start","task":"First"}\n')
    load = server.load_events

    def append(p, **kw):
        events = load(p, **kw)
        if len(events) == 1:
            with path.open("a") as out:
                out.write('{"type":"run_end","stop_reason":"error"}\n')
        return events

    monkeypatch.setattr(server, "load_events", append)
    with TestClient(server.create_app(cfg)) as client:
        row = client.get("/v1/sessions?monitor=true").json()["data"][0]
        assert row["events"] == 2 and row["progress"]["stop"] == "error"
