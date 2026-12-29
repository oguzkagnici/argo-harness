import pytest

from benchmarks.edit_transfer import ARMS, CASES, D, Q, attempt, summarize


async def test_diagnosis_and_application_budget():
    calls = []

    async def send(model, prompt, limit):
        calls.append((model, limit))
        if model == D:
            return {}, {"diagnosis": "Replace the constant"}
        assert "Replace the constant" in prompt
        return {}, [dict(method="help", old_text="1", new_text="2")]

    context = dict(file="example", request="Change", visible="check", code="return 1")
    result = await attempt("help", "paired", context, lambda s: s == "return 2", send)
    assert calls == [(D, 300), (Q, 900)] and result["scores"]

    async def invalid(model, prompt, limit):
        assert model == D
        return {}, None

    result = await attempt("help", "paired", context, None, invalid)
    assert result["invalid"] == "diagnosis" and len(result["calls"]) == 1


def test_transfer_gates():
    rows = []
    for reverse in (False, True):
        for name in CASES:
            for arm in reversed(ARMS) if reverse else ARMS:
                models = {"rewrite": [D], "targeted": [D], "qwen": [Q], "paired": [D, Q]}[arm]
                calls = [dict(model=m, estimated_cr=.001, prompt=100, completion=50) for m in models]
                passed = arm == "paired" or (name == "help" and arm != "rewrite")
                rows.append(dict(case=name, reverse=reverse, arm=arm, original=name, calls=calls,
                                 invalid=None, scores=dict(visible=True, combined=passed)))
    report = summarize(rows)
    assert report["targeting"] and report["pairing"]
    assert report["totals"]["paired"]["tokens"] == 1200
    # Combined failures that passed the visible test must not trigger more calls.
    assert report["exploratory"]["targeted"]["calls"] == 4
    rows[-2]["scores"]["visible"] = False
    assert summarize(rows)["exploratory"]["targeted"] == dict(solved=3, calls=6, estimated_cr=.006)
    rows[-4]["scores"]["combined"] = False
    assert not summarize(rows)["pairing"]
    rows[-3]["scores"]["combined"] = True
    assert not summarize(rows)["pairing"]
    with pytest.raises(ValueError):
        summarize(rows[:-1])
    rows[0]["original"] = "changed"
    with pytest.raises(ValueError):
        summarize(rows)
