"""Use the packaged app with a real HTTP server and no model calls."""
import asyncio
import json
import socket
from pathlib import Path

import pytest
import uvicorn

from argo.config import ArgoConfig
from argo.core.types import Message, ToolCall
from argo.daemon import GoalQueue
from argo.server import create_app

pw = pytest.importorskip("playwright.async_api")


async def test_live_workspace(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from argo.core.agent import RunResult
    from argo.core.events import EventBus
    from argo.core.session import Session
    from argo.core.types import Usage
    from argo.llm.client import StreamDelta

    effects = []
    monkeypatch.setattr("argo.llm.chatgpt_plan.profile_dir", lambda: tmp_path / "chatgpt")
    monkeypatch.setattr("argo.llm.chatgpt_plan.check_registration", lambda label: 3)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")
    from argo.llm.chatgpt_plan import profile_dir
    profile_dir().mkdir(parents=True)
    (profile_dir() / "old.json").write_text(json.dumps({"client_id": "identifier", "subject": "private-account"}))

    class Chat:
        def __init__(self, cfg, approvals, on_delta, extra=None):
            self.cfg = cfg
            self.events = EventBus()
            self.on_delta = on_delta
            self.gate = approvals
            self.extra = extra
            self.memory = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def run(self, task, session, stream):
            assert stream and session is None
            if task == "Release notes":
                assert self.cfg.provider.api_key == "test-deepseek-key"
                assert self.cfg.provider.model == "model-one"
            self.session = sess = Session.create(self.cfg)
            sess.record("run_start", task=task)
            await self.on_delta(StreamDelta(text="Checking…"))
            if task == "Write notes":
                answer = await self.extra["ask_user"](SimpleNamespace(session=sess), "Which branch?")
                assert answer.content.endswith(": main")
            if await self.gate(SimpleNamespace(name="write_file"), {"path": "notes.txt"}, "Confirm write"):
                effects.append(task)
            sess.record("message", role="assistant", content="Saved notes.")
            sess.record("run_end", stop_reason="final", iterations=1)
            return RunResult("Saved notes.", sess.id, 1, Usage())

    monkeypatch.setattr("argo.server.Agent", Chat)
    async def catalog(self):
        return [{"id": "model-one", "supported_parameters": ["tools"]}]

    monkeypatch.setattr("argo.llm.client.LLMClient.models", catalog)
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path, session_dir=tmp_path / "sessions")
    cfg.session_dir.mkdir()
    events = [{"type": "run_start", "task": "<img src=x> Verify report"}]
    events.append({"type": "usage", "model": "demo", "total": 42})
    events += [{"type": "message", "role": "assistant", "content": f"answer {i}", "reasoning": "private"}
               for i in range(51)]
    (cfg.session_dir / "verify.jsonl").write_text("\n".join(map(json.dumps, events)))
    q = GoalQueue(tmp_path / "daemon.sqlite")
    parent = q.enqueue("Release checks")
    q.claim_next("owner")
    call = ToolCall("work", "delegate_goals", '{"tasks":["Inspect files"]}')
    q.delegate(parent, "owner", "verify", {"messages": [Message("assistant", tool_calls=[call])], "tool_calls": 0})
    child = q.claim_next("worker")["id"]
    q.request_approval(child, "write_file", {"secret": "do-not-show"}, "Confirm report output")
    app = create_app(cfg, require_key="fixture-key", approvals="all", manage_connections=True)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    await asyncio.sleep(0.01)
            address = f"http://127.0.0.1:{sock.getsockname()[1]}"
            async with pw.async_playwright() as playwright:
                browser = await playwright.chromium.launch()
                for width in (1440, 820, 390):
                    page = await browser.new_page(viewport={"width": width, "height": 850})
                    page.set_default_timeout(5000)
                    calls = []
                    page.on("request", lambda r: calls.append((r.method, r.url)))
                    await page.goto(address + "/ui")
                    await page.fill("#key", "invalid")
                    await page.click("#login button")
                    await page.get_by_text("Server key rejected.").wait_for()
                    assert "Inspect files" not in await page.content()
                    await page.fill("#key", "fixture-key")
                    await page.click("#login button")
                    await page.wait_for_selector("#summary h1")
                    assert await page.inner_text("h1") == "<img src=x> Verify report"
                    assert not await page.locator("article img").count()
                    await page.emulate_media(color_scheme="dark")
                    ink = "getComputedStyle(document.body).color"
                    dark = await page.evaluate(ink)
                    await page.click("#settings")
                    await page.click("[data-theme=light]")
                    await page.check("#reduce")
                    assert await page.locator("html").get_attribute("data-reduce") == ""
                    await page.uncheck("#reduce")
                    assert await page.evaluate(ink) != dark
                    await page.click("[data-theme=dark]")
                    assert await page.evaluate(ink) == dark
                    await page.click("[data-theme=system]")
                    assert await page.get_attribute("[data-theme=system]", "aria-pressed") == "true"
                    assert await page.evaluate(ink) == dark
                    await page.click("[data-pane=connections]")
                    assert await page.inner_text("#model") == cfg.provider.model
                    assert await page.evaluate("document.querySelector('dialog').scrollWidth <= document.querySelector('dialog').clientWidth")
                    await page.keyboard.press("Escape")
                    await page.click("#panel")
                    assert not await page.is_visible("#inspector")
                    assert await page.get_attribute("#panel", "aria-expanded") == "false"
                    await page.click("#panel")
                    assert await page.is_visible("#inspector")
                    assert await page.evaluate("document.body.scrollWidth") <= width
                    await page.context.set_offline(True)
                    await page.click("#refresh")
                    await page.get_by_text("Unavailable", exact=True).wait_for()
                    await page.context.set_offline(False)
                    await page.click("#refresh")
                    await page.wait_for_selector("#notice", state="hidden")
                    await page.click("#more")
                    await page.get_by_text("answer 0", exact=True).wait_for()
                    assert "42 tokens" in await page.inner_text("#events")
                    await page.click("[data-tab=goals]")
                    await page.get_by_text("Release checks", exact=False).first.click()
                    team = page.get_by_role("region", name="Delegated goals")
                    await team.locator(".task", has_text="Inspect files").click()
                    await page.locator("h1", has_text="Inspect files").wait_for()
                    await team.locator(".task", has_text="Release checks").click()
                    await page.locator("h1", has_text="Release checks").wait_for()
                    await page.locator("#inspector button", has_text=child).click()
                    await page.locator("h1", has_text="Inspect files").wait_for()
                    assert "answer 0" not in await page.inner_text("body")
                    await page.click("[data-tab=approvals]")
                    await page.get_by_text("Confirm report output").wait_for()
                    assert "do-not-show" not in await page.content()
                    assert await page.evaluate("localStorage.length + sessionStorage.length") == 0
                    assert all(method == "GET" and "fixture-key" not in url for method, url in calls)
                    if width == 390:
                        await page.click("#add-project")
                        await page.fill("#project-name", "Mobile project")
                        await page.click("#project-form button")
                        await page.get_by_text("No sessions yet").wait_for()
                        assert await page.evaluate("document.body.scrollWidth") <= width
                        await page.click("#settings")
                        await page.click("[data-theme=light]")
                        await page.reload()
                        await page.wait_for_selector("#key")
                        assert await page.evaluate(ink) != dark
                        assert "fixture-key" not in await page.evaluate("JSON.stringify(localStorage)")
                        await page.fill("#key", "fixture-key")
                        await page.click("#login button")
                        await page.wait_for_selector("#summary h1")
                        await page.select_option("#project", label="Mobile project")
                        await page.get_by_text("No sessions yet").wait_for()
                    await page.click("#lock")
                    assert await page.is_visible("#key")
                    assert "Inspect files" not in await page.content()
                    await page.close()
                await exercise_controls(browser, address, q, effects, server)
                await exercise_progress(browser, address, cfg)
                await browser.close()
        finally:
            server.should_exit = True
            await task
            q.db.close()


async def exercise_controls(browser, address, q, effects, server):
    page = await browser.new_page()
    page.set_default_timeout(7000)
    await page.goto(address + "/ui")
    await page.fill("#key", "fixture-key")
    await page.click("#login button")
    await page.click("#settings")
    assert not await page.is_checked("#progress-rows")
    await page.check("#progress-rows")
    await page.click("[data-pane=chat-options]")
    assert not await page.is_checked("#interactive")
    await page.check("#interactive")
    await page.click("#close-settings")
    goal = q.enqueue("Check live cursor")
    await page.click("[data-tab=goals]")
    await page.locator("h1", has_text="Check live cursor").wait_for()
    await page.click("#inspector .action")
    await page.get_by_role("button", name="Resume", exact=True).wait_for()
    assert q.goal_history(goal)["goal"]["status"] == "paused"
    await page.get_by_text("Live", exact=True).wait_for()
    # Sever the actual SSE socket. Browser offline emulation can leave open streams alive.
    for connection in list(server.server_state.connections):
        connection.transport.abort()
    await page.get_by_text("Reconnecting…", exact=True).wait_for()
    q.set_paused(goal, False)
    await page.locator("#summary .status", has_text="Pending").wait_for()
    assert await page.locator("#events [data-kind=resumed]").count() == 1
    await page.click("#new")
    await page.fill("textarea", "Write notes")
    await page.click("#composer button")
    await page.get_by_text("Checking…", exact=True).wait_for()
    waiting = page.locator("#items .needs-input", has_text="Write notes")
    await waiting.wait_for()
    assert await waiting.locator("small").text_content() == "Answer · Which branch?"
    height = (await waiting.bounding_box())["height"]
    await waiting.focus()
    assert (await waiting.bounding_box())["height"] == height
    assert "Which branch?" in await waiting.inner_text()
    await waiting.click()
    await page.fill("#answer", "main")
    assert not await page.get_by_role("button", name="Approve once").count()
    await page.get_by_role("button", name="Send answer").click()
    await page.locator("#answer").wait_for(state="detached")
    assert not effects
    await page.click("[data-tab=sessions]")
    await waiting.wait_for()
    await waiting.focus()
    assert await waiting.locator(".peek").is_visible()
    assert "Confirm write" in await waiting.inner_text()
    assert "notes.txt" not in await waiting.inner_text()
    await waiting.click()
    await page.get_by_text("Confirm write").wait_for()
    await page.get_by_role("button", name="Review request").click()
    await page.locator("pre", has_text="notes.txt").wait_for()
    await page.get_by_role("button", name="Approve once").dblclick()
    await page.wait_for_selector("#live", state="hidden")
    await page.click("[data-tab=sessions]")
    await page.get_by_text("Saved notes.").wait_for()
    assert effects == ["Write notes"]
    await page.locator("#items button", has_text="Write notes").locator("small", has_text="Done").wait_for()
    await page.click("#settings")
    await page.uncheck("#progress-rows")
    await page.click("#close-settings")
    await page.fill("textarea", "private draft")
    await page.locator("#inbox").focus()
    await page.keyboard.press("Alt+Shift+j")
    assert await page.input_value("textarea") == "private draft"
    await page.fill("#search", "private query")
    await page.click("#add-project")
    await page.fill("#project-name", "Argo release")
    await page.click("#project-form button")
    await page.get_by_text("No sessions yet").wait_for()
    project = await page.input_value("#project")
    assert project and not await page.is_visible("[data-tab=goals]")
    assert not await page.input_value("textarea") and not await page.input_value("#search")
    assert "Write notes" not in await page.content()
    await page.click("#billing")
    await page.locator("#connections summary").first.click()
    await page.fill("#alias", "office")
    await page.fill("#endpoint", "https://office.example/v1")
    await page.fill("#variable", "OFFICE_KEY")
    await page.click("#custom-form button")
    assert "[providers.office]" in await page.inner_text("#snippet")
    await page.locator("#connections summary").last.click()
    await page.fill("#connect-label", "old")
    await page.click("#connect-form button")
    await page.locator("#connect-status", has_text="3 models listed").wait_for()
    await page.fill("#rename", "work")
    await page.click("#rename-form button")
    await page.get_by_text("Registration renamed.").wait_for()
    assert "private-account" not in await page.content()
    await page.select_option("#provider", "DeepSeek")
    await page.click("#discover")
    await page.locator("#metadata", has_text="1 model").wait_for()
    await page.fill("#route-model", "model-one")
    assert "tools listed" in await page.inner_text("#metadata")
    assert "unknown" in await page.inner_text("#quota")
    await page.evaluate("""() => {
        management.rates = [{name:"DeepSeek", model:"model-one", requests:0, observed_at:1}];
        limits();
    }""")
    assert "Rate limits stale" in await page.inner_text("#quota")
    await page.select_option("#fallback", "DeepSeek")
    await page.fill("#backup-model", "review-model")
    await page.select_option("#prefer", "review")
    await page.select_option("#reserve", "DeepSeek")
    await page.fill("#last-model", "reserve-model")
    await page.check("#remember")
    await page.click("#route-form button:last-child")
    await page.wait_for_selector("#preferences", state="hidden")
    assert "model-one" in await page.inner_text("#billing")
    assert "test-deepseek-key" not in await page.content()
    await page.fill("textarea", "Release notes")
    await page.click("#composer button")
    await page.get_by_text("Checking…", exact=True).wait_for()
    await page.select_option("#project", "")
    await page.get_by_text("Saved notes.").wait_for()
    assert "Checking…" not in await page.content()
    assert "Server default" in await page.inner_text("#billing")
    await page.click("[data-tab=approvals]")
    await page.get_by_text("Confirm report output").wait_for()
    assert "Confirm write" not in await page.content()
    # Two simultaneous decisions, one in a different project. Navigate both ways without acting.
    await page.keyboard.press("Alt+Shift+j")
    await page.get_by_text("Confirm write").wait_for()
    assert await page.input_value("#project") == project
    await page.keyboard.press("Alt+Shift+j")
    await page.get_by_text("Confirm report output").wait_for()
    assert await page.input_value("#project") == ""
    assert effects == ["Write notes"]
    # A request can disappear after the inbox snapshot. Do not substitute the live one.
    async def stale_inbox(route):
        await route.fulfill(json={"count": 1, "items": [{"id": "expired", "project": ""}]})

    await page.route("**/v1/inbox", stale_inbox)
    await page.keyboard.press("Alt+Shift+j")
    await page.get_by_text("Request no longer pending").wait_for()
    assert not await page.get_by_role("button", name="Review request").count()
    await page.unroute("**/v1/inbox", stale_inbox)
    await page.click("#inbox")
    await page.locator("#decisions button", has_text="Argo release").click()
    assert "model-one" in await page.inner_text("#billing")
    await page.get_by_text("Confirm write").wait_for()
    await page.get_by_role("button", name="Review request").click()
    await page.get_by_role("button", name="Approve once").click()
    await page.wait_for_selector("#live", state="hidden")
    await page.click("[data-tab=sessions]")
    await page.locator("h1", has_text="Release notes").wait_for()
    assert effects == ["Write notes", "Release notes"]
    await page.click("#lock")
    assert "Argo release" not in await page.content()
    await page.fill("#key", "fixture-key")
    await page.click("#login button")
    await page.select_option("#project", project)
    await page.locator("h1", has_text="Release notes").wait_for()
    assert "model-one" in await page.inner_text("#billing")
    assert "reserve-model" in await page.inner_text("#billing")
    assert "alternate first for review" in await page.inner_text("#billing")
    assert await page.evaluate("localStorage.length + sessionStorage.length") == 0
    await page.select_option("#project", "")
    first = q.enqueue("Survey files", source="captain:demo")
    last = q.enqueue("Synthesize findings", source="captain:demo")
    with q.db:
        q.db.execute("INSERT INTO captain_edges VALUES(?,?)", (last, first))
    await page.click("[data-tab=goals]")
    await page.locator("#items button", has_text="Synthesize findings").click()
    await page.locator("#mission", has_text="Blocked").wait_for()
    assert q.claim_next("test", batch="captain:demo")["id"] == first
    q.finish(first, result="done", worker_id="test")
    await page.locator("#mission", has_text="1 of 2 complete").wait_for()
    assert "Blocked" not in await page.inner_text("#mission")
    await page.locator("#mission button", has_text="Survey files").click()
    await page.locator("h1", has_text="Survey files").wait_for()
    await page.close()


def test_prototype_and_live_mark_match():
    root = Path(__file__).resolve().parents[1]
    svg = (root / "argo/ui/argo.svg").read_text()
    assert svg == (root / "docs/gui/argo.svg").read_text()
    assert svg.replace("\n", "") in (root / "docs/gui/index.html").read_text()


async def exercise_progress(browser, address, cfg):
    """Compare latest completed action visibility with identical desktop histories."""
    import os
    import time

    now = time.time() + 100
    for i in range(30):
        events = [dict(type="run_start", task="Review changes"),
                  dict(type="tool", name="read_file", is_error=True),
                  dict(type="tool", name="edit_file" if i % 2 else "grep_files", result="private-result"),
                  dict(type="run_end", stop_reason="final")]
        path = cfg.session_dir / f"review{i}.jsonl"
        path.write_text("\n".join(map(json.dumps, events)))
        os.utime(path, (now + i, now + i))
    for width in (1024, 1440):
        page = await browser.new_page(viewport={"width": width, "height": 850})
        page.set_default_timeout(5000)
        await page.goto(address + "/ui")
        await page.fill("#key", "fixture-key")
        await page.click("#login button")
        rows = page.locator("#items button")
        await rows.nth(29).wait_for()
        assert await rows.locator("small").all_text_contents() == ["Completed"] * 30
        heights = await rows.evaluate_all("els => els.map(e => e.offsetHeight)")
        await page.click("#settings")
        await page.check("#progress-rows")
        await page.click("#close-settings")
        assert await rows.locator("small").all_text_contents() == ["Done · File edit", "Done · Text search"] * 15
        assert await rows.evaluate_all("els => els.map(e => e.offsetHeight)") == heights
        assert "private-result" not in await page.locator("#items").inner_text()
        await rows.nth(4).focus()
        await page.evaluate("drawList()")
        assert await rows.nth(4).evaluate("el => el === document.activeElement")
        await page.close()
