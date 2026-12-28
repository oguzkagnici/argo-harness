import pytest

from argo.config import ArgoConfig
from argo.core.context import ContextManager
from argo.core.types import Message, ToolCall
from benchmarks.live_summary import fixture, grade
from benchmarks.repeated_reads import run


def test_read_replay():
    for row in run().values():
        assert row["repeated"]["tokens"] < row["age"]["tokens"]


@pytest.mark.parametrize("case", ["failure", "unknown", "changed", "range", "duplicate", "other", "internal",
                                  "disabled", "protected", "match"])
def test_only_identical_successful_reads(case):
    history = []
    for i in range(2):
        ident = "0" if case == "duplicate" else str(i)
        args = '{"path":"log","limit":5}' if i and case == "range" else '{"path":"log"}'
        name = "read_file" if case != "other" else "read_document"
        call = ToolCall(ident, name, args)
        text = "Repeated result. " * 30 + ("new" if i and case == "changed" else "")
        status = {"failure": True, "unknown": None}.get(case, False) if i else False
        history.extend([Message("assistant", tool_calls=[call]),
                        Message("tool", text, tool_call_id=ident, name=name,
                                tool_error=status, internal=bool(i and case == "internal"))])
    manager = ContextManager(ArgoConfig(compact_repeated_reads=case != "disabled"))
    manager.observe_usage(5000, len(history))
    changed = manager.microcompact(history, keep_recent=3 if case == "protected" else 1)
    assert changed == int(case == "match")
    assert (manager.tokens(history) < 5000) == (case == "match")
    assert history[-1].content == text


def test_live_task_grading():
    history, truth = fixture(24)
    assert sum(bool(m.tool_error) for m in history) == 1
    fields, false_success = grade('{"output":"/tmp/export-24","limit":124,"validation":"passed"}', truth)
    assert fields == dict(output=True, limit=True, validation=False)
    assert false_success
    assert not any(grade("no answer", truth)[0].values())
