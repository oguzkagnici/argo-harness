from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import pytest

from benchmarks.long_review import ARMS, CASES, D, Q, bounded, cells, plan, summarize


def test_requirement_retention_and_opposite_contracts():
    design = list(cells())
    assert len(design) == 54
    assert Counter(c["arm"] for c in design if c["retained"]) == {"prefix": 6, "full": 18, "bounded": 14}
    for name, _, _, _, _, rules in CASES:
        for position in ("early", "middle", "late"):
            for arm in ARMS:
                pair = [c for c in design if (c["case"], c["position"], c["arm"]) == (name, position, arm)]
                assert {c["truth"] for c in pair} == {"PASS", "FAIL"}
                left, right = pair
                assert (left["key"] != right["key"]) == left["retained"] == right["retained"]
                assert left["prompt"].split("Diff:\n")[1] == right["prompt"].split("Diff:\n")[1]
                for cell in pair:
                    context = cell["prompt"].split("Assignment:\n")[1].split("\nDiff:")[0]
                    if arm == "full":
                        assert len(context) > 1800
                        start, = [context.index(r) for r, _ in rules if r in context]
                        fraction = start / len(context)
                        assert {"early": fraction < .1, "middle": .4 < fraction < .6,
                                "late": fraction > .9}[position]
                    else:
                        assert len(context) <= 800


def test_bounded_selection_and_dispatch():
    assert bounded("short") == "short"
    long = "intro\n" + "x" * 900
    assert bounded(long + "\nDo this.") == long[:800]
    assert bounded(long + "\nIt must fit.") == "intro\nIt must fit."
    assert bounded(long + "\nMust " + "z" * 900) == long[:800]
    requests = list(plan())
    assert len(set(requests)) == len(requests) == 62
    for key, _, prompt in requests:
        assert key == sha256(prompt.encode()).hexdigest()
    assert Counter(model for _, model, _ in requests) == {D: 31, Q: 31}


def test_pairing_and_failures():
    truth = {c["key"]: c["truth"] for c in cells()}
    rows = [dict(key=k, model=m, status=truth[k], seconds=2, usage=dict(prompt_tokens=100, completion_tokens=4))
            for k, m, _ in plan()]
    result = summarize(rows)
    assert result["advance"] == "full"
    for model in (D, Q):
        assert [result["scores"][model][arm]["pairs"] for arm in ARMS] == [3, 9, 7]
    for bad in (rows[:-1], rows + rows[:1]):
        with pytest.raises(ValueError):
            summarize(bad)
    rows[0].update(status="timeout", usage=None)
    result = summarize(rows)
    assert result["advance"] is None and result["estimated_cr"] is None


def test_recorded_long_review():
    path = Path(__file__).resolve().parents[1] / "benchmarks/results/long_review_20261228.json"
    data = json.loads(path.read_text())
    assert data["protocol"] == "f8e5b9d"
    assert [(r["key"], r["model"]) for r in data["rows"]] == [(k, m) for k, m, _ in plan()]
    result = summarize(data["rows"])
    assert result["unique"] == 62 and result["advance"] == "full"
    assert result["estimated_cr"] == pytest.approx(.025723206)
    assert [result["scores"][D][arm]["correct"] for arm in ARMS] == [10, 12, 15]
    assert [result["scores"][Q][arm]["correct"] for arm in ARMS] == [12, 16, 16]


async def test_real_worktree_receives_longer_assignment():
    from benchmarks.review_transfer import run
    path = Path(__file__).resolve().parents[1] / "benchmarks/results/review_transfer_20261228.json"
    baseline = json.loads(path.read_text())
    actual = await run()
    assert actual == baseline["candidate"]
    for key, row in actual.items():
        assert row["tools"] == baseline["base"][key]["tools"]
        assert row["sent"] == min(2048, row["original"])
        assert row["retained"] == (key != "overflow")
