from types import SimpleNamespace

import pytest

from benchmarks import trace_repair as tr


def report():
    rows = []
    for i, case in enumerate(tr.CASES):
        for arm in tr.ARMS[::-1] if i % 2 else tr.ARMS:
            treatment = case.trace != "absent" and arm == "hint"
            rows.append(dict(case=case.symbol, arm=arm, model=tr.D, hints=["definition"] if treatment else [],
                             task=str(treatment), actions=[dict(tool="read_file", target=True)],
                             calls=[dict(prompt=100, completion=50, estimated_cr=tr.price(tr.D, 100, 50), ms=1)],
                             codes=dict(visible=0, upstream=int(i == 0 and not treatment))))
    return dict(protocol=tr.PROTOCOL, rows=rows)


def test_matched_accounting_and_noise_control():
    data = report()
    result = tr.summarize(data)
    assert result["advance"] and result["gained"] == ["interleave_evenly"]
    assert result["groups"]["traced"]["hint"]["calls"] == 3
    assert result["groups"]["absent"]["baseline"]["solved"] == 1
    data["rows"][2]["actions"][0]["target"] = False
    assert not tr.summarize(data)["advance"]
    data["rows"][2]["actions"][0]["target"] = True
    data["rows"][2]["calls"] *= 2
    assert not tr.summarize(data)["advance"]


def test_unmatched_prompts_missing_usage_and_errors():
    data = report()
    data["rows"][-1]["task"] = "different"
    with pytest.raises(ValueError, match="pairing"):
        tr.summarize(data)
    data = report()
    data["rows"][0]["calls"][0]["prompt"] = 0
    with pytest.raises(ValueError, match="usage"):
        tr.summarize(data)
    data["rows"][0]["error"] = "timeout"
    with pytest.raises(ValueError, match="provider"):
        tr.summarize(data)
    data["rows"].pop()
    with pytest.raises(ValueError, match="Incomplete"):
        tr.summarize(data)


def test_hidden_failure_and_inconclusive_are_not_repairs():
    data = report()
    data["rows"][2]["codes"]["upstream"] = 1
    result = tr.summarize(data)
    assert not result["advance"] and result["lost"] == ["chunked"]
    data["rows"][2]["codes"]["upstream"] = -1
    assert tr.summarize(data)["groups"]["traced"]["hint"]["inconclusive"] == 1


def test_read_counter_caps_actual_window_and_matches_only_target_file(tmp_path):
    ctx = SimpleNamespace(resolve=lambda path: tmp_path / path)
    worker = SimpleNamespace(actions=[], span=(101, 120), cfg=SimpleNamespace(workspace=tmp_path))

    def handler(ctx, **kwargs):
        assert kwargs["limit"] == 100
        return SimpleNamespace(is_error=False)

    read = tr.Worker.track(worker, "read_file", handler)
    read(ctx, path=tr.SOURCE, offset=0, limit=500)
    read(ctx, path=tr.SOURCE, offset=1)
    read(ctx, path="more_itertools/recipes.py", offset=1)
    read(ctx, path=tr.SOURCE, offset=120)
    assert [a["target"] for a in worker.actions] == [False, True, False, False]


def test_prompt_only_adds_local_locations():
    case = tr.CASES[2]
    trace = '  File "more_itertools/more.py", line 102407, in __reversed__'
    base = tr.prompt(case, trace, [])
    hint = tr.prompt(case, trace, [dict(path=tr.SOURCE, line=2401, symbol="more.numeric_range.__reversed__",
                                       match="name-only")])
    assert hint.startswith(base) and trace in base and case.visible not in hint
    assert case.tests not in hint and "name-only" in hint


def test_repeat_requires_reversed_pair_and_scores_separately():
    data = report()
    data.update(protocol=tr.REPEAT, rows=data["rows"][2:4])
    with pytest.raises(ValueError, match="Invalid trial"):
        tr.summarize(data)
    data["rows"].reverse()
    result = tr.summarize(data)
    assert not result["repeated"] and "advance" not in result
    assert set(result["groups"]) == {"traced"}
    data["rows"][0]["codes"]["visible"] = 1
    assert tr.summarize(data)["repeated"]
