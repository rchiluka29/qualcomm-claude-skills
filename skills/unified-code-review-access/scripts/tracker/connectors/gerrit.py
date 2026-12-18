"""
Gerrit connector — read-only, via SSH ``gerrit query --format=JSON``.

Reuses the same identity as the existing gerrit-status / upload-fix skills:
  GERRIT_USER, GERRIT_SSH_KEY_FILE, GERRIT_HOST, GERRIT_PORT.

Because ``owner:self`` / ``reviewer:self`` resolve against the SSH account, the
query itself scopes results to you; the IdentityMatcher is then used only to
decide OWNER vs REVIEWER per change.

Offline/testing: set ``fixture_file`` in settings to a file of JSON lines
(one Gerrit change per line) and no SSH call is made.
"""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ..identity import IdentityMatcher
from ..models import Platform, Relationship, WorkItem
from .base import Connector, ConnectorResult

DEFAULT_QUERIES = [
    "status:open (owner:self OR reviewer:self)",
    "status:merged owner:self limit:25",
]


def _epoch_to_iso(epoch: Any) -> Optional[str]:
    try:
        return datetime.fromtimestamp(int(epoch), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


class GerritConnector(Connector):
    name = "gerrit"

    def __init__(self, settings: Dict[str, Any], matcher: IdentityMatcher):
        super().__init__(settings, matcher)
        self.host = settings.get("host") or os.environ.get("GERRIT_HOST", "")
        self.port = str(settings.get("port") or os.environ.get("GERRIT_PORT", "29418"))
        self.user = settings.get("user") or os.environ.get("GERRIT_USER", "")
        self.key_file = settings.get("ssh_key_file") or os.environ.get("GERRIT_SSH_KEY_FILE", "")
        self.queries: List[str] = settings.get("queries") or DEFAULT_QUERIES
        self.web_base = (settings.get("web_base") or f"https://{self.host.replace(':','')}").rstrip("/")
        self.fixture_file = settings.get("fixture_file")

    # ---- fetch ----------------------------------------------------------------

    def fetch(self) -> ConnectorResult:
        try:
            rows = self._load_rows()
        except Exception as exc:  # noqa: BLE001 - connector isolates its own failure
            return self._fail(str(exc))

        items: List[WorkItem] = []
        seen = set()
        for row in rows:
            if "number" not in row:
                continue
            item = self._normalize(row)
            if item is None or item.key in seen:
                continue
            seen.add(item.key)
            items.append(item)
        return ConnectorResult(name=self.name, items=items, ok=True)

    def _load_rows(self) -> List[Dict[str, Any]]:
        if self.fixture_file:
            return _parse_json_lines(open(self.fixture_file, encoding="utf-8").read())
        if not self.user:
            raise RuntimeError("GERRIT_USER not set (and no fixture_file configured)")
        rows: List[Dict[str, Any]] = []
        for q in self.queries:
            rows.extend(self._run_query(q))
        return rows

    def _run_query(self, query: str) -> List[Dict[str, Any]]:
        opts = ["-x", "-o", "StrictHostKeyChecking=accept-new",
                "-o", "ConnectTimeout=30", "-o", "BatchMode=yes"]
        if self.key_file:
            opts += ["-i", os.path.expanduser(self.key_file), "-o", "IdentitiesOnly=yes"]
        cmd = (["ssh", "-p", self.port] + opts +
               [f"{self.user}@{self.host}", "gerrit", "query", "--format=JSON",
                "--current-patch-set", "--submit-records"] + query.split())
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(f"gerrit query failed: {proc.stderr.strip()[:300]}")
        return _parse_json_lines(proc.stdout)

    # ---- normalization (pure, unit-tested) ------------------------------------

    def _normalize(self, row: Dict[str, Any]) -> Optional[WorkItem]:
        owner = row.get("owner", {}) or {}
        owner_name = owner.get("name")
        owner_email = owner.get("email")
        owner_user = owner.get("username")

        # Reviewers come from patch-set approvals' "by".
        approvals = ((row.get("currentPatchSet") or {}).get("approvals")) or []
        reviewers = []
        for ap in approvals:
            by = ap.get("by", {}) or {}
            reviewers.extend([by.get("username"), by.get("email"), by.get("name")])

        if self.matcher.matches(owner_user, owner_email, owner_name):
            relationship = Relationship.OWNER
        else:
            # The default query is scoped to `owner:self OR reviewer:self`, so any
            # returned change we do NOT own is one we are a reviewer on — even if
            # we have not voted yet (pending reviewers have no `approvals` entry).
            relationship = Relationship.REVIEWER

        signals = self._signals(row, approvals, relationship)
        if relationship == Relationship.REVIEWER:
            # Did *I* already record a vote on the current patchset?
            signals["i_have_reviewed"] = self.matcher.matches_any(reviewers)
        status = row.get("status", "")
        return WorkItem(
            platform=Platform.GERRIT,
            item_id=str(row["number"]),
            project=row.get("project", ""),
            title=row.get("subject", ""),
            url=row.get("url", f"{self.web_base}/c/+/{row['number']}"),
            relationship=relationship,
            raw_status=status,
            last_activity=_epoch_to_iso(row.get("lastUpdated")),
            last_actor=signals.get("last_actor", ""),
            latest_update=signals.get("latest_update", ""),
            signals=signals,
            source_complete=True,
        )

    @staticmethod
    def _signals(row: Dict[str, Any], approvals: List[Dict[str, Any]],
                 relationship: Relationship) -> Dict[str, Any]:
        status = row.get("status", "")
        cr_values, verified_values = [], []
        last_reviewer = ""
        for ap in approvals:
            t = ap.get("type", "")
            try:
                v = int(ap.get("value", 0))
            except (TypeError, ValueError):
                v = 0
            if t == "Code-Review":
                cr_values.append(v)
                last_reviewer = (ap.get("by", {}) or {}).get("name", last_reviewer)
            elif t == "Verified":
                verified_values.append(v)

        cr_max = max(cr_values) if cr_values else 0
        cr_min = min(cr_values) if cr_values else 0
        verified_min = min(verified_values) if verified_values else None

        # Submittability from submit records if present.
        submittable = None
        for rec in row.get("submitRecords", []) or []:
            if rec.get("status") == "OK":
                submittable = True
            elif rec.get("status") in ("NOT_READY", "REJECT"):
                submittable = False

        if verified_min is None:
            ci_status = "unknown"
        elif verified_min < 0:
            ci_status = "failed"
        else:
            ci_status = "passed"

        sig = {
            "merged": status == "MERGED",
            "abandoned": status == "ABANDONED",
            "wip": bool(row.get("wip")),
            "code_review_max": cr_max,
            "code_review_min": cr_min,
            "reviewer_requested_changes": cr_min < 0,
            "approved": cr_max >= 2,
            "ci_status": ci_status,
            "submittable": submittable,
            "last_actor": last_reviewer,
        }
        if ci_status == "failed":
            sig["latest_update"] = "Verified -1 (CI/verification failed)"
        elif sig["reviewer_requested_changes"]:
            sig["latest_update"] = "Code-Review negative (changes requested)"
        elif sig["approved"]:
            sig["latest_update"] = "Code-Review +2 (approved)"
        return sig


def _parse_json_lines(text: str) -> List[Dict[str, Any]]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("type") != "stats":
            out.append(row)
    return out
