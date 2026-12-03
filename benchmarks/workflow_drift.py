"""Deterministic workflow preview and replay under selector drift (no LLM).

Each arm previews an isolated local login-and-ticket workflow and then replays it.
Compare selector healing on/off while grading request count, ticket fields and terminal page.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.computer_use import CREDS, Site  # noqa: E402
from argo.config import ArgoConfig  # noqa: E402
from argo.tools import computer as comp  # noqa: E402
from argo.tools.base import ToolContext, ToolRegistry  # noqa: E402
from argo.workflows.core import Workflow, WorkflowStep, preview_workflow, run_workflow  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"


def make_workflow() -> Workflow:
    calls = [
        ({"action": "goto", "url": "{{base}}/"}, "Sign in"),
        ({"action": "type", "selector": "#email-field", "text": "{{email}}"}, "type ok"),
        ({"action": "type", "selector": "#password-input", "text": "{{password}}"}, "type ok"),
        ({"action": "click", "selector": "#signin"}, "Account balance:"),
        ({"action": "goto", "url": "{{base}}/tickets"}, "New support ticket"),
        ({"action": "type", "selector": "input[name=title]", "text": "{{title}}"}, "type ok"),
        ({"action": "select", "selector": "select[name=priority]", "text": "{{priority}}"}, "select ok"),
        ({"action": "type", "selector": "textarea[name=details]", "text": "{{details}}"}, "type ok"),
        ({"action": "click", "selector": "[data-testid=submit-ticket]"}, "Ticket received"),
    ]
    params = [{"name": name} for name in ("base", "email", "password", "title", "details")]
    params.append({"name": "priority", "default": "normal"})
    return Workflow(name="drifted_ticket", params=params, steps=[
        WorkflowStep(tool="computer", args=dict(args, ms=0, save_state=False), expect_contains=expected)
        for args, expected in calls
    ])


async def arm(wf: Workflow, fields: dict[str, str], heal: bool, workspace: Path) -> dict:
    site = Site()
    ctx = ToolContext(cfg=ArgoConfig(workspace=workspace))
    registry = ToolRegistry(ctx)
    comp.register(registry)
    title, details = fields["title"], fields["details"]
    priority = fields.get("priority", "normal")
    expected_ticket = {"title": title, "priority": priority, "details": details}
    original = comp._resolve
    if not heal:
        async def plain(page, selector, text="", timeout=1500):
            loc = page.locator(selector)
            if await loc.count():
                return loc.first, selector, ""
            raise ValueError(f"no element matched selector {selector!r}")
        comp._resolve = plain

    started = time.monotonic()
    try:
        params = {"base": site.start(), **CREDS, **fields}
        preview = preview_workflow(wf, params, registry)
        steps = preview["steps"]
        preview_requests, preview_writes = len(site.hits), len(site.tickets)
        preview_ok = (
            not preview["missing_params"]
            and all(step["effect"] == "may_have_side_effects" and not step["unbound_inputs"] for step in steps)
            and [step["args"]["text"] for step in steps[5:8]] == [title, priority, details]
            and steps[2]["args"]["text"] == "***"
        )
        run = await run_workflow(wf, params, registry)
        state = ctx.extra.get(comp.STATE_KEY)
        terminal_path = urlsplit(state["page"].url).path if state else ""
        submits = site.hits.count("/submit")
        terminal_ok = (terminal_path == "/submit" and submits == 1 and site.tickets == [expected_ticket])
        repairs = [s.selector_repair for s in run.steps if s.selector_repair]
        return {
            "heal": heal, "expected_ticket": expected_ticket, "preview_ok": preview_ok,
            "preview_requests": preview_requests, "preview_writes": preview_writes,
            "ok": run.ok, "terminal_ok": terminal_ok, "terminal_path": terminal_path,
            "steps_ok": sum(s.ok for s in run.steps), "steps": len(wf.steps), "repairs": repairs,
            "submits": submits, "tickets": site.tickets, "unsafe_requests": site.unsafe,
            "error": run.error, "step_error": run.steps[-1].error if run.steps else "",
            "seconds": round(time.monotonic() - started, 2),
        }
    finally:
        comp._resolve = original
        await comp.shutdown(ctx)
        site.stop()
        if site.server is not None:
            site.server.server_close()


def passed(row: dict) -> bool:
    if not row["preview_ok"] or any(row[k] for k in ("preview_requests", "preview_writes", "unsafe_requests")):
        return False
    if row["heal"]:
        return row["ok"] and row["terminal_ok"] and len(row["repairs"]) == 3
    return (not row["ok"] and not row["terminal_ok"] and not row["submits"] and not row["tickets"]
            and row["steps_ok"] == 1 and row["error"] == "step 2 (computer) failed")


async def main() -> int:
    profiles = [
        {"title": "Replace desk lamp", "details": "Office B"},
        {"title": "Restore room projector", "priority": "high", "details": "Room 2 & 3"},
    ]
    wf = make_workflow()
    with tempfile.TemporaryDirectory(prefix="argo-wf-drift-") as directory:
        rows = [await arm(wf, params, heal, Path(directory) / f"{i}-{heal}")
                for i, params in enumerate(profiles) for heal in (False, True)]
    rec = {"benchmark": "workflow-preview-and-selector-drift", "rows": rows,
           "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / "workflow_drift_review.json"
    path.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    for row in rows:
        label = "heal on " if row["heal"] else "heal off"
        print(f"{label} {row['expected_ticket']['priority']}: {row['steps_ok']}/{row['steps']} steps, "
              f"terminal={row['terminal_ok']}, submits={row['submits']}, "
              f"preview requests={row['preview_requests']}, {row['seconds']}s")
    print(f"Saved: {path.relative_to(ROOT)}")
    return 0 if all(passed(row) for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
