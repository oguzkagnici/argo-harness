"""Process-level chaos tests: exactly-once claiming, SIGKILL recovery, concurrent stale recovery."""
from __future__ import annotations

import multiprocessing as mp

import pytest

from benchmarks.daemon_chaos import concurrent_recovery, contention_round, sigkill_during_tools, sigkill_recovery

pytestmark = pytest.mark.skipif("fork" not in mp.get_all_start_methods(),
                                reason="multi-process chaos needs fork")


def test_contention_claims_each_goal_once(tmp_path):
    result = contention_round(tmp_path / "contention.db", goals=40, workers=3, work_s=0.0)
    assert result["ok"], result
    assert result["claimed"] == 40 and result["duplicates"] == 0 and result["missing"] == 0


def test_sigkill_then_recover_and_finish(tmp_path):
    result = sigkill_recovery(tmp_path / "kill.db")
    assert result["ok"], result
    assert result["crashed_status"] == "running"
    assert result["attempts"] == 1 and result["final_status"] == "done"
    assert result["restored_checkpoint"] and result["tool_effects"] == 1


def test_sigkill_in_active_tool_batch_leaves_goal_interrupted(tmp_path):
    result = sigkill_during_tools(tmp_path / "interrupted.db")
    assert result["ok"] and result["event"] == "interrupted", result


def test_concurrent_recovery_requeues_once(tmp_path):
    result = concurrent_recovery(tmp_path / "recover.db")
    assert result["ok"], result
    assert result["times_recovered"] == 1 and result["status"] == "pending"


def test_dependency_restarts(tmp_path):
    from benchmarks.daemon_chaos import dependency_restarts

    result = dependency_restarts(tmp_path / "dependencies.db")
    assert result["ok"], result
