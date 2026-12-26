"""Rescore published synthetic runs without contacting any providers."""
import json
from pathlib import Path

from benchmarks import captain_pairs as captain, fallback_bursts, supervisor_pairs as supervisor

RESULTS = Path(__file__).resolve().parents[1] / "benchmarks/results"


def saved(name):
    return json.loads((RESULTS / f"{name}_20261226.json").read_text())


def test_captain_pairs():
    report = saved("captain_pairs")
    for row, (logs, expected) in zip(report["rows"], captain.fixtures(), strict=True):
        assert (row["logs"], row["expected"]) == (logs, expected)
        plan = row["planner"]
        assert len(row["arms"]) == (2 if plan["valid"] else 0)
        for arm in row["arms"]:
            calls = arm["calls"]
            assert arm["tokens"] == plan["tokens"] + sum(c["tokens"] for c in calls.values())
            assert arm["ms"] >= plan["ms"]
            assert arm["correct"] == (arm["valid"] and [calls[t]["answer"] for t in captain.TASKS] == expected)
    assert captain.score(report["rows"]) == report["scores"]
    assert not captain.score(report["rows"][:2])["passes"]


def test_supervisor_pairs(tmp_path):
    report = saved("supervisor_pairs")
    for row, case in zip(report["rows"], supervisor.cases(supervisor.config(tmp_path), seed=362), strict=True):
        assert all(row[k] == v for k, v in case.items())
        for name in supervisor.ARMS:
            arm = row[name]
            calls = arm["calls"]
            assert 1 <= len(calls) <= 2
            assert arm["tokens"] == sum(c.get("tokens", c.get("usage", {}).get("total", 0)) for c in calls)
            assert arm["correct"] == (arm["valid"] and calls[-1]["answer"] == case["expected"])
        if row["quote"]["verified"]:
            assert row["quote"]["calls"][0]["answer"] in case["evidence"].splitlines()
    assert supervisor.score(report["rows"]) == report["scores"]
    holdout = saved("supervisor_limit")["rows"]
    assert len(holdout) == 4
    for row in holdout:
        for name in ("original", "explicit"):
            arm = row[name]
            calls = arm["calls"]
            assert arm["tokens"] == sum(c["tokens"] for c in calls)
            assert arm["queried"] == (len(calls) == 2)
            if calls[0].get("tool_count", 0) > 1:
                assert not arm["queried"] and not arm["valid"]
            assert arm["correct"] == (arm["valid"] and calls[-1]["answer"] == row["expected"])


async def test_fallback_bursts():
    report = await fallback_bursts.run()
    assert report == saved("fallback_bursts")
    for row in report["rows"]:
        first, limited, recovery, resumed = row["bursts"]
        assert resumed == dict(second=32, primary=4, alternate=0, success=4)
        if row["status"] in (200, 401) or not row["fallback"]:
            assert row["alternate"] == 0
        if row["status"] == 503:
            assert first["alternate"] == 0 and limited["primary"] == 0
            assert recovery["primary"] == 1
        if row["status"] == 429:
            assert limited["primary"] == 0
            assert row["success"] == (16 if row["fallback"] else 8)
    for row in report["followup"]:
        assert row["bursts"][2]["primary"] == (1 if row["probe"] else 4)
        if row["fallback"]:
            assert row["success"] == 16
        elif row["repeated"]:
            assert row["success"] == 0
        else:
            assert row["success"] == (5 if row["probe"] else 8)
