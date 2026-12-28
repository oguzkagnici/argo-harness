"""Operator schedules share the daemon queue but are scoped to one workspace."""
import json
import re
import time

from fastapi import HTTPException

from .core.session import _scrub
from .monitor import health, start_delay


def overview(queue):
    schedules = []
    for row in queue.db.execute("""SELECT id,name,kind,spec,goal,enabled,next_run FROM triggers
            WHERE schedule_workspace=? ORDER BY created_at DESC""", (queue.workspace,)):
        item = dict(row)
        item["spec"] = json.loads(item["spec"])
        item["runs"] = [dict(id=run["id"], status=run["status"], created_at=run["created_at"],
                             delay_s=start_delay(run)) for run in queue.db.execute("""
            SELECT id,status,created_at,started_at,
              (SELECT details FROM goal_events WHERE goal_id=goals.id AND kind='scheduled' LIMIT 1) AS schedule_event
            FROM goals WHERE trigger_id=? AND schedule_workspace=?
            ORDER BY created_at DESC, rowid DESC LIMIT 5""", (row["id"], queue.workspace))]
        schedules.append(item)
    return _scrub({"schedules": schedules, "health": health(queue)})


def create_schedule(queue, body):
    name, goal, kind = (body.get(k) for k in ("name", "goal", "kind"))
    if (not isinstance(name, str) or not name.isprintable() or not 1 <= len(name.strip()) <= 60
            or not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 2000
            or _scrub([name, goal]) != [name, goal]):
        raise HTTPException(400, "Check schedule name and instructions. Do not include credentials.")
    spec = {"read_only": True}
    if kind in ("interval", "once"):
        minutes = body.get("minutes")
        if type(minutes) is not int or not 1 <= minutes <= 525600:
            raise HTTPException(400, "Expected 1–525600 minutes")
        spec["seconds"] = minutes * 60
    elif kind == "daily":
        at = body.get("at")
        if not isinstance(at, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", at):
            raise HTTPException(400, "Expected local HH:MM")
        spec["at"] = at
    elif kind != "weekly":
        raise HTTPException(400, "Unsupported schedule")
    return queue.add_trigger(name.strip(), kind, spec, goal.strip(), desktop=True)


def change_schedule(queue, body):
    action = body.get("action")
    if not isinstance(body.get("id"), str) or action not in ("pause", "resume", "remove"):
        raise HTTPException(400, "Unknown schedule action")
    with queue.db:
        queue.db.execute("BEGIN IMMEDIATE")
        row = queue.get_trigger(body["id"])
        if (not row or row["schedule_workspace"] != queue.workspace
                or row["next_run"] != body.get("next_run") or row["enabled"] != body.get("enabled")):
            raise HTTPException(409, "Schedule changed. Reload first.")
        if action == "remove":
            queue.db.execute("DELETE FROM triggers WHERE id=?", (row["id"],))
            return
        if not row["next_run"] or bool(row["enabled"]) != (action == "pause"):
            raise HTTPException(409, "Action unavailable")
        due = row["next_run"]
        if action == "resume":
            due = queue._next_run(row["kind"], json.loads(row["spec"]), time.time())
        queue.db.execute("UPDATE triggers SET enabled=?,next_run=? WHERE id=?",
                         (int(action == "resume"), due, row["id"]))
