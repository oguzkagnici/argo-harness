from contextlib import closing

from typer.testing import CliRunner

from argo.cli import app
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
