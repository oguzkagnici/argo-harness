from pathlib import Path

from argo.config import load_config
from argo.core.types import ItemOutput
from argo.tools import files, web
from argo.tools.base import ToolContext, ToolRegistry, item_result


def registry(tmp_path, enabled=True):
    cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path / "data", "item_aware_retention": enabled})
    return ToolRegistry(ToolContext(cfg))


async def test_item_retention_skips_oversized_entry_and_reserves_notice(tmp_path):
    entries = ["巨" * 600, "Second complete item é", "Third complete item"]
    reg = registry(tmp_path)
    reg.add("sample", "Sample", {}, lambda ctx: item_result(ctx, ItemOutput("Items:", entries)),
            max_output=300)
    result = await reg.execute("sample", {})

    assert len(result.content) <= 300
    assert all(entry in result.content for entry in entries[1:])
    assert "巨" not in result.content
    assert "Omitted 1 of 3 items" in result.content
    assert result.truncation["retained_items"] == 2 and result.truncation["omitted_items"] == 1
    assert Path(result.truncation["spool"]).read_text() == "Items:\n" + "\n".join(entries)
    assert result.item_output is None


async def test_glob_preserves_listing_cap_and_counts_omissions(tmp_path):
    for number in range(505):
        (tmp_path / f"file-{number:03d}.txt").touch()
    reg = registry(tmp_path)
    files.register(reg)
    result = await reg.execute("glob_files", {"pattern": "*.txt"})

    assert "file-499.txt" in result.content and "file-500.txt" not in result.content
    assert result.truncation["omitted_items"] == 5
    assert result.truncation["total_items"] == 505
    assert result.truncation["captured_items"] == 500
    assert "spool" not in result.truncation


async def test_web_retention_keeps_trust_boundary_and_whole_results(tmp_path, monkeypatch):
    rows = [{"title": f"Title {i}", "url": f"https://example.org/doc/{i}", "snippet": "é" * 390}
            for i in range(8)]

    async def search(query, limit):
        return rows[:limit]

    monkeypatch.setattr(web, "_ddg", search)
    reg = registry(tmp_path)
    web.register(reg)
    reg.tools["web_search"].max_output = 1_350
    result = await reg.execute("web_search", {"query": "fixture", "provider": "duckduckgo"})

    assert len(result.content) <= 1_350
    assert result.content.count("<<<BEGIN_UNTRUSTED>>>") == result.content.count("<<<END_UNTRUSTED>>>") == 1
    assert result.content.index("<<<END_UNTRUSTED>>>") < result.content.index("[Omitted")
    assert f"[1] Title 0\n    {rows[0]['url']}\n    {rows[0]['snippet']}" in result.content
    assert result.truncation["retained_items"] + result.truncation["omitted_items"] == len(rows)
    assert result.metadata["provider"] == "duckduckgo"

    reg.tools["web_search"].max_output = 40
    tiny = await reg.execute("web_search", {"query": "fixture", "provider": "duckduckgo"})
    assert len(tiny.content) <= 40 and "<<<BEGIN_UNTRUSTED>>>" not in tiny.content
    assert tiny.truncation["omitted_items"] == len(rows)


async def test_grep_retention_counts_only_collected_matches_and_defaults_to_text(tmp_path):
    (tmp_path / "fixture.txt").write_text(("marker " + "v" * 180 + "\n") * 30)
    args = {"pattern": "marker", "path": "fixture.txt", "max_results": 12}
    for enabled in (False, True):
        reg = registry(tmp_path, enabled)
        files.register(reg)
        reg.tools["grep_files"].max_output = 1_100
        result = await reg.execute("grep_files", args)
        assert result.truncation["truncated"]
        if enabled:
            assert result.truncation["total_items"] == 12
            assert "fixture.txt:13:" not in Path(result.truncation["spool"]).read_text()
        else:
            assert "omitted_items" not in result.truncation
