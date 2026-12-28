"""Offline checks of reviewer labels, exposure, balance and decision rules."""
from collections import Counter
import json
from pathlib import Path

import pytest

from benchmarks.reviewer_context import ARMS, D, Q, TASKS, advance, prompts, schedule, summarize


def test_context_is_nested_and_truth_is_independent():
    for task in TASKS:
        for candidate in task.candidates:
            label, (diff, contract, tests, results) = prompts(task, candidate)
            assert diff in contract and contract in tests and tests in results
            assert task.contract not in diff and task.contract in contract
            assert candidate.__name__ not in diff and "# BUG" not in diff
            assert "assert " not in contract and "Actual returns" not in tests
            assert all(f"assert {task.name}({x!r}) == {y!r}" in tests for x, y in task.visible)
            assert all(f"assert {task.name}({x!r})" not in results for x, _ in task.private)
            outputs = [candidate(x) for x, _ in task.visible]
            assert results.endswith(repr(outputs))
            assert (outputs != [y for _, y in task.visible]) == (task.visible_fault and label == "FAIL")
            assert (label == "PASS") == all(candidate(x) == y for x, y in task.private)


def test_counterbalanced_review_schedule():
    plan = list(schedule())
    assert len(plan) == 64
    for start in range(0, 64, 16):
        block = plan[start:start+16]
        assert len({(name, pos, model) for name, pos, _, _, model, _ in block}) == 16
        assert len(Counter((arm, label, model) for _, _, label, arm, model, _ in block)) == 16
        assert Counter(item[4] for item in block[::2]) == {D: 4, Q: 4}
        for first, second in zip(block[::2], block[1::2]):
            assert first[:4] == second[:4] and first[-1] == second[-1]


def synthetic():
    return [dict(task=name, candidate=pos, truth=truth, arm=arm, model=model,
                 seconds=1, usage=dict(prompt_tokens=100, completion_tokens=6),
                 status="PASS" if arm == "diff" else truth)
            for name, pos, truth, arm, model, _ in schedule()]


def test_incomplete_and_duplicate_observations():
    rows = synthetic()
    for bad in (rows[:-1], rows[:-1] + rows[:1], rows[1:] + [dict(rows[0], truth="FAIL")]):
        with pytest.raises(ValueError):
            summarize(bad)


def test_review_gate_and_failure_accounting():
    rows = synthetic()
    scores = summarize(rows)
    assert scores[D]["diff"]["false_approvals"] == 4
    assert scores[Q]["contract"]["wins"] == 4
    assert scores[D]["tests"]["hidden_rejections"] == 2
    assert advance(scores) == "contract"
    next(r for r in rows if r["arm"] == "contract")["usage"]["completion_tokens"] = 2000
    assert advance(summarize(rows)) == "tests"
    rows[0].update(status="timeout", usage=None)
    rows[1].update(status="invalid")
    scores = summarize(rows)
    assert scores[D]["diff"]["errors"] == scores[Q]["diff"]["invalid"] == 1
    assert scores[D]["diff"]["estimated_cr"] is None
    assert advance(scores) is None


def test_published_review_results():
    path = Path(__file__).resolve().parents[1] / "benchmarks/results/reviewer_context_20261228.json"
    data = json.loads(path.read_text())
    rows = data["rows"]
    assert data["protocol"] == "ffd86e2"
    assert [(r["task"], r["candidate"], r["truth"], r["arm"], r["model"]) for r in rows] == [
        cell[:5] for cell in schedule()]
    scores = summarize(rows)
    assert advance(scores) == "contract"
    assert [scores[D][arm]["correct"] for arm in ARMS] == [4, 8, 7, 8]
    assert [scores[Q][arm]["correct"] for arm in ARMS] == [5, 8, 8, 8]
    assert scores[D]["tests"]["invalid"] == 1
    assert sum(cell["estimated_cr"] for model in scores.values() for cell in model.values()) == pytest.approx(.011668176)
