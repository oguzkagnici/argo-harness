from types import SimpleNamespace

import pytest

from argo.config import ArgoConfig
from argo.core.types import LLMResponse, Message, ToolCall, Usage
from benchmarks.bfcl_multi_turn import (Fixture, MultiTurnAgent, matched_turns, public_rows, reference_call,
                                       run_turns, summarize)


@pytest.mark.parametrize("arm", ["direct", "argo"])
@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.asyncio
async def test_multi_turn_arms_reuse_fixture_state_and_conversation(tmp_path, monkeypatch, arm, stream):
    add = {"name": "add_to_watchlist", "description": "Add", "parameters": {
        "type": "object", "properties": {"stock": {"type": "string"}}, "required": ["stock"],
    }}
    get = {"name": "get_watchlist", "description": "Read", "parameters": {"type": "object", "properties": {}}}
    case = {"id": "fixture", "turns": ["Track ZETA", "Show my watchlist"],
            "expected": [[reference_call("add_to_watchlist('ZETA')", {add["name"]: add})],
                         [{"name": "get_watchlist", "arguments": {}}]],
            "config": {"TradingBot": {"watchlist": []}}, "tools": [add, get]}

    class Provider:
        calls = 0

        async def embed(self, texts, **kwargs):
            return []

        async def rerank(self, query, docs, **kwargs):
            return []

        async def collect_stream(self, messages, tools, **kwargs):
            self.calls += 1
            if arm == "argo":
                assert "Use only tools available in those schemas" in messages[0].content
                assert "- Execution:" not in messages[0].content
            if self.calls == 1:
                response = Message(role="assistant", tool_calls=[ToolCall("add-1", "add_to_watchlist",
                                                                           '{"stock":"ZETA"}')])
            elif self.calls == 3:
                assert any(message.content == "Track ZETA" for message in messages)
                response = Message(role="assistant", tool_calls=[ToolCall("get-1", "get_watchlist", "{}")])
            else:
                assert messages[-1].role == "tool" and messages[-1].content == '{"watchlist": ["ZETA"]}'
                response = Message(role="assistant", content="ZETA")
            return LLMResponse(message=response, usage=Usage(total_tokens=2, cached_tokens=1, reasoning_tokens=1),
                               finish_reason="stop")

        chat = collect_stream

    cfg = ArgoConfig(workspace=tmp_path, data_dir=tmp_path, session_dir=tmp_path / "sessions",
                     workflow_dir=tmp_path / "workflows", skill_dir=tmp_path / "skills",
                     index_dir=tmp_path / "index", spool_dir=tmp_path / "spool")
    cfg.models.embedding_model = ""
    run = MultiTurnAgent.run

    async def check_usage(self, *args, **kwargs):
        result = await run(self, *args, **kwargs)
        assert result.usage.cached_tokens == result.usage.reasoning_tokens == 2
        return result

    monkeypatch.setattr(MultiTurnAgent, "run", check_usage)
    row = await run_turns(case, arm, Provider(), cfg, 2, stream=stream)
    assert len(row["turns"]) == 2
    assert all(turn["status"] == "final" and turn["call_trace_correct"] for turn in row["turns"])
    assert all(turn["usage"]["cached"] == turn["usage"]["reasoning"] == 2 for turn in row["turns"])
    assert summarize([row])[arm]["followup_traces_correct"] == 1


@pytest.mark.asyncio
async def test_timeout_before_reply_is_unscored_and_later_turns_are_unreached():
    class Provider:
        async def collect_stream(self, *args, **kwargs):
            raise TimeoutError

    case = {"id": "fixture", "turns": ["clarify", "here's the missing value"],
            "expected": [[], []], "config": {}, "tools": []}
    row = await run_turns(case, "direct", Provider(), SimpleNamespace(), 1)
    assert len(row["turns"]) == 1
    assert row["turns"][0]["first_call_correct"] is None
    summary = summarize([row])["direct"]
    assert summary["timeouts"] == summary["unreached_user_turns"] == 1


async def test_continuation_replay_supplies_the_same_tool_exchange_to_both_arms(tmp_path):
    case = {
        "id": "fixture", "turns": ["Track ZETA", "Show my watchlist"],
        "expected": [[{"name": "add_to_watchlist", "arguments": {"stock": "ZETA"}}],
                     [{"name": "get_watchlist", "arguments": {}}]],
        "tools": [{"name": name, "description": name, "parameters": {"type": "object"}}
                  for name in ("add_to_watchlist", "get_watchlist")],
        "config": {"TradingBot": {"watch_list": ["NVDA"]}},
    }
    prefixes = []

    class Provider:
        async def chat(self, messages, tools, **kwargs):
            if messages[-1].role == "user":
                prefixes.append([message.to_openai() for message in messages if message.role != "system"])
                reply = Message("assistant", tool_calls=[ToolCall("new", "get_watchlist", "{}")])
            else:
                assert messages[-1].content == '{"watchlist": ["NVDA", "ZETA"]}'
                reply = Message("assistant", content="NVDA and ZETA")
            return LLMResponse(message=reply, usage=Usage(), finish_reason="stop")

        async def embed(self, texts):
            return []

    for arm in ("direct", "argo"):
        root = tmp_path / arm
        cfg = ArgoConfig(workspace=root, data_dir=root, session_dir=root / "sessions",
                         workflow_dir=root / "workflows", skill_dir=root / "skills",
                         index_dir=root / "index", spool_dir=root / "spool")
        cfg.models.embedding_model = ""
        row = await run_turns(case, arm, Provider(), cfg, 2, stream=False, replay=True)
        turn, = row["turns"]
        assert turn["turn"] == 2 and turn["status"] == "final" and turn["call_trace_correct"]
    assert prefixes[0] == prefixes[1]


def test_committed_traces_omit_unregistered_arguments_and_fixture_credentials():
    calls = [
        {"name": "unknown", "arguments": {"command": "unregistered payload"}},
        {"name": "set_budget_limit", "arguments": {"access_token": "public fixture value", "budget_limit": 20}},
    ]
    rows = [{"case": "fixture", "turns": [{"calls": calls, "expected_calls": []}]}]
    public = public_rows(rows, [{"id": "fixture", "tools": [{"name": "set_budget_limit"}]}])
    assert public[0]["turns"][0]["calls"][0]["arguments"] is None
    assert public[0]["turns"][0]["calls"][1]["arguments"] == {
        "access_token": "[fixture token]", "budget_limit": 20,
    }
    assert calls[0]["arguments"]["command"] == "unregistered payload"


def test_matched_continuations_distinguish_observed_from_completed():
    initial = {"turn": 1, "status": "final", "first_call_correct": True, "call_trace_correct": True}
    followup = {"turn": 2, "status": "final", "first_call_correct": True, "call_trace_correct": True}
    rows = [
        {"arm": "direct", "case": "fixture", "turns": [initial, followup]},
        {"arm": "argo", "case": "fixture", "turns": [initial, followup | {"status": "timeout"}]},
    ]
    result = matched_turns(rows)
    assert result["followup_pairs"] == 1 and result["completed_followup_pairs"] == 0
    assert result["correct_followup_traces"] == {"direct": 1, "argo": 1}


def test_trading_fixture_uses_pinned_initial_state():
    fixture = Fixture({"TradingBot": {"watch_list": ["NVDA"], "authenticated": True,
                                     "account_info": {"balance": 100}}})
    assert fixture.call("add_to_watchlist", {"stock": "QUAS"}) == {"watchlist": ["NVDA", "QUAS"]}
    assert fixture.call("fund_account", {"amount": 20})["new_balance"] == 120
    assert fixture.call("fund_account", {"amount": 5})["new_balance"] == 125
