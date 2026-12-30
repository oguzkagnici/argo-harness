import pytest

from benchmarks import paired_helpers as b


def report(reminder=False):
    arm = "reminder" if reminder else "baseline"
    rows = []
    for case in (b.CASES[::-1] if reminder else b.CASES):
        calls = [dict(prompt=100, completion=20, estimated_cr=b.tr.price(b.tr.D, 100, 20),
                      ms=10, reminder=reminder and i in (3, 4)) for i in range(1, 6)]
        actions = [dict(tool="read_file", file=key, step=1, error=False) for key in b.FILES]
        actions.append(dict(tool="edit_file", file=b.CALLER, step=2, error=False))
        actions.append(dict(tool="check_example", code=0, step=4, error=False))
        changed = [b.CALLER]
        if case.coupled and reminder:
            actions.insert(3, dict(tool="edit_file", file=b.HELPER, step=3, error=False))
            changed.append(b.HELPER)
        rows.append(dict(case=case.symbol, arm=arm, task=b.tr.digest(case.pair.prompt()),
                         model=b.tr.D, stop="max_iterations", hints=[], calls=calls, actions=actions,
                         changed=changed, codes=dict(visible=0, hidden=int(case.coupled and not reminder))))
    return dict(protocol=b.PROTOCOL, arm=arm, rows=rows)


def test_only_helper_changes_within_each_pair():
    for pair in (b.PORT, b.BIN):
        single, coupled = pair.files(False), pair.files(True)
        assert single[b.CALLER] == coupled[b.CALLER]
        assert single[b.HELPER] != coupled[b.HELPER]
        assert "return validate" in single[b.CALLER].splitlines()[4]
        for files in (single, coupled):
            assert "raise ValueError" in files[b.HELPER].splitlines()[2]


def test_hidden_partial_counts_and_headroom():
    base = b.summarize(report())
    assert base["totals"]["solved"] == 2 and base["totals"]["visible"] == 4
    assert base["headroom"] and base["totals"]["verified"] == 4
    result = b.compare(base, b.summarize(report(True)))
    assert result["advance"]
    perfect = report()
    for row in perfect["rows"]:
        row["codes"]["hidden"] = 0
    with pytest.raises(ValueError, match="eligible"):
        b.compare(b.summarize(perfect), b.summarize(report(True)))


def test_same_turn_read_does_not_inform_edit():
    data = report(True)
    row = data["rows"][0]
    row["actions"][1]["step"] = 2
    row["changed"].append(b.HELPER)
    score = b.summarize(data)
    assert score["totals"]["early"] == score["totals"]["unnecessary"] == 1
    assert not b.compare(b.summarize(report()), score)["advance"]


def test_inconclusive_or_unpaired_runs_block_followup():
    for change in (dict(task="other"), dict(codes=dict(visible=0, hidden=-1)), dict(error="timeout")):
        data = report()
        data["rows"][0].update(change)
        with pytest.raises(ValueError):
            b.summarize(data)
    data = report()
    data["rows"].reverse()
    with pytest.raises(ValueError, match="order"):
        b.summarize(data)


def test_check_excludes_hidden_suite_from_visible(monkeypatch):
    def fake(files, tests, source, *, generated):
        assert source is None
        assert "test_contract" not in generated and "test_delegation" not in generated
        assert b.PORT.example in generated
        return {"generated": 1}

    monkeypatch.setattr(b.tr, "grade", fake)
    assert b.check(b.PORT.files(True), b.PORT) == 1


def test_rate_limit_preserves_partial_block_and_stops(monkeypatch, tmp_path):
    import asyncio
    import json

    seen = []

    async def limited(root, case, arm):
        seen.append(case.symbol)
        return dict(case=case.symbol, arm=arm, error="LLMError", http_status=429, calls=[])

    monkeypatch.setattr(b, "attempt", limited)
    path = tmp_path / "limited.json"
    asyncio.run(b.live(path))
    assert seen == ["port_single"]
    data = json.loads(path.read_text())
    assert data["rows"][0]["http_status"] == 429
    with pytest.raises(ValueError, match="Incomplete"):
        b.summarize(data)
