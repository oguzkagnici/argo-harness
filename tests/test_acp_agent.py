"""Real SDK framing and Argo sessions, with deterministic local inference."""
import asyncio
import json
import sys

import pytest

pytest.importorskip("acp")


PROGRAM = """
import asyncio,sys
from pathlib import Path
from argo.config import ArgoConfig
from argo.acp_agent import serve
from argo.core.types import Message, Usage, LLMResponse
from argo.llm.client import LLMClient, StreamDelta

async def reply(self, messages, tools, on_delta, **kwargs):
    assert {t['function']['name'] for t in tools} == {'read_file','list_dir','search_history'}
    text = '|'.join(m.content for m in messages if m.role == 'user')
    await on_delta(StreamDelta(reasoning='hidden'))
    await on_delta(StreamDelta(text=text))
    if text.endswith("hold"):
        await asyncio.sleep(30)
    return LLMResponse(Message("assistant", text), Usage())
LLMClient.collect_stream = reply
root = Path(sys.argv[1])
cfg = ArgoConfig(workspace=root, data_dir=root, session_dir=root/'sessions')
cfg.models.embedding_model = cfg.models.rerank_model = ""
asyncio.run(serve(cfg))
"""


async def test_editor_round_trip(tmp_path):
    async def start():
        return await asyncio.create_subprocess_exec(
            sys.executable, "-c", PROGRAM, str(tmp_path),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)

    proc = await start()

    async def send(i, method, **params):
        frame = dict(jsonrpc="2.0", method=method, params=params)
        if i:
            frame["id"] = i
        proc.stdin.write((json.dumps(frame) + "\n").encode())
        await proc.stdin.drain()

    async def receive():
        row = await asyncio.wait_for(proc.stdout.readline(), 12)
        assert row and b"hidden" not in row
        return json.loads(row)

    try:
        await send(1, "initialize", protocolVersion=2, clientCapabilities={})
        assert (await receive())["result"]["protocolVersion"] == 1
        await send(2, "session/new", cwd=str(tmp_path.parent), mcpServers=[])
        assert "error" in await receive()
        await send(3, "session/new", cwd=str(tmp_path), mcpServers=[])
        sid = (await receive())["result"]["sessionId"]
        for i, text, expected in [(4, "first", "first"), (5, "next", "first|next"), (6, "hold", "first|next|hold")]:
            await send(i, "session/prompt", sessionId=sid, prompt=[dict(type="text", text=text)])
            row = await receive()
            assert row.get("method") == "session/update", row
            assert row["params"]["update"]["content"]["text"] == expected
            if i == 6:
                await send(None, "session/cancel", sessionId=sid)
            result = await receive()
            assert result["result"]["stopReason"] == ("cancelled" if i == 6 else "end_turn")
        await send(7, "session/prompt", sessionId=sid, prompt=[dict(type="text", text="again")])
        assert (await receive())["params"]["update"]["content"]["text"] == "first|next|again"
        assert (await receive())["result"]["stopReason"] == "end_turn"

        # Disconnect mid-stream, then connect to a new agent on the same data directory.
        await send(8, "session/prompt", sessionId=sid, prompt=[dict(type="text", text="hold")])
        assert (await receive())["method"] == "session/update"
        proc.stdin.close()
        assert await asyncio.wait_for(proc.wait(), 8) == 0
        proc = await start()
        await send(9, "initialize", protocolVersion=1, clientCapabilities={})
        assert (await receive())["result"]["protocolVersion"] == 1
        await send(10, "session/prompt", sessionId=sid, prompt=[dict(type="text", text="stale")])
        assert "error" in await receive()
        await send(11, "session/new", cwd=str(tmp_path), mcpServers=[])
        fresh = (await receive())["result"]["sessionId"]
        assert fresh != sid
        await send(12, "session/prompt", sessionId=fresh, prompt=[dict(type="text", text="fresh")])
        assert (await receive())["params"]["update"]["content"]["text"] == "fresh"
        assert (await receive())["result"]["stopReason"] == "end_turn"
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 4)
        except TimeoutError:
            proc.kill()
            await proc.wait()
        if proc.returncode:
            print((await proc.stderr.read()).decode()[-800:])
