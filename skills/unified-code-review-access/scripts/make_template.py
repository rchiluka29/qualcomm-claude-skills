#!/usr/bin/env python3
"""
Generate assets/tracker_template.xlsx — an empty workbook with the correct
sheets, headers, frozen panes and autofilter. The real tracker is produced by
main.py; this template just documents the shape and gives a nice starting file.

Usage: python3 scripts/make_template.py [output_path]
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tracker.outputs.excel_writer import write_workbook


def main() -> int:
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "assets", "tracker_template.xlsx")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    # No items, no history -> empty structured workbook.
    write_workbook(out, [], [], run_ts="template")
    print(f"wrote template: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
