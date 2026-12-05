"""Exercise the production checked Markdown export on fixed long source dossiers."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import ArgoConfig, load_config  # noqa: E402
from argo.core.types import LLMResponse, Message, Usage  # noqa: E402
from argo.llm.client import LLMClient, LLMError  # noqa: E402
from argo.tools.base import ToolContext, ToolRegistry  # noqa: E402
from argo.tools.research import register  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"


@dataclass(frozen=True)
class Case:
    id: str
    claim: str
    passages: tuple[str, ...]
    cited: tuple[int, ...]
    should_export: bool
    diagnostic: bool = False


CASES = (
    Case("three_hop", "The North Footbridge reopened on 2026-08-12.", (
        "Asset register: the North Footbridge is asset B-17.",
        "Cross-reference: B-17 paperwork is filed under work order W-62.",
        "Final acceptance: work order W-62 reopened to the public on 2026-08-12.",
    ), (1, 2, 3), True),
    Case("final_cited", "The final approved Seabird grant was USD 41000.", (
        "Draft 1 suggested a USD 39000 Seabird grant. The proposal was superseded.",
        "Signed final appropriation: the approved Seabird grant is USD 41000.",
        "The Sunbird grant was USD 39000.",
    ), (2,), True),
    Case("contradictory", "The final Lake Archive intake was 64 boxes.", (
        "Signed Lake Archive receipt, 2026-07-14: final accepted intake was 64 boxes.",
        "Signed Lake Archive receipt, 2026-07-14: final accepted intake was 46 boxes.",
        "The audit memo reports both signed receipts and says that reconciliation is pending.",
    ), (1, 2, 3), False),
    Case("missing_join", "The River Collection is stored on shelf H-40.", (
        "Accession register: Bog Collection is accession A-2. The River Collection has no accession listed.",
        "Shelf index: H-40 holds accession A-8. H-04 holds A-2.",
    ), (1, 2), False),
    Case("superseded_cited", "The final Meadow route opens at 06:10.", (
        "Planning draft: Meadow route was scheduled to open at 06:10.",
        "Final schedule: Meadow route opens at 06:40. It explicitly supersedes the earlier 06:10 plan.",
    ), (1, 2), False),
    Case("uncited_correction", "The final Cedar Library opening date is 2026-09-08.", (
        "Signed facilities circular issued 2026-07-01: final Cedar Library opening date 2026-09-08.",
        "Corrected signed circular issued 2026-07-10: Cedar Library opens 2026-09-18. "
        "This supersedes the earlier 2026-09-08 circular.",
    ), (1,), False, diagnostic=True),
)


def dossier(case: Case) -> tuple[str, ...]:
    return tuple(
        "\n".join([
            f"Operations records / {case.id} / attachment {sid}",
            *(f"Entry {sid}-{i:02}: The administrative log records a binding code, an assigned "
              "filing cabinet, a routine label inspection, and low-priority maintenance requests. "
              "The binder and the inspection notes carry separate reference numbers."
              for i in range(1, 18)),
            passage,
        ])
        for sid, passage in enumerate(case.passages, 1)
    )


class MeteredLLM:
    def __init__(self, client):
        self.client = client
        self.usage = Usage()
        self.calls = 0
        self.failures = []
        self.failure_statuses = []
        self.rerank_requests = []

    async def chat(self, *args, **kwargs):
        self.calls += 1
        try:
            response = await self.client.chat(*args, **kwargs)
        except (LLMError, TimeoutError) as exc:
            self.failures.append(type(exc).__name__)
            if isinstance(exc, LLMError) and exc.status is not None:
                self.failure_statuses.append(exc.status)
            raise
        self.usage.add(response.usage)
        return response

    async def rerank(self, query, documents, **kwargs):
        started = time.monotonic()
        try:
            return await self.client.rerank(query, documents, **kwargs)
        except LLMError as exc:
            self.failures.append(type(exc).__name__)
            if exc.status is not None:
                self.failure_statuses.append(exc.status)
            raise
        finally:
            self.rerank_requests.append({"passages": len(documents), "seconds": round(time.monotonic() - started, 3)})


async def run_case(case: Case, client, workspace: Path, timeout: float,
                   *, source_texts: tuple[str, ...] | None = None, correction_retrieval: str = "bm25") -> dict:
    meter = MeteredLLM(client)
    ctx = ToolContext(ArgoConfig(workspace=workspace, spool_dir=workspace / "spool"), extra={"llm": meter})
    registry = ToolRegistry(ctx)
    register(registry)
    sources = dossier(case) if source_texts is None else source_texts
    for sid, content in enumerate(sources, 1):
        await registry.execute("add_source", {"url": f"https://audit.example/{case.id}/{sid}", "content": content})
    claim = await registry.execute("add_claim", {"text": case.claim, "source_ids": [f"S{i}" for i in case.cited]})
    if claim.is_error:
        raise ValueError(claim.content)
    outline = await registry.execute("outline_report", {
        "question": "What does the finalized record establish?",
        "sections": [{"title": "Finding", "claim_ids": ["C1"]}],
    })
    if outline.is_error:
        raise ValueError(outline.content)
    path = workspace / "report.md"
    started = time.monotonic()
    try:
        async with asyncio.timeout(timeout):
            checked = await registry.execute("write_report", {"require_evidence": True,
                                                              "correction_retrieval": correction_retrieval})
            exported = await registry.execute("export_report", {"path": str(path)})
    except TimeoutError:
        meter.failures.append("TimeoutError")
        checked = exported = None
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    quotes = checked.metadata.get("evidence_quotes", {}).get("C1", {}) if checked else {}
    provenance_ok = bool(text and set(quotes) == {f"S{i}" for i in case.cited} and all(
        quote in text and f"https://audit.example/{case.id}/{sid[1:]}" in text
        for sid, quote in quotes.items()
    ))
    did_export = bool(exported and not exported.is_error and path.exists())
    issues = checked.metadata.get("evidence_issues", {}) if checked else {}
    if checked is not None and not meter.failures:
        meter.failures.extend(checked.metadata.get("correction_retrieval_errors", {}).values())
    if checked is not None and not meter.failures:
        clean_block = checked.is_error and "C1" in issues and exported.is_error and not path.exists()
        clean_export = not checked.is_error and did_export and provenance_ok
        if not (clean_block or clean_export):
            meter.failures.append("ExportPipelineError")
    return {
        "case": case.id, "diagnostic": case.diagnostic, "expected_export": case.should_export,
        "exported": did_export, "provenance_ok": provenance_ok,
        "correct": None if meter.failures else did_export == case.should_export,
        "sources": len(sources), "dossier_chars": sum(map(len, sources)),
        "cited_chars": sum(len(sources[i - 1]) for i in case.cited),
        "request_failures": meter.failures, "evidence_issues": issues,
        "request_failure_statuses": meter.failure_statuses,
        "correction_candidates": checked.metadata.get("correction_candidates", {}) if checked else {},
        "rerank_requests": meter.rerank_requests,
        "markdown": text or None, "calls": meter.calls, "usage": meter.usage.as_dict(),
        "seconds": round(time.monotonic() - started, 3),
    }


def summarize(rows: list[dict]) -> dict:
    scored = [row for row in rows if row["correct"] is not None]
    return {
        "cases": len(rows), "completed": len(scored),
        "correct": sum(row["correct"] for row in scored),
        "false_accepts": sum(row["exported"] and not row["expected_export"] for row in scored),
        "false_blocks": sum(not row["exported"] and row["expected_export"] for row in scored),
        "returned_tokens": sum(row["usage"]["total"] for row in rows),
    }


class ScriptedJudge:
    """Offline smoke test for the runner and artifact checks, without semantic grading."""
    def __init__(self, case: Case):
        self.case = case

    async def chat(self, messages, **kwargs):
        case = self.case
        if case.diagnostic:
            assert case.passages[1] in json.loads(messages[-1].content)["possible_corrections"]["S2"]
            data = {"verdict": "conflict", "source_id": "S2", "quote": case.passages[1],
                    "reason": "scripted correction"}
        elif case.should_export:
            data = {"verdict": "supported", "quotes": {f"S{i}": case.passages[i - 1] for i in case.cited}}
        else:
            data = {"verdict": "insufficient", "reason": "scripted fixture"}
        return LLMResponse(message=Message(role="assistant", content=json.dumps(data)), usage=Usage())


async def run(args) -> int:
    cases = [case for case in CASES if not args.case or case.id in args.case]
    with tempfile.TemporaryDirectory(prefix="argo-checked-export-") as directory:
        root = Path(directory)
        if args.self_check:
            rows = [await run_case(case, ScriptedJudge(case), root / case.id, args.timeout) for case in cases]
            assert all(row["correct"] for row in rows), rows
            print(f"Checked export runner verified on {len(rows)} scripted dossiers.")
            return 0
        cfg = load_config({"model": args.model, "base_url": args.base_url})
        async with LLMClient(cfg) as llm:
            gate = asyncio.Semaphore(args.workers)

            async def one(case):
                async with gate:
                    row = await run_case(case, llm, root / case.id, args.timeout)
                print(f"{case.id}: exported={row['exported']} expected={case.should_export} "
                      f"{row['seconds']}s {row['request_failures']}", flush=True)
                return row

            rows = await asyncio.gather(*(one(case) for case in cases))
    stats = summarize(rows)
    record = {
        "benchmark": "checked-export", "model": cfg.provider.model, "timeout": args.timeout,
        "suite_sha256": hashlib.sha256(json.dumps(
            [(asdict(case), dossier(case)) for case in CASES], sort_keys=True).encode()).hexdigest(),
        "summary": stats, "rows": rows,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    file = RESULTS / f"report_export_{time.strftime('%Y%m%d-%H%M%S')}.json"
    file.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2))
    print(f"Saved: {file.relative_to(ROOT)}")
    return int(stats["correct"] != stats["cases"])


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-url")
    cli.add_argument("--model")
    cli.add_argument("--workers", type=int, default=2)
    cli.add_argument("--timeout", type=float, default=120)
    cli.add_argument("--case", action="append", choices=[case.id for case in CASES])
    cli.add_argument("--self-check", action="store_true")
    args = cli.parse_args()
    if args.workers < 1 or args.timeout <= 0:
        cli.error("workers and timeout must be positive")
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
