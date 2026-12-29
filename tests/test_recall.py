import asyncio
from contextlib import closing
import json
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
import pytest

from argo.config import ArgoConfig
from argo.memory.store import MemoryStore
from argo.projects import Projects
from argo.recall import inspect_memory, search_history
from argo.server import create_app
from benchmarks.desktop_recall import run


def test_replay(tmp_path):
    assert run(tmp_path)["inspector_links"] == 3


def test_partial_and_symlinks(tmp_path):
    path = tmp_path / "log.jsonl"
    path.write_text('broken\n{"type":"tool","result":"Ticket 542"}\n')
    assert search_history(tmp_path, "542")["partial"]
    assert not search_history(tmp_path, "542", budget=6)["items"]
    path.write_text(json.dumps(dict(type="message", role="user", content="ß" * 300 + "Target")))
    result = search_history(tmp_path, "target")
    assert not result["partial"] and "Target" in result["items"][0]["excerpt"]
    path.rename(tmp_path / "external")
    path.symlink_to(tmp_path / "external")
    assert not search_history(tmp_path, "target")["items"]
    with pytest.raises(ValueError):
        inspect_memory(path)


async def test_memory_visibility(tmp_path):
    path = tmp_path / "memory.sqlite"
    with closing(MemoryStore(path)) as store:
        await store.add("future", generation=1)
        store.archive(await store.add("archived"))
        await store.add("Bearer privateCredential123", source_ref="Bearer sensitiveValue")
        rows = inspect_memory(path)["items"]
        assert len(rows) == 1
        assert rows[0]["text"] == rows[0]["source_ref"] == "Bearer ***"


@pytest.mark.parametrize("width,theme", [(960, "light"), (1360, "dark")])
async def test_desktop_recall(tmp_path, width, theme):
    pw = pytest.importorskip("playwright.async_api")
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions")
    client = TestClient(create_app(cfg))
    registry = Projects(cfg)
    key = registry.create("Atlas")["id"]
    scope = registry.scope(key)
    scope.session_dir.mkdir()
    for i in range(32):
        events = [dict(type="run_start", task="Deployment guidelines" if not i else f"Review {i}"),
                  dict(type="tool", name="read_file", result="Archived <img> checklist" if not i else "Current")]
        (scope.session_dir / f"chat{i}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    with closing(MemoryStore(scope.memory_db)) as store:
        old = await store.add("Run smoke tests on staging before shipping.", title="Release checks",
                              source="Session", source_ref="chat0")
        new = await store.add("Run smoke tests and verify the build manifest.", title="Release verification")
        store.supersede(old, new)
    started, release = asyncio.Event(), asyncio.Event()
    errors = []

    async def route(r):
        url = urlsplit(r.request.url)
        if r.request.post_data and "delay" in r.request.post_data:
            started.set()
            await release.wait()
        result = client.request(r.request.method, url.path + "?" + url.query, content=r.request.post_data)
        await r.fulfill(status=result.status_code, body=result.content, content_type=result.headers["content-type"])

    async with pw.async_playwright() as playwright, await playwright.chromium.launch() as browser:
        page = await browser.new_page(viewport={"width": width, "height": 840}, color_scheme=theme)
        page.set_default_timeout(4000)
        page.on("pageerror", lambda err: errors.append(str(err)))
        await page.route("**/*", route)
        await page.goto("https://fixture.invalid/ui")
        await page.select_option("#project", key)
        await page.locator("#items button").first.wait_for()
        await page.keyboard.press("Control+k")
        await page.fill("#query", "Archived")
        await page.press("#history-open", "Enter")
        await page.wait_for_selector("#records button")
        assert await page.locator("#phrase").evaluate("el => el.clientWidth > 300")
        await page.check("#archive")
        await page.locator("#recall-status", has_text="1 match").wait_for()
        assert await page.locator("#archive").is_checked()
        assert "<img>" in await page.inner_text("#records") and not await page.locator("#records img").count()
        await page.click("#records button")
        await page.locator("#summary h1", has_text="Deployment guidelines").wait_for()
        await page.click("#jump")
        await page.click("#history-open")
        await page.fill("#phrase", "delay")
        await page.press("#phrase", "Enter")
        await asyncio.wait_for(started.wait(), timeout=3)
        await page.keyboard.press("Escape")
        await page.click("#jump")
        await page.click("#notes-open")
        await page.wait_for_selector("#records summary")
        release.set()
        await page.click("[data-status=superseded]")
        await page.click("#records summary")
        text = await page.inner_text("#records")
        assert "chat0" in text and new in text and "Atlas" in await page.inner_text("#scope-label")
        assert await page.locator("#records details").count() == 1
        assert await page.locator("#recall").evaluate("el => el.scrollWidth <= el.clientWidth")
        await page.keyboard.press("Escape")
        assert not await page.inner_text("#records") and not errors


def test_archive_updates(tmp_path):
    from benchmarks.archive_search import changes

    changes(tmp_path)


def test_archive_api(tmp_path, monkeypatch):
    import sqlite3
    from argo.recall import ArchiveSearch

    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions")
    client = TestClient(create_app(cfg, require_key="test"))
    cfg.session_dir.mkdir()
    path = cfg.session_dir / "archived.jsonl"
    path.write_text('{"type":"tool","result":"Build 550"}\n')
    url = "/v1/history/search"
    body = {"query": "build", "archive": True}
    assert client.post(url, json=body).status_code == 401
    client.headers["Authorization"] = "Bearer test"
    result = client.post(url, json=body).json()
    assert result["items"][0]["id"] == "archived"
    assert "engine" not in client.post(url, json=dict(body, archive="false")).json()
    assert client.post(url, json=dict(body, query="55")).json()["engine"] == "scan"

    def unsupported(*args):
        raise sqlite3.OperationalError("missing tokenizer")

    monkeypatch.setattr(ArchiveSearch, "_indexed", unsupported)
    fallback = client.post(url, json=body).json()
    assert fallback["engine"] == "scan" and fallback["items"] == result["items"]


def test_archive_limits(tmp_path):
    from argo.recall import ArchiveSearch

    archive = ArchiveSearch()
    archive.budget = 200
    path = tmp_path / "chat.jsonl"
    path.write_text('{"type":"tool","result":"First"}\n' + "x" * 200)
    for _ in range(2):
        result = archive.search(tmp_path, "first")
        assert result["partial"] and len(result["items"]) == 1
    path.unlink()
    path.symlink_to(tmp_path / "nonexistent")
    assert not archive.search(tmp_path, "first")["items"]


def test_replaced_during_index_build(tmp_path, monkeypatch):
    from argo import recall

    path = tmp_path / "chat.jsonl"
    path.write_text('{"type":"tool","result":"before"}\n')
    original = recall._observations

    def replace(stream, state):
        yield from original(stream, state)
        path.write_text('{"type":"tool","result":"after"}\n')

    monkeypatch.setattr(recall, "_observations", replace)
    index = recall.ArchiveSearch()
    result = index.search(tmp_path, "before")
    if result["engine"] == "scan":
        pytest.skip("SQLite trigram tokenizer unavailable")
    assert result["partial"] and not result["items"]
    assert index.search(tmp_path, "after")["items"]


@pytest.mark.parametrize("incremental", [True, False])
def test_archive_session_replacement(tmp_path, incremental):
    from argo.recall import ArchiveSearch

    archive = ArchiveSearch()
    if incremental and not archive.incremental:
        pytest.skip("SQLite contentless-delete unavailable")
    archive.incremental = incremental
    path = tmp_path / "edited.jsonl"
    path.write_text('{"type":"tool","result":"before"}\n')
    (tmp_path / "fixed.jsonl").write_text('{"type":"tool","result":"stable"}\n')
    if archive.search(tmp_path, "before")["engine"] == "scan":
        pytest.skip("SQLite trigram tokenizer unavailable")
    original = archive.db
    path.write_text('{"type":"tool","result":"after"}\n')
    assert not archive.search(tmp_path, "before")["items"]
    assert (archive.db is original) == incremental
    assert archive.search(tmp_path, "after")["items"][0]["id"] == "edited"
    path.unlink()
    assert not archive.search(tmp_path, "after")["items"]
    assert archive.search(tmp_path, "stable")["items"][0]["id"] == "fixed"


def test_archive_churn(tmp_path):
    import sqlite3
    import sys
    if sys.platform != "linux" or sqlite3.sqlite_version_info < (3, 43, 0):
        pytest.skip("Linux SQLite contentless-delete replay")
    from benchmarks.archive_churn import run

    result = run(tmp_path)
    assert result["final_bytes"] < result["initial_bytes"] * 2
