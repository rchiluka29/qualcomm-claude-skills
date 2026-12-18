"""Shared test setup. Synthetic fixtures only — never real repository data."""

import os
import sys

import pytest

# Make `tracker` importable from scripts/.
_HERE = os.path.dirname(os.path.abspath(__file__))
_SCRIPTS = os.path.join(os.path.dirname(_HERE), "scripts")
sys.path.insert(0, _SCRIPTS)

from tracker.config import IdentityConfig           # noqa: E402
from tracker.identity import IdentityMatcher         # noqa: E402

FIXTURES = os.path.join(_HERE, "fixtures")


@pytest.fixture
def identity():
    return IdentityConfig(usernames=["rchiluka"], emails=["rchiluka@quicinc.com"])


@pytest.fixture
def matcher(identity):
    return IdentityMatcher(identity)


@pytest.fixture
def fixtures_dir():
    return FIXTURES
