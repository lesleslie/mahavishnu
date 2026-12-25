---
status: active
role: canonical
kind: spec
date: 2026-12-23
last_reviewed: 2026-12-24
superseded_by:
blocks_on: []
topic: continuity-contract
title: "Penny / Session-Buddy / Bodai-Kit Continuity Contract"
related:
  - docs/decisions/2026-12-23-continuity-ownership-map.md
  - docs/adr/020-bodai-ecosystem-memory-architecture.md
  - docs/specs/2026-10-30-task-workflow-backlink-design.md
  - docs/decisions/2026-11-27-native-llm-routing-service.md
  - docs/decisions/2026-12-11-oneiric-pax-bridge.md
  - docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md
  - docs/decisions/2026-12-06-pydantic-ai-posture.md
  - docs/plans/2026-11-20-fleet-memory-retrieval-quality.md
  - docs/plans/2026-12-11-pax-main-harness-and-review-economics.md
---

# Penny / Session-Buddy / Bodai-Kit Continuity Contract

**Status:** Active (2026-12-24)
**Scope:** the cross-system contract between the Penny/Pax harness, Session-Buddy
(evidence, code graph, Bodai task records), and Bodai-Kit (operator continuity).
It governs identity, capture, dedupe/promotion, privacy, failure behaviour, and
the read-only Phase 1 surface. `docs/decisions/2026-12-23-continuity-ownership-map.md`
is the ownership companion; ADR 020 remains the higher-level memory
architecture. Retrieval ranking and the provenance/promotion ladder are owned
by `docs/plans/2026-11-20-fleet-memory-retrieval-quality.md`; the Pax `bodai`
MCP mount is owned by Phase A3 of
`docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`. This contract
does not re-plan either.

## 1. Intent

Penny/Pax should present one coherent continuity view over two distinct stores
without becoming a third memory authority or a second task store:

- **Bodai-Kit** owns operator continuity: durable decisions, preferences,
  handoffs, reviewed lessons, open loops, commitments, and reminders.
- **Session-Buddy** owns session evidence (raw turns, reflections,
  project-scoped history, provenance), the canonical code graph, and the Bodai
  Task System's task records.
- **Mahavishnu** owns workflow/dispatch execution state.
- **Penny/Pax** is a harness and projection: it reads both stores, labels the
  owner of every row, and writes only through the owner's own API when a later
  phase authorizes a write.

This contract makes those boundaries concrete enough to implement and test.

## 2. Current surfaces

### 2.1 Bodai-Kit (HTTP on `127.0.0.1:8111`, MCP over stdio)

- Auth: `Authorization: Bearer <KIT_API_KEY>`; key/url from the process
  environment or `~/Library/Application Support/Kit Personal/hooks/pax.env`
  (`KIT_API_URL`, `KIT_API_KEY`, optional `KIT_API_KEY_FILE`).
- Session context header where applicable: `X-Kit-Session: <kit session id>`.
- Read endpoints used by this contract: `GET /health`, `GET /presence/stand`,
  `GET /presence/live`, `GET /kit/left-off`, `GET /open-loops/`,
  `GET /commitments`, `GET /care-threads/active`, `GET /memories/context`,
  `GET /capture/pause`, `GET /notifications/feed`, `GET /noticed`,
  `GET /kit/new-since`, `GET /federation/state`.
- Write endpoints named here for later phases: `POST /presence/conversations`,
  `POST /presence/sessions/close`, `POST /memories/wip`,
  `POST /chat/sessions/import`, `PUT /capture/pause`, `POST /kit/session`.
- MCP tools remain a first-class path for model-initiated work (`bodai_kit_*`).

### 2.2 Session-Buddy (MCP over HTTP at `http://localhost:8678/mcp`)

Penny calls read-only tools through a FastMCP client (the same pattern
`_fleet_status` already uses for Mahavishnu). Relevant tools:

- session: `session_buddy_session_welcome`, `session_buddy_status`,
  `session_buddy_get_context_insights`, `session_buddy_list_due_reminders`,
  `session_buddy_get_active_files`, `session_buddy_pre_compact_sync`,
  `session_buddy_start`, `session_buddy_end`;
- tasks: `session_buddy_tasks_list`, `session_buddy_tasks_search`,
  `session_buddy_tasks_create`, `session_buddy_tasks_update`,
  `session_buddy_tasks_complete`;
- history: `session_buddy_search_conversations`,
  `session_buddy_search_errors`, `session_buddy_search_by_file`,
  `session_buddy_quick_search`, `session_buddy_get_more_results`;
- code graph: `session_buddy_search_code_graph`,
  `session_buddy_code_impact_analysis`, `session_buddy_code_call_chain`;
- dedupe/promotion helpers: `session_buddy_fingerprint_search`,
  `session_buddy_find_duplicates`, `session_buddy_store_reflection`,
  `session_buddy_query_similar_errors`, `session_buddy_record_fix_success`.

Many SB tools return human-readable prose strings rather than typed objects;
Phase 1 treats their text as display text and must not parse it into authority
records. `session_buddy_tasks_list` takes `k` (not `limit`) and returns a typed
`TaskListResult`; `session_buddy_session_welcome` depends on server-global
connection state and is not relied on by the Phase 1 brief.

### 2.3 Penny/Pax

- Drop-in plugin: `.pax/home-assets/pax/plugins/penny.py` (welcome panel,
  startup snapshot, `/fleet`, footer segments, session lifecycle).
- Phase 2 lifecycle drop-in:
  `.pax/home-assets/pax/plugins/continuity_lifecycle.py` owns Kit presence
  registration/close, Session-Buddy start/pre-compact/end calls, and the
  session-end Kit WIP candidate.
- Phase 3 knowledge drop-in:
  `.pax/home-assets/pax/plugins/continuity_knowledge.py` owns explicit
  `/candidate`/`/candidates` reviewable Kit draft commands and `/fixes`/`/fix`
  Session-Buddy error/fix commands; draft approval stays in Kit.
- Existing continuity hooks: `.pax/home-assets/pax/hooks/hooks.json` wires
  `kit-onboard-inject.sh` (session start), `kit-wake-gate.sh` (before tool),
  `kit-hard-rules.sh` (before tool), `kit-recall-first.sh` (user prompt),
  `kit-capture.sh` (turn end, pre-compact, session end), and
  `mcp-pre-checkpoint-sync.sh` (pre-compact; its obsolete Session-Buddy stub
  was retired once the continuity plugin owned that call).
- `kit_inbox.py` consumes queued Kit direct messages while the session is idle
  via `GET /federation/state?deliver_carry=1`.
- Pax exposes `host.conversation.conversation_id`, `host.directory`,
  `host.console`, `host.conversation.messages`, and the plugin lifecycle hooks
  `on_session_start`, `on_session_end`, `on_conversation_changed`.
- Home assets are tracked here and published by `scripts/publish_home_assets.py`;
  the installed launcher currently drifts from tracked source, so a publish
  must reconcile assets first and never overwrite the newer installed launcher
  blindly.

## 3. Ownership summary

The complete matrix is in
`docs/decisions/2026-12-23-continuity-ownership-map.md`. For this contract:

| Kind | Owner | Rule |
|---|---|---|
| Continuity / durable memory / handoffs / open loops / commitments (including due-dated ones) | Bodai-Kit | Only Kit reviews and promotes; projections are read-only |
| Session-scheduled reminders | Session-Buddy scheduler | Session-scoped scheduling, not operator continuity; projections are read-only |
| Session evidence / reflections / conversations / code graph | Session-Buddy | Evidence stays evidence; promotion into Kit is reviewed |
| Bodai task record | Session-Buddy task system | `workflow_id` is written only by `tasks_link_workflow` |
| Workflow / dispatch execution state | Mahavishnu | Task records link to it; they do not replace it |
| Runtime delegated tasks | Pax | Ephemeral; never mirrored to Kit or Session-Buddy |
| Session-local privacy suppression | Pax | Pax cannot silently change Kit's global pause |

## 4. Identity and presence

### 4.1 Identifiers

| Name | Source | Notes |
|---|---|---|
| `pax_conversation_id` | `host.conversation.conversation_id` | Stable for the Pax conversation; used as `source_session_id` when a service accepts it |
| `kit_session_id` | Latest `bodai_kit_wake` result (`conv:...`) | Reused across turns; never invented |
| `kit_delivery_address` | `bodai_kit_presence()` / wake payload | Opaque; only for messaging |
| `sb_session_id` | Session-Buddy's own session object/result | Opaque; never synthesized by Pax |
| `workflow_id` | Mahavishnu | Linked from a Bodai task only through `tasks_link_workflow` |

Rules:

1. IDs are opaque. Never derive, rewrite, or hash another component's ID.
2. Cross-system references use typed links pointing at the owner and its ID; no
   record copies another owner's record.
3. When a service accepts `source_session_id`, Pax passes
   `pax_conversation_id` (never a Kit session id as though it were a Pax
   conversation id). The per-service `session_id` remains that service's own.
4. If an ID is unknown (session not yet woken, SB unavailable), omit optional
   fields rather than fabricating a placeholder.

### 4.2 Presence lifecycle (Phase 2)

- On session start, when Kit is reachable, register the Pax conversation with
  `POST /presence/conversations` using `source_session_id = pax_conversation_id`,
  `surface = "pax"`, and project/workspace metadata. Reuse the existing
  `kit_session_id` when a wake already opened a session; do not create a second
  session for the same conversation.
- On session end, close only the session Pax registered, with
  `POST /presence/sessions/close`. On crash, Kit's presence window expires the
  stale entry; Pax must not delete another session.
- Presence is a live-state projection, not durable memory.
- Messaging into a session is delivered through Kit's queued delivery path
  already consumed by `kit_inbox.py`; Pax never polls or writes another
  session's inbox directly.

## 5. Capture contract

### 5.1 Capture events and owners

| Event | Owner destination | Phase | Notes |
|---|---|---|---|
| `session_start` | Read-only context pack; optional Kit presence registration | Phase 1 read; Phase 2 presence | No writes to Kit or SB memory in Phase 1 |
| `turn_end` | Session-Buddy capture (existing hook path) + Kit transcript import (existing `kit-capture.sh`) | existing | Both are existing independent writes; Phase 2 unifies invocation/idempotency |
| `pre_compact` | Session-Buddy `pre_compact_sync` / structured checkpoint; Kit WIP checkpoint if opted in | Phase 2 | Must not block compaction; idempotent per event key |
| `session_end` | Session-Buddy `end`; Kit session-end handoff/WIP candidate; close presence | Phase 2 | Candidate only — never automatic promotion to durable Kit memory |

### 5.2 Unified capture rules (Phase 2)

1. One Pax-side capture orchestrator invokes each owner's own API. It does not
   transform one owner's record into the other's format beyond the explicit
   candidate shape.
2. Every capture carries a deterministic idempotency key derived from
   `(pax_conversation_id, event, turn_index_or_content_hash)`. Retrying the same
   event must not duplicate a record.
3. A capture call has a short timeout (3 s per owner) and never blocks turn
   completion or compaction; a failure is logged and does not cancel the other
   owner's capture.
4. Raw transcripts go only to the owner that stores evidence (Session-Buddy,
   and Kit's existing import path where configured). Kit receives a WIP/handoff
   candidate, not the raw transcript, for promotion review.
5. Shared identifiers (`source_session_id`, `content_hash`, `sensitivity`,
   `project`) are copied into each owner's own envelope; no new wire envelope
   is invented.
6. Capture fails open for the user session and closed for claims: missing
   capture is reported as unavailable/stale, never as a successful memory.

## 6. Dedupe, provenance, and promotion

This contract fixes identity and display boundaries only; it does not
re-specify retrieval ranking or the promotion ladder, which remain owned by
`docs/plans/2026-11-20-fleet-memory-retrieval-quality.md` under ADR 020.

- **Identity of a record:** owner + that owner's id remain authoritative.
  `content_hash` is a duplicate/integrity key, not an identity.
- **Provenance:** each cross-system projection or candidate carries
  `source_component`, `owner_component`, `source_session_id`, `project`,
  `content_hash`, `sensitivity`, and `supersedes`/`source_ref` where applicable
  (ADR 020 field names).
- **Promotion:** Session-Buddy reflection evidence → explicit candidate →
  review → promoted Kit memory. Indexing, recall hits, or successful replay
  never authorize promotion. Corrections and tombstones are owner-issued.
- **Dedupe:** Kit's match/recall and Session-Buddy's fingerprint tools may flag
  possible duplicates or contradictions. They must not auto-merge or delete;
  the UI shows both owners and lets the operator decide.
- **Federated reads:** every row names its owner and freshness; partial
  failures are shown per source, and results from one store are never
  presented as if they came from the other.

## 7. Privacy and scope

- Kit scopes: `work`, `personal`, `general`, and session access scope; Kit
  sensitivity follows the mcp-common envelope values (including `white`,
  `green`, `amber`, `red` where present).
- Session-Buddy evidence is project-scoped; code graph is project-scoped.
- Pax inherits the workspace's project and the operator's session scope. A
  project/coding session requests `work` by default and must not pull
  `personal` memories into the welcome brief, status row, or automatic
  context unless the operator explicitly asks for that scope.
- Personal or sensitive records are not displayed in the footer/status row.
  Truncated output must not reveal content the current scope cannot read.
- Secrets, credentials, and raw environment values are never captured or
  displayed; existing redaction rules apply before any projection.
- Capture pause:
  - Kit `/capture/pause` is Kit's own operator-control state, not ecosystem
    control-plane state; no component routes another owner's writes through it;
  - Pax may apply a session-local suppression (operator-chosen), but Penny
    only reports it and never flips Kit's pause silently;
  - if Kit capture is paused, Kit reads still work; capture writes are skipped.

## 8. Failure modes and budgets

| Situation | Behaviour |
|---|---|
| Kit unreachable / timeout | Show Kit rows as unavailable; Session-Buddy rows still render; capture to Kit skipped/logged |
| Session-Buddy unreachable / timeout | Show SB rows as unavailable; Kit rows still render |
| Both unavailable | Welcome brief/commands say unavailable; no stale value presented as current |
| 401/403 | Report `auth` unavailable, do not retry with another key, do not print the token |
| Partial response / missing fields | Render only present fields; mark missing data unknown; never invent statuses |
| Stale presence/read state | Age the data; never use presence as proof of a live session beyond Kit's window |
| Duplicate/contradictory memory | Show owner-labelled candidates; no auto-merge |
| Capture failure | Do not block the turn; log with event key; retry only idempotently |

Budgets:

- Footer/status segments: synchronous and cheap; no network calls. Network
  refreshes happen in the background task (existing `BRANCH_REFRESH_SECONDS` /
  `KIT_REFRESH_SECONDS` pattern), with stale markers.
- Startup context pack: gather Kit and SB reads concurrently with a total
  budget of one `STARTUP_BUDGET` (3 s); partial results are accepted and
  rendered as they arrive (existing welcome live-update pattern).
- Slash commands: per-owner timeout 3 s; return a plain-text unavailable
  message instead of raising.
- No retry loops in interactive rendering; a single bounded retry only for
  idempotent background capture.

## 9. Read-only projections and commands (Phase 1)

Phase 1 adds no writes to Kit or Session-Buddy. Proposed surfaces:

1. **Welcome continuity brief** — under the workspace/snapshot in the welcome
   panel: a short, truncated Kit line (`/kit/left-off`) and a Session-Buddy line
   (due reminders / open tasks), each labelled with its owner and omitted when
   unavailable. No personal scope; `session_buddy_session_welcome` is not a
   dependency because its server-global connection state is unreliable.
2. **Native commands**:
   - Kit: `/recall <query>` (read-only memory search), `/stand` (where things
     stand), `/noticed` (Kit read state, if wired).
   - Session-Buddy: `/errors <query>`, `/file <path>`, `/convo <query>`,
     `/impact <symbol>` (read-only code graph).
3. **Read-only combined views** (command/panel): bill of Kit open
   loops/commitments/reminders and Session-Buddy tasks, each row labelled by
   owner. No close/create/complete actions in Phase 1.
4. **Status row** remains additive and cheap; at most a single quiet summary
   fragment (for example a Kit/SB availability or due count), never personal
   content.
5. **Skills** (read-only, orchestrating existing MCP tools):
   `recall-everywhere`, `resume-work`, `delegate-brief`, `fix-from-history`.
   These may also exist as skills without corresponding new Penny plumbing;
   usage determines whether a command/panel is promoted.

All Phase 1 projections are read-only: no `POST`/`PUT`/`PATCH`/`DELETE` to
Kit or Session-Buddy, and no new persistent state beyond existing plugin
caches (which are cleared at session end).

## 10. Phase boundaries

- **Phase 1 (this plan):** read-only context brief, native read commands,
  read-only work view, read-only skills; tests and live checks.
- **Phase 2 (next plan):** Session-Buddy lifecycle hooks (start/pre-compact/
  end), unified capture orchestration with shared IDs and idempotency,
  live presence registration, session-end checkpoint candidate.
- **Phase 3:** reviewed reflection promotion candidate flow, error/fix
  writeback gated and deduped, memory-write guard consideration.
- **Deferred or closed explicitly:** continuity-side action bridges for Kit
  loops/reminders and Session-Buddy tasks (the first slice — Kit open-loop
  actions, Session-Buddy task create/complete, and Session-Buddy reminder
  create/cancel — is governed by
  `docs/decisions/2026-12-24-continuity-action-bridges.md`); automatic
  reflection mirror remains rejected; Kit model integration is read-only
  model list/status only with credential brokerage deferred; unified recall is
  the read-only `/recall-all` command; composite policy gate remains not
  authorized (the narrow explicit reflection-aware lint preflights for
  `/candidate` and `/loop add` are governed by
  `docs/decisions/2026-12-24-continuity-policy-guard.md`). Bidirectional sync
  is closed and not planned. See
  `docs/decisions/2026-12-24-continuity-scope-closure.md`. The shipped
  `docs/specs/2026-10-30-task-workflow-backlink-design.md` task→workflow
  contract stands unchanged. Each new bridge requires its own decision and is
  not authorized by this contract.

## 11. Validation and acceptance

- Unit tests cover ID handling, owner formatting, timeout/unavailable fallbacks,
  scope filtering, and command handlers with mocked HTTP/MCP clients.
- Live checks against the running services (Kit `:8111`, Session-Buddy
  `:8678`, Mahavishnu `:8680`) verify read commands return labelled data and
  unavailable states behave honestly.
- Phase 1 validation asserts no write HTTP method is used against Kit or
  Session-Buddy by the new read-only code paths.
- Published plugin must match tracked source; home-asset drift must be
  reconciled before publish (see §2.3).

## 12. Risks and open questions

- Session-Buddy tools often return prose strings rather than typed records;
  read views must tolerate text and avoid parsing authority from it.
- Kit `GET /open-loops/` and `GET /commitments` return personal continuity;
  the default scope must be `work` and personal never shown implicitly.
- Presence registration and capture orchestration need the Phase 2 auth/path
  decisions (Kit API key and session headers) and should not be smuggled into
  Phase 1.
- The installed launcher currently differs from the tracked launcher; do not
  publish all home assets until that drift is intentionally reconciled.
- Kit's own `/tasks/` and Session-Buddy's Bodai tasks remain distinct; a
  future read-only union must label them separately and never merge records.

## 13. References

- `docs/adr/020-bodai-ecosystem-memory-architecture.md`
- `docs/decisions/2026-12-23-continuity-ownership-map.md`
- `docs/specs/2026-10-30-task-workflow-backlink-design.md`
- `docs/decisions/2026-11-27-native-llm-routing-service.md`
- `.pax/home-assets/pax/plugins/penny.py`, `kit_inbox.py`
- `.pax/home-assets/pax/hooks/hooks.json`, `.pax/home-assets/pax/hooks/kit/`
