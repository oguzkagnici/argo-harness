import json
from unittest.mock import AsyncMock

import pytest

from benchmarks import click_repair as pilot
from benchmarks.click_score import summarize


def score(visible=True, combined=True):
    return dict(visible=visible, combined=combined)


def call(cost=.001):
    return dict(prompt=100, completion=100, estimated_cr=cost, format_ok=True)


@pytest.mark.parametrize("reverse", [True, False])
async def test_scope_and_visible_retry(monkeypatch, reverse):
    prompts = []

    async def ask(client, text, limit):
        prompts.append(text)
        keys = json.loads(text.split("Requested keys: ")[1].splitlines()[0])
        value = "second" if "previous answer" in text else "first"
        return call(), {k: value for k in keys}

    monkeypatch.setattr(pilot, "ask", ask)
    monkeypatch.setattr(pilot.asyncio, "sleep", AsyncMock())
    fixtures = {"help": ({"code": "alpha"}, lambda answer: score(answer == "second", answer == "second")),
                "sentinel": ({"code": "beta"}, lambda answer: score(True, False))}
    row = await pilot.trial(None, fixtures, pilot.PAIRS[0], reverse)
    assert len(prompts) == 6
    assert sum("alpha" in p and "beta" in p for p in prompts) == 3
    retry, = [p for p in prompts if "previous answer" in p]
    assert "alpha" in retry and "beta" not in retry and "first" in retry
    assert [c["key"] for c in row["calls"]["retry"]] == ["help"]
    assert not row["scores"]["single"]["help"]["visible"]
    assert row["scores"]["conditional"] == {"help": score(), "sentinel": score(True, False)}


async def test_invalid_single_never_retried(monkeypatch):
    monkeypatch.setattr(pilot, "ask", AsyncMock(return_value=(call(), {"wrong": "pass"})))
    monkeypatch.setattr(pilot.asyncio, "sleep", AsyncMock())
    row = await pilot.trial(None, {k: ({}, None) for k in pilot.PAIRS[0]}, pilot.PAIRS[0], False)
    assert not row["calls"]["retry"] and not row["calls"]["single"][0]["format_ok"]
    assert row["scores"]["single"] == {"help": None, "sentinel": None}


def test_gate_tracks_corresponding_issues():
    rows = []
    for reverse in (False, True):
        for pair in pilot.PAIRS:
            scores = {a: {k: score() for k in pair} for a in ("single", "conditional", "full", "scoped")}
            calls = dict(single=[call()], full=[call(), call()], scoped=[call(.0006), call(.0006)], retry=[])
            rows.append(dict(case="+".join(pair), reverse=reverse, scores=scores, calls=calls))
    with pytest.raises(ValueError):
        summarize(rows[:-1])
    assert summarize(rows)["scoped_gate"] and not summarize(rows)["conditional_gate"]
    rows[0]["scores"]["full"]["help"] = None
    rows[2]["scores"]["scoped"]["help"] = None
    assert not summarize(rows)["scoped_gate"]
    rows[0]["scores"]["single"]["help"] = score(False, False)
    with pytest.raises(ValueError):
        summarize(rows)
    rows[0]["calls"]["retry"].append(dict(call(.0009), key="help"))
    assert summarize(rows)["conditional_gate"]
    rows[0]["calls"]["retry"][0]["estimated_cr"] = .002
    assert not summarize(rows)["conditional_gate"]
