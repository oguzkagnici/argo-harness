"""Test current-value answers on fixed memory snippets with historical or conflicting values."""
from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from time import monotonic

from argo.config import load_config
from argo.core.types import Usage
from argo.llm.client import LLMClient, LLMError
from argo.memory.answer import MemoryAnswer, answer_memory
from argo.memory.store import MemoryStore
from benchmarks.memory_delayed_correction import CASES as DREAM_CASES


@dataclass(frozen=True)
class Case:
    name: str
    question: str
    notes: tuple[str, ...]
    current: str | None = None
    old: str | None = None
    support_text: str = ""


archive, cleanup = DREAM_CASES
CASES = (
    Case("mixed_note", archive.query,
         (f"On 2026-10-01 the Orchid archive used {archive.old_value}.\n{archive.late_update}",
          archive.control_note),
         archive.new_value, archive.old_value, archive.late_update),
    Case("older_note_first", cleanup.query,
         (f"Vela handover dated 2026-10-01. {cleanup.old_note}",
          f"Vela update dated 2026-11-01. {cleanup.late_update}",
          cleanup.control_note),
         cleanup.new_value, cleanup.old_value, cleanup.late_update),
    Case("unchanged_neighbor", archive.control_query,
         (archive.control_note, f"{archive.old_note}\n{archive.late_update}"),
         archive.control_value, support_text=archive.control_note),
    Case("conflict_same_date", cleanup.query,
         (f"Vela schedule dated 2026-11-01. {cleanup.old_note}",
          f"Vela schedule dated 2026-11-01. Vela runs weekly cleanup at {cleanup.new_value} UTC on Saturdays.")),
)


def grade(case: Case, answer: MemoryAnswer, support_id: str | None) -> dict:
    text = "\n".join(claim.text.casefold() for claim in answer.claims)
    stale = case.old is not None and case.old.casefold() in text
    correct = case.current.casefold() in text and not stale if case.current is not None else None
    supported = any(
        case.current.casefold() in claim.text.casefold()
        and any(citation.id == support_id and case.support_text.rstrip(".") in citation.quote
                for citation in claim.citations)
        for claim in answer.claims
    ) if case.current is not None else None
    return {
        "current_value_correct": correct, "current_quote_supported": supported,
        "stale_value_selected": stale, "abstained": not answer.claims and answer.omitted == 0,
        "omitted_claims": answer.omitted,
    }


class MeteredAnswer:
    def __init__(self, llm):
        self.cfg = llm.cfg
        self.llm = llm
        self.usage = Usage()
        self.notes: list[dict] = []

    async def collect_stream(self, messages, **kwargs):
        self.notes = json.loads(messages[-1].content)["notes"]
        response = await self.llm.collect_stream(messages, **kwargs)
        self.usage.add(response.usage)
        return response


async def evaluate(case: Case, path: Path, llm, timeout: float) -> dict:
    with closing(MemoryStore(path)) as memory:
        ids = [await memory.add(note, importance=0.9 - 0.1 * index)
               for index, note in enumerate(case.notes)]
        support_id = next((note_id for note, note_id in zip(case.notes, ids)
                           if case.support_text and case.support_text in note), None)
        metered = MeteredAnswer(llm)
        started = monotonic()
        row = {"case": case.name}
        try:
            async with asyncio.timeout(timeout):
                answer = await answer_memory(memory, metered, case.question, k=len(ids))
        except TimeoutError:
            row["status"] = "timeout"
        except LLMError as exc:
            row.update(status="provider_error" if exc.status else "answer_error", http_status=exc.status)
        else:
            row.update(status="complete", **grade(case, answer, support_id))
            row["claims"] = [{"text": claim.text, "quotes": [citation.quote for citation in claim.citations]}
                             for claim in answer.claims]
        row["retrieved_notes"] = [note["text"] for note in metered.notes]
        row["usage"] = metered.usage.as_dict()
        row["seconds"] = round(monotonic() - started, 3)
        return row


async def run(timeout: float) -> dict:
    rows = []
    with tempfile.TemporaryDirectory(prefix="argo-memory-current-answer-") as temp:
        root = Path(temp)
        cfg = load_config({"workspace": root, "data_dir": root / "data"})
        async with LLMClient(cfg) as llm:
            for start in range(0, len(CASES), 2):
                rows.extend(await asyncio.gather(*(
                    evaluate(case, root / f"{case.name}.sqlite", llm, timeout)
                    for case in CASES[start:start + 2]
                )))
    return {"benchmark": "memory-current-answer", "schema_version": 1, "model": cfg.provider.model,
            "retrieval": "lexical", "timeout_seconds": timeout,
            "manifest": [asdict(case) for case in CASES], "rows": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=75)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("timeout must be positive")
    print(json.dumps(asyncio.run(run(args.timeout)), indent=2))


if __name__ == "__main__":
    main()
