# Architecture: Python vs AI Model vs Agent

## The short answer

This workload is **~100% deterministic Python on a scheduler**. The AI model is
optional and used, if ever, for one narrow thing (interpreting ambiguous
review-comment text). No "agent" is needed for the daily run.

Why: every status question — "approved but unmerged?", "CI failed?", "idle N
days?", "reviewer requested changes?" — is a function of structured API fields.
Deterministic code answers these faster, cheaper, and more reliably than an LLM.

## Why percentages (70/20/10) are the wrong frame

A percentage of *what*? Lines of code? Runtime? Cost? None of these is a design
target you can optimize, and "aim for 20% AI" perversely encourages adding model
calls to hit a quota. Replace it with **measurable per-run budgets**:

| Metric | Target | Why it matters |
|---|---|---|
| Deterministic ops share | ~100% of status/classification | reliability + reproducibility |
| LLM calls / run | 0 on a quiet day; a handful only for ambiguous comments | cost, latency, determinism |
| Tokens / run | bounded to flagged comment text only | never feed whole threads |
| API calls / run | minimized via incremental sync | rate limits, speed |
| Cost / run | ~$0 most days | — |
| Classification accuracy | measured vs labeled fixtures | the only quality metric that counts |

The goal is **minimum AI that still gets comment intent right**, not a ratio.

## Where each component lives in this codebase

**Python (everything that matters):** connectors, auth, identity matching,
normalization, change detection, dedupe, rule classification, Excel, digest,
email formatting, logging, retries, scheduling. See `scripts/tracker/*`.

**AI model (optional, one seam):** `classify.classify_comment_intent()` — today
a conservative heuristic. If you later want an LLM to disambiguate a genuinely
unclear review comment, swap *only that function's body*. Nothing else changes.
Keep it a fallback: call it only for the few comments rules can't categorize.

**Agent (setup & on-demand only, not the daily run):** the Skill + Claude help
you configure connectors, run the tool interactively, read results, and extend
rules/connectors. The scheduled daily run is plain `python3 main.py` — no agent,
no tokens.

## Skill vs Agent vs Model vs Script vs Scheduler

- **Script** — deterministic code. Does the work.
- **Model** — text→text; non-deterministic; costs tokens. Narrow helper only.
- **Agent** — a model choosing tools in a loop. Good for interactive help, bad
  for a nightly cron (slow, costly, non-deterministic).
- **Skill** — the folder + `SKILL.md` that teaches Claude how/when to use this.
- **Scheduler** — cron/systemd; triggers the script on a clock. No AI.

## Recommended deployment

`cron` or a `systemd` timer runs `main.py` daily. The Skill is how *you* (via
Claude) set it up, run ad-hoc checks, and maintain it. This keeps the always-on
path dependency-free and essentially free, and confines AI to the moments where
a human is already in the loop.
