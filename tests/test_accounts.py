"""Offline tests for OpenRouter PKCE, Kilo device auth, private account storage, and presets."""
import base64
import hashlib
import json
import stat
import threading
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from typer.testing import CliRunner

from argo.cli import app
from argo.config import ArgoConfig
from argo.connections import PRESETS, inventory, select
from argo.llm import accounts


def test_openrouter_pkce_loopback_and_validation():
    seen = {}
    bad_codes = []

    def open_browser(url: str) -> bool:
        assert url.startswith(accounts.OPENROUTER_AUTH_URL + "?")
        query = parse_qs(urlsplit(url).query)
        seen["query"] = query
        callback = query["callback_url"][0]
        assert callback.startswith("http://127.0.0.1:") and callback.endswith("/callback")
        assert query["code_challenge_method"] == ["S256"]

        def reply():
            with httpx.Client(trust_env=False) as c:
                bad_codes.append(c.get(callback, params={"state": "wrong", "code": "x"}).status_code)
                bad_codes.append(c.get(callback, params={"state": [query["state"][0], query["state"][0]], "code": "x"}).status_code)
                c.get(callback, params={"state": query["state"][0], "code": "or-code"})

        threading.Thread(target=reply, daemon=True).start()
        return True

    def respond(request: httpx.Request) -> httpx.Response:
        if str(request.url) == accounts.OPENROUTER_KEYS_URL:
            body = json.loads(request.content)
            digest = base64.urlsafe_b64encode(hashlib.sha256(body["code_verifier"].encode()).digest()).decode().rstrip("=")
            assert digest == seen["query"]["code_challenge"][0]
            assert body["code"] == "or-code"
            assert body["code_challenge_method"] == "S256"
            return httpx.Response(200, json={"key": "sk-or-minted"})
        assert str(request.url) == accounts.OPENROUTER_KEY_CHECK_URL
        assert request.headers["authorization"] == "Bearer sk-or-minted"
        return httpx.Response(200, json={"data": {"label": "ok"}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        key = accounts.login_openrouter(client, open_browser=open_browser, timeout_s=5)
    assert key == "sk-or-minted"
    assert bad_codes == [400, 400]


def test_kilo_device_auth_poll_and_errors():
    calls = []
    polls = iter([
        httpx.Response(202),
        httpx.Response(200, json={"status": "approved", "token": "kilo-tok"}),
    ])

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, str(request.url)))
        if request.method == "POST":
            return httpx.Response(200, json={"code": "AB/CD", "verificationUrl": "https://app.kilo.ai/verify", "expiresIn": 30})
        return next(polls)

    notices = []
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        token, expires_at = accounts.login_kilo(client, notify=lambda u, c: notices.append((u, c)), sleep=lambda _: None)
    assert token == "kilo-tok" and expires_at is None
    assert notices == [("https://app.kilo.ai/verify", "AB/CD")]
    assert calls[1] == ("GET", f"{accounts.KILO_DEVICE_AUTH_BASE}/codes/AB%2FCD")

    for status_code in (403, 410, 500):
        def fail(request: httpx.Request, code=status_code) -> httpx.Response:
            if request.method == "POST":
                return httpx.Response(200, json={"code": "C1", "verificationUrl": "https://app.kilo.ai/verify", "expiresIn": 30})
            return httpx.Response(code)

        with httpx.Client(transport=httpx.MockTransport(fail)) as client:
            with pytest.raises(accounts.AccountError):
                accounts.login_kilo(client, sleep=lambda _: None)


def test_account_store_permissions_redaction_and_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("KILO_API_KEY", raising=False)

    path = accounts.save_key("openrouter", "default", "sk-or-secret")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert accounts.load_key("openrouter", "default") == "sk-or-secret"

    # Expired key is ignored on load and flagged in profiles()
    accounts.save_key("kilo", "old", "kilo-expired", expires_at=time.time() - 10)
    assert accounts.load_key("kilo", "old") is None

    rows = accounts.profiles()
    assert "sk-or-secret" not in json.dumps(rows)
    assert "kilo-expired" not in json.dumps(rows)
    assert {(r["provider"], r["profile"], r["expired"]) for r in rows} == {
        ("openrouter", "default", False),
        ("kilo", "old", True),
    }

    # Symlink refusal
    sym = path.parent / "bad.json"
    sym.symlink_to(path)
    with pytest.raises(accounts.AccountError):
        accounts.save_key("openrouter", "bad", "x")
    with pytest.raises(accounts.AccountError):
        accounts.remove_profile("openrouter", "bad")

    # Connections inventory and select resolve saved openrouter key without leaking it
    cfg = ArgoConfig(data_dir=tmp_path, workspace=tmp_path)
    inv = inventory(cfg)
    assert "sk-or-secret" not in json.dumps(inv)
    or_row = next(r for r in inv["providers"] if r["name"] == "OpenRouter")
    assert or_row["ready"] is True
    selected = select(cfg, {"name": "OpenRouter", "model": "openai/gpt-4o-mini"})
    assert selected.provider.api_key == "sk-or-secret"

    # Environment variable takes precedence over saved account key
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-env")
    assert select(cfg, {"name": "OpenRouter", "model": "openai/gpt-4o-mini"}).provider.api_key == "sk-or-env"

    # Keyless local engines are ready without env vars
    for local_name in ("Ollama", "LM Studio", "llama.cpp"):
        assert local_name in PRESETS
        assert next(r for r in inv["providers"] if r["name"] == local_name)["ready"] is True

    # CLI list and logout never leak secrets
    runner = CliRunner()
    listed = runner.invoke(app, ["subscription", "list"])
    assert listed.exit_code == 0
    assert "openrouter:default (saved)" in listed.output
    assert "kilo:old (expired)" in listed.output
    assert "sk-or-secret" not in listed.output

    removed = runner.invoke(app, ["subscription", "logout", "openrouter", "--profile", "default"])
    assert removed.exit_code == 0
    assert accounts.load_key("openrouter", "default") is None


async def test_saved_account_can_be_explicit_fallback(tmp_path, monkeypatch):
    from argo.connections import managed_turn
    from argo.llm.client import LLMClient
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("KILO_API_KEY", raising=False)
    accounts.save_key("kilo", "default", "saved-key")
    active = managed_turn(ArgoConfig(), dict(name="Ollama", model="local",
                                            fallback=dict(name="Kilo", model="remote")), {})
    async with LLMClient(active) as client:
        assert not client.cfg.provider.api_key
        alternate, _ = client._resolve_chat(dict(model="provider://alternate/remote"))
        assert alternate.cfg.provider.api_key == "saved-key"


def test_accounts_root_stays_private(tmp_path):
    root = tmp_path / "accounts"
    accounts.save_key("kilo", "default", "synthetic", root=root)
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    assert accounts.load_key("kilo", root=alias) is None
    assert not accounts.profiles(root=alias)
    with pytest.raises(accounts.AccountError):
        accounts.remove_profile("kilo", "default", root=alias)
