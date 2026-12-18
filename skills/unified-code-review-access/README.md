# unified-code-review-access

**See everything waiting on you across Gerrit, GitHub and Orbit CR — in one
place, in plain English.** Ask *"show my pending reviews"* and this tool
fetches your changes, PRs and CRs, figures out which ones actually need your
attention, and lists them. It is **read-only**: it never votes, comments,
merges, or changes anything.

**No config file editing required.** On first use it auto-detects your username
and credentials from your Kerberos ticket and SSH keys — the only thing it asks
you is your GitHub username (because that's a personal account that cannot be
guessed).

---

## Contents
1. [What you need first](#1-what-you-need-first)
2. [Install (one time)](#2-install-one-time)
3. [First use — auto-setup](#3-first-use--auto-setup)
4. [Ask questions in plain English](#4-ask-questions-in-plain-english)
5. [Where do my files go?](#5-where-do-my-files-go)
6. [Run it automatically every day (optional)](#6-run-it-automatically-every-day-optional)
7. [Share it with your team (host on GitHub)](#7-share-it-with-your-team-host-on-github)
8. [Troubleshooting](#8-troubleshooting)

---

## 1. What you need first
- A Linux machine with **Python 3.10+** and **git**.
- You must be able to run `kinit` (Kerberos login — available on all Qualcomm Linux machines).
- For GitHub: a personal access token with *read-only* scope (optional).
- Nothing else — no config files, no YAML editing.

## 2. Install (one time)
```bash
git clone <your-team-repo-url> ~/.claude/skills/unified-code-review-access
cd ~/.claude/skills/unified-code-review-access
python3 -m pip install -r requirements.txt
```
(If you have a zip, unzip it so you end up with
`~/.claude/skills/unified-code-review-access/`.)

## 3. First use — auto-setup

**If you are using this through Claude / QGenie:** just say
*"show my pending reviews"* — Claude will detect your credentials, ask you one
question (GitHub username), and immediately show your results. Done.

**If you prefer to run it directly from the terminal:**
```bash
cd ~/.claude/skills/unified-code-review-access/scripts
python3 setup.py
```
The setup wizard will:
1. Detect your corp username from your Kerberos ticket automatically
2. Find your SSH key automatically
3. Ask one question: *"Do you have a GitHub account to include?"*
4. Write `~/.config/ucra/memory.json` (chmod 600 — only readable by you)
5. Tell you it's ready

After that, just run queries — no setup ever again.

**What is auto-detected (zero input from you):**

| Info | Source |
|------|--------|
| Corp username | `klist` → Kerberos principal |
| Gerrit host | `review-android.quicinc.com:29418` (Qualcomm default) |
| SSH key | `~/.ssh/id_ed25519` / `id_ecdsa` / `id_rsa` (tried in order) |
| Orbit assignee | Same as corp username |
| Kerberos ticket | `klist -s` — valid or not, honestly reported |

**What you are asked once:**

| Info | Why |
|------|-----|
| GitHub username | Personal account; cannot be guessed from corp credentials |
| `GITHUB_TOKEN` | You create this once at github.com → Settings → Tokens |

## 4. Ask questions in plain English
```bash
cd ~/.claude/skills/unified-code-review-access/scripts
python3 query.py "show my pending reviews"
python3 query.py "did my patch get merged"
python3 query.py "my gerrit changes with CI failures"
python3 query.py "show all my open reviews"
python3 query.py "which are blocked"
```
Or through Claude / QGenie: just type the question naturally.

For a saved Excel dashboard:
```bash
python3 main.py              # builds tracker.xlsx in your current folder
python3 main.py --dry-run    # preview only, writes nothing
```

## 5. Where do my files go?
By default `tracker.xlsx`, `state.json`, and `tracker.log` are created **in
the folder you run from**. For cron use, set a fixed path in a config file:
```yaml
# config/config.yaml  (only needed for cron)
output:
  base_dir: /home/you/my-reviews
```

## 6. Run it automatically every day (optional)
For unattended daily runs you need a cron entry and a secrets env file.
See `config/crontab.example` for the exact line to add. For automatic
**Orbit** runs you also need a Kerberos *keytab* (because interactive tickets
expire after ~10h) — see `references/authentication.md`.

```bash
crontab -e      # add one line from config/crontab.example, then save
crontab -l      # confirm it's scheduled
crontab -e      # to remove it later: delete that line
```

## 7. Share it with your team (host on GitHub)
Safe to publish — no personal data lives in this repo. The `.gitignore` blocks
`memory.json`, tokens, keytabs, and generated output files.

```bash
cd ~/.claude/skills/unified-code-review-access
git init
git add .
git commit -m "unified-code-review-access skill"
# create an empty repo on GitHub first, then:
git remote add origin https://github.com/<org-or-you>/unified-code-review-access.git
git push -u origin main
```
Teammates clone your repo URL in step 2 and each run `setup.py` or just ask
Claude — they never touch your credentials.

## 8. Troubleshooting
- **"setup required"** → run `python3 setup.py` once first.
- **A platform shows BLOCKED** → the message names the exact fix.
  - Orbit BLOCKED → run `kinit` to refresh your Kerberos ticket.
  - GitHub BLOCKED → `export GITHUB_TOKEN=<your_token>`.
  - Gerrit BLOCKED → check that your SSH key path is correct.
- **Re-do setup** (e.g. to change your GitHub username):
  ```bash
  python3 setup.py --reset
  ```
- **Check what was auto-detected:**
  ```bash
  python3 setup.py --json
  ```
- **Full access check:**
  ```bash
  python3 preflight.py --live
  ```

Exit codes: `0` ok · `2` ran but one system failed · `1` could not start.

---

**Guarantees:** read-only everywhere · no secrets stored anywhere · no YAML
editing required · unreachable systems reported honestly, never faked.
