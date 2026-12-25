"""One session, separate local listener. Guest credentials have no operator routes."""
from contextlib import closing
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from .core.observability import load_events
from .core.session import _scrub
from .projects import Projects


def share_app(cfg, session: str, access: Path, project: str = ""):
    scoped = Projects(cfg).scope(project)
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", session):
        raise ValueError("Invalid session ID")
    path = scoped.session_dir / (session + ".jsonl")
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing session")
    db_path = scoped.data_dir / "comments.sqlite"
    scope = hashlib.sha256(str(path.resolve()).encode()).hexdigest()
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    assets = Path(__file__).parent / "ui"
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS comments(
            scope TEXT, author TEXT, nonce TEXT, message TEXT, created REAL, UNIQUE(scope,author,nonce))""")

    def authorize(request):
        auth = request.headers.get("authorization", "")
        try:
            if access.is_symlink() or (os.name == "posix" and access.stat().st_mode & 0o077):
                raise ValueError
            acl = json.loads(access.read_text())
            if acl["session"] != session or acl.get("project", "") != project:
                raise ValueError
            matches = []
            for member in acl["members"]:
                token = member["token"]
                name = member["name"]
                if (not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token)
                        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", name)
                        or member["role"] not in ("viewer", "commenter")):
                    raise ValueError
                if hmac.compare_digest(auth.encode(), ("Bearer " + token).encode()):
                    matches.append((name, member["role"]))
            if len(matches) == 1 and len({m["name"] for m in acl["members"]}) == len(acl["members"]):
                return matches[0]
        except (ValueError, OSError, KeyError, TypeError):
            pass
        raise HTTPException(401, "Session access denied")

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; form-action 'none'"
        return response

    @app.get("/")
    async def page():
        return FileResponse(assets / "share.html")

    @app.get("/share.js")
    async def script():
        return FileResponse(assets / "share.js")

    @app.get("/workspace.css")
    async def style():
        return FileResponse(assets / "workspace.css")

    @app.get("/thread")
    async def read(request: Request):
        name, role = authorize(request)
        if path.is_symlink() or not path.is_file():
            raise HTTPException(404, "Session unavailable")
        messages = [{"role": e["role"], "content": e["content"]} for e in load_events(path)
                    if e.get("type") == "message" and e.get("role") in ("user", "assistant")
                    and e.get("content") and not e.get("internal")]
        with closing(sqlite3.connect(db_path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT author,message,created FROM comments WHERE scope=? ORDER BY rowid DESC LIMIT 100",
                              (scope,)).fetchall()
        return _scrub({"viewer": name, "role": role, "messages": messages[-100:],
                       "comments": [dict(row) for row in reversed(rows)]})

    @app.post("/comment")
    async def comment(request: Request):
        data = await request.json()
        author, role = authorize(request)
        if role != "commenter":
            raise HTTPException(403, "Read only")
        if (not isinstance(data, dict) or not isinstance(data.get("message"), str)
                or not 1 <= len(data["message"].strip()) <= 2000 or not isinstance(data.get("nonce"), str)
                or not re.fullmatch("[a-zA-Z0-9_-]{8,64}", data["nonce"])):
            raise HTTPException(400, "Invalid comment")
        with closing(sqlite3.connect(db_path)) as db, db:
            cur = db.execute("INSERT OR IGNORE INTO comments VALUES (?,?,?,?,?)",
                             (scope, author, data["nonce"], _scrub(data["message"].strip()), time.time()))
            return {"added": bool(cur.rowcount)}

    return app
