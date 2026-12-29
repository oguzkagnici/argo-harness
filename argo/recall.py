"""Desktop reads of existing transcripts and memory, without a secondary index."""
from __future__ import annotations

from contextlib import closing
import hashlib
import io
import json
import threading
import time
import os
from pathlib import Path
import sqlite3

from .core.security import redact_text, secret_values


def _field(event):
    kind = event.get("type")
    if kind == "run_start":
        return "task", event.get("task")
    if kind == "tool":
        return "tool", event.get("result")
    if kind == "message" and event.get("role") in ("assistant", "user"):
        return event["role"], event.get("content")
    return "", None


def _excerpt(text, at):
    # Case folding can expand letters, so the folded position is not a text index.
    if not text.isascii():
        offset = 0
        for index, letter in enumerate(text):
            offset += len(letter.casefold())
            if offset > at:
                at = index
                break
    start = max(0, at - 60)
    return ("…" if start else "") + text[start:start + 240]


def _sources(directory, result):
    if directory.is_symlink():
        raise ValueError("Invalid session directory")
    paths = []
    for path in directory.glob("*.jsonl"):
        if path.name.startswith(".") or "\\" in path.name or path.is_symlink() or not path.is_file():
            continue
        try:
            paths.append((path.stat().st_mtime_ns, path))
        except OSError:
            result["partial"] = True
    return sorted(paths, reverse=True)


def _open(path):
    return open(path, "rb", opener=lambda p, flags: os.open(p, flags | getattr(os, "O_NOFOLLOW", 0)))


def _observations(stream, result):
    while result["remaining"] > 0:
        limit = min(result["remaining"], 512 << 10)
        raw = stream.readline(limit)
        if not raw:
            break
        result["remaining"] -= len(raw)
        if len(raw) == limit and not raw.endswith(b"\n"):
            result["partial"] = True
            break
        try:
            event = json.loads(raw)
        except (ValueError, RecursionError):
            result["partial"] = True
            continue
        if not isinstance(event, dict) or event.get("internal"):
            continue
        kind, value = _field(event)
        if isinstance(value, str):
            yield kind, redact_text(value)
    if result["remaining"] <= 0:
        result["partial"] = True


def _match(path, stream, needle, result):
    hit = None
    title = ""
    for kind, text in _observations(stream, result):
        if kind == "task" and not title:
            title = text[:120]
        at = text.casefold().find(needle)
        if at >= 0:
            hit = {"id": path.stem, "title": title or path.stem, "kind": kind,
                   "excerpt": _excerpt(text, at)}
    if hit and not path.is_symlink() and path.is_file():
        result["items"].append(hit)


def search_history(directory: Path, query: str, *, files=200, budget=16 << 20):
    """Newest chats first, one excerpt each. Redact before matching or clipping."""
    result = {"items": [], "partial": False, "scanned": 0, "remaining": budget}
    needle = query.casefold()
    for _, path in _sources(directory, result):
        if result["scanned"] >= files or result["remaining"] <= 0 or len(result["items"]) >= 20:
            result["partial"] = True
            break
        try:
            with _open(path) as stream:
                result["scanned"] += 1
                _match(path, stream, needle, result)
        except OSError:
            result["partial"] = True
    del result["remaining"]
    return result


class ArchiveSearch:
    """One in-memory, contentless candidate index per server. Always verify excerpts."""
    files = 500
    budget = 16 << 20

    def __init__(self):
        self.incremental = sqlite3.sqlite_version_info >= (3, 43, 0)
        self.lock = threading.Lock()
        self.db = None
        self.key = None

    def _discard(self):
        if self.db is not None:
            self.db.close()
        self.db = self.key = None

    def search(self, directory, query):
        needle = query.casefold()
        if len(needle) >= 3 and "\x00" not in needle:
            with self.lock:
                try:
                    return self._indexed(directory, needle)
                except sqlite3.Error:
                    self._discard()
        return dict(search_history(directory, query, files=self.files), engine="scan")

    def _sync(self, directory, snapshot, bounded):
        # Row IDs identify files independently of changing recency order.
        scope = directory, hashlib.sha256(json.dumps(secret_values()).encode()).digest()
        fingerprints = {path: (hashlib.sha256(raw).digest(), bounded and i == len(snapshot))
                        for i, (path, raw) in enumerate(snapshot, 1)}
        if self.key != scope or (not self.incremental and self.fingerprints != fingerprints):
            self._discard()
            self.db = sqlite3.connect(":memory:", check_same_thread=False)
            self.db.execute("PRAGMA temp_store=MEMORY")
            if self.incremental:
                self.db.execute("PRAGMA auto_vacuum=FULL")
            option = ", contentless_delete=1" if self.incremental else ""
            self.db.execute("CREATE VIRTUAL TABLE docs USING fts5("
                            "body, content='', tokenize='trigram case_sensitive 1'" + option + ")")
            self.key = scope
            self.fingerprints = {}
            self.entries = {}
        if fingerprints == self.fingerprints:
            return
        entries = self.entries.copy()
        with self.db:
            for path, (rowid, _) in self.entries.items():
                if self.fingerprints[path] != fingerprints.get(path):
                    self.db.execute("DELETE FROM docs WHERE rowid=?", (rowid,))
                    del entries[path]
            for path, raw in snapshot:
                if path in entries:
                    continue
                state = {"remaining": len(raw) if fingerprints[path][1] else self.budget, "partial": False}
                text = "\n".join(s.casefold() for _, s in _observations(io.BytesIO(raw), state))
                cursor = self.db.execute("INSERT INTO docs(body) VALUES (?)", (text,))
                entries[path] = cursor.lastrowid, state["partial"]
        self.entries = entries
        self.fingerprints = fingerprints

    def _indexed(self, directory, needle):
        result = {"items": [], "partial": False, "engine": "fts5"}
        sources = _sources(directory, result)
        remaining = self.budget
        snapshot = []
        for _, path in sources:
            if not remaining or len(snapshot) >= self.files:
                result["partial"] = True
                break
            try:
                with _open(path) as stream:
                    raw = stream.read(remaining)
                snapshot.append((path, raw))
                remaining -= len(raw)
            except OSError:
                result["partial"] = True
        result["scanned"] = len(snapshot)
        self._sync(directory, snapshot, remaining == 0)
        result["partial"] |= not remaining or any(partial for _, partial in self.entries.values())
        phrase = '"' + needle.replace('"', '""') + '"'
        matches = {row[0] for row in self.db.execute("SELECT rowid FROM docs WHERE docs MATCH ?", (phrase,))}
        for index, (path, raw) in enumerate(snapshot, 1):
            if self.entries[path][0] not in matches:
                continue
            # A cold build can take long enough for a writer to replace a chat.
            # Recheck candidates before exposing excerpts from the snapshot.
            try:
                with _open(path) as stream:
                    bounded = not remaining and index == len(snapshot)
                    if stream.read(len(raw) if bounded else len(raw) + 1) != raw:
                        result["partial"] = True
                        continue
            except OSError:
                result["partial"] = True
                continue
            result["remaining"] = self.budget
            _match(path, io.BytesIO(raw), needle, result)
            if len(result["items"]) == 20:
                result["partial"] |= index < len(snapshot)
                break
        result.pop("remaining", None)
        return result


def _check_storage(path):
    """Select only display fields, without initializing a store or recording retrieval."""
    if any(Path(str(path) + suffix).is_symlink() for suffix in ("", "-wal", "-shm", "-journal")):
        raise ValueError("Invalid memory storage")


def _revision(path, row):
    # Never allow a preview to overwrite text or a title hidden by display limits.
    for field, limit in (("text", 2000), ("title", 240), ("id", 240)):
        value = row[field]
        if not isinstance(value, str) or len(value) > limit or redact_text(value) != value:
            return None
    values = [row[k] for k in ("id", "title", "text", "generation", "status", "updated_at")]
    return hashlib.sha256(json.dumps([str(path), values]).encode()).hexdigest()


def inspect_memory(path: Path, writable=False):
    _check_storage(path)
    if not path.exists():
        return {"items": [], "partial": False}
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT n.id,n.title,n.text,n.layer,n.kind,n.source,n.source_ref,n.updated_at,n.status,
                   n.generation,r.id AS replacement,r.title AS replacement_title
            FROM memory_items n
            LEFT JOIN memory_items r ON n.status='superseded' AND n.superseded_by=r.id
                AND r.generation=n.generation AND r.status IN ('active','superseded')
            WHERE n.generation=(SELECT value FROM meta WHERE key='active_generation')
                AND (n.status IN ('active','superseded') OR (? AND n.status='archived'))
            ORDER BY n.updated_at DESC,n.id LIMIT 101
        """, (writable,)).fetchall()
    items = []
    for row in rows[:100]:
        item = {}
        for key, value in dict(row).items():
            if isinstance(value, str):
                clean = redact_text(value)
                limit = 2000 if key == "text" else 240
                value = clean[:limit] + ("…" if len(clean) > limit else "")
            item[key] = value
        if writable and row["status"] in ("active", "archived"):
            item["revision"] = _revision(path, row)
        items.append(item)
    return {"items": items, "partial": len(rows) > 100}


def change_memory(path: Path, change):
    """Compare and update in one write transaction. Reject stale previews and duplicate restores."""
    from .memory.store import _hash

    _check_storage(path)
    action = change.get("action")
    if action not in ("edit", "archive", "restore"):
        raise ValueError
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT * FROM memory_items WHERE id=? AND generation=(
            SELECT value FROM meta WHERE key='active_generation')""", (change.get("id"),)).fetchone()
        expected = "archived" if action == "restore" else "active"
        if (not row or row["status"] != expected or not change.get("revision")
                or _revision(path, row) != change["revision"]):
            raise ValueError
        text, title = row["text"], row["title"]
        if action == "edit":
            text, title = change.get("text"), change.get("title")
            if (not isinstance(text, str) or not text.strip() or len(text) > 2000
                    or not isinstance(title, str) or len(title) > 240
                    or redact_text(text) != text or redact_text(title) != title):
                raise ValueError
        if action != "archive" and db.execute("""SELECT 1 FROM memory_items
                WHERE generation=? AND layer=? AND hash=? AND status='active' AND id<>?""",
                (row["generation"], row["layer"], _hash(text), row["id"])).fetchone():
            raise ValueError
        state = "archived" if action == "archive" else "active"
        db.execute("""UPDATE memory_items SET status=?, title=?, text=?, hash=?,
                      embedding=CASE WHEN text=? THEN embedding ELSE NULL END,
                      updated_at=? WHERE id=?""",
                   (state, title, text, _hash(text), text, time.time(), row["id"]))
        updated = db.execute("SELECT * FROM memory_items WHERE id=?", (row["id"],)).fetchone()
        db.commit()
        return {"revision": _revision(path, updated)}
