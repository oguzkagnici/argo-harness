"""Live two-file repairs with sandboxed grading. See shared_review_protocol.md."""
import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from argo.config import ArgoConfig
from argo.tools.shell import _wrap_command
from benchmarks.repair import TASKS
from benchmarks.shared_review import ask, run

GROUPS = [("pagination", "cache"), ("duration", "retry"), ("dedupe", "slugify"), ("ledger",)]


def fixture(group):
    files, hidden, fixes = {}, {}, {}
    for name in group:
        task = next(t for t in TASKS if t["id"] == name)
        files.update(task["files"])
        hidden[f"tests/test_hidden_{name}.py"] = task["hidden"]
        fixes.update(task.get("fix_files") or {task["source"]: task["fix"]})
    return files, hidden, fixes


def grade(files, hidden, patch):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        cfg = ArgoConfig(workspace=root, sandbox="bwrap")
        cmd = _wrap_command(cfg, [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider",
                                  "-q", "--disable-warnings"], root, readonly_bwrap=True)
        scores = {}
        for stage, content in [("visible", files | patch), ("combined", hidden)]:
            for rel, source in content.items():
                path = root / rel
                path.parent.mkdir(exist_ok=True)
                path.write_text(source, encoding="utf-8")
            try:
                result = subprocess.run(cmd, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                                        timeout=15, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                scores[stage] = result.returncode == 0
            except subprocess.TimeoutExpired:
                scores[stage] = False
        return scores


def check():
    for group in GROUPS:
        files, hidden, fixes = fixture(group)
        if any(grade(files, hidden, {}).values()) or not all(grade(files, hidden, fixes).values()):
            raise RuntimeError(f"Invalid sandbox controls for {group}")


def proposal(value, paths):
    if (isinstance(value, dict) and set(value) == set(paths)
            and all(isinstance(s, str) and s.strip() and s.encode("utf-8", "ignore").decode() == s for s in value.values())):
        return value
    return None


def evaluate(files, hidden, patch, calls):
    tokens = sum(c.get("prompt", 0) + c.get("completion", 0) for c in calls)
    cost = sum(c.get("estimated_cr", 0) for c in calls)
    elapsed = max(c.get("ms", 0) for c in calls[:2]) + sum(c.get("ms", 0) for c in calls[2:])
    valid = bool(patch and tokens <= 9000 and cost <= .020 and not any("error" in c for c in calls))
    scores = grade(files, hidden, patch) if valid else {}
    return dict(valid=valid, tokens=tokens, estimated_cr=cost, ms=elapsed,
                resolved=valid and all(scores.values()), **scores)


async def repair(client, save):
    check()
    for i, group in enumerate(GROUPS):
        files, hidden, fixes = fixture(group)
        paths = sorted(fixes)
        prompt = ("Repair this Python repository, including edge cases. Preserve public interfaces. "
                  "Return only a JSON object mapping each requested path to its complete corrected "
                  "Python source as a string. No markdown.\nRepository:\n" + json.dumps(files))
        row = dict(case="+".join(group), coupled=group == ("ledger",), calls={}, arms={})
        patches = {}
        order = ["parallel", "single"] if i % 2 else ["single", "parallel"]
        for arm in order + ["supervised"]:
            if arm == "supervised" and not patches["parallel"]:
                row["arms"][arm] = dict(valid=False, resolved=False, reason="invalid workers")
                break
            if arm == "parallel":
                replies = await asyncio.gather(*(ask(client, prompt + "\nRequested path: " + path, 600)
                                                 for path in paths))
                parts = [proposal(value, [path]) for path, (_, value) in zip(paths, replies)]
                patch = parts[0] | parts[1] if all(parts) else None
                calls = [call for call, _ in replies]
            else:
                extra = ("\nReview these proposals, fixing errors:\n" + json.dumps(patches["parallel"])
                         if arm == "supervised" else "")
                call, value = await ask(client, prompt + extra + "\nRequested paths: " + json.dumps(paths),
                                        1200 if extra else 2400)
                patch = proposal(value, paths)
                calls = [call]
            patches[arm] = patch
            row["calls"][arm] = calls
            charged = row["calls"]["parallel"] + calls if arm == "supervised" else calls
            row["arms"][arm] = evaluate(files, hidden, patch, charged)
            if any("error" in c for c in calls):
                save(row)
                return
            await asyncio.sleep(6)
        save(row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", type=Path, required=True)
    asyncio.run(run(parser.parse_args().live, repair))
