"""Sanctioned browser PKCE and device-code logins for supported LLM accounts.

Implements only public, non-impersonating flows:
- OpenRouter OAuth PKCE (https://openrouter.ai/docs/guides/overview/auth/oauth)
- Kilo Gateway device authorization (https://api.kilo.ai/api/device-auth)

Credentials are stored privately under ~/.config/argo/accounts/ (0700 dir, 0600 files).
Public listing helpers return labels and timestamps only, never secrets.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sys
import tempfile
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import httpx

OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_KEYS_URL = "https://openrouter.ai/api/v1/auth/keys"
OPENROUTER_KEY_CHECK_URL = "https://openrouter.ai/api/v1/auth/key"

KILO_DEVICE_AUTH_BASE = "https://api.kilo.ai/api/device-auth"

SUPPORTED_ACCOUNTS = ("openrouter", "kilo")
PROFILE_RE = re.compile(r"[a-z0-9_-]{1,48}")
PROVIDER_TO_PRESET = {
    "openrouter": "OpenRouter",
    "kilo": "Kilo",
}
PRESET_TO_PROVIDER = {preset: provider for provider, preset in PROVIDER_TO_PRESET.items()}


class AccountError(Exception):
    """Only static, safe-to-display explanations belong here."""


def _terminal(text: str) -> str:
    return "".join(c for c in text if c.isprintable() or c in "\n\t")


def _validate_provider(provider: str) -> str:
    norm = provider.strip().lower() if isinstance(provider, str) else ""
    if norm not in SUPPORTED_ACCOUNTS:
        raise AccountError(f"Unsupported account provider. Choose one of: {', '.join(SUPPORTED_ACCOUNTS)}.")
    return norm


def _validate_profile(profile: str) -> str:
    if not isinstance(profile, str) or not PROFILE_RE.fullmatch(profile):
        raise AccountError("Use 1-48 lowercase letters, numbers, underscores or hyphens for the profile.")
    return profile


def accounts_dir() -> Path:
    return Path.home() / ".config" / "argo" / "accounts"


def _account_path(provider: str, profile: str, root: Path | None = None) -> Path:
    prov = _validate_provider(provider)
    prof = _validate_profile(profile)
    base = root if root is not None else accounts_dir()
    return base / prov / f"{prof}.json"


def _check_not_symlink(path: Path) -> None:
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise AccountError("Invalid local account path.")


def save_key(provider: str, profile: str, api_key: str, *, root: Path | None = None,
             expires_at: float | None = None) -> Path:
    if not isinstance(api_key, str) or not api_key.strip():
        raise AccountError("Missing API key from sign-in response.")
    path = _account_path(provider, profile, root)
    _check_not_symlink(path)
    path.parent.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    for directory in (path.parent.parent, path.parent):
        directory.chmod(0o700)
    record: dict = {
        "provider": provider.strip().lower(),
        "profile": profile,
        "api_key": api_key.strip(),
        "created_at": time.time(),
    }
    if expires_at is not None:
        record["expires_at"] = float(expires_at)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        os.chmod(out.name, 0o600)
        json.dump(record, out)
    try:
        os.replace(out.name, path)
    finally:
        Path(out.name).unlink(missing_ok=True)
    return path


def load_key(provider: str, profile: str = "default", *, root: Path | None = None) -> str | None:
    path = _account_path(provider, profile, root)
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink() or not path.is_file():
        return None
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    expires_at = record.get("expires_at")
    if isinstance(expires_at, (int, float)) and expires_at <= time.time():
        return None
    key = record.get("api_key")
    return key.strip() if isinstance(key, str) and key.strip() else None


def profiles(*, root: Path | None = None) -> list[dict]:
    """Return only public metadata (provider, profile, timestamps), never credentials."""
    base = root if root is not None else accounts_dir()
    if base.is_symlink():
        return []
    rows: list[dict] = []
    for prov in SUPPORTED_ACCOUNTS:
        folder = base / prov
        if folder.is_symlink() or not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            if path.is_symlink() or not path.is_file() or not PROFILE_RE.fullmatch(path.stem):
                continue
            try:
                record = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(record, dict) or not record.get("api_key"):
                continue
            expires_at = record.get("expires_at")
            expired = isinstance(expires_at, (int, float)) and expires_at <= time.time()
            rows.append({
                "provider": prov,
                "profile": path.stem,
                "created_at": record.get("created_at"),
                "expires_at": expires_at,
                "expired": expired,
            })
    return rows


def remove_profile(provider: str, profile: str, *, root: Path | None = None) -> None:
    path = _account_path(provider, profile, root)
    _check_not_symlink(path)
    if not path.is_file():
        raise AccountError("Unknown account registration.")
    path.unlink()


def rename_profile(provider: str, old: str, new: str, *, root: Path | None = None) -> None:
    source = _account_path(provider, old, root)
    dest = _account_path(provider, new, root)
    _check_not_symlink(source)
    _check_not_symlink(dest)
    if not source.is_file():
        raise AccountError("Unknown account registration.")
    try:
        os.link(source, dest)  # Never overwrite another account.
        source.unlink()
    except OSError:
        raise AccountError("Could not rename account registration. Check both labels.") from None


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def _loopback_code(auth_url: str, params_fn: Callable[[str], dict[str, str]], state: str,
                   *, callback_path: str = "/callback", timeout_s: float = 180.0,
                   open_browser: Callable[[str], bool] | None = None) -> tuple[str, str]:
    result: dict[str, str] = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Callback URL carries an authorization code.

        def setup(self):
            self.request.settimeout(3)
            super().setup()

        def do_GET(self):
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query, keep_blank_values=True)
            returned_state = query.get("state")
            if (parsed.path != callback_path or self.headers.get("Host") != address
                    or any(len(v) != 1 for v in query.values())
                    or not returned_state
                    or not returned_state[0].isascii() or not hmac.compare_digest(returned_state[0], state)):
                self.send_error(400)
                return
            result.update({k: v[0] for k, v in query.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b"Return to Argo in your terminal to finish sign-in.")

    opener = open_browser or webbrowser.open
    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        address = f"127.0.0.1:{server.server_port}"
        redirect = f"http://{address}{callback_path}"
        url = auth_url + "?" + urlencode(params_fn(redirect))
        if not opener(url):
            raise AccountError("Could not open a local browser. Use a desktop with a default browser.")
        deadline = time.monotonic() + timeout_s
        server.timeout = 1
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if "error" in result or not result.get("code"):
        raise AccountError("Sign-in declined or timed out.")
    return result["code"], redirect


def login_openrouter(http: httpx.Client, *, open_browser: Callable[[str], bool] | None = None,
                     timeout_s: float = 180.0, validate: bool = True) -> str:
    """Sign in via OpenRouter's public PKCE flow (no client ID or secret)."""
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(32)
    code, _ = _loopback_code(
        OPENROUTER_AUTH_URL,
        lambda redirect: {
            "callback_url": redirect,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
        },
        state,
        timeout_s=timeout_s,
        open_browser=open_browser,
    )
    response = http.post(
        OPENROUTER_KEYS_URL,
        json={"code": code, "code_verifier": verifier, "code_challenge_method": "S256"},
    )
    if not response.is_success:
        raise AccountError(f"OpenRouter key exchange failed (HTTP {response.status_code}).")
    data = response.json()
    key = data.get("key") if isinstance(data, dict) else None
    if not isinstance(key, str) or not key.strip():
        raise AccountError("OpenRouter did not return an API key.")
    key = key.strip()
    if validate:
        check = http.get(OPENROUTER_KEY_CHECK_URL, headers={"Authorization": "Bearer " + key})
        if not check.is_success:
            raise AccountError(f"OpenRouter key verification failed (HTTP {check.status_code}).")
    return key


def login_kilo(http: httpx.Client, *, notify: Callable[[str, str], None] | None = None,
               sleep: Callable[[float], None] = time.sleep,
               poll_interval_s: float = 5.0) -> tuple[str, float | None]:
    """Sign in via Kilo Gateway's device-authorization flow. Returns (token, expires_at)."""
    init = http.post(f"{KILO_DEVICE_AUTH_BASE}/codes", json={})
    if init.status_code == 429:
        raise AccountError("Too many pending Kilo authorization requests. Try again later.")
    if not init.is_success:
        raise AccountError(f"Kilo device authorization failed (HTTP {init.status_code}).")
    raw_body = init.json()
    body = raw_body if isinstance(raw_body, dict) else {}
    user_code = body.get("code")
    verification_url = body.get("verificationUrl")
    expires_in = body.get("expiresIn")
    if (not isinstance(user_code, str) or not user_code.strip()
            or not isinstance(verification_url, str) or not verification_url.startswith("https://")
            or not isinstance(expires_in, (int, float)) or not math.isfinite(expires_in) or expires_in <= 0):
        raise AccountError("Kilo device authorization response missing required fields.")
    if notify:
        notify(verification_url, user_code)
    deadline = time.monotonic() + float(expires_in)
    encoded_code = quote(user_code, safe="")
    while time.monotonic() < deadline:
        poll = http.get(f"{KILO_DEVICE_AUTH_BASE}/codes/{encoded_code}")
        if poll.status_code == 202:
            sleep(poll_interval_s)
            continue
        if poll.status_code == 403:
            raise AccountError("Kilo authorization was denied.")
        if poll.status_code == 410:
            raise AccountError("Kilo authorization code expired. Try again.")
        if not poll.is_success:
            raise AccountError(f"Kilo authorization poll failed (HTTP {poll.status_code}).")
        data = poll.json()
        status = data.get("status") if isinstance(data, dict) else None
        if status == "approved" and isinstance(data.get("token"), str) and data["token"].strip():
            # The initial expiry is for the device code, not the issued credential.
            lifetime = data.get("expiresIn")
            if lifetime is None:
                return data["token"].strip(), None
            if not isinstance(lifetime, (int, float)) or not math.isfinite(lifetime) or lifetime <= 0:
                raise AccountError("Invalid Kilo token expiry.")
            return data["token"].strip(), time.time() + lifetime
        if status == "denied":
            raise AccountError("Kilo authorization was denied.")
        if status == "expired":
            raise AccountError("Kilo authorization code expired. Try again.")
        sleep(poll_interval_s)
    raise AccountError("Kilo authentication timed out. Try again.")


def connect(provider: str, profile: str = "default") -> Path:
    """Interactive CLI sign-in storing the minted key privately under ~/.config/argo/accounts/."""
    prov = _validate_provider(provider)
    prof = _validate_profile(profile)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise AccountError("Use a local interactive terminal to sign in.")
    label = PROVIDER_TO_PRESET[prov]
    if input(f"Sign in to {label} as profile '{prof}'? [y/N] ").strip().lower() not in {"y", "yes"}:
        raise AccountError("Sign-in cancelled.")
    with httpx.Client(timeout=30, trust_env=False, follow_redirects=False) as http:
        if prov == "openrouter":
            key = login_openrouter(http)
            expires_at = None
        else:
            def show(url: str, code: str) -> None:
                print(f"Open: {_terminal(url)}")
                print(f"Enter code: {_terminal(code)}")

            key, expires_at = login_kilo(http, notify=show)
    return save_key(prov, prof, key, expires_at=expires_at)
