"""
QGenie API client — used ONLY for natural-language extraction during setup.

Calls POST /v1/messages on https://qgenie-api.qualcomm.com (Anthropic wire)
using the api_key from ~/.config/qgenie-cli/agent/auth.json or $QGENIE_API_KEY.

This module is intentionally narrow:
  - Only used by setup.py for structured extraction from free-text user input.
  - Never called on the cron / query path (that stays deterministic Python).
  - Fails gracefully: if QGenie is unreachable or unconfigured, setup falls
    back to asking the user to type the value directly.

No third-party dependencies — stdlib urllib only.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

# ── constants ─────────────────────────────────────────────────────────────────
QGENIE_BASE_URL = os.environ.get(
    "QGENIE_BASE_URL",
    os.environ.get("ANTHROPIC_BASE_URL", "https://qgenie-api.qualcomm.com")
).rstrip("/")

# Model used for extraction — Haiku is fast and cheap; more than sufficient
# for pulling a username or file path out of a sentence.
EXTRACTION_MODEL = "anthropic::claude-haiku-4-5-20251001"

_AUTH_CANDIDATES = [
    Path.home() / ".config/qgenie-cli/agent/auth.json",
    Path.home() / ".local/share/qgenie-cli/agent/auth.json",
    Path.home() / ".config/qgenie-cli/mcphub/auth.json",
    Path.home() / ".local/share/qgenie-cli/mcphub/auth.json",
]


# ── auth ──────────────────────────────────────────────────────────────────────

def _load_api_key() -> str:
    """Read api_key from auth.json or $QGENIE_API_KEY. Returns '' if unavailable."""
    env = os.environ.get("QGENIE_API_KEY", "")
    if env:
        return env
    for path in _AUTH_CANDIDATES:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            key = data.get("api_key") or data.get("access_token") or ""
            if key:
                return key
        except (OSError, json.JSONDecodeError, KeyError):
            continue
    return ""


# ── core call ─────────────────────────────────────────────────────────────────

def _call(system: str, user_message: str, max_tokens: int = 200) -> Optional[str]:
    """
    Call QGenie API synchronously. Returns response text or None on any error.
    Errors are non-fatal — caller falls back to plain prompting.
    """
    api_key = _load_api_key()
    if not api_key:
        return None

    payload = json.dumps({
        "model": EXTRACTION_MODEL,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": user_message}],
    }, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(
        f"{QGENIE_BASE_URL}/v1/messages",
        data=payload,
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read())
        return data["content"][0]["text"].strip()
    except (urllib.error.HTTPError, urllib.error.URLError, OSError,
            KeyError, IndexError, json.JSONDecodeError):
        return None


# ── extraction helpers ────────────────────────────────────────────────────────

def extract_username(user_input: str) -> Optional[str]:
    """
    Parse a username out of whatever the user typed.

    Examples that must work:
      "my corp login is rchiluka"     -> "rchiluka"
      "rchiluka"                      -> "rchiluka"
      "it should be r.chiluka"        -> "r.chiluka"
      "use sbojja@qti.qualcomm.com"   -> "sbojja"
      "I think it's rohith_c"         -> "rohith_c"
    """
    system = (
        "You extract a single Linux/LDAP username from the user's message. "
        "Rules:\n"
        "- Return ONLY the username, nothing else — no explanation, no punctuation.\n"
        "- If the input is an email like user@domain, return only the local part (before @).\n"
        "- Usernames contain letters, digits, dots, hyphens, underscores only.\n"
        "- If you cannot find a username, return the single word: UNKNOWN"
    )
    result = _call(system, user_input)
    if result and result != "UNKNOWN" and " " not in result.strip():
        return result.strip()
    return None


def extract_file_path(user_input: str) -> Optional[str]:
    """
    Parse an absolute file path out of whatever the user typed.

    Examples that must work:
      "it's in /usr2/rchiluka/.ssh/id_ed25519"  -> "/usr2/rchiluka/.ssh/id_ed25519"
      "the key is at /home/me/.ssh/id_rsa"       -> "/home/me/.ssh/id_rsa"
      "usr2/rchiluka/.ssh/id_ed25519"            -> "/usr2/rchiluka/.ssh/id_ed25519"
      "~/.ssh/id_rsa"                            -> "~/.ssh/id_rsa"
    """
    system = (
        "You extract a single filesystem path from the user's message. "
        "Rules:\n"
        "- Return ONLY the path, nothing else.\n"
        "- If the path starts with a username segment like usr2/foo, prepend /.\n"
        "- Preserve ~ as-is.\n"
        "- If you cannot find a path, return the single word: UNKNOWN"
    )
    result = _call(system, user_input)
    if result and result != "UNKNOWN":
        p = result.strip()
        # Minimal sanity: must look like a path
        if "/" in p:
            return p
    return None


def extract_github_handle(user_input: str) -> Optional[str]:
    """
    Parse a GitHub username out of whatever the user typed.

    Examples:
      "my github is rchiluka29"           -> "rchiluka29"
      "github.com/rchiluka29"             -> "rchiluka29"
      "it's rchiluka29 on github"         -> "rchiluka29"
      "skip" / "no" / "I don't have one" -> None (meaning: skip GitHub)
    """
    system = (
        "You extract a GitHub username from the user's message. "
        "Rules:\n"
        "- Return ONLY the GitHub username (alphanumeric + hyphens).\n"
        "- If the user says they don't have a GitHub account, or says skip/no, "
        "  return the single word: SKIP\n"
        "- If you cannot find a username, return: UNKNOWN"
    )
    result = _call(system, user_input)
    if not result:
        return None
    result = result.strip()
    if result in ("SKIP", "UNKNOWN"):
        return None if result == "SKIP" else None
    if result == "SKIP":
        return ""   # explicit skip signal
    if " " not in result and result not in ("UNKNOWN",):
        return result
    return None


def is_available() -> bool:
    """Quick check: returns True if QGenie API key is configured."""
    return bool(_load_api_key())
