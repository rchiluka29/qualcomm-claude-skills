"""
Email sender — DISABLED by default (v1 ships Excel-only).

Enabling email is a deliberate, authorized action. This module refuses to send
unless BOTH are true:
  1. output.mode is "email" or "both" in config, AND
  2. the env var named by ``email.authorize_env`` is set to "1".

That double gate means a stray config change can never silently start emailing.
No credentials live in config — SMTP password / Graph token come from env.

Two backends are stubbed: "smtp" (stdlib smtplib) and "graph" (Microsoft Graph,
requires an app registration). Both are intentionally minimal and must be
reviewed/authorized before first use.
"""

from __future__ import annotations

import os
from typing import Any, Dict


class EmailNotAuthorized(Exception):
    pass


def maybe_send(email_cfg: Dict[str, Any], output_mode: str,
               subject: str, body: str, has_content: bool) -> str:
    """Returns a status string describing what happened. Never raises on the
    'not authorized' path — that is the normal v1 state."""
    if output_mode not in ("email", "both"):
        return "email disabled (output.mode=excel)"
    if not email_cfg or not email_cfg.get("enabled"):
        return "email disabled (email.enabled=false)"
    authorize_env = email_cfg.get("authorize_env", "TRACKER_EMAIL_AUTHORIZED")
    if os.environ.get(authorize_env) != "1":
        return (f"email NOT sent: authorization env {authorize_env!r} != '1' "
                f"(set it only when you intend to send)")
    if not has_content:
        return "email skipped: no meaningful changes"

    backend = email_cfg.get("backend", "smtp")
    if backend == "smtp":
        return _send_smtp(email_cfg, subject, body)
    if backend == "graph":
        return _send_graph(email_cfg, subject, body)
    return f"email NOT sent: unknown backend {backend!r}"


def _send_smtp(cfg: Dict[str, Any], subject: str, body: str) -> str:
    import smtplib
    from email.mime.text import MIMEText

    host = cfg["smtp_host"]
    port = int(cfg.get("smtp_port", 587))
    user = os.environ.get(cfg.get("user_env", "TRACKER_SMTP_USER"), "")
    password = os.environ.get(cfg.get("password_env", "TRACKER_SMTP_PASSWORD"), "")
    sender = cfg.get("from") or user
    recipients = cfg.get("to", [])
    if not recipients:
        return "email NOT sent: no recipients configured"

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)

    with smtplib.SMTP(host, port, timeout=30) as s:
        if cfg.get("starttls", True):
            s.starttls()
        if user and password:
            s.login(user, password)
        s.sendmail(sender, recipients, msg.as_string())
    return f"email sent via SMTP to {len(recipients)} recipient(s)"


def _send_graph(cfg: Dict[str, Any], subject: str, body: str) -> str:
    # Microsoft Graph requires an app registration and OAuth token. Left as a
    # guarded stub: wire it only after confirming corporate app-registration
    # policy. See references/integrations.md.
    return ("email NOT sent: Graph backend is a stub — complete app registration "
            "and implement token acquisition before enabling")
