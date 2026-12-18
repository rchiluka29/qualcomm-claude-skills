"""
Deterministic rule-based classifier.

Every WorkItem is assigned exactly one Category, a Priority, a pending_action
string, and a ``reason`` that cites the signal responsible. Rules are ordered;
the first matching rule wins. There are NO LLM calls here.

Design rules:
  * Terminal states (merged/abandoned/completed) are decided first.
  * Partial data is NEVER treated as completion — it becomes NEEDS_VERIFICATION.
  * "Completed" requires a positive terminal signal, not the mere absence of data.
  * Idle waiting items are escalated to ACTION_REQUIRED (a nudge), configurable.

The one place contextual interpretation *could* help — deciding whether a free
-text reviewer comment is a change request vs a question vs chatter — is isolated
in ``classify_comment_intent`` and currently a conservative heuristic. That is
the single seam where an LLM may be plugged in later without touching anything
else.
"""

from __future__ import annotations

from typing import Optional

from .config import RulesConfig
from .models import Category, Priority, Relationship, WorkItem


def classify(item: WorkItem, rules: RulesConfig) -> WorkItem:
    s = item.signals or {}
    rel = item.relationship

    # 1. Partial / untrustworthy data -> verify, never assume done.
    if not item.source_complete:
        return _set(item, Category.NEEDS_VERIFICATION, Priority.MEDIUM,
                    "Re-check: source data was incomplete this run",
                    "connector returned partial data (source_complete=False)")

    # 2. Terminal positive states.
    if s.get("merged"):
        return _set(item, Category.COMPLETED, Priority.LOW,
                    "", "merged")
    if s.get("abandoned"):
        return _set(item, Category.COMPLETED, Priority.LOW,
                    "", "abandoned")
    if s.get("completed"):   # CR reached a completed status
        return _set(item, Category.COMPLETED, Priority.LOW,
                    "", f"status={s.get('status_raw','')}")
    if s.get("closed") and not s.get("merged"):
        # Closed-not-merged PR: treat as completed but keep it visible once.
        return _set(item, Category.COMPLETED, Priority.LOW,
                    "", "closed without merge")

    # 3. Explicit blocked.
    if s.get("blocked"):
        return _set(item, Category.BLOCKED, Priority.MEDIUM,
                    "Resolve blocker before proceeding",
                    f"status={s.get('status_raw','')}")

    # 4. Hard action signals (owner-centric) — ordered by urgency.
    if rel == Relationship.OWNER:
        if s.get("ci_status") == "failed":
            return _set(item, Category.ACTION_REQUIRED, Priority.HIGH,
                        "Investigate failing CI / verification",
                        "ci_status=failed")
        if s.get("reviewer_requested_changes"):
            return _set(item, Category.ACTION_REQUIRED, Priority.HIGH,
                        "Address requested changes and upload a new patchset",
                        "reviewer requested changes (negative Code-Review)")
        if s.get("has_unresolved_comments") is True:
            return _set(item, Category.ACTION_REQUIRED, Priority.MEDIUM,
                        "Respond to / resolve open review comments",
                        "has_unresolved_comments=True")
        if s.get("approved") and not s.get("merged"):
            # Owner can act: submit if submittable, else it's genuinely waiting.
            if s.get("submittable") is False:
                return _set(item, Category.WAITING_FOR_REVIEW, Priority.MEDIUM,
                            "Approved but not yet submittable (other labels pending)",
                            "approved but submittable=False")
            return _set(item, Category.ACTION_REQUIRED, Priority.MEDIUM,
                        "Approved — submit/merge when ready",
                        "approved and not merged")

    # 5. Reviewer: your review may be pending.
    if rel == Relationship.REVIEWER:
        if s.get("i_have_reviewed") is True and not s.get("new_patchset_since_my_review"):
            return _set(item, Category.INFORMATION_ONLY, Priority.LOW,
                        "", "already reviewed; no new patchset")
        return _set(item, Category.ACTION_REQUIRED, Priority.MEDIUM,
                    "Your review is pending",
                    "you are a reviewer and no review recorded from you")

    # 6. Assignee of an open CR/task.
    if rel == Relationship.ASSIGNEE:
        item2 = _set(item, Category.ACTION_REQUIRED, Priority.MEDIUM,
                     "Assigned to you — progress this item",
                     f"assigned, status={s.get('status_raw','')}")
        return _apply_idle(item2, rules)

    # 7. Monitoring only.
    if rel == Relationship.MONITORING:
        return _set(item, Category.INFORMATION_ONLY, Priority.LOW,
                    "", "monitoring only")

    # 8. Default: you own it and it's just waiting on reviewers.
    item2 = _set(item, Category.WAITING_FOR_REVIEW, Priority.LOW,
                 "Waiting for review", "open, no action signals")
    return _apply_idle(item2, rules)


def _apply_idle(item: WorkItem, rules: RulesConfig) -> WorkItem:
    """Escalate items that have gone quiet. Idle is a real action signal
    ('no meaningful activity for several days') per the spec."""
    d = item.days_since_activity
    if d is None:
        return item
    if d >= rules.high_priority_idle_days:
        item.category = Category.ACTION_REQUIRED
        item.priority = Priority.HIGH
        item.pending_action = f"No activity for {d} days — follow up or ping reviewers"
        item.reason = f"idle {d}d >= high_priority_idle_days"
    elif d >= rules.idle_days_threshold and item.category == Category.WAITING_FOR_REVIEW:
        item.category = Category.ACTION_REQUIRED
        item.priority = Priority.MEDIUM
        item.pending_action = f"No activity for {d} days — consider a nudge"
        item.reason = f"idle {d}d >= idle_days_threshold"
    return item


def _set(item: WorkItem, category: Category, priority: Priority,
         action: str, reason: str) -> WorkItem:
    item.category = category
    item.priority = priority
    item.pending_action = action
    item.reason = reason
    return item


# ---------------------------------------------------------------------------
# The LLM seam. Pure heuristic today; swap the body for a model call later.
# Kept separate so the deterministic path above never depends on it.
# ---------------------------------------------------------------------------

_SUGGESTION_HINTS = ("nit", "suggest", "consider", "maybe we", "optional")
_STRONG_CHANGE_HINTS = ("please change", "please fix", "please update", "revert",
                        "remove this", "rename this", "do not", "don't")
_QUESTION_HINTS = ("why ", "what ", "how ", "when ", "where ", "who ",
                   "could you explain", "can you clarify")
_SOFT_CHANGE_HINTS = ("should ", "must ", "needs to", "has to")


def classify_comment_intent(comment_text: str) -> str:
    """Return one of: change_request | question | suggestion | fyi.

    Deterministic heuristic with a deliberate precedence (suggestion → strong
    change → question → soft change → fyi). It is correct on clear cases and
    *approximate* on ambiguous ones — which is exactly why this is the ONLY
    function intended to be optionally upgraded to an LLM call. The rest of the
    pipeline stays rules-only. Conservative by design: unknown → 'fyi', so we
    never invent an action item.
    """
    if not comment_text:
        return "fyi"
    t = comment_text.lower()
    if any(h in t for h in _SUGGESTION_HINTS):
        return "suggestion"
    if any(h in t for h in _STRONG_CHANGE_HINTS):
        return "change_request"
    if t.rstrip().endswith("?") or any(h in t for h in _QUESTION_HINTS):
        return "question"
    if any(h in t for h in _SOFT_CHANGE_HINTS):
        return "change_request"
    return "fyi"
