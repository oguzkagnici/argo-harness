import asyncio

import pytest

from benchmarks import generated_checks as g
from benchmarks import iter_context


def matrix():
    def call(model, cost=1):
        return dict(model=model, prompt=100, completion=10, estimated_cr=cost)

    rows = []
    for i, name in enumerate(g.TASKS):
        repairs = []
        for arm in g.ARMS[::-1] if i % 2 else g.ARMS:
            miss = int(not i and arm == "paired")
            calls = [call(g.D)] + ([call(g.Q)] if arm == "paired" else [])
            codes = dict(visible=0, probe=miss, upstream=miss)
            repairs.append(dict(case=name, arm=arm, original=name, calls=calls, invalid=None,
                                scores=dict(codes=codes, generated=[miss, miss])))
        rows.append(dict(case=name, call=call(g.Q), controls=[[1, 1], [1, 1], [0, 0]],
                         digest="test", repairs=repairs))
    return dict(protocol=g.PROTOCOL, rows=rows)


def test_accounting_and_gate():
    report = matrix()
    summary = g.summarize(report)
    assert summary["passed"] and summary["cost_ratio"] == pytest.approx(1/3)
    assert summary["outcomes"]["detected"] == 1
    assert summary["outcomes"]["upstream_pass"] == 7
    report["rows"][0]["call"]["estimated_cr"] = 2
    assert not g.summarize(report)["passed"]


@pytest.mark.parametrize("pair", [[1, 1], [0, 1], [5, 5], [-1, -1], None])
def test_gold_or_repair_alarm_blocks_promotion(pair):
    report = matrix()
    row = report["rows"][0]
    row["controls"][2] = pair
    assert not g.summarize(report)["passed"]
    row["controls"][2] = [0, 0]
    row["repairs"][0]["scores"]["generated"] = pair
    assert not g.summarize(report)["passed"]


def test_no_observed_miss_and_incomplete_run():
    report = matrix()
    repair = report["rows"][0]["repairs"][1]
    repair.update(invalid="diagnosis", scores=None, calls=repair["calls"][:1])
    summary = g.summarize(report)
    assert summary["outcomes"]["invalid"] == 1 and not summary["passed"]
    assert summary["totals"]["paired"]["calls"] == 7
    repair["calls"][0]["error"] = "timeout"
    with pytest.raises(ValueError):
        g.summarize(report)
    report["rows"].pop()
    with pytest.raises(ValueError):
        g.summarize(report)


def test_generation_prompt_and_stop_on_error():
    context = dict(code="parent", request="bug", visible="PRIVATE", file="SECRET")
    seen = []

    async def send(model, prompt, limit):
        assert model == g.Q and limit == 800
        assert "PRIVATE" not in prompt and "SECRET" not in prompt
        assert "parent" in prompt and "bug" in prompt
        return dict(error="timeout"), None

    asyncio.run(g.run({"one": (context, None, [])}, send, seen.append))
    assert seen[0][0]["repairs"] == []


def test_module_filter():
    for value in (None, {}, {"tests": 1}, {"tests": "invalid!"}, {"tests": "def test_x(): pass"}):
        assert g.module(value) is None
    source = "def test_x(): assert 2 + 2 == 4"
    assert g.module({"tests": source}) == source


def test_isolated_generated_stage(monkeypatch):
    def wrap(cfg, cmd, path, **kwargs):
        assert kwargs["readonly_bwrap"]
        assert sorted(p.name for p in path.glob("*.py")) == ["test_generated.py"]
        assert cmd[-1] == "test_generated.py"
        return cmd

    monkeypatch.setattr(iter_context, "_wrap_command", wrap)
    monkeypatch.setattr(iter_context.subprocess, "run", lambda *a, **kw: type("Done", (), {"returncode": 5}))
    files = {"test_visible.py": "visible", "test_more.py": "hidden"}
    assert iter_context.grade(files, "Tests", "", generated="tests") == {"generated": 5}


def test_missing_module_does_not_count_as_a_check():
    report = matrix()
    row = report["rows"][0]
    row.update(controls=None, digest=None)
    for r in row["repairs"]:
        r["scores"]["generated"] = None
    summary = g.summarize(report)
    assert not summary["passed"] and summary["controls"]["stable"] == 3
    assert summary["outcomes"]["checked_pass"] == 6
    assert summary["outcomes"]["checked_fail"] == 0
    assert summary["outcomes"]["manual_detected"] == 1


def test_same_tests_frozen_before_either_repair(monkeypatch):
    events = []
    source = "def test_x(): assert True"

    async def send(model, prompt, limit):
        events.append("generate")
        return {}, {"tests": source}

    def evaluate(answer, *, generated=None):
        if generated is None:
            return {}
        assert generated == source
        events.append(answer)
        return [0, 0]

    async def attempt(name, arm, context, score, send, *, project):
        assert score(arm)["generated"] == [0, 0]
        return dict(calls=[], scores={}, invalid=None)

    monkeypatch.setattr(g, "attempt", attempt)
    inputs = (dict(code="parent", request="bug"), evaluate, ["parent", "partial", "gold"])
    asyncio.run(g.run({"one": inputs}, send, lambda rows: None))
    assert events == ["generate", "parent", "partial", "gold", "targeted", "paired"]


def test_single_check_cost_uses_recorded_repairs():
    report = matrix()
    report.update(protocol="d785bac")
    report["rows"].reverse()
    for row in report["rows"]:
        row["call"]["estimated_cr"] = .001
        row["repairs"] = []
    result = g.summarize(report)
    assert result["feasible"] and "passed" not in result
    report["rows"][0]["controls"][2] = [1, 1]
    assert not g.summarize(report)["feasible"]
    report["rows"][0]["call"]["completion"] = 301
    with pytest.raises(ValueError):
        g.summarize(report)


def test_single_body_is_wrapped_and_repairs_are_disabled():
    assert g.single_module({"body": "assert True"}) == g.check_source("assert True")
    assert g.single_module({"body": "pass"}) is None
    seen = []

    async def send(model, prompt, limit):
        assert limit == 300 and "PRIVATE" not in prompt
        return {}, {"body": "assert True"}

    def evaluate(answer, *, generated):
        seen.append(answer)
        return [1, 1]

    inputs = (dict(code="parent", request="bug", visible="PRIVATE"), evaluate, ["a", "b", "c"])
    asyncio.run(g.run({"one": inputs}, send, lambda rows: None, single=True))
    assert seen == ["a", "b", "c"]


def feedback_matrix():
    report = matrix()
    report["protocol"] = g.FEEDBACK
    report["rows"].reverse()
    for row in report["rows"]:
        row["call"]["estimated_cr"] = .001
        row["repairs"] = []
    first = report["rows"][0]
    first["controls"] = [[0, 0], [0, 0], [0, 0]]
    first["revision"] = dict(call=first["call"].copy(), digest="new", controls=[[1, 1], [1, 1], [0, 0]])
    return report


def test_revision_charged_even_if_invalid_or_over_budget():
    report = feedback_matrix()
    result = g.summarize(report)
    assert result["one_shot"]["generation"]["calls"] == 4
    assert result["one_shot"]["controls"]["parents"] == 3
    assert result["generation"]["calls"] == 5 and result["controls"]["parents"] == 4
    assert result["feasible"]
    revision = report["rows"][0]["revision"]
    revision["call"]["estimated_cr"] = .005
    assert not g.summarize(report)["feasible"]
    revision.update(digest=None, controls=None)
    revision["call"]["estimated_cr"] = .001
    result = g.summarize(report)
    assert not result["feasible"] and result["controls"]["stable"] == 3
    assert result["generation"]["calls"] == 5


def test_trigger_uses_only_stable_parent_pass():
    report = feedback_matrix()
    first = report["rows"][0]
    first["controls"][1:] = [[1, 1], [1, 1]]
    assert g.needs_revision(first)
    for pair in ([1, 1], [0, 1], [5, 5], [-1, -1]):
        first["controls"][0] = pair
        with pytest.raises(ValueError, match="untriggered"):
            g.summarize(report)
    first["controls"][0] = [0, 0]
    first.pop("revision")
    with pytest.raises(ValueError, match="Missing"):
        g.summarize(report)


def test_revision_receives_only_public_context_and_first_body():
    prompts = []

    async def send(model, prompt, limit):
        prompts.append(prompt)
        assert model == g.Q and limit == 300 and "PRIVATE" not in prompt
        return {}, {"body": "assert True" if len(prompts) == 1 else "assert False"}

    def evaluate(answer, *, generated):
        return [0, 0] if "True" in generated else [1, 1]

    context = dict(code="parent", request="bug", visible="PRIVATE")
    inputs = (context, evaluate, ["parent", "PRIVATE partial", "PRIVATE gold"])
    saved = []
    asyncio.run(g.run({"one": inputs}, send, lambda rows: saved.append(str(rows)), feedback=True))
    assert len(prompts) == 2 and "assert True" in prompts[1] and "passed twice" in prompts[1]
    assert "revision" in saved[-1] and "assert" not in saved[-1]
