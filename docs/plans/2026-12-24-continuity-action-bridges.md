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
title: "Continuity action bridges: explicit Kit loop and Session-Buddy task actions"
related:
  - docs/decisions/2026-12-24-continuity-action-bridges.md
  - docs/decisions/2026-12-23-continuity-ownership-map.md
  - docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md
  - docs/specs/2026-10-30-task-workflow-backlink-design.md
requirements:
  - id: REQ-CONTACT-001
    title: "Explicit /loop command for work-scope Kit open-loop moves with preflight and bounded timeouts"
  - id: REQ-CONTACT-002
    title: "Explicit /task add and /task done commands with Session-Buddy provenance metadata"
  - id: REQ-CONTACT-003
    title: "Content-addressed idempotency ledger and secret/length guard for action bridges, released on failure"
  - id: REQ-CONTACT-004
    title: "Tests for action validation, scope refusal, dedupe, guards, and provider failures"
  - id: REQ-CONTACT-005
    title: "Explicit /loop add creates a work-scope Kit open loop with Pax provenance metadata"
  - id: REQ-CONTACT-006
    title: "Explicit /remind and /unremind manage Session-Buddy scheduled reminders with dedupe and guards"
---

# Continuity action bridges: explicit Kit loop and Session-Buddy task actions

**Date:** 2026-12-24
**Status:** Complete (local `main`; 2026-12-24)
**Scope:** `.pax/home-assets/pax/plugins/continuity_knowledge.py` and its unit
tests. No Session-Buddy or Bodai-Kit code changes.

## 1. Outcome

The operator can explicitly move a work-scope Kit open loop with `/loop` and
create or complete a Session-Buddy task with `/task`, with owner-labelled
results, no automatic synchronization, and no implicit personal-scope action.

## 2. Implementation

- `/loop <id> <close|doing|drop|keep|reopen> [note]`:
  - validates the id/action and applies the local length/secret guard;
  - preflights `GET /open-loops/{id}` and refuses personal scope;
  - claims a `kit_loop_action` ledger key and posts to Kit's action endpoint
    with `via="pax"`; closing requires an evidence note; failures release the
    key.
- `/loop add <title> [:: <content>]`:
  - validates title/content with the local length/secret guard;
  - creates a work-scope loop with `via="pax"` and `external_ref` provenance
    (`source`, `conversation_id`, `project`); failures release its ledger key.
- `/task add <content>` / `/task done <id> [result notes]`:
  - creates a Session-Buddy task with `tags=["pax"]` and metadata containing
    `source`, `conversation_id`, and `project` when available;
  - completes via `session_buddy_tasks_complete`, guards notes, and releases
    ledger keys on failure.
- `/remind <when> :: <title> [:: <description>]` / `/unremind <id>`:
  - create or cancel a Session-Buddy scheduled reminder with local guards,
    `project_id` provenance when available, and ledger release on failure;
  - never create or alter Kit due-dated loops.
- No model/credential broker, bidirectional sync, reminder-loop mirroring, or
  automatic mirroring are added.

## 3. Validation

- Unit tests cover loop action payloads, personal-scope refusal, close-note
  requirement, task metadata provenance, dedupe across repeated calls, secret
  guards, and command registration.
- Targeted pytest and ruff run on the plugin and test file; frontmatter,
  plan-index, and plan-block audits run before commit; changed home assets are
  copied and `publish_home_assets.py --check` confirms no owned-file drift.

## 4. Out of scope

- Bidirectional sync and reminder-to-Kit-loop mirroring.
- Automatic Session-Buddy→Kit reflection mirroring.
- Kit model/credential brokerage, unified recall service, composite policy
  gate.
