"""Declarative, parameterized workflows extracted from successful agent traces.

A workflow is a small program over the tool API:

  {"name": ..., "description": ..., "params": [{"name","description","required","default"}],
   "steps": [{"tool": "...", "args": {... "{{param}}"} , "save_as": "var",
              "expect_contains": "...", "expect_exit_zero": true,
              "retries": 1, "on_error": "stop"|"continue"}]}

This is deliberately *not* raw code: it is inspectable, diffable, permission-checked,
and replays through the same ToolRegistry (so policy and truncation still apply).
That mirrors Codex/Claude Code's preference for structured tool actions over
free-form script replay.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

from ..core.security import redact_text

VAR_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")
SECRET_NAME = re.compile(r"(?:password|passwd|secret|token|credential|api[-_ .]?key|authorization)", re.I)


@dataclass
class WorkflowStep:
    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    save_as: str = ""
    expect_contains: str = ""
    expect_exit_zero: bool = False
    retries: int = 0
    on_error: str = "stop"          # stop | continue


@dataclass
class Workflow:
    name: str
    description: str = ""
    params: list[dict[str, Any]] = field(default_factory=list)
    steps: list[WorkflowStep] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    created_from: str = ""
    notes: str = ""
    id: str = field(default_factory=lambda: f"wf_{uuid.uuid4().hex[:8]}")

    def param_defaults(self) -> dict[str, Any]:
        out = {}
        for p in self.params:
            if p.get("default") is not None:
                out[p["name"]] = p["default"]
        return out

    def required_params(self) -> list[str]:
        return [p["name"] for p in self.params if p.get("required", True)]

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "params": self.params,
                "steps": [asdict(s) for s in self.steps], "created_at": self.created_at,
                "created_from": self.created_from, "notes": self.notes, "id": self.id}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Workflow":
        steps = [WorkflowStep(**{k: v for k, v in s.items() if k in WorkflowStep.__dataclass_fields__})
                 for s in d.get("steps", [])]
        return cls(name=d.get("name", "workflow"), description=d.get("description", ""),
                   params=d.get("params", []), steps=steps,
                   created_at=d.get("created_at", time.time()), created_from=d.get("created_from", ""),
                   notes=d.get("notes", ""), id=d.get("id") or f"wf_{uuid.uuid4().hex[:8]}")

    def save(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.name}.json"
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        return path


def load_workflow(directory: Path, name: str) -> Workflow | None:
    path = directory / f"{name}.json"
    if not path.exists():
        for p in directory.glob("*.json"):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if d.get("name") == name:
                return Workflow.from_dict(d)
        return None
    return Workflow.from_dict(json.loads(path.read_text(encoding="utf-8")))


def list_workflows(directory: Path) -> list[Workflow]:
    out = []
    if not directory.exists():
        return out
    for p in sorted(directory.glob("*.json")):
        try:
            out.append(Workflow.from_dict(json.loads(p.read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def _substitute(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            key = m.group(1)
            if key in variables:
                v = variables[key]
                return v if isinstance(v, str) else json.dumps(v)
            return m.group(0)
        whole = VAR_RE.fullmatch(value.strip())
        if whole and whole.group(1) in variables:
            return variables[whole.group(1)]
        return VAR_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _substitute(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, variables) for v in value]
    return value


def _bind_params(wf: Workflow, params: dict[str, Any], variables: dict[str, Any] | None = None
                 ) -> tuple[dict[str, Any], list[str]]:
    bound = {**wf.param_defaults(), **(variables or {}), **params}
    missing = [name for name in wf.required_params() if bound.get(name) in (None, "")]
    return bound, missing


def _references(value: Any):
    if isinstance(value, str):
        yield from VAR_RE.findall(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _references(item)
    elif isinstance(value, list):
        for item in value:
            yield from _references(item)


def _display(value: Any, secrets: set[str]) -> Any:
    if isinstance(value, str):
        for secret in sorted(secrets, key=len, reverse=True):
            value = value.replace(secret, "***")
        return redact_text(value)
    if isinstance(value, dict):
        return {key: "***" if SECRET_NAME.search(key) else _display(item, secrets)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_display(item, secrets) for item in value]
    return value


def _workflow_secrets(wf: Workflow, variables: dict[str, Any]) -> set[str]:
    secrets = {value for key, value in variables.items()
               if isinstance(value, str) and value and SECRET_NAME.search(key)}
    for step in wf.steps:
        args = step.args
        if step.tool == "computer" and SECRET_NAME.search(str(args.get("selector", ""))):
            text = _substitute(args.get("text"), variables)
            if isinstance(text, str) and text and not VAR_RE.search(text):
                secrets.add(text)
    return secrets | {encoded for value in secrets for encoded in (quote(value, safe=""), quote_plus(value))}


def preview_workflow(wf: Workflow, params: dict[str, Any], registry: Any) -> dict[str, Any]:
    """Resolve input bindings using the replay rules and describe actions without executing tools."""
    variables, missing = _bind_params(wf, params)
    secrets = _workflow_secrets(wf, variables)
    captures: dict[str, int] = {}
    steps: list[dict[str, Any]] = []
    for index, step in enumerate(wf.steps, 1):
        refs = set(_references(step.args))
        runtime = {}
        for ref in sorted(refs):
            producer = max((i for name, i in captures.items() if ref == name or ref.startswith(name + ".")),
                           default=0)
            if producer:
                runtime[ref] = producer
        visible = {key: value for key, value in variables.items() if key not in runtime}
        args = _substitute(step.args, visible)
        tool = registry.tools.get(step.tool)
        if tool is None:
            effect = "unknown"
        elif registry.allow is not None and step.tool not in registry.allow:
            effect = "not_allowed"
        else:
            effect = "read_only" if tool.read_only else "may_have_side_effects"
        steps.append({
            "step": index, "tool": step.tool, "args": _display(args, secrets), "effect": effect,
            "runtime_inputs": runtime, "unbound_inputs": sorted(refs - visible.keys() - runtime.keys()),
            "save_as": step.save_as, "expect_contains": _display(step.expect_contains, secrets),
            "expect_exit_zero": step.expect_exit_zero, "max_attempts": 1 + max(0, step.retries),
            "on_error": step.on_error,
        })
        if step.save_as:
            captures[step.save_as] = index
    return {"name": wf.name, "params": _display(variables, secrets), "missing_params": missing, "steps": steps}


@dataclass
class StepResult:
    index: int
    tool: str
    ok: bool
    output: str
    attempts: int = 1
    skipped: bool = False
    error: str = ""
    selector_repair: dict[str, str] | None = None


@dataclass
class WorkflowRun:
    name: str
    ok: bool
    steps: list[StepResult]
    variables: dict[str, Any]
    duration_s: float
    error: str = ""

    def report(self, wf: Workflow, params: dict[str, Any]) -> dict[str, Any]:
        secrets = _workflow_secrets(wf, _bind_params(wf, params)[0])
        steps = []
        for result in self.steps:
            step = asdict(result)
            step["step"] = step.pop("index") + 1
            steps.append(_display(step, secrets))
        return {"name": self.name, "ok": self.ok, "error": self.error, "duration_s": self.duration_s,
                "steps": steps, "remaining_steps": len(wf.steps) - len(steps)}

    def summary(self, max_chars: int = 6000) -> str:
        lines = [f"Workflow '{self.name}': {'SUCCESS' if self.ok else 'FAILED'} "
                 f"({sum(s.ok for s in self.steps)}/{len(self.steps)} steps ok, {self.duration_s:.1f}s)"]
        if self.error:
            lines.append(f"Error: {self.error}")
        for s in self.steps:
            mark = "skipped" if s.skipped else ("ok" if s.ok else "FAIL")
            lines.append(f"\n[{s.index + 1}] {s.tool} — {mark}" + (f" (attempts={s.attempts})" if s.attempts > 1 else ""))
            if s.error:
                lines.append(f"    {s.error}")
            body = s.output.strip()
            if body:
                if len(body) > 700:
                    body = body[:700] + "…"
                lines.append("    " + body.replace("\n", "\n    "))
        out = "\n".join(lines)
        return out[:max_chars]


async def run_workflow(wf: Workflow, params: dict[str, Any], registry: Any,
                       variables: dict[str, Any] | None = None) -> WorkflowRun:
    started = time.monotonic()
    variables, missing = _bind_params(wf, params, variables)
    if missing:
        return WorkflowRun(wf.name, False, [], variables, 0.0, f"missing required params: {', '.join(missing)}")
    results: list[StepResult] = []
    ok = True
    error = ""
    for i, step in enumerate(wf.steps):
        args = _substitute(step.args, variables)
        attempt = 0
        last = None
        step_ok = False
        failure = ""
        while attempt <= max(0, step.retries):
            attempt += 1
            res = await registry.execute(step.tool, args)
            last = res
            text = res.content or ""
            if res.is_error:
                failure = "tool returned an error"
            elif step.expect_contains and step.expect_contains.lower() not in text.lower():
                failure = f"output did not contain {step.expect_contains!r}"
            elif step.expect_exit_zero and "exit_code: 0" not in text:
                failure = "output did not report exit code 0"
            else:
                failure = ""
                step_ok = True
                break
            if attempt <= step.retries:
                import asyncio
                await asyncio.sleep(min(2 ** (attempt - 1), 8))
        output = last.content if last else "(no result)"
        repair = last.metadata.get("selector_repair") if last else None
        results.append(StepResult(i, step.tool, step_ok, output, attempt, error=failure,
                                  selector_repair=repair))
        if step.save_as and last is not None:
            variables[step.save_as] = last.content
            for meta_key, meta_val in last.metadata.items():
                if isinstance(meta_val, (str, int, float)):
                    variables[f"{step.save_as}.{meta_key}"] = meta_val
        if not step_ok:
            ok = False
            if step.on_error != "continue":
                error = f"step {i + 1} ({step.tool}) failed"
                break
            results[-1].skipped = False
    return WorkflowRun(wf.name, ok, results, variables, time.monotonic() - started, error)
