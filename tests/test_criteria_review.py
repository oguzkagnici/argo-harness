from benchmarks.criteria_review import cases, fixture, summarize


def test_review_pairs_share_diff_and_hide_final_instruction(tmp_path):
    trials = list(cases())
    assert len(trials) == 6
    for i, (name, old, fn, arg, witness, task, final, truth) in enumerate(trials):
        repo = tmp_path / str(i)
        files = fixture(repo, name, old, fn, arg, witness)
        assert final not in task[:2048] and final in task
        assert (repo / "helper.py").read_text().startswith(f"def {name}(")
        if i % 2:
            assert truth != trials[i-1][-1]
            assert all((repo / path).read_bytes() == (tmp_path / str(i-1) / path).read_bytes() for path in files)


def test_review_gate_includes_selection_and_requires_complete_pairs():
    rows = []
    for *_, truth in cases():
        rows.append(dict(arm="prefix", truth=truth, passed=True, valid=True, calls=[[100, 10]]))
        rows.append(dict(arm="selected", truth=truth, passed=truth, valid=True, exact=True,
                         calls=[[20, 5], [100, 10]]))
    assert summarize(rows)["advance"]
    assert not summarize(rows[:-1])["advance"]
    rows[-1]["exact"] = False
    assert not summarize(rows)["advance"]
    rows[-1]["exact"] = True
    rows[-1]["calls"][0] = [10000, 5]
    assert not summarize(rows)["advance"]


async def test_step_limit_summary_cannot_consume_next_review_budget():
    import pytest
    from benchmarks.criteria_review import Meter

    meter = Meter(None, recovery=True)
    meter.calls = [[50, 10], [120, 50], [150, 30]]
    meter.review_start = 1
    with pytest.raises(RuntimeError, match="two calls"):
        await meter.chat([])
    assert meter.summary_requested and len(meter.calls) == 3
