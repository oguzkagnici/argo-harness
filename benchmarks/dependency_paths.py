"""Compare navigation from a blocked goal to a shared upstream failure."""
import argparse
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

from .mission_view import trial
from .sidebar_navigation import assets


def nodes():
    return [dict(id=key, title=title, status=status, needs=list(needs))
            for key, title, status, needs in [
                ("a", "Verify release manifest", "failed", ""),
                ("b", "Run integration tests", "running", ""),
                ("c", "Check signatures", "done", ""),
                ("d", "Prepare binaries", "pending", "ab"),
                ("e", "Publish checksums", "pending", "ac"),
                ("f", "Combine findings", "pending", "de")]]


async def exercise(page, mission, result, theme, capture):
    result["theme"] = theme
    causes = page.locator(".cause")
    if result["version"] == "working":
        assert await causes.count() == 2
        assert await causes.evaluate_all("rows => rows.map(r=>r.dataset.cause)") == ["a", "b"]
        failure = page.locator('[data-cause="a"]')
        assert "Prepare binaries → Combine findings" in await failure.inner_text()
        await failure.focus()
        assert await page.locator(".worker.on-path").count() == 3
        assert not await page.evaluate("""() => ['html','main','#mission','.causes','.cause'].some(
            s=>document.querySelector(s).scrollWidth>document.querySelector(s).clientWidth+1)""")
        if capture and result["width"] == 1360:
            await page.set_viewport_size({"width": 1360, "height": 1160})
            await page.screenshot(path=capture / f"paths-{theme}.png")
        await failure.press("Enter")
        result["opens"] = 1
    else:
        await page.click('[data-goal="f"] .blocker:text("Prepare binaries")')
        await page.locator("#summary h1", has_text="Prepare binaries").wait_for()
        await page.click('[data-goal="d"] .blocker:text("Verify release manifest")')
        result["opens"] = 2
    await page.locator("#summary h1", has_text="Verify release manifest").wait_for()
    if result["version"] == "working":
        await page.click('[data-goal="f"] .task')
        await page.locator("#summary h1", has_text="Combine findings").wait_for()
        await page.focus('[data-cause="b"]')
        for index in (0, 1):
            mission["nodes"][index]["status"] = "done"
            await page.evaluate("""mission => {
                const row = {...mission.nodes.at(-1), mission};
                renderGoal({goal:row},row)
            }""", mission)
            if index == 0:
                # The second branch is ready to run and now blocks the target itself.
                assert await page.locator('[data-cause="b"]:focus').count()
                assert not await page.locator('[data-cause="a"]').count()
            else:
                assert not await causes.count()
                assert await page.locator('[data-goal="f"] .task:focus').count()
    assert not result["posts"]
    return result


async def run(compare=False, capture=None):
    results = []
    async with async_playwright() as pw, await pw.chromium.launch() as browser:
        for version in (["6cf2849", "working"] if compare else ["working"]):
            for width in (960, 1360):
                for theme in ("light", "dark"):
                    async def check(page, mission, result):
                        return await exercise(page, mission, result, theme, capture)
                    results.append(await trial(browser, assets(version), width, version, theme,
                                               paths=(nodes(), check)))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture", type=Path)
    print(json.dumps(asyncio.run(run(True, parser.parse_args().capture)), indent=2))
