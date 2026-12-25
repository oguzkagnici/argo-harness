"""Loopback OAuth, signed fixture identities and a fake Responses endpoint. No account required."""
import base64
import hashlib
import json
import threading
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from typer.testing import CliRunner

from argo.cli import app
from argo.llm import chatgpt_plan as plan


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Provider:
    def __init__(self, key):
        self.key = key
        self.attempts = []
        self.callback_codes = []
        self.requests = []
        self.fault = None

    def open(self, url):
        assert url.startswith(plan.AUTH + "/authorize?")
        query = parse_qs(urlsplit(url).query)
        self.attempts.append(query)
        callback = query["redirect_uri"][0]
        assert callback.startswith("http://127.0.0.1:") and callback.endswith("/auth/callback")
        assert query["resource"] == [plan.RESOURCE] and query["code_challenge_method"] == ["S256"]

        def respond():
            with httpx.Client(trust_env=False) as client:
                for params in ({"state": "unrelated"}, {"state": query["state"] * 2}):
                    self.callback_codes.append(client.get(callback, params=params).status_code)
                params = dict(state=query["state"][0], code="fixture-code")
                if query["client_id"] == [plan.DYNAMIC]:
                    params["client_id"] = "issued"
                if self.fault == "switch":
                    params["client_id"] = "another"
                if self.fault == "denied":
                    params["error"] = "access_denied"
                client.get(callback, params=params)

        threading.Thread(target=respond, daemon=True).start()
        return True

    def respond(self, request):
        url = str(request.url)
        self.requests.append(url)
        if request.url.host == "auth.openai.com":
            assert "authorization" not in request.headers
        if url == plan.AUTH + "/oauth/token":
            form = parse_qs(request.content.decode())
            attempt = self.attempts[-1]
            verifier = form["code_verifier"][0]
            digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            assert attempt["code_challenge"] == [digest]
            assert form["redirect_uri"] == attempt["redirect_uri"] and form["client_id"] == ["issued"]
            assert form["code"] == ["fixture-code"] and form["resource"] == [plan.RESOURCE]
            now = int(time.time())
            claims = dict(iss=plan.ISSUER, sub="account", aud="issued", exp=now + 300, iat=now,
                          nonce=attempt["nonce"][0])
            if self.fault in ("sub", "aud", "nonce", "iss"):
                claims[self.fault] = "wrong"
            if self.fault == "expired":
                claims["exp"] = now - 1
            token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "key"})
            if self.fault == "signature":
                prefix, signature = token.rsplit(".", 1)
                token = prefix + "." + ("B" if signature.startswith("A") else "A") + signature[1:]
            return httpx.Response(200, json=dict(access_token="test-access", refresh_token="test-refresh",
                                                id_token=token, token_type="Bearer",
                                                scope="openid" if self.fault == "scope" else plan.SCOPES))
        if url == plan.ISSUER + "/.well-known/jwks.json":
            key = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
            return httpx.Response(200, json={"keys": [dict(key, kid="key")]})
        if url == plan.AUTH + "/oauth/revoke":
            assert parse_qs(request.content.decode())["token"] == ["test-refresh"]
            return httpx.Response(200)
        assert request.headers["authorization"] == "Bearer test-access"
        if url == plan.RESOURCE + "/models":
            return httpx.Response(200, json={"models": [
                {"visibility": "hide", "slug": "hidden"}, {"visibility": "list", "slug": "ok", "display_name": "OK"}
            ]})
        assert url == plan.RESOURCE + "/responses"
        payload = json.loads(request.content)
        assert payload == {"store": False, "stream": True, "input": [{"role": "user", "content": "Hello"}],
                           "model": "ok"}
        if self.fault == "limit":
            return httpx.Response(429, text="sensitive")
        if self.fault == "redirect":
            return httpx.Response(307, headers={"Location": "https://example.com"})
        if self.fault == "truncated":
            return httpx.Response(200, text='data: {"type":"response.output_text.delta","delta":"partial"}\n\n')
        message = {"type": "message", "content": [{"type": "output_text", "text": "Hello back"}]}
        event = {"type": self.fault or "response.completed", "response": {"status": "completed", "output": [message]}}
        return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n")


@pytest.fixture
def provider(monkeypatch, signing_key):
    p = Provider(signing_key)
    monkeypatch.setattr(plan.webbrowser, "open", p.open)
    return p


def test_browser_login_returning_profile_and_model_selection(provider, tmp_path):
    with httpx.Client(transport=httpx.MockTransport(provider.respond)) as client:
        for first in [True, False]:
            with plan.signed_in(client, tmp_path, "home") as (token, welcome):
                assert welcome == first
                assert plan.models(client, token) == {"ok": "OK"}
                assert plan.answer(client, token, "ok", [{"role": "user", "content": "Hello"}]) == "Hello back"
            assert provider.requests[-1].endswith("/oauth/revoke")
        a, b = provider.attempts
        assert a["agent_name_hint"] == ["Argo"] and b["client_id"] == ["issued"] and "agent_name_hint" not in b
        assert a["ext_agent_host_id"] == b["ext_agent_host_id"]
        assert all(a[k] != b[k] for k in ["nonce", "state", "code_challenge"])
        assert provider.callback_codes == [400] * 4
        saved = (tmp_path / "home.json").read_text()
        assert set(json.loads(saved)) == {"client_id", "subject", "enabled"} and "account" not in saved
        for fault in ["sub", "switch"]:
            provider.fault = fault
            with pytest.raises(plan.PlanError), plan.signed_in(client, tmp_path, "home"):
                pytest.fail("wrong registration")
            assert (tmp_path / "home.json").read_text() == saved


@pytest.mark.parametrize("fault", ["denied", "scope", "nonce", "iss", "aud", "expired", "signature"])
def test_rejected_sign_in(provider, tmp_path, fault):
    provider.fault = fault
    with httpx.Client(transport=httpx.MockTransport(provider.respond)) as client:
        with pytest.raises((plan.PlanError, jwt.InvalidTokenError)), plan.signed_in(client, tmp_path, "test"):
            pytest.fail("invalid grant accepted")
    if fault == "scope":
        assert json.loads((tmp_path / "test.json").read_text())["enabled"] is False
        provider.fault = None
        with httpx.Client(transport=httpx.MockTransport(provider.respond)) as client:
            with plan.signed_in(client, tmp_path, "test") as (_, welcome):
                assert welcome and provider.attempts[-1]["prompt"] == ["consent"]
    else:
        assert not (tmp_path / "test.json").exists()
    assert not any(url.startswith(plan.RESOURCE) for url in provider.requests)
    if fault == "denied":
        assert not provider.requests


@pytest.mark.parametrize("fault", ["limit", "redirect", "truncated", "response.failed", "response.incomplete"])
def test_no_billing_fallback_or_stream_replay(provider, fault, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    provider.fault = fault
    with httpx.Client(transport=httpx.MockTransport(provider.respond)) as client:
        with pytest.raises(plan.PlanError) as error:
            plan.answer(client, "test-access", "ok", [{"role": "user", "content": "Hello"}])
    assert provider.requests == [plan.RESOURCE + "/responses"]
    assert "sensitive" not in str(error.value)


def test_quit_before_sign_in(provider):
    result = CliRunner().invoke(app, ["subscription", "chat"], input="n\n")
    assert result.exit_code == 0 and not provider.attempts


def test_interactive_chat_isolated_from_keys_and_workspace(provider, monkeypatch, tmp_path, capsys):
    from pathlib import Path
    import sys

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("ARGO_BASE_URL", "https://example.invalid/")
    monkeypatch.setenv("LLM_API_KEY", "other-provider-secret")
    real_client = httpx.Client

    def client(**kwargs):
        if "follow_redirects" in kwargs:
            assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
            kwargs["transport"] = httpx.MockTransport(provider.respond)
        return real_client(**kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    prompts = iter(["y", "", "1", "Hello", "/exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(prompts))
    plan.chat("test")
    output = capsys.readouterr().out
    assert "Hello back" in output and "test-access" not in output
    assert provider.requests[-1].endswith("/oauth/revoke")
    assert {p.name for p in tmp_path.rglob("*") if p.is_file()} == {"host", "test.json"}


def test_registration_management(provider, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    with httpx.Client(transport=httpx.MockTransport(provider.respond)) as client:
        with plan.signed_in(client, plan.profile_dir(), "home"):
            pass
        runner = CliRunner()
        listing = runner.invoke(app, ["subscription", "list"])
        assert listing.exit_code == 0 and listing.stdout.strip() == "home (previously granted)"
        assert runner.invoke(app, ["subscription", "rename", "home", "work"]).exit_code == 0
        with plan.signed_in(client, plan.profile_dir(), "work"):
            assert provider.attempts[-1]["client_id"] == ["issued"]
        for dest in ("../bad", "work", ""):
            with pytest.raises(plan.PlanError):
                plan.rename_profile("work", dest)
        assert plan.profiles() == [{"profile": "work", "enabled": True}]


def test_desktop_registration_no_inference(provider, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from argo.config import ArgoConfig
    from argo.server import create_app

    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = ArgoConfig(data_dir=tmp_path, workspace=tmp_path)
    local = TestClient(create_app(cfg, require_key="secret", manage_connections=True), client=("127.0.0.1", 11))
    url = "/v1/subscriptions/connect"
    assert local.post(url, json={"profile": "test"}).status_code == 401
    local.headers["Authorization"] = "Bearer secret"
    assert local.post(url, json={"profile": "test", "token": "ignored"}).status_code == 400
    original = httpx.Client.send

    def route(self, request, **kwargs):
        if request.url.host in ("auth.openai.com", "api.openai.com"):
            return provider.respond(request)
        return original(self, request, **kwargs)

    monkeypatch.setattr(httpx.Client, "send", route)
    response = local.post(url, json={"profile": "test"})
    assert response.json() == {"models": 1}
    assert provider.requests[-1].endswith("/oauth/revoke")
    assert not any(path.endswith("/responses") for path in provider.requests)
    assert local.get("/v1/projects").json()["management"]["profiles"] == [{"profile": "test", "enabled": True}]
    provider.fault = "denied"
    assert local.post(url, json={"profile": "test"}).status_code == 409
