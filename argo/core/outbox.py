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

def deliver_webhook(url: str, message: str, timeout: float = 10.0,
                    goal_id: str | None = None, *, message_id: str | None = None) -> tuple[bool, str]:
    """POST a JSON payload to ``url``. Returns ``(ok, detail)``; never raises."""
    payload = {"text": message, "message": message, "goal_id": goal_id or ""}
    headers = {"Content-Type": "application/json", "User-Agent": "argo-outbox/1"}
    if message_id:
        payload["message_id"] = message_id
        headers["Idempotency-Key"] = message_id
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers=headers)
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
    try:
        msg = EmailMessage()
        msg["Subject"] = subject[:200]
        msg["From"] = sender
        msg["To"] = recipient
        msg.set_content(message)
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
    smtp = cfg.outbox
    channels = ()
    if smtp.webhook_url:
        channels += ("webhook",)
    if smtp.smtp_host:
        channels += ("email", "smtp")
    if not channels:
        return []
    # Allow for several blocking SMTP exchanges or a slow webhook before another worker can retry.
    lease_seconds = max(120.0, 2 * smtp.webhook_timeout)
    due_at = time.time() if now is None else now
    report: list[dict[str, Any]] = []
    for row in queue.due_outbox(channels, due_at):
        outbox_id = row["id"]
        token = queue.claim_outbox(outbox_id, time.time() if now is None else now, lease_seconds)
        if token is None:
            continue
        channel = row["channel"].lower()
        message = row["message"] or ""
        if channel == "webhook":
            ok, detail = deliver_webhook(smtp.webhook_url, message, smtp.webhook_timeout,
                                         row["goal_id"], message_id=outbox_id)
        else:
            ok, detail = deliver_email(smtp, f"Argo message {outbox_id}", message)
        if ok:
            if queue.mark_sent(outbox_id, lease_token=token):
                report.append({"id": outbox_id, "channel": channel, "status": "sent", "detail": detail})
            continue
        max_attempts = int(getattr(smtp, "max_attempts", 3) or 3)
        backoff = float(getattr(smtp, "backoff_seconds", 2.0) or 0.0)
        status = queue.mark_failed(outbox_id, detail, max_attempts, backoff, lease_token=token)
        if status:
            report.append({"id": outbox_id, "channel": channel, "status": status,
                           "error": detail, "detail": detail})
    return report
