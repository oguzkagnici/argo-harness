"""The agent loop.

Design provenance (see docs/RESEARCH.md):
- ReAct-style interleaved reasoning/acting with tool observations (Yao et al., 2022).
- CodeAct-style executable actions (Wang et al., 2024) via run_code/bash.
- Planner/generator/evaluator decomposition and context resets from Anthropic's
  long-running harness work; subagents and plan tooling from Claude Code/Codex.
- Proactive memory injection + retrieval (Generative Agents; MemGPT; Anthropic memory).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..config import ArgoConfig
from ..llm.client import LLMClient, LLMError, StreamDelta
from ..memory.store import MemoryStore
from ..tools import (computer, desktop, docs, files, git as git_tools, memory_tools,
                     plan as plan_tool, research as research_tools, shell, skills, web)
from ..tools.base import Tool, ToolContext, ToolRegistry
from ..tools.base import _redact
from ..workflows import tools as workflow_tools
from ..workflows.core import list_workflows
from .context import ContextManager
from .events import EventBus
from .prompts import build_system_prompt
from .router import ModelRouter, TurnSignal
from .security import redact_text
from .session import Session
from .tokens import estimate_tools
from .types import Message, ToolCall, ToolResult, Usage

DeltaHandler = Callable[[StreamDelta], Awaitable[None] | None]
ApprovalFn = Callable[[Any, dict[str, Any], str], Awaitable[bool] | bool]
CheckpointFn = Callable[[dict[str, Any] | None, bool], str | None]
PrepareToolsFn = Callable[[str, dict[str, Any], bool, ToolRegistry], Awaitable[dict[int, bool] | str]]

PROGRESS_TOOLS = {"write_file", "edit_file", "apply_patch", "create_document", "make_dir", "delete_path",
                  "remember", "forget", "save_workflow", "run_workflow", "index_workspace", "update_plan",
                  "spawn_subagent", "notify", "export_report"}
# Read-only tools whose every non-duplicate call returns new external information. Treating them as progress
# keeps the no-progress guard aimed at "verify my own artifact in a loop" rather than legitimate long research
# chains (e.g. 36 sequential fetches); exact repeats are already blocked by the duplicate-call guard.
EXTERNAL_INFO_TOOLS = {"web_search", "fetch_url", "wikipedia_search", "arxiv_search"}
# Local read tools whose *first* visit to a path is real exploration (a novel source of information).
READ_PATH_TOOLS = {"read_file", "read_document", "list_dir", "glob_files", "grep_files"}

LOOP_NUDGE = ("You are repeating checks without making progress. Stop inspecting now. If the artifact exists "
              "and the last check passed, move to the remaining deliverables. Use at most ONE verification per "
              "artifact, use read_document for Office files (never unzip DOCX/PPTX internals), and then finish.")


def delegated_criteria(items: list[str] | None) -> str:
    """Bound explicit requirements before creating a child or a worktree."""
    if items is None:
        return ""
    if (not isinstance(items, list) or not 1 <= len(items) <= 8 or
            any(not isinstance(item, str) or not item.strip() or len(item) > 256 for item in items)):
        raise ValueError("Provide 1–8 nonempty acceptance criteria of at most 256 characters each.")
    payload = json.dumps([redact_text(item.strip()) for item in items], ensure_ascii=False)
    if len(payload) > 1200:
        raise ValueError("Acceptance criteria exceed 1200 serialized characters.")
    return "Delegated acceptance criteria (no tool authorization): " + payload


def worktree_review_passed(text: str, stop_reason: str) -> bool:
    """Require one unambiguous leading verdict from a completed reviewer."""
    lines = text.strip().splitlines()
    return (stop_reason == "final" and bool(lines)
            and re.fullmatch(r"VERDICT:[ \t]*PASS", lines[0].strip(), re.I) is not None
            and not any(re.search(r"\bVERDICT\s*:", line, re.I) for line in lines[1:]))


@dataclass
class RunResult:
    output: str
    session_id: str
    iterations: int
    usage: Usage
    stop_reason: str = "final"
    messages: list[Message] = field(default_factory=list)
    plan: list[dict[str, str]] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    compactions: int = 0
    resets: int = 0
    tool_calls: int = 0

    def brief(self) -> str:
        cached = f", {self.usage.cached_tokens:,} cached" if self.usage.cached_tokens else ""
        return (f"[{self.stop_reason}; {self.iterations} iter; {self.usage.total_tokens:,} tok{cached}; "
                f"session {self.session_id}]")


class BudgetExceeded(RuntimeError):
    pass


class Budget:
    def __init__(self, cfg: ArgoConfig):
        self.cfg = cfg
        self.path = Path(cfg.data_dir) / "usage.json"
        self.today = time.strftime("%Y-%m-%d")
        self.data: dict[str, Any] = {}
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.data = {}
        self.data.setdefault(self.today, {"tokens": 0, "calls": 0})

    def check(self) -> None:
        limit = self.cfg.daily_token_budget
        if limit and self.data[self.today]["tokens"] >= limit:
            raise BudgetExceeded(f"daily token budget exhausted ({self.data[self.today]['tokens']:,}/{limit:,})")

    def price(self, model: str | None) -> tuple[float, float]:
        """Return (input, output) USD per 1M tokens for ``model`` (longest prefix wins)."""
        table = getattr(self.cfg, "model_prices", None) or {}
        best_key, best = "", (0.0, 0.0)
        for key, val in table.items():
            if model and key.lower() in model.lower() and len(key) > len(best_key):
                best_key = key
                best = (float(val.get("input", 0.0)), float(val.get("output", 0.0)))
        return best

    def cost(self, usage: Usage, model: str | None = None) -> float:
        pin, pout = self.price(model)
        return (usage.prompt_tokens * pin + usage.completion_tokens * pout) / 1_000_000

    def add(self, usage: Usage, model: str | None = None) -> None:
        recorded = False
        # Concurrent Captain workers construct their agents before any of them
        # finish. Merge each response against the latest committed ledger.
        try:
            with self.path.with_suffix(".lock").open("a") as guard:
                if os.name == "posix":
                    import fcntl
                    fcntl.flock(guard, fcntl.LOCK_EX)
                if self.path.exists():
                    self.data = json.loads(self.path.read_text(encoding="utf-8"))
                self._record(usage, model)
                recorded = True
                temp = self.path.with_name(f".usage-{uuid.uuid4().hex}.tmp")
                try:
                    temp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
                    temp.replace(self.path)
                finally:
                    temp.unlink(missing_ok=True)
        except (OSError, ValueError):
            if not recorded:
                self._record(usage, model)

    def _record(self, usage: Usage, model: str | None) -> None:
        day = self.data.setdefault(self.today, {"tokens": 0, "calls": 0, "cost": 0.0})
        day["tokens"] += usage.total_tokens
        day["calls"] += 1
        day["cost"] = round(float(day.get("cost", 0.0)) + self.cost(usage, model), 6)


class Agent:
    def __init__(self, cfg: ArgoConfig, llm: LLMClient | None = None, memory: MemoryStore | None = None,
                 events: EventBus | None = None, approvals: ApprovalFn | None = None,
                 max_iterations: int | None = None, depth: int = 0, on_delta: DeltaHandler | None = None,
                 allow_tools: set[str] | None = None, extra: dict[str, Any] | None = None,
                 mcp_servers: list[str] | None = None, role: str | None = None,
                 criteria: str = ""):
        self.cfg = cfg
        self._llm = llm
        self.router = ModelRouter(
            strong=getattr(getattr(cfg, "provider", None), "model", "") or "",
            cheap=getattr(cfg, "cheap_model", "") or "",
            policy=getattr(cfg, "router_policy", "off") or "off",
        )
        self._turn_signal = TurnSignal()
        self._wrote = False
        self._owns_llm = llm is None
        if cfg.specialist and memory is not None and memory.path.resolve() != cfg.memory_db.resolve():
            raise ValueError("Memory store does not belong to this specialist")
        self._owns_memory = memory is None
        self.memory = memory
        self.events = events or EventBus()
        self.approvals = approvals
        self.max_iterations = max_iterations or cfg.max_iterations
        self.depth = depth
        self.criteria = criteria
        self.role = role or ("coordinator" if depth == 0 else "engineer")
        self.on_delta = on_delta
        self.allow_tools = allow_tools
        self.mcp_servers = mcp_servers   # None = every configured server (top-level default); [] = none
        self.extra = dict(extra or {})
        self.budget = Budget(cfg)
        self.run_limits = {
            "max_tokens": int(getattr(cfg, "max_run_tokens", 0) or 0),
            "max_wall": float(getattr(cfg, "max_run_wall_seconds", 0.0) or 0.0),
            "max_tool_calls": int(getattr(cfg, "max_run_tool_calls", 0) or 0),
            "max_cost_usd": float(getattr(cfg, "max_run_cost_usd", 0.0) or 0.0),
        }
        self.run_limits.update({k: v for k, v in (self.extra.get("run_limits") or {}).items() if v})
        self.messages: list[Message] = []
        self.session: Session | None = None
        self.ctxmgr: ContextManager | None = None
        self.registry: ToolRegistry | None = None
        self.tool_ctx: ToolContext | None = None
        self.last_usage = Usage()
        self.iterations = 0
        self._sig_counts: dict[str, int] = {}
        self._seen_reads: set[str] = set()
        self._seen_outputs: set[str] = set()
        self._no_progress = 0
        self._nudges = 0
        self.mcp: Any = None
        self._session_unsub: Any = None

    # ------------------------------------------------------------- lifecycle
    async def __aenter__(self) -> "Agent":
        await self._ensure_clients()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    async def close(self) -> None:
        bg = (self.tool_ctx.extra.get("background") if self.tool_ctx is not None else None)
        if bg is not None:
            await bg.cancel_all()
        if self.mcp is not None:
            await self.mcp.close()
            self.mcp = None
        if self.tool_ctx is not None:
            try:
                await computer.shutdown(self.tool_ctx)
            except Exception:
                pass
        if self._owns_llm and self._llm is not None:
            await self._llm.__aexit__(None, None, None)
            self._llm = None
        if self.memory is not None and self._owns_memory:
            try:
                self.memory.close()
            except Exception:
                pass
            self.memory = None

    async def _ensure_clients(self) -> None:
        if self._llm is None:
            self._llm = LLMClient(self.cfg)
            await self._llm.__aenter__()
        wanted_servers = getattr(self.cfg, "mcp_servers", None) or []
        allowed = (wanted_servers if self.mcp_servers is None else
                   [srv for srv in wanted_servers if srv.name in self.mcp_servers])
        # Subagents get no MCP by default; a parent must name the servers the child may use.
        if self.mcp is None and allowed and (self.depth == 0 or self.mcp_servers is not None):
            from ..tools.mcp import MCPClient
            self.mcp = await MCPClient(allowed).connect()
            self.events.emit("mcp_connected", servers=len(self.mcp.sessions),
                             tools=len(self.mcp.tools), errors=self.mcp.errors)
        if self.memory is None:
            self.memory = MemoryStore(self.cfg.memory_db, workspace=str(self.cfg.workspace), embed=self._llm.embed,
                                      rerank=lambda q, d, n: self._llm.rerank(q, d, top_n=n),
                                      model=self.cfg.models.embedding_model or "default",
                                      rrf_k=getattr(self.cfg, "rrf_k", 60),
                                      rrf_weights=(getattr(self.cfg, "rrf_lexical_weight", 0.8),
                                                   getattr(self.cfg, "rrf_dense_weight", 1.2)))

    @property
    def llm(self) -> LLMClient:
        if self._llm is None:
            raise RuntimeError("Agent not started; use 'async with Agent(...)' or await agent._ensure_clients()")
        return self._llm

    # -------------------------------------------------------------- registry
    def _build_registry(self) -> ToolRegistry:
        assert self.tool_ctx is not None
        reg = ToolRegistry(self.tool_ctx, allow=self.allow_tools)
        for module in (files, shell, web, docs, memory_tools, plan_tool, skills, workflow_tools, computer,
                       desktop, research_tools, git_tools):
            module.register(reg)
        if self.depth < 2 and (self.allow_tools is None or "spawn_subagent" in self.allow_tools):
            self._register_subagent(reg)
        if self.depth < 2 and (self.allow_tools is None or "review_work" in self.allow_tools):
            self._register_review(reg)
        if self.depth == 0:
            self._register_background(reg)
        if self.mcp is not None and self.mcp.tools:
            self._register_mcp(reg)
        if "daemon_queue" in self.extra:
            self._register_daemon_tools(reg)
        if self.depth == 0 and "ask_user" in self.extra:
            from ..questions import register_question
            register_question(reg, self.extra["ask_user"], self.extra["question_timeout"])
        self.tool_ctx.extra["registry"] = reg
        return reg

    def _register_background(self, reg: ToolRegistry) -> None:
        from .background import BackgroundManager

        assert self.tool_ctx is not None
        manager = self.tool_ctx.extra.setdefault("background", BackgroundManager())

        async def start(ctx: ToolContext, task: str, max_iterations: int = 14) -> ToolResult:
            async def runner():
                child = Agent(self.cfg, llm=self._llm, memory=self.memory, events=self.events,
                              approvals=self.approvals, max_iterations=min(max_iterations, 40),
                              depth=self.depth + 1)
                child.session = Session.create(self.cfg, self.memory,
                                               session_id=f"{self.session.id if self.session else 's'}-bg-"
                                                          f"{uuid.uuid4().hex[:4]}")
                self.events.emit("background_start", task=task[:200])
                try:
                    return await child.run(task)
                finally:
                    await child.close()
                    self.events.emit("background_finished", task=task[:200])

            job = manager.start(task, runner)
            return ToolResult(f"Started background job {job.id}. Continue other work, then call "
                              f"check_background(id='{job.id}') for status and results.",
                              metadata={"job_id": job.id})

        async def check(ctx: ToolContext, id: str, wait_seconds: float = 0) -> ToolResult:  # noqa: A002
            job = manager.get(id)
            if job is None:
                return ToolResult(f"Unknown background job: {id}", is_error=True)
            if wait_seconds and job.status == "running" and job._task is not None:
                await asyncio.wait({job._task}, timeout=min(max(wait_seconds, 0), 300))
            return ToolResult(job.summary(), metadata={"status": job.status, "job_id": id})

        async def listing(ctx: ToolContext) -> ToolResult:
            return ToolResult(manager.listing())

        reg.add("start_background",
                "Start a subagent task in the background and return immediately with a job id. Use for long "
                "research branches or slow builds while you keep working on the critical path.",
                {"type": "object", "properties": {
                    "task": {"type": "string", "description": "Self-contained brief for the background agent."},
                    "max_iterations": {"type": "integer", "default": 14}}, "required": ["task"]},
                start, category="delegation")
        reg.add("check_background",
                "Check a background job. Pass wait_seconds (e.g. 30) to block until it finishes or the timeout "
                "elapses — prefer one waiting call over repeated polling.",
                {"type": "object", "properties": {"id": {"type": "string"},
                                                  "wait_seconds": {"type": "number", "default": 0}},
                 "required": ["id"]},
                check, read_only=True, timeout=320, category="delegation")
        reg.add("list_background", "List background jobs started in this run.",
                {"type": "object", "properties": {}}, listing, read_only=True, category="delegation")

    def _register_mcp(self, reg: ToolRegistry) -> None:
        assert self.mcp is not None
        timeouts = {s.name: getattr(s, "timeout", 120.0) for s in self.cfg.mcp_servers}
        read_only = {s.name: getattr(s, "read_only", False) for s in self.cfg.mcp_servers}
        tool_policy = {s.name: dict(getattr(s, "read_only_tools", {}) or {}) for s in self.cfg.mcp_servers}
        for info in self.mcp.tools:
            client = self.mcp

            async def handler(ctx: ToolContext, _info=info, **kwargs: Any) -> ToolResult:
                ctx.emit("mcp_call", server=_info.server, tool=_info.name)
                return await client.call(_info.server, _info.name, kwargs)

            ro = bool(tool_policy.get(info.server, {}).get(info.name, read_only.get(info.server, False)))
            reg.register(Tool(
                name=info.exposed_name,
                description=(info.description or f"MCP tool {info.name} from {info.server}")[:1024],
                parameters=info.input_schema,
                handler=handler,
                read_only=ro,
                parallel_safe=ro,
                timeout=float(timeouts.get(info.server, 120.0)),
                category="mcp",
            ))
        # Expose each server's resources through one read tool so the agent can pull
        # context (docs, files, records) that is not modelled as a callable tool.
        by_server: dict[str, list[Any]] = {}
        for res in getattr(self.mcp, "resources", []) or []:
            by_server.setdefault(res.server, []).append(res)
        for server, resources in by_server.items():
            client = self.mcp

            async def read_handler(ctx: ToolContext, uri: str, _server=server) -> ToolResult:
                ctx.emit("mcp_read_resource", server=_server, uri=uri)
                return await client.read_resource(_server, uri)

            listing = ", ".join(f"{r.uri}" + (f" ({r.name})" if r.name else "") for r in resources[:20])
            reg.register(Tool(
                name=f"mcp__{re.sub(r'[^A-Za-z0-9_-]+', '_', server)}__read_resource",
                description=(f"Read an MCP resource from '{server}'. Available: {listing}")[:1024],
                parameters={"type": "object", "properties": {"uri": {"type": "string"}}, "required": ["uri"]},
                handler=read_handler,
                read_only=True, parallel_safe=True,
                timeout=float(timeouts.get(server, 120.0)),
                category="mcp",
            ))
        prompts_by_server: dict[str, list[Any]] = {}
        for prompt in getattr(self.mcp, "prompts", []) or []:
            prompts_by_server.setdefault(prompt.server, []).append(prompt)
        for server, prompts in prompts_by_server.items():
            client = self.mcp

            async def prompt_handler(ctx: ToolContext, name: str, arguments: dict | None = None,
                                     _server=server) -> ToolResult:
                ctx.emit("mcp_get_prompt", server=_server, prompt=name)
                return await client.get_prompt(_server, name, arguments or {})

            listing = ", ".join(p.name for p in prompts[:20])
            reg.register(Tool(
                name=f"mcp__{re.sub(r'[^A-Za-z0-9_-]+', '_', server)}__get_prompt",
                description=(f"Render an MCP prompt template from '{server}'. Available: {listing}")[:1024],
                parameters={"type": "object", "properties": {"name": {"type": "string"},
                                                             "arguments": {"type": "object"}},
                            "required": ["name"]},
                handler=prompt_handler,
                read_only=True, parallel_safe=True,
                timeout=float(timeouts.get(server, 120.0)),
                category="mcp",
            ))

    def _register_subagent(self, reg: ToolRegistry) -> None:
        async def spawn(ctx: ToolContext, task: str, allowed_tools: list[str] | None = None,
                        max_iterations: int = 18, isolate: bool = False,
                        keep_worktree: bool = True, review_changes: bool = False,
                        repair_attempts: int = 0, adopt: bool = False,
                        acceptance_criteria: list[str] | None = None,
                        mcp_servers: list[str] | None = None) -> ToolResult:
            import copy

            try:
                criteria = delegated_criteria(acceptance_criteria)
            except ValueError as exc:
                return ToolResult(str(exc), is_error=True)
            configured = [s.name for s in (getattr(self.cfg, "mcp_servers", None) or [])]
            if mcp_servers is not None:
                unknown = [n for n in mcp_servers if n not in configured]
                if unknown:
                    return ToolResult(
                        f"Unknown MCP server(s): {', '.join(unknown)}. Configured: {', '.join(configured) or 'none'}.",
                        is_error=True)
                self.events.emit("subagent_mcp_scope", servers=list(mcp_servers))

            child_cfg = self.cfg
            worktree: Path | None = None
            branch: str | None = None
            repo_root: Path | None = None
            base_sha: str | None = None
            if isolate:
                from .worktree import create_worktree
                try:
                    worktree, branch, repo_root = await create_worktree(
                        Path(self.cfg.workspace), task[:40], Path(self.cfg.data_dir))
                    from .worktree import _git as _wt_git
                    base_sha = await _wt_git(worktree, "rev-parse", "HEAD")
                except Exception as exc:  # noqa: BLE001
                    return ToolResult(f"Could not isolate subagent: {exc}", is_error=True)
                child_cfg = copy.copy(self.cfg)
                child_cfg.workspace = worktree
                self.events.emit("worktree_created", path=str(worktree), branch=branch)
            async def run_child(prompt: str, extra_tokens: list[int] | None = None) -> Any:
                child = Agent(child_cfg, llm=self._llm, memory=self.memory, events=self.events,
                              approvals=self.approvals, max_iterations=min(max_iterations, 40),
                              depth=self.depth + 1,
                              allow_tools=set(allowed_tools) if allowed_tools else None,
                              criteria=criteria, mcp_servers=list(mcp_servers) if mcp_servers is not None else None)
                child.session = Session.create(self.cfg, self.memory,
                                               session_id=f"{self.session.id if self.session else 's'}-sub-"
                                                          f"{uuid.uuid4().hex[:4]}")
                self.events.emit("subagent_start", task=prompt[:200], depth=self.depth + 1,
                                 worktree=str(worktree) if worktree else None)
                try:
                    out = await child.run(prompt)
                finally:
                    await child.close()
                self.events.emit("subagent_end", stop=out.stop_reason, tokens=out.usage.total_tokens)
                if extra_tokens is not None:
                    extra_tokens.append(out.usage.total_tokens)
                return out

            child_task = task
            if worktree is not None:
                child_task = (
                    f"You are working in an isolated git worktree at {worktree}. Your workspace root IS that "
                    "directory: use paths relative to it, and do not touch the parent checkout. "
                    "Commit or leave your edits in place; the parent decides whether to adopt this branch.\n\n"
                    + task)
            result = await run_child(child_task)
            total_tokens = result.usage.total_tokens
            self.events.emit("subagent_end", stop=result.stop_reason, tokens=result.usage.total_tokens)
            body = (f"Subagent finished ({result.brief()}).\n"
                    f"Files touched: {', '.join(result.files) or 'none'}\n")
            meta: dict[str, Any] = {"session": result.session_id, "iterations": result.iterations}
            if worktree is not None and branch is not None and repo_root is not None:
                from .worktree import changed_files, remove_worktree
                files = await changed_files(worktree, repo_root, branch)
                meta.update({"worktree": str(worktree), "branch": branch, "repo": str(repo_root),
                             "changed_files": files})
                body += (f"WORKTREE ISOLATED: branch {branch} at {worktree}\n"
                         f"Changed files: {', '.join(files) or 'none'}\n"
                         f"The parent workspace was NOT modified. To adopt: review the diff, then "
                         f"`git -C {repo_root} merge {branch}` (or cherry-pick).\n")
                if review_changes and files:
                    review = await self._review_worktree_diff(worktree, files, task, base_sha, criteria_block=criteria)
                    rounds = 0
                    max_rounds = max(0, min(3, int(repair_attempts or 0)))
                    while not review["pass"] and rounds < max_rounds:
                        rounds += 1
                        fix_prompt = (
                            f"{child_task}\n\nAn independent reviewer audited the changes you already made in this "
                            f"working tree and found blocking issues. Fix them now in place; do not revert "
                            f"unrelated work and do not modify tests.\n\nREVIEW:\n{review['text'][:4000]}")
                        self.events.emit("subagent_repair", round=rounds)
                        repair = await run_child(fix_prompt)
                        total_tokens += repair.usage.total_tokens
                        files = await changed_files(worktree, repo_root, branch)
                        review = await self._review_worktree_diff(worktree, files, task, base_sha, criteria_block=criteria)
                    meta.update({"review_verdict": review["verdict"], "review_pass": review["pass"],
                                 "review": review["text"][:6000], "reviewer_session": review["session"],
                                 "repair_rounds": rounds, "changed_files": files,
                                 "subagent_tokens": total_tokens})
                    body += (f"INDEPENDENT DIFF REVIEW: {review['verdict']} ({review['tokens']} tokens"
                             + (f", after {rounds} repair round(s)" if rounds else "") + ")\n"
                             f"{review['text'][:2500]}\n"
                             + ("Adoption is recommended after the fixes above.\n" if not review["pass"]
                                else "No blocking defects found; the branch is ready to adopt.\n"))
                if adopt:
                    review_ok = (not review_changes) or bool(meta.get("review_pass"))
                    if not review_ok:
                        body += ("ADOPTION SKIPPED: the reviewer still reports blocking defects after the repair "
                                 "rounds; the branch is left for a human/parent decision.\n")
                    else:
                        from .worktree import adopt_worktree
                        try:
                            info = await adopt_worktree(worktree, branch, repo_root)
                            meta.update({"adopted": True, **info})
                            body += (f"ADOPTED: merged {branch} into the parent checkout "
                                     f"({info['parent_before']} → {info['parent_after']}"
                                     + (", including the child's uncommitted work"
                                        if info["committed_child_work"] else "") + ").\n")
                            self.events.emit("worktree_adopted", branch=branch, files=len(files))
                        except Exception as exc:  # noqa: BLE001
                            meta.update({"adopted": False, "adopt_error": str(exc)[:500]})
                            body += f"ADOPTION FAILED: {exc}\nThe branch {branch} is intact.\n"
                            if not keep_worktree:
                                await remove_worktree(repo_root, worktree, branch)
                                body += "Worktree and branch were removed (keep_worktree=false).\n"
                elif not keep_worktree:
                    await remove_worktree(repo_root, worktree, branch)
                    body += "Worktree and branch were removed (keep_worktree=false).\n"
            body += f"\nRESULT:\n{result.output}"
            return ToolResult(body, metadata=meta)

        reg.add(
            "spawn_subagent",
            "Delegate a focused, context-heavy subtask to a fresh agent with an isolated context window. "
            "Give it a complete, self-contained brief; it cannot see this conversation. It returns a compact "
            "result and the files it touched. Use for parallel research, independent verification, or large "
            "file investigations. Do critical-path work yourself.",
            {"type": "object", "properties": {
                "task": {"type": "string", "description": "Self-contained brief with goal, constraints, and expected output."},
                "acceptance_criteria": {"type": "array", "minItems": 1, "maxItems": 8,
                                        "items": {"type": "string", "minLength": 1, "maxLength": 256},
                                        "description": "Optional explicit requirements retained through child "
                                                       "compaction, handoff and review. No secrets. 1200 serialized characters."},
                "allowed_tools": {"type": "array", "items": {"type": "string"},
                                  "description": "Optional allowlist, e.g. ['web_search','fetch_url','write_file']."},
                "mcp_servers": {"type": "array", "items": {"type": "string"},
                                "description": "MCP servers the child may start (by configured name). Omit for none; "
                                               "mutating MCP tools still require approval."},
                "max_iterations": {"type": "integer", "default": 18},
                "isolate": {"type": "boolean",
                            "description": "Run in a fresh git worktree + branch so the parent tree is untouched."},
                "keep_worktree": {"type": "boolean",
                                  "description": "Keep the worktree/branch after the run (default true)."},
                "review_changes": {"type": "boolean",
                                   "description": "With isolate=true, run an independent read-only review of the "
                                                  "diff before you consider merging it (default false)."},
                "repair_attempts": {"type": "integer", "default": 0,
                                    "description": "With review_changes=true, let the child fix reviewer findings "
                                                   "in place and re-review, up to 3 rounds."},
                "adopt": {"type": "boolean", "default": False,
                          "description": "Merge the child's branch into the parent checkout once review passes, so "
                                         "the work is live without a manual git merge. Refused on conflict."}},
             "required": ["task"]},
            spawn, read_only=False, timeout=1800, max_output=30_000,
        )

    def _reviewer_cfg(self, workspace: Path | None = None):
        """Config for a read-only reviewer child.

        Under ``--router review`` the reviewer runs on the cheap model: reviewing a saved diff against a
        fixed rubric is inspection, not generation, and the parent still makes the merge decision.
        Worktree reviewers always read from the worktree being evaluated.
        """
        import copy

        model = None if "reviewer" in self.cfg.roles else self.router.review_model
        if not model and workspace is None:
            return self.cfg
        cfg = copy.copy(self.cfg)
        if model:
            cfg.provider = copy.copy(cfg.provider)
            cfg.provider.model = model
        if workspace is not None:
            cfg.workspace = workspace
        return cfg

    async def _review_worktree_diff(self, worktree: Path, files: list[str], task: str,
                                    base_sha: str | None = None,
                                    max_iterations: int = 5, *, criteria_block: str = "") -> dict[str, Any]:
        """Review a child's diff before the parent adopts it (generator/evaluator split applied to merges).

        The reviewer runs read-only inside the worktree, so it sees the real files, and receives the diff
        inline. A FAIL keeps the branch and tells the parent exactly what to fix before merging.
        """
        import copy

        from .worktree import _git

        # Diff against the fork point, not HEAD: children often `git commit` their work, and both
        # committed and uncommitted changes must be visible to the reviewer.
        tracked = ""
        for spec in ([f"{base_sha}..HEAD"] if base_sha else []) + ["HEAD"]:
            try:
                part = await _git(worktree, "diff", spec, "--", *files)
            except Exception:
                part = ""
            if part and part not in tracked:
                tracked += ("\n" if tracked else "") + f"# diff {spec}\n" + part
        diff = tracked
        try:
            untracked = await _git(worktree, "ls-files", "--others", "--exclude-standard")
        except Exception:
            untracked = ""
        diff = (diff + (f"\nNEW FILES: {untracked}" if untracked else ""))[:60_000]
        criteria = (
            f"The subagent was asked to: {task[:2048]}\n"
            "Judge the diff against these checks:\n"
            "1. It implements the requested change and nothing unrelated (no drive-by edits).\n"
            "2. It does not delete or weaken tests, and behavior changes come with test updates.\n"
            "3. It contains no secrets, credentials, debug prints, or leftover TODOs.\n"
            "4. It does not introduce an obviously broken path (syntax/logic) visible from the files.\n"
            "5. File scope matches the stated task.")
        child_cfg = self._reviewer_cfg(worktree)
        readonly = {"read_file", "list_dir", "grep_files", "glob_files"}
        brief = (
            "You are an independent code reviewer deciding whether a branch may be merged.\n\n"
            f"ACCEPTANCE CRITERIA:\n{criteria}\n\n"
            f"CHANGED FILES: {', '.join(files)}\n\n"
            f"DIFF:\n```diff\n{diff or '(empty diff)'}\n```\n\n"
            "You may read files for context with read_file/list_dir/grep_files; do not attempt writes.\n"
            "Start your reply with exactly one line: 'VERDICT: PASS' or 'VERDICT: FAIL', then list concrete "
            "defects with file:line and the minimum fixes needed.")
        if child_cfg.provider is not self.cfg.provider:
            self.router.review_calls += 1
            self.events.emit("model_route", model=child_cfg.provider.model,
                             reason="worktree reviewer on cheap model")
        child = Agent(child_cfg, llm=None if child_cfg.provider is not self.cfg.provider else self._llm,
                      memory=self.memory, events=self.events,
                      approvals=self.approvals, max_iterations=max_iterations, depth=self.depth + 1,
                      allow_tools=readonly, role="reviewer", criteria=criteria_block)
        child.session = Session.create(self.cfg, self.memory,
                                       session_id=f"{self.session.id if self.session else 's'}-wtrev-"
                                                  f"{uuid.uuid4().hex[:4]}")
        try:
            result = await child.run(brief)
        finally:
            await child.close()
        text = result.output or ""
        verdict = "PASS" if worktree_review_passed(text, result.stop_reason) else "FAIL"
        self.events.emit("worktree_review_end", verdict=verdict, files=len(files),
                         tokens=result.usage.total_tokens)
        return {"verdict": verdict, "pass": verdict == "PASS", "text": text,
                "tokens": result.usage.total_tokens, "session": result.session_id}

    def _register_review(self, reg: ToolRegistry) -> None:
        async def review(ctx: ToolContext, criteria: str, paths: list[str] | None = None,
                         max_iterations: int = 6) -> ToolResult:
            return await self._run_review(criteria, paths, max_iterations=max_iterations)

        reg.add(
            "review_work",
            "Have an independent evaluator agent audit the current deliverable against explicit acceptance "
            "criteria before you finish. Read-only, skeptical, and separate from the producing context. "
            "Use for slide decks, reports, code changes, and any high-stakes artifact.",
            {"type": "object", "properties": {
                "criteria": {"type": "string", "description": "Explicit, checkable acceptance criteria."},
                "paths": {"type": "array", "items": {"type": "string"},
                          "description": "Files/artifacts to inspect."},
                "max_iterations": {"type": "integer", "default": 6}},
             "required": ["criteria"]},
            review, read_only=False, timeout=1200, max_output=30_000,
        )

    async def _run_review(self, criteria: str, paths: list[str] | None = None,
                          max_iterations: int = 6) -> ToolResult:
        readonly = {n for n, t in (self.registry.tools if self.registry else {}).items()
                    if getattr(t, "read_only", False) and n not in ("spawn_subagent",)}
        target = ", ".join(paths or []) or "the workspace artifacts named in the criteria"
        available = ", ".join(sorted(readonly))
        brief = (
            "You are an independent evaluator. A producer agent has completed work; audit it rigorously.\n\n"
            f"ACCEPTANCE CRITERIA:\n{criteria}\n\n"
            f"ARTIFACTS TO INSPECT: {target}\n\n"
            f"AVAILABLE TOOLS (the only permitted tools): {available}.\n"
            "Do not modify anything. Do not trust claims — verify against the actual artifacts.\n"
            "Guidance: use read_document for .docx/.pptx/.pdf/.xlsx (never cat or read_file a binary Office "
            "file); use read_file for text/code; use list_dir/grep_files for structure. bash, run_code and "
            "write tools are NOT available here, so do not attempt them. Inspect only the artifacts named "
            "above; do not glob or search the rest of the workspace.\n\n"
            "Report concisely: (1) verdict PASS/FAIL, (2) per-criterion score 0-10 with evidence, "
            "(3) concrete defects with a precise location, (4) the minimum set of fixes required. "
            "One inspection pass is enough unless a criterion requires a second artifact. "
            "Be specific and skeptical; do not pad with praise.")
        review_cfg = self._reviewer_cfg(None)
        if review_cfg is not self.cfg:
            self.router.review_calls += 1
            self.events.emit("model_route", model=review_cfg.provider.model, reason="reviewer on cheap model")
        child = Agent(review_cfg, llm=None if review_cfg is not self.cfg else self._llm,
                      memory=self.memory, events=self.events,
                      approvals=self.approvals, max_iterations=max_iterations, depth=self.depth + 1,
                      allow_tools=readonly or None, role="reviewer")
        child.session = Session.create(self.cfg, self.memory,
                                       session_id=f"{self.session.id if self.session else 's'}-rev-"
                                                  f"{uuid.uuid4().hex[:4]}")
        try:
            result = await child.run(brief)
        finally:
            await child.close()
        self.events.emit("review_end", verdict=result.output[:300])
        return ToolResult(f"INDEPENDENT REVIEW ({result.brief()}):\n\n{result.output}",
                          metadata={"reviewer_session": result.session_id})

    def _review_risk(self) -> tuple[int, list[str]]:
        """Heuristic risk score for auto-review: artifact type dominates, then volume and loop length."""
        files = list(self.session.files_touched if self.session else [])
        docs = [f for f in files if Path(f).suffix.lower() in (".docx", ".pptx", ".xlsx", ".pdf")]
        code = [f for f in files if Path(f).suffix.lower() in (".py", ".js", ".ts", ".go", ".rs", ".java", ".sh")]
        score, reasons = 0, []
        if docs:
            score += min(8, 4 * len(docs))
            reasons.append(f"{len(docs)} document artifact(s)")
        if code:
            score += min(4, 2 * len(code))
            reasons.append(f"{len(code)} code file(s)")
        if self.iterations >= 15:
            score += 2
            reasons.append(f"{self.iterations} iterations")
        return score, reasons

    async def _maybe_auto_review(self) -> dict[str, Any] | None:
        policy = str(getattr(self.cfg, "review_policy", "manual")).lower()
        if policy not in ("adaptive", "always") or self.depth != 0:
            return None
        if any(m.role == "tool" and m.name == "review_work" for m in self.messages):
            return None
        score, reasons = self._review_risk()
        if not reasons:
            return None
        threshold = int(getattr(self.cfg, "review_risk_threshold", 4))
        if policy == "adaptive" and score < threshold:
            return None
        files = [f for f in (self.session.files_touched if self.session else [])
                 if Path(f).suffix.lower() in (".docx", ".pptx", ".xlsx", ".pdf", ".py", ".js", ".ts",
                                               ".go", ".rs", ".java", ".sh")][:8]
        goal = str((self.session.meta.get("goal") if self.session else "") or "")[:1200]
        criteria = (f"The user asked: {goal}\n\n"
                    "Each named artifact exists, opens, and is non-empty; its content satisfies exactly this "
                    "request and the requested format; no placeholders or internal contradictions. Do not "
                    "require sections, sources, or metadata that the request did not ask for.")
        self.events.emit("auto_review_start", score=score, reasons=reasons)
        result = await self._run_review(criteria, files, max_iterations=4)
        self.events.emit("auto_review_end", score=score)
        return {"score": score, "reasons": reasons, "policy": policy,
                "verdict": result.content[:2000], "reviewer_session": result.metadata.get("reviewer_session")}

    def _register_daemon_tools(self, reg: ToolRegistry) -> None:
        async def notify(ctx: ToolContext, message: str, channel: str = "user") -> ToolResult:
            q = ctx.extra.get("daemon_queue")
            gid = ctx.extra.get("goal_id")
            if q is None:
                return ToolResult("(notify) " + message)
            oid = q.send(gid, message, channel)
            return ToolResult(f"Queued notification {oid} to {channel}.", metadata={"outbox_id": oid})

        async def schedule_followup(ctx: ToolContext, task: str, delay_seconds: int = 3600) -> ToolResult:
            q = ctx.extra.get("daemon_queue")
            if q is None:
                return ToolResult("Follow-up timers are only available in always-on mode.", is_error=True)
            name = f"followup_{uuid.uuid4().hex[:8]}"
            q.add_trigger(name, "once", {"seconds": max(60, int(delay_seconds))}, task)
            return ToolResult(f"Scheduled follow-up '{name}' in {delay_seconds}s: {task[:120]}",
                              metadata={"trigger": name})

        if self.extra.get("durable_delegation"):
            async def invalid_delegation(ctx: ToolContext, **kwargs: Any) -> ToolResult:
                return ToolResult("Send delegate_goals alone with 1–4 distinct nonempty tasks of at most "
                                  "4000 characters each and no active background jobs.", is_error=True)

            reg.add("delegate_goals",
                    "Once per daemon goal, submit independent tasks as durable children. Call alone. "
                    "Waits for all results in input order. Children share the workspace and have separate "
                    "budgets. Do not assign overlapping writes or repeat effects after interruption.",
                    {"type": "object", "properties": {"tasks": {"type": "array", "minItems": 1,
                     "maxItems": 4, "items": {"type": "string", "maxLength": 4000}}},
                     "required": ["tasks"], "additionalProperties": False},
                    invalid_delegation, category="delegation")

        reg.add("notify",
                "Send a progress update or result to the user's outbox (always-on mode). Keep messages short; "
                "prefer one message per meaningful milestone over a stream of noise.",
                {"type": "object", "properties": {"message": {"type": "string"},
                                                  "channel": {"type": "string", "default": "user"}},
                 "required": ["message"]},
                notify, read_only=False)
        if self.cfg.specialist:
            return  # Timers currently create unscoped goals.
        reg.add("schedule_followup",
                "Set a one-shot timer that wakes you later with a task (e.g. check whether a deployment "
                "finished). Always-on mode only.",
                {"type": "object", "properties": {"task": {"type": "string"},
                                                  "delay_seconds": {"type": "integer", "default": 3600}},
                 "required": ["task"]},
                schedule_followup, read_only=False)

    # ----------------------------------------------------------------- state
    def _state_summary(self) -> str:
        parts = []
        if self.session and self.session.plan:
            parts.append("PLAN:\n" + "\n".join(f"- [{s.get('status')}] {s.get('step')}" for s in self.session.plan))
        if self.session and self.session.files_touched:
            parts.append("FILES TOUCHED:\n" + "\n".join(f"- {f}" for f in self.session.files_touched[-40:]))
        return "\n\n".join(parts)

    async def _build_context(self, task: str) -> list[Message]:
        assert self.memory is not None
        available_tools = ({schema["function"]["name"] for schema in self.registry.schemas()}
                           if self.registry is not None else self.allow_tools)
        notes_as_index = self.registry is not None and "read_memory_note" in (available_tools or ())
        memory_block = self.memory.inject_block(budget_chars=getattr(self.cfg, "memory_inject_chars", 6000),
                                                query=task, notes_as_index=notes_as_index)
        recalled = ""
        try:
            hits = await self.memory.retrieve(task, k=6, include_files=False)
            if hits:
                recalled = "\n".join(h.text[:400] for h in hits)
        except Exception:
            pass
        skill_index = skills.skill_index(self.tool_ctx) if self.tool_ctx else ""
        system = build_system_prompt(self.cfg, memory_block=memory_block, skill_index=skill_index,
                                     plan=self.session.plan if self.session else None,
                                     recalled=recalled, depth=self.depth, available_tools=available_tools)
        return [Message(role="system", content=system)]

    # ------------------------------------------------------------------ run
    async def run(self, task: str, session: Session | None = None,
                  continue_conversation: bool = False, stream: bool | None = None,
                  *, checkpoint: CheckpointFn | None = None, prepare_tools: PrepareToolsFn | None = None,
                  restore: dict[str, Any] | None = None) -> RunResult:
        await self._ensure_clients()
        assert self.memory is not None
        self.budget.check()

        if session is not None:
            self.session = session
            if checkpoint is not None:
                self.session.memory = self.memory
        elif self.session is None:
            self.session = Session.create(self.cfg, self.memory)
        if self.cfg.specialist:
            if self.session.path.parent.resolve() != self.cfg.session_dir.resolve():
                raise ValueError("Session does not belong to this specialist")
            self.session.memory = self.memory
        self.session.meta["goal"] = task

        self.tool_ctx = ToolContext(cfg=self.cfg, memory=self.memory, session=self.session,
                                    events=self.events, approvals=self.approvals, depth=self.depth,
                                    extra=dict(self.extra, plan_mode=bool(getattr(self.cfg, "plan_mode", False))))
        if getattr(self.session, "plan_approved", False):
            self.tool_ctx.extra["plan_approved"] = True
        self.tool_ctx.extra.setdefault("llm", self._llm)
        self.registry = self._build_registry()
        if self.role == "engineer" and self.allow_tools and all(
            name in self.registry.tools and self.registry.tools[name].read_only for name in self.allow_tools
        ):
            self.role = "researcher"
        role_kwargs = {}
        if self.cfg.roles or any(p.rpm or p.tpm for p in (self.cfg.provider, *self.cfg.providers.values())):
            role_kwargs = {"role": self.role, "route_events": self.events}
        schemas = self.registry.schemas()
        if self.ctxmgr is None:
            self.ctxmgr = ContextManager(self.cfg, llm=self._llm, events=self.events)
        self.ctxmgr.tool_tokens = estimate_tools(schemas)
        self.ctxmgr.criteria = self.criteria

        restored = restore or {}
        if restore is not None:
            self.ctxmgr.reset_usage()
            self.messages = restored["messages"]
            self.session.files_touched = restored["files"]
            self.session.record("run_resume")
        else:
            if not self.messages or not continue_conversation:
                self.ctxmgr.reset_usage()
                self.messages = await self._build_context(task)
            user_msg = Message(role="user", content=self.criteria + "\n\n" + task if self.criteria else task)
            self.messages.append(user_msg)
            self.session.log_message(user_msg)
            self.session.record("run_start", task=task, depth=self.depth)
        if self._session_unsub is not None:
            self._session_unsub()
        self._session_unsub = self.events.subscribe(self._mirror_event)

        use_stream = stream if stream is not None else (self.on_delta is not None)
        start_usage = Usage(prompt_tokens=self.last_usage.prompt_tokens,
                            completion_tokens=self.last_usage.completion_tokens,
                            total_tokens=self.last_usage.total_tokens,
                            cached_tokens=self.last_usage.cached_tokens,
                            reasoning_tokens=self.last_usage.reasoning_tokens)
        iterations = restored.get("iterations", 0)
        self.iterations = iterations if restore is not None else self.iterations
        self._wrote = restored.get("wrote", False)
        if restore is not None:
            self._no_progress = restored["no_progress"]
            self._nudges = restored["nudges"]
            self._sig_counts = restored["sig_counts"]
            self._seen_reads = set(restored["seen_reads"])
            self._seen_outputs = set(restored["seen_outputs"])
        self._turn_signal = TurnSignal()
        self._task_writes = self.router.intent_is_mutating(task)
        stop_reason = "final"
        final_text = ""
        empty_retries = restored.get("empty_retries", 0)
        coverage_nudges = restored.get("coverage_nudges", 0)
        run_start = time.time() - restored.get("elapsed", 0.0)
        run_tokens = restored.get("run_tokens", 0)
        run_cost = restored.get("run_cost", 0.0)
        tool_calls = restored.get("tool_calls", 0)
        last_turn_usage = Usage()
        last_content = restored.get("last_content", "")
        last_tool_result = restored.get("last_tool_result")
        no_progress_limit = max(2, int(getattr(self.cfg, "no_progress_limit", 10) or 10))

        def background_active() -> bool:
            background = self.tool_ctx.extra.get("background")
            return background is not None and any(j.status == "running" for j in background.jobs.values())

        def snapshot() -> dict[str, Any]:
            return {
                "messages": self.messages, "files": self.session.files_touched, "iterations": iterations,
                "wrote": self._wrote, "no_progress": self._no_progress, "nudges": self._nudges,
                "sig_counts": self._sig_counts, "seen_reads": sorted(self._seen_reads),
                "seen_outputs": sorted(self._seen_outputs), "empty_retries": empty_retries,
                "coverage_nudges": coverage_nudges, "elapsed": time.time() - run_start,
                "run_tokens": run_tokens, "run_cost": run_cost, "tool_calls": tool_calls,
                "last_content": last_content, "last_tool_result": last_tool_result,
            }
        def save_boundary(*, start_tools: bool = False) -> str | None:
            if checkpoint is None:
                return None
            return checkpoint(None if start_tools else snapshot(), background_active())

        def over_limit() -> str | None:
            if self.run_limits["max_wall"] and (time.time() - run_start) > self.run_limits["max_wall"]:
                return "wall clock budget"
            if self.run_limits["max_tokens"] and run_tokens >= self.run_limits["max_tokens"]:
                return "run token budget"
            if self.run_limits["max_tool_calls"] and tool_calls >= self.run_limits["max_tool_calls"]:
                return "run tool-call budget"
            if self.run_limits["max_cost_usd"] and run_cost >= self.run_limits["max_cost_usd"]:
                return "run cost budget"
            return None

        batch_id = restored.get("tool_batch_id")
        while batch_id or iterations < self.max_iterations:
            if batch_id:
                assistant = self.messages[-1]
            else:
                if stopped := save_boundary():
                    stop_reason = stopped
                    break
                if restore is not None and self._no_progress >= no_progress_limit:
                    stop_reason = "no_progress"
                    self.events.emit("loop_stop", reason="no_progress")
                    break
                iterations += 1
                self.iterations += 1
                try:
                    self.budget.check()
                except BudgetExceeded:
                    stop_reason = "budget"
                    break
                hit = over_limit()
                if hit:
                    stop_reason = "budget"
                    final_text = f"(stopped: {hit} reached) " + (last_content[:2000] or "")
                    self.events.emit("run_budget", reason=hit, tokens=run_tokens, tool_calls=tool_calls,
                                     cost_usd=round(run_cost, 6))
                    break

                self.messages = await self.ctxmgr.manage(self.messages, state_summary=self._state_summary())
                self._turn_signal.turn = iterations
                self._turn_signal.wrote = self._wrote
                self._turn_signal.task_writes = self._task_writes
                cap = self.run_limits["max_cost_usd"]
                if cap and self.router._usable_cheap:
                    remaining = cap - run_cost
                    est_strong = self.budget.cost(last_turn_usage, self.router.strong)
                    est_cheap = self.budget.cost(last_turn_usage, self.router.cheap)
                    self._turn_signal.force_cheap = (remaining > 0 and est_strong > remaining
                                                     and est_cheap <= remaining)
                routed_model = None if self.role in self.cfg.roles else self.router.choose(self._turn_signal)
                extra_kwargs = {"model": routed_model} if routed_model else {}
                extra_kwargs.update(role_kwargs)
                if routed_model:
                    self.events.emit("model_route", model=routed_model, reason=self.router.reason(self._turn_signal))
                delivered_delta = False

                async def forward_delta(delta: StreamDelta) -> None:
                    nonlocal delivered_delta
                    delivered_delta = True
                    assert self.on_delta is not None
                    result = self.on_delta(delta)
                    if result is not None:
                        await result

                for attempt in range(2):
                    try:
                        if use_stream:
                            resp = await self.llm.collect_stream(
                                self.messages, schemas, on_delta=forward_delta if self.on_delta else None,
                                **extra_kwargs)
                        else:
                            resp = await self.llm.chat(self.messages, schemas, **extra_kwargs)
                        break
                    except LLMError as exc:
                        if not attempt and exc.context_overflow and not delivered_delta and not over_limit():
                            recovered = await self.ctxmgr.recover_overflow(self.messages)
                            if recovered is not self.messages and not over_limit():
                                self.messages = recovered
                                continue
                        stop_reason = "error"
                        final_text = f"LLM error: {exc}"
                        self.events.emit("error", message=str(exc)[:500])
                        break
                if stop_reason == "error":
                    break

                self.last_usage.add(resp.usage)
                self.budget.add(resp.usage, model=resp.model)
                run_tokens += resp.usage.total_tokens
                run_cost += self.budget.cost(resp.usage, resp.model)
                last_turn_usage = resp.usage
                attempt = self.session.add_usage(resp.usage, resp.model, getattr(resp, "provider_label", ""))
                if self.ctxmgr:
                    self.ctxmgr.observe_usage(resp.usage.prompt_tokens, len(self.messages))
                self.events.emit("usage", **resp.usage.as_dict(), model=resp.model, usage_id=attempt)

                assistant = resp.message
                if assistant.content:
                    last_content = assistant.content
                self.messages.append(assistant)
                self.session.log_message(assistant)
                self.events.emit("assistant", content=assistant.content or "",
                                 reasoning=assistant.reasoning or "",
                                 tool_calls=[{"name": t.name, "arguments": t.arguments} for t in assistant.tool_calls])

                if not assistant.tool_calls:
                    gate = self._coverage_reminder()
                    if gate and coverage_nudges < 2:
                        coverage_nudges += 1
                        self.session.record("coverage_gate", uncovered=gate.splitlines()[-1])
                        self.events.emit("coverage_gate", attempt=coverage_nudges)
                        self.messages.append(Message(role="user", content=gate))
                        continue
                    final_text = (assistant.content or "").strip()
                    if not final_text and resp.finish_reason == "length" and empty_retries < 2:
                        empty_retries += 1
                        self.messages.append(Message(role="user", content=(
                            "Your previous response was cut off before any content. Continue from exactly where you "
                            "left off. Do not restart the task.")))
                        continue
                    break

            approval_decisions = None
            if prepare_tools is not None:
                batch_id = batch_id or uuid.uuid4().hex
                assert self.registry is not None
                prepared = await prepare_tools(batch_id, snapshot(), background_active(), self.registry)
                if isinstance(prepared, str):
                    stop_reason = prepared
                    break
                approval_decisions = prepared
            if stopped := save_boundary(start_tools=True):
                stop_reason = stopped
                break
            batch_id = None
            tool_calls += len(assistant.tool_calls)
            if approval_decisions:
                results = await self._execute_tool_calls(assistant.tool_calls, approval_decisions)
            else:
                results = await self._execute_tool_calls(assistant.tool_calls)
            if results:
                last_call, last_result = results[-1]
                last_tool_result = {"name": last_call.name, "ok": not last_result.is_error}
                self._turn_signal.last_tool = last_call.name
                self._turn_signal.last_tool_error = any(res.is_error for _, res in results)
                self._turn_signal.tool_calls += len(results)
                for tc, _res in results:
                    tool = self.registry.tools.get(tc.name) if self.registry else None
                    if tool is not None and not tool.read_only:
                        self._wrote = True
            images: list[str] = []
            for tc, res in results:
                tool_msg = Message(role="tool", content=res.content, tool_call_id=tc.id,
                                   name=tc.name,
                                   tool_error=None if res.metadata.get("duplicate") else res.is_error)
                self.messages.append(tool_msg)
                if res.metadata.get("image"):
                    images.append(res.metadata["image"])
                self.session.log_tool(tc.name, tc.args(), res.content, res.is_error,
                                      duration_s=res.metadata.get("duration_s"))
                for key in ("path", "screenshot", "spool"):
                    if res.metadata.get(key) and tc.name not in ("recall",):
                        self.session.touch_file(str(res.metadata[key]))
                if tc.name in ("write_file", "edit_file", "create_document", "apply_patch"):
                    p = tc.args().get("path")
                    if p:
                        self.session.touch_file(str(self.tool_ctx.resolve(p)))
            if images:
                self.messages.append(Message(role="user", images=images,
                                             content="Screenshot(s) from the last computer action."))

            mutating_progress = any(tc.name in PROGRESS_TOOLS and not res.is_error for tc, res in results)
            external_progress = any(
                tc.name in EXTERNAL_INFO_TOOLS and not res.is_error and not res.metadata.get("duplicate")
                for tc, res in results)
            read_progress = any(res.metadata.get("novel_read") for _tc, res in results)
            # A shell/code probe that returns output we have not seen before is new information,
            # i.e. real progress for an exploratory workload (SWE-bench-style grep/read loops).
            # Identical repeated output is not progress, so verify-only loops still stop.
            output_progress = False
            for tc, res in results:
                if tc.name in ("bash", "run_code") and not res.is_error and res.content:
                    digest = hashlib.sha1((tc.name + "|" + res.content[:4000]).encode()).hexdigest()
                    if digest not in self._seen_outputs:
                        self._seen_outputs.add(digest)
                        output_progress = True
            if mutating_progress or external_progress or read_progress or output_progress:
                self._no_progress = 0
            if mutating_progress:
                self._sig_counts.clear()
                self._seen_reads.clear()  # after an edit, re-reading a file is legitimate verification
            if not (mutating_progress or external_progress or read_progress or output_progress):
                self._no_progress += 1
                nudge_at = {max(2, int(no_progress_limit * 0.4)), max(3, int(no_progress_limit * 0.7))}
                if self._no_progress in nudge_at and self._nudges < 2:
                    self._nudges += 1
                    self.messages.append(Message(role="user", content=LOOP_NUDGE))
                    self.events.emit("loop_nudge", reason="no_progress", count=self._no_progress)
            stalled = self._no_progress >= no_progress_limit
            if (stalled or iterations == self.max_iterations) and (stopped := save_boundary()):
                stop_reason = stopped
                break
            if stalled:
                stop_reason = "no_progress"
                self.events.emit("loop_stop", reason="no_progress")
                break
        else:
            stop_reason = "max_iterations"

        if not final_text and stop_reason in ("max_iterations", "no_progress"):
            try:
                self.messages.append(Message(role="user", content=(
                    "You reached the step limit. Do not call tools. Report concisely: what is complete, what is "
                    "verified, what remains, and exact next steps for the user.")))
                resp = await self.llm.chat(self.messages, None, **role_kwargs)
                self.last_usage.add(resp.usage)
                self.budget.add(resp.usage, model=resp.model)
                run_cost += self.budget.cost(resp.usage, resp.model)
                attempt = self.session.add_usage(resp.usage, resp.model, getattr(resp, "provider_label", ""))
                self.events.emit("usage", **resp.usage.as_dict(), model=resp.model, usage_id=attempt)
                final_text = (resp.message.content or "").strip()
            except Exception:
                final_text = "(stopped at step limit; no summary available)"

        suspended = stop_reason in ("paused", "lease_lost", "awaiting_approval", "waiting_children", "awaiting_answer", "interrupted")
        review_meta = None if suspended else await self._maybe_auto_review()
        if review_meta is not None:
            final_text = (final_text + "\n\n---\nAUTO-REVIEW (risk=%d, %s):\n%s" %
                          (review_meta["score"], ", ".join(review_meta["reasons"]),
                           review_meta["verdict"]))
            self.session.record("auto_review", score=review_meta["score"], reasons=review_meta["reasons"])

        usage = Usage(
            prompt_tokens=self.last_usage.prompt_tokens - start_usage.prompt_tokens,
            completion_tokens=self.last_usage.completion_tokens - start_usage.completion_tokens,
            total_tokens=self.last_usage.total_tokens - start_usage.total_tokens,
            cached_tokens=self.last_usage.cached_tokens - start_usage.cached_tokens,
            reasoning_tokens=self.last_usage.reasoning_tokens - start_usage.reasoning_tokens,
        )
        if final_text:
            self.session.record("final", content=final_text)
        self.session.record("run_end", stop_reason=stop_reason, iterations=iterations)
        self.events.emit("run_end", stop_reason=stop_reason, iterations=iterations,
                         tokens=usage.total_tokens, cost_usd=round(run_cost, 6), session=self.session.id)
        return RunResult(
            output=final_text or "(no final answer)", session_id=self.session.id, iterations=iterations,
            usage=usage, stop_reason=stop_reason, messages=list(self.messages),
            plan=self.session.plan, files=list(self.session.files_touched),
            compactions=self.ctxmgr.stats.compactions if self.ctxmgr else 0,
            resets=self.ctxmgr.stats.resets if self.ctxmgr else 0,
            tool_calls=tool_calls,
        )

    # ---------------------------------------------------------- tool execution
    def _mirror_event(self, ev: Any) -> None:
        """Persist lifecycle events that only exist on the bus (compaction, loop guard) to the session."""
        if self.session is None or ev.type in self._MIRRORED_SKIP:
            return
        if ev.type in self._MIRRORED_TYPES:
            try:
                self.session.record(ev.type, **ev.data)
            except Exception:
                pass

    _MIRRORED_TYPES = {"model_route", "context_compacted", "context_reset", "context_compact_disabled",
                       "context_overflow_shrunk", "loop_stop", "loop_nudge", "tool_duplicate", "error"}
    _MIRRORED_SKIP: set[str] = set()

    @staticmethod
    def _sig(tc: ToolCall) -> str:
        return tc.name + ":" + hashlib.sha1((tc.arguments or "{}").encode("utf-8")).hexdigest()

    def _coverage_reminder(self) -> str:
        """Return a nudge when an active coverage plan still has uncovered sub-questions.

        Decomposition only helps if coverage is enforced: a model that plans three sub-questions and
        then answers after one search is behaving like a single-shot retriever. The loop therefore
        refuses to accept a final answer while the plan is incomplete (bounded to two reminders so a
        stuck plan cannot loop forever).
        """
        plan = (self.tool_ctx.extra.get("research_plan") if self.tool_ctx else None)
        if plan is None or getattr(plan, "complete", True):
            return ""
        return ("Your research plan is not complete yet.\n" + plan.render() +
                "\nFetch sources for the remaining sub-questions, record them with add_source, then call "
                "mark_covered. Answer only after every sub-question is covered.")

    async def _execute_tool_calls(self, calls: list[ToolCall],
                                  decisions: dict[int, bool] | None = None) -> list[tuple[ToolCall, ToolResult]]:
        assert self.registry is not None
        blocked: dict[int, ToolResult] = {}
        todo: list[tuple[int, ToolCall]] = []
        for i, tc in enumerate(calls):
            tool = self.registry.tools.get(tc.name)
            sig = self._sig(tc)
            if tool is not None and tool.read_only and self._sig_counts.get(sig, 0) >= 2:
                blocked[i] = ToolResult(
                    "Duplicate read-only call blocked: this exact call already ran twice with no intervening "
                    "progress. Use the previous result and proceed.", metadata={"duplicate": True})
                self.events.emit("tool_duplicate", name=tc.name)
            else:
                todo.append((i, tc))
                self._sig_counts[sig] = self._sig_counts.get(sig, 0) + 1

        parallel = len(todo) > 1 and all(
            self.registry.tools.get(tc.name) and self.registry.tools[tc.name].read_only
            and self.registry.tools[tc.name].parallel_safe for _, tc in todo)
        for _, tc in todo:
            self.events.emit("tool_call", name=tc.name, args=_redact(tc.args()))

        executed: list[tuple[int, ToolCall, ToolResult]] = []
        if parallel:
            results = await asyncio.gather(*(self.registry.execute(
                tc.name, tc.arguments, approval_decision=(decisions or {}).get(i)) for i, tc in todo))
            executed = [(i, tc, res) for (i, tc), res in zip(todo, results)]
        else:
            for i, tc in todo:
                executed.append((i, tc, await self.registry.execute(
                    tc.name, tc.arguments, approval_decision=(decisions or {}).get(i))))

        out: list[tuple[ToolCall, ToolResult]] = []
        by_index = {i: res for i, _tc, res in executed}
        for i, tc in enumerate(calls):
            if i in blocked:
                out.append((tc, blocked[i]))
                continue
            res = by_index[i]
            if tc.name in READ_PATH_TOOLS and not res.is_error:
                args = tc.args()
                key = f"{tc.name}:{args.get('path') or args.get('pattern') or args.get('url') or ''}"
                if key not in self._seen_reads:
                    self._seen_reads.add(key)
                    res.metadata["novel_read"] = True
            out.append((tc, res))
        return out


async def run_once(cfg: ArgoConfig, task: str, **kwargs: Any) -> RunResult:
    async with Agent(cfg, **kwargs) as agent:
        return await agent.run(task)
