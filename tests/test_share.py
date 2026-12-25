import asyncio
import json
import socket

import pytest
import uvicorn
from fastapi.testclient import TestClient

from argo.config import ArgoConfig
from argo.core.session import Session
from argo.core.types import Message
from argo.share import share_app


@pytest.fixture
def shared(tmp_path):
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path, session_dir=tmp_path / "sessions")
    session = Session.create(cfg, session_id="release")
    session.log_message(Message("assistant", "hello", reasoning="internal note"))
    session.record("tool", result="private tool")
    access = tmp_path / "roles.json"
    access.write_text(json.dumps({"session": session.id, "members": [
        {"name": "alice", "role": "viewer", "token": "a"*40},
        {"name": "bob", "role": "commenter", "token": "b"*40}]}))
    access.chmod(0o600)
    return share_app(cfg, session.id, access), access


def test_single_session_permissions(shared):
    app, acl = shared
    client = TestClient(app)
    assert client.get("/thread").status_code == 401
    client.headers["Authorization"] = "Bearer " + "a"*40
    page = client.get("/thread")
    assert "hello" in page.text and "private" not in page.text and "internal" not in page.text
    payload = {"message": "Looks good", "nonce": "request-one"}
    assert client.post("/comment", json=payload).status_code == 403
    client.headers["Authorization"] = "Bearer " + "b"*40
    assert client.post("/comment", json=payload).json()["added"]
    assert not client.post("/comment", json=payload).json()["added"]
    assert len(client.get("/thread").json()["comments"]) == 1
    assert client.post("/v1/agent", json={}).status_code == 404
    acl.unlink()
    assert client.post("/comment", json=payload).status_code == 401
    assert client.get("/thread").status_code == 401


async def test_two_guests(shared):
    pw = pytest.importorskip("playwright.async_api")
    app, acl = shared
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        job = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    await asyncio.sleep(.01)
            async with pw.async_playwright() as runtime:
                browser = await runtime.chromium.launch()
                alice, bob = await browser.new_page(), await browser.new_page()
                for page, letter in ((alice, "a"), (bob, "b")):
                    page.set_default_timeout(12000)
                    await page.goto(f"http://127.0.0.1:{sock.getsockname()[1]}/")
                    await page.fill("#key", letter*40)
                    await page.click("#login button")
                    await page.get_by_text("hello", exact=False).wait_for()
                assert not await alice.is_visible("#reply")
                await bob.fill("textarea", "Ready to review")
                await bob.click("#reply button")
                await alice.get_by_text("Ready to review", exact=False).wait_for()
                acl.unlink()
                await alice.wait_for_selector("#view", state="hidden")
                assert "Ready to review" not in await alice.content()
                await browser.close()
        finally:
            server.should_exit = True
            await job
