"""Compare Argo's lexical memory, dreaming, full history, and evidence-only context."""
from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import json
import random
import re
import sys
import tempfile
import time
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date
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
DEFAULT_ARMS = ("retrieval", "retrieval_dream", "oracle", "full")
ARMS = (*DEFAULT_ARMS, "retrieval_timestamp")
DEFAULT_DREAM_OUTPUT_TOKENS = 2200
NEIGHBOR_POLICIES = ("lexical_anchors", "distinct_anchors")
TIMESTAMP_POLICIES = ("recency_all", "recency_current")
CURRENT_QUERY = re.compile(r"\b(?:current(?:ly)?|latest|recent(?:ly)?|now|newest|last updated)\b", re.I)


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


def load_cases(args, *, exclude_ids=()):
    verify(args.full, FULL_HASH)
    with args.full.open() as source:
        eligible = [case for case in json.load(source) if case["question_id"] not in exclude_ids]
        cases = sample_cases(eligible, args.strata, args.per_stratum, args.seed)
    oracle, prompt = load_oracle_and_grader(args.oracle, args.grader)
    return cases, oracle, prompt


def load_oracle_and_grader(oracle_path, grader_path):
    verify(oracle_path, ORACLE_HASH)
    verify(grader_path, GRADER_HASH)
    with oracle_path.open() as source:
        oracle = {item["question_id"]: item for item in json.load(source)}
    # Load just the upstream pure prompt function. CLI/SDK setup is handled by Argo.
    tree = ast.parse(grader_path.read_text())
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "get_anscheck_prompt")
    namespace = {}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(grader_path), "exec"), namespace)
    return oracle, namespace["get_anscheck_prompt"]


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


@dataclass(frozen=True)
class Passage:
    session_id: str | None
    text: str


async def ranked_passages(store, question, k, pool=40):
    hits = await store.retrieve(question, k=k, include_files=False, rerank=False, candidate_pool=pool)
    passages = []
    for hit in hits:
        item = store.get(hit.id)
        sid = item.source_ref if item and item.source == "longmemeval" else None
        passages.append(Passage(sid, hit.text))
    return passages


def passage_context(passages):
    return "\n\n".join(passage.text for passage in passages)


def labeled_turns(case):
    gold = set(case.get("answer_session_ids", []))
    return [(sid, "\n".join(f'{turn["role"]}: {turn["content"]}'.splitlines()).strip())
            for sid, _, history in sessions(case) if sid in gold
            for turn in history if turn.get("has_answer") is True]


def complete_turn_count(selection, turns):
    return sum(any(sid == source and turn in passage for source, passage in selection) for sid, turn in turns)


def fit_passages(priority, budget):
    selected = []
    for passage in dict.fromkeys(priority):
        if estimate_tokens(passage_context([*selected, passage])) <= budget:
            selected.append(passage)
    return selected


def rerank_timestamps(case, baseline, candidates, policy):
    if policy == "recency_current" and not CURRENT_QUERY.search(case["question"]):
        return baseline
    question_day = date.fromisoformat(case["question_date"][:10].replace("/", "-"))
    session_days = {sid: date.fromisoformat(stamp[:10].replace("/", "-"))
                    for sid, stamp in zip(case["haystack_session_ids"], case["haystack_dates"], strict=True)}

    def priority(row):
        rank, passage = row
        day = session_days.get(passage.session_id)
        if day is None or day > question_day:
            return rank
        return rank - 8 * 2 ** (-((question_day - day).days / 30))

    ranked = [passage for _, passage in sorted(enumerate(candidates), key=priority)]
    return fit_passages(ranked, estimate_tokens(passage_context(baseline)))[:len(baseline)]


def expand_neighbors(case, baseline, candidates, k, policy):
    anchor_count = max(1, k // 2)
    if policy == "distinct_anchors":
        indices = select_session_ranks([p.session_id for p in candidates], anchor_count, 1)
        anchors = [candidates[index] for index in indices]
    else:
        anchors = baseline[:anchor_count]
    anchored_sessions = {passage.session_id for passage in anchors}
    adjacent = {}
    for sid, date, turns in sessions(case):
        if sid not in anchored_sessions:
            continue
        passages = [Passage(sid, f"Session date: {date}\n{chunk.text}")
                    for chunk in chunk_text(render_session(date, turns))]
        for index, passage in enumerate(passages):
            previous = passages[index - 1:index] if index else []
            adjacent[passage] = previous + passages[index + 1:index + 2]
    neighbors = [neighbor for anchor in anchors for neighbor in adjacent.get(anchor, [])]
    return fit_passages([*anchors, *neighbors, *baseline, *candidates], estimate_tokens(passage_context(baseline)))


async def retrieve(store, case, k, max_chunks_per_session=None, neighbor_policy=None):
    pool = max(k, 40) if max_chunks_per_session or neighbor_policy else 40
    if neighbor_policy:
        # Both rankings start from the same access counts.
        with closing(MemoryStore(":memory:")) as snapshot:
            store.db.backup(snapshot.db)
            baseline = await ranked_passages(snapshot, case["question"], k, pool)
        candidates = await ranked_passages(store, case["question"], pool, pool)
        passages = expand_neighbors(case, baseline, candidates, k, neighbor_policy)
    else:
        passages = await ranked_passages(store, case["question"], pool if max_chunks_per_session else k, pool)
    if max_chunks_per_session:
        selected = select_session_ranks([p.session_id for p in passages], k, max_chunks_per_session)
        passages = [passages[index] for index in selected]
    required = set(case.get("answer_session_ids", []))
    coverage = {"matched": len(required.intersection(p.session_id for p in passages)), "total": len(required)}
    return passage_context(passages), coverage


async def judge_hypothesis(judge_call, prompt_fn, case, answer, judge, max_tokens=800):
    prompt = prompt_fn(case["question_type"], case["question"], case["answer"], answer,
                       abstention=stratum(case) == "abstention")
    result = await judge_call.chat([Message(role="user", content=prompt)], model=judge,
                                   temperature=0, max_tokens=max_tokens)
    label = (result.message.content or "").strip().lower().rstrip(".")
    if label in {"yes", "no"}:
        return label == "yes"
    if label:
        judge_call.errors.append("invalid_verdict")
    return None


async def score(llm, prompt_fn, case, arm, evidence, timeout, judge, *, system_prompt=SYSTEM, judge_max_tokens=800):
    started = time.monotonic()
    answer_call = MeasuredCalls(llm, timeout, stream=True)
    judge_call = MeasuredCalls(llm, timeout, stream=True)
    question = f'Date: {case["question_date"]}\nQuestion: {case["question"]}'
    user = f"<history>\n{evidence}\n</history>\n\n{question}"
    answer, verdict = "", None
    answer_seconds = judge_seconds = None
    try:
        try:
            response = await answer_call.chat([Message(role="system", content=system_prompt),
                                               Message(role="user", content=user)], temperature=0, max_tokens=1200)
        finally:
            answer_seconds = round(time.monotonic() - started, 3)
        answer = (response.message.content or "").strip()
        if answer:
            judge_started = time.monotonic()
            try:
                verdict = await judge_hypothesis(judge_call, prompt_fn, case, answer, judge, judge_max_tokens)
            finally:
                judge_seconds = round(time.monotonic() - judge_started, 3)
    except (LLMError, TimeoutError):
        pass
    return dict(id=case["question_id"], stratum=stratum(case), arm=arm, correct=verdict,
                hypothesis=answer, estimated_input_tokens=estimate_tokens(user),
                answer_usage=answer_call.metrics(), judge_usage=judge_call.metrics(),
                answer_seconds=answer_seconds, judge_seconds=judge_seconds,
                seconds=round(time.monotonic() - started, 2))


async def case_rows(args, cfg, llm, prompt, case, oracle, arms, *, timestamp_first=False):
    if not arms:
        return
    if "retrieval_timestamp" in args.arms:
        with closing(MemoryStore(":memory:")) as store, closing(MemoryStore(":memory:")) as snapshot:
            await ingest(store, case, log_transcripts=False)
            store.db.backup(snapshot.db)
            baseline = await ranked_passages(snapshot, case["question"], args.k)
            candidates = await ranked_passages(store, case["question"], 40)
        ranked = rerank_timestamps(case, baseline, candidates, args.timestamp_policy)
        options = [("retrieval", baseline), ("retrieval_timestamp", ranked)]
        if timestamp_first:
            options.reverse()
        turns = labeled_turns(case)
        gold = set(case["answer_session_ids"])
        for arm, passages in options:
            if arm not in arms:
                continue
            row = await score(llm, prompt, case, arm, passage_context(passages), args.timeout, args.judge_model)
            yield row | {
                "estimated_evidence_tokens": estimate_tokens(passage_context(passages)),
                "labeled_source_sessions": {"matched": len(gold.intersection(p.session_id for p in passages)),
                                            "total": len(gold)},
                "labeled_turns": {"matched": complete_turn_count([(p.session_id, p.text) for p in passages], turns),
                                  "total": len(turns)},
            }
        return
    with tempfile.TemporaryDirectory(prefix="argo-longmemeval-") as tmp:
        store = MemoryStore(Path(tmp) / "memory.sqlite")
        try:
            if arms & {"retrieval", "retrieval_dream"}:
                await ingest(store, case)
                evidence, coverage = await retrieve(store, case, args.k, args.max_chunks_per_session,
                                                    args.neighbor_policy)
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
    dream_cfg = replace(cfg, models=replace(
        cfg.models, max_output_tokens=args.dream_max_output_tokens,
        reasoning_effort=args.dream_reasoning_effort or cfg.models.reasoning_effort,
    ))
    dream = MeasuredCalls(LLMClient(dream_cfg, client=llm.client), args.timeout, stream=True)
    started = time.monotonic()
    transcript_chars = None
    try:
        report = await DreamEngine(store, dream, dream_cfg).run(apply=True, transcript_chars=args.dream_transcript_chars)
        status = report.status
        transcript_chars = report.details["transcript_chars"]
    except (LLMError, TimeoutError):
        status = "error"
    dream_seconds = round(time.monotonic() - started, 2)
    if status == "applied":
        evidence, coverage = await retrieve(store, case, args.k, args.max_chunks_per_session, args.neighbor_policy)
        row = await score(llm, prompt, case, "retrieval_dream", evidence, args.timeout, args.judge_model)
        row["labeled_source_sessions"] = coverage
    else:
        row = dict(id=case["question_id"], stratum=stratum(case), arm="retrieval_dream",
                   correct=None, hypothesis="")
    row.update(dream_status=status, dream_usage=dream.metrics(), dream_seconds=dream_seconds,
               dream_finish_reasons=dream.finish_reasons, rendered_transcript_chars=transcript_chars)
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
    args.judge_model = args.judge_model or cfg.provider.model
    report = dict(benchmark="longmemeval-s-pilot", dataset_revision=DATASET, grader_revision=GRADER,
                  seed=args.seed, model=cfg.provider.model, judge_model=args.judge_model, k=args.k,
                  timeout=args.timeout, case_ids=ids, rows=[])
    report["dream_reasoning_effort"] = args.dream_reasoning_effort
    report["dream_transcript_chars"] = args.dream_transcript_chars
    report["dream_max_output_tokens"] = args.dream_max_output_tokens
    report["max_chunks_per_session"] = args.max_chunks_per_session
    report["neighbor_policy"] = args.neighbor_policy
    report["timestamp_policy"] = args.timestamp_policy if "retrieval_timestamp" in args.arms else None
    plan = {case_id: set(args.arms) for case_id in ids}
    if args.retry_unscored:
        if args.result.resolve() == args.retry_unscored.resolve():
            raise ValueError("Retry output must have a different path from the original report")
        original = json.loads(args.retry_unscored.read_text())
        settings = ("benchmark", "dataset_revision", "grader_revision", "seed", "model",
                    "judge_model", "k", "case_ids", "dream_reasoning_effort", "max_chunks_per_session",
                    "neighbor_policy", "timestamp_policy")
        for key in settings:
            if original.get(key) != report[key]:
                raise ValueError(f"Retry differs from the original on {key}")
        if original.get("dream_transcript_chars", 60_000) != args.dream_transcript_chars:
            raise ValueError("Retry differs from the original transcript budget")
        if original.get("dream_max_output_tokens", DEFAULT_DREAM_OUTPUT_TOKENS) != args.dream_max_output_tokens:
            raise ValueError("Retry differs from the original dream output budget")
        for row in original["rows"]:
            if row["correct"] is not None:
                plan[row["id"]].discard(row["arm"])
        report["retry_of"] = args.retry_unscored.name
    args.result.parent.mkdir(parents=True, exist_ok=True)
    args.result.write_text(json.dumps(report, indent=2) + "\n")
    async with LLMClient(cfg) as llm:
        for index, case in enumerate(cases):
            async for row in case_rows(args, cfg, llm, prompt, case, oracle[case["question_id"]],
                                       plan[case["question_id"]], timestamp_first=index % 2 == 1):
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
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--max-chunks-per-session", type=int, choices=(1, 2),
                           help="prefer no more than this many chunks from each raw source session")
    selection.add_argument("--neighbor-policy", choices=NEIGHBOR_POLICIES,
                           help="include neighboring chunks within the baseline evidence token budget")
    parser.add_argument("--timeout", type=float, default=65)
    parser.add_argument("--judge-model")
    parser.add_argument("--arms", nargs="+", choices=ARMS, default=DEFAULT_ARMS)
    parser.add_argument("--timestamp-policy", choices=TIMESTAMP_POLICIES, default="recency_current")
    parser.add_argument("--dream-reasoning-effort", help="override reasoning effort for dream generation only")
    parser.add_argument("--dream-transcript-chars", type=int, default=60_000,
                        help="character budget for transcript bodies in the dream prompt")
    parser.add_argument("--dream-max-output-tokens", type=int, default=DEFAULT_DREAM_OUTPUT_TOKENS,
                        help="completion token budget for dream generation only")
    parser.add_argument("--retry-unscored", type=Path, help="retry only missing or unscored arms from a report")
    parser.add_argument("--result", type=Path, default=ROOT / "benchmarks/results/longmemeval_pilot.json")
    parser.add_argument("--self-check", action="store_true")
    args = parser.parse_args()
    if args.per_stratum < 1 or args.k < 1 or args.timeout <= 0 or args.dream_transcript_chars < 1:
        parser.error("--per-stratum, --k, --timeout, and --dream-transcript-chars must be positive")
    if not 1 <= args.dream_max_output_tokens <= 16_000:
        parser.error("--dream-max-output-tokens must be between 1 and 16000")
    if "retrieval_timestamp" in args.arms and (set(args.arms) - {"retrieval", "retrieval_timestamp"}
                                               or args.max_chunks_per_session or args.neighbor_policy
                                               or args.k > 40):
        parser.error("timestamp retrieval pairs with plain lexical retrieval at k up to 40")
    asyncio.run(main(args))
