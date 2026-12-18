# Configuration & scheduling

## Config fields

Copy `config/config.example.yaml` → `config/config.yaml` and edit. Relative
output paths resolve next to the config file. **No secrets in this file** — it
only names env vars.

### identity
- `usernames`, `emails`, `aliases` — every variant the systems might use for you.
  Matching is exact + case-insensitive (emails also match by local part). Never
  fuzzy — so "jsmith" won't wrongly match "jsmith2".

### rules
- `idle_days_threshold` (default 5) — waiting items idle ≥ this get nudged to
  ACTION_REQUIRED (MEDIUM).
- `high_priority_idle_days` (default 10) — idle ≥ this → ACTION_REQUIRED (HIGH).
- `stale_data_hours` (default 48) — reserved for stale-data flagging.

### output
- `mode` — `excel` (v1) | `email` | `both`.
- `excel_path`, `state_path`, `log_path`.

### connectors.<name>
- `enabled` — master switch. Only enabled connectors run.
- `fixture_file` — offline testing: read a local JSON fixture instead of network.
- Per-connector fields: see `integrations.md` and the example config.

### email (v1: leave disabled)
- Triple-gated. See `integrations.md`.

## Secrets (environment)

```bash
export GERRIT_USER="<your-gerrit-username>"
export GERRIT_SSH_KEY_FILE="/absolute/path/to/.ssh/id_rsa"   # passwd home, not $HOME
export GITHUB_TOKEN="ghp_...read_only..."     # only if github enabled
```
Prefer a secret manager / keyring over plaintext in your shell rc. The tool only
ever reads these by the names given in config.

## Daily automation

### Option A — cron (simplest, recommended)
```cron
# 08:17 every weekday; odd minute avoids the top-of-hour stampede.
17 8 * * 1-5  /path/to/unified-code-review-access/scripts/run_daily.sh \
  ~/.config/ucra/env >> /tmp/ucra_cron.log 2>&1
```

### Option B — systemd timer (better logging/retries)
`~/.config/systemd/user/task-tracker.service`
```ini
[Service]
Type=oneshot
Environment=GERRIT_USER=<your-username>
Environment=GERRIT_SSH_KEY_FILE=/absolute/path/to/.ssh/id_rsa
WorkingDirectory=%h/path/personal-task-tracker/scripts
ExecStart=/usr/bin/python3 main.py --config ../config/config.yaml
```
`~/.config/systemd/user/task-tracker.timer`
```ini
[Timer]
OnCalendar=Mon-Fri 08:17
Persistent=true
[Install]
WantedBy=timers.target
```
```bash
systemctl --user enable --now task-tracker.timer
```

### Windows Task Scheduler
Create a Basic Task → daily → "Start a program": `python.exe` with arguments
`main.py --config ..\config\config.yaml`, "Start in" = the `scripts` folder, and
set the env vars in the task or system environment.

No AI/agent is involved in any of these — they run the deterministic script.

## Exit codes
- `0` success. `2` ran but a connector failed (data partial). `1` fatal (config
  / output error). In cron, treat `2` as "investigate the log", not "all good".
