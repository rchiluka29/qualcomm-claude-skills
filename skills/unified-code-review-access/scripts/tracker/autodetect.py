"""
Auto-detection of per-user credentials on Qualcomm Linux.

Builds a fully usable Config object without any YAML file by:
  1. Running klist  -> corp username, Kerberos realm, ticket validity
  2. Searching passwd home + $HOME for SSH keys authorized on Gerrit
  3. Reading ~/.config/ucra/memory.json for previously answered questions
     (GitHub handle — the one thing that cannot be auto-detected)
  4. Checking $GITHUB_TOKEN (or the name stored in memory)

Memory file (~/.config/ucra/memory.json) schema:
  {
    "github_handle":    "jsmith-gh",   # optional; asked once
    "github_token_env": "GITHUB_TOKEN", # always
    "gerrit_enabled":   true,
    "github_enabled":   true,
    "orbit_enabled":    true,
    "setup_complete":   true
  }

This module never writes the memory file — setup.py does that.
It never touches a remote system (klist is local-only).
"""

from __future__ import annotations

import json
import os
import pwd
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from tracker.config_dir import config_dir

# ── Qualcomm-specific defaults (this IS a Qualcomm team skill) ────────────────
GERRIT_HOST_DEFAULT  = "review-android.quicinc.com"
GERRIT_PORT_DEFAULT  = 29418
GERRIT_WEB_DEFAULT   = "https://review-android.quicinc.com"
KRB_REALM_DEFAULT    = "AP.QUALCOMM.COM"
QUEST_BIN            = "/opt/quest/bin"
MEMORY_PATH          = config_dir() / "memory.json"

# SSH key filenames to try, in order of preference.
_SSH_KEY_NAMES = ["id_ed25519", "id_ecdsa", "id_rsa"]


# ── helpers ───────────────────────────────────────────────────────────────────

def _krb_tool(name: str) -> Optional[str]:
    cand = os.path.join(QUEST_BIN, name)
    if os.path.exists(cand):
        return cand
    return shutil.which(name)


def _passwd_home(username: str) -> str:
    """Return the passwd home dir for username, never $HOME."""
    try:
        return pwd.getpwnam(username).pw_dir
    except (KeyError, TypeError):
        return ""


def _current_login() -> str:
    """Best-effort login name that doesn't depend on $HOME or $USER."""
    # Try in order: who am i, logname, os.getlogin, $USER
    for cmd in (["logname"], ["whoami"]):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if out.returncode == 0:
                name = out.stdout.strip()
                if name:
                    return name
        except Exception:
            pass
    try:
        return os.getlogin()
    except Exception:
        pass
    return os.environ.get("USER", "")


# ── Kerberos detection ────────────────────────────────────────────────────────

def detect_kerberos() -> Dict[str, Any]:
    """
    Returns:
      present  — klist ran and found a cache
      valid    — ticket is not expired (klist -s exit 0)
      username — corp username extracted from principal
      realm    — Kerberos realm extracted from principal
      principal — full principal string
      kinit    — path to kinit binary (or "")
      klist    — path to klist binary (or "")
      error    — error string if something went wrong
    """
    result: Dict[str, Any] = {
        "present": False, "valid": False,
        "username": "", "realm": "", "principal": "",
        "kinit": _krb_tool("kinit") or "",
        "klist": _krb_tool("klist") or "",
        "error": "",
    }
    klist_bin = result["klist"]
    if not klist_bin:
        result["error"] = "klist not found (looked in /opt/quest/bin and $PATH)"
        return result

    # -s: silent, exit 0 iff unexpired ticket
    silent = subprocess.run([klist_bin, "-s"], capture_output=True, timeout=10)
    result["valid"] = (silent.returncode == 0)

    listing = subprocess.run([klist_bin], capture_output=True, text=True, timeout=10)
    if listing.returncode == 0 and listing.stdout:
        result["present"] = True
        # MIT: "Default principal: foo@REALM"
        # Quest/VAS: "Principal: foo@REALM"
        m = re.search(r"(?:Default [Pp]rincipal|Principal):\s*(\S+@\S+)", listing.stdout)
        if m:
            principal = m.group(1)
            result["principal"] = principal
            if "@" in principal:
                user, realm = principal.split("@", 1)
                result["username"] = user
                result["realm"] = realm

    return result


# ── SSH key detection ─────────────────────────────────────────────────────────

def detect_ssh_key(username: str) -> Tuple[str, str]:
    """
    Returns (key_path, source_note).
    Tries passwd home first (the home SSH uses), then $HOME, then $HOME/.ssh.
    Returns ("", "") if nothing found.
    """
    candidates: List[str] = []
    passwd_home = _passwd_home(username)

    # Passwd home takes priority — it's where SSH actually authenticates from.
    if passwd_home and passwd_home != str(Path.home()):
        for name in _SSH_KEY_NAMES:
            candidates.append((os.path.join(passwd_home, ".ssh", name),
                                f"passwd home {passwd_home}/.ssh/"))
    # $HOME
    for name in _SSH_KEY_NAMES:
        candidates.append((os.path.join(Path.home(), ".ssh", name),
                           f"$HOME/.ssh/"))

    for path, source in candidates:
        if os.path.exists(path):
            return path, source
    return "", ""


# ── GitHub detection ──────────────────────────────────────────────────────────

def detect_github(memory: Dict[str, Any]) -> Dict[str, Any]:
    """Check whether GitHub is usable from env + memory (no network call)."""
    token_env = memory.get("github_token_env", "GITHUB_TOKEN")
    token_present = bool(os.environ.get(token_env, ""))
    return {
        "token_env":     token_env,
        "token_present": token_present,
        "handle":        memory.get("github_handle", ""),
        "enabled":       memory.get("github_enabled", True),
    }


# ── Memory file ───────────────────────────────────────────────────────────────

def load_memory() -> Dict[str, Any]:
    """Read ~/.config/ucra/memory.json. Returns {} if absent or unreadable."""
    try:
        if MEMORY_PATH.exists():
            return json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def is_setup_complete(memory: Dict[str, Any]) -> bool:
    return bool(memory.get("setup_complete"))


# ── Full auto-detect ──────────────────────────────────────────────────────────

def detect_all() -> Dict[str, Any]:
    """
    Run all detections and return a single dict Claude and setup.py can use.
    Safe to call repeatedly — no side-effects.
    """
    memory = load_memory()
    krb = detect_kerberos()

    # Username: Kerberos principal > logname > $USER
    username = krb.get("username") or memory.get("corp_username") or _current_login()
    realm    = krb.get("realm") or memory.get("krb_realm") or KRB_REALM_DEFAULT

    ssh_key, ssh_source = detect_ssh_key(username) if username else ("", "")
    # Memory may hold a user-confirmed SSH key path that overrides auto-detection.
    if memory.get("gerrit_ssh_key"):
        ssh_key = memory["gerrit_ssh_key"]
        ssh_source = "saved in memory"
    github = detect_github(memory)

    return {
        "setup_complete":  is_setup_complete(memory),
        "corp_username":   username,
        "krb_realm":       realm,
        "kerberos":        krb,
        "gerrit": {
            "host":        GERRIT_HOST_DEFAULT,
            "port":        GERRIT_PORT_DEFAULT,
            "web_base":    GERRIT_WEB_DEFAULT,
            "user":        username,
            "ssh_key":     ssh_key,
            "ssh_source":  ssh_source,
            "enabled":     memory.get("gerrit_enabled", True),
        },
        "github":          github,
        "orbit": {
            "enabled":         memory.get("orbit_enabled", True),
            "ticket_valid":    krb.get("valid", False),
            "assignee":        [username] if username else [],
        },
        "memory_path":     str(MEMORY_PATH),
        "memory":          memory,
    }


# ── Build a Config from detected state ───────────────────────────────────────

def build_config_from_detected(state: Dict[str, Any]) -> "Config":  # noqa: F821
    """
    Build a tracker.config.Config entirely from auto-detected state.
    Imported lazily to avoid a circular import with config.py.
    """
    from tracker.config import Config, IdentityConfig, RulesConfig, OutputConfig

    username = state["corp_username"]
    g = state["gerrit"]
    gh = state["github"]
    orb = state["orbit"]

    usernames = [username] if username else []
    if gh.get("handle") and gh["handle"] not in usernames:
        usernames.append(gh["handle"])

    identity = IdentityConfig(usernames=usernames, emails=[], aliases=[])

    connectors: Dict[str, Any] = {}

    if g.get("enabled") and username:
        connectors["gerrit"] = {
            "enabled":      True,
            "host":         g["host"],
            "port":         g["port"],
            "user":         g["user"],
            "ssh_key_file": g["ssh_key"],
            "web_base":     g["web_base"],
            "queries": [
                "status:open (owner:self OR reviewer:self)",
                "status:merged owner:self limit:25",
            ],
        }

    if gh.get("enabled") and gh.get("token_present"):
        connectors["github"] = {
            "enabled":               True,
            "api_base":              "https://api.github.com",
            "token_env":             gh["token_env"],
            "fetch_details":         True,
            "max_items":             50,
            "completed_lookback_days": 7,
        }

    if orb.get("enabled") and orb.get("ticket_valid"):
        connectors["orbit_cr"] = {
            "enabled":            True,
            "mode":               "orbit_query",
            "assignee_usernames": orb["assignee"],
        }

    return Config(
        identity=identity,
        connectors=connectors,
        rules=RulesConfig(),
        output=OutputConfig(base_dir="cwd"),
        raw={},
    )
