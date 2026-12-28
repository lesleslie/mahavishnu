---
status: active
role: canonical
kind: decision
date: 2026-12-28
last_reviewed: 2026-12-28
superseded_by:
blocks_on: []
authorization: authorized
topic: host-integration-consolidation
title: "Retire Claude Code as a coding-agent host for the six repositories"
related:
  - docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md
  - docs/plans/2026-12-14-host-integration-consolidation.md
---

# Retire Claude Code as a coding-agent host for the six repositories

## Context

`docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md` sets the fleet's
forward direction: Mahavishnu supports only Pydantic AI and Pax, and Claude
Code is a host only until retired. Host-integration Phase 5 removed the four
`.claude/hooks/agent-merge-on-end.py` merge adapters and their `SessionEnd`
wiring; Phase 6 is gated on a recorded decision that Claude Code is no longer
a host for these repositories.

## Proposed decision rule

Claude Code is no longer a coding-agent host for mahavishnu, session-buddy,
akosha, crackerjack, oneiric and mcp-common. The six repositories delete their
`CLAUDE.md` pointers in one coordinated change and do not add new
Claude-Code-specific hooks or settings. `AGENTS.md` remains the canonical
instruction file; Pax is the primary harness.

## What this would change

- Delete the `CLAUDE.md` pointer file in each of the six repositories.
- Stop maintaining Claude-Code-only compatibility layers unless separately
  approved.

## What this does not change

- `QWEN.md` removal remains a separate Qwen-harness retirement decision
  (Phase 4).
- The operator's existing `~/.claude/skills` and `~/.claude/agents` content was
  already copied into the tracked home assets (`~/.agents`) in `f524e7bfd`
  (2026-12-19). The legacy `~/.claude` copies are left in place for now; removing
  them or deciding whether a mirror is maintained remains a separate
  operator-approved cleanup step.

## Status

**Active** — approved by the operator on 2026-12-28. The six repositories'
`CLAUDE.md` pointers (and mahavishnu's `.claude/CLAUDE.md`) were removed the
same day; `AGENTS.md` is the only repository instruction file.
