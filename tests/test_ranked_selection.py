
import pytest

from benchmarks import ranked_selection as b


def test_exclude_only_verified_module():
    for stale in (None, ["C", 9, 92], ["B", 11, 89], ["A", 13, 1]):
        assert "Exclude" not in b.prompt(0, "peer", 1, stale)
    assert "Exclude module A" in b.prompt(0, "peer", 1, ["A", 13, 81])
    assert "Exclude" not in b.prompt(0, "ranked", 1, ["A", 13, 81])
    assert b.parse('[["A",true,81]]', 1) is None
    assert b.parse('[["A",13,81,"extra"]]', 1) is None
    assert b.parse('[["A",13,81]]', 2) is None


def test_exact_coverage_and_order_are_separate():
    for i, keys in enumerate(("AB", "CD", "DB")):
        first, second = b.active(i)[:2]
        assert first[0] + second[0] == keys
        assert b.evaluate(i, [second, first]) == dict(exact=True, ordered=False, invalid=0, duplicate=False)
        assert b.evaluate(i, [first, first])["duplicate"]
    assert b.evaluate(0, [["C", 9, 92], None])["invalid"] == 2


def test_expansion_requires_complete_and_cost_matched_gain():
    data = dict(model=b.s.D, protocol="a4300bd", rows=[])
    for i, arm in b.ORDER:
        top = b.active(i)[:2]
        if not i and arm != "ranked":
            top[1] = top[0]
        groups = [top] if arm == "single" else [[r] for r in top]
        calls = [dict(prompt=100*len(g), completion=10*len(g), reports=g) for g in groups]
        data["rows"].append(dict(case=i, arm=arm, calls=calls))
    assert b.score(data)["advance"] == ["ranked"]
    data["rows"][1]["calls"][0]["prompt"] = 500
    assert not b.score(data)["advance"]
    data["rows"][-1]["calls"].clear()
    with pytest.raises(ValueError):
        b.score(data)


async def test_worker_map():
    pytest.importorskip("playwright.async_api")
    from benchmarks.worker_map import run

    results = await run()
    assert len(results) == 4
    assert all(r["links"] == 6 and r["updated"] and not r["posts"] for r in results)


def test_historical_overlap_is_separate_from_live_grade():
    import json
    from pathlib import Path

    path = Path(b.__file__).parent / "results/ranked_selection_20261230.json"
    data = json.loads(path.read_text())
    rows = b.historical_overlap(data)
    assert all(r["selected"] and not r["in_current_top_two"] for r in rows)
    assert sum(r["current_value"] for r in rows) == 8
    assert all(not t["exact"] for t in b.score(data)["totals"].values())
