---
status: complete
role: implementation
kind: plan
date: 2026-12-24
last_reviewed: 2026-12-24
superseded_by:
blocks_on: []
topic: continuity-contract
authorization: authorized
title: "Continuity policy guard: explicit Session-Buddy lint preflight for Kit candidates"
related:
  - docs/decisions/2026-12-24-continuity-policy-guard.md
  - docs/decisions/2026-12-23-continuity-ownership-map.md
  - docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md
  - docs/plans/2026-12-24-penny-sb-kit-phase3-knowledge.md
requirements:
  - id: REQ-CONTGUARD-001
    title: "Optional explicit reflection id on /candidate calls Session-Buddy lint_memory before Kit ingest"
  - id: REQ-CONTGUARD-002
    title: "Lint findings, unavailability, or unexpected responses refuse the candidate with an owner-labelled message and no Kit write"
  - id: REQ-CONTGUARD-003
    title: "Tests cover clean lint provenance, issue refusal, unavailable refusal, and unchanged no-flag candidate flow"
  - id: REQ-CONTGUARD-004
    title: "The same optional reflection lint preflight guards /loop add with external_ref provenance"
---

# Continuity policy guard: explicit Session-Buddy lint preflight for Kit candidates

**Date:** 2026-12-24
**Status:** Complete (local `main`; 2026-12-24)
**Scope:** `.pax/home-assets/pax/plugins/continuity_knowledge.py` and its unit
tests.

## Outcome

An operator can run Session-Buddy's memory guard on a named reflection before
submitting a Kit candidate; clean lint proceeds with a provenance link and
lint findings or unavailability stop the write.

## Implementation

- `/candidate` and `/loop add` parse optional `--reflection <id>`,
  `--reflection-id <id>`, or `--reflection=<id>` forms before content handling.
- When an id is present, calls `session_buddy_lint_memory` with
  `{"reflection_id": id}` before claiming the dedupe ledger or posting to Kit.
- Refuses on non-empty findings, `KnowledgeError`, or non-list/unparseable
  results; adds `source_reflection_id` to `surface_meta`/`external_ref` only
  after a clean preflight.
- The no-flag path is unchanged and no `lint_memory` call is attempted without
  an explicit id.

## Validation

- Unit tests cover clean preflight plus `surface_meta`, lint-finding refusal,
  unavailable refusal, and invalid usage.
- Targeted pytest and ruff pass; frontmatter, plan-index, and plan-block audits
  run before commit; the home plugin copy is synced and the home-asset check
  remains clean.
