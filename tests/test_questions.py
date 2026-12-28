import asyncio
from types import SimpleNamespace

import httpx
import pytest

from argo.config import ArgoConfig
from argo.core.types import LLMResponse, Message, ToolCall, Usage
from argo.llm.client import LLMClient
from argo.questions import Questions
from argo.server import create_app


async def test_interactive_turn(tmp_path, monkeypatch):
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions")
    cfg.models.embedding_model = cfg.models.rerank_model = ""
    app = create_app(cfg, api_keys={"one": {}, "two": {}}, approvals="all")
    received = []

    async def model(self, messages, tools, **kwargs):
        offered = any(t["function"]["name"] == "ask_user" for t in tools)
        if not offered:
            return LLMResponse(Message("assistant", "ordinary"), Usage())
        if messages[-1].role == "tool":
            received.append(messages[-1].content)
            return LLMResponse(Message("assistant", "finished"), Usage())
        call = ToolCall("call1", "ask_user", '{"question":"Which branch?"}')
        return LLMResponse(Message("assistant", tool_calls=[call]), Usage(), finish_reason="tool_calls")

    monkeypatch.setattr(LLMClient, "chat", model)
    monkeypatch.setattr(LLMClient, "collect_stream", model)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/v1/",
                                 headers={"x-api-key": "one"}) as client:
        assert (await client.post("agent", json={"task": "ping"})).json()["output"] == "ordinary"
        project = (await client.post("projects", json={"name": "Example"})).json()["id"]
        scope = {"project_id": project}
        running = asyncio.create_task(client.post("agent", params=scope,
            json={"task": "prepare", "interactive": True, "stream": True}))
        try:
            async with asyncio.timeout(12):
                while not (items := (await client.get("inbox")).json()["items"]):
                    if running.done():
                        pytest.fail((await running).text[:300])
                    await asyncio.sleep(.02)
            q, = items
            assert q["question"] == "Which branch?" and q["project"] == project
            other = {"x-api-key": "two"}
            assert not (await client.get("inbox", headers=other)).json()["items"]
            monitor = "approvals?monitor=true&include_questions=true"
            assert not (await client.get(monitor + "&project_id=")).json()["questions"]
            assert (await client.get(monitor, params={**scope, "monitor": True, "include_questions": True})
                    ).json()["questions"][0]["id"] == q["id"]
            assert (await client.get("approvals")).json() == {"approvals": []}
            path = "questions/" + q["id"]
            body = dict(session_id=q["session_id"], answer="main")
            assert (await client.post(path, params=scope, json=body, headers=other)).status_code == 409
            assert (await client.post(path, json=body)).status_code == 409
            assert (await client.post(path, params=scope, json=dict(body, session_id="other"))).status_code == 409
            for invalid in (dict(approve=True), dict(body, approve=True), dict(body, answer="  "),
                            dict(body, answer="x"*2001)):
                assert (await client.post(path, params=scope, json=invalid)).status_code == 400
            assert (await client.post("approvals/" + q["id"], json={"approve": True})).status_code >= 400
            replies = await asyncio.gather(*(client.post(path, params=scope, json=body) for _ in range(2)))
            assert sorted(r.status_code for r in replies) == [200, 409]
            assert "finished" in (await running).text
            assert received == ["User clarification (no tool authorization): main"]
            assert not (await client.get("inbox")).json()["items"]
        finally:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)


async def test_question_cleanup():
    ctx = SimpleNamespace(session=SimpleNamespace(id="s"))
    queue = Questions(.01)
    ask = queue.handler("a", "")
    assert (await ask(ctx, " ")).is_error
    assert (await ask(ctx, "Which branch?")).is_error
    assert not queue.pending
    queue.timeout = 60
    task = asyncio.create_task(ask(ctx, "Which branch?"))
    await asyncio.sleep(0)
    key, = queue.pending
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not queue.pending and not queue.answer(key, "a", "", "s", "late")


async def test_browser_questions_and_waits():
    pytest.importorskip("playwright.async_api")
    from benchmarks.attention import run
    report = (await run(compare=False))["working"]
    assert [row["reached"] for row in report["navigation"]] == [True, True, False, False]
    assert all(row["safe"] for row in report["navigation"])
    assert all(row["match"] for row in report["waits"])


def test_durable_replay():
    import json
    from pathlib import Path
    from benchmarks.durable_questions import run
    result = run()
    assert result == json.loads(Path("benchmarks/results/durable_questions_20261227.json").read_text())
    assert result["durable"] == dict(normal=1, restart=1, lost_ack=1, cancel=0, expiry=0)


@pytest.mark.parametrize("cancel", [True, False])
async def test_durable_operator_boundary(tmp_path, cancel):
    from argo.daemon import GoalQueue
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data", session_dir=tmp_path / "sessions")
    q = GoalQueue(cfg.data_dir / "daemon.sqlite", tmp_path)
    gid = q.enqueue("clarify", interactive=True)
    other = GoalQueue(q.path, tmp_path / "elsewhere")
    assert not other.claim_next("other")
    assert q.claim_next("worker")["id"] == gid
    call = ToolCall("call", "ask_user", '{"question":"Which branch?"}')
    state = dict(messages=[Message("assistant", tool_calls=[call])], tool_calls=0)
    assert q.park_question(gid, "old", "s", state) == "lease_lost"
    state["messages"][0].tool_calls.append(call)
    assert not q.park_question(gid, "worker", "s", state)
    state["messages"][0].tool_calls.pop()
    assert q.park_question(gid, "worker", "s", state) == "awaiting_answer"
    assert not q.enqueue("clarify", interactive=True)
    assert other.enqueue("clarify", interactive=True)
    assert other.claim_next("other")["id"] != gid
    row, = q.pending_questions()
    assert not other.pending_questions() and not other.resolve_question(row["id"], "s", "wrong")
    path = "questions/" + row["id"] + ("/cancel" if cancel else "")
    body = dict(session_id="s")
    if not cancel:
        body["answer"] = "main"
    q.set_paused(gid, True)
    for options in ({}, {"api_keys": {"key": {}}}, {"require_key": "key"}):
        app = create_app(cfg, **options)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/v1/",
                                     headers={"x-api-key": "key"}) as client:
            items = (await client.get("inbox")).json()["items"]
            if "require_key" not in options:
                assert not items
                assert (await client.post(path, json=body)).status_code == 409
                continue
            assert items[0]["goal_id"] == gid
            monitor = "approvals?monitor=true&include_questions=true"
            assert (await client.get(monitor)).json()["questions"] == [row]
            assert not (await client.get(monitor + "&project_id=p")).json()["questions"]
            assert (await client.post(path + "?project_id=p", json=body)).status_code == 409
            assert (await client.post(path, json=dict(body, approve=True))).status_code == 400
            assert (await client.post(path, json=body)).status_code == 200
            assert (await client.post(path, json=body)).status_code == 409
    assert q.goal_history(gid)["goal"]["status"] == ("cancelled" if cancel else "paused")
    assert not q.claim_next("next")
    q.set_paused(gid, False)
    assert bool(q.claim_next("next")) is not cancel


def test_interactive_cli(tmp_path, monkeypatch):
    import json
    from typer.testing import CliRunner
    from argo import cli
    from argo.daemon import GoalQueue

    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "data")
    monkeypatch.setattr(cli, "_cfg", lambda *_: cfg)
    runner = CliRunner()
    assert runner.invoke(cli.app, ["enqueue", "check", "--interactive"]).exit_code == 0
    queue = GoalQueue(cfg.data_dir / "daemon.sqlite", tmp_path)
    goal = queue.claim_next("worker")
    call = ToolCall("call", "ask_user", '{"question":"Which branch?"}')
    state = dict(messages=[Message("assistant", tool_calls=[call])], tool_calls=0)
    assert queue.park_question(goal["id"], "worker", "s", state) == "awaiting_answer"
    row, = json.loads(runner.invoke(cli.app, ["questions"]).stdout)
    args = ["answer", row["id"], row["session_id"]]
    assert runner.invoke(cli.app, args, input="main\n").exit_code == 0
    assert runner.invoke(cli.app, args, input="again\n").exit_code == 1


async def test_durable_question_browser_actions():
    playwright = pytest.importorskip("playwright.async_api")
    from benchmarks.sidebar_navigation import assets
    files = assets("working")
    async with playwright.async_playwright() as pw:
        async with await pw.chromium.launch() as browser:
            page = await browser.new_page()
            await page.set_content(files["index.html"].decode())
            await page.add_script_tag(content=files["workspace.js"].decode().removesuffix("refresh();\n"))
            posts = await page.evaluate("""() => {
              const row = {id:"dq-a", goal_id:"g", source:"daemon", session_id:"s", question:"Branch?"};
              const posts = [];
              lists.approvals = [row];
              tab = "goals";
              id = "g";
              renderGoal({goal:{id, status:"awaiting_answer"}});
              refresh = () => renderQuestion(row);
              submit = (path, body) => posts.push([path.split("?")[0], body]);
              const click = title => [...document.querySelectorAll("button")].find(b => b.textContent === title).click();
              click("Answer question");
              if (id !== row.id || tab !== "approvals") throw Error("Wrong question");
              $("answer").value = "main";
              click("Send answer");
              click("Send answer");
              renderQuestion(row);
              window.confirm = () => false;
              click("Cancel goal");
              window.confirm = () => true;
              click("Cancel goal");
              return posts;
            }""")
            assert posts == [["questions/dq-a", {"session_id": "s", "answer": "main"}],
                             ["questions/dq-a/cancel", {"session_id": "s"}]]


async def test_session_focus_across_question_to_approval_refresh():
    playwright = pytest.importorskip("playwright.async_api")
    from benchmarks.sidebar_navigation import assets
    files = assets("working")
    async with playwright.async_playwright() as pw:
        async with await pw.chromium.launch() as browser:
            page = await browser.new_page()
            await page.set_content(files["index.html"].decode())
            await page.add_style_tag(content=files["workspace.css"].decode())
            await page.add_script_tag(content=files["workspace.js"].decode().removesuffix("refresh();\n"))
            result = await page.evaluate("""() => {
              $("view").hidden = false;
              tab = "sessions";
              lists.sessions = [{id:"a",goal:"Review"}, {id:"b",goal:"Review"}];
              lists.approvals = [{id:"q",session_id:"b",question:"Which branch?"}];
              drawList();
              $("items").lastElementChild.focus();
              lists.sessions.reverse();
              lists.approvals = [{id:"p",session_id:"b",tool:"write",reason:"Confirm write"}];
              drawList();
              const focused = document.activeElement;
              const same = focused === $("items").firstElementChild;
              const visible = same && focused.innerText.includes("Confirm write");
              project = "elsewhere";
              drawList();
              return [same, visible, !$("items").contains(document.activeElement)];
            }""")
            assert result == [True, True, True]
