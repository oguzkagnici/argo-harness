from dataclasses import replace

import pytest

from benchmarks import contract_repair as c
from benchmarks import peer_evidence as peer


def test_checkpoint_rejects_foreign_stale_and_duplicate_evidence():
    exchange = peer.Checkpoint("local", "run", 1)
    item = peer.Observation("local", "run", 1, "caller", "parser", False)
    for change in (dict(project="other"), dict(run="old"), dict(stage=2), dict(worker="rules"),
                   dict(check="shell"), dict(failed="instruction"), dict(check="validator")):
        with pytest.raises(ValueError):
            exchange.publish("caller", replace(item, **change))
    exchange.publish("caller", item)
    with pytest.raises(ValueError):
        exchange.publish("caller", item)
    with pytest.raises(ValueError):
        exchange.exchange()
    other = replace(item, worker="rules", check="validator", failed=True)
    exchange.publish("rules", other)
    assert exchange.exchange() == {"rules": item, "caller": other}
    assert not exchange.posts
    with pytest.raises(ValueError):
        exchange.exchange()
    with pytest.raises(ValueError):
        exchange.publish("rules", other)


def test_checkpoint_replay_preserves_budget_and_detections():
    for _, failures in peer.fixtures().values():
        arms = peer.replay({key: int(key in failures) for key in peer.CHECKS})
        for counts in arms.values():
            assert counts["distinct"] + counts["duplicates"] == 4 * counts["schedules"]
            assert counts["losses"] == 0
            if not failures:
                assert counts["flagged"] == 0
        assert arms["single"]["duplicates"] == 0
        assert arms["peer"]["duplicates"] < arms["coordinator"]["duplicates"]
        assert arms["coordinator"]["detections"] <= arms["peer"]["detections"] <= arms["single"]["detections"]


def block():
    rows = []
    for case, arm in c.ORDER:
        failed = int(arm == "baseline")
        actions = [dict(tool="edit_file", file=c.b.CALLER, step=1, error=False)]
        if not failed:
            actions.append(dict(tool="check_example", step=2, error=False, code=0,
                                probes=dict.fromkeys(c.PUBLIC, 0)))
        rows.append(dict(case=case.symbol, arm=arm, model=c.b.tr.D, hints=[], stop="final",
                         task=c.b.tr.digest(case.pair.prompt()), patch="other", actions=actions,
                         calls=[dict(prompt=100, completion=10, ms=20,
                                     estimated_cr=c.b.tr.price(c.b.tr.D, 100, 10))] * 3,
                         codes=dict(visible=0, hidden=failed), changed=[c.b.CALLER],
                         diagnostics=dict.fromkeys(c.DIAGNOSTICS, 0) | {"letters": failed}))
    return dict(protocol="a72d5d1", rows=rows)


def test_score_requires_complete_diagnostics_and_public_results():
    assert c.score(block())["advance"]
    for mutate in (lambda rows: rows.pop(), lambda rows: rows.reverse(),
                   lambda rows: rows[0]["diagnostics"].update(letters=0),
                   lambda rows: rows[1]["actions"][-1]["probes"].clear()):
        data = block()
        mutate(data["rows"])
        with pytest.raises(ValueError):
            c.score(data)


def test_probe_and_original_checks_have_separate_inputs():
    assert c.PUBLIC["example"] == c.b.BIN.example
    for key in ("ASCII before upper", "zero suffix", "type"):
        assert c.PUBLIC[key] not in c.b.BIN.checks
    assert "ı42" not in c.b.BIN.checks and "ſ10" not in str(c.PUBLIC)
