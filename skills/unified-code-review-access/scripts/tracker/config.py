"""
Configuration loading and validation.

Config is a single YAML file. Secrets are NEVER stored in it — tokens are read
from environment variables (or a secret manager) referenced by name. The config
only ever names an env var, so a leaked config file leaks nothing.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import yaml


class ConfigError(Exception):
    pass


@dataclass
class IdentityConfig:
    usernames: List[str] = field(default_factory=list)
    emails: List[str] = field(default_factory=list)
    aliases: List[str] = field(default_factory=list)

    def all_identities(self) -> List[str]:
        out = []
        for v in (*self.usernames, *self.emails, *self.aliases):
            v = (v or "").strip()
            if v:
                out.append(v)
        return out


@dataclass
class RulesConfig:
    idle_days_threshold: int = 5          # waiting items idle >= this nudge to ACTION_REQUIRED
    stale_data_hours: int = 48            # item not seen this long => flag for verification
    high_priority_idle_days: int = 10


@dataclass
class OutputConfig:
    mode: str = "excel"                   # excel | email | both  (v1 ships excel)
    excel_path: str = "tracker.xlsx"
    state_path: str = "state.json"
    log_path: str = "tracker.log"
    # Where RELATIVE output paths are created:
    #   "cwd"    -> the directory you run the command from (default)
    #   "config" -> next to config.yaml
    #   <path>   -> an explicit absolute directory (recommended for cron)
    base_dir: str = "cwd"


@dataclass
class Config:
    identity: IdentityConfig
    connectors: Dict[str, Dict[str, Any]]  # name -> connector-specific settings
    rules: RulesConfig
    output: OutputConfig
    raw: Dict[str, Any] = field(default_factory=dict)

    def enabled_connectors(self) -> List[str]:
        return [name for name, c in self.connectors.items()
                if (c or {}).get("enabled", False)]


def _resolve_secret(ref: Optional[str]) -> Optional[str]:
    """Config stores a *name*; the value comes from the environment.

    e.g. ``token_env: GITHUB_TOKEN`` -> os.environ["GITHUB_TOKEN"].
    Returns None (never raises) when unset, so connectors can report a clean
    "not configured" state instead of crashing the whole run.
    """
    if not ref:
        return None
    return os.environ.get(ref)


def load_config(path: str) -> Config:
    if not os.path.exists(path):
        raise ConfigError(f"config file not found: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    ident = raw.get("identity", {}) or {}
    identity = IdentityConfig(
        usernames=list(ident.get("usernames", []) or []),
        emails=list(ident.get("emails", []) or []),
        aliases=list(ident.get("aliases", []) or []),
    )
    if not identity.all_identities():
        raise ConfigError("identity: at least one username/email/alias is required")

    rules_raw = raw.get("rules", {}) or {}
    rules = RulesConfig(
        idle_days_threshold=int(rules_raw.get("idle_days_threshold", 5)),
        stale_data_hours=int(rules_raw.get("stale_data_hours", 48)),
        high_priority_idle_days=int(rules_raw.get("high_priority_idle_days", 10)),
    )

    out_raw = raw.get("output", {}) or {}
    output = OutputConfig(
        mode=str(out_raw.get("mode", "excel")).lower(),
        excel_path=out_raw.get("excel_path", "tracker.xlsx"),
        state_path=out_raw.get("state_path", "state.json"),
        log_path=out_raw.get("log_path", "tracker.log"),
        base_dir=str(out_raw.get("base_dir", "cwd")),
    )
    if output.mode not in ("excel", "email", "both"):
        raise ConfigError(f"output.mode must be excel|email|both, got {output.mode!r}")

    connectors = raw.get("connectors", {}) or {}
    if not isinstance(connectors, dict):
        raise ConfigError("connectors must be a mapping of name -> settings")

    return Config(
        identity=identity,
        connectors=connectors,
        rules=rules,
        output=output,
        raw=raw,
    )


# Exposed so connectors resolve secrets through one audited path.
resolve_secret = _resolve_secret
