"""Compare checked exports using BM25 and correction-focused reranking."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import tempfile
import time
from contextvars import ContextVar
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config  # noqa: E402
from argo.llm.client import LLMClient  # noqa: E402
from argo.research.verify import CorrectionIndex  # noqa: E402
from benchmarks.correction_rerank import rank_case  # noqa: E402
from benchmarks.correction_retrieval import CASES, source_texts  # noqa: E402
from benchmarks.report_export import RESULTS, Case, run_case, summarize  # noqa: E402

SCENARIOS = tuple(case for case in CASES if case.id in {"fare", "reading", "grant", "archive"})
SMOKE_SCENARIOS = tuple(case for case in CASES if case in SCENARIOS or case.id == "pickup")
ARMS = ("bm25", "rerank")
SELECTED = ContextVar("candidate_override", default=None)


async def compare(cfg, cases, arms, timeout, workers, *, production=False):
    gate = asyncio.Semaphore(workers)
    original = CorrectionIndex.select

    def select(index, claim, **kwargs):
        override = SELECTED.get()
        if override is not None:
            return {sid: (text, "Correction-focused rerank") for sid, text in override.items()}
        return original(index, claim, **kwargs)

    with tempfile.TemporaryDirectory(prefix="argo-rerank-export-") as directory:
        async with LLMClient(cfg) as llm:
            async def one(case, arm):
                async with gate:
                    retrieval = None
                    if arm == "rerank" and not production:
                        retrieval, = await rank_case(llm, case, timeout, asyncio.Semaphore(1),
                                                     arms=("correction",), include_passages=True)
                        passages = retrieval.pop("passages")
                        if retrieval["error"]:
                            return {"case": case.id, "arm": arm, "correct": None,
                                    "exported": False, "expected_export": case.correction is None,
                                    "usage": {"total": 0}, "retrieval": retrieval,
                                    "request_failures": [retrieval["error"]]}
                    else:
                        passages = None
                    token = SELECTED.set(passages)
                    try:
                        row = await run_case(Case(case.id, case.claim, (), (1,), case.correction is None),
                                             llm, Path(directory) / case.id / arm, timeout,
                                             source_texts=source_texts(case),
                                             correction_retrieval=arm if production else "bm25")
                    finally:
                        SELECTED.reset(token)
                print(f"{case.id}/{arm}: exported={row['exported']} correct={row['correct']} "
                      f"{row['request_failures']}", flush=True)
                return {**row, "arm": arm, "retrieval": retrieval}

            plan = [(case, arm) for i, case in enumerate(cases) for arm in (arms[::-1] if i % 2 else arms)]
            with patch.object(CorrectionIndex, "select", select):
                rows = await asyncio.gather(*(one(case, arm) for case, arm in plan))
    completed = {(row["case"], row["arm"]) for row in rows if row["correct"] is not None}
    matched = [case.id for case in cases if all((case.id, arm) in completed for arm in ARMS)]
    return {"benchmark": "correction-rerank-export", "model": cfg.provider.model,
            "rerank_model": cfg.models.rerank_model, "timeout": timeout, "candidate_budget": 3,
            "production": production,
            "suite_sha256": hashlib.sha256(json.dumps(
                [(asdict(case), source_texts(case)) for case in (SMOKE_SCENARIOS if production else SCENARIOS)],
                sort_keys=True).encode()).hexdigest(),
            "matched_cases": matched, "summary": {arm: summarize([row for row in rows if row["arm"] == arm])
                                                  for arm in ARMS},
            "matched_summary": {arm: summarize([row for row in rows if row["arm"] == arm and row["case"] in matched])
                                for arm in ARMS}, "rows": rows}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base-url")
    cli.add_argument("--model")
    cli.add_argument("--rerank-model")
    cli.add_argument("--timeout", type=float, default=150)
    cli.add_argument("--workers", type=int, default=4)
    cli.add_argument("--case", choices=[case.id for case in SMOKE_SCENARIOS], action="append")
    cli.add_argument("--arm", choices=ARMS, action="append")
    cli.add_argument("--production", action="store_true", help="Use the production rerank mode.")
    args = cli.parse_args()
    if args.timeout <= 0 or args.workers < 1:
        cli.error("timeout and workers must be positive")
    cfg = load_config({"base_url": args.base_url, "model": args.model})
    if args.rerank_model:
        cfg.models.rerank_model = args.rerank_model
    if not args.production and args.case and "pickup" in args.case:
        cli.error("the pickup smoke fixture requires --production")
    cases = [case for case in (SMOKE_SCENARIOS if args.production else SCENARIOS)
             if not args.case or case.id in args.case]
    arms = tuple(dict.fromkeys(args.arm)) if args.arm else ARMS
    result = asyncio.run(compare(cfg, cases, arms, args.timeout, args.workers, production=args.production))
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"correction_rerank_export_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))
    print(f"Saved: {path.relative_to(ROOT)}")
    return int(any(row["correct"] is None for row in result["rows"]))


if __name__ == "__main__":
    raise SystemExit(main())
