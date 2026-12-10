import json
from types import SimpleNamespace

import pytest

from argo.core.types import LLMResponse, Message, Usage
from argo.memory.answer import Citation, Claim, MemoryAnswer
from benchmarks.memory_current_answer import CASES, evaluate, grade


async def test_current_answer_uses_retrieved_notes_and_checks_support_separately(tmp_path):
    case = next(case for case in CASES if case.name == "mixed_note")

    async def collect_stream(messages, **kwargs):
        notes = json.loads(messages[1].content)["notes"]
        relevant = next(note for note in notes if case.support_text in note["text"])
        assert case.old in relevant["text"]
        old_sentence = relevant["text"].splitlines()[0]
        payload = {"claims": [{"text": case.current,
                               "sources": [{"note": relevant["note"], "quote": old_sentence}]}]}
        return LLMResponse(message=Message(role="assistant", content=json.dumps(payload)),
                           usage=Usage(total_tokens=20))

    llm = SimpleNamespace(cfg=SimpleNamespace(models=SimpleNamespace(max_output_tokens=1_000)),
                          collect_stream=collect_stream)
    row = await evaluate(case, tmp_path / "notes.sqlite", llm, 5)
    assert row["status"] == "complete" and row["current_value_correct"]
    assert not row["current_quote_supported"] and row["omitted_claims"] == 0
    assert row["usage"]["total"] == 20


def test_current_answer_grades_stale_selection_and_genuine_abstention():
    case = next(case for case in CASES if case.name == "older_note_first")
    answer = MemoryAnswer([Claim(case.current, (Citation("new", case.support_text),))])
    assert grade(case, answer, "new")["current_quote_supported"]
    short = MemoryAnswer([Claim(case.current, (Citation("new", case.current),))])
    assert not grade(case, short, "new")["current_quote_supported"]
    answer.claims.append(Claim(case.old, (Citation("old", case.notes[0]),)))
    scored = grade(case, answer, "new")
    assert scored["stale_value_selected"] and not scored["current_value_correct"]

    ambiguous = next(case for case in CASES if case.name == "conflict_same_date")
    assert grade(ambiguous, MemoryAnswer(), None)["abstained"]
    assert not grade(ambiguous, MemoryAnswer(omitted=1), None)["abstained"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
async def test_current_answer_fixtures_retrieve_intended_evidence_in_order(tmp_path, case):
    async def collect_stream(messages, **kwargs):
        notes = json.loads(messages[1].content)["notes"]
        assert tuple(note["text"] for note in notes) == case.notes
        return LLMResponse(message=Message(role="assistant", content='{"claims": []}'), usage=Usage())

    llm = SimpleNamespace(cfg=SimpleNamespace(models=SimpleNamespace(max_output_tokens=1_000)),
                          collect_stream=collect_stream)
    row = await evaluate(case, tmp_path / "notes.sqlite", llm, 5)
    assert row["status"] == "complete" and row["abstained"]
