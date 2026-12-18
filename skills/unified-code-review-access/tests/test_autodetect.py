"""Tests for tracker/autodetect.py — no network, no Kerberos required."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from tracker.autodetect import (
    detect_kerberos, detect_ssh_key, detect_github, detect_all,
    build_config_from_detected, load_memory, is_setup_complete,
    GERRIT_HOST_DEFAULT, KRB_REALM_DEFAULT,
)


# ── Kerberos detection ────────────────────────────────────────────────────────

def test_kerberos_no_klist(monkeypatch):
    monkeypatch.setattr("tracker.autodetect._krb_tool", lambda name: None)
    result = detect_kerberos()
    assert result["valid"] is False
    assert result["present"] is False
    assert "not found" in result["error"]


def test_kerberos_valid_ticket(monkeypatch):
    def fake_run(cmd, **kwargs):
        m = MagicMock()
        if "-s" in cmd:
            m.returncode = 0
        else:
            m.returncode = 0
            m.stdout = "Default principal: jsmith@AP.QUALCOMM.COM\n"
        return m

    monkeypatch.setattr("tracker.autodetect._krb_tool", lambda name: f"/bin/{name}")
    monkeypatch.setattr("subprocess.run", fake_run)
    result = detect_kerberos()
    assert result["valid"] is True
    assert result["username"] == "jsmith"
    assert result["realm"] == "AP.QUALCOMM.COM"


def test_kerberos_expired_ticket(monkeypatch):
    def fake_run(cmd, **kwargs):
        m = MagicMock()
        if "-s" in cmd:
            m.returncode = 1   # expired
        else:
            m.returncode = 0
            m.stdout = "Principal: jsmith@AP.QUALCOMM.COM\n"
        return m

    monkeypatch.setattr("tracker.autodetect._krb_tool", lambda name: f"/bin/{name}")
    monkeypatch.setattr("subprocess.run", fake_run)
    result = detect_kerberos()
    assert result["valid"] is False
    assert result["username"] == "jsmith"


def test_kerberos_quest_format(monkeypatch):
    """Quest/VAS klist uses 'Principal:' not 'Default principal:'."""
    def fake_run(cmd, **kwargs):
        m = MagicMock()
        m.returncode = 0
        m.stdout = "Credentials cache: /tmp/krb5cc_1234\n  Principal: sbojja@AP.QUALCOMM.COM\n"
        return m

    monkeypatch.setattr("tracker.autodetect._krb_tool", lambda name: f"/bin/{name}")
    monkeypatch.setattr("subprocess.run", fake_run)
    result = detect_kerberos()
    assert result["username"] == "sbojja"
    assert result["realm"] == "AP.QUALCOMM.COM"


# ── SSH key detection ─────────────────────────────────────────────────────────

def test_ssh_key_found_in_home(tmp_path, monkeypatch):
    ssh_dir = tmp_path / ".ssh"
    ssh_dir.mkdir()
    key = ssh_dir / "id_ed25519"
    key.write_text("fake key")
    monkeypatch.setattr("tracker.autodetect._passwd_home", lambda u: str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    path, source = detect_ssh_key("jsmith")
    assert path == str(key)


def test_ssh_key_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr("tracker.autodetect._passwd_home", lambda u: str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    path, source = detect_ssh_key("jsmith")
    assert path == ""


def test_ssh_key_passwd_home_takes_priority(tmp_path, monkeypatch):
    # Passwd home has ed25519; $HOME only has id_rsa
    passwd = tmp_path / "passwd_home"
    passwd.mkdir()
    (passwd / ".ssh").mkdir()
    key_passwd = passwd / ".ssh" / "id_ed25519"
    key_passwd.write_text("passwd key")

    home = tmp_path / "home"
    home.mkdir()
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_rsa").write_text("home key")

    monkeypatch.setattr("tracker.autodetect._passwd_home", lambda u: str(passwd))
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    path, _ = detect_ssh_key("jsmith")
    assert "passwd_home" in path


# ── GitHub detection ──────────────────────────────────────────────────────────

def test_github_no_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    result = detect_github({"github_handle": "jsmith-gh", "github_enabled": True})
    assert result["token_present"] is False
    assert result["handle"] == "jsmith-gh"


def test_github_token_present(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test123")
    result = detect_github({"github_handle": "jsmith-gh", "github_enabled": True})
    assert result["token_present"] is True


# ── Memory file ───────────────────────────────────────────────────────────────

def test_load_memory_missing(tmp_path, monkeypatch):
    monkeypatch.setattr("tracker.autodetect.MEMORY_PATH", tmp_path / "memory.json")
    assert load_memory() == {}


def test_load_memory_present(tmp_path, monkeypatch):
    mem_file = tmp_path / "memory.json"
    mem_file.write_text(json.dumps({"setup_complete": True, "corp_username": "jsmith"}))
    monkeypatch.setattr("tracker.autodetect.MEMORY_PATH", mem_file)
    mem = load_memory()
    assert mem["setup_complete"] is True
    assert mem["corp_username"] == "jsmith"


def test_is_setup_complete_false():
    assert is_setup_complete({}) is False
    assert is_setup_complete({"setup_complete": False}) is False


def test_is_setup_complete_true():
    assert is_setup_complete({"setup_complete": True}) is True


# ── build_config_from_detected ────────────────────────────────────────────────

def _make_state(username="jsmith", krb_valid=True, ssh_key="/home/j/.ssh/id_ed25519",
                gh_handle="jsmith-gh", gh_token=True, gh_enabled=True):
    return {
        "setup_complete": True,
        "corp_username": username,
        "krb_realm": "AP.QUALCOMM.COM",
        "kerberos": {"valid": krb_valid},
        "gerrit": {
            "host": GERRIT_HOST_DEFAULT, "port": 29418,
            "web_base": "https://review-android.quicinc.com",
            "user": username, "ssh_key": ssh_key, "ssh_source": "passwd home",
            "enabled": bool(username),
        },
        "github": {
            "token_env": "GITHUB_TOKEN", "token_present": gh_token,
            "handle": gh_handle, "enabled": gh_enabled,
        },
        "orbit": {"enabled": True, "ticket_valid": krb_valid, "assignee": [username]},
        "memory": {},
    }


def test_build_config_all_enabled(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    state = _make_state()
    cfg = build_config_from_detected(state)
    assert "gerrit" in cfg.connectors
    assert "github" in cfg.connectors
    assert "orbit_cr" in cfg.connectors
    assert "jsmith" in cfg.identity.usernames
    assert "jsmith-gh" in cfg.identity.usernames


def test_build_config_no_github_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    state = _make_state(gh_token=False)
    cfg = build_config_from_detected(state)
    assert "github" not in cfg.connectors   # not enabled — no token


def test_build_config_no_krb_ticket():
    state = _make_state(krb_valid=False)
    cfg = build_config_from_detected(state)
    assert "orbit_cr" not in cfg.connectors  # blocked — no ticket


def test_build_config_no_username():
    state = _make_state(username="")
    cfg = build_config_from_detected(state)
    assert "gerrit" not in cfg.connectors


def test_build_config_gerrit_queries():
    state = _make_state()
    cfg = build_config_from_detected(state)
    queries = cfg.connectors["gerrit"]["queries"]
    assert any("owner:self" in q for q in queries)
