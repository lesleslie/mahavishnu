---
status: active
role: implementation
kind: plan
date: 2026-12-27
last_reviewed: 2026-12-28
superseded_by:
blocks_on:
  - session-buddy/docs/plans/2026-11-07-task-metadata-single-store.md
authorization: authorized
topic: task-leases
title: "Kata-inspired task claim leases, next-unowned, comments, and commit-linked completion"
related:
  - docs/specs/2026-12-27-task-claim-leases-design.md
  - docs/specs/2026-10-30-task-workflow-backlink-design.md
review:
  - 2026-12-27: final two-agent review (implementation-readiness + adversarial technical/security) — findings propagated into phases/validation
  - 2026-12-27: second-round multi-agent review (sqlite-specialist, security-auditor, backend-developer, observability-incident-lead, mcp-integration-expert lenses + random data-retention-specialist generalist) — findings reconciled
  - 2026-12-27: independent structure/contract review — findings reconciled
  - 2026-12-27: independent technical/security review — findings reconciled
requirements:
  - id: REQ-TASKLEASE-001
    title: "A task can be claimed with a bounded TTL lease, renewed by its holder, released, and reclaimed lazily after expiry"
    implementation_repo: session-buddy
  - id: REQ-TASKLEASE-002
    title: "tasks_next returns visible, unclaimed open/blocked tasks in priority order without side effects"
    implementation_repo: session-buddy
  - id: REQ-TASKLEASE-003
    title: "Tasks support bounded comments recorded in the bounded task history with the caller's identity"
    implementation_repo: session-buddy
  - id: REQ-TASKLEASE-004
    title: "Task completion accepts a validated commit SHA, records it in history, and preserves the no-dispatch-on-complete invariant"
    implementation_repo: session-buddy
---

# Kata-inspired task claim leases, next-unowned, comments, and commit-linked completion

**Spec:** [`docs/specs/2026-12-27-task-claim-leases-design.md`](../specs/2026-12-27-task-claim-leases-design.md)

> **Status note (2026-12-28).** Blocked on Session-Buddy's
> `docs/plans/2026-11-07-task-metadata-single-store.md` Task 7 (retire the
> SQLite task-metadata sidecar, an operator-deferred step; Tasks 1–6 are
> landed). Until Task 7 lands, the dual-store CAS rule in §4.6 / Phase 2 is
> subordinate to the landed single-store design: the reflection store
> (`reflections_v2.metadata`) is authoritative and the sidecar is a
> transitioning mirror. Reconcile the CAS with Task 7's sidecar deletion
> before starting Phase 2.

## 1. Outcome

Session-Buddy's task MCP tools gain claim leases with TTL and renewal,
a `tasks_next` query for unclaimed work, task comments, and optional
commit-link completion. Two agents can no longer silently work the same
`open` task: the loser gets a structured `already_claimed` envelope with
the holder and expiry. Kata's idea is borrowed; its daemon and store are
not.

Success signal: the acceptance checks in the spec pass in
`~/Projects/session-buddy`, the new tools appear in the Session-Buddy MCP
tool list, and tasks remain stored exactly where they were (reflections +
sidecar metadata; no new table).

## 2. Goals

1. Extend `Task` with optional claim/lease fields and `completion_commit`
   without breaking existing task records or clients.
2. Add `session_buddy_tasks_claim`, `_renew`, `_release`, `_next`, and
   `_comment` MCP tools with the existing auth/visibility/rate-limit
   envelopes.
3. Extend the bounded task history event types for claim lifecycle,
   comments, and completion commit; keep `tasks_history` readable for old
   and new entries.
4. Keep `tasks_complete` strictly non-dispatching (T17 invariant).

## 3. Non-Goals

- No kata daemon, federation, Git team memory, or local issue store.
- No change to Mahavishnu `coord` / `ecosystem.yaml` (planning ledger)
  and no new Mahavishnu MCP task tools.
- No background lease-expiry sweeper; expiry is computed lazily.
- No task reassignment of a user-owned task by someone other than its
  owner, and no new task-ownership model.
- No comments threading/mentions/notifications beyond history records.

## 4. Current Findings

- `~/Projects/session-buddy/session_buddy/mcp/tools/tasks_models.py`:
  `Task` has `owner`, `status` (`open|in_progress|blocked|done|cancelled`),
  `priority`, `tags`, `metadata`, no claim/lease fields; `TaskEvent`
  event types are `created|updated|completed|cancelled|handoff_started| handoff_completed|handoff_orphan`.
- `tasks_tools.py` persists task metadata/history in the sidecar +
  reflection metadata (`_persist_task_update` appends to `history`);
  `tasks_history` reads `metadata["history"]` and currently maps entries
  to `updated`; `tasks_complete` enforces `task.owner == caller` and is
  explicitly non-dispatching (T17). `_persist_task_update` is a read-
  modify-write with no CAS/lock, so claim writes must add serialization
  (per-task asyncio.Lock + dual-store CAS over DuckDB reflection and SQLite sidecar); the whole task metadata
  document is capped at `MAX_METADATA_BYTES = 262_144`
  (`tasks_storage.persist_task_metadata`) and history must be bounded.
- Existing tool names: `session_buddy_tasks_create`, `_list`, `_get`,
  `_update`, `_complete`, `_link_workflow`, `_search`, `_history`; tests
  live in `tests/unit/test_tasks_models.py`, `test_tasks_tools.py`,
  `test_tasks_storage.py`, `test_tasks_events.py`; live tool surface test
  is `tests/integration/test_live_tool_surface.py`.
- Kata's features considered: `kata next --unowned --agent`, `claim --ttl 2h`, comments, close with commit; not adopted: daemon, team
  federation, its own store.

## 4.5 Requirements

Mirror of frontmatter: `REQ-TASKLEASE-001` (claim/renew/release/lazy
expiry with atomic per-task serialization and owner restoration),
`REQ-TASKLEASE-002` (`tasks_next`), `REQ-TASKLEASE-003` (comments),
`REQ-TASKLEASE-004` (commit-linked completion, no dispatch). All are
implemented in `session-buddy`.

## 4.6 Second-round review corrections (binding)

- Apply the spec's §3.9 binding rules: per-task async lock + conditional Dual-store CAS across DuckDB reflection and sidecar for every mutator (update/complete/link_workflow/claim/renew/release/comment); file-backed/WAL/busy_timeout; crash-consistency and concurrent-claim tests.
- Fix the claimability premise: add queue/unowned/public task creation/visibility and a claimable filter (visible ∧ status open/blocked ∧ no active lease); claim sets owner only when unset and restores prior owner on release/expiry; record `claimed_from_status`; `tasks_next` scans `kind=task`, includes DuckDB-only tasks, uses the real `tasks_list` filter set via `k`/cursor (priority/priority_order exist on Task; no project field; specify any new source).
- Add per-claim secret lease token (hash stored) for renew/release/comment by non-owners; document loopback shared-identity limit.
- Screen comments/history before both stores; implement comment edit/delete (or task erase) per ADR 020; define one authoritative history store; replace "bounded" with bounded history cap; keep metadata under 262144 bytes; add MemoryGuard round-trip tests.
- Add Prometheus metrics/counters (`session_buddy_task_claim_total`, `session_buddy_task_lease_renew_total`, expired-in-progress count) and alert thresholds; raise default lease TTL or require renewal for 86400s dispatch.
- Add profile/surface fixture tasks: update Session-Buddy `profiles.py` registration tier, profile fixtures (`scripts/capture_profile_fixtures.py`, `tests/fixtures/{minimal,standard,full}/tool_names.json`), `EXPECTED_FULL_TOOL_COUNT` + README/AGENTS counts, `TASK_SYSTEM_TOOLS` in `tests/integration/test_live_tool_surface.py`, and recapture Mahavishnu's `tests/fixtures/mcp_surface/tools_list.json` via `scripts/check_mcp_tool_surface.py --capture`.
- Use file-backed sidecar in tests (not in-memory).

## 5. Implementation Phases

### Phase 1: Task model and persistence fields

**Goal:** claim/lease fields and `completion_commit` round-trip through
the existing task metadata/history document.

**Tasks:**

- Extend `Task` in `tasks_models.py` with optional `claimed_by`,
  `claimed_at`, `lease_expires_at`, `lease_ttl_seconds`,
  `claimed_from_status`, `owner_set_by_claim`, `completion_commit`, and a
  computed (non-persisted) `lease_expired` as specified in spec §3.1; add
  validators (caller pattern, tz-aware datetimes, TTL 1..86400, commit
  regex).
- Update `_build_task`, `_persist_task_update`, `_read_task_metadata`
  and `_history_entries` so fields survive sidecar/reflection metadata
  round-trips and old tasks deserialize with defaults; add a bounded
  history policy (newest 200 entries or 200 KiB, trim oldest first) under
  `MAX_METADATA_BYTES = 262_144` and a test near the cap.
- Keep the 1 KiB cap on caller-supplied `metadata`; add a test that
  server-managed claim fields/history are not rejected by it.
- Extend `TaskEvent.event_type` literal with `claimed`, `lease_renewed`,
  `lease_released`, `commented`; define the new history entry dict shape
  and keep existing events unchanged.

**Exit criteria:** model/serialization tests pass for old and new task
documents; no new database table is created.

#### Integration Contract

- **Triggered from:** task read/write paths
  `session_buddy/mcp/tools/tasks_tools._build_task` and
  `_persist_task_update` in `session-buddy`.
- **Returns to / updates:** the existing task metadata document
  (`metadata_json` sidecar row + reflection metadata `history` list);
  optional claim fields and `completion_commit` live there.
- **Demonstrable by:** `uv run pytest tests/unit/test_tasks_models.py tests/unit/test_tasks_storage.py -q`
  with new field round-trip/back-compat tests.
- **Rollback signal:** existing test suite fails on old task fixtures or
  a task document exceeds the sidecar serialization limit (`tasks_storage`
  size error logged).
- **Observability added:** existing task update events (`_emit_update_events`)
  continue; no new log channel in this phase.
- **Fulfils:** `REQ-TASKLEASE-001`, `REQ-TASKLEASE-004`
- **Code markers:** `# req: REQ-TASKLEASE-001` / `# req: REQ-TASKLEASE-004`
  on the model fields/validators.

### Phase 2: Claim, renew, release, and next tools

**Goal:** agents can lease work and discover unclaimed work through MCP.

**Tasks:**

- Final-review propagation: replace sidecar-only `BEGIN IMMEDIATE` with per-task asyncio.Lock + conditional dual-store CAS covering `tasks_update`/`tasks_complete`/`tasks_link_workflow`/claim/renew/release; add queue/public `tasks_create` visibility + `enforce_visibility_filter` queue semantics; add `lease_token_hash` + per-claim token; default TTL 86400s matching dispatch or require renewal; add Prometheus counters + expired-in-progress count.
- Use a per-task asyncio.Lock (keyed by reflection_id) plus a conditional dual-store CAS (DuckDB reflection + SQLite sidecar, WAL/busy_timeout) for claim/renew/release/comment/update/complete/link_workflow: re-read and re-check claimability inside the lock before persisting, so concurrent claims produce exactly one winner.
- Add `session_buddy_tasks_claim(ctx, task_id, ttl_seconds=86400)`,
  `session_buddy_tasks_renew(...)`, `session_buddy_tasks_release(...)`,
  and `session_buddy_tasks_next(...)` in `tasks_tools.py` with the auth
  (derive_caller_identity), visibility filter, rate limiter, and error
  envelopes from spec §3.2/§3.5 (`not_owner`/`already_claimed` only
  after visibility check).
- Implement lazy expiry (`lease_expired` computed at read, never stored;
  expired lease reclaimable; prior holder recorded in history); status
  transition `open → in_progress` on claim; record
  `claimed_from_status`; set `owner = caller` only when previously unowned
  and set `owner_set_by_claim`; restore status/owner on release and
  expired-lease reclaim.
- Register all four tools in the existing tasks registration block.
- Emit history entries (`claimed`, `lease_renewed`, `lease_released`) and
  call `_emit_update_events` for metadata mutations; `tasks_next` is
  read-only and emits nothing.
- Implement `tasks_next` filtering/ordering per spec §3.2 (claimable only:
  visible, status open/blocked, owner None or caller, no active lease;
  priority then `created_at`; optional filters matching `tasks_list`).

**Exit criteria:** tests cover claim success/conflict, renew by
holder/non-holder, release, expired reclaim, and `tasks_next` ordering +
no-event; tool registration test sees all four names.

#### Integration Contract

- **Triggered from:** Session-Buddy MCP tools
  `session_buddy_tasks_claim`, `session_buddy_tasks_renew`,
  `session_buddy_tasks_release`, `session_buddy_tasks_next` registered in
  `session_buddy/mcp/tools/tasks_tools.py`.
- **Returns to / updates:** task record in reflections + metadata sidecar
  (`claimed_by`, `claimed_at`, `lease_expires_at`, `lease_ttl_seconds`,
  `history` entries) and existing task event bus via
  `_emit_update_events`.
- **Demonstrable by:** `uv run pytest tests/unit/test_tasks_tools.py -q -k "claim or renew or release or next or concurrent"`.
- **Rollback signal:** any `tasks_claim`/`next` contract test failure;
  duplicate-claim test failure means agents can collide — revert the tool
  registration.
- **Observability added:** task history entries (`claimed`,
  `lease_renewed`, `lease_released`) and existing event-bus publish from
  `_emit_update_events`; add Prometheus counters `session_buddy_task_claim_total{outcome}` and `session_buddy_task_lease_renew_total{outcome}`, expired-in-progress count, and alert thresholds.
- **Fulfils:** `REQ-TASKLEASE-001`, `REQ-TASKLEASE-002`
- **Code markers:** `# req: REQ-TASKLEASE-001` on claim/renew/release,
  `# req: REQ-TASKLEASE-002` on `tasks_next`.

### Phase 3: Comments and commit-linked completion

**Goal:** a task carries bounded comments and a validated completion
commit in its history.

**Tasks:**

- Final-review propagation: comment edit/delete per ADR 020 and single authoritative history store; screen comments/history before DuckDB + sidecar writes; MemoryGuard round-trip tests; bounded history cap; active lease-token holder may complete/update public/queue tasks.
- Add `session_buddy_tasks_comment(ctx, task_id, body)` per spec §3.3
  (no `visibility` parameter; visibility inherited from task): require
  `Permission.WRITE`, visibility filter, owner-or-active-claimant
  authorization, body 1..2000 chars, append `commented` history entry
  with `notes=body` under the per-task lock, return updated task; register
  it; never publish comment bodies on the task event bus.
- Extend `session_buddy_tasks_complete` with optional `commit` validated
  against `^[0-9a-fA-F]{7,64}$`; store `completion_commit`, include it in
  the `completed` history entry, clear claim fields/restore owner per
  claim provenance, and preserve the no-dispatch behavior (T17).
- Update `tasks_history` mapping so new history event types are returned
  with their stored type and old entries still work.

**Exit criteria:** tests cover comment authz/limit/history, commit
validation/rejection, completion clears lease, and no workflow dispatch
on complete.

#### Integration Contract

- **Triggered from:** MCP tools `session_buddy_tasks_comment` and the
  extended `session_buddy_tasks_complete` in
  `session_buddy/mcp/tools/tasks_tools.py`.
- **Returns to / updates:** task `history` entries (`commented`,
  `completed` with commit) and `completion_commit`; task event bus via
  `_emit_update_events` for the completion mutation.
- **Demonstrable by:** `uv run pytest tests/unit/test_tasks_tools.py tests/unit/test_tasks_events.py -q -k "comment or commit or complete"`.
- **Rollback signal:** the existing T17 test
  (`test_tasks_complete_does_NOT_dispatch_even_with_handoff_prefix`)
  failing, or a completion with an invalid commit being accepted.
- **Observability added:** task history entries; completion event-bus
  payload unchanged (commit is carried in the task metadata/history, not
  a new dispatch trigger).
- **Fulfils:** `REQ-TASKLEASE-003`, `REQ-TASKLEASE-004`
- **Code markers:** `# req: REQ-TASKLEASE-003` on comments,
  `# req: REQ-TASKLEASE-004` on commit validation/completion.

### Phase 4: Validation, docs, and MCP surface alignment

**Goal:** the new tools are discoverable, documented, and the task system
contract is readable by future agents.

**Tasks:**

- Final-review propagation: register in Session-Buddy `profiles.py` `REGISTRATION_MAP`/tier, update `tools/__init__` re-exports and `discovery_tools`, refresh `scripts/capture_profile_fixtures.py` fixtures, `EXPECTED_FULL_TOOL_COUNT`/README/AGENTS counts, `TASK_SYSTEM_TOOLS`, and recapture Mahavishnu `tests/fixtures/mcp_surface/tools_list.json`; use `k`/cursor filter naming; test with file-backed sidecar.
- Update Session-Buddy docs/tool descriptions and task documentation with
  claim/number semantics, error envelopes, and the no-sweeper decision.
- Extend the task tests to cover tool-list registration and visibility/
  identity auth from `tasks_identity`; update
  `tests/integration/test_live_tool_surface.py` (and any task docs) for
  the five new tool names; run `ruff`/type checks and the Session-Buddy
  test suite.
- Add the concurrent-claim test (two `tasks_claim` calls under controlled
  scheduling) proving exactly one winner.
- Update this plan's requirement markers in code (`# req: ...`) and note
  the implementation status.

**Exit criteria:** the spec acceptance checks pass; all new tools are in
Session-Buddy's served tool list; no unrelated tool signatures changed.

#### Integration Contract

- **Triggered from:** Session-Buddy MCP server startup tool registration
  and the project test/quality commands.
- **Returns to / updates:** Session-Buddy docs + test files; any checked-in
  MCP tool surface/docs snapshot that names tasks tools.
- **Demonstrable by:** `uv run pytest tests/unit/test_tasks_models.py tests/unit/test_tasks_tools.py tests/unit/test_tasks_storage.py tests/unit/test_tasks_events.py -q`
  and a server `tools/list` check showing the five new names.
- **Rollback signal:** missing new tool in `tools/list` or a snapshot diff
  failing outside the expected task-tool additions.
- **Observability added:** none beyond task events/history.
- **Fulfils:** `REQ-TASKLEASE-001`, `REQ-TASKLEASE-002`,
  `REQ-TASKLEASE-003`, `REQ-TASKLEASE-004` (surface/docs evidence for all
  four).
- **Code markers:** none new (documentation/test phase).

## 6. Required Code Changes

In `~/Projects/session-buddy`:

- [ ] `session_buddy/mcp/tools/tasks_models.py` — claim fields, commit
  field, computed `lease_expired`, `TaskEvent` event types/validators.
- [ ] `session_buddy/mcp/tools/tasks_tools.py` — persistence/build
  changes; `tasks_claim`/`renew`/`release`/`next`/`comment`; extended
  `tasks_complete`; history mapping; registration.
- [ ] `tests/unit/test_tasks_models.py`, `test_tasks_tools.py`,
  `test_tasks_storage.py`, `test_tasks_events.py` — new tests.
- [ ] Session-Buddy docs/tool descriptions mentioning the tasks tools and
  any checked-in MCP tool surface snapshot/registry.

## 7. Validation Matrix

| Tool / command (in `session-buddy`) | Expected outcome | Evidence |
|---|---|---|
| `uv run pytest tests/unit/test_tasks_models.py tests/unit/test_tasks_tools.py tests/unit/test_tasks_storage.py tests/unit/test_tasks_events.py -q` | all pass, new tests included (including concurrent claim and cap tests) | output |
| `uv run pytest tests/unit/test_tasks_security.py tests/unit/test_tasks_identity.py tests/integration/test_live_tool_surface.py -q` | authz regressions green and surface updated | output |
| `rg -n 'session_buddy_tasks_(claim|renew|release|next|comment)' session_buddy/mcp/tools/tasks_tools.py` | all five registered | rg output |
| Session-Buddy tool-list/registration test or live `tools/list` | five new names present, old names intact | test/log |
| `uv run ruff check session_buddy/mcp/tools/tasks_*.py tests/unit/test_tasks_*.py` | clean | output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Task metadata document exceeds `MAX_METADATA_BYTES` (262_144) as history grows | Medium | Implement the bounded history policy (newest 200 entries or 200 KiB, trim oldest comments/diffs deterministically) and test near the cap; keep the 1 KiB cap on caller metadata only. |
| Concurrent claims race in read-modify-write | High | Use the per-task asyncio.Lock + dual-store CAS (DuckDB reflection + sidecar) on every mutator; file-backed WAL/busy_timeout; add concurrent-claim and crash-consistency tests. |
| Lease expiry clock/timezone bugs | Medium | Require tz-aware UTC datetimes; tests around boundary expiry; computed `lease_expired` uses one injected clock in tests. |
| Claim/authz conflicts with visibility rules | Medium | Reuse `derive_caller_identity` and `enforce_visibility_filter`; mirror existing task envelope tests. |
| Comments carry sensitive data into history | Medium | Bound body length; bounded history retention; visibility filter enforced on reads; never publish comment bodies on the task event bus. |
| Accidental dispatch from completion commit | High impact if missed | Keep complete non-dispatching; add regression test alongside T17 test. |

## 9. Decision Rule

Done when claim leases + next + comments + commit completion are served
by Session-Buddy, all task tests pass (including the concurrent-claim
test), and the T17 no-dispatch invariant is still proven. If scope must
be cut, cut comments first; never cut the no-dispatch test, authz checks,
per-task atomicity, or lazy-expiry conflict handling.
