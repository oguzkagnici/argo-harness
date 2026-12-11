"""Tool definition, registry, policy enforcement, truncation and spooling."""
from __future__ import annotations

import asyncio
import inspect
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..core.events import EventBus
from ..core.security import redact_text, wrap_untrusted
from ..core.types import ItemOutput, ToolResult

Handler = Callable[..., Any]


@dataclass(slots=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Handler
    read_only: bool = False
    parallel_safe: bool = True
    timeout: float = 120.0
    max_output: int = 24_000
    category: str = "general"

    def schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }}


@dataclass
class ToolContext:
    cfg: Any
    memory: Any = None
    session: Any = None
    events: EventBus = field(default_factory=EventBus)
    approvals: Any = None          # callable(tool, args, reason) -> bool | awaitable
    depth: int = 0                 # subagent nesting depth
    extra: dict[str, Any] = field(default_factory=dict)

    def emit(self, type: str, **data: Any) -> None:
        self.events.emit(type, **data)

    @property
    def workspace(self) -> Path:
        return Path(self.cfg.workspace)

    def resolve(self, path: str, write: bool = False) -> Path:
        p = Path(path).expanduser()
        if not p.is_absolute():
            p = self.workspace / p
        try:
            resolved = p.resolve()
        except OSError:
            resolved = p
        within = _within(resolved, self.workspace)
        if write and not within and self.cfg.policy.write_outside_workspace != "auto":
            raise PermissionError(f"refusing to write outside workspace: {resolved}")
        if (not write and not within
                and str(getattr(self.cfg.policy, "read_outside_workspace", "auto")).lower() == "deny"):
            raise PermissionError(f"refusing to read outside workspace: {resolved}")
        return resolved

    def spool(self, name: str, content: str) -> Path:
        d = Path(self.cfg.spool_dir)
        d.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:60]
        p = d / f"{int(time.time())}_{uuid.uuid4().hex[:6]}_{safe}"
        p.write_text(content, encoding="utf-8", errors="replace")
        return p


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def truncate_output(ctx: ToolContext, content: str, limit: int, label: str = "output") -> tuple[str, dict[str, Any] | None]:
    if len(content) <= limit:
        return content, None
    head = content[: int(limit * 0.6)]
    tail = content[-int(limit * 0.3):]
    path = ctx.spool(label, content)
    notice = (f"\n\n[... {len(content) - len(head) - len(tail):,} chars truncated. "
              f"Full {label} saved to {path} — use read_file with offset/limit or grep to inspect. ...]\n\n")
    return head + notice + tail, {"spool": str(path), "original_chars": len(content), "truncated": True}


def _render_items(ctx: ToolContext, output: ItemOutput, entries: list[str]) -> str:
    parts = [output.header, *entries]
    if output.footer:
        parts.append(output.footer)
    text = "\n".join(parts)
    if output.untrusted_source is not None and getattr(getattr(ctx.cfg, "security", None), "wrap_untrusted", True):
        return wrap_untrusted(text, output.untrusted_source, "search results")
    return text


def item_result(ctx: ToolContext, output: ItemOutput, *, metadata: dict[str, Any] | None = None) -> ToolResult:
    """Render the legacy response and expose its item boundaries to the opt-in registry."""
    return ToolResult(_render_items(ctx, output, output.entries),
                      metadata=metadata or {},
                      item_output=output if getattr(ctx.cfg, "item_aware_retention", False) else None)


def retain_items(ctx: ToolContext, output: ItemOutput, limit: int,
                 label: str) -> tuple[str, dict[str, Any] | None]:
    """Fit whole entries and an omission notice, keeping ranked order among survivors."""
    captured = len(output.entries)
    total = output.total_items if output.total_items is not None else captured
    full = _render_items(ctx, output, output.entries)
    if captured == total and len(full) <= limit:
        return full, None

    spool = None
    suffix = ""

    # Reserve the longest notice before admitting entries. Each entry adds one separator.
    def notice(omitted: int) -> str:
        return f"[Omitted {omitted:,} of {total:,} items.{suffix}]"

    if len(full) + 2 + len(notice(total - captured)) <= limit:
        return full + "\n\n" + notice(total - captured), {
            "truncated": True, "original_chars": len(full), "total_items": total,
            "captured_items": captured, "retained_items": captured, "omitted_items": total - captured,
        }

    try:
        spool = str(ctx.spool(label, full))
    except OSError:
        pass
    base = len(_render_items(ctx, output, []))
    if spool:
        suffix = f" Captured output: {spool}"
    if base + 2 + len(notice(total)) > limit:
        suffix = ""
    remaining = limit - base - 2 - len(notice(total))
    kept: list[str] = []
    for entry in output.entries:
        if len(entry) + 1 <= remaining:
            kept.append(entry)
            remaining -= len(entry) + 1
    omitted = total - len(kept)
    text = f"{_render_items(ctx, output, kept)}\n\n{notice(omitted)}"
    if len(text) > limit:
        # With a tiny budget, emit only the trusted notice, so no guard is ever split.
        short = notice(total)
        text = short if len(short) <= limit else ""
    return text, {"truncated": True, "original_chars": len(full),
                  "total_items": total, "captured_items": captured,
                  "retained_items": len(kept), "omitted_items": omitted,
                  **({"spool": spool} if spool else {})}


class ToolRegistry:
    def __init__(self, ctx: ToolContext, allow: set[str] | None = None):
        self.ctx = ctx
        self.tools: dict[str, Tool] = {}
        self.allow = allow

    def register(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def add(self, name: str, description: str, parameters: dict[str, Any], handler: Handler,
            **kwargs: Any) -> None:
        self.register(Tool(name=name, description=description, parameters=parameters,
                           handler=handler, **kwargs))

    def schemas(self, allow: set[str] | None = None) -> list[dict[str, Any]]:
        effective = self.allow if allow is None else allow
        return [t.schema() for name, t in self.tools.items()
                if (effective is None or name in effective)]

    def describe(self) -> str:
        return "\n".join(f"- {n}: {t.description.splitlines()[0]}" for n, t in self.tools.items())

    async def execute(self, name: str, arguments: dict[str, Any] | str, *,
                      preview: bool = False, approval_decision: bool | None = None) -> ToolResult:
        tool = self.tools.get(name)
        if tool is not None and self.allow is not None and name not in self.allow:
            return ToolResult(f"Tool '{name}' is not permitted in this context.", is_error=True)
        if tool is None:
            return ToolResult(f"Unknown tool: {name}. Available: {', '.join(sorted(self.tools))}", is_error=True)
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except json.JSONDecodeError as exc:
                return ToolResult(f"Invalid JSON arguments for {name}: {exc}", is_error=True)
        if not isinstance(arguments, dict):
            return ToolResult(f"Tool arguments for {name} must be an object.", is_error=True)
        policy = getattr(self.ctx.cfg, "policy", None)
        shell_policy = str(getattr(policy, "shell", "auto") or "auto").lower()
        network_policy = str(getattr(policy, "network", "auto") or "auto").lower()
        if tool.category == "shell" and shell_policy == "deny":
            return ToolResult(f"Tool '{name}' is disabled by policy (policy.shell=deny).", is_error=True)
        if tool.category == "network" and network_policy == "deny":
            return ToolResult(f"Tool '{name}' is disabled by policy (policy.network=deny).", is_error=True)
        policy_asks = ((tool.category == "shell" and shell_policy == "ask")
                       or (tool.category == "network" and network_policy == "ask"))
        needs_approval = (not tool.read_only) or policy_asks
        if (needs_approval and tool.name != "propose_plan"
                and self.ctx.extra.get("plan_mode") and not self.ctx.extra.get("plan_approved")):
            return ToolResult(
                "Plan mode is on: mutating tools are blocked until the plan is approved. Inspect with "
                "read-only tools, then call propose_plan(steps=[...], actions=[...]) to request approval.",
                is_error=True)
        if needs_approval and policy_asks and self.ctx.approvals is None:
            return ToolResult(
                f"Tool call '{name}' requires approval (policy.{tool.category}=ask) but no approval "
                "mechanism is configured in this context; refusing to run it.", is_error=True)
        if approval_decision is False:
            return ToolResult(f"Tool call '{name}' was denied by policy.", is_error=True)
        if needs_approval and self.ctx.approvals is not None:
            covered = "covered by approved plan" if self.ctx.extra.get("plan_approved") else "mutating tool"
            try:
                approved = (self.ctx.approvals(tool, arguments, covered) if approval_decision is None
                            else approval_decision)
                if inspect.isawaitable(approved):
                    approved = await approved
            except Exception:
                approved = False
            if not approved:
                return ToolResult(f"Tool call '{name}' was denied by policy.", is_error=True)
        if preview:
            return ToolResult("")

        started = time.monotonic()
        self.ctx.emit("tool_start", name=name, args=_redact(arguments), tool_call_id=None)
        try:
            result = tool.handler(self.ctx, **arguments)
            if inspect.isawaitable(result):
                result = await asyncio.wait_for(result, timeout=tool.timeout)
            if not isinstance(result, ToolResult):
                result = ToolResult(str(result))
        except asyncio.TimeoutError:
            result = ToolResult(f"Tool '{name}' timed out after {tool.timeout:.0f}s", is_error=True)
        except TypeError as exc:
            result = ToolResult(f"Bad arguments for '{name}': {exc}", is_error=True)
        except Exception as exc:  # noqa: BLE001 — tool errors are data, never crash the loop
            result = ToolResult(f"{type(exc).__name__}: {exc}", is_error=True)

        if result.item_output is not None:
            result.content, result.truncation = retain_items(self.ctx, result.item_output, tool.max_output, name)
            result.item_output = None
        elif len(result.content) > tool.max_output:
            text, meta = truncate_output(self.ctx, result.content, tool.max_output, label=name)
            result.content = text
            result.truncation = meta
        result.metadata.setdefault("duration_s", round(time.monotonic() - started, 3))
        result.metadata.setdefault("tool", name)
        self.ctx.emit("tool_end", name=name, is_error=result.is_error,
                      duration_s=result.metadata["duration_s"], chars=len(result.content))
        return result


_SECRET_KEY = re.compile(r"(?:key|token|secret|password|credential)", re.I)


def _redact(obj: Any, depth: int = 0) -> Any:
    if depth > 4:
        return "..."
    if isinstance(obj, str):
        return redact_text(obj)[:400]
    if isinstance(obj, dict):
        return {k: ("***" if _SECRET_KEY.search(k) else _redact(v, depth + 1))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(v, depth + 1) for v in obj[:20]]
    return obj
