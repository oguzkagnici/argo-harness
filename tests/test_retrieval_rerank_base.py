"""Rerank-base ordering: rerank reorders the candidate pool, tail comes from the chosen base retriever."""
from __future__ import annotations

from benchmarks.retrieval import assemble_reranked_order

DOCS = [{"id": "d0"}, {"id": "d1"}, {"id": "d2"}, {"id": "d3"}]


def test_rerank_reorders_top_and_keeps_base_tail():
    # fused base order: d2, d0, d1  (d3 is at depth 4, i.e. the tail)
    base = [(2, 0.9), (0, 0.8), (1, 0.7)]
    base_ids = ["d2", "d0", "d1", "d3"]
    # reranker prefers position 1 (d0), then position 0 (d2)
    reranked = [(1, 0.99), (0, 0.50)]
    order = assemble_reranked_order(base, base_ids, reranked, DOCS)
    assert order == ["d0", "d2", "d1", "d3"]


def test_base_choice_controls_depth_recall():
    # same reranker output, different base: the whole order (head + tail) follows the base retriever
    rrf_base = [(2, 0.9), (0, 0.8), (1, 0.7)]
    dense_base = [(3, 0.9), (1, 0.8), (2, 0.7)]
    reranked = [(0, 0.9), (1, 0.5)]  # prefer base position 0, then 1
    rrf_order = assemble_reranked_order(rrf_base, ["d2", "d0", "d1"], reranked, DOCS)
    dense_order = assemble_reranked_order(dense_base, ["d3", "d1", "d2"], reranked, DOCS)
    assert rrf_order == ["d2", "d0", "d1"]
    assert dense_order == ["d3", "d1", "d2"]
