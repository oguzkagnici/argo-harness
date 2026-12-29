import ast
import json
from unittest.mock import AsyncMock

import pytest

from benchmarks import diagnostic_repair as repair
from benchmarks import iter_context


def test_visible_capture_excludes_upstream(monkeypatch):
    seen = []

    def wrap(cfg, cmd, path, **kwargs):
        seen.append((path / "test_more.py").exists())
        return cmd

    def execute(cmd, **kwargs):
        if len(seen) == 1:
            kwargs["stdout"].write(b"test_visible.py:4: in test_bug\nE   assert 4 == 3\n")
        else:
            assert kwargs["stdout"] == iter_context.subprocess.DEVNULL
        return type("Result", (), {"returncode": 1})

    monkeypatch.setattr(iter_context, "_wrap_command", wrap)
    monkeypatch.setattr(iter_context.subprocess, "run", execute)
    codes, log = iter_context.grade({"test_more.py": "withheld"}, "Tests", "", capture=True)
    assert seen == [False, True]
    assert codes == {"visible": 1, "upstream": 1} and "assert 4 == 3" in log


def test_bounded_trace_and_changes():
    trace = repair.excerpt("noisy output\nE   object at 0x1234\n" + ("    frame\n" * 500))
    assert len(trace) == 900 and "noisy" not in trace and "0x1234" not in trace
    nodes = {"f": ast.parse("def f(self): return 1").body[0]}
    for code, reason in [("def f(self):\n    return 1", "unchanged"),
                         ("def f(self): return 2", "edited"), ("def f(", "syntax error"),
                         ("def g(self): pass", "unexpected definition")]:
        assert repair.classify(nodes, {"f": code}) == {"f": reason}


async def test_paired_feedback_and_gate(monkeypatch):
    prompts = []
    fixtures = {}
    for name in repair.NAMES:
        case = repair.CASES[name]
        nodes = {key: ast.parse(f"def {key}(self): return 1").body[0] for key in case.edits}

        def evaluate(patch, *, capture=False):
            fail = int("return 1" in next(iter(patch.values())))
            codes = dict(visible=fail, upstream=fail)
            return (codes, "E   assert 1 == 2") if capture else codes

        fixtures[name] = nodes, evaluate

    async def ask(client, text, limit):
        assert limit == 1200
        prompts.append(text)
        keys = json.loads(text.split("Requested: ")[1].splitlines()[0])
        value = 2 if "assert 1 == 2" in text else 1
        return (dict(prompt=100, completion=15, estimated_cr=.001),
                {k: f"def {k}(self): return {value}" for k in keys})

    monkeypatch.setattr(repair, "ask", ask)
    monkeypatch.setattr(repair.asyncio, "sleep", AsyncMock())
    rows = []
    await repair.pilot(None, rows.append, fixtures)
    assert len(prompts) == 15
    assert prompts[4].startswith(prompts[3]) and prompts[3] == prompts[10]
    assert prompts[4] == prompts[9]
    report = repair.summarize(rows)
    assert report["passed"]
    assert report["totals"]["flag"]["repeated_patch"] == 6
    assert report["totals"]["diagnostic"]["repeated_patch"] == 0
    rows[4]["codes"]["upstream"] = 1
    assert repair.summarize(rows)["totals"]["diagnostic"]["visible_only"] == 1
    rows[4]["codes"]["upstream"] = 0
    with pytest.raises(ValueError):
        repair.summarize(rows[:-1])
    rows[-1]["seed"] = "wrong"
    with pytest.raises(ValueError):
        repair.summarize(rows)
    rows[-1]["seed"] = rows[2]["digest"]
    rows[4]["call"]["estimated_cr"] = .004
    assert not repair.summarize(rows)["passed"]
    rows[4]["call"]["estimated_cr"] = .001
    rows[4]["codes"] = None
    rows[3]["codes"] = dict(visible=0, upstream=0)
    assert not repair.summarize(rows)["passed"]
