"""Workspace worker observations and desktop failure notifications."""
import json
import time

PULSE_SECONDS = 15
STALE_SECONDS = 3 * PULSE_SECONDS


def pulse(queue, worker, phase):
    now = time.time()
    with queue.db:
        queue.db.execute("""INSERT INTO worker_pulses(worker,workspace,phase,seen) VALUES(?,?,?,?)
            ON CONFLICT(worker) DO UPDATE SET phase=excluded.phase,seen=excluded.seen""",
                         (worker, queue.workspace, phase, now))
        # Keep one recent observation per worker, without retaining old process identities forever.
        queue.db.execute("DELETE FROM worker_pulses WHERE seen<?", (now - 7 * 86400,))


def health(queue):
    now = time.time()
    rows = queue.db.execute("SELECT phase,seen FROM worker_pulses WHERE workspace=? ORDER BY seen DESC",
                            (queue.workspace,)).fetchall()
    fresh = [r for r in rows if r["phase"] != "stopped" and 0 <= now - r["seen"] < STALE_SECONDS]
    busy = sum(row["phase"] == "busy" for row in fresh)
    if fresh:
        state = "busy" if busy == len(fresh) else "online"
        if all(r["phase"] == "error" for r in fresh):
            state = "error"
    elif not rows:
        state = "unknown"
    else:
        state = "stopped" if rows[0]["phase"] == "stopped" else "stale"
    seen = (fresh or rows)[0]["seen"] if rows else None
    due = queue.db.execute("""SELECT min(next_run) FROM triggers WHERE schedule_workspace=?
        AND enabled=1 AND next_run>0 AND next_run<=?""", (queue.workspace, now)).fetchone()[0]
    return dict(state=state, workers=len(fresh), busy=busy, seen=seen,
                overdue_s=int(now - due) if due is not None else None)


def start_delay(run):
    if run["started_at"] is None or not run["schedule_event"]:
        return None
    try:
        due = json.loads(run["schedule_event"])["due"]
        return int(run["started_at"] - due) if run["started_at"] >= due else None
    except (TypeError, ValueError, KeyError, OverflowError):
        return None


def alerts(queue):
    return [dict(row) for row in queue.db.execute("""
        SELECT g.id,g.status,g.updated_at,substr(g.source,9,60) AS name
        FROM goals g WHERE g.schedule_workspace=? AND g.status IN ('failed','interrupted')
        AND NOT EXISTS (SELECT 1 FROM dismissed_runs d WHERE d.goal=g.id AND d.updated_at=g.updated_at)
        ORDER BY g.updated_at DESC,g.id""", (queue.workspace,))]


def dismiss(queue, gid, updated):
    with queue.db:
        return queue.db.execute("""INSERT OR REPLACE INTO dismissed_runs(goal,updated_at)
            SELECT id,updated_at FROM goals WHERE schedule_workspace=? AND id=? AND updated_at=?
            AND status IN ('failed','interrupted')""", (queue.workspace, gid, updated)).rowcount == 1
