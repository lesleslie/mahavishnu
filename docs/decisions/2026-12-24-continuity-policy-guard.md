---
status: active
role: canonical
kind: decision
date: 2026-12-24
last_reviewed: 2026-12-24
topic: continuity-contract
title: "Continuity policy guard: explicit Session-Buddy lint preflight for Kit candidates"
related:
  - docs/decisions/2026-12-23-continuity-ownership-map.md
  - docs/decisions/2026-12-24-continuity-action-bridges.md
  - docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md
  - docs/plans/2026-12-24-penny-sb-kit-phase3-knowledge.md
  - docs/plans/2026-12-24-continuity-policy-guard.md
---

# Continuity policy guard: explicit Session-Buddy lint preflight for Kit candidates

## Context

The ownership map keeps the three policy layers independently owned and defers
a composite policy gate, while allowing a narrow memory-write guard that calls
Session-Buddy's `lint_memory` before a Kit write once the continuity contract
spec is accepted. `lint_memory` scans an existing Session-Buddy reflection ID;
the candidate command must not fabricate one.

## Decision

`/candidate` and `/loop add` accept an optional explicit `--reflection <id>`
(also `--reflection-id <id>` or `--reflection=<id>`). When supplied, Pax first
calls `session_buddy_lint_memory` with that ID and only proceeds to Kit writes
(`/ingest/session` or `/open-loops/`) when the result is an empty list.
Non-empty findings, unavailability, or an unexpected response refuse the write
with an owner-labelled message and perform no Kit write. A clean preflight adds
`source_reflection_id` to Kit's `surface_meta`/`external_ref` for provenance.

The existing candidate flow without a reflection ID is unchanged. No composite
gate, automatic lint, fabricated reflection ID, or cross-layer enforcement is
added; ownership and the Session-Buddy/Kit/Pax policy-layer split remain intact.

## Consequences

- Operators can run Session-Buddy's memory guard over a named reflection before
  turning it into Kit candidate drafts, without duplicating the reflection.
- The local length/secret guard and Kit's review/promotion boundary remain the
  other safeguards; this narrow guard does not claim ecosystem-wide policy
  enforcement.
