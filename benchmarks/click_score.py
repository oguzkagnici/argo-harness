"""Score saved Click trials without repository access or live calls."""
import argparse
import json
from pathlib import Path

from benchmarks.click_repair import PAIRS


def summarize(rows):
    expected = [("+".join(pair), reverse) for reverse in (False, True) for pair in PAIRS]
    if [(r["case"], r["reverse"]) for r in rows] != expected or any(r.get("incomplete") for r in rows):
        raise ValueError("Need all four completed trials")
    totals, solved = {}, {}
    for arm in ("single", "conditional", "full", "scoped"):
        wins = solved[arm] = set()
        calls = []
        pairs = 0
        for row in rows:
            keys = row["case"].split("+")
            scores = row["scores"][arm]
            selected = row["calls"]["single" if arm == "conditional" else arm]
            if len(selected) != (2 if arm in ("full", "scoped") else 1):
                raise ValueError("Missing calls")
            calls.extend(selected)
            if arm == "conditional":
                retries = row["calls"]["retry"]
                initial = row["scores"]["single"]
                if [r["key"] for r in retries] != [k for k in keys if initial[k] and not initial[k]["visible"]]:
                    raise ValueError("Retry inconsistent with visible checks")
                calls.extend(retries)
            passed = [k for k in keys if scores[k] and scores[k]["visible"] and scores[k]["combined"]]
            pairs += len(passed) == len(keys)
            wins.update((row["reverse"], k) for k in passed)
        totals[arm] = dict(issues=len(wins), pairs=pairs, calls=len(calls),
                           malformed=sum(not c["format_ok"] for c in calls),
                           prompt=sum(c["prompt"] for c in calls),
                           completion=sum(c["completion"] for c in calls),
                           estimated_cr=round(sum(c["estimated_cr"] for c in calls), 9))
    scoped = (solved["scoped"] >= solved["full"] and
              totals["scoped"]["estimated_cr"] <= .85 * totals["full"]["estimated_cr"])
    conditional = (solved["conditional"] > solved["single"] and
                   totals["conditional"]["estimated_cr"] <= 1.25 * totals["single"]["estimated_cr"])
    return dict(totals=totals, scoped_gate=scoped, conditional_gate=conditional)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    print(json.dumps(summarize(json.loads(parser.parse_args().report.read_text())["rows"]), indent=2))
