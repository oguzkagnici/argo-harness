"""Replay desktop recall against real scoped JSONL and SQLite fixtures."""
import argparse
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter

from fastapi.testclient import TestClient

from argo.config import ArgoConfig
from argo.memory.store import MemoryStore
from argo.projects import Projects
from argo.server import create_app
from argo.recall import search_history


def run(root):
    cfg = ArgoConfig(workspace=root, data_dir=root / "data", session_dir=root / "sessions")
    client = TestClient(create_app(cfg, require_key="fixture"))
    registry = Projects(cfg)
    key = registry.create("Atlas")["id"]
    other = registry.create("Other")["id"]
    scope = registry.scope(key)
    history, memory = "/v1/history/search", "/v1/memory/inspect"
    assert client.post(history, json={"query": "sample"}).status_code == client.get(memory).status_code == 401
    client.headers["Authorization"] = "Bearer fixture"
    probes = {"Launch checklist": 43, "maple": 32, "ochre": 28, "build-417": 23, "archival": 0}
    scope.session_dir.mkdir()
    for i in range(44):
        events = [dict(type="run_start", task="Launch checklist" if i == 43 else f"Audit {i}"),
                  dict(type="message", role="user", content="Maple" if i == 32 else "Review"),
                  dict(type="message", role="assistant", content="ochre" if i == 28 else "Ready",
                       reasoning="hidden-rationale"),
                  dict(type="tool", args={"private": "hidden-argument"}, name="test",
                       result={0: "archival", 23: "build-417"}.get(i, "Logs " * 200)),
                  dict(type="message", role="assistant", content="hidden-internal", internal=True),
                  dict(type="message", role="user", content="Bearer privateCredential123")]
        file = scope.session_dir / f"job{i}.jsonl"
        file.write_text("".join(json.dumps(e) + "\n" for e in events))
        os.utime(file, (i + 1, i + 1))
    params = {"project_id": key}
    def search(query, project=key):
        res = client.post(history, params={"project_id": project}, json={"query": query})
        assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
        return res.json()["items"]

    recent = client.get("/v1/sessions?monitor=true", params=params).json()["data"]
    baseline = sum(any(row["id"] == f"job{i}" for row in
                       [r for r in recent if q.lower() in (r["goal"] + r["id"]).lower()][:5])
                   for q, i in probes.items())
    times = []
    for _ in range(3):
        hits = 0
        for query, i in probes.items():
            start = perf_counter()
            rows = search(query)
            times.append((perf_counter() - start) * 1000)
            hits += any(row["id"] == f"job{i}" for row in rows[:5])
        assert hits == len(probes) and hits > baseline
    for query in ["hidden-rationale", "hidden-argument", "hidden-internal", "privateCredential123"]:
        assert not search(query)
    assert not search("archival", other) and not search("archival", "")
    old = scope.session_dir / "job0.jsonl"
    old.unlink()
    assert not search("archival")
    with closing(MemoryStore(scope.memory_db)) as store:
        links = {}
        for i in range(3):
            old_id = asyncio.run(store.add(f"Deploy v{i}", source="run", source_ref=f"job{i}"))
            new = asyncio.run(store.add(f"Deploy v{i+3}", source="run", source_ref=f"job{i+3}"))
            store.supersede(old_id, new)
            links[old_id] = (new, f"job{i}")
        cli = sum(bool(item.superseded_by) for item in store.list_items(limit=50))
        before = list(store.db.iterdump())
        data = client.get(memory, params=params).json()["items"]
        assert len(data) == 6 and {r["id"]: (r["replacement"], r["source_ref"])
                                   for r in data if r["replacement"]} == links
        assert before == list(store.db.iterdump())
        assert not client.get(memory, params={"project_id": other}).json()["items"]
        assert not registry.scope(other).memory_db.exists()
    return dict(protocol="a5d4280", probes=len(probes), titles=baseline, history=hits,
                median_ms=round(median(times), 2), cli_links=cli, inspector_links=len(links))


def scale(root):
    rows = []
    for count, blocks in [(200, 1), (200, 8), (201, 8)]:
        event = json.dumps(dict(type="tool", result="review " * 750)) + "\n"
        for i in range(count):
            path = root / f"task-{i}.jsonl"
            path.write_text((event * blocks).replace("review", "signal", int(i == 0)))
            os.utime(path, (i+1, i+1))
        times = []
        for _ in range(3):
            start = perf_counter()
            result = search_history(root, "signal")
            times.append((perf_counter() - start) * 1000)
            assert result["partial"] == (count > 200)
            assert [hit["id"] for hit in result["items"]] == ([] if count > 200 else ["task-0"])
        rows.append(dict(files=count, bytes=sum(p.stat().st_size for p in root.iterdir()),
                         partial=result["partial"], hits=len(result["items"]), median_ms=round(median(times), 2)))
    return dict(protocol="9cd8e71", rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", action="store_true")
    trial = scale if parser.parse_args().scale else run
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(trial(Path(directory)), indent=2))
