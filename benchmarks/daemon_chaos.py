"""Always-on chaos benchmark for the durable goal queue (multi-process).

Unit tests exercise the queue on a single connection; this harness runs the real crash/concurrency
failure modes an always-on daemon faces:

  1. claim contention — K OS processes hammer ``claim_next`` on one SQLite DB; every goal must be
     claimed exactly once (no duplicate, no lost work) across rounds.
  2. SIGKILL recovery — kill a worker after a checkpoint, then time recovery, claim, and finalization.
  3. concurrent recovery — two processes run ``recover_stale`` on the same stale goal; it must be
     requeued once, not twice.
  4. dependency restarts — kill a child after its effect, interrupt delivery and kill a resumed parent.
  5. checkpoint cost — time tool fences and checkpoint encoding plus persistence at three context sizes.

No model calls: this is pure queue/liveness chaos, so it runs for free.

Usage: python benchmarks/daemon_chaos.py [--goals 300 --workers 6 --rounds 3] [--self-check]
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import signal
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.core.types import Message, ToolCall  # noqa: E402
from argo.daemon import GoalQueue  # noqa: E402

RESULTS = ROOT / "benchmarks" / "results"


# ---------------------------------------------------------------- child procs
def _claim_worker(db_path: str, worker: str, out, work_s: float) -> None:
    from pathlib import Path as _P
    q = GoalQueue(_P(db_path))
    claimed: list[str] = []
    while True:
        try:
            goal = q.claim_next(worker)
        except sqlite3.OperationalError:  # lock contention: back off like a real worker
            time.sleep(0.01)
            continue
        if not goal:
            break
        claimed.append(goal["id"])
        if work_s:
            time.sleep(work_s)
    out.put(("claim", claimed))


def _claim_and_sleep(db_path: str, worker: str, ready, save: bool) -> None:
    from pathlib import Path as _P
    q = GoalQueue(_P(db_path))
    goal = q.claim_next(worker)
    if goal:
        q.checkpoint(goal["id"], worker, "chaos-session", None)
        q.send(goal["id"], "completed tool effect")
        if save:
            q.save_agent_checkpoint(goal["id"], worker, "chaos-session", {
                "messages": [Message(role="tool", content="completed tool effect", tool_call_id="fixture")],
                "last_tool_result": {"name": "notify", "ok": True},
            })
        ready.set()
        time.sleep(60)  # parent SIGKILLs us


def _claim_and_finish(db_path: str, worker: str, out) -> None:
    from pathlib import Path as _P
    q = GoalQueue(_P(db_path))
    goal = q.claim_next(worker)
    if goal:
        restored = json.loads(goal["checkpoint"])["messages"][0]["content"]
        q.finish(goal["id"], worker_id=worker, result="chaos done", channel="user")
        out.put((goal["id"], goal["session_id"], restored))


def _recover_once(db_path: str, out) -> None:
    from pathlib import Path as _P
    q = GoalQueue(_P(db_path))
    out.put(("recover", q.recover_stale(0.0)))


# ---------------------------------------------------------------- scenarios
def contention_round(db_path: Path, goals: int, workers: int, work_s: float) -> dict:
    q = GoalQueue(db_path)
    expected = set()
    for i in range(goals):
        gid = q.enqueue(f"chaos task {i}")
        assert gid, "enqueue deduped unexpectedly"
        expected.add(gid)
    ctx = mp.get_context("fork")
    out = ctx.Queue()
    started = time.monotonic()
    procs = [ctx.Process(target=_claim_worker, args=(str(db_path), f"w{i}", out, work_s))
             for i in range(workers)]
    for p in procs:
        p.start()
    claimed: list[str] = []
    for _ in procs:
        kind, ids = out.get(timeout=120)
        assert kind == "claim"
        claimed.extend(ids)
    for p in procs:
        p.join(10)
    elapsed = time.monotonic() - started
    dupes = len(claimed) - len(set(claimed))
    missing = len(expected - set(claimed))
    return {"goals": goals, "workers": workers, "claimed": len(claimed), "duplicates": dupes,
            "missing": missing, "seconds": round(elapsed, 3),
            "claims_per_s": round(len(claimed) / elapsed, 1) if elapsed else 0.0,
            "ok": dupes == 0 and missing == 0 and len(claimed) == goals}


def _kill_after_effect(db_path: Path, *, save: bool) -> float:
    ctx = mp.get_context("fork")
    ready = ctx.Event()
    proc = ctx.Process(target=_claim_and_sleep, args=(str(db_path), "victim", ready, save))
    proc.start()
    try:
        assert ready.wait(15), "child never recorded the fixture effect"
        started = time.perf_counter()
    finally:
        if proc.is_alive():
            os.kill(proc.pid, signal.SIGKILL)
        proc.join(10)
    assert proc.exitcode == -signal.SIGKILL
    return started


def _dependency_victim(path: Path, phase: str, ready) -> None:
    q = GoalQueue(path)
    goal = q.claim_next(phase)
    gid = goal["id"]
    if phase == "child":
        assert q.checkpoint(gid, phase, "child", None) is None
        with path.with_suffix(".effect").open("a") as f:
            f.write("committed\n")
            f.flush()
            os.fsync(f.fileno())
        q.save_agent_checkpoint(gid, phase, "child", {"messages": [Message("tool", "committed")]})
    elif phase == "delivery":
        assert json.loads(goal["checkpoint"])["messages"][-1]["content"] == "committed"
        original = q._goal_event

        def block_commit(goal_id, kind, **details):
            original(goal_id, kind, **details)
            if kind == "children_delivered":
                ready.set()
                time.sleep(60)

        q._goal_event = block_commit
        q.finish(gid, worker_id=phase, result="child answer", channel="user")
        raise AssertionError("did not interrupt delivery")
    else:
        assert json.loads(goal["checkpoint"])["messages"][-1]["tool_call_id"] == "delegate"
    ready.set()
    time.sleep(60)


def dependency_restarts(path: Path) -> dict:
    ctx = mp.get_context("fork")
    q = GoalQueue(path)
    parent = q.enqueue("parent")
    q.claim_next("owner")
    call = ToolCall("delegate", "delegate_goals", '{"tasks":["append once"]}')
    state = {"messages": [Message("assistant", tool_calls=[call])], "tool_calls": 0}
    assert q.delegate(parent, "owner", "session", state) == "waiting_children"
    child = q.goal_history(parent)["events"][0]["details"]["children"][0]
    for phase in ("child", "delivery", "parent"):
        ready = ctx.Event()
        proc = ctx.Process(target=_dependency_victim, args=(path, phase, ready))
        proc.start()
        try:
            assert ready.wait(15), phase
        finally:
            if proc.is_alive():
                proc.kill()
            proc.join(10)
        assert proc.exitcode == -signal.SIGKILL
        assert q.recover_stale(0) == [parent if phase == "parent" else child]
        if phase == "delivery":
            assert q.goal_history(parent)["goal"]["status"] == "waiting_children"
            restored = q.claim_next("retry")
            assert restored["id"] == child
            assert json.loads(restored["checkpoint"])["messages"][-1]["content"] == "committed"
            assert q.finish(child, worker_id="retry", result="child answer", channel="user")
            assert not q.finish(child, worker_id="delivery", result="duplicate", channel="user")
    restored = q.claim_next("final")
    assert restored["id"] == parent
    messages = json.loads(restored["checkpoint"])["messages"]
    receipts = [m for m in messages if m["tool_call_id"] == "delegate"]
    assert q.finish(parent, worker_id="final", result="parent answer", channel="user")
    events = sum(e["kind"] == "children_delivered" for e in q.goal_history(parent)["events"])
    effects = path.with_suffix(".effect").read_text().splitlines()
    outbox = [o["message"] for o in q.outbox()]
    q.db.close()
    return {"kills": 3, "receipts": len(receipts), "delivery_events": events, "effects": len(effects),
            "notifications": len(outbox), "ok": len(receipts) == events == 1 and effects == ["committed"]
            and outbox == ["parent answer"] and json.loads(receipts[0]["content"])[0]["result"] == "child answer"}


def sigkill_recovery(db_path: Path) -> dict:
    q = GoalQueue(db_path)
    gid = q.enqueue("kill me")
    started = _kill_after_effect(db_path, save=True)
    ctx = mp.get_context("fork")
    row = q.db.execute("SELECT status, attempts FROM goals WHERE id=?", (gid,)).fetchone()
    crashed_status = row["status"]
    restart_started = time.perf_counter()
    recovered = q.recover_stale(0.0)
    repair_ms = (time.perf_counter() - restart_started) * 1000
    after = q.db.execute("SELECT status, attempts, error FROM goals WHERE id=?", (gid,)).fetchone()
    requeued = after["status"] == "pending" and gid in recovered
    out = ctx.Queue()
    worker = ctx.Process(target=_claim_and_finish, args=(str(db_path), "rescuer", out))
    worker.start()
    try:
        finished_id, session_id, restored = out.get(timeout=10)
        restart_ms = (time.perf_counter() - started) * 1000
    finally:
        worker.join(5)
        if worker.is_alive():
            worker.kill()
            worker.join(5)
    done = q.db.execute("SELECT status, result FROM goals WHERE id=?", (gid,)).fetchone()
    messages = [row["message"] for row in q.outbox()]
    restored_checkpoint = session_id == "chaos-session" and restored == "completed tool effect"
    return {"goal": gid, "crashed_status": crashed_status, "recovered": recovered,
            "after_recover_status": after["status"], "attempts": after["attempts"],
            "second_worker_claimed": finished_id == gid, "final_status": done["status"],
            "final_result": done["result"], "restored_checkpoint": restored_checkpoint,
            "tool_effects": messages.count("completed tool effect"), "repair_ms": round(repair_ms, 3),
            "kill_to_finish_ms": round(restart_ms, 3),
            "ok": worker.exitcode == 0 and restored_checkpoint and messages == ["completed tool effect", "chaos done"]
                  and crashed_status == "running" and requeued and finished_id == gid
                  and done["status"] == "done" and int(after["attempts"]) == 1}


def sigkill_during_tools(db_path: Path) -> dict:
    q = GoalQueue(db_path)
    gid = q.enqueue("interrupt active tools")
    _kill_after_effect(db_path, save=False)
    recovered = q.recover_stale(0)
    history = q.goal_history(gid)
    status = history["goal"]["status"]
    messages = [row["message"] for row in q.outbox()]
    claim = q.claim_next("rescuer")
    return {"status": status, "tool_effects": messages.count("completed tool effect"),
            "retried": bool(recovered or claim), "event": history["events"][0]["kind"],
            "ok": status == "interrupted" and not recovered and claim is None
                  and messages == ["completed tool effect"]}


def concurrent_recovery(db_path: Path) -> dict:
    q = GoalQueue(db_path)
    gid = q.enqueue("double recover")
    q.claim_next("dead")
    q.db.execute("UPDATE goals SET heartbeat_at=? WHERE id=?", (time.time() - 600, gid))
    q.db.commit()
    ctx = mp.get_context("fork")
    out = ctx.Queue()
    procs = [ctx.Process(target=_recover_once, args=(str(db_path), out)) for _ in range(2)]
    for p in procs:
        p.start()
    recovered: list[str] = []
    for _ in procs:
        kind, ids = out.get(timeout=30)
        assert kind == "recover"
        recovered.extend(ids)
    for p in procs:
        p.join(10)
    row = q.db.execute("SELECT status, attempts FROM goals WHERE id=?", (gid,)).fetchone()
    return {"goal": gid, "recovered_lists": recovered, "times_recovered": recovered.count(gid),
            "status": row["status"], "attempts": row["attempts"],
            "ok": recovered.count(gid) == 1 and row["status"] == "pending" and int(row["attempts"]) == 1}


def _latency(samples: list[float]) -> dict:
    ordered = sorted(samples)
    return {"samples": len(ordered), "p50_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(ordered[(95 * len(ordered) - 1) // 100], 3)}


def checkpoint_overhead(db_path: Path, samples: int) -> list[dict]:
    results = []
    q = GoalQueue(db_path)
    try:
        for size in (4, 64, 256):
            gid = q.enqueue(f"checkpoint with {size} KiB of context")
            q.claim_next("measurer")
            state = {"messages": [Message(role="tool", content="x" * (size * 1024), tool_call_id="sample")],
                     "last_tool_result": {"name": "read_file", "ok": True}}
            q.save_agent_checkpoint(gid, "measurer", "timed-session", state)
            fences, saves = [], []
            for iteration in range(samples):
                state["iterations"] = iteration
                started = time.perf_counter()
                fenced_status = q.checkpoint(gid, "measurer", "timed-session", None)
                fenced = time.perf_counter()
                saved_status = q.save_agent_checkpoint(gid, "measurer", "timed-session", state)
                saved = time.perf_counter()
                assert fenced_status is None and saved_status is None
                fences.append((fenced - started) * 1000)
                saves.append((saved - fenced) * 1000)
            stored_bytes = q.db.execute("SELECT LENGTH(checkpoint) FROM goals WHERE id=?", (gid,)).fetchone()[0]
            q.finish(gid, worker_id="measurer")
            results.append({"context_kib": size, "checkpoint_bytes": stored_bytes,
                            "tool_fence": _latency(fences), "checkpoint_save": _latency(saves)})
    finally:
        q.db.close()
    return results


def run(goals: int, workers: int, rounds: int, work_ms: float, restart_trials: int = 10,
        checkpoint_samples: int = 50) -> dict:
    work_s = work_ms / 1000.0
    with tempfile.TemporaryDirectory(prefix="argo_chaos_") as tmp:
        results = []
        for r in range(rounds):
            results.append(contention_round(Path(tmp) / f"contention_{r}.db", goals, workers, work_s))
        kills = [sigkill_recovery(Path(tmp) / f"kill_{i}.db") for i in range(restart_trials)]
        dependencies = dependency_restarts(Path(tmp) / "dependencies.db")
        interrupted = sigkill_during_tools(Path(tmp) / "interrupted.db")
        recover = concurrent_recovery(Path(tmp) / "recover.db")
        overhead = checkpoint_overhead(Path(tmp) / "checkpoint.db", checkpoint_samples)
    ok = all(row["ok"] for row in results + kills) and recover["ok"] and interrupted["ok"] and dependencies["ok"]
    return {"benchmark": "daemon-chaos", "dependencies": dependencies, "contention": results, "sigkill": kills[0],
            "restart_trials": kills, "restart_latency": {
                "lease_recovery": _latency([row["repair_ms"] for row in kills]),
                "kill_to_finish": _latency([row["kill_to_finish_ms"] for row in kills]),
            }, "sigkill_during_tools": interrupted, "checkpoint_overhead": overhead,
            "concurrent_recovery": recover, "ok": ok,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--goals", type=int, default=300)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--work-ms", type=float, default=1.0)
    ap.add_argument("--restart-trials", type=int, default=10)
    ap.add_argument("--checkpoint-samples", type=int, default=50)
    ap.add_argument("--self-check", action="store_true", help="small fast run (40 goals, 3 workers, 1 round)")
    args = ap.parse_args()
    if args.self_check:
        args.goals, args.workers, args.rounds = 40, 3, 1
        args.restart_trials, args.checkpoint_samples = 2, 5
    if args.restart_trials < 1 or args.checkpoint_samples < 1:
        ap.error("restart trials and checkpoint samples must be positive")
    started = time.monotonic()
    summary = run(args.goals, args.workers, args.rounds, args.work_ms, args.restart_trials, args.checkpoint_samples)
    summary["seconds"] = round(time.monotonic() - started, 1)
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"daemon_chaos_{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    for r in summary["contention"]:
        print(f"contention: {r['claimed']}/{r['goals']} claimed, dup={r['duplicates']} "
              f"missing={r['missing']} {r['claims_per_s']}/s {'OK' if r['ok'] else 'FAIL'}")
    k = summary["sigkill"]
    print(f"sigkill: crashed={k['crashed_status']} recovered={k['recovered']} "
          f"final={k['final_status']} attempts={k['attempts']} {'OK' if k['ok'] else 'FAIL'}")
    c = summary["concurrent_recovery"]
    print(f"concurrent_recover: times_recovered={c['times_recovered']} status={c['status']} "
          f"attempts={c['attempts']} {'OK' if c['ok'] else 'FAIL'}")
    print(f"restart (ms): {summary['restart_latency']}")
    print(f"dependency restarts: {summary['dependencies']}")
    print(f"tool-batch interruption: {summary['sigkill_during_tools']}")
    for row in summary["checkpoint_overhead"]:
        print(f"checkpoint {row['context_kib']} KiB: {row['checkpoint_save']}, fence={row['tool_fence']}")
    print(f"\noverall {'OK' if summary['ok'] else 'FAIL'} in {summary['seconds']}s")
    print(f"Saved: {out.relative_to(ROOT)}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
