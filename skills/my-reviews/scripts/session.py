"""
Per-query credential store for my-reviews.

Holds credentials supplied by the user for the current query run.
Supports multiple accounts per platform (user may have corp + personal Gerrit,
two GitHub handles, etc.).

No persistence to disk — credentials live only in this Python process.
If unified-code-review-access memory.json is present, we read it as a
convenient starting point (not required).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional
import json

# Path to unified-code-review-access memory — read-only, used as a hint
_UCRA_MEMORY = Path.home() / ".config" / "ucra" / "memory.json"


@dataclass
class GerritAccount:
    user: str
    host: str = "review-android.quicinc.com"
    port: int = 29418
    ssh_key: str = ""
    web_base: str = ""

    def __post_init__(self):
        if not self.web_base:
            self.web_base = f"https://{self.host}"


@dataclass
class GitHubAccount:
    handle: str
    token_env: str = "GITHUB_TOKEN"
    api_base: str = "https://api.github.com"

    @property
    def token(self) -> str:
        # Env var first, then saved token file
        t = os.environ.get(self.token_env, "")
        if t:
            return t
        try:
            from tracker.credentials import get_github_token
            return get_github_token()
        except Exception:
            pass
        return ""

    @property
    def token_present(self) -> bool:
        return bool(self.token)


@dataclass
class OrbitAccount:
    user: str


@dataclass
class Session:
    """Credentials for one query run. All fields are lists to support
    multiple accounts per platform."""
    gerrit: List[GerritAccount] = field(default_factory=list)
    github: List[GitHubAccount] = field(default_factory=list)
    orbit: List[OrbitAccount] = field(default_factory=list)

    def has_gerrit(self) -> bool:
        return bool(self.gerrit)

    def has_github(self) -> bool:
        return bool(self.github) and any(a.token_present for a in self.github)

    def has_orbit(self) -> bool:
        return bool(self.orbit)

    def missing_for(self, platforms: List[str]) -> dict:
        """
        Returns a dict of platform -> list of missing items.
        Empty list means nothing missing for that platform.
        """
        missing = {}
        if "gerrit" in platforms:
            if not self.gerrit:
                missing["gerrit"] = ["username"]
            else:
                for acc in self.gerrit:
                    if not acc.user:
                        missing.setdefault("gerrit", []).append("username")
        if "github" in platforms:
            if not self.github:
                missing["github"] = ["handle", "GITHUB_TOKEN (export in terminal)"]
            else:
                for acc in self.github:
                    if not acc.handle:
                        missing.setdefault("github", []).append("handle")
                    if not acc.token_present:
                        missing.setdefault("github", []).append("GITHUB_TOKEN (export in terminal)")
        if "orbit_cr" in platforms:
            if not self.orbit:
                missing["orbit_cr"] = ["username"]
        return missing

    def to_dict(self) -> dict:
        return {
            "gerrit": [{"user": a.user, "host": a.host, "port": a.port,
                        "ssh_key": a.ssh_key} for a in self.gerrit],
            "github": [{"handle": a.handle, "token_present": a.token_present}
                       for a in self.github],
            "orbit":  [{"user": a.user} for a in self.orbit],
        }


def load_from_memory() -> Session:
    """
    Bootstrap a Session from unified-code-review-access memory.json if present.
    Returns an empty Session if the file is absent or unreadable.
    """
    session = Session()
    try:
        if not _UCRA_MEMORY.exists():
            return session
        mem = json.loads(_UCRA_MEMORY.read_text(encoding="utf-8"))
        corp = mem.get("corp_username", "")
        ssh_key = mem.get("gerrit_ssh_key", "")
        if corp:
            session.gerrit.append(GerritAccount(user=corp, ssh_key=ssh_key))
            session.orbit.append(OrbitAccount(user=corp))
        gh_handle = mem.get("github_handle", "")
        if gh_handle and mem.get("github_enabled", False):
            session.github.append(GitHubAccount(handle=gh_handle))
    except Exception:
        pass
    return session


def parse_users(raw: str) -> List[str]:
    """Split a comma/space-separated string of usernames into a clean list."""
    import re
    return [u.strip() for u in re.split(r"[,\s]+", raw.strip()) if u.strip()]
