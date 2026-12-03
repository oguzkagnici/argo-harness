import asyncio
import json
from contextlib import closing

from typer.testing import CliRunner

from argo.cli import app
from argo.core.types import LLMResponse, Message, Usage
from argo.memory.answer import Excerpt, quoted_claims
from argo.memory.store import MemoryStore


async def test_memory_show_resolves_search_citation_and_preserves_provenance(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_HOME", str(tmp_path))
    with closing(MemoryStore(tmp_path / "memory.sqlite")) as mem:
        item_id = await mem.add("Preferred units: [metric]", source="transcript", source_ref="session-123",
                                evidence="Please use metric units.")
    runner = CliRunner()
    for reference in (item_id, item_id[:10], f"[mem:{item_id[:8]}]"):
        result = runner.invoke(app, ["memory", "show", reference])
        assert result.exit_code == 0, result.output
        assert "Preferred units: [metric]" in result.output
        assert item_id in result.output and "session-123" in result.output
        assert "Please use metric units." in result.output and "Recorded" in result.output
    with closing(MemoryStore(tmp_path / "memory.sqlite")) as mem:
        assert mem.get(item_id).access_count == 0


async def test_memory_show_rejects_ambiguous_references_and_handles_missing_database(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_HOME", str(tmp_path))
    runner = CliRunner()
    missing = runner.invoke(app, ["memory", "show", "m_missing"])
    assert missing.exit_code == 1 and "No memory found" in missing.output
    assert not (tmp_path / "memory.sqlite").exists()

    with closing(MemoryStore(tmp_path / "memory.sqlite")) as mem:
        await mem.add("First note")
        await mem.add("Second note")
    ambiguous = runner.invoke(app, ["memory", "show", "m_"])
    assert ambiguous.exit_code == 2
    assert "ambiguous" in ambiguous.output and "longer ID prefix" in ambiguous.output


def test_memory_citation_checks_each_quote_against_the_supplied_excerpt():
    notes = {1: Excerpt("m_example", "The old location was Chicago.", "The new location is the suburbs.", None)}
    answer = quoted_claims(json.dumps({"claims": [
        {"text": "The new location is the suburbs.", "sources": [{"note": 1, "quote": "location is the suburbs"}]},
        {"text": "The location is Berlin.", "sources": [{"note": 1, "quote": "Berlin"}]},
        {"text": "Unknown source.", "sources": [{"note": 2, "quote": "location"}]},
        {"text": "Mixed support.", "sources": [{"note": 1, "quote": "Chicago"}, {"note": 2, "quote": "missing"}]},
    ]}), notes)
    assert [claim.text for claim in answer.claims] == ["The new location is the suburbs."]
    assert answer.claims[0].citations[0].id == "m_example"
    assert answer.omitted == 3


async def test_memory_answer_cli_prints_only_claims_with_resolvable_quotes(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_HOME", str(tmp_path))
    with closing(MemoryStore(tmp_path / "memory.sqlite")) as mem:
        item_id = await mem.add("Please use metric units.")

    class Provider:
        def __init__(self, cfg):
            self.cfg = cfg

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def embed(self, texts):
            return [[1.0] for _ in texts]

        async def rerank(self, question, documents, *, top_n):
            return [(0, 1.0)]

        async def collect_stream(self, messages, **kwargs):
            prompt = json.loads(messages[1].content)
            assert prompt["question"] == "Which units should I use?"
            assert prompt["notes"][0]["text"] == "Please use metric units."
            assert kwargs["response_format"] == {"type": "json_object"}
            data = {"claims": [
                {"text": "Use metric units.", "sources": [{"note": 1, "quote": "Please use metric units."}]},
                {"text": "FABRICATED", "sources": [{"note": 99, "quote": "unknown"}]},
            ]}
            return LLMResponse(Message(role="assistant", content=json.dumps(data)), Usage())

    monkeypatch.setattr("argo.cli.LLMClient", Provider)
    runner = CliRunner()
    result = await asyncio.to_thread(runner.invoke, app, ["memory", "answer", "Which units should I use?"])
    assert result.exit_code == 0, result.output
    assert "Use metric units." in result.output and f"[mem:{item_id}]" in result.output
    assert "FABRICATED" not in result.output and "Omitted 1 claim" in result.output
    assert runner.invoke(app, ["memory", "show", f"[mem:{item_id}]"]).exit_code == 0


def test_memory_answer_with_missing_store_skips_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("ARGO_HOME", str(tmp_path))

    def unexpected(_cfg):
        raise AssertionError("No provider should be opened without saved memory")

    monkeypatch.setattr("argo.cli.LLMClient", unexpected)
    result = CliRunner().invoke(app, ["memory", "answer", "What do you remember?"])
    assert result.exit_code == 0 and "No supported answer found" in result.output
    assert not (tmp_path / "memory.sqlite").exists()
