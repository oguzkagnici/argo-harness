import pytest

from argo.llm.client import LLMError
from benchmarks.report_export import CASES, ScriptedJudge, run_case, summarize


@pytest.mark.asyncio
async def test_dossiers_check_both_rejection_and_saved_provenance(tmp_path):
    rows = [await run_case(case, ScriptedJudge(case), tmp_path / case.id, 2) for case in CASES]
    assert all(row["dossier_chars"] > 7500 for row in rows)
    assert all(row["correct"] for row in rows)
    assert all(row["provenance_ok"] for row in rows if row["exported"])
    result = summarize(rows)
    assert result["correct"] == 6 and result["false_accepts"] == 0


@pytest.mark.asyncio
async def test_provider_failure_does_not_count_as_correct_rejection(tmp_path):
    class BrokenProvider:
        async def chat(self, *args, **kwargs):
            raise LLMError("unavailable", status=503)

    case = next(case for case in CASES if case.id == "contradictory")
    row = await run_case(case, BrokenProvider(), tmp_path, 2)
    assert row["correct"] is None and not row["exported"]
    assert row["request_failures"] == ["LLMError"]
    assert row["request_failure_statuses"] == [503]
    assert summarize([row])["completed"] == 0


@pytest.mark.asyncio
async def test_incomplete_reranking_is_an_operational_failure_and_skips_verification(tmp_path):
    class IncompleteReranker:
        async def rerank(self, query, documents, *, top_n):
            assert top_n == len(documents) > 1
            return [(0, 1.0)]

        async def chat(self, *args, **kwargs):
            pytest.fail("Verifier should not run with an incomplete passage ranking")

    case = next(case for case in CASES if case.id == "uncited_correction")
    row = await run_case(case, IncompleteReranker(), tmp_path, 2, correction_retrieval="rerank")
    assert row["correct"] is None and not row["exported"]
    assert row["request_failures"] == ["ValueError"]
    assert row["calls"] == 0 and len(row["rerank_requests"]) == 1
    assert not (tmp_path / "report.md").exists()
