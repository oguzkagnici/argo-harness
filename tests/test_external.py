import json
import sys

import pytest

from argo.external import ExternalError, run_external


@pytest.mark.parametrize("kind", ["claude", "codex"])
async def test_native_installed_agent(tmp_path, monkeypatch, kind):
    stub = tmp_path / kind
    stub.write_text(f"#!{sys.executable}\n" + '''
import sys,json
from pathlib import Path
Path("invocation").write_text(json.dumps([sys.argv, sys.stdin.read()]))
if "-p" in sys.argv:
    print(json.dumps({"subtype":"success","result":"ok"}))
else:
    print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"ok"}}))
    print(json.dumps({"type":"turn.completed"}))
''')
    stub.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert await run_external(kind, "--not-an-option", tmp_path) == "ok"
    argv, prompt = json.loads((tmp_path / "invocation").read_text())
    assert prompt == "--not-an-option" and prompt not in argv
    assert ("dontAsk" if kind == "claude" else "read-only") in argv


@pytest.mark.parametrize("mode", ["ok", "wrong", "timeout", "disconnect"])
async def test_acp_v1(tmp_path, mode):
    agent = tmp_path / "agent.py"
    agent.write_text('''
import json, sys, time
mode=sys.argv[1]
read=lambda: json.loads(input())
def send(**msg):
    print(json.dumps({"jsonrpc":"2.0", **msg}), flush=True)
assert read()["params"]["protocolVersion"] == 1
send(id=1,result={"protocolVersion":1})
assert read()["method"] == "session/new"
send(id=2,result={"sessionId":"here"})
assert read()["params"]["prompt"][0]["text"] == "hello"
if mode=="timeout": time.sleep(10)
if mode=="disconnect": sys.exit()
send(method="session/request_permission",id=5,params={"sessionId":"here"})
assert read()["result"]["outcome"]["outcome"]=="cancelled"
send(method="session/update",params={"sessionId":"other" if mode=="wrong" else "here",
    "update":{"sessionUpdate":"agent_message_chunk","content":{"type":"text","text":"answer"}}})
send(id=3,result={"stopReason":"end_turn"})
''')
    run = run_external("acp", "hello", tmp_path, program=sys.executable, args=[str(agent), mode], timeout=1)
    if mode == "ok":
        assert await run == "answer"
    else:
        with pytest.raises(ExternalError):
            await run


@pytest.mark.parametrize("method", ["api_key", "claude.ai", "oauth_token", "unrecognized"])
def test_claude_preflight(tmp_path, monkeypatch, method):
    from typer.testing import CliRunner
    from argo.cli import app

    stub = tmp_path / "claude"
    stub.write_text(f"#!{sys.executable}\n" + '''
import sys,json
from pathlib import Path
if sys.argv[1:] == ["auth", "status"]:
    print(json.dumps({"authMethod": METHOD, "email": "private@example.com", "id": "private-id"}))
else:
    Path("sent").write_text(sys.stdin.read())
    print(json.dumps({"subtype":"success","result":"ok"}))
'''.replace("METHOD", repr(method)))
    stub.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    runner = CliRunner()
    status = runner.invoke(app, ["claude-status", "--workspace", str(tmp_path)])
    assert "private" not in status.output
    assert (status.exit_code == 0) == (method != "unrecognized")
    result = runner.invoke(app, ["external", "claude", "hello", "--workspace", str(tmp_path), "--require-claude-login"])
    assert (result.exit_code == 0) == (method == "claude.ai")
    assert (tmp_path / "sent").exists() == (method == "claude.ai")
