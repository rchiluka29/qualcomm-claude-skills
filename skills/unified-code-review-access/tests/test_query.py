"""Tests for the natural-language query layer (deterministic intent matching)."""

from tracker.models import (Category, Platform, Relationship, WorkItem)
from tracker.query import parse_intent, parse_platforms, run_query


def _item(platform, item_id, category, **signals):
    it = WorkItem(platform=platform, item_id=item_id, project="p", title=f"t{item_id}",
                  url=f"http://x/{item_id}", relationship=Relationship.OWNER)
    it.category = category
    it.signals = signals
    it.days_since_activity = signals.get("_idle", 0)
    return it


def test_intent_phrase_mapping():
    assert parse_intent("show my pending reviews").name == "action_required"
    assert parse_intent("did my patch get merged").name == "merged"
    assert parse_intent("which of my PRs have failing CI").name == "ci_failed"
    assert parse_intent("what received new comments").name == "new_comments"
    assert parse_intent("what reviews am I blocking").name == "waiting_for_review"
    assert parse_intent("show everything").name == "all"
    # Unknown phrasing falls back to action_required, never crashes.
    assert parse_intent("hmm").name == "action_required"
    assert parse_intent("").name == "action_required"


def test_platform_scoping():
    assert parse_platforms("my gerrit changes") == [Platform.GERRIT]
    assert parse_platforms("open github prs") == [Platform.GITHUB]
    assert parse_platforms("check CR status") == [Platform.ORBIT_CR]
    # No platform word, or an explicit "all", means all platforms.
    assert parse_platforms("show my pending reviews") is None
    assert parse_platforms("everything across all three systems") is None


def test_run_query_filters_by_intent_and_platform():
    items = [
        _item(Platform.GERRIT, "1", Category.ACTION_REQUIRED, ci_status="failed"),
        _item(Platform.GITHUB, "2", Category.ACTION_REQUIRED, ci_status="passed"),
        _item(Platform.ORBIT_CR, "3", Category.COMPLETED),
        _item(Platform.GERRIT, "4", Category.COMPLETED),
    ]
    # "merged" intent -> COMPLETED only.
    res = run_query("did it merge", items)
    assert {it.item_id for it in res.items} == {"3", "4"}
    # scoped to gerrit merged.
    res2 = run_query("did my gerrit change merge", items)
    assert {it.item_id for it in res2.items} == {"4"}
    # ci_failed intent picks only the failed-CI item.
    res3 = run_query("show CI failures", items)
    assert {it.item_id for it in res3.items} == {"1"}


def test_run_query_action_first_ordering():
    items = [
        _item(Platform.GERRIT, "done", Category.COMPLETED),
        _item(Platform.GERRIT, "act", Category.ACTION_REQUIRED),
        _item(Platform.GERRIT, "blocked", Category.BLOCKED),
    ]
    res = run_query("show everything", items)
    assert [it.item_id for it in res.items][:2] == ["act", "blocked"]
