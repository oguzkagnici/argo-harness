"""F7: dream cadence by new material vs a fixed timer.

The daemon used to dream every N hours regardless of whether anything new had happened. The 40-lesson experiment
showed one pass already reaches full recall, so a timed dream with no new transcripts is pure cost. This benchmark
simulates both schedulers over the same 40 lessons / 5 sessions:

  always  — dream after every session (what a short timer would do)
  new     — dream only when >= threshold *new* transcripts accumulated since the last dream (daemon rule)

Scored with the CL-Bench-style recall/stale probes from memory_loop.

Usage:
  python benchmarks/dream_cadence.py --lessons 40 --sessions 5 --threshold 20
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from memory_loop import probe, rate, synthetic_lessons  # noqa: E402

from argo.config import load_config  # noqa: E402
from argo.llm.client import LLMClient  # noqa: E402
from argo.memory.dream import DreamEngine  # noqa: E402
from argo.memory.store import MemoryStore  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"


def groups(lessons: list[dict], sessions: int) -> list[list[dict]]:
    sessions = max(1, sessions)
    out: list[list[dict]] = [[] for _ in range(sessions)]
    for i, lesson in enumerate(lessons):
        out[i % sessions].append(lesson)
    return out


async def arm(policy: str, threshold: int, lessons: list[dict], sessions: int, cfg, llm) -> dict:
    tmp = tempfile.TemporaryDirectory(prefix=f"argo_cadence_{policy}_")
    store = MemoryStore(Path(tmp.name) / "memory.sqlite", embed=llm.embed,
                        rerank=lambda q, d, n: llm.rerank(q, d, top_n=n),
                        model=cfg.models.embedding_model or "default")
    eng = DreamEngine(store, llm, cfg=cfg)
    seen = 0
    dreams = 0
    seconds = 0.0
    cycle_log = []
    try:
        sids = [f"bench{s}" for s in range(max(1, sessions))]
        for s, group in enumerate(groups(lessons, sessions)):
            for lesson in group:
                await store.add(lesson["stale"], layer="note", kind="fact", importance=0.75,
                                confidence=0.9, source="bench:stale")
                store.log(sids[s], "user", f"Update: {lesson['correction']}")
                store.log(sids[s], "assistant", f"Noted. {lesson['correction']}")
            count = store.stats()["transcripts"]
            due = policy == "always" or (count - seen) >= threshold
            if due:
                t0 = time.monotonic()
                await eng.run(session_ids=sids[: s + 1], apply=True)
                seconds += time.monotonic() - t0
                dreams += 1
                seen = count
            cycle_log.append({"session": s, "transcripts": count, "dreamed": due})
        after = [await probe(store, lesson, 3) for lesson in lessons]
        return {"policy": policy, "threshold": threshold if policy == "new" else 0,
                "dreams": dreams, "lessons": len(lessons), "seconds": round(seconds, 1),
                "correct_rate": rate(after, "correct"), "stale_rate": rate(after, "stale"),
                "cycles": cycle_log}
    finally:
        store.close()
        tmp.cleanup()


async def main_async(args) -> int:
    cfg = load_config()
    lessons = synthetic_lessons(args.lessons, args.seed)
    rows = []
    async with LLMClient(cfg) as llm:
        for policy in ("always", "new"):
            row = await arm(policy, args.threshold, lessons, args.sessions, cfg, llm)
            rows.append(row)
            print(f"{policy:<7} dreams={row['dreams']} correct={row['correct_rate']:.2f} "
                  f"stale={row['stale_rate']:.2f} wall={row['seconds']:.0f}s "
                  f"cycles={[(c['session'], c['dreamed']) for c in row['cycles']]}", flush=True)
    summary = {"benchmark": "dream-cadence", "lessons": len(lessons), "sessions": args.sessions,
               "threshold": args.threshold, "rows": rows,
               "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"dream_cadence_{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Saved: {out.relative_to(ROOT)}")
    return 0


def self_check() -> int:
    ls = [{"id": i} for i in range(40)]
    g = groups(ls, 5)
    assert len(g) == 5 and sum(len(x) for x in g) == 40
    assert groups(ls, 1)[0] == ls
    # simulate the daemon rule: 16 transcripts/session, threshold 20 -> dreams at sessions 2 and 4
    seen, dream_cycles, counts = 0, [], []
    for s in range(5):
        count = 16 * (s + 1)
        counts.append(count)
        if count - seen >= 20:
            dream_cycles.append(s)
            seen = count
    assert dream_cycles == [1, 3], dream_cycles
    print(f"self-check ok: 5 sessions, daemon rule dreams at {dream_cycles} if threshold=20")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--lessons", type=int, default=40)
    ap.add_argument("--sessions", type=int, default=5)
    ap.add_argument("--threshold", type=int, default=20)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--self-check", action="store_true")
    args = ap.parse_args()
    if args.self_check:
        return self_check()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
