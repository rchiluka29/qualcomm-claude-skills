"""
Unified data model shared by every connector and output.

Each connector converts its platform-specific payload into ``WorkItem`` objects.
Downstream code (classifier, change detection, Excel, digest) only ever sees
``WorkItem`` — connectors are the only place that knows platform details.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, Optional


class Platform(str, Enum):
    GERRIT = "gerrit"
    GITHUB = "github"
    ORBIT_CR = "orbit_cr"


class Relationship(str, Enum):
    """How *you* relate to the item. Drives classification and avoids
    attributing other developers' work to you."""
    OWNER = "owner"          # you created / own it (Gerrit owner, PR author, CR reporter)
    ASSIGNEE = "assignee"    # assigned to you to act on (CR/task)
    REVIEWER = "reviewer"    # you are a reviewer
    MONITORING = "monitoring"  # you only watch it (cc / starred)


class Category(str, Enum):
    ACTION_REQUIRED = "ACTION_REQUIRED"
    WAITING_FOR_REVIEW = "WAITING_FOR_REVIEW"
    BLOCKED = "BLOCKED"
    INFORMATION_ONLY = "INFORMATION_ONLY"
    COMPLETED = "COMPLETED"
    NEEDS_VERIFICATION = "NEEDS_VERIFICATION"


class Priority(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


@dataclass
class WorkItem:
    """One tracked item, normalized across platforms.

    ``signals`` holds the raw, deterministic facts the classifier reads (booleans,
    counts, statuses). Keeping them explicit makes classification auditable: every
    category decision can point at the signal that caused it.
    """
    platform: Platform
    item_id: str                     # unique within the platform (e.g. gerrit number, "owner/repo#12")
    project: str                     # repository / project name
    title: str
    url: str
    relationship: Relationship
    raw_status: str = ""             # platform-native status string (OPEN, MERGED, ...)
    last_activity: Optional[str] = None   # ISO-8601 date/time of latest meaningful activity
    last_actor: str = ""             # who acted last
    latest_update: str = ""          # short human summary of the latest relevant change
    last_checked: Optional[str] = None    # ISO-8601, set by orchestrator at run time

    # Deterministic facts read by the classifier.
    signals: Dict[str, Any] = field(default_factory=dict)

    # Set by the connector: True only when the connector fully loaded the item.
    # False => data may be partial; the classifier marks it NEEDS_VERIFICATION
    # rather than ever treating it as COMPLETED.
    source_complete: bool = True

    # Filled by the classifier.
    category: Optional[Category] = None
    priority: Optional[Priority] = None
    pending_action: str = ""
    reason: str = ""                 # why this category (traceable to a signal)

    # Filled by the orchestrator from days between last_activity and now.
    days_since_activity: Optional[int] = None

    # Preserved from the existing Excel sheet across runs (never overwritten).
    notes: str = ""

    @property
    def key(self) -> str:
        """Stable identity used for dedupe, state keying and note preservation."""
        return f"{self.platform.value}:{self.item_id}"

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        # Enums -> their string values for JSON/Excel friendliness.
        d["platform"] = self.platform.value
        d["relationship"] = self.relationship.value
        d["category"] = self.category.value if self.category else None
        d["priority"] = self.priority.value if self.priority else None
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "WorkItem":
        return cls(
            platform=Platform(d["platform"]),
            item_id=d["item_id"],
            project=d.get("project", ""),
            title=d.get("title", ""),
            url=d.get("url", ""),
            relationship=Relationship(d["relationship"]),
            raw_status=d.get("raw_status", ""),
            last_activity=d.get("last_activity"),
            last_actor=d.get("last_actor", ""),
            latest_update=d.get("latest_update", ""),
            last_checked=d.get("last_checked"),
            signals=d.get("signals", {}) or {},
            source_complete=d.get("source_complete", True),
            category=Category(d["category"]) if d.get("category") else None,
            priority=Priority(d["priority"]) if d.get("priority") else None,
            pending_action=d.get("pending_action", ""),
            reason=d.get("reason", ""),
            days_since_activity=d.get("days_since_activity"),
            notes=d.get("notes", ""),
        )


# Which categories are "active" (shown on the dashboard) vs terminal.
ACTIVE_CATEGORIES = {
    Category.ACTION_REQUIRED,
    Category.WAITING_FOR_REVIEW,
    Category.BLOCKED,
    Category.INFORMATION_ONLY,
    Category.NEEDS_VERIFICATION,
}
TERMINAL_CATEGORIES = {Category.COMPLETED}
