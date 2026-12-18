"""
Persistent credential helpers for ucra.

GitHub token  — stored once in ~/.config/ucra/github_token (chmod 600).
                Env var $GITHUB_TOKEN always takes priority.

Kerberos      — keytab stored in ~/.config/ucra/krb5.keytab (chmod 600).
                auto_kinit() refreshes the ticket silently before Orbit fetches.
"""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from typing import Optional

from tracker.config_dir import ensure_config_dir, config_dir

_TOKEN_FILE  = None   # resolved lazily via _token_path()
_KEYTAB_FILE = None   # resolved lazily via _keytab_path()


def _token_path() -> Path:
    return config_dir() / "github_token"


def _keytab_path() -> Path:
    return config_dir() / "krb5.keytab"


# ── GitHub token ──────────────────────────────────────────────────────────────

def get_github_token() -> str:
    """
    Return the GitHub token.
    Priority: $GITHUB_TOKEN env var → ~/.config/ucra/github_token file.
    Returns "" if neither is set.
    """
    env = os.environ.get("GITHUB_TOKEN", "")
    if env:
        return env
    p = _token_path()
    if p.exists():
        try:
            return p.read_text().strip()
        except Exception:
            pass
    return ""


def save_github_token(token: str) -> None:
    """
    Save the GitHub token to ~/.config/ucra/github_token (chmod 600).
    Also sets $GITHUB_TOKEN in the current process for the rest of this run.
    """
    ensure_config_dir()
    p = _token_path()
    p.write_text(token.strip() + "\n")
    p.chmod(0o600)
    os.environ["GITHUB_TOKEN"] = token.strip()


def github_token_present() -> bool:
    return bool(get_github_token())


# ── Kerberos keytab + auto-kinit ─────────────────────────────────────────────

def _krb_tool(name: str) -> Optional[str]:
    """Find kinit/klist in Quest/VAS or standard PATH."""
    quest = Path("/opt/quest/bin") / name
    if quest.exists():
        return str(quest)
    import shutil
    return shutil.which(name)


def keytab_exists() -> bool:
    return _keytab_path().exists()


def ticket_valid() -> bool:
    """Return True if there is a live Kerberos ticket."""
    klist = _krb_tool("klist")
    if not klist:
        return False
    try:
        return subprocess.run([klist, "-s"], capture_output=True).returncode == 0
    except Exception:
        return False


def auto_kinit(username: str = "", realm: str = "AP.QUALCOMM.COM") -> bool:
    """
    Ensure a valid Kerberos ticket exists.
    If a ticket is already valid, does nothing (returns True).
    If a keytab exists, runs kinit -k -t <keytab> silently.
    Returns True if ticket is valid after the attempt, False otherwise.
    """
    if ticket_valid():
        return True

    kinit = _krb_tool("kinit")
    keytab = _keytab_path()

    if not kinit:
        return False
    if not keytab.exists():
        return False

    principal = f"{username}@{realm}" if username else ""
    cmd = [kinit, "-k", "-t", str(keytab)]
    if principal:
        cmd.append(principal)

    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30)
        return r.returncode == 0
    except Exception:
        return False


def setup_keytab_interactive(username: str, realm: str = "AP.QUALCOMM.COM") -> bool:
    """
    Interactive keytab creation — called once during install.
    Uses ktutil or ktpass to create the keytab from the user's password.
    Returns True if keytab was created successfully.
    """
    ensure_config_dir()
    keytab = _keytab_path()
    principal = f"{username}@{realm}"

    # Try Quest/VAS ktutil first, then standard ktutil
    ktutil = _krb_tool("ktutil")
    if not ktutil:
        return False

    print(f"\nCreating Kerberos keytab for {principal}")
    print(f"This stores your Kerberos credentials securely at: {keytab}")
    print("You will need to enter your Kerberos password once.\n")

    # ktutil interactive session: add entry then write keytab
    keytab_tmp = Path(str(keytab) + ".tmp")
    try:
        # Use Python subprocess with stdin to drive ktutil
        ktutil_input = (
            f"addent -password -p {principal} -k 1 -e aes256-cts-hmac-sha1-96\n"
            f"wkt {keytab_tmp}\n"
            f"quit\n"
        )
        result = subprocess.run(
            [ktutil],
            input=ktutil_input,
            text=True,
            timeout=60,
        )
        if result.returncode == 0 and keytab_tmp.exists():
            keytab_tmp.rename(keytab)
            keytab.chmod(0o600)
            # Verify it works
            if auto_kinit(username, realm):
                print(f"  ✓ Keytab created and verified — Kerberos will refresh automatically")
                return True
            else:
                print("  ✗ Keytab created but kinit failed — check your password")
                keytab.unlink(missing_ok=True)
                return False
        else:
            print("  ✗ ktutil failed — keytab not created")
            keytab_tmp.unlink(missing_ok=True)
            return False
    except Exception as e:
        print(f"  ✗ Keytab creation failed: {e}")
        keytab_tmp.unlink(missing_ok=True)
        return False
