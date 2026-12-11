import json

from argo.config import load_config
from argo.core.types import LLMResponse, Message, ToolCall, Usage
from argo.tools import files
from argo.tools.base import ToolContext, ToolRegistry
from benchmarks.tool_item_retention_answer import PROBES, Case, fixture, grade, render, run
from benchmarks.tool_item_retention_lookup import LOOKUP_CAP, MAX_MATCHES, lookup_saved_output, run as run_lookup
from benchmarks.tool_item_retention_recovery import evaluate, read_spool, sample_cases


async def test_answer_benchmark_preserves_balanced_exposure():
    prepared = await run(timeout=1, prepare=True)

    assert prepared["exposure"] == PROBES
    assert list(prepared["exposure"].values()).count((True, False)) == 2
    assert list(prepared["exposure"].values()).count((False, True)) == 2


def test_answer_grader_requires_visible_evidence_and_exact_citation():
    quote = "The approval code for Oak is AC-12345."
    case = Case("grep-oak", "grep_files", "Oak", "AC-12345", "register.txt:14", quote,
                f"register.txt:14: {quote}")
    supported = json.dumps({"answer": case.answer, "source": case.source, "quote": quote})
    wrong_source = json.dumps({"answer": case.answer, "source": "register.txt:1", "quote": quote})
    abstention = json.dumps({"answer": None, "source": None, "quote": None})

    assert grade(case, case.evidence, supported)["passed"]
    assert grade(case, case.evidence, wrong_source)["unsupported_answer"]
    guessed = grade(case, "No matching evidence.", supported)
    assert guessed["exact_answer"] and guessed["unsupported_answer"] and not guessed["passed"]
    assert grade(case, "No matching evidence.", abstention)["passed"]
    assert not grade(case, case.evidence, abstention)["passed"]
    assert grade(case, case.evidence, "{}")["status"] == "invalid_response"


async def test_recovery_reads_only_the_visible_spool_and_grades_numbered_output(tmp_path):
    cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path / "data"})
    fixtures, search_rows = fixture(tmp_path)
    cases = sample_cases(fixtures)
    assert [case.project for case in cases] == [
        "Birch", "Juniper", "Elm", "Yew", "Pine", "Maple", "Dogwood", "Yew",
    ]
    case = next(case for case in cases if case.name == "web-pine")
    initial = (await render(cfg, search_rows))["whole_items"][case.tool]
    registry = ToolRegistry(ToolContext(cfg), allow={"read_file"})
    files.register(registry)

    wrong_path = ToolCall("wrong", "read_file", json.dumps({"path": str(tmp_path / "register.txt")}))
    assert (await read_spool(registry, initial, wrong_path)).is_error
    read = ToolCall("call-1", "read_file", json.dumps({"path": initial.truncation["spool"]}))

    class Model:
        async def collect_stream(self, messages, tools=None, **kwargs):
            if tools:
                assert [tool["function"]["name"] for tool in tools] == ["read_file"]
                return LLMResponse(Message(role="assistant", tool_calls=[read]), Usage())
            assert (messages[-1].role, messages[-1].tool_call_id) == ("tool", read.id)
            assert case.quote in messages[-1].content
            reply = json.dumps({"answer": case.answer, "source": case.source, "quote": case.quote})
            return LLMResponse(Message(role="assistant", content=reply), Usage())

    row = await evaluate(Model(), registry, case, initial, enabled=True, timeout=1)
    assert row["recovered_answer"] and row["grounded_answer"]
    assert not row["initial_evidence_visible"] and row["final_evidence_visible"]
    assert row["provider_calls"] == 2
    assert len(row["followup_calls"]) == 1 and row["followup_calls"][0]["success"]


async def test_focused_lookup_returns_bounded_context_with_the_web_citation(tmp_path):
    cfg = load_config({"workspace": tmp_path, "data_dir": tmp_path / "data"})
    fixtures, search_rows = fixture(tmp_path)
    case = next(case for case in fixtures if case.name == "web-pine")
    initial = (await render(cfg, search_rows))["whole_items"][case.tool]
    ctx = ToolContext(cfg)
    spool = initial.truncation["spool"]

    excerpt = lookup_saved_output(ctx, spool, "PINE")
    assert not excerpt.is_error and len(excerpt.content) <= LOOKUP_CAP
    assert case.evidence in excerpt.content and case.evidence not in initial.content
    assert excerpt.content.count("<<<BEGIN_UNTRUSTED>>>") == excerpt.content.count("<<<END_UNTRUSTED>>>") == 1
    missing = lookup_saved_output(ctx, spool, "Yew")
    assert "0 matching line(s)" in missing.content and case.quote not in missing.content

    oversized = tmp_path / "long.txt"
    oversized.write_text("Pine " + "x" * LOOKUP_CAP, encoding="utf-8")
    bounded = lookup_saved_output(ctx, str(oversized), "Pine")
    assert len(bounded.content) <= LOOKUP_CAP
    assert "exceeded the character cap" in bounded.content


async def test_stress_lookup_separates_first_hits_from_character_cap():
    prepared = await run_lookup(timeout=1, concurrency=1, prepare=True, suite="stress")
    rows = {row["term"]: row for row in prepared["fixed_query_replay"]}

    assert not any(case["initial_evidence_visible"] for case in prepared["manifest"])
    broad_web = rows["Helix in stage Blue"]
    assert broad_web["matching_lines"] > MAX_MATCHES and broad_web["omitted_excerpts"] == 0
    assert not broad_web["evidence_visible"]
    assert rows["approval code for Helix in stage Blue"]["evidence_visible"]
    assert rows["Meridian"]["omitted_excerpts"] > 0
    assert rows["Meridian in release Delta"]["evidence_visible"]
    assert rows["Meridian in release Omega"]["matching_lines"] == 0
