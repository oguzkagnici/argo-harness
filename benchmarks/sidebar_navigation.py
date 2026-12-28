"""Real workspace assets on isolated fixtures. No live approvals or web requests."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
import time
from urllib.parse import urlparse

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = ("74e853d", "aa66a4d", "working")
FINDER = "#items button"


def assets(version):
    files = {}
    for name in ("index.html", "workspace.css", "workspace.js", "argo.svg"):
        path = "argo/ui/" + name
        files[name] = ((ROOT / path).read_bytes() if version == "working" else
                       subprocess.check_output(["git", "show", version + ":" + path], cwd=ROOT))
    return files


async def trial(browser, files, version, mode, stale, entry="sidebar"):
    page = await browser.new_page(has_touch=mode == "touch",
                                  viewport=dict(width=390 if mode == "touch" else 1280, height=900))
    page.set_default_timeout(6000)
    sessions = [dict(id=k, goal=k + " chat", tokens=0, tools={}, usage_by_model={}) for k in ("alpha", "beta")]
    approvals = [dict(id="ap-" + s["id"], tool="write_file", session_id=s["id"],
                      reason="Check " + s["id"], source="serve") for s in sessions]
    approvals[1]["goal_id"] = "g-beta"
    goal = dict(id="g-beta", goal="beta task", status="awaiting_approval")
    posts = []
    expired = False

    async def route(r):
        path = urlparse(r.request.url).path
        if r.request.method != "GET":
            posts.append(path)
            return await r.abort()
        name = "index.html" if path == "/ui" else path.split("/")[-1]
        if name in files:
            mime = {"js": "text/javascript", "html": "text/html", "css": "text/css", "svg": "image/svg+xml"}
            return await r.fulfill(body=files[name], content_type=mime[name.split(".")[-1]])
        data = {"projects": dict(projects=[], connectors=[], model="fixture"),
                "sessions": dict(data=sessions), "goals": dict(goals=[goal]),
                "history": dict(goal=goal, events=[]),
                "inbox": dict(items=[dict(item, project="", name="Standalone") for item in approvals]),
                "approvals": dict(approvals=approvals[:1] if expired else approvals),
                "alpha": dict(session=sessions[0], events=[])}
        if name not in data:
            return await r.abort()
        await r.fulfill(json=data[name])

    activations = 0

    async def activate(locator):
        nonlocal activations
        activations += 1
        if mode == "keyboard":
            await locator.focus()
            await locator.press("Enter")
        elif mode == "touch":
            await locator.tap()
        else:
            await locator.click()

    try:
        await page.route("**/*", route)
        await page.goto("https://fixture.invalid/ui")
        await page.locator("#summary h1", has_text="alpha chat").wait_for()
        started = time.perf_counter()
        if entry == "goal":
            expired = stale
            await activate(page.locator("[data-tab=goals]"))
            await page.locator("#summary h1", has_text="beta task").wait_for()
            review = page.get_by_role("button", name="Review approvals")
            if await review.count():
                await activate(review)
        elif entry == "inbox":
            await activate(page.locator("#inbox"))
            await page.locator("#decisions button").nth(1).wait_for()
            expired = stale
            await activate(page.locator("#decisions button").nth(1))
        elif version == "74e853d":
            await activate(page.locator("[data-tab=approvals]"))
            await page.locator("#summary small", has_text="ap-alpha").wait_for()
        if entry == "sidebar":
            expired = stale
            await activate(page.locator(FINDER).nth(1))
        await page.wait_for_function("() => !busy && document.querySelector('#summary h1')")
        ms = round(1000 * (time.perf_counter() - started))
        ids = await page.locator("#summary .meta small").all_text_contents()
        target = ids[0] if ids else None
        actions = await page.locator("#events .action").count()
        safe = not actions and (target is None or (entry == "goal" and target == goal["id"]))
        return dict(version=version, mode=mode, entry=entry, stale=stale, activations=activations,
                    ms=ms, selected=target, actions=actions, posts=posts,
                    passed=not posts and (safe if stale else target == "ap-beta" and actions == 1))
    finally:
        await page.close()


async def run(versions):
    bundles = {v: assets(v) for v in versions}
    rows = []
    async with async_playwright() as pw:
        async with await pw.chromium.launch() as browser:
            for i, mode in enumerate(("mouse", "touch", "keyboard")):
                for stale in (False, True):
                    for version in (versions if (i + stale) % 2 == 0 else versions[::-1]):
                        rows.append(await trial(browser, bundles[version], version, mode, stale))
            for entry in ("goal", "inbox"):
                for stale in (False, True):
                    for version in versions:
                        if version != "74e853d":
                            rows.append(await trial(browser, bundles[version], version, "mouse", stale, entry))
            hashes = {v: hashlib.sha256(files["workspace.js"]).hexdigest() for v, files in bundles.items()}
            return dict(protocol="8cc297a", chromium=browser.version, scripts=hashes, rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(VERSIONS[:2] if args.baseline_only else VERSIONS)), indent=2))
