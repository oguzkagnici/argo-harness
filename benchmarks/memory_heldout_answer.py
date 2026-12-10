"""Run the cited memory-answer path on held-out LongMemEval-S histories."""
from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from contextlib import AsyncExitStack, closing
from pathlib import Path
from time import monotonic

from argo.config import load_config
from argo.core.types import LLMResponse, Message, Usage
from argo.llm.client import LLMClient, LLMError
from argo.memory.answer import answer_memory
from argo.memory.store import MemoryStore
from benchmarks.longmemeval_pilot import DATASET, FULL_HASH, ORACLE_HASH, sessions, verify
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
# These current-value questions need the later update. The coffee comparison and
# cashback calculation need both labeled user turns.
LATEST_ONLY = {"4d6b87c8", "7401057b"}


def load_sample(path: Path, *, full: bool = False) -> list[dict]:
    verify(path, FULL_HASH if full else ORACLE_HASH)
    cases = {case["question_id"]: case for case in json.loads(path.read_text(encoding="utf-8"))
             if case["question_id"] in SAMPLE}
    sample = [cases[case_id] for case_id in SAMPLE]
    return sample if full else sample + [CONFLICT]


async def evaluate(case: dict, path: Path, llm, *, timeout: float, k: int,
                   retrieval_only: bool = False) -> dict:
    case_id = case["question_id"]
    row = {"id": case_id, "stratum": SAMPLE.get(case_id, "conflict-control"),
           "question": case["question"], "reference_answer": case["answer"], "rubric": RUBRIC[case_id],
           "reference_sessions": case["answer_session_ids"]}
    metered = MeteredAnswer(llm)
    started = monotonic()
    with closing(MemoryStore(path)) as memory:
        note_turns = {}
        labeled_turns = []
        reference_sessions = set(case["answer_session_ids"])
        for sid, date, turns in sessions(case):
            for index, turn in enumerate(turns):
                if turn["role"] != "user":
                    continue
                content = turn["content"].rstrip()
                note = f"Session date: {date}\nuser: {content}"
                await memory.add(note, kind="transcript", source_ref=sid)
                note_turns.setdefault(note[:1200], (sid, index))
                if sid in reference_sessions and turn.get("has_answer"):
                    labeled_turns.append((sid, index, date, note))
        try:
            async with asyncio.timeout(timeout):
                answer = await answer_memory(memory, metered, case["question"], k=k)
        except TimeoutError:
            row["status"] = "timeout"
        except LLMError as exc:
            row.update(status="provider_error" if exc.status else "answer_error", http_status=exc.status)
        else:
            row.update(status="retrieval_only" if retrieval_only else "complete",
                       omitted_claims=answer.omitted, claims=[
                {"text": claim.text, "sources": [
                    {"session": memory.get(citation.id).source_ref, "quote": citation.quote}
                    for citation in claim.citations
                ]} for claim in answer.claims
            ])
    retrieved = {note_turns[note["text"]]: (rank, note["text"]) for rank, note in enumerate(metered.notes, 1)}
    labels = []
    latest = max((date for _, _, date, _ in labeled_turns), default=None)
    for sid, index, date, text in labeled_turns:
        hit = retrieved.get((sid, index))
        labels.append({"session": sid, "turn": index, "date": date, "rank": hit[0] if hit else None,
                       "complete": hit is not None and hit[1] == text,
                       "required": (row["stratum"] in {"knowledge-update", "multi-session"}
                                    and (case_id not in LATEST_ONLY or date == latest))})
    required = [label for label in labels if label["required"]]
    row["history_sessions"] = len(case["haystack_sessions"])
    row["retrieved_sessions"] = [sid for sid, _ in retrieved]
    row["labeled_user_turns"] = labels
    row["required_turns_complete"] = all(label["complete"] for label in required) if required else None
    row["usage"] = metered.usage.as_dict()
    row["seconds"] = round(monotonic() - started, 3)
    return row


class RetrievalProbe:
    def __init__(self, cfg):
        self.cfg = cfg

    async def collect_stream(self, messages, **kwargs):
        return LLMResponse(message=Message(role="assistant", content='{"claims": []}'), usage=Usage())


async def run(history: Path, timeout: float, k: int, case_ids: list[str] | None = None, *,
              full: bool = False, retrieval_only: bool = False) -> dict:
    cases = load_sample(history, full=full)
    if case_ids:
        cases = [case for case in cases if case["question_id"] in case_ids]
    rows = []
    with tempfile.TemporaryDirectory(prefix="argo-memory-heldout-answer-") as temp:
        root = Path(temp)
        cfg = load_config({"workspace": root, "data_dir": root / "data"})
        async with AsyncExitStack() as stack:
            llm = RetrievalProbe(cfg) if retrieval_only else await stack.enter_async_context(LLMClient(cfg))
            for start in range(0, len(cases), 2):
                rows.extend(await asyncio.gather(*(
                    evaluate(case, root / f"{case['question_id']}.sqlite", llm, timeout=timeout, k=k,
                             retrieval_only=retrieval_only)
                    for case in cases[start:start + 2]
                )))
    return {"benchmark": "memory-heldout-answer", "schema_version": 2,
            "dataset_revision": DATASET, "history_sha256": FULL_HASH if full else ORACLE_HASH,
            "history": "full" if full else "oracle", "sample_seed": 21,
            "model": None if retrieval_only else cfg.provider.model, "retrieval": "lexical over dated user turns",
            "timeout_seconds": timeout, "k": k, "rows": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path, help="Pinned oracle JSON, or the cleaned split with --full")
    parser.add_argument("--full", action="store_true", help="Use full histories and omit the synthetic control")
    parser.add_argument("--retrieval-only", action="store_true", help="Inspect the supplied notes without model calls")
    parser.add_argument("--timeout", type=float, default=75)
    parser.add_argument("--k", type=int, default=8)
    parser.add_argument("--case", action="append", choices=(*SAMPLE, CONFLICT["question_id"]),
                        help="Run just this case; repeat the flag to select several")
    args = parser.parse_args()
    if args.timeout <= 0 or args.k < 1:
        parser.error("timeout and k must be positive")
    if args.full and CONFLICT["question_id"] in (args.case or ()):
        parser.error("the synthetic conflict control is only available with oracle histories")
    print(json.dumps(asyncio.run(run(args.history, args.timeout, args.k, args.case, full=args.full,
                                   retrieval_only=args.retrieval_only)), indent=2))


if __name__ == "__main__":
    main()
