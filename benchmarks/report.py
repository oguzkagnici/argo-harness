"""R4 report-synthesis reviewer benchmark: does the read-only rubric reviewer separate a sound report
from a structurally deficient one?  Three fixed ledgers/outlines produce (a) a complete, fully cited
report, (b) a report with an empty section (missing coverage), and (c) a report whose claims are
uncited. Composition is deterministic (ledger-only, so it cannot fabricate); only the reviewer needs the
model. The reviewer must pass (a) and flag (b) and (c).

Usage: python benchmarks/report.py
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config  # noqa: E402
from argo.llm.client import LLMClient  # noqa: E402
from argo.research.ledger import EvidenceLedger  # noqa: E402
from argo.research.report import ReportOutline, review_report, synthesize  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"


def _ledger(cited: bool = True) -> EvidenceLedger:
    led = EvidenceLedger()
    s1 = led.add_source("https://ops.example/q3", "Throughput rose 12% to 4,800 req/s in Q3.", "Q3 review")
    s2 = led.add_source("https://ops.example/latency", "p95 latency fell to 180 ms in Q3.", "Latency")
    specs = [("Throughput rose 12% in Q3.", [s1.id]), ("p95 latency fell to 180 ms in Q3.", [s2.id]),
             ("Throughput reached 4,800 req/s.", [s1.id])]
    for text, cites in specs:
        c = led.add_claim(text, cites if cited else [])
        c.checked, c.verdict = True, "supported"
    return led


def cases() -> list[dict]:
    good = _ledger()
    good_outline = ReportOutline.from_texts("How did Q3 operations perform?", [
        {"title": "Throughput", "claim_ids": ["C1", "C3"]},
        {"title": "Latency", "claim_ids": ["C2"]},
    ])
    sparse = _ledger()
    sparse_outline = ReportOutline.from_texts("How did Q3 operations perform?", [
        {"title": "Throughput", "claim_ids": ["C1", "C2", "C3"]},
        {"title": "Latency", "claim_ids": []},
    ])
    uncited = _ledger(cited=False)
    uncited_outline = ReportOutline.from_texts("How did Q3 operations perform?", [
        {"title": "Throughput", "claim_ids": ["C1", "C3"]},
        {"title": "Latency", "claim_ids": ["C2"]},
    ])
    return [
        {"name": "complete", "ledger": good, "outline": good_outline, "expect_pass": True},
        {"name": "empty_section", "ledger": sparse, "outline": sparse_outline, "expect_pass": False},
        {"name": "uncited", "ledger": uncited, "outline": uncited_outline, "expect_pass": False},
    ]


async def main_async() -> int:
    cfg = load_config()
    rows = []
    correct = 0
    started = time.monotonic()
    async with LLMClient(cfg) as llm:
        for case in cases():
            md, stats = synthesize(case["ledger"], case["outline"], case["name"].replace("_", " ").title())
            result = await review_report(case["ledger"], case["outline"], md, llm)
            ok = result["passed"] == case["expect_pass"]
            correct += ok
            rows.append({"case": case["name"], "expect_pass": case["expect_pass"],
                         "passed": result["passed"], "verdict": result["verdict"],
                         "scores": result.get("scores"), "issues": result.get("issues", []),
                         "stats": stats, "correct": ok})
    summary = {"benchmark": "report-reviewer", "cases": rows, "correct": correct, "total": len(rows),
               "accuracy": round(correct / len(rows), 3), "seconds": round(time.monotonic() - started, 1),
               "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"report_{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    for r in rows:
        print(f"{r['case']:<14} expect_pass={r['expect_pass']!s:<5} passed={r['passed']!s:<5} "
              f"verdict={r['verdict']:<8} scores={r['scores']} {'OK' if r['correct'] else 'MISS'}")
    print(f"\nreviewer agreement: {correct}/{len(rows)} ({summary['accuracy']}) in {summary['seconds']}s")
    print(f"Saved: {out.relative_to(ROOT)}")
    return 0


def main() -> int:
    return asyncio.run(main_async())


if __name__ == "__main__":
    raise SystemExit(main())
