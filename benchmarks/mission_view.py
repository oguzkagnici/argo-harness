"""Compare real workspace navigation with synthetic mission snapshots."""
import argparse
import asyncio
import json
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from .sidebar_navigation import assets

BASE = "695f7e8"


def nodes():
    return [dict(id="a", title="Inspect config", status="done", needs=[], session_id="chat-a",
                 started_at=100, finished_at=185, usage=[dict(model="model-a", tokens=420)]),
            dict(id="b", title="Review tests", status="awaiting_approval", needs=[], approval_id="ap-b"),
            dict(id="c", title="Combine findings", status="pending", needs=["a", "b"])]


async def trial(browser, files, width, version):
    page = await browser.new_page(viewport=dict(width=width, height=860), has_touch=width < 500,
                                  color_scheme="dark" if width < 500 else "light")
    page.set_default_timeout(6000)
    mission = dict(name="Release review", nodes=nodes())
    approvals = [dict(id="other", goal_id="other", tool="move_file"), dict(id="ap-b", goal_id="b", tool="write_file")]
    session = dict(id="chat-a", goal="Worker history", tokens=420, tools={}, usage_by_model={})
    posts = []

    async def route(r):
        path = urlparse(r.request.url).path
        if r.request.method != "GET":
            posts.append(path)
            return await r.abort()
        name = "index.html" if path == "/ui" else path.split("/")[-1]
        if name in files:
            mime = {"js": "text/javascript", "html": "text/html", "css": "text/css", "svg": "image/svg+xml"}
            return await r.fulfill(body=files[name], content_type=mime[name.split(".")[-1]])
        goals = [dict(n, goal=n["title"]) for n in reversed(mission["nodes"])]
        if name == "history":
            row = next(g for g in goals if g["id"] == path.split("/")[-2])
            return await r.fulfill(json=dict(goal=dict(row, mission=mission), events=[]))
        if name == "updates":
            return await r.fulfill(body="", content_type="text/event-stream")
        data = {"projects": dict(projects=[], connectors=[], model="test"),
                "sessions": dict(data=[session]), "chat-a": dict(session=session, events=[]),
                "goals": dict(goals=goals), "approvals": dict(approvals=approvals)}
        await r.fulfill(json=data[name])

    async def activate(button):
        if width < 500:
            await button.tap()
        else:
            await button.focus()
            await button.press("Enter")

    async def select_root():
        await page.click("[data-tab=goals]")
        await page.locator("#summary h1", has_text="Combine findings").wait_for()

    try:
        await page.route("**/*", route)
        await page.goto("https://fixture.invalid/ui")
        await page.locator("#summary h1").wait_for()
        result = dict(version=version, width=width, posts=posts)
        for goal, title, jump, old, key in [
                ("a", "Inspect config", "Session", "View session", "chat-a"),
                ("b", "Review tests", "Review", "Review approvals", "ap-b")]:
            await select_root()
            graph = page.locator("#mission")
            if goal == "a":
                if version == "working":
                    await graph.locator('[data-goal="c"] .task').focus()
                    highlighted = await graph.locator(".worker.prerequisite").evaluate_all(
                        "items => items.map(item => item.dataset.goal).sort()")
                    assert highlighted == ["a", "b"], highlighted
                    await graph.locator('[data-goal="a"] .task').focus()
                    assert not await graph.locator(".worker.prerequisite").count()
                content = await graph.inner_text()
                result["metrics"] = all(t in content for t in ("model-a", "420 tokens", "1m 25s"))
                result["overflow"] = await page.evaluate("""() => [document.documentElement,document.querySelector('main'),
                  document.querySelector('#mission')].some(el => el.scrollWidth > el.clientWidth + 1)""")
            direct = graph.get_by_role("button", name=f"{jump} · {title}", exact=True)
            if await direct.count():
                await activate(direct)
                count = 1
            else:
                await activate(graph.locator("button", has_text=title))
                await activate(page.get_by_role("button", name=old, exact=True))
                count = 2
            await page.locator("#summary .meta small", has_text=key).wait_for()
            result[jump] = count
        await select_root()
        result["replay"] = await page.evaluate("""async () => {
          watch?.abort()
          const node = lists.goals.find(g => g.id === 'c')
          const workers = [...lists.goals].reverse()
          let failed, complete
          api = async () => ({})
          consume = async (response, receive) => {
            for (const [head,status] of [[1,'pending'], [2,'failed'], [3,'done'], [2,'failed']]) {
              workers[1].status = status
              node.status = status==='done'?'done':'pending'
              const goal = {...node, mission:{name:'Fixture',nodes:workers}}
              receive('goal',JSON.stringify({head,after:null,events:[],goal}))
              const text = document.querySelector('#mission').innerText
              if (head===2 && !complete) failed = text.includes('#2 (Failed)')
              if (head===3) complete = text.includes('3 of 3 complete')
            }
            watch.abort()
          }
          await follow(0)
          return {failed, complete, final: document.querySelector('#summary .status').textContent}
        }""")
        if version != BASE:
            await page.reload()
            await page.locator("#summary h1").wait_for()
            await select_root()
            approvals.pop()
            await activate(page.locator('[data-goal="b"] .jump'))
            await page.get_by_text("Request no longer pending").wait_for()
            result["stale_safe"] = await page.locator("#events .action").count() == 0
        return result
    finally:
        await page.close()


async def run(candidate=None, compare=True):
    bundles = {"working": assets("working")}
    if candidate:
        bundles["working"] = {name: (candidate / name).read_bytes() for name in bundles["working"]}
    if compare:
        bundles[BASE] = assets(BASE)
    rows = []
    async with async_playwright() as pw:
        async with await pw.chromium.launch() as browser:
            for width in (1360, 390):
                for name in list(bundles)[::1 if width == 390 else -1]:
                    rows.append(await trial(browser, bundles[name], width, name))
    return dict(protocol="a25184d", rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", type=Path)
    print(json.dumps(asyncio.run(run(parser.parse_args().candidate)), indent=2))
