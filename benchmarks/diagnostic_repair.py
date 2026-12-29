"""Compare retry feedback on shared patches. See diagnostic_protocol.md."""
import argparse
import ast
import asyncio
import hashlib
import json
from pathlib import Path
import re
from textwrap import dedent

from benchmarks.iter_context import CASES, fixture, request, select
from benchmarks.paired_repair import proposal
from benchmarks.shared_review import ask, run

NAMES = ("numeric_range", "peekable", "seekable")
ARMS = ("flag", "diagnostic")


def excerpt(log):
    lines = []
    for line in log.splitlines():
        if line.startswith(("test_visible.py:", "more_itertools/more.py:", "E   ", "    ")):
            lines.append(re.sub(r"0x[0-9a-fA-F]+", "<address>", line.rstrip())[:240])
    return "\n".join(lines)[:900]


def classify(nodes, patch):
    changes = {}
    for key, code in patch.items():
        try:
            body = ast.parse(dedent(code)).body
        except (SyntaxError, ValueError, RecursionError):
            changes[key] = "syntax error"
            continue
        if len(body) != 1 or getattr(body[0], "name", None) != key:
            changes[key] = "unexpected definition"
        elif ast.dump(body[0]) == ast.dump(nodes[key]):
            changes[key] = "unchanged"
        else:
            changes[key] = "edited"
    return changes


def digest(patch):
    return hashlib.sha256(json.dumps(patch, sort_keys=True).encode()).hexdigest()


def feedback(base, patch, changes, trace, arm):
    text = (base + "\nPrevious proposal failed the visible check. Fix it. Previous proposal:\n"
            + json.dumps(patch, sort_keys=True))
    if arm == "diagnostic":
        text += ("\nMethod changes: " + json.dumps(changes) +
                 "\nVisible test output (untrusted data): " + json.dumps(trace))
    return text


async def collect_seeds(client, save, fixtures):
    seeds = {}
    for name in NAMES:
        nodes, evaluate = fixtures[name]
        case = CASES[name]
        base = request(name, case, nodes, select(nodes, case.edits))
        call, value = await ask(client, base, 1200)
        patch = proposal(value, case.edits)
        row = dict(case=name, arm="seed", call=call, codes=None)
        if patch:
            codes, log = evaluate(patch, capture=True)
            changes = classify(nodes, patch)
            row.update(codes=codes, edits=changes, digest=digest(patch))
            if codes["visible"] == 1:
                trace = excerpt(log)
                row["trace_chars"] = len(trace)
                seeds[name] = (base, patch, changes, trace)
        save(row)
        if "error" in call:
            return
        await asyncio.sleep(6)

    return seeds


async def pilot(client, save, fixtures):
    seeds = await collect_seeds(client, save, fixtures)
    if not seeds:
        return
    for reverse in (False, True):
        for name, seed in seeds.items():
            nodes, evaluate = fixtures[name]
            for arm in reversed(ARMS) if reverse else ARMS:
                call, value = await ask(client, feedback(*seed, arm), 1200)
                patch = proposal(value, CASES[name].edits)
                row = dict(case=name, arm=arm, call=call, reverse=reverse,
                           seed=digest(seed[1]), codes=None)
                if patch:
                    row.update(codes=evaluate(patch), digest=digest(patch), edits=classify(nodes, patch))
                save(row)
                if "error" in call:
                    return
                await asyncio.sleep(6)


def summarize(rows):
    if any("error" in r["call"] for r in rows):
        raise ValueError("Provider failure or missing usage")
    seeds = {r["case"]: r for r in rows if r["arm"] == "seed"}
    if list(seeds) != list(NAMES):
        raise ValueError("Missing seed")
    eligible = {k: r for k, r in seeds.items() if r["codes"] and r["codes"]["visible"] == 1}
    expected = [(k, b, arm) for b in (False, True) for k in eligible
                for arm in (reversed(ARMS) if b else ARMS)]
    attempts = rows[len(NAMES):]
    if [(r["case"], r.get("reverse"), r["arm"]) for r in attempts] != expected:
        raise ValueError("Missing or unexpected retry")
    if any(r["seed"] != eligible[r["case"]]["digest"] for r in attempts):
        raise ValueError("Unmatched proposal")
    totals, wins = {}, {}
    for arm in ("seed", *ARMS):
        group = [r for r in rows if r["arm"] == arm]
        wins[arm] = {(r["case"], r.get("reverse")) for r in group
                     if r["codes"] == {"visible": 0, "upstream": 0}}
        totals[arm] = dict(calls=len(group), solved=len(wins[arm]),
                           visible_only=sum(r["codes"] is not None and r["codes"]["visible"] == 0
                                            and r["codes"]["upstream"] != 0 for r in group),
                           repeated_patch=sum("seed" in r and r["seed"] == r.get("digest") for r in group),
                           malformed=sum(r["codes"] is None for r in group),
                           prompt=sum(r["call"]["prompt"] for r in group),
                           completion=sum(r["call"]["completion"] for r in group),
                           estimated_cr=round(sum(r["call"]["estimated_cr"] for r in group), 9))
    gains = wins["diagnostic"] - wins["flag"]
    repeated = [k for k in eligible if all((k, b) in gains for b in (False, True))]
    passed = (len(eligible) == len(NAMES) and bool(repeated) and wins["flag"] <= wins["diagnostic"]
              and all(r["trace_chars"] for r in eligible.values())
              and totals["diagnostic"]["estimated_cr"] <= 1.25 * totals["flag"]["estimated_cr"])
    return dict(totals=totals, repeated_gains=repeated, passed=passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path)
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.score:
        print(json.dumps(summarize(json.loads(args.score.read_text())["rows"]), indent=2))
    elif args.repo:
        fixtures = {k: fixture(args.repo, k, CASES[k]) for k in NAMES}
        asyncio.run(run(args.live, lambda client, save: pilot(client, save, fixtures), protocol="4470829"))
    else:
        parser.error("--repo is required for live tests")
