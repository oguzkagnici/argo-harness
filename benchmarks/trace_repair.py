"""Argo tool-use comparison. See trace_repair_protocol.md."""
import argparse
import ast
import asyncio
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from argo.config import ArgoConfig, PolicyConfig, ProviderConfig
from argo.core.agent import Agent
from argo.trace_locations import locate
from benchmarks.click_repair import git
from benchmarks.diagnostic_repair import digest
from benchmarks.escalation import check_source
from benchmarks.iter_context import SOURCE, grade
from benchmarks.live_routes import D, ENDPOINT, price
from benchmarks.strategy import OneShot

PROTOCOL = "23df692"
REPEAT = "05bf397"
TOOLS = {"read_file", "grep_files", "edit_file"}
ARMS = ("baseline", "hint")


@dataclass(frozen=True)
class Case:
    fix: str
    tests: str
    symbol: str
    issue: str
    visible: str
    trace: str = "parent"


CASES = (
    Case("f51a53bfd2fe9504063a33ef5f4a73e30d82d0e2", "InterleaveEvenlyTests", "interleave_evenly",
         "interleave_evenly should yield nothing for zero inputs, with or without explicit empty lengths.",
         "assert list(mi.interleave_evenly([])) == []"),
    Case("0e6acdf9b60765ecf9634d6f5c132ac1bebc616b", "ChunkedTests", "chunked",
         "chunked with negative size must raise ValueError with message 'n must be at least 0'. "
         "Preserve None and zero behavior.",
         "with pytest.raises(ValueError, match='n must be at least 0'):\n    list(mi.chunked('abc', -2))"),
    Case("edb3346f835ca917efbfda5e2d6664ab952da369", "NumericRangeTests", "numeric_range.__reversed__",
         "Reversing an empty numeric_range raises IndexError. Return an empty iterator and preserve laziness.",
         "assert list(reversed(mi.numeric_range(0))) == []", "stale"),
    Case("7847d4324a581da8d0919734a8e50b2a6573b780", "ValueChainTests", "value_chain",
         "value_chain must propagate TypeError raised while consuming an iterator. Preserve scalar handling.",
         "def broken():\n    yield 1\n    raise TypeError('broken')\n"
         "with pytest.raises(TypeError):\n    list(mi.value_chain(broken()))", "absent"),
)


def fixture(repo, case):
    files = {f"more_itertools/{key}.py": git(repo, "show", case.fix + "^:more_itertools/" + key + ".py")
             for key in ("recipes", "more", "__init__")}
    suite = dict(files, **{"test_more.py": git(repo, "show", case.fix + ":tests/test_more.py"),
                           "test_visible.py": check_source(case.visible)})
    codes, log = grade(suite, case.tests, files[SOURCE], capture=True)
    fixed = grade(suite, case.tests, git(repo, "show", case.fix + ":" + SOURCE))
    if set(codes.values()) != {1} or set(fixed.values()) != {0}:
        raise ValueError((case.symbol, codes, fixed, log[:400]))
    if case.symbol == "chunked":
        # pytest.raises hides the original exception traceback.
        exposed = suite | {"test_visible.py": check_source("list(mi.chunked('abc', -2))")}
        _, log = grade(exposed, case.tests, files[SOURCE], capture=True)
    scope = ast.parse(files[SOURCE])
    for part in case.symbol.split("."):
        scope = next(n for n in scope.body if getattr(n, "name", None) == part)
    frames = []
    if case.trace != "absent":
        for path, number, name in re.findall(r'^(more_itertools/\w+\.py):(\d+): in (\w+)', log, re.M):
            line = int(number) + (100000 if case.trace == "stale" else 0)
            frames.append(f'  File "{path}", line {line}, in {name}')
        if not frames:
            raise ValueError(log[:800])
    print(case.symbol, frames, flush=True)
    return files, suite, (scope.lineno, scope.end_lineno), "\n".join(frames)


def prompt(case, trace, locations):
    task = ("Fix this more-itertools bug in the current workspace. " + case.issue +
            "\nOnly package source is present. Use grep_files and read_file (zero-based offset, "
            "100 lines max) as needed, then edit_file with a minimal fix. Tests run separately. "
            "Do not write tests. You have four model steps. After editing finish briefly.")
    if trace:
        task += "\nObserved frames (line numbers may be stale):\n" + trace
    if locations:
        task += "\nLocal definition hints:\n" + "\n".join(
            f"{item['path']}:{item['line']} {item['symbol']} ({item['match']})" for item in locations)
    return task


class Meter(OneShot):
    async def chat(self, messages, tools=None, **kwargs):
        if self.failed or len(self.calls) >= 5:
            raise RuntimeError("Stopped benchmark")
        if self.calls:
            await asyncio.sleep(6)
        started = time.monotonic()
        kwargs.update(max_tokens=800, temperature=0)
        try:
            async with asyncio.timeout(240):
                reply = await super().chat(messages, tools, **kwargs)
            p, c = reply.usage.prompt_tokens, reply.usage.completion_tokens
            if not p or not c:
                raise ValueError("Missing usage")
        except Exception as exc:
            self.failed = type(exc).__name__
            self.http_status = getattr(exc, "status", None)
            raise
        self.calls.append(dict(prompt=p, completion=c, estimated_cr=price(D, p, c),
                               ms=round((time.monotonic()-started)*1000)))
        return reply


class Worker(Agent):
    tools = TOOLS

    def _build_registry(self):
        registry = super()._build_registry()
        if {s["function"]["name"] for s in registry.schemas()} != TOOLS:
            raise ValueError("Unexpected tool set")
        for name in TOOLS:
            tool = registry.tools[name]
            tool.handler = self.track(name, tool.handler)
        return registry

    def track(self, name, handler):
        def measured(ctx, **kwargs):
            entry = dict(tool=name)
            self.actions.append(entry)
            if name == "read_file":
                kwargs["limit"] = min(int(kwargs.get("limit", 100)), 100)
                entry["target"] = False
            result = handler(ctx, **kwargs)
            entry["error"] = result.is_error
            if name == "read_file" and not result.is_error:
                start = max(0, int(kwargs.get("offset", 0)))
                entry["target"] = (ctx.resolve(kwargs["path"]) == self.cfg.workspace / SOURCE
                                   and start < self.span[1] and start + max(1, kwargs["limit"]) >= self.span[0])
            return result
        return measured


async def execute(root, case, arm, task, locations, span, meter_cls, worker_cls):
    work = root / "work"
    cfg = ArgoConfig(workspace=work, data_dir=root / "state", max_iterations=4, compaction_enabled=False,
                     provider=ProviderConfig(base_url=ENDPOINT, model=D, api_key=os.environ["LLM_API_KEY"]),
                     policy=PolicyConfig(network="deny", shell="deny", read_outside_workspace="deny",
                                         write_outside_workspace="deny"),
                     **{k + "_dir": root / k for k in ("session", "skill", "workflow", "index", "spool")})
    cfg.models.reasoning_effort = "none"
    cfg.models.temperature = 0
    row = dict(case=case.symbol, arm=arm, model=D, task=digest(task), hints=locations, actions=[], calls=[])
    async with meter_cls(cfg) as client:
        client.calls, client.failed = row["calls"], None
        worker = worker_cls(cfg, llm=client, allow_tools=worker_cls.tools, mcp_servers=[])
        worker.case = case
        worker.actions, worker.span = row["actions"], span
        try:
            result = await worker.run(task, stream=False)
            row["stop"] = result.stop_reason
        except Exception:
            if not client.failed:
                raise
        finally:
            await worker.close()
        if client.failed:
            return dict(row, error=client.failed, http_status=getattr(client, "http_status", None))
    return row


async def attempt(root, case, arm, prepared, *, meter_cls=Meter, worker_cls=Worker):
    files, suite, span, trace = prepared
    work = root / "work"
    (work / "more_itertools").mkdir(parents=True)
    for key, source in files.items():
        (work / key).write_text(source)
    locations = locate(work / "more_itertools", trace) if arm == "hint" else []
    task = prompt(case, trace, locations)
    row = await execute(root, case, arm, task, locations, span, meter_cls, worker_cls)
    if "error" in row:
        return row
    changed = [key for key in files if files[key] != (work / key).read_text()]
    if changed == [SOURCE]:
        source = (work / SOURCE).read_text()
        row.update(patch=digest(source), codes=grade(suite, case.tests, source))
    else:
        row["invalid"] = "scope" if changed else "unchanged"
    return row


def cases_for(protocol):
    if protocol == REPEAT:
        return (CASES[1],)
    if protocol != PROTOCOL:
        raise ValueError("Unknown protocol")
    return CASES


async def live(prepared, path, protocol):
    rows = []
    with path.open("x") as out:
        for i, case in enumerate(cases_for(protocol)):
            for arm in ARMS[::-1] if i % 2 else ARMS:
                if rows:
                    await asyncio.sleep(6)
                with tempfile.TemporaryDirectory() as root:
                    row = await attempt(Path(root), case, arm, prepared[i])
                rows.append(row)
                out.seek(0)
                json.dump(dict(protocol=protocol, rows=rows), out, indent=2)
                out.write("\n")
                out.truncate()
                out.flush()
                print(case.symbol, arm, len(row["calls"]), row["actions"],
                      row.get("codes") or row.get("error") or row.get("invalid"), flush=True)
                if "error" in row:
                    return


def summarize(report):
    protocol = report["protocol"]
    rows = report["rows"]
    expected = [(case, arm) for i, case in enumerate(cases_for(protocol)) for arm in (ARMS[::-1] if i % 2 else ARMS)]
    if len(rows) != len(expected):
        raise ValueError("Incomplete or incompatible run")

    def totals():
        return dict(solved=0, calls=0, prompt=0, completion=0, ms=0, estimated_cr=0.0,
                    reads=0, off_target=0, grep=0, edits=0, invalid=0, inconclusive=0)

    groups = {group: {arm: totals() for arm in ARMS} for group in ("traced", "absent")}
    solved = {arm: set() for arm in ARMS}
    tasks = {}
    for row, (case, arm) in zip(rows, expected, strict=True):
        if (row["case"] != case.symbol or row["arm"] != arm or row["model"] != D
                or "error" in row or not 1 <= len(row["calls"]) <= 5):
            raise ValueError("Invalid trial, route or provider failure")
        absent = case.trace == "absent"
        if bool(row["hints"]) != (arm == "hint" and not absent):
            raise ValueError("Unexpected hint exposure")
        if case.symbol in tasks and (tasks[case.symbol] == row["task"]) != absent:
            raise ValueError("Incorrect prompt pairing")
        tasks[case.symbol] = row["task"]
        stats = groups["absent" if absent else "traced"][arm]
        for call in row["calls"]:
            p, c = call["prompt"], call["completion"]
            if p <= 0 or not 0 < c <= 800 or call["estimated_cr"] != price(D, p, c):
                raise ValueError("Invalid usage")
            stats["calls"] += 1
            for key in ("prompt", "completion", "ms", "estimated_cr"):
                stats[key] += call[key]
        for action in row["actions"]:
            tool = action["tool"]
            if tool not in TOOLS:
                raise ValueError("Unexpected action")
            if tool == "read_file":
                stats["reads"] += 1
                stats["off_target"] += not action["target"]
            elif tool == "grep_files":
                stats["grep"] += 1
            else:
                stats["edits"] += 1
        if row.get("invalid"):
            if "codes" in row:
                raise ValueError("Invalid edit with grades")
            stats["invalid"] += 1
        else:
            codes = row["codes"]
            if codes["visible"] == codes["upstream"] == 0:
                stats["solved"] += 1
                if not absent:
                    solved[arm].add(case.symbol)
            elif any(codes[k] not in (0, 1) for k in ("visible", "upstream")):
                stats["inconclusive"] += 1
    base, hint = (groups["traced"][arm] for arm in ARMS)
    ratio = hint["estimated_cr"] / base["estimated_cr"]
    lost = sorted(solved["baseline"] - solved["hint"])
    gain = sorted(solved["hint"] - solved["baseline"])
    advance = (bool(gain) and not lost and ratio <= 1.1 and hint["reads"] <= base["reads"]
               and hint["off_target"] <= base["off_target"] and not base["inconclusive"]
               and not hint["inconclusive"])
    result = dict(groups=groups, gained=gain, lost=lost, cost_ratio=ratio)
    if protocol == REPEAT:
        del groups["absent"]
        return dict(result, repeated=advance)
    return dict(result, advance=advance)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", type=Path)
    mode.add_argument("--repeat", type=Path)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.score:
        print(json.dumps(summarize(json.loads(args.score.read_text())), indent=2))
    elif not args.repo:
        parser.error("Supply --repo for controls or live runs")
    else:
        protocol = REPEAT if args.repeat else PROTOCOL
        prepared = [fixture(args.repo, case) for case in cases_for(protocol)]
        if args.live or args.repeat:
            asyncio.run(live(prepared, args.live or args.repeat, protocol))
