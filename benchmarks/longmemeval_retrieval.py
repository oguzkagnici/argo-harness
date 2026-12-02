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
from argo.core.tokens import estimate_tokens
from benchmarks.longmemeval_pilot import (
    DATASET, FULL_HASH, NEIGHBOR_POLICIES, TIMESTAMP_POLICIES, complete_turn_count, expand_neighbors, ingest,
    labeled_turns, passage_context, ranked_passages, rerank_timestamps, select_session_ranks, stratum, verify,
)

POLICIES = ("baseline", "max_two_per_session", "max_one_per_session")
POOL_SIZE = 40
K = 8


def coverage(selection, gold, turns):
    distinct = {sid for sid, _ in selection}
    return {"matched": len(gold & distinct), "matched_turns": complete_turn_count(selection, turns),
            "distinct_sessions": len(distinct), "chunks": len(selection)}


def measure(passages, gold, turns):
    return coverage([(p.session_id, p.text) for p in passages], gold, turns) | {
        "estimated_evidence_tokens": estimate_tokens(passage_context(passages)),
    }


async def lexical_rankings(case, k=K, pool=POOL_SIZE):
    # Each retrieval sees the same stored chunks and access counts. The store
    # records accesses on a query, so clone before querying either ranking.
    with closing(MemoryStore(":memory:")) as baseline, closing(MemoryStore(":memory:")) as expanded:
        await ingest(baseline, case, log_transcripts=False)
        baseline.db.backup(expanded.db)
        normal = await ranked_passages(baseline, case["question"], k, pool)
        candidates = await ranked_passages(expanded, case["question"], pool, pool)
    return normal, candidates


async def evaluate_case(case, compare_neighbors=False, compare_timestamps=False):
    normal, candidates = await lexical_rankings(case)
    gold = set(case["answer_session_ids"])
    turns = labeled_turns(case)
    row = {"id": case["question_id"], "stratum": stratum(case),
           "gold_sessions": len(gold), "gold_turns": len(turns),
           "baseline": measure(normal, gold, turns)}
    if compare_timestamps:
        row["unbudgeted_pool"] = measure(candidates, gold, turns)
        for key in TIMESTAMP_POLICIES:
            row[key] = measure(rerank_timestamps(case, normal, candidates, key), gold, turns)
    elif compare_neighbors:
        for key in NEIGHBOR_POLICIES:
            row[key] = measure(expand_neighbors(case, normal, candidates, K, key), gold, turns)
    else:
        source_ids = [p.session_id for p in candidates]
        for key, cap in zip(POLICIES[1:], (2, 1), strict=True):
            selection = [candidates[index] for index in select_session_ranks(source_ids, K, cap)]
            row[key] = measure(selection, gold, turns)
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


async def run(dataset, output, compare_neighbors=False, compare_timestamps=False):
    verify(dataset, FULL_HASH)
    started = time.monotonic()
    with dataset.open() as source:
        cases = json.load(source)
    rows = []
    for case in cases:
        rows.append(await evaluate_case(case, compare_neighbors, compare_timestamps))
        if len(rows) % 100 == 0:
            print(f"Scored {len(rows)}/{len(cases)}", flush=True)
    groups = {"all": rows}
    for row in rows:
        groups.setdefault(row["stratum"], []).append(row)
    policies = POLICIES
    if compare_timestamps:
        policies = ("baseline", *TIMESTAMP_POLICIES)
    elif compare_neighbors:
        policies = ("baseline", *NEIGHBOR_POLICIES)
    summary = {name: {policy: aggregate(group, policy) | {
        "mean_estimated_evidence_tokens": round(mean(row[policy]["estimated_evidence_tokens"] for row in group), 1),
    } for policy in policies}
               for name, group in groups.items()}
    report = {"benchmark": "longmemeval-s-lexical-evidence-retrieval", "dataset_revision": DATASET,
              "k": K, "candidate_pool": POOL_SIZE, "compare_neighbors": compare_neighbors,
              "compare_timestamps": compare_timestamps,
              "seconds": round(time.monotonic() - started, 2),
              "summary": summary, "rows": rows}
    if compare_timestamps:
        report["unbudgeted_pool_summary"] = {
            name: aggregate(group, "unbudgeted_pool") for name, group in groups.items()
        }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(summary["all"], indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--compare-neighbors", action="store_true")
    mode.add_argument("--compare-timestamps", action="store_true")
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    name = ("longmemeval_timestamps.json" if args.compare_timestamps else
            "longmemeval_neighbors.json" if args.compare_neighbors else "longmemeval_retrieval.json")
    asyncio.run(run(args.dataset, args.result or ROOT / "benchmarks" / "results" / name,
                    args.compare_neighbors, args.compare_timestamps))
