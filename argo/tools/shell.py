"""Code execution tools: run_code (python/node/bash) and bash, with timeouts and output limits."""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from ..core.types import ToolResult
from .base import ToolContext, ToolRegistry, truncate_output

LANG_CMD = {
    "python": ([sys.executable or "python3"], ".py"),
    "python3": ([sys.executable or "python3"], ".py"),
    "node": (["node"], ".mjs"),
    "javascript": (["node"], ".mjs"),
    "bash": (["bash"], ".sh"),
    "sh": (["bash"], ".sh"),
}


class SandboxUnavailable(RuntimeError):
    pass


def _python_root() -> Path | None:
    """The interpreter's real install tree (uv puts it under /home/.../uv/python), needed inside bwrap."""
    try:
        import sysconfig
        stdlib = Path(sysconfig.get_paths()["stdlib"]).resolve()
        return stdlib.parent.parent
    except Exception:  # noqa: BLE001
        return None


def _wrap_command(cfg: Any, cmd: list[str], workdir: Path, *, readonly_bwrap: bool = False) -> list[str]:
    """Return the command wrapped in the configured sandbox (or unchanged for "off").

    bwrap: user/pid/ipc/uts/cgroup namespaces, read-only /usr /bin /lib /etc, only the workspace writable, a
    private /tmp and /dev, and no network unless ``sandbox_network`` is set. Anything not bound is simply absent
    inside the sandbox, so host secrets outside the workspace are unreachable.
    """
    mode = (getattr(cfg, "sandbox", "off") or "off").lower()
    if mode in ("", "off"):
        return cmd
    ws = Path(cfg.workspace).resolve()
    work = Path(workdir).resolve()
    if mode == "bwrap":
        exe = shutil.which("bwrap")
        if not exe:
            raise SandboxUnavailable("sandbox=bwrap requires bubblewrap (apt-get install bubblewrap)")
        args = [exe, "--die-with-parent", "--new-session", "--unshare-user", "--unshare-pid",
                "--unshare-ipc", "--unshare-uts", "--unshare-cgroup"]
        if not getattr(cfg, "sandbox_network", False):
            args.append("--unshare-net")
        for d in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc"):
            if Path(d).exists():
                args += ["--ro-bind", d, d]
        # Bind the interpreter install tree, the venv, and the *resolved* interpreter directory so the command's
        # `python` (often a venv symlink whose real target lives elsewhere) resolves inside the sandbox. Broader
        # binds are applied first and narrower overlapping ones are skipped.
        py = _python_root()
        venv_root = Path(sys.executable).parent.parent
        real_bin = Path(sys.executable).resolve().parent
        candidates: set[str] = set()
        for cand in (py, venv_root, real_bin):
            if cand is None:
                continue
            s = str(cand)
            if not Path(s).exists() or s.startswith(("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc")):
                continue
            if s == str(ws) or s.startswith(str(ws) + os.sep):
                continue
            candidates.add(s)
        binds: list[str] = []
        for s in sorted(candidates, key=len):
            if any(s == b or s.startswith(b + os.sep) for b in binds):
                continue
            binds.append(s)
        args += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/dev/shm"]
        for s in binds:
            args += ["--ro-bind", s, s]
        args += ["--ro-bind" if readonly_bwrap else "--bind", str(ws), str(ws)]
        args += ["--chdir", str(work), "--"] + cmd
        return args
    if mode == "docker":
        exe = shutil.which("docker")
        if not exe:
            raise SandboxUnavailable("sandbox=docker requires the docker CLI")
        image = getattr(cfg, "sandbox_image", "") or ""
        if not image:
            raise SandboxUnavailable("sandbox=docker requires sandbox_image in the config")
        args = [exe, "run", "--rm", "--network", "none" if not getattr(cfg, "sandbox_network", False) else "bridge",
                "-v", f"{ws}:{ws}", "-w", str(work), "-u", f"{os.getuid()}:{os.getgid()}", image]
        return args + cmd
    raise SandboxUnavailable(f"unknown sandbox mode {mode!r} (off | bwrap | docker)")


async def _exec(cmd: list[str], cwd: Path, timeout: float, env: dict | None = None,
                stdin: str | None = None) -> tuple[int, str, str]:
    full_env = {**os.environ, "PYTHONUNBUFFERED": "1", "NO_COLOR": "1", **(env or {})}
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=str(cwd), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.PIPE if stdin else None, env=full_env,
        start_new_session=True,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin.encode() if stdin else None), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            os.killpg(os.getpgid(proc.pid), 9)
        except ProcessLookupError:
            pass
        await proc.wait()
        raise
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def _format(exit_code: int, out: str, err: str, duration: float) -> str:
    parts = [f"exit_code: {exit_code}  duration: {duration:.2f}s"]
    if out:
        parts.append(f"--- stdout ---\n{out.rstrip()}")
    if err:
        parts.append(f"--- stderr ---\n{err.rstrip()}")
    if not out and not err:
        parts.append("(no output)")
    return "\n".join(parts)


async def _run_code(ctx: ToolContext, code: str, language: str = "python", timeout: int = 120,
                    cwd: str | None = None, env: dict | None = None) -> ToolResult:
    lang = language.lower()
    if lang not in LANG_CMD:
        return ToolResult(f"Unsupported language {language}. Use one of {sorted(LANG_CMD)}.", is_error=True)
    cmd, ext = LANG_CMD[lang]
    workdir = ctx.resolve(cwd or ".")
    workdir.mkdir(parents=True, exist_ok=True)
    fd, path = tempfile.mkstemp(suffix=ext, dir=str(workdir), prefix="_argo_run_")
    os.close(fd)
    script = Path(path)
    script.write_text(code, encoding="utf-8")
    started = time.monotonic()
    try:
        wrapped = _wrap_command(ctx.cfg, cmd + [str(script)], workdir)
    except SandboxUnavailable as exc:
        try:
            script.unlink()
        except OSError:
            pass
        return ToolResult(f"Sandbox unavailable: {exc}", is_error=True)
    try:
        exit_code, out, err = await _exec(wrapped, workdir, min(timeout, ctx.cfg.policy.max_shell_timeout), env)
    except asyncio.TimeoutError:
        return ToolResult(f"Execution timed out after {timeout}s", is_error=True)
    finally:
        try:
            script.unlink()
        except OSError:
            pass
    text = _format(exit_code, out, err, time.monotonic() - started)
    text, meta = truncate_output(ctx, text, 30_000, label="run_code")
    return ToolResult(text, is_error=exit_code != 0, metadata=meta or {})


async def _bash(ctx: ToolContext, command: str, timeout: int = 120, cwd: str | None = None,
                env: dict | None = None) -> ToolResult:
    workdir = ctx.resolve(cwd or ".")
    started = time.monotonic()
    try:
        wrapped = _wrap_command(ctx.cfg, ["bash", "-lc", command], workdir)
    except SandboxUnavailable as exc:
        return ToolResult(f"Sandbox unavailable: {exc}", is_error=True)
    try:
        exit_code, out, err = await _exec(wrapped, workdir,
                                          min(timeout, ctx.cfg.policy.max_shell_timeout), env)
    except asyncio.TimeoutError:
        return ToolResult(f"Command timed out after {timeout}s: {command[:200]}", is_error=True)
    text = _format(exit_code, out, err, time.monotonic() - started)
    text, meta = truncate_output(ctx, text, 30_000, label="bash")
    return ToolResult(text, is_error=exit_code != 0, metadata=meta or {})


def register(reg: ToolRegistry) -> None:
    def params(props: dict, required: list[str] | None = None) -> dict:
        return {"type": "object", "properties": props, "required": required or []}

    reg.add(
        "run_code",
        "Write a code snippet to a temp file in the workspace, execute it, and return stdout/stderr/exit code. "
        "Use for calculations, data analysis, generating files, and testing. State persists only via files.",
        params({"code": {"type": "string"}, "language": {"type": "string", "enum": sorted(LANG_CMD), "default": "python"},
                "timeout": {"type": "integer", "default": 120}, "cwd": {"type": "string"},
                "env": {"type": "object", "additionalProperties": {"type": "string"}}}, ["code"]),
        _run_code, read_only=False, timeout=320, category="shell",
    )
    reg.add(
        "bash",
        "Run a shell command in the workspace. Prefer run_code for scripts. Returns stdout/stderr/exit code.",
        params({"command": {"type": "string"}, "timeout": {"type": "integer", "default": 120},
                "cwd": {"type": "string"}, "env": {"type": "object", "additionalProperties": {"type": "string"}}}, ["command"]),
        _bash, read_only=False, timeout=320, category="shell",
    )
    reg.add(
        "which",
        "Check whether an executable exists on PATH (e.g. python, node, libreoffice, ffmpeg).",
        params({"name": {"type": "string"}}, ["name"]),
        lambda ctx, name: ToolResult(f"{name}: {shutil.which(name) or 'not found'}"),
        read_only=True,
    )
