"""
Credential validation and Kerberos handling — read-only, honest, no secrets.

This module *checks* whether each platform's credentials are actually present
and usable before any connector runs. It never stores a password, token, or
keytab content; it only ever reads environment-variable names and file paths
that the config points at.

Design rules enforced here:
  * Never assume one auth method works everywhere. Each platform is probed with
    the mechanism it actually uses (Gerrit=SSH key, GitHub=API token, Orbit=
    Kerberos ticket).
  * Never pretend Kerberos works. If no valid ticket exists and no keytab is
    configured/present, we say exactly what is missing — we do not fabricate a
    "configured" state.
  * Unattended Kerberos (cron) is supported ONLY via an explicit keytab path.
    If the keytab file is absent we report the precise missing requirement
    instead of silently failing at query time.

Nothing in this module modifies a remote system. `kinit` only refreshes the
local ticket cache and only runs when a keytab is configured and the caller
opted in (allow_kinit=True).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# kinit/klist live in Quest/VAS on Qualcomm Linux hosts; fall back to PATH.
_QUEST_BIN = "/opt/quest/bin"
_KRB_REALM_DEFAULT = ""  # no built-in default; set connectors.orbit_cr.kerberos.principal


def _tool(name: str) -> Optional[str]:
    """Locate a Kerberos binary, preferring the Quest build used on these hosts."""
    cand = os.path.join(_QUEST_BIN, name)
    if os.path.exists(cand):
        return cand
    return shutil.which(name)


def _krb5ccname(explicit: str = "") -> str:
    """Resolve the ticket cache: explicit config > $KRB5CCNAME > default cache."""
    val = explicit or os.environ.get("KRB5CCNAME", "")
    if val and not val.startswith("FILE:") and ":" not in val:
        return f"FILE:{val}"
    return val  # may be "" -> klist uses the default cache


@dataclass
class AuthStatus:
    """Result of probing one platform's credentials. Purely informational."""
    platform: str
    method: str                      # ssh-key | api-token | kerberos
    configured: bool                 # credentials named/pointed-at in config/env
    valid: Optional[bool]            # True/False if we could verify; None = not checked live
    detail: str = ""                 # human-readable, SAFE (no secret material)
    remediation: str = ""            # exact next step when not valid

    def as_row(self) -> Dict[str, Any]:
        return {
            "platform": self.platform, "method": self.method,
            "configured": self.configured, "valid": self.valid,
            "detail": self.detail, "remediation": self.remediation,
        }


# --------------------------------------------------------------------- Kerberos

def kerberos_ticket_status(krb5ccname: str = "") -> Dict[str, Any]:
    """Inspect the current Kerberos ticket cache without touching the network.

    Returns {present, valid, principal, expires, cache, error}. `valid` means a
    ticket exists AND is not expired (``klist -s`` exit 0).
    """
    klist = _tool("klist")
    cache = _krb5ccname(krb5ccname)
    info: Dict[str, Any] = {"present": False, "valid": False, "principal": "",
                            "expires": "", "cache": cache or "(default)", "error": ""}
    if not klist:
        info["error"] = "klist not found (looked in /opt/quest/bin and PATH)"
        return info

    env = dict(os.environ)
    if cache:
        env["KRB5CCNAME"] = cache

    # -s: silent, exit 0 only if there is an unexpired ticket.
    silent = subprocess.run([klist, "-s"], env=env, capture_output=True)
    info["valid"] = silent.returncode == 0

    listing = subprocess.run([klist], env=env, capture_output=True, text=True)
    if listing.returncode == 0 and listing.stdout:
        info["present"] = True
        # MIT klist: "Default principal:"; Quest/VAS klist: "Principal:".
        m = re.search(r"(?:Default [Pp]rincipal|Principal):\s*(\S+)", listing.stdout)
        if m:
            info["principal"] = m.group(1)
        # Last krbtgt line carries the renew/expiry columns.
        exp = re.findall(r"\d{2}/\d{2}/\d{2,4}\s+[\d:]+\s+(\d{2}/\d{2}/\d{2,4}\s+[\d:]+)",
                         listing.stdout)
        if exp:
            info["expires"] = exp[0]
    elif not info["valid"]:
        info["error"] = (listing.stderr or listing.stdout or "no ticket cache").strip()[:200]
    return info


def refresh_with_keytab(principal: str, keytab: str, krb5ccname: str = "",
                        realm: str = _KRB_REALM_DEFAULT) -> Dict[str, Any]:
    """Obtain a ticket from a keytab for unattended (cron) runs.

    Honest-by-design: if the keytab file does not exist we return ok=False with
    the exact missing-file message — we never pretend authentication succeeded.
    Only call this when the caller has explicitly configured a keytab.
    """
    out = {"ok": False, "detail": "", "remediation": ""}
    if not keytab:
        out["detail"] = "no keytab configured"
        out["remediation"] = ("set kerberos.keytab to an absolute keytab path for "
                              "unattended auth, or run kinit interactively")
        return out
    if not os.path.exists(keytab):
        out["detail"] = f"keytab not found at {keytab}"
        out["remediation"] = (f"create the keytab (e.g. `ktutil` / IT-provided keytab) at "
                             f"{keytab}, readable only by this user (chmod 600)")
        return out
    kinit = _tool("kinit")
    if not kinit:
        out["detail"] = "kinit not found (looked in /opt/quest/bin and PATH)"
        out["remediation"] = "install Kerberos client (Quest VAS) or add kinit to PATH"
        return out
    if not principal:
        # Derive principal from the current user + realm if not given.
        principal = f"{os.environ.get('USER', '')}@{realm}"
    env = dict(os.environ)
    cache = _krb5ccname(krb5ccname)
    if cache:
        env["KRB5CCNAME"] = cache
    proc = subprocess.run([kinit, "-k", "-t", keytab, principal],
                          env=env, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        out["detail"] = f"kinit failed: {(proc.stderr or proc.stdout).strip()[:200]}"
        out["remediation"] = ("verify the keytab principal matches "
                             f"{principal!r} and the KDC is reachable")
        return out
    out["ok"] = True
    out["detail"] = f"ticket obtained for {principal}"
    return out


def ensure_kerberos(krb5ccname: str = "", keytab: str = "", principal: str = "",
                    allow_kinit: bool = False,
                    realm: str = _KRB_REALM_DEFAULT) -> AuthStatus:
    """Make a usable Kerberos ticket available, or explain exactly what is missing.

    * A valid ticket already present  -> valid=True.
    * No ticket + keytab + allow_kinit -> try kinit -k (unattended path).
    * Otherwise                        -> valid=False with precise remediation.
    """
    st = kerberos_ticket_status(krb5ccname)
    if st["valid"]:
        return AuthStatus("orbit_cr", "kerberos", configured=True, valid=True,
                          detail=f"valid ticket ({st['principal'] or 'principal unknown'}"
                                 + (f", expires {st['expires']}" if st["expires"] else "") + ")")

    # No usable ticket. Decide whether unattended refresh is actually configured.
    if keytab and allow_kinit:
        res = refresh_with_keytab(principal, keytab, krb5ccname, realm)
        if res["ok"]:
            st2 = kerberos_ticket_status(krb5ccname)
            return AuthStatus("orbit_cr", "kerberos", configured=True, valid=st2["valid"],
                              detail=res["detail"])
        return AuthStatus("orbit_cr", "kerberos", configured=bool(keytab), valid=False,
                          detail=res["detail"], remediation=res["remediation"])

    if keytab and not allow_kinit:
        exists = os.path.exists(keytab)
        return AuthStatus(
            "orbit_cr", "kerberos", configured=exists, valid=False,
            detail=("keytab configured but auto-kinit not requested"
                    if exists else f"keytab configured but missing at {keytab}"),
            remediation=("run with allow_kinit (cron wrapper does this) "
                         if exists else f"create the keytab at {keytab}"))

    # No ticket and no keytab: unattended auth is NOT configured — say so plainly.
    err = st.get("error") or "no valid ticket in cache"
    return AuthStatus(
        "orbit_cr", "kerberos", configured=False, valid=False,
        detail=f"no valid Kerberos ticket ({err})",
        remediation=("interactive: run `/opt/quest/bin/kinit` (ticket ~10h). "
                     "unattended/cron: configure kerberos.keytab (an absolute keytab "
                     "path) — none is configured, so unattended auth is NOT available."))


# ---------------------------------------------------------------- per-platform

def check_gerrit(settings: Dict[str, Any], live: bool = False) -> AuthStatus:
    """Gerrit uses SSH. Verify the user + key are resolvable; optionally probe."""
    user = settings.get("user") or os.environ.get("GERRIT_USER", "")
    host = settings.get("host") or os.environ.get("GERRIT_HOST", "")
    port = str(settings.get("port") or os.environ.get("GERRIT_PORT", "29418"))
    key = settings.get("ssh_key_file") or os.environ.get("GERRIT_SSH_KEY_FILE", "")
    key_expanded = os.path.expanduser(key) if key else ""

    if not user:
        return AuthStatus("gerrit", "ssh-key", configured=False, valid=False,
                          detail="GERRIT_USER / connectors.gerrit.user not set",
                          remediation="set connectors.gerrit.user or export GERRIT_USER")
    if key and not os.path.exists(key_expanded):
        return AuthStatus("gerrit", "ssh-key", configured=False, valid=False,
                          detail=f"ssh key not found at {key_expanded}",
                          remediation=(f"point connectors.gerrit.ssh_key_file at your real "
                                     f"private key (note: SSH uses the passwd home, not $HOME)"))
    configured = bool(user) and (not key or os.path.exists(key_expanded))
    if not live:
        return AuthStatus("gerrit", "ssh-key", configured=configured, valid=None,
                          detail=f"{user}@{host}:{port}"
                                 + (f" key={key_expanded}" if key else " key=default"))

    # Live, read-only probe: `gerrit version` over SSH.
    opts = ["-p", port, "-o", "StrictHostKeyChecking=accept-new",
            "-o", "ConnectTimeout=20", "-o", "BatchMode=yes"]
    if key_expanded:
        opts += ["-i", key_expanded, "-o", "IdentitiesOnly=yes"]
    proc = subprocess.run(["ssh"] + opts + [f"{user}@{host}", "gerrit", "version"],
                          capture_output=True, text=True, timeout=40)
    if proc.returncode == 0:
        return AuthStatus("gerrit", "ssh-key", configured=True, valid=True,
                          detail=f"{proc.stdout.strip()[:60]} as {user}@{host}")
    return AuthStatus("gerrit", "ssh-key", configured=configured, valid=False,
                      detail=f"ssh probe failed: {proc.stderr.strip()[:160]}",
                      remediation="confirm the key is authorized for this Gerrit account")


def check_github(settings: Dict[str, Any], live: bool = False) -> AuthStatus:
    """GitHub uses an API token (read-only PAT). Never read the token value here
    beyond presence; optionally call /user to confirm it authenticates."""
    token_env = settings.get("token_env", "GITHUB_TOKEN")
    api_base = (settings.get("api_base") or "https://api.github.com").rstrip("/")
    token = os.environ.get(token_env, "")
    if not token:
        return AuthStatus("github", "api-token", configured=False, valid=False,
                          detail=f"env {token_env} not set",
                          remediation=f"export {token_env}=<read-only PAT> (never store it in config)")
    if not live:
        return AuthStatus("github", "api-token", configured=True, valid=None,
                          detail=f"token present in ${token_env} ({len(token)} chars)")
    try:
        import requests
        r = requests.get(f"{api_base}/user",
                         headers={"Authorization": f"Bearer {token}",
                                  "Accept": "application/vnd.github+json"},
                         timeout=20)
        if r.status_code == 200:
            login = r.json().get("login", "?")
            return AuthStatus("github", "api-token", configured=True, valid=True,
                              detail=f"authenticated as {login}")
        return AuthStatus("github", "api-token", configured=True, valid=False,
                          detail=f"GitHub /user -> HTTP {r.status_code}",
                          remediation="token invalid/expired or lacks read scope")
    except Exception as exc:  # noqa: BLE001
        return AuthStatus("github", "api-token", configured=True, valid=False,
                          detail=f"probe error: {exc}",
                          remediation="check network/proxy to api.github.com")


def check_orbit(settings: Dict[str, Any], live: bool = False,
                allow_kinit: bool = False) -> AuthStatus:
    """Orbit CR (MODE C) uses Kerberos. Defer to ensure_kerberos for honesty."""
    mode = str(settings.get("mode", "auto")).lower()
    if mode in ("qswat",) or settings.get("fixture_file"):
        return AuthStatus("orbit_cr", "none", configured=True, valid=None,
                          detail=f"mode={mode or 'fixture'} needs no Kerberos")
    krb = settings.get("krb5ccname", "")
    kt = (settings.get("kerberos", {}) or {}).get("keytab", "") or settings.get("keytab", "")
    princ = (settings.get("kerberos", {}) or {}).get("principal", "") or settings.get("principal", "")
    st = ensure_kerberos(krb, kt, princ, allow_kinit=allow_kinit)
    return st


def check_all(connectors: Dict[str, Dict[str, Any]], live: bool = False,
              allow_kinit: bool = False) -> List[AuthStatus]:
    """Probe every enabled connector. Pure read-only (except opt-in kinit)."""
    out: List[AuthStatus] = []
    if (connectors.get("gerrit") or {}).get("enabled"):
        out.append(check_gerrit(connectors["gerrit"], live=live))
    if (connectors.get("github") or {}).get("enabled"):
        out.append(check_github(connectors["github"], live=live))
    if (connectors.get("orbit_cr") or {}).get("enabled"):
        out.append(check_orbit(connectors["orbit_cr"], live=live, allow_kinit=allow_kinit))
    return out
