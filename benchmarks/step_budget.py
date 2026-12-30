"""Transient final-step reminders in a bounded Argo worker."""
import argparse
import asyncio
import json
import tempfile
from pathlib import Path

from argo.core.types import Message
from benchmarks import trace_repair as tr

PROTOCOL = "dd825cb"
ARMS = ("baseline", "reminder")
CASES = (
    tr.Case("71e070b35d8c136484e91189719c2a4eccd36fc3", "AllUniqueTests", "all_unique",
            "all_unique must use a supplied key even if the callable is falsey. Preserve the default.",
            "class Fold:\n    def __bool__(self): return False\n    def __call__(self, x): return x.lower()\n"
            "assert not mi.all_unique(['Ab', 'ab'], key=Fold())", "absent"),
    tr.Case("cf186b5de4797602fef76c3391da2d110b88a954", "ProductIndexTests", "product_index",
            "product_index must accept a one-shot iterator for the element as well as the pools. "
            "Preserve invalid input errors.",
            "assert mi.product_index(iter('by'), iter('ab'), iter('xy')) == 3", "absent"),
    tr.Case("958990e22c4ab6daf434d89cf2b86d7a4a7a9e3c", "SlicedTests", "sliced",
            "sliced must reject negative slice sizes with ValueError in strict and ordinary modes.",
            "with pytest.raises(ValueError):\n    list(mi.sliced('abcdef', -2))", "absent"),
    tr.Case("adeda34bd11ff636f5f19238cf422a73e1455483", "ExactlyNTests", "exactly_n",
            "exactly_n should return False for negative counts without consuming the input. "
            "Preserve predicate handling, zero and short-circuit evaluation.",
            "assert not mi.exactly_n([], -3)", "absent"),
    tr.CASES[1],
)


def notice(step):
    if step not in (3, 4):
        return None
    remaining = "Two tool-enabled steps remain" if step == 3 else "One tool-enabled step remains"
    return (remaining + ", including this one. If the fix is clear, make the minimal edit now. "
            "If already done, finish. If uncertain, report the blocker instead of guessing.")


class Reminder(tr.Meter):
    async def chat(self, messages, tools=None, **kwargs):
        text = notice(len(self.calls) + 1) if tools else None
        if text:
            messages = [*messages, Message("user", text)]
        reply = await super().chat(messages, tools, **kwargs)
        self.calls[-1]["reminder"] = bool(text)
        return reply


class Worker(tr.Worker):
    def track(self, name, handler):
        measured = super().track(name, handler)

        def record(ctx, **kwargs):
            index = len(self.actions)
            try:
                return measured(ctx, **kwargs)
            finally:
                self.actions[index].update(step=len(self.llm.calls), fingerprint=tr.digest(kwargs))
        return record


def trials():
    for i, case in enumerate(CASES):
        for arm in ARMS[::-1] if i % 2 else ARMS:
            yield case, arm


async def live(path, prepared):
    rows = []
    with path.open("x") as out:
        for case, arm in trials():
            if rows:
                await asyncio.sleep(6)
            with tempfile.TemporaryDirectory() as root:
                row = await tr.attempt(Path(root), case, arm, prepared[case.symbol],
                                       meter_cls=Reminder if arm == "reminder" else tr.Meter,
                                       worker_cls=Worker)
            rows.append(row)
            out.seek(0)
            json.dump(dict(protocol=PROTOCOL, rows=rows), out, indent=2)
            out.write("\n")
            out.truncate()
            out.flush()
            print(case.symbol, arm, row.get("stop"), row.get("codes") or row.get("error") or row.get("invalid"),
                  [(a["step"], a["tool"]) for a in row["actions"]], flush=True)
            if "error" in row:
                return


def prepare(repo):
    return {case.symbol: tr.fixture(repo, case) for case in CASES}


def exhausted_after_read(row):
    return (row["stop"] == "max_iterations"
            and any(a.get("target") for a in row["actions"])
            and not any(a["tool"] == "edit_file" for a in row["actions"]))


def replay():
    rows = []
    for trial in ("trace_repair", "trace_repair_repeat"):
        path = Path(__file__).with_name("results") / f"{trial}_20261230.json"
        report = json.loads(path.read_text())
        tr.summarize(report)
        rows.extend(report["rows"])
    return dict(runs=len(rows), read_target=sum(any(a.get("target") for a in r["actions"]) for r in rows),
                exhausted_without_edit=[r["case"] for r in rows if exhausted_after_read(r)])


def metrics(row):
    calls = row["calls"]
    if ("error" in row or row["model"] != tr.D or row["hints"] or not 1 <= len(calls) <= 5
            or row["stop"] not in ("final", "max_iterations", "no_progress")):
        raise ValueError("Incomplete run or unexpected settings")
    result = dict(calls=len(calls), tokens=0, estimated_cr=0.0, ms=0, reminders=0, reads=0,
                  off_target=0, searches=0, repeated=0, edits=0, failed_edits=0,
                  exhausted=int(exhausted_after_read(row)), inconclusive=0, solved=0)
    summary = row["stop"] in ("max_iterations", "no_progress")
    for step, call in enumerate(calls, 1):
        p, c = call["prompt"], call["completion"]
        if p <= 0 or not 0 < c <= 800 or call["estimated_cr"] != tr.price(tr.D, p, c):
            raise ValueError("Invalid call accounting")
        reminded = (row["arm"] == "reminder" and notice(step) is not None
                    and not (summary and step == len(calls)))
        if call.get("reminder", False) != reminded:
            raise ValueError("Unexpected reminder timing")
        result["reminders"] += reminded
        result["tokens"] += p + c
        result["ms"] += call["ms"]
        result["estimated_cr"] += call["estimated_cr"]
    seen = set()
    previous = 1
    for action in row["actions"]:
        tool, step = action["tool"], action["step"]
        if tool not in tr.TOOLS or not previous <= step <= min(4, len(calls) - int(summary)):
            raise ValueError("Unexpected tool or step")
        previous = step
        if tool == "edit_file":
            result["edits"] += 1
            if action.get("error", True):
                result["failed_edits"] += 1
            else:
                seen.clear()
        else:
            key = (tool, action["fingerprint"])
            result["repeated"] += key in seen
            seen.add(key)
            if tool == "read_file":
                result["reads"] += 1
                result["off_target"] += not action["target"]
            else:
                result["searches"] += 1
    if row.get("invalid"):
        if "codes" in row or row["invalid"] not in ("scope", "unchanged"):
            raise ValueError("Contradictory edit outcome")
    else:
        codes = row["codes"]
        result["solved"] = int(codes["visible"] == codes["upstream"] == 0)
        result["inconclusive"] = int(any(codes[k] not in (0, 1) for k in ("visible", "upstream")))
    return result


def summarize(report):
    if report["protocol"] != PROTOCOL or len(report["rows"]) != len(CASES) * 2:
        raise ValueError("Incomplete step budget comparison")
    groups = {"fresh": {}, "diagnostic": {}}
    solved = {arm: set() for arm in ARMS}
    prompts = {}
    steps = {}
    for row, (case, arm) in zip(report["rows"], trials(), strict=True):
        if (row["arm"] != arm or row["case"] != case.symbol
                or prompts.setdefault(case.symbol, row["task"]) != row["task"]):
            raise ValueError("Unmatched tasks or reordered arms")
        counts = metrics(row)
        fresh = case is not CASES[-1]
        if fresh and counts["solved"]:
            solved[arm].add(case.symbol)
        totals = groups["fresh" if fresh else "diagnostic"].setdefault(arm, {})
        for key, count in counts.items():
            totals[key] = totals.get(key, 0) + count
        steps.setdefault(case.symbol, {})[arm] = dict(
            first_target=next((a["step"] for a in row["actions"] if a.get("target")), None),
            first_edit=next((a["step"] for a in row["actions"] if a["tool"] == "edit_file"), None))
    base, reminder = (groups["fresh"][arm] for arm in ARMS)
    ratio = reminder["estimated_cr"] / base["estimated_cr"]
    gains = sorted(solved["reminder"] - solved["baseline"])
    losses = sorted(solved["baseline"] - solved["reminder"])
    advance = (bool(gains) and not losses and ratio <= 1.1 and not (base["inconclusive"] or reminder["inconclusive"])
               and reminder["failed_edits"] <= base["failed_edits"])
    return dict(groups=groups, steps=steps, cost_ratio=ratio, gains=gains, losses=losses, advance=advance)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--score", type=Path)
    mode.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    if args.score:
        print(json.dumps(summarize(json.loads(args.score.read_text())), indent=2))
    elif args.replay:
        print(json.dumps(replay(), indent=2))
    elif not args.repo:
        parser.error("Supply --repo for controls or live runs")
    else:
        prepared = prepare(args.repo)
        if args.live:
            asyncio.run(live(args.live, prepared))
