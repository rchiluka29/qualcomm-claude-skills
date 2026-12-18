"""
Digest generator — builds the plain-text (and simple HTML) summary.

Pure formatting: it takes the already-classified items and the change report and
produces text. It decides nothing. It is used by the email sender in v2 and is
also printed to stdout so you get the same summary on an on-demand run today.

"Only meaningful updates" is enforced upstream (change_detection.to_notify); an
empty digest body is returned when nothing changed, so the emailer can skip send.
"""

from __future__ import annotations

from typing import List, Tuple

from ..change_detection import ChangeReport
from ..models import Category, WorkItem


def build_digest(report: ChangeReport, run_ts: str) -> Tuple[str, str, bool]:
    """Return (subject, body_text, has_meaningful_content)."""
    action = [i for i in report.to_notify if i.category == Category.ACTION_REQUIRED]
    waiting = [i for i in (report.new + report.changed)
               if i.category == Category.WAITING_FOR_REVIEW]
    blocked = [i for i in report.to_notify if i.category == Category.BLOCKED]
    # Verification = items that vanished while healthy (report.needs_verification)
    # PLUS items the classifier flagged (e.g. partial connector data). Dedupe by key.
    verify = list(report.needs_verification)
    seen = {i.key for i in verify}
    for i in report.to_notify:
        if i.category == Category.NEEDS_VERIFICATION and i.key not in seen:
            verify.append(i)
            seen.add(i.key)
    completed = report.completed_since_last

    has_content = bool(report.to_notify)
    subject = f"Daily Engineering Task Tracker — {len(action)} action, {len(waiting)} waiting"

    lines: List[str] = []
    lines.append(f"Daily Engineering Task Tracker  ({run_ts})")
    lines.append("=" * 60)
    lines.append("")
    lines.append(f"Action Required : {len(action)}")
    lines.append(f"Waiting for Review : {len(waiting)}")
    lines.append(f"Blocked : {len(blocked)}")
    lines.append(f"Needs Verification : {len(verify)}")
    lines.append(f"Completed Since Last Report : {len(completed)}")
    lines.append("")

    _section(lines, "ACTION REQUIRED", action, show_action=True)
    _section(lines, "BLOCKED", blocked, show_action=True)
    _section(lines, "NEEDS VERIFICATION", verify, show_action=True)
    _section(lines, "WAITING FOR REVIEW (new/updated)", waiting, show_action=False)
    _section(lines, "RECENTLY COMPLETED", completed, show_action=False)

    if not has_content:
        lines.append("No meaningful changes since the last report.")
    return subject, "\n".join(lines), has_content


def _section(lines: List[str], title: str, items: List[WorkItem],
             show_action: bool) -> None:
    if not items:
        return
    lines.append(title)
    lines.append("-" * len(title))
    for n, it in enumerate(items, start=1):
        tag = f"{it.platform.value.upper()} {it.item_id}"
        lines.append(f"{n}. {tag} — {it.title}")
        if it.reason:
            lines.append(f"   Why: {it.reason}")
        if show_action and it.pending_action:
            lines.append(f"   Action: {it.pending_action}")
        if it.url:
            lines.append(f"   Link: {it.url}")
        lines.append("")


def history_rows_from_report(report: ChangeReport, run_ts: str) -> List[dict]:
    """Rows appended to the Activity History sheet (audit log)."""
    rows = []
    def add(it: WorkItem, change: str):
        rows.append({"when": run_ts, "platform": it.platform.value, "id": it.item_id,
                     "title": it.title, "change": change,
                     "category": it.category.value if it.category else "", "url": it.url})
    for it in report.new:
        add(it, "new")
    for it in report.changed:
        add(it, "updated")
    for it in report.completed_since_last:
        add(it, "completed")
    for it in report.needs_verification:
        add(it, "needs-verification")
    return rows
