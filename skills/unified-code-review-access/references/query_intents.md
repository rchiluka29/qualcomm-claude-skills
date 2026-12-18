# Natural-language query intents

`scripts/query.py` maps a free-text phrase to exactly one **intent** (a filter
over the classified items) and an optional **platform scope**. The mapping is
deterministic keyword matching (`tracker/query.py`) — no LLM, fully auditable.

## Phrase → intent (first match wins, top to bottom)
| If the phrase contains… | Intent | Selects |
|--------------------------|--------|---------|
| ci, build, verification | `ci_failed` | `signals.ci_status == failed` |
| changes requested, rejected, -1, -2 | `changes_requested` | `signals.reviewer_requested_changes` |
| new comment(s), commented, feedback | `new_comments` | `signals.has_unresolved_comments` |
| merged, landed, "did my patch", completed, closed, finished | `merged` | Category COMPLETED |
| blocked, on hold, stuck | `blocked` | Category BLOCKED |
| verify, unconfirmed | `needs_verification` | Category NEEDS_VERIFICATION |
| waiting for review, blocking, awaiting others | `waiting_for_review` | Category WAITING_FOR_REVIEW |
| pending, my action, waiting for my response, assigned to me, my turn | `action_required` | Category ACTION_REQUIRED |
| all, everything, across all, overview, summary, status | `all` | everything |
| *(anything else / bare "my reviews")* | `action_required` | Category ACTION_REQUIRED |

## Phrase → platform scope
| If the phrase names… | Scope |
|----------------------|-------|
| gerrit, change, patch, patchset | Gerrit only |
| github, gh, pr(s), pull request | GitHub only |
| cr(s), orbit, change request, bug(s) | Orbit CR only |
| "all three", "across all", "all systems", or no platform word | all enabled |

Platform words and intent words combine, e.g. *"my gerrit changes with CI
failures"* → intent `ci_failed`, scope Gerrit.

## Output ordering
Results are sorted ACTION_REQUIRED → BLOCKED → NEEDS_VERIFICATION →
WAITING_FOR_REVIEW → INFORMATION_ONLY → COMPLETED, then most-idle first, then by
platform/id — so the thing most needing attention is always on top.

## Examples
```
"show my pending reviews"                 -> action_required, all platforms
"did my patch get merged"                 -> merged, Gerrit
"what received new comments"              -> new_comments, all
"which of my PRs have failing CI"         -> ci_failed, GitHub
"check CR status"                         -> all, Orbit CR
"show everything across all three systems"-> all, all platforms
```

## Adding / tuning phrases
Edit `_PHRASE_RULES` (intents) and `_PLATFORM_WORDS` (scopes) in
`scripts/tracker/query.py`. Order matters — the first rule whose keyword appears
wins. Keep it keyword-based so it stays deterministic and testable.
