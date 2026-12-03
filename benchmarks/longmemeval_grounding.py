"""Test instructions for dated evidence with identical LongMemEval oracle passages."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config
from argo.llm.client import LLMClient
from benchmarks.longmemeval_pilot import (
    DATASET, GRADER, SYSTEM, load_oracle_and_grader, render_session, score, sessions, stratum,
)
from benchmarks.longmemeval_rerank import write_report

CASES = {
    "e66b632c": "prior_error",
    "031748ae": "control",
    "dd2973ad": "prior_error",
    "27016adc": "control",
    "0a995998": "prior_error",
    "gpt4_2312f94c": "control",
    "19b5f2b3_abs": "control",
}
PROMPTS = {
    "baseline": SYSTEM,
    "dated_evidence": SYSTEM + (
        " Check the exact dated statements that support the answer. If a fact changed, favor the latest"
        " direct statement relevant to the question. For elapsed time, use the dates of the events."
        " For counts or comparisons, identify the relevant facts before combining them. Give the answer"
        " first and cite its source session labels, such as [S1], in a short evidence sentence."
        " For missing information, state what the history establishes if that helps explain the uncertainty."
    ),
}
REFERENCE = re.compile(r"\[S([1-9][0-9]*)\]")


def render_evidence(case):
    blocks = [f"[S{n}] {render_session(date, history)}"
              for n, (_, date, history) in enumerate(sessions(case), 1)]
    return "\n\n".join(blocks), len(blocks)


def cited_sources(answer, total):
    refs = sorted({int(number) for number in REFERENCE.findall(answer)})
    return {"cited_sessions": refs, "unknown_sessions": [number for number in refs if number > total]}


async def evaluate(args, llm, prompt, case, plan):
    evidence, total = render_evidence(case)
    answers = []
    for arm in plan["order"]:
        result = await score(llm, prompt, case, arm, evidence, args.timeout, args.judge_model,
                             system_prompt=PROMPTS[arm], judge_max_tokens=args.judge_max_tokens)
        answers.append(result | cited_sources(result["hypothesis"], total))
    return dict(id=case["question_id"], category=plan["category"], stratum=stratum(case),
                evidence_sha256=hashlib.sha256(evidence.encode()).hexdigest(),
                evidence_sessions=total, answers=answers)


def summarize(rows):
    pairs = [{answer["arm"]: answer["correct"] for answer in row["answers"]} for row in rows
             if len(row["answers"]) == 2 and all(answer["correct"] is not None for answer in row["answers"])]
    result = {"pairs": len(pairs),
              "baseline_correct": sum(pair["baseline"] for pair in pairs),
              "dated_evidence_correct": sum(pair["dated_evidence"] for pair in pairs),
              "dated_evidence_only": sum(pair["dated_evidence"] and not pair["baseline"] for pair in pairs),
              "baseline_only": sum(pair["baseline"] and not pair["dated_evidence"] for pair in pairs)}
    for arm in PROMPTS:
        answers = [answer for row in rows for answer in row["answers"] if answer["arm"] == arm]
        completed = [answer for answer in answers if answer["hypothesis"]]
        result[arm] = {
            "attempts": len(answers), "completed": len(completed),
            "with_citations": sum(bool(answer["cited_sessions"]) for answer in completed),
            "with_unknown_citations": sum(bool(answer["unknown_sessions"]) for answer in completed),
            "median_answer_seconds": round(median(answer["answer_seconds"] for answer in completed), 2)
            if completed else None,
        }
    return result


async def main(args):
    oracle, prompt = load_oracle_and_grader(args.oracle, args.grader)
    cfg = load_config({"wire_api": "chat"})
    manifest = [{"id": case_id, "category": category, "order": list(PROMPTS if index % 2 == 0 else reversed(PROMPTS))}
                for index, (case_id, category) in enumerate(CASES.items())]
    report = dict(benchmark="longmemeval-s-fixed-evidence-grounding", dataset_revision=DATASET,
                  grader_revision=GRADER, model=cfg.provider.model, judge_model=args.judge_model,
                  judge_max_tokens=args.judge_max_tokens, timeout=args.timeout, concurrency=args.concurrency,
                  prompts=PROMPTS, manifest=manifest, rows=[])
    source = args.retry_missing_answers or (args.result if args.resume else None)
    if args.retry_missing_answers and source.resolve() == args.result.resolve():
        raise ValueError("Retry output must differ from the original report")
    if source:
        saved = json.loads(source.read_text())
        ignored = {"rows", "timeout"} if args.retry_missing_answers else {"rows"}
        if any(saved.get(k) != v for k, v in report.items() if k not in ignored):
            raise ValueError("Settings or case manifest differ from the saved report")
        report["rows"] = saved["rows"]
    completed = {row["id"]: row for row in report["rows"]}
    if args.retry_missing_answers:
        report["retry_of"] = source.name
        report["original_timeout"] = saved["timeout"]
        pending = []
        for plan in manifest:
            order = [answer["arm"] for answer in completed[plan["id"]]["answers"] if not answer["hypothesis"]]
            if order:
                pending.append(plan | {"order": order})
    else:
        pending = [plan for plan in manifest if plan["id"] not in completed]
    args.result.parent.mkdir(parents=True, exist_ok=True)
    report["summary"] = summarize(report["rows"])
    write_report(args.result, report)
    async with LLMClient(cfg) as llm:
        for start in range(0, len(pending), args.concurrency):
            batch = pending[start:start + args.concurrency]
            rows = await asyncio.gather(*(evaluate(args, llm, prompt, oracle[plan["id"]], plan) for plan in batch))
            if args.retry_missing_answers:
                for row in rows:
                    original = completed[row["id"]]
                    if row["evidence_sha256"] != original["evidence_sha256"]:
                        raise ValueError(f"Evidence changed for {row['id']}")
                    replacements = {answer["arm"]: answer | {"generation_retry": True} for answer in row["answers"]}
                    original["answers"] = [replacements.get(answer["arm"], answer) for answer in original["answers"]]
            else:
                report["rows"].extend(rows)
            report["summary"] = summarize(report["rows"])
            write_report(args.result, report)
            for row in rows:
                print(row["id"], [(answer["arm"], answer["correct"]) for answer in row["answers"]], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("grader", type=Path)
    parser.add_argument("--judge-model", required=True)
    parser.add_argument("--judge-max-tokens", default=2000, type=int)
    parser.add_argument("--timeout", default=65, type=float)
    parser.add_argument("--concurrency", default=2, type=int)
    parser.add_argument("--result", type=Path, default=ROOT / "benchmarks/results/longmemeval_grounding.json")
    continuation = parser.add_mutually_exclusive_group()
    continuation.add_argument("--resume", action="store_true")
    continuation.add_argument("--retry-missing-answers", type=Path)
    args = parser.parse_args()
    if min(args.judge_max_tokens, args.timeout, args.concurrency) <= 0:
        parser.error("judge budget, timeout and concurrency must be positive")
    asyncio.run(main(args))
