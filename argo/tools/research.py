"""Research tools backed by the evidence ledger (R1) and citation verifier (R2)."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..core.types import ToolResult
from ..llm.client import LLMError
from ..research.ledger import EvidenceLedger
from ..research.plan import CoveragePlan
from ..research.report import ReportOutline, review_report, synthesize
from ..research.verify import CorrectionIndex, verify_ledger, verify_report_claim
from .base import ToolContext, ToolRegistry


def _ledger(ctx: ToolContext) -> EvidenceLedger:
    return ctx.extra.setdefault("ledger", EvidenceLedger())


def _add_source(ctx: ToolContext, url: str, content: str, title: str = "") -> ToolResult:
    ledger = _ledger(ctx)
    src = ledger.add_source(url, content, title)
    ctx.extra.pop("checked_report", None)
    ctx.emit("research_source", source=src.id, url=src.url)
    return ToolResult(f"Recorded source [{src.id}] {src.url} ({len(src.text)} chars). Cite it as {src.id}.",
                      metadata={"source_id": src.id})


def _add_claim(ctx: ToolContext, text: str, source_ids: list[str], quote: str = "") -> ToolResult:
    ledger = _ledger(ctx)
    missing = [sid for sid in source_ids if sid not in ledger.sources]
    if missing:
        return ToolResult(f"Unknown source ids: {', '.join(missing)}. Record sources first.", is_error=True)
    claim = ledger.add_claim(text, source_ids, quote)
    ctx.extra.pop("checked_report", None)
    ctx.emit("research_claim", claim=claim.id, citations=claim.citations)
    return ToolResult(f"Recorded claim [{claim.id}] citing {', '.join(claim.citations)}.",
                      metadata={"claim_id": claim.id})


async def _verify(ctx: ToolContext) -> ToolResult:
    ledger = _ledger(ctx)
    if not ledger.claims:
        return ToolResult("No claims recorded; add claims before verifying.", is_error=True)
    llm = ctx.extra.get("llm")
    if llm is None:
        return ToolResult("Verifier needs an LLM client (missing in this context).", is_error=True)
    stats = await verify_ledger(ledger, llm)
    rows = [f"{c.id} [{c.verdict}] {c.text[:120]}" for c in ledger.claims.values()]
    body = ("Verification results:\n" + "\n".join(rows) +
            f"\n\nstats: {stats}\n"
            "Rewrite or demote anything not marked supported; never cite an id that is not in the ledger.")
    return ToolResult(body, metadata=stats)


def _report(ctx: ToolContext, title: str = "Research report") -> ToolResult:
    ledger = _ledger(ctx)
    if not ledger.claims:
        return ToolResult("Nothing to report yet.", is_error=True)
    return ToolResult(ledger.to_markdown(title), metadata=ledger.stats())


def _plan(ctx: ToolContext, question: str, subquestions: list[str]) -> ToolResult:
    existing = ctx.extra.get("research_plan")
    if isinstance(existing, CoveragePlan) and not existing.complete:
        return ToolResult(
            f"A plan is already active with {len(existing.uncovered())} uncovered sub-question(s); "
            f"finish or replace it.\n{existing.render()}", is_error=True)
    try:
        plan = CoveragePlan.from_texts(question, subquestions)
    except ValueError as exc:
        return ToolResult(f"Cannot build plan: {exc}", is_error=True)
    ctx.extra["research_plan"] = plan
    ctx.emit("research_plan", question=question, sub_questions=len(plan.subs))
    return ToolResult(f"Saved coverage plan. Mark each sub-question covered before answering.\n{plan.render()}",
                      metadata=plan.stats())


def _cover(ctx: ToolContext, sub_id: str, source_ids: list[str]) -> ToolResult:
    plan = ctx.extra.get("research_plan")
    if not isinstance(plan, CoveragePlan):
        return ToolResult("No active plan; call plan_research first.", is_error=True)
    if plan.get(sub_id) is None:
        return ToolResult(f"Unknown sub-question {sub_id!r}; valid ids: {', '.join(s.id for s in plan.subs)}.",
                          is_error=True)
    ledger = _ledger(ctx)
    unknown = [sid for sid in source_ids if sid not in ledger.sources]
    if unknown:
        return ToolResult(f"Unknown source ids: {', '.join(unknown)}. Record them with add_source first.",
                          is_error=True)
    sub = plan.mark(sub_id, source_ids)
    ctx.emit("research_cover", sub_question=sub_id, sources=sub.covered_by)
    return ToolResult(f"Marked {sub_id} covered by {', '.join(sub.covered_by)}.\n{plan.render()}",
                      metadata=plan.stats())


def _sources(ctx: ToolContext) -> ToolResult:
    return ToolResult(_ledger(ctx).render_sources())


def _outline(ctx: ToolContext, question: str, sections: list) -> ToolResult:
    ledger = _ledger(ctx)
    try:
        outline = ReportOutline.from_texts(question, sections)
    except ValueError as exc:
        return ToolResult(f"Cannot build outline: {exc}", is_error=True)
    unknown = [cid for cid in outline.assigned_ids() if cid not in ledger.claims]
    if unknown:
        valid = ", ".join(ledger.claims) or "(no claims recorded)"
        return ToolResult(f"Unknown claim ids: {', '.join(unknown)}. Valid claim ids: {valid}. "
                          "Record claims with add_claim first.", is_error=True)
    ctx.extra["report_outline"] = outline
    ctx.extra.pop("report_markdown", None)
    ctx.extra.pop("checked_report", None)
    ctx.emit("research_outline", question=question, sections=len(outline.sections))
    return ToolResult(f"Saved report outline. Call write_report to compose it from the ledger.\n{outline.render()}",
                      metadata={"sections": len(outline.sections)})


async def _write(ctx: ToolContext, title: str = "", require_evidence: bool = False,
                 correction_retrieval: str = "bm25") -> ToolResult:
    outline = ctx.extra.get("report_outline")
    if not isinstance(outline, ReportOutline):
        return ToolResult("No report outline; call outline_report first.", is_error=True)
    ledger = _ledger(ctx)
    evidence = {}
    ctx.extra.pop("checked_report", None)
    if correction_retrieval not in ("bm25", "identifier", "rerank"):
        return ToolResult("correction_retrieval must be bm25, identifier, or rerank.", is_error=True)
    if require_evidence:
        ctx.extra.pop("report_markdown", None)
        llm = ctx.extra.get("llm")
        if llm is None:
            return ToolResult("Evidence review needs an LLM client.", is_error=True)
        if not ledger.claims:
            return ToolResult("Evidence review requires at least one recorded claim.", is_error=True)
        if any(section.intro.strip() for section in outline.sections):
            return ToolResult("Move section introductions into cited ledger claims before checked export.",
                              is_error=True)
        ledger, outline = deepcopy((ledger, outline))
        corrections = CorrectionIndex(ledger)
        reasons = {}
        retrieval_errors = {}
        sem = asyncio.Semaphore(2)

        async def check(claim):
            async with sem:
                if correction_retrieval == "rerank":
                    try:
                        selected = await corrections.select_reranked(claim, llm)
                    except (LLMError, TimeoutError, ValueError) as exc:
                        retrieval_errors[claim.id] = type(exc).__name__
                        return {}, "Correction reranking did not complete. Retry or choose another retrieval mode."
                else:
                    selected = corrections.select(claim, use_identifiers=correction_retrieval == "identifier")
                reasons[claim.id] = {sid: reason for sid, (_, reason) in selected.items()}
                candidates = {sid: text for sid, (text, _) in selected.items()}
                identifier_sources = [sid for sid, (_, reason) in selected.items()
                                      if reason.startswith("Exact cited identifier ")]
                return await verify_report_claim(ledger, claim, llm, candidates=candidates,
                                                 identifier_sources=identifier_sources)

        # The composer also includes unplaced claims in Other findings.
        findings = await asyncio.gather(*(check(claim) for claim in ledger.claims.values()))
        issues = {cid: issue for cid, (_, issue) in zip(ledger.claims, findings, strict=True) if issue}
        if issues:
            return ToolResult("Evidence review blocked report export.\n" +
                              "\n".join(f"- {cid}: {issue}" for cid, issue in issues.items()),
                              is_error=True, metadata={"evidence_issues": issues, "correction_candidates": reasons,
                                                       "correction_retrieval_errors": retrieval_errors})
        for claim, (quotes, _) in zip(ledger.claims.values(), findings, strict=True):
            claim.checked, claim.verdict = True, "supported"
            evidence[claim.id] = quotes
    try:
        markdown, stats = synthesize(ledger, outline, title or None, evidence=evidence)
    except KeyError as exc:
        return ToolResult(str(exc).strip("'"), is_error=True)
    ctx.extra["report_markdown"] = markdown
    if require_evidence:
        stats["evidence_quotes"] = evidence
        stats["correction_candidates"] = reasons
        ctx.extra["checked_report"] = markdown
    ctx.emit("research_report_written", sections=stats["sections"], claims_placed=stats["claims_placed"])
    return ToolResult(markdown, metadata=stats)


def _export(ctx: ToolContext, path: str) -> ToolResult:
    markdown = ctx.extra.get("checked_report")
    if not isinstance(markdown, str):
        return ToolResult("Run write_report with require_evidence=true before exporting.", is_error=True)
    target = ctx.resolve(path, write=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, prefix=".report-", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(markdown)
            handle.close()
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    ctx.emit("file_written", path=str(target), chars=len(markdown))
    return ToolResult(f"Exported checked report to {target}", metadata={"path": str(target)})


async def _review(ctx: ToolContext) -> ToolResult:
    outline = ctx.extra.get("report_outline")
    if not isinstance(outline, ReportOutline):
        return ToolResult("No report outline; call outline_report first.", is_error=True)
    markdown = ctx.extra.get("report_markdown")
    if not isinstance(markdown, str) or not markdown.strip():
        return ToolResult("No report yet; call write_report first.", is_error=True)
    llm = ctx.extra.get("llm")
    if llm is None:
        return ToolResult("Reviewer needs an LLM client (missing in this context).", is_error=True)
    result = await review_report(_ledger(ctx), outline, markdown, llm)
    body = (f"Review verdict: {result['verdict']} (passed={result['passed']})\n"
            f"scores: {result.get('scores')}\n"
            + ("issues:\n" + "\n".join(f"- {i}" for i in result.get("issues", [])) if result.get("issues") else "no issues"))
    return ToolResult(body, metadata=result)


def register(reg: ToolRegistry) -> None:
    reg.add("add_source",
            "Record a fetched source in the evidence ledger before using it. Returns a stable id (S1, S2, ...) "
            "to cite. Deduplicates by URL.",
            {"type": "object", "properties": {
                "url": {"type": "string"},
                "content": {"type": "string", "description": "Relevant text from the source (verbatim)."},
                "title": {"type": "string"}},
             "required": ["url", "content"]},
            _add_source, read_only=True, category="research")
    reg.add("add_claim",
            "Record one factual claim with the source ids it relies on. Every claim in the final report must "
            "exist here; a claim can only cite ids returned by add_source.",
            {"type": "object", "properties": {
                "text": {"type": "string"},
                "source_ids": {"type": "array", "items": {"type": "string"}},
                "quote": {"type": "string", "description": "Verbatim span that supports the claim."}},
             "required": ["text", "source_ids"]},
            _add_claim, read_only=True, category="research")
    reg.add("verify_claims",
            "Check every recorded claim against its cited source. Returns per-claim verdicts and support-rate "
            "stats; fix or drop claims that are not 'supported' before writing the report.",
            {"type": "object", "properties": {}}, _verify, read_only=True, timeout=600, category="research")
    reg.add("research_report",
            "Render the citation-checked report from the ledger (markdown with source ids and verdict marks).",
            {"type": "object", "properties": {"title": {"type": "string"}}}, _report,
            read_only=True, category="research")
    reg.add("list_sources", "Show recorded sources and their ids.", {"type": "object", "properties": {}},
            _sources, read_only=True, category="research")
    reg.add("plan_research",
            "Decompose a multi-hop research question into sub-questions before searching. The run cannot finish "
            "until every sub-question is marked covered with recorded source ids.",
            {"type": "object", "properties": {
                "question": {"type": "string"},
                "subquestions": {"type": "array", "items": {"type": "string"},
                                 "description": "One atomic fact-seeking sub-question per entry."}},
             "required": ["question", "subquestions"]},
            _plan, read_only=True, category="research")
    reg.add("mark_covered",
            "Mark a plan sub-question as answered by source ids already recorded with add_source.",
            {"type": "object", "properties": {
                "sub_id": {"type": "string", "description": "Q1, Q2, ... from the plan."},
                "source_ids": {"type": "array", "items": {"type": "string"}}},
             "required": ["sub_id", "source_ids"]},
            _cover, read_only=True, category="research")
    reg.add("outline_report",
            "Lay out the final report as titled sections, each mapped to recorded claim ids (C1, C2, ...). "
            "Only ledger claims can be placed, so the report cannot introduce unsourced facts.",
            {"type": "object", "properties": {
                "question": {"type": "string"},
                "sections": {"type": "array", "items": {"type": "object", "properties": {
                    "title": {"type": "string"},
                    "claim_ids": {"type": "array", "items": {"type": "string"}},
                    "intro": {"type": "string", "description": "Optional framing prose; must not add facts."}},
                    "required": ["title"]}}},
             "required": ["question", "sections"]},
            _outline, read_only=True, category="research")
    reg.add("write_report",
            "Compose the markdown report from the saved outline and the evidence ledger. Every bullet is a "
            "recorded claim. Set require_evidence to check all claims against their cited excerpts before export.",
            {"type": "object", "properties": {"title": {"type": "string"},
                                              "require_evidence": {"type": "boolean", "default": False},
                                              "correction_retrieval": {"type": "string",
                                                                       "enum": ["bm25", "identifier", "rerank"],
                                                                       "default": "bm25"}}},
            _write, read_only=True, parallel_safe=False, timeout=600, category="research")
    reg.add("export_report",
            "Save the last checked report as Markdown, including the verified quotes and source references. "
            "Replaces the destination if it already exists.",
            {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
            _export, read_only=False, parallel_safe=False, category="research")
    reg.add("review_report",
            "Read-only rubric review (relevance, faithfulness, completeness, citation quality) of the composed "
            "report; never rewrites it. Returns per-dimension scores, issues and pass/revise.",
            {"type": "object", "properties": {}}, _review, read_only=True, timeout=600, category="research")
