import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from benchmarks.strategy import ARMS, CASES, audit


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="requires process timezone support")
def test_daily_calendar(tmp_path):
    from benchmarks.calendar_replay import run

    results = run(tmp_path)
    assert len(results) == 12 and all(results.values()), results


def answer(value, prompt=50):
    return SimpleNamespace(message=SimpleNamespace(content=value), finish_reason="stop",
                           usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=10))


@pytest.mark.parametrize("arm", ARMS)
async def test_strategy_budget(arm):
    final = answer("[17,31,48]")
    replies = dict(single=[final], parallel=[answer("17"), answer("31")],
                   supervised=[answer("18"), answer("31"), final])
    client = SimpleNamespace(chat=AsyncMock(side_effect=replies[arm]))
    row = await audit(client, arm, *CASES[0])
    assert row["correct"] and row["tokens"] == len(replies[arm]) * 60
    assert sum(c.kwargs["max_tokens"] for c in client.chat.call_args_list) == 900


async def test_excess_usage():
    client = SimpleNamespace(chat=AsyncMock(return_value=answer("[17,31,48]", 3000)))
    assert not (await audit(client, "single", *CASES[0]))["valid"]
