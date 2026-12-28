"""Desktop reads of existing transcripts and memory, without a secondary index."""
from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

from .core.security import redact_text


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


def search_history(directory: Path, query: str, *, files=200, budget=16 << 20):
    """Newest chats first, one excerpt each. Redact before matching or clipping."""
    result = {"items": [], "partial": False, "scanned": 0}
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
    needle = query.casefold()
    for _, path in sorted(paths, reverse=True):
        if result["scanned"] >= files or budget <= 0 or len(result["items"]) >= 20:
            result["partial"] = True
            break
        hit = None
        title = ""
        try:
            with open(path, "rb", opener=lambda p, flags: os.open(p, flags | getattr(os, "O_NOFOLLOW", 0))) as stream:
                result["scanned"] += 1
                while budget > 0:
                    limit = min(budget, 512 << 10)
                    raw = stream.readline(limit)
                    if not raw:
                        break
                    budget -= len(raw)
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
                    if not isinstance(value, str):
                        continue
                    text = redact_text(value)
                    if kind == "task" and not title:
                        title = text[:120]
                    at = text.casefold().find(needle)
                    if at >= 0:
                        hit = {"id": path.stem, "title": title or path.stem, "kind": kind,
                               "excerpt": _excerpt(text, at)}
                if budget <= 0:
                    result["partial"] = True
            if hit and not path.is_symlink() and path.is_file():
                result["items"].append(hit)
        except OSError:
            result["partial"] = True
    return result


def inspect_memory(path: Path):
    """Select only display fields, without initializing a store or recording retrieval."""
    if any(Path(str(path) + suffix).is_symlink() for suffix in ("", "-wal", "-shm", "-journal")):
        raise ValueError("Invalid memory storage")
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
                AND n.status IN ('active','superseded')
            ORDER BY n.updated_at DESC,n.id LIMIT 101
        """).fetchall()
    items = []
    for row in rows[:100]:
        item = {}
        for key, value in dict(row).items():
            if isinstance(value, str):
                clean = redact_text(value)
                limit = 2000 if key == "text" else 240
                value = clean[:limit] + ("…" if len(clean) > limit else "")
            item[key] = value
        items.append(item)
    return {"items": items, "partial": len(rows) > 100}
