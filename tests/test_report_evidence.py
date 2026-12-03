import pytest

from argo.config import ArgoConfig
from argo.core.types import LLMResponse, Message, Usage
from benchmarks.report_evidence import CASES, cost_usd, grade, parse_rows, prompt, render


def test_report_scoring_requires_all_sources_for_a_chain():
    case = CASES[0]
    partial = {"id": "pickup_closes", "value": "18:30", "sources": ["schedule", "central"]}
    score = grade(case, [partial])
    assert score["correct_answers"] == 1 and score["supported_claims"] == 0
    assert score["valid_citation_links"] == 1 and score["citation_links"] == 2
    complete = dict(partial, sources=["schedule", "facilities", "hallucinated"])
    score = grade(case, [complete])
    assert score["supported_claims"] == 1 and score["valid_citation_links"] == 2
    assert score["citation_links"] == 3
    report = render(case, [complete])
    assert "18:30" in report and "hallucinated" not in report


def test_report_scoring_rejects_duplicates_missing_values_and_wrong_draft_answers():
    case = CASES[0]
    reopening = {"id": "opens", "value": "2026-04-14", "sources": ["minutes"]}
    draft = {"id": "cap", "value": "68000", "sources": ["draft"]}
    score = grade(case, [reopening, reopening, draft])
    assert score["correct_answers"] == 0 and score["valid_citation_links"] == 0
    assert score["citation_links"] == 3 and score["duplicate_ids"] == ["opens"]
    assert score["correct_abstentions"] == 0
    abstention = {"id": "actual", "value": None, "sources": []}
    assert grade(case, [abstention])["correct_abstentions"] == 1
    assert grade(case, [dict(abstention, sources=["minutes"])])["correct_abstentions"] == 0
    assert "acceptable_evidence_sets" not in prompt(case)


def test_report_parser_rejects_malformed_findings():
    assert parse_rows('{"findings": []}') == []
    with pytest.raises(ValueError):
        parse_rows('{"findings": [{"id":"x","sources":[]}]}')
    with pytest.raises(ValueError):
        parse_rows('{"findings": [{"id":"x","value":"1","sources":"minutes"}]}')


def test_cost_estimate_requires_pricing_for_returned_model(tmp_path):
    cfg = ArgoConfig(data_dir=tmp_path)
    reply = LLMResponse(message=Message(role="assistant"), usage=Usage(1000, 200, 1200), model="example-1")
    assert cost_usd(cfg, reply) is None
    cfg.model_prices = {"example-1": {"input": 2, "output": 5}}
    assert cost_usd(cfg, reply) == pytest.approx(0.003)
    reply.usage = Usage()
    assert cost_usd(cfg, reply) is None
