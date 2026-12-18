"""
Change detection — diff this run's items against the stored snapshot.

Produces the material for the digest and decides which items are worth a new
notification (dedupe via the stored fingerprint).

Critical safety rule: an item that was active last run and is *absent* this run
is only treated as "needs verification" when its platform fetched successfully.
If the platform FAILED, absence proves nothing — the item is carried forward
unchanged and marked stale. Missing data is never read as "completed".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Set

from .models import Category, Platform, WorkItem
from .state_store import StateStore, fingerprint


@dataclass
class ChangeReport:
    new: List[WorkItem] = field(default_factory=list)
    changed: List[WorkItem] = field(default_factory=list)
    completed_since_last: List[WorkItem] = field(default_factory=list)
    needs_verification: List[WorkItem] = field(default_factory=list)
    unchanged: List[WorkItem] = field(default_factory=list)
    # Items worth a notification this run (new, changed, or newly completed).
    to_notify: List[WorkItem] = field(default_factory=list)


def detect_changes(current: List[WorkItem], store: StateStore,
                   ok_platforms: Set[Platform]) -> ChangeReport:
    report = ChangeReport()
    prev = store.previous()
    current_keys = {it.key for it in current}

    for it in current:
        fp = fingerprint(it)
        old = prev.get(it.key)
        if old is None:
            report.new.append(it)
            report.to_notify.append(it)
            continue

        old_reported = old.get("_reported_fingerprint", "")
        old_category = old.get("category")

        if it.category == Category.COMPLETED and old_category != Category.COMPLETED.value:
            report.completed_since_last.append(it)
            report.to_notify.append(it)
        elif fp != old_reported:
            report.changed.append(it)
            report.to_notify.append(it)
        else:
            report.unchanged.append(it)

    # Items we knew about but did not see this run.
    for key, old in prev.items():
        if key in current_keys:
            continue
        try:
            platform = Platform(key.split(":", 1)[0])
        except ValueError:
            continue
        old_cat = old.get("category")
        if old_cat == Category.COMPLETED.value:
            continue  # already done; fine to drop from active tracking
        if platform not in ok_platforms:
            continue  # platform failed -> absence is meaningless, carry forward elsewhere
        # Platform was healthy but the item vanished from our queries. Could be
        # merged/closed out of scope — verify, do NOT assume completed.
        revived = WorkItem.from_dict(old)
        revived.category = Category.NEEDS_VERIFICATION
        revived.pending_action = "Item no longer returned by query — verify its status"
        revived.reason = "present last run, absent this run (platform healthy)"
        report.needs_verification.append(revived)
        report.to_notify.append(revived)

    return report
