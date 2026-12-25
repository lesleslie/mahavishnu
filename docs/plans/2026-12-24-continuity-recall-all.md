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
title: "Continuity recall-all: read-only federated Kit and Session-Buddy recall"
related:
  - docs/decisions/2026-12-24-continuity-scope-closure.md
  - docs/decisions/2026-12-23-continuity-ownership-map.md
  - docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md
  - .pax/home-assets/skills/recall-everywhere/SKILL.md
requirements:
  - id: REQ-CONTRECALL-001
    title: "Read-only /recall-all federates work-scope Kit memories and Session-Buddy conversations with owner labels and source links"
  - id: REQ-CONTRECALL-002
    title: "Personal Kit memories are filtered, Session-Buddy queries carry project scope, and each owner section degrades independently with owner-labelled errors"
  - id: REQ-CONTRECALL-003
    title: "Tests cover command registration, federated formatting, project scoping, personal filtering, and partial failure"
---

# Continuity recall-all: read-only federated Kit and Session-Buddy recall

**Date:** 2026-12-24
**Status:** Complete (local `main`; 2026-12-24)
**Scope:** `.pax/home-assets/pax/plugins/penny.py` and its unit tests.

## Outcome

`/recall-all <query>` returns one read-only view with a **Kit** section and a
**Session-Buddy** section, keeping every result and failure attributed to its
owner.

## Implementation

- Adds the `recall-all` command to the Penny plugin (`live`, read-only).
- Launches Kit `GET /memories/search` and Session-Buddy
  `session_buddy_search_conversations` concurrently with bounded timeouts.
- Reuses `_format_recall` for Kit filtering/links and `_result_text` for
  Session-Buddy evidence; passes project scope when available.
- Keeps the command read-only and does not add a new service or write path.

## Validation

- Unit tests cover registration, federated owner-labelled output, personal Kit
  filtering, source links, Session-Buddy project scope, usage handling, and
  partial Kit failure.
- Targeted pytest and ruff pass; frontmatter, plan-index, plan-block, and
  home-asset checks run before commit.
