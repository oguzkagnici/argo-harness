"""HTTP surface.

Two compatible interfaces:
  * /v1/chat/completions — OpenAI-compatible; drop Argo in front of any OpenAI client.
    Each request runs the full agent (tools, memory, subagents) and returns the final message.
  * /v1/agent — native API with SSE event streaming and run metadata.

Plus memory, dreaming, daemon/trigger, approval, and passthrough embeddings/rerank endpoints.
"""
from __future__ import annotations

import asyncio
import contextlib
from contextvars import ContextVar
from functools import lru_cache
import html
import json
import math
import os
import stat
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse

from .config import ArgoConfig
from . import monitor
from .projects import Projects
from .recall import ArchiveSearch, change_memory, inspect_memory, search_history
from .usage_view import usage_view
from .questions import Questions
from .core.agent import Agent
from .core.observability import load_events, render_trace, usage_by_model
from .core.session import Session, list_sessions, session_paths, _scrub
from .daemon import GoalQueue
from .llm.client import LLMClient
from .memory.dream import DreamEngine
from .memory.store import MemoryStore


TEXT_PART_TYPES = {"text", "input_text", None}


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content
                          if isinstance(p, dict) and p.get("type") in TEXT_PART_TYPES)
    return ""


def _reject_non_text(messages: list[dict[str, Any]]) -> None:
    """Fail loudly instead of silently dropping images/audio the client sent.

    The chat-completions adapter builds a *text* task; a multimodal message would otherwise become a
    materially different (partial) task. Callers that need vision should use a vision-capable path.
    """
    for m in messages:
        content = m.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if isinstance(part, dict) and part.get("type") not in TEXT_PART_TYPES:
                raise HTTPException(
                    400, f"unsupported content part {part.get('type')!r}: this endpoint is text-only")


def messages_to_task(messages: list[dict[str, Any]]) -> str:
    _reject_non_text(messages)
    system = "\n".join(_content_text(m.get("content")) for m in messages if m.get("role") == "system").strip()
    user_idx = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    if not user_idx:
        raise HTTPException(400, "no user message")
    last_i = user_idx[-1]
    request = _content_text(messages[last_i].get("content")).strip()
    if not request:
        raise HTTPException(400, "empty user message")
    history = messages[:last_i]
    parts: list[str] = []
    if system:
        parts.append(f"<operator_instructions>\n{system}\n</operator_instructions>")
    if history:
        lines = []
        for m in history[-20:]:
            role = m.get("role")
            text = _content_text(m.get("content")).strip()
            if role == "tool":
                label = m.get("name") or m.get("tool_call_id") or ""
                if text:
                    lines.append(f"TOOL({label}): {text[:4000]}")
                continue
            if role == "assistant":
                calls = [c.get("function", {}).get("name") or c.get("name")
                         for c in (m.get("tool_calls") or [])]
                calls = [c for c in calls if c]
                suffix = f" [called: {', '.join(calls)}]" if calls else ""
                if text or suffix:
                    lines.append(f"ASSISTANT: {text[:4000]}{suffix}".rstrip())
                continue
            if role == "user" and text:
                lines.append(f"USER: {text[:4000]}")
        if lines:
            parts.append("<conversation_so_far>\n" + "\n".join(lines) + "\n</conversation_so_far>")
    parts.append(f"<request>\n{request}\n</request>")
    return "\n\n".join(parts)


def _usage_dict(result: Any) -> dict[str, Any]:
    return {"prompt_tokens": result.usage.prompt_tokens, "completion_tokens": result.usage.completion_tokens,
            "total_tokens": result.usage.total_tokens,
            "prompt_tokens_details": {"cached_tokens": result.usage.cached_tokens},
            "completion_tokens_details": {"reasoning_tokens": result.usage.reasoning_tokens}}




def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


STYLE = """
body{font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;background:#0f1115;color:#d7dae0;margin:0;padding:24px}
h1{font-size:18px;margin:0 0 16px}
a{color:#7cc4ff;text-decoration:none} a:hover{text-decoration:underline}
table{border-collapse:collapse;width:100%} th,td{text-align:left;padding:6px 10px;border-bottom:1px solid #23272f}
th{color:#8b93a1;font-weight:500}
.bad{color:#ff7b72}.ok{color:#7ee787}.dim{color:#8b93a1}
pre{white-space:pre-wrap;background:#161a21;padding:14px;border-radius:6px;overflow-x:auto}
"""


def _render_index(rows: list[dict[str, Any]], cfg: Any) -> str:
    body = ["<h1>Argo sessions <span class='dim'>", _esc(cfg.provider.model), "</span></h1>",
            "<table><tr><th>session</th><th>goal</th><th>stop</th><th>iters</th><th>tokens</th>"
            "<th>tool calls</th><th>errors</th></tr>"]
    for r in rows:
        stop = _esc(r["stop_reason"] or "-")
        cls = "ok" if r["stop_reason"] == "final" else "bad"
        body.append(
            f"<tr><td><a href='/trace/{_esc(r['id'])}'>{_esc(r['id'])}</a></td>"
            f"<td class='dim'>{_esc((r['goal'] or '')[:70])}</td>"
            f"<td class='{cls}'>{stop}</td><td>{r['iterations']}</td><td>{r['tokens']:,}</td>"
            f"<td>{r['tool_calls']}</td><td class='{'bad' if r['tool_errors'] else ''}'>{r['tool_errors']}</td></tr>")
    body.append("</table>")
    if not rows:
        body.append("<p class='dim'>No sessions yet. Run <code>argo run ...</code> first.</p>")
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>Argo traces</title>"
            f"<meta http-equiv='refresh' content='5'><style>{STYLE}</style></head><body>"
            + "".join(body) + "</body></html>")


def _render_session(summary: dict[str, Any], lines: list[str], cfg: Any) -> str:
    tools = "".join(f"<tr><td>{_esc(name)}</td><td>{row['calls']}</td><td>{row['seconds']:.2f}s</td>"
                    f"<td class='{'bad' if row['errors'] else ''}'>{row['errors']}</td></tr>"
                    for name, row in summary["tools"].items())
    head = (f"<h1>{_esc(summary['id'])}</h1><p class='dim'>{_esc((summary['goal'] or '')[:300])}</p>"
            f"<p>stop <b>{_esc(summary['stop_reason'] or '-')}</b> · {summary['iterations']} iterations · "
            f"{summary['tokens']:,} tokens · {summary['tool_calls']} tool calls · "
            f"{summary['tool_errors']} errors · model {_esc(cfg.provider.model)}</p>"
            + ("<table><tr><th>tool</th><th>calls</th><th>time</th><th>errors</th></tr>" + tools + "</table>"
               if tools else ""))
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>trace {_esc(summary['id'])}</title>"
            f"<meta http-equiv='refresh' content='3'><style>{STYLE}</style></head><body>"
            f"<p><a href='/trace'>&larr; all sessions</a></p>{head}"
            f"<h1>timeline</h1><pre>{_esc(chr(10).join(lines))}</pre></body></html>")

async def _cancel_task(task: asyncio.Task) -> None:
    """Cancel a background runner when an SSE stream ends early (client disconnect or normal finish)."""
    if not task.done():
        task.cancel()
    with contextlib.suppress(BaseException):
        await task


def _goal_update(history: dict, after: int | None) -> dict:
    """A cursor must occur in this goal's window. Global sequence IDs can skip."""
    events = history["events"]
    head = events[0]["seq"] if events else 0
    for index, event in enumerate(events):
        if event["seq"] == after:
            return {"goal": history["goal"], "after": after, "head": head, "events": events[:index]}
    return {**history, "after": None, "head": head}


def create_app(cfg: ArgoConfig, require_key: str | None = None, approvals: str = "dangerous",
               approval_timeout: float = 300.0, api_keys: dict[str, Any] | None = None,
               quota_path: str | Path | None = None, manage_connections: bool = False) -> FastAPI:
    """Build the HTTP app.

    ``approvals`` controls mutating tools in *served* runs:
      off        — never gate (previous behaviour; fine for a trusted local socket)
      dangerous  — gate only actions ``danger_check`` flags (destructive shell/SQL, force push, ...)
      all        — gate every mutating tool
    A gated call blocks until a decision arrives through ``POST /v1/approvals/<id>`` or the timeout
    expires (denied on timeout), so a served session cannot silently perform a destructive action.

    ``api_keys`` maps bearer tokens to ``KeyLimit`` budgets; when present, only those tokens are accepted and each
    caller is charged for its tokens/requests/tool calls. ``quota_path`` persists usage across restarts.
    """
    from .core.quota import KeyLimit, QuotaExceeded, QuotaTracker, key_id
    from .daemon import danger_check

    if manage_connections and (not require_key or api_keys is not None):
        raise ValueError("Connection management needs a single operator key")
    app = FastAPI(title="Argo Harness", version="0.1.0")
    queue = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite", cfg.workspace)
    semaphore = asyncio.Semaphore(2)
    history_slots = asyncio.Semaphore(2)
    archive = ArchiveSearch()
    pending: dict[str, dict[str, Any]] = {}
    questions = Questions(approval_timeout)

    projects = Projects(cfg)
    observations = {}
    queue.db.execute("""CREATE TABLE IF NOT EXISTS workspace_settings (
        scope TEXT, item TEXT, value TEXT, PRIMARY KEY(scope, item))""")

    def setting(scoped, item, *write):
        scope = str(scoped.session_dir.resolve())
        if write:
            with queue.db:
                queue.db.execute("INSERT OR REPLACE INTO workspace_settings VALUES (?,?,?)",
                                 (scope, item, json.dumps(write[0])))
        row = queue.db.execute("SELECT value FROM workspace_settings WHERE scope=? AND item=?",
                               (scope, item)).fetchone()
        return json.loads(row[0]) if row else None

    current_agent = ContextVar("current_agent", default=None)

    async def run_scoped(agent, task, **kwargs):
        token = current_agent.set(agent)
        try:
            return await agent.run(task, **kwargs)
        finally:
            current_agent.reset(token)

    def _approval_gate(project_id: str = ""):
        if approvals == "off":
            return None

        async def gate(tool: Any, arguments: dict[str, Any], reason: str) -> bool:
            danger = danger_check(tool.name, arguments)
            if approvals != "all" and danger is None:
                return True
            aid = f"ap-{uuid.uuid4().hex[:10]}"
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            record = {"id": aid, "source": "serve", "tool": tool.name,
                      "args": {k: str(v)[:300] for k, v in (arguments or {}).items()},
                      "reason": danger or reason, "status": "pending", "created_at": time.time()}
            if sid := getattr(getattr(current_agent.get(), "session", None), "id", None):
                record["session_id"] = sid
            pending[aid] = {"project_id": project_id, "record": record, "future": fut, "arguments": json.dumps(arguments, default=str),
                            "expires_at": record["created_at"] + approval_timeout}
            try:
                return bool(await asyncio.wait_for(fut, timeout=approval_timeout))
            except asyncio.TimeoutError:
                record["status"] = "timeout"
                return False
            finally:
                pending.pop(aid, None)

        return gate

    gate = _approval_gate()
    app.state.approval_gate = gate
    app.state.pending_approvals = pending
    quotas = QuotaTracker(api_keys, quota_path) if api_keys else None
    app.state.quotas = quotas

    def _token(request: Request) -> str:
        auth = request.headers.get("authorization", "")
        return auth[7:] if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "")

    def authorize(request: Request) -> str:
        """Return the caller's token (identity); 401 on a bad/absent key."""
        token = _token(request)
        if api_keys is not None:
            if token not in api_keys:
                raise HTTPException(401, "invalid api key")
            return token
        if require_key and token != require_key:
            raise HTTPException(401, "invalid api key")
        return token or (require_key or "")

    def quota_check(token: str) -> None:
        if quotas is None:
            return
        try:
            quotas.check(token)
        except QuotaExceeded as exc:
            raise HTTPException(429, str(exc), headers={
                "X-RateLimit-Limit": str(exc.limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Kind": exc.kind,
            }) from exc

    def quota_charge(token: str, result: Any) -> None:
        if quotas is None:
            return
        try:
            usage = _usage_dict(result)
        except Exception:  # noqa: BLE001 - never fail a completed run over accounting
            usage = {"total_tokens": 0}
        quotas.charge(token, tokens=usage.get("total_tokens", 0), requests=1,
                      tool_calls=int(getattr(result, "tool_calls", 0) or 0))

    @app.get("/v1/quota")
    async def quota(request: Request) -> dict[str, Any]:
        token = authorize(request)
        if quotas is None:
            return {"unlimited": True}
        snap = quotas.snapshot(token)
        snap["remaining"] = {
            "tokens": max(0, snap["limits"]["max_tokens"] - snap["tokens"]) if snap["limits"]["max_tokens"] else None,
            "requests": max(0, snap["limits"]["max_requests"] - snap["requests"])
            if snap["limits"]["max_requests"] else None,
        }
        return snap

    @app.get("/healthz")
    async def healthz(request: Request) -> dict[str, Any]:
        # Liveness must stay reachable without a key, but do not disclose model/workspace to anonymous callers.
        base: dict[str, Any] = {"ok": True, "time": time.time()}
        try:
            authorize(request)
        except HTTPException:
            return base
        base.update(model=cfg.provider.model, workspace=str(cfg.workspace))
        return base

    @app.get("/v1/models")
    async def models(request: Request) -> dict[str, Any]:
        authorize(request)
        return {"object": "list", "data": [{
            "id": cfg.provider.model, "object": "model", "created": int(time.time()),
            "owned_by": "argo", "argo": {"context_length": cfg.models.context_window,
                                         "tools": True, "memory": True, "subagents": True}}]}

    # ------------------------------------------------------- OpenAI-compatible
    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> Any:
        key = authorize(request)
        body = await request.json()
        messages = body.get("messages") or []
        task = messages_to_task(messages)
        stream = bool(body.get("stream"))
        session_id = body.get("session_id") or body.get("argo", {}).get("session_id")
        quota_check(key)
        model = cfg.provider.model
        cmpl_id = f"chatcmpl-{uuid.uuid4().hex[:20]}"
        created = int(time.time())

        async def run_agent(on_delta=None) -> Any:
            agent = Agent(cfg, on_delta=on_delta, approvals=gate,
                          max_iterations=body.get("max_iterations") or cfg.max_iterations)
            try:
                async with agent:
                    sess = Session.load(cfg, session_id, agent.memory) if session_id else None
                    return await run_scoped(agent, task, session=sess, stream=bool(on_delta))
            finally:
                await agent.close()

        if not stream:
            async with semaphore:
                result = await run_agent()
            quota_charge(key, result)
            return JSONResponse({
                "id": cmpl_id, "object": "chat.completion", "created": created, "model": model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": result.output},
                             "finish_reason": "stop"}],
                "usage": _usage_dict(result),
                "argo": {"session_id": result.session_id, "iterations": result.iterations,
                         "files": result.files, "stop_reason": result.stop_reason,
                         "compactions": result.compactions, "resets": result.resets},
            })

        async def event_stream() -> AsyncIterator[str]:
            q: asyncio.Queue = asyncio.Queue()

            async def on_delta(delta) -> None:
                if delta.text:
                    await q.put(("text", delta.text))

            def chunk(delta: dict[str, Any], finish: str | None = None,
                      usage: dict[str, Any] | None = None) -> str:
                payload = {"id": cmpl_id, "object": "chat.completion.chunk", "created": created,
                           "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                if usage:
                    payload["usage"] = usage
                return f"data: {json.dumps(payload)}\n\n"

            yield chunk({"role": "assistant", "content": ""})
            holder: dict[str, Any] = {}

            async def runner():
                try:
                    async with semaphore:
                        holder["result"] = await run_agent(on_delta=on_delta)
                    quota_charge(key, holder["result"])
                except Exception as exc:  # noqa: BLE001
                    holder["error"] = f"{type(exc).__name__}: {exc}"
                finally:
                    await q.put(("done", None))

            task_obj = asyncio.create_task(runner())
            try:
                while True:
                    try:
                        kind, value = await asyncio.wait_for(q.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    if kind == "done":
                        break
                    yield chunk({"content": value})
                await task_obj
                result = holder.get("result")
                if holder.get("error") or result is None:
                    err = holder.get("error", "agent failed")
                    yield chunk({"content": f"\n[argo error: {err}]"}, finish="stop")
                    yield "data: [DONE]\n\n"
                    return
                yield chunk({}, finish="stop", usage=_usage_dict(result))
                yield "data: [DONE]\n\n"
            finally:
                await _cancel_task(task_obj)

        return StreamingResponse(event_stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # --------------------------------------------------------------- native
    def operator(request: Request) -> bool:
        return bool(manage_connections and request.client and request.client.host in ("127.0.0.1", "::1"))

    registration_lock = asyncio.Lock()

    @app.post("/v1/subscriptions/connect")
    async def connect_subscription(request: Request):
        authorize(request)
        if not operator(request):
            raise HTTPException(403, "Local connection management required")
        from .llm.chatgpt_plan import PlanError, check_registration
        body = await request.json()
        if not isinstance(body, dict) or set(body) != {"profile"}:
            raise HTTPException(400, "Expected a local profile label")
        if registration_lock.locked():
            raise HTTPException(409, "A sign-in is already running")
        async with registration_lock:
            try:
                count = await asyncio.to_thread(check_registration, body["profile"])
            except PlanError as exc:
                raise HTTPException(409, str(exc)) from None
            except Exception:
                raise HTTPException(502, "Could not verify registration") from None
        return JSONResponse({"models": count}, headers={"Cache-Control": "no-store"})

    @app.post("/v1/subscriptions/rename")
    async def rename_subscription(request: Request):
        authorize(request)
        if not operator(request):
            raise HTTPException(403, "Local connection management required")
        from .llm.chatgpt_plan import PlanError, rename_profile
        body = await request.json()
        if registration_lock.locked():
            raise HTTPException(409, "Wait for sign-in to finish")
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected profile labels")
        try:
            rename_profile(body.get("old"), body.get("new"))
        except PlanError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"ok": True}

    @app.post("/v1/discover")
    async def discover_models(request: Request):
        authorize(request)
        if not operator(request):
            raise HTTPException(403, "Local connection management required")
        from .connections import discover
        body = await request.json()
        return {"models": await discover(cfg, body.get("name") if isinstance(body, dict) else None)}

    @app.post("/v1/project-route")
    async def project_route(request: Request, project_id: str):
        authorize(request)
        if not operator(request) or not project_id:
            raise HTTPException(403, "Select a named project as local operator")
        from .connections import managed_turn
        scoped = projects.scope(project_id)
        body = await request.json()
        if not isinstance(body, dict) or "connection" not in body:
            raise HTTPException(400, "Missing preference")
        value = body["connection"]
        if value is not None:
            managed_turn(scoped, value, {})
        setting(scoped, "route", value)
        return {"ok": True}

    @app.post("/v1/review-status")
    async def review_status(request: Request, project_id: str = ""):
        authorize(request)
        if not operator(request):
            raise HTTPException(403, "Local operator required")
        from .reviews import review_status as check
        scoped = projects.scope(project_id)
        body = await request.json()
        sid = body.get("session") if isinstance(body, dict) else None
        _session_path(sid, scoped)
        item = "review:" + sid
        if body.get("url") == "":
            setting(scoped, item, None)
            return {"review": None}
        review = await check(body.get("url"))
        review["checked_at"] = time.time()
        setting(scoped, item, review)
        return {"review": review}

    standalone_operator = bool(require_key) and api_keys is None

    def visible_questions(owner, project=None):
        rows = questions.visible(owner, project)
        if standalone_operator and not project:
            rows.extend(queue.pending_questions())
        return rows

    @app.get("/v1/inbox")
    async def inbox(request: Request, count_only: bool = False):
        owner = authorize(request)
        names = {p["id"]: p["name"] for p in projects.list()}
        rows = [dict(p["record"], project=p["project_id"]) for p in pending.values()]
        rows.extend(queue.pending_approvals())
        questions_waiting = visible_questions(owner)
        failures = monitor.alerts(queue) if local_writer(request) else []
        count = len(rows) + len(questions_waiting) + len(failures)
        if count_only:
            return JSONResponse({"count": count}, headers={"Cache-Control": "no-store"})
        items = [{"id": row["id"], "tool": row["tool"], "project": row.get("project", ""),
                  "name": names.get(row.get("project"), "Standalone")} for row in rows]
        items.extend(dict(q, name=names.get(q["project"], "Standalone")) for q in questions_waiting)
        return JSONResponse(_scrub({"items": items, "failures": failures, "count": count}),
                            headers={"Cache-Control": "no-store"})

    @app.post("/v1/inbox/{goal_id}/dismiss")
    async def dismiss_failure(goal_id: str, request: Request):
        authorize(request)
        if not local_writer(request):
            raise HTTPException(403, "Local operator required")
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "Invalid JSON") from None
        updated = body.get("updated_at") if isinstance(body, dict) else None
        if not (type(updated) in (int, float) and 0 <= updated < 2**63 and monitor.dismiss(queue, goal_id, updated)):
            raise HTTPException(409, "Run no longer current")
        return {"ok": True}

    @app.post("/v1/questions/{question_id}")
    async def answer_question(question_id: str, request: Request, project_id: str = ""):
        owner = authorize(request)
        body = await request.json()
        if (not isinstance(body, dict) or set(body) != {"answer", "session_id"}
                or not isinstance(body["answer"], str) or not body["answer"].strip()
                or len(body["answer"]) > 2000 or not isinstance(body["session_id"], str)):
            raise HTTPException(400, "Expected a session ID and an answer of 1–2000 characters")
        if question_id.startswith("dq-"):
            accepted = standalone_operator and not project_id and queue.resolve_question(
                question_id, body["session_id"], body["answer"])
        else:
            accepted = questions.answer(question_id, owner, project_id, body["session_id"], body["answer"])
        if not accepted:
            raise HTTPException(409, "Question unavailable or already answered")
        return {"ok": True}

    @app.post("/v1/questions/{question_id}/cancel")
    async def cancel_question(question_id: str, request: Request, project_id: str = ""):
        authorize(request)
        body = await request.json()
        if not isinstance(body, dict) or set(body) != {"session_id"} or not isinstance(body["session_id"], str):
            raise HTTPException(400, "Expected a session ID")
        if not standalone_operator or project_id or not queue.resolve_question(question_id, body["session_id"], cancel=True):
            raise HTTPException(409, "Question unavailable or already answered")
        return {"ok": True}

    @app.get("/v1/projects")
    async def project_list(request: Request, project_id: str = ""):
        authorize(request)
        from .connections import inventory
        management = inventory(cfg) if operator(request) else None
        if management is not None:
            management.update(saved=setting(projects.scope(project_id), "route") if project_id else None,
                              rates=[dict(name=name, model=model, **values) for (name, model), values
                                     in observations.items() if values], prices=cfg.model_prices)
        return JSONResponse({
            "management": management, "inbox_count": True, "automations": local_writer(request) and not project_id,
            "projects": projects.list(), "model": cfg.provider.model,
            "protocol": cfg.provider.wire_api, "connectors": [m.name for m in cfg.mcp_servers],
        }, headers={"Cache-Control": "no-store"})

    @app.post("/v1/projects")
    async def create_project(request: Request):
        authorize(request)
        body = await request.json()
        return projects.create(body.get("name") if isinstance(body, dict) else None)

    @app.post("/v1/agent")
    async def native_agent(request: Request, project_id: str = "") -> Any:
        key = authorize(request)
        body = await request.json()
        task = body.get("task") or body.get("input") or ""
        if not task.strip():
            raise HTTPException(400, "task is required")
        stream = bool(body.get("stream"))
        session_id = body.get("session_id")
        scoped = projects.scope(project_id)
        if "connection" in body:
            if not operator(request):
                raise HTTPException(403, "Local connection management required")
            from .connections import managed_turn
            scoped = managed_turn(scoped, body["connection"], observations, task)
        if session_id:
            _session_path(session_id, scoped)
        scoped_gate = _approval_gate(project_id) if project_id else gate
        options = {}
        if body.get("interactive") is True:
            options["extra"] = {"ask_user": questions.handler(key, project_id),
                                "question_timeout": questions.timeout}
        on_event = body.get("events", False) or stream
        quota_check(key)

        if not stream:
            async with semaphore:
                async with Agent(scoped, approvals=scoped_gate, **options) as agent:
                    sess = Session.load(scoped, session_id, agent.memory) if session_id else None
                    result = await run_scoped(agent, task, session=sess)
            quota_charge(key, result)
            return {"output": result.output, "session_id": result.session_id,
                    "stop_reason": result.stop_reason, "iterations": result.iterations,
                    "usage": result.usage.as_dict(), "files": result.files, "plan": result.plan}

        async def sse() -> AsyncIterator[str]:
            q: asyncio.Queue = asyncio.Queue()
            agent = Agent(scoped, approvals=scoped_gate, **options,
                          on_delta=lambda d: q.put(("delta", d)) if d.text else _noop())

            def listener(ev) -> None:
                if on_event:
                    q.put_nowait(("event", {"type": ev.type, "data": ev.data, "ts": ev.ts}))

            unsubscribe = agent.events.subscribe(listener)

            async def runner():
                try:
                    async with semaphore:
                        async with agent:
                            sess = Session.load(scoped, session_id, agent.memory) if session_id else None
                            result = await run_scoped(agent, task, session=sess, stream=True)
                            quota_charge(key, result)
                            await q.put(("result", result))
                except Exception as exc:  # noqa: BLE001
                    await q.put(("error", f"{type(exc).__name__}: {exc}"))
                finally:
                    await q.put(("done", None))

            task_obj = asyncio.create_task(runner())
            try:
                while True:
                    try:
                        kind, value = await asyncio.wait_for(q.get(), timeout=15)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    if kind == "done":
                        break
                    if kind == "delta":
                        yield f"event: delta\ndata: {json.dumps({'text': value.text})}\n\n"
                    elif kind == "event":
                        if value["type"] in ("assistant",):
                            value["data"].pop("reasoning", None)
                        yield f"event: {value['type']}\ndata: {json.dumps(value['data'], default=str)[:8000]}\n\n"
                    elif kind == "error":
                        yield f"event: error\ndata: {json.dumps({'error': value})}\n\n"
                    elif kind == "result":
                        payload = {"output": value.output, "session_id": value.session_id,
                                   "stop_reason": value.stop_reason, "iterations": value.iterations,
                                   "usage": value.usage.as_dict(), "files": value.files, "plan": value.plan}
                        yield f"event: result\ndata: {json.dumps(payload, default=str)}\n\n"
                await task_obj
                yield "event: done\ndata: {}\n\n"
            finally:
                unsubscribe()
                await _cancel_task(task_obj)

        return StreamingResponse(sse(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # --------------------------------------------------------------- memory

    # The static shell has no data. All requests from it use the normal bearer gate.
    assets = Path(__file__).parent / "ui"

    @app.get("/ui", include_in_schema=False)
    async def workspace_ui():
        return FileResponse(assets / "index.html", headers={
            "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; "
                                       "base-uri 'none'; form-action 'none'",
            "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
        })

    app.mount("/ui/static", StaticFiles(directory=assets), name="workspace-assets")

    # ----------------------------------------------------------------- traces
    @app.post("/v1/history/search")
    async def history_search(request: Request, project_id: str = ""):
        authorize(request)
        scoped = projects.scope(project_id)
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "Expected JSON")
        term = body.get("query") if isinstance(body, dict) else None
        if not isinstance(term, str) or not 2 <= len(term.strip()) <= 100:
            raise HTTPException(400, "Expected 2–100 characters")
        try:
            async with history_slots:
                search = archive.search if body.get("archive") is True else search_history
                result = await asyncio.to_thread(search, scoped.session_dir, term.strip())
        except (OSError, ValueError):
            raise HTTPException(409, "History unavailable")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/v1/usage/dashboard")
    def usage_dashboard(request: Request, project_id: str = ""):
        authorize(request)
        scoped = projects.scope(project_id)
        try:
            result = usage_view(scoped.session_dir, scoped.model_prices)
        except (OSError, ValueError):
            raise HTTPException(409, "Usage unavailable")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    def local_writer(request):
        return bool(standalone_operator and request.client and request.client.host in ("127.0.0.1", "::1"))

    @app.post("/v1/memory/change")
    async def memory_change(request: Request, project_id: str = ""):
        authorize(request)
        if not local_writer(request):
            raise HTTPException(403, "Local operator required")
        scoped = projects.scope(project_id)
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError
            result = await asyncio.to_thread(change_memory, scoped.memory_db, body)
        except (OSError, ValueError, sqlite3.Error):
            raise HTTPException(409, "Memory change rejected. Reload and check for conflicts.")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.get("/v1/memory/inspect")
    def memory_inspect(request: Request, project_id: str = ""):
        authorize(request)
        scoped = projects.scope(project_id)
        try:
            result = inspect_memory(scoped.memory_db, writable=local_writer(request))
            result["writable"] = local_writer(request)
        except (OSError, ValueError, sqlite3.Error):
            raise HTTPException(409, "Memory unavailable")
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    def _session_path(session_id: str, scoped: ArgoConfig = cfg) -> Path:
        if not isinstance(session_id, str) or "/" in session_id or "\\" in session_id or session_id.startswith("."):
            raise HTTPException(400, "invalid session id")
        path = Path(scoped.session_dir) / f"{session_id}.jsonl"
        if path.is_symlink() or not path.is_file():
            raise HTTPException(404, "unknown session")
        return path

    def _summarize(session_id: str, events: list[dict[str, Any]]) -> dict[str, Any]:
        usage = usage_by_model(events, cfg.model_prices)
        tokens = sum(row["tokens"] for row in usage.values())
        tools: dict[str, dict[str, float]] = {}
        errors = 0
        for ev in events:
            if ev.get("type") != "tool":
                continue
            name = str(ev.get("name"))
            row = tools.setdefault(name, {"calls": 0, "seconds": 0.0, "errors": 0})
            row["calls"] += 1
            row["seconds"] += float(ev.get("duration_s") or 0)
            if ev.get("is_error"):
                row["errors"] += 1
                errors += 1
        final = next((e for e in reversed(events) if e.get("type") == "run_end"), {})
        goal = next((e for e in events if e.get("type") == "run_start"), {}).get("task", "")
        return {"id": session_id, "goal": goal, "tokens": tokens, "usage_by_model": usage,
                "tool_calls": sum(r["calls"] for r in tools.values()),
                "tool_errors": errors, "stop_reason": final.get("stop_reason", ""),
                "iterations": final.get("iterations", 0), "events": len(events),
                "tools": {k: {**v, "seconds": round(v["seconds"], 2)} for k, v in sorted(tools.items())}}

    # Cache summaries per application, never transcripts, reviews or approvals.
    # A changed session is rebuilt from its log, including partial-line recovery.
    @lru_cache(maxsize=96)
    def monitored(path: Path, version: tuple, prices: str) -> dict[str, Any]:
        events = load_events(path, strict_io=True)
        summary = _summarize(path.stem, events)
        latest = next((e for e in reversed(events) if e.get("type") == "run_start"), {})
        summary["latest_task"] = str(latest.get("task", ""))[:240]
        progress = {"stop": "", "action": "", "error": False}
        for event in reversed(events):
            kind = event.get("type")
            if kind == "run_start":
                break
            if kind == "run_end" and not progress["stop"]:
                progress["stop"] = event.get("stop_reason", "")
            if kind == "tool":
                name = str(event.get("name"))
                progress["action"] = name if name in {
                    "read_file", "write_file", "edit_file", "grep_files", "glob_files",
                    "bash", "run_code", "web_search", "fetch_url"
                } else "tool"
                progress["error"] = bool(event.get("is_error"))
                break
        summary["progress"] = progress
        return summary

    def file_version(path: Path) -> tuple:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise FileNotFoundError(path)
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    @app.get("/v1/sessions")
    async def sessions(request: Request, limit: int = 30, monitor: bool = False, project_id: str = "") -> dict[str, Any]:
        authorize(request)
        scoped = projects.scope(project_id)
        rows = []
        prices = json.dumps(cfg.model_prices) if monitor else ""
        for entry in session_paths(scoped, limit):
            try:
                path = _session_path(entry.stem, scoped)
                if monitor:
                    for _ in range(2):
                        version = file_version(path)
                        summary = monitored(path, version, prices).copy()
                        if file_version(path) == version:
                            break
                    else:
                        continue  # A continuously changing file can wait for the next refresh.
                else:
                    summary = _summarize(entry.stem, load_events(path))
            except (HTTPException, OSError):
                continue
            if operator(request):
                summary["review"] = setting(scoped, "review:" + entry.stem)
            rows.append(summary)
        return {"object": "list", "data": _scrub(rows) if monitor else rows}

    @app.get("/v1/sessions/{session_id}")
    async def session_detail(session_id: str, request: Request, limit: int = Query(500, ge=1),
                             before: int | None = Query(None, ge=1), monitor: bool = False,
                             project_id: str = "") -> dict[str, Any]:
        authorize(request)
        scoped = projects.scope(project_id)
        events = load_events(_session_path(session_id, scoped))
        end = min(before or len(events), len(events))
        start = max(0, end - limit)
        page = events[start:end]
        if monitor:
            fields = {"ts", "type", "role", "name", "model", "reason", "stop_reason", "is_error",
                      "duration_s", "content", "result", "task", "total", "total_tokens", "status"}
            page = _scrub([{k: v for k, v in e.items() if k in fields} for e in page])
        summary = _summarize(session_id, events)
        if operator(request):
            summary["review"] = setting(scoped, "review:" + session_id)
        return {"session": _scrub(summary) if monitor else summary, "events": page, "next_before": start or None}

    def _valid_token(token: str) -> bool:
        if api_keys is not None:
            return token in api_keys
        if require_key:
            return token == require_key
        return True

    def _authorize_page(request: Request) -> None:
        token = request.query_params.get("key") or _token(request)
        if _valid_token(token):
            return
        raise HTTPException(401, "invalid api key")

    @app.get("/trace", response_class=HTMLResponse)
    async def trace_index(request: Request, limit: int = 30) -> str:
        _authorize_page(request)
        rows = []
        for meta in list_sessions(cfg, limit=limit):
            try:
                summary = _summarize(meta["id"], load_events(_session_path(meta["id"])))
            except HTTPException:
                continue
            rows.append(summary)
        return _render_index(rows, cfg)

    @app.get("/trace/{session_id}", response_class=HTMLResponse)
    async def trace_page(session_id: str, request: Request, limit: int = 300) -> str:
        _authorize_page(request)
        events = load_events(_session_path(session_id))
        return _render_session(_summarize(session_id, events), render_trace(events, limit=limit), cfg)

    @app.get("/v1/memory/stats")
    async def memory_stats(request: Request) -> dict[str, Any]:
        authorize(request)
        mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace))
        try:
            return mem.stats()
        finally:
            mem.close()

    @app.post("/v1/memory/search")
    async def memory_search(request: Request) -> dict[str, Any]:
        authorize(request)
        body = await request.json()
        async with LLMClient(cfg) as llm:
            mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace), embed=llm.embed,
                              rerank=lambda q, d, n: llm.rerank(q, d, top_n=n),
                              model=cfg.models.embedding_model or "default")
            try:
                hits = await mem.retrieve(body.get("query", ""), k=int(body.get("k", 8)),
                                          include_files=bool(body.get("files", False)))
                return {"query": body.get("query"), "hits": [
                    {"id": h.id, "text": h.text, "score": h.score, "source": h.source,
                     "layer": h.layer, "kind": h.kind, "ref": h.ref} for h in hits]}
            finally:
                mem.close()

    @app.post("/v1/dream")
    async def dream(request: Request) -> dict[str, Any]:
        authorize(request)
        body = await request.json()
        async with LLMClient(cfg) as llm:
            mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace), embed=llm.embed,
                              rerank=lambda q, d, n: llm.rerank(q, d, top_n=n),
                              model=cfg.models.embedding_model or "default")
            try:
                report = await DreamEngine(mem, llm, cfg).run(
                    instructions=body.get("instructions", ""), apply=bool(body.get("apply", False)),
                    max_sessions=int(body.get("sessions", 30)))
                return {"id": report.id, "status": report.status, "generation": report.output_generation,
                        "summary": report.summary, "report": report.to_markdown(),
                        "stats": mem.stats()}
            finally:
                mem.close()

    # -------------------------------------------------------------- daemon
    @app.post("/hooks/{name}")
    async def webhook(name: str, request: Request) -> dict[str, Any]:
        authorize(request)
        tr = queue.webhook_trigger(name)
        if not tr:
            raise HTTPException(404, f"unknown trigger {name}")
        payload: dict[str, Any] = {}
        try:
            payload = await request.json()
        except Exception:
            pass
        goal = tr["goal"]
        if payload:
            goal = f"{goal}\n\nWebhook payload JSON:\n{json.dumps(payload, ensure_ascii=False)[:8000]}"
        gid = queue.enqueue(goal, source=f"webhook:{name}", trigger_id=tr["id"])
        return {"queued": bool(gid), "goal_id": gid}

    @app.get("/v1/goals")
    async def goals(request: Request, limit: int = 50, monitor: bool = False) -> dict[str, Any]:
        authorize(request)
        rows = queue.list_goals(limit)
        if monitor:
            rows = _scrub([{k: r[k] for k in ("id", "goal", "status", "session_id", "updated_at")} for r in rows])
        return {"goals": rows}

    def control_goal(goal_id: str, request: Request, paused: bool) -> dict[str, Any]:
        authorize(request)
        state = queue.set_paused(goal_id, paused)
        if state is None:
            raise HTTPException(404, "goal not found")
        resumed_wait = not paused and state["status"] in ("waiting_children", "awaiting_answer") and not state["pause_requested"]
        if (state["status"] != ("paused" if paused else "pending")
                and not (paused and state["pause_requested"]) and not resumed_wait):
            raise HTTPException(409, detail=state)
        return state

    @app.post("/v1/goals/{goal_id}/pause")
    async def pause_goal(goal_id: str, request: Request) -> dict[str, Any]:
        return control_goal(goal_id, request, paused=True)

    @app.post("/v1/goals/{goal_id}/resume")
    async def resume_goal(goal_id: str, request: Request) -> dict[str, Any]:
        return control_goal(goal_id, request, paused=False)

    @lru_cache(maxsize=128)
    def mission_usage(path, inode, modified, size):
        # Cache only small aggregates, never prompts, tool results or transcripts.
        def responses():
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(fd, encoding="utf8", errors="replace") as stream:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_ino != inode:
                    return
                for line in stream:
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(event, dict) and event.get("type") == "usage":
                        yield event

        # A missing rate must not silently turn one direction into free usage.
        prices = {}
        for key, rates in cfg.model_prices.items():
            try:
                pair = {side: float(rates[side]) for side in ("input", "output")}
                prices[key] = pair if all(math.isfinite(v) and v >= 0 for v in pair.values()) else {}
            except (KeyError, TypeError, ValueError, OverflowError):
                prices[key] = {}
        totals = usage_by_model(responses(), prices)
        usage = []
        for name, row in totals.items():
            item = dict(model=name, tokens=row["tokens"])
            cost = row["estimated_usd"]
            if cost is not None and math.isfinite(cost) and cost >= 0:
                item["estimated_usd"] = cost
            usage.append(item)
        return _scrub(usage)

    def add_usage(nodes):
        for node in nodes:
            if not node.get("session_id"):
                continue
            try:
                path = _session_path(node["session_id"])
                info = path.stat()
                node["usage"] = mission_usage(path, info.st_ino, info.st_mtime_ns, info.st_size)
            except (HTTPException, OSError, ValueError, TypeError, AttributeError, OverflowError):
                # Unavailable or malformed usage must not take down the graph.
                node.pop("session_id", None)

    async def monitored_history(goal_id, limit=50, before=None):
        history = queue.goal_history(goal_id, limit, before)
        if history:
            goal = history["goal"]
            graph = goal.get("mission") or goal.get("team")
            if graph:
                await asyncio.to_thread(add_usage, graph["nodes"])
        return history

    @app.get("/v1/goals/{goal_id}/history")
    async def goal_history(goal_id: str, request: Request, limit: int = Query(50, ge=1, le=100),
                           before: int | None = Query(None, ge=1)) -> dict[str, Any]:
        authorize(request)
        history = await monitored_history(goal_id, limit, before)
        if history is None:
            raise HTTPException(404, "goal not found")
        return history

    @app.get("/v1/goals/{goal_id}/updates")
    async def updates(goal_id: str, request: Request, after: int | None = Query(None, ge=0)):
        authorize(request)
        if queue.goal_history(goal_id, 1) is None:
            raise HTTPException(404, "goal not found")

        async def stream():
            cursor = after
            last = None
            heartbeat = time.monotonic()
            while True:
                history = await monitored_history(goal_id)
                if history is None:
                    return
                frame = _goal_update(history, cursor)
                if frame["goal"] != last or frame["head"] != cursor:
                    yield "event: goal\ndata: " + json.dumps(_scrub(frame)) + "\n\n"
                    cursor, last = frame["head"], frame["goal"]
                    heartbeat = time.monotonic()
                elif time.monotonic() - heartbeat >= 15:
                    yield ": keepalive\n\n"
                    heartbeat = time.monotonic()
                await asyncio.sleep(1)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/v1/approvals/{approval_id}/status")
    async def approval_status(approval_id: str, request: Request):
        authorize(request)
        receipt = queue.approval_status(approval_id)
        if receipt is None:
            raise HTTPException(404, "No durable approval record")
        return JSONResponse(receipt, headers={"Cache-Control": "no-store"})

    @app.get("/v1/approvals/{approval_id}")
    async def review(approval_id: str, request: Request):
        authorize(request)
        entry = pending.get(approval_id)
        if entry and not entry["future"].done():
            data = {**entry["record"], "args": entry["arguments"], "expires_at": entry["expires_at"]}
        else:
            data = next((r for r in queue.pending_approvals() if r["id"] == approval_id), None)
        if not data:
            raise HTTPException(409, "Request expired or already decided")
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @app.get("/v1/approvals")
    async def approvals_list(request: Request, monitor: bool = False, project_id: str | None = None,
                             include_questions: bool = False) -> dict[str, Any]:
        owner = authorize(request)
        served = [p["record"] for p in pending.values()
                  if project_id is None or p["project_id"] == project_id]
        rows = served if project_id else served + queue.pending_approvals()
        if monitor:
            sessions = {r["id"]: r["session_id"] for r in queue.db.execute(
                "SELECT g.id,g.session_id FROM goals g JOIN approvals a ON g.id=a.goal_id "
                "WHERE a.status='pending' AND coalesce(g.specialist,'')=''")} if not project_id else {}
            rows = _scrub([dict({k: row.get(k) for k in ("id", "source", "goal_id", "tool", "reason", "created_at")},
                                session_id=row.get("session_id") or sessions.get(row.get("goal_id")))
                           for row in rows])
        if monitor and include_questions:
            return {"approvals": rows, "questions": visible_questions(owner, project_id)}
        return {"approvals": rows}

    @app.post("/v1/approvals/{approval_id}")
    async def decide(approval_id: str, request: Request) -> dict[str, Any]:
        authorize(request)
        body = await request.json()
        if not isinstance(body, dict) or type(body.get("approve")) is not bool:
            raise HTTPException(400, "Expected a boolean decision")
        approve = body["approve"]
        entry = pending.get(approval_id)
        if entry is not None:
            if entry["future"].done() or time.time() >= entry["expires_at"]:
                raise HTTPException(409, "Request expired or already decided")
            entry["record"]["status"] = "approved" if approve else "denied"
            entry["future"].set_result(approve)
            return {"ok": True, "approval_id": approval_id, "source": "serve", "approved": approve}
        res = queue.decide(approval_id, approve)
        if not res["accepted"]:
            raise HTTPException(409, "Request expired or already decided")
        return {"ok": True, "approval_id": approval_id, "source": "daemon", "approved": approve,
                "resumed_goal": res.get("resumed_goal")}

    @app.get("/v1/automations")
    async def automations(request: Request):
        from .automations import overview
        authorize(request)
        if not local_writer(request) or request.query_params.get("project_id"):
            raise HTTPException(403, "Local standalone operator required")
        return JSONResponse(overview(queue), headers={"Cache-Control": "no-store"})

    @app.post("/v1/automations")
    async def update_automations(request: Request):
        from .automations import change_schedule, create_schedule
        authorize(request)
        if not local_writer(request) or request.query_params.get("project_id"):
            raise HTTPException(403, "Local standalone operator required")
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "Expected JSON")
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a schedule")
        if body.get("action") == "create":
            try:
                return {"id": create_schedule(queue, body)}
            except ValueError:
                raise HTTPException(409, "Choose a different name")
        change_schedule(queue, body)
        return {"ok": True}

    @app.post("/v1/triggers")
    async def add_trigger(request: Request) -> dict[str, Any]:
        authorize(request)
        body = await request.json()
        try:
            tid = queue.add_trigger(body["name"], body.get("kind", "interval"), body.get("spec", {}),
                                    body["goal"], bool(body.get("enabled", True)))
        except ValueError:
            raise HTTPException(409, "Invalid trigger or schedule name in use")
        return {"id": tid}

    @app.get("/v1/triggers")
    async def list_triggers(request: Request) -> dict[str, Any]:
        authorize(request)
        return {"triggers": queue.triggers()}

    # ---------------------------------------------------------- passthrough
    @app.post("/v1/embeddings")
    async def embeddings(request: Request) -> dict[str, Any]:
        authorize(request)
        body = await request.json()
        async with LLMClient(cfg) as llm:
            vecs = await llm.embed(body.get("input") if isinstance(body.get("input"), list) else [body.get("input")])
        return {"object": "list", "model": body.get("model", cfg.models.embedding_model),
                "data": [{"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vecs)],
                "usage": {"prompt_tokens": 0, "total_tokens": 0}}

    @app.post("/v1/rerank")
    async def rerank(request: Request) -> dict[str, Any]:
        authorize(request)
        body = await request.json()
        async with LLMClient(cfg) as llm:
            results = await llm.rerank(body.get("query", ""), body.get("documents", []),
                                       top_n=body.get("top_n"))
        return {"model": cfg.models.rerank_model,
                "results": [{"index": i, "relevance_score": s,
                             "document": {"text": body.get("documents", [""])[i]}}
                            for i, s in results]}

    return app


async def _noop() -> None:
    return None


def create_default_app() -> FastAPI:
    from .config import load_config
    return create_app(load_config())
