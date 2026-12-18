"""Tests for tracker/qgenie_client.py — mocked, no real network calls."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from tracker.qgenie_client import (
    extract_username, extract_file_path, extract_github_handle,
    is_available, _load_api_key, _call,
)


# ── _load_api_key ─────────────────────────────────────────────────────────────

def test_load_api_key_from_env(monkeypatch):
    monkeypatch.setenv("QGENIE_API_KEY", "test-key-123")
    assert _load_api_key() == "test-key-123"


def test_load_api_key_from_file(tmp_path, monkeypatch):
    monkeypatch.delenv("QGENIE_API_KEY", raising=False)
    auth = tmp_path / "auth.json"
    auth.write_text(json.dumps({"api_key": "file-key-456"}))
    monkeypatch.setattr("tracker.qgenie_client._AUTH_CANDIDATES", [auth])
    assert _load_api_key() == "file-key-456"


def test_load_api_key_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("QGENIE_API_KEY", raising=False)
    monkeypatch.setattr("tracker.qgenie_client._AUTH_CANDIDATES", [])
    assert _load_api_key() == ""


def test_is_available_false(monkeypatch):
    monkeypatch.delenv("QGENIE_API_KEY", raising=False)
    monkeypatch.setattr("tracker.qgenie_client._AUTH_CANDIDATES", [])
    assert is_available() is False


def test_is_available_true(monkeypatch):
    monkeypatch.setenv("QGENIE_API_KEY", "some-key")
    assert is_available() is True


# ── _call returns None gracefully on errors ───────────────────────────────────

def test_call_returns_none_when_no_key(monkeypatch):
    monkeypatch.delenv("QGENIE_API_KEY", raising=False)
    monkeypatch.setattr("tracker.qgenie_client._AUTH_CANDIDATES", [])
    assert _call("system", "user message") is None


def test_call_returns_none_on_http_error(monkeypatch):
    import urllib.error
    monkeypatch.setenv("QGENIE_API_KEY", "test-key")
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(None, 401, "Unauthorized", {}, None)
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert _call("system", "user message") is None


def test_call_returns_none_on_network_error(monkeypatch):
    monkeypatch.setenv("QGENIE_API_KEY", "test-key")
    def fake_urlopen(req, timeout):
        raise OSError("connection refused")
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert _call("system", "user message") is None


# ── extract_username ──────────────────────────────────────────────────────────

def _mock_call(monkeypatch, response: str):
    monkeypatch.setattr("tracker.qgenie_client._call", lambda s, u, **kw: response)


def test_extract_username_plain(monkeypatch):
    _mock_call(monkeypatch, "rchiluka")
    assert extract_username("my corp login is rchiluka") == "rchiluka"


def test_extract_username_from_email(monkeypatch):
    _mock_call(monkeypatch, "sbojja")
    assert extract_username("use sbojja@qti.qualcomm.com") == "sbojja"


def test_extract_username_unknown_returns_none(monkeypatch):
    _mock_call(monkeypatch, "UNKNOWN")
    assert extract_username("some gibberish") is None


def test_extract_username_with_space_returns_none(monkeypatch):
    # If QGenie returns multiple words, we reject it
    _mock_call(monkeypatch, "rohith chiluka")
    assert extract_username("rohith chiluka") is None


def test_extract_username_fallback_when_qgenie_unavailable(monkeypatch):
    monkeypatch.setattr("tracker.qgenie_client._call", lambda s, u, **kw: None)
    # Falls back to raw input cleaning — returns None (no QGenie result)
    assert extract_username("rchiluka") is None


# ── extract_file_path ─────────────────────────────────────────────────────────

def test_extract_file_path_absolute(monkeypatch):
    _mock_call(monkeypatch, "/usr2/rchiluka/.ssh/id_ed25519")
    result = extract_file_path("it's in /usr2/rchiluka/.ssh/id_ed25519")
    assert result == "/usr2/rchiluka/.ssh/id_ed25519"


def test_extract_file_path_tilde(monkeypatch):
    _mock_call(monkeypatch, "~/.ssh/id_rsa")
    result = extract_file_path("the key is at ~/.ssh/id_rsa")
    assert result == "~/.ssh/id_rsa"


def test_extract_file_path_unknown(monkeypatch):
    _mock_call(monkeypatch, "UNKNOWN")
    assert extract_file_path("I don't know") is None


def test_extract_file_path_no_slash(monkeypatch):
    _mock_call(monkeypatch, "just_a_name")
    # No slash → rejected
    assert extract_file_path("just_a_name") is None


# ── extract_github_handle ─────────────────────────────────────────────────────

def test_extract_github_handle_plain(monkeypatch):
    _mock_call(monkeypatch, "rchiluka29")
    assert extract_github_handle("my github is rchiluka29") == "rchiluka29"


def test_extract_github_handle_skip(monkeypatch):
    _mock_call(monkeypatch, "SKIP")
    assert extract_github_handle("I don't use GitHub") is None


def test_extract_github_handle_unknown(monkeypatch):
    _mock_call(monkeypatch, "UNKNOWN")
    assert extract_github_handle("not sure") is None


def test_extract_github_handle_unavailable(monkeypatch):
    monkeypatch.setattr("tracker.qgenie_client._call", lambda s, u, **kw: None)
    assert extract_github_handle("rchiluka29") is None
