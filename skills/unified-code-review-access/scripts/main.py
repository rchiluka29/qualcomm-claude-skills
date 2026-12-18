#!/usr/bin/env python3
"""
personal-task-tracker — orchestrator / daily entrypoint.

Deterministic pipeline, no LLM calls:
  config -> connectors (read-only) -> normalize -> enrich (days idle, last_checked)
         -> load previous state -> detect changes -> classify (rules)
         -> write Excel -> build digest -> (optionally) email -> save state + log

Exit codes:
  0  ran; data written (even if some platforms were empty)
  2  ran but at least one connector FAILED (data is partial — see log/stderr)
  1  fatal: could not load config / write outputs

This script is what the scheduler (cron/systemd) invokes. It never needs an AI
agent to run. The Skill layer wraps it for on-demand use and explanation.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
# Inject repo-local .packages/ so pip --target deps work without HOME quota issues
_p = __import__('pathlib').Path(__file__).resolve()
for _d in [_p, *_p.parents]:
    if (_d / '.packages').is_dir():
        import sys as _s; _s.path.insert(0, str(_d / '.packages')); break
del _p, _d
from datetime import datetime, timezone

# Allow running as `python3 scripts/main.py` without installation.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tracker.config import load_config, ConfigError
from tracker.identity import IdentityMatcher
from tracker.connectors import build_connector
from tracker.classify import classify
from tracker.change_detection import detect_changes
from tracker.state_store import StateStore, fingerprint
from tracker.models import Platform, WorkItem
from tracker.outputs.excel_writer import write_workbook
from tracker.outputs.digest import build_digest, history_rows_from_report
from tracker.outputs.email_sender import maybe_send

log = logging.getLogger("tracker")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _days_since(iso: str | None, now: datetime) -> int | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max((now - dt).days, 0)
    except (ValueError, TypeError):
        return None


def _resolve_path(base_dir: str, p: str) -> str:
    return p if os.path.isabs(p) else os.path.join(base_dir, p)


def _output_base(cfg, config_path: str) -> str:
    """Decide where RELATIVE output paths land (output.base_dir):
      'cwd' (default) -> the directory the command is run from,
      'config'        -> next to config.yaml,
      <abs path>      -> that directory (created if missing)."""
    choice = (cfg.output.base_dir or "cwd").strip()
    if choice == "cwd":
        return os.getcwd()
    if choice == "config":
        return os.path.dirname(os.path.abspath(config_path))
    base = os.path.abspath(os.path.expanduser(choice))
    os.makedirs(base, exist_ok=True)
    return base


def collect_items(cfg, run_ts: str, matcher: "IdentityMatcher | None" = None):
    """Fetch -> enrich -> classify every enabled connector, read-only.

    Shared by the daily run and the natural-language query CLI so both see the
    exact same unified, classified WorkItem list. Returns
    ``(items, ok_platforms, any_failure, notes)``. A failing connector is
    isolated (logged, flagged) and never aborts the collection.
    """
    matcher = matcher or IdentityMatcher(cfg.identity)
    now = datetime.now(timezone.utc)
    all_items: list[WorkItem] = []
    ok_platforms: set[Platform] = set()
    any_failure = False
    notes: dict[str, str] = {}
    for name in cfg.enabled_connectors():
        settings = dict(cfg.connectors[name])
        settings["_identities"] = cfg.identity.all_identities()
        try:
            connector = build_connector(name, settings, matcher)
            result = connector.fetch()
        except Exception as exc:  # noqa: BLE001 - never let one connector kill the run
            log.error("connector %s raised: %s", name, exc)
            notes[name] = f"raised: {exc}"
            any_failure = True
            continue
        if result.note:
            log.warning("connector %s: %s", name, result.note)
            notes[name] = result.note
        if not result.ok:
            log.error("connector %s FAILED: %s", name, result.error)
            notes[name] = f"FAILED: {result.error}"
            any_failure = True
            continue
        try:
            ok_platforms.add(Platform(name))
        except ValueError:
            pass
        log.info("connector %s: %d item(s)", name, len(result.items))
        all_items.extend(result.items)

    for it in all_items:
        it.days_since_activity = _days_since(it.last_activity, now)
        it.last_checked = run_ts
    for it in all_items:
        classify(it, cfg.rules)
    return all_items, ok_platforms, any_failure, notes


def run(config_path: str | None, dry_run: bool = False) -> int:
    if config_path is None:
        from tracker.autodetect import detect_all, build_config_from_detected, is_setup_complete
        state = detect_all()
        if not is_setup_complete(state["memory"]):
            print("[setup required] Run: python3 setup.py", file=sys.stderr)
            return 1
        cfg = build_config_from_detected(state)
        base_dir = os.getcwd()
    else:
        cfg = load_config(config_path)
        base_dir = _output_base(cfg, config_path)

    excel_path = _resolve_path(base_dir, cfg.output.excel_path)
    state_path = _resolve_path(base_dir, cfg.output.state_path)
    log_path = _resolve_path(base_dir, cfg.output.log_path)
    _setup_logging(log_path)

    run_ts = _now_iso()
    log.info("=== run start %s (config=%s) ===", run_ts, config_path)

    matcher = IdentityMatcher(cfg.identity)

    # 1-3. Fetch (read-only, isolated failures) -> enrich -> classify.
    all_items, ok_platforms, any_failure, _notes = collect_items(cfg, run_ts, matcher)

    # 4. Diff against previous snapshot.
    store = StateStore(state_path).load()
    report = detect_changes(all_items, store, ok_platforms)
    # Items surfaced only by "needs verification from disappearance" should also
    # appear in outputs.
    output_items = all_items + [i for i in report.needs_verification
                                if i not in all_items]

    log.info("changes: %d new, %d updated, %d completed, %d need-verify",
             len(report.new), len(report.changed),
             len(report.completed_since_last), len(report.needs_verification))

    # 5. Build digest.
    subject, body, has_content = build_digest(report, run_ts)
    print(body)

    if dry_run:
        log.info("dry-run: skipping Excel write, email and state save")
        return 2 if any_failure else 0

    # 6. Write Excel (preserves notes; appends Activity History).
    history = history_rows_from_report(report, run_ts)
    write_workbook(excel_path, output_items, history, run_ts)
    log.info("wrote Excel: %s", excel_path)

    # 7. Email (disabled in v1 unless explicitly authorized).
    status = maybe_send(cfg.raw.get("email", {}), cfg.output.mode,
                        subject, body, has_content)
    log.info("email: %s", status)
    print(f"[email] {status}", file=sys.stderr)

    # 8. Persist state (fingerprints for dedupe + notes).
    for it in output_items:
        store.record(it, fingerprint(it))
    store.save(run_ts)
    log.info("saved state: %s", state_path)

    log.info("=== run done (failure=%s) ===", any_failure)
    return 2 if any_failure else 0


def _setup_logging(log_path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_path), logging.StreamHandler(sys.stderr)],
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Personal PR/CR/Gerrit tracker (read-only)")
    ap.add_argument("--config", default=None,
                    help="path to config.yaml (optional — omit to use auto-detect)")
    ap.add_argument("--dry-run", action="store_true",
                    help="fetch, classify and print digest; do not write Excel/state/email")
    args = ap.parse_args(argv)
    try:
        return run(args.config, dry_run=args.dry_run)
    except ConfigError as exc:
        print(f"[config error] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("tracker").exception("fatal error")
        print(f"[fatal] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
