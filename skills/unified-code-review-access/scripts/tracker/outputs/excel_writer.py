"""
Excel writer (openpyxl).

Behaviour:
  * Six worksheets: Action Required, Waiting for Review, Blocked Items,
    All Active Items, Completed Items, Activity History.
  * Idempotent for active data: active sheets are rebuilt each run from the
    current items (the live systems are the source of truth), so there are no
    duplicate rows.
  * Manual notes are PRESERVED: before rewriting, existing notes are read keyed
    by the hidden "Item Key" column and re-applied.
  * Activity History is APPENDED to, never cleared — it is the durable audit log.
  * Urgent rows (ACTION_REQUIRED + HIGH) are highlighted; headers are frozen;
    autofilter is enabled; the URL column is a clickable hyperlink.
"""

from __future__ import annotations

from typing import Dict, List

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..models import ACTIVE_CATEGORIES, Category, WorkItem

COLUMNS = [
    ("Platform", "platform"),
    ("Project", "project"),
    ("ID", "item_id"),
    ("Title", "title"),
    ("Relationship", "relationship"),
    ("Status", "raw_status"),
    ("Category", "category"),
    ("Priority", "priority"),
    ("Pending Action", "pending_action"),
    ("Last Activity", "last_activity"),
    ("Days Idle", "days_since_activity"),
    ("Last Actor", "last_actor"),
    ("Latest Update", "latest_update"),
    ("URL", "url"),
    ("Last Checked", "last_checked"),
    ("Notes", "notes"),
    ("Item Key", "_key"),
]
URL_COL_IDX = [i for i, (h, _) in enumerate(COLUMNS) if h == "URL"][0] + 1
NOTES_COL_IDX = [i for i, (h, _) in enumerate(COLUMNS) if h == "Notes"][0] + 1
KEY_COL_IDX = len(COLUMNS)

ACTIVE_SHEETS = ["Action Required", "Waiting for Review", "Blocked Items",
                 "All Active Items", "Completed Items"]
HISTORY_SHEET = "Activity History"

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_URGENT_FILL = PatternFill("solid", fgColor="F8CBAD")   # soft red/orange
_HISTORY_HEADERS = ["When", "Platform", "ID", "Title", "Change", "Category", "URL"]


def write_workbook(path: str, items: List[WorkItem], history_rows: List[dict],
                   run_ts: str) -> None:
    wb, existing_notes = _open(path)

    # Re-apply preserved notes to in-memory items.
    for it in items:
        if not it.notes and it.key in existing_notes:
            it.notes = existing_notes[it.key]

    buckets = _bucket(items)
    for sheet in ACTIVE_SHEETS:
        _rebuild_sheet(wb, sheet, buckets[sheet])

    _append_history(wb, history_rows)

    # Drop the default sheet if it slipped in.
    if "Sheet" in wb.sheetnames and len(wb.sheetnames) > 1:
        del wb["Sheet"]
    _order_sheets(wb)
    wb.save(path)


def _open(path: str):
    existing_notes: Dict[str, str] = {}
    try:
        wb = load_workbook(path)
        for ws in wb.worksheets:
            headers = [c.value for c in ws[1]] if ws.max_row >= 1 else []
            if "Item Key" in headers and "Notes" in headers:
                kcol = headers.index("Item Key") + 1
                ncol = headers.index("Notes") + 1
                for row in range(2, ws.max_row + 1):
                    key = ws.cell(row=row, column=kcol).value
                    note = ws.cell(row=row, column=ncol).value
                    if key and note:
                        existing_notes[str(key)] = str(note)
    except (FileNotFoundError, OSError):
        wb = Workbook()
    return wb, existing_notes


def _bucket(items: List[WorkItem]) -> Dict[str, List[WorkItem]]:
    out = {s: [] for s in ACTIVE_SHEETS}
    for it in items:
        cat = it.category
        if cat == Category.ACTION_REQUIRED:
            out["Action Required"].append(it)
        elif cat == Category.WAITING_FOR_REVIEW:
            out["Waiting for Review"].append(it)
        elif cat == Category.BLOCKED:
            out["Blocked Items"].append(it)
        if cat in ACTIVE_CATEGORIES:
            out["All Active Items"].append(it)
        elif cat == Category.COMPLETED:
            out["Completed Items"].append(it)
    # Sort: priority (HIGH first) then most-idle first.
    prio_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    for s in out:
        out[s].sort(key=lambda i: (prio_rank.get(i.priority.value if i.priority else "LOW", 3),
                                   -(i.days_since_activity or 0)))
    return out


def _rebuild_sheet(wb: Workbook, name: str, items: List[WorkItem]) -> None:
    if name in wb.sheetnames:
        del wb[name]
    ws = wb.create_sheet(name)
    # Header.
    for col, (title, _) in enumerate(COLUMNS, start=1):
        c = ws.cell(row=1, column=col, value=title)
        c.fill = _HEADER_FILL
        c.font = _HEADER_FONT
        c.alignment = Alignment(vertical="center")
    # Rows.
    for r, it in enumerate(items, start=2):
        d = it.to_dict()
        d["_key"] = it.key
        for col, (_, field) in enumerate(COLUMNS, start=1):
            val = d.get(field, "")
            ws.cell(row=r, column=col, value="" if val is None else val)
        # Clickable URL.
        url = it.url
        if url:
            cell = ws.cell(row=r, column=URL_COL_IDX)
            cell.hyperlink = url
            cell.font = Font(color="0563C1", underline="single")
        # Highlight urgent.
        if it.category == Category.ACTION_REQUIRED and it.priority and it.priority.value == "HIGH":
            for col in range(1, len(COLUMNS) + 1):
                ws.cell(row=r, column=col).fill = _URGENT_FILL

    _finalize(ws, len(items))


def _append_history(wb: Workbook, rows: List[dict]) -> None:
    if HISTORY_SHEET in wb.sheetnames:
        ws = wb[HISTORY_SHEET]
    else:
        ws = wb.create_sheet(HISTORY_SHEET)
        for col, title in enumerate(_HISTORY_HEADERS, start=1):
            c = ws.cell(row=1, column=col, value=title)
            c.fill = _HEADER_FILL
            c.font = _HEADER_FONT
    for row in rows:
        ws.append([row.get("when", ""), row.get("platform", ""), row.get("id", ""),
                   row.get("title", ""), row.get("change", ""),
                   row.get("category", ""), row.get("url", "")])
    _finalize(ws, ws.max_row - 1, widths_only=True)


def _finalize(ws, nrows: int, widths_only: bool = False) -> None:
    ncols = ws.max_column
    if not widths_only and nrows >= 0:
        ws.freeze_panes = "A2"
        last = f"{get_column_letter(ncols)}{max(nrows + 1, 1)}"
        ws.auto_filter.ref = f"A1:{last}"
    # Column widths (bounded).
    for col in range(1, ncols + 1):
        maxlen = 0
        for row in range(1, ws.max_row + 1):
            v = ws.cell(row=row, column=col).value
            if v is not None:
                maxlen = max(maxlen, len(str(v)))
        ws.column_dimensions[get_column_letter(col)].width = min(max(maxlen + 2, 10), 60)
    # Keep the Item Key column but out of the way.
    if not widths_only and ncols >= KEY_COL_IDX:
        ws.column_dimensions[get_column_letter(KEY_COL_IDX)].width = 18


def _order_sheets(wb: Workbook) -> None:
    desired = ACTIVE_SHEETS + [HISTORY_SHEET]
    rank = {name: i for i, name in enumerate(desired)}
    # Stable sort; any unexpected sheet sinks to the end but is kept.
    wb._sheets.sort(key=lambda ws: rank.get(ws.title, len(desired)))
