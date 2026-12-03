"""R4: multi-section report synthesis.

Outline -> sections -> claims. The ledger is the *only* source of facts: a section body is composed solely
from `Claim` records already in the ledger, each carrying its citations and verification verdict. Caller-
supplied section intros are optional framing prose and must not introduce facts. A separate read-only
reviewer grades the composed document against an outline/rubric, and surfaces the verifier verdicts.

This is deliberately structural rather than free-form generation: it makes "no fabricated citations" and
"every bullet is grounded in a recorded claim" harness guarantees instead of prompt advice (cf. ALCE).
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .ledger import VERDICT_MARK, EvidenceLedger

_JSON_RE = re.compile(r"\{.*\}", re.S)

REVIEW_PROMPT = """You are a read-only reviewer of a research report. You never rewrite it; you grade it.

QUESTION: {question}

OUTLINE (sections and the ledger claim ids each must cover):
{outline}

LEDGER CLAIMS AVAILABLE:
{claims}

REPORT UNDER REVIEW:
{report}

Grade each rubric dimension 0-5:
- relevance: each section answers the question and its stated sub-topic.
- faithfulness: every factual bullet restates a ledger claim faithfully; no invented facts or numbers.
- completeness: every outline section exists and covers its assigned claims.
- citation_quality: every bullet carries citations that exist in the ledger.

Reply with JSON only:
{{"scores": {{"relevance": <0-5>, "faithfulness": <0-5>, "completeness": <0-5>, "citation_quality": <0-5>}},
"issues": ["<concrete problem, or empty list>"], "verdict": "pass|revise"}}
Use verdict "revise" if any score is below 4 or a faithfulness issue exists."""


@dataclass
class Section:
    title: str
    claim_ids: list[str] = field(default_factory=list)
    intro: str = ""


@dataclass
class ReportOutline:
    question: str
    sections: list[Section] = field(default_factory=list)

    @classmethod
    def from_texts(cls, question: str, sections: list[Any]) -> "ReportOutline":
        """Build from [{"title": ..., "claim_ids": [...], "intro": ...}, ...] or [(title, [ids]), ...]."""
        built: list[Section] = []
        seen: set[str] = set()
        for raw in sections or []:
            if isinstance(raw, dict):
                title = str(raw.get("title", "")).strip()
                claim_ids = [str(c).strip() for c in (raw.get("claim_ids") or []) if str(c).strip()]
                intro = str(raw.get("intro", "") or "")
            else:
                title, claim_ids = str(raw[0]).strip(), [str(c).strip() for c in (raw[1] or [])]
                intro = ""
            if not title:
                raise ValueError("each section needs a non-empty title")
            key = title.lower()
            if key in seen:
                raise ValueError(f"duplicate section title: {title!r}")
            seen.add(key)
            built.append(Section(title=title, claim_ids=claim_ids, intro=intro))
        if not built:
            raise ValueError("an outline needs at least one section")
        return cls(question=question.strip(), sections=built)

    def assigned_ids(self) -> list[str]:
        out: list[str] = []
        for sec in self.sections:
            out.extend(sec.claim_ids)
        return out

    def render(self) -> str:
        lines = [f"Outline for: {self.question}"]
        for i, sec in enumerate(self.sections, 1):
            ids = ", ".join(sec.claim_ids) or "(none assigned)"
            lines.append(f"{i}. {sec.title} <- {ids}")
        return "\n".join(lines)


def _validate(ledger: EvidenceLedger, outline: ReportOutline) -> None:
    unknown = [cid for cid in outline.assigned_ids() if cid not in ledger.claims]
    if unknown:
        valid = ", ".join(ledger.claims) or "(no claims recorded)"
        raise KeyError(f"outline references unknown claim ids: {', '.join(unknown)}; valid: {valid}")


def synthesize(ledger: EvidenceLedger, outline: ReportOutline, title: str | None = None,
               include_unplaced: bool = True, *,
               evidence: dict[str, dict[str, str]] | None = None) -> "tuple[str, dict[str, object]]":
    """Compose a markdown report whose facts are only ledger claims. Returns (markdown, stats)."""
    _validate(ledger, outline)
    used: set[str] = set()
    lines: list[str] = [f"# {title or outline.question or 'Research report'}", ""]

    def claim_line(cid: str) -> str:
        claim = ledger.claims[cid]
        mark = VERDICT_MARK.get(claim.verdict, "?")
        cites = ", ".join(claim.citations) or "UNCITED"
        link = f" · [Evidence {cid}](#evidence-{cid.lower()})" if evidence and cid in evidence else ""
        return f"- [{mark}] {claim.text} ({cites}){link}"

    if outline.question:
        lines += [f"_Question: {outline.question}_", ""]
    for sec in outline.sections:
        lines += [f"## {sec.title}", ""]
        if sec.intro:
            lines += [sec.intro.strip(), ""]
        seen_in_section: set[str] = set()
        for cid in sec.claim_ids:
            if cid in seen_in_section:
                continue
            seen_in_section.add(cid)
            lines.append(claim_line(cid))
            used.add(cid)
        if not seen_in_section:
            lines.append("_(no claims assigned)_")
        lines.append("")
    unplaced = [cid for cid in ledger.claims if cid not in used]
    if unplaced and include_unplaced:
        lines += ["## Other findings", ""]
        for cid in unplaced:
            lines.append(claim_line(cid))
        lines.append("")
    if evidence:
        lines += ["## Evidence", ""]
        for cid, quotes in evidence.items():
            if cid not in used and not (include_unplaced and cid in unplaced):
                continue
            lines += [f'<a id="evidence-{cid.lower()}"></a>', f"### {cid}", ""]
            for sid, quote in quotes.items():
                # Fences preserve Markdown and HTML from excerpts as literal text.
                fence = "~" * max(3, 1 + max((len(run) for run in re.findall(r"~+", quote)), default=0))
                lines += [f"[{sid}](#source-{sid.lower()})", "", fence, quote, fence, ""]
    lines += ["## Sources", ""]
    for src in ledger.sources.values():
        if evidence:
            recorded = datetime.fromtimestamp(src.fetched_at, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
            lines += [f'<a id="source-{src.id.lower()}"></a>', ""]
            lines += [f"- [{src.id}] {src.title + ' — ' if src.title else ''}{src.url} (recorded {recorded})", ""]
            continue
        lines.append(f"- [{src.id}] {src.title + ' — ' if src.title else ''}{src.url}")
    stats: dict[str, object] = {
        "sections": len(outline.sections),
        "claims_total": len(ledger.claims),
        "claims_placed": len(used),
        "claims_unplaced": 0 if not include_unplaced else len(unplaced),
        "empty_sections": sum(1 for s in outline.sections if not s.claim_ids),
        "citation_coverage": round(sum(bool(ledger.claims[c].citations) for c in used) / len(used), 4)
        if used else 0.0,
    }
    return "\n".join(lines).rstrip() + "\n", stats


def structural_issues(ledger: EvidenceLedger, outline: ReportOutline) -> tuple[list[str], dict[str, int]]:
    """Deterministic pre-checks that do not need a model: empty sections and uncited placed claims."""
    issues: list[str] = []
    empty = 0
    for sec in outline.sections:
        if not sec.claim_ids:
            empty += 1
            issues.append(f"section {sec.title!r} has no assigned claims (missing coverage)")
    uncited = 0
    for cid in outline.assigned_ids():
        claim = ledger.claims.get(cid)
        if claim is not None and not claim.citations:
            uncited += 1
            issues.append(f"claim {cid} is uncited")
    return issues, {"empty_sections": empty, "uncited_claims": uncited}


def _parse_review(text: str) -> dict[str, Any]:
    match = _JSON_RE.search(text or "")
    if not match:
        return {"verdict": "unverified", "scores": {}, "issues": ["reviewer returned no JSON"], "passed": False}
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {"verdict": "unverified", "scores": {}, "issues": ["reviewer returned invalid JSON"], "passed": False}
    raw_scores = data.get("scores") if isinstance(data.get("scores"), dict) else {}
    scores: dict[str, int] = {}
    for key in ("relevance", "faithfulness", "completeness", "citation_quality"):
        try:
            scores[key] = max(0, min(5, int(round(float(raw_scores.get(key, 0))))))
        except (TypeError, ValueError, OverflowError):
            scores[key] = 0
    issues = [str(i)[:300] for i in (data.get("issues") or []) if str(i).strip()][:10]
    verdict = str(data.get("verdict", "")).lower().strip()
    if verdict not in ("pass", "revise"):
        verdict = "revise"
    passed = verdict == "pass" and min(scores.values()) >= 4 and not any(
        "fabricat" in i.lower() or "faithful" in i.lower() for i in issues)
    if not passed:
        verdict = "revise"
    return {"verdict": verdict, "scores": scores, "issues": issues, "passed": passed}


async def review_report(ledger: EvidenceLedger, outline: ReportOutline, report_md: str, llm: Any,
                        max_claim_chars: int = 240) -> dict[str, Any]:
    issues, sstats = structural_issues(ledger, outline)
    if issues:
        scores: dict[str, int] = {}
        if sstats["empty_sections"]:
            scores["completeness"] = 0
        if sstats["uncited_claims"]:
            scores["citation_quality"] = 0
        return {"verdict": "revise", "scores": scores, "issues": issues[:10], "passed": False,
                "deterministic": True}
    claim_lines = [f"[{c.id}] {c.text[:max_claim_chars]} ({', '.join(c.citations) or 'UNCITED'})"
                   for c in ledger.claims.values()]
    prompt = REVIEW_PROMPT.format(question=outline.question or "(none)", outline=outline.render(),
                                  claims="\n".join(claim_lines) or "(none)", report=report_md[:12000])
    raw = ""
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            resp = await llm.chat(_as_messages(prompt), tools=None, temperature=0.0, max_tokens=700)
            raw = (resp.message.content or "").strip()
            last_exc = None
            break
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if "429" not in str(exc) and "rate" not in str(exc).lower():
                break
            await asyncio.sleep(2.0 * (attempt + 1))
    if last_exc is not None:
        return {"verdict": "unverified", "scores": {}, "issues": [f"{type(last_exc).__name__}: {last_exc}"],
                "passed": False, "deterministic": False}
    result = _parse_review(raw)
    if result["verdict"] == "unverified" and raw:
        try:
            retry = await llm.chat(_as_messages(prompt + "\n\nRespond with the JSON object only, no prose."),
                                   tools=None, temperature=0.0, max_tokens=700)
            result = _parse_review((retry.message.content or "").strip())
        except Exception:  # noqa: BLE001
            pass
    result["deterministic"] = False
    return result


def _as_messages(prompt: str) -> list[Any]:
    from ..core.types import Message
    return [Message(role="user", content=prompt)]
