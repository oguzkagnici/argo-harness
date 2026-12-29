import pytest

from benchmarks import escalation as e
from benchmarks import iter_context


def score(visible=0, probe=0, upstream=0):
    return {"codes": dict(visible=visible, probe=probe, upstream=upstream)}


def matrix():
    for reverse in (False, True):
        for name in e.TASKS:
            for arm in reversed(e.ARMS) if reverse else e.ARMS:
                models = [e.D, e.Q] if arm == "paired" else [e.D]
                calls = [dict(model=m, estimated_cr=.001, prompt=10, completion=5) for m in models]
                scores = score()
                if arm == "targeted" and name == "replace":
                    scores = score(1, 1, 1)
                if arm == "targeted" and name == "one":
                    scores = score(0, 1, 1)
                yield dict(case=name, reverse=reverse, arm=arm, original=name,
                           calls=calls, scores=scores, invalid=None)


def test_conditional_accounting():
    result = e.summarize(list(matrix()))
    assert result["verification"] == dict(visible_passes=14, upstream_misses=2, detected=2, false_alarms=0)
    totals = result["totals"]
    assert totals["direct"]["solved"] == 4 and totals["paired"]["solved"] == 8
    assert totals["visible"]["solved"] == 6 and not totals["visible"]["passed"]
    assert totals["verified"]["passed"] and totals["verified"]["solved"] == 8
    assert totals["verified"]["calls"] == 16 and totals["verified"]["tokens"] == 240
    assert totals["verified"]["estimated_cr"] == .016


def test_no_hidden_grade_in_routing():
    for policy in ("verified", "visible"):
        assert not e.escalate(policy, None)
        assert not e.escalate(policy, score(upstream=1))
        assert e.escalate(policy, score(visible=1))
    rows = list(matrix())
    rows[2]["scores"] = score(probe=1)
    result = e.summarize(rows)
    assert not result["verification_passed"] and not result["totals"]["verified"]["passed"]
    with pytest.raises(ValueError):
        e.summarize(rows[:-1])
    rows[0]["calls"][0]["error"] = "timeout"
    with pytest.raises(ValueError):
        e.summarize(rows)


def test_independent_checks_are_separate(monkeypatch):
    observed = []

    def wrap(cfg, cmd, path, **kwargs):
        observed.append((cmd[-1], (path / "test_probe.py").exists(), (path / "test_more.py").exists()))
        return cmd

    monkeypatch.setattr(iter_context, "_wrap_command", wrap)
    monkeypatch.setattr(iter_context.subprocess, "run", lambda *a, **kw: type("Done", (), {"returncode": 0}))
    iter_context.grade({"test_more.py": "hidden"}, "Tests", "", probe="independent")
    assert observed == [("test_visible.py", False, False), ("test_probe.py", True, False),
                        ("test_more.py::Tests", False, True)]


def test_malformed_outputs_and_truncated_diagnosis():
    rows = list(matrix())
    rows[0].update(invalid="format", scores=None)
    rows[1].update(invalid="diagnosis", scores=None, calls=rows[1]["calls"][:1])
    totals = e.summarize(rows)["totals"]
    assert totals["paired"]["calls"] == 15 and totals["paired"]["invalid"] == 1
    assert totals["visible"]["calls"] == 10 and totals["visible"]["invalid"] == 1
    assert totals["direct"]["visible_failed"] == 1
    assert totals["direct"]["upstream_failed"] == 2
    # It still recovers both "one" attempts and ties paired at lower cost.
    assert totals["verified"]["passed"] and totals["verified"]["solved"] == 7
    rows[2]["scores"] = score()
    assert not e.summarize(rows)["totals"]["verified"]["passed"]


def test_followup_replaces_whole_block():
    rows = list(matrix())
    cutoff = len(rows) // 2
    first = dict(protocol="26c4846", rows=rows[:cutoff] + [
        dict(rows[cutoff], original="discarded"),
        dict(rows[cutoff + 1], calls=[{"error": "TimeoutError"}]),
    ])
    reverse = dict(protocol="f31f344", rows=rows[cutoff:])
    report = e.score_reports(first, reverse)
    assert report["followup_only"] and report["totals"] == e.summarize(rows)["totals"]
    with pytest.raises(ValueError):
        e.score_reports(first)
    with pytest.raises(ValueError):
        e.score_reports(first, dict(reverse, rows=reverse["rows"][1:]))
    with pytest.raises(ValueError):
        e.score_reports(dict(first, rows=rows), reverse)
