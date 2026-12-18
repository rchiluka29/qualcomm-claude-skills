#!/usr/bin/env python3
"""
One-time setup wizard for unified-code-review-access.

Design:
  1. Auto-detect everything possible (Kerberos → username, SSH keys, ticket).
  2. If detection fails for a REQUIRED field, STOP and ask — never proceed silently.
  3. Use QGenie model API to understand the user's free-text answer (any phrasing
     works: "my login is rchiluka", "it's in usr2/me/.ssh/", etc.).
  4. For OPTIONAL fields (GitHub), ask once and remember.
  5. Write ~/.config/ucra/memory.json so subsequent runs never ask again.

Required fields (setup fails without them):
  - corp_username  (Gerrit SSH login, Orbit assignee)

Optional fields (setup continues if skipped):
  - ssh_key_file   (Gerrit still tries default SSH agent if absent)
  - github_handle  (GitHub disabled if skipped)
  - GITHUB_TOKEN   (GitHub disabled if not set in env)

Usage:
  python3 setup.py                             # interactive wizard
  python3 setup.py --json                      # print detected state, no prompts
  python3 setup.py --reset                     # wipe memory and restart
  python3 setup.py --username foo              # pass username non-interactively
  python3 setup.py --ssh-key /path/to/key      # pass SSH key non-interactively
  python3 setup.py --github-handle gh_name     # pass GitHub handle non-interactively
  python3 setup.py --no-github                 # skip GitHub entirely
  python3 setup.py --non-interactive           # never prompt (use flags + detected values)

Exit codes: 0 success  1 fatal / cancelled  2 partial (some platform BLOCKED but saved)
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tracker.autodetect import (
    MEMORY_PATH, detect_all, load_memory,
    GERRIT_HOST_DEFAULT, _SSH_KEY_NAMES,
)
from tracker.qgenie_client import (
    extract_username, extract_file_path, extract_github_handle, is_available,
)


# ── helpers ───────────────────────────────────────────────────────────────────

def _save_memory(data: dict) -> None:
    MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    MEMORY_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    MEMORY_PATH.chmod(0o600)


def _ok(v: bool) -> str:
    return "OK" if v else "MISSING"


def _ask(prompt: str) -> str:
    """Prompt the user and return their stripped input."""
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        raise


def _parse_input(raw: str, extractor) -> str:
    """
    Use QGenie to parse the user's raw answer. Falls back to raw.strip() if
    QGenie is unavailable or returns nothing useful.
    """
    if is_available():
        result = extractor(raw)
        if result:
            return result
    # Fallback: return whatever the user typed, cleaned up
    return raw.strip()


# ── username resolution ───────────────────────────────────────────────────────

def _resolve_username(detected: str, non_interactive: bool,
                      override: str = "") -> str:
    """
    Returns the final corp username. Never returns "".
    If detection and override both fail, asks the user (unless non_interactive).
    Raises SystemExit(1) if the user cancels or provides nothing.
    """
    if override:
        return override.strip()
    if detected:
        return detected

    # Detection failed — must ask.
    if non_interactive:
        print("[setup] ERROR: could not detect corp username automatically.", file=sys.stderr)
        print("  Re-run interactively: python3 setup.py", file=sys.stderr)
        print("  Or pass it directly:  python3 setup.py --username <your-login>", file=sys.stderr)
        raise SystemExit(1)

    print()
    print("  Could not detect your corp username automatically.")
    print("  Tried: Kerberos principal (klist), logname, $USER — all failed or were empty.")
    print()
    print("  Your corp username is what you use to log in to Qualcomm systems")
    print("  (e.g. 'rchiluka', not your full name or email).")
    print()

    for attempt in range(3):
        raw = _ask("  Enter your corp username: ")
        if not raw:
            print("  (empty — please type your username)")
            continue
        parsed = _parse_input(raw, extract_username)
        if parsed:
            print(f"  Got: {parsed}")
            confirm = _ask("  Is that correct? [Y/n] ").lower()
            if confirm in ("", "y", "yes"):
                return parsed
            print("  Let's try again.")
        else:
            print(f"  Could not parse a username from {raw!r}. Please type just the username.")

    print("[setup] ERROR: could not get a valid username after 3 attempts.", file=sys.stderr)
    raise SystemExit(1)


# ── SSH key resolution ────────────────────────────────────────────────────────

def _resolve_ssh_key(detected: str, username: str, non_interactive: bool,
                     override: str = "") -> str:
    """
    Returns the final SSH key path (may be "" if user skips — that is allowed).
    If detection fails, asks the user. Never raises — returning "" is valid.
    """
    if override:
        return override.strip()
    if detected:
        return detected

    # Detection failed — ask (not mandatory, user can skip).
    if non_interactive:
        print("  [setup] WARNING: SSH key not found automatically. "
              "Gerrit will try the default SSH agent.", file=sys.stderr)
        return ""

    print()
    print("  SSH key not found automatically.")
    print(f"  Looked in: ~/.ssh/ and passwd home of '{username}'")
    print(f"  for key names: {', '.join(_SSH_KEY_NAMES)}")
    print()
    print("  Hint: on Qualcomm Linux the passwd home is often /usr2/<username>/")
    print("        so the key may be at /usr2/<username>/.ssh/id_ed25519")
    print()
    print("  You can skip this — Gerrit will try your SSH agent instead.")
    print("  But if that fails later, re-run setup and provide the path.")
    print()

    raw = _ask("  SSH key path (or press Enter to skip): ")
    if not raw:
        return ""

    parsed = _parse_input(raw, extract_file_path)
    if parsed:
        # Expand ~ and check existence
        expanded = os.path.expanduser(parsed)
        if os.path.exists(expanded):
            print(f"  Found: {expanded}")
            return expanded
        else:
            print(f"  Warning: {expanded} does not exist. Saving anyway — fix the path if Gerrit fails.")
            return expanded
    return raw.strip()


# ── GitHub resolution ─────────────────────────────────────────────────────────

def _resolve_github(gh_state: dict, non_interactive: bool,
                    handle_override: str = "", no_github: bool = False) -> tuple[bool, str]:
    """Returns (github_enabled, github_handle)."""
    if no_github:
        return False, ""

    if handle_override:
        return True, handle_override.strip()

    token_present = gh_state.get("token_present", False)
    existing_handle = gh_state.get("handle", "")

    if existing_handle:
        # Already set from memory — just check token
        if not token_present:
            if not non_interactive:
                print(f"\n  GitHub handle from memory: {existing_handle}")
                print("  But GITHUB_TOKEN is not set.")
                print("    export GITHUB_TOKEN=ghp_...")
                ans = _ask("  Include GitHub anyway (token may be set later)? [y/N] ").lower()
                return ans in ("y", "yes"), existing_handle
        return True, existing_handle

    if non_interactive:
        # No handle, non-interactive → skip GitHub
        if token_present:
            print("  [setup] No GitHub handle provided — GitHub disabled.", file=sys.stderr)
        return False, ""

    # Interactive: ask
    if not token_present:
        print()
        print("  GitHub is optional. To include your GitHub PRs:")
        print("    1. Create a read-only PAT at: github.com → Settings → Developer settings → Tokens")
        print("    2. Run:  export GITHUB_TOKEN=ghp_...")
        print("    3. Re-run setup (or answer 'yes' below and export the token before querying)")
        print()
        ans = _ask("  Include GitHub? [y/N] ").lower()
        if ans not in ("y", "yes"):
            return False, ""

    print()
    print("  Your GitHub username is often different from your corp username.")
    print("  (Check: github.com → top-right menu → 'Signed in as ...')")
    print()

    for attempt in range(3):
        raw = _ask("  GitHub username (or type 'skip' to disable GitHub): ")
        if not raw or raw.lower() in ("skip", "no", "n", "none"):
            return False, ""
        parsed = _parse_input(raw, extract_github_handle)
        if parsed is None:
            # QGenie said SKIP
            return False, ""
        if parsed:
            print(f"  Got: {parsed}")
            confirm = _ask("  Is that correct? [Y/n] ").lower()
            if confirm in ("", "y", "yes"):
                return True, parsed
        else:
            print(f"  Could not parse a GitHub username from {raw!r}. Please try again.")

    print("  (Could not get a valid GitHub username — disabling GitHub.)")
    return False, ""


# ── main setup logic ──────────────────────────────────────────────────────────

def run_setup(
    username_override: str = "",
    ssh_key_override: str = "",
    github_handle: str = "",
    no_github: bool = False,
    non_interactive: bool = False,
    reset: bool = False,
) -> dict:
    if reset and MEMORY_PATH.exists():
        MEMORY_PATH.unlink()
        print("[setup] memory cleared.")

    state = detect_all()
    krb   = state["kerberos"]
    g     = state["gerrit"]
    gh    = state["github"]

    print("\n=== unified-code-review-access — setup ===\n")

    # QGenie availability
    if is_available():
        print("  QGenie model: available (will understand your free-text answers)")
    else:
        print("  QGenie model: not configured (you must type values precisely)")
    print()

    # ── 1. Corp username (REQUIRED) ───────────────────────────────────────────
    detected_user = state["corp_username"]
    if detected_user:
        print(f"  Corp username  : {detected_user}  [auto-detected from Kerberos]")
    else:
        print("  Corp username  : (not auto-detected)")

    username = _resolve_username(detected_user, non_interactive, username_override)
    print(f"  → Using username: {username}")

    # ── 2. Kerberos ticket ────────────────────────────────────────────────────
    ticket_valid = krb.get("valid", False)
    if ticket_valid:
        print(f"  Kerberos ticket: OK  ({krb.get('principal', '')})")
    else:
        print("  Kerberos ticket: MISSING")
        print("    → Orbit CR will be BLOCKED until you run: kinit")
        print("      (This is fine for Gerrit and GitHub — run kinit when you need Orbit.)")

    # ── 3. SSH key (OPTIONAL — Gerrit degrades gracefully) ───────────────────
    detected_key = g.get("ssh_key", "")
    if detected_key:
        print(f"  SSH key        : {detected_key}  [auto-detected]")
    else:
        print("  SSH key        : (not auto-detected)")

    ssh_key = _resolve_ssh_key(detected_key, username, non_interactive, ssh_key_override)
    if ssh_key:
        print(f"  → Using SSH key: {ssh_key}")
    else:
        print("  → No SSH key path set — Gerrit will try SSH agent")

    # ── 4. GitHub (OPTIONAL) ─────────────────────────────────────────────────
    token_present = gh.get("token_present", False)
    print(f"  GITHUB_TOKEN   : {'set' if token_present else 'not set'}")
    github_enabled, github_user = _resolve_github(
        gh, non_interactive, github_handle, no_github)

    # ── 5. Persist ────────────────────────────────────────────────────────────
    memory = {
        "setup_complete":   True,
        "corp_username":    username,
        "krb_realm":        state["krb_realm"],
        "gerrit_enabled":   True,
        "gerrit_ssh_key":   ssh_key,
        "github_enabled":   github_enabled,
        "github_handle":    github_user,
        "github_token_env": "GITHUB_TOKEN",
        "orbit_enabled":    True,
    }
    _save_memory(memory)

    # ── 6. Summary ────────────────────────────────────────────────────────────
    print("\n=== Setup saved ===")
    print(f"  Gerrit : enabled  (user={username}"
          + (f", key={ssh_key}" if ssh_key else ", key=SSH agent") + ")")
    print(f"  GitHub : {'enabled  (handle=' + github_user + ')' if github_enabled else 'DISABLED'}")
    orbit_note = "ticket valid" if ticket_valid else "run `kinit` before querying Orbit"
    print(f"  Orbit  : enabled  ({orbit_note})")
    print(f"\n  Saved  : {MEMORY_PATH}")
    print('\n  Try it : python3 query.py "show my pending reviews"\n')

    partial = not ticket_valid
    return memory, partial


# ── CLI ───────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="One-time setup wizard")
    ap.add_argument("--json",            action="store_true",
                    help="print detected state as JSON and exit, no prompts")
    ap.add_argument("--reset",           action="store_true",
                    help="wipe memory.json and start fresh")
    ap.add_argument("--username",        default="",
                    help="corp username (non-interactive override)")
    ap.add_argument("--ssh-key",         default="",
                    help="SSH private key path (non-interactive override)")
    ap.add_argument("--github-handle",   default="",
                    help="GitHub username (non-interactive override)")
    ap.add_argument("--no-github",       action="store_true",
                    help="skip GitHub entirely")
    ap.add_argument("--non-interactive", action="store_true",
                    help="never prompt — use detected values + flags only")
    args = ap.parse_args(argv)

    if args.json:
        print(json.dumps(detect_all(), indent=2, default=str))
        return 0

    try:
        _, partial = run_setup(
            username_override=args.username,
            ssh_key_override=getattr(args, "ssh_key", ""),
            github_handle=args.github_handle,
            no_github=args.no_github,
            non_interactive=args.non_interactive,
            reset=args.reset,
        )
        return 2 if partial else 0
    except SystemExit as e:
        return int(e.code) if e.code is not None else 1
    except KeyboardInterrupt:
        print("\n[setup] cancelled.")
        return 1
    except Exception as exc:
        print(f"[setup] error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
