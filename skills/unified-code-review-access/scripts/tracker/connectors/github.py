"""
GitHub connector — read-only, via the REST API.

Scopes to you with the search API (``author:@me`` / ``review-requested:@me`` /
``assignee:@me``), then optionally fetches per-PR detail (reviews + CI status)
to populate signals. Token is read from the env var named by ``token_env``.

If detail can't be fetched (rate limit, permissions), the item is still tracked
but marked ``source_complete=False`` so the classifier flags it for verification
instead of guessing.

Offline/testing: set ``fixture_file`` to a JSON file of the form
  {"items": [{"relationship": "owner", "search": {...}, "detail": {...}}]}
and no network call is made.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Tuple

from ..identity import IdentityMatcher
from ..models import Platform, Relationship, WorkItem
from .base import Connector, ConnectorResult

# query fragment -> relationship it implies
DEFAULT_QUERIES = [
    ("is:pr author:@me is:open", Relationship.OWNER),
    ("is:pr review-requested:@me is:open", Relationship.REVIEWER),
    ("is:pr assignee:@me is:open", Relationship.ASSIGNEE),
    ("is:pr author:@me is:merged", Relationship.OWNER),
]


class GitHubConnector(Connector):
    name = "github"

    def __init__(self, settings: Dict[str, Any], matcher: IdentityMatcher):
        super().__init__(settings, matcher)
        self.api_base = (settings.get("api_base") or "https://api.github.com").rstrip("/")
        self.token_env = settings.get("token_env", "GITHUB_TOKEN")
        self.token = os.environ.get(self.token_env, "")
        self.fetch_details = settings.get("fetch_details", True)
        self.max_items = int(settings.get("max_items", 50))
        self.completed_lookback_days = int(settings.get("completed_lookback_days", 7))
        self.fixture_file = settings.get("fixture_file")

    # ---- fetch ----------------------------------------------------------------

    def fetch(self) -> ConnectorResult:
        if self.fixture_file:
            try:
                triples = self._load_fixture()
            except Exception as exc:  # noqa: BLE001
                return self._fail(f"fixture load failed: {exc}")
        else:
            if not self.token:
                return self._not_configured(
                    f"GitHub token env {self.token_env!r} not set — skipped")
            try:
                triples = self._load_from_api()
            except Exception as exc:  # noqa: BLE001
                return self._fail(str(exc))

        items, seen = [], set()
        for search_obj, detail, relationship in triples:
            item = self._normalize(search_obj, detail, relationship)
            if item is None or item.key in seen:
                continue
            seen.add(item.key)
            items.append(item)
        return ConnectorResult(name=self.name, items=items, ok=True)

    def _load_fixture(self) -> List[Tuple[dict, Optional[dict], Relationship]]:
        data = json.load(open(self.fixture_file, encoding="utf-8"))
        out = []
        for row in data.get("items", []):
            out.append((row.get("search", {}),
                        row.get("detail"),
                        Relationship(row["relationship"])))
        return out

    def _load_from_api(self) -> List[Tuple[dict, Optional[dict], Relationship]]:
        import requests  # local import: only GitHub needs it

        session = requests.Session()
        session.headers.update({
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

        def get(url, **params):
            r = session.get(url, params=params, timeout=30)
            if r.status_code == 403 and "rate limit" in r.text.lower():
                raise RuntimeError("GitHub rate limit exceeded")
            r.raise_for_status()
            return r.json()

        triples: List[Tuple[dict, Optional[dict], Relationship]] = []
        seen = set()
        for q, relationship in DEFAULT_QUERIES:
            data = get(f"{self.api_base}/search/issues", q=q, per_page=min(self.max_items, 100))
            for obj in data.get("items", []):
                key = obj.get("id")
                if key in seen:
                    continue
                seen.add(key)
                detail = None
                if self.fetch_details:
                    detail = self._fetch_detail(get, obj)
                triples.append((obj, detail, relationship))
        return triples

    def _fetch_detail(self, get, search_obj: dict) -> Optional[dict]:
        """Best-effort PR detail: PR object + reviews + combined CI status.
        Returns None on any failure so the item is flagged for verification."""
        try:
            owner_repo = _owner_repo(search_obj)
            number = search_obj.get("number")
            if not owner_repo or number is None:
                return None
            pr = get(f"{self.api_base}/repos/{owner_repo}/pulls/{number}")
            reviews = get(f"{self.api_base}/repos/{owner_repo}/pulls/{number}/reviews",
                          per_page=100)
            ci = None
            sha = (pr.get("head") or {}).get("sha")
            if sha:
                ci = get(f"{self.api_base}/repos/{owner_repo}/commits/{sha}/status")
            return {"pr": pr, "reviews": reviews, "ci": ci}
        except Exception:  # noqa: BLE001 - degrade, don't crash
            return None

    # ---- normalization (pure, unit-tested) ------------------------------------

    def _normalize(self, search_obj: dict, detail: Optional[dict],
                   relationship: Relationship) -> Optional[WorkItem]:
        owner_repo = _owner_repo(search_obj) or search_obj.get("repository_url", "").split("/repos/")[-1]
        number = search_obj.get("number")
        if number is None:
            return None
        author = (search_obj.get("user") or {}).get("login")

        # Defend against mis-scoped results: an OWNER item must actually be
        # authored by us.
        if relationship == Relationship.OWNER and author and not self.matcher.matches(author):
            return None

        signals, source_complete = self._signals(search_obj, detail)
        return WorkItem(
            platform=Platform.GITHUB,
            item_id=f"{owner_repo}#{number}",
            project=owner_repo,
            title=search_obj.get("title", ""),
            url=search_obj.get("html_url", ""),
            relationship=relationship,
            raw_status=search_obj.get("state", ""),
            last_activity=search_obj.get("updated_at"),
            last_actor=signals.get("last_actor", ""),
            latest_update=signals.get("latest_update", ""),
            signals=signals,
            source_complete=source_complete,
        )

    @staticmethod
    def _signals(search_obj: dict, detail: Optional[dict]) -> Tuple[Dict[str, Any], bool]:
        state = search_obj.get("state", "")
        sig: Dict[str, Any] = {
            "merged": False,
            "closed": state == "closed",
            "approved": False,
            "reviewer_requested_changes": False,
            "ci_status": "unknown",
            "mergeable": None,
            "last_actor": "",
            "has_unresolved_comments": None,
        }
        if detail is None:
            # No detail => we cannot assert completion/CI. Flag for verification.
            return sig, False

        pr = detail.get("pr") or {}
        sig["merged"] = bool(pr.get("merged_at")) or bool(pr.get("merged"))
        sig["mergeable"] = pr.get("mergeable")

        # Latest review state per reviewer wins.
        latest_by_user: Dict[str, str] = {}
        last_reviewer = ""
        for rv in detail.get("reviews") or []:
            user = (rv.get("user") or {}).get("login", "")
            st = rv.get("state", "")
            if st in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                latest_by_user[user] = st
                last_reviewer = user
        states = set(latest_by_user.values())
        sig["reviewer_requested_changes"] = "CHANGES_REQUESTED" in states
        sig["approved"] = "APPROVED" in states and "CHANGES_REQUESTED" not in states
        sig["last_actor"] = last_reviewer

        ci = detail.get("ci") or {}
        ci_state = ci.get("state")  # success | failure | pending | error
        if ci_state == "success":
            sig["ci_status"] = "passed"
        elif ci_state in ("failure", "error"):
            sig["ci_status"] = "failed"
        elif ci_state == "pending":
            sig["ci_status"] = "pending"

        if sig["ci_status"] == "failed":
            sig["latest_update"] = "CI checks failed"
        elif sig["reviewer_requested_changes"]:
            sig["latest_update"] = "Reviewer requested changes"
        elif sig["approved"] and not sig["merged"]:
            sig["latest_update"] = "Approved, not yet merged"
        return sig, True


def _owner_repo(search_obj: dict) -> Optional[str]:
    """Extract 'owner/repo' from a search issue object's repository_url."""
    url = search_obj.get("repository_url", "")
    if "/repos/" in url:
        return url.split("/repos/", 1)[1]
    return None
