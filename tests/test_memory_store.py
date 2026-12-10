import pytest

from argo.memory.store import MemoryStore


@pytest.mark.asyncio
async def test_add_retrieve_generation_and_dedupe(tmp_path):
    store = MemoryStore(tmp_path / "mem.sqlite")
    first = await store.add("Argo uses SQLite for the memory store", layer="note", kind="fact", importance=0.8)
    again = await store.add("Argo uses SQLite for the memory store", layer="note", kind="fact", importance=0.5)
    assert first == again                     # exact duplicates update in place
    await store.add("Cats are unrelated", layer="note", kind="fact", importance=0.1)
    assert store.active_generation == 0
    hits = await store.retrieve("what database does argo use", k=3)
    assert hits and "SQLite" in hits[0].text
    assert len(store.list_items(layer="note")) == 2
    removed = store.dedupe()
    assert removed == 0

    store._set_meta("active_generation", "1")
    assert store.list_items() == []
    store.close()


def test_transcripts_and_sessions(tmp_path):
    store = MemoryStore(tmp_path / "m.sqlite")
    store.log("s1", "user", "hello")
    store.log("s1", "assistant", "hi")
    store.log("s2", "user", "other")
    assert store.session_ids() == ["s2", "s1"]
    assert len(store.transcripts(session_ids=["s1"])) == 2
    store.close()


def test_link_graph(tmp_path):
    store = MemoryStore(tmp_path / "m.sqlite")
    store.link("a", "b", "related")
    assert store.neighbors("a")[0]["dst"] == "b"
    store.close()


@pytest.mark.asyncio
async def test_update_refreshes_hash_and_invalidates_embedding(tmp_path):
    from argo.memory.store import _hash

    store = MemoryStore(tmp_path / "m.sqlite")
    iid = await store.add("original text", layer="note")
    row = store.db.execute("SELECT hash FROM memory_items WHERE id=?", (iid,)).fetchone()
    assert row["hash"] == _hash("original text")
    store.update(iid, text="changed text", title="new title")
    row = store.db.execute("SELECT hash,embedding FROM memory_items WHERE id=?", (iid,)).fetchone()
    assert row["hash"] == _hash("changed text")      # duplicate detection sees the new text
    assert row["embedding"] is None                  # stale vector invalidated for re-embedding
    store.close()


@pytest.mark.asyncio
async def test_index_is_workspace_scoped_and_reconciles_deletions(tmp_path):
    store = MemoryStore(tmp_path / "m.sqlite")
    w1, w2 = tmp_path / "w1", tmp_path / "w2"
    w1.mkdir(); w2.mkdir()
    (w1 / "notes.txt").write_text("alpha unique project one")
    (w2 / "notes.txt").write_text("beta unique project two")

    await store.index_workspace(w1)
    await store.index_workspace(w2)
    rows = store.db.execute("SELECT workspace,ref FROM chunks").fetchall()
    assert {r["workspace"] for r in rows} == {str(w1.resolve()), str(w2.resolve())}
    assert {r["ref"] for r in rows} == {"notes.txt"}  # same relative ref, different namespaces

    scoped = MemoryStore(tmp_path / "m.sqlite", workspace=str(w1.resolve()))
    hits = await scoped.retrieve("beta unique project two", k=5)
    assert not any("beta" in h.text for h in hits)       # project two's file never leaks in
    hits = await scoped.retrieve("alpha unique project one", k=5)
    assert any("alpha" in h.text for h in hits)
    scoped.close()

    (w1 / "notes.txt").unlink()
    await store.index_workspace(w1)                       # reconcile deleted file
    ws1 = store.db.execute("SELECT COUNT(*) FROM chunks WHERE workspace=?", (str(w1.resolve()),)).fetchone()[0]
    ws2 = store.db.execute("SELECT COUNT(*) FROM chunks WHERE workspace=?", (str(w2.resolve()),)).fetchone()[0]
    assert ws1 == 0 and ws2 >= 1
    store.close()


@pytest.mark.asyncio
async def test_subdirectory_index_keeps_sibling_chunks_and_unique_refs(tmp_path):
    """Indexing ./docs must not delete ./code or collide on same-named files."""
    ws = tmp_path / "ws"
    (ws / "docs").mkdir(parents=True)
    (ws / "code").mkdir()
    (ws / "docs" / "README.md").write_text("alpha documentation", encoding="utf-8")
    (ws / "code" / "README.md").write_text("beta source", encoding="utf-8")
    store = MemoryStore(tmp_path / "m.sqlite", workspace=str(ws.resolve()))

    await store.index_workspace(ws)
    await store.index_workspace(ws / "docs")

    refs = {r["ref"] for r in store.db.execute("SELECT ref FROM chunks").fetchall()}
    assert refs == {"docs/README.md", "code/README.md"}
    store.close()


@pytest.mark.asyncio
async def test_max_files_truncation_never_deletes_existing_chunks(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("alpha", encoding="utf-8")
    (ws / "b.txt").write_text("beta", encoding="utf-8")
    store = MemoryStore(tmp_path / "m.sqlite", workspace=str(ws.resolve()))

    await store.index_workspace(ws)
    result = await store.index_workspace(ws, max_files=1)

    assert result["truncated"] is True
    assert store.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 2
    store.close()
