"""Mission metadata and navigation regression checks with local fixtures only."""
import json
import pytest
from fastapi.testclient import TestClient

from argo.config import ArgoConfig
from argo.core.types import Message, ToolCall
from argo.daemon import GoalQueue
from argo.server import create_app


def test_team_usage_and_links(tmp_path):
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path, session_dir=tmp_path / "sessions")
    cfg.session_dir.mkdir()
    q = GoalQueue(tmp_path / "daemon.sqlite")
    parent = q.enqueue("Review release")
    q.claim_next("owner")
    call = ToolCall("work", "delegate_goals", '{"tasks":["Survey","Check"]}')
    q.delegate(parent, "owner", "root", {"messages": [Message("assistant", tool_calls=[call])], "tool_calls": 0})
    first, second = [r["id"] for r in q.goal_history(parent)["goal"]["children"]]
    with q.db:
        q.db.execute("UPDATE goals SET status='awaiting_approval',session_id='worker' WHERE id=?", (first,))
        q.db.execute("UPDATE goals SET session_id='private',specialist='scoped:1' WHERE id=?", (second,))
    approval = q.request_approval(first, "write_file", {"data": "private arguments"}, "test")
    path = cfg.session_dir / "worker.jsonl"
    usage = dict(type="usage", usage_id="test", total=300, model="fixture-model")
    path.write_text(json.dumps(dict(type="message", content="private text")) + "\n" +
                    (json.dumps(usage) + "\n") * 2)
    (cfg.session_dir / "private.jsonl").write_text(json.dumps(dict(usage, model="private model")))
    cfg.model_prices = {"priced": {"input": 1, "output": 3}, "unpriced": {"input": 2}}
    client = TestClient(create_app(cfg, require_key="key"))

    def team(gid):
        response = client.get(f"/v1/goals/{gid}/history")
        assert response.status_code == 200
        frame = response.json()["goal"]["team"]
        assert "private" not in json.dumps(frame)
        return frame["nodes"]

    assert client.get(f"/v1/goals/{parent}/history").status_code == 401
    client.headers["Authorization"] = "Bearer key"
    nodes = team(first)
    assert nodes == team(parent) and [r["id"] for r in nodes] == [parent, first, second]
    assert nodes[0]["started_at"] and not nodes[0].get("session_id")
    assert nodes[1]["session_id"] == "worker" and nodes[1]["approval_id"] == approval
    assert nodes[1]["usage"] == [dict(model="fixture-model", tokens=300)]
    assert not nodes[2].get("session_id") and "usage" not in nodes[2]
    with path.open("a") as log:
        print(json.dumps(dict(usage, usage_id="test-2")), file=log)
    assert team(parent)[1]["usage"][0]["tokens"] == 600
    with path.open("a") as log:
        for model in ("priced", "unpriced"):
            record = dict(usage, model=model, usage_id=model, prompt=200, completion=100)
            print(json.dumps(record), json.dumps(record), sep="\n", file=log)
    assert team(first)[1]["usage"][1:] == [
        dict(model="priced", tokens=300, estimated_usd=0.0005),
        dict(model="unpriced", tokens=300),
    ]
    q.request_approval(first, "other", {}, "test")
    assert "approval_id" not in team(first)[1]
    path.unlink()
    path.symlink_to(cfg.session_dir / "private.jsonl")
    assert "session_id" not in team(parent)[1]
    q.db.close()


async def test_mission_navigation():
    pytest.importorskip("playwright.async_api")
    from benchmarks.mission_view import run

    for row in (await run(compare=False))["rows"]:
        assert row["Session"] == row["Review"] == 1
        assert row["metrics"] and not row["overflow"]
        assert row["stale_safe"] and not row["posts"]
        assert row["replay"] == dict(failed=True, complete=True, final="Done")


async def test_mission_visual_contract():
    pytest.importorskip("playwright.async_api")
    from benchmarks.mission_view import visibility

    rows = await visibility()
    assert len(rows) == 4
    for r in rows:
        assert r["priced"] and r["unknown"] and r["named"] and r["in_view"] and r["focus"]
        assert r["opened"] == "Review tests" and not r["posts"]
        assert r["layout"] == dict(overflow=False, inset="12px", icon=18,
                                   aligned=True, selected=True, radius="16px")


async def test_desktop_shortcut_and_splitters():
    pytest.importorskip("playwright.async_api")
    from benchmarks.mission_view import visibility

    rows = await visibility(desktop=True)
    assert len(rows) == 4
    for row in rows:
        assert row["shortcut"] and row["actions"] == 1 and row["updated"]
        assert row["resized"] == (["sidebar", "inspector"] if row["width"] == 1360 else ["sidebar"])
        assert not row["posts"]


async def test_quick_switch_and_worker_timing():
    pytest.importorskip("playwright.async_api")
    from benchmarks.mission_view import visibility

    rows = await visibility(switch=True)
    assert len(rows) == 4
    assert all(row["actions"] == 4 and row["timed"] == 3 and not row["posts"] for row in rows)


async def test_upstream_dependency_paths():
    pytest.importorskip("playwright.async_api")
    from benchmarks.dependency_paths import run

    results = await run()
    assert len(results) == 4 and all(r["opens"] == 1 for r in results)
