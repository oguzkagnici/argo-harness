"""Offline invariants for the preregistered comparisons. Never contact a provider."""
from collections import Counter
import json
from pathlib import Path

import pytest

from benchmarks import breaker_replay, continuity_eval as live

RESULTS = Path(__file__).resolve().parents[1] / "benchmarks/results"


def test_replay_and_accounting():
    report = breaker_replay.run()
    assert json.loads(json.dumps(report)) == json.loads((RESULTS / "breaker_replay_20261226.json").read_text())
    for row in report["records"]:
        assert sum(row[k] for k in ("failed", "succeeded", "spared", "skipped_healthy")) == 180 // row["cadence"]
    assert not report["scores"]["0/0"]["spared"]


def test_saved_live_trials(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "local-fixture-only")
    cfg = live.config(tmp_path)
    cases = list(live.cases(cfg))
    report = json.loads((RESULTS / "continuity_20261226.json").read_text())
    records = report["records"]
    assert len(cases) == len(records) == 12
    assert set(Counter(r["kind"] for r in records).values()) == {3}
    chain = dict(live.choice(live.PRIMARY), prefer_for="review", fallback=live.choice(live.OTHER))
    for case, row in zip(cases, records, strict=True):
        assert all(row[k] == v for k, v in case.items())
        assert row["order"] == [live.ARMS[i] for i in live.ORDER[row["id"] % 4]]
        selected = live.managed_turn(cfg, chain, {}, row["task"]).provider.model
        assert row[row["route"]]["calls"][0]["model"] == selected
        for name in live.ARMS:
            arm = row[name]
            calls = arm["calls"]
            assert sum(c["limit"] for c in calls) <= 768
            assert sum(c.get("usage", {}).get("total", 0) for c in calls) == arm["tokens"]
            valid = all(live.successful(c) for c in calls) and arm["tokens"] <= 2048
            assert valid == arm["valid"]
            assert arm["correct"] == (valid and calls[-1]["answer"] == row["expected"])
    assert live.score(records) == report["scores"]


async def test_approval_target_never_substituted():
    pytest.importorskip("playwright.async_api")
    from benchmarks.sidebar_navigation import run

    result = await run(["working"])
    assert len(result["rows"]) == 10
    for row in result["rows"]:
        assert row["passed"], row
        if row["entry"] == "sidebar":
            assert row["activations"] == 1
