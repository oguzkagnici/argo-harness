"""Local SWE-bench fail-to-pass controls for paired worktree predictions.

Use a trusted instance and an operator-provisioned Python environment. Run each
patch in a fresh checkout with no network. This is not official Docker grading.
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from argo.tools.shell import _wrap_command


def check(repo, instance, patch, env, tests, scope=None):
    with tempfile.TemporaryDirectory(prefix="argo-grade-") as tmp:
        root = Path(tmp) / "tree"
        git = ["git", "-C", str(repo), "worktree"]
        subprocess.run([*git, "add", "-q", "--detach", str(root), instance["base_commit"]], check=True)
        try:
            for diff in (patch, instance["test_patch"]):
                if diff:
                    applied = subprocess.run(["git", "apply", "--index", "-"], input=diff, text=True, cwd=root)
                    if applied.returncode:
                        return "invalid"
                    if scope is not None and diff == patch:
                        changed = subprocess.check_output(
                            ["git", "diff", "--cached", "--name-only", "-z"], cwd=root, text=True)
                        if not set(changed.rstrip("\0").split("\0")).issubset(scope):
                            return "invalid"
            cfg = SimpleNamespace(sandbox="bwrap", sandbox_network=False, workspace=root)
            pytest = [str(env / "bin/python"), "-m", "pytest", "-q", "-W", "ignore::DeprecationWarning"]
            cmd = _wrap_command(cfg, [*pytest, *tests], root)
            cmd[1:1] = ["--ro-bind", str(env), str(env)]
            result = subprocess.run(cmd, cwd=root, timeout=90, capture_output=True, text=True,
                                    env={"HOME": "/tmp", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(root / "src"),
                                         "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})
            if result.returncode == 0 and any(
                    line.startswith(f"{len(tests)} passed") for line in result.stdout.splitlines()):
                return "passed"
            print((result.stdout + result.stderr)[-700:], file=sys.stderr)
            if result.returncode == 1 and all("FAILED " + t in result.stdout for t in tests):
                return "failed"
            if result.returncode == 1 and any("FAILED " + t in result.stdout for t in tests):
                return "partial_failure"
            return "inconclusive"
        finally:
            subprocess.run([*git, "remove", "--force", str(root)], check=True)


def grade(repo, instance, folder, env):
    report = json.loads((folder / "report.json").read_text())
    tests = instance["FAIL_TO_PASS"]
    if isinstance(tests, str):
        tests = json.loads(tests)
    if not tests or report["instance_id"] != instance["instance_id"]:
        raise ValueError("Require matching instance and held-out tests")
    baseline = check(repo, instance, "", env, tests)
    gold = check(repo, instance, instance["patch"], env, tests)
    if (baseline, gold) != ("failed", "passed"):
        raise ValueError(f"Invalid controls: {baseline=}, {gold=}")
    report["controls"] = {"baseline": baseline, "gold": gold, "tests": tests}
    for row in report["rows"]:
        n = len(row["candidates"])
        pred = json.loads((folder / f"pred-{row['seed']}-{n}.jsonl").read_text())
        if pred["instance_id"] != report["instance_id"] or row["base"] != instance["base_commit"]:
            raise ValueError("Mismatched prediction or base")
        patch = pred["model_patch"]
        row["prediction"] = patch
        try:
            row["held_out"] = check(repo, instance, patch, env, tests, report["files"]) if patch else "no_patch"
        except subprocess.TimeoutExpired:
            row["held_out"] = "timeout"
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("repo", "instance", "folder", "venv"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    result = grade(args.repo, json.loads(args.instance.read_text()), args.folder, args.venv.resolve())
    print(json.dumps(result, indent=2))
