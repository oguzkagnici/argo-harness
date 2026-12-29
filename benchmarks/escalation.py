"""Conditional repair on held-out tasks. See escalation_protocol.md."""
import argparse
import ast
import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from textwrap import indent

from benchmarks.click_repair import git
from benchmarks.edit_transfer import compare_live
from benchmarks.iter_context import SOURCE, grade
from benchmarks.live_routes import D, Q


@dataclass(frozen=True)
class Task:
    revision: str
    tests: str
    request: str
    visible: str
    probe: str
    partial: str
    module: str = SOURCE


TASKS = {
    "replace": Task("af341af7fd98bd77246930eed7260ee64f83201e", "ReplaceTests",
        "Empty inputs must produce nothing and never call pred, including larger windows. "
        "Keep lazy behavior, actual None items and existing nonempty semantics.",
        "assert list(mi.replace([], lambda *args: False, [3], window_size=2)) == []",
        """for width in (2, 4):
    calls = []
    assert not list(mi.replace(iter([]), lambda *xs: calls.append(xs) or True, [5], window_size=width))
    assert not calls
    assert list(mi.replace([None], lambda *xs: False, [], window_size=width)) == [None]""",
        "if isinstance(iterable, list) and not iterable: return"),
    "one": Task("def2dabea858b6ecb84ee0c52e6e07929f2c409c", "OneTests",
        "Honor supplied exceptions even when falsey for empty and overlong inputs. Avoid "
        "formatting items if a custom exception is supplied.",
        """class Empty(Exception):
    def __bool__(self): return False
with pytest.raises(Empty):
    mi.one([], too_short=Empty())""",
        """class Broken:
    def __repr__(self): raise RuntimeError
class Custom(Exception):
    def __bool__(self): return False
err = Custom()
with pytest.raises(Custom) as caught:
    mi.one(iter([Broken(), 2, 3]), too_long=err)
assert caught.value is err""",
        "if too_short is not None and iterable == []: raise too_short"),
    "chunked_even": Task("fbd55137fe47b44f55190c3714c75f1b21bf834d", "ChunkedEvenTests",
        "Zero size must yield nothing. Negative sizes must raise ValueError with message "
        "'n must be at least 0'. Neither should advance the input iterator.",
        "assert list(mi.chunked_even([1, 2], 0)) == []",
        """for n in (-2, 0):
    seq = iter(range(7))
    if n < 0:
        with pytest.raises(ValueError, match='n must be at least 0'):
            list(mi.chunked_even(seq, n))
    else:
        assert not list(mi.chunked_even(seq, n))
    assert next(seq) == 0""",
        "if n == 0: return"),
    "_windowed_running_min": Task("d992be0de9383ddcaae3a24866a2d96b52132b07", "TestRunningMin",
        "Preserve the first equal minimum still in the current window, including when older "
        "ties expire. Keep sliding-window behavior and support objects with only less-than.",
        "assert type(list(mi.running_min([1, 1.0], maxlen=2))[-1]) is int",
        """from fractions import Fraction
data = [3, 1.0, 1, Fraction(1), 4, 0, 0.0]
for width in (1, 3, 4):
    expected = [min(data[max(0, i-width+1):i+1]) for i in range(len(data))]
    actual = list(mi.running_min(iter(data), maxlen=width))
    assert len(expected) == len(actual)
    assert all(a is b for a, b in zip(actual, expected))""",
        """if maxlen == 2:
    window = deque(maxlen=2)
    for item in iterator:
        window.append(item)
        yield min(window)
    return""", "more_itertools/recipes.py"),
}


def check_source(body):
    return "import pytest\nimport more_itertools as mi\n\ndef test_case():\n" + indent(body, "    ") + "\n"


def fixture(repo, name, task, *, with_controls=False):
    rev = task.revision
    files = {f"more_itertools/{key}.py": git(repo, "show", rev + "^:more_itertools/" + key + ".py")
             for key in ("recipes", "__init__", "more")}
    files["test_more.py"] = git(repo, "show", rev + ":tests/test_more.py")
    files["test_visible.py"] = check_source(task.visible)

    def function(source):
        return next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == name)

    parent = files[task.module]
    node = function(parent)
    lines = parent.splitlines(keepends=True)
    snippet = ast.get_source_segment(parent, node)

    def evaluate(answer, *, generated=None):
        source = "".join(lines[:node.lineno-1]) + answer + "\n" + "".join(lines[node.end_lineno:])
        candidate = files | {task.module: source}
        if generated is not None:
            return [grade(candidate, task.tests, candidate[SOURCE], generated=generated)["generated"]
                    for _ in range(2)]
        codes = grade(candidate, task.tests, candidate[SOURCE], probe=check_source(task.probe))
        return dict(visible=codes["visible"] == 0, probe=codes["probe"] == 0,
                    combined=codes["visible"] == codes["upstream"] == 0, codes=codes)

    fixed = git(repo, "show", rev + ":" + task.module)
    partial = snippet.splitlines(keepends=True)
    partial.insert(node.body[0].lineno - node.lineno, indent(task.partial, "    ") + "\n")
    sources = (snippet, "".join(partial), ast.get_source_segment(fixed, function(fixed)))
    controls = [evaluate(s)["codes"] for s in sources]
    # Independent checks may expose behavior outside the upstream class.
    original, incomplete, gold = controls
    if (set(original.values()) != {1} or set(gold.values()) != {0} or incomplete["visible"] != 0
            or incomplete["probe"] != 1 or incomplete["upstream"] not in (0, 1)):
        raise ValueError(f"{name}: {controls}")
    print(name, "partial control", incomplete, flush=True)
    context = dict(code=snippet, request=task.request, visible=files["test_visible.py"], file=task.module)
    return (context, evaluate, sources) if with_controls else (context, evaluate)


ARMS = ("targeted", "paired")


def escalate(policy, scores):
    if not scores:
        return False
    codes = scores["codes"]
    return codes["visible"] == 1 or (
        policy == "verified" and codes["visible"] == 0 and codes["probe"] == 1
    )


def summarize(rows):
    expected = [(k, b, a) for b in (False, True) for k in TASKS for a in (reversed(ARMS) if b else ARMS)]
    if [(r["case"], r["reverse"], r["arm"]) for r in rows] != expected:
        raise ValueError("Missing or unexpected trial")
    if any(len({r["original"] for r in rows if r["case"] == k}) != 1 for k in TASKS):
        raise ValueError("Source mismatch")
    checks = dict(visible_passes=0, upstream_misses=0, detected=0, false_alarms=0)
    matrix = {}
    for r in rows:
        calls = r["calls"]
        route = [D, Q] if r["arm"] == "paired" and r["invalid"] != "diagnosis" else [D]
        if [c["model"] for c in calls] != route or any("error" in c for c in calls):
            raise ValueError("Unexpected route or provider failure")
        matrix.setdefault((r["case"], r["reverse"]), {})[r["arm"]] = r
        if not r["scores"]:
            continue
        codes = r["scores"]["codes"]
        if set(codes) != {"visible", "probe", "upstream"} or any(rc not in (0, 1) for rc in codes.values()):
            raise ValueError("Indeterminate test run")
        if codes["visible"] == 0:
            checks["visible_passes"] += 1
            checks["upstream_misses"] += codes["upstream"]
            checks["detected"] += codes["probe"] == codes["upstream"] == 1
            checks["false_alarms"] += codes["probe"] == 1 and codes["upstream"] == 0

    verification = checks["detected"] > 0 and checks["false_alarms"] == 0
    wins, totals = {}, {}
    for policy in ("direct", "paired", "visible", "verified"):
        calls, escalated = [], []
        invalid = visible_failed = upstream_failed = 0
        wins[policy] = set()
        for key, arms in matrix.items():
            row = arms["paired" if policy == "paired" else "targeted"]
            if policy in ("visible", "verified") and escalate(policy, row["scores"]):
                calls.extend(row["calls"])
                row = arms["paired"]
                escalated.append(key)
            calls.extend(row["calls"])
            if not row["scores"]:
                invalid += 1
                continue
            codes = row["scores"]["codes"]
            if codes["visible"]:
                visible_failed += 1
            elif codes["upstream"]:
                upstream_failed += 1
            else:
                wins[policy].add(key)
        cost = round(sum(c["estimated_cr"] for c in calls), 9)
        count = len(wins[policy])
        totals[policy] = dict(solved=count, calls=len(calls), escalated=escalated, estimated_cr=cost,
                              invalid=invalid, visible_failed=visible_failed, upstream_failed=upstream_failed,
                              tokens=sum(c["prompt"] + c["completion"] for c in calls),
                              cr_per_fix=cost/count if count else None)
    for policy in ("visible", "verified"):
        gains = wins[policy] - wins["direct"]
        totals[policy]["passed"] = (
            any(all((k, b) in gains for b in (False, True)) for k in TASKS)
            and wins[policy] >= wins["direct"] and len(wins[policy]) >= len(wins["paired"])
            and totals[policy]["estimated_cr"] <= totals["paired"]["estimated_cr"]
            and (policy == "visible" or verification)
        )
    return dict(totals=totals, verification=checks, verification_passed=verification)


def score_reports(first, followup=None):
    if first["protocol"] != "26c4846":
        raise ValueError("Expected the original protocol")
    rows = first["rows"]
    if followup is None:
        return summarize(rows)
    if followup["protocol"] != "f31f344" or not all(r["reverse"] for r in followup["rows"]):
        raise ValueError("Expected a complete reversed follow-up")
    if not any(r["reverse"] and any("error" in c for c in r["calls"]) for r in rows):
        raise ValueError("No interrupted reversed block")
    report = summarize([r for r in rows if not r["reverse"]] + followup["rows"])
    return dict(report, followup_only=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--live", type=Path)
    mode.add_argument("--reverse-block", type=Path)
    mode.add_argument("--score", type=Path)
    parser.add_argument("--followup", type=Path)
    args = parser.parse_args()
    if args.score:
        followup = json.loads(args.followup.read_text()) if args.followup else None
        print(json.dumps(score_reports(json.loads(args.score.read_text()), followup), indent=2))
    elif args.repo:
        fixtures = {k: fixture(args.repo, k, t) for k, t in TASKS.items()}
        if args.live:
            asyncio.run(compare_live(args.live, fixtures, ARMS, "26c4846", "more-itertools"))
        elif args.reverse_block:
            asyncio.run(compare_live(args.reverse_block, fixtures, ARMS, "f31f344", "more-itertools",
                                     orders=(True,), timeout=240))
    else:
        parser.error("--repo required for live runs or controls")
