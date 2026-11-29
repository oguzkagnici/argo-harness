"""Offline tests for the X11 desktop tool: argument validation, command shapes, and safety defaults."""
from __future__ import annotations

import base64
from pathlib import Path

import pytest

from argo.config import ArgoConfig
from argo.tools import desktop
from argo.tools.base import ToolContext, ToolRegistry


def ctx(tmp_path: Path, display: str = ":99") -> ToolContext:
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "d", session_dir=tmp_path / "s",
                     index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                     spool_dir=tmp_path / "p", desktop_display=display)
    cfg.ensure_dirs()
    return ToolContext(cfg=cfg)


@pytest.fixture
def recorder(monkeypatch):
    calls: list[list[str]] = []

    async def fake_run(cmd, display, timeout=20.0):
        calls.append([str(c) for c in cmd])
        if cmd[0] == "import":
            Path(cmd[-1]).write_bytes(b"\x89PNG\r\n\x1a\nfakepng")
        if cmd[:2] == ["xdotool", "getdisplaygeometry"]:
            return 0, "1280 800\n", ""
        if cmd[:2] == ["xdotool", "search"]:
            return 0, "Terminal\nSettings\n", ""
        return 0, "", ""

    async def fake_geometry(display):
        return 1280, 800

    monkeypatch.setattr(desktop, "_run", fake_run)
    monkeypatch.setattr(desktop, "_geometry", fake_geometry)
    monkeypatch.setattr(desktop.shutil, "which", lambda name: f"/usr/bin/{name}")
    return calls


@pytest.mark.asyncio
async def test_screenshot_returns_image_and_window_list(tmp_path, recorder):
    out = await desktop._desktop(ctx(tmp_path), "screenshot")
    assert not out.is_error
    assert "1280x800" in out.content and "Terminal" in out.content
    assert out.metadata["image"].startswith("data:image/png;base64,")
    assert base64.b64decode(out.metadata["image"].split(",", 1)[1]).startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_click_types_and_keys_build_expected_commands(tmp_path, recorder):
    c = ctx(tmp_path)
    assert not (await desktop._desktop(c, "click", x=10, y=20)).is_error
    assert recorder[-1] == ["xdotool", "mousemove", "10", "20", "click", "--repeat", "1", "1"]
    assert not (await desktop._desktop(c, "double_click", x=5, y=6, button=3)).is_error
    assert recorder[-1][-2:] == ["2", "3"]
    assert not (await desktop._desktop(c, "type", text="hello world")).is_error
    assert recorder[-1][:2] == ["xdotool", "type"]
    assert not (await desktop._desktop(c, "key", key="ctrl+c")).is_error
    assert recorder[-1] == ["xdotool", "key", "--clearmodifiers", "ctrl+c"]


@pytest.mark.asyncio
async def test_unsafe_or_invalid_arguments_are_rejected(tmp_path, recorder):
    c = ctx(tmp_path)
    assert (await desktop._desktop(c, "click", x=5000, y=10)).is_error
    assert (await desktop._desktop(c, "click")).is_error
    assert (await desktop._desktop(c, "button", x=1, y=1)).is_error
    assert (await desktop._desktop(c, "key", key="Return; rm -rf /")).is_error
    assert (await desktop._desktop(c, "type", text="x" * (desktop.MAX_TEXT + 1))).is_error
    assert all(cmd[0] != "rm" for cmd in recorder)


@pytest.mark.asyncio
async def test_no_display_is_a_clear_error(tmp_path, recorder, monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    out = await desktop._desktop(ctx(tmp_path, display=""), "screenshot")
    assert out.is_error and "No X display" in out.content

    monkeypatch.setattr(desktop.shutil, "which", lambda name: None)
    out = await desktop._desktop(ctx(tmp_path), "click", x=1, y=1)
    assert out.is_error and "xdotool" in out.content


def test_desktop_is_registered_as_mutating(tmp_path):
    reg = ToolRegistry(ctx(tmp_path))
    desktop.register(reg)
    tool = reg.tools["desktop"]
    assert tool.read_only is False, "desktop input must go through the approval/danger path"
    assert "screenshot" in tool.parameters["properties"]["action"]["enum"]
