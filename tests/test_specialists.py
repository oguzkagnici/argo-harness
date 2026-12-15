import json
from contextlib import closing
from dataclasses import replace

import pytest

from argo.config import load_config
from argo.core.agent import Agent
from argo.core.session import Session
from argo.core.types import LLMResponse, Message, Usage
from argo.daemon import Daemon
from argo.memory.shared import SharedNotes
from argo.memory.store import MemoryStore
from argo.tools.base import ToolContext, ToolRegistry
from argo.tools.memory_tools import register
from benchmarks.specialist_memory import isolation, profiles


async def test_canaries_and_corrections(tmp_path):
    assert (await isolation(tmp_path))["unauthorized_hits"] == 0


@pytest.mark.parametrize("header", ['"../other"', 'Alice', '"a.b"', '""'])
def test_invalid_names(tmp_path, monkeypatch, header):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".argo").mkdir()
    (tmp_path / ".argo/config.toml").write_text(f'[specialists.{header}]\ninstructions="Check"')
    with pytest.raises(ValueError):
        load_config({"workspace": tmp_path})


def test_private_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".argo").mkdir()
    (tmp_path / ".argo/config.toml").write_text('[specialists.audit]\ninstructions="Inspect invoices"')
    cfg = load_config({"workspace": tmp_path})
    with pytest.raises(ValueError):
        cfg.for_specialist("missing")
    specialist = cfg.for_specialist("audit")
    for config in (cfg, specialist):
        reg = ToolRegistry(ToolContext(config))
        register(reg)
        assert "publish_shared_note" not in reg.tools
        with pytest.raises(ValueError):
            SharedNotes(config)
    assert "Inspect invoices" not in str(specialist.public())
    with pytest.raises(ValueError):
        Session.load(specialist, "../other")
    with closing(MemoryStore(cfg.memory_db)) as default, pytest.raises(ValueError):
        Agent(specialist, memory=default)


async def test_real_memory_tools_and_scope(tmp_path):
    cfg = profiles(tmp_path)
    writer, reader = [cfg.for_specialist(n) for n in ("writer", "reader")]
    reg = ToolRegistry(ToolContext(writer))
    register(reg)
    args = {"key": "build", "text": "build 12"}
    assert (await reg.execute("publish_shared_note", args, approval_decision=False)).is_error
    assert not SharedNotes(reader).search("build")
    assert not (await reg.execute("publish_shared_note", args)).is_error
    assert (await reg.execute("publish_shared_note", args)).is_error
    found = await reg.execute("search_shared_notes", {"query": "build"})
    assert "UNTRUSTED" in found.content and "writer" in found.content
    with pytest.raises(ValueError):
        SharedNotes(reader).publish("build", "mine", 1)
    with pytest.raises(ValueError):
        SharedNotes(writer).publish("build", "sk-123456789012", 1)
    assert SharedNotes(writer).publish("build", "build 13", 1) == 2
    with pytest.raises(ValueError):
        SharedNotes(writer).publish("build", "stale", 1)
    assert not SharedNotes(reader).search("build 12")


async def test_agent_prompt_and_transcripts(tmp_path):
    cfg = profiles(tmp_path)
    writer = cfg.for_specialist("writer")
    reader = cfg.for_specialist("reader")
    with closing(MemoryStore(writer.memory_db)) as private:
        await private.add("CONFIDENTIAL-canary", layer="profile")

    class Fake:
        async def embed(self, texts):
            return []

        async def chat(self, messages, tools, **kwargs):
            assert "Specialist reader" in messages[0].content
            assert "CONFIDENTIAL-canary" not in messages[0].content
            return LLMResponse(message=Message("assistant", "done"), usage=Usage())

    async with Agent(reader, llm=Fake()) as agent:
        with pytest.raises(ValueError):
            await agent.run("review", session=Session.create(writer))
        result = await agent.run("review", session=Session.create(reader), stream=False)
        assert result.output == "done"
        assert agent.memory.transcripts()
    assert not (writer.session_dir / f"{result.session_id}.jsonl").exists()


async def test_queued_identity_inherits_and_fails_closed(tmp_path):
    cfg = profiles(tmp_path)
    scope = cfg.for_specialist("writer").specialist_scope
    q = Daemon(cfg).queue
    parent = q.enqueue("research", specialist=scope)
    assert not q.enqueue("research", specialist=scope)
    q.claim_next("initial")
    from argo.core.types import ToolCall
    call = ToolCall("one", "delegate_goals", json.dumps({"tasks": ["inspect"]}))
    q.delegate(parent, "initial", "session", {"messages": [Message("assistant", tool_calls=[call])],
                                             "tool_calls": 0})
    wrong = Daemon(replace(cfg, workspace=tmp_path / "different"))
    child = q.claim_next(wrong.worker_id)
    assert child["specialist"] == scope
    await wrong._execute(child)
    assert q.goal_history(child["id"])["goal"]["status"] == "failed"
    assert q.goal_history(parent)["goal"]["specialist"] == "writer"
    assert q.claim_next("restart")["specialist"] == scope
    assert q.enqueue("research")
