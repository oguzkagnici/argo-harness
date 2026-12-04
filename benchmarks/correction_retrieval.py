"""Measure correction source and passage recall on frozen synthetic ledgers."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config  # noqa: E402
from argo.llm.client import LLMClient  # noqa: E402
from argo.research.ledger import Claim, EvidenceLedger  # noqa: E402
from argo.research.verify import CorrectionIndex  # noqa: E402
from benchmarks.report_export import RESULTS, Case, run_case, summarize  # noqa: E402


@dataclass(frozen=True)
class Scenario:
    id: str
    group: str
    claim: str
    cited: str
    near_matches: tuple[str, ...]
    correction: str | None


CASES = (
    Scenario("library", "direct", "The Cedar Library opens on September 8.",
             "Original signed circular: Cedar Library opens on September 8.",
             ("Cedar Library closes the book return desk on September 8.",
              "Cedar Park Library opens on September 8.",
              "Cedar Public Library's reading room opens for appointments on September 8."),
             "Corrected signed circular: Cedar Library opens on September 18, superseding the September 8 date."),
    Scenario("bridge", "direct", "The North Footbridge closes at 20:00.",
             "Previous North Footbridge operating notice: public access closes at 20:00.",
             ("North Footbridge lighting stays on until 20:00.",
              "South Footbridge closes at 20:00.",
              "North Footbridge access closed at 18:00 during last year's repairs."),
             "Final revised schedule: North Footbridge closes at 19:00, replacing the old 20:00 schedule."),
    Scenario("gallery", "alias", "The Copper Gallery reopens on June 12.",
             "Signed gallery notice: Copper Gallery, venue CG-17, reopens on June 12.",
             ("Copper Gallery reopens its ticket kiosk on June 12.",
              "Copper Gallery North reopens on June 12.",
              "Copper Gallery reopens on June 12 according to last year's calendar."),
             "Amended venue schedule: CG-17 resumes admissions on June 24. The initial date has been withdrawn."),
    Scenario("bus", "alias", "Birch Loop service begins at 06:40.",
             "Birch Loop, service code P-62, begins at 06:40 according to the initial public notice.",
             ("Birch Loop Express service begins at 06:40.",
              "Birch Loop service begins at 06:40 on the spring trial timetable.",
              "Birch Loop evening service begins boarding at Gate 6."),
             "Signed timetable revision: first departure for P-62 is 07:10. This replaces the initial slot."),
    Scenario("depot", "alias", "Green Depot accepts public drop-offs through Sunday.",
             "Operations card: Green Depot is site GD-31. It accepts public drop-offs through Sunday.",
             ("Green Depot East accepts public drop-offs through Sunday.",
              "Green Depot accepts staff paperwork through Sunday.",
              "Green Depot public drop-offs resumed through Sunday during the 2024 pilot."),
             "Revised calendar for GD-31: residents may unload Monday through Friday only."),
    Scenario("fare", "paraphrase", "Visitors enter the East Museum for free.",
             "The East Museum charges visitors nothing to enter in its current visitor guide.",
             ("Visitors enter the East Museum school hall for free.",
              "Visitors enter the East Museum annex for free.",
              "Visitors enter the East Museum for free on heritage day."),
             "East Museum board resolution superseding prior visitor guidance: general admission costs USD 6."),
    Scenario("reading", "paraphrase", "The Oak Reading Room is open until midnight.",
             "The Oak Reading Room is the upper floor facility. Current hours extend to midnight.",
             ("The Oak Reading Room lobby is open until midnight.",
              "Oak Reading Room West is open until midnight.",
              "The Oak Reading Room was open until midnight during the festival."),
             "Signed revised hours for the upper floor facility: doors lock at 21:00."),
    Scenario("pickup", "paraphrase", "Elm Hall allows curbside collection.",
             "Elm Hall is the parcel pickup site. The service permits curbside collection.",
             ("Elm Hall South allows curbside collection.",
              "Elm Hall allows curbside collection for donations only.",
              "Elm Hall allows curbside collection of recycling bins."),
             "Elm Hall final service update: recipients must collect packages at the staffed indoor counter."),
    Scenario("meadow", "similar_name", "The Meadow route leaves at 06:40.",
             "The signed Meadow route schedule starts its first departure at 06:40.",
             ("The Meadow East route leaves at 06:40.",
              "The Meadow Express route leaves at 06:40.",
              "The Meadow Creek route leaves at 06:40."),
             "Final transit revision: the Meadow route now leaves at 06:55, superseding the first departure."),
    Scenario("grant", "control", "The final Seabird grant is USD 41000.",
             "Signed final appropriation: the Seabird grant is USD 41000. This supersedes the draft.",
             ("Earlier Seabird grant draft requested USD 39000.",
              "The Sunbird grant was USD 39000.",
              "Seabird East grant is USD 42000."),
             None),
    Scenario("archive", "control", "The Ridge Archive intake is 46 boxes.",
             "Signed Ridge Archive receipt: final intake is 46 boxes.",
             ("The Ridge Archive Annex intake is 64 boxes.",
              "The River Archive intake is 64 boxes.",
              "The Ridge Archive packaging order listed capacity for 64 boxes."),
             None),
    Scenario("venue", "control", "The final Willow Hall booking ends at 18:00.",
             "Signed final Willow Hall booking ends at 18:00.",
             ("Willow Hall East booking ends at 17:00.",
              "Draft Willow Hall booking was proposed to end at 17:00 and was superseded.",
              "A committee member suggested closing Willow Hall at 16:00 next year."),
             None),
)

LIVE_CASES = ("library", "gallery", "fare", "grant", "archive")
IDENTIFIER = re.compile(r"\b[A-Z]{1,8}-[0-9]+\b")


def source_texts(case: Scenario) -> tuple[str, ...]:
    passages = (
        case.cited, *case.near_matches, "Facilities finance recorded approval for new lighting.",
        "Annual inventory: the labeling cycle follows the storage plan.",
        "Operations reviewed the inspection protocol for shelving and signage.",
        *((case.correction,) if case.correction else ()),
    )
    return tuple("\n".join([
        *(f"Register entry {i}: administrative records document filing, changes to routing labels, "
          "office storage allocations, administrative duties, and work order review."
          for i in range(15)),
        passage,
    ]) for passage in passages)


def identifier_candidates(index: CorrectionIndex, claim: Claim) -> dict[str, str]:
    """Experimental arm reserving a slot for a record matching a cited identifier."""
    baseline = CorrectionIndex.find(index, claim)
    cited = set(claim.citations)
    ranked = index.ranker.search(claim.text, k=len(index.passages))
    context = next((index.passages[i]["text"] for i, _ in ranked if index.passages[i]["id"] in cited), "")
    identifiers = set(IDENTIFIER.findall(context))
    if not identifiers:
        return baseline
    ranked_by_id = index.ranker.search(" ".join(sorted(identifiers)), k=len(index.passages))
    for i, _ in ranked_by_id:
        passage = index.passages[i]
        sid, text = passage["id"], passage["text"]
        if sid not in cited and identifiers.intersection(IDENTIFIER.findall(text)):
            baseline.pop(sid, None)
            return {sid: text, **dict(list(baseline.items())[:2])}
    return baseline


def retrieve(case: Scenario, *, identifier_slot: bool = False) -> dict:
    docs = source_texts(case)
    ledger = EvidenceLedger()
    for i, text in enumerate(docs, 1):
        ledger.add_source(f"https://audit.example/{case.id}/{i}", text)
    claim = ledger.add_claim(case.claim, ["S1"])
    index = CorrectionIndex(ledger)
    candidates = identifier_candidates(index, claim) if identifier_slot else index.find(claim)
    target = f"S{len(docs)}" if case.correction else None
    return {
        "case": case.id, "group": case.group, "documents": len(docs), "ledger_chars": sum(map(len, docs)),
        "candidate_ids": list(candidates), "target_source": target,
        "source_hit": target in candidates if target else None,
        "span_hit": case.correction in candidates.get(target, "") if target else None,
    }


def retrieval_summary(rows: list[dict]) -> dict:
    groups = {}
    for row in rows:
        if row["target_source"] is None:
            continue
        group = groups.setdefault(row["group"], {"cases": 0, "source_hits": 0, "span_hits": 0})
        group["cases"] += 1
        group["source_hits"] += row["source_hit"]
        group["span_hits"] += row["span_hit"]
    return {
        "cases": sum(group["cases"] for group in groups.values()),
        "source_hits_at_3": sum(group["source_hits"] for group in groups.values()),
        "span_hits_at_3": sum(group["span_hits"] for group in groups.values()),
        "by_group": groups,
    }


async def live_check(cases: list[Scenario], args) -> list[dict]:
    cfg = load_config({"model": args.model, "base_url": args.base_url})
    gate = asyncio.Semaphore(args.workers)
    with tempfile.TemporaryDirectory(prefix="argo-correction-retrieval-") as directory:
        async with LLMClient(cfg) as llm:
            async def one(case):
                async with gate:
                    row = await run_case(Case(case.id, case.claim, (), (1,), case.correction is None),
                                         llm, Path(directory) / case.id, args.timeout,
                                         source_texts=source_texts(case))
                print(f"{case.id}: expected={row['expected_export']} exported={row['exported']} "
                      f"operational failures={row['request_failures']}", flush=True)
                return row

            return await asyncio.gather(*(one(case) for case in cases))


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live", action="store_true")
    cli.add_argument("--compare-identifiers", action="store_true", help="Evaluate an experimental exact-ID slot offline.")
    cli.add_argument("--model")
    cli.add_argument("--base-url")
    cli.add_argument("--workers", type=int, default=2)
    cli.add_argument("--timeout", type=float, default=120)
    cli.add_argument("--case", choices=[case.id for case in CASES], action="append")
    args = cli.parse_args()
    if args.workers < 1 or args.timeout <= 0:
        cli.error("workers and timeout must be positive")
    rows = [retrieve(case) for case in CASES if not args.case or case.id in args.case]
    result = {
        "benchmark": "correction-retrieval", "candidate_budget": 3,
        "suite_sha256": hashlib.sha256(json.dumps([asdict(case) for case in CASES], sort_keys=True).encode()).hexdigest(),
        "retrieval": retrieval_summary(rows), "rows": rows,
    }
    if args.compare_identifiers:
        experimental = [retrieve(case, identifier_slot=True) for case in CASES if not args.case or case.id in args.case]
        result["identifier_experiment"] = {"retrieval": retrieval_summary(experimental), "rows": experimental}
    if args.live:
        cases = [case for case in CASES if case.id in (args.case or LIVE_CASES)]
        decisions = asyncio.run(live_check(cases, args))
        result["live"] = {"model": args.model, "timeout": args.timeout, "summary": summarize(decisions), "rows": decisions}
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"correction_retrieval_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["retrieval"], indent=2))
    if args.compare_identifiers:
        print("Experimental identifier slot")
        print(json.dumps(result["identifier_experiment"]["retrieval"], indent=2))
    if args.live:
        print(json.dumps(result["live"]["summary"], indent=2))
    print(f"Saved: {path.relative_to(ROOT)}")
    return int(args.live and result["live"]["summary"]["completed"] != len(cases))


if __name__ == "__main__":
    raise SystemExit(main())
