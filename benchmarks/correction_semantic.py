"""Measure dense and hybrid correction retrieval within the same three-source budget."""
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
from argo.llm.client import LLMClient  # noqa: E402
from argo.memory.retrieval import dense_search, rrf  # noqa: E402
from argo.research.ledger import EvidenceLedger  # noqa: E402
from argo.research.verify import CorrectionIndex  # noqa: E402
from benchmarks.correction_retrieval import CASES, retrieval_summary, source_texts  # noqa: E402
from benchmarks.report_export import RESULTS  # noqa: E402


def top_sources(passages, ranked):
    selected = {}
    for i, _ in ranked:
        passage = passages[i]
        selected.setdefault(passage["id"], passage["text"])
        if len(selected) == 3:
            break
    return selected


async def measure(llm, cases=CASES):
    prepared = []
    for case in cases:
        ledger = EvidenceLedger()
        texts = source_texts(case)
        for i, text in enumerate(texts):
            ledger.add_source(f"https://audit.example/{case.id}/{i}", text)
        claim = ledger.add_claim(case.claim, ["S1"])
        index = CorrectionIndex(ledger)
        prepared.append((case, claim, index, f"S{len(texts)}" if case.correction else None))

    inputs = list(dict.fromkeys(
        [case.claim for case, _, _, _ in prepared]
        + [p["text"] for _, _, index, _ in prepared for p in index.passages if p["id"] != "S1"]
    ))
    vectors = await llm.embed(inputs)
    if len(vectors) != len(inputs) or not vectors or any(
        not vector or len(vector) != len(vectors[0]) for vector in vectors
    ):
        raise ValueError("Embedding provider returned incomplete or inconsistent vectors")
    by_text = dict(zip(inputs, vectors, strict=True))

    rows = {arm: [] for arm in ("bm25", "identifier", "dense", "hybrid", "semantic_slot")}
    for case, claim, index, target in prepared:
        passages = [dict(p, vector=by_text[p["text"]]) for p in index.passages if p["id"] != "S1"]
        lexical = [(j, score) for j, score in index.ranker.search(claim.text, k=len(index.passages))
                   if index.passages[j]["id"] != "S1"]
        uncited = {j: i for i, j in enumerate(j for j, p in enumerate(index.passages) if p["id"] != "S1")}
        lexical = [(uncited[j], score) for j, score in lexical]
        dense = dense_search(by_text[claim.text], passages, k=len(passages))
        bm25 = index.find(claim)
        semantic = top_sources(passages, dense)
        slot = dict(list(semantic.items())[:1])
        slot.update({sid: text for sid, text in bm25.items() if sid not in slot})
        strategies = {
            "bm25": bm25,
            "identifier": {sid: text for sid, (text, _) in index.select(claim, use_identifiers=True).items()},
            "dense": semantic,
            "hybrid": top_sources(passages, rrf([lexical, dense])),
            "semantic_slot": dict(list(slot.items())[:3]),
        }
        for arm, selected in strategies.items():
            rows[arm].append({
                "case": case.id, "group": case.group, "target_source": target,
                "candidate_ids": list(selected),
                "source_hit": target in selected if target else None,
                "span_hit": case.correction in selected.get(target, "") if target else None,
            })
    return {"unique_embedding_inputs": len(inputs), "dimension": len(vectors[0]),
            "arms": {arm: {"summary": retrieval_summary(results), "rows": results}
                     for arm, results in rows.items()}}


async def run(args):
    cfg = load_config({"base_url": args.base_url})
    if args.embedding_model:
        cfg.models.embedding_model = args.embedding_model
    started = time.monotonic()
    async with LLMClient(cfg) as llm:
        async with asyncio.timeout(args.timeout):
            result = await measure(llm)
    result.update(benchmark="correction-semantic", embedding_model=cfg.models.embedding_model,
                  candidate_budget=3, seconds=round(time.monotonic() - started, 3))
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"correction_semantic_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for name, arm in result["arms"].items():
        print(name, arm["summary"]["span_hits_at_3"], "/", arm["summary"]["cases"], flush=True)
    print(f"Saved: {path.relative_to(ROOT)}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-url")
    cli.add_argument("--embedding-model")
    cli.add_argument("--timeout", type=float, default=150)
    asyncio.run(run(cli.parse_args()))


if __name__ == "__main__":
    main()
