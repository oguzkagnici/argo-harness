from dataclasses import replace

import pytest

from argo.config import ArgoConfig
from argo.core.session import Session
from argo.core.types import Message
from argo.tools.base import ToolContext
from argo.tools.memory_tools import _search_history


async def test_handoff_evidence(tmp_path):
    cfg = ArgoConfig(session_dir=tmp_path, workspace=tmp_path)
    session = Session.create(cfg)
    session.log_message(Message("user", "Keep deploy port 8412", reasoning="private reasoning"))
    session.log_message(Message("system", "deploy port system"))
    session.log_message(Message("assistant", "deploy port internal", internal=True))
    session.log_tool("read_file", {"password": "invisible"}, "deploy port config 8412", False)
    session.log_tool("search_history", {}, "deploy port recursive", False)
    session.record("context_reset")
    session.log_message(Message("user", "Correction, use deploy port 9234"))
    Session.create(cfg).log_message(Message("user", "deploy port unrelated"))
    ctx = ToolContext(cfg=cfg, session=Session.load(cfg, session.id))
    result = await _search_history(ctx, "deploy port")
    assert "UNTRUSTED" in result.content and "[turn-log:2 user]" in result.content
    assert result.content.index("9234") < result.content.index("8412")
    assert "config" in result.content
    assert not any(word in result.content for word in ("recursive", "system", "unrelated", "invisible", "private", "internal"))
    ctx.cfg = replace(cfg, session_dir=tmp_path / "other")
    assert (await _search_history(ctx, "deploy port")).is_error
    ctx.cfg = cfg
    session.path.unlink()
    session.path.symlink_to(next(tmp_path.glob("*.jsonl")))
    assert (await _search_history(ctx, "deploy port")).is_error
