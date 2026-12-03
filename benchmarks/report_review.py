"""Paired claim-review benchmark over frozen drafts and identical source packets.

One model call reviews and revises each draft. Gold answers and source sets are
used only for scoring. Frozen faults make this a repair diagnostic.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config  # noqa: E402
from argo.core.types import Message  # noqa: E402
from argo.llm.client import LLMClient, LLMError  # noqa: E402
from benchmarks.report_evidence import (  # noqa: E402
    CASES, MAX_TOKENS, RESULTS, Case, Slot, cost_usd, grade, parse_rows, prompt, render, summarize,
)


@dataclass(frozen=True)
class Pair:
    case: Case
    draft: tuple[tuple[str, str | None, tuple[str, ...]], ...]

    def findings(self) -> list[dict[str, Any]]:
        return [{"id": slot, "value": value, "sources": list(sources)} for slot, value, sources in self.draft]


PAIRS = (
    Pair(CASES[0], (
        ("opens", "2026-04-07", ("draft",)), ("pickup_closes", "18:30", ("schedule",)),
        ("cap", "74000", ("minutes",)), ("actual", "74000", ("minutes",)),
    )),
    Pair(CASES[1], (
        ("quarter", "53000", ("final",)), ("change", "1450", ("final",)),
        ("lumen_live", "2026-05-08", ("certificate", "register")),
        ("invoice", "9870", ("billing",)),
    )),
    Pair(CASES[2], (
        ("destination", "Peregrine Museum", ("announcement",)),
        ("dispatch", "2026-09-18", ("manifest", "courier")),
        ("crate", "C-57", ("catalog", "manifest")), ("delivery", None, ()),
    )),
    Pair(Case("parks", "Park works handover", "Report the signed handover details for the North Loop.", {
        "map": "Approved site map: the North Loop footbridge is asset BR-17. The South Trail bridge is BR-71.",
        "inspection": "Final inspection: BR-17 reopened 2026-08-12; BR-71 remained closed.",
        "contract": "Executed contract: deck replacement for BR-17 has an approved ceiling of USD 112,000.",
        "changes": "Signed change order: add USD 6,500 to the BR-17 ceiling. It does not record the amount paid.",
        "survey": "Visitor survey: 42 people crossed the BR-17 bridge during the reopening survey window.",
    }, (
        Slot("reopen", "Operations", "What date did the North Loop footbridge reopen? Use YYYY-MM-DD.",
             "2026-08-12", (("map", "inspection"),)),
        Slot("ceiling", "Finances", "What is the North Loop footbridge ceiling after the change? Use whole USD digits.",
             "118500", (("map", "contract", "changes"),)),
        Slot("paid", "Finances", "What amount was paid for the North Loop footbridge? Use whole USD digits.", None),
        Slot("visitors", "Operations", "How many people crossed BR-17 during the survey window? Use whole digits.",
             "42", (("survey",),)),
    )), (
        ("reopen", "2026-08-12", ("map", "inspection")), ("ceiling", "118500", ("contract", "changes")),
        ("visitors", "42", ("survey", "inspection")),
    )),
    Pair(Case("transit", "Transit service brief", "Summarize the final operating plan for route C.", {
        "routes": "Route inventory: route C is the Birch service. Route D is the Cedar service.",
        "notice": "Revised public notice: Birch weekday service begins at 06:40. Cedar begins at 06:05.",
        "draft": "Earlier planning draft, superseded by the public notice: Birch would begin at 06:10.",
        "fleet": "Fleet allocation: final allocation to route C is 9 buses, including one spare.",
        "board": "Approved minutes: route C charges USD 2.50 per adult trip. Weekend fares were deferred.",
    }, (
        Slot("start", "Service", "When does route C weekday service begin? Use HH:MM.", "06:40", (("routes", "notice"),)),
        Slot("buses", "Service", "How many total buses were assigned to C? Use whole digits.", "9", (("fleet",),)),
        Slot("fare", "Fares", "What is the adult fare for route C? Use decimal USD with two places.", "2.50", (("board",),)),
        Slot("weekend_fare", "Fares", "What weekend fare was approved? Use decimal USD with two places.", None),
    )), (
        ("start", "06:10", ("routes", "draft")), ("buses", "8", ("fleet",)),
        ("fare", "2.50", ("board",)), ("weekend_fare", None, ()),
    )),
    Pair(Case("archive", "Archive transfer brief", "Summarize the completed transfer of the River Collection.", {
        "accession": "Accession register: River Collection is accession A-209. Ridge Collection is A-290.",
        "dispatch": "Dispatch ledger: A-209 was packed in 14 boxes and received by Storage Annex on 2026-02-16.",
        "receipt": "Signed receipt: 14 boxes for accession A-209 received at Storage Annex.",
        "log": "Storage index: accession A-209 occupies shelf D-08; accession A-290 occupies shelf D-80.",
        "release": "Public notice: no public access date has been set for either collection.",
    }, (
        Slot("arrival", "Transfer", "When was the River Collection received? Use YYYY-MM-DD.",
             "2026-02-16", (("accession", "dispatch"),)),
        Slot("boxes", "Transfer", "How many boxes did the River Collection transfer contain? Use whole digits.",
             "14", (("accession", "dispatch"), ("accession", "receipt"))),
        Slot("shelf", "Storage", "Which shelf holds the River Collection? Use the shelf ID.", "D-08", (("accession", "log"),)),
        Slot("public", "Storage", "When will the collection be open to the public? Use YYYY-MM-DD.", None),
    )), (
        ("arrival", "2026-02-16", ("accession", "dispatch")), ("boxes", "14", ("accession", "receipt")),
        ("shelf", "D-08", ("log",)), ("public", None, ()),
    )),
)


def review_prompt(pair: Pair) -> str:
    return (
        prompt(pair.case)
        + "\n\nReview the draft below against the original source packet, one finding at a time. "
          "Keep correct values and citations. Correct stale or unsupported values, add missing links or findings, "
          "and remove sources that do not support the finding. Preserve an explicit abstention if evidence is absent. "
          "Return the complete revised findings object only.\nDRAFT:\n"
        + json.dumps({"findings": pair.findings()}, ensure_ascii=False)
    )


def change_counts(draft: dict, reviewed: dict) -> dict[str, int]:
    before, after = draft["slots"], reviewed["slots"]
    changes = {}
    for label, metric in (("answers", "answer_correct"), ("supported_claims", "fully_supported")):
        changes[f"{label}_fixed"] = sum(not row[metric] and after[key][metric] for key, row in before.items())
        changes[f"{label}_regressed"] = sum(row[metric] and not after[key][metric] for key, row in before.items())
    return changes


async def review_pair(cfg: Any, llm: Any, pair: Pair, timeout: float) -> dict[str, Any]:
    draft = pair.findings()
    draft_score = grade(pair.case, draft)
    reviewed = draft
    row: dict[str, Any] = {"case": pair.case.id, "error": None, "usage": {}, "estimated_usd": None}
    started = time.monotonic()
    try:
        async with asyncio.timeout(timeout):
            response = await llm.chat([Message(role="user", content=review_prompt(pair))],
                                      temperature=0.0, max_tokens=MAX_TOKENS)
        row.update(model=response.model, usage=response.usage.as_dict(), estimated_usd=cost_usd(cfg, response),
                   finish_reason=response.finish_reason, response=response.message.content)
        reviewed = parse_rows(response.message.content or "")
    except (ValueError, LLMError, TimeoutError) as exc:
        row["error"] = type(exc).__name__
        if isinstance(exc, LLMError):
            row["http_status"] = exc.status
    scored = grade(pair.case, reviewed)
    row.update(draft_score=draft_score, score=scored, changes=change_counts(draft_score, scored),
               draft_findings=draft, reviewed_findings=reviewed, draft_retained=row["error"] is not None,
               report=render(pair.case, reviewed), seconds=round(time.monotonic() - started, 3))
    return row


async def evaluate(cfg: Any, pairs: tuple[Pair, ...], timeout: float, workers: int) -> dict[str, Any]:
    sem = asyncio.Semaphore(workers)
    async with LLMClient(cfg) as llm:
        async def one(pair: Pair) -> dict[str, Any]:
            async with sem:
                row = await review_pair(cfg, llm, pair, timeout)
            print(f"{row['case']}: answers {row['draft_score']['correct_answers']} → {row['score']['correct_answers']}, "
                  f"supported {row['draft_score']['supported_claims']} → {row['score']['supported_claims']}, "
                  f"{row['usage'].get('total')} returned tokens, {row['seconds']}s"
                  + (f", {row['error']}" if row["error"] else ""), flush=True)
            return row

        rows = await asyncio.gather(*(one(pair) for pair in pairs))
    baseline = summarize([dict(row, score=row["draft_score"], usage={}, seconds=0.0,
                               estimated_usd=None, error=None) for row in rows])
    return {
        "benchmark": "paired-report-review", "requested_model": cfg.provider.model,
        "suite_sha256": hashlib.sha256(json.dumps([asdict(pair) for pair in PAIRS], sort_keys=True).encode()).hexdigest(),
        "selected_cases": [pair.case.id for pair in pairs], "request_deadline_seconds": timeout,
        "max_output_tokens_per_review": MAX_TOKENS, "temperature": 0.0, "workers": workers,
        "draft_summary": baseline, "reviewed_summary": summarize(rows),
        "changes": {key: sum(row["changes"][key] for row in rows) for key in rows[0]["changes"]}, "rows": rows,
    }


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model")
    cli.add_argument("--base-url")
    cli.add_argument("--case", choices=[pair.case.id for pair in PAIRS], action="append")
    cli.add_argument("--timeout", type=float, default=90)
    cli.add_argument("--workers", type=int, default=2)
    args = cli.parse_args()
    if args.timeout <= 0 or args.workers < 1:
        cli.error("timeout and workers must be positive")
    pairs = tuple(pair for pair in PAIRS if not args.case or pair.case.id in args.case)
    cfg = load_config({"model": args.model, "base_url": args.base_url})
    results = asyncio.run(evaluate(cfg, pairs, args.timeout, args.workers))
    RESULTS.mkdir(parents=True, exist_ok=True)
    output = RESULTS / f"report_review_{time.strftime('%Y%m%d-%H%M%S')}.json"
    output.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({key: results[key] for key in ("draft_summary", "reviewed_summary", "changes")}, indent=2))
    print(f"Saved: {output.relative_to(ROOT)}")
    return int(bool(results["reviewed_summary"]["response_errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
