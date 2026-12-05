import pytest

from benchmarks.correction_semantic import measure, top_sources


def test_ranking_deduplicates_sources_and_keeps_their_best_passage():
    passages = [{"id": sid, "text": str(i)} for i, sid in enumerate(("S1", "S1", "S2", "S3", "S4"))]
    ranked = [(1, 1.0), (0, 0.9), (4, 0.8), (3, 0.7), (2, 0.6)]
    assert top_sources(passages, ranked) == {"S1": "1", "S4": "4", "S3": "3"}


@pytest.mark.asyncio
async def test_semantic_benchmark_rejects_incomplete_embeddings():
    class MissingEmbeddings:
        async def embed(self, texts):
            return [[1.0]]

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        await measure(MissingEmbeddings())
