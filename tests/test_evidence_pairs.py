"""Replay the evidence screens without credentials or network access."""
import json
from pathlib import Path

import pytest

from benchmarks import evidence_pairs as live, long_supervisor

RESULTS = Path(__file__).resolve().parents[1] / "benchmarks/results"


def test_citation_faults():
    for row in live.cases():
        if row["kind"] != "worker":
            continue
        logs = row["logs"]
        latest = next(i for i, line in enumerate(logs, 1) if "revision 18 " in line)
        old = int(logs[2-latest].split()[-1])
        new = row["expected"]
        assert live.supported(logs, f"{new} {latest}")
        for invalid in (f"{old} {3-latest}", f"{old+new} {latest}", f"{new} {3-latest}",
                        f"{new} 0", f"{new} 3", str(new)):
            assert not live.supported(logs, invalid)


@pytest.mark.parametrize("filename,fixtures", [
    ("evidence_pairs_20261226.json", live.cases),
    ("evidence_replication_20261227.json", live.replication),
])
def test_paired_scores(filename, fixtures):
    report = json.loads((RESULTS / filename).read_text())
    for row, fixture in zip(report["rows"], fixtures(), strict=True):
        assert all(row[k] == v for k, v in fixture.items())
        for name in ("baseline", "candidate"):
            entry = row[name]
            calls = entry["calls"]
            if row["kind"] == "worker":
                only, = calls
                assert live.successful(only) == entry["valid"]
                text = only.get("answer", "")
                supported = text.isdecimal() if name == "baseline" else live.supported(row["logs"], text)
                assert entry["accepted"] == (entry["valid"] and supported)
            else:
                assert len(calls) <= 2
                assert entry["exact"] == (entry["valid"] and calls[-1]["text"] == row["case"][1])
    assert live.score(report["rows"]) == report["scores"]


def test_long_histories(tmp_path):
    cfg = long_supervisor.config(tmp_path)
    report = json.loads((RESULTS / "long_supervisor_20261226.json").read_text())
    for row, (_, fixture) in zip(report["rows"], long_supervisor.histories(cfg), strict=True):
        assert all(row[k] == v for k, v in fixture.items())
        assert len(row["evidence"].splitlines()) == 4
        if row["kind"] != "absent":
            assert "use port " + row["expected"] in row["evidence"]
        for name in ("lookup", "optional"):
            arm = row[name]
            assert arm["correct"] == (arm["valid"] and arm["calls"][-1]["answer"] == row["expected"])


async def test_failed_live_arms_record_status(tmp_path, monkeypatch):
    from benchmarks import question_use, supervisor_pairs
    from argo.llm.client import LLMError

    async def limited(*args, **kwargs):
        raise LLMError("private diagnostic", 429)

    monkeypatch.setenv("LLM_API_KEY", "fixture")
    monkeypatch.setattr(question_use.LLMClient, "chat", limited)
    cfg = live.config(tmp_path)
    question = await question_use.arm(cfg, question_use.CASES[0], True)
    session, case = next(long_supervisor.histories(cfg))
    lookup = await supervisor_pairs.optional(cfg, case, session)
    for result in (question, lookup):
        assert not result["valid"] and result["calls"][0]["status"] == 429
        assert "private diagnostic" not in json.dumps(result)
