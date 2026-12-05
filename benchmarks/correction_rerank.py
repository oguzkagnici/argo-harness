"""Test whether correction-focused queries help cross-encoder passage ranking."""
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
from benchmarks.correction_retrieval import CASES, retrieval_summary, source_texts  # noqa: E402
from benchmarks.correction_semantic import top_sources  # noqa: E402
from benchmarks.report_export import RESULTS  # noqa: E402


def queries(claim, cited_excerpt):
    instruction = "Find a revised or contradictory record for the same entity, quantity, and time period."
    return {
        "claim": claim,
        "instruction": f"{instruction} Claim: {claim}",
        "context": f"Claim: {claim}\nCited context: {cited_excerpt}",
        "correction": f"{instruction} Claim: {claim}\nCited context: {cited_excerpt}",
    }


async def rank_case(llm, case, timeout, gate, *, arms=("claim", "correction"), include_passages=False):
    ledger = EvidenceLedger()
    sources = source_texts(case)
    for i, source in enumerate(sources):
        ledger.add_source(f"https://audit.example/{case.id}/{i}", source)
    claim = ledger.add_claim(case.claim, ["S1"])
    index = CorrectionIndex(ledger)
    ranked = index.ranker.search(case.claim, k=len(index.passages))
    cited = next((index.passages[i]["text"] for i, _ in ranked if index.passages[i]["id"] == "S1"), "")
    passages = [p for p in index.passages if p["id"] != "S1"]
    texts = [p["text"] for p in passages]
    target = f"S{len(sources)}" if case.correction is not None else None

    async def arm(name, query):
        async with gate:
            started = time.monotonic()
            try:
                async with asyncio.timeout(timeout):
                    results = await llm.rerank(query, texts, top_n=len(texts))
                if not results or any(not 0 <= i < len(passages) for i, _ in results):
                    raise ValueError("Invalid reranker results")
                selected = top_sources(passages, results)
                error = None
            except (LLMError, TimeoutError, ValueError) as exc:
                selected, error = {}, type(exc).__name__
        print(f"{case.id}/{name}: {list(selected)} {error or ''}", flush=True)
        row = {"case": case.id, "group": case.group, "arm": name, "target_source": target,
               "candidate_ids": list(selected), "source_hit": target in selected if target else None,
               "span_hit": case.correction in selected.get(target, "") if target else None,
               "error": error, "seconds": round(time.monotonic() - started, 3)}
        if include_passages:
            row["passages"] = selected
        return row

    options = queries(claim.text, cited[-450:])
    return await asyncio.gather(*(arm(name, options[name]) for name in arms))


async def run(args):
    cfg = load_config({"base_url": args.base_url})
    if args.rerank_model:
        cfg.models.rerank_model = args.rerank_model
    async with LLMClient(cfg) as llm:
        gate = asyncio.Semaphore(args.workers)
        cases = [case for case in CASES if case.group in ("paraphrase", "similar_name")]
        arms = ("claim", "instruction", "context", "correction") if args.ablate else ("claim", "correction")
        groups = await asyncio.gather(*(rank_case(llm, case, args.timeout, gate, arms=arms) for case in cases))
    rows = [row for group in groups for row in group]
    summary = {arm: retrieval_summary([row for row in rows if row["arm"] == arm and row["error"] is None])
               for arm in arms}
    record = {"benchmark": "correction-cross-encoder", "model": cfg.models.rerank_model,
              "timeout": args.timeout, "candidate_budget": 3, "summary": summary, "rows": rows}
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"correction_rerank_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"Saved: {path.relative_to(ROOT)}")
    return int(any(row["error"] for row in rows))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-url")
    cli.add_argument("--rerank-model")
    cli.add_argument("--timeout", type=float, default=120)
    cli.add_argument("--workers", type=int, default=3)
    cli.add_argument("--ablate", action="store_true")
    args = cli.parse_args()
    if args.timeout <= 0 or args.workers < 1:
        cli.error("timeout and workers must be positive")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
