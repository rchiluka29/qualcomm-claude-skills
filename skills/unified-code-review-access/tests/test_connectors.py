"""Connector normalization tests, driven entirely by synthetic fixtures."""

import os

from tracker.connectors.gerrit import GerritConnector
from tracker.connectors.github import GitHubConnector
from tracker.connectors.orbit_cr import OrbitCRConnector
from tracker.models import Category, Platform, Relationship


def _by_id(items):
    return {it.item_id: it for it in items}


# ---- Gerrit ------------------------------------------------------------------

def test_gerrit_normalization(matcher, fixtures_dir):
    conn = GerritConnector({"fixture_file": os.path.join(fixtures_dir, "gerrit_sample.json")},
                           matcher)
    res = conn.fetch()
    assert res.ok
    items = _by_id(res.items)

    ci_failed = items["7478397"]
    assert ci_failed.relationship == Relationship.OWNER
    assert ci_failed.signals["ci_status"] == "failed"

    approved = items["7492624"]
    assert approved.signals["approved"] is True
    assert approved.signals["submittable"] is True

    reviewed = items["7500111"]
    assert reviewed.relationship == Relationship.REVIEWER
    assert reviewed.signals["i_have_reviewed"] is True   # my +1 is recorded

    merged = items["7466000"]
    assert merged.signals["merged"] is True


def test_gerrit_skips_stats_line(matcher, fixtures_dir):
    conn = GerritConnector({"fixture_file": os.path.join(fixtures_dir, "gerrit_sample.json")},
                           matcher)
    res = conn.fetch()
    assert all(it.platform == Platform.GERRIT for it in res.items)
    assert len(res.items) == 4   # the {"type":"stats"} row is ignored


# ---- GitHub ------------------------------------------------------------------

def test_github_normalization_and_filtering(matcher, fixtures_dir):
    conn = GitHubConnector({"fixture_file": os.path.join(fixtures_dir, "github_sample.json")},
                           matcher)
    res = conn.fetch()
    assert res.ok
    items = _by_id(res.items)

    # The wrong-author "owner" row (#46) must be dropped — no false attribution.
    assert "acme/tools#46" not in items
    assert len(res.items) == 4

    assert items["acme/tools#42"].signals["reviewer_requested_changes"] is True
    assert items["acme/tools#43"].signals["ci_status"] == "failed"
    assert items["acme/tools#44"].signals["approved"] is True

    # Missing detail -> flagged for verification, never assumed complete.
    assert items["acme/tools#45"].source_complete is False


# ---- Orbit CR ----------------------------------------------------------------

def test_orbit_cr_normalization(matcher, fixtures_dir):
    settings = {
        "fixture_file": os.path.join(fixtures_dir, "orbit_cr_sample.json"),
        "field_map": {
            "id": "id", "title": "summary", "project": "product", "status": "state",
            "assignee": "assignee.username", "reporter": "reporter.username",
            "last_activity": "updated_at", "last_actor": "last_modified_by.name",
            "url_template": "https://orbit.example/cr/{id}",
        },
        "blocked_statuses": ["Blocked"],
        "completed_statuses": ["Fixed", "Closed"],
    }
    conn = OrbitCRConnector(settings, matcher)
    res = conn.fetch()
    assert res.ok
    assert res.note and "UNVERIFIED" in res.note        # always flagged
    items = _by_id(res.items)

    assert "CR3882100" not in items                     # not mine -> dropped
    assert items["CR3881923"].relationship == Relationship.ASSIGNEE
    assert items["CR3881999"].signals["blocked"] is True
    assert items["CR3882000"].signals["completed"] is True
    assert items["CR3881923"].url == "https://orbit.example/cr/CR3881923"


def test_orbit_cr_not_configured(matcher):
    conn = OrbitCRConnector({"field_map": {"id": "id"}}, matcher)
    res = conn.fetch()
    assert res.ok and res.items == []
    assert "not configured" in (res.note or "")


def test_orbit_cr_mode_c_normalization(matcher):
    """MODE C (authenticated Orbit query) — offline: mock token + query result."""
    settings = {"mode": "orbit_query", "assignee_usernames": ["rchiluka"]}
    conn = OrbitCRConnector(settings, matcher)
    conn._scrape_app_token = lambda: "FAKE-TOKEN"            # type: ignore[assignment]
    rows = [
        {"ChangeRequestNumber": "4551353", "Title": "Missing pal_stream_close",
         "Status": "InProgress", "Severity": "High", "Priority": 2, "CrType": "Bug",
         "Assignee": "rchiluka", "CrLastModifiedDate": "6/7/2024 5:43:00 PM",
         "CrLastModifiedBy": "rchiluka"},
        {"ChangeRequestNumber": "4561264", "Title": "Add NSLevel Control",
         "Status": "Closed", "CrType": "Bug", "Assignee": "rchiluka"},
    ]
    conn._run_query = lambda token, field, value: rows      # type: ignore[assignment]
    res = conn.fetch()
    assert res.ok
    assert "auto-discovery" in (res.note or "")
    items = _by_id(res.items)
    assert items["4551353"].relationship == Relationship.ASSIGNEE
    assert items["4551353"].signals["completed"] is False
    assert items["4551353"].signals["blocked"] is False
    assert items["4551353"].last_activity.startswith("2024-06-07")  # ISO-normalized
    assert items["4561264"].signals["completed"] is True            # Closed -> done
    assert items["4551353"].url == "https://orbit/CR/4551353"


def test_orbit_cr_mode_c_auth_failure_is_fail(matcher):
    """If Kerberos/token fetch fails, the connector FAILS (never 'all closed')."""
    def boom():
        raise RuntimeError("no ticket")
    conn = OrbitCRConnector({"mode": "orbit_query", "assignee_usernames": ["rchiluka"]},
                            matcher)
    conn._scrape_app_token = boom                           # type: ignore[assignment]
    res = conn.fetch()
    assert res.ok is False
    assert "kinit" in (res.error or "").lower()
