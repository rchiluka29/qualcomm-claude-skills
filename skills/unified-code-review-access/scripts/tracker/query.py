"""
Natural-language query layer over the unified WorkItem list.

Turns phrases like "show my pending reviews", "did my patch get merged",
"what received new comments", "show everything across all three systems" into a
deterministic filter over the classified items. No LLM call — a small, auditable
keyword intent matcher. Read-only: it only selects and prints existing data.

Intent -> selection:
  pending / needs my action / waiting for my response -> ACTION_REQUIRED
  waiting for review / blocking others                -> WAITING_FOR_REVIEW
  blocked                                             -> BLOCKED
  merged / landed / did it merge                      -> COMPLETED (merged/closed)
  new comments / changes requested                    -> items whose signals say so
  ci failed / build failed                            -> signals.ci_status == failed
  needs verification                                  -> NEEDS_VERIFICATION
  all / everything / across all systems               -> everything

Platform scoping ("my gerrit changes", "github prs", "cr status") further
filters by Platform. If no platform word appears, all enabled platforms are used.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional

from .models import Category, Platform, WorkItem

# ---- platform keywords -------------------------------------------------------
_PLATFORM_WORDS = {
    Platform.GERRIT: ("gerrit", "gerrits", "change", "changes", "patch", "patchset"),
    Platform.GITHUB: ("github", "gh", "pr", "prs", "pull request", "pull requests"),
    Platform.ORBIT_CR: ("cr", "crs", "orbit", "change request", "change requests", "bug", "bugs"),
}


@dataclass
class Intent:
    name: str
    description: str
    predicate: Callable[[WorkItem], bool]


def _is(cat: Category) -> Callable[[WorkItem], bool]:
    return lambda it: it.category == cat


# Order matters: first match wins on scan.
_INTENTS: List[Intent] = [
    Intent("ci_failed", "changes with a failed CI/verification build",
           lambda it: str(it.signals.get("ci_status", "")).lower() == "failed"),
    Intent("changes_requested", "items where a reviewer requested changes",
           lambda it: bool(it.signals.get("reviewer_requested_changes"))),
    Intent("new_comments", "items with unresolved/new review comments",
           lambda it: bool(it.signals.get("has_unresolved_comments"))),
    Intent("merged", "items that merged / closed / completed",
           _is(Category.COMPLETED)),
    Intent("blocked", "items that are blocked", _is(Category.BLOCKED)),
    Intent("needs_verification", "items whose state could not be confirmed",
           _is(Category.NEEDS_VERIFICATION)),
    Intent("waiting_for_review", "items waiting for someone else to review",
           _is(Category.WAITING_FOR_REVIEW)),
    Intent("action_required", "items that need YOUR action now",
           _is(Category.ACTION_REQUIRED)),
    Intent("all", "everything across all enabled systems", lambda it: True),
]
_INTENT_BY_NAME = {i.name: i for i in _INTENTS}

# Phrase -> intent name. Scanned in order; first hit wins.
_PHRASE_RULES = [
    (("ci", "build", "verification"), "ci_failed"),
    (("changes requested", "request changes", "requested changes", "rejected", "-1", "-2"),
     "changes_requested"),
    (("new comment", "comments", "commented", "feedback"), "new_comments"),
    (("merged", "merge", "landed", "did it merge", "was merged", "did my patch",
      "is it merged", "completed", "closed", "finished"), "merged"),
    (("blocked", "on hold", "stuck"), "blocked"),
    (("verify", "verification", "unconfirmed"), "needs_verification"),
    (("waiting for review", "waiting on review", "blocking", "awaiting others",
      "waiting for others", "pending review from"), "waiting_for_review"),
    (("pending", "my action", "needs my", "waiting for my response", "my response",
      "action required", "to review", "need to", "assigned to me", "my turn",
      "waiting for me"), "action_required"),
    (("all", "everything", "across all", "every", "overview", "summary", "status"), "all"),
]


def parse_intent(text: str) -> Intent:
    """Map free text to one intent (deterministic, first-match)."""
    t = (text or "").lower().strip()
    if not t:
        return _INTENT_BY_NAME["action_required"]
    for phrases, name in _PHRASE_RULES:
        if any(p in t for p in phrases):
            return _INTENT_BY_NAME[name]
    # Bare "my reviews" / "my prs" with no qualifier -> what needs action.
    return _INTENT_BY_NAME["action_required"]


def parse_platforms(text: str) -> Optional[List[Platform]]:
    """Return the platforms named in the text, or None for 'all platforms'."""
    t = (text or "").lower()
    hits = [p for p, words in _PLATFORM_WORDS.items() if any(w in t for w in words)]
    # "across all three systems" names no single platform -> all.
    if not hits or "all three" in t or "across all" in t or "all systems" in t:
        return None
    return hits


def run_query(text: str, items: List[WorkItem]) -> "QueryResult":
    intent = parse_intent(text)
    platforms = parse_platforms(text)
    selected = [it for it in items if intent.predicate(it)]
    if platforms is not None:
        selected = [it for it in selected if it.platform in platforms]
    # Stable, useful ordering: action-first, then most-idle, then platform/id.
    cat_rank = {Category.ACTION_REQUIRED: 0, Category.BLOCKED: 1,
                Category.NEEDS_VERIFICATION: 2, Category.WAITING_FOR_REVIEW: 3,
                Category.INFORMATION_ONLY: 4, Category.COMPLETED: 5}
    selected.sort(key=lambda it: (cat_rank.get(it.category, 9),
                                  -(it.days_since_activity or 0),
                                  it.platform.value, it.item_id))
    return QueryResult(text=text, intent=intent, platforms=platforms, items=selected)


@dataclass
class QueryResult:
    text: str
    intent: Intent
    platforms: Optional[List[Platform]]
    items: List[WorkItem]

    def render(self) -> str:
        scope = ("all systems" if self.platforms is None
                 else ", ".join(p.value for p in self.platforms))
        head = (f'query: "{self.text}"\n'
                f"intent: {self.intent.name} — {self.intent.description}\n"
                f"scope : {scope}\n"
                f"found : {len(self.items)} item(s)\n")
        if not self.items:
            return head + "\n(nothing matched)"
        lines = [head]
        for it in self.items:
            idle = (f"{it.days_since_activity}d idle"
                    if it.days_since_activity is not None else "idle ?")
            flags = []
            if str(it.signals.get("ci_status", "")).lower() == "failed":
                flags.append("CI-FAILED")
            if it.signals.get("reviewer_requested_changes"):
                flags.append("CHANGES-REQUESTED")
            if it.signals.get("approved"):
                flags.append("APPROVED")
            if it.signals.get("blocked"):
                flags.append("BLOCKED")
            flagstr = (" [" + ",".join(flags) + "]") if flags else ""
            lines.append(
                f"• [{it.platform.value}] {it.item_id}  {it.category.value}{flagstr}\n"
                f"    {it.title[:90]}\n"
                f"    {it.relationship.value} · {idle} · {it.url}")
            if it.pending_action:
                lines.append(f"    action: {it.pending_action}")
        return "\n".join(lines)
