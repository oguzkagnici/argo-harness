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
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape

from .config import ArgoConfig
from . import monitor
from .core.agent import Agent
from .core.session import Session, _scrub
from .core.types import Message, ToolCall, ToolResult
from .memory.dream import DreamEngine
from .memory.store import MemoryStore

console = Console()
APPROVAL_GRANT_SECONDS = 3600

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
  worker_id TEXT, heartbeat_at REAL, pause_requested INTEGER NOT NULL DEFAULT 0,
  checkpoint TEXT, tools_in_flight INTEGER NOT NULL DEFAULT 0,
  checkpoint_at REAL, last_tool_result TEXT
);
CREATE INDEX IF NOT EXISTS idx_goals_status ON goals(status, priority DESC, created_at);
CREATE INDEX IF NOT EXISTS idx_goal_trigger ON goals(trigger_id,created_at DESC);
CREATE TABLE IF NOT EXISTS goal_questions (
  id TEXT PRIMARY KEY, goal_id TEXT UNIQUE NOT NULL, session_id TEXT NOT NULL,
  call_id TEXT NOT NULL, question TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS captain_edges (
  goal TEXT NOT NULL, needs TEXT NOT NULL, PRIMARY KEY(goal,needs)
);
CREATE TABLE IF NOT EXISTS goal_dependencies (
  parent_id TEXT NOT NULL, child_id TEXT PRIMARY KEY, position INTEGER NOT NULL,
  completed INTEGER NOT NULL DEFAULT 0, UNIQUE(parent_id,position)
);
CREATE TABLE IF NOT EXISTS goal_events (
  seq INTEGER PRIMARY KEY, goal_id TEXT NOT NULL, kind TEXT NOT NULL, at REAL NOT NULL, details TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_goal_events ON goal_events(goal_id, seq);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, goal_id TEXT, tool TEXT, args TEXT, reason TEXT,
  status TEXT DEFAULT 'pending', created_at REAL, decided_at REAL, decision TEXT,
  consumed INTEGER DEFAULT 0, batch_id TEXT, call_index INTEGER
);
CREATE TABLE IF NOT EXISTS worker_pulses (
  worker TEXT PRIMARY KEY, workspace TEXT, phase TEXT, seen REAL
);
CREATE TABLE IF NOT EXISTS dismissed_runs (goal TEXT PRIMARY KEY, updated_at REAL);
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


def _tool_batch_digest(calls: list[ToolCall]) -> str:
    payload = json.dumps([(call.id, call.name, call.arguments) for call in calls])
    return hashlib.sha256(payload.encode()).hexdigest()


def _checkpoint_payload(state: dict[str, Any]) -> str:
    return json.dumps(_scrub(dict(state, messages=[asdict(msg) for msg in state["messages"]])),
                      ensure_ascii=False)


QUESTION_TTL = 24 * 60 * 60


class GoalQueue:
    def __init__(self, path: Path, workspace: Path | None = None):
        self.workspace = str(workspace.resolve()) if workspace else None
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        for ddl in (
            "ALTER TABLE goals ADD COLUMN specialist TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE goals ADD COLUMN question_workspace TEXT",
            "ALTER TABLE goals ADD COLUMN schedule_workspace TEXT",
            "ALTER TABLE triggers ADD COLUMN schedule_workspace TEXT",
            "ALTER TABLE goals ADD COLUMN attempts INTEGER DEFAULT 0",
            "ALTER TABLE goals ADD COLUMN worker_id TEXT",
            "ALTER TABLE goals ADD COLUMN heartbeat_at REAL",
            "ALTER TABLE goals ADD COLUMN pause_requested INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE goals ADD COLUMN checkpoint TEXT",
            "ALTER TABLE goals ADD COLUMN tools_in_flight INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE goals ADD COLUMN checkpoint_at REAL",
            "ALTER TABLE goals ADD COLUMN last_tool_result TEXT",
            "ALTER TABLE outbox ADD COLUMN attempts INTEGER DEFAULT 0",
            "ALTER TABLE outbox ADD COLUMN last_error TEXT",
            "ALTER TABLE outbox ADD COLUMN next_attempt_at REAL DEFAULT 0",
            "ALTER TABLE outbox ADD COLUMN lease_token TEXT",
            "ALTER TABLE outbox ADD COLUMN lease_until REAL",
            "ALTER TABLE approvals ADD COLUMN consumed INTEGER DEFAULT 0",
            "ALTER TABLE approvals ADD COLUMN batch_id TEXT",
            "ALTER TABLE approvals ADD COLUMN call_index INTEGER",
        ):
            try:  # migrate pre-existing databases
                self.db.execute(ddl)
            except sqlite3.OperationalError:
                pass
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.commit()

    # ---------------------------------------------------------------- goals
    def _goal_event(self, gid: str, kind: str, **details: Any) -> None:
        self.db.execute(
            """INSERT INTO goal_events(goal_id,kind,at,details)
               SELECT ?,?,?,? WHERE EXISTS (SELECT 1 FROM goals WHERE id=?)""",
            (gid, kind, time.time(), json.dumps(details), gid))

    def enqueue(self, goal: str, source: str = "manual", trigger_id: str | None = None,
                priority: int = 5, dedupe_key: str | None = None, *, specialist: str = "", interactive: bool = False) -> str | None:
        if interactive and (not self.workspace or specialist or trigger_id or source not in ("cli", "manual")):
            raise ValueError("Interactive goals require a standalone manual workspace")
        with self.db:
            return self._enqueue(goal, source, trigger_id, priority, dedupe_key, specialist=specialist,
                                 question_workspace=self.workspace if interactive else None)

    def _enqueue(self, goal: str, source: str, trigger_id: str | None = None,
                 priority: int = 5, dedupe_key: str | None = None, *, specialist: str = "",
                 question_workspace: str | None = None) -> str | None:
        key = dedupe_key or hashlib.sha1((goal.strip().lower() + (trigger_id or "")).encode()).hexdigest()
        if question_workspace:
            key = f"interactive:{question_workspace}:{key}"
        if specialist:
            key = f"{specialist}:{key}"
        gid = f"g_{uuid.uuid4().hex[:10]}"
        now = time.time()
        cur = self.db.execute(
            """INSERT INTO goals(id,goal,source,trigger_id,priority,status,dedupe_key,created_at,updated_at,specialist,question_workspace)
               SELECT ?,?,?,?,?,'pending',?,?,?,?,? WHERE NOT EXISTS
                   (SELECT 1 FROM goals WHERE dedupe_key=?
                    AND status IN ('pending','running','paused','awaiting_approval','waiting_children','awaiting_answer'))""",
            (gid, goal, source, trigger_id, priority, key, now, now, specialist, question_workspace, key))
        if not cur.rowcount:
            return None
        self._goal_event(gid, "queued")
        return gid

    def park_question(self, gid: str, worker: str, session: str, state: dict[str, Any],
                      timeout: float = QUESTION_TTL) -> str | None:
        """Park one standalone clarification at a safe tool boundary."""
        calls = state["messages"][-1].tool_calls
        if (len(calls) != 1 or calls[0].name != "ask_user" or not session
                or not isinstance(calls[0].id, str) or not calls[0].id or _scrub(calls[0].id) != calls[0].id):
            return None
        args = calls[0].args()
        text = args.get("question")
        if set(args) != {"question"} or not isinstance(text, str) or not text.strip() or len(text) > 500:
            return None
        qid = "dq-" + uuid.uuid4().hex
        now = time.time()
        with self.db:
            cur = self.db.execute(
                """UPDATE goals SET status='awaiting_answer',checkpoint=?,checkpoint_at=?,session_id=?,
                          worker_id=NULL,heartbeat_at=NULL,updated_at=?
                   WHERE id=? AND status='running' AND worker_id=? AND question_workspace=?
                   AND tools_in_flight=0 AND pause_requested=0""",
                (_checkpoint_payload(state), now, session, now, gid, worker, self.workspace))
            if not cur.rowcount:
                row = self.db.execute("SELECT 1 FROM goals WHERE id=? AND worker_id=? AND status='running'",
                                      (gid, worker)).fetchone()
                return None if row else "lease_lost"
            self.db.execute("INSERT INTO goal_questions VALUES(?,?,?,?,?,?,?)",
                            (qid, gid, session, calls[0].id, _scrub(text.strip()), now, now + timeout))
            self._goal_event(gid, "question_requested", question_id=qid)
        return "awaiting_answer"

    def pending_questions(self) -> list[dict[str, Any]]:
        rows = self.db.execute(
            """SELECT q.id,q.goal_id,q.session_id,q.question,q.created_at,q.expires_at
               FROM goal_questions q JOIN goals g ON q.goal_id=g.id
               WHERE g.question_workspace=? AND g.status='awaiting_answer'
               AND g.session_id=q.session_id AND q.expires_at>? ORDER BY q.created_at""",
            (self.workspace, time.time()))
        return [dict(r, source="daemon", project="") for r in rows]

    def resolve_question(self, qid: str, session: str, answer: str | None = None, *,
                         cancel: bool = False, expire: bool = False) -> bool:
        """Consume the request and checkpoint the result in the same transaction."""
        if not (cancel or expire) and (not isinstance(answer, str) or not answer.strip() or len(answer) > 2000):
            return False
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                """SELECT q.*,g.checkpoint FROM goal_questions q JOIN goals g ON q.goal_id=g.id
                   WHERE q.id=? AND q.session_id=? AND g.session_id=q.session_id
                   AND g.question_workspace=? AND g.status='awaiting_answer'""",
                (qid, session, self.workspace)).fetchone()
            if not row:
                return False
            gid = row["goal_id"]
            now = time.time()
            expired = row["expires_at"] <= now
            if expire and not expired:
                return False
            if expired or cancel:
                event = "question_expired" if expired else "question_cancelled"
                self.db.execute(
                    """UPDATE goals SET status='cancelled',checkpoint=NULL,finished_at=?,updated_at=?,
                              pause_requested=0,error=? WHERE id=?""", (now, now, event, gid))
            else:
                state = json.loads(row["checkpoint"])
                calls = state["messages"][-1]["tool_calls"]
                if (len(calls) != 1 or calls[0]["name"] != "ask_user" or calls[0]["id"] != row["call_id"]):
                    raise ValueError("Question does not match checkpoint")
                receipt = Message("tool", "User clarification (no tool authorization): " + _scrub(answer.strip()),
                                  tool_call_id=row["call_id"], name="ask_user")
                state["messages"].append(asdict(receipt))
                state["tool_calls"] += 1
                last = state["last_tool_result"] = {"name": "ask_user", "ok": True}
                self.db.execute(
                    """UPDATE goals SET status=CASE WHEN pause_requested THEN 'paused' ELSE 'pending' END,
                              pause_requested=0,checkpoint=?,checkpoint_at=?,last_tool_result=?,updated_at=?
                       WHERE id=?""", (json.dumps(state), now, json.dumps(last), now, gid))
                event = "question_answered"
            self.db.execute("DELETE FROM goal_questions WHERE id=?", (qid,))
            self._goal_event(gid, event, question_id=qid)
        return expire or not expired

    def expire_questions(self) -> None:
        due = self.db.execute(
            """SELECT q.id,q.session_id FROM goal_questions q JOIN goals g ON q.goal_id=g.id
               WHERE g.question_workspace=? AND q.expires_at<=?""", (self.workspace, time.time())).fetchall()
        for row in due:
            self.resolve_question(row["id"], row["session_id"], expire=True)

    def can_delegate(self, gid: str) -> bool:
        return not self.db.execute(
            "SELECT 1 FROM goal_dependencies WHERE parent_id=? OR child_id=? LIMIT 1", (gid, gid)
        ).fetchone()

    def delegate(self, gid: str, worker: str, session: str, state: dict[str, Any]) -> str | None:
        """Atomically park a leased parent and enqueue a bounded, one-level batch."""
        calls = state["messages"][-1].tool_calls
        if len(calls) != 1 or calls[0].name != "delegate_goals" or not calls[0].id:
            return None
        args = calls[0].args()
        tasks = args.get("tasks")
        if (set(args) != {"tasks"} or not isinstance(tasks, list) or not 1 <= len(tasks) <= 4
                or any(not isinstance(t, str) or not t.strip() or len(t) > 4000 for t in tasks)
                or len({t.strip().casefold() for t in tasks}) != len(tasks)):
            return None
        now = time.time()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            parent = self.db.execute(
                "SELECT priority,tools_in_flight,pause_requested,specialist FROM goals WHERE id=? AND worker_id=? AND status='running'",
                (gid, worker)).fetchone()
            if not parent:
                return "lease_lost"
            if parent["pause_requested"] or parent["tools_in_flight"] or not self.can_delegate(gid):
                return None
            self.db.execute(
                """UPDATE goals SET status='waiting_children',session_id=?,checkpoint=?,checkpoint_at=?,
                   updated_at=?,worker_id=NULL,heartbeat_at=NULL WHERE id=?""",
                (session, _checkpoint_payload(state), now, now, gid))
            children = []
            for position, task in enumerate(tasks):
                child = self._enqueue(task, "child:" + gid, priority=parent["priority"],
                                      dedupe_key=f"child:{gid}:{position}", specialist=parent["specialist"])
                if not child:
                    raise RuntimeError("Conflicting child goal")
                self.db.execute("INSERT INTO goal_dependencies(parent_id,child_id,position) VALUES(?,?,?)",
                                (gid, child, position))
                children.append(child)
            self._goal_event(gid, "waiting_children", children=children)
        return "waiting_children"

    def _deliver_child(self, gid: str) -> bool:
        """Called inside the terminal transition. Only the last sibling wakes the parent."""
        link = self.db.execute("SELECT parent_id FROM goal_dependencies WHERE child_id=?", (gid,)).fetchone()
        if not link:
            return False
        parent = link[0]
        self.db.execute("UPDATE goal_dependencies SET completed=1 WHERE child_id=?", (gid,))
        rows = self.db.execute(
            """SELECT d.completed,g.id,g.status,g.result,g.error FROM goal_dependencies d
               JOIN goals g ON g.id=d.child_id WHERE d.parent_id=? ORDER BY d.position""", (parent,)).fetchall()
        if not all(row["completed"] for row in rows):
            return True
        parked = self.db.execute("SELECT checkpoint FROM goals WHERE id=? AND status='waiting_children'",
                                 (parent,)).fetchone()
        if not parked:
            return True
        state = json.loads(parked[0])
        call = state["messages"][-1]["tool_calls"][0]
        results = [{"id": row["id"], "status": row["status"], "result": (row["result"] or "")[:4000],
                    "error": (row["error"] or "")[:500]} for row in rows]
        receipt = Message(role="tool", tool_call_id=call["id"], name=call["name"],
                          content=json.dumps(_scrub(results), ensure_ascii=False))
        state["messages"].append(asdict(receipt))
        state["tool_calls"] += 1
        last = {"name": call["name"], "ok": all(row["status"] == "done" for row in rows)}
        state["last_tool_result"] = last
        now = time.time()
        self.db.execute(
            """UPDATE goals SET status=CASE WHEN pause_requested THEN 'paused' ELSE 'pending' END,
               pause_requested=0,checkpoint=?,checkpoint_at=?,last_tool_result=?,updated_at=? WHERE id=?""",
            (json.dumps(state), now, json.dumps(last), now, parent))
        self._goal_event(parent, "children_delivered", children=[row["id"] for row in rows], ok=last["ok"])
        return True

    def claim_next(self, worker_id: str | None = None, *, batch: str | None = None, maximum: int = 1) -> dict[str, Any] | None:
        """Atomically claim one pending goal.

        Uses ``BEGIN IMMEDIATE`` so concurrent workers serialise on the write lock
        and the ``WHERE status='pending'`` guard makes a lost race a no-op instead
        of a double execution.
        """
        now = time.time()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if batch is not None and self.db.execute(
                    "SELECT count(*) FROM goals WHERE source=? AND status='running'", (batch,)).fetchone()[0] >= maximum:
                self.db.rollback()
                return None
            row = self.db.execute(
                "SELECT * FROM goals WHERE status='pending' AND "
                " (question_workspace IS NULL OR question_workspace=?) AND "
                " (schedule_workspace IS NULL OR schedule_workspace=?) AND "
                "NOT EXISTS (SELECT 1 FROM captain_edges e LEFT JOIN goals p ON p.id=e.needs "
                "WHERE e.goal=goals.id AND p.status IS NOT 'done') AND "
                "((? IS NULL AND coalesce(source,'') NOT LIKE 'captain:%') OR source=?) "
                "ORDER BY priority DESC, created_at ASC LIMIT 1", (self.workspace, self.workspace, batch, batch)).fetchone()
            if not row:
                self.db.rollback()
                return None
            cur = self.db.execute(
                "UPDATE goals SET status='running', started_at=?, updated_at=?, worker_id=?, heartbeat_at=? "
                "WHERE id=? AND status='pending'", (now, now, worker_id, now, row["id"]))
            if cur.rowcount:
                self._goal_event(row["id"], "claimed", attempts=row["attempts"] or 0,
                                 has_checkpoint=row["checkpoint"] is not None)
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

    def recover_stale(self, stale_after: float = 1800.0, max_attempts: int = 3, *, batch: str | None = None) -> list[str]:
        """Requeue goals whose worker lease expired; give up after ``max_attempts``.

        Liveness is keyed on ``heartbeat_at`` (falling back to ``updated_at`` for
        rows created before leases existed) so a live worker that keeps renewing
        its lease is never stolen, while a crashed worker stops renewing and its
        goal is recovered exactly once.
        """
        cutoff = time.time() - stale_after
        recovered: list[str] = []
        # Hold the write lock across selection, transition and event insertion.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            rows = self.db.execute(
                "SELECT id,attempts,pause_requested,tools_in_flight,checkpoint IS NOT NULL AS has_checkpoint "
                "FROM goals WHERE status='running' "
                "AND COALESCE(heartbeat_at, updated_at) < ? AND (? IS NULL OR source=?)",
                (cutoff, batch, batch)).fetchall()
            for row in rows:
                attempts = int(row["attempts"] or 0) + 1
                if row["tools_in_flight"]:
                    status, kind = "interrupted", "interrupted"
                    error = "worker lease expired while tools were active; inspect their effects before retrying"
                elif row["pause_requested"]:
                    status, kind, error = "paused", "paused", None
                elif attempts >= max_attempts:
                    status, kind, error = "failed", "finished", f"stale claim after {attempts} attempts"
                else:
                    status, kind, error = "pending", "retry_scheduled", "requeued after stale claim"
                now = time.time()
                retry_count = attempts if status in ("pending", "failed") else row["attempts"] or 0
                self.db.execute(
                    """UPDATE goals SET status=?, error=?, attempts=?, updated_at=?, finished_at=?,
                               worker_id=NULL, heartbeat_at=NULL, pause_requested=0,
                               checkpoint=CASE WHEN ?='failed' THEN NULL ELSE checkpoint END WHERE id=?""",
                    (status, error, retry_count, now, now if status in ("interrupted", "failed") else None,
                     status, row["id"]))
                self._goal_event(row["id"], kind, status=status, reason="lease_expired",
                                 attempts=retry_count, has_checkpoint=bool(row["has_checkpoint"]))
                if status == "pending":
                    recovered.append(row["id"])
                elif status in ("failed", "interrupted"):
                    self._deliver_child(row["id"])
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return recovered

    def set_paused(self, gid: str, paused: bool) -> dict[str, Any] | None:
        """Return current control state, including when a transition is inapplicable."""
        now = time.time()
        with self.db:
            if paused:
                cur = self.db.execute(
                    """UPDATE goals SET status=CASE WHEN status='pending' THEN 'paused' ELSE status END,
                                        pause_requested=(status IN ('running','waiting_children','awaiting_answer')), updated_at=?
                       WHERE id=? AND (status='pending' OR (status IN ('running','waiting_children','awaiting_answer') AND pause_requested=0))""",
                    (now, gid))
            else:
                cur = self.db.execute(
                    """UPDATE goals SET status=CASE WHEN status='paused' THEN 'pending' ELSE status END,
                       pause_requested=0,error=NULL,updated_at=?
                       WHERE id=? AND (status='paused' OR (status IN ('waiting_children','awaiting_answer') AND pause_requested))""", (now, gid))
            row = self.db.execute(
                "SELECT id,status,pause_requested,session_id FROM goals WHERE id=?", (gid,)).fetchone()
            if cur.rowcount:
                kind = ("pause_requested" if row["pause_requested"] else "paused") if paused else "resumed"
                self._goal_event(gid, kind, status=row["status"], reason="operator")
        return dict(row) if row else None

    def checkpoint(self, gid: str, worker_id: str, session_id: str, payload: str | None,
                   background_active: bool = False, *, last_tool: dict[str, Any] | None = None,
                   restored: bool = False, approval_batch: tuple[str, dict[int, bool]] | None = None) -> str | None:
        """Save a safe turn or fence a tool batch. A missing payload starts the batch."""
        with self.db:
            cur = self.db.execute(
                """UPDATE goals SET checkpoint=COALESCE(:payload,checkpoint), session_id=:session,
                       checkpoint_at=CASE WHEN :payload IS NULL THEN checkpoint_at ELSE :now END,
                       last_tool_result=COALESCE(:tool,last_tool_result),
                       tools_in_flight=(:active OR (:payload IS NULL AND pause_requested=0)),
                       status=CASE WHEN pause_requested AND NOT :active THEN 'paused' ELSE status END,
                       worker_id=CASE WHEN pause_requested AND NOT :active THEN NULL ELSE worker_id END,
                       heartbeat_at=CASE WHEN pause_requested AND NOT :active THEN NULL ELSE heartbeat_at END,
                       pause_requested=(pause_requested AND :active), updated_at=:now
                   WHERE id=:gid AND status='running' AND worker_id=:worker""",
                {"payload": payload, "active": background_active, "now": time.time(),
                 "gid": gid, "worker": worker_id, "session": session_id,
                 "tool": json.dumps(last_tool) if last_tool is not None else None})
            if not cur.rowcount:
                return "lease_lost"
            status = self.db.execute("SELECT status FROM goals WHERE id=?", (gid,)).fetchone()[0]
            if restored:
                self._goal_event(gid, "checkpoint_restored", session_id=session_id)
            if status == "paused":
                self._goal_event(gid, "paused", status=status, reason="safe_boundary")
            if approval_batch is not None and payload is None and status == "running":
                batch_id, decisions = approval_batch
                approvals = {row["call_index"]: row for row in self.batch_approvals(gid, batch_id)}
                for index, granted in decisions.items():
                    approval = approvals.get(index)
                    decisions[index] = granted and approval is not None and self.approval_valid(approval)
                    if decisions[index]:
                        self.db.execute("UPDATE approvals SET consumed=1 WHERE id=?", (approval["id"],))
                        self._goal_event(gid, "approval_consumed", approval_id=approval["id"],
                                         tool=approval["tool"])
        return "paused" if status == "paused" else None

    def save_agent_checkpoint(self, gid: str, worker_id: str, session_id: str, state: dict[str, Any] | None,
                              background_active: bool = False, *, restored: bool = False,
                              approval_batch: tuple[str, dict[int, bool]] | None = None) -> str | None:
        payload = None
        last_tool = None
        if state is not None:
            payload = _checkpoint_payload(state)
            last_tool = state.get("last_tool_result")
        return self.checkpoint(gid, worker_id, session_id, payload, background_active,
                               last_tool=last_tool, restored=restored, approval_batch=approval_batch)

    def finish(self, gid: str, result: str = "", error: str = "", session_id: str = "",
               status: str = "done", *, worker_id: str | None = None, channel: str | None = None) -> bool:
        with self.db:
            cur = self.db.execute(
                """UPDATE goals SET status=CASE WHEN tools_in_flight THEN 'interrupted' ELSE ? END,
                       result=?, error=CASE WHEN tools_in_flight AND ?=''
                           THEN 'run ended while tools were active; inspect their effects before retrying' ELSE ? END,
                       session_id=COALESCE(NULLIF(?,''),session_id),
                       finished_at=?, updated_at=?, pause_requested=0, checkpoint=NULL
                   WHERE id=? AND status='running' AND (? IS NULL OR worker_id=?)""",
                (status, result[:20000], error, error[:4000], session_id, time.time(), time.time(),
                 gid, worker_id, worker_id))
            if cur.rowcount:
                final_status = self.db.execute("SELECT status FROM goals WHERE id=?", (gid,)).fetchone()[0]
                self._goal_event(gid, "interrupted" if final_status == "interrupted" else "finished",
                                 status=final_status)
                if not self._deliver_child(gid) and final_status != "interrupted" and channel and result and result != "(no final answer)":
                    self._send(gid, result, channel)
        return bool(cur.rowcount)

    def list_goals(self, limit: int = 50) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute(
            """SELECT id,goal,source,trigger_id,priority,status,dedupe_key,created_at,updated_at,
                      started_at,finished_at,session_id,result,error,attempts,worker_id,heartbeat_at,
                      pause_requested FROM goals ORDER BY created_at DESC LIMIT ?""", (limit,)).fetchall()]

    def _mission_nodes(self, ids: list[str]) -> list[dict[str, Any]]:
        """Only display fields. Never link private specialist transcripts."""
        marks = ",".join("?" for _ in ids)
        rows = self.db.execute(f"""
            SELECT id, status, substr(goal,1,140) AS title, started_at, updated_at, finished_at,
                   CASE WHEN coalesce(specialist,'')='' THEN session_id END AS session_id
            FROM goals WHERE id IN ({marks})""", ids)
        nodes = {r["id"]: dict(r, needs=[]) for r in rows}
        approvals = self.db.execute(f"""
            SELECT goal_id, min(id) AS id FROM approvals
            WHERE status='pending' AND goal_id IN ({marks}) GROUP BY goal_id HAVING count(*)=1""", ids)
        for request in approvals:
            node = nodes.get(request["goal_id"])
            if node and node["status"] == "awaiting_approval":
                node["approval_id"] = request["id"]
        return [nodes[key] for key in ids if key in nodes]

    def goal_history(self, gid: str, limit: int = 50, before: int | None = None) -> dict[str, Any] | None:
        limit = max(1, min(100, limit))
        rows = self.db.execute(
            """WITH recent AS (
                   SELECT seq,kind,at,details FROM goal_events
                   WHERE goal_id=:gid AND seq < COALESCE(:before, 9223372036854775807)
                   ORDER BY seq DESC LIMIT :window
               )
               SELECT g.id,g.source,g.status,g.session_id,g.specialist,g.attempts,g.pause_requested,g.tools_in_flight,
                      g.checkpoint_at,g.last_tool_result,r.seq,r.kind,r.at,r.details
               FROM goals g LEFT JOIN recent r ON 1=1 WHERE g.id=:gid ORDER BY r.seq DESC""",
            {"gid": gid, "before": before, "window": limit + 1}).fetchall()
        if not rows:
            return None
        latest = rows[0]
        goal = {key: latest[key] for key in ("id", "status", "session_id", "attempts", "checkpoint_at")}
        if (latest["source"] or "").startswith("captain:"):
            ids = [r["id"] for r in self.db.execute(
                "SELECT id FROM goals WHERE source=? ORDER BY rowid", (latest["source"],))]
            nodes = self._mission_nodes(ids)
            needs = {node["id"]: node["needs"] for node in nodes}
            for edge in self.db.execute("SELECT e.* FROM captain_edges e JOIN goals g ON e.goal=g.id "
                                        "WHERE g.source=? ORDER BY e.rowid", (latest["source"],)):
                if edge["goal"] in needs:
                    needs[edge["goal"]].append(edge["needs"])
            goal["mission"] = _scrub({"name": latest["source"][8:], "nodes": nodes})
        if latest["specialist"]:
            goal["specialist"] = latest["specialist"].partition(":")[0]
        goal["pause_requested"] = bool(latest["pause_requested"])
        goal["pause_waiting_for"] = (
            ("active_tools" if latest["tools_in_flight"] else "safe_boundary")
            if latest["pause_requested"] else None
        )
        goal["last_tool_result"] = json.loads(latest["last_tool_result"] or "null")
        if goal["status"] == "waiting_children" and goal["pause_requested"]:
            goal["pause_waiting_for"] = "children"
        if goal["status"] == "awaiting_answer" and goal["pause_requested"]:
            goal["pause_waiting_for"] = "answer"
        links = self.db.execute(
            """SELECT d.parent_id,d.child_id,g.status FROM goal_dependencies d JOIN goals g ON g.id=d.child_id
               WHERE d.parent_id=? OR d.child_id=? ORDER BY d.position""", (gid, gid)).fetchall()
        for link in links:
            if link["child_id"] == gid:
                goal["parent_id"] = link["parent_id"]
            else:
                goal.setdefault("children", []).append({"id": link["child_id"], "status": link["status"]})
        if links and "mission" not in goal:
            parent = goal.get("parent_id", gid)
            ids = [parent] + [r["child_id"] for r in self.db.execute(
                "SELECT child_id FROM goal_dependencies WHERE parent_id=? ORDER BY position", (parent,))]
            goal["team"] = _scrub({"kind": "delegation", "nodes": self._mission_nodes(ids)})
        events = [{"seq": row["seq"], "kind": row["kind"], "at": row["at"], "details": json.loads(row["details"])}
                  for row in rows[:limit] if row["seq"] is not None]
        return {"goal": goal, "events": events, "next_before": events[-1]["seq"] if len(rows) > limit else None}

    # ------------------------------------------------------------- approvals
    def batch_approvals(self, gid: str, batch_id: str) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM approvals WHERE goal_id=? AND batch_id=? ORDER BY call_index",
            (gid, batch_id)).fetchall()

    @staticmethod
    def approval_valid(approval: sqlite3.Row) -> bool:
        return (approval["status"] == "decided" and approval["decision"] == "approve" and not approval["consumed"]
                and approval["decided_at"] > time.time() - APPROVAL_GRANT_SECONDS)

    def defer_tool(self, gid: str, worker_id: str, session_id: str, state: dict[str, Any],
                   batch_id: str, index: int, reason: str, channel: str) -> str:
        calls = state["messages"][-1].tool_calls
        call = calls[index]
        payload = _checkpoint_payload(dict(state, tool_batch_id=batch_id, tool_batch_digest=_tool_batch_digest(calls)))
        aid = f"ap_{uuid.uuid4().hex[:10]}"
        now = time.time()
        with self.db:
            cur = self.db.execute(
                """UPDATE goals SET status='awaiting_approval', checkpoint=?, checkpoint_at=?, session_id=?,
                       worker_id=NULL, heartbeat_at=NULL, pause_requested=0, tools_in_flight=0, updated_at=?
                   WHERE id=? AND status='running' AND worker_id=?""",
                (payload, now, session_id, now, gid, worker_id))
            if not cur.rowcount:
                return "lease_lost"
            self.db.execute(
                """INSERT INTO approvals(id,goal_id,tool,args,reason,created_at,batch_id,call_index)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (aid, gid, call.name, call.arguments, reason, now, batch_id, index))
            self._goal_event(gid, "approval_requested", approval_id=aid, tool=call.name)
            self._send(gid, f"Approval needed ({aid}): `{call.name}` was paused: {reason}", channel)
        return "awaiting_approval"

    def request_approval(self, goal_id: str | None, tool: str, args: dict[str, Any], reason: str) -> str:
        aid = f"ap_{uuid.uuid4().hex[:10]}"
        with self.db:
            self.db.execute("INSERT INTO approvals(id,goal_id,tool,args,reason,created_at) VALUES(?,?,?,?,?,?)",
                            (aid, goal_id, tool, json.dumps(args, default=str), reason, time.time()))
            if goal_id:
                self._goal_event(goal_id, "approval_requested", approval_id=aid, tool=tool)
        return aid

    def approval_status(self, approval_id: str) -> dict[str, Any] | None:
        """Reconcile a lost decision response without returning arguments or issuing a grant."""
        row = self.db.execute(
            "SELECT id,goal_id,status,decision,decided_at FROM approvals WHERE id=?", (approval_id,)
        ).fetchone()
        return dict(row) if row else None

    def pending_approvals(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM approvals WHERE status='pending' ORDER BY created_at").fetchall()]

    def consume_grant(self, goal_id: str, tool: str, args: dict[str, Any]) -> bool:
        """Use a fresh single-use grant on its designated goal and exact tool call."""
        with self.db:
            row = self.db.execute(
                """SELECT a.id,a.args FROM goals g JOIN approvals a ON g.source='approval:' || a.id
                   WHERE g.id=? AND a.tool=? AND a.decision='approve' AND a.status='decided'
                       AND a.consumed=0 AND a.decided_at > ?""",
                (goal_id, tool, time.time() - APPROVAL_GRANT_SECONDS)).fetchone()
            if row is None:
                return False
            try:
                matches = json.dumps(json.loads(row["args"]), sort_keys=True) == json.dumps(args, sort_keys=True)
            except ValueError:
                return False
            if not matches:
                return False
            cur = self.db.execute("UPDATE approvals SET consumed=1 WHERE id=? AND consumed=0", (row["id"],))
            if cur.rowcount:
                self._goal_event(goal_id, "approval_consumed", approval_id=row["id"], tool=tool)
            return bool(cur.rowcount)

    def decide(self, approval_id: str, approve: bool) -> dict[str, Any]:
        """Record a decision; on approval, enqueue a follow-up goal that performs the blocked action.

        Without this, "approve" only cleared the pending row and the action never happened. The resumed goal
        carries the original goal text plus the exact approved tool call, and is deduped per approval id.
        """
        resumed: str | None = None
        with self.db:
            decided_at = time.time()
            cur = self.db.execute(
                "UPDATE approvals SET status='decided',decision=?,decided_at=? WHERE id=? AND status='pending'",
                ("approve" if approve else "deny", decided_at, approval_id))
            if cur.rowcount:
                row = self.db.execute(
                    """SELECT a.goal_id,a.tool,a.args,a.batch_id,g.goal,g.specialist FROM approvals a JOIN goals g ON a.goal_id=g.id
                       WHERE a.id=?""", (approval_id,)).fetchone()
                if row is not None and row["batch_id"] is not None:
                    transition = self.db.execute(
                        """UPDATE goals SET status='pending',updated_at=? WHERE id=? AND status='awaiting_approval'""",
                        (decided_at, row["goal_id"]))
                    if transition.rowcount:
                        resumed = row["goal_id"]
                elif approve and row is not None:
                    message = (f"Resume this goal: {row['goal'] or ''}\n\n"
                               f"The operator approved a previously blocked action: {row['tool']}({row['args']}). "
                               "Perform it now if it is still appropriate, then continue the goal.")
                    resumed = self._enqueue(message, source=f"approval:{approval_id}",
                                            dedupe_key=f"approval-resume:{approval_id}", specialist=row["specialist"])
                    if resumed:
                        self._goal_event(resumed, "approval_linked", approval_id=approval_id, goal_id=row["goal_id"])
                if row is not None:
                    self._goal_event(row["goal_id"], "approval_decided", approval_id=approval_id,
                                     decision="approve" if approve else "deny", followup_id=resumed,
                                     expires_at=decided_at + APPROVAL_GRANT_SECONDS if approve and resumed else None)
        return {"id": approval_id, "accepted": bool(cur.rowcount), "approved": bool(approve), "resumed_goal": resumed}

    # -------------------------------------------------------------- triggers
    def add_trigger(self, name: str, kind: str, spec: dict[str, Any], goal: str,
                    enabled: bool = True, *, desktop: bool = False) -> str:
        now = time.time()
        tid = f"tr_{uuid.uuid4().hex[:10]}"
        next_run = self._next_run(kind, spec, now)
        if desktop and (not self.workspace or spec.get("read_only") is not True):
            raise ValueError("Desktop schedules require a workspace and read-only tools")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            existing = self.db.execute("SELECT schedule_workspace FROM triggers WHERE name=?", (name,)).fetchone()
            if existing and (desktop or existing["schedule_workspace"] is not None):
                raise ValueError("Schedule name already in use")
            self.db.execute("""INSERT OR REPLACE INTO triggers
                (id,name,kind,spec,goal,enabled,next_run,created_at,schedule_workspace) VALUES(?,?,?,?,?,?,?,?,?)""",
                (tid, name, kind, json.dumps(spec), goal, int(enabled), next_run, now,
                 self.workspace if desktop else None))
        return tid

    def _next_run(self, kind: str, spec: dict[str, Any], now: float) -> float:
        if kind == "interval":
            return now + max(30, int(spec.get("seconds", 300)))
        if kind == "daily":
            hh, mm = (str(spec.get("at", "09:00")).split(":") + ["0"])[:2]
            local = datetime.fromtimestamp(now).replace(hour=int(hh), minute=int(mm),
                                                         second=0, microsecond=0, fold=0)
            # Choose the first copy of a repeated time. Missing local times
            # normalize to a different wall clock, so skip that calendar day.
            while True:
                target = local.timestamp()
                if target > now and datetime.fromtimestamp(target) == local:
                    return target
                local += timedelta(days=1)
        if kind == "weekly":
            return now + 7 * 86400
        if kind == "once":
            return now + max(1, int(spec.get("seconds", 60)))
        return 0.0  # webhook / manual

    def due_triggers(self, now: float | None = None) -> list[dict[str, Any]]:
        now = time.time() if now is None else now
        rows = self.db.execute("SELECT * FROM triggers WHERE enabled=1 AND "
                               "(schedule_workspace IS NULL OR schedule_workspace=?) AND kind IN "
                               "('interval','daily','weekly','once') AND next_run>0 AND next_run<=?",
                               (self.workspace, now)).fetchall()
        return [dict(r) for r in rows]

    def fire_due(self, snapshot: dict[str, Any]) -> str | None:
        """Claim the observed occurrence, enqueue and advance together, or roll back all three."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = self.db.execute(
                """SELECT * FROM triggers WHERE id=? AND enabled=1 AND next_run=? AND next_run>0
                   AND next_run<=? AND kind IN ('interval','daily','weekly','once')
                   AND (schedule_workspace IS NULL OR schedule_workspace=?)""",
                (snapshot["id"], snapshot["next_run"], now, self.workspace)).fetchone()
            if not row:
                return None
            spec = json.loads(row["spec"])
            due = row["next_run"]
            kind = row["kind"]
            if kind == "once":
                nxt = 0
            elif kind == "daily":
                nxt = self._next_run(kind, spec, now)
            else:
                # Coalesce overdue ticks and retain the original cadence.
                period = 7 * 86400 if kind == "weekly" else max(30, int(spec.get("seconds", 300)))
                nxt = due + (int((now - due) // period) + 1) * period
            gid = self._enqueue(row["goal"], source=f"trigger:{row['name']}", trigger_id=row["id"],
                                dedupe_key=f"scheduled:{row['id']}:{due}")
            if gid:
                self.db.execute("UPDATE goals SET schedule_workspace=? WHERE id=?", (row["schedule_workspace"], gid))
                self._goal_event(gid, "scheduled", due=due)
            self.db.execute("UPDATE triggers SET last_run=?, next_run=?, enabled=? WHERE id=?",
                            (now, nxt, int(kind != "once"), row["id"]))
            return gid

    def get_trigger(self, trigger_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM triggers WHERE id=?", (trigger_id,)).fetchone()
        return dict(row) if row else None

    def remove_trigger(self, name: str) -> bool:
        cur = self.db.execute("DELETE FROM triggers WHERE name=? AND schedule_workspace IS NULL", (name,))
        self.db.commit()
        return cur.rowcount > 0

    # ---------------------------------------------------------------- outbox
    def send(self, goal_id: str | None, message: str, channel: str = "user") -> str:
        with self.db:
            return self._send(goal_id, message, channel)

    def _send(self, goal_id: str | None, message: str, channel: str) -> str:
        oid = f"out_{uuid.uuid4().hex[:10]}"
        self.db.execute("INSERT INTO outbox(id,goal_id,channel,message,created_at) VALUES(?,?,?,?,?)",
                        (oid, goal_id, channel, message[:20000], time.time()))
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
        row = self.db.execute("SELECT * FROM triggers WHERE name=? AND enabled=1 AND schedule_workspace IS NULL", (name,)).fetchone()
        return dict(row) if row else None

    def triggers(self, *, include_desktop: bool = False) -> list[dict[str, Any]]:
        rows = self.db.execute("""SELECT * FROM triggers WHERE schedule_workspace IS NULL
            OR schedule_workspace=? ORDER BY created_at""", (self.workspace if include_desktop else None,))
        return [dict(r) for r in rows]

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
                 dream_generations: int = 1, dream_min_new: int | None = None, durable_delegation: bool = False):
        self.durable_delegation = durable_delegation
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
        self.queue = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite", cfg.workspace)
        # Route goal results/approvals to a delivery channel when configured ([outbox] default_channel).
        self.outbox_channel = str(getattr(cfg.outbox, "default_channel", "user") or "user")
        self.worker_id = f"{__import__('socket').gethostname()}:{__import__('os').getpid()}:{uuid.uuid4().hex[:6]}"
        self.running = True

    def _report(self, phase):
        self._phase = phase
        try:
            monitor.pulse(self.queue, self.worker_id, phase)
        except sqlite3.Error:
            # Monitoring must not prevent work or change lease ownership.
            pass

    async def _pulse_loop(self):
        while True:
            await asyncio.sleep(monitor.PULSE_SECONDS)
            self._report(self._phase)

    async def run(self) -> None:
        self._report("idle")
        reporter = asyncio.create_task(self._pulse_loop())
        try:
            await self._poll_loop()
        finally:
            reporter.cancel()
            await asyncio.gather(reporter, return_exceptions=True)
            self._report("stopped")

    async def _poll_loop(self):
        console.print(f"[bold]Argo daemon[/] pid={__import__('os').getpid()} workspace={self.cfg.workspace}")
        console.print(f"[dim]queue: {len(self.queue.list_goals())} goals · "
                      f"triggers: {len(self.queue.triggers(include_desktop=True))} · poll {self.poll_seconds}s[/]")
        while self.running:
            try:
                self.queue.expire_questions()
                self._enqueue_due()
                recovered = self.queue.recover_stale(self.stale_claim_seconds)
                if recovered:
                    console.print(f"[yellow]requeued {len(recovered)} stale goal(s)[/]")
                goal = self.queue.claim_next(self.worker_id)
                if goal:
                    self._report("busy")
                    await self._execute(goal)
                elif self._dream_due():
                    self._report("busy")
                    await self._dream()
                self._report("idle")
                self._heartbeat()
                self._deliver_outbox()
                if self.once:
                    break
                await asyncio.sleep(self.poll_seconds)
            except KeyboardInterrupt:
                break
            except Exception as exc:  # noqa: BLE001
                self._report("error")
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
            gid = self.queue.fire_due(tr)
            if gid:
                console.print(f"[cyan]trigger[/] {escape(tr['name'])} → {gid}")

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

    def _approval_reason(self, tool, args: dict[str, Any]) -> str | None:
        reason = danger_check(tool.name, args)
        category = getattr(tool, "category", "")
        if reason is None and category in {"shell", "network"}:
            if str(getattr(self.cfg.policy, category)).lower() == "ask":
                reason = f"{category} policy requires operator approval"
        return reason

    def _approvals(self, goal_id: str):
        def approve(tool, args, reason):
            danger = self._approval_reason(tool, args)
            if danger:
                if self.queue.consume_grant(goal_id, tool.name, args):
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
        gid = goal["id"]
        cfg = self.cfg
        if scope := goal.get("specialist"):
            name = scope.partition(":")[0]
            if name not in cfg.specialists or cfg.for_specialist(name).specialist_scope != scope:
                self.queue.finish(gid, error="Missing or changed specialist profile or workspace",
                                  status="failed", worker_id=self.worker_id)
                return
            cfg = cfg.for_specialist(name)
        allow: set[str] | None = None
        if goal["source"].startswith("captain:"):
            allow = {"read_file", "list_dir", "glob_files", "grep_files"}
        if goal.get("trigger_id"):
            tr = self.queue.get_trigger(goal["trigger_id"])
            spec = json.loads((tr or {}).get("spec") or "{}")
            if not tr or goal.get("schedule_workspace") or spec.get("read_only"):
                allow = {"read_file", "list_dir", "glob_files", "grep_files", "web_search", "fetch_url",
                         "wikipedia_search", "arxiv_search", "read_document", "recall", "memory_stats",
                         "update_plan", "which", "list_skills", "read_skill", "list_workflows", "show_workflow"}
        interactive = (bool(goal.get("question_workspace")) and goal["question_workspace"] == self.queue.workspace
                       and goal["source"] in ("cli", "manual") and not goal["specialist"] and allow is None)
        delegate = (not interactive and self.durable_delegation and allow is None and self.queue.can_delegate(gid)
                    and not goal["source"].startswith("approval:"))
        extra = {"daemon_queue": self.queue, "goal_id": gid, "durable_delegation": delegate}
        if interactive:
            async def unsupported(ctx, question):
                return ToolResult("No answer received. Ask one question alone with no background work.", is_error=True)
            extra.update(ask_user=unsupported, question_timeout=QUESTION_TTL)
        agent = Agent(cfg, approvals=self._approvals(goal["id"]), max_iterations=self.cfg.max_iterations,
                      role="engineer" if goal["source"].startswith("child:") else "coordinator",
                      allow_tools=allow,
                      extra=extra)
        agent.events.subscribe(lambda ev: None)
        started = time.time()
        lease = asyncio.create_task(self._renew_lease(gid))
        try:
            sess = (Session.load(cfg, goal["session_id"]) if goal.get("session_id")
                    else Session.create(cfg))
            restored = None
            if goal.get("checkpoint"):
                restored = json.loads(goal["checkpoint"])
                restored["messages"] = [
                    Message(**{**msg, "tool_calls": [ToolCall(**tc) for tc in msg["tool_calls"]]})
                    for msg in restored["messages"]
                ]
                if batch_id := restored.get("tool_batch_id"):
                    calls = restored["messages"][-1].tool_calls
                    for row in self.queue.batch_approvals(gid, batch_id):
                        call = calls[row["call_index"]]
                        if call.name != row["tool"]:
                            raise ValueError("Approval does not match the saved tool")
                        call.arguments = row["args"]
                    if _tool_batch_digest(calls) != restored["tool_batch_digest"]:
                        raise ValueError("Saved tool arguments changed; review the pending batch before retrying")
            report_restore = restored is not None
            prepared_batch = None

            def checkpoint(state: dict[str, Any] | None, background_active: bool) -> str | None:
                nonlocal report_restore, prepared_batch
                status = self.queue.save_agent_checkpoint(
                    gid, self.worker_id, sess.id, state, background_active, restored=report_restore,
                    approval_batch=prepared_batch if state is None else None)
                prepared_batch = None
                report_restore = False
                return status

            async def prepare_tools(batch_id, state, background_active, registry):
                nonlocal prepared_batch
                calls = state["messages"][-1].tool_calls
                if not background_active and len(calls) == 1:
                    call = calls[0]
                    park = None
                    if interactive and call.name == "ask_user":
                        park = self.queue.park_question
                    elif delegate and call.name == "delegate_goals":
                        park = self.queue.delegate
                    if park:
                        policy = await registry.execute(call.name, call.arguments, preview=True)
                        if not policy.is_error:
                            transition = park(gid, self.worker_id, sess.id, state)
                            if transition:
                                return transition
                approvals = {row["call_index"]: row for row in self.queue.batch_approvals(gid, batch_id)}
                decisions = {}
                for index, call in enumerate(state["messages"][-1].tool_calls):
                    if index in approvals:
                        approval = approvals[index]
                        decisions[index] = self.queue.approval_valid(approval)
                        continue
                    tool = registry.tools.get(call.name)
                    danger = self._approval_reason(tool, call.args()) if tool else None
                    if not danger:
                        continue
                    policy = await registry.execute(call.name, call.arguments, preview=True, approval_decision=True)
                    if policy.is_error:
                        continue
                    if background_active:
                        # A background tool may already have effects. Preserve the execution fence.
                        checkpoint(state, True)
                        return "interrupted"
                    channel = self.outbox_channel if self.outbox_channel != "user" else "approval"
                    return self.queue.defer_tool(gid, self.worker_id, sess.id, state, batch_id, index,
                                                 danger, channel)
                prepared_batch = (batch_id, decisions) if decisions else None
                return decisions

            async with agent:
                # Existing approval follow-up goals retain their original single-use grants.
                prepare = None if goal["source"].startswith("approval:") else prepare_tools
                result = await agent.run(goal["goal"], session=sess, checkpoint=checkpoint, restore=restored,
                                         prepare_tools=prepare)
            if result.stop_reason in ("paused", "lease_lost", "awaiting_approval", "waiting_children", "awaiting_answer"):
                console.print(f"[yellow]{result.stop_reason}[/] {gid}")
                return
            if not self.queue.finish(gid, result=result.output, session_id=result.session_id,
                                     status="done" if result.stop_reason == "final" else result.stop_reason,
                                     worker_id=self.worker_id, channel=self.outbox_channel):
                return
            console.print(f"[green]done[/] [dim]{escape(result.brief())}[/] [{time.time() - started:.0f}s]")
        except Exception as exc:  # noqa: BLE001
            self.queue.finish(gid, error=f"{type(exc).__name__}: {exc}", status="failed", worker_id=self.worker_id)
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
