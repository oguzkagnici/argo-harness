"""Argo command line interface."""
from __future__ import annotations

import asyncio
import json
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .config import load_config
from .core.agent import Agent
from .core.context import ContextManager, estimate_context_usage
from .core.events import Event
from .core.session import Session, list_sessions
from .llm.client import LLMClient, LLMError
from .memory.answer import answer_memory
from .memory.dream import DreamEngine
from .memory.store import MemoryStore

app = typer.Typer(add_completion=False, help="Argo — a general-purpose agent harness.")
memory_app = typer.Typer(help="Inspect and curate long-term memory.")
workflow_app = typer.Typer(help="Record, inspect, and replay workflows.")
session_app = typer.Typer(help="Inspect sessions and traces.")
app.add_typer(memory_app, name="memory")
app.add_typer(workflow_app, name="workflow")
app.add_typer(session_app, name="session")
subscription_app = typer.Typer(help="Interactive subscriptions, separate from API-key providers.")
app.add_typer(subscription_app, name="subscription")
goal_app = typer.Typer(help="Control durable daemon goals.")
app.add_typer(goal_app, name="goal")

console = Console()
err_console = Console(stderr=True)


@app.command("trace-locations")
def trace_locations(
    package: Path = typer.Argument(..., help="Python package directory, e.g. src/flask."),
    exact: bool = typer.Option(False, "--exact", help="Require the frame line to fall inside the definition."),
    limit: int = typer.Option(2, min=1, max=20),
    as_json: bool = typer.Option(False, "--json", help="Print a JSON array of matches."),
):
    """Read a Python traceback from stdin and locate local definitions, deepest frame first."""
    from .trace_locations import MAX_TRACE, locate

    try:
        locations = locate(package, sys.stdin.read(MAX_TRACE + 1), exact=exact, limit=limit)
    except (ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if as_json:
        typer.echo(json.dumps(locations))
    elif not locations:
        typer.echo("No matching Python definitions.")
    else:
        for item in locations:
            typer.echo(f"{item['path']}:{item['line']}  {item['symbol']}  ({item['match']})")


@subscription_app.command("chat")
def subscription_chat(profile: str = typer.Option("default", help="Local label for one ChatGPT registration.")):
    """Chat using an eligible ChatGPT plan in a local browser session (preview)."""
    _plan(profile)


@subscription_app.command("connect")
def subscription_connect(profile: str = typer.Option("default", help="Local ChatGPT registration label.")):
    """Register or check an account and list eligible models without sending a prompt."""
    _plan(profile, connect_only=True)


@subscription_app.command("list")
def subscription_list():
    """Show local registration labels. This does not check current entitlement."""
    from .llm import accounts as local_accounts
    from .llm.chatgpt_plan import profiles
    rows = profiles()
    saved = local_accounts.profiles()
    if not rows and not saved:
        typer.echo("No local account or ChatGPT registrations.")
    for row in rows:
        typer.echo(row["profile"] + (" (previously granted)" if row["enabled"] else " (consent needed)"))
    for row in saved:
        state = " (expired)" if row["expired"] else " (saved)"
        typer.echo(f"{row['provider']}:{row['profile']}{state}")


@subscription_app.command("login")
def subscription_login(
    provider: str = typer.Argument(..., help="Account provider: openrouter or kilo."),
    profile: str = typer.Option("default", help="Local label for this account."),
):
    """Sign in via a supported public browser PKCE or device-code flow."""
    from .llm.accounts import AccountError, connect
    try:
        connect(provider, profile)
        typer.echo(f"Saved {provider.strip().lower()} profile '{profile}'.")
    except AccountError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    except (EOFError, KeyboardInterrupt):
        raise typer.Exit(130) from None
    except Exception:
        typer.echo("Account sign-in failed. No automatic retry.", err=True)
        raise typer.Exit(1) from None


@subscription_app.command("logout")
def subscription_logout(
    provider: str = typer.Argument(..., help="Account provider: openrouter or kilo."),
    profile: str = typer.Option("default", help="Local label for this account."),
):
    """Remove a saved local account key."""
    from .llm.accounts import AccountError, remove_profile
    try:
        remove_profile(provider, profile)
        typer.echo(f"Removed {provider.strip().lower()} profile '{profile}'.")
    except AccountError as exc:
        raise typer.BadParameter(str(exc)) from None


@subscription_app.command("rename")
def subscription_rename(old: str, new: str):
    """Change the label of a saved ChatGPT registration."""
    from .llm.chatgpt_plan import PlanError, rename_profile
    try:
        rename_profile(old, new)
    except PlanError as exc:
        raise typer.BadParameter(str(exc)) from None


def _plan(profile: str, *, connect_only: bool = False):
    from .llm.chatgpt_plan import PlanError, chat

    try:
        chat(profile, connect_only=connect_only)
    except PlanError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    except (EOFError, KeyboardInterrupt):
        raise typer.Exit(130) from None
    except Exception:
        # Provider errors and HTTP exceptions can contain sensitive response bodies.
        typer.echo("ChatGPT connection or identity validation failed. No automatic retry.", err=True)
        raise typer.Exit(1) from None


def _cfg(model: Optional[str], base_url: Optional[str], workspace: Optional[str]):
    return load_config({"model": model, "base_url": base_url,
                        "workspace": workspace or str(Path.cwd())})


def _approval_fn(yolo: bool = False):
    """Interactive approval for dangerous shell/code actions, mirroring Codex/Claude Code."""
    from .daemon import danger_check

    def approve(tool, args, reason):
        if getattr(tool, "name", "") == "propose_plan":
            if yolo:
                return True
            if not sys.stdin.isatty():
                err_console.print("[red]plan mode requires interactive approval[/] (use --yolo to auto-approve)")
                return False
            console.print("[bold]Plan for approval[/]")
            for i, step in enumerate(args.get("steps", []), 1):
                console.print(f"  {i}. {step}")
            for action in args.get("actions", []):
                console.print(f"  [dim]action:[/] {action}")
            return typer.confirm("Approve this plan and enable mutating tools?", default=False)
        danger = danger_check(tool.name, args)
        if not danger:
            return True
        if yolo:
            console.print(f"[yellow]⚠ allowing risky action (--yolo):[/] {danger}")
            return True
        if not sys.stdin.isatty():
            err_console.print(f"[red]blocked risky action:[/] {danger} (use --yolo to allow)")
            return False
        console.print(f"[yellow]⚠ risky action:[/] {tool.name}: {danger}")
        return typer.confirm("Allow this action?", default=False)
    return approve


def _print_event(ev: Event) -> None:
    if ev.type == "tool_call":
        args = ev.data.get("args") or {}
        preview = json.dumps(args, ensure_ascii=False)
        if len(preview) > 220:
            preview = preview[:220] + "…"
        console.print(f"[bold cyan]→ {ev.data.get('name')}[/] [dim]{preview}[/]")
    elif ev.type == "tool_end":
        mark = "[red]✗[/]" if ev.data.get("is_error") else "[green]✓[/]"
        console.print(f"  {mark} [dim]{ev.data.get('name')} · {ev.data.get('duration_s')}s · "
                      f"{ev.data.get('chars')} chars[/]")
    elif ev.type == "context_compacted":
        console.print(f"[yellow]◐ context compacted[/] [dim]({ev.data.get('summarized')} msgs → summary)[/]")
    elif ev.type == "context_reset":
        console.print(f"[yellow]↻ context reset[/] [dim]handoff: {ev.data.get('handoff')}[/]")
    elif ev.type == "subagent_start":
        console.print(f"[magenta]⤷ subagent[/] [dim]{ev.data.get('task')}[/]")
    elif ev.type == "subagent_end":
        console.print(f"[magenta]⤶ subagent done[/] [dim]{ev.data.get('tokens')} tok[/]")
    elif ev.type == "file_written":
        console.print(f"  [dim]saved {ev.data.get('path')}[/]")


def _printer(show_reasoning: bool):
    state = {"thinking": False, "text": False}

    async def on_delta(delta) -> None:
        if delta.done:
            if state["text"]:
                sys.stdout.write("\n")
                sys.stdout.flush()
                state["text"] = False
            return
        if delta.reasoning:
            if show_reasoning:
                if not state["thinking"]:
                    sys.stdout.write("\n\033[2m[thinking] ")
                    state["thinking"] = True
                sys.stdout.write(delta.reasoning)
                sys.stdout.flush()
        if delta.text:
            if state["thinking"]:
                sys.stdout.write("\033[0m\n")
                state["thinking"] = False
            state["text"] = True
            sys.stdout.write(delta.text)
            sys.stdout.flush()

    return on_delta


def _select_specialist(cfg, specialist: str | None):
    if specialist is None:
        return cfg
    try:
        return cfg.for_specialist(specialist)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--specialist") from exc


@app.command("compete")
def compete_cmd(task: str = typer.Argument(...), files: list[str] = typer.Option(..., "--file"),
                workspace: Optional[str] = typer.Option(None, "--workspace", "-w"),
                candidates: int = typer.Option(2, "--candidates", min=1, max=4),
                output_budget: int = typer.Option(6000, "--output-budget"),
                token_budget: int = typer.Option(64000, "--token-budget", min=1),
                verify: Optional[str] = typer.Option(None, "--verify", help="Require a passing command in bubblewrap."),
                reproduce: Optional[Path] = typer.Option(None, "--reproduce", exists=True, dir_okay=False,
                                                        help="Python check, exit 10 on HEAD and 0 after repair."),
                seed: int = typer.Option(0, "--seed")) -> None:
    """Compare edits to tracked files at HEAD. Print JSON with the reviewed patch, without applying it."""
    import shlex
    from .core.competition import compete

    cfg = _cfg(None, None, workspace)

    command = shlex.split(verify) if verify is not None else None
    if verify is not None and (not command or cfg.policy.shell != "auto" or cfg.plan_mode):
        raise typer.BadParameter("Supply a command with shell policy auto and plan mode off", param_hint="--verify")

    if reproduce is not None and (cfg.policy.shell != "auto" or cfg.plan_mode):
        raise typer.BadParameter("Requires shell policy auto and plan mode off", param_hint="--reproduce")
    source = reproduce.read_text(encoding="utf-8") if reproduce is not None else None

    async def execute():
        async with LLMClient(cfg) as llm:
            return await compete(cfg.workspace, task, files, llm, candidates=candidates,
                                 output_budget=output_budget, seed=seed, verify=command, token_budget=token_budget,
                                 reproducer=source)
    try:
        report = asyncio.run(execute())
    except (ValueError, RuntimeError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    print(json.dumps(report, indent=2))
    if report["winner"] is None:
        raise typer.Exit(1)


@app.command()
def run(task: str = typer.Argument(..., help="Task for the agent."),
        model: Optional[str] = typer.Option(None, "--model", "-m"),
        base_url: Optional[str] = typer.Option(None, "--base-url"),
        specialist: Optional[str] = typer.Option(None, "--specialist"),
        workspace: Optional[str] = typer.Option(None, "--workspace", "-w"),
        session: Optional[str] = typer.Option(None, "--session"),
        stream: bool = typer.Option(True, "--stream/--no-stream"),
        show_reasoning: bool = typer.Option(False, "--reasoning", help="Show reasoning deltas."),
        max_iterations: Optional[int] = typer.Option(None, "--max-iterations"),
        cheap_model: Optional[str] = typer.Option(None, "--cheap-model",
                                                  help="Cheaper model for compaction/handoff summaries."),
        router: Optional[str] = typer.Option(None, "--router",
                                             help="off|explore|review|explore,review — route read-only turns and/or reviewer subagents to --cheap-model."),
        low_priority: bool = typer.Option(False, "--low-priority",
                                          help="Pace provider calls to avoid starving other clients."),
        sandbox: Optional[str] = typer.Option(None, "--sandbox",
                                              help="off|bwrap|docker — isolate run_code/bash execution."),
        sandbox_network: bool = typer.Option(False, "--sandbox-network",
                                             help="Allow network access inside the sandbox."),
        budget: Optional[int] = typer.Option(None, "--budget", help="Max tokens for this run."),
        max_wall: Optional[float] = typer.Option(None, "--max-wall", help="Max wall-clock seconds for this run."),
        max_tool_calls: Optional[int] = typer.Option(None, "--max-tool-calls",
                                                     help="Max tool calls for this run."),
        yolo: bool = typer.Option(False, "--yolo", help="Allow dangerous shell/code actions without confirmation."),
        plan: bool = typer.Option(False, "--plan", help="Read-only until a plan is approved."),
        review: Optional[str] = typer.Option(None, "--review",
                                             help="manual|adaptive|always|off — automatic review policy.")) -> None:
    """Run one task to completion."""
    cfg = _cfg(model, base_url, workspace)
    cfg = _select_specialist(cfg, specialist)
    if max_iterations:
        cfg.max_iterations = max_iterations
    if cheap_model:
        cfg.cheap_model = cheap_model
    if router:
        cfg.router_policy = router
    if low_priority:
        cfg.low_priority_pacing = 2.0
    if sandbox:
        cfg.sandbox = sandbox.lower()
    if sandbox_network:
        cfg.sandbox_network = True
    if budget:
        cfg.max_run_tokens = budget
    if max_wall:
        cfg.max_run_wall_seconds = max_wall
    if max_tool_calls:
        cfg.max_run_tool_calls = max_tool_calls
    cfg.plan_mode = plan or cfg.plan_mode
    if review:
        cfg.review_policy = review
    asyncio.run(_run_task(cfg, task, session, stream, show_reasoning, yolo))


async def _run_task(cfg, task: str, session_id: str | None, stream: bool, show_reasoning: bool,
                    yolo: bool = False) -> None:
    agent = Agent(cfg, on_delta=_printer(show_reasoning) if stream else None, approvals=_approval_fn(yolo))
    agent.events.subscribe(_print_event)
    try:
        async with agent:
            sess = Session.load(cfg, session_id) if session_id else None
            result = await agent.run(task, session=sess, stream=stream)
    finally:
        await agent.close()
    console.print()
    if result.output and not stream:
        console.print(Markdown(result.output))
    console.print(f"[dim]{escape(result.brief())} · files: {escape(', '.join(result.files) or 'none')}[/]")


@app.command()
def chat(model: Optional[str] = typer.Option(None, "--model", "-m"),
         base_url: Optional[str] = typer.Option(None, "--base-url"),
         specialist: Optional[str] = typer.Option(None, "--specialist"),
         workspace: Optional[str] = typer.Option(None, "--workspace", "-w"),
         resume: Optional[str] = typer.Option(None, "--resume"),
         show_reasoning: bool = typer.Option(False, "--reasoning"),
         stream: bool = typer.Option(True, "--stream/--no-stream"),
         yolo: bool = typer.Option(False, "--yolo")) -> None:
    """Interactive multi-turn session."""
    cfg = _cfg(model, base_url, workspace)
    cfg = _select_specialist(cfg, specialist)
    asyncio.run(_chat(cfg, resume, show_reasoning, stream, yolo))


async def _chat(cfg, resume: str | None, show_reasoning: bool, stream: bool, yolo: bool = False) -> None:
    agent = Agent(cfg, on_delta=_printer(show_reasoning) if stream else None, approvals=_approval_fn(yolo))
    agent.events.subscribe(_print_event)
    mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace), model=cfg.models.embedding_model or "default")
    st = mem.stats()
    mem.close()
    console.print(Panel.fit(
        f"[bold]Argo[/] · {cfg.provider.model}\n[dim]{cfg.provider.base_url}\n"
        f"workspace: {cfg.workspace}\nmemory: gen {st['generation']}, "
        f"{sum(sum(v.values()) for v in st['layers'].values())} items, {st['transcripts']} transcripts\n"
        "commands: /dream, /memory <q>, /plan, /new, /files, /stats, /context, /quit[/]",
        border_style="cyan"))
    try:
        async with agent:
            if resume:
                agent.session = Session.load(cfg, resume, agent.memory)
                transcript = agent.session.transcript_messages()
                if transcript:
                    agent.messages = [agent.messages[0] if agent.messages else
                                      (await agent._build_context(resume))[0]] + transcript[-40:]
                console.print(f"[dim]resumed {resume} ({len(transcript)} messages)[/]")
            while True:
                try:
                    text = await asyncio.to_thread(console.input, "\n[bold cyan]you ›[/] ")
                except (EOFError, KeyboardInterrupt):
                    break
                text = text.strip()
                if not text:
                    continue
                if text in ("/quit", "/exit", "exit", "quit"):
                    break
                if text == "/new":
                    agent.session = None
                    agent.messages = []
                    agent.ctxmgr = None
                    console.print("[dim]new session[/]")
                    continue
                if text.startswith("/dream"):
                    apply = "--apply" in text
                    rep = await DreamEngine(agent.memory, agent.llm, cfg).run(apply=apply)
                    console.print(Markdown(rep.to_markdown()))
                    continue
                if text.startswith("/memory"):
                    q = text[len("/memory"):].strip() or "recent important context"
                    hits = await agent.memory.retrieve(q, k=8, include_files=False)
                    for h in hits:
                        console.print(f"[dim]{h.citation()} {h.score:.2f}[/] {h.text[:300]}")
                    continue
                if text == "/plan":
                    if agent.session and agent.session.plan:
                        for i, s in enumerate(agent.session.plan, 1):
                            console.print(f"{i}. [{s.get('status')}] {s.get('step')}")
                    else:
                        console.print("[dim]no plan yet[/]")
                    continue
                if text == "/files":
                    console.print("files: " + (", ".join(agent.session.files_touched) if agent.session else "none"))
                    continue
                if text == "/stats":
                    if agent.session:
                        console.print(json.dumps(agent.session.usage.as_dict()))
                    console.print(json.dumps(agent.memory.stats()))
                    continue
                if text == "/context":
                    _print_context(agent)
                    continue
                try:
                    result = await agent.run(text, continue_conversation=True, stream=stream)
                except Exception as exc:  # noqa: BLE001
                    err_console.print(f"[red]error:[/] {type(exc).__name__}: {exc}")
                    continue
                console.print()
                if not stream and result.output:
                    console.print(Markdown(result.output))
                console.print(f"[dim]{escape(result.brief())}[/]")
    finally:
        await agent.close()


def _print_context(agent: Agent) -> None:
    manager = agent.ctxmgr or ContextManager(agent.cfg)
    usage = estimate_context_usage(agent.messages, manager.tool_tokens if agent.ctxmgr else None)
    table = Table(title=f"Context · {manager.context_window:,} token window")
    table.add_column("Section")
    table.add_column("Estimated tokens", justify="right")
    table.add_row("System messages", f"{usage.system:,}")
    table.add_row("Tool schemas", "Pending" if usage.tool_schemas is None else f"{usage.tool_schemas:,}")
    table.add_row("Conversation", f"{usage.conversation:,}")
    table.add_row("Tool results", f"{usage.tool_results:,}")
    table.add_section()
    table.add_row("Subtotal" if usage.tool_schemas is None else "Total", f"{usage.total:,}")
    table.add_row("Harness input budget", f"{manager.budget():,}")
    console.print(table)


def _check_bind_security(host: str, has_key: bool, allow_anonymous: bool = False) -> str | None:
    """A non-loopback bind without any key exposes an unauthenticated agent that can run tools.

    Loopback is the safe default; exposing it requires an explicit key (or, knowingly, --allow-anonymous).
    """
    loopback = host in ("", "127.0.0.1", "localhost", "::1")
    if not loopback and not has_key and not allow_anonymous:
        return ("refusing to bind a non-loopback host without an API key; "
                "pass --api-key/--api-keys-file or --allow-anonymous")
    return None


@app.command()
def serve(host: str = typer.Option("127.0.0.1", "--host"), port: int = typer.Option(8000, "--port"),
          model: Optional[str] = typer.Option(None, "--model"), workspace: Optional[str] = typer.Option(None, "--workspace"),
          api_key: Optional[str] = typer.Option(None, "--api-key", help="Require this bearer token from clients."),
          approvals: str = typer.Option("dangerous", "--approvals",
                                        help="Gate mutating tools in served runs: off | dangerous | all."),
          approval_timeout: float = typer.Option(300.0, "--approval-timeout",
                                                 help="Seconds to wait for an approval decision before denying."),
          api_keys_file: Optional[str] = typer.Option(None, "--api-keys-file",
                                                      help="Per-key quotas: token[,max_tokens[,max_requests[,max_tool_calls]]] per line."),
          quota_file: Optional[str] = typer.Option(None, "--quota-file",
                                                   help="Where per-key usage persists (default: <data_dir>/serve_quota.json)."),
          manage_connections: bool = typer.Option(False, "--manage-connections",
                                                  help="Enable local operator model selection and subscription labels."),
          allow_anonymous: bool = typer.Option(False, "--allow-anonymous",
                                               help="Permit a non-loopback bind without an API key (not recommended).")) -> None:
    """Serve an OpenAI-compatible API plus native agent endpoints."""
    import uvicorn
    from .core.quota import parse_keys_file
    from .server import create_app
    cfg = _cfg(model, None, workspace)
    keys = parse_keys_file(api_keys_file) if api_keys_file else None
    problem = _check_bind_security(host, has_key=bool(keys or api_key), allow_anonymous=allow_anonymous)
    if problem:
        err_console.print(f"[red]{problem}[/]")
        raise typer.Exit(2)
    if manage_connections and (host not in ("127.0.0.1", "::1") or keys or not api_key):
        raise typer.BadParameter("--manage-connections needs a loopback IP and one --api-key")
    application = create_app(cfg, manage_connections=manage_connections, require_key=None if keys else api_key, approvals=approvals,
                             approval_timeout=approval_timeout, api_keys=keys,
                             quota_path=quota_file or (Path(cfg.data_dir) / "serve_quota.json"))
    console.print(f"[bold]Argo server[/] → http://{host}:{port}  (model: {cfg.provider.model}, "
                  f"approvals: {approvals}, keys: {len(keys) if keys else 'single'})")
    uvicorn.run(application, host=host, port=port, log_level="info")


@app.command()
def daemon(once: bool = typer.Option(False, "--once", help="Run one scheduling tick and exit."),
           durable_delegation: bool = typer.Option(False, "--durable-delegation",
                                                   help="Allow one batch of up to four durable child goals per parent."),
           interval: int = typer.Option(30, "--interval", help="Scheduler poll seconds."),
           dream_hours: float = typer.Option(24.0, "--dream-hours", help="Hours between dream cycles."),
           dream_generations: int = typer.Option(1, "--dream-generations",
                                                help="Consolidation passes per cycle (2 costs ~3x for no measured gain)."),
           dream_min_new: Optional[int] = typer.Option(None, "--dream-min-new",
                                                       help="Skip a due dream unless this many new transcripts (0 = time-only)."),
           workspace: Optional[str] = typer.Option(None, "--workspace"),
           model: Optional[str] = typer.Option(None, "--model")) -> None:
    """Always-on mode: triggers, goal queue, approvals, scheduled dreaming."""
    from .daemon import Daemon
    cfg = _cfg(model, None, workspace)
    asyncio.run(Daemon(cfg, once=once, durable_delegation=durable_delegation, poll_seconds=interval, dream_every_hours=dream_hours,
                       dream_generations=dream_generations, dream_min_new=dream_min_new).run())


@app.command()
def dream(apply: bool = typer.Option(False, "--apply", help="Activate the new memory generation."),
          sessions: int = typer.Option(30, "--sessions", "-n", help="How many recent sessions to review."),
          instructions: str = typer.Option("", "--instructions", "-i"),
          model: Optional[str] = typer.Option(None, "--model"),
          workspace: Optional[str] = typer.Option(None, "--workspace"),
          show: bool = typer.Option(True, "--show/--no-show")) -> None:
    """Consolidate memory offline (dedupe, correct against transcripts, build wiki/insights)."""
    cfg = _cfg(model, None, workspace)
    asyncio.run(_dream(cfg, apply, sessions, instructions, show))


async def _dream(cfg, apply: bool, sessions: int, instructions: str, show: bool) -> None:
    async with LLMClient(cfg) as llm:
        mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace), embed=llm.embed,
                          rerank=lambda q, d, n: llm.rerank(q, d, top_n=n),
                          model=cfg.models.embedding_model or "default")
        with console.status("[cyan]dreaming over transcripts…[/]"):
            report = await DreamEngine(mem, llm, cfg).run(instructions=instructions, apply=apply,
                                                          max_sessions=sessions)
        out_dir = Path(cfg.data_dir) / "dreams"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{report.id}.md").write_text(report.to_markdown(), encoding="utf-8")
        if show:
            console.print(Markdown(report.to_markdown()))
        console.print(f"[dim]report: {out_dir / (report.id + '.md')}[/]")
        if not apply and report.status == "completed":
            console.print("[yellow]Not activated.[/] Review, then run `argo memory activate "
                          f"{report.output_generation}` (or re-run with --apply).[/]")
        mem.close()


@memory_app.command("stats")
def mem_stats(workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    cfg = _cfg(None, None, workspace)
    mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace))
    st = mem.stats()
    console.print(json.dumps(st, indent=2))
    mem.close()


@memory_app.command("list")
def mem_list(layer: Optional[str] = typer.Option(None, "--layer"), limit: int = typer.Option(50, "--limit"),
             workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    cfg = _cfg(None, None, workspace)
    mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace))
    table = Table("id", "layer", "kind", "imp", "conf", "text")
    for it in mem.list_items(layer=layer, limit=limit):
        table.add_row(it.id[:10], it.layer, it.kind, f"{it.importance:.1f}", f"{it.confidence:.1f}",
                      (it.title or it.text)[:90])
    console.print(table)
    mem.close()


@memory_app.command("search")
def mem_search(query: str = typer.Argument(...), k: int = typer.Option(8, "--k"),
               files: bool = typer.Option(False, "--files"),
               workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    cfg = _cfg(None, None, workspace)
    asyncio.run(_mem_search(cfg, query, k, files))


async def _mem_search(cfg, query: str, k: int, files: bool) -> None:
    async with LLMClient(cfg) as llm:
        with closing(_retrieval_memory(cfg, llm)) as mem:
            hits = await mem.retrieve(query, k=k, include_files=files)
        for h in hits:
            console.print(f"[cyan]{h.citation()}[/] [dim]score={h.score:.3f} {h.layer}/{h.kind}[/]")
            console.print(h.text[:600] + ("…" if len(h.text) > 600 else ""))


def _retrieval_memory(cfg, llm):
    return MemoryStore(cfg.memory_db, workspace=str(cfg.workspace), embed=llm.embed,
                       rerank=lambda q, d, n: llm.rerank(q, d, top_n=n),
                       model=cfg.models.embedding_model or "default")


@memory_app.command("show")
def mem_show(reference: str = typer.Argument(..., help="A memory ID, unique prefix, or [mem:…] citation."),
             workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Inspect a stored memory and its provenance."""
    cfg = _cfg(None, None, workspace)
    item = None
    if cfg.memory_db.is_file():
        with closing(MemoryStore(cfg.memory_db, workspace=str(cfg.workspace))) as mem:
            try:
                item = mem.resolve_reference(reference)
            except ValueError as exc:
                err_console.print(str(exc), markup=False)
                raise typer.Exit(2) from exc
    if item is None:
        err_console.print(f"No memory found for {reference!r}.", markup=False)
        raise typer.Exit(1)

    console.print(Panel(Text(item.text), title=Text(item.title or item.id)))
    console.print(f"{item.id} · {item.layer}/{item.kind} · {item.status} · generation {item.generation}", markup=False)
    if item.created_at:
        recorded = datetime.fromtimestamp(item.created_at, timezone.utc).isoformat(timespec="seconds")
        console.print(f"Recorded  {recorded}", markup=False)
    for label, value in (("Source", item.source), ("Source reference", item.source_ref),
                         ("Superseded by", item.superseded_by)):
        if value:
            console.print(f"{label}  {value}", markup=False)
    if item.evidence:
        console.print(Panel(Text(item.evidence), title="Stored evidence"))


@memory_app.command("answer")
def mem_answer(question: str = typer.Argument(..., help="A question about your saved memories."),
               k: int = typer.Option(6, "--k", min=1, max=12, help="Maximum notes to consider."),
               workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Answer a question with inspectable memory citations and verbatim quotes."""
    if not question.strip():
        raise typer.BadParameter("Enter a question.", param_hint="question")
    cfg = _cfg(None, None, workspace)
    try:
        asyncio.run(_mem_answer(cfg, question.strip(), k))
    except LLMError as exc:
        err_console.print(str(exc), markup=False)
        raise typer.Exit(1) from exc


async def _mem_answer(cfg, question: str, k: int) -> None:
    if not cfg.memory_db.is_file():
        console.print("No supported answer found in saved memory.")
        return
    async with LLMClient(cfg) as llm:
        with closing(_retrieval_memory(cfg, llm)) as mem:
            answer = await answer_memory(mem, llm, question, k)
    if not answer.claims:
        console.print("No supported answer found in saved memory.")
    for claim in answer.claims:
        console.print(claim.text, markup=False, highlight=False)
        for citation in claim.citations:
            console.print(f"  [mem:{citation.id}] “{citation.quote}”", markup=False, highlight=False)
    if answer.omitted:
        console.print(f"Omitted {answer.omitted} claim(s) whose quotes or references could not be verified.")


@memory_app.command("add")
def mem_add(text: str = typer.Argument(...), layer: str = typer.Option("note", "--layer"),
            kind: str = typer.Option("fact", "--kind"), importance: float = typer.Option(0.7, "--importance"),
            workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    cfg = _cfg(None, None, workspace)
    asyncio.run(_mem_add(cfg, text, layer, kind, importance))


async def _mem_add(cfg, text: str, layer: str, kind: str, importance: float) -> None:
    async with LLMClient(cfg) as llm:
        mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace), embed=llm.embed, model=cfg.models.embedding_model or "default")
        mid = await mem.add(text, layer=layer, kind=kind, importance=importance)
        console.print(f"added {mid}")
        mem.close()


@memory_app.command("export")
def mem_export(out: str = typer.Option("", "--out"), git: bool = typer.Option(False, "--git"),
               workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Export memory as inspectable markdown (optionally git-committed, Instinct-style)."""
    import subprocess
    cfg = _cfg(None, None, workspace)
    mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace))
    target = Path(out) if out else Path(cfg.data_dir) / "memory_export"
    path = mem.export_markdown(target)
    mem.close()
    console.print(f"exported → {path}")
    if git:
        try:
            if not (target / ".git").exists():
                subprocess.run(["git", "init", "-q"], cwd=target, check=True)
            subprocess.run(["git", "add", "-A"], cwd=target, check=True)
            subprocess.run(["git", "-c", "user.email=argo@local", "-c", "user.name=Argo",
                            "commit", "-qm", f"memory generation {time.strftime('%Y-%m-%d %H:%M')}"],
                           cwd=target, check=False)
            console.print(f"[dim]committed memory snapshot in {target}/.git[/]")
        except (OSError, subprocess.CalledProcessError) as exc:
            err_console.print(f"[yellow]git export skipped: {exc}[/]")


@memory_app.command("activate")
def mem_activate(generation: int = typer.Argument(...), workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    cfg = _cfg(None, None, workspace)
    mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace))
    mem._set_meta("active_generation", str(generation))
    console.print(f"active generation → {generation}")
    mem.close()


@memory_app.command("dreams")
def mem_dreams(workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    cfg = _cfg(None, None, workspace)
    mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace))
    table = Table("id", "status", "gen", "added", "merged", "archived", "summary")
    for d in DreamEngine(mem, None, cfg).list_dreams():
        rep = json.loads(d.get("report") or "{}")
        table.add_row(d["id"], d["status"], f"{d['input_generation']}→{d['output_generation']}",
                      str(rep.get("added", "")), str(rep.get("merged", "")), str(rep.get("archived", "")),
                      (d.get("summary") or "")[:70])
    console.print(table)
    mem.close()


@app.command()
def index(path: str = typer.Argument("."), workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Chunk + embed a directory for hybrid retrieval."""
    cfg = _cfg(None, None, workspace)
    asyncio.run(_index(cfg, path))


async def _index(cfg, path: str) -> None:
    async with LLMClient(cfg) as llm:
        mem = MemoryStore(cfg.memory_db, workspace=str(cfg.workspace), embed=llm.embed, model=cfg.models.embedding_model or "default")
        with console.status("[cyan]indexing…[/]"):
            res = await mem.index_workspace(Path(path).resolve())
        console.print(f"indexed {res['files']} files → {res['chunks']} chunks")
        mem.close()


@workflow_app.command("list")
def wf_list(workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    from .workflows.core import list_workflows
    cfg = _cfg(None, None, workspace)
    wfs = list_workflows(Path(cfg.workflow_dir))
    if not wfs:
        console.print("[dim]no workflows yet — run `argo workflow extract` after a successful session[/]")
    for w in wfs:
        console.print(f"[bold]{w.name}[/] [dim]({len(w.steps)} steps, {len(w.params)} params)[/]\n  {w.description}")


@workflow_app.command("show")
def wf_show(name: str = typer.Argument(...), workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    from .workflows.core import load_workflow
    cfg = _cfg(None, None, workspace)
    wf = load_workflow(Path(cfg.workflow_dir), name)
    if not wf:
        raise typer.Exit(1)
    console.print_json(json.dumps(wf.to_dict()))


@workflow_app.command("extract")
def wf_extract(session: str = typer.Argument(..., help="Session id (see `argo session list`)."),
               name: str = typer.Option("", "--name", help="Workflow name."),
               instructions: str = typer.Option("", "--instructions", "-i"),
               workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Turn a successful session trace into a replayable, parameterized workflow + skill."""
    cfg = _cfg(None, None, workspace)
    asyncio.run(_wf_extract(cfg, session, name, instructions))


async def _wf_extract(cfg, session_id: str, name: str, instructions: str) -> None:
    from .tools.base import ToolContext
    from .workflows.synth import synthesize_workflow, workflow_to_skill
    sess = Session.load(cfg, session_id)
    events = sess.events()
    if not any(e.get("type") == "tool" for e in events):
        err_console.print("[red]session has no tool calls[/]")
        raise typer.Exit(1)
    async with Agent(cfg) as agent:
        agent.session = sess
        agent.tool_ctx = ToolContext(cfg=cfg, memory=agent.memory, session=sess, events=agent.events)
        reg = agent._build_registry()
        catalog = reg.schemas()
        with console.status("[cyan]synthesizing workflow…[/]"):
            wf = await synthesize_workflow(agent.llm, events, catalog, name_hint=name or session_id,
                                           instructions=instructions)
        path = wf.save(Path(cfg.workflow_dir))
        skill_dir = Path(cfg.skill_dir) / wf.name
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(workflow_to_skill(wf), encoding="utf-8")
        console.print(f"workflow → {path}")
        console.print(f"skill    → {skill_dir / 'SKILL.md'}")
        console.print(Markdown(f"**{wf.name}** — {wf.description}\n\n{len(wf.steps)} steps, "
                               f"params: {', '.join(p['name'] for p in wf.params) or 'none'}"))


def _workflow_params(params: list[str]) -> dict:
    kv = {}
    for item in params:
        if "=" not in item:
            raise typer.BadParameter(f"expected key=value, got {item!r}")
        k, v = item.split("=", 1)
        try:
            kv[k] = json.loads(v)
        except json.JSONDecodeError:
            kv[k] = v
    return kv


@workflow_app.command("preview")
def wf_preview(name: str, params: list[str] = typer.Option([], "--param", "-p", help="key=value"),
               workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Show resolved workflow steps and possible side effects without running tools."""
    from .tools.base import ToolContext
    from .workflows.core import load_workflow, preview_workflow

    cfg = _cfg(None, None, workspace)
    wf = load_workflow(Path(cfg.workflow_dir), name)
    if not wf:
        err_console.print(f"[red]workflow {name!r} not found[/]")
        raise typer.Exit(1)
    agent = Agent(cfg)
    agent.tool_ctx = ToolContext(cfg=cfg, events=agent.events)
    preview = preview_workflow(wf, _workflow_params(params), agent._build_registry())
    typer.echo(json.dumps(preview, indent=2, ensure_ascii=False))
    if preview["missing_params"]:
        raise typer.Exit(1)


@workflow_app.command("run")
def wf_run(name: str = typer.Argument(...), params: list[str] = typer.Option([], "--param", "-p",
                                                                             help="key=value"),
           workspace: Optional[str] = typer.Option(None, "--workspace"),
           json_output: bool = typer.Option(False, "--json", help="Show structured step results.")) -> None:
    asyncio.run(_wf_run(_cfg(None, None, workspace), name, _workflow_params(params), json_output))


async def _wf_run(cfg, name: str, params: dict, json_output: bool = False) -> None:
    from .tools.base import ToolContext
    from .workflows.core import load_workflow, run_workflow
    wf = load_workflow(Path(cfg.workflow_dir), name)
    if not wf:
        err_console.print(f"[red]workflow {name!r} not found[/]")
        raise typer.Exit(1)
    async with Agent(cfg) as agent:
        agent.session = Session.create(cfg, agent.memory)
        agent.tool_ctx = ToolContext(cfg=cfg, memory=agent.memory, session=agent.session, events=agent.events)
        reg = agent._build_registry()
        run = await run_workflow(wf, params, reg)
        if json_output:
            typer.echo(json.dumps(run.report(wf, params), indent=2, ensure_ascii=False))
        else:
            console.print(Markdown("```\n" + run.summary() + "\n```"))
        if not run.ok:
            raise typer.Exit(1)


@session_app.command("list")
def sess_list(workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    cfg = _cfg(None, None, workspace)
    table = Table("session", "modified", "workspace")
    for s in list_sessions(cfg):
        table.add_row(s["id"], time.strftime("%Y-%m-%d %H:%M", time.localtime(s["mtime"])), s["workspace"])
    console.print(table)


@session_app.command("show")
def sess_show(session: str = typer.Argument(...), workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    cfg = _cfg(None, None, workspace)
    sess = Session.load(cfg, session)
    for ev in sess.events():
        t = ev.get("type")
        if t == "tool":
            console.print(f"[cyan]{ev.get('name')}[/] {json.dumps(ev.get('args'), ensure_ascii=False)[:160]}")
        elif t == "message":
            console.print(f"[bold]{ev.get('role')}[/]: {(ev.get('content') or '')[:300]}")
        elif t in ("plan", "run_start", "run_end", "usage"):
            console.print(f"[dim]{t}: {json.dumps({k: v for k, v in ev.items() if k not in ('ts',)}, default=str)[:200]}[/]")


@app.command()
def trace(session: str = typer.Argument(..., help="Session id (see `argo session list`)."),
          limit: int = typer.Option(200, "--limit", help="Show the last N events."),
          workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Render a session transcript as a timeline (tools, usage, compactions)."""
    from .core.observability import load_events, render_trace

    cfg = _cfg(None, None, workspace)
    path = Path(cfg.session_dir) / f"{session}.jsonl"
    if not path.exists():
        err_console.print(f"[red]session {session!r} not found[/] ({path})")
        raise typer.Exit(1)
    for line in render_trace(load_events(path), limit=limit):
        console.print(line, markup=False, highlight=False)


@app.command("export-otel")
def export_otel(session: str = typer.Argument(..., help="Session id."),
                out: Optional[str] = typer.Option(None, "--out", "-o", help="Write OTLP/JSON here."),
                service: str = typer.Option("argo", "--service", help="OTel service.name."),
                workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Export a session as OpenTelemetry spans (OTLP/JSON, GenAI semantic conventions)."""
    import json as _json
    from .core.observability import evaluate_alerts, load_events, otel_payload, summarize, to_otel_spans

    cfg = _cfg(None, None, workspace)
    path = Path(cfg.session_dir) / f"{session}.jsonl"
    if not path.exists():
        err_console.print(f"[red]session {session!r} not found[/] ({path})")
        raise typer.Exit(1)
    events = load_events(path)
    spans = to_otel_spans(events, session)
    found = evaluate_alerts(summarize([path]), cfg.alert_thresholds or None)
    body = _json.dumps(otel_payload(spans, service, found), indent=2)
    if out:
        Path(out).write_text(body, encoding="utf-8")
        console.print(f"[green]wrote[/] {len(spans)} spans → {out}")
    else:
        console.print_json(body)


@app.command()
def metrics(dir: Optional[str] = typer.Option(None, "--dir", help="Directory of session JSONL files."),
            limit: int = typer.Option(500, "--limit", help="Most recent N sessions."),
            workspace: Optional[str] = typer.Option(None, "--workspace"),
            cost: bool = typer.Option(False, "--cost", help="Show estimated USD cost (needs [pricing] config)."),
            since: Optional[str] = typer.Option(None, "--since",
                                                help="Only events after this point: 90m, 24h, 7d, or YYYY-MM-DD."),
            json_out: bool = typer.Option(False, "--json", help="Print raw JSON."),
            alerts: bool = typer.Option(False, "--alerts", help="Evaluate threshold alerts."),
            fail_on_alert: str = typer.Option("", "--fail-on-alert",
                                              help="Exit non-zero if any alert reaches this severity (warn|critical).")) -> None:
    """Aggregate tokens, tool error rate, slowest tools, and stop reasons across sessions."""
    from .core.observability import SEVERITY_RANK, evaluate_alerts, summarize

    cfg = _cfg(None, None, workspace)
    root = Path(dir) if dir else Path(cfg.session_dir)
    paths = sorted(root.glob("*.jsonl"), key=lambda x: -x.stat().st_mtime)[:limit] if root.exists() else []
    cutoff = _parse_since(since)
    stats = summarize(paths, model_prices=cfg.model_prices if cost else None, since=cutoff)
    found = evaluate_alerts(stats, cfg.alert_thresholds or None) if (alerts or fail_on_alert) else []
    if json_out:
        if alerts or fail_on_alert:
            stats["alerts"] = found
        console.print_json(data=stats)
    else:
        _print_metrics(stats, cost, found if (alerts or fail_on_alert) else None)
    if fail_on_alert:
        target = SEVERITY_RANK.get(fail_on_alert.strip().lower() or "warn", 1)
        if any(SEVERITY_RANK.get(a["severity"], 0) >= target for a in found):
            raise typer.Exit(1)


def _print_metrics(stats: dict, cost: bool, found: list | None = None) -> None:
    console.print(f"[bold]sessions[/] {stats['sessions']} · [bold]runs[/] {stats['runs']} · "
                  f"[bold]tokens[/] {stats['tokens']['total']:,} "
                  f"(mean/run {stats['tokens_per_run']['mean']:,}, max {stats['tokens_per_run']['max']:,})")
    tools = stats["tools"]
    console.print(f"[bold]tool calls[/] {tools['calls']} · [bold]errors[/] {tools['errors']} "
                  f"({tools['error_rate'] * 100:.1f}%) · [bold]compactions[/] {stats['compactions']} · "
                  f"[bold]resets[/] {stats['resets']}")
    if tools["slowest"]:
        table = Table("tool", "calls", "p50 s", "p95 s", "max s")
        for name, seconds, calls in tools["slowest"]:
            row = tools["by_tool"][name]
            table.add_row(name, str(calls), f"{row['p50']:.2f}", f"{row['p95']:.2f}", f"{seconds:.2f}")
        console.print(table)
    cache = stats.get("cache") or {}
    if cache.get("cached_tokens"):
        console.print(f"[bold]prompt cache[/] {cache['cached_tokens']:,} cached tokens "
                      f"({cache['hit_ratio'] * 100:.1f}% of prompt)")
    if stats["tokens_per_tool_call"]:
        console.print(f"[bold]tokens / tool call[/] {stats['tokens_per_tool_call']:,.1f}")
    if stats["stop_reasons"]:
        console.print("[bold]stop reasons[/] " + ", ".join(f"{k}={v}" for k, v in stats["stop_reasons"].items()))
    if cost:
        money = stats["cost"]
        console.print(f"[bold]cost[/] ${money['usd']:.4f} total · ${money['per_run']:.4f}/run"
                      + ("" if money["priced"] else " [yellow](no \\[pricing] table configured)[/]"))


    if found is not None:
        if not found:
            console.print("[green]alerts[/] none")
        for alert in found:
            color = "red" if alert["severity"] == "critical" else "yellow"
            console.print(f"[{color}]alert[/] {alert['severity']}: {alert['message']}")


@app.command()
def doctor(model: Optional[str] = typer.Option(None, "--model"), workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Verify provider, models, tools, and retrieval end to end."""
    cfg = _cfg(model, None, workspace)
    asyncio.run(_doctor(cfg))


async def _doctor(cfg) -> None:
    table = Table("check", "result")
    table.add_row("provider", f"{cfg.provider.base_url}  model={cfg.provider.model}")
    table.add_row("api key", "set" if cfg.provider.api_key else "[red]MISSING[/]")
    table.add_row("context window", f"{cfg.models.context_window:,}")
    try:
        async with LLMClient(cfg) as llm:
            t0 = time.monotonic()
            resp = await llm.chat([__import__("argo.core.types", fromlist=["Message"]).Message(
                role="user", content="Reply with the single word: OK")], max_tokens=200)
            table.add_row("chat", f"ok ({(time.monotonic() - t0):.1f}s): {str(resp.message.content)[:40]!r}")
            try:
                vec = await llm.embed(["hello"])
                table.add_row("embeddings", f"ok dim={len(vec[0])} model={cfg.models.embedding_model}")
            except Exception as exc:  # noqa: BLE001
                table.add_row("embeddings", f"[yellow]{type(exc).__name__}: {exc}[/]")
            try:
                rr = await llm.rerank("memory", ["cats", "agent memory"], top_n=2)
                table.add_row("rerank", f"ok {rr}")
            except Exception as exc:  # noqa: BLE001
                table.add_row("rerank", f"[yellow]{type(exc).__name__}[/]")
            try:
                info = await llm.models()
                table.add_row("models", f"{len(info)} available")
            except Exception as exc:  # noqa: BLE001
                table.add_row("models", f"[yellow]{exc}[/]")
    except Exception as exc:  # noqa: BLE001
        table.add_row("chat", f"[red]{type(exc).__name__}: {exc}[/]")
    import shutil
    for binary in ("python3", "node", "bash", "git", "curl"):
        table.add_row(f"bin:{binary}", shutil.which(binary) or "[yellow]missing[/]")
    try:
        import playwright  # noqa: F401
        table.add_row("playwright", "installed")
    except ImportError:
        table.add_row("playwright", "[dim]not installed (optional: computer use)[/]")
    if getattr(cfg, "mcp_servers", None):
        from .tools.mcp import MCPClient
        client = await MCPClient(cfg.mcp_servers).connect()
        try:
            if client.errors:
                table.add_row("mcp", f"[yellow]{client.errors}[/]")
            else:
                table.add_row("mcp", f"ok {len(client.sessions)} server(s), {len(client.tools)} tool(s)")
        finally:
            await client.close()
    else:
        table.add_row("mcp", "[dim]no servers configured[/]")
    table.add_row("memory db", cfg.memory_db.__str__())
    table.add_row("search provider", cfg.search.provider)
    console.print(table)


@app.command("version")
def version() -> None:
    console.print("argo 0.1.0")




@app.command("goals")
def goals_cmd(limit: int = typer.Option(30, "--limit"),
              workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """List the durable goal queue."""
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    q = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
    table = Table("id", "status", "source", "created", "goal")
    for g in q.list_goals(limit):
        status = "pausing" if g["pause_requested"] else g["status"]
        table.add_row(g["id"], status, g["source"],
                      time.strftime("%m-%d %H:%M", time.localtime(g["created_at"])), (g["goal"] or "")[:70])
    console.print(table)


def _control_goal(goal_id: str, workspace: str | None, paused: bool) -> None:
    from .daemon import GoalQueue

    cfg = _cfg(None, None, workspace)
    q = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
    try:
        state = q.set_paused(goal_id, paused)
    finally:
        q.db.close()
    if state is None:
        console.print(f"Unknown goal {goal_id}")
        raise typer.Exit(1)
    status = "pausing" if state["pause_requested"] else state["status"]
    console.print(f"{goal_id} {status}")
    if status not in (("paused", "pausing") if paused else ("pending", "awaiting_answer", "waiting_children")):
        raise typer.Exit(1)


@goal_app.command("pause")
def goal_pause(goal_id: str, workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Pause a queued or running goal at a safe boundary."""
    _control_goal(goal_id, workspace, paused=True)


@goal_app.command("resume")
def goal_resume(goal_id: str, workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Return a paused goal to the queue."""
    _control_goal(goal_id, workspace, paused=False)


@goal_app.command("history")
def goal_history(goal_id: str, limit: int = typer.Option(50, "--limit", min=1, max=100),
                 before: Optional[int] = typer.Option(None, "--before", min=1),
                 workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Show recent goal events and the last checkpointed tool outcome."""
    from .daemon import GoalQueue

    cfg = _cfg(None, None, workspace)
    queue = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
    try:
        history = queue.goal_history(goal_id, limit, before)
    finally:
        queue.db.close()
    if history is None:
        typer.echo(f"Unknown goal {goal_id}", err=True)
        raise typer.Exit(1)
    typer.echo(json.dumps(history, indent=2))


@app.command("enqueue")
def enqueue_cmd(goal: str = typer.Argument(...), priority: int = typer.Option(5, "--priority"),
                interactive: bool = typer.Option(False, "--interactive", help="Allow durable clarification requests."),
                specialist: Optional[str] = typer.Option(None, "--specialist"),
                workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Add a goal to the always-on queue."""
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    cfg = _select_specialist(cfg, specialist)
    if interactive and cfg.specialist_scope:
        raise typer.BadParameter("Interactive goals require a standalone workspace")
    q = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite", cfg.workspace)
    gid = q.enqueue(goal, source="cli", priority=priority, specialist=cfg.specialist_scope, interactive=interactive)
    console.print(f"queued {gid}" if gid else "duplicate pending goal; not queued")


@app.command("questions")
def questions_cmd(workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """List pending standalone daemon questions in this workspace."""
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    queue = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite", cfg.workspace)
    try:
        typer.echo(json.dumps(queue.pending_questions(), indent=2))
    finally:
        queue.db.close()


@app.command("answer")
def answer_cmd(question_id: str, session_id: str,
               cancel: bool = typer.Option(False, "--cancel-goal", help="Cancel the waiting goal permanently."),
               workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Reply to an exact daemon question. This never approves a tool."""
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    queue = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite", cfg.workspace)
    try:
        if cancel:
            typer.confirm("Permanently cancel the waiting goal?", abort=True)
        answer = None if cancel else typer.prompt("Answer (1–2000 characters, no secrets)")
        if not queue.resolve_question(question_id, session_id, answer, cancel=cancel):
            typer.echo("Question unavailable or invalid answer. Check argo questions.", err=True)
            raise typer.Exit(1)
        typer.echo("Goal cancelled." if cancel else "Answer saved.")
    finally:
        queue.db.close()


@app.command("outbox")
def outbox_cmd(workspace: Optional[str] = typer.Option(None, "--workspace"),
               deliver: bool = typer.Option(False, "--deliver", "-d",
                                            help="Push webhook/email messages now (retries + dead-letter)."),
               dead: bool = typer.Option(False, "--dead", help="List dead-lettered messages.")) -> None:
    """Show, deliver, or inspect messages the always-on agent sent to you."""
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    q = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
    if dead:
        rows = q.dead_letters(limit=100)
        if not rows:
            console.print("[green]no dead letters[/]")
        for m in rows:
            console.print(Panel(m["message"], title=f"dead · {m['channel']} · {m['id']} · "
                                                    f"{m.get('attempts', 0)} attempts"))
            if m.get("last_error"):
                console.print(f"[yellow]{m['last_error']}[/]")
        return
    if deliver:
        from .core.outbox import dispatch
        report = dispatch(q, cfg)
        if not report:
            console.print("[dim]nothing deliverable (no webhook/email sink or none due)[/]")
        for item in report:
            color = "green" if item["status"] == "sent" else "yellow"
            console.print(f"[{color}]{item['channel']} {item['id']}: {item['status']}[/]"
                          + (f" ({item.get('error')})" if item.get("error") else ""))
        return
    for m in q.outbox(status="pending", limit=100):
        console.print(Panel(m["message"], title=f"{m['channel']} · {m['id']}"))
        if str(m["channel"]).lower() == "user":
            q.mark_sent(m["id"])
        else:
            console.print("[dim]pending delivery; run with --deliver[/]")


approvals_app = typer.Typer(help="Review actions the always-on agent blocked.")
app.add_typer(approvals_app, name="approvals")


@approvals_app.command("list")
def approvals_list(workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    q = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
    for a in q.pending_approvals():
        console.print(f"[yellow]{a['id']}[/] {a['tool']} — {a['reason']}\n  args: {a['args'][:300]}")


@approvals_app.command("decide")
def approvals_decide(approval_id: str = typer.Argument(...), approve: bool = typer.Option(True, "--approve/--deny"),
                     workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    q = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
    res = q.decide(approval_id, approve)
    console.print(f"{approval_id} → {'approved' if approve else 'denied'}")
    if res.get("resumed_goal"):
        console.print(f"[green]resumed as goal[/] {res['resumed_goal']}")


trigger_app = typer.Typer(help="Manage always-on triggers (schedule/webhook).")
app.add_typer(trigger_app, name="trigger")


@trigger_app.command("add")
def trigger_add(name: str = typer.Argument(...), goal: str = typer.Argument(...),
                kind: str = typer.Option("interval", "--kind", help="interval | daily | weekly | webhook"),
                seconds: int = typer.Option(3600, "--seconds"), at: str = typer.Option("09:00", "--at"),
                read_only: bool = typer.Option(False, "--read-only", help="Restrict the run to read-only tools."),
                workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Schedule a recurring task or register a webhook name."""
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    q = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
    spec = {"seconds": seconds, "at": at, "read_only": read_only}
    tid = q.add_trigger(name, kind, spec, goal)
    console.print(f"trigger {name} ({kind}) → {tid}")


@trigger_app.command("list")
def trigger_list(workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    q = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
    table = Table("name", "kind", "enabled", "next_run", "goal")
    for t in q.triggers():
        table.add_row(t["name"], t["kind"], str(bool(t["enabled"])),
                      time.strftime("%m-%d %H:%M", time.localtime(t["next_run"])) if t["next_run"] else "-",
                      (t["goal"] or "")[:60])
    console.print(table)


@trigger_app.command("run")
def trigger_run(name: str = typer.Argument(...), workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    """Enqueue a trigger's goal now (does not change its schedule)."""
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    q = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
    tr = q.webhook_trigger(name)
    if not tr:
        err_console.print(f"[red]trigger {name!r} not found[/]")
        raise typer.Exit(1)
    gid = q.enqueue(tr["goal"], source=f"manual:{name}", trigger_id=tr["id"],
                    dedupe_key=f"{tr['id']}:{int(time.time())}")
    console.print(f"queued {gid}" if gid else "duplicate pending goal; not queued")


@trigger_app.command("rm")
def trigger_rm(name: str = typer.Argument(...), workspace: Optional[str] = typer.Option(None, "--workspace")) -> None:
    from .daemon import GoalQueue
    cfg = _cfg(None, None, workspace)
    q = GoalQueue(Path(cfg.data_dir) / "daemon.sqlite")
    console.print("removed" if q.remove_trigger(name) else "not found")


def _parse_since(value: Optional[str]) -> Optional[float]:
    """Parse '90m' / '24h' / '7d' / 'YYYY-MM-DD' into an epoch cutoff."""
    if not value:
        return None
    import time as _time
    value = value.strip().lower()
    units = {"m": 60, "h": 3600, "d": 86400, "w": 604800}
    if value[-1:] in units and value[:-1].replace(".", "", 1).isdigit():
        return _time.time() - float(value[:-1]) * units[value[-1]]
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            return _time.mktime(_time.strptime(value, fmt))
        except ValueError:
            continue
    raise typer.BadParameter(f"cannot parse --since {value!r} (use 90m, 24h, 7d, or YYYY-MM-DD)")


@app.command("acp")
def acp_stdio(workspace: Path = typer.Option(..., "--workspace", exists=True, file_okay=False)):
    """Serve a trusted local ACP editor over stdio with read-only workspace tools."""
    try:
        from .acp_agent import serve
    except ModuleNotFoundError as exc:
        if exc.name != "acp":
            raise
        raise typer.BadParameter("Install Argo with the acp extra.") from None
    asyncio.run(serve(_cfg(None, None, str(workspace.resolve()))))


@app.command("claude-status")
def claude_status(workspace: Path = typer.Option(Path("."), "--workspace", exists=True, file_okay=False),
                  usage: bool = typer.Option(False, "--usage", help="Probe Claude Code plan windows (preview).")):
    """Check the Claude CLI authentication method without sending a prompt."""
    from .external import ExternalError, claude_auth_method
    try:
        from .claude_usage import probe
        method = claude_auth_method(workspace)
        allowance = asyncio.run(probe()) if usage and method == "claude.ai" else None
        typer.echo(json.dumps({"auth_method": method, "allowance": allowance}))
    except ExternalError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


@app.command("external")
def external_turn(kind: str, prompt: str, workspace: Path = typer.Option(Path("."), "--workspace", exists=True, file_okay=False),
                  program: Optional[str] = typer.Option(None, "--program"),
                  arg: Optional[list[str]] = typer.Option(None, "--arg"),
                  require_claude_login: bool = typer.Option(False, "--require-claude-login",
                      help="Stop unless the installed Claude CLI reports a claude.ai login. Cannot verify allowance."),
                  timeout: int = typer.Option(180, "--timeout", min=1)):
    """Run one turn in a trusted local claude, codex or acp CLI using its own account and permissions."""
    from .external import ExternalError, claude_auth_method, run_external
    try:
        if require_claude_login and (kind != "claude" or claude_auth_method(workspace) != "claude.ai"):
            raise ExternalError("Expected Claude Code with a claude.ai login. No prompt sent.")
        typer.echo(asyncio.run(run_external(kind, prompt, workspace, program=program, args=arg or [], timeout=timeout)))
    except ExternalError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


@app.command("captain")
def captain_batch(name: str, task: Optional[list[str]] = typer.Option(None, "--task"),
                  objective: Optional[str] = typer.Option(None, "--objective", help="Spend one planning turn to preview a graph."),
                  plan_file: Optional[Path] = typer.Option(None, "--plan", exists=True, dir_okay=False),
                  jobs: int = typer.Option(2, "--jobs", min=1, max=4),
                  tokens: int = typer.Option(16000, "--tokens", min=1),
                  workspace: Optional[str] = typer.Option(None, "--workspace"),
                  run: bool = typer.Option(False, "--run")):
    """Preview a named read-only batch. Repeat with --run to dispatch, or omit tasks for status."""
    from .captain import Captain
    try:
        captain = Captain(_cfg(None, None, workspace), name)
        with closing(captain.queue.db):
            if sum(bool(x) for x in (task, objective, plan_file)) > 1 or (objective and run):
                raise ValueError("Choose tasks, an objective preview, or a reviewed --plan file")
            if objective:
                plan = asyncio.run(captain.propose(objective, jobs, tokens))
            elif plan_file:
                plan = captain.checked(json.loads(plan_file.read_text(encoding="utf-8")))
            elif task:
                plan = captain.plan(task, jobs, tokens)
            else:
                typer.echo(json.dumps(captain.report(), indent=2))
                return
            typer.echo(json.dumps(asyncio.run(captain.run(plan)) if run else plan, indent=2))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None


@app.command("share")
def share_session(session: str, access: Path = typer.Option(..., "--access", exists=True, dir_okay=False),
                  project: str = typer.Option("", "--project"), port: int = typer.Option(3001, "--port"),
                  workspace: Optional[str] = typer.Option(None, "--workspace")):
    """Serve one live conversation for authorized viewers and commenters on loopback."""
    import uvicorn
    from .share import share_app
    try:
        application = share_app(_cfg(None, None, workspace), session, access, project)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    uvicorn.run(application, host="127.0.0.1", port=port, proxy_headers=False)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
