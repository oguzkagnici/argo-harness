"""Measure recall and reranker latency with bounded passage shortlists."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config  # noqa: E402
from argo.llm.client import LLMClient, LLMError  # noqa: E402
from argo.research.ledger import EvidenceLedger  # noqa: E402
from argo.research.verify import CorrectionIndex  # noqa: E402
from benchmarks.correction_rerank import queries  # noqa: E402
from benchmarks.correction_retrieval import CASES, source_texts  # noqa: E402
from benchmarks.correction_semantic import top_sources  # noqa: E402
from benchmarks.report_export import RESULTS  # noqa: E402

SCENARIOS = tuple(case for case in CASES if case.id in {"fare", "reading", "meadow"})


def prepare(case):
    texts = source_texts(case)
    extra = tuple(f"Independent record {i}: {case.near_matches[i % len(case.near_matches)]} "
                  f"Historical visitor and usage figures from the neighboring facility."
                  for i in range(24))
    texts = (*texts[:-1], *extra, texts[-1])
    ledger = EvidenceLedger()
    for i, text in enumerate(texts):
        ledger.add_source(f"https://audit.example/{case.id}/{i}", text)
    claim = ledger.add_claim(case.claim, ["S1"])
    index = CorrectionIndex(ledger)
    passages = [p for p in index.passages if p["id"] != "S1"]
    claim_ranked = index.ranker.search(claim.text, k=len(index.passages))
    cited = next((index.passages[i]["text"] for i, _ in claim_ranked if index.passages[i]["id"] == "S1"), "")
    contextual = index.ranker.search(f"{claim.text} {cited[-450:]}", k=len(index.passages))
    best = {}
    for i, _ in contextual:
        passage = index.passages[i]
        if passage["id"] != "S1":
            best.setdefault(passage["id"], passage)
    # Give distinct sources priority. Include unmatched sources if the budget permits.
    for passage in passages:
        best.setdefault(passage["id"], passage)
    return f"S{len(texts)}", queries(claim.text, cited[-450:])["correction"], passages, list(best.values())


async def measure(llm, timeout):
    gate = asyncio.Semaphore(4)

    async def one(case, name, limit, target, query, passages):
        pool = passages if limit is None else passages[:limit]
        async with gate:
            started = time.monotonic()
            try:
                async with asyncio.timeout(timeout):
                    scores = await llm.rerank(query, [p["text"] for p in pool], top_n=len(pool))
                if not scores or any(not 0 <= i < len(pool) for i, _ in scores):
                    raise ValueError("Invalid reranker results")
                selected, error = top_sources(pool, scores), None
            except (LLMError, TimeoutError, ValueError) as exc:
                selected, error = {}, type(exc).__name__
        row = {"case": case.id, "arm": name, "pool_size": len(pool),
               "target_passage_in_pool": any(case.correction in p["text"] for p in pool if p["id"] == target),
               "span_hit": case.correction in selected.get(target, ""),
               "seconds": round(time.monotonic() - started, 3), "error": error}
        print(row, flush=True)
        return row

    jobs = []
    for case in SCENARIOS:
        target, query, full, diverse = prepare(case)
        for name, limit, pool in (("full", None, full), ("diverse_12", 12, diverse), ("diverse_24", 24, diverse)):
            jobs.append(one(case, name, limit, target, query, pool))
    return await asyncio.gather(*jobs)


async def run(args):
    cfg = load_config({"base_url": args.base_url})
    if args.rerank_model:
        cfg.models.rerank_model = args.rerank_model
    async with LLMClient(cfg) as llm:
        rows = await measure(llm, args.timeout)
    record = {"benchmark": "correction-rerank-budget", "model": cfg.models.rerank_model, "rows": rows}
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"correction_rerank_budget_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"Saved: {path.relative_to(ROOT)}")
    return int(any(row["error"] for row in rows))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-url")
    cli.add_argument("--rerank-model")
    cli.add_argument("--timeout", type=float, default=120)
    return asyncio.run(run(cli.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
