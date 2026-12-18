# Classification rules (deterministic)

Each `WorkItem` gets exactly one `Category`. Rules are ordered; **first match
wins**. Every decision records a `reason` citing the signal responsible, so the
Excel/digest is auditable and never invents an action. Source: `tracker/classify.py`.

## Order of evaluation

1. **`source_complete == False`** → `NEEDS_VERIFICATION`.
   Partial connector data is never treated as done.
2. **Terminal positives** → `COMPLETED`: `merged`, `abandoned`, CR `completed`,
   or PR `closed` without merge.
3. **`blocked`** → `BLOCKED`.
4. **Owner, by urgency:**
   - `ci_status == failed` → `ACTION_REQUIRED` (HIGH) — investigate CI.
   - `reviewer_requested_changes` → `ACTION_REQUIRED` (HIGH) — address + repush.
   - `has_unresolved_comments` → `ACTION_REQUIRED` (MED) — resolve comments.
   - `approved and not merged`:
     - `submittable == False` → `WAITING_FOR_REVIEW` (other labels pending).
     - else → `ACTION_REQUIRED` (MED) — submit/merge.
5. **Reviewer:** already reviewed & no new patchset → `INFORMATION_ONLY`;
   otherwise → `ACTION_REQUIRED` — your review is pending.
6. **Assignee (CR/task):** → `ACTION_REQUIRED`, then idle escalation.
7. **Monitoring:** → `INFORMATION_ONLY`.
8. **Default (owned, no signals):** → `WAITING_FOR_REVIEW`, then idle escalation.

## Idle escalation

- `days_since_activity >= high_priority_idle_days` → `ACTION_REQUIRED`, HIGH.
- `>= idle_days_threshold` and currently `WAITING_FOR_REVIEW` → `ACTION_REQUIRED`,
  MEDIUM ("consider a nudge").

Thresholds are config (`rules:`).

## Signals the rules read (per platform)

| Signal | Gerrit source | GitHub source | Orbit CR source |
|---|---|---|---|
| `merged` | status=MERGED | `pr.merged_at` | — |
| `abandoned` | status=ABANDONED | — | — |
| `completed` | — | — | status ∈ completed_statuses |
| `closed` | — | state=closed | — |
| `blocked` | — | — | status ∈ blocked_statuses |
| `ci_status` | Verified label (±) | combined commit status | — |
| `reviewer_requested_changes` | Code-Review < 0 | review CHANGES_REQUESTED | — |
| `approved` | Code-Review ≥ +2 | review APPROVED (no CR) | — |
| `submittable` | submitRecords=OK | `pr.mergeable` | — |
| `source_complete` | always true | false if detail fetch failed | true |

## The AI seam

`classify_comment_intent(text)` → `change_request | question | suggestion | fyi`.
Deterministic heuristic today; the **only** function meant to optionally become
an LLM call, for genuinely ambiguous free-text comments. Conservative by design:
unknown → `fyi` so no action item is fabricated.
