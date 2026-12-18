"""
Conversational output formatter for my-reviews.

Takes raw work items from fetch.py and renders them in human-readable plain
English, grouped by platform. Output goes to stdout.

No LLM calls here — the presentation logic is deterministic.
Claude is responsible for further conversational framing; this module
just produces the structured text block.
"""

from __future__ import annotations

from typing import Dict, List, Optional
from datetime import datetime, timezone


# Category labels (short, human-friendly)
_CATEGORY_LABEL: Dict[str, str] = {
    "ACTION_REQUIRED":    "ACTION REQUIRED",
    "WAITING_FOR_REVIEW": "WAITING FOR REVIEW",
    "BLOCKED":            "BLOCKED",
    "INFORMATION_ONLY":   "INFO",
    "COMPLETED":          "COMPLETED",
    "NEEDS_VERIFICATION": "NEEDS VERIFICATION",
}

_PLATFORM_LABEL: Dict[str, str] = {
    "gerrit":   "Gerrit",
    "github":   "GitHub",
    "orbit_cr": "Orbit CR",
}

_PRIORITY_EMOJI: Dict[str, str] = {
    "P1": "🔴",
    "P2": "🟠",
    "P3": "🟡",
    "P4": "⚪",
}


def _age_label(item: dict) -> str:
    days = item.get("days_since_activity")
    if days is None:
        return ""
    if days == 0:
        return "today"
    if days == 1:
        return "1 day ago"
    return f"{days} days ago"


def _item_line(item: dict) -> str:
    cat = item.get("category", "")
    label = _CATEGORY_LABEL.get(cat, cat)
    item_id = item.get("item_id", "")
    title = item.get("title", "(no title)")
    url = item.get("url", "")
    age = _age_label(item)
    priority = item.get("signals", {}).get("priority", "") if isinstance(item.get("signals"), dict) else ""
    prio_emoji = _PRIORITY_EMOJI.get(priority, "")
    pending = item.get("pending_action", "")

    parts = []
    if item_id:
        parts.append(f"#{item_id}" if not str(item_id).startswith("#") else str(item_id))
    if title:
        parts.append(f'"{title}"')
    if prio_emoji:
        parts.append(prio_emoji)
    if age:
        parts.append(age)
    if pending and cat == "ACTION_REQUIRED":
        parts.append(f"· {pending}")
    if url:
        parts.append(f"· {url}")

    return f"  - [{label}] " + " — ".join(parts[:3]) + (" " + " ".join(parts[3:]) if len(parts) > 3 else "")


def _blocked_line(item: dict) -> str:
    user = item.get("fetched_for", "")
    reason = item.get("pending_action", item.get("title", "unknown error"))
    return f"  BLOCKED ({user}): {reason}"


def render(items: List[dict], platforms: Optional[List[str]] = None) -> str:
    """
    Render work items into a human-readable string.

    Args:
        items: list of work item dicts from fetch.py
        platforms: optional ordered list to control section order

    Returns:
        Multi-line string ready to print to stdout or return to Claude.
    """
    if not platforms:
        platforms = list(dict.fromkeys(i.get("platform", "") for i in items))

    # Group by platform
    grouped: Dict[str, List[dict]] = {p: [] for p in platforms}
    for item in items:
        plat = item.get("platform", "")
        if plat in grouped:
            grouped[plat].append(item)

    sections: List[str] = []

    for plat in platforms:
        plat_items = grouped.get(plat, [])
        plat_label = _PLATFORM_LABEL.get(plat, plat)

        errors = [i for i in plat_items if i.get("_is_error")]
        good = [i for i in plat_items if not i.get("_is_error")]

        if not plat_items:
            sections.append(f"**{plat_label}**: no items found")
            continue

        # Sort: ACTION_REQUIRED first, then WAITING, then others
        def sort_key(it):
            order = {"ACTION_REQUIRED": 0, "WAITING_FOR_REVIEW": 1,
                     "BLOCKED": 2, "NEEDS_VERIFICATION": 3,
                     "INFORMATION_ONLY": 4, "COMPLETED": 5}
            return order.get(it.get("category", ""), 9)

        good.sort(key=sort_key)

        lines = [f"**{plat_label}** ({len(good)} item{'s' if len(good) != 1 else ''})"]
        for item in good:
            lines.append(_item_line(item))
        for err in errors:
            lines.append(_blocked_line(err))

        sections.append("\n".join(lines))

    if not sections:
        return "No items found across the requested platforms."

    return "\n\n".join(sections)


def render_summary(items: List[dict]) -> str:
    """One-line summary: 'X items across Y platforms (Z action required)'."""
    total = sum(1 for i in items if not i.get("_is_error"))
    action = sum(1 for i in items if i.get("category") == "ACTION_REQUIRED")
    platforms = list(dict.fromkeys(
        _PLATFORM_LABEL.get(i.get("platform", ""), i.get("platform", ""))
        for i in items if not i.get("_is_error")
    ))
    plat_str = ", ".join(platforms) if platforms else "no platforms"
    return (
        f"{total} item{'s' if total != 1 else ''} across {plat_str}"
        + (f" ({action} action required)" if action else "")
    )
