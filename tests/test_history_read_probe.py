from benchmarks.history_read_probe import CAP, views


def test_followup_uses_only_visible_references_and_stays_in_source():
    messages = {1: ("other", "user", "private"), 2: ("here", "user", "x" * 900),
                3: ("here", "assistant", "reply")}
    rows = {arm: (visible, text) for arm, visible, text in views(
        ["[turn-log:2 user] " + "x" * 800], messages)}
    assert len(rows["current"][0][2]) == 800
    assert len(rows["read_hit"][0][2]) == 900
    assert rows["read_previous"] == rows["current"]
    rows = {arm: text for arm, _, text in views(["[turn-log:3 assistant] reply"], messages)}
    assert "x" * 900 in rows["read_previous"]
    assert all("private" not in value for value in rows.values())
    messages[2] = ("here", "user", "x" * CAP)
    assert all(len(text) <= CAP for _, _, text in views(["[turn-log:3 assistant] reply"], messages))
