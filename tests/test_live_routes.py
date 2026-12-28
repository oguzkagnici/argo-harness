"""Offline regression checks for the Evren paired replay."""
import json
from pathlib import Path

import pytest

from argo.core.types import Message, ToolCall
from benchmarks.live_routes import D, Q, grade, price, summarize


def test_live_route_grading():
    for text in ("PASS", "VERDICT: PASS or FAIL", "VERDICT: PASS\nVERDICT: FAIL", ""):
        assert grade(Message("assistant", text), "PASS") == "invalid"
    assert grade(Message("assistant", " verdict: fail "), "FAIL") == "FAIL"
    expected = [dict(name="list", arguments={}), dict(name="read", arguments={"key": "x"})]
    first = ToolCall("a", "list", "{}")
    extra = ToolCall("b", "other", "{}")
    for calls, status in (([], "mismatch"), ([first], "match"), ([first, extra], "mismatch")):
        assert grade(Message("assistant", tool_calls=calls), expected) == status


def test_paired_policy_costs_and_failures():
    rows = [dict(case=str(i), model=model, correct=model == D, preferred=D if i < 4 else Q,
                 estimated_cr=price(model, 8000, 512))
            for i in range(8) for model in (D, Q)]
    result = summarize(rows)
    assert result["preference"]["correct"] == 4
    assert result[Q]["estimated_cr"] < result["preference"]["estimated_cr"] < result[D]["estimated_cr"] < .1
    rows[0].update(correct=False, estimated_cr=None)
    result = summarize(rows)
    assert result["preference"]["correct"] == 3
    assert result[D]["estimated_cr"] is None and result["preference"]["unknown_usage"] == 1
    with pytest.raises(ValueError):
        summarize(rows[:-1] + [rows[0]])


def test_recorded_policy_scores():
    path = Path(__file__).resolve().parents[1] / "benchmarks/results/live_routes_20261228.json"
    data = json.loads(path.read_text())
    for row in data["rows"]:
        assert row["preferred"] == (D if row["case"].startswith("multi_turn") else Q)
        if row["estimated_cr"] is not None:
            usage = row["usage"]
            assert row["estimated_cr"] == price(row["model"], usage["prompt_tokens"], usage["completion_tokens"])
    assert summarize(data["rows"]) == data["summary"]


def test_cache_control(tmp_path):
    from benchmarks.live_routes import cache_control
    (case, messages, tools, expected), = cache_control(tmp_path)
    assert (case, tools, expected) == ("cache_bad", None, "FAIL")
    assert "test_hidden" not in messages[0].content
    results = Path(__file__).resolve().parents[1] / "benchmarks/results"
    primary = json.loads((results / "live_routes_20261228.json").read_text())["rows"]
    control = json.loads((results / "live_routes_cache_20261228.json").read_text())["rows"]
    assert [row["model"] for row in control] == [Q, D]
    assert all(row["case"] == case and row["status"] == "PASS" and not row["correct"] for row in control)
    replay = summarize([row for row in primary if row["case"] != case] + control)
    assert all(score["review"] == 2 for score in replay.values())
