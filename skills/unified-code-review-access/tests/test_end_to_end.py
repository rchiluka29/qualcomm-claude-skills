"""Full pipeline over synthetic fixtures: config -> connectors -> classify ->
Excel + state. No network, no LLM."""

import os

import yaml
from openpyxl import load_workbook

import main as orchestrator


def _write_config(tmp_path, fixtures_dir):
    cfg = {
        "identity": {"usernames": ["rchiluka"], "emails": ["rchiluka@quicinc.com"]},
        "rules": {"idle_days_threshold": 5, "high_priority_idle_days": 10},
        "output": {"mode": "excel",
                   "excel_path": str(tmp_path / "tracker.xlsx"),
                   "state_path": str(tmp_path / "state.json"),
                   "log_path": str(tmp_path / "tracker.log")},
        "connectors": {
            "gerrit": {"enabled": True,
                       "fixture_file": os.path.join(fixtures_dir, "gerrit_sample.json")},
            "github": {"enabled": True,
                       "fixture_file": os.path.join(fixtures_dir, "github_sample.json")},
            "orbit_cr": {"enabled": True,
                         "fixture_file": os.path.join(fixtures_dir, "orbit_cr_sample.json"),
                         "field_map": {"id": "id", "title": "summary", "project": "product",
                                       "status": "state", "assignee": "assignee.username",
                                       "reporter": "reporter.username",
                                       "last_activity": "updated_at",
                                       "last_actor": "last_modified_by.name",
                                       "url_template": "https://orbit.example/cr/{id}"},
                         "blocked_statuses": ["Blocked"],
                         "completed_statuses": ["Fixed", "Closed"]},
        },
    }
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(cfg))
    return str(p)


def test_full_run(tmp_path, fixtures_dir):
    config_path = _write_config(tmp_path, fixtures_dir)
    rc = orchestrator.run(config_path, dry_run=False)
    assert rc == 0

    assert (tmp_path / "tracker.xlsx").exists()
    assert (tmp_path / "state.json").exists()

    wb = load_workbook(str(tmp_path / "tracker.xlsx"))
    # CI-failed Gerrit + CI-failed GitHub should both be Action Required.
    ar = wb["Action Required"]
    headers = [c.value for c in ar[1]]
    icol = headers.index("ID") + 1
    ids = {ar.cell(row=r, column=icol).value for r in range(2, ar.max_row + 1)}
    assert "7478397" in ids          # Gerrit CI failed
    assert "acme/tools#43" in ids    # GitHub CI failed
    assert "CR3881923" in ids        # assigned CR


def test_second_run_is_idempotent(tmp_path, fixtures_dir):
    config_path = _write_config(tmp_path, fixtures_dir)
    assert orchestrator.run(config_path, dry_run=False) == 0
    assert orchestrator.run(config_path, dry_run=False) == 0
    wb = load_workbook(str(tmp_path / "tracker.xlsx"))
    ar = wb["Action Required"]
    headers = [c.value for c in ar[1]]
    kcol = headers.index("Item Key") + 1
    keys = [ar.cell(row=r, column=kcol).value for r in range(2, ar.max_row + 1)]
    assert len(keys) == len(set(keys))   # no duplicates after a second run
