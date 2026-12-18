#!/usr/bin/env python3
"""
Preflight CLI — environment + per-platform credential compatibility matrix.

Read-only. Only changes local state if you pass --allow-kinit AND a keytab is
configured (for cron). A platform that cannot be verified is shown BLOCKED,
never PASSED.

Usage:
  python3 preflight.py --config ../config/config.yaml           # offline checks
  python3 preflight.py --config ../config/config.yaml --live    # probe each system
  python3 preflight.py --config ../config/config.yaml --live --allow-kinit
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tracker.config import load_config, ConfigError
from tracker.preflight import run_preflight, format_matrix


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Unified code-review access preflight (read-only)")
    ap.add_argument("--config", required=True)
    ap.add_argument("--live", action="store_true",
                    help="actually probe each platform (SSH/API/Kerberos)")
    ap.add_argument("--allow-kinit", action="store_true",
                    help="refresh Kerberos from a configured keytab (unattended/cron)")
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = ap.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"[config error] {exc}", file=sys.stderr)
        return 1

    report = run_preflight(cfg, live=args.live, allow_kinit=args.allow_kinit)

    if args.json:
        print(json.dumps(report, indent=2))
        return 0 if report["all_ready"] else 2

    print("=== Environment (this host) ===")
    for k, v in report["environment"].items():
        print(f"  {k:16} {v}")
    print("\n=== Compatibility matrix ===")
    print(format_matrix(report["matrix"]))
    if report["blocked"]:
        print(f"\nBLOCKED: {', '.join(report['blocked'])} — see remediation above.")
        return 2
    print("\nAll enabled platforms ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
