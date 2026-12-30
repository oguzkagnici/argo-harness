"""Replay the same six tasks through cards and the collapsible worker map."""
import argparse
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

from .dependency_paths import nodes
from .mission_view import trial
from .sidebar_navigation import assets


async def exercise(page, mission, result, theme, capture):
    result["theme"] = theme
    tasks = mission["nodes"]
    panel = page.locator(".worker-map")
    result["cards"] = await page.locator("#mission .worker").count()
    if result["version"] == "working":
        await panel.locator("summary").press("Enter")
        await panel.locator(".map-node").first.wait_for()
        edges = panel.locator("path")
        actual = await edges.evaluate_all("es => es.map(e => [e.dataset.from,e.dataset.to])")
        assert sorted(actual) == sorted([k, n["id"]] for n in tasks for k in n["needs"])
        result["links"] = len(actual)
        assert await panel.locator(".map-node").count() == len(tasks)
        assert await panel.locator(".map-node").evaluate_all("""buttons => buttons.every(button => {
          const [phase, title, amount] = button.children;
          return phase.offsetTop < title.offsetTop && title.offsetTop < amount.offsetTop &&
            [phase, title, amount].every(el => el.scrollWidth <= el.clientWidth+1);
        })""")
        assert await panel.locator(".map-phase").evaluate_all(
            "els => new Set(els.map(e => getComputedStyle(e).color)).size >= 4")
        assert "Blocked" in await panel.locator('[data-node=d]').inner_text()
        assert "Partial $0.00120" in await panel.locator('[data-node=a]').inner_text()
        assert "Price unknown" in await panel.locator('[data-node=b]').inner_text()
        assert "No usage data" in await panel.locator('[data-node=c]').inner_text()
        assert not await page.evaluate("""() => ['html','main','#mission','.worker-map'].some(
          key => document.querySelector(key).scrollWidth > document.querySelector(key).clientWidth+1)""")
        if capture:
            await page.locator("#mission").scroll_into_view_if_needed()
            await panel.locator("summary").evaluate("el => el.blur()")
            await panel.screenshot(path=capture / f"worker-map-{result['width']}-{theme}.png")
        target = panel.locator('[data-node=b]')
        await target.focus()
        assert await panel.locator("path.lit").count() == 1
        tasks[1].update(status="done", usage=[dict(model="new", tokens=123, estimated_usd=.02)])
        tasks[0].update(status="done")
        await page.evaluate("""mission => {
          const row = {...mission.nodes.at(-1), mission};
          renderGoal({goal:row},row)
        }""", mission)
        assert await target.evaluate("el => el === document.activeElement")
        assert "$0.02000" in await target.inner_text()
        assert "Pending" in await panel.locator('[data-node=d]').inner_text()
        result["updated"] = True
        # Exercise wider glyph metrics even on systems whose default font fits.
        await page.add_style_tag(content=".map-node { letter-spacing: 2px }")
        tasks[-1]["needs"].append("a")
        await page.evaluate("""mission => {
          const row = {...mission.nodes.at(-1), mission};
          renderGoal({goal:row},row)
        }""", mission)
        assert await panel.locator(".map-node span").evaluate_all(
            "els => els.every(e => e.scrollWidth <= e.clientWidth + 1)")
        assert "V24" in await panel.locator('path[data-from="a"][data-to="f"]').get_attribute("d")
        await target.press("Enter")
    else:
        await page.locator('[data-goal=b] .task').press("Enter")
    await page.locator("#summary h1", has_text="Run integration tests").wait_for()
    if result["version"] == "working":
        await page.evaluate("""nodes => {
          const row = {...nodes[0], team:{kind:"delegation",nodes}};
          renderGoal({goal:row},row)
        }""", tasks[:3])
        await panel.locator("summary").press("Enter")
        await panel.locator("path").first.wait_for(state="attached")
        result["delegated"] = await panel.locator("path").evaluate_all(
            "es => es.map(e => [e.dataset.from,e.dataset.to])")
        assert result["delegated"] == [["a","b"],["a","c"]]
        assert "Delegation map" in await panel.inner_text()
    assert result["cards"] == len(tasks) and not result["posts"]
    return result


async def run(compare=False, capture=None):
    rows = []
    async with async_playwright() as pw, await pw.chromium.launch() as browser:
        for version in (["ec348f9", "working"] if compare else ["working"]):
            for width in (960, 1360):
                for theme in ("light", "dark"):
                    tasks = nodes()
                    tasks[0]["usage"] = [dict(model="a", tokens=123, estimated_usd=.0012), dict(model="b", tokens=8)]
                    tasks[1]["usage"] = [dict(model="a", tokens=456)]

                    async def check(page, mission, result):
                        return await exercise(page, mission, result, theme, capture)
                    rows.append(await trial(browser, assets(version), width, version, theme, paths=(tasks, check)))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture", type=Path)
    print(json.dumps(asyncio.run(run(True, parser.parse_args().capture)), indent=2))
