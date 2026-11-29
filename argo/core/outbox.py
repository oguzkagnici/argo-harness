"""Outbox delivery channels: webhook and email, with retry and dead-lettering.

The daemon's outbox is durable (SQLite). Before this module it only accumulated rows for a human to read.
Here we push ``webhook`` and ``email``/``smtp`` rows to a real sink using the standard library only
(``urllib.request`` and ``smtplib``), so there is no new dependency. Failures are retried with exponential
backoff and eventually dead-lettered; the ``user`` channel stays manual (printed by ``argo outbox``).
"""
from __future__ import annotations

import json
import smtplib
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from typing import Any

DELIVERABLE = ("webhook", "email", "smtp")


def deliver_webhook(url: str, message: str, timeout: float = 10.0,
                    goal_id: str | None = None) -> tuple[bool, str]:
    """POST a JSON payload to ``url``. Returns ``(ok, detail)``; never raises."""
    body = json.dumps({"text": message, "message": message, "goal_id": goal_id or ""}).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "argo-outbox/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = resp.getcode()
        return 200 <= int(code) < 300, f"http {code}"
    except urllib.error.HTTPError as exc:
        return False, f"http {exc.code}"
    except Exception as exc:  # noqa: BLE001 - network errors are values here, not crashes
        return False, f"{type(exc).__name__}: {exc}"[:300]


def deliver_email(smtp: Any, subject: str, message: str) -> tuple[bool, str]:
    """Send via SMTP using the ``OutboxConfig`` fields. Returns ``(ok, detail)``; never raises."""
    sender = getattr(smtp, "smtp_from", "") or getattr(smtp, "smtp_user", "")
    recipient = getattr(smtp, "smtp_to", "")
    if not (getattr(smtp, "smtp_host", "") and recipient and sender):
        return False, "smtp not configured"
    msg = EmailMessage()
    msg["Subject"] = subject[:200]
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(message)
    try:
        with smtplib.SMTP(str(smtp.smtp_host), int(smtp.smtp_port), timeout=15) as server:
            if getattr(smtp, "smtp_starttls", True):
                server.starttls()
            if getattr(smtp, "smtp_user", ""):
                server.login(str(smtp.smtp_user), str(getattr(smtp, "smtp_password", "")))
            server.send_message(msg)
        return True, "smtp ok"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"[:300]


def dispatch(queue: Any, cfg: Any, now: float | None = None) -> list[dict[str, Any]]:
    """Deliver every due webhook/email row in ``queue``.

    A channel with no configured sink is skipped (left pending) rather than failed, so an unconfigured
    deployment keeps its messages for later. Returns a per-message report for logging/tests.
    """
    now = time.time() if now is None else now
    smtp = cfg.outbox
    report: list[dict[str, Any]] = []
    for row in queue.outbox(status="pending", limit=200):
        channel = str(row.get("channel") or "user").lower()
        if channel not in DELIVERABLE:
            continue
        next_attempt = float(row.get("next_attempt_at") or 0.0)
        if next_attempt and next_attempt > now:
            continue
        if channel == "webhook":
            if not getattr(smtp, "webhook_url", ""):
                continue
            ok, detail = deliver_webhook(str(smtp.webhook_url), str(row.get("message") or ""),
                                         float(getattr(smtp, "webhook_timeout", 10.0)),
                                         row.get("goal_id"))
        else:
            if not getattr(smtp, "smtp_host", ""):
                continue
            ok, detail = deliver_email(smtp, f"Argo message {row.get('id')}", str(row.get("message") or ""))
        if ok:
            queue.mark_sent(str(row["id"]))
            report.append({"id": row["id"], "channel": channel, "status": "sent", "detail": detail})
            continue
        max_attempts = int(getattr(smtp, "max_attempts", 3) or 3)
        backoff = float(getattr(smtp, "backoff_seconds", 2.0) or 0.0)
        status = queue.mark_failed(str(row["id"]), detail, max_attempts, backoff)
        report.append({"id": row["id"], "channel": channel, "status": status,
                       "error": detail, "detail": detail})
    return report
