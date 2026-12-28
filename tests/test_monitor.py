import asyncio
from urllib.parse import urlsplit
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from argo.config import ArgoConfig
from argo.daemon import Daemon
from argo.monitor import health
from argo.server import create_app
from benchmarks.worker_monitor import run


def test_worker_replay(tmp_path):
    result = run(tmp_path)
    assert result["states"] == dict(initial="unknown", idle="online", busy="busy", lost="stale",
                                    stopped="stopped", two_workers="online")
    assert result["visible_failures"] == 1


async def test_report_while_busy(tmp_path, monkeypatch):
    worker = Daemon(ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data"), once=True)
    worker.queue.enqueue("Check release")
    monkeypatch.setattr("argo.monitor.PULSE_SECONDS", 0.01)

    observed = []

    async def execute(goal):
        before = health(worker.queue)["seen"]
        async with asyncio.timeout(2):
            while health(worker.queue)["seen"] <= before:
                await asyncio.sleep(0.01)
        observed.append(health(worker.queue)["state"])

    monkeypatch.setattr(worker, "_execute", execute)
    await worker.run()
    assert observed == ["busy"]
    assert health(worker.queue)["state"] == "stopped"


@pytest.mark.parametrize("width,theme", [(960, "light"), (1360, "dark")])
async def test_notification_desktop(tmp_path, width, theme):
    pw = pytest.importorskip("playwright.async_api")
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions")
    app = create_app(cfg, require_key="fixture")
    client = TestClient(app, client=("127.0.0.1", 2), headers={"Authorization":"Bearer fixture"})
    worker = Daemon(cfg)
    queue = worker.queue
    key = queue.add_trigger("Release audit", "interval", {"seconds":3600, "read_only":True},
                            "Inspect release files", desktop=True)
    due = queue.get_trigger(key)["next_run"]
    with patch("time.time", return_value=due+12):
        worker._enqueue_due()
        job = queue.claim_next("demo")
        queue.finish(job["id"], status="failed")
    worker._report("busy")
    aid = queue.request_approval(None, "write_file", {}, "check")
    remote = TestClient(app, client=("192.0.2.1", 2), headers=client.headers)
    assert not remote.get("/v1/inbox").json()["failures"]
    assert remote.post(f"/v1/inbox/{job['id']}/dismiss", json={}).status_code == 403
    errors = []

    async def route(r):
        url = urlsplit(r.request.url)
        if url.path.endswith("/updates"):
            return await r.fulfill(body="", content_type="text/event-stream")
        result = client.request(r.request.method, url.path + "?" + url.query, content=r.request.post_data)
        await r.fulfill(status=result.status_code, body=result.content, content_type=result.headers["content-type"])

    async with pw.async_playwright() as playwright, await playwright.chromium.launch() as browser:
        page = await browser.new_page(viewport=dict(width=width, height=850), color_scheme=theme)
        page.set_default_timeout(4500)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        await page.route("**/*", route)
        await page.goto("https://fixture.invalid/ui")
        await page.locator("#inbox-count", has_text="2").wait_for()
        await page.click("#jump")
        await page.click("#schedules-open")
        await page.locator("#worker-health", has_text="Busy").wait_for()
        await page.locator(".scheduled-run", has_text="+12s").wait_for()
        await page.click("#close-automations")
        await page.fill("#composer textarea", "Draft")
        await page.click("#inbox")
        await page.click(".run-alert button:first-child")
        await page.locator("#inbox-message", has_text="draft").wait_for()
        assert await page.input_value("#composer textarea") == "Draft"
        await page.click("#dismiss")
        await page.fill("#composer textarea", "")
        await page.click("#inbox")
        await page.wait_for_selector(".run-alert")
        assert await page.locator(".run-alert button:first-child").evaluate("e=>e.clientWidth>220 && e.clientHeight<100")
        assert await page.locator("#attention").evaluate("e=>e.scrollWidth<=e.clientWidth")
        await page.click(".run-alert button:first-child")
        await page.locator("#summary h1", has_text="Inspect release files").wait_for()
        assert job["id"] in await page.inner_text("#summary")
        await page.click("#inbox")
        await page.click(".run-alert button:last-child")
        await page.locator("#inbox-count", has_text="1").wait_for()
        assert not await page.locator(".run-alert").count()
        assert queue.approval_status(aid)["status"] == "pending" and not errors
