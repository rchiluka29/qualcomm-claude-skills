# Qualcomm Claude Skills

Claude Code skills for Qualcomm engineers — fetch and triage your pending
Gerrit changes, GitHub PRs, and Orbit CRs without leaving your terminal.

**Read-only. No config files. Works with QGenie. Qualcomm-internal.**

---

## Skills included

| Skill | What it does |
|-------|-------------|
| `my-reviews` | Just ask: *"show my pending reviews"* — Claude collects only the credentials it needs, queries all three platforms, and replies in plain English |
| `unified-code-review-access` | Full-featured tracker: Excel dashboard, daily digest, cron automation, preflight checks |

---

## Install (one-time, ~30 seconds)

```bash
git clone https://github.com/rchiluka29/qualcomm-claude-skills.git
cd qualcomm-claude-skills
chmod +x install.sh
./install.sh
```

That's it. Restart Claude Code and the skills are live.

> **What install.sh does:** auto-detects where Claude Code stores its skills
> (checks `/local/mnt/workspace/$USER/.claude/` first, then `$HOME/.claude/`),
> creates symlinks there, then runs `pip3 install -r requirements.txt`.
> Nothing is written to system paths. To uninstall, delete the symlinks.

**On Qualcomm machines with quota-limited HOME (`/usr2/...`)**, the script
auto-detects `/local/mnt/workspace/$USER/.claude/skills` automatically.
If detection fails for any reason, override manually:

```bash
CLAUDE_SKILLS_DIR=/local/mnt/workspace/$USER/.claude/skills ./install.sh
```

---

## Usage

### my-reviews (recommended starting point)

Just talk to Claude:

```
show my pending gerrit changes
any new CRs assigned to me?
what github PRs need my review
show everything across all three platforms for rchiluka
```

First use: Claude auto-detects your Kerberos username and SSH key, then asks
only for anything it couldn't find (usually just your GitHub handle).

### unified-code-review-access

More control — preflight checks, Excel output, cron:

```bash
cd skills/unified-code-review-access/scripts
python3 preflight.py          # check auth status
python3 query.py "show my open reviews"
python3 main.py --dry-run     # full run, no file writes
```

See `skills/unified-code-review-access/README.md` for the full guide.

---

## Prerequisites

| Requirement | Why |
|-------------|-----|
| Python 3.10+ | Scripts runtime |
| Claude Code CLI | To use as skills |
| QGenie CLI + API key | For natural-language input parsing |
| Kerberos ticket (`kinit`) | Orbit CR access |
| SSH key registered on Gerrit | Gerrit access |
| `GITHUB_TOKEN` env var | GitHub access (export before using) |

---

## Authentication — what goes where

**Nothing is ever stored in this repo or in config files.**

| Platform | How auth works |
|----------|---------------|
| Gerrit | SSH key — auto-detected from `~/.ssh/`; path stored in `~/.config/ucra/memory.json` (chmod 600) |
| GitHub | `export GITHUB_TOKEN=ghp_...` in your terminal — never written to any file |
| Orbit CR | Kerberos ticket — run `kinit` before querying |

---

## Update

```bash
cd qualcomm-claude-skills
git pull
```

Symlinks point into this directory, so the update is instant — no re-install needed.

---

## Contributing

1. Fork → branch → change
2. Test: `cd skills/unified-code-review-access && pip3 install pytest && pytest`
3. Open a PR — describe what you added or fixed

---

## Security

- All connectors are **read-only** — no approve / merge / abandon / comment is ever called
- `GITHUB_TOKEN` is never printed or logged — only its presence is checked
- SSH key contents are never read — only the path is passed to SSH
- No secrets in this repo; never commit credentials
