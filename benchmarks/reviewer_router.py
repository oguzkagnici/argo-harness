"""F1 closure: is a cheap reviewer as good as the strong reviewer?

A reviewer is a read-only, fixed-rubric inspection task, so RouteLLM/FrugalGPT-style cascading says it can run on
the cheap model. This benchmark builds *saved* diffs (correct and subtly wrong repairs from ``repair.py`` tasks),
then asks the strong and the cheap reviewer for a verdict on the exact same diff. Success = same PASS/FAIL per
case at lower cost. Verdicts are also checked against ground truth (a human-known good/bad patch).

Usage:
  python benchmarks/reviewer_router.py --self-check
  python benchmarks/reviewer_router.py --compare --cases 4
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from repair import TASKS  # noqa: E402

from argo.config import load_config  # noqa: E402
from argo.core.agent import Agent  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"

WRONG = {
    "pagination": '''"""Pagination helpers."""


def page(items, number, size):
    """Return the 1-based page ``number`` of ``items`` with ``size`` per page."""
    if number == 1:
        return list(items[0:size])
    return list(items[number:number + size])
''',
    "cache": '''"""Tiny memoization helpers."""

_cache = {}


def cached_double(value):
    # BUG: str() keys conflate 1 and "1", so the second type reuses the first result.
    key = str(value)
    if key not in _cache:
        _cache[key] = value * 2
    return _cache[key]
''',
}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True,
                          capture_output=True, text=True).stdout


def build_case(tmp_path: Path, task: dict, good: bool) -> tuple[Path, list[str]]:
    repo = tmp_path / (("good_" if good else "bad_") + task["id"])
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "b@e.com")
    git(repo, "config", "user.name", "B")
    from repair import materialize
    materialize(task, repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    if good:
        fixes = task.get("fix_files") or {task["source"]: task["fix"]}
        for rel, content in fixes.items():
            (repo / rel).write_text(content, encoding="utf-8")
    else:
        (repo / task["source"]).write_text(WRONG[task["id"]], encoding="utf-8")
    files = [line.split()[-1] for line in git(repo, "status", "--porcelain").splitlines() if line.strip()]
    return repo, files


def self_check() -> int:
    tasks = [t for t in TASKS if t["id"] in WRONG]
    assert len(tasks) == 2, "expected the two hand-written wrong-patch tasks"
    for task in tasks:
        assert WRONG[task["id"]] != task["fix"], task["id"]
    with tempfile.TemporaryDirectory() as td:
        for task in tasks:
            for good in (True, False):
                repo, files = build_case(Path(td), task, good)
                diff = git(repo, "diff", "HEAD", "--", *files)
                assert files and "+++" in diff, (task["id"], good, files)
    print("self-check ok: 2 tasks x {correct, wrong} produce non-empty diffs")
    return 0


async def review_case(cfg, repo: Path, files: list[str], task: dict) -> dict:
    brief_task = (f"Fix the failing tests in the small Python repo. The visible suite is in tests/. "
                  f"Hidden tests check edge cases beyond it (task {task['id']}).")
    agent = Agent(cfg, max_iterations=4)
    agent.session = None
    try:
        res = await agent._review_worktree_diff(repo, files, brief_task, None)
    finally:
        await agent.close()
    return {"verdict": res["verdict"], "tokens": res["tokens"], "session": res["session"],
            "text": res["text"][:1200]}


async def compare(args) -> int:
    cfg = load_config()
    cfg.router_policy = args.policy
    if args.cheap_model:
        cfg.cheap_model = args.cheap_model
    if not cfg.cheap_model:
        print("--cheap-model (or config cheap_model) is required", file=sys.stderr)
        return 2
    tasks = [t for t in TASKS if t["id"] in WRONG][: args.cases]
    rows = []
    with tempfile.TemporaryDirectory() as td:
        for task in tasks:
            for good in (True, False):
                repo, files = build_case(Path(td), task, good)
                truth = "PASS" if good else "FAIL"
                # strong reviewer: review routing off
                cfg.router_policy = "off"
                strong = await review_case(cfg, repo, files, task)
                # cheap reviewer: review routing on
                cfg.router_policy = "review"
                cheap = await review_case(cfg, repo, files, task)
                agree = strong["verdict"] == cheap["verdict"]
                saved = strong["tokens"] - cheap["tokens"]
                rows.append({"task": task["id"], "patch": "correct" if good else "wrong", "truth": truth,
                             "strong": strong, "cheap": cheap, "agree": agree,
                             "token_delta": saved})
                print(f"{task['id']:<12} {truth:<4} strong={strong['verdict']:<4} "
                      f"cheap={cheap['verdict']:<4} agree={agree} "
                      f"tok {strong['tokens']}→{cheap['tokens']} ({saved:+d})", flush=True)
    agree_n = sum(r["agree"] for r in rows)
    correct_strong = sum(r["strong"]["verdict"] == r["truth"] for r in rows)
    correct_cheap = sum(r["cheap"]["verdict"] == r["truth"] for r in rows)
    tok_strong = sum(r["strong"]["tokens"] for r in rows)
    tok_cheap = sum(r["cheap"]["tokens"] for r in rows)
    summary = {"cases": len(rows), "agree": agree_n, "strong_correct": correct_strong,
               "cheap_correct": correct_cheap, "strong_tokens": tok_strong, "cheap_tokens": tok_cheap}
    print(f"\nSUMMARY agree {agree_n}/{len(rows)}; ground truth strong {correct_strong}/{len(rows)} "
          f"cheap {correct_cheap}/{len(rows)}; tokens {tok_strong} → {tok_cheap}")
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = RESULTS / f"reviewer_router_{stamp}.json"
    out.write_text(json.dumps({"benchmark": "reviewer-router", "model": cfg.provider.model,
                               "cheap_model": cfg.cheap_model, "summary": summary, "rows": rows,
                               "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=2))
    print(f"record: {out.relative_to(ROOT)}")
    return 0 if agree_n == len(rows) and correct_cheap == correct_strong else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-check", action="store_true")
    ap.add_argument("--compare", action="store_true")
    ap.add_argument("--cases", type=int, default=2)
    ap.add_argument("--cheap-model", default="")
    ap.add_argument("--policy", default="review")
    args = ap.parse_args()
    if args.self_check:
        return self_check()
    if args.compare:
        return asyncio.run(compare(args))
    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
