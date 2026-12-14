"""Rolling chat reservations shared by workers using the same Argo data directory."""
from __future__ import annotations

import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from ..config import ProviderConfig


class CapacityExceeded(RuntimeError):
    pass


@dataclass
class Reservation:
    root: Path
    provider: ProviderConfig
    tokens: int
    critical: bool
    identity: str = field(default_factory=lambda: uuid.uuid4().hex)

    def _connect(self):
        self.root.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(self.root / "provider_capacity.sqlite", timeout=5)

    def acquire(self) -> None:
        p = self.provider
        group = p.capacity_group
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            db.execute("""CREATE TABLE IF NOT EXISTS requests(
                id TEXT PRIMARY KEY, pool TEXT, started REAL, tokens INTEGER)""")
            db.execute("CREATE TABLE IF NOT EXISTS cooldown(pool TEXT PRIMARY KEY, until REAL)")
            db.execute("DELETE FROM requests WHERE started <= ?", (now - 60,))
            if db.execute("SELECT 1 FROM cooldown WHERE pool=? AND until>?", (group, now)).fetchone():
                raise CapacityExceeded("provider cooldown")
            count, tokens = db.execute("SELECT count(*), coalesce(sum(tokens),0) FROM requests WHERE pool=?",
                                       (group,)).fetchone()
            reserve = 0 if self.critical else p.reserve_rpm
            if p.rpm and count >= p.rpm - reserve:
                raise CapacityExceeded("request limit")
            if p.tpm and tokens + self.tokens > p.tpm:
                raise CapacityExceeded("token limit")
            db.execute("INSERT INTO requests VALUES(?,?,?,?)", (self.identity, group, now, self.tokens))

    def reconcile(self, actual: int) -> None:
        if actual > 0:
            with closing(self._connect()) as db, db:
                db.execute("UPDATE requests SET tokens=? WHERE id=?", (actual, self.identity))

    def cooldown(self, seconds: float) -> None:
        with closing(self._connect()) as db, db:
            db.execute("""INSERT INTO cooldown VALUES(?,?) ON CONFLICT(pool)
                          DO UPDATE SET until=max(until,excluded.until)""",
                       (self.provider.capacity_group, time.time() + seconds))
