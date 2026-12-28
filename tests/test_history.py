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


def test_identifier_rescue_against_prespecified_histories():
    import json
    from pathlib import Path

    from benchmarks.identifier_history import run

    saved = Path(__file__).resolve().parents[1] / "benchmarks/results/identifier_history_20261226.json"
    before = json.loads(saved.read_text())
    after = run()
    assert before["passes"] and all(r["matches_baseline"] for r in before["records"])
    assert all(r["matches_candidate"] for r in after["records"])
    for report in (before, after):
        for row in report["records"]:
            del row["matches_baseline"], row["matches_candidate"]
    assert before == after


def test_identifier_excerpt_and_redaction(tmp_path):
    from argo.core.history import search_history

    cfg = ArgoConfig(session_dir=tmp_path, workspace=tmp_path)
    session = Session.create(cfg)
    session.log_message(Message("user", "job-42-aux " + "." * 900 + " Use JOB-42. Bearer privatecredentials"))
    session.log_message(Message("assistant", "job-42 internal", internal=True))
    session.log_tool("search_history", {}, "recursive job-42", False)
    for suffix in (".beta", "_other", "-old", "0", "-aux"):
        session.log_message(Message("assistant", "job-42" + suffix))
    hits = search_history(session, cfg, "job-42")
    assert len(hits) == 4 and "Use JOB-42." in hits[-1]
    assert all(word not in "\n".join(hits) for word in ("privatecredentials", "internal", "recursive"))
    assert "job-42-aux" in hits[0]
