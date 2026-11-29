"""Per-client quotas for served runs.

`argo serve` had one shared bearer token and no per-client budgets, which is not enough for a shared deployment:
one caller can exhaust the provider quota for everyone. This module maps each API key to optional limits
(tokens, requests, tool calls) and persists usage so a restart does not reset a client's spend.

Keys are never stored: identity is a short SHA-256 prefix of the token. Usage is charged only after a run
completes (tokens are known then); the pre-flight check rejects a caller that is already over a limit.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class QuotaExceeded(Exception):
    def __init__(self, key_id: str, kind: str, limit: int, used: int) -> None:
        super().__init__(f"quota exhausted for {key_id}: {kind} {used}/{limit}")
        self.key_id = key_id
        self.kind = kind
        self.limit = limit
        self.used = used


@dataclass
class KeyLimit:
    max_tokens: int = 0          # 0 = unlimited
    max_requests: int = 0
    max_tool_calls: int = 0

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "KeyLimit":
        d = d or {}
        return cls(max_tokens=int(d.get("max_tokens") or 0),
                   max_requests=int(d.get("max_requests") or 0),
                   max_tool_calls=int(d.get("max_tool_calls") or 0))

    def to_dict(self) -> dict[str, int]:
        return {"max_tokens": self.max_tokens, "max_requests": self.max_requests,
                "max_tool_calls": self.max_tool_calls}


@dataclass
class UsageRow:
    tokens: int = 0
    requests: int = 0
    tool_calls: int = 0
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {"tokens": self.tokens, "requests": self.requests, "tool_calls": self.tool_calls,
                "updated_at": self.updated_at}


def key_id(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()[:12] if token else "anonymous"


def parse_keys_file(path: str | Path) -> dict[str, KeyLimit]:
    """Lines: ``token[,max_tokens[,max_requests[,max_tool_calls]]]``; blanks and # comments ignored."""
    out: dict[str, KeyLimit] = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")]
        token = parts[0]
        if not token:
            continue
        vals = [int(p) if p else 0 for p in parts[1:4]]
        vals += [0] * (3 - len(vals))
        out[token] = KeyLimit(max_tokens=vals[0], max_requests=vals[1], max_tool_calls=vals[2])
    return out


class QuotaTracker:
    def __init__(self, limits: dict[str, KeyLimit] | None = None, path: str | Path | None = None) -> None:
        self.limits = limits or {}
        self.path = Path(path) if path else None
        self._rows: dict[str, UsageRow] = {}
        self._load()

    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for kid, row in (raw.get("usage") or {}).items():
            self._rows[kid] = UsageRow(tokens=int(row.get("tokens") or 0),
                                       requests=int(row.get("requests") or 0),
                                       tool_calls=int(row.get("tool_calls") or 0),
                                       updated_at=float(row.get("updated_at") or 0))

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps({"usage": {k: v.to_dict() for k, v in self._rows.items()}}, indent=2),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    def row(self, kid: str) -> UsageRow:
        return self._rows.setdefault(kid, UsageRow())

    def limit_for(self, token: str) -> KeyLimit:
        return self.limits.get(token) or KeyLimit()

    def check(self, token: str) -> None:
        lim, row = self.limit_for(token), self.row(key_id(token))
        for kind, cap, used in (("tokens", lim.max_tokens, row.tokens),
                                ("requests", lim.max_requests, row.requests),
                                ("tool_calls", lim.max_tool_calls, row.tool_calls)):
            if cap and used >= cap:
                raise QuotaExceeded(key_id(token), kind, cap, used)

    def charge(self, token: str, tokens: int = 0, requests: int = 1, tool_calls: int = 0) -> UsageRow:
        row = self.row(key_id(token))
        row.tokens += max(0, int(tokens))
        row.requests += max(0, int(requests))
        row.tool_calls += max(0, int(tool_calls))
        row.updated_at = time.time()
        self._save()
        return row

    def snapshot(self, token: str) -> dict[str, Any]:
        row, lim = self.row(key_id(token)), self.limit_for(token)
        return {"key": key_id(token), **row.to_dict(), "limits": lim.to_dict()}
