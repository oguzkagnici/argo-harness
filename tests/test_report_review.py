import asyncio
import json

import pytest

from argo.config import ArgoConfig
from argo.core.types import LLMResponse, Message, Usage
from benchmarks.report_evidence import Case, Slot, grade
from benchmarks.report_review import PAIRS, Pair, review_pair, review_prompt
from benchmarks.report_review_control import compare_case, summarize_comparison


def test_frozen_suite_contains_clean_controls_and_drafts_with_repairs():
    scores = [grade(pair.case, pair.findings()) for pair in PAIRS]
    assert len(scores) == 6
    assert sum(score["answer_slots"] for score in scores) == 24
    assert any(score["supported_claims"] == score["answerable_slots"] for score in scores)
    assert any(row["value"] is not None and row["answer_correct"] and not row["fully_supported"]
               for score in scores for row in score["slots"].values())
    held_out = Pair(Case("test", "", "", {"visible-doc": "Visible evidence."},
                         (Slot("slot", "Section", "What value is present?", "grader-only-token",
                               (("grader-only-source",),)),)), (("slot", "draft-value", ()),))
    prompt = review_prompt(held_out)
    assert "draft-value" in prompt and "Visible evidence." in prompt
    assert "grader-only" not in prompt


@pytest.mark.asyncio
async def test_review_scores_repairs_and_keeps_draft_when_response_is_invalid(tmp_path):
    class Reviewer:
        def __init__(self, content):
            self.content = content

        async def chat(self, messages, **kwargs):
            return LLMResponse(message=Message(role="assistant", content=self.content), usage=Usage(80, 20, 100))

    pair = PAIRS[0]
    cfg = ArgoConfig(data_dir=tmp_path)
    corrected = [{"id": slot.id, "value": slot.answer, "sources": list(slot.evidence[0]) if slot.evidence else []}
                 for slot in pair.case.slots]
    row = await review_pair(cfg, Reviewer(json.dumps({"findings": corrected})), pair, 1)
    assert row["changes"] == {"answers_fixed": 2, "answers_regressed": 0,
                              "supported_claims_fixed": 2, "supported_claims_regressed": 0}
    assert row["usage"]["total"] == 100 and row["error"] is None and not row["draft_retained"]
    failure = await review_pair(cfg, Reviewer("malformed"), pair, 1)
    assert failure["draft_retained"] and failure["error"] == "JSONDecodeError"
    assert failure["score"] == failure["draft_score"] and failure["usage"]["total"] == 100


@pytest.mark.asyncio
async def test_fresh_control_uses_same_prompt_and_excludes_incomplete_pairs(tmp_path):
    case = PAIRS[0].case

    class Provider:
        def __init__(self):
            self.prompts = []

        async def chat(self, messages, **kwargs):
            text = messages[0].content
            self.prompts.append(text)
            findings = (PAIRS[0].findings() if "DRAFT:" not in text else [
                {"id": slot.id, "value": slot.answer, "sources": list(slot.evidence[0]) if slot.evidence else []}
                for slot in case.slots
            ])
            return LLMResponse(message=Message(role="assistant", content=json.dumps({"findings": findings})),
                               usage=Usage(80, 20, 100))

    provider = Provider()
    outcome = await compare_case(ArgoConfig(data_dir=tmp_path), provider, case, 1, asyncio.Semaphore(1))
    assert provider.prompts[0] == provider.prompts[1]
    assert "2026-04-07" in provider.prompts[2].split("DRAFT:")[1]
    assert outcome["reviewed"]["changes"]["answers_fixed"] == 2
    assert summarize_comparison([outcome])["matched_cases"] == [case.id]
    incomplete = dict(outcome, fresh=dict(outcome["fresh"], error="TimeoutError"))
    summary = summarize_comparison([incomplete])
    assert summary["matched_cases"] == [] and summary["request_failures"]["fresh"] == 1
