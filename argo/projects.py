"""Named chat scopes for one local operator. All projects share workspace policy and spend."""
import re
import uuid
from dataclasses import replace
from hashlib import sha256

from fastapi import HTTPException

from .config import ArgoConfig


class Projects:
    def __init__(self, cfg: ArgoConfig):
        self.cfg = cfg
        workspace = sha256(str(cfg.workspace.resolve()).encode()).hexdigest()
        self.root = cfg.data_dir / "projects" / workspace

    def _name(self, key: str) -> str:
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            raise HTTPException(404, "Unknown project")
        root = self.root / key
        path = root / "name"
        if (self.root.parent.is_symlink() or self.root.is_symlink() or root.is_symlink()
                or path.is_symlink() or not path.is_file()):
            raise HTTPException(404, "Unknown project")
        return path.read_text(encoding="utf-8")

    def list(self):
        rows = []
        if self.root.is_dir() and not self.root.is_symlink() and not self.root.parent.is_symlink():
            for entry in self.root.iterdir():
                try:
                    rows.append({"id": entry.name, "name": self._name(entry.name)})
                except HTTPException:
                    continue
        return sorted(rows, key=lambda row: row["name"].casefold())

    def create(self, name: str):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or not name.isprintable():
            raise HTTPException(400, "Expected a short project name")
        name = name.strip()
        if name.casefold() == "standalone" or any(r["name"].casefold() == name.casefold() for r in self.list()):
            raise HTTPException(409, "Name already in use")
        if self.root.parent.is_symlink() or self.root.is_symlink():
            raise HTTPException(409, "Unavailable project storage")
        key = uuid.uuid4().hex
        root = self.root / key
        root.mkdir(mode=0o700, parents=True)
        (root / "name").write_text(name, encoding="utf-8")
        return {"id": key, "name": name}

    def scope(self, key: str) -> ArgoConfig:
        if key == "":
            return self.cfg
        self._name(key)
        root = self.root / key
        if any((root / name).is_symlink() for name in
               ("sessions", "index", "spool", "memory.sqlite", "sessions.sqlite")):
            raise HTTPException(409, "Unavailable project storage")
        scoped = replace(self.cfg, project_root=root, session_dir=root / "sessions",
                         index_dir=root / "index", spool_dir=root / "spool")
        if scoped.specialist:
            scoped = scoped.for_specialist(scoped.specialist)
        return scoped
