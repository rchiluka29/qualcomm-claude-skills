"""
Deterministic identity matching.

The single most important correctness property of this tool: never attribute
another developer's work to you. Matching is therefore exact and
case-insensitive, with email local-part handling — never fuzzy/substring, which
would wrongly match "rohith" inside "rohithkumar".
"""

from __future__ import annotations

from typing import Iterable, Optional

from .config import IdentityConfig
from .models import Relationship


class IdentityMatcher:
    def __init__(self, identity: IdentityConfig):
        # Normalize once. Store full emails AND their local parts so a Gerrit
        # e.g. username "jsmith" matches an email "jsmith@example.com".
        self._tokens = set()
        for u in identity.usernames + identity.aliases:
            self._add(u)
        self._emails = set()
        for e in identity.emails:
            e = (e or "").strip().lower()
            if not e:
                continue
            self._emails.add(e)
            self._add(e)
            if "@" in e:
                self._add(e.split("@", 1)[0])   # local part as a username token

    def _add(self, v: Optional[str]) -> None:
        v = (v or "").strip().lower()
        if v:
            self._tokens.add(v)

    def matches(self, *candidates: Optional[str]) -> bool:
        """True if any candidate exactly equals one of my identities.

        A candidate may be a username, display name, or email. Emails are
        compared whole and by local part; everything else is compared whole.
        """
        for c in candidates:
            if not c:
                continue
            cl = c.strip().lower()
            if not cl:
                continue
            if cl in self._tokens or cl in self._emails:
                return True
            if "@" in cl and cl.split("@", 1)[0] in self._tokens:
                return True
        return False

    def matches_any(self, candidates: Iterable[Optional[str]]) -> bool:
        return self.matches(*list(candidates))


def classify_relationship(
    matcher: IdentityMatcher,
    *,
    owner: Optional[str] = None,
    owner_email: Optional[str] = None,
    assignees: Optional[Iterable[str]] = None,
    reviewers: Optional[Iterable[str]] = None,
    watchers: Optional[Iterable[str]] = None,
) -> Optional[Relationship]:
    """Return your strongest relationship to an item, or None if it is not yours.

    Precedence OWNER > ASSIGNEE > REVIEWER > MONITORING: if you both own and
    review something, you own it. Returning None means "skip — not mine",
    which is how we avoid tracking other developers' work.
    """
    if matcher.matches(owner, owner_email):
        return Relationship.OWNER
    if assignees and matcher.matches_any(assignees):
        return Relationship.ASSIGNEE
    if reviewers and matcher.matches_any(reviewers):
        return Relationship.REVIEWER
    if watchers and matcher.matches_any(watchers):
        return Relationship.MONITORING
    return None
