#!/usr/bin/env bash
#
# Unattended daily runner for unified-code-review-access (cron/systemd).
#
# Does NOT depend on an interactive terminal or an active Claude session. It:
#   1. Loads secrets from an env file (never from the repo/config).
#   2. Refreshes the Kerberos ticket from a keytab IF one is configured
#      (honest: if no keytab, Orbit is reported BLOCKED, not silently skipped).
#   3. Runs a read-only preflight; aborts the write step only on fatal env errors.
#   4. Runs the tracker with retries + timeout; logs everything; dedupes via a lock.
#
# Read-only against every remote system. The only local mutation is the Kerberos
# ticket cache (via kinit -k) and the tracker's own output files.
#
# Install: see config/crontab.example. Configure paths via the env vars below or
# an env file passed as $1.
set -u

# ---- resolve locations -------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# Optional env file (arg 1 or $UCRA_ENV_FILE). Put secrets + paths here, chmod 600.
ENV_FILE="${1:-${UCRA_ENV_FILE:-}}"
if [[ -n "$ENV_FILE" && -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi

CONFIG="${UCRA_CONFIG:-$SKILL_DIR/config/config.yaml}"
LOCKFILE="${UCRA_LOCKFILE:-/tmp/ucra_run.lock}"
RUNLOG="${UCRA_RUNLOG:-/tmp/ucra_run.log}"
MAX_ATTEMPTS="${UCRA_MAX_ATTEMPTS:-3}"
RUN_TIMEOUT="${UCRA_TIMEOUT:-600}"        # seconds for the tracker run
PYTHON="${UCRA_PYTHON:-python3}"

# Kerberos (optional, for unattended Orbit). If KEYTAB unset/missing we do NOT
# fake it — preflight will mark Orbit BLOCKED and the run continues for the other
# platforms.
KEYTAB="${UCRA_KEYTAB:-}"
KRB_PRINCIPAL="${UCRA_KRB_PRINCIPAL:-}"
KINIT="${UCRA_KINIT:-/opt/quest/bin/kinit}"
[[ -x "$KINIT" ]] || KINIT="$(command -v kinit || true)"

log() { echo "$(date -u +%FT%TZ) $*" | tee -a "$RUNLOG"; }

# ---- single-instance lock (dedupe) ------------------------------------------
exec 9>"$LOCKFILE" || { log "cannot open lock $LOCKFILE"; exit 1; }
if ! flock -n 9; then
  log "another run holds $LOCKFILE — exiting to avoid duplicate notifications"
  exit 0
fi

log "=== run_daily start (config=$CONFIG) ==="

# ---- Kerberos refresh (only if a keytab is actually configured) -------------
if [[ -n "$KEYTAB" ]]; then
  if [[ -f "$KEYTAB" && -n "$KINIT" ]]; then
    if "$KINIT" -k -t "$KEYTAB" ${KRB_PRINCIPAL:+"$KRB_PRINCIPAL"} >>"$RUNLOG" 2>&1; then
      log "kerberos: refreshed ticket from keytab"
    else
      log "kerberos: kinit from keytab FAILED — Orbit will be BLOCKED this run"
    fi
  else
    log "kerberos: keytab '$KEYTAB' missing or kinit not found — Orbit BLOCKED this run"
  fi
else
  log "kerberos: no keytab configured — Orbit unattended auth NOT available (BLOCKED unless a valid ticket already exists)"
fi

# ---- preflight (read-only; never aborts the whole run) ----------------------
"$PYTHON" "$SCRIPT_DIR/preflight.py" --config "$CONFIG" --live >>"$RUNLOG" 2>&1
log "preflight exit=$? (see $RUNLOG; BLOCKED platforms are skipped, others proceed)"

# ---- tracker run with retries + timeout -------------------------------------
attempt=1
rc=1
while (( attempt <= MAX_ATTEMPTS )); do
  log "tracker attempt $attempt/$MAX_ATTEMPTS"
  if command -v timeout >/dev/null 2>&1; then
    timeout "$RUN_TIMEOUT" "$PYTHON" "$SCRIPT_DIR/main.py" --config "$CONFIG" >>"$RUNLOG" 2>&1
  else
    "$PYTHON" "$SCRIPT_DIR/main.py" --config "$CONFIG" >>"$RUNLOG" 2>&1
  fi
  rc=$?
  # 0 = ok, 2 = partial (a connector failed). Retry only transient failures.
  if [[ $rc -eq 0 ]]; then log "tracker ok"; break; fi
  if [[ $rc -eq 2 ]]; then
    log "tracker partial (a connector failed) — retrying after backoff"
  else
    log "tracker exit=$rc — retrying after backoff"
  fi
  sleep $(( attempt * 15 ))
  (( attempt++ ))
done

log "=== run_daily done (exit=$rc) ==="
exit "$rc"
