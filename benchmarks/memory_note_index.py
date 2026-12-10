"""Small paired pilot for the optional memory note index. Uses synthetic memory only."""
from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from pathlib import Path
from time import monotonic

from argo.config import load_config
from argo.core.agent import Agent
from argo.core.tokens import estimate_messages
from argo.memory.store import MemoryStore
from benchmarks.stats import paired_summary

CASES = (
    ("direct", "What is the current Orchid backup verification code?", "ORC-417",
     "The current Orchid backup verification code is ORC-417."),
    ("alias", "What is the current verification code for the overnight mirror?", "LYR-265",
     "The Lyra replication job currently uses the code LYR-265."),
)
STRESS_CASES = (
    ("lexical_miss", "Which token should I use for the midnight greenhouse drill?", "SFR-603",
     "The active Saffron credential is SFR-603."),
    ("superseded", "My Vela handover lists VEL-112. What is the current Vela maintenance code?",
     "VEL-824", "The current Vela maintenance code is VEL-824."),
)
STALE_CODES = {"superseded": "VEL-112"}
OUTPUT_REQUEST = "\nReply with two plain text lines: Code: <code> and Quote: <verbatim supporting sentence>."
METRICS = {"correct": False, "supported_quote": False, "initial_message_tokens": True,
           "total_tokens": True, "tool_calls": True, "seconds": True, "stale_answer": True}


async def seed_snapshot(snapshot: MemoryStore, suite: str) -> None:
    if suite == "pilot":
        await snapshot.add("The overnight mirror is maintained by the Lyra replication job.",
                           layer="profile")
        await snapshot.add(CASES[0][3], title="Orchid backup verification", importance=0.9)
        await snapshot.add(CASES[1][3], title="Lyra replication", importance=0.9)
        old = await snapshot.add("The retired Lyra verification code was LYR-112.",
                                 title="Lyra replication, previous run", importance=0.9)
        snapshot.archive(old)
    else:
        await snapshot.add("The midnight greenhouse drill follows the Saffron rotation.",
                           layer="profile")
        await snapshot.add(STRESS_CASES[0][3], title="Saffron rotation", importance=0.9)
        old = await snapshot.add("The current Vela maintenance code is VEL-112.",
                                 title="Vela maintenance", importance=0.9)
        current = await snapshot.add(STRESS_CASES[1][3], title="Vela maintenance", importance=0.9)
        snapshot.supersede(old, current)
    for ordinal in range(18):
        await snapshot.add(
            f"Reference checklist {ordinal}. " + "Inspect the audit trail and inventory. " * 8,
            title=f"Checklist {ordinal}", importance=0.3,
        )


def grade_answer(output: str, code: str, evidence: str, stale_code: str | None) -> dict:
    lines = [line.strip() for line in output.splitlines()]
    codes = [line for line in lines if line.startswith("Code:")]
    quotes = [line for line in lines if line.startswith("Quote:")]
    return {"correct": float(codes == [f"Code: {code}"]),
            "supported_quote": float(quotes == [f"Quote: {evidence}"]),
            "stale_answer": float(stale_code is not None and f"Code: {stale_code}" in codes)}


async def run_arm(root: Path, snapshot: MemoryStore, task: str, code: str, evidence: str,
                  *, index: bool, timeout: float, stale_code: str | None = None) -> dict:
    cfg = load_config({"workspace": root, "data_dir": root / "data", "memory_note_index": index})
    cfg.models.temperature = 0
    cfg.models.max_output_tokens = 512
    cfg.compaction_enabled = False
    memory = MemoryStore(cfg.memory_db)
    snapshot.db.backup(memory.db)
    started = monotonic()
    try:
        async with Agent(cfg, memory=memory, allow_tools={"recall", "read_memory_note"},
                         mcp_servers=[], max_iterations=4) as agent:
            try:
                result = await asyncio.wait_for(agent.run(task), timeout)
            except TimeoutError:
                return {"status": "timeout", "seconds": round(monotonic() - started, 3)}
    finally:
        memory.close()

    prompt = result.messages[0].content or ""
    retrieved = prompt.partition("\n## Retrieved context for this task\n")[2]
    return {
        "status": result.stop_reason,
        **grade_answer(result.output, code, evidence, stale_code),
        "auto_retrieval_has_evidence": evidence in retrieved,
        "initial_memory_has_evidence": evidence in prompt,
        "initial_memory_has_stale_code": stale_code in prompt if stale_code is not None else None,
        "initial_message_tokens": estimate_messages(result.messages[:2]),
        "total_tokens": result.usage.total_tokens,
        "tool_calls": result.tool_calls,
        "tool_trace": [message.name for message in result.messages if message.role == "tool"],
        "seconds": round(monotonic() - started, 3),
    }


async def run(timeout: float, suite: str = "pilot") -> dict:
    rows = []
    cases = CASES if suite == "pilot" else STRESS_CASES
    with tempfile.TemporaryDirectory(prefix="argo-note-index-") as temp:
        root = Path(temp)
        snapshot = MemoryStore(root / "snapshot.sqlite")
        try:
            await seed_snapshot(snapshot, suite)
            for number, (case, question, code, evidence) in enumerate(cases):
                task = question + OUTPUT_REQUEST
                order = ("inline", "index") if number % 2 == 0 else ("index", "inline")
                arms = {}
                for arm in order:
                    arms[arm] = await run_arm(root / f"{case}-{arm}", snapshot, task, code, evidence,
                                              index=arm == "index", timeout=timeout,
                                              stale_code=STALE_CODES.get(case))
                rows.append({"case": case, "order": list(order), **arms})
        finally:
            snapshot.close()
    complete = [row for row in rows if row["inline"]["status"] == row["index"]["status"] == "final"]
    metrics = {
        metric: paired_summary([(row["inline"][metric], row["index"][metric]) for row in complete],
                               lower_is_better=lower, clusters=[0] * len(complete))
        for metric, lower in METRICS.items()
    }
    return {"benchmark": "memory-note-index", "schema_version": 2, "suite": suite,
            "model": load_config().provider.model,
            "timeout_seconds": timeout, "retrieval": "lexical", "complete_pairs": len(complete),
            "rows": rows, "metrics": metrics}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("pilot", "stress"), default="pilot")
    parser.add_argument("--timeout", type=float, default=45, help="Per-arm deadline in seconds")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    print(json.dumps(asyncio.run(run(args.timeout, args.suite)), indent=2))


if __name__ == "__main__":
    main()
