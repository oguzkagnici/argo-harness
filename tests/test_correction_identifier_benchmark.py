import json
from types import SimpleNamespace

import pytest

from argo.config import ArgoConfig
from argo.core.types import LLMResponse, Message, Usage
from benchmarks import correction_identifier as bench


@pytest.mark.asyncio
async def test_live_comparison_changes_only_candidate_selection(tmp_path, monkeypatch):
    gallery, _, reused_asset, reused_timetable = bench.SCENARIOS[:4]
    cases = (gallery, reused_asset, reused_timetable)
    packets = {case.id: [] for case in cases}

    class ScriptedClient:
        def __init__(self, cfg):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def chat(self, messages, **kwargs):
            packet = json.loads(messages[-1].content)
            case = next(case for case in cases if case.claim == packet["claim"])
            supplied = packet["possible_corrections"]
            packets[case.id].append(supplied)
            assert len(supplied) <= 3 and "S1" not in supplied
            expected_identifier = "S8" if case.correction else "S5"
            if expected_identifier in supplied:
                assert packet["identifier_sources"] == [expected_identifier]
                assert "same identifier scheme" in messages[0].content
            else:
                assert "identifier_sources" not in packet
            if case.correction and case.correction in supplied.get("S8", ""):
                result = {"verdict": "conflict", "source_id": "S8", "quote": case.correction}
            else:
                result = {"verdict": "supported", "quotes": {"S1": case.cited}}
            return LLMResponse(message=Message(role="assistant", content=json.dumps(result)), usage=Usage())

    monkeypatch.setattr(bench, "LLMClient", ScriptedClient)
    monkeypatch.setattr(bench, "load_config", lambda _: ArgoConfig(workspace=tmp_path))
    args = SimpleNamespace(model=None, base_url=None, workers=3, timeout=2, arm=None)
    result = await bench.compare(cases, args)
    assert result["matched_cases"] == sorted(case.id for case in cases)
    assert result["matched_summary"]["bm25"]["false_accepts"] == 1
    assert result["matched_summary"]["identifier"]["false_accepts"] == 0
    for control in (reused_asset, reused_timetable):
        assert sum("S5" in packet for packet in packets[control.id]) == 1
    assert result["matched_summary"]["identifier"]["false_blocks"] == 0
    assert result["rows"][1]["correction_candidates"]["C1"]["S8"] == "Exact cited identifier CG-17"
