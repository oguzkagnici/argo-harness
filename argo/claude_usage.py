"""Opt-in, ephemeral Claude Code control probe. No chat messages or token access."""
import asyncio
from datetime import datetime
import json
import os
import signal
import tempfile
import time


def windows(account, usage, now):
    """Expose only overall current utilization. Ambiguous data stays unknown."""
    plan = account.get("subscriptionType")
    if (account.get("tokenSource") != "claude.ai" or account.get("apiProvider") != "firstParty"
            or account.get("apiKeySource") not in (None, "none")
            or plan not in ("pro", "max", "team", "enterprise")
            or usage.get("subscription_type", plan) != plan or usage.get("rate_limits_available") is not True):
        return None
    limits = usage.get("rate_limits")
    if not isinstance(limits, dict):
        return None
    items = limits.get("limits", [])
    if not isinstance(items, list):
        return None
    if not items:
        items = []
        for key, group in (("five_hour", "five_hour"), ("seven_day", "weekly")):
            value = limits.get(key)
            if value is None:
                continue
            if not isinstance(value, dict):
                return None
            items.append(dict(value, group=group, percent=value.get("utilization")))
    result = {}
    for item in items:
        if not isinstance(item, dict):
            return None
        if item.get("scope") is not None or item.get("scope_key", "all") != "all":
            continue
        group = item.get("group")
        if group in ("session", "5h"):
            group = "five_hour"
        if group == "seven_day":
            group = "weekly"
        if group not in ("five_hour", "weekly") or item.get("kind") in ("weekly_scoped", "session_scoped"):
            continue
        percent = item.get("percent")
        reset = item.get("resets_at")
        if (group in result or type(percent) not in (int, float) or not 0 <= percent <= 100
                or not isinstance(reset, str)):
            return None
        try:
            stamp = datetime.fromisoformat(reset)
            if not stamp.tzinfo or not now < stamp.timestamp() <= now + (8 * 86400 if group == "weekly" else 6 * 3600):
                return None
        except (ValueError, OverflowError, OSError):
            return None
        result[group] = {"used_percent": percent, "resets_at": stamp.isoformat()}
    return result or None


async def control(proc, name, **fields):
    request = {"type": "control_request", "request_id": name, "request": {"subtype": name, **fields}}
    proc.stdin.write((json.dumps(request) + "\n").encode())
    await proc.stdin.drain()
    for _ in range(16):
        line = await proc.stdout.readline()
        if not line:
            break
        message = json.loads(line)
        if message.get("type") != "control_response":
            continue
        reply = message["response"]
        if reply.get("request_id") != name or reply.get("subtype") != "success":
            break
        return reply["response"]
    raise ValueError("Unsupported control stream")


async def probe(timeout=10):
    """Launch the installed runtime in an empty directory, with no inherited project settings."""
    with tempfile.TemporaryDirectory() as cwd:
        try:
            proc = await asyncio.create_subprocess_exec(
                "claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                "--verbose", "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config",
                cwd=cwd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, start_new_session=os.name == "posix", limit=65536)
        except OSError:
            return None
        try:
            async with asyncio.timeout(timeout):
                init = await control(proc, "initialize", hooks=None)
                usage = await control(proc, "get_usage", skip_behaviors=True)
                return windows(init["account"], usage, time.time())
        except (TimeoutError, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return None
        finally:
            if proc.returncode is None:
                try:
                    if os.name == "posix":
                        os.killpg(proc.pid, signal.SIGKILL)
                    else:
                        proc.kill()
                except ProcessLookupError:
                    pass
            # Drain buffered bytes after killing an oversized writer. wait() alone
            # can hang while the asyncio pipe transport is paused.
            proc.stdin.close()
            try:
                async with asyncio.timeout(1):
                    while await proc.stdout.read(65536):
                        pass
                    await proc.wait()
            except (TimeoutError, OSError):
                pass
