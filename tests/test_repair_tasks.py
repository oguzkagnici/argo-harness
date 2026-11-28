"""Offline validation of the repair benchmark task definitions.

Each task must have a reference fix that turns its buggy repo green, and whose
hidden suite the buggy code fails. This keeps ``--self-check`` honest without
spending provider tokens.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_bench():
    spec = importlib.util.spec_from_file_location("repair_bench", ROOT / "benchmarks" / "repair.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


BENCH = load_bench()


def test_task_definitions_are_well_formed():
    ids = [task["id"] for task in BENCH.TASKS]
    assert len(ids) == len(set(ids))
    for task in BENCH.TASKS:
        assert task["id"] and task["source"]
        assert BENCH.test_files(task), f"{task['id']} has no visible tests"
        fixes = task.get("fix_files") or {task["source"]: task["fix"]}
        for rel in fixes:
            assert rel in task["files"], f"{task['id']} fixes a file it never creates: {rel}"
        assert "tests/" not in task["source"], "the reference fix must not touch tests"


def test_ledger_task_is_multi_file():
    task = next(t for t in BENCH.TASKS if t["id"] == "ledger")
    assert set(task["fix_files"]) == {"app/pricing.py", "app/store.py"}


def test_repeats_are_kept_and_summarized_with_spread(tmp_path, monkeypatch):
    import argparse
    import asyncio
    import json

    def row(task, mode, rep, resolved, tokens):
        return {"task": task, "mode": mode, "repeat": rep, "resolved": resolved,
                "visible_pass": resolved, "completed": True, "tests_modified": False,
                "review_calls": 0, "tokens": tokens, "seconds": 1.0, "iterations": 2,
                "stop_reason": "final", "output": "", "session_id": "s"}

    src = tmp_path / "prior.json"
    src.write_text(json.dumps({"rows": [row("pagination", "baseline", 0, True, 100),
                                        row("pagination", "baseline", 1, False, 300),
                                        row("pagination", "review", 0, True, 200),
                                        row("pagination", "review", 1, True, 400)]}))
    monkeypatch.setattr(BENCH, "RESULTS", tmp_path / "results")
    args = argparse.Namespace(tasks="", modes="baseline,review", merge_only=True,
                              merge=[str(src)], repeats=2, model="", max_iterations=16,
                              timeout=60.0, keep_work=False)
    rc = asyncio.run(BENCH.main_async(args))
    assert rc == 0
    out = json.loads(sorted((tmp_path / "results").glob("repair_*.json"))[-1].read_text())
    base = out["summaries"]["baseline"]
    assert base["repeats"] == 2 and base["resolved_rate"] == 0.5
    assert base["tokens_std"] == 100.0 and base["resolved_rate_std"] == 0.5
    assert out["summaries"]["review"]["resolved_rate_std"] == 0.0
