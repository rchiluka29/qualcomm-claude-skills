#!/usr/bin/env python3
"""
Unified natural-language query CLI — "Show my pending reviews", etc.

Fetches your Gerrit changes, GitHub PRs and Orbit CRs (read-only), classifies
them with the shared deterministic rules, then selects the subset your phrase
asks for. This is the entrypoint the Skill uses to answer ad-hoc questions.

Examples (auto-detect mode — no config file needed):
  python3 query.py "show my pending reviews"
  python3 query.py "did my patch get merged"
  python3 query.py "show everything across all three systems"

Examples (explicit config):
  python3 query.py --config ../config/config.yaml "show my pending reviews"

Exit codes: 0 ok · 2 ran but a connector failed (results partial) · 1 fatal.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
# Inject repo-local .packages/ so pip --target deps work without HOME quota issues
_p = __import__('pathlib').Path(__file__).resolve()
for _d in [_p, *_p.parents]:
    if (_d / '.packages').is_dir():
        import sys as _s; _s.path.insert(0, str(_d / '.packages')); break
del _p, _d
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tracker.config import load_config, ConfigError
from tracker.identity import IdentityMatcher
from tracker.query import run_query
from tracker.autodetect import detect_all, build_config_from_detected, is_setup_complete, load_memory
from main import collect_items


def _load_cfg(config_path: str | None):
    """Load config from file if given; else auto-detect."""
    if config_path:
        return load_config(config_path), False   # (cfg, auto_mode)
    state = detect_all()
    if not is_setup_complete(state["memory"]):
        print("[setup required] First run: python3 setup.py", file=sys.stderr)
        print("  Or tell Claude: 'set up my code review access'", file=sys.stderr)
        raise SystemExit(1)
    return build_config_from_detected(state), True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Unified NL query over your reviews (read-only)")
    ap.add_argument("--config", default=None,
                    help="path to config.yaml (optional — omit to use auto-detect)")
    ap.add_argument("query", nargs="*", help="natural-language question")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    text = " ".join(args.query) or "what needs my action"

    try:
        cfg, auto_mode = _load_cfg(args.config)
    except ConfigError as exc:
        print(f"[config error] {exc}", file=sys.stderr)
        return 1

    run_ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    matcher = IdentityMatcher(cfg.identity)
    try:
        items, _ok, any_failure, notes = collect_items(cfg, run_ts, matcher)
    except Exception as exc:  # noqa: BLE001
        print(f"[fatal] {exc}", file=sys.stderr)
        return 1

    result = run_query(text, items)

    if args.json:
        print(json.dumps({
            "query": text, "intent": result.intent.name,
            "count": len(result.items),
            "items": [it.to_dict() for it in result.items],
            "connector_notes": notes, "partial": any_failure,
        }, indent=2))
    else:
        print(result.render())
        if notes:
            print("\n--- connector notes ---")
            for name, note in notes.items():
                print(f"  [{name}] {note}")
        if any_failure:
            print("\n(!) At least one platform failed — results are PARTIAL. "
                  "Run preflight.py --live to diagnose.", file=sys.stderr)

    return 2 if any_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
