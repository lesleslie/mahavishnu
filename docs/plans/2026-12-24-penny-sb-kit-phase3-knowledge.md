---
status: draft
role: implementation
kind: plan
date: 2026-12-24
last_reviewed: 2026-12-24
superseded_by:
blocks_on: []
topic: continuity-contract
authorization: operator_required
title: "Penny / Session-Buddy / Bodai-Kit Phase 3: reviewed candidates and fix writeback"
related:
  - docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md
  - docs/decisions/2026-12-23-continuity-ownership-map.md
  - docs/adr/020-bodai-ecosystem-memory-architecture.md
  - docs/plans/2026-12-23-penny-sb-kit-phase1-readonly.md
  - docs/plans/2026-12-23-penny-sb-kit-phase2-lifecycle.md
  - docs/plans/2026-11-20-fleet-memory-retrieval-quality.md
requirements:
  - id: REQ-CONTKNOW-001
    title: "Explicit Kit candidate command creates reviewable drafts only, never promotes or approves"
  - id: REQ-CONTKNOW-002
    title: "Read-only Kit drafts command lists reviewable candidates without mutating them"
  - id: REQ-CONTKNOW-003
    title: "Explicit gated and deduplicated Session-Buddy fix-success writeback with similar-fix lookup"
  - id: REQ-CONTKNOW-004
    title: "Narrow local memory-write guard rejects secrets, empty, and overlong candidate/fix content"
  - id: REQ-CONTKNOW-005
    title: "Unit tests for candidate, fix, guard, dedupe, timeout, and unavailable behavior"
---

# Penny / Session-Buddy / Bodai-Kit Phase 3: reviewed candidates and fix writeback

**Date:** 2026-12-24
**Status:** Draft for review (implementation on branch `feat/penny-sb-kit-continuity`)
**Scope:** Mahavishnu home assets (new Pax drop-in plugin and tests).
**Purpose:** Add the narrow, explicit write-assisted surfaces allowed by the
continuity contract without adding automatic mirroring, promotion, or a
composite policy gate.

## 1. Outcome

The operator can explicitly ask Penny/Pax to turn a session excerpt (or typed
text) into Kit candidate drafts for review, list pending Kit drafts, look up
similar Session-Buddy error fixes, and record a successful explicit fix. Every
write is explicit, bounded, guarded, and content-deduplicated; none promotes
memory or approves a draft.

How we will know:

- `/candidate [text]` calls Kit `/ingest/session` with `source="pax"` and
  work scope, producing drafts only; `/candidates` lists `/ingest/drafts`
  without mutating them.
- `/fixes <error>` queries similar errors and fixes read-only; `/fix <error> :: <fix> [:: <code changes>]` records a successful fix only on explicit
  invocation and dedupes identical content.
- The local guard refuses obvious secrets, empty/too-short, and overlong text
  before any write.
- No automatic Session-Buddy→Kit reflection mirroring, draft approval,
  promotion, or composite policy gate is introduced.

## 2. Implementation

### 2.1 Self-contained knowledge plugin

Add `.pax/home-assets/pax/plugins/continuity_knowledge.py`, importing only the
Pax plugin/command surface. It duplicates the small Kit/SB helpers rather than
cross-importing `penny.py` or `continuity_lifecycle.py`.

- Kit auth/config from env → `KIT_API_KEY_FILE` → `pax.env` (export-tolerant).
- Kit `GET /ingest/drafts` and `POST /ingest/session` with bounded timeouts.
- Session-Buddy MCP calls: `session_buddy_query_similar_errors` and
  `session_buddy_record_fix_success` with bounded timeouts.
- Reuse the same content-addressed idempotency ledger directory as Phase 2,
  with distinct event names (`kit_candidate`, `sb_fix`) so keys never collide.
- Commands are gated to `PENNY_LAUNCH=1`, matching Penny's existing commands.

### 2.2 Candidate flow

- `/candidates` — read-only list of Kit reviewable drafts via
  `GET /ingest/drafts?limit=10`; owner-labelled rows with ids/titles/project.
- `/candidate [text]` — explicit candidate creation:
  - uses the supplied text, or if none, the redacted session excerpt (last user
    request + last assistant response);
  - applies the local memory-write guard;
  - calls Kit `POST /ingest/session` with `transcript`, `source="pax"`,
    `scope="work"`, `max_drafts=3`, `session_id` (Pax conversation id),
    `project`, and `cwd`;
  - displays the created/skipped draft summary and explicitly says approval
    remains in Kit.
- Never calls `/ingest/drafts/{id}/approve`, `PATCH /memories`, or any
  promotion endpoint.

### 2.3 Error/fix writeback

- `/fixes <error query>` — calls `session_buddy_query_similar_errors` and
  renders up to three suggested fixes; no writes.
- `/fix <error> :: <fix> [:: <code changes>]` — explicit writeback:
  - requires both an error and a fix (minimum length 8 characters);
  - applies the local memory-write guard;
  - checks the content-addressed ledger (`sb_fix` event) and skips duplicates;
  - calls `session_buddy_record_fix_success` with `error_type="pax-explicit"`.
- No automatic error capture or fix recording is added to lifecycle hooks.

### 2.4 Memory-write guard consideration

The decision's policy layer split keeps Session-Buddy `lint_memory` as a
reflection-id linter and defers a composite gate. Phase 3 implements only a
narrow local guard in this plugin:

- rejects text shorter than 20 characters for candidates / 8 for fix fields;
- rejects candidate text over 4000 characters and fix fields over 2000;
- rejects likely secrets/credentials (credential assignments, bearer tokens,
  common token prefixes, private-key blocks).

The guard is defense-in-depth, not ecosystem-wide enforcement; no cross-layer
policy claim is made and `lint_memory` is not invoked with fabricated IDs.

## 3. Validation

- Unit tests monkeypatch Kit and SB helpers; no live writes in tests.
- Tests cover:
  - candidate payload/draft summary and refusal to promote;
  - drafts listing and unavailable auth/timeout messages;
  - `/fix`/`/fixes` behavior, dedupe across plugin instances, guard refusal,
    and argument validation;
  - ledger key separation from Phase 2 events and self-contained imports.
- Run targeted pytest and ruff; run frontmatter/requirements audits and both
  generated-index checks after staging; copy the plugin to the home path and
  confirm `scripts/publish_home_assets.py --check` reports no owned-file drift.

## 4. Out of scope

- Automatic Session-Buddy→Kit mirroring or automatic draft creation.
- Draft approval or memory promotion by Pax (Kit UI/operator owns review).
- Continuity-side task/reminder/loop action bridges.
- Bidirectional sync, Kit model broker, unified recall service, composite
  policy gate.
