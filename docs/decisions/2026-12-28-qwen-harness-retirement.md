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
retires_harness: qwen
title: "Retire the Qwen harness for the fleet repositories"
related:
  - docs/decisions/2026-12-28-claude-code-host-retirement.md
  - docs/plans/2026-12-14-host-integration-consolidation.md
---

# Retire the Qwen harness for the fleet repositories

## Context

`QWEN.md` was legacy project guidance alongside `AGENTS.md`: mahavishnu,
crackerjack and oneiric still carried it while session-buddy, akosha and
mcp-common did not. Host-integration Phase 4 made `QWEN.md` removal conditional
on a recorded Qwen-harness retirement decision; the operator approved the
removal on 2026-12-28.

## Decision rule

The Qwen coding-agent harness is retired for the fleet repositories. The stale
`QWEN.md` files were deleted on 2026-12-28; `AGENTS.md` is the canonical
instruction file. The shared instruction-drift check treats a re-introduced
`QWEN.md` as drift because this record carries `retires_harness: qwen`.

## What this does not change

The operator's home-level `~/.qwen` configuration is left untouched, and this
record does not affect any non-repository Qwen configuration.
