from urllib.parse import urlsplit

from fastapi.testclient import TestClient
import pytest

from argo.config import ArgoConfig
from argo.daemon import Daemon, GoalQueue
from argo.server import create_app
from benchmarks.schedule_replay import poll, run


def test_occurrences(tmp_path):
    assert run(tmp_path) == dict(before_restart=0, restart=1, interval=2, stale=1,
                                next_due=720, late=1, approval=1, decision="pending")


API = "/v1/automations"
CREATE = dict(action="create", kind="interval", name="Release audit", goal="Review checks", minutes=10)


def local(root):
    cfg = ArgoConfig(workspace=root, data_dir=root / "data", session_dir=root / "sessions")
    app = create_app(cfg, require_key="fixture")
    client = TestClient(app, client=("127.0.0.1", 2), headers={"Authorization": "Bearer fixture"})
    return client, Daemon(cfg)


def test_schedule_boundaries(tmp_path):
    client, worker = local(tmp_path)
    remote = TestClient(client.app, client=("192.0.2.1", 1), headers=client.headers)
    assert remote.get(API).status_code == remote.post(API, json=CREATE).status_code == 403
    assert TestClient(client.app).get(API).status_code == 401
    assert client.post(API, params={"project_id":"other"}, json=CREATE).status_code == 403
    for bad in [dict(kind="webhook"), dict(minutes=-1), dict(kind="daily", at="25:00"), dict(minutes=True)]:
        assert client.post(API, json={**CREATE, **bad}).status_code == 400
    tid = client.post(API, json=CREATE).json()["id"]
    assert client.post(API, json=CREATE).status_code == 409
    assert client.post("/v1/triggers", json=CREATE).status_code == 409
    assert client.post("/hooks/Release%20audit").status_code == 404
    queue = worker.queue
    row = client.get(API).json()["schedules"][0]
    assert row["spec"]["read_only"] and row["id"] == tid
    other = GoalQueue(queue.path, tmp_path / "elsewhere")
    assert not other.due_triggers(row["next_run"])
    assert not other.fire_due(row)
    assert client.post(API, json=dict(row, action="pause")).status_code == 200
    poll(worker, row["next_run"])
    assert not queue.list_goals()
    assert client.post(API, json=dict(row, action="remove")).status_code == 409
    paused = client.get(API).json()["schedules"][0]
    assert client.post(API, json=dict(paused, action="resume")).status_code == 200
    poll(worker, queue.get_trigger(tid)["next_run"])
    assert not other.claim_next("other")
    active = client.get(API).json()["schedules"][0]
    assert client.post(API, json=dict(active, action="remove")).status_code == 200
    assert not queue.get_trigger(tid)
    assert queue.claim_next("owner")["schedule_workspace"] == queue.workspace


@pytest.mark.parametrize("width,theme", [(960, "light"), (1360, "dark")])
async def test_schedule_desktop(tmp_path, width, theme):
    pw = pytest.importorskip("playwright.async_api")
    client, worker = local(tmp_path)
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
        await page.wait_for_selector("#jump")
        await page.keyboard.press("Control+k")
        await page.click("#schedules-open")
        await page.click("#add-schedule")
        await page.fill("#schedule-name", "Release audit")
        await page.fill("#schedule-goal", "Review the changelog and identify missing release checks.")
        await page.select_option("#schedule-kind", "interval")
        await page.click("#schedule-form button:text('Create schedule')")
        await page.click("button:text-is('Pause')")
        await page.click("button:text-is('Resume')")
        await page.wait_for_selector(".schedule button:text-is('Pause')")
        queue = worker.queue
        row = client.get(API).json()["schedules"][0]
        for i, status in enumerate(("done", "failed")):
            poll(worker, row["next_run"] + i * 3600)
            goal = queue.claim_next("fixture")
            assert queue.finish(goal["id"], status=status)
        await page.click("#reload-schedules")
        await page.locator("#schedule-status", has_text="Needs attention").wait_for()
        assert await page.locator(".scheduled-run").count() == 2
        assert await page.locator("#automations").evaluate("e=>e.scrollWidth<=e.clientWidth")
        await page.click(".scheduled-run:has-text('Failed')")
        await page.locator("#summary h1", has_text="Review the changelog").wait_for()
        assert goal["id"] in await page.inner_text("#summary")
        await page.click("#jump")
        await page.click("#schedules-open")
        await page.click("button:text-is('Remove')")
        await page.click("button:text-is('Confirm removal')")
        await page.locator("#schedule-status", has_text="No desktop schedules").wait_for()
        assert not errors and len(queue.list_goals()) == 2


def test_concurrent_poll(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    client, worker = local(tmp_path)
    tid = client.post(API, json=CREATE).json()["id"]
    queue = worker.queue
    with queue.db:
        queue.db.execute("UPDATE triggers SET next_run=600 WHERE id=?", (tid,))
    barrier = Barrier(2)

    def fire(_):
        other = GoalQueue(queue.path, tmp_path)
        try:
            snapshot = other.due_triggers()[0]
            barrier.wait(timeout=10)
            return other.fire_due(snapshot)
        finally:
            other.db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert len(list(filter(None, pool.map(fire, range(2))))) == 1
    assert len(queue.list_goals()) == 1


def test_daily_wall_clock_across_dst(tmp_path, monkeypatch):
    import time
    if not hasattr(time, "tzset"):
        pytest.skip("needs local timezone control")
    queue = GoalQueue(tmp_path / "queue")
    try:
        with monkeypatch.context() as env:
            env.setenv("TZ", "EST5EDT,M3.2.0,M11.1.0")
            time.tzset()
            now = time.mktime((2026, 3, 7, 10, 0, 0, 0, 0, -1))
            due = queue._next_run("daily", {"at": "09:00"}, now)
            assert time.localtime(due)[2:5] == (8, 9, 0)
    finally:
        time.tzset()
