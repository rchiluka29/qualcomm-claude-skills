# Automation — interactive and unattended

The skill works two ways: run a command yourself, or let cron/systemd run it.
The unattended path does **not** depend on a terminal or an active Claude session.

## On demand
```bash
cd scripts
python3 query.py --config ../config/config.yaml "show my pending reviews"
python3 main.py  --config ../config/config.yaml --dry-run   # safe: no writes
python3 main.py  --config ../config/config.yaml             # full run (Excel/state)
```

## Unattended — `scripts/run_daily.sh`
A single wrapper that cron calls. It:
1. **Loads secrets from an env file** (never from config/repo). Pass the path as
   `$1` or set `$UCRA_ENV_FILE`. Keep it `chmod 600`.
2. **Validates auth before execution** — refreshes Kerberos from a keytab *if
   configured* (`kinit -k`), then runs `preflight.py --live`. If a platform is
   BLOCKED it is skipped; the others still run.
3. **Runs the tracker with resilience**:
   - retries (`UCRA_MAX_ATTEMPTS`, default 3) with linear backoff for transient
     failures and partial runs (exit 2),
   - a hard `timeout` (`UCRA_TIMEOUT`, default 600s) so a hung network call can't
     wedge cron,
   - a single-instance `flock` lock so overlapping fires never double-notify.
4. **Logs everything** to `$UCRA_RUNLOG` and reports a clear final exit code.

### Env file example (`~/.config/ucra/env`, chmod 600)
```bash
export GITHUB_TOKEN=ghp_xxx                                    # read-only PAT
export GERRIT_USER=<your-gerrit-username>
export GERRIT_SSH_KEY_FILE=/absolute/path/to/your/.ssh/id_rsa  # passwd home key, not $HOME
export UCRA_CONFIG=/path/to/unified-code-review-access/config/config.yaml
# Unattended Orbit (optional but required for Kerberos in cron):
export UCRA_KEYTAB=/home/<you>/.krb5/<you>.keytab
export UCRA_KRB_PRINCIPAL=<you>@YOUR.REALM.COM
```

### Tunables (env vars)
| var | default | meaning |
|-----|---------|---------|
| `UCRA_CONFIG` | `<skill>/config/config.yaml` | config path |
| `UCRA_LOCKFILE` | `/tmp/ucra_run.lock` | single-instance lock |
| `UCRA_RUNLOG` | `/tmp/ucra_run.log` | wrapper log |
| `UCRA_MAX_ATTEMPTS` | `3` | retry count |
| `UCRA_TIMEOUT` | `600` | per-run timeout (s) |
| `UCRA_PYTHON` | `python3` | interpreter |
| `UCRA_KEYTAB` / `UCRA_KRB_PRINCIPAL` | unset | Kerberos keytab for cron |

## Install under cron
See `config/crontab.example`. Typical:
```
17 8 * * 1-5  /path/to/scripts/run_daily.sh ~/.config/ucra/env >> /tmp/ucra_cron.log 2>&1
```
(:17 rather than :00 on purpose — avoids the top-of-hour stampede.)

## Duplicate-notification safety
- The `flock` lock means a slow run won't overlap the next fire.
- Email (when enabled) is gated and deduped against `state.json`, so only
  genuinely new/changed items are announced.

## Failure reporting
- Wrapper exit `0` ok · `2` partial (a connector failed) · non-zero otherwise.
- `preflight.py --live` exit `0` all ready · `2` at least one platform BLOCKED.
- Everything is timestamped in the run log; a BLOCKED platform always states the
  exact missing requirement (see `authentication.md`).
