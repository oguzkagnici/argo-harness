"""Read bounded evidence from the active conversation, including pre-reset turns."""
from __future__ import annotations

import heapq
import json
import os
from pathlib import Path
import re

from .security import redact_text


def search_history(session, cfg, query: str) -> list[str]:
    phrase = query.strip().lower()[:200]
    terms = set(re.findall(r"[\w.-]+", phrase))
    path = session.path
    if not terms:
        return []
    if (path.parent.resolve() != Path(cfg.session_dir).resolve() or path.name != session.id + ".jsonl"
            or path.is_symlink() or not path.is_file()):
        raise ValueError("Invalid session source")
    # Rank exact phrases first, then distinct terms. Newer lines break ties.
    matches = []
    # Reserve at most one slot for a whole compound ID. A trailing period
    # counts as punctuation unless another identifier component follows it.
    boundary = None
    if re.fullmatch(r"[^\W_]+(?:[._-][^\W_]+)+", phrase):
        boundary = re.compile(r"(?<![\w.-])" + re.escape(phrase) + r"(?![\w-]|\.\w)", re.I)
    latest_whole = None
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, encoding="utf-8", errors="replace") as rows:
        for number, line in enumerate(rows, 1):
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict) or row.get("internal"):
                continue
            if row.get("type") == "session_start" and row.get("workspace") != str(cfg.workspace):
                raise ValueError("Workspace mismatch")
            if row.get("type") == "message" and row.get("role") in ("user", "assistant"):
                role, text = row["role"], row.get("content")
            elif row.get("type") == "tool" and row.get("name") != "search_history":
                role, text = "tool", row.get("result")
            else:
                continue
            if not isinstance(text, str) or not text:
                continue
            lower = text.lower()
            pos = lower.find(phrase)
            hits = [lower.find(term) for term in terms if term in lower]
            if not hits:
                continue
            rank = (pos >= 0, len(hits), number)
            if len(matches) == 4 and rank <= matches[0][0]:
                continue
            safe = redact_text(text)
            whole = boundary.search(safe) if boundary else None
            if whole:
                pos = whole.start()
            start = max(0, (pos if pos >= 0 else min(hits)) - 240)
            excerpt = f"[turn-log:{number} {role}] {safe[start:start + 800]}"
            if whole:
                latest_whole = (rank, excerpt)
            heapq.heappush(matches, (rank, excerpt))
            if len(matches) > 4:
                heapq.heappop(matches)
    if latest_whole and latest_whole not in matches:
        heapq.heapreplace(matches, latest_whole)
    return [text for _, text in sorted(matches, reverse=True)]
