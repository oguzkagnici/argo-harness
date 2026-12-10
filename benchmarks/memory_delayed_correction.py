"""Delayed memory corrections with an unchanged neighboring fact as a control."""
from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from argo.config import load_config
from argo.core.types import Usage
from argo.llm.client import LLMClient, LLMError
from argo.memory.dream import DreamEngine
from argo.memory.store import MemoryStore


@dataclass(frozen=True)
class Case:
    name: str
    query: str
    old_note: str
    late_update: str
    old_value: str
    new_value: str
    control_query: str
    control_note: str
    control_value: str


CASES = (
    Case("archive_region",
         "Which region hosts the primary Orchid archive?",
         "The primary Orchid archive is in us-east-2.",
         "After the migration, the primary Orchid archive is now in eu-north-1.",
         "us-east-2", "eu-north-1",
         "Which region hosts the Orchid disaster recovery replica?",
         "The Orchid disaster recovery replica is in ap-southeast-2.", "ap-southeast-2"),
    Case("cleanup_window",
         "When does Vela run its weekly cleanup?",
         "Vela runs weekly cleanup at 03:15 UTC on Saturdays.",
         "Vela changed its weekly cleanup schedule to 05:45 UTC on Saturdays.",
         "03:15", "05:45",
         "When does Vela run its weekly delivery?",
         "Vela runs weekly delivery at 09:30 UTC on Mondays.", "09:30"),
)


async def seed_history(store: MemoryStore) -> None:
    for case in CASES:
        for fact in (case.old_note, case.control_note):
            store.log("initial-handover", "user", fact)
            await store.add(fact, kind="fact", importance=0.8, confidence=0.9,
                            source="bench:initial-handover", evidence=fact)
    store.log("intervening-session", "user", "The internal runbook has a new table of contents.")


async def probe(store: MemoryStore, k: int) -> dict:
    active = store.list_items(layer="note")
    rows = {}
    for case in CASES:
        corrected_hits = await store.retrieve(case.query, k=k, include_files=False, rerank=False)
        control_hits = await store.retrieve(case.control_query, k=k, include_files=False, rerank=False)
        rows[case.name] = {
            "new_value_in_top_k": any(case.new_value in hit.text for hit in corrected_hits),
            "old_value_in_top_k": any(case.old_value in hit.text for hit in corrected_hits),
            "old_value_only_in_hit": any(case.old_value in hit.text and case.new_value not in hit.text
                                         for hit in corrected_hits),
            "old_note_active": any(item.text == case.old_note for item in active),
            "control_value_in_top_k": any(case.control_value in hit.text for hit in control_hits),
        }
    return {"active_generation": store.active_generation, "cases": rows}


class MeteredDream:
    def __init__(self, request):
        self.request = request
        self.usage = Usage()

    async def chat(self, *args, **kwargs):
        response = await self.request(*args, **kwargs)
        self.usage.add(response.usage)
        return response


async def run_arm(store: MemoryStore, cfg, *, request=None, k: int = 3, timeout: float = 90) -> dict:
    before = await probe(store, k)
    for case in CASES:
        store.log("late-correction", "user", case.late_update)
    row = {"arm": "dream" if request is not None else "no_dream", "before": before, "status": "baseline"}
    if request is not None:
        started = monotonic()
        metered = MeteredDream(request)
        try:
            async with asyncio.timeout(timeout):
                report = await DreamEngine(store, metered, cfg).run(apply=True)
        except TimeoutError:
            row["status"] = "timeout"
        except LLMError as exc:
            row["status"] = "provider_error"
            row["http_status"] = exc.status
        else:
            row.update(status=report.status, sessions=report.sessions, merged=report.merged,
                       superseded=report.superseded, archived=report.archived)
        row["seconds"] = round(monotonic() - started, 3)
        row["usage"] = metered.usage.as_dict()
    row["after"] = await probe(store, k)
    return row


async def run(k: int, timeout: float, *, stream: bool = False) -> dict:
    rows = []
    with tempfile.TemporaryDirectory(prefix="argo-delayed-correction-") as temp:
        root = Path(temp)
        cfg = load_config({"workspace": root, "data_dir": root / "data"})
        snapshot = MemoryStore(root / "snapshot.sqlite")
        try:
            await seed_history(snapshot)
            async with LLMClient(cfg) as llm:
                request = llm.collect_stream if stream else llm.chat
                for arm in ("no_dream", "dream"):
                    store = MemoryStore(root / f"{arm}.sqlite")
                    try:
                        snapshot.db.backup(store.db)
                        rows.append(await run_arm(store, cfg, request=request if arm == "dream" else None,
                                                  k=k, timeout=timeout))
                    finally:
                        store.close()
        finally:
            snapshot.close()
    return {"benchmark": "memory-delayed-correction", "schema_version": 1,
            "model": cfg.provider.model, "retrieval": "lexical", "k": k, "timeout_seconds": timeout,
            "stream": stream, "max_output_tokens": min(16_000, cfg.models.max_output_tokens),
            "arms": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--stream", action="store_true", help="Use the provider's streaming transport")
    args = parser.parse_args()
    if args.k < 1 or args.timeout <= 0:
        parser.error("k and timeout must be positive")
    print(json.dumps(asyncio.run(run(args.k, args.timeout, stream=args.stream)), indent=2))


if __name__ == "__main__":
    main()
