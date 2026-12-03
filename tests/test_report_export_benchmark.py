import pytest

from argo.llm.client import LLMError
from benchmarks.report_export import CASES, ScriptedJudge, run_case, summarize


@pytest.mark.asyncio
async def test_dossiers_check_both_rejection_and_saved_provenance(tmp_path):
    rows = [await run_case(case, ScriptedJudge(case), tmp_path / case.id, 2) for case in CASES]
    assert all(row["dossier_chars"] > 7500 for row in rows)
    assert all(row["correct"] for row in rows if not row["diagnostic"])
    assert all(row["provenance_ok"] for row in rows if row["exported"])
    result = summarize(rows)
    assert result["correct"] == 5 and result["false_accepts"] == 1


@pytest.mark.asyncio
async def test_provider_failure_does_not_count_as_correct_rejection(tmp_path):
    class BrokenProvider:
        async def chat(self, *args, **kwargs):
            raise LLMError("unavailable")

    case = next(case for case in CASES if case.id == "contradictory")
    row = await run_case(case, BrokenProvider(), tmp_path, 2)
    assert row["correct"] is None and not row["exported"]
    assert row["request_failures"] == ["LLMError"]
    assert summarize([row])["completed"] == 0
