"""
Connector contract.

A connector is read-only. It fetches items that belong to *you* (using the
IdentityMatcher) and returns normalized WorkItems plus a health status. It must
never write to the remote system (no votes, comments, merges, status changes).

The ConnectorResult carries ``ok`` and ``error`` so the orchestrator can tell
"this platform had nothing for you today" apart from "this platform failed" —
the latter must NOT cause items to be treated as completed/disappeared.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..identity import IdentityMatcher
from ..models import WorkItem


@dataclass
class ConnectorResult:
    name: str
    items: List[WorkItem] = field(default_factory=list)
    ok: bool = True
    error: Optional[str] = None       # set when the fetch failed
    note: Optional[str] = None        # e.g. "not configured", "unverified adapter"


class Connector:
    """Base class. Subclasses implement ``fetch``."""

    #: platform name used in config under ``connectors:``
    name: str = "base"

    def __init__(self, settings: Dict[str, Any], matcher: IdentityMatcher):
        self.settings = settings or {}
        self.matcher = matcher

    def fetch(self) -> ConnectorResult:  # pragma: no cover - abstract
        raise NotImplementedError

    # Convenience for subclasses: a clean failure result rather than an exception
    # bubbling up and aborting the whole daily run.
    def _fail(self, msg: str) -> ConnectorResult:
        return ConnectorResult(name=self.name, ok=False, error=msg)

    def _not_configured(self, msg: str) -> ConnectorResult:
        return ConnectorResult(name=self.name, ok=True, items=[], note=msg)


def build_connector(name: str, settings: Dict[str, Any], matcher: IdentityMatcher) -> Connector:
    """Factory. Imports lazily so a missing optional dep (e.g. requests) only
    breaks the connector that needs it, not the whole tool."""
    if name == "gerrit":
        from .gerrit import GerritConnector
        return GerritConnector(settings, matcher)
    if name == "github":
        from .github import GitHubConnector
        return GitHubConnector(settings, matcher)
    if name == "orbit_cr":
        from .orbit_cr import OrbitCRConnector
        return OrbitCRConnector(settings, matcher)
    raise ValueError(f"unknown connector: {name!r}")
