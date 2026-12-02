"""Measure lexical evidence-session and complete-turn recall on LongMemEval-S."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from contextlib import closing
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.memory.store import MemoryStore
from benchmarks.longmemeval_pilot import DATASET, FULL_HASH, ingest, select_session_ranks, sessions, stratum, verify

POLICIES = ("baseline", "max_two_per_session", "max_one_per_session")
POOL_SIZE = 40
K = 8


async def ranked_chunks(store, question, k):
    hits = await store.retrieve(question, k=k, include_files=False, rerank=False, candidate_pool=POOL_SIZE)
    return [(store.get(hit.id).source_ref, hit.text) for hit in hits]


def coverage(selection, gold, turns):
    distinct = {sid for sid, _ in selection}
    full_turns = sum(any(sid == source and turn in passage for source, passage in selection)
                     for sid, turn in turns)
    return {"matched": len(gold & distinct), "matched_turns": full_turns,
            "distinct_sessions": len(distinct), "chunks": len(selection)}


async def evaluate_case(case):
    # Each retrieval sees the same stored chunks and access counts. The store
    # records accesses on a query, so clone before querying either ranking.
    with closing(MemoryStore(":memory:")) as baseline, closing(MemoryStore(":memory:")) as expanded:
        await ingest(baseline, case, log_transcripts=False)
        baseline.db.backup(expanded.db)
        normal = await ranked_chunks(baseline, case["question"], K)
        candidates = await ranked_chunks(expanded, case["question"], POOL_SIZE)
    gold = set(case["answer_session_ids"])
    turns = [(sid, "\n".join(f'{turn["role"]}: {turn["content"]}'.splitlines()).strip())
             for sid, _, history in sessions(case) if sid in gold
             for turn in history if turn.get("has_answer") is True]
    row = {"id": case["question_id"], "stratum": stratum(case),
           "gold_sessions": len(gold), "gold_turns": len(turns),
           "baseline": coverage(normal, gold, turns)}
    source_ids = [sid for sid, _ in candidates]
    for key, cap in zip(POLICIES[1:], (2, 1), strict=True):
        selection = [candidates[index] for index in select_session_ranks(source_ids, K, cap)]
        row[key] = coverage(selection, gold, turns)
    return row


def aggregate(rows, policy):
    labeled = [row for row in rows if row["gold_sessions"]]
    labeled_turns = [row for row in rows if row["gold_turns"]]
    return {
        "cases": len(rows),
        "labeled_cases": len(labeled),
        "macro_session_recall": round(mean(row[policy]["matched"] / row["gold_sessions"] for row in labeled), 4)
        if labeled else None,
        "all_evidence_cases": sum(row[policy]["matched"] == row["gold_sessions"] for row in labeled),
        "any_evidence_cases": sum(row[policy]["matched"] > 0 for row in labeled),
        "improved_vs_baseline": sum(row[policy]["matched"] > row["baseline"]["matched"] for row in labeled),
        "regressed_vs_baseline": sum(row[policy]["matched"] < row["baseline"]["matched"] for row in labeled),
        "mean_distinct_sessions": round(mean(row[policy]["distinct_sessions"] for row in rows), 3),
        "turn_labeled_cases": len(labeled_turns),
        "macro_complete_turn_recall": round(mean(row[policy]["matched_turns"] / row["gold_turns"]
                                                 for row in labeled_turns), 4) if labeled_turns else None,
        "all_turns_cases": sum(row[policy]["matched_turns"] == row["gold_turns"] for row in labeled_turns),
        "regressed_turn_coverage_vs_baseline": sum(
            row[policy]["matched_turns"] < row["baseline"]["matched_turns"] for row in labeled_turns),
    }


async def run(dataset, output):
    verify(dataset, FULL_HASH)
    started = time.monotonic()
    with dataset.open() as source:
        cases = json.load(source)
    rows = []
    for case in cases:
        rows.append(await evaluate_case(case))
        if len(rows) % 100 == 0:
            print(f"Scored {len(rows)}/{len(cases)}", flush=True)
    groups = {"all": rows}
    for row in rows:
        groups.setdefault(row["stratum"], []).append(row)
    summary = {name: {policy: aggregate(group, policy) for policy in POLICIES}
               for name, group in groups.items()}
    report = {"benchmark": "longmemeval-s-lexical-evidence-retrieval", "dataset_revision": DATASET,
              "k": K, "candidate_pool": POOL_SIZE, "seconds": round(time.monotonic() - started, 2),
              "summary": summary, "rows": rows}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(summary["all"], indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--result", type=Path, default=ROOT / "benchmarks/results/longmemeval_retrieval.json")
    args = parser.parse_args()
    asyncio.run(run(args.dataset, args.result))
