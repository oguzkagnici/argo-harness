import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from benchmarks import paired_repair as repair
from benchmarks import shared_review
from benchmarks.strategy_replay import compare, select


def test_proposal_scope():
    path = "app/store.py"
    assert repair.proposal({path: "pass"}, [path])
    for value in (None, [], {path: ""}, {path: "pass", "tests/test.py": "pass"}, {"../bad": "pass"}):
        assert repair.proposal(value, [path]) is None


def test_policy_admission():
    assert select(False, 2, 9000, .020) == "parallel"
    assert select(True, 2, 9000, .020) == "single"
    assert select(False, 1, 9000, .020) == "single"
    assert select(False, 2, 9000, .020, daily_accounting=True) == "single"
    for args in ((0, 9000, .020), (2, 8999, .020), (2, 9000, .019)):
        assert select(False, *args) is None


def test_shared_cost_and_hidden_failure(monkeypatch):
    monkeypatch.setattr(repair, "grade", lambda *_: {"visible": True, "combined": False})
    calls = [dict(prompt=100, completion=50, ms=t, estimated_cr=.001) for t in (10, 20, 30)]
    result = repair.evaluate({}, {}, {"a": "pass"}, calls)
    assert result["ms"] == 50 and result["tokens"] == 450 and result["estimated_cr"] == .003
    assert result["visible"] and not result["resolved"]
    calls[0]["estimated_cr"] = .02
    assert not repair.evaluate({}, {}, {"a": "pass"}, calls)["valid"]


def test_policy_replay():
    with pytest.raises(ValueError):
        compare([])
    rows = []
    for group in repair.GROUPS:
        coupled = group == ("ledger",)
        arms = {name: dict(valid=True, resolved=(name == "single") == coupled,
                           estimated_cr=.001, tokens=12, ms=5)
                for name in ("single", "parallel", "supervised")}
        rows.append(dict(case="+".join(group), coupled=coupled, arms=arms))
    report = compare(rows)
    assert report["pilot_gate"] and report["totals"]["adaptive"]["resolved"] == 4
    rows[0]["arms"]["parallel"]["estimated_cr"] = .002
    assert not compare(rows)["pilot_gate"]
    rows[0]["arms"]["parallel"]["valid"] = False
    with pytest.raises(ValueError):
        compare(rows)


async def test_shared_proposals(monkeypatch):
    monkeypatch.setattr(shared_review.asyncio, "sleep", AsyncMock())
    reply = SimpleNamespace(message=SimpleNamespace(content=json.dumps([17, 31, 48])),
                            usage=SimpleNamespace(prompt_tokens=55, completion_tokens=8), finish_reason="stop")
    client = SimpleNamespace(chat=AsyncMock(return_value=reply))
    rows = []
    await shared_review.reviews(client, rows.append)
    assert len(rows) == 6 and sum(r["correct"] for r in rows) == 2
    for i in range(3):
        assert sorted(r["baseline"] for r in rows if r["case"] == i) == [False, True]


async def test_repair_review_sees_both_workers(monkeypatch):
    group = repair.GROUPS[0]
    files, hidden, fixes = repair.fixture(group)
    monkeypatch.setattr(repair, "GROUPS", [group])
    monkeypatch.setattr(repair, "check", lambda: None)
    monkeypatch.setattr(repair.asyncio, "sleep", AsyncMock())
    prompts = []

    async def reply(client, prompt, limit):
        prompts.append(prompt)
        assert not any(test in prompt for test in hidden.values())
        patch = fixes if limit != 600 else {p: s for p, s in fixes.items() if prompt.endswith(p)}
        return dict(prompt=100, completion=10, ms=10, estimated_cr=.001), patch

    def grade(given, tests, patch):
        assert given == files and tests == hidden and patch == fixes
        return dict(visible=True, combined=True)

    monkeypatch.setattr(repair, "ask", reply)
    monkeypatch.setattr(repair, "grade", grade)
    saved = []
    await repair.repair(None, saved.append)
    assert len(prompts) == 4
    assert json.dumps(dict(sorted(fixes.items()))) in prompts[-1]
    assert saved[0]["arms"]["supervised"]["tokens"] == 330
