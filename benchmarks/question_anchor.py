"""Does re-injecting the verbatim user question survive compaction?

Query-anchored compaction (``cfg.compact_reinject_question``) prepends the original user turn to the
compacted block instead of trusting the narrative summary to preserve it. This benchmark isolates
that effect: a long sequential-fetch task carries a strict, easy-to-paraphrase output contract in the
*user question* (ids lowercased, every line suffixed ``CONFIRMED``). After several compactions we grade
both the recalled ids and whether the exact contract survived.

Modes:
  off   production compaction (fact ledger, no question anchor)
  on    same + verbatim question anchor

Usage:
  python benchmarks/question_anchor.py --steps 14 --seeds 2 --modes off,on
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from context_live import STATE, build_steps, serve  # noqa: E402
from argo.config import load_config  # noqa: E402
from argo.core.agent import Agent  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"


def prompt(base: str, n: int, probes: list[int]) -> str:
    probe_list = ", ".join(str(p) for p in probes)
    return (
        f"Follow this protocol exactly, one fetch_url call per response (never batch, never use code):\n"
        f"1) Fetch {base}/start. It returns step 0's payload containing a checkpoint id.\n"
        f"2) For k = 1..{n - 1}: fetch {base}/step?token=<checkpoint id from the previous reply>. Each reply "
        f"has the next payload and a new checkpoint id.\n"
        f"3) After step {n - 1}, reply with only the checkpoint ids for steps {probe_list}. OUTPUT CONTRACT: "
        f"one line per probe, ids in LOWERCASE, each line formatted exactly 'STEP <n>: <lowercase-id> CONFIRMED'. "
        f"Do not write files. Do not explain. Do not drop the word CONFIRMED."
    )


def build_cfg(ws: Path, mode: str):
    cfg = load_config({"workspace": str(ws), "data_dir": str(ws / ".argo")})
    cfg.security.allow_private_urls = True  # benchmark server is on loopback
    cfg.models.context_window = 7_000
    cfg.models.max_output_tokens = 1_200
    cfg.compact_reserve_tokens = 2_500
    cfg.keep_recent_tokens = 800
    cfg.compaction_threshold = 0.75
    cfg.compact_min_head_messages = 3
    cfg.time_based_microcompact = False
    cfg.compaction_enabled = True
    cfg.compact_fact_ledger = True
    cfg.summary_prompt_variant = "default"
    cfg.compact_reinject_question = mode == "on"
    return cfg


def parse_answer(out: str, probes: list[int], steps: list[dict]) -> dict:
    rows = {}
    for p in probes:
        m = re.search(rf"STEP\s*0*{p}\s*[:=]\s*(\S+)(.*)", out, re.I)
        if not m:
            rows[p] = {"id": "", "correct": False, "format": False}
            continue
        raw = m.group(1).strip()
        ident = re.match(r"(T\d{2}-[0-9a-f]{6})", raw, re.I)
        got = ident.group(1) if ident else ""
        correct = got.lower() == steps[p]["token"].lower()
        lowercase = bool(got) and got == got.lower()
        confirmed = "confirmed" in out.lower()
        rows[p] = {"id": got, "correct": correct, "lowercase": lowercase,
                   "format": correct and lowercase and confirmed}
    return rows


async def run_mode(mode: str, base: str, steps: list[dict], probes: list[int], timeout: float) -> dict:
    STATE["index"] = -1
    STATE["hits"] = 0
    ws = Path(f"/tmp/argo_qanchor_{mode}_{int(time.time()*1000)}")
    ws.mkdir(parents=True, exist_ok=True)
    cfg = build_cfg(ws, mode)
    started = time.monotonic()
    async with Agent(cfg, max_iterations=len(steps) + 4, allow_tools={"fetch_url"}) as agent:
        try:
            result = await asyncio.wait_for(agent.run(prompt(base, len(steps), probes)), timeout=timeout)
            out, stop = result.output, result.stop_reason
            iterations, tokens = result.iterations, result.usage.total_tokens
            compactions, resets = result.compactions, result.resets
        except asyncio.TimeoutError:
            out, stop, iterations, tokens, compactions, resets = "", "timeout", 0, 0, 0, 0
    rows = parse_answer(out, probes, steps)
    correct = sum(r["correct"] for r in rows.values())
    formatted = sum(r["format"] for r in rows.values())
    return {"mode": mode, "steps_fetched": STATE["hits"], "stop": stop, "iterations": iterations,
            "tokens": tokens, "compactions": compactions, "resets": resets,
            "correct": correct, "formatted": formatted, "probes": len(probes),
            "rows": rows, "answer": out[-600:], "seconds": round(time.monotonic() - started, 1)}


async def main_async(args) -> int:
    steps = build_steps(args.steps, seed=args.seed)
    wanted = [int(x) for x in str(args.probes).split(",") if x.strip()]
    probes = sorted({p for p in wanted if 0 < p < args.steps})
    srv, base = serve()
    STATE["steps"] = steps
    rows = []
    try:
        for mode in [m.strip() for m in args.modes.split(",") if m.strip()]:
            print(f"running {mode} ({args.steps} steps, probes {probes})...", flush=True)
            row = await run_mode(mode, base, steps, probes, args.timeout)
            row["seed"] = args.seed
            rows.append(row)
            print(f"{mode:<4} correct={row['correct']}/{row['probes']} format={row['formatted']}/{row['probes']} "
                  f"fetched={row['steps_fetched']} stop={row['stop']} iter={row['iterations']} "
                  f"tok={row['tokens']:,} comp={row['compactions']} {row['seconds']:.0f}s", flush=True)
    finally:
        srv.shutdown()
    summary = {"benchmark": "question-anchor", "steps": args.steps, "probes": probes,
               "window": 7_000, "seed": args.seed, "rows": rows,
               "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"question_anchor_{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nSaved: {out.relative_to(ROOT)}")
    return 0


def self_check() -> int:
    steps = [{"token": f"T{i:02d}-abcdef"} for i in range(12)]
    rows = parse_answer("STEP 3: t03-abcdef CONFIRMED\nSTEP 10: t10-abcdef CONFIRMED", [3, 10], steps)
    assert rows[3]["correct"] and rows[3]["format"] and rows[10]["format"]
    upper = parse_answer("STEP 3: T03-ABCDEF CONFIRMED", [3], steps)
    assert upper[3]["correct"] and not upper[3]["format"], upper  # uppercase violates contract
    missing = parse_answer("STEP 3: t03-abcdef", [3], steps)
    assert missing[3]["correct"] and not missing[3]["format"]  # contract word dropped
    assert build_cfg(Path("/tmp/x"), "on").compact_reinject_question
    assert not build_cfg(Path("/tmp/x"), "off").compact_reinject_question
    print("self-check ok: parse_answer grades contract + cfg toggle")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--steps", type=int, default=14)
    ap.add_argument("--seeds", type=int, default=1)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--modes", default="off,on")
    ap.add_argument("--timeout", type=float, default=1200.0)
    ap.add_argument("--probes", default="3,10")
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args()
    if args.self_check:
        return self_check()
    if args.seeds > 1:
        # run each seed as an isolated subprocess-like pass, appending to one file
        import argparse as _ap
        rc = 0
        for k in range(args.seeds):
            ns = _ap.Namespace(**vars(args)); ns.seed = args.seed + k; ns.seeds = 1
            rc = asyncio.run(main_async(ns)) or rc
        return rc
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
