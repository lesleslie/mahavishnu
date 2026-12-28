---
status: active
role: canonical
kind: spec
date: 2026-12-27
last_reviewed: 2026-12-27
superseded_by:
blocks_on: []
topic: task-leases
title: "Task claim leases and commit-linked completion — design"
related:
  - docs/plans/2026-12-27-kata-inspired-task-leases.md
review:
  - 2026-12-27: final two-agent review (implementation-readiness + adversarial technical/security) — findings propagated into phases/validation
  - 2026-12-27: second-round multi-agent review (sqlite-specialist, security-auditor, backend-developer, observability-incident-lead, mcp-integration-expert lenses + random data-retention-specialist generalist) — findings reconciled
  - 2026-12-27: independent structure/contract review — findings reconciled
  - 2026-12-27: independent technical/security review — findings reconciled
---

# Task claim leases and commit-linked completion — design

## 1. Why

Session-Buddy's task system (`session_buddy/mcp/tools/tasks_*`) is the
canonical runtime task record. A `Task` has `owner`, `status`
(`open|in_progress|blocked|done|cancelled`), `priority`, `tags`, and
history, but no way for two agents to compete for an unowned task without
either colliding or taking a task forever. There is also no way to attach
a comment or the commit that completed a task to the task's history.

Kata (`katatracker.com`, v0.28.0) demonstrates four cheap primitives on
top of an existing task ledger: a claim lease with TTL and renewal
(`claim --ttl 2h --agent`), a “next unowned” query, comments, and closing
with a commit reference. This spec borrows those primitives into the
existing Session-Buddy task store — **no daemon, no second store, no
federation**, because Session-Buddy already owns task state and Mahavishnu
own the dispatch edge (`tasks_handoff_to_workflow`).

Outcome: a caller can list the next unowned task, claim it with a bounded
lease, renew/release it, comment on it, and complete it with a validated
commit SHA; conflicts are visible and stale leases are reclaimable.

## 2. Fresh-reader acceptance bar

- The only store is Session-Buddy's existing task representation
  (`core` model `Task` in `session_buddy/mcp/tools/tasks_models.py` plus
  the task metadata/history document maintained by `tasks_tools.py` and
  the sidecar in `tasks_storage.py`). No new database or background
  daemon is introduced.
- All new MCP tools live in `session_buddy/mcp/tools/tasks_tools.py` and
  are registered by its existing registration block (the list ending
  with `mcp.tool()(session_buddy_tasks_history)`).
- Every behavior below names its tool, fields, and error envelope.

## 3. Design

### 3.1 Data model additions (backward compatible)

Add optional fields to `Task` in `tasks_models.py`:

| Field | Type | Meaning |
|---|---|---|
| `claimed_by` | `str \| None` (same `OWNER_PATTERN` caller identity format) | caller holding the active lease |
| `claimed_at` | `datetime \| None` | when the current claim was taken |
| `lease_expires_at` | `datetime \| None` | UTC expiry; `None` means unclaimed |
| `lease_ttl_seconds` | `int \| None` | the TTL requested for the current claim (1..86400) |
| `claimed_from_status` | `Literal["open","blocked"] \| None` | status before the claim, restored on release |
| `owner_set_by_claim` | `bool = False` | true when the claim set a previously NULL owner |
| `completion_commit` | `str \| None` | hex commit SHA supplied to `tasks_complete` |
| `lease_expired` | `bool` computed field (`@computed_field`, excluded from persistence) | `lease_expires_at is not None and now >= lease_expires_at`; never stored |

All stored fields are optional with defaults, so old tasks and old clients
remain valid (`Task.model_config` keeps `extra="forbid"`). Claim fields and
history live in the existing task metadata document (the sidecar JSON and
reflection metadata already carry `history`); they are read through
`_build_task` and written through `_persist_task_update`. The 1 KiB cap
applies only to caller-supplied `metadata` (`tasks_models.py`); the whole
task metadata document is capped at `MAX_METADATA_BYTES = 262_144` in
`tasks_storage.persist_task_metadata` and raises `ValueError` when exceeded.
Bound the stored history (newest 200 entries or 200 KiB, trim oldest
comments/diffs first) and test near the cap so updates cannot fail
permanently.

### 3.2 Lease semantics

A **claim** is a lease, not a permanent owner transfer. `owner` remains
the accountability owner (and the existing rule that only the owner may
complete a task is unchanged). When a task has no `owner`, `tasks_claim`
sets `owner = caller` so a claimed task is always completable by its
claimant.

- **Claimable** tasks: visible to the caller and status in `open`,
  `blocked` (task must not be `done`/`cancelled`), `owner` is `None` or
  the caller, and no active lease exists (`claimed_by` is `None` or
  `lease_expired` is true).
- **Atomicity:** `tasks_claim`/`_renew`/`_release`/`_comment` (and every other metadata mutator: update/complete/link_workflow) run under a per-task `asyncio.Lock` keyed by reflection_id plus a conditional dual-store CAS (DuckDB reflection + SQLite sidecar with WAL/busy_timeout; re-read and re-check claimability inside the critical section before persisting). A sidecar `BEGIN IMMEDIATE` alone does not serialize the DuckDB write. A concurrent claim must produce exactly one winner; the loser receives
  `already_claimed`. Tests must exercise concurrent claims.
- Conflicting claims are rejected with a structured error envelope:
  `{"status":"error","error_code":"already_claimed","message":..., "details":{"claimed_by":..., "lease_expires_at":...}}`
  (same shape as existing `not_found`/`invalid_id_format` envelopes).
  `not_owner`/`already_claimed` are returned only after the visibility
  check; existing hiding behavior for invisible/not-owned tasks stays
  `not_found`. Details only describe a task the caller can already see.
- `tasks_claim(task_id, ttl_seconds=7200)`:
  1. Require `Permission.WRITE` via `derive_caller_identity` (mirrors
     `tasks_update`).
  2. Enter the per-task write lock, re-read the task, and enforce visibility
     (`enforce_visibility_filter`) before any state change; invisible
     returns `not_found` to avoid leaking existence.
  3. Re-check claimability inside the lock and reject with
     `already_claimed`, `not_owner`, or `invalid_state`.
  4. Set `claimed_by=caller`, `claimed_at=now`, `lease_expires_at=now+ttl`,
     `lease_ttl_seconds=ttl`, `claimed_from_status=<status before>`. If
     `owner is None`, set `owner=caller` and `owner_set_by_claim=True`; if
     status was `open` transition to `in_progress`.
  5. Append a `claimed` history entry (with prior holder if reclaiming an
     expired lease) and publish the existing task update event via
     `_emit_update_events` (no comment text in any event).
- `tasks_renew(task_id, ttl_seconds=7200)`: caller must equal
  `claimed_by`; expired leases may not be renewed (`lease_expired` error);
  extends `lease_expires_at`. History entry `lease_renewed`.
- `tasks_release(task_id)`: caller must equal `claimed_by` or `owner`;
  clears the lease fields, restores the status from `claimed_from_status`
  when the task is still `in_progress` (never overrides a user-set
  `blocked`), clears `owner` when `owner_set_by_claim` is true, and resets
  both claim-provenance fields; history entry `lease_released`.
- Expiry is **lazy**: no sweeper. A stale lease is treated as absent by
  `tasks_claim` and `tasks_next`, and `lease_expired` is computed on
  reads (not persisted). Any claim that displaces an expired holder
  records the prior holder in history and restores/clears owner per
  `owner_set_by_claim` before assigning the new claim.
- `tasks_next(limit=1, ...)` is read-only: returns visible **claimable**
  tasks (status `open`/`blocked`, owner `None` or caller, no active lease)
  ordered by priority (`critical` < `high` < `normal` < `low`) then
  `created_at`; optional `tag`, `parent_task_id`; `priority` is a real Task field; no `project` field exists
  filters mirror `tasks_list`; each item includes the computed
  `lease_expired` and claim fields. No event is published for a read.

### 3.3 Comments

New tool `session_buddy_tasks_comment(task_id, body)` (no `visibility`
parameter; visibility is inherited from the task):

- `body`: 1..2000 chars, stripped; requires `Permission.WRITE`, the task
  visibility filter applies, and the caller must be owner or active
  claimant (others get `not_found` per existing task authz convention).
- Appends one history entry under the per-task lock with
  `event_type="commented"`, `notes=body` (bounded), `actor=caller`,
  `timestamp`; returns the updated `Task`. Stored history entries for new
  flows use `{"event_type", "actor", "timestamp", "notes", "diff"}`;
  existing `_history_entries` records `{"field","before","after","actor","at"}`
  map to `updated`. `tasks_history` returns stored event types for new
  entries and keeps the old mapping for existing entries.
- `TaskEvent.event_type` in `tasks_models.py` is extended with
  `"claimed"`, `"lease_renewed"`, `"lease_released"`, `"commented"`.
- Comments do not change `status`/`owner`, do not publish comment bodies
  to the Redis task event bus, and do not trigger workflow dispatch.

### 3.4 Commit-linked completion

`session_buddy_tasks_complete(task_id, result_notes=None, commit=None)`:

- `commit` is optional; when supplied it must match
  `^[0-9a-fA-F]{7,64}$` (short or full SHA-1/SHA-256) and is stored as
  `completion_commit` on the task and in the `completed` history entry.
  Invalid format returns an `invalid_commit` error envelope before any
  mutation.
- Existing behavior (owner-only, `completed_by`, `completed_at`,
  `result_notes`) is unchanged; completing clears any active lease fields
  and records them in history. It remains **not** a dispatch trigger —
  only `session_buddy_tasks_handoff_to_workflow` is (T17 invariant).

### 3.5 Error envelopes and permissions

New error codes: `already_claimed`, `not_owner`, `invalid_state`,
`invalid_commit`, `lease_expired` (when renewing an expired lease).
Existing envelopes (`invalid_id_format`, `not_found`, `rate_limited`)
remain; `not_owner`/`already_claimed` are only returned for tasks the
caller can already see. `tasks_claim`/`renew`/`release`/`comment` use the
existing update rate limiter. All mutations emit history; event-bus
notifications come from `_emit_update_events` for metadata changes only
(never comment bodies).

## 3.9 Second-round review corrections (binding)

- **Atomicity across both stores:** task state is dual-stored — `_persist_task_update` writes the DuckDB reflection first and then the SQLite sidecar, and reads prefer reflection scalars. A sidecar `BEGIN IMMEDIATE` alone does not serialize claims or protect against existing read→await→write races. Use a per-task `asyncio.Lock` keyed by reflection_id + a conditional authoritative write (CAS on claim epoch/tags with row-count check and re-read on mismatch) covering DuckDB and sidecar; every mutator (`tasks_update`, `tasks_complete`, `tasks_link_workflow`, claim/renew/release/comment) must take the same guard. Add WAL/`busy_timeout`, map contention to a structured error, and add a crash-consistency test and file-backed concurrent-claim test (not in-memory sidecar).
- **Claimability and visibility:** `tasks_create` currently forces `owner=caller`/`visibility="private"`, `UpdateTaskRequest` has no owner, and private/team tasks are visible only to their owner — no task is claimable by a second agent. Define claimable = caller can see the task per visibility rules AND status ∈ {open, blocked} AND no active lease AND (owner is None OR owner == caller OR visibility is public/queue); the active lease-token holder (not only owner) may complete/update/release a public/queue task; allow queue visibility/unowned or public tasks (add `visibility` to `tasks_create` or an explicit unowned/public path); claim sets `owner=caller` only when `owner is None` and records the prior owner. Release/expiry must restore the prior owner (or `None`) and record `claimed_from_status`; update `enforce_visibility_filter` for queue semantics. `tasks_next` must scan `kind=task` without the forced-owner filter, include DuckDB-only tasks after restart, filter to claimable tasks, and use the real `tasks_list` filter set (`status, owner, tag, parent_task_id, include_legacy, k, cursor`); `Task.priority`/`priority_order` exist (`tasks_models.py:123,181`); there is no `project` field on Task — specify any new source.
- **Lease-holder identity:** under the default loopback deployment `derive_caller_identity` returns the same `user:<local>` for every caller, so caller equality cannot distinguish agents. Return a per-claim secret lease token (store only its hash) required for renew/release/comment by non-owners, or require an authenticated agent_id where available; document the shared-identity limit and test two loopback callers.
- **Screening/comments/history:** screen comment/history text (MemoryGuard/redaction) before the DuckDB write as well as the sidecar write — currently `_update_reflection` writes unscreened metadata first. Comments are arbitrary caller text (≤2000 chars): add comment edit/delete or task erase honoring ADR 020 correction/deletion; define one authoritative history store and delete from both; replace "bounded" wording with bounded event history (state cap, e.g. 200 entries/200 KiB, trimming order); keep the 262144-byte metadata cap and trim before the authoritative write.
- **Idempotency/state:** reclaim by the active holder is idempotent (same lease identity, may extend TTL); `lease_expired` is a computed field excluded from persistence with a documented JSON name; authz errors are returned only after visibility checks and holder identity in `already_claimed` is redacted for public/team tasks. Default TTL 7200 s conflicts with dispatch worktree TTL 86400 s — raise the default or require renewal in dispatch.
- **Observability:** add Prometheus counters `session_buddy_task_claim_total{outcome}` and `session_buddy_task_lease_renew_total{outcome}`, plus a read-time count of expired `in_progress` tasks and alert thresholds. The task event publisher is a typed no-op when unwired, so it cannot substitute for metrics.

## 4. Alternatives considered

- **Adopt kata as the task store** — rejected: introduces a local daemon
  and second source of truth beside Session-Buddy tasks and Mahavishnu's
  workflow dispatch edge.
- **Put leases in `mahavishnu coord` / `ecosystem.yaml`** — rejected:
  coordination YAML is cross-repo planning state, not a concurrent
  runtime ledger; no auth identity or event stream.
- **Background expiry sweeper** — rejected for now: lazy expiry keeps the
  task system daemon-free; a sweep can be added later over
  `history`/`lease_expires_at` if needed.
- **Comments as a separate table** — rejected: existing bounded
  history already stores per-task event records; extending event types
  avoids a migration and new store.

## 5. Acceptance checks

- `uv run pytest tests/unit/test_tasks_models.py tests/unit/test_tasks_tools.py tests/unit/test_tasks_storage.py tests/unit/test_tasks_events.py -q`
  (from `~/Projects/session-buddy`) passes with new tests covering:
  - claim an unowned task → `claimed_by`, `lease_expires_at`, status
    `in_progress`, history `claimed`;
  - second caller → `already_claimed` with holder/expiry details;
  - renew by holder works, renew by non-holder fails;
  - release clears claim; expired lease can be reclaimed and history
    records the displaced holder;
  - `tasks_next` returns only visible unclaimed open/blocked tasks in
    priority order and publishes no event;
  - comment appends `commented` history and enforces authz;
  - complete with `commit` stores `completion_commit` and rejects
    malformed SHAs; complete still triggers no workflow dispatch;
  - two concurrent claims (asyncio tasks and a file-backed dual-store CAS test) produce exactly one winner and one `already_claimed`;
  - releasing/reclaiming an expired claim clears a claim-set owner and
    restores `claimed_from_status`; a pre-existing owner is unchanged;
  - the bounded history cap keeps updates working near
    `MAX_METADATA_BYTES` (old entries trimmed deterministically);
  - comments never publish their body on the task event bus.
- Tool registration check: the Session-Buddy MCP tool list includes
  `session_buddy_tasks_claim`, `session_buddy_tasks_renew`,
  `session_buddy_tasks_release`, `session_buddy_tasks_next`,
  `session_buddy_tasks_comment` (and the existing tasks tools remain).
- `git diff` in Session-Buddy touches only the tasks modules, tests, and
  docs; no new database/table is created.

## 6. Traceability

- Plan: `docs/plans/2026-12-27-kata-inspired-task-leases.md`
- Requirements: `REQ-TASKLEASE-001` … `REQ-TASKLEASE-004` (declared in
  the plan frontmatter, `implementation_repo: session-buddy`).
- Existing contract: `docs/specs/2026-10-30-task-workflow-backlink-design.md`
  (T17 dispatch edge invariant), and Session-Buddy's task tests under
  `tests/unit/test_tasks_*.py`.
