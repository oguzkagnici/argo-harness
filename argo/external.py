"""Local, one-turn external agents. The installed program owns authentication and billing."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import signal


class ExternalError(Exception):
    pass


def command(kind: str, program: str | None, args: list[str]) -> list[str]:
    if kind == "acp" and program:
        return [program, *args]
    if program or args:
        raise ExternalError("Only ACP takes an explicit program and arguments.")
    if kind == "claude":
        return ["claude", "-p", "--output-format", "json", "--tools", "", "--permission-mode", "dontAsk"]
    if kind == "codex":
        return ["codex", "exec", "--sandbox", "read-only", "--ephemeral", "--skip-git-repo-check", "--json", "-"]
    raise ExternalError("Choose claude, codex or acp with --program.")


async def _line(proc):
    line = await proc.stdout.readline()
    if not line:
        raise ExternalError("Agent disconnected before completion.")
    value = json.loads(line)
    if not isinstance(value, dict):
        raise ExternalError("Malformed agent response.")
    return value


async def _acp(proc, cwd, prompt):
    """ACP v1 client without filesystem, terminal, or tool approval capabilities."""
    chunks = []
    session = None

    async def send(**frame):
        proc.stdin.write((json.dumps({"jsonrpc": "2.0", **frame}) + "\n").encode())
        await proc.stdin.drain()

    async def request(seq, method, params):
        await send(id=seq, method=method, params=params)
        while True:
            frame = await _line(proc)
            if frame.get("jsonrpc") != "2.0":
                raise ExternalError("Invalid ACP version.")
            if "method" in frame:
                if "id" in frame:
                    if frame["method"] == "session/request_permission":
                        await send(id=frame["id"], result={"outcome": {"outcome": "cancelled"}})
                    else:
                        await send(id=frame["id"], error={"code": -32601, "message": "Unsupported method"})
                elif frame["method"] == "session/update":
                    data = frame["params"]
                    if session is None or data.get("sessionId") != session:
                        raise ExternalError("Unexpected ACP session.")
                    update = data["update"]
                    if update["sessionUpdate"] == "agent_message_chunk" and update["content"]["type"] == "text":
                        chunks.append(update["content"]["text"])
                continue
            if frame.get("id") != seq or "error" in frame or not isinstance(frame.get("result"), dict):
                raise ExternalError("ACP request failed or response out of sequence.")
            return frame["result"]

    init = await request(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
    if init.get("protocolVersion") != 1:
        raise ExternalError("Agent does not support ACP v1.")
    session = (await request(2, "session/new", {"cwd": str(cwd), "mcpServers": []}))["sessionId"]
    if not isinstance(session, str) or not session:
        raise ExternalError("Missing ACP session.")
    try:
        result = await request(3, "session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": prompt}]})
    except asyncio.CancelledError:
        proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": "session/cancel",
                                     "params": {"sessionId": session}}) + "\n").encode())
        raise
    if result.get("stopReason") != "end_turn":
        raise ExternalError("ACP turn incomplete.")
    return "".join(chunks)


async def _native(proc, kind, prompt):
    proc.stdin.write(prompt.encode())
    await proc.stdin.drain()
    proc.stdin.close()
    if kind == "claude":
        result = json.loads(await proc.stdout.read())
        if result.get("is_error") or result.get("subtype") != "success":
            raise ExternalError("Claude Code did not complete the turn.")
        answer = result["result"]
    else:
        answer = ""
        while True:
            event = await _line(proc)
            if event["type"] in ("error", "turn.failed"):
                raise ExternalError("Codex turn failed.")
            if event["type"] == "item.completed" and event["item"]["type"] == "agent_message":
                answer = event["item"]["text"]
            if event["type"] == "turn.completed":
                break
        await proc.stdout.read()
    if await proc.wait():
        raise ExternalError("Agent exited unsuccessfully.")
    return answer


async def run_external(kind: str, prompt: str, workspace: Path, *, program=None, args=(), timeout=180) -> str:
    argv = command(kind, program, list(args))
    cwd = workspace.resolve(strict=True)
    if not prompt.strip():
        raise ExternalError("Empty prompt.")
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=cwd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, start_new_session=os.name == "posix", limit=4 * 1024 * 1024)
    except OSError:
        raise ExternalError("Cannot start the installed agent. Check the program and workspace.") from None
    try:
        async with asyncio.timeout(timeout):
            answer = await (_acp(proc, cwd, prompt) if kind == "acp" else _native(proc, kind, prompt))
            if not isinstance(answer, str) or not answer.strip():
                raise ExternalError("Agent returned no text.")
            return "".join(c for c in answer if c.isprintable() or c in "\n\t")
    except (ValueError, KeyError, TypeError, OSError, AttributeError):
        raise ExternalError("Agent response invalid, disconnected or timed out. No retry.") from None
    finally:
        if proc.returncode is None:
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()


def claude_auth_method(workspace: Path) -> str:
    """Read only the documented method enum from the installed CLI's status output."""
    import subprocess

    try:
        result = subprocess.run(["claude", "auth", "status"], cwd=workspace.resolve(strict=True),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=10, check=False)
        status = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise ExternalError("Claude Code status unavailable. Check the installed CLI.") from None
    method = status.get("authMethod") if isinstance(status, dict) else None
    if result.returncode == 1 and method == "none":
        return "none"
    if result.returncode or method not in ("claude.ai", "oauth_token", "api_key", "api_key_helper", "third_party"):
        raise ExternalError("Claude Code sign-in method unconfirmed.")
    return method
