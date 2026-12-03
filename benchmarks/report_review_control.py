"""Compare reviewing a model-generated draft with generating a fresh draft."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config  # noqa: E402
from argo.core.types import Message  # noqa: E402
from argo.llm.client import LLMClient, LLMError  # noqa: E402
from benchmarks.report_evidence import (  # noqa: E402
    MAX_TOKENS, RESULTS, Case, cost_usd, grade, parse_rows, prompt, summarize,
)
from benchmarks.report_review import PAIRS, Pair, change_counts, review_pair  # noqa: E402

CASES = tuple(pair.case for pair in PAIRS if pair.case.id in {"parks", "transit", "archive"})


async def draft_response(cfg: Any, llm: Any, case: Case, timeout: float) -> dict[str, Any]:
    row: dict[str, Any] = {"error": None, "usage": {}, "estimated_usd": None}
    started = time.monotonic()
    findings = []
    try:
        async with asyncio.timeout(timeout):
            response = await llm.chat([Message(role="user", content=prompt(case))],
                                      temperature=0.0, max_tokens=MAX_TOKENS)
        row.update(model=response.model, usage=response.usage.as_dict(), estimated_usd=cost_usd(cfg, response),
                   finish_reason=response.finish_reason, response=response.message.content)
        findings = parse_rows(response.message.content or "")
    except (ValueError, LLMError, TimeoutError) as exc:
        row["error"] = type(exc).__name__
        if isinstance(exc, LLMError):
            row["http_status"] = exc.status
    return dict(row, findings=findings, score=grade(case, findings), seconds=round(time.monotonic() - started, 3))


async def compare_case(cfg: Any, llm: Any, case: Case, timeout: float, sem: asyncio.Semaphore) -> dict[str, Any]:
    async def generate():
        async with sem:
            return await draft_response(cfg, llm, case, timeout)

    async def review(draft):
        if draft["error"] is not None:
            return None
        pair = Pair(case, tuple((row["id"], row["value"], tuple(row["sources"])) for row in draft["findings"]))
        async with sem:
            return await review_pair(cfg, llm, pair, timeout)

    draft = await generate()
    print(f"{case.id} draft: {draft['score']['correct_answers']} correct, {draft['error'] or 'completed'}", flush=True)
    fresh, reviewed = await asyncio.gather(generate(), review(draft))
    fresh["changes"] = change_counts(draft["score"], fresh["score"])
    print(f"{case.id} fresh: {fresh['score']['supported_claims']} supported ({fresh['error'] or 'completed'}); "
          f"review: {reviewed['score']['supported_claims'] if reviewed else 'skipped'} supported "
          f"({(reviewed['error'] or 'completed') if reviewed else 'missing draft'})", flush=True)
    return {"case": case.id, "draft": draft, "fresh": fresh, "reviewed": reviewed}


def summarize_comparison(rows: list[dict]) -> dict:
    matched = [row for row in rows if all(row[arm] is not None and row[arm]["error"] is None
                                          for arm in ("draft", "fresh", "reviewed"))]
    return {
        "matched_cases": [row["case"] for row in matched],
        "matched_scores": {arm: summarize([row[arm] for row in matched])
                           for arm in ("draft", "fresh", "reviewed")} if matched else {},
        "all_returned_tokens": {arm: sum(row[arm]["usage"].get("total", 0) for row in rows if row[arm] is not None)
                                for arm in ("draft", "fresh", "reviewed")},
        "request_failures": {arm: sum(row[arm] is None or row[arm]["error"] is not None for row in rows)
                             for arm in ("draft", "fresh", "reviewed")},
    }


async def evaluate(cfg, cases, timeout, workers):
    async with LLMClient(cfg) as llm:
        sem = asyncio.Semaphore(workers)
        rows = await asyncio.gather(*(compare_case(cfg, llm, case, timeout, sem) for case in cases))
    return {
        "benchmark": "report-review-vs-fresh-draft", "requested_model": cfg.provider.model,
        "suite_sha256": hashlib.sha256(json.dumps([asdict(case) for case in CASES], sort_keys=True).encode()).hexdigest(),
        "per_request_timeout": timeout, "temperature": 0.0, "max_output_tokens": MAX_TOKENS,
        "workers": workers, "summary": summarize_comparison(rows), "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url")
    parser.add_argument("--model")
    parser.add_argument("--timeout", type=float, default=150)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--case", action="append", choices=[case.id for case in CASES])
    args = parser.parse_args()
    if args.timeout <= 0 or args.workers < 1:
        parser.error("timeout and workers must be positive")
    cfg = load_config({"base_url": args.base_url, "model": args.model})
    cases = tuple(case for case in CASES if not args.case or case.id in args.case)
    result = asyncio.run(evaluate(cfg, cases, args.timeout, args.workers))
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"report_review_control_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))
    print(f"Saved: {path.relative_to(ROOT)}")
    return int(len(result["summary"]["matched_cases"]) != len(cases))


if __name__ == "__main__":
    raise SystemExit(main())
