from tracker.classify import classify, classify_comment_intent
from tracker.config import RulesConfig
from tracker.models import Category, Platform, Priority, Relationship, WorkItem

RULES = RulesConfig(idle_days_threshold=5, high_priority_idle_days=10)


def _item(rel, signals, source_complete=True, days=None, raw_status="NEW"):
    return WorkItem(platform=Platform.GERRIT, item_id="1", project="p", title="t",
                    url="u", relationship=rel, raw_status=raw_status,
                    signals=signals, source_complete=source_complete,
                    days_since_activity=days)


def test_partial_data_is_verification_not_completed():
    it = classify(_item(Relationship.OWNER, {"merged": True}, source_complete=False), RULES)
    assert it.category == Category.NEEDS_VERIFICATION   # even though merged=True


def test_merged_is_completed():
    it = classify(_item(Relationship.OWNER, {"merged": True}), RULES)
    assert it.category == Category.COMPLETED


def test_ci_failure_is_high_action():
    it = classify(_item(Relationship.OWNER, {"ci_status": "failed"}), RULES)
    assert it.category == Category.ACTION_REQUIRED
    assert it.priority == Priority.HIGH


def test_requested_changes_action():
    it = classify(_item(Relationship.OWNER, {"reviewer_requested_changes": True}), RULES)
    assert it.category == Category.ACTION_REQUIRED


def test_approved_submittable_is_action():
    it = classify(_item(Relationship.OWNER,
                        {"approved": True, "merged": False, "submittable": True}), RULES)
    assert it.category == Category.ACTION_REQUIRED


def test_approved_not_submittable_is_waiting():
    it = classify(_item(Relationship.OWNER,
                        {"approved": True, "merged": False, "submittable": False}), RULES)
    assert it.category == Category.WAITING_FOR_REVIEW


def test_blocked():
    it = classify(_item(Relationship.ASSIGNEE, {"blocked": True}), RULES)
    assert it.category == Category.BLOCKED


def test_reviewer_already_reviewed_is_info():
    it = classify(_item(Relationship.REVIEWER,
                        {"i_have_reviewed": True, "new_patchset_since_my_review": False}), RULES)
    assert it.category == Category.INFORMATION_ONLY


def test_reviewer_pending_is_action():
    it = classify(_item(Relationship.REVIEWER, {"i_have_reviewed": False}), RULES)
    assert it.category == Category.ACTION_REQUIRED


def test_idle_escalation_to_high():
    it = classify(_item(Relationship.OWNER, {}, days=12), RULES)
    assert it.category == Category.ACTION_REQUIRED
    assert it.priority == Priority.HIGH


def test_idle_waiting_nudge_medium():
    it = classify(_item(Relationship.OWNER, {}, days=6), RULES)
    assert it.category == Category.ACTION_REQUIRED
    assert it.priority == Priority.MEDIUM


def test_fresh_owned_item_waits():
    it = classify(_item(Relationship.OWNER, {}, days=1), RULES)
    assert it.category == Category.WAITING_FOR_REVIEW


def test_every_item_has_traceable_reason():
    it = classify(_item(Relationship.OWNER, {"ci_status": "failed"}), RULES)
    assert it.reason   # non-empty: decision is auditable


def test_comment_intent_heuristic():
    assert classify_comment_intent("Please fix the null check") == "change_request"
    assert classify_comment_intent("Why did you use a mutex here?") == "question"
    assert classify_comment_intent("nit: rename this var") == "suggestion"
    assert classify_comment_intent("Looks good, merging soon") == "fyi"
    assert classify_comment_intent("") == "fyi"
