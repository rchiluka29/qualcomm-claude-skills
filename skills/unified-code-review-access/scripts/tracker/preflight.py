"""
Preflight: environment compatibility + per-platform credential matrix.

Run this before trusting a full tracker run (and the cron wrapper runs it too).
Everything here is read-only; the only state it may change is the local Kerberos
ticket cache, and only when ``allow_kinit=True`` and a keytab is configured.

The matrix it produces answers, per platform:
  auth method · read access · write access · unattended execution · validation status

Honesty rules:
  * A platform whose credentials cannot be verified is reported BLOCKED, never PASSED.
  * write access is "none (read-only by design)" for every platform — this tool
    never votes/comments/merges/abandons/edits. That is a design guarantee, not a
    capability we are withholding.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Any, Dict, List

from . import auth
from .config import Config

# What the skill is *capable* of per platform, independent of this host's creds.
_WRITE = "none (read-only by design)"
_CAPABILITY = {
    "gerrit":   {"auth": "ssh-key",   "unattended": "yes (SSH key, no ticket expiry)"},
    "github":   {"auth": "api-token", "unattended": "yes (PAT in env)"},
    "orbit_cr": {"auth": "kerberos",  "unattended": "only via keytab (ticket expires ~10h)"},
}


def environment_report() -> Dict[str, Any]:
    """Facts about THIS host — tested, not assumed (requirement #9)."""
    def ver(cmd: List[str]) -> str:
        exe = shutil.which(cmd[0]) or (os.path.join(auth._QUEST_BIN, cmd[0])
                                       if os.path.exists(os.path.join(auth._QUEST_BIN, cmd[0]))
                                       else None)
        if not exe:
            return "MISSING"
        try:
            p = subprocess.run([exe] + cmd[1:], capture_output=True, text=True, timeout=15)
            return (p.stdout or p.stderr).strip().splitlines()[0][:80] if (p.stdout or p.stderr) else "present"
        except Exception:  # noqa: BLE001
            return "present"

    curl_gss = "no"
    curl = shutil.which("curl")
    if curl:
        try:
            feats = subprocess.run([curl, "-V"], capture_output=True, text=True, timeout=10).stdout
            curl_gss = "yes" if ("GSS-API" in feats or "SPNEGO" in feats) else "no"
        except Exception:  # noqa: BLE001
            pass

    return {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "ssh": "present" if shutil.which("ssh") else "MISSING",
        "git": ver(["git", "--version"]),
        "gh_cli": "present" if shutil.which("gh") else "absent (REST API used instead)",
        "curl": "present" if curl else "MISSING",
        "curl_kerberos": curl_gss,
        "kinit": "present" if auth._tool("kinit") else "MISSING",
        "klist": "present" if auth._tool("klist") else "MISSING",
        "cron": "present" if (shutil.which("crontab") or shutil.which("cron")) else "absent",
        "requests": _module_ok("requests"),
        "yaml": _module_ok("yaml"),
        "openpyxl": _module_ok("openpyxl"),
    }


def _module_ok(name: str) -> str:
    try:
        __import__(name)
        return "present"
    except Exception:  # noqa: BLE001
        return "MISSING"


def _validation_status(st: auth.AuthStatus) -> str:
    if st.valid is True:
        return "PASSED"
    if st.valid is False:
        return "BLOCKED"
    return "CONFIGURED (not probed)" if st.configured else "BLOCKED"


def compatibility_matrix(cfg: Config, live: bool = False,
                         allow_kinit: bool = False) -> List[Dict[str, Any]]:
    """One row per enabled platform for the final deliverable's matrix."""
    statuses = auth.check_all(cfg.connectors, live=live, allow_kinit=allow_kinit)
    rows: List[Dict[str, Any]] = []
    for st in statuses:
        cap = _CAPABILITY.get(st.platform, {})
        rows.append({
            "platform": st.platform,
            "auth_method": st.method,
            "read_access": "yes" if st.valid in (True, None) else "BLOCKED",
            "write_access": _WRITE,
            "unattended_execution": cap.get("unattended", "unknown"),
            "validation_status": _validation_status(st),
            "detail": st.detail,
            "remediation": st.remediation,
        })
    return rows


def format_matrix(rows: List[Dict[str, Any]]) -> str:
    """Render the matrix as a fixed-width table for logs / stdout."""
    if not rows:
        return "(no connectors enabled)"
    cols = [("platform", 9), ("auth_method", 10), ("read_access", 11),
            ("write_access", 26), ("unattended_execution", 36), ("validation_status", 24)]
    head = "  ".join(h.replace("_", " ").title().ljust(w) for h, w in cols)
    line = "  ".join("-" * w for _, w in cols)
    body = []
    for r in rows:
        body.append("  ".join(str(r.get(h, "")).ljust(w)[:w] for h, w in cols))
        if r.get("detail") or r.get("remediation"):
            note = r.get("detail", "")
            if r.get("remediation"):
                note += f"  -> {r['remediation']}"
            body.append("    " + note[:150])
    return "\n".join([head, line] + body)


def run_preflight(cfg: Config, live: bool = False, allow_kinit: bool = False) -> Dict[str, Any]:
    """Full preflight bundle: environment + matrix + a go/no-go per platform."""
    env = environment_report()
    matrix = compatibility_matrix(cfg, live=live, allow_kinit=allow_kinit)
    blocked = [r["platform"] for r in matrix if r["validation_status"] == "BLOCKED"]
    return {"environment": env, "matrix": matrix, "blocked": blocked,
            "all_ready": not blocked}
