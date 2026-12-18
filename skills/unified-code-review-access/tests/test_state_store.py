from tracker.models import Category, Platform, Priority, Relationship, WorkItem
from tracker.state_store import StateStore, fingerprint


def _item(item_id="1", notes=""):
    it = WorkItem(platform=Platform.GERRIT, item_id=item_id, project="p", title="t",
                  url="u", relationship=Relationship.OWNER, raw_status="NEW",
                  notes=notes)
    it.category = Category.ACTION_REQUIRED
    it.priority = Priority.HIGH
    return it


def test_roundtrip(tmp_path):
    path = str(tmp_path / "s.json")
    store = StateStore(path).load()
    it = _item()
    store.record(it, fingerprint(it))
    store.save("ts1")

    store2 = StateStore(path).load()
    assert store2.last_run == "ts1"
    assert "gerrit:1" in store2.previous()


def test_corrupt_state_recovers(tmp_path):
    path = str(tmp_path / "s.json")
    with open(path, "w") as fh:
        fh.write("{not valid json")
    store = StateStore(path).load()        # must not raise
    assert store.previous() == {}
    import os
    assert os.path.exists(path + ".corrupt")


def test_fingerprint_stable_but_sensitive():
    a = _item()
    b = _item()
    assert fingerprint(a) == fingerprint(b)
    b.signals = {"ci_status": "failed"}
    assert fingerprint(a) != fingerprint(b)


def test_fingerprint_ignores_last_checked():
    a = _item()
    b = _item()
    a.last_checked = "2026-12-10T00:00:00+00:00"
    b.last_checked = "2026-12-11T00:00:00+00:00"
    assert fingerprint(a) == fingerprint(b)   # re-running same day != new notice
