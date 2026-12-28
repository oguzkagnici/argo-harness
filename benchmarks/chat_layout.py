"""Chromium comparison of conversation reading, pagination and draft retention."""
import argparse
import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from playwright.async_api import async_playwright
from .sidebar_navigation import assets


async def trial(browser, files, width, theme, capture=None):
    page = await browser.new_page(viewport=dict(width=width, height=860), color_scheme=theme)
    page.set_default_timeout(5000)
    posts = []
    session = dict(id="release", goal="Review the release checklist", stop_reason="final", tokens=2584,
                   iterations=8, tool_calls=19, tool_errors=1,
                   tools={"read_file": dict(calls=12), "bash": dict(calls=6), "browser": dict(calls=1)},
                   usage_by_model={"DeepSeek Flash": dict(tokens=2584, estimated_usd=None)})
    entries = []
    for i in range(6):
        entries.append(dict(type="message", role="user", content=[
            "Review the release checklist.", "Check the package contents.", "What did the smoke tests cover?",
            "Verify the setup guide.", "How did the browser tests go?", "Is the desktop build ready to ship?"][i]))
        entries.extend(dict(type="tool", name=name, result=f"Result {i}.{j}") for j, name in
                       enumerate(("read_file", "read_file", "bash")))
        if i == 4:
            entries.append(dict(type="tool", name="browser", result="Missing WebKit runtime", is_error=True))
        entries.append(dict(type="message", role="assistant", content=[
            "I found five checks for this release.", "All four interface assets are included.",
            "The smoke tests cover installation and startup.", "The setup guide matches the current commands.",
            "Chromium passed in both window sizes. WebKit is still unverified.",
            "One check remains. Run the WebKit smoke test before publishing the desktop build."][i]))
    for i, entry in enumerate(entries):
        entry["ts"] = 1798450000 + i * 5

    async def route(request):
        url = urlsplit(request.request.url)
        name = url.path.split("/")[-1]
        if request.request.method != "GET":
            posts.append(name)
            return await request.abort()
        if name in files or name == "ui":
            key = "index.html" if name == "ui" else name
            return await request.fulfill(body=files[key], content_type={
                "js": "text/javascript", "css": "text/css", "html": "text/html", "svg": "image/svg+xml"
            }[key.split(".")[-1]])
        older = "before" in parse_qs(url.query)
        data = dict(projects=dict(projects=[], connectors=[], model="demo"),
                    sessions=dict(data=[session, dict(session, id="docs", goal="Update documentation"),
                                        dict(session, id="routes", goal="Compare model routing")]),
                    goals=dict(goals=[]), approvals=dict(approvals=[], questions=[]),
                    release=dict(session=session, events=[dict(type="message", role="user", content="Earlier turn")]
                                 if older else entries, next_before=None if older else 1))
        if name not in data:
            return await request.abort()
        await request.fulfill(json=data[name])

    try:
        await page.route("**/*", route)
        await page.goto("https://fixture.invalid/ui")
        await page.wait_for_function("() => !busy && document.querySelector('#events .entry')")
        metrics = await page.evaluate("""() => {
          const rect = el => el.getBoundingClientRect()
          const visible = el => rect(el).top >= rect(document.querySelector('header')).bottom &&
              rect(el).bottom <= innerHeight
          const reply = [...document.querySelectorAll('#events p')].find(p => p.textContent.startsWith('One check'))
          const box = document.querySelector('#composer')
          const a = rect(reply), b = rect(box)
          return {height:Math.round(rect(document.querySelector('#events')).height),
            visible:visible(reply) && visible(box) && (a.bottom<=b.top || b.bottom<=a.top),
            gap:Math.round(Math.min(Math.abs(b.top-a.bottom),Math.abs(a.top-b.bottom))),
            overflow:document.body.scrollWidth>innerWidth || document.querySelector('main').scrollWidth>
              document.querySelector('main').clientWidth}
        }""")
        if await page.locator("article.conversation").count():
            assert session["goal"] in await page.locator("#section").inner_text()
            if width > 740:
                icons = await page.locator("nav :is(#projects,#new,#inbox,.search,.tabs button) > svg").evaluate_all(
                    "icons => icons.map(icon => icon.getBoundingClientRect().x)")
                assert len(icons) == 7 and max(icons) - min(icons) <= 1, icons
        if capture:
            await page.screenshot(path=capture / f"chat-{theme}-{width}.png")
        assert await page.get_by_text("View error", exact=True).is_visible()
        await page.fill("#composer textarea", "Keep this draft")
        await page.click("#more")
        await page.get_by_text("Earlier turn", exact=True).wait_for()
        assert await page.input_value("#composer textarea") == "Keep this draft"
        entries_ui = page.locator("#events .entry")
        assert await entries_ui.count() == len(entries) + 1
        metrics["chronological"] = "Earlier turn" in await entries_ui.first.inner_text()
        group = page.locator("details.activity").first
        if await group.count():
            await group.locator(":scope > summary").focus()
            await page.keyboard.press("Enter")
        await page.get_by_text("View details", exact=True).first.click()
        assert await page.get_by_text("Result 0.0" if metrics["chronological"] else "Result 5.2", exact=True).is_visible()
        assert not posts
        return metrics
    finally:
        await page.close()


async def run(candidate=None, compare=False, capture=None, historical=False):
    files = assets("working")
    if candidate:
        files = {key: (candidate / key).read_bytes() for key in files}
    bundles = {"working": files}
    if compare:
        bundles["f7d53b8"] = assets("f7d53b8")
    async with async_playwright() as pw:
        async with await pw.chromium.launch() as browser:
            return {version: {f"{theme}-{width}": await trial(browser, bundle, width, theme,
                    capture if version == "working" else None)
                    for width in (1440, 390 if historical else 960) for theme in ("light", "dark")}
                    for version, bundle in bundles.items()}


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--candidate", type=Path)
    cli.add_argument("--historical", action="store_true", help="Use original 2026-12-28 viewport widths")
    cli.add_argument("--compare", action="store_true")
    cli.add_argument("--capture", type=Path)
    print(json.dumps(asyncio.run(run(**vars(cli.parse_args()))), indent=2))
