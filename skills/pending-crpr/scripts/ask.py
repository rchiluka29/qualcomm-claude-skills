"""
QGenie-powered credential collector for my-reviews.

Given a Session and the platforms the user wants, figures out what credentials
are still missing and prints a JSON "need" block that the CLI layer reads.
When running interactively this module also does the parsing of free-text
answers via qgenie_client.

Usage (programmatic, by query.py):
    from ask import compute_needs, parse_answer

Usage (standalone, for testing):
    python3 ask.py --session '{}' --platforms gerrit,github,orbit_cr
"""

from __future__ import annotations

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
from typing import Dict, List, Optional, Tuple

# Allow importing from either the my-reviews scripts dir or through sys.path
_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))

from session import Session, GerritAccount, GitHubAccount, OrbitAccount, parse_users

# Try to import qgenie_client from unified-code-review-access
_UCRA_SCRIPTS = Path(__file__).parent.parent.parent / "unified-code-review-access" / "scripts"
if _UCRA_SCRIPTS.exists():
    sys.path.insert(0, str(_UCRA_SCRIPTS))

try:
    from tracker.qgenie_client import (
        extract_username, extract_file_path, extract_github_handle, is_available,
    )
    _QGENIE_OK = True
except ImportError:
    _QGENIE_OK = False
    def extract_username(s): return None
    def extract_file_path(s): return None
    def extract_github_handle(s): return None
    def is_available(): return False


def compute_needs(session: Session, platforms: List[str]) -> Dict[str, List[str]]:
    """
    Returns a dict of platform → list of still-missing requirements.
    An empty return dict means nothing is missing.
    """
    return session.missing_for(platforms)


def _prompt_for_missing(needs: Dict[str, List[str]]) -> str:
    """Build the human-readable question Claude should ask the user."""
    lines = ["To fetch your reviews I need a few details:"]
    if "gerrit" in needs:
        lines.append("- **Gerrit**: what is your Gerrit/corp username? (SSH key path is optional)")
    if "github" in needs:
        gh_needs = needs["github"]
        if "handle" in " ".join(gh_needs):
            lines.append("- **GitHub**: what is your GitHub username?")
        if "GITHUB_TOKEN" in " ".join(gh_needs):
            lines.append("  Also make sure `GITHUB_TOKEN` is exported: `export GITHUB_TOKEN=ghp_...`")
    if "orbit_cr" in needs:
        lines.append("- **Orbit CR**: what is your corp username? (same as Kerberos login)")
    lines.append("")
    lines.append("You can answer all at once, e.g.:")
    lines.append("  'Gerrit: rchiluka, SSH key: /usr2/rchiluka/.ssh/id_ed25519,")
    lines.append("   GitHub: rchiluka29, Orbit: rchiluka'")
    return "\n".join(lines)


def parse_gerrit_answer(raw: str, session: Session, host: str = "",
                         port: int = 29418) -> bool:
    """
    Parse a free-text answer for Gerrit credentials.
    Updates session.gerrit in place.
    Returns True if at least one username was found.
    """
    # Try to extract usernames (may be comma-separated like "rchiluka, sbojja")
    # First try QGenie on the whole string
    username_raw = extract_username(raw) if _QGENIE_OK else None
    if username_raw:
        users = parse_users(username_raw)
    else:
        # Fallback: look for comma-separated words that look like usernames
        import re
        users = parse_users(raw)
        users = [u for u in users if re.match(r'^[a-zA-Z][a-zA-Z0-9_-]{1,31}$', u)]

    if not users:
        return False

    # Extract optional SSH key
    ssh_key = extract_file_path(raw) or ""

    for u in users:
        # Avoid duplicates
        if not any(a.user == u for a in session.gerrit):
            acc = GerritAccount(user=u, ssh_key=ssh_key)
            if host:
                acc.host = host
            if port:
                acc.port = port
            session.gerrit.append(acc)
    return True


def parse_github_answer(raw: str, session: Session) -> bool:
    """
    Parse a free-text answer for GitHub credentials.
    Returns True if a handle was found (token comes from env, not user input).
    """
    handle = extract_github_handle(raw) if _QGENIE_OK else None
    if not handle:
        # Fallback: look for a single word without spaces
        stripped = raw.strip()
        import re
        m = re.match(r'^[a-zA-Z0-9][a-zA-Z0-9_-]{0,38}$', stripped)
        if m:
            handle = stripped

    if not handle:
        return False

    if not any(a.handle == handle for a in session.github):
        session.github.append(GitHubAccount(handle=handle))
    return True


def parse_orbit_answer(raw: str, session: Session) -> bool:
    """
    Parse a free-text answer for Orbit credentials.
    Returns True if at least one username was found.
    """
    username_raw = extract_username(raw) if _QGENIE_OK else None
    if username_raw:
        users = parse_users(username_raw)
    else:
        import re
        users = parse_users(raw)
        users = [u for u in users if re.match(r'^[a-zA-Z][a-zA-Z0-9_-]{1,31}$', u)]

    if not users:
        return False

    for u in users:
        if not any(a.user == u for a in session.orbit):
            session.orbit.append(OrbitAccount(user=u))
    return True


def parse_combined_answer(raw: str, session: Session, needs: Dict[str, List[str]],
                           gerrit_host: str = "", gerrit_port: int = 29418) -> Dict[str, bool]:
    """
    Parse a combined answer that may address multiple platforms at once.
    Returns a dict of platform → whether the need was satisfied.
    """
    satisfied = {}

    if "gerrit" in needs:
        satisfied["gerrit"] = parse_gerrit_answer(raw, session, gerrit_host, gerrit_port)
    if "github" in needs:
        satisfied["github"] = parse_github_answer(raw, session)
    if "orbit_cr" in needs:
        # Orbit uses same username as Gerrit usually — if Gerrit was satisfied, copy
        if session.gerrit and not session.orbit:
            for acc in session.gerrit:
                session.orbit.append(OrbitAccount(user=acc.user))
            satisfied["orbit_cr"] = True
        else:
            satisfied["orbit_cr"] = parse_orbit_answer(raw, session)

    return satisfied


# ── Standalone JSON output (used by query.py --detect-only) ──────────────────

def detect_and_report() -> dict:
    """Return auto-detected state as a dict for the --detect-only flag."""
    result = {"gerrit": {}, "github": {}, "orbit_cr": {}}

    # Try Kerberos detection
    try:
        import subprocess
        r = subprocess.run(["klist", "-s"], capture_output=True)
        krb_valid = (r.returncode == 0)
        principal = ""
        if krb_valid:
            r2 = subprocess.run(["klist"], capture_output=True, text=True)
            import re
            m = re.search(r'(?:Default [Pp]rincipal|Principal):\s*(\S+@\S+)', r2.stdout)
            if m:
                principal = m.group(1)
        result["kerberos"] = {"valid": krb_valid, "principal": principal}
        if principal:
            corp = principal.split("@")[0]
            result["gerrit"]["detected_user"] = corp
            result["orbit_cr"]["detected_user"] = corp
    except Exception:
        result["kerberos"] = {"valid": False, "principal": ""}

    # Try SSH key detection
    home = Path.home()
    for key_name in ["id_ed25519", "id_ecdsa", "id_rsa"]:
        key_path = home / ".ssh" / key_name
        if key_path.exists():
            result["gerrit"]["detected_ssh_key"] = str(key_path)
            break

    # GitHub — check env var AND saved token file
    try:
        from tracker.credentials import get_github_token, keytab_exists
        result["github"]["token_present"] = bool(get_github_token())
        result["kerberos"]["keytab_exists"] = keytab_exists()
    except Exception:
        result["github"]["token_present"] = bool(os.environ.get("GITHUB_TOKEN"))

    # ucra memory — use config_dir() not Path.home() (avoids quota-limited /usr2)
    try:
        from tracker.config_dir import config_dir
        ucra_mem = config_dir() / "memory.json"
    except Exception:
        ucra_mem = Path.home() / ".config" / "ucra" / "memory.json"
    if ucra_mem.exists():
        try:
            mem = json.loads(ucra_mem.read_text())
            if mem.get("corp_username"):
                result["gerrit"].setdefault("detected_user", mem["corp_username"])
                result["orbit_cr"].setdefault("detected_user", mem["corp_username"])
            if mem.get("gerrit_ssh_key"):
                result["gerrit"].setdefault("detected_ssh_key", mem["gerrit_ssh_key"])
            if mem.get("github_handle") and mem.get("github_enabled"):
                result["github"]["detected_handle"] = mem["github_handle"]
        except Exception:
            pass

    return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--detect-only", action="store_true")
    parser.add_argument("--platforms", default="gerrit,github,orbit_cr")
    args = parser.parse_args()

    if args.detect_only:
        print(json.dumps(detect_and_report(), indent=2))
    else:
        platforms = [p.strip() for p in args.platforms.split(",")]
        session = Session()
        needs = compute_needs(session, platforms)
        print(_prompt_for_missing(needs))
