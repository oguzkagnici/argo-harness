import pytest


async def test_conversation_layout():
    pytest.importorskip("playwright.async_api")
    from benchmarks.chat_layout import run

    metrics = (await run())["working"]
    assert set(metrics) == {f"{theme}-{width}" for width in (960, 1440) for theme in ("light", "dark")}
    for trial in metrics.values():
        assert trial["visible"] and trial["chronological"] and not trial["overflow"]
        assert trial["gap"] < 100
