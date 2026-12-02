"""Always-on agent runtime.

A regular harness is request/response: a human starts a turn, the harness ends when
the turn ends. An always-on agent inverts that:

  triggers (schedule / webhook / watch) -> durable goal queue -> prioritised worker
  -> budget + approval guardrails -> persistent memory -> proactive dream cycle

Everything here is crash-safe in SQLite: goals survive restarts, dedupe prevents
trigger storms from fanning out into duplicate work, and risky actions go to an
approval queue instead of silently running.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape

from .config import ArgoConfig
from .core.agent import Agent
from .core.session import Session
from .memory.dream import DreamEngine
from .memory.store import MemoryStore

console = Console()

SCHEMA = """
CREATE TABLE IF NOT EXISTS triggers (
  id TEXT PRIMARY KEY, name TEXT UNIQUE, kind TEXT, spec TEXT, goal TEXT,
  enabled INTEGER DEFAULT 1, last_run REAL DEFAULT 0, next_run REAL DEFAULT 0, created_at REAL
);
CREATE TABLE IF NOT EXISTS goals (
  id TEXT PRIMARY KEY, goal TEXT, source TEXT DEFAULT '', trigger_id TEXT,
  priority INTEGER DEFAULT 5, status TEXT DEFAULT 'pending', dedupe_key TEXT,
  created_at REAL, updated_at REAL, started_at REAL, finished_at REAL,
  session_id TEXT, result TEXT, error TEXT, attempts INTEGER DEFAULT 0,
  worker_id TEXT, heartbeat_at REAL
);
CREATE INDEX IF NOT EXISTS idx_goals_status ON goals(status, priority DESC, created_at);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, goal_id TEXT, tool TEXT, args TEXT, reason TEXT,
  status TEXT DEFAULT 'pending', created_at REAL, decided_at REAL, decision TEXT,
  consumed INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS daemon_state (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS outbox (
  id TEXT PRIMARY KEY, goal_id TEXT, channel TEXT DEFAULT 'user', message TEXT,
  status TEXT DEFAULT 'pending', created_at REAL, sent_at REAL,
  attempts INTEGER DEFAULT 0, last_error TEXT, next_attempt_at REAL DEFAULT 0,
  lease_token TEXT, lease_until REAL
);
"""

DANGER_PATTERNS = [
    (r"\brm\s+-rf\s+/(\s|$)", "recursive delete of filesystem root"),
    (r"curl[^|]*\|\s*(ba)?sh", "piping remote content into a shell"),
    (r"wget[^|]*\|\s*(ba)?sh", "piping remote content into a shell"),
    (r"\bsudo\b", "privilege escalation"),
    (r"git\s+push\s+.*--force", "force push"),
    (r"\bDROP\s+(TABLE|DATABASE)\b", "destructive SQL"),
    (r"\btruncate\s+table\b", "destructive SQL"),
    (r"chmod\s+777\s+/", "unsafe permissions on root"),
    (r":\(\)\s*\{.*\};:", "fork bomb"),
    (r"mkfs\.", "filesystem format"),
]


def danger_check(tool: str, args: dict[str, Any]) -> str | None:
    text = ""
    if tool == "bash":
        text = str(args.get("command", ""))
    elif tool == "run_code":
        text = str(args.get("code", ""))
    if not text:
        return None
    for pattern, reason in DANGER_PATTERNS:
        if re.search(pattern, text, re.I | re.S):
            return reason
    return None


class GoalQueue:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        for ddl in (
            "ALTER TABLE goals ADD COLUMN attempts INTEGER DEFAULT 0",
            "ALTER TABLE goals ADD COLUMN worker_id TEXT",
            "ALTER TABLE goals ADD COLUMN heartbeat_at REAL",
            "ALTER TABLE outbox ADD COLUMN attempts INTEGER DEFAULT 0",
            "ALTER TABLE outbox ADD COLUMN last_error TEXT",
            "ALTER TABLE outbox ADD COLUMN next_attempt_at REAL DEFAULT 0",
            "ALTER TABLE outbox ADD COLUMN lease_token TEXT",
            "ALTER TABLE outbox ADD COLUMN lease_until REAL",
            "ALTER TABLE approvals ADD COLUMN consumed INTEGER DEFAULT 0",
        ):
            try:  # migrate pre-existing databases
                self.db.execute(ddl)
            except sqlite3.OperationalError:
                pass
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.commit()

    # ---------------------------------------------------------------- goals
    def enqueue(self, goal: str, source: str = "manual", trigger_id: str | None = None,
                priority: int = 5, dedupe_key: str | None = None) -> str | None:
        key = dedupe_key or hashlib.sha1((goal.strip().lower() + (trigger_id or "")).encode()).hexdigest()
        existing = self.db.execute("SELECT id,status FROM goals WHERE dedupe_key=? AND status IN "
                                   "('pending','running')", (key,)).fetchone()
        if existing:
            return None
        gid = f"g_{uuid.uuid4().hex[:10]}"
        now = time.time()
        self.db.execute("""INSERT INTO goals(id,goal,source,trigger_id,priority,status,dedupe_key,
                           created_at,updated_at) VALUES(?,?,?,?,?,'pending',?,?,?)""",
                        (gid, goal, source, trigger_id, priority, key, now, now))
        self.db.commit()
        return gid

    def claim_next(self, worker_id: str | None = None) -> dict[str, Any] | None:
        """Atomically claim one pending goal.

        Uses ``BEGIN IMMEDIATE`` so concurrent workers serialise on the write lock
        and the ``WHERE status='pending'`` guard makes a lost race a no-op instead
        of a double execution.
        """
        now = time.time()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                "SELECT * FROM goals WHERE status='pending' ORDER BY priority DESC, created_at ASC "
                "LIMIT 1").fetchone()
            if not row:
                self.db.rollback()
                return None
            cur = self.db.execute(
                "UPDATE goals SET status='running', started_at=?, updated_at=?, worker_id=?, heartbeat_at=? "
                "WHERE id=? AND status='pending'", (now, now, worker_id, now, row["id"]))
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        if cur.rowcount == 0:
            return None
        claimed = dict(row)
        claimed["worker_id"] = worker_id
        return claimed

    def heartbeat(self, gid: str, worker_id: str) -> bool:
        """Renew the lease on a running goal; returns False if we no longer own it."""
        cur = self.db.execute(
            "UPDATE goals SET heartbeat_at=?, updated_at=? WHERE id=? AND status='running' AND worker_id=?",
            (time.time(), time.time(), gid, worker_id))
        self.db.commit()
        return cur.rowcount > 0

    def recover_stale(self, stale_after: float = 1800.0, max_attempts: int = 3) -> list[str]:
        """Requeue goals whose worker lease expired; give up after ``max_attempts``.

        Liveness is keyed on ``heartbeat_at`` (falling back to ``updated_at`` for
        rows created before leases existed) so a live worker that keeps renewing
        its lease is never stolen, while a crashed worker stops renewing and its
        goal is recovered exactly once.
        """
        cutoff = time.time() - stale_after
        recovered: list[str] = []
        # Select + update in one IMMEDIATE transaction, and re-assert the lease predicate in every UPDATE.
        # Two daemons recovering concurrently therefore cannot both flip the same row: whichever updates
        # first changes ``status``/``heartbeat_at`` so the other's conditional UPDATE matches 0 rows.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            rows = self.db.execute(
                "SELECT id,attempts FROM goals WHERE status='running' "
                "AND COALESCE(heartbeat_at, updated_at) < ?", (cutoff,)).fetchall()
            for row in rows:
                attempts = int(row["attempts"] or 0) + 1
                if attempts >= max_attempts:
                    self.db.execute(
                        "UPDATE goals SET status='failed', attempts=?, error=?, updated_at=? "
                        "WHERE id=? AND status='running' AND COALESCE(heartbeat_at, updated_at) < ?",
                        (attempts, f"stale claim after {attempts} attempts", time.time(), row["id"], cutoff))
                else:
                    cur = self.db.execute(
                        "UPDATE goals SET status='pending', attempts=?, updated_at=?, "
                        "error='requeued after stale claim' "
                        "WHERE id=? AND status='running' AND COALESCE(heartbeat_at, updated_at) < ?",
                        (attempts, time.time(), row["id"], cutoff))
                    if cur.rowcount:
                        recovered.append(row["id"])
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return recovered

    def finish(self, gid: str, result: str = "", error: str = "", session_id: str = "",
               status: str = "done") -> None:
        self.db.execute("UPDATE goals SET status=?,result=?,error=?,session_id=?,finished_at=?,updated_at=? "
                        "WHERE id=?", (status, result[:20000], error[:4000], session_id, time.time(),
                                       time.time(), gid))
        self.db.commit()

    def list_goals(self, limit: int = 50) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM goals ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()]

    # ------------------------------------------------------------- approvals
    def request_approval(self, goal_id: str | None, tool: str, args: dict[str, Any], reason: str) -> str:
        aid = f"ap_{uuid.uuid4().hex[:10]}"
        self.db.execute("INSERT INTO approvals(id,goal_id,tool,args,reason,created_at) VALUES(?,?,?,?,?,?)",
                        (aid, goal_id, tool, json.dumps(args, default=str)[:4000], reason, time.time()))
        self.db.commit()
        return aid

    def pending_approvals(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM approvals WHERE status='pending' ORDER BY created_at").fetchall()]

    def consume_grant(self, tool: str, args: dict[str, Any]) -> bool:
        """Consume a single-use approval grant for exactly this tool + arguments.

        ``decide(approve=True)`` records the decision but the resumed run re-checks ``danger_check`` and would
        otherwise be blocked again. This lets the *exact* approved call through once; any deviation falls back to
        a fresh approval request (fail closed).
        """
        payload = json.dumps(args, default=str)[:4000]
        row = self.db.execute(
            "SELECT id FROM approvals WHERE tool=? AND args=? AND decision='approve' "
            "AND status='decided' AND consumed=0 ORDER BY decided_at LIMIT 1", (tool, payload)).fetchone()
        if row is None:
            return False
        cur = self.db.execute("UPDATE approvals SET consumed=1 WHERE id=? AND consumed=0", (row["id"],))
        self.db.commit()
        return cur.rowcount > 0

    def decide(self, approval_id: str, approve: bool) -> dict[str, Any]:
        """Record a decision; on approval, enqueue a follow-up goal that performs the blocked action.

        Without this, "approve" only cleared the pending row and the action never happened. The resumed goal
        carries the original goal text plus the exact approved tool call, and is deduped per approval id.
        """
        row = self.db.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
        self.db.execute("UPDATE approvals SET status='decided',decision=?,decided_at=? WHERE id=?",
                        ("approve" if approve else "deny", time.time(), approval_id))
        self.db.commit()
        resumed: str | None = None
        if approve and row is not None and row["goal_id"]:
            goal = self.db.execute("SELECT goal FROM goals WHERE id=?", (row["goal_id"],)).fetchone()
            if goal is not None:
                original = str(goal["goal"] or "")
                message = (f"Resume this goal: {original}\n\n"
                           f"The operator approved a previously blocked action: {row['tool']}({row['args']}). "
                           f"Perform it now if it is still appropriate, then continue the goal.")
                resumed = self.enqueue(message, source=f"approval:{approval_id}",
                                       dedupe_key=f"approval-resume:{approval_id}")
        return {"id": approval_id, "approved": bool(approve), "resumed_goal": resumed}

    # -------------------------------------------------------------- triggers
    def add_trigger(self, name: str, kind: str, spec: dict[str, Any], goal: str,
                    enabled: bool = True) -> str:
        now = time.time()
        tid = f"tr_{uuid.uuid4().hex[:10]}"
        next_run = self._next_run(kind, spec, now)
        self.db.execute("INSERT OR REPLACE INTO triggers(id,name,kind,spec,goal,enabled,next_run,created_at) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (tid, name, kind, json.dumps(spec), goal, int(enabled), next_run, now))
        self.db.commit()
        return tid

    def _next_run(self, kind: str, spec: dict[str, Any], now: float) -> float:
        if kind == "interval":
            return now + max(30, int(spec.get("seconds", 300)))
        if kind == "daily":
            hh, mm = (str(spec.get("at", "09:00")).split(":") + ["0"])[:2]
            t = time.localtime(now)
            target = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, int(hh), int(mm), 0, 0, 0, -1))
            return target if target > now else target + 86400
        if kind == "weekly":
            return now + 7 * 86400
        if kind == "once":
            return now + max(1, int(spec.get("seconds", 60)))
        return 0.0  # webhook / manual

    def due_triggers(self, now: float | None = None) -> list[dict[str, Any]]:
        now = now or time.time()
        rows = self.db.execute("SELECT * FROM triggers WHERE enabled=1 AND kind IN "
                               "('interval','daily','weekly','once') AND next_run>0 AND next_run<=?",
                               (now,)).fetchall()
        return [dict(r) for r in rows]

    def mark_trigger_ran(self, row: dict[str, Any]) -> None:
        spec = json.loads(row["spec"] or "{}")
        if row["kind"] == "once":
            self.db.execute("UPDATE triggers SET last_run=?, next_run=0, enabled=0 WHERE id=?",
                            (time.time(), row["id"]))
        else:
            nxt = self._next_run(row["kind"], spec, time.time())
            self.db.execute("UPDATE triggers SET last_run=?, next_run=? WHERE id=?", (time.time(), nxt, row["id"]))
        self.db.commit()

    def get_trigger(self, trigger_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM triggers WHERE id=?", (trigger_id,)).fetchone()
        return dict(row) if row else None

    def remove_trigger(self, name: str) -> bool:
        cur = self.db.execute("DELETE FROM triggers WHERE name=?", (name,))
        self.db.commit()
        return cur.rowcount > 0

    # ---------------------------------------------------------------- outbox
    def send(self, goal_id: str | None, message: str, channel: str = "user") -> str:
        oid = f"out_{uuid.uuid4().hex[:10]}"
        self.db.execute("INSERT INTO outbox(id,goal_id,channel,message,created_at) VALUES(?,?,?,?,?)",
                        (oid, goal_id, channel, message[:20000], time.time()))
        self.db.commit()
        return oid

    def outbox(self, status: str = "pending", limit: int = 50) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM outbox WHERE status=? ORDER BY created_at LIMIT ?", (status, limit)).fetchall()]

    def due_outbox(self, channels: tuple[str, ...], now: float, limit: int = 200) -> list[dict[str, Any]]:
        placeholders = ",".join("?" for _ in channels)
        return [dict(row) for row in self.db.execute(
            f"""SELECT * FROM outbox
                WHERE status='pending' AND lower(channel) IN ({placeholders})
                  AND COALESCE(next_attempt_at, 0) <= ? AND COALESCE(lease_until, 0) <= ?
                ORDER BY created_at, id LIMIT ?""",
            (*channels, now, now, limit),
        ).fetchall()]

    def claim_outbox(self, outbox_id: str, now: float, lease_seconds: float) -> str | None:
        token = uuid.uuid4().hex
        with self.db:
            cur = self.db.execute(
                """UPDATE outbox SET lease_token=?, lease_until=?
                   WHERE id=? AND status='pending'
                     AND COALESCE(next_attempt_at, 0) <= ? AND COALESCE(lease_until, 0) <= ?""",
                (token, now + lease_seconds, outbox_id, now, now),
            )
        return token if cur.rowcount else None

    def mark_sent(self, outbox_id: str, lease_token: str | None = None) -> bool:
        now = time.time()
        with self.db:
            cur = self.db.execute(
                """UPDATE outbox SET status='sent', sent_at=?, lease_token=NULL, lease_until=NULL
                   WHERE id=? AND status='pending'
                     AND (lease_token = ? OR (? IS NULL AND COALESCE(lease_until, 0) <= ?))""",
                (now, outbox_id, lease_token, lease_token, now),
            )
        return bool(cur.rowcount)

    def mark_failed(self, outbox_id: str, error: str, max_attempts: int = 3,
                    backoff_seconds: float = 2.0, *, lease_token: str) -> str | None:
        """Retry or dead-letter a failed delivery while its claim still owns the row."""
        row = self.db.execute(
            "SELECT attempts FROM outbox WHERE id=? AND lease_token=?", (outbox_id, lease_token)
        ).fetchone()
        if row is None:
            return None
        attempts = int(row["attempts"] or 0) + 1
        dead = attempts >= max(1, int(max_attempts))
        delay = 0.0 if dead else max(0.0, float(backoff_seconds)) * (2 ** (attempts - 1))
        with self.db:
            cur = self.db.execute(
                """UPDATE outbox SET attempts=?, last_error=?, next_attempt_at=?, status=?,
                                     lease_token=NULL, lease_until=NULL
                   WHERE id=? AND status='pending' AND lease_token=?""",
                (attempts, error[:2000], time.time() + delay, "dead" if dead else "pending", outbox_id, lease_token),
            )
        if cur.rowcount:
            return "dead" if dead else "retrying"
        return None

    def dead_letters(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.outbox(status="dead", limit=limit)

    def webhook_trigger(self, name: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM triggers WHERE name=? AND enabled=1", (name,)).fetchone()
        return dict(row) if row else None

    def triggers(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute("SELECT * FROM triggers ORDER BY created_at").fetchall()]

    # ------------------------------------------------------------------ state
    def state(self, key: str, default: str = "") -> str:
        row = self.db.execute("SELECT value FROM daemon_state WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_state(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO daemon_state(key,value) VALUES(?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        self.db.commit()


class Daemon:
    def __init__(self, cfg: ArgoConfig, once: bool = False, poll_seconds: int = 30,
                 dream_every_hours: float = 24.0, stale_claim_seconds: float = 1800.0,
                 dream_generations: int = 1, dream_min_new: int | None = None):
        self.cfg = cfg
        self.once = once
        self.poll_seconds = max(5, poll_seconds)
        self.stale_claim_seconds = stale_claim_seconds
        self.dream_every = dream_every_hours
        # Passes per cycle. 2 was better at 24 lessons but not at 40 (see DECISIONS), so it is opt-in.
        self.dream_generations = max(1, dream_generations)
        # Cadence by new material: a timed cycle with nothing new to consolidate is pure cost (40-lesson evidence
        # showed one pass already reaches full recall, so dreaming on a timer with no new transcripts is waste).
        self.dream_min_new = (max(0, dream_min_new) if dream_min_new is not None
                              else int(getattr(cfg, "dream_min_new_transcripts", 5) or 0))
        self.queue = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
        # Route goal results/approvals to a delivery channel when configured ([outbox] default_channel).
        self.outbox_channel = str(getattr(cfg.outbox, "default_channel", "user") or "user")
        self.worker_id = f"{__import__('socket').gethostname()}:{__import__('os').getpid()}:{uuid.uuid4().hex[:6]}"
        self.running = True

    async def run(self) -> None:
        console.print(f"[bold]Argo daemon[/] pid={__import__('os').getpid()} workspace={self.cfg.workspace}")
        console.print(f"[dim]queue: {len(self.queue.list_goals())} goals · "
                      f"triggers: {len(self.queue.triggers())} · poll {self.poll_seconds}s[/]")
        while self.running:
            try:
                self._enqueue_due()
                recovered = self.queue.recover_stale(self.stale_claim_seconds)
                if recovered:
                    console.print(f"[yellow]requeued {len(recovered)} stale goal(s)[/]")
                goal = self.queue.claim_next(self.worker_id)
                if goal:
                    await self._execute(goal)
                elif self._dream_due():
                    await self._dream()
                self._heartbeat()
                self._deliver_outbox()
                if self.once:
                    break
                await asyncio.sleep(self.poll_seconds)
            except KeyboardInterrupt:
                break
            except Exception as exc:  # noqa: BLE001
                console.print(f"[red]daemon error:[/] {type(exc).__name__}: {exc}")
                if self.once:
                    break
                await asyncio.sleep(self.poll_seconds)

    def stop(self) -> None:
        self.running = False

    def _deliver_outbox(self) -> None:
        """Push queued webhook/email messages; retries and dead-lettering live in GoalQueue."""
        from .core.outbox import dispatch

        try:
            report = dispatch(self.queue, self.cfg)
        except Exception as exc:  # noqa: BLE001 - delivery must never kill the daemon
            console.print(f"[red]outbox error:[/] {type(exc).__name__}: {exc}")
            return
        for item in report:
            color = "green" if item["status"] == "sent" else "yellow"
            console.print(f"[{color}]outbox {item['channel']} {item['id']}: {item['status']}[/]"
                          + (f" ({item['error']})" if item.get("error") else ""))

    def _enqueue_due(self) -> None:
        for tr in self.queue.due_triggers():
            gid = self.queue.enqueue(tr["goal"], source=f"trigger:{tr['name']}", trigger_id=tr["id"],
                                     dedupe_key=f"{tr['id']}:{int(time.time() // 60)}")
            if gid:
                console.print(f"[cyan]trigger[/] {tr['name']} → {tr['goal'][:80]}")
            self.queue.mark_trigger_ran(tr)

    def _heartbeat(self) -> None:
        self.queue.set_state("heartbeat", json.dumps({"ts": time.time(), "pid": __import__("os").getpid()}))

    def _transcript_count(self) -> int:
        """Read-only count from the memory DB (no provider calls, no embedding client)."""
        path = Path(self.cfg.memory_db)
        if not path.exists():
            return 0
        import sqlite3
        try:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                return int(con.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0])
            finally:
                con.close()
        except sqlite3.Error:
            return 0

    def _dream_due(self) -> bool:
        last = float(self.queue.state("last_dream", "0") or 0)
        if (time.time() - last) <= self.dream_every * 3600:
            return False
        if self.dream_min_new <= 0:
            return True
        seen = int(self.queue.state("dream_seen_transcripts", "0") or 0)
        new = self._transcript_count() - seen
        if new < self.dream_min_new:
            # Nothing new since the last dream: skip this cycle and re-check at the next interval.
            self.queue.set_state("last_dream", str(time.time()))
            self.queue.set_state("dream_skipped_new", str(new))
            console.print(f"[dim]dream skipped: {new} new transcript(s) < {self.dream_min_new}[/]")
            return False
        return True

    async def _dream(self) -> None:
        console.print("[magenta]◇ dream cycle[/]")
        async with Agent(self.cfg) as agent:
            if agent.memory is None:
                return
            mem_count = agent.memory.stats()["transcripts"]
            if mem_count == 0:
                self.queue.set_state("last_dream", str(time.time()))
                self.queue.set_state("dream_seen_transcripts", "0")
                return
            eng = DreamEngine(agent.memory, agent.llm, self.cfg)
            for _ in range(self.dream_generations):
                report = await eng.run(apply=True, max_sessions=50)
                console.print(f"[magenta]◇ dream[/] {report.status}: +{report.added} notes, "
                              f"{report.merged} merged, {report.wiki} wiki, {report.insights} insights")
        self.queue.set_state("last_dream", str(time.time()))
        self.queue.set_state("dream_seen_transcripts", str(self._transcript_count()))

    def _approvals(self, goal_id: str):
        def approve(tool, args, reason):
            danger = danger_check(tool.name, args)
            if danger:
                if self.queue.consume_grant(tool.name, args):
                    console.print(f"[green]approved once[/] {tool.name}: matched operator grant")
                    return True
                aid = self.queue.request_approval(goal_id, tool.name, args, danger)
                self.queue.send(goal_id, f"Approval needed ({aid}): `{tool.name}` was blocked: {danger}",
                                channel=self.outbox_channel if self.outbox_channel != "user" else "approval")
                console.print(f"[yellow]approval required[/] {tool.name}: {danger} ({aid})")
                return False
            return True
        return approve

    async def _execute(self, goal: dict[str, Any]) -> None:
        console.print(f"\n[bold]goal[/] {goal['goal'][:160]}\n[dim]id={goal['id']} source={goal['source']}[/]")
        sess = Session.create(self.cfg, session_id=None)
        allow: set[str] | None = None
        if goal.get("trigger_id"):
            tr = self.queue.get_trigger(goal["trigger_id"])
            spec = json.loads((tr or {}).get("spec") or "{}")
            if spec.get("read_only"):
                allow = {"read_file", "list_dir", "glob_files", "grep_files", "web_search", "fetch_url",
                         "wikipedia_search", "arxiv_search", "read_document", "recall", "memory_stats",
                         "update_plan", "which", "list_skills", "read_skill", "list_workflows", "show_workflow"}
        agent = Agent(self.cfg, approvals=self._approvals(goal["id"]), max_iterations=self.cfg.max_iterations,
                      allow_tools=allow,
                      extra={"daemon_queue": self.queue, "goal_id": goal["id"]})
        agent.events.subscribe(lambda ev: None)
        started = time.time()
        lease = asyncio.create_task(self._renew_lease(goal["id"]))
        try:
            async with agent:
                result = await agent.run(goal["goal"], session=sess)
            self.queue.finish(goal["id"], result=result.output, session_id=result.session_id,
                              status="done" if result.stop_reason == "final" else result.stop_reason)
            if result.output and result.output != "(no final answer)":
                self.queue.send(goal["id"], result.output, channel=self.outbox_channel)
            console.print(f"[green]done[/] [dim]{escape(result.brief())}[/] [{time.time() - started:.0f}s]")
        except Exception as exc:  # noqa: BLE001
            self.queue.finish(goal["id"], error=f"{type(exc).__name__}: {exc}", status="failed")
            console.print(f"[red]failed[/] {exc}")
        finally:
            lease.cancel()
            try:
                await lease
            except (asyncio.CancelledError, Exception):
                pass
            await agent.close()

    async def _renew_lease(self, gid: str) -> None:
        """Keep this worker's claim alive so other workers never recover a live goal."""
        interval = max(1.0, self.stale_claim_seconds / 3.0)
        try:
            while True:
                await asyncio.sleep(interval)
                if not self.queue.heartbeat(gid, self.worker_id):
                    console.print(f"[yellow]lease lost[/] {gid} (another worker recovered it)")
                    return
        except asyncio.CancelledError:
            raise
