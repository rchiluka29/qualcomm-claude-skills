#!/usr/bin/env python3
"""
Main CLI entrypoint for my-reviews.

Claude calls this script after collecting credentials from the user.
Credentials arrive as CLI flags (never stored to disk).

Usage:
  python3 query.py [OPTIONS] "<question>"

  --detect-only            Print auto-detected credentials as JSON and exit.
  --gerrit-user USER[,..] Corp username(s) for Gerrit (comma-separated for multi).
  --gerrit-host HOST       Gerrit SSH host (default: review-android.quicinc.com).
  --gerrit-port PORT       Gerrit SSH port (default: 29418).
  --gerrit-key  PATH       Path to SSH private key (optional — tries ~/.ssh).
  --github-handle HANDLE[,..] GitHub username(s).
  --orbit-user  USER[,..] Corp username(s) for Orbit CR.
  --platforms   LIST       Comma-separated list: gerrit,github,orbit_cr (default: all enabled).
  --intent      INTENT     action_required|all_open|waiting|merged|ci_failed|blocked.
  --item        ITEM_ID    Focus on a single CR/PR/change.
  --json                   Output raw JSON instead of human-readable text.

Exit codes: 0=ok, 1=fatal (no creds at all), 2=partial (some connectors blocked).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
# Inject repo-local .packages/ so pip --target deps work without HOME quota issues
_p = __import__('pathlib').Path(__file__).resolve()
for _d in [_p, *_p.parents]:
    if (_d / '.packages').is_dir():
        import sys as _s; _s.path.insert(0, str(_d / '.packages')); break
del _p, _d
from pathlib import Path
from typing import List, Optional

_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))

from session import Session, GerritAccount, GitHubAccount, OrbitAccount, parse_users, load_from_memory
from ask import compute_needs, detect_and_report
from fetch import run_fetch, classify_items
from render import render, render_summary


_DEFAULT_GERRIT_HOST = "review-android.quicinc.com"
_DEFAULT_GERRIT_PORT = 29418
_ALL_PLATFORMS = ["gerrit", "github", "orbit_cr"]


def _filter_by_intent(items: List[dict], intent: str) -> List[dict]:
    if intent == "all_open":
        return [i for i in items if i.get("category") not in ("COMPLETED",)]
    if intent == "action_required":
        return [i for i in items
                if i.get("category") in ("ACTION_REQUIRED", "NEEDS_VERIFICATION", "BLOCKED") or i.get("_is_error")]
    if intent == "waiting":
        return [i for i in items if i.get("category") == "WAITING_FOR_REVIEW"]
    if intent == "merged":
        return [i for i in items if i.get("category") == "COMPLETED"]
    if intent == "ci_failed":
        sigs = lambda it: it.get("signals") or {}
        return [i for i in items if sigs(i).get("ci_failing") or "CI" in str(i.get("pending_action", ""))]
    if intent == "blocked":
        return [i for i in items if i.get("category") == "BLOCKED" or i.get("_is_error")]
    return items


def _filter_by_item_id(items: List[dict], item_id: str) -> List[dict]:
    return [i for i in items if str(i.get("item_id", "")) == str(item_id)]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Fetch pending reviews from Gerrit, GitHub and Orbit CR",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("question", nargs="?", default="", help="Natural-language query")
    p.add_argument("--detect-only", action="store_true",
                   help="Print auto-detected creds as JSON and exit")
    p.add_argument("--gerrit-user", default="",
                   help="Gerrit/corp username(s), comma-separated")
    p.add_argument("--gerrit-host", default=_DEFAULT_GERRIT_HOST)
    p.add_argument("--gerrit-port", type=int, default=_DEFAULT_GERRIT_PORT)
    p.add_argument("--gerrit-key", default="",
                   help="Path to SSH private key for Gerrit")
    p.add_argument("--github-handle", default="",
                   help="GitHub username(s), comma-separated")
    p.add_argument("--orbit-user", default="",
                   help="Orbit CR username(s), comma-separated")
    p.add_argument("--platforms", default="",
                   help="Platforms to query: gerrit,github,orbit_cr (default: all with creds)")
    p.add_argument("--intent", default="action_required",
                   choices=["action_required", "all_open", "waiting", "merged",
                             "ci_failed", "blocked"],
                   help="What kind of items to show")
    p.add_argument("--item", default="",
                   help="Show details for one specific item ID")
    p.add_argument("--json", action="store_true", dest="as_json",
                   help="Output raw JSON")
    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # ── detect-only mode ──────────────────────────────────────────────────────
    if args.detect_only:
        print(json.dumps(detect_and_report(), indent=2))
        return 0

    # ── Build session ─────────────────────────────────────────────────────────
    # Start from ucra memory (best-effort — silent if absent)
    session = load_from_memory()

    # Override / supplement with CLI flags
    if args.gerrit_user:
        for u in parse_users(args.gerrit_user):
            if not any(a.user == u for a in session.gerrit):
                key = args.gerrit_key or ""
                session.gerrit.append(
                    GerritAccount(user=u, host=args.gerrit_host,
                                  port=args.gerrit_port, ssh_key=key)
                )
            else:
                # Update host/port/key if provided
                for a in session.gerrit:
                    if a.user == u:
                        if args.gerrit_host:
                            a.host = args.gerrit_host
                        if args.gerrit_port:
                            a.port = args.gerrit_port
                        if args.gerrit_key:
                            a.ssh_key = args.gerrit_key

    if args.github_handle:
        for h in parse_users(args.github_handle):
            if not any(a.handle == h for a in session.github):
                session.github.append(GitHubAccount(handle=h))

    if args.orbit_user:
        for u in parse_users(args.orbit_user):
            if not any(a.user == u for a in session.orbit):
                session.orbit.append(OrbitAccount(user=u))
        # Also populate Gerrit if not set (same corp username)
        if not session.gerrit:
            for u in parse_users(args.orbit_user):
                session.gerrit.append(
                    GerritAccount(user=u, host=args.gerrit_host,
                                  port=args.gerrit_port, ssh_key=args.gerrit_key)
                )

    # ── Determine platforms ───────────────────────────────────────────────────
    if args.platforms:
        platforms = [p.strip() for p in args.platforms.split(",") if p.strip()]
    else:
        # Auto: use platforms for which we have credentials
        platforms = []
        if session.has_gerrit():
            platforms.append("gerrit")
        if session.has_github():
            platforms.append("github")
        if session.has_orbit():
            platforms.append("orbit_cr")

    if not platforms:
        print("ERROR: No platforms to query — no credentials provided.", file=sys.stderr)
        print("", file=sys.stderr)
        print("Provide at least one of:", file=sys.stderr)
        print("  --gerrit-user <username>", file=sys.stderr)
        print("  --github-handle <handle>  (also export GITHUB_TOKEN)", file=sys.stderr)
        print("  --orbit-user <username>   (also run kinit)", file=sys.stderr)
        return 1

    # ── Fetch ─────────────────────────────────────────────────────────────────
    items = run_fetch(session, platforms)
    items = classify_items(items)

    # ── Filter ────────────────────────────────────────────────────────────────
    if args.item:
        items = _filter_by_item_id(items, args.item)
    else:
        items = _filter_by_intent(items, args.intent)

    # ── Output ────────────────────────────────────────────────────────────────
    has_errors = any(i.get("_is_error") for i in items)
    good_count = sum(1 for i in items if not i.get("_is_error"))

    if args.as_json:
        print(json.dumps(items, indent=2, default=str))
        return 2 if has_errors and good_count == 0 else (2 if has_errors else 0)

    output = render(items, platforms)
    print(output)

    if args.question:
        # Print the original question as a header hint for Claude
        print(f"\n[query: {args.question}]", flush=True)

    return 2 if has_errors and good_count == 0 else (2 if has_errors else 0)


if __name__ == "__main__":
    sys.exit(main())
