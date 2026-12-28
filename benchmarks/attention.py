"""Compare inbox reachability and rendered wait reasons on real UI assets."""
import argparse
import asyncio
import json
from pathlib import Path
import time
from urllib.parse import parse_qs, urlparse

from playwright.async_api import async_playwright
from .sidebar_navigation import assets


async def trial(browser, files, candidate, scenario):
    page = await browser.new_page()
    page.set_default_timeout(5000)
    question = dict(id="q-test", session_id="beta", question="Which branch?", project="p", name="Project")
    approval = dict(id="ap-test", tool="write_file", session_id="alpha", project="", name="Standalone")
    session = dict(id="alpha", goal="Quoted: Which branch?", tokens=0, tools={}, usage_by_model={})
    pending = scenario != "quoted" and candidate
    posts = []

    async def route(r):
        nonlocal pending
        url = urlparse(r.request.url)
        name = url.path.split("/")[-1]
        if name in files or name == "ui":
            name = "index.html" if name == "ui" else name
            return await r.fulfill(body=files[name], content_type={
                "js": "text/javascript", "html": "text/html", "css": "text/css", "svg": "image/svg+xml"
            }[name.split(".")[-1]])
        project = parse_qs(url.query).get("project_id", [""])[0]
        if r.request.method != "GET":
            posts.append([url.path, project, r.request.post_data_json])
            pending = False
            return await r.fulfill(json={"ok": True})
        data = {"projects": dict(projects=[dict(id="p", name="Project")], connectors=[], model="test"),
                "sessions": dict(data=[session, dict(session, id="beta", goal="Release")]),
                "goals": dict(goals=[]), "alpha": dict(session=session, events=[]),
                "beta": dict(session=dict(session, id="beta", goal="Release"),
                             events=[dict(role="assistant", content="Which branch?")]),
                "approvals": dict(approvals=[] if project else [approval],
                                  questions=[question] if pending and project == "p" else []),
                "inbox": dict(items=[approval] + ([question] if pending else []))}
        if name not in data:
            return await r.abort()
        await r.fulfill(json=data[name])

    try:
        await page.route("**/*", route)
        await page.goto("https://fixture.invalid/ui")
        await page.locator("#summary h1").wait_for()
        if scenario == "reconnect":
            await page.reload()
            await page.locator("#summary h1").wait_for()
        start = time.monotonic()
        await page.click("#inbox")
        await page.locator("#decisions button").first.wait_for()
        target = page.locator("#decisions button", has_text="q-test")
        reached = False
        ms = None
        if await target.count():
            if scenario == "stale":
                pending = False
            await target.click()
            if scenario == "stale":
                await page.get_by_text("Request no longer pending").wait_for()
            else:
                await page.locator("#answer").wait_for()
                ms = round(1000 * (time.monotonic() - start))
                reached = await page.locator("#summary small").inner_text() == question["id"]
                await page.fill("#answer", "main")
                await page.get_by_text("Send answer", exact=True).evaluate("b => { b.click(); b.click() }")
                await page.get_by_text("Request no longer pending").wait_for()
        expected = [["/v1/questions/q-test", "p", {"answer": "main", "session_id": "beta"}]] if reached else []
        return dict(scenario=scenario, reached=reached, ms=ms, posts=posts, safe=posts == expected)
    finally:
        await page.close()


async def waits(browser, files):
    page = await browser.new_page()
    try:
        await page.set_content(files["index.html"].decode())
        await page.add_script_tag(content=files["workspace.js"].decode().removesuffix("refresh();\n"))
        return await page.evaluate("""async () => {
          const g = {id:'b', status:'pending', mission:{name:'m',nodes:[
            {id:'a', title:'A', status:'running', needs:[]},
            {id:'b', title:'B', status:'pending', needs:['a']}]}}
          const cases = [[g, "Waiting for task #1"],
            [{id:'b',status:'waiting_children',children:[{id:'c',status:'running'}]}, "Waiting for child goals · c"],
            [{id:'b',status:'awaiting_approval'}, "Waiting for approval"],
            [{id:'b',status:'paused'}, "Paused by operator"],
            [{...g,status:'done'}, ""]]
          const rows = cases.map(([goal, expected]) => {
            renderGoal({goal})
            const actual = document.querySelector('.wait-reason')?.textContent || ''
            return {status:goal.status, actual, expected, match:actual===expected}
          })
          tab = 'goals'
          id = 'b'
          lists.goals = [g]
          let posts = 0
          api = async (path, signal, body) => { if (body) posts++ }
          consume = async (response, receive) => {
            for (const [head, status] of [[1,'pending'],[2,'done'],[2,'done'],[1,'pending']]) {
              receive('goal', JSON.stringify({head,after:null,events:[],goal:{...g,status}}))
            }
            watch.abort()
          }
          await follow(0)
          const actual = document.querySelector('#summary .status').textContent
          rows.push({status:'replay', actual, expected:'Done', posts, match:actual==='Done' && !posts})
          return rows
        }""")
    finally:
        await page.close()


async def run(candidate_dir=None, compare=True):
    bundles = {"working": assets("working")}
    if candidate_dir:
        bundles["working"] = {name: (candidate_dir / name).read_bytes() for name in bundles["working"]}
    if compare:
        bundles["97c0a58"] = assets("97c0a58")
    output = {key: {"navigation": []} for key in bundles}
    async with async_playwright() as pw:
        async with await pw.chromium.launch() as browser:
            for i, scenario in enumerate(("live", "reconnect", "stale", "quoted")):
                for key in list(bundles)[::1 if i % 2 else -1]:
                    output[key]["navigation"].append(await trial(browser, bundles[key], key == "working", scenario))
            for key, files in bundles.items():
                output[key]["waits"] = await waits(browser, files)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", type=Path)
    print(json.dumps(asyncio.run(run(parser.parse_args().candidate)), indent=2))
