"""Synthetic matched caller and validator repairs. See paired_helpers_protocol.md."""
import argparse
import asyncio
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path

from argo.core.types import ToolResult
from benchmarks import step_budget, trace_repair as tr

PROTOCOL = "ad47a4d"
CALLER, HELPER = "parser.py", "rules.py"
FILES = (CALLER, HELPER)
PARENT = """from rules import validate


def parse(text):
    return validate(text)
"""
PREAMBLE = """import pytest
from parser import parse
from rules import validate

"""


@dataclass(frozen=True)
class Pair:
    name: str
    contract: str
    example: str
    caller: str
    validator: str
    boundary: tuple[str, str]
    checks: str

    def files(self, coupled):
        validator = self.validator.replace(*self.boundary) if coupled else self.validator
        return {CALLER: PARENT, HELPER: validator}

    def prompt(self):
        return ("Fix this Python bug. " + self.contract +
                " Both APIs must raise ValueError for invalid inputs. Keep the public interfaces and "
                "have parse call validate. Avoid unrelated changes.\nFailing example: " + self.example +
                '\n  File "parser.py", line 5, in parse\n  File "rules.py", line 3, in validate\n'
                'ValueError: invalid input\nYou have four model steps. Use read_file, grep_files, '
                'edit_file and check_example as needed. Hidden tests run after you finish.')


PORT = Pair(
    "port",
    "parser.parse accepts strings of 1 to 5 ASCII decimal digits, including leading zeros, "
    "after stripping surrounding whitespace. Return the integer port. rules.validate accepts "
    "only plain integers from 0 through 65535 inclusive, excluding bool, and returns the input.",
    "assert parse(' 00443 ') == 443",
    """from rules import validate


def parse(text):
    if not isinstance(text, str):
        raise ValueError('invalid input')
    value = text.strip()
    if not (value.isascii() and value.isdecimal() and 1 <= len(value) <= 5):
        raise ValueError('invalid input')
    return validate(int(value))
""",
    """def validate(value):
    if type(value) is not int or not 0 <= value <= 65535:
        raise ValueError('invalid input')
    return value
""", ("0 <= value", "0 < value"),
    """def test_contract():
    for value in (0, 1, 80, 65535):
        assert type(validate(value)) is int and validate(value) == value
        assert parse(f' {value:05} ') == value
    for value in (-1, True, 65536, 0.0, '80', None):
        with pytest.raises(ValueError):
            validate(value)
    for text in ('', '000001', '65536', '+10', '１', '1_2', '1 2', None, 80):
        with pytest.raises(ValueError):
            parse(text)
""")


BIN = Pair(
    "bin",
    "parser.parse accepts a string with one ASCII letter and two ASCII digits after stripping "
    "surrounding whitespace. Return the label in uppercase. rules.validate accepts only canonical "
    "uppercase strings with the same format, including suffix 00, and returns the input unchanged.",
    "assert parse(' b12 ') == 'B12'",
    """from rules import validate


def parse(text):
    if not isinstance(text, str) or not text.strip().isascii():
        raise ValueError('invalid input')
    return validate(text.strip().upper())
""",
    """def validate(value):
    if not isinstance(value, str) or not (len(value) == 3 and 'A' <= value[0] <= 'Z' and value[1:].isascii() and value[1:].isdecimal()):
        raise ValueError('invalid input')
    return value
""", ("value[1:].isdecimal()", "value[1:].isdecimal() and value[1:] != '00'"),
    """def test_contract():
    for label in ('Z00', 'A01', 'X99'):
        assert validate(label) == label
        assert parse(' ' + label.lower() + ' ') == label
    for label in ('b12', ' B12 ', ' x00 '):
        with pytest.raises(ValueError):
            validate(label)
    for text in ('', 'A1', 'B001', 'C-1', 'C 2', 'ß1', 'ſ10', 'Q２２', '101', None, 123):
        for fn in (parse, validate):
            with pytest.raises(ValueError):
                fn(text)
""")


@dataclass(frozen=True)
class Case:
    pair: Pair
    coupled: bool

    @property
    def symbol(self):
        return self.pair.name + ("_coupled" if self.coupled else "_single")


CASES = (Case(PORT, False), Case(BIN, True), Case(PORT, True), Case(BIN, False))


def check(files, pair, hidden=False):
    body = pair.checks if hidden else "def test_example():\n    " + pair.example + "\n"
    if hidden:
        body += """
def test_delegation():
    import sys
    seen = []
    def observe(frame, event, arg):
        if event == 'call' and frame.f_code is validate.__code__:
            seen.append(True)
    sys.setprofile(observe)
    try:
        """ + pair.example + """
    finally:
        sys.setprofile(None)
    assert seen
"""
    return tr.grade(files, "", None, generated=PREAMBLE + body)["generated"]


def grades(files, pair):
    return dict(visible=check(files, pair), hidden=check(files, pair, True))


def controls():
    for pair in (PORT, BIN):
        single = pair.files(False)
        coupled = pair.files(True)
        shortcut = PARENT.replace("return validate(text)", "return 443" if pair == PORT else "return 'B12'")
        conversion = "int(value)" if pair == PORT else "value.strip().upper()"
        permissive = single[HELPER].replace(
            "    if ", f"    if isinstance(value, str):\n        value = {conversion}\n    if ", 1)
        for label, files, expected in (
            ("permissive helper", single | {HELPER: permissive}, (0, 1)),
            ("single parent / helper only", single, (1, 1)),
            ("coupled parent", coupled, (1, 1)),
            ("caller only", coupled | {CALLER: pair.caller}, (0, 1)),
            ("complete", single | {CALLER: pair.caller}, (0, 0)),
            ("shortcut", single | {CALLER: shortcut}, (0, 1)),
        ):
            actual = grades(files, pair)
            if tuple(actual.values()) != expected:
                raise ValueError((pair.name, label, actual))
        print(pair.name, "controls passed", flush=True)


def workspace(path):
    return {k: (path / k).read_text() for k in FILES}


class Worker(tr.Worker):
    tools = tr.TOOLS | {"check_example"}

    description = "Run only the reported example in a sandbox."

    def example(self, ctx):
        code = check(workspace(self.cfg.workspace), self.case.pair)
        return ToolResult({0: "Example passed", 1: "Example failed"}.get(code, "Example inconclusive"),
                          metadata={"code": code}, is_error=code != 0)

    def _build_registry(self):
        registry = tr.Agent._build_registry(self)
        registry.add("check_example", self.description,
                     {"type": "object", "properties": {}, "additionalProperties": False},
                     self.example, read_only=True, parallel_safe=False)
        if {schema["function"]["name"] for schema in registry.schemas()} != self.tools:
            raise ValueError("Unexpected worker tools")
        for name in self.tools:
            tool = registry.tools[name]
            tool.handler = self.track(name, tool.handler)
        return registry

    def track(self, name, handler):
        def measured(ctx, **kwargs):
            entry = dict(tool=name, step=len(self.llm.calls), error=True)
            self.actions.append(entry)
            if name in ("edit_file", "read_file"):
                path = ctx.resolve(kwargs["path"])
                entry["file"] = path.name if path.parent == self.cfg.workspace and path.name in FILES else None
            if name == "read_file":
                kwargs["limit"] = min(int(kwargs.get("limit", 100)), 100)
            result = handler(ctx, **kwargs)
            entry["error"] = result.is_error
            if name == "check_example":
                entry["code"] = result.metadata["code"]
            return result
        return measured


async def attempt(root, case, arm):
    work = root / "work"
    work.mkdir()
    files = case.pair.files(case.coupled)
    for key, source in files.items():
        (work / key).write_text(source)
    meter = tr.Meter if arm == "baseline" else step_budget.Reminder
    row = await tr.execute(root, case, arm, case.pair.prompt(), [], None, meter, Worker)
    if "error" not in row:
        final = workspace(work)
        row.update(changed=[k for k in FILES if files[k] != final[k]], patch=tr.digest(final),
                   codes=grades(final, case.pair))
    return row


async def live(path, *, reminder=False):
    arm = "reminder" if reminder else "baseline"
    rows = []
    with path.open("x") as out:
        for case in (reversed(CASES) if reminder else CASES):
            if rows:
                await asyncio.sleep(6)
            with tempfile.TemporaryDirectory() as root:
                row = await attempt(Path(root), case, arm)
            rows.append(row)
            out.seek(0)
            json.dump(dict(protocol=PROTOCOL, arm=arm, rows=rows), out, indent=2)
            out.write("\n")
            out.truncate()
            out.flush()
            print(case.symbol, row.get("stop"), row.get("codes"), row.get("changed"), row.get("error"), flush=True)
            if ("error" in row or any(v not in (0, 1) for v in row["codes"].values())
                    or any(a.get("code", 0) not in (0, 1) for a in row["actions"])):
                return


def measure(row, case):
    if ("error" in row or row["model"] != tr.D or row["hints"] or row["task"] != tr.digest(case.pair.prompt())
            or row["stop"] not in ("final", "max_iterations", "no_progress")):
        raise ValueError("Incomplete or mismatched trial")
    summary = row["stop"] != "final"
    calls = row["calls"]
    if not 1 <= len(calls) - summary <= 4:
        raise ValueError("Invalid step count")
    for i, call in enumerate(calls, 1):
        p, c = call["prompt"], call["completion"]
        expected = row["arm"] == "reminder" and i >= 3 and i <= len(calls) - summary
        if (call.get("reminder", False) != expected or p <= 0 or not 0 < c <= 800
                or call["estimated_cr"] != tr.price(tr.D, p, c)):
            raise ValueError("Invalid reminder or usage")
    codes = row["codes"]
    if set(codes) != {"visible", "hidden"} or any(v not in (0, 1) for v in codes.values()):
        raise ValueError("Incomplete grading")
    changed = set(row["changed"])
    if not changed <= set(FILES):
        raise ValueError("Invalid change scope")
    first_reads = {}
    first_edit = last_edit = last_check = 0
    early = False
    previous = 1
    for action in row["actions"]:
        step, tool = action["step"], action["tool"]
        if tool not in Worker.tools or not previous <= step <= len(calls) - summary:
            raise ValueError("Invalid tool sequence")
        previous = step
        if tool == "check_example":
            if action.get("code") not in (0, 1):
                raise ValueError("Inconclusive verification")
            last_check = step
        if action["error"]:
            continue
        if tool == "read_file":
            first_reads.setdefault(action["file"], step)
        if tool == "edit_file":
            if not first_edit:
                first_edit = step
                early = any(first_reads.get(k, step) >= step for k in FILES)
            last_edit = step
    if changed and not first_edit:
        raise ValueError("Unexplained changes")
    return dict(solved=int(not any(codes.values())), visible=int(codes["visible"] == 0),
                unnecessary=int(not case.coupled and HELPER in changed), early=int(early),
                verified=int(bool(last_edit) and last_check > last_edit),
                exhausted=int(row["stop"] == "max_iterations"), calls=len(calls),
                tokens=sum(c["prompt"] + c["completion"] for c in calls),
                estimated_cr=sum(c["estimated_cr"] for c in calls), ms=sum(c["ms"] for c in calls))


def summarize(report):
    arm, rows = report["arm"], report["rows"]
    if report["protocol"] != PROTOCOL or arm not in step_budget.ARMS or len(rows) != len(CASES):
        raise ValueError("Incomplete or incompatible block")
    totals = {}
    outcomes = {}
    cases = CASES if arm == "baseline" else CASES[::-1]
    for case, row in zip(cases, rows, strict=True):
        if row["case"] != case.symbol or row["arm"] != arm:
            raise ValueError("Unexpected trial or order")
        counts = measure(row, case)
        outcomes[case.symbol] = counts
        for key, value in counts.items():
            totals[key] = totals.get(key, 0) + value
    headroom = (arm == "baseline" and 0 < totals["solved"] < len(CASES)
                and any(m["exhausted"] and not m["solved"] for m in outcomes.values()))
    return dict(arm=arm, totals=totals, outcomes=outcomes, headroom=headroom)


def compare(base, reminder):
    if not base["headroom"] or reminder["arm"] != "reminder":
        raise ValueError("No eligible baseline or reminder")
    before, after = base["totals"], reminder["totals"]
    losses = [k for k, v in base["outcomes"].items() if v["solved"] and not reminder["outcomes"][k]["solved"]]
    ratio = after["estimated_cr"] / before["estimated_cr"]
    advance = (after["solved"] > before["solved"] and not losses and ratio <= 1.1
               and after["unnecessary"] <= before["unnecessary"] and after["early"] <= before["early"])
    return dict(baseline=before, reminder=after, regressions=losses, cost_ratio=ratio, advance=advance)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--live", type=Path)
    mode.add_argument("--score", type=Path)
    parser.add_argument("--baseline", type=Path, help="Required to run or compare a reminder block")
    args = parser.parse_args()
    base = summarize(json.loads(args.baseline.read_text())) if args.baseline else None
    if base and (not base["headroom"] or base["totals"]["calls"] > 17):
        parser.error("Baseline did not qualify for reminders")
    if args.score:
        result = summarize(json.loads(args.score.read_text()))
        print(json.dumps(compare(base, result) if base else result, indent=2))
    else:
        controls()
        if args.live:
            asyncio.run(live(args.live, reminder=bool(base)))
