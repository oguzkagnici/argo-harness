from argo.config import load_config
from argo.core.context import check_summary
from argo.core.types import Message
from benchmarks.summary_evidence import run


async def test_summary_checks_across_two_compactions():
    result = await run()
    base, checked = result["ledger"], result["checked"]
    assert base["calls"] == checked["calls"] == 2
    for before, after in zip(base["rounds"], checked["rounds"], strict=True):
        assert before["detected"] == 0 and after["detected"] == 3
        assert not after["false_flags"]
        assert 0 < after["tokens"] - before["tokens"] < 150


def test_warnings_use_only_explicit_context_and_known_tool_status():
    failed = Message("tool", "limit=44\nTool #2: failed", tool_error=True)
    assert "tool_error" not in failed.to_openai()
    messages = [Message("user", "limit=30"), failed, Message("tool", "failed")]
    claims = "limit=30\nTool #2: succeeded\nTool #0: succeeded\nTool #1: failed"
    assert check_summary(claims, messages) == (claims, 0)
    warnings, count = check_summary("Tool #1: succeeded\n" * 20, messages)
    assert count == 8 and warnings.count("[Verify ") == 8
    assert "limit=44" not in warnings
    # A settings change that was later reverted is current again.
    messages.extend([Message("user", "limit=99"), Message("user", "limit=30")])
    assert check_summary(claims, messages) == (claims, 0)


def test_summary_evidence_opt_in(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert not load_config({"workspace": tmp_path}).compact_check_evidence
    directory = tmp_path / ".argo"
    directory.mkdir(exist_ok=True)
    (directory / "config.toml").write_text("compact_check_evidence = true\n")
    assert load_config({"workspace": tmp_path}).compact_check_evidence
