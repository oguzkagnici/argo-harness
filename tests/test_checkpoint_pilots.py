import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmarks import early_feedback as early
from benchmarks import live_checkpoint as live


def test_feedback_budget_and_edit_result(monkeypatch):
    worker = object.__new__(early.Automatic)
    worker._llm = SimpleNamespace(calls=[{}, {}])
    worker.actions = []
    worker.cfg = SimpleNamespace(workspace=Path("/work"))
    ctx = SimpleNamespace(resolve=lambda key: Path("/work") / key)
    monkeypatch.setattr(early.b, "workspace", lambda path: {})
    monkeypatch.setattr(early, "inspect", lambda files, checks: dict.fromkeys(checks, 1))
    edit = worker.track("edit_file", lambda ctx, **kw: early.b.ToolResult("edited"))
    assert edit(ctx, path="rules.py").content == "edited"
    result = edit(ctx, path="parser.py")
    assert not result.is_error and "failed" in result.content
    assert edit(ctx, path="parser.py").content == "edited"
    assert worker.example(ctx).is_error
    assert sum("probes" in a for a in worker.actions) == 1


def test_feedback_record_requires_all_arms_and_budget():
    path = Path(early.__file__).parent / "results/early_feedback_20261230.json"
    data = json.loads(path.read_text())
    score = early.score(data)
    assert not score["advance"]
    assert score["arms"]["automatic"]["rack_coupled"]["feedback_step"] == 2
    data["rows"][0]["actions"] *= 2
    with pytest.raises(ValueError):
        early.score(data)
    data["rows"].pop()
    with pytest.raises(ValueError):
        early.score(data)


def test_checkpoint_sanitizes_and_isolates_peer_report():
    assert live.parse('["A",33]') == ["A", 33]
    for value in ('["A",true]', '["A",101]', '["E",5]', '["B",1,"extra"]', 'not json'):
        assert live.parse(value) is None
    for arm in live.ARMS:
        assert "private" not in live.prompt(0, arm, 1, "private")
        assert ("Exclude it" in live.prompt(0, arm, 1, "B")) == (arm == "peer")
    assert live.grade(0, "static", [["B", 83], ["D", 79]])["correct"]
    assert live.grade(1, "static", [["A", 93], ["B", 74]])["invalid"] == 1
    assert live.grade(0, "peer", [["B", 83], ["B", 83]])["duplicate"]


def test_schedule_gate_needs_gain_over_both_and_complete_usage():
    rows = []
    for i, arm in live.ORDER:
        reports = sorted(zip("ABCD", live.CASES[i]), key=lambda x: -x[1])[:2]
        calls = [dict(report=list(r), prompt=100, completion=8, estimated_cr=live.s.price(live.s.D, 100, 8))
                 for r in reports]
        rows.append(dict(case=i, arm=arm, calls=calls))
    data = dict(protocol="384c09a", model=live.s.D, rows=rows)
    assert not live.score(data)["advance"]
    rows[0]["calls"][1]["report"] = None
    assert live.score(data)["advance"]
    rows[-1]["calls"].pop()
    with pytest.raises(ValueError):
        live.score(data)
