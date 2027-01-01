import json

import pytest

from benchmarks import blind_memory as memory
from benchmarks import current_evidence as evidence


def block(order, report):
    rows = [dict(case=i, arm=arm, prompt=105, completion=24, result=report(i, arm)) for i, arm in order]
    return dict(protocol=evidence.PROTOCOL, model=evidence.s.D, rows=rows)


def test_projection_keeps_source_order_conflicts_and_distinct_versions():
    records = [("A", 9, 7, False), ("A", 11, 3, False), ("A", 14, 8, True),
               ("A", 11, 2, False), ("B", 2, 4, True), ("C", 5, 1, False), ("A", 2, 99, False)]
    assert evidence.retain(records, 1) == [1, 3, 5]
    assert evidence.retain(records, 2) == [0, 1, 3, 5]
    with pytest.raises(ValueError):
        evidence.retain(records, 0)


def test_risk_strata_and_source_filter():
    for i in range(4):
        records = evidence.records(i)
        top = max((r for r in records if not r[-1]), key=lambda r: r[2])
        first, second = evidence.EXPECTED[i]
        if i % 2:
            assert top[0] == first[0]
        else:
            assert top[0] not in (first[0], second[0])
        assert len(evidence.current(i)) == 4
        assert evidence.prompt(i, "raw").splitlines()[0] == evidence.prompt(i, "current").splitlines()[0]
        assert all(line in evidence.prompt(i, "raw") for line in evidence.prompt(i, "current").splitlines())
        assert " void" not in "\n".join(evidence.prompt(i, "current").splitlines()[1:])


def test_selection_gate_counts_losses_and_incomplete_blocks():
    data = block(evidence.ORDER, lambda i, arm: evidence.EXPECTED[i])
    assert not evidence.score(data)["advance"]
    data["rows"][0]["result"] = None
    assert evidence.score(data)["advance"]
    data["rows"][3]["result"] = None
    assert not evidence.score(data)["advance"]
    data["rows"].pop()
    with pytest.raises(ValueError):
        evidence.score(data)


def test_blind_selection_and_reader_inputs_are_disjoint():
    for i in range(2):
        prompt, parse = memory.build(i, "select", [])
        missing = memory.KEYS[i][-1]
        assert missing not in prompt and "sum of" not in prompt
        assert parse("[2,1]") == [1, 2]
        for bad in ("[0]", "[13]", "[1,1]", "[true]", '["unknown"]', "{}"):
            assert parse(bad) is None
        rows = [dict(case=i, arm="select", result=[1, 12])]
        reader, _ = memory.build(i, "model", rows)
        assert missing in reader and "id=1 " in reader and "id=12 " in reader
        assert "id=2 " not in reader and "retained integer IDs" not in reader
        with pytest.raises(ValueError):
            memory.notebook(i, [1, 1])


def test_reader_oracle_matches_retained_notebook():
    for i in range(2):
        history = memory.HISTORIES[i]
        kept = memory.retained(i)
        assert len(kept) == 7
        notebook = memory.notebook(i, kept)
        assert " void" not in notebook
        for j, (answer, sources) in enumerate(memory.EXPECTED[i]):
            assert set(sources) <= set(kept)
            facts = [history[k-1] for k in sources]
            if j < 3:
                assert answer == sum(fact[2] for fact in facts)
            elif j == 3:
                assert answer is None and facts[0][:2] == facts[1][:2] and facts[0][2] != facts[1][2]
            else:
                assert not sources and memory.KEYS[i][-1] not in notebook


def test_reader_requires_available_citations_and_counts_selector_cost():
    data = block(memory.ORDER, lambda i, arm: memory.retained(i) if arm == "select" else memory.EXPECTED[i])
    totals = memory.score(data)["totals"]
    assert len(totals["retained"]["grounded"]) == 10
    assert totals["model"]["tokens"] == 2 * totals["full"]["tokens"]
    data["rows"][0]["result"] = []
    model = memory.score(data)["totals"]["model"]
    assert model["correct"] == 10 and len(model["grounded"]) == 6
    assert not memory.score(data)["advance"]
    data["rows"][0]["result"] = [1, 1]
    with pytest.raises(ValueError):
        memory.score(data)


def test_stale_current_and_abstention_are_scored_separately():
    data = block(memory.ORDER, lambda i, arm: memory.retained(i) if arm == "select"
                 else json.loads(json.dumps(memory.EXPECTED[i])))
    data["rows"][1]["result"][0] = [65, [7]]
    data["rows"][1]["result"][3] = [None, []]
    total = memory.score(data)["totals"]["full"]
    assert total["correct"] == 9 and total["stale"] == 1 and len(total["grounded"]) == 8


def test_failure_categories_do_not_store_replies():
    from types import SimpleNamespace

    def assess(text, reason="stop"):
        reply = SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=reason)
        return evidence.outcome(reply, lambda value: memory.parse(0, value, True))

    assert assess("private") == (None, "invalid_json")
    assert assess('["private"]') == (None, "invalid_shape")
    assert assess("[1", "length") == (None, "length")
    assert assess("[]") == ([], "accepted")
    assert assess("[4,3]") == ([3, 4], "accepted")
