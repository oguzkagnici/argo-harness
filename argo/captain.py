"""Operator-planned parallel sweeps backed by the existing goal queue and leases."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import hashlib
import json
import re

from .daemon import Daemon


class Captain:
    def __init__(self, cfg, name: str):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name):
            raise ValueError("Use a short alphanumeric batch name")
        self.name = name
        self.cfg = cfg
        self.daemon = Daemon(cfg)
        self.queue = self.daemon.queue
        self.source = "captain:" + name
        self.queue.db.execute("CREATE TABLE IF NOT EXISTS captains(name TEXT PRIMARY KEY, plan TEXT NOT NULL)")

    def plan(self, tasks, jobs, tokens):
        if not 1 <= len(tasks) <= 32 or any(not task.strip() or len(task) > 16000 for task in tasks):
            raise ValueError("Supply 1–32 nonempty tasks")
        if len(set(t.strip() for t in tasks)) != len(tasks):
            raise ValueError("Duplicate task")
        if not 1 <= jobs <= 4 or tokens <= 0:
            raise ValueError("Expected 1–4 workers and a positive token threshold")
        if jobs > 1 and self.cfg.daily_token_budget:
            raise ValueError("Use one worker with daily token accounting")
        if self.cfg.max_run_tokens:
            tokens = min(tokens, self.cfg.max_run_tokens)
        provider = self.cfg.provider
        return {"workspace": str(self.cfg.workspace.resolve()), "name": self.name, "tasks": list(tasks),
                "workers": jobs, "tokens_per_task": tokens, "model": provider.model,
                "endpoint_id": hashlib.sha256(provider.base_url.encode()).hexdigest()}

    def admit(self, plan):
        db = self.queue.db
        with db:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute("SELECT plan FROM captains WHERE name=?", (self.name,)).fetchone()
            if saved:
                if json.loads(saved[0]) != plan:
                    raise ValueError("Batch definition changed. Choose a new name.")
                return
            db.execute("INSERT INTO captains VALUES (?,?)", (self.name, json.dumps(plan)))
            for i, task in enumerate(plan["tasks"]):
                if not self.queue._enqueue(task, source=self.source, dedupe_key=f"{self.source}:{i}"):
                    raise ValueError("Task conflict")

    def report(self):
        return [dict(r) for r in self.queue.db.execute(
            "SELECT id,status,session_id,result,error FROM goals WHERE source=? ORDER BY created_at", (self.source,))]

    async def run(self, plan):
        self.admit(plan)
        self.queue.recover_stale(batch=self.source)
        cfg = self.cfg
        self.daemon.cfg = replace(cfg, max_run_tokens=plan["tokens_per_task"], mcp_servers=[], roles={},
                                  cheap_model="", router_policy="off", policy=replace(cfg.policy,
                                      read_outside_workspace="deny", write_outside_workspace="deny"))
        self.daemon.outbox_channel = "user"

        async def worker():
            while row := self.queue.claim_next(self.daemon.worker_id, batch=self.source, maximum=plan["workers"]):
                await self.daemon._execute(row)

        async with asyncio.TaskGroup() as group:
            for _ in range(plan["workers"]):
                group.create_task(worker())
        return self.report()
