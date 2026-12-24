---
status: draft
role: implementation
kind: plan
date: 2026-12-23
last_reviewed: 2026-12-23
superseded_by:
blocks_on: []
topic: continuity-contract
authorization: operator_required
title: "Penny / Session-Buddy / Bodai-Kit Phase 2: lifecycle and capture"
related:
  - docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md
  - docs/decisions/2026-12-23-continuity-ownership-map.md
  - docs/adr/020-bodai-ecosystem-memory-architecture.md
  - docs/plans/2026-12-23-penny-sb-kit-phase1-readonly.md
  - docs/plans/2026-11-20-fleet-memory-retrieval-quality.md
  - docs/plans/2026-12-11-pax-main-harness-and-review-economics.md
  - docs/specs/2026-10-30-task-workflow-backlink-design.md
requirements:
  - id: REQ-CONTLIFE-001
    title: "Self-contained Pax lifecycle plugin with per-event idempotency and bounded background tasks"
  - id: REQ-CONTLIFE-002
    title: "Bodai-Kit presence registration on session/conversation start and close only for Pax's session"
  - id: REQ-CONTLIFE-003
    title: "Session-Buddy start, pre-compact sync, and end lifecycle calls with timeouts and failure isolation"
  - id: REQ-CONTLIFE-004
    title: "Session-end Bodai-Kit WIP/handoff candidate from a redacted excerpt, never durable promotion"
  - id: REQ-CONTLIFE-005
    title: "Shared identifiers and deterministic content-hash idempotency ledger for lifecycle captures"
  - id: REQ-CONTLIFE-006
    title: "Unit tests for presence, lifecycle, idempotency, redaction, timeout handling, and real-close gating"
---

# Penny / Session-Buddy / Bodai-Kit Phase 2: lifecycle and capture

**Date:** 2026-12-23
**Status:** Draft for review (implementation on branch `feat/penny-sb-kit-continuity`)
**Scope:** Mahavishnu home assets (new Pax drop-in plugin and its tests).
**Purpose:** Implement the lifecycle and candidate-capture half of the continuity
contract while keeping the Phase 1 read-only plugin untouched.

## 1. Outcome

A Penny/Pax session registers its own live presence with Bodai-Kit, invokes
Session-Buddy's own start/pre-compact/end lifecycle tools, and writes a
session-end WIP/handoff candidate that is explicitly evidence for review—not a
promoted memory.

How we will know:

- The session's Kit presence is registered with `conversation_token` derived
  from the Pax conversation id, and only that registered session is closed.
- Session-Buddy `start`, `pre_compact_sync`, and `end` are invoked with short
  timeouts and failures never block a turn, compaction, or session close.
- Repeating the same pre-compact content or session-end candidate does not
  duplicate the write.
- The Kit WIP candidate carries a redacted bounded excerpt with shared
  identifiers, kind `handoff`, surface `pax`, and no automatic promotion.
- No Phase 1 read-only code path gains a write method.

## 2. Implementation

### 2.1 Self-contained plugin

Add `.pax/home-assets/pax/plugins/continuity_lifecycle.py` (no imports from
`penny.py` or `kit_inbox.py`) implementing:

- Kit auth/config from env → `KIT_API_KEY_FILE` → `pax.env` (export-tolerant).
- Async background helpers for JSON POSTs and Session-Buddy MCP tool calls,
  each bounded by a short per-owner timeout and isolated from the other owner.
- A persistent, content-addressed idempotency ledger under
  `~/.config/pydantic-ai-pax/state/continuity` (overridable for tests).
- A real-close guard copied from `harness_hooks.py` so plugin reloads do not
  end a live session.

### 2.2 Presence lifecycle

- On session start and conversation change, POST `/presence/conversations`:
  - `conversation_token = pax_conversation_id`,
  - `source_session_id = pax_conversation_id`,
  - `surface = "pax"`, `project = workspace repo name`,
  - `session_id = discovered Kit wake session id` when the conversation already
    has a wake result.
- Store the returned `session_id` only in the plugin instance.
- On real session end (or switching away from a conversation), POST
  `/presence/sessions/close` with `X-Kit-Session` set to the session Pax
  registered.

### 2.3 Session-Buddy lifecycle

- Session start: call `session_buddy_start(working_directory=...)` off the
  startup path.
- History replaced (pre-compact): call `session_buddy_pre_compact_sync()` once
  per conversation content hash.
- Real session end: call `session_buddy_end(working_directory=...)` alongside
  the local capture work, bounded and logged.
- No Session-Buddy read tools are added to the Phase 1 allow-list.

### 2.4 Session-end Kit WIP candidate

- Build a bounded, redacted excerpt from the last user prompt and assistant
  text in `host.conversation.messages`; skip when no substantive text exists.
- POST `/memories/wip` with:
  - `kind: "handoff"`, `surface: "pax"`, `title`, `content`,
  - `session_id` (Pax's registered presence session or wake session),
  - `project`, tags carrying `source_session:<pax_conversation_id>`,
  - `written_by: "pax"`.
- Deduplicate with a content-hash event key before posting. The WIP record is a
  candidate for review and never calls promotion or durable-memory APIs.

### 2.5 Existing hook cleanup

Update `hooks/scripts/mcp-pre-checkpoint-sync.sh` so its Session-Buddy leg no
longer invokes the obsolete `uvx session-mgmt-mcp checkpoint` command; the Pax
continuity plugin owns the Session-Buddy pre-compact call.

## 3. Validation

- Unit tests use injected/monkeypatched Kit POST and Session-Buddy call
  functions; no live network writes in tests.
- Tests cover:
  - presence payload/close-only-own-session behaviour,
  - start/pre-compact/end invocation and failure isolation,
  - idempotency ledger deduplication across plugin instances,
  - redaction and excerpt bounds for the WIP candidate,
  - real-close gating for reload/unload,
  - no writes from the Phase 1 plugin's read paths.
- Live check: register a probe Pax presence, verify the returned id appears in
  `/presence/live`, then close and verify it leaves the live window. Re-copy the
  plugin to `~/.config/pydantic-ai-pax/plugins/` and run
  `scripts/publish_home_assets.py --check`.
- Run targeted pytest, ruff check, frontmatter/requirements audits, and both
  generated-index checks.

## 4. Out of scope

- Continuity-side task/reminder/open-loop action bridges.
- Bidirectional sync or automatic reflection mirroring.
- Kit credential/model brokering, unified recall service, composite policy gate.
- Promotion of any WIP candidate into durable Kit memory (Phase 3).
