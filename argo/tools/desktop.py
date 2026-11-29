"""Desktop control for X11 (OSWorld-shaped GUI tasks).

The browser tool covers the web; this drives a real X display: screenshot, mouse click, typing and keys. It is a
*mutating* tool, so the approval policy and danger checks apply exactly as they do for shell writes. There is no
arbitrary-command surface: arguments are a fixed action enum, bounded coordinates, and validated key names.

Backends: ImageMagick `import -window root` for screenshots and `xdotool` for input (both standard X11 utilities).
Set the display with the DISPLAY env var or ``desktop_display`` in the config.

Literature/pattern: OSWorld's agents observe a screenshot and emit mouse/keyboard primitives; keeping the
action space that small is also what makes replay and safety auditing tractable.
"""
from __future__ import annotations

import asyncio
import base64
import os
import re
import shutil
import time
from pathlib import Path

from ..core.types import ToolResult
from .base import ToolContext, ToolRegistry

ACTIONS = ("screenshot", "click", "double_click", "move", "type", "key", "scroll", "window_list")
_KEY_RE = re.compile(r"^(?:[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*)$")
MAX_TEXT = 2000


def _display(ctx: ToolContext) -> str:
    return (getattr(ctx.cfg, "desktop_display", "") or os.environ.get("DISPLAY") or "").strip()


def _env(display: str) -> dict[str, str]:
    return {**os.environ, "DISPLAY": display}


async def _run(cmd: list[str], display: str, timeout: float = 20.0) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(*cmd, env=_env(display),
                                               stdout=asyncio.subprocess.PIPE,
                                               stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "", "timeout"
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


def _shot_dir(ctx: ToolContext) -> Path:
    d = Path(ctx.cfg.workspace) / ".argo" / "desktop"
    d.mkdir(parents=True, exist_ok=True)
    return d


async def _geometry(display: str) -> tuple[int, int]:
    code, out, _ = await _run(["xdotool", "getdisplaygeometry"], display)
    if code == 0 and out.strip():
        try:
            w, h = out.split()[:2]
            return int(w), int(h)
        except ValueError:
            pass
    return 1280, 800


async def _windows(display: str) -> list[str]:
    code, out, _ = await _run(["xdotool", "search", "--onlyvisible", "--name", "", "getwindowname", "%@"], display)
    if code != 0:
        return []
    names = [line.strip() for line in out.splitlines() if line.strip()]
    return names[:20]


def _validate(x: int | None, y: int | None, width: int, height: int) -> str:
    if x is None or y is None:
        return "click/move need integer x and y pixel coordinates"
    if not (0 <= int(x) < width and 0 <= int(y) < height):
        return f"coordinates ({x}, {y}) are outside the {width}x{height} screen"
    return ""


async def _desktop(ctx: ToolContext, action: str, x: int | None = None, y: int | None = None,
                   text: str = "", key: str = "", button: int | str = 1, amount: int = 3) -> ToolResult:
    action = (action or "").lower().strip()
    if action not in ACTIONS:
        return ToolResult(f"Unknown action {action!r}. Use: {', '.join(ACTIONS)}", is_error=True)
    display = _display(ctx)
    if not display:
        return ToolResult("No X display. Start Xvfb (e.g. `Xvfb :99 -screen 0 1280x800x24 &`) and set DISPLAY or "
                          "desktop_display in the config.", is_error=True)
    if not shutil.which("xdotool"):
        return ToolResult("xdotool is not installed (apt-get install xdotool).", is_error=True)
    if action == "screenshot" and not shutil.which("import"):
        return ToolResult("ImageMagick `import` is not installed (apt-get install imagemagick).", is_error=True)
    width, height = await _geometry(display)
    try:
        if action == "window_list":
            names = await _windows(display)
            return ToolResult(f"Display {display} {width}x{height}\nVisible windows:\n"
                              + ("\n".join(f"- {n}" for n in names) or "- (none)"))
        if action == "screenshot":
            path = _shot_dir(ctx) / f"desktop_{int(time.time() * 1000)}.png"
            code, _, err = await _run(["import", "-window", "root", str(path)], display, timeout=30)
            if code != 0 or not path.exists():
                return ToolResult(f"screenshot failed: {err.strip()[:300]}", is_error=True)
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            names = await _windows(display)
            return ToolResult(f"Screen {width}x{height} (display {display}). Screenshot: {path}\nWindows: "
                              + (", ".join(names) or "(none)")
                              + "\nCoordinates are pixels measured from the top-left of this screenshot.",
                              metadata={"image": f"data:image/png;base64,{data}", "screenshot": str(path)})
        if action in ("click", "double_click", "move"):
            bad = _validate(x, y, width, height)
            if bad:
                return ToolResult(bad, is_error=True)
            if action == "move":
                code, out, err = await _run(["xdotool", "mousemove", str(int(x)), str(int(y))], display)
            else:
                repeat = "2" if action == "double_click" else "1"
                btn = str(button if isinstance(button, int) else 1)
                if btn not in ("1", "2", "3"):
                    return ToolResult("button must be 1 (left), 2 (middle) or 3 (right)", is_error=True)
                code, out, err = await _run(["xdotool", "mousemove", str(int(x)), str(int(y)), "click",
                                             "--repeat", repeat, btn], display)
            if code != 0:
                return ToolResult(f"{action} failed: {err.strip()[:300]}", is_error=True)
            return ToolResult(f"{action} at ({int(x)}, {int(y)}) ok.")
        if action == "type":
            if not text:
                return ToolResult("type needs text", is_error=True)
            if len(text) > MAX_TEXT:
                return ToolResult(f"text is too long ({len(text)} > {MAX_TEXT} chars)", is_error=True)
            code, _, err = await _run(["xdotool", "type", "--delay", "20", "--", text], display, timeout=60)
            if code != 0:
                return ToolResult(f"type failed: {err.strip()[:300]}", is_error=True)
            return ToolResult(f"typed {len(text)} characters into the focused window.")
        if action == "key":
            if not key or not _KEY_RE.match(key):
                return ToolResult("key must look like 'Return', 'ctrl+c', or 'alt+F4'", is_error=True)
            code, _, err = await _run(["xdotool", "key", "--clearmodifiers", key], display)
            if code != 0:
                return ToolResult(f"key failed: {err.strip()[:300]}", is_error=True)
            return ToolResult(f"pressed {key}.")
        if action == "scroll":
            n = max(1, min(20, int(amount)))
            btn = "4" if int(amount) >= 0 else "5"
            if x is not None and y is not None:
                bad = _validate(x, y, width, height)
                if bad:
                    return ToolResult(bad, is_error=True)
                await _run(["xdotool", "mousemove", str(int(x)), str(int(y))], display)
            code, _, err = await _run(["xdotool", "click", "--repeat", str(n), btn], display)
            if code != 0:
                return ToolResult(f"scroll failed: {err.strip()[:300]}", is_error=True)
            return ToolResult(f"scrolled {n} notch(es) {'up' if btn == '4' else 'down'}.")
    except Exception as exc:  # noqa: BLE001
        return ToolResult(f"desktop {action} error: {type(exc).__name__}: {exc}", is_error=True)
    return ToolResult("unreachable", is_error=True)


def register(reg: ToolRegistry) -> None:
    reg.add(
        "desktop",
        "Control an X11 desktop: take a screenshot (returns an image you can see + window list), then click at "
        "pixel coordinates, type text, press keys, scroll, or move the mouse. Mutating: it can change the screen, "
        "so confirm destructive-looking UI (delete/submit buttons) before clicking. Coordinates are pixels in the "
        "last screenshot, measured from its top-left.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "x": {"type": "integer", "description": "pixel x from the left edge"},
            "y": {"type": "integer", "description": "pixel y from the top edge"},
            "text": {"type": "string", "description": "text to type into the focused widget"},
            "key": {"type": "string", "description": "key chord, e.g. Return, Tab, ctrl+c"},
            "button": {"type": "integer", "enum": [1, 2, 3], "default": 1},
            "amount": {"type": "integer", "description": "scroll notches (negative = down)"},
        }, "required": ["action"]},
        _desktop, read_only=False, timeout=120, max_output=20_000,
    )
