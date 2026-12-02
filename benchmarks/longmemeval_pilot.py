"""Compare Argo's lexical memory, dreaming, full history, and evidence-only context."""
from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import json
import random
import sys
import tempfile
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config
from argo.core.tokens import estimate_tokens
from argo.core.types import Message
from argo.llm.client import LLMClient, LLMError
from argo.memory.dream import DreamEngine
from argo.memory.retrieval import chunk_text
from argo.memory.store import MemoryStore
from benchmarks.context_bench import MeasuredCalls

DATASET = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
GRADER = "9e0b455f4ef0e2ab8f2e582289761153549043fc"
FULL_HASH = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
ORACLE_HASH = "821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c"
GRADER_HASH = "ecce9c4c79dc89d99534ac17b383a5cbb5b9f0c69ee98adaf0684742e3d95251"
SYSTEM = ("Answer the question from the dated conversation history. If the information is missing, "
          "say that the history does not answer it. Give a concise answer.")
ARMS = ("retrieval", "retrieval_dream", "oracle", "full")


def verify(path, expected_hash):
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected_hash:
            raise ValueError(f"{path.name} does not match the pinned upstream file")


def stratum(case):
    return "abstention" if "_abs" in case["question_id"] else case["question_type"]


def sample_cases(cases, strata, count, seed):
    rng = random.Random(seed)
    groups = {}
    for item in cases:
        groups.setdefault(stratum(item), []).append(item)
    chosen = []
    for group in strata or sorted(groups):
        pool = sorted(groups.get(group, []), key=lambda item: item["question_id"])
        if count > len(pool):
            raise ValueError(f"{group}: requested {count} cases from {len(pool)}")
        chosen.extend(rng.sample(pool, count))
    return chosen


def load_cases(args):
    verify(args.full, FULL_HASH)
    verify(args.oracle, ORACLE_HASH)
    verify(args.grader, GRADER_HASH)
    with args.full.open() as source:
        cases = sample_cases(json.load(source), args.strata, args.per_stratum, args.seed)
    with args.oracle.open() as source:
        oracle = {item["question_id"]: item for item in json.load(source)}
    # Load just the upstream pure prompt function. CLI/SDK setup is handled by Argo.
    tree = ast.parse(args.grader.read_text())
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "get_anscheck_prompt")
    namespace = {}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(args.grader), "exec"), namespace)
    return cases, oracle, namespace["get_anscheck_prompt"]


def sessions(case):
    return zip(case["haystack_session_ids"], case["haystack_dates"], case["haystack_sessions"], strict=True)


def render_session(date, turns):
    return f"Session date: {date}\n" + "\n".join(f'{turn["role"]}: {turn["content"]}' for turn in turns)


def render_history(case):
    return "\n\n".join(render_session(date, turns) for _, date, turns in sessions(case))


async def ingest(store, case, *, log_transcripts=True):
    for sid, date, turns in sessions(case):
        text = render_session(date, turns)
        for chunk in chunk_text(text):
            await store.add(chunk.text, kind="transcript", title=f"Session date: {date}",
                            source="longmemeval", source_ref=sid, embed_now=False)
        if log_transcripts:
            store.log(sid, "system", f"Session date: {date}")
            for turn in turns:
                store.log(sid, turn["role"], turn["content"])


def select_session_ranks(sessions: list[str | None], k: int, cap: int) -> list[int]:
    """Prefer distinct sessions, filling any remaining slots from the skipped ranks."""
    selected, skipped = [], []
    counts: Counter[str] = Counter()
    for index, sid in enumerate(sessions):
        if sid is not None:
            if counts[sid] >= cap:
                skipped.append(index)
                continue
            counts[sid] += 1
        selected.append(index)
        if len(selected) == k:
            break
    return (selected + skipped)[:k]


async def retrieve(store, case, k, max_chunks_per_session=None):
    pool = max(k, 40) if max_chunks_per_session else 40
    hits = await store.retrieve(case["question"], k=pool if max_chunks_per_session else k,
                                include_files=False, rerank=False, candidate_pool=pool)
    items = [store.get(hit.id) for hit in hits]
    session_ids = [item.source_ref if item and item.source == "longmemeval" else None for item in items]
    if max_chunks_per_session:
        selected = select_session_ranks(session_ids, k, max_chunks_per_session)
        hits = [hits[index] for index in selected]
        session_ids = [session_ids[index] for index in selected]
    required = set(case.get("answer_session_ids", []))
    coverage = {"matched": len(required.intersection(session_ids)), "total": len(required)}
    return "\n\n".join(hit.text for hit in hits), coverage


async def score(llm, prompt_fn, case, arm, evidence, timeout, judge):
    started = time.monotonic()
    answer_call = MeasuredCalls(llm, timeout, stream=True)
    judge_call = MeasuredCalls(llm, timeout, stream=True)
    question = f'Date: {case["question_date"]}\nQuestion: {case["question"]}'
    user = f"<history>\n{evidence}\n</history>\n\n{question}"
    answer, verdict = "", None
    try:
        response = await answer_call.chat([Message(role="system", content=SYSTEM),
                                           Message(role="user", content=user)], temperature=0, max_tokens=1200)
        answer = (response.message.content or "").strip()
        if answer:
            prompt = prompt_fn(case["question_type"], case["question"], case["answer"], answer,
                               abstention=stratum(case) == "abstention")
            result = await judge_call.chat([Message(role="user", content=prompt)], model=judge,
                                           temperature=0, max_tokens=800)
            label = (result.message.content or "").strip().lower().rstrip(".")
            if label in {"yes", "no"}:
                verdict = label == "yes"
            elif label:
                judge_call.errors.append("invalid_verdict")
    except (LLMError, TimeoutError):
        pass
    return dict(id=case["question_id"], stratum=stratum(case), arm=arm, correct=verdict,
                hypothesis=answer, estimated_input_tokens=estimate_tokens(user),
                answer_usage=answer_call.metrics(), judge_usage=judge_call.metrics(),
                seconds=round(time.monotonic() - started, 2))


async def case_rows(args, cfg, llm, prompt, case, oracle, arms):
    with tempfile.TemporaryDirectory(prefix="argo-longmemeval-") as tmp:
        store = MemoryStore(Path(tmp) / "memory.sqlite")
        try:
            if arms & {"retrieval", "retrieval_dream"}:
                await ingest(store, case)
                evidence, coverage = await retrieve(store, case, args.k, args.max_chunks_per_session)
                if "retrieval" in arms:
                    row = await score(llm, prompt, case, "retrieval", evidence, args.timeout, args.judge_model)
                    yield row | {"labeled_source_sessions": coverage}
                if "retrieval_dream" in arms:
                    yield await dream_row(args, cfg, llm, prompt, case, store)
        finally:
            store.close()
    if "oracle" in arms:
        yield await score(llm, prompt, case, "oracle", render_history(oracle), args.timeout, args.judge_model)
    if "full" in arms:
        yield await score(llm, prompt, case, "full", render_history(case), args.timeout, args.judge_model)


async def dream_row(args, cfg, llm, prompt, case, store):
    dream_client = llm
    if args.dream_reasoning_effort:
        dream_cfg = replace(cfg, models=replace(cfg.models, reasoning_effort=args.dream_reasoning_effort))
        dream_client = LLMClient(dream_cfg, client=llm.client)
    dream = MeasuredCalls(dream_client, args.timeout, stream=True)
    started = time.monotonic()
    transcript_chars = None
    try:
        report = await DreamEngine(store, dream, cfg).run(apply=True, transcript_chars=args.dream_transcript_chars)
        status = report.status
        transcript_chars = report.details["transcript_chars"]
    except (LLMError, TimeoutError):
        status = "error"
    dream_seconds = round(time.monotonic() - started, 2)
    if status == "applied":
        evidence, coverage = await retrieve(store, case, args.k, args.max_chunks_per_session)
        row = await score(llm, prompt, case, "retrieval_dream", evidence, args.timeout, args.judge_model)
        row["labeled_source_sessions"] = coverage
    else:
        row = dict(id=case["question_id"], stratum=stratum(case), arm="retrieval_dream",
                   correct=None, hypothesis="")
    row.update(dream_status=status, dream_usage=dream.metrics(), dream_seconds=dream_seconds,
               rendered_transcript_chars=transcript_chars)
    return row


async def main(args):
    cases, oracle, prompt = load_cases(args)
    for case in cases:
        control = oracle[case["question_id"]]
        assert case["question"] == control["question"] and case["answer"] == control["answer"]
        assert prompt(case["question_type"], case["question"], case["answer"], "fixture",
                      abstention=stratum(case) == "abstention")
    ids = {case["question_id"]: stratum(case) for case in cases}
    if args.self_check:
        print(f"Verified pinned inputs and paired oracle records: {ids}")
        return
    cfg = load_config({"wire_api": "chat"})
    cfg.models.max_output_tokens = 2200
    args.judge_model = args.judge_model or cfg.provider.model
    report = dict(benchmark="longmemeval-s-pilot", dataset_revision=DATASET, grader_revision=GRADER,
                  seed=args.seed, model=cfg.provider.model, judge_model=args.judge_model, k=args.k,
                  timeout=args.timeout, case_ids=ids, rows=[])
    report["dream_reasoning_effort"] = args.dream_reasoning_effort
    report["dream_transcript_chars"] = args.dream_transcript_chars
    report["max_chunks_per_session"] = args.max_chunks_per_session
    plan = {case_id: set(args.arms) for case_id in ids}
    if args.retry_unscored:
        if args.result.resolve() == args.retry_unscored.resolve():
            raise ValueError("Retry output must have a different path from the original report")
        original = json.loads(args.retry_unscored.read_text())
        settings = ("benchmark", "dataset_revision", "grader_revision", "seed", "model",
                    "judge_model", "k", "case_ids", "dream_reasoning_effort", "max_chunks_per_session")
        for key in settings:
            if original.get(key) != report[key]:
                raise ValueError(f"Retry differs from the original on {key}")
        if original.get("dream_transcript_chars", 60_000) != args.dream_transcript_chars:
            raise ValueError("Retry differs from the original transcript budget")
        for row in original["rows"]:
            if row["correct"] is not None:
                plan[row["id"]].discard(row["arm"])
        report["retry_of"] = args.retry_unscored.name
    args.result.parent.mkdir(parents=True, exist_ok=True)
    args.result.write_text(json.dumps(report, indent=2) + "\n")
    async with LLMClient(cfg) as llm:
        for case in cases:
            async for row in case_rows(args, cfg, llm, prompt, case, oracle[case["question_id"]],
                                       plan[case["question_id"]]):
                report["rows"].append(row)
                args.result.write_text(json.dumps(report, indent=2) + "\n")
                print(row["id"], row["arm"], row["correct"], row.get("seconds"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("full", type=Path)
    parser.add_argument("oracle", type=Path)
    parser.add_argument("grader", type=Path)
    parser.add_argument("--strata", nargs="+", default=["knowledge-update", "abstention"])
    parser.add_argument("--per-stratum", type=int, default=1)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--k", type=int, default=8)
    parser.add_argument("--max-chunks-per-session", type=int, choices=(1, 2),
                        help="prefer no more than this many chunks from each raw source session")
    parser.add_argument("--timeout", type=float, default=65)
    parser.add_argument("--judge-model")
    parser.add_argument("--arms", nargs="+", choices=ARMS, default=ARMS)
    parser.add_argument("--dream-reasoning-effort", help="override reasoning effort for dream generation only")
    parser.add_argument("--dream-transcript-chars", type=int, default=60_000,
                        help="character budget for transcript bodies in the dream prompt")
    parser.add_argument("--retry-unscored", type=Path, help="retry only missing or unscored arms from a report")
    parser.add_argument("--result", type=Path, default=ROOT / "benchmarks/results/longmemeval_pilot.json")
    parser.add_argument("--self-check", action="store_true")
    args = parser.parse_args()
    if args.per_stratum < 1 or args.k < 1 or args.timeout <= 0 or args.dream_transcript_chars < 1:
        parser.error("--per-stratum, --k, --timeout, and --dream-transcript-chars must be positive")
    asyncio.run(main(args))
