"""Long-horizon context-policy benchmark (synthetic, deterministic transcript).

Builds a ~30k-token agent transcript with facts planted at known steps, replays it through
compaction policies, then asks the model for 12 facts (early/mid/late). Reports how much of the
fact set survives, the tokens each policy would send on the final turn, and the extra tokens the
policy spent on summaries. Aimed at the question: how aggressively should we compact?

Usage:
  python benchmarks/context_bench.py --policies full,microcompact,autocompact_75,autocompact_95,reset
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from argo.config import load_config  # noqa: E402
from argo.core.context import ContextManager  # noqa: E402
from argo.core.tokens import estimate_messages  # noqa: E402
from argo.core.types import Message, ToolCall, Usage  # noqa: E402
from argo.llm.client import LLMClient, LLMError  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"
POLICIES = {
    "full": 0.75, "microcompact": 0.75, "autocompact_50": 0.50, "autocompact_75": 0.75,
    "autocompact_90": 0.90, "autocompact_95": 0.95, "reset": 0.75,
}
FILLER = ("The pipeline processed a batch of records and reported no anomalies. "
          "Metrics stayed within the expected envelope for this phase of the run. ")


def build_transcript(steps: int, seed: int = 7) -> tuple[list[Message], dict[int, str]]:
    rng = random.Random(seed)
    facts: dict[int, str] = {}
    msgs = [Message(role="system", content="You are an operations agent. Work through the checklist.")]
    for i in range(steps):
        value = f"{rng.randrange(10**6):06d}-{rng.choice('ABCDEFGH')}"
        facts[i] = value
        msgs.append(Message(role="user", content=f"Step {i}: inspect shard {i} and record its checksum."))
        msgs.append(Message(role="assistant", content="",
                            tool_calls=[ToolCall(id=f"call_{i}", name="bash",
                                                 arguments=json.dumps({"command": f"inspect {i}"}))]))
        body = (f"shard {i} inspection complete.\nFACT-{i:02d}: {value}\n" + FILLER * 12)
        msgs.append(Message(role="tool", tool_call_id=f"call_{i}", name="bash", content=body))
        msgs.append(Message(role="assistant", content=f"Shard {i} ok."))
    return msgs, facts


def make_cfg(args, threshold: float):
    cfg = load_config({"wire_api": args.wire_api})
    cfg.models.context_window = args.window
    cfg.models.max_output_tokens = args.output
    cfg.compaction_threshold = threshold
    cfg.keep_recent_tokens = args.keep_recent
    cfg.compact_reserve_tokens = 13_000
    cfg.compact_max_failures = 3
    cfg.compact_fact_ledger = not args.no_ledger
    cfg.time_based_microcompact = False
    cfg.spool_dir = Path("/tmp")
    return cfg


async def apply_policy(name: str, msgs: list[Message], cm: ContextManager) -> list[Message]:
    # Context management edits individual messages in place. Each arm gets the raw transcript.
    out = [replace(message) for message in msgs]
    if name == "full":
        return out
    if name == "microcompact":
        cm.microcompact(out, keep_recent=8, limit=1400)
        return out
    if name == "reset":
        _handoff, kept = await cm.make_handoff(out, state_summary="operations checklist")
        return kept
    return await cm.manage(out)


@dataclass
class MeasuredCalls:
    client: LLMClient
    timeout: float
    stream: bool
    usage: Usage = field(default_factory=Usage)
    calls: int = 0
    errors: list[str] = field(default_factory=list)
    finish_reasons: list[str] = field(default_factory=list)

    async def chat(self, messages, **kwargs):
        self.calls += 1
        try:
            request = self.client.collect_stream if self.stream else self.client.chat
            async with asyncio.timeout(self.timeout):
                response = await request(messages, **kwargs)
        except TimeoutError:
            self.errors.append("timeout")
            raise
        except LLMError as exc:
            self.errors.append(f"http_{exc.status}" if exc.status else "provider_error")
            raise
        self.usage.add(response.usage)
        self.finish_reasons.append(response.finish_reason)
        if not (response.message.content or "").strip():
            self.errors.append(f"empty_{response.finish_reason}")
        return response

    def metrics(self):
        return {"calls": self.calls, "errors": self.errors, **self.usage.as_dict()}


async def ask_facts(llm: MeasuredCalls, msgs: list[Message], facts: dict[int, str],
                    probes: list[int]) -> tuple[int | None, str]:
    question = ("Answer from the conversation above. Reply with one line per fact: FACT-<nn>: <value>\n"
                "Facts to report:\n" + "\n".join(f"FACT-{i:02d}" for i in probes))
    convo = [*msgs, Message(role="user", content=question)]
    try:
        resp = await llm.chat(convo, tools=None, temperature=0.0, max_tokens=800)
    except (TimeoutError, LLMError):
        return None, ""
    if llm.errors:
        return None, ""
    text = resp.message.content or ""
    hits = 0
    for i in probes:
        m = re.search(rf"FACT-{i:02d}\s*[:=]\s*(\S+)", text)
        if m and m.group(1).strip(".,;") == facts[i]:
            hits += 1
    return hits, text[:400]


async def main_async(args) -> int:
    msgs, facts = build_transcript(args.steps, args.seed)
    tokens = estimate_messages(msgs)
    probes = [1, 3, 5, 8, 13, 21, 26, 31, 38, 45, 52, min(args.steps - 1, 57)]
    probes = sorted({p for p in probes if p in facts})
    print(f"transcript: {len(msgs)} messages, ~{tokens:,} tokens, probes={probes}", flush=True)
    rows = []
    for name in args.policies:
        threshold = POLICIES[name]
        cfg = make_cfg(args, threshold)
        started = time.monotonic()
        async with LLMClient(cfg) as llm:
            summary = MeasuredCalls(llm, args.timeout, args.stream)
            probe = MeasuredCalls(llm, args.timeout, args.stream)
            cm = ContextManager(cfg, llm=summary)
            final = await apply_policy(name, msgs, cm)
            final = [m for m in final if not m.internal]
            hits, preview = await ask_facts(probe, final, facts, probes)
        row = {
            "policy": name,
            "final_tokens": estimate_messages(final),
            "compactions": cm.stats.compactions,
            "microcompactions": cm.stats.microcompactions,
            "resets": cm.stats.resets,
            "fact_hits": hits,
            "fact_total": len(probes),
            "accuracy": round(hits / len(probes), 3) if hits is not None else None,
            "summary_usage": summary.metrics(),
            "probe_usage": probe.metrics(),
            "seconds": round(time.monotonic() - started, 1),
            "preview": preview,
        }
        rows.append(row)
        print(f"{name:<16} tokens={row['final_tokens']:>7,} "
              f"({hits}/{len(probes)}) comp={row['compactions']} micro={row['microcompactions']} "
              f"reset={row['resets']} {row['seconds']:>5.1f}s "
              f"summary={summary.usage.total_tokens} probe={probe.usage.total_tokens} "
              f"errors={summary.errors + probe.errors}", flush=True)
    out = {"benchmark": "context-policy-synthetic", "protocol_version": 2, "steps": args.steps,
           "seed": args.seed, "window": args.window, "output": args.output, "keep_recent": args.keep_recent,
           "model": cfg.provider.model, "summary_model": cfg.cheap_model or cfg.provider.model,
           "wire_api": cfg.provider.wire_api, "stream": args.stream, "request_timeout": args.timeout,
           "fact_ledger": not args.no_ledger,
           "transcript_tokens": tokens, "probes": probes, "rows": rows,
           "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    path = args.result or RESULTS / f"context_{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"\nSaved: {path}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=60)
    ap.add_argument("--window", type=int, default=32_000)
    ap.add_argument("--output", type=int, default=4_000)
    ap.add_argument("--keep-recent", type=int, default=6_000)
    ap.add_argument("--policies", default="full,microcompact,autocompact_75,autocompact_95,reset")
    ap.add_argument("--no-ledger", action="store_true", help="ablation: disable verbatim fact ledger")
    ap.add_argument("--seed", type=int, default=7, help="seed for the synthetic transcript")
    ap.add_argument("--timeout", type=float, default=180, help="overall deadline per model call in seconds")
    ap.add_argument("--stream", action="store_true", help="use the provider's streaming transport")
    ap.add_argument("--wire-api", choices=("chat", "responses"))
    ap.add_argument("--result", type=Path, help="Write this run to an explicit JSON path")
    args = ap.parse_args()
    args.policies = [name.strip() for name in args.policies.split(",")]
    if any(name not in POLICIES for name in args.policies):
        ap.error("unknown context policy")
    if args.steps < 1 or args.timeout <= 0:
        ap.error("--steps and --timeout must be positive")
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
