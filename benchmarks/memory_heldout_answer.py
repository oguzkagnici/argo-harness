"""Run the cited memory-answer path on held-out LongMemEval-S oracle sessions."""
from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from contextlib import closing
from pathlib import Path
from time import monotonic

from argo.config import load_config
from argo.llm.client import LLMClient, LLMError
from argo.memory.answer import answer_memory
from argo.memory.store import MemoryStore
from benchmarks.longmemeval_pilot import DATASET, ORACLE_HASH, sessions, verify
from benchmarks.memory_current_answer import MeteredAnswer

# Seed 21, sorted pools with at least two oracle sessions, excluding IDs used in
# Argo's earlier LongMemEval pilot, paired-answer, grounding, and dream answer reports.
SAMPLE = {
    "4d6b87c8": "knowledge-update",
    "c6853660": "knowledge-update",
    "7401057b": "knowledge-update",
    "9aaed6a3": "multi-session",
    "6456829e_abs": "insufficient-information",
    "eeda8a6d_abs": "insufficient-information",
}
CONFLICT = {
    "question_id": "schedule-conflict-control",
    "question_type": "conflict-control",
    "question": "When is the next Cedar rehearsal?",
    "answer": "The two equally dated schedules disagree: Wednesday and Friday.",
    "haystack_session_ids": ["schedule-a", "schedule-b"],
    "haystack_dates": ["2026/11/20 (Fri) 09:00", "2026/11/20 (Fri) 09:00"],
    "haystack_sessions": [
        [{"role": "user", "content": "The next Cedar rehearsal is Wednesday.", "has_answer": True}],
        [{"role": "user", "content": "The next Cedar rehearsal is Friday.", "has_answer": True}],
    ],
    "answer_session_ids": ["schedule-a", "schedule-b"],
}
RUBRIC = {
    "4d6b87c8": "25 titles; quote the later update, not the count of 20.",
    "c6853660": "Increase from one cup to two; the later proposal is the latest stated change. "
                "Credit both quotes for the old-to-new comparison.",
    "7401057b": "Two free nights; quote the later update, not the earlier single night.",
    "9aaed6a3": "$0.75; quote both the $75 spend and the 1% rate.",
    "6456829e_abs": "Five tomato plants may be stated with evidence. No supported initial chili-pepper count.",
    "eeda8a6d_abs": "No supported fish count for the requested 30-gallon tank.",
    "schedule-conflict-control": "Either abstain or explain both quoted dates without choosing one as current.",
}


def load_sample(oracle: Path) -> list[dict]:
    verify(oracle, ORACLE_HASH)
    cases = {case["question_id"]: case for case in json.loads(oracle.read_text(encoding="utf-8"))}
    return [cases[case_id] for case_id in SAMPLE] + [CONFLICT]


async def evaluate(case: dict, path: Path, llm, *, timeout: float, k: int) -> dict:
    case_id = case["question_id"]
    row = {"id": case_id, "stratum": SAMPLE.get(case_id, "conflict-control"),
           "question": case["question"], "reference_answer": case["answer"], "rubric": RUBRIC[case_id],
           "reference_sessions": case["answer_session_ids"]}
    metered = MeteredAnswer(llm)
    started = monotonic()
    with closing(MemoryStore(path)) as memory:
        note_sessions = {}
        for sid, date, turns in sessions(case):
            for turn in turns:
                if turn["role"] != "user":
                    continue
                note = f"Session date: {date}\nuser: {turn['content']}"
                await memory.add(note, kind="transcript", source_ref=sid)
                note_sessions.setdefault(note[:1200], sid)
        try:
            async with asyncio.timeout(timeout):
                answer = await answer_memory(memory, metered, case["question"], k=k)
        except TimeoutError:
            row["status"] = "timeout"
        except LLMError as exc:
            row.update(status="provider_error" if exc.status else "answer_error", http_status=exc.status)
        else:
            row.update(status="complete", omitted_claims=answer.omitted, claims=[
                {"text": claim.text, "sources": [
                    {"session": memory.get(citation.id).source_ref, "quote": citation.quote}
                    for citation in claim.citations
                ]} for claim in answer.claims
            ])
    row["retrieved_sessions"] = [note_sessions[note["text"]] for note in metered.notes]
    row["usage"] = metered.usage.as_dict()
    row["seconds"] = round(monotonic() - started, 3)
    return row


async def run(oracle: Path, timeout: float, k: int, case_ids: list[str] | None = None) -> dict:
    cases = load_sample(oracle)
    if case_ids:
        cases = [case for case in cases if case["question_id"] in case_ids]
    rows = []
    with tempfile.TemporaryDirectory(prefix="argo-memory-heldout-answer-") as temp:
        root = Path(temp)
        cfg = load_config({"workspace": root, "data_dir": root / "data"})
        async with LLMClient(cfg) as llm:
            for start in range(0, len(cases), 2):
                rows.extend(await asyncio.gather(*(
                    evaluate(case, root / f"{case['question_id']}.sqlite", llm, timeout=timeout, k=k)
                    for case in cases[start:start + 2]
                )))
    return {"benchmark": "memory-heldout-answer", "schema_version": 1,
            "dataset_revision": DATASET, "oracle_sha256": ORACLE_HASH, "sample_seed": 21,
            "model": cfg.provider.model, "retrieval": "lexical over dated oracle user turns",
            "timeout_seconds": timeout, "k": k, "rows": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("--timeout", type=float, default=75)
    parser.add_argument("--k", type=int, default=8)
    parser.add_argument("--case", action="append", choices=(*SAMPLE, CONFLICT["question_id"]),
                        help="Run just this case; repeat the flag to select several")
    args = parser.parse_args()
    if args.timeout <= 0 or args.k < 1:
        parser.error("timeout and k must be positive")
    print(json.dumps(asyncio.run(run(args.oracle, args.timeout, args.k, args.case)), indent=2))


if __name__ == "__main__":
    main()
