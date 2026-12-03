from types import SimpleNamespace

import pytest
from argo.config import ArgoConfig
from argo.core.tokens import estimate_tokens
from argo.core.types import LLMResponse, Message, ToolCall, Usage
from argo.llm.client import LLMClient
from argo.memory.retrieval import chunk_text
from argo.memory.store import MemoryStore
from benchmarks.bfcl_pilot import FIXTURE_OUTPUT, grade, json_schema, replay_messages
from benchmarks.longmemeval_grounding import PROMPTS, evaluate as evaluate_grounding, summarize as summarize_grounding
from benchmarks.longmemeval_pilot import (
    Passage, dream_row, expand_neighbors, ingest, passage_context, render_history, render_session,
    rerank_timestamps, retrieve, sample_cases, select_session_ranks,
)
from benchmarks.longmemeval_retrieval import aggregate, coverage
from benchmarks.longmemeval_rerank import excluded_case_ids, regrade_unscored, rerank_passages, summarize


async def test_grounding_pair_holds_evidence_fixed_and_checks_source_labels(monkeypatch):
    histories, prompts = [], []

    async def score(_llm, _prompt, _case, arm, history, _timeout, _judge, **kwargs):
        histories.append(history)
        prompts.append(kwargs["system_prompt"])
        return {"arm": arm, "correct": True, "hypothesis": "Answer [S1] [S7]" if arm == "dated_evidence" else "Answer",
                "answer_seconds": 2}

    monkeypatch.setattr("benchmarks.longmemeval_grounding.score", score)
    args = SimpleNamespace(timeout=1, judge_model="judge", judge_max_tokens=2000)
    case = {"question_id": "test", "question_type": "knowledge-update", "haystack_session_ids": ["private-id"],
            "haystack_dates": ["2025-01-01"], "haystack_sessions": [[{"role": "user", "content": "A turn"}]]}
    row = await evaluate_grounding(args, None, None, case,
                                   {"category": "control", "order": ["dated_evidence", "baseline"]})
    assert histories[0] == histories[1] == "[S1] Session date: 2025-01-01\nuser: A turn"
    assert prompts == [PROMPTS["dated_evidence"], PROMPTS["baseline"]]
    assert row["answers"][0]["unknown_sessions"] == [7]
    assert summarize_grounding([row])["dated_evidence"]["with_citations"] == 1


def test_cross_encoder_selection_respects_budget_and_requires_complete_ranking():
    first, second, third = [Passage(str(i), "passage " + str(i) * 100) for i in range(3)]
    baseline = [first, second]
    candidates = [first, second, third]
    selected = rerank_passages(baseline, candidates, [(2, .9), (0, .4), (1, .1)])
    assert selected["cross_encoder"] == [third, first]
    for passages in selected.values():
        assert len(passages) <= 2
        assert estimate_tokens(passage_context(passages)) <= estimate_tokens(passage_context(baseline))
    with pytest.raises(ValueError, match="invalid provider ranking"):
        rerank_passages(baseline, candidates, [(2, .9), (0, .4), (0, .1)])
    assert summarize([{"rerank_error": "timeout"}]) == {
        "planned": 1, "paired": 0, "errors": {"timeout": 1},
        "answers": {"paired": 0, "baseline": 0, "cross_encoder": 0},
    }


def test_paired_rerank_reports_marginal_latency_without_judge_time(tmp_path):
    initial = tmp_path / "initial.json"
    initial.write_text('{"manifest": [{"id": "used"}]}')
    pilot = tmp_path / "pilot.json"
    pilot.write_text('{"case_ids": {"another": "temporal-reasoning"}}')
    assert excluded_case_ids([initial, pilot]) == {"used", "another"}

    metrics = {"matched": 1, "matched_turns": 1, "distinct_sessions": 1, "estimated_evidence_tokens": 10}
    rows = [{"gold_sessions": 1, "gold_turns": 1, "rerank_seconds": 3,
             "baseline": metrics, "cross_encoder": metrics, "rrf": metrics,
             "answers": [
                 {"arm": "cross_encoder", "correct": True, "hypothesis": "new",
                  "answer_seconds": 4, "judge_seconds": 15},
                 {"arm": "baseline", "correct": False, "hypothesis": "old",
                  "answer_seconds": 2, "judge_seconds": 34},
             ]}]
    summary = summarize(rows)
    assert summary["answers"] == {
        "paired": 1, "baseline": 0, "cross_encoder": 1, "cross_encoder_only": 1, "baseline_only": 0,
    }
    assert summary["answer_latency"] == {
        "paired": 1, "median_baseline_seconds": 2, "median_cross_encoder_seconds": 7,
        "median_paired_added_seconds": 5,
    }


async def test_regrade_only_judges_saved_unscored_answers():
    async def collect(messages, *, model, temperature, max_tokens):
        assert messages[0].content == "judge saved answer"
        assert model == "judge-model" and max_tokens == 2000
        return LLMResponse(Message(role="assistant", content="Yes."), Usage())

    llm = SimpleNamespace(collect_stream=collect)
    args = SimpleNamespace(answer_timeout=1, judge_model="judge-model", regrade_max_output_tokens=2000)
    baseline = {"arm": "baseline", "correct": False, "hypothesis": "already scored"}
    cross = {"arm": "cross_encoder", "correct": None, "hypothesis": "saved answer", "answer_seconds": 9}
    case = {"question_id": "fixture", "question_type": "knowledge-update", "question": "Q", "answer": "A"}
    await regrade_unscored(args, llm, lambda _kind, _question, _answer, response, **_: "judge " + response,
                          [case], [{"id": "fixture", "answers": [baseline, cross]}])
    assert baseline["correct"] is False and "regrade" not in baseline
    assert cross["correct"] is True and cross["answer_seconds"] == 9
    assert cross["regrade"]["usage"]["calls"] == 1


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


def test_neighbor_expansion_preserves_the_lexical_budget_and_deduplicates_passages():
    date = "2025-02-01"
    history = [{"role": "user", "content": "a" * 1900}, {"role": "user", "content": "b" * 1900}]
    case = {"haystack_session_ids": ["real"], "haystack_dates": [date], "haystack_sessions": [history]}
    first, next_chunk = [Passage("real", f"Session date: {date}\n{chunk.text}")
                         for chunk in chunk_text(render_session(date, history))]
    baseline = [first, Passage("other", "irrelevant " * 300)]
    candidates = [first, first, *baseline]
    selected = expand_neighbors(case, baseline, candidates, k=2, policy="lexical_anchors")
    assert selected == [first, next_chunk]
    assert estimate_tokens(passage_context(selected)) <= estimate_tokens(passage_context(baseline))


def test_timestamp_rerank_uses_question_date_and_preserves_evidence_cap():
    case = {"question": "Where does Rachel live now?", "question_date": "2023/05/01 (Mon) 12:00",
            "haystack_session_ids": ["old", "future", "new"],
            "haystack_dates": ["2022/08/02 (Tue) 04:00", "2023/05/03 (Wed) 04:00", "2023/04/30 (Sun) 12:00"]}
    old = Passage("old", "She moved to Chicago.")
    future = Passage("future", "A later development.")
    new = Passage("new", "She moved to suburbs.")
    baseline = [old]
    candidates = [old, future, new]
    selected = rerank_timestamps(case, baseline, candidates, "recency_current")
    assert selected == [new]
    assert estimate_tokens(passage_context(selected)) <= estimate_tokens(passage_context(baseline))
    historical = dict(case, question="Where did Rachel first move?")
    assert rerank_timestamps(historical, baseline, candidates, "recency_current") == baseline
    assert rerank_timestamps(historical, baseline, [old, future], "recency_all") == baseline


async def test_dream_output_budget_is_local_to_consolidation(monkeypatch):
    async def run(engine, *, apply, transcript_chars):
        assert apply and transcript_chars == 18000
        assert engine.cfg.models.max_output_tokens == 4800
        assert engine.llm.client.cfg.models.reasoning_effort == "none"
        return SimpleNamespace(status="failed", details={"transcript_chars": 18001})

    monkeypatch.setattr("benchmarks.longmemeval_pilot.DreamEngine.run", run)
    cfg = ArgoConfig()
    original = cfg.models.max_output_tokens
    args = SimpleNamespace(dream_max_output_tokens=4800, dream_reasoning_effort="none", timeout=1,
                           dream_transcript_chars=18000)
    case = {"question_id": "fixture", "question_type": "knowledge-update"}
    async with LLMClient(cfg) as client:
        row = await dream_row(args, cfg, client, None, case, None)
    assert cfg.models.max_output_tokens == original
    assert row["correct"] is None and row["dream_finish_reasons"] == []
