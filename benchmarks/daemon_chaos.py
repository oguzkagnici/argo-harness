"""Always-on chaos benchmark for the durable goal queue (multi-process).

Unit tests exercise the queue on a single connection; this harness runs the real crash/concurrency
failure modes a always-on daemon faces:

  1. claim contention — K OS processes hammer ``claim_next`` on one SQLite DB; every goal must be
     claimed exactly once (no duplicate, no lost work) across rounds.
  2. SIGKILL recovery — a worker claims a goal and is killed; ``recover_stale`` must requeue it exactly
     once, and a second worker must then claim and finish it.
  3. concurrent recovery — two processes run ``recover_stale`` on the same stale goal; it must be
     requeued once, not twice.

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
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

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


def _claim_and_sleep(db_path: str, worker: str, ready) -> None:
    from pathlib import Path as _P
    q = GoalQueue(_P(db_path))
    goal = q.claim_next(worker)
    ready.set()
    if goal:
        time.sleep(60)  # parent SIGKILLs us


def _claim_and_finish(db_path: str, worker: str, out) -> None:
    from pathlib import Path as _P
    q = GoalQueue(_P(db_path))
    goal = q.claim_next(worker)
    if goal:
        q.finish(goal["id"], result="chaos done")
        out.put(("finish", goal["id"]))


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


def sigkill_recovery(db_path: Path) -> dict:
    q = GoalQueue(db_path)
    gid = q.enqueue("kill me")
    ctx = mp.get_context("fork")
    ready = ctx.Event()
    proc = ctx.Process(target=_claim_and_sleep, args=(str(db_path), "victim", ready))
    proc.start()
    assert ready.wait(15), "child never claimed the goal"
    os.kill(proc.pid, signal.SIGKILL)
    proc.join(10)
    row = q.db.execute("SELECT status, attempts FROM goals WHERE id=?", (gid,)).fetchone()
    crashed_status = row["status"]
    recovered = q.recover_stale(0.0)
    after = q.db.execute("SELECT status, attempts, error FROM goals WHERE id=?", (gid,)).fetchone()
    requeued = after["status"] == "pending" and gid in recovered
    out = ctx.Queue()
    worker = ctx.Process(target=_claim_and_finish, args=(str(db_path), "rescuer", out))
    worker.start()
    kind, finished_id = out.get(timeout=30)
    worker.join(10)
    done = q.db.execute("SELECT status, result FROM goals WHERE id=?", (gid,)).fetchone()
    return {"goal": gid, "crashed_status": crashed_status, "recovered": recovered,
            "after_recover_status": after["status"], "attempts": after["attempts"],
            "second_worker_claimed": finished_id == gid, "final_status": done["status"],
            "final_result": done["result"],
            "ok": crashed_status == "running" and requeued and finished_id == gid
                  and done["status"] == "done" and int(after["attempts"]) == 1}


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


def run(goals: int, workers: int, rounds: int, work_ms: float) -> dict:
    work_s = work_ms / 1000.0
    with tempfile.TemporaryDirectory(prefix="argo_chaos_") as tmp:
        results = []
        for r in range(rounds):
            results.append(contention_round(Path(tmp) / f"contention_{r}.db", goals, workers, work_s))
        kill = sigkill_recovery(Path(tmp) / "kill.db")
        recover = concurrent_recovery(Path(tmp) / "recover.db")
    ok = all(r["ok"] for r in results) and kill["ok"] and recover["ok"]
    return {"benchmark": "daemon-chaos", "contention": results, "sigkill": kill,
            "concurrent_recovery": recover, "ok": ok,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--goals", type=int, default=300)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--work-ms", type=float, default=1.0)
    ap.add_argument("--self-check", action="store_true", help="small fast run (40 goals, 3 workers, 1 round)")
    args = ap.parse_args()
    if args.self_check:
        args.goals, args.workers, args.rounds = 40, 3, 1
    started = time.monotonic()
    summary = run(args.goals, args.workers, args.rounds, args.work_ms)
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
    print(f"\noverall {'OK' if summary['ok'] else 'FAIL'} in {summary['seconds']}s")
    print(f"Saved: {out.relative_to(ROOT)}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
