"""Compare cross-encoder and lexical passage selection on a fixed LongMemEval-S sample."""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config
from argo.core.tokens import estimate_tokens
from argo.llm.client import LLMClient, LLMError
from argo.memory.retrieval import rrf
from benchmarks.context_bench import MeasuredCalls
from benchmarks.longmemeval_pilot import (
    DATASET, GRADER, fit_passages, judge_hypothesis, labeled_turns, load_cases, passage_context, score, stratum,
)
from benchmarks.longmemeval_retrieval import K, POOL_SIZE, aggregate, lexical_rankings, measure

POLICIES = ("baseline", "cross_encoder", "rrf")
DIAGNOSTIC_ID = "830ce83f"


def rerank_passages(baseline, candidates, scores):
    """Require a complete finite ranking before comparing it with the lexical baseline."""
    if (len(scores) != len(candidates) or {index for index, _ in scores} != set(range(len(candidates)))
            or any(not math.isfinite(value) for _, value in scores)):
        raise ValueError("incomplete or invalid provider ranking")
    ordered = sorted(scores, key=lambda row: (-row[1], row[0]))
    lexical = [(index, 0.0) for index in range(len(candidates))]
    fused = rrf([lexical, ordered])
    cap = estimate_tokens(passage_context(baseline))
    return {
        name: fit_passages([candidates[index] for index, _ in ranked], cap)[:len(baseline)]
        for name, ranked in (("cross_encoder", ordered), ("rrf", fused))
    }


async def evaluate(args, llm, prompt, case, *, answer, reverse):
    baseline, candidates = await lexical_rankings(case)
    gold = set(case["answer_session_ids"])
    turns = labeled_turns(case)
    row = {"id": case["question_id"], "stratum": stratum(case), "gold_sessions": len(gold),
           "gold_turns": len(turns), "candidate_count": len(candidates), "baseline": measure(baseline, gold, turns),
           "answers": []}

    async def record(name, passages):
        row["answers"].append(await score(llm, prompt, case, name, passage_context(passages),
                                          args.answer_timeout, args.judge_model))

    if answer and not reverse:
        await record("baseline", baseline)
    started = time.monotonic()
    try:
        async with asyncio.timeout(args.rerank_timeout):
            ranks = await llm.rerank(case["question"], [p.text for p in candidates],
                                     model=args.reranker, top_n=len(candidates))
        selections = rerank_passages(baseline, candidates, ranks)
    except TimeoutError:
        row["rerank_error"] = "timeout"
    except LLMError as exc:
        row["rerank_error"] = f"http_{exc.status}" if exc.status else "provider_error"
    except ValueError:
        row["rerank_error"] = "invalid_ranking"
    row["rerank_seconds"] = round(time.monotonic() - started, 2)

    if "rerank_error" not in row:
        row.update({name: measure(passages, gold, turns) for name, passages in selections.items()})
        if answer:
            await record("cross_encoder", selections["cross_encoder"])
    if answer and reverse:
        await record("baseline", baseline)
    return row


def plan_cases(cases, answer_per_stratum):
    examples = Counter()
    planned = {}
    for case in cases:
        category = stratum(case)
        planned[case["question_id"]] = examples[category] < answer_per_stratum
        examples[category] += 1
    return planned


def summarize(rows):
    paired = [row for row in rows if "cross_encoder" in row]
    output = {"planned": len(rows), "paired": len(paired), "errors": dict(Counter(
        row["rerank_error"] for row in rows if "rerank_error" in row))}
    if paired:
        for policy in POLICIES:
            output[policy] = aggregate(paired, policy) | {
                "mean_estimated_evidence_tokens": round(sum(row[policy]["estimated_evidence_tokens"] for row in paired)
                                                        / len(paired), 1),
            }
    answer_pairs = [row for row in paired if len(row["answers"]) == 2
                    and all(answer["correct"] is not None for answer in row["answers"])]
    output["answers"] = {"paired": len(answer_pairs)} | {
        policy: sum(answer["correct"] is True
                    for row in answer_pairs for answer in row["answers"] if answer["arm"] == policy)
        for policy in POLICIES[:2]
    }
    if answer_pairs:
        outcomes = [{answer["arm"]: answer["correct"] for answer in row["answers"]} for row in answer_pairs]
        output["answers"].update({
            "cross_encoder_only": sum(pair["cross_encoder"] and not pair["baseline"] for pair in outcomes),
            "baseline_only": sum(pair["baseline"] and not pair["cross_encoder"] for pair in outcomes),
        })
    timed = [(row["rerank_seconds"], {answer["arm"]: answer["answer_seconds"] for answer in row["answers"]})
             for row in paired if len(row["answers"]) == 2 and
             all(answer.get("hypothesis") and answer.get("answer_seconds") is not None for answer in row["answers"])]
    if timed:
        output["answer_latency"] = {
            "paired": len(timed),
            "median_baseline_seconds": round(median(times["baseline"] for _, times in timed), 2),
            "median_cross_encoder_seconds": round(median(rerank + times["cross_encoder"] for rerank, times in timed), 2),
            "median_paired_added_seconds": round(median(
                rerank + times["cross_encoder"] - times["baseline"] for rerank, times in timed), 2),
        }
    return output


def write_report(path, report):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(report, indent=2) + "\n")
    temp.replace(path)


def excluded_case_ids(paths):
    excluded = set()
    for path in paths:
        source = json.loads(path.read_text())
        if "manifest" in source:
            excluded.update(row["id"] for row in source["manifest"])
        else:
            excluded.update(source["case_ids"])
    return excluded


async def regrade_unscored(args, llm, prompt, cases, rows):
    by_id = {case["question_id"]: case for case in cases}
    for row in rows:
        for answer in row["answers"]:
            if answer["correct"] is not None or not answer["hypothesis"]:
                continue
            judge = MeasuredCalls(llm, args.answer_timeout, stream=True)
            started = time.monotonic()
            try:
                answer["correct"] = await judge_hypothesis(judge, prompt, by_id[row["id"]],
                                                           answer["hypothesis"], args.judge_model,
                                                           args.regrade_max_output_tokens)
            except (LLMError, TimeoutError):
                pass
            answer["regrade"] = {"seconds": round(time.monotonic() - started, 3), "usage": judge.metrics()}
            print(row["id"], answer["arm"], "regrade", answer["correct"], flush=True)


async def main(args):
    cases, oracle, prompt = load_cases(args, exclude_ids=excluded_case_ids(args.exclude_result))
    planned = plan_cases(cases, args.answer_per_stratum)
    sampled_ids = set(planned)
    if args.diagnostic and DIAGNOSTIC_ID not in sampled_ids:
        # The loader already verified this split. Keep this known failure outside the sample.
        with args.full.open() as source:
            cases.append(next(case for case in json.load(source) if case["question_id"] == DIAGNOSTIC_ID))
        planned[DIAGNOSTIC_ID] = True
    cfg = load_config({"wire_api": "chat"})
    args.reranker = args.reranker or cfg.models.rerank_model
    args.judge_model = args.judge_model or cfg.provider.model
    if not args.reranker:
        raise ValueError("configure a reranker model or pass --reranker")
    manifest = []
    answers = 0
    for case in cases:
        case_id = case["question_id"]
        if case["answer"] != oracle[case_id]["answer"] or case["question"] != oracle[case_id]["question"]:
            raise ValueError(f"Oracle record differs for {case_id}")
        answer = planned[case_id]
        manifest.append({"id": case_id, "stratum": stratum(case), "answer": answer,
                         "cross_encoder_first": answer and bool(answers % 2),
                         "diagnostic": case_id not in sampled_ids})
        answers += answer
    report = {"benchmark": "longmemeval-s-cross-encoder-rerank", "dataset_revision": DATASET,
              "grader_revision": GRADER, "model": cfg.provider.model, "judge_model": args.judge_model,
              "reranker": args.reranker, "seed": args.seed, "k": K, "candidate_pool": POOL_SIZE,
              "rerank_timeout": args.rerank_timeout, "answer_timeout": args.answer_timeout,
              "manifest": manifest, "rows": []}
    if args.exclude_result:
        report["excluded_manifests"] = [path.name for path in args.exclude_result]
    if args.concurrency > 1:
        report["concurrency"] = args.concurrency
    source = args.regrade_unscored or (args.result if args.resume else None)
    if args.regrade_unscored and source.resolve() == args.result.resolve():
        raise ValueError("Regrade output must have a different path from the original report")
    if source:
        previous = json.loads(source.read_text())
        if any(previous.get(key) != value for key, value in report.items() if key != "rows"):
            raise ValueError("Settings or manifest differ from the saved run")
        report["rows"] = previous["rows"]
    args.result.parent.mkdir(parents=True, exist_ok=True)
    if args.regrade_unscored:
        async with LLMClient(cfg) as llm:
            await regrade_unscored(args, llm, prompt, cases, report["rows"])
        report["regrade_of"] = source.name
        report["regrade_max_output_tokens"] = args.regrade_max_output_tokens
        report["summary"] = summarize([r for r in report["rows"] if r["id"] in sampled_ids])
        write_report(args.result, report)
        return
    completed = {row["id"] for row in report["rows"]}
    report["summary"] = summarize([r for r in report["rows"] if r["id"] in sampled_ids])
    write_report(args.result, report)
    pending = [(case, plan) for case, plan in zip(cases, manifest, strict=True) if plan["id"] not in completed]
    async with LLMClient(cfg) as llm:
        for start in range(0, len(pending), args.concurrency):
            batch = pending[start:start + args.concurrency]
            rows = await asyncio.gather(*(evaluate(args, llm, prompt, case, answer=plan["answer"],
                                                   reverse=plan["cross_encoder_first"]) for case, plan in batch))
            report["rows"].extend(rows)
            report["summary"] = summarize([r for r in report["rows"] if r["id"] in sampled_ids])
            write_report(args.result, report)
            for row in rows:
                print(row["id"], row.get("rerank_error", "ranked"), row["rerank_seconds"],
                      [(a["arm"], a["correct"]) for a in row["answers"]], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("full", type=Path)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("grader", type=Path)
    parser.add_argument("--strata", nargs="+", default=["knowledge-update", "temporal-reasoning", "multi-session"])
    parser.add_argument("--per-stratum", type=int, default=4)
    parser.add_argument("--answer-per-stratum", type=int, default=1)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--reranker")
    parser.add_argument("--judge-model")
    parser.add_argument("--rerank-timeout", type=float, default=45)
    parser.add_argument("--answer-timeout", type=float, default=60)
    parser.add_argument("--diagnostic", action="store_true")
    parser.add_argument("--exclude-result", type=Path, action="append", default=[],
                        help="exclude case IDs in an earlier run's manifest; repeat for several runs")
    parser.add_argument("--concurrency", type=int, default=1, help="maximum cases in flight")
    continuation = parser.add_mutually_exclusive_group()
    continuation.add_argument("--resume", action="store_true", help="continue a saved result with an identical manifest")
    continuation.add_argument("--regrade-unscored", type=Path, help="judge saved answers that lack a verdict")
    parser.add_argument("--regrade-max-output-tokens", type=int, default=2000)
    parser.add_argument("--result", type=Path, default=ROOT / "benchmarks/results/longmemeval_rerank.json")
    args = parser.parse_args()
    if args.per_stratum < 1 or not 0 <= args.answer_per_stratum <= args.per_stratum:
        parser.error("answer cases per stratum must be between zero and the positive sample size")
    if args.rerank_timeout <= 0 or args.answer_timeout <= 0:
        parser.error("timeouts must be positive")
    if args.concurrency < 1:
        parser.error("--concurrency must be positive")
    if args.regrade_max_output_tokens < 1:
        parser.error("--regrade-max-output-tokens must be positive")
    asyncio.run(main(args))
