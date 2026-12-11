import pytest

from argo.core.context import ContextManager, estimate_context_usage
from argo.core.types import LLMResponse, Message, ToolCall, Usage


class FakeCfg:
    class models:
        context_window = 2000
        max_output_tokens = 200
    compaction_threshold = 0.5
    reset_threshold = 0.95
    keep_recent_tokens = 100
    class spool_dir:
        pass


class FakeLLM:
    async def chat(self, messages, tools=None, **kwargs):
        return LLMResponse(message=Message(role="assistant", content="## GOAL\nfinish the task\n## NEXT\nstep 2"),
                           usage=Usage())


def test_context_usage_attributes_model_visible_transcript():
    messages = [
        Message("system", "rules"),
        Message("user", "next"),
        Message("assistant", reasoning="not sent" * 100, tool_calls=[ToolCall("call-1", "read", "{}")]),
        Message("tool", "abc", tool_call_id="call-1"),
        Message("user", "internal" * 100, internal=True),
    ]

    usage = estimate_context_usage(messages, tool_tokens=21)
    assert (usage.system, usage.tool_schemas, usage.conversation, usage.tool_results, usage.total) == (6, 21, 21, 5, 53)
    pending = estimate_context_usage(messages, tool_tokens=None)
    assert pending.tool_schemas is None and pending.total == 32


@pytest.mark.asyncio
async def test_microcompact_replaces_large_tool_output(tmp_path):
    cfg = FakeCfg()
    cfg.spool_dir = tmp_path
    cm = ContextManager(cfg, llm=FakeLLM())
    msgs = [Message(role="system", content="sys")]
    msgs += [Message(role="tool", content="x" * 5000, name="read_file") for _ in range(10)]
    msgs += [Message(role="user", content="latest")]
    changed = cm.microcompact(msgs, keep_recent=2, limit=500)
    assert changed >= 1
    assert any("elided during compaction" in (m.content or "") for m in msgs)
    assert list(tmp_path.glob("ctx_*.txt"))


def test_microcompact_spools_full_outputs_separately(tmp_path, monkeypatch):
    monkeypatch.setattr("argo.core.context.time.time", lambda: 1234)
    cfg = FakeCfg()
    cfg.spool_dir = tmp_path
    cm = ContextManager(cfg)
    originals = ["first " * 1000, "second " * 1000]
    msgs = [Message(role="tool", content=content) for content in originals]
    msgs.append(Message(role="user", content="latest"))

    assert cm.microcompact(msgs, keep_recent=1, limit=500) == 2
    for msg, original in zip(msgs[:2], originals):
        pointer = msg.content.split("full output: ", 1)[1].split(" ...]", 1)[0]
        assert (tmp_path / pointer).read_text() == original


async def test_compaction_and_handoff_keep_parallel_tool_exchange(tmp_path):
    cfg = FakeCfg()
    cfg.session_dir = tmp_path / "sessions"
    cm = ContextManager(cfg, llm=FakeLLM())
    calls = Message(role="assistant", tool_calls=[
        ToolCall(id=f"call_{i}", name="read_file") for i in range(4)
    ])
    results = [Message(role="tool", tool_call_id=call.id, content="data" * 100) for call in calls.tool_calls]
    prefix = [Message(role="system", content="sys")]
    prefix += [Message(role="user", content="earlier turn") for _ in range(6)]

    compacted = await cm.compact(prefix + [calls, *results], keep_recent_tokens=10)
    assert cm.stats.compactions == 1
    assert compacted[-5:] == [calls, *results]
    assert len(compacted) < len(prefix) + 5

    _, reset = await cm.make_handoff(prefix + [calls, *results])
    assert [msg.role for msg in reset] == ["system", "assistant", "tool", "tool", "tool", "tool"]
    assert reset[1:] == [calls, *results]


async def test_synthetic_context_benchmark_arms_get_independent_transcripts(tmp_path):
    from benchmarks.context_bench import apply_policy, build_transcript

    cfg = FakeCfg()
    cfg.spool_dir = tmp_path
    raw, _ = build_transcript(10)
    before = [msg.content for msg in raw]

    manager = ContextManager(cfg, llm=FakeLLM())
    await apply_policy("autocompact_75", raw, manager)
    full = await apply_policy("full", raw, ContextManager(cfg))

    assert manager.stats.microcompactions > 0
    assert [msg.content for msg in full] == before
    assert [msg.content for msg in raw] == before


async def test_synthetic_context_benchmark_separates_usage_and_unscored_probes():
    from benchmarks.context_bench import MeasuredCalls, ask_facts
    from argo.llm.client import LLMError

    class Client:
        async def collect_stream(self, messages, **kwargs):
            return LLMResponse(Message(role="assistant", content="FACT-01: checksum"),
                               Usage(prompt_tokens=7, completion_tokens=3, total_tokens=10))

        async def chat(self, messages, **kwargs):
            raise LLMError("provider rejected the probe", status=429)

    client = Client()
    summary = MeasuredCalls(client, 1, stream=True)
    probe = MeasuredCalls(client, 1, stream=False)
    await summary.chat([Message(role="user", content="Summarize this")])

    assert await ask_facts(probe, [], {1: "checksum"}, [1]) == (None, "")
    assert summary.metrics()["total"] == 10 and summary.errors == []
    assert probe.metrics()["total"] == 0 and probe.errors == ["http_429"]

@pytest.mark.asyncio
async def test_compaction_inserts_state_block():
    cm = ContextManager(FakeCfg(), llm=FakeLLM())
    msgs = [Message(role="system", content="sys")]
    for i in range(20):
        msgs.append(Message(role="user", content=f"message {i} " + "word " * 100))
    out = await cm.compact(msgs)
    assert any("compacted_context" in (m.content or "") for m in out)
    assert len(out) < len(msgs)


class FailingLLM:
    def __init__(self):
        self.calls = 0

    async def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        return LLMResponse(message=Message(role="assistant", content=""), usage=Usage())


class BigWindowCfg(FakeCfg):
    class models:
        context_window = 40_000
        max_output_tokens = 2_000
    compaction_threshold = 0.75
    reset_threshold = 0.95
    keep_recent_tokens = 100
    compact_reserve_tokens = 13_000
    compact_max_failures = 3
    time_based_microcompact = False
    microcompact_gap_minutes = 60
    microcompact_keep_recent = 5


def test_compaction_threshold_respects_reserve():
    cm = ContextManager(BigWindowCfg(), llm=FakeLLM())
    # budget 38k: fraction bound 28.5k, reserve bound 25k -> reserve wins
    assert cm.compaction_threshold() == 25_000


def test_compaction_threshold_fraction_binds_on_large_windows():
    cfg = BigWindowCfg()
    cfg.models.context_window = 1_000_000
    cfg.models.max_output_tokens = 8_000
    cm = ContextManager(cfg, llm=FakeLLM())
    assert cm.compaction_threshold() == int(992_000 * 0.75)


def test_tokens_include_messages_appended_after_last_provider_call():
    """Provider prompt tokens are authoritative for the prompt that was sent, not for what came after."""
    cm = ContextManager(BigWindowCfg(), llm=FakeLLM())
    msgs = [Message(role="system", content="sys"), Message(role="user", content="do it")]
    cm.observe_usage(1_000, len(msgs))
    assert cm.tokens(msgs) == 1_000

    msgs.append(Message(role="assistant", content="calling read_file"))
    msgs.append(Message(role="tool", name="read_file", content="x" * 40_000))
    # 40k chars of tool output is ~10k tokens and must not be hidden by the stale prompt count.
    assert cm.tokens(msgs) > 10_000


@pytest.mark.asyncio
async def test_compaction_circuit_breaker_stops_retrying():
    cfg = BigWindowCfg()
    cfg.models.context_window = 20_000
    cfg.models.max_output_tokens = 1_000
    llm = FailingLLM()
    cm = ContextManager(cfg, llm=llm)
    cm._last_usage = None
    msgs = [Message(role="system", content="sys")]
    msgs += [Message(role="tool", content="x" * 6000, name="read_file") for _ in range(8)]
    for _ in range(6):
        cm._last_usage = None
        cm.tool_tokens = 0
        msgs = await cm.manage(msgs)
    assert cm._compact_disabled
    assert llm.calls <= 3


@pytest.mark.asyncio
async def test_time_based_eviction_clears_stale_tool_results(tmp_path):
    cfg = BigWindowCfg()
    cfg.spool_dir = tmp_path
    cfg.time_based_microcompact = True
    cfg.microcompact_keep_recent = 3
    cm = ContextManager(cfg, llm=FakeLLM())
    msgs = [Message(role="system", content="sys")]
    msgs += [Message(role="tool", content=f"payload-{i}", name="read_file") for i in range(8)]
    cm._last_activity -= 3600 * 2
    changed = cm.evict_cached_prefix(msgs)
    assert changed == 5
    assert [m.content for m in msgs[1:]][:5] == ["[Old tool result content cleared]"] * 5
    assert msgs[-1].content == "payload-7"
    # a fresh session does not evict
    cm._last_activity = __import__("time").time()
    assert cm.evict_cached_prefix(msgs, now=cm._last_activity) == 0


def test_extract_fact_lines_newest_wins_and_bounded():
    from argo.core.context import extract_fact_lines
    msgs = [
        Message(role="tool", content="DB_HOST: old-db\nPORT: 5432\n"),
        Message(role="assistant", content="SHOULD_NOT_APPEAR: 1"),
        Message(role="tool", content="DB_HOST: new-db\nFACT-07: 123456-C\n"
                                     "see https://example.com/runbook\n"),
    ]
    ledger = extract_fact_lines(msgs)
    assert "DB_HOST: new-db" in ledger and "old-db" not in ledger
    assert "PORT: 5432" in ledger
    assert "SHOULD_NOT_APPEAR" not in ledger
    assert "https://example.com/runbook" in ledger
    assert len(extract_fact_lines(msgs, limit_chars=40)) <= 40


@pytest.mark.asyncio
async def test_compaction_keeps_verbatim_fact_ledger():
    cm = ContextManager(FakeCfg(), llm=FakeLLM())
    msgs = [Message(role="system", content="sys")]
    msgs += [Message(role="user", content="Check the database settings.")]
    msgs += [Message(role="tool", content="DB_HOST: prod-db-17\n" + "x" * 200, name="read_file")]
    head = [Message(role="tool", content="DB_HOST: prod-db-17\nFACT-11: 998877-Z\n" + "y" * 400, name="bash")]
    msgs_head = [msgs[0], msgs[1], msgs[2]]
    out = await cm.compact(msgs_head + head + [Message(role="user", content="continue")],
                           keep_recent_tokens=10)
    block = [m for m in out if m.role == "system" and "compacted_context" in (m.content or "")]
    assert block and "VERBATIM FACTS" in block[0].content
    assert "FACT-11: 998877-Z" in block[0].content


async def test_compaction_can_be_disabled(tmp_path):
    from argo.config import ArgoConfig
    from argo.core.context import ContextManager
    from argo.core.types import Message

    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path / "d", session_dir=tmp_path / "s",
                     index_dir=tmp_path / "i", workflow_dir=tmp_path / "w", skill_dir=tmp_path / "k",
                     spool_dir=tmp_path / "sp")
    cfg.ensure_dirs()
    cfg.compaction_enabled = False
    cfg.compaction_threshold = 0.01  # would otherwise fire immediately
    messages = [Message(role="user", content="x " * 5000),
                Message(role="assistant", content="ok"), Message(role="user", content="more")]
    mgr = ContextManager(cfg, llm=None)
    out = await mgr.manage(messages)
    assert out == messages and mgr.stats.compactions == 0


class CountingLLM:
    def __init__(self):
        self.calls = 0

    async def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        return LLMResponse(message=Message(role="assistant", content="summary text"), usage=Usage())


def churn_cfg():
    cfg = BigWindowCfg()
    cfg.models.context_window = 8_000
    cfg.models.max_output_tokens = 1_000
    cfg.compaction_threshold = 0.5
    cfg.keep_recent_tokens = 3_000
    cfg.compact_reserve_tokens = 1_000
    cfg.compact_min_growth_tokens = 1_200
    cfg.compact_fact_ledger = False
    return cfg


async def test_no_repeat_compaction_without_growth():
    """Regression: the live 36-step run compacted 11 times, each summarizing 2 messages."""
    cfg = churn_cfg()
    llm = CountingLLM()
    cm = ContextManager(cfg, llm=llm)
    msgs = [Message(role="system", content="sys")]
    for i in range(30):
        msgs.append(Message(role="user", content=f"turn {i} " + "word " * 900))
        msgs.append(Message(role="assistant", content="ok " + "word " * 40))

    out = await cm.manage(msgs)
    assert llm.calls == 1 and cm.stats.compactions == 1
    after = len(out)
    # Next few turns add only a little context: hysteresis must suppress more summary calls.
    for i in range(3):
        out.append(Message(role="assistant", content="ok " + "word " * 40))
        out = await cm.manage(out)
    assert llm.calls == 1, "compaction repeated without meaningful growth"

    # Substantial growth eventually justifies a new compaction.
    out += [Message(role="user", content="more " + "word " * 4000)] * 3
    out = await cm.manage(out)
    assert llm.calls == 2 and cm.stats.compactions == 2


async def test_tiny_head_does_not_trip_circuit_breaker():
    cfg = churn_cfg()
    cfg.compact_min_growth_tokens = 0
    llm = CountingLLM()
    cm = ContextManager(cfg, llm=llm)
    msgs = [Message(role="system", content="sys"),
            Message(role="user", content="hi " + "word " * 5000),
            Message(role="assistant", content="ok")]
    out = await cm.manage(msgs)
    assert llm.calls == 0 and not cm._compact_disabled
    assert cm.stats.compactions == 0


def test_ledger_captures_identifiers_from_prose():
    from argo.core.context import extract_fact_lines

    msgs = [
        Message(role="tool", name="fetch_url", content=(
            "STEP 03. Latency stayed in envelope. Checkpoint id T03-613ad6. End of step 03.")),
        Message(role="tool", name="bash", content=(
            "fixed in commit 4f2b9c1 and emailed ops@example.com; request 550e8400-e29b-41d4-a716-446655440000")),
        Message(role="user", content="DB_HOST: prod-17"),
    ]
    ledger = extract_fact_lines(msgs)
    assert "ID: T03-613ad6" in ledger
    assert "4f2b9c1" in ledger and "ops@example.com" in ledger
    assert "550e8400-e29b-41d4-a716-446655440000" in ledger
    assert "DB_HOST: prod-17" in ledger


async def test_successful_compaction_does_not_trigger_reset():
    cfg = churn_cfg()
    cfg.reset_threshold = 0.05  # reset would fire at 5% of budget if the gate were absent
    cfg.compact_min_growth_tokens = 0
    cm = ContextManager(cfg, llm=CountingLLM())
    msgs = [Message(role="system", content="sys")]
    msgs += [Message(role="user", content=f"m{i} " + "word " * 700) for i in range(10)]
    msgs += [Message(role="tool", content="DB_HOST: prod-17\n" + "x" * 300, name="read_file")]
    out = await cm.manage(msgs)
    assert cm.stats.compactions == 1
    assert cm.stats.resets == 0, "reset fired right after a successful compaction"
    assert any("compacted_context" in (m.content or "") for m in out if m.role == "system")


async def test_hysteresis_never_causes_reset():
    """Live regression: between threshold and budget, deferring compaction must not reset the context."""
    cfg = churn_cfg()
    cfg.reset_threshold = 0.5
    cfg.compact_min_growth_tokens = 10_000_000  # hysteresis blocks compaction entirely
    cm = ContextManager(cfg, llm=CountingLLM())
    msgs = [Message(role="system", content="sys")] + [Message(role="user", content="w " * 3000)] * 4
    out = await cm.manage(msgs)
    assert out == msgs and cm.stats.resets == 0 and cm.stats.compactions == 0


async def test_over_budget_forces_compaction_inside_hysteresis():
    cfg = churn_cfg()
    cfg.compact_min_growth_tokens = 10_000_000
    llm = CountingLLM()
    cm = ContextManager(cfg, llm=llm)
    cm._last_usage = None
    # budget = 8k-1k = 7k; make the estimate exceed it
    msgs = [Message(role="system", content="sys")] + [Message(role="user", content="w " * 3000)] * 8
    out = await cm.manage(msgs)
    assert cm.stats.compactions == 1 and llm.calls == 1
    assert out is not msgs


@pytest.mark.parametrize("old_tool_size", [50, 2_500])
async def test_manage_preserves_provider_calibration_through_microcompaction(tmp_path, old_tool_size):
    cfg = churn_cfg()
    cfg.spool_dir = tmp_path
    cfg.keep_recent_tokens = 500
    cfg.compact_min_growth_tokens = 10_000_000
    cm = ContextManager(cfg, llm=CountingLLM())
    msgs = [
        Message(role="system", content="sys"),
        Message(role="user", content="Inspect the files"),
        Message(role="assistant", tool_calls=[ToolCall(id="old", name="read_file")]),
        Message(role="tool", tool_call_id="old", content="x" * old_tool_size),
    ]
    for _ in range(4):
        msgs.extend([Message(role="user", content="Continue"), Message(role="assistant", content="OK")])
    cm.observe_usage(cm.budget() - 20, len(msgs))
    msgs.extend([
        Message(role="assistant", tool_calls=[ToolCall(id="latest", name="read_file")]),
        Message(role="tool", tool_call_id="latest", content="y" * 2_500),
    ])

    out = await cm.manage(msgs)

    assert cm.stats.microcompactions == int(old_tool_size > 1_400)
    assert cm.stats.compactions == 1
    assert out[-2:] == msgs[-2:]


def test_ledger_captures_all_benchmark_checkpoint_ids():
    """The live benchmark's payloads only mention ids in prose; the ledger must still keep all of them."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
    from argo.core.context import extract_fact_lines
    from context_live import build_steps

    steps = build_steps(36)
    ledger = extract_fact_lines([Message(role="tool", name="fetch_url", content=s["payload"]) for s in steps])
    assert len(ledger) < 2000
    missing = [s["token"] for s in steps if s["token"] not in ledger]
    assert not missing, f"ledger dropped {len(missing)} ids"


async def test_handoff_includes_verbatim_ledger(tmp_path):
    cfg = churn_cfg()
    cfg.session_dir = tmp_path
    cfg.compact_fact_ledger = True
    cm = ContextManager(cfg, llm=FakeLLM())
    convo = [Message(role="tool", name="fetch_url", content="Step 3 checkpoint id T03-613ad6. Done."),
             Message(role="user", content="continue")]
    handoff, out = await cm.make_handoff(convo, state_summary="keep going")
    assert "VERBATIM FACTS" in handoff and "T03-613ad6" in handoff
    written = max(tmp_path.glob("handoff_*.md"), key=lambda p: p.stat().st_mtime).read_text()
    assert "T03-613ad6" in written  # the on-disk handoff keeps the ledger too


async def test_ineffective_compaction_disables_further_compaction():
    cfg = churn_cfg()
    cfg.compact_min_growth_tokens = 0
    cm = ContextManager(cfg, llm=CountingLLM())
    calls = {"n": 0}

    async def fake_compact(messages, keep_recent_tokens=None):
        calls["n"] += 1
        cm.stats.compactions += 1
        return list(messages)  # "succeeds" but leaves the context just as large

    cm.compact = fake_compact  # type: ignore[method-assign]
    msgs = [Message(role="system", content="sys")] + [Message(role="user", content="w " * 2000)] * 6
    for _ in range(3):
        msgs = await cm.manage(msgs)

    assert cm._compact_disabled, "churn breaker did not fire"
    assert calls["n"] == 2


class RecordingLLM(FakeLLM):
    def __init__(self):
        self.models: list = []

    async def chat(self, messages, tools=None, **kwargs):
        self.models.append(kwargs.get("model"))
        return await super().chat(messages, tools, **kwargs)


@pytest.mark.asyncio
async def test_cheap_model_routes_compaction_and_handoff(tmp_path):
    cfg = FakeCfg()
    cfg.cheap_model = "cheap-mini"
    cfg.session_dir = tmp_path
    llm = RecordingLLM()
    cm = ContextManager(cfg, llm=llm)
    msgs = [Message(role="system", content="sys")]
    msgs += [Message(role="user", content=f"m{i} " + "word " * 100) for i in range(20)]
    await cm.compact(msgs)
    await cm.make_handoff(msgs, "state")
    assert llm.models == ["cheap-mini", "cheap-mini"]


@pytest.mark.asyncio
async def test_no_cheap_model_keeps_default():
    cfg = FakeCfg()
    cfg.cheap_model = ""
    llm = RecordingLLM()
    cm = ContextManager(cfg, llm=llm)
    msgs = [Message(role="system", content="sys")] + [Message(role="user", content="x " * 200) for _ in range(20)]
    await cm.compact(msgs)
    assert llm.models == [None]


@pytest.mark.asyncio
async def test_identifiers_variant_uses_identifier_prompt(tmp_path):
    from argo.core.context import SUMMARY_PROMPT_IDENTIFIERS
    cfg = FakeCfg()
    cfg.summary_prompt_variant = "identifiers"
    seen = []

    class LLM(FakeLLM):
        async def chat(self, messages, tools=None, **kwargs):
            seen.append(messages[0].content)
            return await super().chat(messages, tools, **kwargs)

    cm = ContextManager(cfg, llm=LLM())
    msgs = [Message(role="system", content="sys")] + [Message(role="user", content="x " * 200) for _ in range(20)]
    await cm.compact(msgs)
    assert any("ONE BULLET PER TOOL RESULT" in (c or "") for c in seen)
    assert SUMMARY_PROMPT_IDENTIFIERS.splitlines()[0] in (seen[0] or "")


@pytest.mark.asyncio
async def test_twopass_variant_makes_extract_then_compress_calls(tmp_path):
    cfg = FakeCfg()
    cfg.summary_prompt_variant = "twopass"
    prompts = []

    class LLM(FakeLLM):
        async def chat(self, messages, tools=None, **kwargs):
            prompts.append(messages[0].content)
            if len(prompts) == 1:
                return LLMResponse(message=Message(role="assistant", content="- bash(x) -> id=ABC123"),
                                   usage=Usage())
            return await super().chat(messages, tools, **kwargs)

    cm = ContextManager(cfg, llm=LLM())
    msgs = [Message(role="system", content="sys")] + [Message(role="user", content="x " * 200) for _ in range(20)]
    await cm.compact(msgs)
    assert len(prompts) == 2
    assert "Extract a raw fact list" in (prompts[0] or "")
    assert "id=ABC123" in (prompts[1] or "")


class QuestionCfg(FakeCfg):
    compact_reinject_question = True


@pytest.mark.asyncio
async def test_compaction_reinjects_verbatim_question():
    cm = ContextManager(QuestionCfg(), llm=FakeLLM())
    task = "EXACT-REQ-9f2c: output must use key 'result_code' and keep ids lowercase"
    msgs = [Message(role="system", content="sys"), Message(role="user", content=task)]
    msgs += [Message(role="tool", content="x" * 300, name="bash") for _ in range(8)]
    msgs += [Message(role="user", content="continue")]
    out = await cm.compact(msgs, keep_recent_tokens=10)
    block = [m for m in out if m.role == "system" and "compacted_context" in (m.content or "")]
    assert block
    assert "TASK / QUESTION" in block[0].content
    assert "EXACT-REQ-9f2c" in block[0].content


@pytest.mark.asyncio
async def test_question_anchor_off_by_default():
    cm = ContextManager(FakeCfg(), llm=FakeLLM())
    task = "DO-NOT-REINJECT-ANCHOR-1234"
    msgs = [Message(role="system", content="sys"), Message(role="user", content=task)]
    msgs += [Message(role="tool", content="y" * 300, name="bash") for _ in range(8)]
    msgs += [Message(role="user", content="continue")]
    out = await cm.compact(msgs, keep_recent_tokens=10)
    block = [m for m in out if m.role == "system" and "compacted_context" in (m.content or "")]
    assert block
    assert "DO-NOT-REINJECT-ANCHOR-1234" not in block[0].content
