"""Outbox delivery: webhook success, retry/dead-letter, and unconfigured-sink behaviour (all offline)."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from argo.config import OutboxConfig, load_config
from argo.core.outbox import dispatch, deliver_email
from argo.daemon import GoalQueue

RECEIVED: list[dict] = []


class HookHandler(BaseHTTPRequestHandler):
    status = 200

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        RECEIVED.append(json.loads(self.rfile.read(length) or b"{}"))
        self.send_response(HookHandler.status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


@pytest.fixture()
def hook():
    RECEIVED.clear()
    HookHandler.status = 200
    srv = ThreadingHTTPServer(("127.0.0.1", 0), HookHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/hook"
    srv.shutdown()


def make_cfg(tmp_path: Path, **fields) -> object:
    cfg = load_config({"workspace": str(tmp_path), "data_dir": str(tmp_path / ".argo")})
    cfg.ensure_dirs()
    cfg.outbox = OutboxConfig(**fields)
    return cfg


def test_webhook_delivers_and_marks_sent(tmp_path, hook):
    cfg = make_cfg(tmp_path, webhook_url=hook)
    q = GoalQueue(tmp_path / "daemon.sqlite")
    oid = q.send("g1", "hello webhook", channel="webhook")
    report = dispatch(q, cfg)
    assert report == [{"id": oid, "channel": "webhook", "status": "sent", "detail": "http 200"}]
    assert q.outbox(status="pending") == []
    assert RECEIVED and RECEIVED[0]["message"] == "hello webhook" and RECEIVED[0]["goal_id"] == "g1"


def test_webhook_retries_then_dead_letters(tmp_path, hook):
    HookHandler.status = 500
    cfg = make_cfg(tmp_path, webhook_url=hook, max_attempts=2, backoff_seconds=0.0)
    q = GoalQueue(tmp_path / "daemon.sqlite")
    oid = q.send(None, "will fail", channel="webhook")

    first = dispatch(q, cfg)
    assert first[0]["status"] == "retrying"
    row = q.outbox(status="pending")[0]
    assert row["attempts"] == 1 and "500" in (row["last_error"] or "")

    second = dispatch(q, cfg)
    assert second[0]["status"] == "dead"
    assert q.outbox(status="pending") == []
    dead = q.dead_letters()
    assert dead and dead[0]["id"] == oid and dead[0]["attempts"] == 2


def test_unconfigured_sink_is_skipped_not_failed(tmp_path):
    cfg = make_cfg(tmp_path)  # empty webhook_url / smtp_host
    q = GoalQueue(tmp_path / "daemon.sqlite")
    q.send(None, "nobody listening", channel="webhook")
    q.send(None, "no mail server", channel="email")
    assert dispatch(q, cfg) == []
    pending = q.outbox(status="pending")
    assert len(pending) == 2 and all(r["attempts"] == 0 for r in pending)


def test_smtp_without_config_reports_reason():
    ok, detail = deliver_email(OutboxConfig(), "hi", "body")
    assert ok is False and detail == "smtp not configured"


def test_daemon_deliver_outbox_hook(tmp_path, hook):
    from argo.daemon import Daemon

    cfg = make_cfg(tmp_path, webhook_url=hook)
    daemon = Daemon(cfg)
    daemon.queue.send(None, "from daemon", channel="webhook")
    daemon._deliver_outbox()
    assert daemon.queue.outbox(status="pending") == []
    assert RECEIVED[-1]["message"] == "from daemon"


def test_daemon_routes_goal_result_to_webhook(tmp_path, hook, monkeypatch):
    import asyncio

    import argo.daemon as daemon_mod
    from argo.core.agent import RunResult
    from argo.core.events import EventBus
    from argo.core.types import Usage

    class CaptureAgent:
        def __init__(self, *args, **kwargs):
            self.events = EventBus()
            self.memory = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def close(self):
            return None

        async def run(self, task, session=None, **kwargs):
            return RunResult(output="quarterly report ready", session_id="sess-1",
                             iterations=1, usage=Usage())

    monkeypatch.setattr(daemon_mod, "Agent", CaptureAgent)
    cfg = make_cfg(tmp_path, webhook_url=hook, default_channel="webhook")
    daemon = daemon_mod.Daemon(cfg)
    daemon.queue.enqueue("write the report")
    goal = daemon.queue.claim_next()
    asyncio.run(daemon._execute(goal))
    assert daemon.queue.outbox()[0]["channel"] == "webhook"  # enqueued on the delivery channel
    daemon._deliver_outbox()
    assert daemon.queue.outbox() == []
    assert RECEIVED[-1]["message"] == "quarterly report ready"
