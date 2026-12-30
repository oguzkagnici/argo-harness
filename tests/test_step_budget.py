import asyncio

import pytest

from benchmarks import step_budget as b


def matrix():
    rows = []
    for case, arm in b.trials():
        calls = [dict(prompt=100, completion=50, estimated_cr=b.tr.price(b.tr.D, 100, 50),
                      ms=10, reminder=arm == "reminder" and step >= 3) for step in range(1, 5)]
        rows.append(dict(case=case.symbol, task=case.symbol, model=b.tr.D, hints=[], calls=calls,
                         actions=[], arm=arm, stop="final", codes=dict(visible=0, upstream=0)))
    return dict(protocol=b.PROTOCOL, rows=rows)


def test_replay_and_primary_excludes_diagnostic():
    assert b.replay() == dict(runs=10, read_target=10, exhausted_without_edit=["chunked"] * 3)
    data = matrix()
    data["rows"][-2]["codes"]["visible"] = 1
    assert not b.summarize(data)["advance"]
    data["rows"][0]["codes"]["upstream"] = 1
    result = b.summarize(data)
    assert result["advance"] and result["gains"] == ["all_unique"]
    assert result["groups"]["fresh"]["reminder"]["reminders"] == 8
    data["rows"][1]["actions"].append(dict(tool="edit_file", error=True, step=3))
    assert not b.summarize(data)["advance"]


def test_reminder_only_changes_current_tool_request(monkeypatch):
    seen = []

    async def fake(self, messages, tools, **kwargs):
        seen.append(messages)
        self.calls.append({})

    monkeypatch.setattr(b.tr.Meter, "chat", fake)
    client = b.Reminder(b.tr.ArgoConfig())
    client.calls = []
    original = [b.Message("user", "task")]
    for step in range(5):
        asyncio.run(b.Reminder.chat(client, original, ["tools"] if step < 4 else None))
    assert [len(msgs) for msgs in seen] == [1, 1, 2, 2, 1]
    assert seen[2][-1].content == b.notice(3)
    assert seen[3][-1].content == b.notice(4)
    assert len(original) == 1


def test_repeats_reset_only_on_successful_edit():
    row = matrix()["rows"][0]
    read = dict(tool="read_file", step=1, fingerprint="a", target=True)
    edit = dict(tool="edit_file", step=1)
    row["actions"] = [read, dict(edit, error=True), read, dict(edit, error=False), read]
    result = b.metrics(row)
    assert result["repeated"] == 1 and result["reads"] == 3
    assert result["failed_edits"] == 1


def test_incomplete_and_mismatched_runs_rejected():
    for changes in (dict(task="different"), dict(error="timeout"), dict(hints=["leak"])):
        data = matrix()
        data["rows"][1].update(changes)
        with pytest.raises(ValueError):
            b.summarize(data)
    data = matrix()
    data["rows"][1]["calls"][2]["reminder"] = False
    with pytest.raises(ValueError, match="timing"):
        b.summarize(data)
    data["rows"].pop()
    with pytest.raises(ValueError, match="Incomplete"):
        b.summarize(data)


def test_summary_call_and_no_edit():
    row = matrix()["rows"][1]
    row["stop"] = "max_iterations"
    row["calls"].append(row["calls"][0])
    row["actions"] = [dict(tool="read_file", step=4, target=True, fingerprint="a")]
    row.pop("codes")
    row["invalid"] = "unchanged"
    metrics = b.metrics(row)
    assert metrics["exhausted"] == 1 and metrics["tokens"] == 750
    assert metrics["reminders"] == 2
