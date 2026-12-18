"""
Thin wrapper over unified-code-review-access connectors.

Builds a Config from the in-memory Session, runs the requested connectors,
and returns a list of WorkItem dicts with a 'platform' key.

No disk writes, no config files needed.
"""

from __future__ import annotations

import os
import sys
import json
from pathlib import Path
from typing import Dict, List, Optional, Any

_HERE = Path(__file__).parent
_UCRA_SCRIPTS = _HERE.parent.parent / "unified-code-review-access" / "scripts"
if _UCRA_SCRIPTS.exists():
    sys.path.insert(0, str(_UCRA_SCRIPTS))
else:
    # Fallback: look in ~/.claude/skills (standard install location)
    candidate = Path.home() / ".claude" / "skills" / "unified-code-review-access" / "scripts"
    if candidate.exists():
        sys.path.insert(0, str(candidate))

from session import Session, GerritAccount, GitHubAccount, OrbitAccount


def _build_gerrit_settings(acc: GerritAccount) -> dict:
    return {
        "host": acc.host,
        "port": acc.port,
        "username": acc.user,
        "ssh_key_file": acc.ssh_key,
        "web_base_url": acc.web_base,
        "enabled": True,
    }


def _build_github_settings(acc: GitHubAccount) -> dict:
    return {
        "token_env": acc.token_env,
        "api_base": acc.api_base,
        "handle": acc.handle,
        "enabled": acc.token_present,
    }


def _build_orbit_settings(acc: OrbitAccount) -> dict:
    return {
        "username": acc.user,
        "enabled": True,
    }


def _run_gerrit(acc: GerritAccount) -> List[dict]:
    """Fetch open Gerrit changes for one account."""
    try:
        from tracker.connectors.gerrit import GerritConnector
        settings = _build_gerrit_settings(acc)
        conn = GerritConnector(settings)
        items = conn.fetch()
        for item in items:
            item["platform"] = "gerrit"
            item["fetched_for"] = acc.user
        return items
    except Exception as exc:
        return [_blocked("gerrit", acc.user, str(exc))]


def _run_github(acc: GitHubAccount) -> List[dict]:
    """Fetch open GitHub PRs for one account."""
    if not acc.token_present:
        return [_blocked("github", acc.handle, "GITHUB_TOKEN not set")]
    try:
        from tracker.connectors.github import GitHubConnector
        settings = _build_github_settings(acc)
        conn = GitHubConnector(settings)
        items = conn.fetch()
        for item in items:
            item["platform"] = "github"
            item["fetched_for"] = acc.handle
        return items
    except Exception as exc:
        return [_blocked("github", acc.handle, str(exc))]


def _run_orbit(acc: OrbitAccount) -> List[dict]:
    """Fetch Orbit CRs for one account."""
    try:
        # Auto-refresh Kerberos ticket from keytab if available
        try:
            from tracker.credentials import auto_kinit
            auto_kinit(acc.user)
        except Exception:
            pass
        from tracker.connectors.orbit_cr import OrbitCRConnector
        settings = _build_orbit_settings(acc)
        conn = OrbitCRConnector(settings)
        items = conn.fetch()
        for item in items:
            item["platform"] = "orbit_cr"
            item["fetched_for"] = acc.user
        return items
    except Exception as exc:
        return [_blocked("orbit_cr", acc.user, str(exc))]


def _blocked(platform: str, user: str, reason: str) -> dict:
    return {
        "platform": platform,
        "fetched_for": user,
        "category": "BLOCKED",
        "item_id": "",
        "title": f"BLOCKED: {reason}",
        "url": "",
        "raw_status": "error",
        "pending_action": reason,
        "_is_error": True,
    }


def run_fetch(session: Session, platforms: List[str]) -> List[dict]:
    """
    Run all requested connectors for all accounts in the session.
    Returns a flat list of work items (may include BLOCKED sentinel items).
    """
    results: List[dict] = []

    if "gerrit" in platforms:
        for acc in session.gerrit:
            results.extend(_run_gerrit(acc))

    if "github" in platforms:
        for acc in session.github:
            results.extend(_run_github(acc))

    if "orbit_cr" in platforms:
        for acc in session.orbit:
            results.extend(_run_orbit(acc))

    return results


def classify_items(items: List[dict]) -> List[dict]:
    """Apply classification to items that don't already have a category."""
    try:
        from tracker.classify import classify
        for item in items:
            if not item.get("_is_error") and not item.get("category"):
                item["category"] = classify(item)
    except ImportError:
        pass
    return items
