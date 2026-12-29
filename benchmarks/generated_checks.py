"""Independent regression test pilot. See generated_checks_protocol.md."""
import argparse
import ast
import asyncio
import json
import tempfile
from pathlib import Path

from benchmarks.diagnostic_repair import digest
from benchmarks.edit_transfer import attempt, paced_sender
from benchmarks.escalation import ARMS, TASKS, check_source, fixture
from benchmarks.live_routes import D, Q

PROTOCOL = "ffeb2d3"
SINGLE = "d785bac"
FEEDBACK = "4eb8cf2"


def prompt(name, context):
    interface = "running_min(iterable, maxlen=n)" if name == "_windowed_running_min" else name
    return ('Return only JSON {"tests":"complete Python pytest module as a string"}. Write concise '
            'regression tests for this more-itertools bug. Include boundary cases that would catch '
            'incomplete fixes. Use finite inputs, import pytest and import more_itertools as mi. '
            'Use top-level test_ functions with assertions. No skips, xfail, mocks, I/O or markdown. '
            f'Public interface: mi.{interface}\nTask: {context["request"]}\nOriginal:\n{context["code"]}')


def module(value):
    if not isinstance(value, dict) or set(value) != {"tests"}:
        return None
    source = value["tests"]
    if not isinstance(source, str) or len(source) > 8192:
        return None
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return None
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            if any(isinstance(n, ast.Assert) or isinstance(n, ast.Attribute) and n.attr == "raises"
                   for n in ast.walk(node)):
                return source
    return None


def single_prompt(name, context):
    interface = "running_min(iterable, maxlen=n)" if name == "_windowed_running_min" else name
    return ('Return only JSON {"body":"Python statements"}. Write ONE tiny regression check '
            'for the bug, targeting a non-obvious boundary case. At most 8 short lines. '
            'Only the unindented body of a pytest function. pytest and more_itertools as mi '
            'already imported. Use assert or pytest.raises. No prose, skips, I/O or markdown. '
            f'Public interface: mi.{interface}\nTask: {context["request"]}\nOriginal:\n{context["code"]}')


def single_module(value):
    if not isinstance(value, dict) or set(value) != {"body"} or not isinstance(value["body"], str):
        return None
    return module({"tests": check_source(value["body"])})


def needs_revision(row):
    return bool(row["digest"] and row["controls"] and verdict(row["controls"][0]) == 0)


def grade_check(call, value, tests, evaluate, sources):
    return dict(call=call, digest=digest(value) if tests else None,
                controls=[evaluate(src, generated=tests) for src in sources] if tests else None)


async def run(fixtures, send, save, *, single=False, feedback=False):
    rows = []
    for i, (name, (context, evaluate, sources)) in enumerate(fixtures.items()):
        if single or feedback:
            request = single_prompt(name, context)
            call, value = await send(Q, request, 300)
            tests = single_module(value)
        else:
            call, value = await send(Q, prompt(name, context), 800)
            tests = module(value)
        row = dict(case=name, repairs=[], **grade_check(call, value, tests, evaluate, sources))
        rows.append(row)
        save(rows)
        print(name, row["controls"], flush=True)
        if "error" in call:
            return

        if feedback and needs_revision(row):
            revision = (request + "\nPrevious response: " + json.dumps(value)
                        + "\nThis check passed twice on the buggy original. Replace it with one "
                        "check exposing the bug while accepting correct behavior. Same JSON format.")
            call, value = await send(Q, revision, 300)
            row["revision"] = grade_check(call, value, single_module(value), evaluate, sources)
            save(rows)
            print(name, "revision", row["revision"]["controls"], flush=True)
            if "error" in call:
                return
        if single or feedback:
            continue

        def score(answer):
            return dict(evaluate(answer), generated=evaluate(answer, generated=tests) if tests else None)

        for arm in reversed(ARMS) if i % 2 else ARMS:
            repair = await attempt(name, arm, context, score, send, project="more-itertools")
            row["repairs"].append(repair)
            save(rows)
            print(arm, repair["scores"], repair["invalid"], flush=True)
            if any("error" in c for c in repair["calls"]):
                return


async def live(repo, path, *, single=False, feedback=False):
    protocol = FEEDBACK if feedback else SINGLE if single else PROTOCOL
    with tempfile.TemporaryDirectory() as root, path.open("x") as out:
        fixtures = {k: fixture(repo, k, task, with_controls=True) for k, task in TASKS.items()}

        if single or feedback:
            fixtures = dict(reversed(fixtures.items()))

        def save(rows):
            out.seek(0)
            json.dump(dict(protocol=protocol, rows=rows), out, indent=2)
            out.write("\n")
            out.truncate()
            out.flush()

        await run(fixtures, paced_sender(root, 240), save, single=single, feedback=feedback)


def verdict(pair):
    if pair in ([0, 0], [1, 1]) and all(type(code) is int for code in pair):
        return pair[0]
    return None


def summarize(report):
    rows = report["rows"]
    feedback = report["protocol"] == FEEDBACK
    single = report["protocol"] in (SINGLE, FEEDBACK)
    expected = list(reversed(TASKS)) if single else list(TASKS)
    if report["protocol"] not in (PROTOCOL, SINGLE, FEEDBACK) or [r["case"] for r in rows] != expected:
        raise ValueError("Incomplete or incompatible run")
    totals = {key: dict(calls=0, tokens=0, estimated_cr=0) for key in ("generation", *ARMS)}
    controls = dict(stable=0, parents=0, partials=0, gold_rejected=0)
    outcomes = dict(invalid=0, inconclusive=0, visible_failed=0, upstream_pass=0, upstream_fail=0,
                    checked_pass=0, checked_fail=0, detected=0, false_alarms=0,
                    manual_detected=0, manual_false_alarms=0)

    def charge(key, call, model, limit):
        if ("error" in call or call["model"] != model or call["prompt"] <= 0
                or not 0 < call["completion"] <= limit or call["estimated_cr"] <= 0):
            raise ValueError("Invalid call or missing usage")
        totals[key]["calls"] += 1
        totals[key]["tokens"] += call["prompt"] + call["completion"]
        totals[key]["estimated_cr"] += call["estimated_cr"]

    for i, row in enumerate(rows):
        charge("generation", row["call"], Q, 300 if single else 800)
        repairs = row["repairs"]
        arms = () if single else (ARMS[::-1] if i % 2 else ARMS)
        if tuple(r["arm"] for r in repairs) != arms:
            raise ValueError("Missing or reordered arm")
        if repairs and len({r["original"] for r in repairs}) != 1:
            raise ValueError("Different source snippets")
        check = row
        if feedback:
            if needs_revision(row) != ("revision" in row):
                raise ValueError("Missing or untriggered revision")
            if "revision" in row:
                check = row["revision"]
                charge("generation", check["call"], Q, 300)
        parent, partial, gold = map(verdict, check["controls"] or [None]*3)
        stable = bool(check["digest"]) and None not in (parent, partial, gold)
        controls["parents"] += parent == 1
        controls["partials"] += partial == 1
        controls["gold_rejected"] += gold == 1
        for r in repairs:
            arm = r["arm"]
            plan = [(D, 1200)] if arm == "targeted" else [(D, 300), (Q, 900)]
            if r["invalid"] == "diagnosis" and arm == "paired":
                plan.pop()
            for call, (model, limit) in zip(r["calls"], plan, strict=True):
                charge(arm, call, model, limit)
            scores = r["scores"]
            if r["case"] != row["case"] or bool(r["invalid"]) != (scores is None):
                raise ValueError("Mismatched repair")
            if scores is None:
                outcomes["invalid"] += 1
                continue
            result = verdict(scores["generated"])
            stable &= result is not None
            codes = scores["codes"]
            if any(codes[k] not in (0, 1) for k in ("visible", "probe", "upstream")):
                outcomes["inconclusive"] += 1
            elif codes["visible"]:
                outcomes["visible_failed"] += 1
            else:
                missed = codes["upstream"]
                outcomes["upstream_fail" if missed else "upstream_pass"] += 1
                key = "detected" if missed else "false_alarms"
                outcomes["checked_fail" if missed else "checked_pass"] += result is not None
                outcomes[key] += result == 1
                outcomes["manual_" + key] += codes["probe"]
        controls["stable"] += stable
    repair_costs = totals
    if single:
        baseline = Path(__file__).with_name("results") / "generated_checks_20261229.json"
        original = json.loads(baseline.read_text())
        if original["protocol"] != PROTOCOL:
            raise ValueError("Wrong repair baseline")
        repair_costs = summarize(original)["totals"]
    cost = totals["generation"]["estimated_cr"] / sum(repair_costs[k]["estimated_cr"] for k in ARMS)
    usable = (controls["stable"] == 4 and controls["parents"] >= 3 and controls["partials"] >= 3
              and not controls["gold_rejected"] and cost <= .4)
    if single:
        result = dict(controls=controls, generation=totals["generation"], cost_ratio=cost, feasible=usable)
        if feedback:
            result["one_shot"] = summarize(dict(protocol=SINGLE, rows=rows))
        return result
    passed = (usable and not outcomes["inconclusive"]
              and outcomes["detected"] >= 1 and not outcomes["false_alarms"])
    return dict(controls=controls, outcomes=outcomes, totals=totals, cost_ratio=cost, passed=passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path)
    mode.add_argument("--single", type=Path)
    mode.add_argument("--feedback", type=Path)
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.score:
        print(json.dumps(summarize(json.loads(args.score.read_text())), indent=2))
    elif args.repo:
        asyncio.run(live(args.repo, args.live or args.single or args.feedback,
                         single=bool(args.single), feedback=bool(args.feedback)))
    else:
        parser.error("live runs require --repo")
