"""Approving a dangerous daemon action must let that exact call through once (not re-block it)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from argo.config import ArgoConfig
from argo.daemon import Daemon, danger_check


def make_cfg(tmp_path: Path) -> ArgoConfig:
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions",
                     index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                     spool_dir=tmp_path / "p")
    cfg.ensure_dirs()
    return cfg


def test_danger_patterns_match():
    assert danger_check("bash", {"command": "sudo rm -rf /tmp/x"}) == "privilege escalation"
    assert danger_check("bash", {"command": "ls -la"}) is None


def test_approved_action_is_allowed_exactly_once(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    gid = d.queue.enqueue("do the dangerous thing")
    tool = SimpleNamespace(name="bash")
    args = {"command": "sudo systemctl restart argo"}
    approve = d._approvals(gid)

    assert approve(tool, args, "blocked") is False, "first call is queued for approval"
    pending = d.queue.pending_approvals()
    assert len(pending) == 1
    aid = pending[0]["id"]

    followup = d.queue.decide(aid, approve=True)["resumed_goal"]
    assert approve(tool, args, "") is False, "the original goal cannot spend the follow-up grant"
    resume = d._approvals(followup)
    assert resume(tool, args, "resume") is True, "the approved exact call runs"
    assert resume(tool, args, "resume again") is False, "the grant is single-use"


def test_approved_grant_does_not_cover_changed_arguments(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    gid = d.queue.enqueue("x")
    tool = SimpleNamespace(name="bash")
    approve = d._approvals(gid)
    args = {"command": "sudo systemctl restart argo"}
    assert approve(tool, args, "") is False
    aid = d.queue.pending_approvals()[0]["id"]
    followup = d.queue.decide(aid, approve=True)["resumed_goal"]
    # a different command must not inherit the grant
    assert d._approvals(followup)(tool, {"command": "sudo rm -rf /"}, "") is False
    pending = d.queue.pending_approvals()
    assert len(pending) == 1 and "rm -rf" in pending[0]["args"], "changed args need a fresh approval"


def test_denied_action_has_no_grant(tmp_path):
    d = Daemon(make_cfg(tmp_path))
    gid = d.queue.enqueue("x")
    tool = SimpleNamespace(name="bash")
    args = {"command": "sudo reboot"}
    approve = d._approvals(gid)
    assert approve(tool, args, "") is False
    aid = d.queue.pending_approvals()[0]["id"]
    d.queue.decide(aid, approve=False)
    assert approve(tool, args, "") is False
