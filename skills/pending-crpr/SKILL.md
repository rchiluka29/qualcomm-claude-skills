---
name: pending-crpr
description: >
  Show your pending code reviews and bug reports across Gerrit, GitHub, and
  Orbit CR — just ask in plain English. No config files, no YAML, no setup
  wizard. Auto-detects your Kerberos username and SSH key; asks only for what
  it cannot find (usually just your GitHub handle, once). Understands any
  phrasing: "show my pending CRs", "any gerrit changes waiting on me",
  "what PRs need my review", "show everything open". QGenie-powered,
  read-only everywhere. Tag with /pending-crpr to force this skill.
---

# pending-crpr

**Conversational. QGenie-powered. Read-only. No config files.**

---

## HOW CLAUDE MUST HANDLE THIS SKILL

### Step 1 — Understand what the user wants

Read the user's message and determine:
- **Which platforms** they care about: Gerrit, GitHub, Orbit CR, or all three
- **What kind of items**: pending/open, action required, waiting for review,
  CI failures, merged/completed, all

Use QGenie chat if the intent is ambiguous.

Platform keyword hints:
- Gerrit → "gerrit", "change", "patch", "CL", "code review", "submit"
- GitHub → "github", "PR", "pull request"
- Orbit CR → "CR", "orbit", "bug", "defect", "ticket"
- All → "everything", "all", "across all", "all three"

---

### Step 2 — Collect credentials (ask ONLY what is missing)

For each platform the user asked about, check what you already know in this
conversation AND what can be auto-detected. Then ask only for the gaps.

**Auto-detection (try first — no asking needed):**
```bash
cd <skill_base_dir>/scripts
python3 query.py --detect-only
```
This prints a JSON block with what was auto-detected from Kerberos, SSH, and
ucra memory. Fields to look for:
- `gerrit.detected_user` / `orbit_cr.detected_user` — corp username from Kerberos
- `gerrit.detected_ssh_key` — SSH key found in `~/.ssh`
- `github.token_present` — whether `GITHUB_TOKEN` is set in env
- `github.detected_handle` — GitHub handle from ucra memory (if previously set up)
- `kerberos.valid` — whether a live Kerberos ticket exists (needed for Orbit CR)

**Credential requirements per platform:**

| Platform | Required | Optional | Auto-detectable? |
|----------|----------|----------|-----------------|
| Gerrit | username, host | SSH key path | username from Kerberos; key from ~/.ssh |
| GitHub | token (`GITHUB_TOKEN`), handle | — | token presence only; handle must be asked |
| Orbit CR | username | Kerberos ticket | username from Kerberos; ticket from klist |

**Rules for asking:**
- **ONLY ask about platforms the user actually requested.** If the user asked
  about CRs only, do NOT ask about GitHub. If they asked about Gerrit only,
  do NOT ask about Orbit CR. Never treat a missing credential for an
  unrequested platform as a blocker.
- Ask for ALL missing creds (for requested platforms only) in ONE message.
- Accept any phrasing — QGenie parses it. "my login is rchiluka",
  "it's rchiluka", "use rchiluka@qti..." all work.
- If the user has MULTIPLE accounts for a platform (e.g. two Gerrit instances
  or two GitHub handles), accept a comma-separated list:
  "rchiluka, sbojja" → query both.
- For GitHub token: it is saved during install. If still missing, tell the
  user to run: `echo 'ghp_...' > ~/.config/ucra/github_token && chmod 600 ~/.config/ucra/github_token`
- If the user says "skip [platform]", honour it — don't ask again.
- If ALL credentials for the requested platforms are already detected → go
  straight to Step 3. Do NOT ask anything.

**Example first-ask message (all platforms, nothing known):**
> "To fetch your reviews I need a few details:
> - **Gerrit**: what is your Gerrit username? (SSH key path is optional —
>   I'll try ~/.ssh/id_ed25519 by default)
> - **GitHub**: what is your GitHub username? Also make sure
>   `GITHUB_TOKEN` is exported in your terminal.
> - **Orbit CR**: what is your corp username for Orbit?
>   (Same as your Kerberos login, usually)
>
> You can answer all at once, e.g.:
> 'Gerrit: rchiluka, SSH key: /usr2/rchiluka/.ssh/id_ed25519,
>  GitHub: rchiluka29, Orbit: rchiluka'"

---

### Step 3 — Run the query

Once you have credentials, build the command and run it:

```bash
cd <skill_base_dir>/scripts
python3 query.py \
  [--gerrit-user <user>]           \
  [--gerrit-host <host>]           \
  [--gerrit-key  <key_path>]       \
  [--github-handle <gh_user>]      \
  [--orbit-user  <user>]           \
  [--platforms gerrit,github,orbit_cr]  \
  [--intent <action_required|all_open|merged|ci_failed|waiting>] \
  "<the user's original question>"
```

- `--platforms` only lists the platforms the user asked about
- `--intent` maps from the user's question (see intent table below)
- `GITHUB_TOKEN` is read from the environment automatically
- Multiple users per platform: `--gerrit-user "rchiluka,sbojja"` (comma-separated)

**Intent mapping:**

| User says | --intent |
|-----------|----------|
| pending / needs attention / open | action_required |
| everything / all / show all | all_open |
| waiting for review / to review | waiting |
| merged / submitted / done | merged |
| CI failed / failing | ci_failed |
| blocked | blocked |
| (default if unclear) | action_required |

---

### Step 4 — Present results conversationally

Take the output from `query.py` and present it in plain English. Do NOT
just dump the raw JSON. Format like:

> **Gerrit (3 items)**
> - [ACTION REQUIRED] Change 12345 — "Fix audio path null deref" — idle 3 days,
>   CI failed · review-android.quicinc.com/c/+/12345
> - [WAITING FOR REVIEW] Change 11200 — "Add HAL support for codec X" —
>   waiting 7 days · <url>
>
> **GitHub (1 item)**
> - [ACTION REQUIRED] PR #88 in platform/audio — "Update mixer routing" —
>   changes requested by reviewer · <url>
>
> **Orbit CR (2 items)**
> - [ACTION REQUIRED] CR 4528209 — "Audio HAL crash on resume" — Priority 1,
>   idle 2 days · orbit/CR/4528209
> - [WAITING] CR 3881923 — "Bluetooth volume step issue" — idle 12 days · <url>

If a platform is **BLOCKED** (auth failed), say so clearly:
> **Orbit CR — BLOCKED**: No valid Kerberos ticket. Run `kinit` and ask again.

---

### Step 5 — Follow-up questions

After showing results, offer a natural follow-up:
> "Want me to filter these further, or show details on any specific item?"

If the user asks about a specific item ("tell me more about CR 4528209"),
re-run with `--platforms orbit_cr --item 4528209`.

---

## Multiple accounts support

If the user says "fetch for both rchiluka and sbojja on Gerrit":
- Pass `--gerrit-user "rchiluka,sbojja"` to query.py
- Results are grouped and labelled by username

---

## Security restrictions (absolute — never override)
- Read-only — no approve/merge/abandon/comment/vote is ever called
- `GITHUB_TOKEN` value is never printed or logged — only presence checked
- SSH key contents never read — only the path is passed to SSH
- Never store credentials in any file from this skill

---

## References
- `references/platforms.md` — per-platform credential details and hints
- Connectors reused from: `unified-code-review-access/scripts/tracker/connectors/`
