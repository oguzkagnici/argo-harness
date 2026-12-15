"""Replay an archived Flask prediction and a mutation without model calls or test-set access."""
import argparse
import asyncio
import json
import subprocess
from pathlib import Path

from argo.core.competition import compete
from argo.core.types import LLMResponse, Message, Usage
from argo.core.worktree import _git

BASE = "4c288bc97ea371817199908d0d9b12de9dae327e"
INSTANCE = "pallets__flask-4992"
SOURCE = "src/flask/config.py"
ARCHIVE = Path(__file__).parent / "results/swebench_lite_preds_20261126-091137.jsonl"
# Exercise the real edited method independently of Flask's optional dependencies.
CHECK = """
import ast, errno, json, os, types, typing as t
from pathlib import Path
tree = ast.parse(Path("src/flask/config.py").read_text())
method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name=="from_file")
exec(compile(ast.Module(body=[method], type_ignores=[]), "<fixture>", "exec"))
cfg = types.SimpleNamespace(root_path=".", from_mapping=lambda obj: values.update(obj))
values = {}
Path("example.json").write_text('{"KEY": "value"}')
for kw, expected in [({}, "r"), ({"text":False}, "rb")]:
    values.clear()
    def read(f):
        assert f.mode == expected
        return json.load(f)
    from_file(cfg, "example.json", read, **kw)
    assert values == {"KEY":"value"}
"""


class Replay:
    def __init__(self, before, after):
        self.before = before
        self.after = after

    async def chat(self, messages, role, **options):
        if role == "reviewer":
            # Select the sole survivor. No learned ranking is evaluated here.
            answer = {"winner": 1}
        else:
            text = self.after if "compatibility" in messages[0].content else self.after.replace(
                '"r" if text else "rb"', '"r"')
            answer = {"edits": [{"file": SOURCE, "old": self.before, "new": text}]}
        return LLMResponse(Message("assistant", json.dumps(answer)), usage=Usage(), model="replay")


async def run(repo):
    if await _git(repo, "rev-parse", "HEAD") != BASE:
        raise ValueError(f"Expected Flask checkout {BASE}")
    original = subprocess.check_output(["git", "show", f"HEAD:{SOURCE}"], cwd=repo).decode()
    patch = next(r["model_patch"] for r in map(json.loads, ARCHIVE.read_text().splitlines())
                 if r["instance_id"] == INSTANCE)
    # Apply the historical patch in a separate detached checkout to build the scripted answers.
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "original"
        await _git(repo, "worktree", "add", "--detach", str(tree), BASE)
        try:
            subprocess.run(["git", "apply", "-"], cwd=tree, input=(patch + "\n").encode(), check=True)
            fixed = (tree / SOURCE).read_text()
        finally:
            await _git(repo, "worktree", "remove", "--force", str(tree))
    result = await compete(repo, "support binary config", [SOURCE], Replay(original, fixed),
                           verify=["python", "-c", CHECK])
    statuses = [row["status"] for row in result["candidates"]]
    assert statuses == ["check_failed", "valid"] and result["winner"] == 1, statuses
    assert result["patch"].rstrip() == patch.rstrip()
    return {"instance": INSTANCE, "base": BASE, "archived_predictions": ARCHIVE.name,
            "candidate_statuses": statuses, "winner": result["winner"], "model_calls": 0,
            "matches_archived_source_patch": True, "sandbox": "bwrap"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    print(json.dumps(asyncio.run(run(parser.parse_args().repo)), indent=2))
