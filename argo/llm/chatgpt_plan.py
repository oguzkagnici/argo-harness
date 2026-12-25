"""Interactive, local Sign in with ChatGPT preview. Never reuse API-key transports."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import tempfile
import time
import uuid
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt

from .client import parse_responses

ISSUER = "https://auth.openai.com"
AUTH = ISSUER + "/api/accounts"
RESOURCE = "https://api.openai.com/v1"
USAGE = "https://chatgpt.com/settings/usage"
DYNAMIC = "dynamic_agent_client"
PERMISSION = "chatgpt.tokens.use.direct"
SCOPES = "openid profile email offline_access resource.invoke " + PERMISSION


class PlanError(Exception):
    """Only static, safe-to-display explanations belong here."""


def _save(path: Path, data: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        json.dump(data, out)
    try:
        os.replace(out.name, path)
    finally:
        Path(out.name).unlink(missing_ok=True)


def _host(root: Path) -> str:
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "host"
    if not path.exists():
        # Publish a complete file, without replacing a concurrent first launch.
        with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False) as out:
            out.write(uuid.uuid4().urn)
        try:
            os.link(out.name, path)
        except FileExistsError:
            pass
        finally:
            Path(out.name).unlink(missing_ok=True)
    return uuid.UUID(path.read_text()).urn


def _authorize(host: str, saved_id: str | None, nonce: str, verifier: str, *, consent: bool = False) -> tuple[str, str, str]:
    state = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # The request line contains an authorization code.

        def setup(self):
            self.request.settimeout(3)
            super().setup()

        def do_GET(self):
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query, keep_blank_values=True)
            if (parsed.path != "/auth/callback" or self.headers.get("Host") != address
                    or query.get("state") != [state] or any(len(v) != 1 for v in query.values())):
                self.send_error(400)
                return
            result.update({k: v[0] for k, v in query.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to Argo in your terminal to check sign-in.")

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        address = f"127.0.0.1:{server.server_port}"
        redirect = f"http://{address}/auth/callback"
        params = dict(client_id=saved_id or DYNAMIC, ext_agent_host_id=host, redirect_uri=redirect,
                      response_type="code", scope=SCOPES, resource=RESOURCE, state=state, nonce=nonce,
                      code_challenge_method="S256", code_challenge=challenge)
        if not saved_id:
            params["agent_name_hint"] = "Argo"
        if consent:
            params["prompt"] = "consent"
        if not webbrowser.open(AUTH + "/authorize?" + urlencode(params)):
            raise PlanError("Could not open a local browser. Use a desktop with a default browser.")
        deadline = time.monotonic() + 180
        server.timeout = 1
        while not result and time.monotonic() < deadline:
            server.handle_request()
    client_id = result.get("client_id", saved_id)
    if "error" in result or not result.get("code"):
        raise PlanError("Sign-in declined or timed out.")
    if not client_id or client_id == DYNAMIC or (saved_id and saved_id != client_id):
        raise PlanError("Missing or mismatched ChatGPT registration.")
    return result["code"], client_id, redirect


def _check(response: httpx.Response) -> None:
    if response.status_code == 429:
        raise PlanError(f"ChatGPT rate or usage limit reached. Manage usage at {USAGE}")
    if not response.is_success:
        raise PlanError(f"ChatGPT request failed (HTTP {response.status_code}). No billing fallback.")


def _identity(http: httpx.Client, token: str, client_id: str, nonce: str) -> str:
    header = jwt.get_unverified_header(token)
    if header.get("alg") != "RS256" or not header.get("kid"):
        raise PlanError("Invalid ChatGPT identity header.")
    response = http.get(ISSUER + "/.well-known/jwks.json")
    _check(response)
    keys = jwt.PyJWKSet.from_dict(response.json())
    key = keys[header["kid"]]
    if key.public_key_use not in (None, "sig") or key.key_type != "RSA":
        raise PlanError("Invalid ChatGPT signing key.")
    claims = jwt.decode(token, key.key, algorithms=["RS256"], audience=client_id, issuer=ISSUER,
                        options={"require": ["sub", "exp", "iat", "nonce"]})
    if (not claims["sub"] or claims.get("azp", client_id) != client_id
            or (isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and "azp" not in claims)
            or not hmac.compare_digest(claims["nonce"], nonce)):
        raise PlanError("ChatGPT sign-in identity did not match this attempt.")
    return hashlib.sha256(claims["sub"].encode()).hexdigest()


def _revoke(http: httpx.Client, refresh: str, client_id: str) -> bool:
    for delay in (0, 0.5):
        time.sleep(delay)
        try:
            response = http.post(AUTH + "/oauth/revoke", data=dict(client_id=client_id,
                                 token_type_hint="refresh_token", token=refresh))
        except httpx.HTTPError:
            continue
        if response.status_code < 500:
            return response.status_code == 200
    return False


@contextmanager
def signed_in(http: httpx.Client, root: Path, profile: str, *, strict_logout: bool = False):
    if not isinstance(profile, str) or not re.fullmatch(r"[a-z0-9_-]{1,48}", profile):
        raise PlanError("Use 1–48 lowercase letters, numbers, underscores or hyphens for the profile.")
    host = _host(root)
    path = root / f"{profile}.json"
    if path.is_symlink():
        raise PlanError("Invalid local registration.")
    saved = json.loads(path.read_text()) if path.exists() else None
    nonce, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    code, client_id, redirect = _authorize(host, saved["client_id"] if saved else None, nonce, verifier,
                                           consent=bool(saved and not saved.get("enabled", True)))
    response = http.post(AUTH + "/oauth/token", data=dict(grant_type="authorization_code",
                         client_id=client_id, code=code, code_verifier=verifier,
                         redirect_uri=redirect, resource=RESOURCE))
    _check(response)
    grant = response.json()
    try:
        subject = _identity(http, grant["id_token"], client_id, nonce)
        if saved and saved["subject"] != subject:
            raise PlanError("This registration belongs to a different account.")
        if not {PERMISSION, "resource.invoke"}.issubset(grant.get("scope", "").split()):
            if not saved:
                _save(path, {"client_id": client_id, "subject": subject, "enabled": False})
            raise PlanError("ChatGPT plan access was not granted. No inference request was sent.")
        if grant.get("token_type", "").lower() != "bearer" or not grant.get("access_token"):
            raise PlanError("Missing ChatGPT bearer credential.")
        first = not saved or not saved.get("enabled", True)
        if first:
            _save(path, {"client_id": client_id, "subject": subject, "enabled": True})
        yield grant["access_token"], first
    finally:
        if grant.get("refresh_token") and not _revoke(http, grant["refresh_token"], client_id):
            if strict_logout:
                raise PlanError("Session revocation unconfirmed. Review ChatGPT usage settings.")
            print(f"Could not confirm session revocation. Review access at {USAGE}")


def models(http: httpx.Client, token: str) -> dict[str, str]:
    response = http.get(RESOURCE + "/models", headers={"Authorization": "Bearer " + token})
    _check(response)
    return {item["slug"]: item["display_name"] for item in response.json()["models"]
            if item.get("visibility") == "list"}


def answer(http: httpx.Client, token: str, model: str, history: list[dict]) -> str:
    payload = {"model": model, "input": history, "store": False, "stream": True}
    with http.stream("POST", RESOURCE + "/responses", json=payload,
                     headers={"Authorization": "Bearer " + token}) as response:
        _check(response)
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            event = json.loads(data)
            if event.get("type") in ("response.failed", "response.incomplete", "error"):
                raise PlanError(f"ChatGPT did not complete the request. Manage usage at {USAGE}")
            if event.get("type") == "response.completed":
                result = event["response"]
                message, finish = parse_responses(result)
                if result.get("status") == "completed" and finish == "stop" and message.content:
                    return message.content
                break
    raise PlanError("No complete text response. The request was not retried.")


def _terminal(text: str) -> str:
    return "".join(c for c in text if c.isprintable() or c in "\n\t")


def profile_dir() -> Path:
    return Path.home() / ".config" / "argo" / "chatgpt"


def check_registration(profile: str) -> int:
    """Local operator action. Return no bearer, provider identity or model data to the page."""
    with httpx.Client(timeout=20, trust_env=False, follow_redirects=False) as http:
        with signed_in(http, profile_dir(), profile, strict_logout=True) as (token, _):
            return len(models(http, token))


def profiles() -> list[dict]:
    """Only public local labels and historical consent, never IDs or credentials."""
    rows = []
    for path in sorted(profile_dir().glob("*.json")):
        if path.is_symlink() or not path.is_file() or not re.fullmatch(r"[a-z0-9_-]{1,48}", path.stem):
            continue
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("client_id") and record.get("subject"):
            rows.append({"profile": path.stem, "enabled": record.get("enabled", True) is True})
    return rows


def rename_profile(old: str, new: str) -> None:
    if not all(isinstance(n, str) and re.fullmatch(r"[a-z0-9_-]{1,48}", n) for n in (old, new)):
        raise PlanError("Invalid profile label.")
    source, dest = (profile_dir() / f"{n}.json" for n in (old, new))
    if source.is_symlink() or not source.is_file():
        raise PlanError("Unknown registration.")
    try:
        os.link(source, dest)  # Never overwrite another account.
        source.unlink()
    except OSError:
        raise PlanError("Could not rename registration. Check both labels.") from None


def chat(profile: str, *, connect_only: bool = False) -> None:
    """Keep conversation and grants in this process. No agent tools or workspace inputs."""
    print("Eligible requests use your ChatGPT plan or credits. Text only. /exit ends the session.")
    print(f"Manage usage: {USAGE}")
    if input("Continue with ChatGPT [y/N] ").strip().lower() not in {"y", "yes"}:
        return
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise PlanError("Use a local interactive terminal for ChatGPT sign-in.")
    root = profile_dir()
    with httpx.Client(timeout=90, trust_env=False, follow_redirects=False) as http:
        with signed_in(http, root, profile) as (token, first):
            if first:
                input(f"You're using your ChatGPT plan. Manage usage at {USAGE}. Press Enter to continue.")
            catalog = models(http, token)
            if not catalog:
                raise PlanError("No eligible ChatGPT models found.")
            for i, name in enumerate(catalog.values(), 1):
                print(f"{i}. {_terminal(name)}")
            if connect_only:
                print("Registration checked. Sign in again to chat. No inference requested.")
                return
            choice = input("Choose model number: ").strip()
            if not choice.isdecimal() or not 1 <= int(choice) <= len(catalog):
                raise PlanError("Invalid model selection.")
            model = list(catalog)[int(choice) - 1]
            history = []
            while True:
                prompt = input(f"Using ChatGPT plan [{profile}] > ").strip()
                if prompt == "/exit":
                    return
                if not prompt:
                    continue
                history.append({"role": "user", "content": prompt})
                text = answer(http, token, model, history)
                print(_terminal(text))
                history.append({"role": "assistant", "content": text})
