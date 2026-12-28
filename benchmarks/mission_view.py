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


async def desktop_trial(page, mission, result):
    shortcut = "Alt+Shift+b"
    await page.locator('[data-goal="a"] .task').focus()
    supported = await page.locator(".next-blocked").count() > 0
    result["shortcut"] = supported
    for i in range(1, 35):
        await page.keyboard.press(shortcut if supported else "Tab")
        if await page.locator('[data-goal="e"] .task:focus').count():
            result["actions"] = i
            break
        assert not supported, "Wrong shortcut target"
    assert "actions" in result
    if not supported:
        return result
    await page.keyboard.press(shortcut)
    assert await page.locator('[data-goal="c"] .task:focus').count()
    for goal in ("e", "c"):
        await page.click(".next-blocked")
        assert await page.locator(f'[data-goal="{goal}"] .task:focus').count()
    # Resolve one dependency while the second blocked task retains focus.
    mission["nodes"][1]["status"] = "done"
    await page.evaluate("""mission => {
        const row = {...mission.nodes.at(-1), mission}
        renderGoal({goal: row, events: []}, row)
    }""", mission)
    assert await page.locator('[data-goal="c"] .task:focus').count()
    await page.keyboard.press(shortcut)
    assert await page.locator('[data-goal="c"] .task:focus').count()
    await page.focus("#search")
    await page.keyboard.press(shortcut)
    assert await page.locator("#search:focus").count()
    result["updated"] = True
    result["resized"] = []
    width = result["width"]
    for panel, direction in [("sidebar", 1), ("inspector", -1)]:
        handle = page.locator("#" + panel + "-split")
        if panel == "inspector" and width == 960:
            assert not await handle.is_visible()
            continue
        target = page.locator("#" + panel)

        async def size():
            return round((await target.bounding_box())["width"])

        original = await size()
        await handle.press("End")
        assert await size() == int(await handle.get_attribute("aria-valuemax"))
        await handle.press("Home")
        minimum = await size()
        assert minimum == int(await handle.get_attribute("aria-valuemin"))
        await handle.press("ArrowRight" if direction == 1 else "ArrowLeft")
        assert await size() == minimum + 8
        await handle.scroll_into_view_if_needed()
        box = await handle.bounding_box()
        x = box["x"] + box["width"] / 2
        await page.mouse.move(x, 400)
        await page.mouse.down()
        await page.mouse.move(x + direction * 12, 400, steps=3)
        await page.mouse.up()
        assert await size() == minimum + 20
        await page.reload()
        await page.locator("#summary h1").wait_for()
        assert await size() == minimum + 20
        await handle.press("Enter")
        assert await size() == original
        result["resized"].append(panel)
    await page.click("#panel")
    assert not await page.locator("#inspector-split").is_visible()
    await page.click("#panel")
    await page.set_viewport_size(dict(width=960, height=860))
    assert not await page.locator("#inspector-split").is_visible()
    assert not await page.evaluate("document.body.scrollWidth > innerWidth")
    assert not result["posts"]
    return result


async def switch_trial(page, result, theme, capture, select_root):
    keys = page.keyboard.press
    target = "ZX release notes"
    baseline = result["version"] != "working"
    await page.focus("#refresh")
    if baseline:
        count = 0
        while not await page.locator("#items button:focus", has_text=target).count():
            await keys("Shift+Tab")
            count += 1
            assert count < 40
        result["actions"] = count + 1
    else:
        await keys("Control+k")
        await page.wait_for_selector("#query")
        assert await page.locator("#palette").evaluate("el => el.scrollWidth <= el.clientWidth")
        await keys("ArrowDown")
        assert await page.inner_text("#matches [aria-selected=true] span") == "Appearance"
        if capture and result["width"] == 1360 and theme == "light":
            await page.screenshot(path=capture / "switch.png")
        await keys("Escape")
        assert await page.locator("#refresh:focus").count()
        await keys("Meta+k")
        await keys("Enter")
        await page.wait_for_selector("#preferences[open] #connections")
        await keys("Escape")
        draft = page.locator("#composer textarea")
        await draft.fill("keep this")
        await keys("Control+k")
        await keys("Enter")
        assert await draft.input_value() == "keep this" and not await page.locator("#matches div").count()
        await keys("Escape")
        await draft.fill("")
        await page.focus("#refresh")
        actions = ["Control+k", "z", "x"]
        for action in actions:
            await keys(action)
        result["actions"] = len(actions) + 1
    await keys("Enter")
    await page.locator("#summary h1", has_text=target).wait_for()
    await select_root()
    result["timed"] = await page.locator(".timing").count()
    if not baseline:
        assert result["timed"] == 3
        await page.click("#timeline summary")
        await page.evaluate("""() => renderGoal({goal: {...lists.goals[0], mission: {
          name: "Release review", nodes: [...lists.goals].reverse()}}}, lists.goals[0])""")
        assert await page.locator("#timeline[open] summary:focus").count()
        bars = await page.locator(".track i").evaluate_all(
            "els => els.map(e=>[parseFloat(e.style.left),parseFloat(e.style.width)])")
        assert bars[0] == [0, 85] and bars[1] == [20, 40] and bars[2] == [70, 30], bars
        assert not await page.evaluate("""() => ['html','main','#timeline'].some(s=>{
            const el=document.querySelector(s); return el.scrollWidth > el.clientWidth+1;
        })""")
        if capture and result["width"] == 1360 and theme == "dark":
            await page.screenshot(path=capture / "timeline-dark.png")
    assert not result["posts"]
    return result


async def trial(browser, files, width, version, theme=None, capture=None, desktop=False, switch=False, paths=None):
    page = await browser.new_page(viewport=dict(width=width, height=860), has_touch=width < 500,
                                  color_scheme=theme or ("dark" if width < 500 else "light"))
    page.set_default_timeout(6000)
    mission = dict(name="Release review", nodes=nodes())
    if theme:
        mission["nodes"][0]["usage"] = [dict(model="DeepSeek Flash", tokens=3421, estimated_usd=0.01234)]
        mission["nodes"][1]["usage"] = [dict(model="Qwen Flash", tokens=812)]
        mission["nodes"].insert(2, dict(id="d", title="Check packaging", status="running", needs=[],
                                        usage=[dict(model="DeepSeek Flash", tokens=1290, estimated_usd=0.00481)]))
        mission["nodes"][-1]["needs"].append("d")
    if desktop:
        mission["nodes"][-1:-1] = [
            *(dict(id=f"w{i}", title=f"Inspect release checklist in workspace {i}", status="done", needs=[])
              for i in range(12)),
            dict(id="e", title="Validate", status="pending", needs=["b"])]
    if paths:
        mission["nodes"] = paths[0]
    approvals = [dict(id="other", goal_id="other", tool="move_file"), dict(id="ap-b", goal_id="b", tool="write_file")]
    session = dict(id="chat-a", goal="Worker history", tokens=420, tools={}, usage_by_model={})
    sessions = [session]
    if switch:
        sessions.extend(dict(session, id=f"chat-{i}", goal="ZX release notes" if i == 14 else f"Release audit {i}")
                        for i in range(1, 24))
        await page.clock.set_fixed_time(200)
        mission["nodes"][1].update(started_at=120, finished_at=160, status="done")
        mission["nodes"][2].update(started_at=170)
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
                "sessions": dict(data=sessions), **{s["id"]: dict(session=s, events=[]) for s in sessions},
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
        if theme:
            # Freeze this snapshot. The separate navigation trial replays live updates.
            await page.evaluate("() => { follow = async () => {} }")
            if switch:
                return await switch_trial(page, result, theme, capture, select_root)
            await select_root()
            if paths:
                return await paths[1](page, mission, result)
            if desktop:
                return await desktop_trial(page, mission, result)
            graph = page.locator("#mission")
            result["theme"] = theme
            result["priced"] = "Est. $0.01234" in await graph.inner_text()
            result["unknown"] = "Price unknown" in await graph.inner_text()
            result["layout"] = await page.evaluate("""() => {
              const buttons = [...document.querySelectorAll(".tabs button")]
              const style = el => getComputedStyle(el)
              const icons = buttons.map(b => b.querySelector("svg").getBoundingClientRect())
              return {
                overflow:[document.documentElement,document.querySelector("main"),document.querySelector("#mission")]
                  .some(el => el.scrollWidth > el.clientWidth + 1),
                inset:style(buttons[0]).paddingLeft,
                icon:icons[0].width,
                aligned:icons.every(icon => icon.width === icons[0].width && icon.height === icons[0].height),
                selected:style(buttons[1]).backgroundColor !== style(buttons[0]).backgroundColor,
                radius:style(document.querySelector(".worker")).borderRadius
              }
            }""")
            if capture:
                await page.screenshot(path=capture / f"mission-{theme}-{width}.png", full_page=True)
            jump = graph.get_by_role("button", name="Open blocker · Review tests", exact=True)
            result["named"] = await jump.is_visible()
            if result["named"]:
                result["in_view"] = await jump.evaluate("""b => {
                  const r = b.getBoundingClientRect()
                  return r.top >= document.querySelector('header').getBoundingClientRect().bottom &&
                    r.bottom <= document.querySelector('main').getBoundingClientRect().bottom
                }""")
                await page.keyboard.press("Tab")
                await jump.focus()
                result["focus"] = await jump.evaluate("b => getComputedStyle(b).outlineStyle !== 'none'")
                await jump.press("Enter")
                await page.locator("#summary .meta small", has_text="b").wait_for()
                result["opened"] = await page.locator("#summary h1").inner_text()
            return result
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


async def visibility(candidate=None, compare=False, capture=None, desktop=False, switch=False):
    bundles = {"working": assets("working")}
    if candidate:
        bundles["working"] = {name: (candidate / name).read_bytes() for name in bundles["working"]}
    if compare:
        base = "1f4f3ff" if switch else "bf28dd2" if desktop else "3f10775"
        bundles[base] = assets(base)
    async with async_playwright() as pw:
        async with await pw.chromium.launch() as browser:
            return [await trial(browser, bundle, width, version, theme,
                                capture if version == "working" else None, desktop, switch)
                    for version, bundle in bundles.items() for width in (1360, 960)
                    for theme in ("light", "dark")]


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
    parser.add_argument("--visibility", action="store_true")
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--switch", action="store_true")
    args = parser.parse_args()
    study = (visibility(args.candidate, True, args.capture, args.desktop, args.switch)
             if args.visibility or args.desktop or args.switch else run(args.candidate))
    print(json.dumps(asyncio.run(study), indent=2))
