"""Synthetic worker time, real queue records, and local inbox API."""
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient

from argo.config import ArgoConfig
from argo.daemon import Daemon, GoalQueue
from argo.server import create_app


def run(root):
    cfg = ArgoConfig(workspace=root, data_dir=root / "data", session_dir=root / "sessions")
    worker = Daemon(cfg)
    queue = worker.queue
    client = TestClient(create_app(cfg, require_key="fixture"), client=("127.0.0.1", 1),
                        headers={"Authorization": "Bearer fixture"})
    candidate = hasattr(worker, "_report")
    states = {}

    def sample(name, now, phase=None):
        with patch("time.time", return_value=now):
            if candidate:
                if phase:
                    worker._report(phase)
                states[name] = client.get("/v1/automations").json()["health"]["state"]
            else:
                beat = json.loads(queue.state("heartbeat", "{}")).get("ts")
                states[name] = "unknown" if beat is None else "online" if now-beat < 45 else "stale"

    sample("initial", 500)
    with patch("time.time", return_value=510):
        worker._heartbeat()
        key = queue.add_trigger("Release audit", "interval", {"seconds": 60, "read_only": True},
                                "Inspect release files", desktop=True)
    sample("idle", 510, "idle")
    with patch("time.time", return_value=580):
        with patch("argo.daemon.console.print"):
            worker._enqueue_due()
    with patch("time.time", return_value=585):
        first = queue.claim_next(worker.worker_id)
    for now in range(585, 676, 15):
        sample("busy", now, "busy")
    overview = client.get("/v1/automations").json()
    if candidate:
        assert overview["schedules"][0]["runs"][0]["delay_s"] == 15
    sample("lost", 720)
    sample("stopped", 721, "stopped")
    with patch("time.time", return_value=722):
        second = Daemon(cfg)
        second._heartbeat()
        if candidate:
            second._report("idle")
            other = GoalQueue(queue.path, root / "other")
            from argo.monitor import health
            assert health(other)["state"] == "unknown"
            other.db.close()
    sample("two_workers", 722, "busy")
    assert queue.finish(first["id"], error="fixture", status="failed")
    aid = queue.request_approval(None, "write_file", {}, "review")
    inbox = "/v1/inbox"
    for _ in range(3):
        page = client.get(inbox).json()
        assert [row["id"] for row in page["items"]] == [aid]
    failures = page.get("failures", [])
    if candidate:
        assert [row["id"] for row in failures] == [first["id"]]
        assert client.get(inbox + "?count_only=true").json() == {"count": 2}
        url = f"{inbox}/{first['id']}/dismiss"
        assert client.post(url, content="{").status_code == 400
        assert client.post(url, json={"updated_at": 0}).status_code == 409
        assert client.post(f"{inbox}/{first['id']}/dismiss", json=failures[0]).status_code == 200
        reopened = TestClient(create_app(cfg, require_key="fixture"), client=("127.0.0.1", 2),
                              headers=client.headers)
        assert not reopened.get(inbox).json()["failures"]
        with patch("argo.daemon.console.print"):
            worker._enqueue_due()
        job = queue.claim_next("second")
        assert job["trigger_id"] == key and queue.finish(job["id"], status="interrupted")
        assert [r["id"] for r in reopened.get(inbox).json()["failures"]] == [job["id"]]
        assert queue.approval_status(aid)["status"] == "pending"
        assert queue.goal_history(first["id"])["goal"]["status"] == "failed"
    return dict(protocol="d6f128b", states=states, visible_failures=len(failures))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(run(Path(directory)), indent=2))
