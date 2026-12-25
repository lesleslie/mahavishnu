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
title: "Continuity model list: read-only Kit model registry display"
related:
  - docs/decisions/2026-12-24-continuity-scope-closure.md
  - docs/decisions/2026-12-23-continuity-ownership-map.md
requirements:
  - id: REQ-CONTMODEL-001
    title: "Read-only /models lists Kit registry entries with owner-labelled id, surface, family, and availability"
  - id: REQ-CONTMODEL-002
    title: "/models uses only GET /models, accepts no arguments, and never touches credentials or model-matrix write/read endpoints"
  - id: REQ-CONTMODEL-003
    title: "Tests cover command registration, registry formatting, unavailable fallback, and argument validation"
---

# Continuity model list: read-only Kit model registry display

**Date:** 2026-12-24
**Status:** Complete (local `main`; 2026-12-24)
**Scope:** `.pax/home-assets/pax/plugins/penny.py` and its unit tests.

## Outcome

`/models` shows Kit's model registry read-only; no model selection or
credentials are changed, and `/model-matrix/*` remains unavailable with the
current key (403).

## Implementation

- Adds `models` to Penny's read-only commands (`live`, during-turn).
- Calls only Kit `GET /models`; formats up to 20 entries as owner-labelled
  lines with id, label, surface, family, and unavailable status.
- Reports `Kit · models unavailable (<reason>).` on timeout/auth/other read
  failures; no credentials or model-matrix endpoints are touched.

## Validation

- Unit tests cover registration, output formatting, unavailable fallback,
  argument validation, and the `/models` read-only path.
- Targeted pytest and ruff pass; frontmatter, plan-index, plan-block, and
  home-asset checks run before commit.
