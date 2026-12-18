"""
Orbit CR connector — automatic discovery + fallbacks, all read-only.

Qualcomm's Orbit CR system is a Kerberos/SSO-protected ASP.NET app. This
connector supports several ways to get CR data; nothing here ever writes to
Orbit (no create/comment/vote/status change — reads only):

  MODE C — authenticated Orbit query by assignee  (PREFERRED, auto-discovery)
    Runs Orbit's own saved-query engine to list every CR where you are the
    Assignee (and optionally the Reporter), so you never maintain a manual
    list — new CRs assigned to you appear automatically. It:
      1. GETs the Orbit landing page and scrapes the per-session
         ``applicationSourceToken`` from the HTML.
      2. POSTs ``/api/query/run`` on the query host (orbit-sd) with a
         Projection + Predicate (``Assignee Equals <username>``) and reads the
         structured Results (real Status / Severity / Priority / dates).
    Auth is Kerberos (SPNEGO). We shell out to ``curl --negotiate -u :`` because
    it is the one mechanism proven to work here and keeps us stdlib-only.
    Requires a valid Kerberos ticket (``kinit``); if none is present the
    connector FAILS (so items are never treated as disappeared/completed).

  MODE A — QSWAT summary watch-list  (fallback, no credentials needed)
    The QSWAT Gen-AI service ``POST /api/v1/summarizecr?crId=N`` returns an AI
    summary per CR. It cannot discover which CRs are yours, so you give it CR
    numbers via ``watch_crs``. Summary only (no status/assignee).

  MODE B — generic JSON/HTTP REST adapter  (for a future documented REST API)
    Config-driven (``base_url`` + ``field_map``), also testable via ``fixture_file``.

Config example (connectors.orbit_cr) — MODE C (recommended):
  enabled: true
  mode: orbit_query                      # auto | orbit_query | qswat | rest
  assignee_usernames: [<your-username>]  # default: your identity usernames
  # reporter_usernames: [<your-username>] # also track CRs you filed (OWNER)
  # orbit_landing_url: https://orbit/
  # orbit_query_url:  https://orbit-sd/api/query/run
  # application_source: Sequoia Web
  # krb5ccname: /tmp/krb5cc_<uid>        # else uses $KRB5CCNAME / default cache
  # completed_statuses: [Closed, CannotDuplicate, Duplicate, NotAProblem, ...]
  # blocked_statuses:  [OnHold, Blocked]
  # max_items: 200

Config example — MODE A (QSWAT watch-list):
  enabled: true
  mode: qswat
  watch_crs: [3881923, 4528209]
  watch_relationship: monitoring

Offline/testing: set ``fixture_file`` to JSON: {"records": [ {...}, ... ]}
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ..identity import IdentityMatcher
from ..models import Platform, Relationship, WorkItem
from .base import Connector, ConnectorResult

UNVERIFIED_NOTE = ("UNVERIFIED Orbit CR adapter — confirm API endpoints & field_map "
                   "before trusting CR data")

# QSWAT Gen-AI service — same endpoint used by the audio-triage skills' fetch_cr.py.
QSWAT_BASE_DEFAULT = ("https://qswat-aiintegrationservices-prd.sdprd.oks."
                      "drekar.qualcomm.com")
QSWAT_NOTE = ("CR summary from QSWAT Gen-AI service (summarizecr). This API "
              "returns a summary only — status/assignee are NOT available, so "
              "verify progress/ownership in Orbit directly.")
ORBIT_CR_URL = "https://orbit/CR/{id}"

# ----- MODE C (authenticated Orbit query) defaults -------------------------
ORBIT_LANDING_DEFAULT = "https://orbit/"
ORBIT_QUERY_URL_DEFAULT = "https://orbit-sd/api/query/run"
APPLICATION_SOURCE_DEFAULT = "Sequoia Web"
_TOKEN_RE = re.compile(r'applicationSourceToken\s*=\s*"([^"]+)"')
# Orbit statuses that mean the CR is finished (lower-cased, spaces stripped).
COMPLETED_STATUSES_DEFAULT = {
    "closed", "cannotduplicate", "duplicate", "notaproblem", "notreproducible",
    "verified", "resolved", "rejected", "withdrawn", "cancelled", "canceled",
}
BLOCKED_STATUSES_DEFAULT = {"onhold", "blocked", "waiting", "deferred"}
# Projection columns we request (names validated against the Orbit field catalog).
_PROJECTION_FIELDS = [
    ("ChangeRequestNumber", "Numeric"), ("Title", "String"), ("Status", "String"),
    ("Severity", "String"), ("Priority", "Numeric"), ("CrType", "String"),
    ("Assignee", "String"), ("Reporter", "String"), ("CreatedOn", "DateTime"),
    ("CrLastModifiedDate", "DateTime"), ("CrLastModifiedBy", "String"),
]

_RELATIONSHIP_MAP = {
    "monitoring": Relationship.MONITORING,
    "assignee": Relationship.ASSIGNEE,
    "owner": Relationship.OWNER,
}


def _dig(obj: Any, dotted: str) -> Any:
    """Follow a dotted path like 'reporter.username' through nested dicts."""
    cur = obj
    for part in dotted.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _orbit_field(name: str, ftype: str = "String", value_input: str = "None") -> Dict[str, Any]:
    """A minimal-but-complete Orbit query Field object (server fills the rest)."""
    return {
        "Name": name, "Alias": name, "ValueInput": value_input, "FieldType": ftype,
        "SortProxyName": name, "OrbitFieldName": None, "Category": None,
        "PrismFieldName": None, "PrismDisplayFieldName": None, "FieldValue": None,
        "IsCustom": False, "DependentField": None, "Disabled": False,
        "PlannedForDeprecation": False, "NestedFieldCommandName": None,
    }


def _to_iso(raw: Any) -> Optional[str]:
    """Parse Orbit date strings (e.g. '6/7/2013 5:43:00 PM') to ISO-8601."""
    if not raw:
        return None
    s = str(raw).strip()
    for fmt in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %I:%M %p",
                "%m/%d/%Y %H:%M", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            continue
    # Already ISO-ish? hand it back untouched; _days_since will try fromisoformat.
    return s


class OrbitCRConnector(Connector):
    name = "orbit_cr"

    def __init__(self, settings: Dict[str, Any], matcher: IdentityMatcher):
        super().__init__(settings, matcher)
        self.mode = str(settings.get("mode", "auto")).lower().strip()
        self.identities = settings.get("_identities", [])  # injected by orchestrator
        self.fixture_file = settings.get("fixture_file")

        # ---- MODE C (authenticated Orbit query) ----
        self.orbit_landing_url = settings.get("orbit_landing_url", ORBIT_LANDING_DEFAULT)
        self.orbit_query_url = settings.get("orbit_query_url", ORBIT_QUERY_URL_DEFAULT)
        self.application_source = settings.get("application_source", APPLICATION_SOURCE_DEFAULT)
        self.krb5ccname = settings.get("krb5ccname") or os.environ.get("KRB5CCNAME", "")
        # Usernames to query. Explicit config wins; else identity usernames
        # (identities without an '@' — emails won't match an Orbit handle).
        self.assignee_usernames = [str(u).strip() for u in
                                   (settings.get("assignee_usernames") or []) if str(u).strip()]
        self.reporter_usernames = [str(u).strip() for u in
                                   (settings.get("reporter_usernames") or []) if str(u).strip()]
        if not self.assignee_usernames:
            self.assignee_usernames = [i for i in self.identities if i and "@" not in i]
        self.orbit_completed = {self._norm(s) for s in settings.get("completed_statuses", [])} \
            or set(COMPLETED_STATUSES_DEFAULT)
        self.orbit_blocked = {self._norm(s) for s in settings.get("blocked_statuses", [])} \
            or set(BLOCKED_STATUSES_DEFAULT)
        self.max_items = int(settings.get("max_items", 200))
        self.http_timeout = int(settings.get("http_timeout", 45))

        # ---- MODE A (QSWAT watch-list) ----
        self.watch_crs = [str(c).strip() for c in (settings.get("watch_crs") or [])
                          if str(c).strip()]
        self.qswat_base_url = (settings.get("qswat_base_url")
                               or QSWAT_BASE_DEFAULT).rstrip("/")
        self.watch_relationship = _RELATIONSHIP_MAP.get(
            str(settings.get("watch_relationship", "monitoring")).lower(),
            Relationship.MONITORING)

        # ---- MODE B (generic REST adapter) ----
        self.base_url = (settings.get("base_url") or "").rstrip("/")
        self.list_path = settings.get("list_path", "/crs")
        self.token_env = settings.get("token_env", "ORBIT_CR_TOKEN")
        self.token = os.environ.get(self.token_env, "")
        self.query = settings.get("query", {}) or {}
        self.field_map = settings.get("field_map", {}) or {}
        self.blocked_statuses = {s.lower() for s in settings.get("blocked_statuses", [])}
        self.completed_statuses = {s.lower() for s in settings.get("completed_statuses", [])}

    @staticmethod
    def _norm(s: Any) -> str:
        return "".join(str(s).lower().split())

    # --------------------------------------------------------------- dispatch
    def fetch(self) -> ConnectorResult:
        # Fixture always wins (offline tests).
        if self.fixture_file:
            try:
                records = json.load(open(self.fixture_file, encoding="utf-8")).get("records", [])
            except Exception as exc:  # noqa: BLE001
                return self._fail(f"fixture load failed: {exc}")
            return self._normalize_all(records, UNVERIFIED_NOTE)

        mode = self.mode
        if mode == "auto":
            if self.assignee_usernames or self.reporter_usernames:
                mode = "orbit_query"
            elif self.watch_crs:
                mode = "qswat"
            elif self.base_url and self.token:
                mode = "rest"
            else:
                return self._not_configured(
                    "Orbit CR not configured: set assignee_usernames (auto-discovery), "
                    "watch_crs (QSWAT), or base_url+token (REST). Skipped.")

        if mode == "orbit_query":
            # Auto-refresh Kerberos ticket from keytab if available
            try:
                from tracker.credentials import auto_kinit
                username = (self.assignee_usernames or self.reporter_usernames or [""])[0]
                auto_kinit(username)
            except Exception:
                pass
            return self._fetch_orbit_query()
        if mode == "qswat":
            return self._fetch_qswat()
        if mode == "rest":
            return self._fetch_rest()
        return self._fail(f"unknown orbit_cr mode: {self.mode!r}")

    # ============================================================= MODE C
    def _fetch_orbit_query(self) -> ConnectorResult:
        """List CRs where you are Assignee (and optionally Reporter) via Orbit's
        query engine. Read-only. Fails loudly if Kerberos auth is unavailable so
        the orchestrator never mistakes an auth outage for 'all CRs closed'."""
        targets = [(u, Relationship.ASSIGNEE, "Assignee") for u in self.assignee_usernames]
        targets += [(u, Relationship.OWNER, "Reporter") for u in self.reporter_usernames]
        if not targets:
            return self._not_configured(
                "orbit_cr MODE C: no assignee_usernames/reporter_usernames and no "
                "identity usernames to query. Skipped.")

        try:
            token = self._scrape_app_token()
        except Exception as exc:  # noqa: BLE001
            return self._fail(
                f"Orbit auth/token fetch failed ({exc}). Ensure a Kerberos ticket "
                "exists (run: /opt/quest/bin/kinit). CR data left unchanged this run.")

        items: List[WorkItem] = []
        seen: set = set()
        errors: List[str] = []
        for username, relationship, field_name in targets:
            try:
                rows = self._run_query(token, field_name, username)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{field_name}={username}: {exc}")
                continue
            for rec in rows:
                item = self._normalize_orbit_row(rec, relationship)
                if item is None or item.key in seen:
                    continue
                seen.add(item.key)
                items.append(item)

        # If every query errored (e.g. token expired mid-run), report failure so
        # previously-seen CRs are not treated as disappeared.
        if errors and not items:
            return self._fail("Orbit query failed for all identities: " + "; ".join(errors))
        note = (f"Orbit auto-discovery: {len(items)} CR(s) via /api/query/run "
                f"(assignee={','.join(self.assignee_usernames) or '-'}"
                + (f", reporter={','.join(self.reporter_usernames)}" if self.reporter_usernames else "")
                + ").")
        if errors:
            note += " | partial: " + "; ".join(errors)
        return ConnectorResult(name=self.name, items=items, ok=True, note=note)

    def _curl(self, url: str, method: str = "GET",
              data: Optional[bytes] = None, extra_headers: Optional[Dict[str, str]] = None
              ) -> str:
        """Kerberos-authenticated HTTP via curl --negotiate. Returns the body or
        raises on transport / non-2xx. We use curl because it is the SPNEGO path
        proven to work on this host and needs no third-party Python package."""
        cmd = ["curl", "-sS", "-L", "--negotiate", "-u", ":",
               "-m", str(self.http_timeout), "-X", method,
               "-w", "\n%{http_code}"]
        for k, v in (extra_headers or {}).items():
            cmd += ["-H", f"{k}: {v}"]
        if data is not None:
            cmd += ["-H", "Content-Type: application/json", "--data-binary", "@-"]
        cmd.append(url)
        env = dict(os.environ)
        if self.krb5ccname:
            env["KRB5CCNAME"] = (self.krb5ccname if self.krb5ccname.startswith("FILE:")
                                 or ":" in self.krb5ccname else f"FILE:{self.krb5ccname}")
        proc = subprocess.run(cmd, input=data, env=env, capture_output=True,
                              timeout=self.http_timeout + 10)
        out = proc.stdout.decode("utf-8", "replace")
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", "replace").strip()
            raise RuntimeError(f"curl exit {proc.returncode}: {err[:200]}")
        body, _, code = out.rpartition("\n")
        code = code.strip()
        if not code.isdigit() or not (200 <= int(code) < 300):
            raise RuntimeError(f"HTTP {code or '???'}: {body[:200]}")
        return body

    def _scrape_app_token(self) -> str:
        html = self._curl(self.orbit_landing_url, "GET",
                          extra_headers={"applicationSource": self.application_source})
        m = _TOKEN_RE.search(html)
        if not m:
            raise RuntimeError("applicationSourceToken not found on landing page")
        return m.group(1)

    def _run_query(self, token: str, field_name: str, value: str) -> List[Dict[str, Any]]:
        leaf = {
            "Field": _orbit_field(field_name, "String", "UserName"),
            "FieldValue": [value], "FilterOperator": "Equals", "Operands": None,
            "LogicalOperator": "And", "SubqueryOperator": "Except", "IsSubquery": False,
        }
        predicate = {
            "Field": None, "FieldValue": None, "FilterOperator": "Equals",
            "Operands": [leaf], "LogicalOperator": "And",
            "SubqueryOperator": "Except", "IsSubquery": False,
        }
        projection = [_orbit_field(n, t) for n, t in _PROJECTION_FIELDS]
        payload = {
            "Query": {"Predicate": predicate, "Projection": projection,
                      "SortCriterias": [], "RestrictResultSetByDate": False},
            "Page": 1, "PageSize": self.max_items,
        }
        headers = {"applicationSource": self.application_source,
                   "applicationSourceToken": token}
        body = self._curl(self.orbit_query_url, "POST",
                          data=json.dumps(payload).encode("utf-8"), extra_headers=headers)
        data = json.loads(body)
        if not data.get("IsSuccess", False):
            raise RuntimeError(data.get("Message") or "query returned IsSuccess=false")
        content = data.get("Content") or {}
        return content.get("Results", []) or []

    def _normalize_orbit_row(self, rec: Dict[str, Any],
                             relationship: Relationship) -> Optional[WorkItem]:
        cr = rec.get("ChangeRequestNumber")
        if cr is None:
            return None
        cr = "".join(ch for ch in str(cr) if ch.isdigit())
        if not cr:
            return None
        status = str(rec.get("Status") or "")
        status_n = self._norm(status)
        severity = str(rec.get("Severity") or "")
        priority = rec.get("Priority")
        cr_type = str(rec.get("CrType") or "")
        bits = [b for b in (f"Status: {status}" if status else "",
                            f"Severity: {severity}" if severity and severity != "None" else "",
                            f"Type: {cr_type}" if cr_type else "") if b]
        return WorkItem(
            platform=Platform.ORBIT_CR,
            item_id=cr,
            project=cr_type,
            title=str(rec.get("Title") or f"CR {cr}").strip()[:200],
            url=ORBIT_CR_URL.format(id=cr),
            relationship=relationship,
            raw_status=status,
            last_activity=_to_iso(rec.get("CrLastModifiedDate") or rec.get("CreatedOn")),
            last_actor=str(rec.get("CrLastModifiedBy") or ""),
            latest_update="; ".join(bits),
            signals={
                "status_raw": status,
                "completed": status_n in self.orbit_completed,
                "blocked": status_n in self.orbit_blocked,
                "severity": severity,
                "priority": priority,
                "cr_type": cr_type,
            },
            notes="",
            source_complete=True,
        )

    # ============================================================= MODE A
    def _fetch_qswat(self) -> ConnectorResult:
        if not self.watch_crs:
            return self._not_configured(
                "orbit_cr MODE A (qswat): set watch_crs to the CR numbers to track. Skipped.")
        items, errors, seen = [], [], set()
        for cr in self.watch_crs:
            try:
                item = self._fetch_qswat_cr(cr)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"CR {cr}: {exc}")
                continue
            if item is None or item.key in seen:
                continue
            seen.add(item.key)
            items.append(item)
        if errors and not items:
            return self._fail("QSWAT summarizecr failed for all watched CRs: "
                              + "; ".join(errors))
        note = QSWAT_NOTE
        if errors:
            note += " | partial: " + "; ".join(errors)
        return ConnectorResult(name=self.name, items=items, ok=True, note=note)

    def _fetch_qswat_cr(self, cr_number: str) -> Optional[WorkItem]:
        """POST /api/v1/summarizecr?crId=N and build a WorkItem from the summary.
        Read-only; uses stdlib urllib so no third-party dependency is required."""
        digits = "".join(ch for ch in cr_number if ch.isdigit())
        if not digits:
            return None
        url = f"{self.qswat_base_url}/api/v1/summarizecr?crId={digits}"
        req = urllib.request.Request(url, method="POST",
                                     headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 (https, fixed host)
            body = resp.read().decode("utf-8", "replace").lstrip("﻿")
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            data = {"Summary": body} if len(body) > 50 else {}

        summary = ""
        for key in ("Summary", "summary"):
            if isinstance(data.get(key), str):
                summary = data[key].strip()
                break
        if not summary:
            for val in data.values():
                if isinstance(val, str) and len(val) > 50:
                    summary = val.strip()
                    break
        title = f"CR {digits}"
        if summary:
            first = summary.splitlines()[0].strip().lstrip("*# ").strip()
            if len(first) > 10:
                title = first[:160]

        return WorkItem(
            platform=Platform.ORBIT_CR,
            item_id=digits,
            project="",
            title=title,
            url=ORBIT_CR_URL.format(id=digits),
            relationship=self.watch_relationship,
            raw_status="",
            last_activity=None,
            last_actor="",
            latest_update=summary[:2000],
            signals={"status_raw": "", "summary_only": True},
            notes="",
            source_complete=True,
        )

    # ============================================================= MODE B
    def _fetch_rest(self) -> ConnectorResult:
        if not self.base_url or not self.token:
            return self._not_configured(
                f"orbit_cr MODE B (rest): set base_url + env {self.token_env!r}. Skipped.")
        try:
            records = self._load_from_api()
        except Exception as exc:  # noqa: BLE001
            return self._fail(str(exc))
        return self._normalize_all(records, UNVERIFIED_NOTE)

    def _normalize_all(self, records: List[Dict[str, Any]], note: str) -> ConnectorResult:
        if not self.field_map:
            return self._fail("orbit_cr.field_map not set — cannot normalize records")
        items, seen = [], set()
        for rec in records:
            item = self._normalize(rec)
            if item is None or item.key in seen:
                continue
            seen.add(item.key)
            items.append(item)
        return ConnectorResult(name=self.name, items=items, ok=True, note=note)

    def _load_from_api(self) -> List[Dict[str, Any]]:
        import requests

        session = requests.Session()
        session.headers.update({"Authorization": f"Bearer {self.token}",
                                "Accept": "application/json"})
        params = {}
        me = self.identities[0] if self.identities else ""
        for k, v in self.query.items():
            params[k] = me if v == "$me" else v
        r = session.get(f"{self.base_url}{self.list_path}", params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list):
            return data
        for key in ("records", "results", "data", "items"):
            if isinstance(data.get(key), list):
                return data[key]
        return []

    def _normalize(self, rec: Dict[str, Any]) -> Optional[WorkItem]:
        fm = self.field_map
        cr_id = _dig(rec, fm.get("id", "id"))
        if cr_id is None:
            return None
        cr_id = str(cr_id)

        reporter = _dig(rec, fm["reporter"]) if fm.get("reporter") else None
        assignee = _dig(rec, fm["assignee"]) if fm.get("assignee") else None

        if self.matcher.matches(assignee):
            relationship = Relationship.ASSIGNEE
        elif self.matcher.matches(reporter):
            relationship = Relationship.OWNER
        else:
            return None  # not ours

        status = _dig(rec, fm["status"]) if fm.get("status") else ""
        status = status or ""
        status_l = str(status).lower()
        url_tmpl = fm.get("url_template", "")
        url = url_tmpl.format(id=cr_id) if url_tmpl else ""

        signals = {
            "blocked": status_l in self.blocked_statuses,
            "completed": status_l in self.completed_statuses,
            "status_raw": status,
        }
        return WorkItem(
            platform=Platform.ORBIT_CR,
            item_id=cr_id,
            project=str(_dig(rec, fm["project"]) if fm.get("project") else "") or "",
            title=str(_dig(rec, fm["title"]) if fm.get("title") else "") or "",
            url=url,
            relationship=relationship,
            raw_status=str(status),
            last_activity=_dig(rec, fm["last_activity"]) if fm.get("last_activity") else None,
            last_actor=str(_dig(rec, fm["last_actor"]) if fm.get("last_actor") else "") or "",
            latest_update="",
            signals=signals,
            source_complete=True,
        )
