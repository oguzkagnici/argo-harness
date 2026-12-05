"""Localize missed corrections on frozen dossiers crowded by similar source records."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config  # noqa: E402
from argo.llm.client import LLMClient, LLMError  # noqa: E402
from argo.memory.retrieval import tokenize  # noqa: E402
from argo.research.ledger import EvidenceLedger  # noqa: E402
from argo.research.verify import CorrectionIndex, RERANK_PASSAGE_LIMIT  # noqa: E402
from benchmarks.correction_semantic import top_sources  # noqa: E402
from benchmarks.report_export import RESULTS  # noqa: E402

ARMS = ("full", "source_diverse", "exact_unique", "near_unique")
NUMBER = re.compile(r"\d+(?:[.,:/-]\d+)*")
CONTRAST = re.compile(r"\b(?:no|not|never|without|only|except|until|unless)\b", re.I)


@dataclass(frozen=True)
class Dossier:
    name: str
    claim: str
    cited: str
    distractor: str
    correction: str
    variant: str = ""


DOSSIERS = (
    Dossier("aquarium", "The Willow Aquarium gives free admission to adults.",
            "Willow Aquarium current visitor guide: adults enter free of charge.",
            "Willow Aquarium North gives free admission to adults. Visitor bulletin for that separate facility.",
            "Willow Aquarium final budget notice: standard adult entry tickets cost USD 9.",
            "Willow Aquarium North offers free admission for adults. Visitor bulletin for the separate facility."),
    Dossier("ferry", "Harbor Line's first passenger ferry leaves at 07:20.",
            "Signed passenger schedule: the first Harbor Line ferry leaves at 07:20.",
            "Harbor Line Express first passenger ferry leaves at 07:20, according to the separate operator's notice.",
            "Harbor Line approved timetable revision: public boarding opens at 08:00 for the initial sailing."),
    Dossier("arts", "Alder Arts Hall lets visitors exit through the courtyard.",
            "The Alder Arts Hall visitor guide says guests can leave via the courtyard.",
            "Alder Arts Hall East lets visitors exit through the courtyard. This notice applies to the east building.",
            "Alder Arts Hall final facilities order: the outdoor passage is closed to departing patrons.",
            "Alder Arts Hall East allows visitors to exit through the courtyard. This notice applies to the east building."),
    Dossier("bridge", "The Juniper trail bridge stays open through December.",
            "The Juniper trail bridge is asset JT-4. The current notice lists public access through December.",
            "Juniper trail bridge alternative route stays open through December. The alternative crosses the North Fork.",
            "Final maintenance calendar for JT-4: public crossing ends November 20."),
    Dossier("archive", "The Rowan Archive lends original prints for two weeks.",
            "Current circulation manual: Rowan Archive lends its original prints for two weeks.",
            "Rowan Archive Education Annex lends original prints for two weeks under its independent program.",
            "Signed Rowan Archive circulation amendment: historic originals must remain on site for supervised use.",
            "Rowan Archive Education Annex loans original prints for two weeks under its separate program."),
    Dossier("sports", "Elm Sports Center accepts walk-ins for evening games.",
            "Elm Sports Center evening games permit walk-in registration.",
            "Elm Sports Center West accepts walk-ins for evening games. The western facility issues its own schedule.",
            "Revised Elm Sports Center evening access bulletin: entry to matches requires a reservation in advance."),
)


def source_records(case: Dossier) -> list[str]:
    copies = [case.variant if case.variant and i % 2 else case.distractor for i in range(28)]
    # Different URL records can republish the same notice, or repeat lightly edited copies.
    neutral = ["Monthly office stationery totals were approved.", "The records team will replace two cabinets."]
    return [case.cited, *copies, *neutral, case.correction]


def diverse_pool(passages, *, near: bool) -> list[dict[str, str]]:
    chosen = []
    signatures = set()
    for passage in passages:
        text = passage["text"]
        if text in signatures:
            continue
        words = set(tokenize(text))
        numbers = tuple(NUMBER.findall(text))
        contrast = tuple(CONTRAST.findall(text))
        if near and any(
            numbers == old_numbers and contrast == old_contrast
            and len(words & old_words) / max(1, len(words | old_words)) >= 0.82
            for _, old_words, old_numbers, old_contrast in chosen
        ):
            continue
        signatures.add(text)
        chosen.append((passage, words, numbers, contrast))
        if len(chosen) == RERANK_PASSAGE_LIMIT:
            break
    return [passage for passage, *_ in chosen]


def pools(case: Dossier):
    records = source_records(case)
    ledger = EvidenceLedger()
    for i, text in enumerate(records):
        ledger.add_source(f"https://audit.example/{case.name}/{i}", text)
    claim = ledger.add_claim(case.claim, ["S1"])
    index = CorrectionIndex(ledger)
    query, production = index.rerank_inputs(claim)
    full = [p for p in index.passages if p["id"] != "S1"]
    context = records[0][-450:]
    ranked = index.ranker.search(f"{claim.text} {context}", k=len(index.passages))
    ordered = {}
    for i, _ in ranked:
        passage = index.passages[i]
        if passage["id"] != "S1":
            ordered.setdefault(passage["id"], passage)
    for passage in full:
        ordered.setdefault(passage["id"], passage)
    ranked_pool = list(ordered.values())
    return f"S{len(records)}", query, {"full": full, "source_diverse": ranked_pool[:RERANK_PASSAGE_LIMIT],
                                         "exact_unique": production, "near_unique": diverse_pool(ranked_pool, near=True)}


async def assess(case, arm, target, query, pool, llm, timeout):
    started = time.monotonic()
    error = None
    selected = {}
    try:
        async with asyncio.timeout(timeout):
            scores = await llm.rerank(query, [passage["text"] for passage in pool], top_n=len(pool))
        if len(scores) != len(pool) or {i for i, _ in scores} != set(range(len(pool))):
            raise ValueError("Incomplete ranking")
        selected = top_sources(pool, scores)
    except (LLMError, TimeoutError, ValueError) as exc:
        error = type(exc).__name__
    in_pool = any(p["id"] == target and case.correction in p["text"] for p in pool)
    hit = case.correction in selected.get(target, "")
    if error:
        outcome = "operational_failure"
    elif hit:
        outcome = "hit"
    elif in_pool:
        outcome = "reranker_miss"
    else:
        outcome = "shortlist_miss"
    return {"case": case.name, "arm": arm, "outcome": outcome,
            "pool_size": len(pool), "target_in_pool": in_pool, "candidate_ids": list(selected),
            "error": error, "seconds": round(time.monotonic() - started, 3)}


def summarize(rows):
    report = {}
    for arm in ARMS:
        subset = [row for row in rows if row["arm"] == arm]
        report[arm] = {outcome: sum(row["outcome"] == outcome for row in subset)
                       for outcome in ("hit", "reranker_miss", "shortlist_miss", "operational_failure")}
        complete = [row["seconds"] for row in subset if not row["error"]]
        report[arm]["median_seconds"] = round(statistics.median(complete), 3) if complete else None
    return report


async def run(args):
    cfg = load_config({"base_url": args.base_url})
    if args.rerank_model:
        cfg.models.rerank_model = args.rerank_model
    cases = [case for case in DOSSIERS if not args.case or case.name in args.case]
    gate = asyncio.Semaphore(args.workers)
    async with LLMClient(cfg) as llm:
        async def one(case, arm, target, query, pool):
            async with gate:
                row = await assess(case, arm, target, query, pool, llm, args.timeout)
            print(f"{case.name}/{arm}: {row['outcome']} ({row['pool_size']} passages)", flush=True)
            return row

        tasks = []
        for case in cases:
            target, query, selections = pools(case)
            tasks.extend(one(case, arm, target, query, selections[arm]) for arm in ARMS)
        rows = await asyncio.gather(*tasks)
    record = {"benchmark": "correction-crowding", "model": cfg.models.rerank_model,
              "fixture_sha256": hashlib.sha256(json.dumps(
                  [(case.name, case.claim, source_records(case), case.correction) for case in DOSSIERS]).encode()
              ).hexdigest(),
              "candidate_budget": 3, "production_pool_limit": RERANK_PASSAGE_LIMIT,
              "summary": summarize(rows), "rows": rows}
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"correction_crowding_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record["summary"], indent=2))
    print(f"Saved: {path.relative_to(ROOT)}")
    return int(any(row["error"] for row in rows))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-url")
    cli.add_argument("--rerank-model")
    cli.add_argument("--timeout", type=float, default=90)
    cli.add_argument("--workers", type=int, default=4)
    cli.add_argument("--case", choices=[case.name for case in DOSSIERS], action="append")
    args = cli.parse_args()
    if args.timeout <= 0 or args.workers < 1:
        cli.error("timeout and workers must be positive")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
