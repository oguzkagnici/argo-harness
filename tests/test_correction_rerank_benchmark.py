import asyncio

import pytest

from benchmarks.correction_rerank import CASES, rank_case


@pytest.mark.asyncio
async def test_cross_encoder_compares_queries_with_same_passages_and_budget():
    case = next(case for case in CASES if case.id == "fare")

    class Reranker:
        calls = []

        async def rerank(self, query, texts, *, top_n):
            self.calls.append((query, texts))
            assert top_n == len(texts)
            if "Cited context" in query:
                return [(i, 1.0) for i, text in enumerate(texts) if "board resolution" in text]
            return [(0, 1.0)]

    provider = Reranker()
    ordinary, corrected = await rank_case(provider, case, 2, asyncio.Semaphore(1))
    assert provider.calls[0][1] == provider.calls[1][1]
    assert ordinary["error"] is None and not ordinary["span_hit"]
    assert corrected["error"] is None and corrected["span_hit"]
    assert len(corrected["candidate_ids"]) <= 3


def test_production_pool_diversifies_sources_when_the_passage_budget_is_exceeded():
    from argo.research.ledger import EvidenceLedger
    from argo.research.verify import CorrectionIndex, RERANK_PASSAGE_LIMIT

    ledger = EvidenceLedger()
    ledger.add_source("https://reports.example/original", "The museum currently admits guests at no charge.")
    for i in range(30):
        ledger.add_source(f"https://reports.example/{i}", f"Museum annual report {i} has surplus. " * 80)
    claim = ledger.add_claim("Museum admission is free.", ["S1"])
    query, pool = CorrectionIndex(ledger).rerank_inputs(claim)
    assert len(pool) == RERANK_PASSAGE_LIMIT == len({p["id"] for p in pool})
    assert all(p["id"] != "S1" for p in pool)
    assert "admits guests at no charge" in query
