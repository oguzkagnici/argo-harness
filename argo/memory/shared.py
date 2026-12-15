"""Explicit, revision-checked handoffs between specialists in a workspace."""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing

from ..config import ArgoConfig
from ..core.security import redact_text


class SharedNotes:
    def __init__(self, cfg: ArgoConfig):
        profile = cfg.specialists.get(cfg.specialist)
        if not profile or not profile.group or cfg.specialist_root is None:
            raise ValueError("No shared notebook for this specialist")
        self.author = cfg.specialist
        self.path = cfg.specialist_root / f"group-{profile.group}.sqlite"

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS notes(
            key TEXT PRIMARY KEY, author TEXT NOT NULL, revision INTEGER NOT NULL, text TEXT NOT NULL)""")
        return db

    def publish(self, key: str, text: str, revision: int = 0) -> int:
        if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,79}", key):
            raise ValueError("Use a lowercase key of 1–80 letters, digits, dots, underscores or hyphens")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError("Expected 1–4000 characters of shared text")
        if type(revision) is not int or revision < 0:
            raise ValueError("Expected a nonnegative revision")
        if redact_text(text) != text or redact_text(key) != key:
            raise ValueError("Remove credentials before sharing")
        with closing(self._connect()) as db, db:
            if revision == 0:
                change = db.execute("INSERT OR IGNORE INTO notes VALUES(?,?,1,?)", (key, self.author, text))
            else:
                change = db.execute("""UPDATE notes SET text=?,revision=revision+1
                                       WHERE key=? AND author=? AND revision=?""",
                                    (text, key, self.author, revision))
            if not change.rowcount:
                raise ValueError("Only the original author with the current revision may replace a note")
        return revision + 1

    def search(self, query: str) -> list[dict]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Expected a key or phrase")
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT * FROM notes WHERE instr(lower(key),lower(?)) OR instr(lower(text),lower(?))
                                 ORDER BY key=? DESC,key LIMIT 5""", (query, query, query)).fetchall()
        return [dict(row) for row in rows]
