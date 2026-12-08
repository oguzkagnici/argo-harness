"""`argo outbox` must not consume messages that still need delivery."""
from __future__ import annotations

from types import SimpleNamespace

from argo import cli
from argo.daemon import GoalQueue


def test_displaying_outbox_keeps_delivery_channels_pending(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    cfg = SimpleNamespace(data_dir=data, workspace=tmp_path)
    monkeypatch.setattr(cli, "_cfg", lambda *args, **kwargs: cfg)

    queue = GoalQueue(data / "daemon.sqlite")
    user_id = queue.send(None, "for the user", "user")
    webhook_id = queue.send(None, "for a webhook", "webhook")
    queue.db.close()

    cli.outbox_cmd(workspace=str(tmp_path), deliver=False, dead=False)

    reopened = GoalQueue(data / "daemon.sqlite")
    assert [m["id"] for m in reopened.outbox(status="sent")] == [user_id]
    assert [m["id"] for m in reopened.outbox(status="pending")] == [webhook_id]
    reopened.db.close()
