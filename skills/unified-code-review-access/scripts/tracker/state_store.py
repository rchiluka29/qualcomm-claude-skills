"""
State store — a local JSON snapshot of the previous run.

Two jobs:
  1. Let change detection diff this run against the last.
  2. Deduplicate notifications: remember a per-item "fingerprint" of what was
     last reported, so unchanged items are not re-notified.

The store is plain JSON on local disk. It is written atomically (temp file +
rename) so an interrupted run can never corrupt it.
"""

from __future__ import annotations

import json
import os
import tempfile
from typing import Dict, Optional

from .models import WorkItem


class StateStore:
    def __init__(self, path: str):
        self.path = path
        self._data = {"items": {}, "meta": {}}

    # ---- load / save ----------------------------------------------------------

    def load(self) -> "StateStore":
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as fh:
                    self._data = json.load(fh)
            except (json.JSONDecodeError, OSError):
                # Corrupt/unreadable state must not abort the run; start fresh
                # but keep the bad file aside for inspection.
                try:
                    os.rename(self.path, self.path + ".corrupt")
                except OSError:
                    pass
                self._data = {"items": {}, "meta": {}}
        self._data.setdefault("items", {})
        self._data.setdefault("meta", {})
        return self

    def save(self, run_timestamp: str) -> None:
        self._data["meta"]["last_run"] = run_timestamp
        d = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, indent=2, sort_keys=True)
            os.replace(tmp, self.path)   # atomic on POSIX
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    # ---- accessors ------------------------------------------------------------

    @property
    def last_run(self) -> Optional[str]:
        return self._data.get("meta", {}).get("last_run")

    def previous(self) -> Dict[str, dict]:
        """key -> previously stored item dict."""
        return self._data.get("items", {})

    def get(self, key: str) -> Optional[dict]:
        return self._data["items"].get(key)

    def record(self, item: WorkItem, reported_fingerprint: str) -> None:
        d = item.to_dict()
        d["_reported_fingerprint"] = reported_fingerprint
        self._data["items"][item.key] = d

    def preserved_notes(self) -> Dict[str, str]:
        """Notes we persisted last run (fallback if Excel is missing)."""
        return {k: v.get("notes", "") for k, v in self._data["items"].items() if v.get("notes")}


def fingerprint(item: WorkItem) -> str:
    """Stable string capturing the facts that, if changed, warrant a new notice.

    Deliberately excludes volatile fields like last_checked so re-running the
    tool twice in a day does not produce duplicate notifications."""
    s = item.signals or {}
    parts = [
        item.category.value if item.category else "",
        item.raw_status,
        str(s.get("ci_status", "")),
        str(s.get("reviewer_requested_changes", "")),
        str(s.get("approved", "")),
        str(s.get("blocked", "")),
        item.last_activity or "",
    ]
    return "|".join(parts)
