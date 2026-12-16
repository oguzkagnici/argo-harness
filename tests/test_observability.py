"""Observability tests: JSONL summary metrics, trace rendering, tool duration capture."""
from __future__ import annotations

import json
from pathlib import Path

from argo.core.observability import load_events, render_trace, summarize
from argo.core.session import Session


def write_session(path: Path, events: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    return path


EVENTS = [
    {"ts": 100.0, "type": "run_start", "task": "research"},
    {"ts": 100.5, "type": "message", "role": "assistant", "content": "fetching",
     "tool_calls": [{"name": "fetch_url"}]},
    {"ts": 102.0, "type": "tool", "name": "fetch_url", "args": {"url": "u"}, "result": "ok",
     "is_error": False, "duration_s": 1.5},
    {"ts": 103.0, "type": "tool", "name": "bash", "args": {}, "result": "boom", "is_error": True,
     "duration_s": 4.25},
    {"ts": 104.0, "type": "context_compacted", "tokens": 1000},
    {"ts": 105.0, "type": "usage", "prompt_tokens": 900, "completion_tokens": 100, "total_tokens": 1000},
    {"ts": 106.0, "type": "run_end", "stop_reason": "final", "iterations": 2, "tokens": 1000},
]


def test_load_events_skips_bad_lines(tmp_path):
    p = tmp_path / "s.jsonl"
    p.write_text('{"type":"a"}\nnot json\n{"type":"b"}\n', encoding="utf-8")
    assert [e["type"] for e in load_events(p)] == ["a", "b"]
    assert load_events(tmp_path / "missing.jsonl") == []


def test_summarize_aggregates_tokens_errors_and_slowest(tmp_path):
    p1 = write_session(tmp_path / "a.jsonl", EVENTS)
    p2 = write_session(tmp_path / "b.jsonl", [EVENTS[5], dict(EVENTS[5], total_tokens=500),
                                              dict(EVENTS[6], tokens=500)])
    stats = summarize([p1, p2])

    assert stats["sessions"] == 2 and stats["runs"] == 2
    assert stats["tokens"]["total"] == 2500  # p1: 1000, p2: two usage events (1000 + 500)
    assert stats["tokens_per_run"]["max"] == 1500
    assert {k: stats["tools"][k] for k in ("calls", "errors", "error_rate", "slowest")} == {
        "calls": 2, "errors": 1, "error_rate": 0.5,
        "slowest": [("bash", 4.25, 1), ("fetch_url", 1.5, 1)],
    }
    assert stats["tools"]["by_tool"]["bash"] == {"calls": 1, "p50": 4.25, "p95": 4.25,
                                                 "mean": 4.25, "max": 4.25}
    assert stats["tokens_per_tool_call"] == 1250.0  # 2500 tokens / 2 tool calls
    assert stats["compactions"] == 1 and stats["resets"] == 0
    assert stats["stop_reasons"] == {"final": 2}  # both files have a run_end


def test_summarize_ignores_empty_files(tmp_path):
    (tmp_path / "empty.jsonl").write_text("", encoding="utf-8")
    assert summarize([tmp_path / "empty.jsonl"])["sessions"] == 0


def test_tokens_per_run_resets_between_runs(tmp_path):
    events = [
        {"ts": 1.0, "type": "run_start", "task": "a"},
        {"ts": 2.0, "type": "usage", "prompt_tokens": 1_000, "completion_tokens": 100, "total_tokens": 1_100},
        {"ts": 3.0, "type": "run_end", "stop_reason": "final", "iterations": 1},
        {"ts": 4.0, "type": "run_start", "task": "b"},
        {"ts": 5.0, "type": "usage", "prompt_tokens": 2_000, "completion_tokens": 100, "total_tokens": 2_100},
        {"ts": 6.0, "type": "run_end", "stop_reason": "final", "iterations": 1},
    ]
    stats = summarize([write_session(tmp_path / "multi.jsonl", events)])
    assert stats["runs"] == 2
    assert stats["tokens_per_run"] == {"mean": 1_600.0, "max": 2_100.0}


def test_render_trace_orders_and_formats():
    lines = render_trace(EVENTS)
    assert lines[0].startswith("   0.00s  run_start")
    assert any("tool   fetch_url 1.50s" in line for line in lines)
    assert any("tool   bash 4.25s ERROR" in line for line in lines)
    assert any("usage  1000 tok" in line for line in lines)
    assert any("assistant" in line and "fetch_url" in line for line in lines)
    assert render_trace([]) == ["(no events)"]


def test_render_trace_limit_keeps_tail():
    lines = render_trace(EVENTS, limit=2)
    assert len(lines) == 2


def test_session_records_tool_duration(tmp_path):
    from argo.config import ArgoConfig

    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "d", session_dir=tmp_path / "s",
                     index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                     spool_dir=tmp_path / "sp")
    cfg.ensure_dirs()
    sess = Session.create(cfg, None)
    sess.log_tool("bash", {"command": "sleep 1"}, "done", False, duration_s=1.25)
    sess.log_tool("bash", {"command": "false"}, "err", True)
    events = [e for e in sess.events() if e["type"] == "tool"]
    assert events[0]["duration_s"] == 1.25
    assert events[1]["is_error"] is True and events[1]["duration_s"] is None


def test_summarize_reads_short_usage_keys(tmp_path):
    p = write_session(tmp_path / "short.jsonl", [
        {"ts": 1.0, "type": "usage", "prompt": 120, "completion": 30, "total": 150},
        {"ts": 2.0, "type": "run_end", "stop_reason": "final"},
    ])
    stats = summarize([p])
    assert stats["tokens"] == {"prompt": 120, "completion": 30, "total": 150}
    assert any("150 tok" in line for line in render_trace(load_events(p)))


async def test_agent_mirrors_compaction_events_to_session(tmp_path):
    import pytest

    from argo.config import ArgoConfig
    from argo.core.agent import Agent
    from argo.core.types import LLMResponse, Message, Usage

    class OneShot:
        bus = None

        async def chat(self, messages, tools=None, **kwargs):
            if OneShot.bus is not None:
                OneShot.bus.emit("context_compacted", summarized=3, kept=2, chars=100)
                OneShot.bus.emit("context_reset", handoff="/tmp/handoff.md")
                OneShot.bus = None
            return LLMResponse(message=Message(role="assistant", content="ok"),
                               usage=Usage(prompt_tokens=1, completion_tokens=1, total_tokens=2))

        async def embed(self, texts, model=None):
            return [[0.0] for _ in texts]

        async def rerank(self, query, docs, top_n=None):
            return list(range(len(docs)))

    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "d", session_dir=tmp_path / "s",
                     index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                     spool_dir=tmp_path / "sp", daily_token_budget=0)
    cfg.ensure_dirs()
    async with Agent(cfg, llm=OneShot()) as agent:
        OneShot.bus = agent.events
        result = await agent.run("hi")

    types = [e["type"] for e in agent.session.events()]
    assert "context_compacted" in types and "context_reset" in types
    assert [t for t in types if t == "run_end"] == ["run_end"]
    assert result.stop_reason == "final"


def test_summarize_since_filters_old_events(tmp_path):
    events = [
        {"ts": 50.0, "type": "tool", "name": "bash", "is_error": True, "duration_s": 9.0},
        {"ts": 150.0, "type": "tool", "name": "bash", "is_error": False, "duration_s": 1.0},
        {"ts": 160.0, "type": "usage", "prompt": 10, "completion": 5, "total": 15},
        {"ts": 170.0, "type": "run_end", "stop_reason": "final"},
    ]
    p = write_session(tmp_path / "s.jsonl", events)
    stats = summarize([p], since=100.0)
    assert stats["tools"]["calls"] == 1 and stats["tools"]["errors"] == 0
    assert stats["tokens"]["total"] == 15 and stats["runs"] == 1


def test_parse_since_units_and_dates():
    import time as _time
    from argo.cli import _parse_since
    now = _time.time()
    assert 3500 < now - _parse_since("1h") < 3700
    assert _parse_since("7d") < now - 6 * 86400
    assert _parse_since(None) is None
    dated = _parse_since("2020-01-01")
    assert dated > 1_500_000_000 and dated < 1_700_000_000


def test_otel_spans_from_session_events(tmp_path):
    from argo.core.observability import otel_payload, to_otel_spans
    events = [
        {"ts": 100.0, "type": "run_start", "task": "research"},
        {"ts": 101.0, "type": "tool", "name": "fetch_url", "is_error": False, "duration_s": 1.5},
        {"ts": 102.0, "type": "usage", "prompt": 900, "completion": 100, "total": 1000, "model": "m-x"},
        {"ts": 103.0, "type": "context_compacted", "tokens": 500},
        {"ts": 104.0, "type": "run_end", "stop_reason": "final", "iterations": 2},
    ]
    spans = to_otel_spans(events, "sess-1")
    assert len(spans) == 2
    root = next(s for s in spans if s["name"] == "invoke_agent")
    tool = next(s for s in spans if s["name"] == "execute_tool fetch_url")
    assert root["attributes"]["gen_ai.usage.total_tokens"] == 1000
    assert root["attributes"]["gen_ai.request.model"] == "m-x"
    assert root["attributes"]["argo.stop_reason"] == "final"
    assert root["events"][0]["name"] == "context_compacted"
    assert tool["parentSpanId"] == root["spanId"]
    assert tool["attributes"]["gen_ai.tool.name"] == "fetch_url"
    assert tool["endTimeUnixNano"] > tool["startTimeUnixNano"]
    assert all(s["traceId"] == root["traceId"] and len(s["traceId"]) == 32 for s in spans)

    payload = otel_payload(spans, "argo-test")
    resource = payload["resourceSpans"][0]["resource"]["attributes"]
    assert {"key": "service.name", "value": {"stringValue": "argo-test"}} in resource


def test_summarize_reports_prompt_cache_hit_ratio(tmp_path):
    p = write_session(tmp_path / "c.jsonl", [
        {"ts": 1.0, "type": "usage", "prompt_tokens": 1000, "completion_tokens": 10,
         "total_tokens": 1010, "cached_tokens": 0},
        {"ts": 2.0, "type": "usage", "prompt_tokens": 3000, "completion_tokens": 10,
         "total_tokens": 3010, "cached": 2400},
        {"ts": 3.0, "type": "run_end", "stop_reason": "final"},
    ])
    stats = summarize([p])
    assert stats["cache"] == {"cached_tokens": 2400, "hit_ratio": 0.6}


def test_warm_turn_reuses_the_same_system_and_tool_prefix(tmp_path):
    """A second turn must serialize exactly the same system + tool-schema prefix (cacheable)."""
    import asyncio
    import json as _json

    from argo.config import ArgoConfig
    from argo.core.agent import Agent
    from argo.core.types import LLMResponse, Message, ToolCall, Usage

    class Recorder:
        def __init__(self):
            self.payloads = []

        async def chat(self, messages, tools=None, **kwargs):
            self.payloads.append(_json.dumps({"messages": [__import__("dataclasses").asdict(m) for m in messages],
                                              "tools": tools}, sort_keys=True))
            if len(self.payloads) == 1:
                return LLMResponse(message=Message(role="assistant", content=None,
                                                   tool_calls=[ToolCall(id="c1", name="inspect",
                                                                        arguments='{"key": "a"}')]),
                                   usage=Usage(prompt_tokens=10, completion_tokens=1, total_tokens=11))
            return LLMResponse(message=Message(role="assistant", content="done"),
                               usage=Usage(prompt_tokens=10, completion_tokens=1, total_tokens=11))

        async def collect_stream(self, *a, **k):
            return await self.chat(*a, **k)

        async def embed(self, texts, model=None):
            return [[0.0] for _ in texts]

        async def rerank(self, query, docs, top_n=None):
            return list(range(len(docs)))

    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "d", session_dir=tmp_path / "s",
                     index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                     spool_dir=tmp_path / "p", max_iterations=5, daily_token_budget=0,
                     compaction_threshold=0.99, reset_threshold=0.999)
    cfg.ensure_dirs()
    llm = Recorder()
    agent = Agent(cfg, llm=llm)

    from argo.tools.base import ToolContext, ToolRegistry

    def registry() -> ToolRegistry:
        reg = ToolRegistry(agent.tool_ctx)

        async def inspect(ctx: ToolContext, key: str = ""):
            from argo.core.types import ToolResult
            return ToolResult(f"observed {key}")

        reg.add("inspect", "read", {"type": "object", "properties": {"key": {"type": "string"}}},
                inspect, read_only=True)
        reg.add("second_tool", "read", {"type": "object", "properties": {}}, inspect, read_only=True)
        return reg

    agent._build_registry = registry  # type: ignore[method-assign]
    asyncio.run(agent.run("research the vendor"))
    first = _json.loads(llm.payloads[0])
    second = _json.loads(llm.payloads[1])
    n = len(first["messages"])
    assert second["messages"][:n] == first["messages"], "warm turn must replay the exact same prefix"
    assert second["tools"] == first["tools"], "tool schema order must be stable across turns"


def test_cli_module_entrypoint_runs_metrics(tmp_path):
    """`python -m argo.cli` executes main() at import tail; helpers must already be defined."""
    import os
    import subprocess
    import sys

    env = dict(os.environ, ARGO_SESSION_DIR=str(tmp_path), ARGO_DATA_DIR=str(tmp_path / "d"))
    proc = subprocess.run([sys.executable, "-m", "argo.cli", "metrics", "--limit", "1", "--json"],
                          cwd=Path(__file__).resolve().parents[1], env=env,
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-800:]
    assert '"cache"' in proc.stdout


def test_evaluate_alerts_flags_error_rate_and_severity_order(tmp_path):
    from argo.core.observability import evaluate_alerts

    p = write_session(tmp_path / "a.jsonl", EVENTS)
    stats = summarize([p])
    alerts = evaluate_alerts(stats)
    by_name = {a["name"]: a for a in alerts}
    assert by_name["tool_error_rate"]["severity"] == "critical"  # 0.50 >= critical 0.50
    assert alerts[0]["severity"] == "critical"  # most severe first
    # a clean run raises nothing
    clean_events = [EVENTS[0], EVENTS[5], EVENTS[6]]
    clean = summarize([write_session(tmp_path / "clean.jsonl", clean_events)])
    assert evaluate_alerts(clean) == []
    # per-run override lowers the bar to warn
    relaxed = evaluate_alerts(stats, {"tool_error_rate": {"warn": 0.1, "critical": 0.9}})
    assert {a["name"]: a["severity"] for a in relaxed}["tool_error_rate"] == "warn"


def test_otel_payload_carries_alerts(tmp_path):
    from argo.core.observability import evaluate_alerts, otel_payload, to_otel_spans

    p = write_session(tmp_path / "a.jsonl", EVENTS)
    spans = to_otel_spans(load_events(p), "sess-1")
    alerts = evaluate_alerts(summarize([p]))
    payload = otel_payload(spans, "argo", alerts)
    attrs = {a["key"]: a["value"] for a in payload["resourceSpans"][0]["resource"]["attributes"]}
    assert attrs["argo.alert.max_severity"]["stringValue"] == "critical"
    assert int(attrs["argo.alert.count"]["intValue"]) == len(alerts)
    exported = json.loads(attrs["argo.alerts"]["stringValue"])
    assert exported and exported[0]["name"] == "tool_error_rate"


def test_cli_metrics_alerts_json_and_fail_gate(tmp_path):
    import os
    import subprocess
    import sys

    write_session(tmp_path / "s.jsonl", EVENTS)
    env = dict(os.environ, ARGO_SESSION_DIR=str(tmp_path), ARGO_DATA_DIR=str(tmp_path / "d"))
    base = [sys.executable, "-m", "argo.cli", "metrics", "--dir", str(tmp_path), "--json", "--alerts"]
    proc = subprocess.run(base, cwd=Path(__file__).resolve().parents[1], env=env,
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-800:]
    data = json.loads(proc.stdout)
    assert data["alerts"][0]["severity"] == "critical"
    gated = subprocess.run(base + ["--fail-on-alert", "critical"], cwd=Path(__file__).resolve().parents[1],
                           env=env, capture_output=True, text=True, timeout=120)
    assert gated.returncode == 1, gated.stdout[-400:]


def test_usage_rollup_counts_retries_and_deduplicates_replayed_events(tmp_path):
    from argo.core.observability import usage_by_model

    call = {"type": "usage", "model": "provider://a/model", "usage_id": "1",
            "prompt": 8, "completion": 2, "total": 10}
    events = [call, call.copy(), dict(call, usage_id="2"),
              dict(call, usage_id="3", model="provider://b/model"), {"type": "usage", "total": 5}]
    prices = {"provider://a/model": {"input": 1, "output": 2}}
    usage = usage_by_model(events, prices)
    assert usage["provider://a/model"] == {"calls": 2, "tokens": 20, "estimated_usd": 0.000024}
    assert usage["provider://b/model"]["estimated_usd"] is None
    assert usage["Unattributed"]["tokens"] == 5
    assert summarize([write_session(tmp_path / "s.jsonl", events)])["tokens"]["total"] == 35
