from datetime import datetime, timezone
import json
import sys
import time

import pytest
from typer.testing import CliRunner

from argo.claude_usage import probe, windows
from argo.cli import app

ACCOUNT = {"tokenSource": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max"}
RESET = datetime.fromtimestamp(2000, timezone.utc).isoformat()
ROW = {"group": "weekly", "percent": 78, "resets_at": RESET, "scope_key": "all"}


def usage(*items):
    return {"subscription_type": "max", "rate_limits_available": True, "rate_limits": {"limits": list(items)}}


def test_overall_only_and_legacy():
    scoped = ROW | {"scope_key": "model", "scope": {"display_name": "private"}}
    assert windows(ACCOUNT, usage(ROW, scoped), 1000) == {"weekly": {"used_percent": 78, "resets_at": RESET}}
    legacy = usage()
    legacy["rate_limits"]["five_hour"] = dict(utilization=0, resets_at=RESET)
    assert windows(ACCOUNT, legacy, 1000)["five_hour"]["used_percent"] == 0
    assert windows(ACCOUNT, usage(scoped), 1000) is None
    assert windows(ACCOUNT, usage(ROW | {"kind": "weekly_scoped"}), 1000) is None
    assert windows(ACCOUNT, usage(ROW | {"group": "session"}), 1000)["five_hour"]["used_percent"] == 78
    assert windows(ACCOUNT, usage(ROW, ROW), 1000) is None
    assert windows(ACCOUNT, usage(ROW), 2000) is None
    assert windows(ACCOUNT | {"apiKeySource": "env"}, usage(ROW), 1000) is None


@pytest.mark.parametrize("bad", [101, -1, True, "5", float("nan")])
def test_invalid_usage_is_unknown(bad):
    assert windows(ACCOUNT, usage(ROW | {"percent": bad}), 1000) is None


def install(tmp_path, monkeypatch, mode):
    stub = tmp_path / "claude"
    reset = datetime.fromtimestamp(time.time() + 600, timezone.utc).isoformat()
    stub.write_text(f"#!{sys.executable}\nMODE={mode!r}\nACCOUNT={ACCOUNT!r}\n"
                    f"USAGE={usage(ROW | {'resets_at': reset})!r}\n" + '''
import sys,json,time
from pathlib import Path
if sys.argv[1:] == ["auth", "status"]:
    print(json.dumps({"authMethod": "api_key" if MODE == "key" else "claude.ai"}))
    sys.exit()
assert "--strict-mcp-config" in sys.argv and "--no-session-persistence" in sys.argv
assert sys.argv[sys.argv.index("--setting-sources")+1] == ""
if MODE == "timeout": time.sleep(30)
if MODE == "oversized": print("x"*500000,flush=True); sys.exit()
for op in ["initialize","get_usage"]:
    message=json.loads(sys.stdin.readline())
    assert message["type"]=="control_request" and message["request"]["subtype"]==op
    with Path(__file__).with_name("calls").open("a") as out: print(op,file=out)
    data={"account":dict(ACCOUNT,email="private@example.com")} if op=="initialize" else USAGE
    if MODE=="broken": print("broken",flush=True); sys.exit()
    reply={"subtype":"error" if MODE=="unsupported" else "success","response":data,
           "request_id":"other" if MODE=="wrong" else message["request_id"]}
    print(json.dumps({"type":"control_response","response":reply}),flush=True)
''')
    stub.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))


@pytest.mark.parametrize("mode", ["ok", "key", "wrong", "unsupported", "broken", "oversized"])
def test_status_is_opt_in_and_control_only(tmp_path, monkeypatch, mode):
    install(tmp_path, monkeypatch, mode)
    args = ["claude-status", "--workspace", str(tmp_path)]
    runner = CliRunner()
    assert json.loads(runner.invoke(app, args).output)["allowance"] is None
    calls = tmp_path / "calls"
    assert not calls.exists()
    result = runner.invoke(app, args + ["--usage"])
    assert result.exit_code == 0 and "private" not in result.output
    limits = json.loads(result.output)["allowance"]
    if mode == "ok":
        assert limits["weekly"]["used_percent"] == 78
        assert calls.read_text().splitlines() == ["initialize", "get_usage"]
    else:
        assert limits is None
    if mode == "key":
        assert not calls.exists()


async def test_missing_and_timeout(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert await probe() is None
    install(tmp_path, monkeypatch, "timeout")
    assert await probe(timeout=0.1) is None
