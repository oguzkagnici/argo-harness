import json
from types import SimpleNamespace

import pytest

from argo.config import load_config
from argo.core.agent import Agent
from argo.core.tokens import estimate_messages
from argo.core.types import LLMResponse, Message, ToolCall, Usage
from argo.memory.store import MemoryStore
from argo.tools import memory_tools
from argo.tools.base import ToolContext, ToolRegistry


class NoteProbe:
    def __init__(self):
        self.initial_tokens = 0

    async def chat(self, messages, tools=None, **kwargs):
        if messages[-1].role == "tool":
            assert "Current verification code is ORC-417." in messages[-1].content
            return LLMResponse(message=Message(role="assistant", content="ORC-417"), usage=Usage())

        self.initial_tokens = estimate_messages(messages)
        prompt = messages[0].content
        names = {tool["function"]["name"] for tool in tools}
        if "read_memory_note" not in names:
            assert "## High-value notes" in prompt and "ORC-417" in prompt
            return LLMResponse(message=Message(role="assistant", content="ORC-417"), usage=Usage())

        note_entry = prompt.split("## High-value note index", 1)[1].split("- m_", 1)[1]
        assert "ORC-417" not in prompt
        note_id = "m_" + note_entry.split(" ", 1)[0]
        return LLMResponse(message=Message(role="assistant", tool_calls=[
            ToolCall(id="note", name="read_memory_note", arguments=json.dumps({"note_id": note_id})),
        ]), usage=Usage())


async def test_agent_can_use_the_index_and_keeps_inline_notes_without_the_tool(tmp_path):
    memory = MemoryStore(tmp_path / "notes.sqlite")
    try:
        await memory.add("Current verification code is ORC-417. " + "Additional detail. " * 25, title="Orchid")
        profile = "Use short replies."
        await memory.add(profile, layer="profile")
        args = {"workspace": tmp_path, "data_dir": tmp_path / "data"}
        tool = {"read_memory_note"}
        inline = NoteProbe()
        cfg = load_config(args | {"memory_note_index": False})
        async with Agent(cfg, llm=inline, memory=memory, allow_tools=tool) as agent:
            assert (await agent.run("Prior state?")).output == "ORC-417"

        cfg = load_config(args | {"memory_note_index": True})
        indexed = NoteProbe()
        async with Agent(cfg, llm=indexed, memory=memory, allow_tools=tool) as agent:
            result = await agent.run("Prior state?")
            assert result.output == "ORC-417" and result.tool_calls == 1
            assert profile in result.messages[0].content
            assert indexed.initial_tokens < inline.initial_tokens

            archived = await memory.add("Archived body")
            memory.archive(archived)
            inactive = await memory.add("Other generation body", generation=1)
            for note_id in (archived, inactive, inactive[:8], "not-a-note"):
                read = await agent.registry.execute("read_memory_note", {"note_id": note_id})
                assert read.is_error

        async with Agent(cfg, llm=NoteProbe(), memory=memory, allow_tools=set()) as agent:
            assert (await agent.run("Prior state?")).output == "ORC-417"
    finally:
        memory.close()


async def test_stress_fixture_forces_retrieval_miss_and_hides_superseded_note(tmp_path):
    from benchmarks.memory_note_index import OUTPUT_REQUEST, STRESS_CASES, seed_snapshot

    memory = MemoryStore(tmp_path / "stress.sqlite")
    try:
        await seed_snapshot(memory, "stress")
        _, question, code, evidence = STRESS_CASES[0]
        hits = await memory.retrieve(question + OUTPUT_REQUEST, k=6, include_files=False)
        assert any("Saffron rotation" in hit.text for hit in hits)
        assert all(code not in hit.text for hit in hits)
        assert evidence in memory.inject_block()
        assert code not in memory.inject_block(notes_as_index=True)
        assert "Saffron rotation" in memory.inject_block(notes_as_index=True)

        _, question, code, _ = STRESS_CASES[1]
        hits = await memory.retrieve(question + OUTPUT_REQUEST, k=6, include_files=False)
        assert any(code in hit.text for hit in hits)
        old, = memory.list_items(status="superseded")
        assert old.superseded_by and "VEL-112" in old.text
        assert all(old.id != hit.id for hit in hits)
        assert "VEL-112" not in memory.inject_block()
        assert old.id not in memory.inject_block(notes_as_index=True)
        registry = ToolRegistry(ToolContext(cfg=SimpleNamespace(memory_note_index=True), memory=memory))
        memory_tools.register(registry)
        stale = await registry.execute("read_memory_note", {"note_id": old.id})
        replacement = await registry.execute("read_memory_note", {"note_id": old.superseded_by})
        assert stale.is_error
        assert not replacement.is_error and code in replacement.content
    finally:
        memory.close()


def test_stress_grader_rejects_an_answer_with_both_old_and_current_code():
    from benchmarks.memory_note_index import grade_answer

    scores = grade_answer("Code: VEL-112\nCode: VEL-824\nQuote: evidence",
                          "VEL-824", "evidence", "VEL-112")
    assert scores == {"correct": 0.0, "supported_quote": 1.0, "stale_answer": 1.0}
