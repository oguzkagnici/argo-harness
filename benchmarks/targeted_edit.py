"""Matched diagnostic retries with two edit formats. See targeted_protocol.md."""
import argparse
import asyncio
import json
from pathlib import Path

from benchmarks.diagnostic_repair import NAMES, collect_seeds, digest, feedback
from benchmarks.iter_context import CASES, fixture, request, select
from benchmarks.paired_repair import proposal
from benchmarks.shared_review import ask, run

ARMS = ("rewrite", "targeted")
FORMAT = ('Return only a JSON array of 1 to 8 edits of the form '
          '{"method":"name","old_text":"exact text","new_text":"replacement"}. '
          'Apply sequentially to the previous proposal below. Each nonempty old_text '
          'must match exactly once within its method, including whitespace.')


def apply_edits(patch, edits):
    if not isinstance(edits, list) or not 1 <= len(edits) <= 8:
        return None, "format"
    result = patch.copy()
    for edit in edits:
        if (not isinstance(edit, dict) or set(edit) != {"method", "old_text", "new_text"}
                or not all(isinstance(v, str) for v in edit.values()) or not edit["old_text"]):
            return None, "format"
        key, old = edit["method"], edit["old_text"]
        if key not in result:
            return None, "scope"
        start = result[key].find(old)
        if start == -1:
            return None, "missing"
        if result[key].find(old, start + 1) != -1:
            return None, "ambiguous"
        result[key] = result[key].replace(old, edit["new_text"], 1)
    if not proposal(result, patch):
        return None, "format"
    return result, None


async def pilot(client, save, fixtures):
    seeds = await collect_seeds(client, save, fixtures)
    if not seeds:
        return
    for reverse in (False, True):
        for name, (base, failed, changes, trace) in seeds.items():
            nodes, evaluate = fixtures[name]
            case = CASES[name]
            targeted = request(name, case, nodes, select(nodes, case.edits), output=FORMAT)
            for arm in reversed(ARMS) if reverse else ARMS:
                prompt = feedback(base if arm == "rewrite" else targeted, failed, changes, trace, "diagnostic")
                call, value = await ask(client, prompt, 1200)
                if arm == "targeted":
                    patch, invalid = apply_edits(failed, value)
                else:
                    patch = proposal(value, case.edits)
                    invalid = None if patch else "format"
                row = dict(case=name, arm=arm, call=call, reverse=reverse, seed=digest(failed),
                           invalid=invalid, codes=None)
                if patch:
                    row["digest"] = digest(patch)
                    row["codes"] = evaluate(patch)
                save(row)
                if "error" in call:
                    return
                await asyncio.sleep(6)


def solved(row):
    return row["codes"] == {"visible": 0, "upstream": 0}


def repeated(row):
    return row.get("digest") == row["seed"]


def metrics(group):
    return dict(calls=len(group), solved=sum(map(solved, group)),
                tokens=sum(r["call"]["prompt"] + r["call"]["completion"] for r in group),
                estimated_cr=round(sum(r["call"]["estimated_cr"] for r in group), 9))


def summarize(rows):
    if any("error" in r["call"] for r in rows):
        raise ValueError("Incomplete provider usage")
    seeds = rows[:len(NAMES)]
    if [(r["case"], r["arm"]) for r in seeds] != [(k, "seed") for k in NAMES]:
        raise ValueError("Missing seed")
    eligible = {r["case"]: r["digest"] for r in seeds if r["codes"] and r["codes"]["visible"] == 1}
    expected = [(k, b, a, d) for b in (False, True) for k, d in eligible.items()
                for a in (reversed(ARMS) if b else ARMS)]
    trials = rows[len(NAMES):]
    if [(r["case"], r["reverse"], r["arm"], r["seed"]) for r in trials] != expected:
        raise ValueError("Incomplete or unmatched trial")
    totals, wins = {}, {}
    for arm in ARMS:
        group = [r for r in trials if r["arm"] == arm]
        wins[arm] = {(r["case"], r["reverse"]) for r in group if solved(r)}
        totals[arm] = dict(metrics(group), invalid=sum(bool(r["invalid"]) for r in group),
                           repeats=sum(map(repeated, group)))
    gains = wins["targeted"] - wins["rewrite"]
    consistent = [{k for k in eligible if (k, False) in pairs and (k, True) in pairs}
                  for pairs in (gains, wins["targeted"])]
    cheaper = totals["targeted"]["estimated_cr"] <= .85 * totals["rewrite"]["estimated_cr"]
    complete = len(eligible) == len(NAMES)
    passed = (complete and wins["targeted"] >= wins["rewrite"]
              and bool(consistent[0] or (consistent[1] and cheaper)))
    switches = {r["case"] for r in trials if r["arm"] == "rewrite" and not r["reverse"] and repeated(r)}
    replay = {a: metrics([r for r in trials if r["reverse"] and r["case"] in switches and r["arm"] == a])
              for a in ARMS}
    before, after = replay["rewrite"], replay["targeted"]
    switch_pass = (complete and after["solved"] > before["solved"]
                   and after["estimated_cr"] <= before["estimated_cr"])
    return dict(seeds=metrics(seeds), totals=totals, edit_gate=passed,
                repeat_wins=sum(solved(r) and repeated(r) for r in trials),
                switch_cases=sorted(switches), replay=replay, switch_gate=switch_pass)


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
        asyncio.run(run(args.live, lambda client, save: pilot(client, save, fixtures), protocol="6407875"))
    else:
        parser.error("--repo is required for live tests")
