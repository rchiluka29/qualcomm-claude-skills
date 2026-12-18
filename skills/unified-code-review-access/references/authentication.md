# Authentication — per platform, honest by design

Each platform uses a different mechanism. The skill never assumes one method
works everywhere, and it validates credentials **before** running a connector
(`scripts/preflight.py`, module `tracker/auth.py`). No password, token, or
keytab *content* is ever stored by the skill — only env-var names and file paths.

## Gerrit — SSH key
- Account: `connectors.gerrit.user` or `$GERRIT_USER`.
- Key: `connectors.gerrit.ssh_key_file` or `$GERRIT_SSH_KEY_FILE`.
- **Gotcha that bites everyone here:** SSH authenticates from the *passwd* home
  (e.g. `/usr2/<user>/.ssh/`), not `$HOME`. If `$HOME` differs from the passwd
  home you can have two `id_ed25519` keys and SSH will silently use the wrong
  one → `Permission denied (publickey)`. Fix: set `ssh_key_file` to the absolute
  path of the authorized key.
- Preflight live probe: `ssh … gerrit version` (read-only).
- Validation: `check_gerrit(..., live=True)` → PASSED / BLOCKED.

## GitHub — read-only API token (PAT)
- Token: `$GITHUB_TOKEN` (name set by `connectors.github.token_env`). **Never**
  write the token into config or logs — the skill only reads the env var and
  reports its length, never its value.
- Scope: read-only (`repo:read` / `read:org` as needed). Classic or fine-grained.
- Preflight live probe: `GET /user` (confirms the token authenticates + prints
  the resolved login, so you catch a wrong-handle mismatch).
- Note: your GitHub username often differs from your corporate username (e.g. a
  personal GitHub account has a different handle). Put the GitHub handle in
  `identity.usernames` alongside your corporate username.

## Orbit CR — Kerberos (SPNEGO)
- Interactive: `/opt/quest/bin/kinit` creates a ticket (~10h lifetime) in a
  cache (e.g. `/tmp/krb5cc_<uid>`). Point `krb5ccname` at it or rely on
  `$KRB5CCNAME` / the default cache.
- The connector scrapes a per-session `applicationSourceToken` from the Orbit
  landing page and calls `POST /api/query/run` with `curl --negotiate -u :`
  (the one SPNEGO path proven to work on these hosts). Read-only.
- `tracker/auth.py::kerberos_ticket_status` uses `klist -s` to tell a *valid*
  ticket from an expired/absent one.

### Unattended Kerberos (cron) — keytab required, never faked
Interactive tickets expire (~10h), so cron needs a **keytab**:
```yaml
connectors:
  orbit_cr:
    kerberos:
      keytab: /home/<you>/.krb5/<you>.keytab   # path only; chmod 600
      principal: <you>@AP.QUALCOMM.COM
```
`run_daily.sh` (or `preflight.py --live --allow-kinit`) runs `kinit -k -t <keytab>`
to refresh the ticket before querying.

**Honesty guarantee:** if no valid ticket exists AND no keytab is configured (or
the keytab file is missing), `ensure_kerberos()` reports Orbit **BLOCKED** with
the exact missing requirement — it does not pretend auth works. Example output:

```
no valid Kerberos ticket (no ticket cache)
  -> interactive: run `/opt/quest/bin/kinit`. unattended/cron: configure
     kerberos.keytab — none is configured, so unattended auth is NOT available.
```

Creating a keytab is an IT/admin step (e.g. via `ktutil` or an IT-provided
keytab); this skill does not create one for you.

## What preflight reports
`python3 preflight.py --config ../config/config.yaml --live` prints the
environment facts and a matrix row per platform:
`auth method · read access · write access · unattended execution · validation
status`, where validation is **PASSED** (verified), **BLOCKED** (could not
verify — treated as not-ready), or **CONFIGURED (not probed)** for offline runs.
