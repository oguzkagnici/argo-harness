from types import SimpleNamespace

from argo.core.types import ToolCall
from argo.memory.store import MemoryStore
from benchmarks.bfcl_pilot import FIXTURE_OUTPUT, grade, json_schema, replay_messages
from benchmarks.longmemeval_pilot import ingest, render_history, retrieve, sample_cases, select_session_ranks
from benchmarks.longmemeval_retrieval import aggregate, coverage


def test_bfcl_decodes_native_aliases_without_loosening_inputs():
    def checker(definitions, decoded, expected, language, category, model):
        assert decoded == [{"math.factorial": {"number": 5}}]
        return {"valid": True}

    upstream = SimpleNamespace(ast_checker=checker, Language=SimpleNamespace(PYTHON="python"))
    aliases = {"math__factorial": "math.factorial"}
    assert grade(upstream, "simple_python", [], [], aliases,
                 [ToolCall("one", "math__factorial", '{"number": 5}')])
    assert not grade(upstream, "simple_python", [], [], aliases,
                     [ToolCall("one", "math__factorial", "[5]")])
    assert grade(upstream, "irrelevance", [], [], aliases, [])
    assert not grade(upstream, "irrelevance", [], [], aliases, [ToolCall("one", "math__factorial")])
    original = {"type": "dict", "properties": {"value": {"type": "float"}}}
    assert json_schema(original) == {"type": "object", "properties": {"value": {"type": "number"}}}
    assert original["type"] == "dict"


def test_bfcl_replay_pairs_each_parallel_result_with_its_original_call():
    calls = [ToolCall("one", "math__factorial", '{"number": 5}'),
             ToolCall("two", "math__factorial", '{"number": 10}')]
    task, assistant, *results = replay_messages("Find both factorials", calls)
    assert task.content == "Find both factorials"
    assert assistant.tool_calls == calls
    assert [(result.tool_call_id, result.name, result.content) for result in results] == [
        (call.id, call.name, FIXTURE_OUTPUT) for call in calls
    ]


async def test_longmemeval_ingests_dated_history_without_reference_answers(tmp_path):
    case = {"question_id": "example", "question_type": "knowledge-update", "question": "What is the color?",
            "answer": "REFERENCE_ONLY", "answer_session_ids": ["a"], "question_date": "2025-03-01",
            "haystack_session_ids": ["a", "b"], "haystack_dates": ["2025-01-01", "2025-02-01"],
            "haystack_sessions": [[{"role": "user", "content": "Color was red."}],
                                  [{"role": "user", "content": "Color is now green."}]]}
    store = MemoryStore(tmp_path / "memory.sqlite")
    try:
        await ingest(store, case)
        context, coverage = await retrieve(store, case, 8)
        assert coverage == {"matched": 1, "total": 1}
        assert "2025-02-01" in context and "Color is now green." in context
        assert case["answer"] not in context and case["answer"] not in render_history(case)
        assert len(store.transcripts()) == 4
    finally:
        store.close()
    absent = dict(case, question_id="example_abs")
    assert sample_cases([case, absent], ["abstention", "knowledge-update"], 1, 7) == [absent, case]


def test_longmemeval_diversification_fills_budget_and_counts_distinct_evidence():
    ranks = ["first", "first", "first", "second", "second", "third"]
    assert select_session_ranks(ranks, k=4, cap=1) == [0, 3, 5, 1]
    assert select_session_ranks(ranks, k=4, cap=2) == [0, 1, 3, 4]
    assert coverage([("first", "user: stale"), ("other", "user: updated")], {"first"},
                    [("first", "user: updated")])["matched_turns"] == 0
    rows = [
        {"gold_sessions": 0, "gold_turns": 0, "baseline": {"matched": 0, "distinct_sessions": 1}},
        {"gold_sessions": 2, "gold_turns": 2,
         "baseline": {"matched": 1, "matched_turns": 1, "distinct_sessions": 2}},
    ]
    summary = aggregate(rows, "baseline")
    assert summary["labeled_cases"] == 1
    assert summary["macro_session_recall"] == 0.5 and summary["all_evidence_cases"] == 0
    assert summary["macro_complete_turn_recall"] == 0.5 and summary["all_turns_cases"] == 0
