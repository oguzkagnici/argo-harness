from contextlib import closing
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from argo.memory.store import MemoryStore
from argo.server import create_app
from benchmarks.usage_memory import fixture, run


def test_usage_and_memory_replay(tmp_path):
    assert run(tmp_path)["total"]["tokens"] == 1520


@pytest.mark.parametrize("width,theme", [(960, "light"), (1360, "dark")])
async def test_usage_and_memory_desktop(tmp_path, width, theme):
    pw = pytest.importorskip("playwright.async_api")
    cfg, scope, key = fixture(tmp_path)
    client = TestClient(create_app(cfg, require_key="fixture"), client=("127.0.0.1", 1))
    with closing(MemoryStore(scope.memory_db)) as store:
        note = await store.add("Verify the staged build.", title="Release checklist", source="Chat", source_ref="job0")
    errors = []

    async def route(r):
        url = urlsplit(r.request.url)
        response = client.request(r.request.method, url.path + "?" + url.query, content=r.request.post_data,
                                  headers={"Authorization": "Bearer fixture"})
        await r.fulfill(status=response.status_code, body=response.content, content_type=response.headers["content-type"])

    async with pw.async_playwright() as playwright, await playwright.chromium.launch() as browser:
        page = await browser.new_page(viewport={"width": width, "height": 850}, color_scheme=theme)
        page.set_default_timeout(5000)
        page.on("pageerror", lambda err: errors.append(str(err)))
        await page.route("**/*", route)
        await page.goto("https://fixture.invalid/ui")
        await page.select_option("#project", key)
        await page.locator("#items button").first.wait_for()
        await page.keyboard.press("Control+k")
        await page.click("#usage-open")
        await page.click("[data-group=providers]")
        assert "custom:harbor" in await page.inner_text("#records")
        assert "Priced only" in await page.inner_text("#usage-totals")
        assert await page.locator("#recall").evaluate("el=>el.scrollWidth <= el.clientWidth")
        await page.click("[data-group=sessions]")
        assert "Prepare release" in await page.inner_text("#records")
        await page.keyboard.press("Escape")
        await page.click("#jump")
        await page.click("#notes-open")
        await page.click("#records summary")
        await page.click(".note-actions button:text('Edit')")
        await page.fill(".note-actions textarea", "Validate the release package.")
        await page.click(".note-actions button:text('Save')")
        await page.locator("#records .excerpt", has_text="Validate").wait_for(state="attached")
        await page.click("#note-undo button")
        await page.locator("#records .excerpt", has_text="Verify").wait_for(state="attached")
        await page.click("#records summary")
        await page.click(".note-actions button:text('Archive')")
        await page.locator("#records summary", has_text="Archived").wait_for()
        await page.click("#records summary")
        await page.click(".note-actions button:text('Restore')")
        await page.locator("#records summary", has_text="Active").wait_for()
        with closing(MemoryStore(scope.memory_db)) as store:
            store.update(note, title="Newer")
            await page.click("#note-undo button")
            await page.locator("#recall-status", has_text="rejected").wait_for()
            assert store.get(note).status == "active" and store.get(note).title == "Newer"
        await page.keyboard.press("Escape")
        assert not await page.is_visible("#note-undo") and not errors


def test_partial_usage_and_incomplete_pricing(tmp_path):
    from argo.usage_view import usage_view

    (tmp_path / "chat.jsonl").write_text(
        '{"type":"usage","model":"flash","prompt":10,"completion":5}\n'
        '{"type":"usage","model":"flash","prompt":4,"total":12}\n'
        '{"type":"usage","model":"flash","prompt":3,"total":3}\n'
        'incomplete line')
    result = usage_view(tmp_path, {"flash": {"input": 1}})
    assert result["partial"]
    assert result["total"]["tokens"] == 30 and result["total"]["unpriced"] == 2
    assert result["total"]["priced_usd"] == 0.000003


def test_keyless_inspector_is_read_only(tmp_path):
    cfg, scope, key = fixture(tmp_path)
    client = TestClient(create_app(cfg), client=("127.0.0.1", 1))
    params = {"project_id": key}
    assert not client.get("/v1/memory/inspect", params=params).json()["writable"]
    assert client.post("/v1/memory/change", params=params, json={}).status_code == 403
    assert not scope.memory_db.exists()


async def test_two_editors_one_revision(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from argo.recall import change_memory, inspect_memory

    _, scope, _ = fixture(tmp_path)
    with closing(MemoryStore(scope.memory_db)) as store:
        ident = await store.add("original")
    rev = inspect_memory(scope.memory_db, writable=True)["items"][0]["revision"]

    def edit(text):
        try:
            change_memory(scope.memory_db, dict(action="edit", revision=rev, id=ident, title=text, text=text))
        except ValueError:
            return None
        return text

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = list(filter(None, pool.map(edit, ["first", "second"])))
    assert winners == [inspect_memory(scope.memory_db)["items"][0]["text"]]
