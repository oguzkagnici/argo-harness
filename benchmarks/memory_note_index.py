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
METRICS = {"correct": False, "supported_quote": False, "initial_message_tokens": True,
           "total_tokens": True, "tool_calls": True, "seconds": True}


async def run_arm(root: Path, snapshot: MemoryStore, task: str, code: str, evidence: str,
                  *, index: bool, timeout: float) -> dict:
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

    lines = {line.strip() for line in result.output.splitlines()}
    return {
        "status": result.stop_reason,
        "correct": float(f"Code: {code}" in lines),
        "supported_quote": float(f"Quote: {evidence}" in lines),
        "initial_message_tokens": estimate_messages(result.messages[:2]),
        "total_tokens": result.usage.total_tokens,
        "tool_calls": result.tool_calls,
        "seconds": round(monotonic() - started, 3),
    }


async def run(timeout: float) -> dict:
    rows = []
    with tempfile.TemporaryDirectory(prefix="argo-note-index-") as temp:
        root = Path(temp)
        snapshot = MemoryStore(root / "snapshot.sqlite")
        try:
            await snapshot.add("The overnight mirror is maintained by the Lyra replication job.",
                               layer="profile")
            for title, text in (
                ("Orchid backup verification", CASES[0][3]),
                ("Lyra replication", CASES[1][3]),
                ("Lyra replication, previous run", "The retired Lyra verification code was LYR-112."),
            ):
                item_id = await snapshot.add(text, title=title, importance=0.9)
                if "previous" in title:
                    snapshot.archive(item_id)
            for ordinal in range(18):
                await snapshot.add(
                    f"Reference checklist {ordinal}. " + "Inspect the audit trail and inventory. " * 8,
                    title=f"Checklist {ordinal}", importance=0.3,
                )
            for number, (case, question, code, evidence) in enumerate(CASES):
                task = question + "\nReply with two plain text lines: Code: <code> and Quote: <verbatim supporting sentence>."
                order = ("inline", "index") if number % 2 == 0 else ("index", "inline")
                arms = {}
                for arm in order:
                    arms[arm] = await run_arm(root / f"{case}-{arm}", snapshot, task, code, evidence,
                                              index=arm == "index", timeout=timeout)
                rows.append({"case": case, "order": list(order), **arms})
        finally:
            snapshot.close()
    complete = [row for row in rows if row["inline"]["status"] == row["index"]["status"] == "final"]
    metrics = {
        metric: paired_summary([(row["inline"][metric], row["index"][metric]) for row in complete],
                               lower_is_better=lower, clusters=[0] * len(complete))
        for metric, lower in METRICS.items()
    }
    return {"benchmark": "memory-note-index", "schema_version": 1, "model": load_config().provider.model,
            "timeout_seconds": timeout, "retrieval": "lexical", "complete_pairs": len(complete),
            "rows": rows, "metrics": metrics}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=45, help="Per-arm deadline in seconds")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    print(json.dumps(asyncio.run(run(args.timeout)), indent=2))


if __name__ == "__main__":
    main()
