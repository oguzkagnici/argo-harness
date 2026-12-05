"""R4 report synthesis tests: outline validation, ledger-only composition, tools, rubric reviewer."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from argo.config import ArgoConfig
from argo.core.types import LLMResponse, Message, Usage
from argo.llm.client import LLMError
from argo.research.ledger import EvidenceLedger
from argo.research.report import ReportOutline, review_report, synthesize
from argo.tools import research as research_tools
from argo.tools.base import ToolContext, ToolRegistry


def make_ctx(tmp_path: Path) -> ToolContext:
    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "d", session_dir=tmp_path / "s",
                     index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                     spool_dir=tmp_path / "p")
    return ToolContext(cfg=cfg)


def seeded_ledger() -> EvidenceLedger:
    ledger = EvidenceLedger()
    ledger.add_source("http://a", "Orion is managed by Helios.", title="A")
    ledger.add_source("http://b", "The lead is Mira Chen.")
    c1 = ledger.add_claim("Orion is managed by Helios.", ["S1"])
    c1.checked, c1.verdict = True, "supported"
    c2 = ledger.add_claim("The lead is Mira Chen.", ["S2"])
    c2.checked, c2.verdict = True, "partial"
    c3 = ledger.add_claim("Orion has 40 staff.", [])
    c3.checked, c3.verdict = True, "unsupported"
    return ledger


@pytest.mark.parametrize(("verdict", "score"), [("revise", 5), ("pass", 3)])
def test_review_reports_one_consistent_decision(verdict, score):
    from argo.research.report import _parse_review

    result = _parse_review(json.dumps({
        "verdict": verdict, "issues": [],
        "scores": {"relevance": score, "faithfulness": 5, "completeness": 5, "citation_quality": 5},
    }))
    assert result["verdict"] == "revise" and result["passed"] is False


# ---------------------------------------------------------------- outline
def test_outline_from_dicts_and_tuples():
    o = ReportOutline.from_texts("q", [{"title": "A", "claim_ids": ["C1"], "intro": "hi"}, ("B", ["C2"])])
    assert [s.title for s in o.sections] == ["A", "B"]
    assert o.assigned_ids() == ["C1", "C2"]
    assert "C1" in o.render()


def test_outline_validation():
    with pytest.raises(ValueError):
        ReportOutline.from_texts("q", [])
    with pytest.raises(ValueError):
        ReportOutline.from_texts("q", [{"title": "  "}])
    with pytest.raises(ValueError):
        ReportOutline.from_texts("q", [{"title": "A"}, {"title": "a"}])


# ---------------------------------------------------------------- synthesis
def test_synthesize_places_claims_with_verdicts_and_stats():
    ledger = seeded_ledger()
    outline = ReportOutline.from_texts("who leads Orion?", [
        {"title": "Vendor", "claim_ids": ["C1", "C2"]},
        {"title": "Headcount", "claim_ids": ["C3"]},
    ])
    md, stats = synthesize(ledger, outline, "Orion report")
    assert md.startswith("# Orion report")
    assert "## Vendor" in md and "## Headcount" in md
    assert "[OK] Orion is managed by Helios. (S1)" in md
    assert "[PARTIAL] The lead is Mira Chen. (S2)" in md
    assert "[NO] Orion has 40 staff. (UNCITED)" in md
    assert "## Sources" in md and "[S1]" in md
    assert stats["claims_placed"] == 3 and stats["claims_unplaced"] == 0
    assert stats["citation_coverage"] == pytest.approx(2 / 3, abs=1e-4)


def test_synthesize_is_ledger_only():
    ledger = seeded_ledger()
    outline = ReportOutline.from_texts("q", [{"title": "All", "claim_ids": ["C1", "C2", "C3"]}])
    md, _ = synthesize(ledger, outline)
    body = md.split("## Sources")[0]
    bullets = [line[6:] for line in body.splitlines() if line.startswith("- [")]
    # every content bullet must be one of the ledger claim texts (facts are never invented here)
    texts = [c.text for c in ledger.claims.values()]
    for bullet in bullets:
        assert any(text in bullet for text in texts), bullet


def test_synthesize_rejects_unknown_claim():
    ledger = seeded_ledger()
    outline = ReportOutline.from_texts("q", [{"title": "X", "claim_ids": ["C9"]}])
    with pytest.raises(KeyError):
        synthesize(ledger, outline)


def test_unplaced_claims_land_in_other_findings():
    ledger = seeded_ledger()
    outline = ReportOutline.from_texts("q", [{"title": "Only C1", "claim_ids": ["C1"]}])
    md, stats = synthesize(ledger, outline)
    assert "## Other findings" in md
    assert "Orion has 40 staff." in md  # not silently dropped
    assert stats["claims_unplaced"] == 2


# ---------------------------------------------------------------- tools
class ScriptedLLM:
    def __init__(self, replies: list[str | Exception]):
        self.replies = list(replies)
        self.calls = 0

    async def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return LLMResponse(message=Message(role="assistant", content=reply),
                           usage=Usage(prompt_tokens=5, completion_tokens=5, total_tokens=10))


def _seed_tools(ctx: ToolContext) -> None:
    research_tools._add_source(ctx, "http://a", "Orion is managed by Helios.")
    research_tools._add_source(ctx, "http://b", "The lead is Mira Chen.")
    research_tools._add_claim(ctx, "Orion is managed by Helios.", ["S1"])
    research_tools._add_claim(ctx, "The lead is Mira Chen.", ["S2"])


async def test_tools_outline_write_review(tmp_path):
    ctx = make_ctx(tmp_path)
    _seed_tools(ctx)
    bad = research_tools._outline(ctx, "q", [{"title": "X", "claim_ids": ["C9"]}])
    assert bad.is_error and "C9" in bad.content
    ok = research_tools._outline(ctx, "who leads Orion?", [
        {"title": "Oracle", "claim_ids": ["C1"]},
        {"title": "Lead", "claim_ids": ["C2"]},
    ])
    assert not ok.is_error
    written = await research_tools._write(ctx, "Orion")
    assert not written.is_error and written.content.startswith("# Orion")
    assert written.metadata["claims_placed"] == 2

    pass_json = json.dumps({"scores": {"relevance": 5, "faithfulness": 5, "completeness": 5,
                                       "citation_quality": 5}, "issues": [], "verdict": "pass"})
    ctx.extra["llm"] = ScriptedLLM([pass_json])
    review = await research_tools._review(ctx)
    assert not review.is_error
    assert review.metadata["verdict"] == "pass" and review.metadata["passed"] is True


async def test_review_requires_report_and_llm(tmp_path):
    ctx = make_ctx(tmp_path)
    assert (await research_tools._review(ctx)).is_error  # no outline
    _seed_tools(ctx)
    research_tools._outline(ctx, "q", [{"title": "A", "claim_ids": ["C1"]}])
    assert (await research_tools._review(ctx)).is_error  # outline but no report
    await research_tools._write(ctx)
    assert (await research_tools._review(ctx)).is_error  # report but no llm


async def test_checked_report_export_validates_joint_evidence(tmp_path):
    ctx = make_ctx(tmp_path)
    _seed_tools(ctx)
    research_tools._add_claim(ctx, "Orion is managed by a team led by Mira Chen.", ["S1", "S2"])
    research_tools._outline(ctx, "who leads Orion?", [{"title": "Lead", "claim_ids": ["C3"]}])
    ctx.extra["llm"] = ScriptedLLM([
        json.dumps({"verdict": "supported", "quotes": quotes}) for quotes in [
            {"S1": "Orion is managed by Helios."},
            {"S2": "The lead is Mira Chen."},
            {"S1": "Orion is managed by Helios.", "S2": "The lead is Mira Chen."},
        ]
    ])
    registry = ToolRegistry(ctx)
    research_tools.register(registry)
    output = await registry.execute("write_report", {"require_evidence": True})
    assert not output.is_error and "[OK] Orion is managed by a team led by Mira Chen." in output.content
    assert output.metadata["evidence_quotes"]["C3"] == {
        "S1": "Orion is managed by Helios.", "S2": "The lead is Mira Chen.",
    }
    assert "Other findings" in output.content and len(output.metadata["evidence_quotes"]) == 3
    assert ctx.extra["ledger"].claims["C3"].verdict == "unverified"
    assert "[Evidence C3](#evidence-c3)" in output.content
    assert '<a id="evidence-c3"></a>' in output.content
    assert "[S2](#source-s2)" in output.content
    assert '<a id="source-s2"></a>' in output.content
    assert "The lead is Mira Chen." in output.content.split("## Evidence")[1]

    ctx.approvals = lambda *_: False
    denied = await registry.execute("export_report", {"path": "reports/orion.md"})
    assert denied.is_error and not (tmp_path / "reports/orion.md").exists()
    ctx.approvals = None
    exported = await registry.execute("export_report", {"path": "reports/orion.md"})
    assert not exported.is_error
    path = Path(exported.metadata["path"])
    research_tools._add_claim(ctx, "Unreviewed new material.", ["S1"])
    assert (await registry.execute("export_report", {"path": "stale.md"})).is_error
    ctx.extra.clear()
    assert path.read_text(encoding="utf-8") == output.content
    assert not (tmp_path / "stale.md").exists()


def test_evidence_appendix_preserves_literal_quote_and_recorded_date():
    ledger = EvidenceLedger()
    source = ledger.add_source("https://reports.example/memo", "Quote")
    source.fetched_at = 0
    claim = ledger.add_claim("Claim", [source.id])
    outline = ReportOutline.from_texts("q", [("Section", [claim.id])])
    quote = "Exact wording\n~~~\n<script>literal</script>"
    report, _ = synthesize(ledger, outline, evidence={claim.id: {source.id: quote}})
    assert f"~~~~\n{quote}\n~~~~" in report
    assert "https://reports.example/memo (recorded 1970-01-01 00:00:00 UTC)" in report
    plain, _ = synthesize(ledger, outline)
    assert "## Evidence" not in plain


@pytest.mark.parametrize("reply", [
    {"verdict": "supported", "quotes": {"S1": "Orion is managed by Helios."}},
    {"verdict": "supported", "quotes": {"S1": "invented quote", "S2": "The lead is Mira Chen."}},
    {"verdict": "insufficient", "reason": "The source chain does not support that role."},
])
async def test_checked_export_refuses_incomplete_or_unanchored_evidence(tmp_path, reply):
    ctx = make_ctx(tmp_path)
    research_tools._add_source(ctx, "http://a", "Orion is managed by Helios.")
    research_tools._add_source(ctx, "http://b", "The lead is Mira Chen.")
    research_tools._add_claim(ctx, "Orion is managed by a team led by Mira Chen.", ["S1", "S2"])
    research_tools._outline(ctx, "who leads Orion?", [{"title": "Lead", "claim_ids": ["C1"]}])
    assert not (await research_tools._write(ctx)).is_error
    ctx.extra["llm"] = ScriptedLLM([json.dumps(reply)])
    failure = await research_tools._write(ctx, require_evidence=True)
    assert failure.is_error and "C1" in failure.metadata["evidence_issues"]
    assert "report_markdown" not in ctx.extra


async def test_checked_export_reports_provider_errors_without_returning_markdown(tmp_path):
    ctx = make_ctx(tmp_path)
    research_tools._add_source(ctx, "http://a", "Orion is managed by Helios.")
    research_tools._add_claim(ctx, "Orion is managed by Helios.", ["S1"])
    research_tools._outline(ctx, "q", [{"title": "Team", "claim_ids": ["C1"]}])
    ctx.extra["llm"] = ScriptedLLM([LLMError("provider response metadata")])
    failure = await research_tools._write(ctx, require_evidence=True)
    assert failure.is_error and failure.metadata["evidence_issues"] == {"C1": "evidence review request failed"}
    assert "provider response metadata" not in failure.content and "report_markdown" not in ctx.extra


async def test_checked_export_blocks_an_anchored_uncited_correction(tmp_path):
    ctx = make_ctx(tmp_path)
    research_tools._add_source(ctx, "https://reports.example/draft", "Cedar Library opens September 8.")
    quote = "Final correction: Cedar Library opens September 18."
    research_tools._add_source(ctx, "https://reports.example/update", "Administrative note. " * 410 + quote)
    research_tools._add_claim(ctx, "Cedar Library opens September 8.", ["S1"])
    research_tools._outline(ctx, "When does Cedar Library open?", [{"title": "Date", "claim_ids": ["C1"]}])

    class Judge:
        async def chat(self, messages, **kwargs):
            packet = json.loads(messages[-1].content)
            assert list(packet["sources"]) == ["S1"]
            assert quote in packet["possible_corrections"]["S2"]
            data = {"verdict": "conflict", "source_id": "S2", "quote": quote, "reason": "Newer date"}
            return LLMResponse(message=Message(role="assistant", content=json.dumps(data)), usage=Usage())

    ctx.extra["llm"] = Judge()
    result = await research_tools._write(ctx, require_evidence=True)
    assert result.is_error and "S2" in result.metadata["evidence_issues"]["C1"]
    assert quote in result.content
    assert research_tools._export(ctx, "report.md").is_error
    assert not (tmp_path / "report.md").exists()


async def test_uncited_candidates_cannot_be_used_as_support_quotes():
    from argo.research.verify import CorrectionIndex, verify_report_claim

    ledger = EvidenceLedger()
    ledger.add_source("https://reports.example/final", "Cedar Library opens September 18.")
    for i in range(5):
        ledger.add_source(f"https://reports.example/archive/{i}", "Cedar Library opens September 8. " * 50)
    claim = ledger.add_claim("Cedar Library opens September 18.", ["S1"])
    index = CorrectionIndex(ledger)
    candidates = index.find(claim)
    assert list(candidates) == ["S2", "S3", "S4"]
    assert all(len(excerpt) <= 1200 for excerpt in candidates.values())
    llm = ScriptedLLM([json.dumps({"verdict": "supported", "quotes": {"S2": "Cedar Library"}})])
    quotes, problem = await verify_report_claim(ledger, claim, llm, corrections=index)
    assert not quotes and "every cited source" in problem


async def test_checked_report_can_rerank_for_a_paraphrased_correction(tmp_path):
    ctx = make_ctx(tmp_path)
    original = "The East Museum charges visitors nothing to enter."
    research_tools._add_source(ctx, "https://reports.example/original", original)
    research_tools._add_source(ctx, "https://reports.example/other", "The East Museum annex closes early.")
    quote = "East Museum final board resolution: general admission costs USD 6."
    research_tools._add_source(ctx, "https://reports.example/revision", quote)
    research_tools._add_claim(ctx, "Visitors enter the East Museum for free.", ["S1"])
    research_tools._outline(ctx, "What is the current admission fee?", [{"title": "Fee", "claim_ids": ["C1"]}])

    class Provider:
        async def rerank(self, query, documents, *, top_n):
            assert original in query and "revised or contradictory" in query
            assert documents == ["The East Museum annex closes early.", quote] and top_n == 2
            return [(1, 0.9), (0, 0.6)]

        async def chat(self, messages, **kwargs):
            packet = json.loads(messages[-1].content)
            assert list(packet["possible_corrections"]) == ["S3", "S2"]
            response = {"verdict": "conflict", "source_id": "S3", "quote": quote}
            return LLMResponse(message=Message(role="assistant", content=json.dumps(response)), usage=Usage())

    ctx.extra["llm"] = Provider()
    result = await research_tools._write(ctx, require_evidence=True, correction_retrieval="rerank")
    assert result.is_error and quote in result.content
    assert result.metadata["correction_candidates"]["C1"]["S3"] == "Correction-focused rerank"
    assert research_tools._export(ctx, "report.md").is_error


async def test_review_retries_on_rate_limit_then_parses():
    ledger = seeded_ledger()
    outline = ReportOutline.from_texts("q", [{"title": "A", "claim_ids": ["C1"]}])
    md, _ = synthesize(ledger, outline)
    good = json.dumps({"scores": {"relevance": 4, "faithfulness": 5, "completeness": 4,
                                  "citation_quality": 5}, "issues": [], "verdict": "pass"})
    llm = ScriptedLLM([RuntimeError("429 rate limited"), good])
    result = await review_report(ledger, outline, md, llm)
    assert llm.calls == 2
    assert result["passed"] is True and result["scores"]["faithfulness"] == 5


async def test_review_invalid_json_is_not_pass():
    ledger = seeded_ledger()
    outline = ReportOutline.from_texts("q", [{"title": "A", "claim_ids": ["C1"]}])
    md, _ = synthesize(ledger, outline)
    llm = ScriptedLLM(["not json", "still not json"])
    result = await review_report(ledger, outline, md, llm)
    assert result["passed"] is False
    assert result["verdict"] in ("unverified", "revise")


async def test_review_flags_low_faithfulness_as_revise():
    ledger = seeded_ledger()
    outline = ReportOutline.from_texts("q", [{"title": "A", "claim_ids": ["C1"]}])
    md, _ = synthesize(ledger, outline)
    reply = json.dumps({"scores": {"relevance": 5, "faithfulness": 2, "completeness": 5,
                                   "citation_quality": 5},
                        "issues": ["fabricated headcount"], "verdict": "revise"})
    result = await review_report(ledger, outline, md, ScriptedLLM([reply]))
    assert result["passed"] is False and result["verdict"] == "revise"

async def test_review_structural_empty_section_fails_closed_without_llm():
    ledger = seeded_ledger()
    outline = ReportOutline.from_texts("q", [{"title": "A", "claim_ids": ["C1"]},
                                             {"title": "B", "claim_ids": []}])
    md, _ = synthesize(ledger, outline)
    llm = ScriptedLLM([])  # must not be called
    result = await review_report(ledger, outline, md, llm)
    assert llm.calls == 0
    assert result["passed"] is False and result["deterministic"] is True
    assert result["scores"]["completeness"] == 0
    assert any("B" in i for i in result["issues"])


async def test_review_structural_uncited_fails_closed_without_llm():
    ledger = seeded_ledger()
    outline = ReportOutline.from_texts("q", [{"title": "A", "claim_ids": ["C1", "C3"]}])
    md, _ = synthesize(ledger, outline)
    llm = ScriptedLLM([])
    result = await review_report(ledger, outline, md, llm)
    assert llm.calls == 0
    assert result["scores"]["citation_quality"] == 0
    assert any("C3" in i for i in result["issues"])
