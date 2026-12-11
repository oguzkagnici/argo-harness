"""Sandboxed code execution (F5): command wrapping, unavailable backends, and real bwrap isolation."""
from __future__ import annotations

import shutil
import socket
import threading
import venv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from argo.config import ArgoConfig
from argo.tools import shell
from argo.tools.base import ToolContext

needs_bwrap = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bubblewrap not installed")


@pytest.fixture
def sandbox_executables(monkeypatch):
    monkeypatch.setattr(shell.shutil, "which", lambda name: f"/usr/bin/{name}")


def cfg(tmp_path: Path, **kw) -> ArgoConfig:
    c = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "d", session_dir=tmp_path / "s",
                   index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                   spool_dir=tmp_path / "p")
    for key, value in kw.items():
        setattr(c, key, value)
    c.ensure_dirs()
    return c


def test_off_returns_the_command_unchanged(tmp_path):
    assert shell._wrap_command(cfg(tmp_path), ["echo", "hi"], tmp_path) == ["echo", "hi"]


def test_bwrap_wrapping_binds_only_the_workspace_and_drops_network(tmp_path, sandbox_executables):
    wrapped = shell._wrap_command(cfg(tmp_path, sandbox="bwrap"), ["echo", "hi"], tmp_path)
    assert wrapped[0].endswith("bwrap")
    assert "--unshare-net" in wrapped
    assert "--bind" in wrapped and str(tmp_path.resolve()) in wrapped
    assert wrapped[-3:] == ["--", "echo", "hi"]
    assert "-v" not in wrapped


def test_sandbox_network_allowed_omits_unshare_net(tmp_path, sandbox_executables):
    wrapped = shell._wrap_command(cfg(tmp_path, sandbox="bwrap", sandbox_network=True), ["true"], tmp_path)
    assert "--unshare-net" not in wrapped


def test_bad_backends_fail_loudly_instead_of_running_unsandboxed(tmp_path, sandbox_executables):
    with pytest.raises(shell.SandboxUnavailable):
        shell._wrap_command(cfg(tmp_path, sandbox="docker"), ["true"], tmp_path)  # no image
    with pytest.raises(shell.SandboxUnavailable):
        shell._wrap_command(cfg(tmp_path, sandbox="nsjail"), ["true"], tmp_path)
    d = shell._wrap_command(cfg(tmp_path, sandbox="docker", sandbox_image="argo-sbx:test"), ["true"], tmp_path)
    assert d[1:3] == ["run", "--rm"] and "--network" in d and d[d.index("--network") + 1] == "none"


@needs_bwrap
@pytest.mark.asyncio
async def test_bwrap_hides_host_files_and_blocks_network(tmp_path):
    workspace = tmp_path / "workspace"
    ctx = ToolContext(cfg=cfg(workspace, sandbox="bwrap"))
    (workspace / "inside.txt").write_text("ok", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside workspace", encoding="utf-8")

    inside = await shell._bash(ctx, "cat inside.txt")
    assert not inside.is_error and "ok" in inside.content

    out = await shell._bash(ctx, f"cat {outside}")
    assert out.is_error and "No such file" in out.content, out.content

    handler = type("H", (BaseHTTPRequestHandler,), {"do_GET": lambda self: (
        self.send_response(200), self.end_headers(), self.wfile.write(b"x")),
        "log_message": lambda *a: None})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        net = await shell._bash(ctx, f"exec 3<>/dev/tcp/127.0.0.1/{port} && echo OPENED")
        assert net.is_error and "OPENED" not in net.content
    finally:
        srv.shutdown()


@needs_bwrap
@pytest.mark.asyncio
@pytest.mark.parametrize("temp_venv", [False, True])
async def test_bwrap_run_code_executes_python(tmp_path, monkeypatch, temp_venv):
    workspace = tmp_path / "workspace"
    if temp_venv:
        env_path = tmp_path / "venv"
        venv.EnvBuilder(symlinks=True).create(env_path)
        interpreter = str(env_path / "bin" / "python")
        monkeypatch.setattr(shell.sys, "executable", interpreter)
        monkeypatch.setitem(shell.LANG_CMD, "python", ([interpreter], ".py"))
    ctx = ToolContext(cfg=cfg(workspace, sandbox="bwrap"))
    out = await shell._run_code(ctx, "print(6*7)", language="python")
    assert not out.is_error and "42" in out.content
