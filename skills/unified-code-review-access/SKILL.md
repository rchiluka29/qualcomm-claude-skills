---
name: unified-code-review-access
description: >
  One read-only interface to YOUR code reviews across Gerrit, GitHub and Orbit
  CR. Ask in plain language ("show my pending reviews", "did my patch get
  merged", "what received new comments", "check CR status", "show all my open
  reviews across all three systems") and it auto-selects the right platform(s),
  fetches your items scoped to your identity, and classifies each with
  deterministic rules into ACTION_REQUIRED / WAITING_FOR_REVIEW / BLOCKED /
  INFORMATION_ONLY / COMPLETED / NEEDS_VERIFICATION. Per-platform auth
  (Gerrit=SSH, GitHub=token, Orbit=Kerberos) is auto-detected on first use —
  you are only asked for things that cannot be detected. Runs on demand or
  unattended via cron. NEVER writes — no votes, comments, merges, abandons, or
  edits. Use for "what needs my attention", tracking PRs/Gerrits/CRs, daily
  digest, or setting up automation.
---

# Unified Code-Review Access (Gerrit + GitHub + Orbit CR)

**Read-only. Auto-configures on first use. Zero YAML editing required.**

The pipeline is deterministic Python (`scripts/`) — no AI on the fetch/classify
path. Claude wraps it to handle the conversational flow, explain results, and
run setup.

---

## HOW CLAUDE MUST HANDLE THIS SKILL

### First use (no memory / setup not complete)

When a user asks "show my reviews" and setup has not been done yet:

1. Tell the user: "I'll set this up for you now — it only takes a moment."
2. Run detection to find out what's already available:
   ```bash
   cd <skill_base_dir>/scripts
   python3 setup.py --json
   ```
3. Read the JSON output. The key fields are:
   - `corp_username`      — detected from Kerberos ticket (may be `""`)
   - `kerberos.valid`     — whether a Kerberos ticket is currently live
   - `gerrit.ssh_key`     — SSH key auto-found (may be `""`)
   - `github.token_present` — whether `GITHUB_TOKEN` is set
   - `setup_complete`     — will be `false` on first run

4. **If `corp_username` is empty (detection failed):**
   Tell the user clearly:
   > "I couldn't detect your corp username automatically (Kerberos ticket may
   > not be active). What is your corp login username?"
   Take their answer (any phrasing — "my login is rchiluka", "it's rchiluka",
   just "rchiluka") and pass it to setup:
   ```bash
   python3 setup.py --username <parsed_value> --non-interactive
   ```
   The setup script uses QGenie internally to parse messy input, but when you
   drive setup non-interactively, extract the clean username yourself first and
   pass it as `--username`.

5. **If `gerrit.ssh_key` is empty (SSH key not found):**
   Tell the user:
   > "I couldn't find your SSH key automatically. It's often at
   > `/usr2/<username>/.ssh/id_ed25519` on Qualcomm Linux.
   > Can you tell me the full path to your SSH private key?
   > (Or press Enter to skip — Gerrit will try your SSH agent.)"
   Pass their answer as `--ssh-key <path>`.

6. **For GitHub (ask once):**
   > "Do you want to include GitHub PRs? If yes, what is your GitHub username?
   > (It may differ from your corp username — check github.com → your profile.
   > Also run: `export GITHUB_TOKEN=<your_read_only_token>`
   > Or say 'skip GitHub' to continue without it.)"
   Pass result as `--github-handle <handle>` or `--no-github`.

7. Run setup with all collected values:
   ```bash
   python3 setup.py \
     [--username <corp_user>]     \   # only if not auto-detected
     [--ssh-key <key_path>]       \   # only if not auto-detected
     [--github-handle <gh_user>   \   # if user wants GitHub
      | --no-github]              \
     --non-interactive
   ```

8. Tell the user: "Setup complete — fetching your reviews now…"
9. Immediately proceed to run the query (see § Subsequent use).

**You must NEVER ask the user to edit a YAML file or export env vars manually
(except GITHUB_TOKEN — that one genuinely requires the user to create a PAT).**

**QGenie for input understanding:** When the user types something like
"my login is rchiluka" or "the key is in usr2/me/.ssh/", setup.py's
`qgenie_client.py` automatically extracts the clean value. So you can relay
the user's raw answer directly to setup via `--username` or `--ssh-key` and
the extraction happens inside the script. You don't need to pre-parse it.

---

### Subsequent use (setup_complete = true)

For every query after setup:

1. Run the query directly — no questions, no config file needed:
   ```bash
   cd <skill_base_dir>/scripts
   python3 query.py "<the user's question>"
   ```
2. Show the output to the user, explained in plain English.
3. If a platform shows BLOCKED, explain what's missing:
   - Orbit BLOCKED → "Your Kerberos ticket has expired — run `kinit` to refresh it."
   - GitHub BLOCKED → "GITHUB_TOKEN is not set — export it in your terminal."
   - Gerrit BLOCKED → "SSH key not found — check that your SSH key is at the expected path."

---

### Setup check command

If the user asks "is my setup working?" or "check my access":
```bash
cd <skill_base_dir>/scripts
python3 preflight.py --live
```
Show the resulting table and explain each PASSED / BLOCKED row.

---

### Re-setup / change GitHub handle
If the user says "change my GitHub username" or "redo setup":
```bash
python3 setup.py --reset
```
Then follow the first-use flow again.

---

## Natural-language queries Claude should recognise

| User says | Intent | Platforms |
|-----------|--------|-----------|
| "show my pending reviews" | action_required | all |
| "what needs my attention" | action_required | all |
| "show my gerrit changes" | all_open | gerrit |
| "my open PRs" | all_open | github |
| "show my CRs" | all_open | orbit_cr |
| "did my patch get merged" | merged | gerrit |
| "which changes have CI failures" | ci_failed | gerrit |
| "what is waiting for me to review" | waiting_on_me | all |
| "show everything" | all_open | all |
| "which are blocked" | blocked | all |
| "show completed items" | completed | all |

Pass the user's phrase verbatim to `query.py` — the keyword matcher handles it.

---

## Commands reference

```bash
# All commands work without --config (uses auto-detect):
python3 query.py "<question>"                    # NL query (most common)
python3 query.py "<question>" --json             # machine-readable output
python3 main.py                                  # full run: Excel + digest
python3 main.py --dry-run                        # fetch+classify, no writes
python3 preflight.py --live                      # check each platform
python3 setup.py                                 # (re-)run setup wizard
python3 setup.py --json                          # inspect detected state
python3 setup.py --reset                         # clear and re-setup

# Explicit config still works (for cron / advanced use):
python3 query.py --config ../config/config.yaml "<question>"
python3 main.py  --config ../config/config.yaml
./run_daily.sh ~/.config/ucra/env               # unattended cron wrapper
```
Exit codes: `0` ok · `2` ran but a connector failed (partial) · `1` fatal.

---

## What is auto-detected (no user input needed)

| Thing | How |
|-------|-----|
| Corp username | `klist` → principal → `username@REALM` → extract `username` |
| Kerberos realm | Same → `AP.QUALCOMM.COM` by default |
| Orbit assignee | Same as corp username (same LDAP) |
| Kerberos ticket | `klist -s` — valid or not, honestly reported |
| SSH key | Try passwd home `~/.ssh/id_ed25519`, `id_ecdsa`, `id_rsa`; then `$HOME` |
| Gerrit host | `review-android.quicinc.com:29418` (Qualcomm default) |

## What is asked once and remembered

| Thing | Why it cannot be detected |
|-------|--------------------------|
| GitHub handle | Personal account; unrelated to corp username |
| Whether GitHub is included | Optional platform |

Stored in `~/.config/ucra/memory.json` (chmod 600, never shared).

---

## Authentication (per platform)
| Platform | Method | Secret |
|----------|--------|--------|
| Gerrit   | SSH key (auto-found) | Private key on disk — never sent anywhere |
| GitHub   | Read-only PAT | `$GITHUB_TOKEN` env var — user creates once |
| Orbit CR | Kerberos (SPNEGO) | Ticket from `kinit` — expires ~10h |

**Kerberos honesty guarantee:** if no valid ticket and no keytab is configured,
Orbit is marked BLOCKED with the exact requirement — never faked.

---

## Security restrictions (absolute — never override)
- **Read-only** — no approve/merge/abandon/comment/vote/edit is ever called.
- Secrets are never stored in `memory.json`, config, or logs — only env-var names and file paths.
- `GITHUB_TOKEN` value is never printed; only its presence is checked.
- Fixtures in `tests/fixtures/` are synthetic — never present as real data.
- Email is off by default (triple-gated).

---

## Outputs
- NL answer (stdout) or `--json`
- `tracker.xlsx` — Action Required, Waiting, Blocked, All Active, Completed, History
- `state.json` — change detection + dedupe
- `tracker.log` — execution log

Output files land in the current working directory by default (`base_dir: cwd`).

---

## References
- `references/authentication.md` — per-platform auth, Kerberos, keytab
- `references/automation.md` — cron/systemd, retries, locking
- `references/query_intents.md` — full phrase→intent table
- `references/compatibility.md` — validation matrix + known limits
- `references/architecture.md`, `references/classification_rules.md`,
  `references/configuration.md`, `references/integrations.md`
