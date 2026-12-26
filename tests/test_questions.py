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
