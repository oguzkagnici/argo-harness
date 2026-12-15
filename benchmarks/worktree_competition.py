"""Paired SWE-bench Lite generation with fixed file localization and output allowance."""
import argparse
import asyncio
import json
import time
from pathlib import Path

from argo.config import load_config
from argo.core.competition import compete
from argo.core.worktree import _git
from argo.llm.client import LLMClient


async def run(args):
    instance = json.loads(args.instance.read_text())
    if await _git(args.repo, "rev-parse", "HEAD") != instance["base_commit"]:
        raise ValueError("Check out the instance base commit first")
    cfg = load_config({"workspace": args.repo, "wire_api": "chat"})
    report = {"instance_id": instance["instance_id"], "files": args.files, "rows": []}
    args.out.mkdir(parents=True, exist_ok=True)
    async with LLMClient(cfg) as llm:
        for seed in args.seeds:
            for n in ([1, 2] if seed % 2 == 0 else [2, 1]):
                start = time.monotonic()
                result = await compete(args.repo, instance["problem_statement"], args.files, llm,
                                       candidates=n, output_budget=args.budget, seed=seed)
                row = {**result, "seconds": round(time.monotonic() - start, 2)}
                for proposal in row["candidates"]:
                    proposal.pop("patch", None)
                prediction = {"model_name_or_path": f"argo-{n}", "instance_id": instance["instance_id"],
                              "model_patch": row.pop("patch")}
                (args.out / f"pred-{seed}-{n}.jsonl").write_text(json.dumps(prediction) + "\n")
                report["rows"].append(row)
                (args.out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
                print(seed, n, row["verdict"], row["seconds"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance", type=Path)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--file", dest="files", action="append", required=True)
    parser.add_argument("--budget", type=int, default=6000)
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1])
    asyncio.run(run(parser.parse_args()))
