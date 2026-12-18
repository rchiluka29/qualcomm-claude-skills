from tracker.config import IdentityConfig
from tracker.identity import IdentityMatcher, classify_relationship
from tracker.models import Relationship


def test_exact_username_match(matcher):
    assert matcher.matches("rchiluka")
    assert matcher.matches("RChiluka")          # case-insensitive


def test_email_and_local_part(matcher):
    assert matcher.matches("rchiluka@quicinc.com")
    assert matcher.matches("rchiluka@qti.qualcomm.com")  # local part matches a username token


def test_no_fuzzy_substring_match(matcher):
    # The core safety property: do NOT match a different person who merely
    # contains our token as a substring.
    assert not matcher.matches("rchiluka2")
    assert not matcher.matches("notrchiluka")
    assert not matcher.matches("rchiluka_bot")


def test_multiple_identities():
    cfg = IdentityConfig(usernames=["rc", "rohith"], emails=["a@x.com", "b@y.com"],
                         aliases=["Rohith C"])
    m = IdentityMatcher(cfg)
    assert m.matches("rohith")
    assert m.matches("b@y.com")
    assert m.matches("rohith c")
    assert not m.matches("someone")


def test_relationship_precedence(matcher):
    # Owner beats reviewer when both are me.
    rel = classify_relationship(matcher, owner="rchiluka",
                                reviewers=["rchiluka"])
    assert rel == Relationship.OWNER
    rel = classify_relationship(matcher, owner="otherdev",
                                reviewers=["rchiluka"])
    assert rel == Relationship.REVIEWER
    rel = classify_relationship(matcher, owner="otherdev", assignees=["rchiluka"])
    assert rel == Relationship.ASSIGNEE
    rel = classify_relationship(matcher, owner="otherdev", reviewers=["x"])
    assert rel is None
