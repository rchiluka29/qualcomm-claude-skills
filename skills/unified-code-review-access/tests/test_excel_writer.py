from openpyxl import load_workbook

from tracker.models import Category, Platform, Priority, Relationship, WorkItem
from tracker.outputs.excel_writer import (ACTIVE_SHEETS, HISTORY_SHEET,
                                          write_workbook)


def _item(item_id, category, notes="", title="t", priority=Priority.MEDIUM):
    it = WorkItem(platform=Platform.GERRIT, item_id=item_id, project="proj",
                  title=title, url=f"https://g/{item_id}", relationship=Relationship.OWNER,
                  raw_status="NEW", notes=notes, last_checked="2026-12-15T00:00:00+00:00")
    it.category = category
    it.priority = priority
    return it


def _sheet_keys(ws):
    headers = [c.value for c in ws[1]]
    kcol = headers.index("Item Key") + 1
    return [ws.cell(row=r, column=kcol).value for r in range(2, ws.max_row + 1)]


def test_sheets_created_and_bucketed(tmp_path):
    path = str(tmp_path / "t.xlsx")
    items = [
        _item("1", Category.ACTION_REQUIRED),
        _item("2", Category.WAITING_FOR_REVIEW),
        _item("3", Category.BLOCKED),
        _item("4", Category.COMPLETED),
    ]
    write_workbook(path, items, [], "ts")
    wb = load_workbook(path)
    for s in ACTIVE_SHEETS + [HISTORY_SHEET]:
        assert s in wb.sheetnames
    assert "gerrit:1" in _sheet_keys(wb["Action Required"])
    assert "gerrit:2" in _sheet_keys(wb["Waiting for Review"])
    assert "gerrit:3" in _sheet_keys(wb["Blocked Items"])
    assert "gerrit:4" in _sheet_keys(wb["Completed Items"])
    # All Active excludes completed.
    active_keys = _sheet_keys(wb["All Active Items"])
    assert "gerrit:4" not in active_keys
    assert {"gerrit:1", "gerrit:2", "gerrit:3"}.issubset(set(active_keys))


def test_notes_preserved_across_runs(tmp_path):
    path = str(tmp_path / "t.xlsx")
    # Run 1: write a note into the sheet (simulate manual edit by seeding notes).
    write_workbook(path, [_item("1", Category.ACTION_REQUIRED, notes="my manual note")], [], "ts1")
    # Run 2: same item, connector supplies NO note. It must be preserved.
    write_workbook(path, [_item("1", Category.ACTION_REQUIRED, notes="")], [], "ts2")
    wb = load_workbook(path)
    ws = wb["Action Required"]
    headers = [c.value for c in ws[1]]
    ncol = headers.index("Notes") + 1
    assert ws.cell(row=2, column=ncol).value == "my manual note"


def test_no_duplicate_rows_on_rerun(tmp_path):
    path = str(tmp_path / "t.xlsx")
    item = _item("1", Category.ACTION_REQUIRED)
    write_workbook(path, [item], [], "ts1")
    write_workbook(path, [item], [], "ts2")
    wb = load_workbook(path)
    assert len(_sheet_keys(wb["Action Required"])) == 1   # not duplicated


def test_history_is_appended(tmp_path):
    path = str(tmp_path / "t.xlsx")
    write_workbook(path, [], [{"when": "ts1", "platform": "gerrit", "id": "1",
                               "title": "t", "change": "new", "category": "ACTION_REQUIRED",
                               "url": "u"}], "ts1")
    write_workbook(path, [], [{"when": "ts2", "platform": "gerrit", "id": "1",
                               "title": "t", "change": "updated", "category": "ACTION_REQUIRED",
                               "url": "u"}], "ts2")
    wb = load_workbook(path)
    ws = wb[HISTORY_SHEET]
    assert ws.max_row == 3    # header + 2 appended rows


def test_urgent_highlight(tmp_path):
    path = str(tmp_path / "t.xlsx")
    write_workbook(path, [_item("1", Category.ACTION_REQUIRED, priority=Priority.HIGH)], [], "ts")
    wb = load_workbook(path)
    ws = wb["Action Required"]
    # Row 2 should have a non-default fill on the first cell.
    assert ws.cell(row=2, column=1).fill.fgColor.rgb not in (None, "00000000")
