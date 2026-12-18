import os

from tracker.change_detection import detect_changes
from tracker.models import Category, Platform, Priority, Relationship, WorkItem
from tracker.state_store import StateStore, fingerprint


def _item(item_id, category, signals=None, last_activity="2026-12-10T00:00:00+00:00"):
    it = WorkItem(platform=Platform.GERRIT, item_id=item_id, project="p", title="t",
                  url="u", relationship=Relationship.OWNER, raw_status="NEW",
                  signals=signals or {}, last_activity=last_activity)
    it.category = category
    it.priority = Priority.MEDIUM
    return it


def test_new_item_is_notified(tmp_path):
    store = StateStore(str(tmp_path / "s.json")).load()
    cur = [_item("100", Category.ACTION_REQUIRED)]
    rep = detect_changes(cur, store, {Platform.GERRIT})
    assert len(rep.new) == 1
    assert rep.to_notify == cur


def test_unchanged_item_not_renotified(tmp_path):
    path = str(tmp_path / "s.json")
    store = StateStore(path).load()
    it = _item("100", Category.WAITING_FOR_REVIEW)
    store.record(it, fingerprint(it))
    store.save("2026-12-10T00:00:00+00:00")

    store2 = StateStore(path).load()
    rep = detect_changes([_item("100", Category.WAITING_FOR_REVIEW)], store2, {Platform.GERRIT})
    assert rep.new == [] and rep.changed == []
    assert len(rep.unchanged) == 1
    assert rep.to_notify == []          # dedupe: no repeat notification


def test_status_change_is_notified(tmp_path):
    path = str(tmp_path / "s.json")
    store = StateStore(path).load()
    it = _item("100", Category.WAITING_FOR_REVIEW, signals={"ci_status": "passed"})
    store.record(it, fingerprint(it))
    store.save("t0")

    store2 = StateStore(path).load()
    changed = _item("100", Category.ACTION_REQUIRED, signals={"ci_status": "failed"})
    rep = detect_changes([changed], store2, {Platform.GERRIT})
    assert len(rep.changed) == 1
    assert rep.to_notify == [changed]


def test_completion_detected(tmp_path):
    path = str(tmp_path / "s.json")
    store = StateStore(path).load()
    it = _item("100", Category.WAITING_FOR_REVIEW)
    store.record(it, fingerprint(it))
    store.save("t0")

    store2 = StateStore(path).load()
    done = _item("100", Category.COMPLETED, signals={"merged": True})
    rep = detect_changes([done], store2, {Platform.GERRIT})
    assert len(rep.completed_since_last) == 1


def test_disappearance_while_healthy_needs_verification(tmp_path):
    path = str(tmp_path / "s.json")
    store = StateStore(path).load()
    it = _item("100", Category.WAITING_FOR_REVIEW)
    store.record(it, fingerprint(it))
    store.save("t0")

    store2 = StateStore(path).load()
    # Item gone this run, platform healthy -> verify, do NOT assume completed.
    rep = detect_changes([], store2, {Platform.GERRIT})
    assert len(rep.needs_verification) == 1
    assert rep.needs_verification[0].category == Category.NEEDS_VERIFICATION


def test_disappearance_while_platform_failed_is_ignored(tmp_path):
    path = str(tmp_path / "s.json")
    store = StateStore(path).load()
    it = _item("100", Category.WAITING_FOR_REVIEW)
    store.record(it, fingerprint(it))
    store.save("t0")

    store2 = StateStore(path).load()
    # Platform NOT in ok set -> absence proves nothing, no verification churn.
    rep = detect_changes([], store2, set())
    assert rep.needs_verification == []
