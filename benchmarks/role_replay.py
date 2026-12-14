"""Paired role-routing pilot on pinned BFCL continuations and labeled review diffs."""
import argparse
import asyncio
import json
import re
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from bfcl_multi_turn import REVISION, LLMClient, load_cases, load_config, run_turns
from reviewer_router import TASKS, WRONG, build_case, review_case


async def main(checkout, output, suite):
    cases = load_cases(checkout)[:2]
    task = next(t for t in TASKS if t["id"] in WRONG)
    rows = []

    async def pair(i, case):
        for routed in ([False, True] if i % 2 == 0 else [True, False]):
            with tempfile.TemporaryDirectory() as tmp:
                cfg = load_config({"workspace": tmp, "data_dir": tmp, "wire_api": "chat"})
                model = cfg.provider.model
                cfg.providers = {"alias": replace(cfg.provider, env_key="")}
                cfg.models.embedding_model = cfg.models.rerank_model = ""
                cfg.models.temperature = 0.0
                cfg.models.max_output_tokens = 1500
                cfg.review_policy = cfg.router_policy = "off"
                cfg.compaction_enabled = False
                role = "coordinator" if isinstance(case, dict) else "reviewer"
                cfg.roles = {role: ["provider://alias/" + model]} if routed else {}
                row = dict(role=role, routed=routed)
                if role == "coordinator":
                    async with LLMClient(cfg) as llm:
                        result = await run_turns(case, "argo", llm, cfg, 65, replay=True)
                    turn = result["turns"][0]
                    row.update(case=case["id"], status=turn["status"], seconds=turn["seconds"],
                               correct=turn["call_trace_correct"] and turn["status"] == "final",
                               usage=turn["usage"])
                else:
                    repo, files = build_case(Path(tmp), task, case)
                    start = time.monotonic()
                    try:
                        async with asyncio.timeout(65):
                            review = await review_case(cfg, repo, files, task)
                    except TimeoutError:
                        review = {"verdict": "timeout", "tokens": None, "text": ""}
                    else:
                        if not re.search(r"VERDICT:\s*(PASS|FAIL)", review["text"], re.I):
                            review["verdict"] = "no_verdict"
                    truth = "PASS" if case else "FAIL"
                    row.update(case=task["id"], truth=truth, status=review["verdict"],
                               correct=review["verdict"] == truth, tokens=review["tokens"],
                               seconds=round(time.monotonic() - start, 3))
                print(row, flush=True)
                rows.append(row)
                output.write_text(json.dumps(dict(model=model, revision=REVISION, rows=rows), indent=2) + "\n")

    if suite == "bfcl":
        for i, case in enumerate(cases):
            await pair(i, case)
    else:
        await asyncio.gather(pair(0, True), pair(1, False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("suite", choices=("bfcl", "review"))
    asyncio.run(main(**vars(parser.parse_args())))
