from benchmarks.correction_retrieval import CASES, retrieval_summary, retrieve


def test_identifier_experiment_recovers_alias_without_increasing_candidate_budget():
    direct = next(case for case in CASES if case.id == "library")
    alias = next(case for case in CASES if case.id == "gallery")
    control = next(case for case in CASES if case.id == "grant")
    rows = [retrieve(case, identifier_slot=True) for case in (direct, alias, control)]
    assert all("S1" not in row["candidate_ids"] and len(row["candidate_ids"]) <= 3 for row in rows)
    assert all(row["ledger_chars"] > 16_000 for row in rows)
    assert rows[0]["span_hit"] and rows[1]["span_hit"]
    assert rows[2]["span_hit"] is None
    summary = retrieval_summary(rows)
    assert summary["cases"] == summary["span_hits_at_3"] == 2
