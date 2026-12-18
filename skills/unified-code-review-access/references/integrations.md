# Integrations

All connectors are **read-only**. None calls a write/mutation endpoint.

## Gerrit (implemented)

- **Method:** SSH `gerrit query --format=JSON --current-patch-set --submit-records`.
- **Identity/auth:** `GERRIT_USER`, `GERRIT_SSH_KEY_FILE` (same as `gerrit-status`
  / `upload-fix`). Host/port are set in config (`connectors.gerrit.host/port`);
  there is no built-in default — you must configure your Gerrit host.
- **Scoping:** queries use `owner:self` / `reviewer:self`, so Gerrit returns only
  your changes; the matcher then decides OWNER vs REVIEWER.
- **Pagination:** `limit:N` per query (default 25 for merged). Open set is small.
- **Rate limits:** SSH query is light; one call per configured query per run.
- **Not sourced via SSH:** unresolved-comment counts and "new patchset since my
  review" need the REST `/comments` + `/detail` endpoints — left out of v1 to
  keep it SSH-only. `has_unresolved_comments` stays unset (None) until added.

## GitHub (implemented)

- **Method:** REST. `/search/issues` to scope (`author:@me`,
  `review-requested:@me`, `assignee:@me`); then per-PR `/pulls/{n}`,
  `/pulls/{n}/reviews`, `/commits/{sha}/status` for signals.
- **Auth:** PAT in env `GITHUB_TOKEN`. Scopes: `repo` (read) / `read:org` for
  private repos; `public_repo` read is enough for public. **Read-only use.**
- **API base:** `https://api.github.com` or `https://<ghe-host>/api/v3`.
- **Rate limits:** 5000 req/hr authenticated; search 30 req/min. Detail fetch is
  ~3 calls/PR — fine for personal scope. `fetch_details: false` to stay search-only.
- **Pagination:** `per_page` up to 100; v1 reads first page (raise `max_items`).
- **Degradation:** any detail-fetch failure → `source_complete=False` →
  NEEDS_VERIFICATION (never a false "completed").

## Orbit CR (configurable — UNVERIFIED)

- **Status:** generic JSON-over-HTTP adapter. The real Orbit CR REST surface is
  **not known** to this skill, so nothing is hardcoded and every result is tagged
  UNVERIFIED until you confirm endpoints.
- **To wire it:** set `base_url`, `list_path`, `token_env`, a `query` (with `$me`),
  and a `field_map` (dotted paths → normalized fields). See `config.example.yaml`.
- **Auth:** bearer token in the env var named by `token_env`.
- **Relationship:** `assignee` match → ASSIGNEE; `reporter` match → OWNER.
- **Open questions to confirm before trusting CR data:** exact list endpoint &
  query params, identity field names, status vocabulary (for blocked/completed),
  pagination scheme, auth method (bearer vs SSO/cookie).

## Email (disabled in v1)

- **SMTP backend:** stdlib `smtplib`; host/port in config, creds in env
  (`TRACKER_SMTP_USER` / `TRACKER_SMTP_PASSWORD`).
- **Microsoft Graph backend:** stub only. Needs an Azure app registration with
  `Mail.Send`, OAuth token acquisition, and corporate approval. Implement token
  flow before enabling.
- **Triple gate to send:** `output.mode` ∈ {email, both} **and** `email.enabled:
  true` **and** `TRACKER_EMAIL_AUTHORIZED=1`.
