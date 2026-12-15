"""The standalone concept must work offline, including on a phone."""
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.async_api")


async def test_gui_concept():
    url = (Path(__file__).resolve().parents[1] / "docs/gui/index.html").as_uri()
    async with playwright.async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        for width, height in [(1440, 930), (1120, 768), (820, 1024), (390, 844)]:
            page = await browser.new_page(viewport={"width": width, "height": height})
            errors, external = [], []
            page.on("pageerror", lambda error: errors.append(error))
            page.on("request", lambda req: external.append(req.url) if req.url != url else None)
            page.set_default_timeout(5000)
            await page.goto(url)
            assert await page.evaluate("document.body.scrollWidth") <= width
            await page.click("#inspect")
            await page.click("#close")
            await page.click("#yes" if width > 740 else "#no")
            assert await page.inner_text("#status") == ("Approved" if width > 740 else "Denied")
            if width < 740:
                await page.click("#menu")
            await page.click("#new")
            await page.fill("#body textarea", "<b>untrusted task</b>")
            await page.click("#create")
            assert await page.inner_text("h1") == "<b>untrusted task</b>"
            assert not errors and not external
            await page.close()
        await browser.close()
