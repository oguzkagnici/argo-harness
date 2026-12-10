import json
from types import SimpleNamespace

import pytest

from argo.core.types import LLMResponse, Message, Usage
from benchmarks.memory_heldout_answer import CONFLICT, RetrievalProbe, evaluate, load_sample


async def test_heldout_answer_keeps_session_dates_and_resolves_validated_quotes(tmp_path):
    async def collect_stream(messages, **kwargs):
        notes = json.loads(messages[-1].content)["notes"]
        assert len(notes) == 2
        assert all(note["text"].startswith("Session date: 2026/11/20 (Fri) 09:00\n") for note in notes)
        payload = {"claims": [
            {"text": "The two schedules disagree.",
             "sources": [{"note": note["note"], "quote": note["text"].split("user: ")[1]} for note in notes]},
            {"text": "The rehearsal is Monday.", "sources": [{"note": 1, "quote": "Monday"}]},
        ]}
        return LLMResponse(message=Message(role="assistant", content=json.dumps(payload)),
                           usage=Usage(total_tokens=50))

    llm = SimpleNamespace(cfg=SimpleNamespace(models=SimpleNamespace(max_output_tokens=1_000)),
                          collect_stream=collect_stream)
    row = await evaluate(CONFLICT, tmp_path / "memory.sqlite", llm, timeout=5, k=8)
    assert row["status"] == "complete" and row["omitted_claims"] == 1
    assert row["stratum"] == "conflict-control" and row["usage"]["total"] == 50
    assert set(row["retrieved_sessions"]) == {"schedule-a", "schedule-b"}
    claim, = row["claims"]
    assert claim["text"] == "The two schedules disagree."
    assert {source["session"] for source in claim["sources"]} == {"schedule-a", "schedule-b"}


def test_heldout_answer_requires_the_pinned_oracle_file(tmp_path):
    oracle = tmp_path / "oracle.json"
    oracle.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="does not match the pinned upstream file"):
        load_sample(oracle)


async def test_full_history_probe_distinguishes_a_session_hit_from_complete_evidence(tmp_path):
    case = CONFLICT | {
        "question_id": "4d6b87c8",
        "haystack_dates": ["2026/11/19 (Thu) 09:00", "2026/11/20 (Fri) 09:00"],
        "haystack_sessions": [
            CONFLICT["haystack_sessions"][0],
            [{"role": "user", "has_answer": True,
              "content": "Cedar rehearsal. " + "Other context. " * 100 + "The new date is Friday."}],
        ],
    }
    cfg = SimpleNamespace(models=SimpleNamespace(max_output_tokens=1_000))
    result = await evaluate(case, tmp_path / "full.sqlite", RetrievalProbe(cfg),
                            timeout=5, k=2, retrieval_only=True)
    assert result["status"] == "retrieval_only"
    assert set(result["retrieved_sessions"]) == {"schedule-a", "schedule-b"}
    older, later = result["labeled_user_turns"]
    assert older["complete"] and not older["required"]
    assert later["required"] and later["rank"] is not None and not later["complete"]
    assert not result["required_turns_complete"]
