import pytest

from benchmarks.correction_crowding import DOSSIERS, assess, diverse_pool, pools


def test_near_duplicate_pool_keeps_distinct_values_and_negations():
    original = "The Cedar Library entrance remains open until 18:00 while visitors collect holds at upper desk."
    passages = [
        {"id": "S2", "text": original},
        {"id": "S3", "text": original.replace("remains", "stays")},
        {"id": "S4", "text": original.replace("18:00", "19:00")},
        {"id": "S5", "text": original.replace("open", "not open")},
    ]
    assert [p["id"] for p in diverse_pool(passages, near=False)] == ["S2", "S3", "S4", "S5"]
    assert [p["id"] for p in diverse_pool(passages, near=True)] == ["S2", "S4", "S5"]


@pytest.mark.asyncio
async def test_benchmark_distinguishes_shortlist_reranker_and_operational_misses():
    case = DOSSIERS[0]
    target, query, selections = pools(case)

    class OrderedReranker:
        async def rerank(self, query, docs, *, top_n):
            return [(i, 1.0) for i in range(top_n)]

    class IncompleteReranker:
        async def rerank(self, query, docs, *, top_n):
            return [(0, 1.0)]

    runner = OrderedReranker()
    screened = await assess(case, "source_diverse", target, query, selections["source_diverse"], runner, 2)
    missed = await assess(case, "full", target, query, selections["full"], runner, 2)
    failed = await assess(case, "full", target, query, selections["full"], IncompleteReranker(), 2)
    assert screened["outcome"] == "shortlist_miss" and not screened["target_in_pool"]
    assert missed["outcome"] == "reranker_miss" and missed["target_in_pool"]
    assert failed["outcome"] == "operational_failure" and failed["target_in_pool"]


def test_reranker_pool_keeps_correction_beyond_duplicate_records():
    for case in DOSSIERS:
        target, _, selections = pools(case)
        pool = selections["exact_unique"]
        assert any(p["id"] == target and p["text"] == case.correction for p in pool)
        assert len(pool) == len({p["text"] for p in pool})
