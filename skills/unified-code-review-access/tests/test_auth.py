"""Tests for credential validation — focus on HONESTY, no network/secrets."""

import os

from tracker import auth


def test_github_missing_token_is_blocked():
    st = auth.check_github({"token_env": "UCRA_TEST_NO_SUCH_TOKEN"}, live=False)
    assert st.configured is False
    assert st.valid is False
    assert "not set" in st.detail
    assert "UCRA_TEST_NO_SUCH_TOKEN" in st.remediation


def test_github_present_token_configured_not_probed(monkeypatch):
    monkeypatch.setenv("UCRA_TEST_TOKEN", "x" * 20)
    st = auth.check_github({"token_env": "UCRA_TEST_TOKEN"}, live=False)
    assert st.configured is True
    assert st.valid is None            # offline: configured, not probed
    assert "x" * 20 not in st.detail   # secret value never echoed


def test_gerrit_missing_user_is_blocked(monkeypatch):
    monkeypatch.delenv("GERRIT_USER", raising=False)
    st = auth.check_gerrit({}, live=False)
    assert st.configured is False and st.valid is False
    assert "GERRIT_USER" in st.detail


def test_gerrit_missing_keyfile_is_blocked():
    st = auth.check_gerrit({"user": "someone", "ssh_key_file": "/no/such/key"}, live=False)
    assert st.configured is False and st.valid is False
    assert "/no/such/key" in st.detail


def test_kerberos_no_ticket_no_keytab_is_honest():
    """The core requirement: never pretend Kerberos works."""
    st = auth.ensure_kerberos(krb5ccname="/tmp/krb5cc_UCRA_DOES_NOT_EXIST",
                              keytab="", principal="", allow_kinit=False)
    assert st.valid is False
    assert st.configured is False
    assert "keytab" in st.remediation.lower()
    assert "NOT available" in st.remediation


def test_kerberos_keytab_missing_file_reports_exact_path():
    res = auth.refresh_with_keytab(principal="me@REALM",
                                   keytab="/tmp/ucra_no_such.keytab")
    assert res["ok"] is False
    assert "/tmp/ucra_no_such.keytab" in res["detail"]
    assert res["remediation"]


def test_check_orbit_qswat_mode_needs_no_kerberos():
    st = auth.check_orbit({"mode": "qswat", "watch_crs": [1]}, live=False)
    assert st.method == "none"
    assert st.configured is True
