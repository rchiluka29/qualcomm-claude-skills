"""
personal-task-tracker — deterministic, read-only tracker for your PRs, Gerrit
changes and Orbit CRs.

Design principle: everything in this package is deterministic Python. No LLM
calls happen on the common path. The only seam where an LLM may later be added
is ``classify.classify_comment_intent`` (currently a pure heuristic). See
references/architecture.md.
"""

__version__ = "1.0.0"
