"""Automatic in-class dependency selection. See iter_context_protocol.md."""
import argparse
import ast
import asyncio
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from textwrap import dedent, indent

from argo.config import ArgoConfig
from argo.tools.shell import _wrap_command
from benchmarks.click_repair import git
from benchmarks.paired_repair import proposal
from benchmarks.shared_review import ask, run


@dataclass(frozen=True)
class Case:
    revision: str
    edits: tuple
    tests: str
    task: str
    check: str


CASES = {
    "numeric_range": Case("c629214760c78c0a2235e896d335cccfb3a64466", ("__eq__", "__hash__"),
                          "NumericRangeTests", "Support equality and hashing above sys.maxsize. Keep range semantics.",
                          """a = mi.numeric_range(2**70)
b = mi.numeric_range(0, 2**70)
assert a == b
assert hash(a) == hash(b)
assert a != mi.numeric_range(2**70 + 1)"""),
    "peekable": Case("e6ce1b0f65a57c459fc5004ad84158447b65b0ac", ("_get_slice",),
                     "PeekableTests", "Avoid exhausting the source on reverse slices with a finite "
                     "nonnegative start and no stop. Keep Python slicing semantics.",
                     """p = mi.peekable(range(50))
assert p[3::-2] == [3, 1]
assert len(p._cache) == 4
assert next(p) == 0"""),
    "seekable": Case("6b1907de293a655fb77881bf81948f95fd15bd7c", ("peek",),
                     "SeekableTest", "Preserve items after peek and bool when maxlen is zero.",
                     """s = mi.seekable([1, 2, 3], maxlen=0)
assert s.peek() == 1
assert bool(s)
assert list(s) == [1, 2, 3]"""),
    "bucket": Case("67fcf640477c78605580f5ee703a54c73c1e7a8a", ("__init__",),
                   "BucketTests", "Honor callable validators even when they evaluate to false.",
                   """class Reject(set):
    def __call__(self, key):
        return False
b = mi.bucket([1], key=lambda x: x, validator=Reject())
assert 1 not in b"""),
}
SOURCE = "more_itertools/more.py"
IMPLICIT = dict(len="__len__", next="__next__", iter="__iter__", bool="__bool__")


def methods(source, name):
    cls = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == name)
    return {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}


def select(nodes, edits):
    pending = set(edits) | {"__init__"}
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen or name not in nodes:
            continue
        seen.add(name)
        for node in ast.walk(nodes[name]):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
                pending.add(node.attr)
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in IMPLICIT
                    and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id == "self"):
                pending.add(IMPLICIT[node.func.id])
    return [key for key in nodes if key in seen]


def replace(source, nodes, patch):
    lines = source.splitlines(keepends=True)
    for name in sorted(patch, key=lambda key: nodes[key].lineno, reverse=True):
        node = nodes[name]
        lines[node.lineno-1:node.end_lineno] = [indent(dedent(patch[name]), "    ") + "\n"]
    return "".join(lines)


def grade(files, tests, source, *, capture=False, probe=None, generated=None):
    with tempfile.TemporaryDirectory() as root:
        path = Path(root)
        cfg = ArgoConfig(workspace=path, sandbox="bwrap")
        if source is not None:
            (path / "more_itertools").mkdir()
            files = files | {SOURCE: source}
        for rel, value in files.items():
            if rel != "test_more.py" and (generated is None or rel != "test_visible.py"):
                (path / rel).write_text(value, encoding="utf8")
        result = {}
        trace = ""
        # Bound the historical infinite-iterator regression inside the sandbox.
        limits = ("import resource,pytest,sys; resource.setrlimit(resource.RLIMIT_FSIZE,(65536,65536)); "
                  "resource.setrlimit(resource.RLIMIT_AS,(512<<20,512<<20)); ")
        launch = (limits + "sys.exit(pytest.main(['-q','--tb=short','--color=no','-p','no:cacheprovider',sys.argv[1]]))")
        stages = [("visible", "test_visible.py")]
        if probe is not None:
            stages.append(("probe", "test_probe.py"))
        stages.append(("upstream", "test_more.py::" + tests))
        if generated is not None:
            (path / "test_generated.py").write_text(generated, encoding="utf8")
            stages = [("generated", "test_generated.py")]
            launch = limits + """
class Monitor:
    passed = skipped = False
    def pytest_runtest_logreport(self, report):
        self.skipped |= report.skipped or hasattr(report, 'wasxfail')
        self.passed |= report.when == 'call' and report.passed
monitor = Monitor()
rc = pytest.main(['-q', '-p', 'no:cacheprovider', sys.argv[1]], plugins=[monitor])
sys.exit(5 if monitor.skipped or (not rc and not monitor.passed) else rc)
"""
        for key, target in stages:
            if key == "probe":
                (path / target).write_text(probe, encoding="utf8")
            if key == "upstream":
                (path / "test_probe.py").unlink(missing_ok=True)
                (path / "test_more.py").write_text(files["test_more.py"], encoding="utf8")
            cmd = _wrap_command(cfg, [sys.executable, "-B", "-c", launch, target], path, readonly_bwrap=True)
            with tempfile.TemporaryFile() as log:
                record = capture and key == "visible"
                try:
                    rc = subprocess.run(cmd, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
                                                 "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
                                        stdin=subprocess.DEVNULL, stdout=log if record else subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, timeout=15).returncode
                except subprocess.TimeoutExpired:
                    rc = -1
                if record:
                    log.seek(0)
                    trace = log.read(65536).decode("utf8", "replace")
                result[key] = rc
        return (result, trace) if capture else result


def fixture(repo, name, case):
    rev = case.revision
    files = {f"more_itertools/{key}.py": git(repo, "show", rev + "^:more_itertools/" + key + ".py")
             for key in ("recipes", "__init__")}
    files["test_more.py"] = git(repo, "show", rev + ":tests/test_more.py")
    files["test_visible.py"] = "import more_itertools as mi\ndef test_bug():\n" + indent(case.check, "    ")
    source = git(repo, "show", rev + "^:" + SOURCE)
    nodes = methods(source, name)
    fixed = git(repo, "show", rev + ":" + SOURCE)
    gold = methods(fixed, name)

    def evaluate(patch, *, capture=False):
        return grade(files, case.tests, replace(source, nodes, patch), capture=capture)

    before = evaluate({})
    after = evaluate({key: ast.get_source_segment(fixed, gold[key]) for key in case.edits})
    if set(before.values()) != {1} or set(after.values()) != {0}:
        raise RuntimeError(f"{name}: {before=} {after=}")
    return nodes, evaluate


def request(name, case, nodes, keys, *, output=None):
    context = "\n\n".join(ast.unparse(nodes[k]) for k in keys)
    output = output or ("Return only a JSON object mapping each requested method name to a string containing "
                        "its complete replacement def with top-level indentation.")
    return (f"Repair more_itertools.{name}. {case.task}\n"
            f"{output} Preserve signatures and existing "
            "module imports. Use local imports if needed. No markdown.\n"
            f"Requested: {json.dumps(case.edits)}\nVisible check (mi is more_itertools):\n"
            f"{case.check}\nClass methods:\n{context}")


async def pilot(client, save, fixtures):
    for reverse in (False, True):
        for name, case in CASES.items():
            nodes, evaluate = fixtures[name]
            arms = ["full", "selected"]
            for arm in reversed(arms) if reverse else arms:
                keys = list(nodes) if arm == "full" else select(nodes, case.edits)
                call, value = await ask(client, request(name, case, nodes, keys), 1200)
                patch = proposal(value, case.edits)
                codes = evaluate(patch) if patch else None
                save(dict(case=name, reverse=reverse, arm=arm, methods=keys, call=call, codes=codes))
                if "error" in call:
                    return
                await asyncio.sleep(6)


def summarize(rows):
    totals, solved = {}, {}
    for arm in ("full", "selected"):
        items = [r for r in rows if r["arm"] == arm]
        if ([(r["reverse"], r["case"]) for r in items] != [(b, k) for b in (False, True) for k in CASES]
                or any("error" in r["call"] for r in items)):
            raise ValueError("Incomplete comparison")
        solved[arm] = {(r["reverse"], r["case"]) for r in items
                       if r["codes"] == {"visible": 0, "upstream": 0}}
        totals[arm] = dict(solved=len(solved[arm]), malformed=sum(r["codes"] is None for r in items),
                           prompt=sum(r["call"]["prompt"] for r in items),
                           completion=sum(r["call"]["completion"] for r in items),
                           estimated_cr=round(sum(r["call"]["estimated_cr"] for r in items), 9))
    coupled = {(b, "numeric_range") for b in (False, True)}
    passed = (solved["selected"] >= solved["full"] | coupled and
              totals["selected"]["estimated_cr"] <= .85 * totals["full"]["estimated_cr"])
    return dict(totals=totals, passed=passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--live", type=Path)
    mode.add_argument("--score", type=Path)
    args = parser.parse_args()
    if args.score:
        print(json.dumps(summarize(json.loads(args.score.read_text())["rows"]), indent=2))
    elif args.repo:
        fixtures = {k: fixture(args.repo, k, case) for k, case in CASES.items()}
        print("All upstream and visible controls passed", flush=True)
        if args.live:
            asyncio.run(run(args.live, lambda client, save: pilot(client, save, fixtures), protocol="4766c5d"))
    else:
        parser.error("--repo is required for controls and live tests")
