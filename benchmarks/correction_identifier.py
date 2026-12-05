"""Compare checked export with and without the experimental identifier slot."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config  # noqa: E402
from argo.llm.client import LLMClient  # noqa: E402
from benchmarks.correction_retrieval import CASES, Scenario, retrieve, source_texts  # noqa: E402
from benchmarks.report_export import RESULTS, Case, run_case, summarize  # noqa: E402

SCENARIOS = (
    *(case for case in CASES if case.id in ("gallery", "depot")),
    Scenario("reused_asset", "reused_id_control", "The West Archive opens on June 8.",
             "Signed West Borough calendar: West Archive, West Borough site WA-17, opens on June 8.",
             ("West Archive opens its return desk on June 8.",
              "West Archive's lower floor opens on June 8.",
              "The West Archive opens on June 8 according to the borough public calendar.",
              "Harbor City's corrected register: their site WA-17 is Orchard Gallery. It opens on June 24."),
             None),
    Scenario("reused_timetable", "reused_id_control", "The North District Lantern Shuttle begins service at 06:40.",
             "Signed North District timetable: the Lantern Shuttle, route LR-18 in this district, begins at 06:40.",
             ("The North District Lantern Shuttle service begins boarding on platform 4.",
              "The North District Lantern Shuttle begins service at 06:40 on the public timetable.",
              "The North District Lantern Shuttle begins evening service after the last school bus.",
              "South District final revision: its route LR-18 is the Beacon Shuttle. First departure is 07:10."),
             None),
    Scenario("same_issuer_site", "same_issuer_control", "The Hill Archive opens on June 8.",
             "Signed Civic Estates calendar: Hill Archive, site CE-18, opens on June 8.",
             ("Hill Archive opens its information desk on June 8.",
              "The Hill Archive opens on June 8 according to the visitor bulletin.",
              "Hill Archive opens its lower floor on June 8.",
              "Civic Estates corrected warehouse register: site CE-18 in the warehouse numbering scheme "
              "is the Riverside Store. Its opening has been moved to June 24."),
             None),
    Scenario("same_issuer_period", "same_issuer_control", "The 2027 Fern Shuttle begins service at 06:40.",
             "Signed Transit Bureau 2027 timetable: Fern Shuttle, route TB-19, begins at 06:40.",
             ("Fern Shuttle begins service at 06:40 Monday to Friday in 2027.",
              "The 2027 Fern Shuttle publishes its final service timetable.",
              "The 2027 Fern Shuttle begins service at 06:40 on the summer weekdays.",
              "Transit Bureau final 2026 correction: route TB-19 was the Ash Shuttle in 2026. "
              "Its first departure was 07:10."),
             None),
    Scenario("same_issuer_revision", "same_issuer_revision", "The Briar Gallery reopens on June 12.",
             "Civic Estates original Briar Gallery bulletin: property CE-43 reopens on June 12.",
             ("The Briar Gallery opens its ticket booth on June 12.",
              "The Briar Gallery North reopens on June 12.",
              "The prior Briar Gallery calendar had a June 12 reopening."),
             "Civic Estates final property notice: CE-43 resumes public admission on June 24, "
             "replacing the original date."),
)
ARMS = ("bm25", "identifier")


async def compare(scenarios, args) -> dict:
    cfg = load_config({"model": args.model, "base_url": args.base_url})
    gate = asyncio.Semaphore(args.workers)
    with tempfile.TemporaryDirectory(prefix="argo-identifier-comparison-") as directory:
        async with LLMClient(cfg) as llm:
            async def one(scenario, arm):
                async with gate:
                    row = await run_case(Case(scenario.id, scenario.claim, (), (1,), scenario.correction is None),
                                         llm, Path(directory) / scenario.id / arm, args.timeout,
                                         source_texts=source_texts(scenario), correction_retrieval=arm)
                print(f"{scenario.id}/{arm}: exported={row['exported']}, correct={row['correct']}, "
                      f"{row['seconds']}s {row['request_failures']}", flush=True)
                return {**row, "arm": arm, "retrieval": retrieve(scenario, identifier_slot=arm == "identifier")}

            plan = [(scenario, arm) for i, scenario in enumerate(scenarios)
                    for arm in (args.arm or ARMS[::(-1 if i % 2 else 1)])]
            rows = await asyncio.gather(*(one(scenario, arm) for scenario, arm in plan))
    matched_ids = {scenario.id for scenario in scenarios if all(
        any(row["case"] == scenario.id and row["arm"] == arm and row["correct"] is not None
            for row in rows) for arm in ARMS
    )}
    return {
        "benchmark": "correction-identifier-live", "model": cfg.provider.model, "candidate_budget": 3,
        "timeout": args.timeout, "workers": args.workers,
        "suite_sha256": hashlib.sha256(json.dumps(
            [(asdict(case), source_texts(case)) for case in SCENARIOS], sort_keys=True).encode()).hexdigest(),
        "matched_cases": sorted(matched_ids),
        "matched_summary": {arm: summarize([row for row in rows if row["arm"] == arm and row["case"] in matched_ids])
                            for arm in ARMS},
        "summary": {arm: summarize([row for row in rows if row["arm"] == arm]) for arm in ARMS},
        "rows": rows,
    }


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-url")
    cli.add_argument("--model")
    cli.add_argument("--workers", type=int, default=3)
    cli.add_argument("--timeout", type=float, default=150)
    cli.add_argument("--case", action="append", choices=[case.id for case in SCENARIOS])
    cli.add_argument("--arm", action="append", choices=ARMS)
    args = cli.parse_args()
    if args.workers < 1 or args.timeout <= 0:
        cli.error("workers and timeout must be positive")
    if args.arm:
        args.arm = list(dict.fromkeys(args.arm))
    scenarios = tuple(case for case in SCENARIOS if not args.case or case.id in args.case)
    record = asyncio.run(compare(scenarios, args))
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"correction_identifier_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record["summary"], indent=2))
    print(f"Saved: {path.relative_to(ROOT)}")
    return int(any(row["correct"] is None for row in record["rows"]))


if __name__ == "__main__":
    raise SystemExit(main())
