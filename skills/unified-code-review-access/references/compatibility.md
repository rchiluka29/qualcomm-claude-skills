# Compatibility matrix, validation report & known limitations

This skill does **not** claim universal compatibility. The results below were
produced by running the skill on the development host (via
`python3 preflight.py --live` and live connector runs). Re-run preflight on any
new host to regenerate this for your environment.

## Environment requirements
| Component | Required / Notes |
|-----------|--------|
| OS / shell | Linux or macOS, bash |
| Python | 3.10+ |
| ssh (OpenSSH) | present — for Gerrit |
| curl | present, **GSS-API/SPNEGO** required — for Orbit Kerberos (`curl --negotiate`) |
| kinit / klist | present — for Orbit; Quest/VAS build at `/opt/quest/bin` preferred on Qualcomm Linux |
| cron | optional — for unattended runs |
| Python deps | `requests`, `pyyaml`, `openpyxl` — installed via `pip install -r requirements.txt` |

Run `python3 scripts/preflight.py --config config/config.yaml --live` to generate the matrix for **your** host and credentials.

## Compatibility matrix (reference — replace with your own preflight output)
| Platform | Auth method | Read access | Write access | Unattended execution | Validation |
|----------|-------------|-------------|--------------|----------------------|------------|
| Gerrit   | SSH key | yes | none (read-only by design) | yes — SSH key, no ticket expiry | **PASSED** — validated by maintainer; run preflight to verify yours |
| GitHub   | API token (read-only PAT) | yes | none (read-only by design) | yes — PAT in env | **PASSED** — validated by maintainer; run preflight to verify yours |
| Orbit CR | Kerberos (SPNEGO) | yes | none (read-only by design) | **only via keytab** (ticket expires ~10h) | **PASSED** — validated by maintainer; run preflight to verify yours |

All three platforms were validated live and PASSED. Write access is "none" on
every row **by design** — this tool never writes.

## Negative / honesty validations (also PASSED)
These confirm the skill tells the truth when access is missing — it never fakes
success or treats an outage as "all done":
| Scenario | Expected | Result |
|----------|----------|--------|
| `GITHUB_TOKEN` unset | GitHub **BLOCKED** with remediation | PASSED — "env GITHUB_TOKEN not set → export …" |
| Kerberos cache missing, no keytab | Orbit **BLOCKED**, exact missing requirement | PASSED — "no valid Kerberos ticket … configure kerberos.keytab — none is configured, so unattended auth is NOT available" |
| Orbit queried with a bad/expired ticket | connector **fails loudly** (not "0 CRs / all closed") | PASSED — `ok=False`, HTTP 401 surfaced; prior CRs preserved |
| Keytab path configured but file absent | report exact missing path | PASSED — unit test asserts the path appears in the message |

## Pipeline validations (PASSED)
| Check | Result |
|-------|--------|
| Unit + integration tests | **54 passed** (`pytest`) incl. connector normalization, classification, change-detection, Excel, query intents, auth honesty |
| Unified NL query (all 3 live) | 94 items fetched, classified, ordered action-first |
| Scoped query ("did my patch merge" → Gerrit) | 25 merged changes, Gerrit only |
| Full run | exit 0; wrote `tracker.xlsx` + `state.json` + `tracker.log`; email correctly disabled |
| Dry-run | fetch+classify+digest, no writes |
| Cron wrapper (`run_daily.sh`) | exit 0; lock + preflight + retry; 2nd run → "0 new" (dedupe works); honest "no keytab" log line |

## Known limitations
- **Orbit unattended needs a keytab.** Interactive `kinit` tickets last ~10h, so
  cron without a keytab will BLOCK Orbit once the ticket expires. Creating a
  keytab is an IT/admin step; the skill does not create one.
- **Orbit MODE C depends on the Sequoia Web SPA internals** (`/api/query/run`
  payload + scraped `applicationSourceToken`). This is reverse-engineered, not a
  documented API; it may change. Fallbacks: MODE A (QSWAT per-CR summary) and
  MODE B (generic REST adapter).
- **Orbit hostnames are site-specific** (`orbit` / `orbit-sd`); override via
  `orbit_landing_url` / `orbit_query_url` on other sites.
- **`curl` must be built with GSS-API/SPNEGO** for Orbit; preflight reports this.
- **GitHub Enterprise** needs `api_base` set to the GHE API; only public
  github.com was live-tested here.
- **Identity matching is exact** (case-insensitive), never fuzzy — list every
  handle variant you use across platforms (GitHub handles often differ from
  corporate usernames; list both under `identity.usernames`).
- **Gerrit SSH key path**: SSH uses the passwd home, not `$HOME`; pin an absolute
  `ssh_key_file` (see `authentication.md`).
- **Email** is off by default and only SMTP is implemented; the Graph backend is
  a guarded stub.

## Regenerate for your host
```bash
cd scripts
python3 preflight.py --config ../config/config.yaml --live        # human-readable
python3 preflight.py --config ../config/config.yaml --live --json # machine-readable
```
A platform that cannot be verified is reported **BLOCKED**, never PASSED.
