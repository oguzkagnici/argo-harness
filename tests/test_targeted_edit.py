import ast
import json
from unittest.mock import AsyncMock

import pytest

from argo.config import ArgoConfig
from argo.tools.base import ToolContext
from argo.tools.files import _edit_file
from benchmarks import targeted_edit as edit
from benchmarks.edit_guard import replay


def test_identical_edit_guard(tmp_path):
    result = replay(tmp_path)
    assert result.pop("real_writes") == 2
    for row in result.values():
        assert row == dict(unchanged_bytes=True, unchanged_time=True, events=0, rejected=True)
    ctx = ToolContext(ArgoConfig(workspace=tmp_path))
    (tmp_path / "sample").write_text("a a")
    assert "identical" in _edit_file(ctx, "sample", "a", "a", True).content
    assert "occurs" in _edit_file(ctx, "sample", "a", "a").content
    assert "not found" in _edit_file(ctx, "sample", "z", "z").content


def operation(old, new, key="f"):
    return dict(method=key, old_text=old, new_text=new)


def test_sequential_edits_are_atomic():
    start = {"f": "aaa!"}
    change = operation("!", "?")
    assert edit.apply_edits(start, [change, operation("?", "!!")]) == ({"f": "aaa!!"}, None)
    for other, reason in [(operation("aa", "a"), "ambiguous"), (change, "missing"),
                          (operation("a", "x", "g"), "scope"), (operation("", "x"), "format")]:
        assert edit.apply_edits(start, [change, other]) == (None, reason)
    assert start == {"f": "aaa!"}
    for bad in ([], None, [change]*9, ["invalid"]):
        assert edit.apply_edits(start, bad) == (None, "format")


async def test_replay_on_shared_seed(monkeypatch):
    fixtures, seeds, saved, prompts = {}, {}, [], []
    for name in edit.NAMES:
        case = edit.CASES[name]
        patch = {k: f"def {k}(self): return 1" for k in case.edits}
        nodes = {k: ast.parse(code).body[0] for k, code in patch.items()}
        base = edit.request(name, case, nodes, edit.select(nodes, case.edits))
        seeds[name] = (base, patch, {}, "test_visible.py:2")
        saved.append(dict(case=name, arm="seed", call=dict(prompt=1, completion=1, estimated_cr=.001),
                          codes=dict(visible=1, upstream=1), digest=edit.digest(patch)))

        def evaluate(candidate):
            rc = int(any("return 1" in v for v in candidate.values()))
            return dict(visible=rc, upstream=rc)
        fixtures[name] = nodes, evaluate

    async def reply(client, text, limit):
        assert limit == 1200
        prompts.append(text)
        keys = json.loads(text.split("Requested: ")[1].splitlines()[0])
        value = ([operation("1", "2", k) for k in keys] if "JSON array" in text
                 else {k: f"def {k}(self): return 1" for k in keys})
        return dict(prompt=1, completion=1, estimated_cr=.001), value

    monkeypatch.setattr(edit, "ask", reply)
    monkeypatch.setattr(edit, "collect_seeds", AsyncMock(return_value=seeds))
    monkeypatch.setattr(edit.asyncio, "sleep", AsyncMock())
    await edit.pilot(None, saved.append, fixtures)
    assert len(prompts) == 12
    assert prompts[0].split("Previous proposal:")[1] == prompts[1].split("Previous proposal:")[1]
    report = edit.summarize(saved)
    assert report["edit_gate"] and report["switch_gate"]
    assert report["totals"]["rewrite"]["repeats"] == 6
    assert report["replay"]["targeted"]["solved"] == 3
    with pytest.raises(ValueError):
        edit.summarize(saved[:-1])
    saved[-1]["seed"] = "different"
    with pytest.raises(ValueError):
        edit.summarize(saved)
