"""Offline policy comparison for the fixed two-file repair protocol."""
import argparse
import json
from pathlib import Path
from statistics import median

from benchmarks.paired_repair import GROUPS


def select(coupled, slots, tokens, credits, *, daily_accounting=False):
    # Reserve the full pilot envelope before seeing any outcomes or usage.
    if slots < 1 or tokens < 9000 or credits < .020:
        return None
    if slots >= 2 and not coupled and not daily_accounting:
        return "parallel"
    return "single"


def compare(rows):
    if [r["case"] for r in rows] != ["+".join(group) for group in GROUPS]:
        raise ValueError("Incomplete repair matrix")
    totals = {}
    for strategy in ("single", "parallel", "supervised", "adaptive"):
        chosen = []
        for row in rows:
            arm = select(row["coupled"], 2, 9000, .020) if strategy == "adaptive" else strategy
            result = row["arms"].get(arm)
            if not result or not result["valid"]:
                raise ValueError(f"Incomplete or invalid {row['case']} {arm}")
            chosen.append(result)
        totals[strategy] = dict(resolved=sum(r["resolved"] for r in chosen),
                                tokens=sum(r["tokens"] for r in chosen),
                                estimated_cr=round(sum(r["estimated_cr"] for r in chosen), 9),
                                median_ms=median(r["ms"] for r in chosen))
    a, b = totals["adaptive"], totals["single"]
    passed = a["resolved"] >= b["resolved"] and a["estimated_cr"] <= b["estimated_cr"]
    return dict(totals=totals, pilot_gate=passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(json.loads(args.report.read_text())["rows"]), indent=2))
