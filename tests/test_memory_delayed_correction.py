import json
from types import SimpleNamespace

from argo.core.types import LLMResponse, Message, Usage
from argo.memory.store import MemoryStore
from benchmarks.memory_delayed_correction import CASES, run_arm, seed_history


async def test_delayed_correction_checks_recall_and_preserves_original_generation(tmp_path):
    store = MemoryStore(tmp_path / "memory.sqlite")
    try:
        await seed_history(store)
        original = {item.text: item.id for item in store.list_items()}
        baseline = MemoryStore(tmp_path / "baseline.sqlite")
        try:
            store.db.backup(baseline.db)
            control = await run_arm(baseline, None)
        finally:
            baseline.close()
        assert control["before"] == control["after"]
        for row in control["after"]["cases"].values():
            assert row["old_note_active"] and row["old_value_only_in_hit"]
            assert not row["new_value_in_top_k"]
            assert row["control_value_in_top_k"]

        async def chat(messages, **kwargs):
            prompt = messages[-1].content
            assert (prompt.index("SESSION initial-handover") < prompt.index("SESSION intervening-session")
                    < prompt.index("SESSION late-correction"))
            for case in CASES:
                assert prompt.count(case.late_update) == 1
            payload = {"reconcile": [
                {"action": "supersede", "target_ids": [original[case.old_note]],
                 "new_text": case.late_update, "reason": "Confirmed in later session"}
                for case in CASES
            ]}
            return LLMResponse(message=Message(role="assistant", content=json.dumps(payload)),
                               usage=Usage(prompt_tokens=100, completion_tokens=50, total_tokens=150))

        cfg = SimpleNamespace(models=SimpleNamespace(max_output_tokens=1_000))
        treated = await run_arm(store, cfg, llm=SimpleNamespace(chat=chat))
        assert treated["status"] == "applied" and treated["superseded"] == len(CASES)
        assert treated["before"] == control["before"]
        assert treated["after"]["active_generation"] == 1
        assert treated["usage"]["total"] == 150
        for row in treated["after"]["cases"].values():
            assert row["new_value_in_top_k"] and row["control_value_in_top_k"]
            assert not row["old_note_active"] and not row["old_value_in_top_k"]
        assert {item.text: item.id for item in store.list_items(generation=0)} == original
    finally:
        store.close()
