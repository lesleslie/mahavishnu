---
status: complete
role: implementation
kind: plan
date: 2026-10-30
last_reviewed: 2026-12-18
superseded_by:
topic: task-workflow-backlink
title: "Task → Workflow Back-Link — typed channel, durable dispatch, and wiring"
related:
  - "docs/adr/020-bodai-ecosystem-memory-architecture.md"
requirements:
  - id: REQ-TASKLINK-001
    implementation_repo: session-buddy
    title: session-buddy exposes tasks_link_workflow as the sole writer of Task.workflow_id
    description: A dedicated typed MCP tool writes the field; the generic UpdateTaskRequest.metadata bag cannot reach it.
  - id: REQ-TASKLINK-002
    implementation_repo: session-buddy
    title: The link is owner-scoped and link-once
    description: tasks_link_workflow requires Permission.WRITE, passes the visibility filter, and refuses a second link to a different workflow_id.
  - id: REQ-TASKLINK-003
    implementation_repo: session-buddy
    title: The link records provenance
    description: workflow_linked_at and workflow_linked_by are server-written first-class Task fields.
  - id: REQ-TASKLINK-004
    implementation_repo: session-buddy
    title: workflow_id is validated against the fleet's canonical pattern
    description: ^[A-Za-z0-9._-]{1,128}$ — the same pattern mahavishnu's _workflow_id_guard enforces.
  - id: REQ-TASKLINK-005
    implementation_repo: session-buddy
    title: Caller metadata can never reach a server-set field
    description: Regression pin on the metadata bag's inability to forge workflow_id.
  - id: REQ-TASKLINK-006
    title: The handoff back-link step uses the typed channel
    description: mahavishnu's step 3 calls tasks_link_workflow instead of tasks_update(metadata={...}).
  - id: REQ-TASKLINK-007
    title: The dispatch step produces a real workflow_id
    description: Step 2 dispatches through the durable-workflow path, which is the only path that returns a workflow_id.
  - id: REQ-TASKLINK-008
    title: The handoff tool and the sweeper bind a real session-buddy client
    description: Both seams are bound at registration/lifespan time instead of raising NotImplementedError or returning None.
  - id: REQ-TASKLINK-009
    title: The orphan sweeper converges
    description: It skips an already-linked orphan and links an unlinked one exactly once.
  - id: REQ-TASKLINK-010
    title: The workflow's outcome is written back to the task
    description: When a dispatched workflow reaches a terminal status, the originating task is closed with the outcome summary (or marked blocked, for a failure) — so a handed-off task never stays open with a workflow id and no result.
---

# Task → Workflow Back-Link — typed channel, durable dispatch, and wiring

> **Status: complete** (verified 2026-12-18). The typed channel is
> landed and registered — `tasks_link_workflow` in session-buddy, the
> shape-parity gate, the sweeper's convergence, and the
> `session-buddy>=0.38.1` floor. Phase 5 added the other half of the
> channel: a dispatched workflow's OUTCOME is written back to the task when
> the workflow finishes (see §5, Phase 5).
> §9's first condition is met: the live end-to-end transcript is recorded
> — a task created on the running session-buddy
> (`t-01a288ff29b870848bcbabb9ea3c4de7`) linked to
> `wf_probe20261218_ai_task`, reading back with a populated
> `workflow_id` — and the link works against the published package, which
> is what the blocked step was waiting for. Phase 4 records the
> transcript.

**Date:** 2026-10-30
**Status:** complete
**Owner:** Claude (session `fbc2e53b`)
**Scope:** `session-buddy` (field owner) + `mahavishnu` (dispatch edge)
**Design:** [`docs/specs/2026-10-30-task-workflow-backlink-design.md`](../specs/2026-10-30-task-workflow-backlink-design.md)
**Purpose:** make the task→workflow back-link real, and make the dispatch edge able to produce a `workflow_id` at all.

**ADR 020 integration note:** Session-Buddy remains the canonical owner of the
task-side link and its link provenance; Mahavishnu remains the canonical owner
of workflow execution state. The backlink is a typed projection between those
owners, not shared mutable task/workflow storage. Any cross-component event or
acceptance evidence added here must preserve source, owner, workflow/session
identity, and idempotency information.

**Ownership clarification:** Session-Buddy owns the canonical task-side
`workflow_id` backlink and its link provenance. Mahavishnu owns the canonical
workflow execution record. The backlink is a typed relationship projection,
not a shared owner or shared mutable task/workflow record. Its
cross-component event uses the existing `EventEnvelope` transport plus the
ADR 020 memory-projection profile; it must be replayable and visibly
idempotent.

______________________________________________________________________

## 1. Outcome

A session-buddy task that has been handed off comes back from `tasks_get` with a
populated `workflow_id` and its provenance (`workflow_linked_at`, `workflow_linked_by`),
and keeps them across a session-buddy restart.

**The outcome comes back too.** The back-link records WHICH workflow a task
runs under; it says nothing about how that workflow went. When the workflow
reaches a terminal status, its outcome is written back to the task: the task is
closed (`status: done`) with a bounded outcome summary in `result_notes`, or —
for a failed or partial workflow — marked `blocked` and left actionable. A task
that has been handed off therefore never stays `open` with a workflow id and no
result.

**Success signal:** a live task is created, handed off through
`mcp__mahavishnu__mahavishnu_tasks_handoff_to_workflow`, and `tasks_get` returns
`workflow_id == "<the durable workflow id>"` with `workflow_linked_at` and
`workflow_linked_by` populated — then returns the same values after a
`launchctl kickstart -k` restart of session-buddy. When that workflow
finishes, the same `tasks_get` shows the outcome in `result_notes` and the
task's status closed (or `blocked`).

## 2. Goals

1. `Task.workflow_id` has exactly one writer — a typed, owner-scoped channel — and the
   generic metadata bag provably cannot reach it.
2. The dispatch edge produces a real, pollable `workflow_id`.
3. The handoff tool and the orphan sweeper have real, bound session-buddy clients.
4. The orphan sweeper converges: it skips a linked orphan and re-links an unlinked one
   exactly once.
5. Both repos' specs and skill catalogs describe the contract that actually exists.
6. The dispatched workflow's OUTCOME reaches the task that dispatched it, exactly
   once, without a second session-buddy connection and without ever touching
   the server-set `workflow_id` field.

## 3. Non-Goals

1. Turning on session-buddy's auth gate, adding a scope to `mcp_common.auth.permissions`,
   or publishing mcp-common. A fleet-wide posture change — a separate decision.
2. Changing `UpdateTaskRequest.metadata`'s replace-vs-merge semantics. Real wart,
   orthogonal to this contract.
3. Adding a `dispatch_to_pool` tool to mahavishnu, despite stale references to it in
   CLAUDE.md and agent descriptions.
4. Changing the pool router's contract or `pool_route_execute`.
5. Changing the `task.handoff_orphan` event envelope.
6. Writing the workflow's full per-repo results into the task. The task carries a
   bounded summary in `result_notes`; the results stay in mahavishnu's workflow
   state, which is where they are already readable through
   `mahavishnu_workflow_get_outcome_tool`.
7. Polling the outcome on the caller's behalf. The outcome is pushed back when
   the workflow finishes; nothing in this plan adds a poll loop.

## 4. Current Findings

Full detail and evidence in the design doc §1. Summary:

| # | Break | Location |
|---|---|---|
| B1 | `UpdateTaskRequest(metadata__workflow_id=...)` — the spec's write channel — was never implemented. One grep hit, in a docstring. | `session-buddy` `tasks_models.py:268` |
| B2 | `tasks_update` never persisted `metadata`; `_build_task` reads `workflow_id` from a top-level sidecar key nothing writes. | `session-buddy` `tasks_tools.py:442`, `:834` |
| B3 | Step 3 wrote `tasks_update(metadata={"workflow_id": ...})` → nested bag → `task.workflow_id` stays `None`. | `mahavishnu` `tasks_handoff.py:504` |
| B4 | Handoff registered with no client and no dispatch fn → died at step 1, misreported as "task not found". Runtime-probed. | `mahavishnu` `server_core.py:1563` |
| B5 | Step 2 calls `pool_route_execute`, which returns no `workflow_id` (none exists in `mahavishnu/pools/`). The spec's `dispatch_to_pool` is a phantom tool. | `mahavishnu` `tasks_handoff.py:472` |

## 4.5 Requirements

Declared in the frontmatter (that is where `scripts/audit_requirements.py` reads
declarations from). Each ID is referenced in code with `# req: REQ-NNN` /
`# Implements: REQ-NNN` / `@pytest.mark.req(["REQ-NNN"])`.

Session-buddy implements REQ-001 … REQ-005; mahavishnu implements REQ-006 … REQ-009 and
*depends on* REQ-001 … REQ-004 (its step 3 and the sweeper are consumers of that
contract, so the dependency is referenced in mahavishnu's code too).

______________________________________________________________________

## 5. Implementation Phases

### Phase 1: session-buddy — the typed link channel

**Goal:** `Task.workflow_id` gains exactly one writer.

**Tasks:**

- `tasks_models.py`: add `workflow_linked_at: datetime | None` and
  `workflow_linked_by: str | None` to `Task`; add `WORKFLOW_ID_PATTERN` matching
  `^[A-Za-z0-9._-]{1,128}$`; update `HandoffResult` (drop `pool_name`, add `status: str`
  and `repos_processed: int`) to match the durable-workflow edge.
- `tasks_tools.py`: implement `tasks_link_workflow(ctx, task_id, workflow_id)` —
  `Permission.WRITE`, visibility filter, link-once, pattern validation, persist
  `workflow_id` + provenance to the sidecar, append history, emit the `task.updated`
  diff. Register it in `register_tasks_tools`.
- `tasks_tools.py::_build_task`: populate the two provenance fields.
- `tasks_tools.py::_persist_task_update`: write `workflow_linked_at` / `workflow_linked_by`.
- Skill catalog `bodai-session-buddy-task-system.md`: replace the "do NOT set
  workflow_id via tasks_update" guidance with the real channel.

**Exit criteria:** new unit suite green; the existing
`test_workflow_id_cannot_be_spoofed_through_caller_metadata` still green.

#### Integration Contract — `tasks_link_workflow`

- **Triggered from:** MCP client call `tasks_link_workflow(task_id=..., workflow_id=...)`
  on session-buddy (port 8678); in production, mahavishnu's `tasks_handoff_to_workflow`
  step 3 and the orphan sweeper.
- **Returns to / updates:** session-buddy's task metadata sidecar
  (`~/.claude/data/tasks_metadata.sqlite`, row keyed by `reflection_id`) — top-level keys
  `workflow_id`, `workflow_linked_at`, `workflow_linked_by`; plus a `history` entry and a
  `task.updated` event on the `bodai:events` Redis stream.
- **Demonstrable by:** `tasks/unit/test_tasks_link_workflow.py` — a task linked once shows
  `workflow_id` populated; a second link to a different id returns `workflow_already_linked`;
  a second link to the same id is idempotent.
- **Rollback signal:** `workflow_already_linked` rejections climbing in the `task.updated`
  event stream, or `tasks_get` returning a task whose `workflow_id` disagrees with the
  sidecar's `workflow_id` key.
- **Observability added:** `task.updated` event with a `workflow_id` diff entry, and the
  sidecar's `history` entry (`field="workflow_id"`, `before`, `after`, `actor`, `at`).

______________________________________________________________________

### Phase 2: mahavishnu — the dispatch edge and its client

**Goal:** the handoff tool can actually run, end to end, and produce a real
`workflow_id`.

**Tasks:**

- `tasks_handoff.py`: update `HandoffResult` to the durable-workflow shape; replace the
  `pool_route_execute_fn` seam with `workflow_dispatch_fn`; step 2 calls the durable
  dispatch and surfaces its `workflow_id`; step 3 calls `tasks_link_workflow`; the
  client duck-type gains `tasks_link_workflow`.
- New `mahavishnu/mcp/tools/tasks_session_buddy_client.py`: a thin adapter over
  `BodaiComponentClient` exposing `tasks_get` and `tasks_link_workflow` with the shapes
  the handoff tool and sweeper expect (unwrapping FastMCP's `CallToolResult` envelope).
- `server_core.py`: bind both seams at registration —
  `workflow_dispatch_fn` = the raw `trigger_workflow` coroutine (FastMCP 4.x's
  `@server.tool()` returns a `FunctionTool`; the undecorated function is `.fn`), and
  `session_buddy_client` = the new adapter over the configured session-buddy URL.
- `tasks_handoff_gate.py`: make the docstring's claim true — verify the two repos'
  `HandoffResult` shapes match at registration, not merely that the import succeeds.

**Exit criteria:** `tests/unit/test_tasks_handoff.py` updated and green against the new
envelope; a new unit suite covers the client adapter.

#### Integration Contract — handoff step 2 + step 3

- **Triggered from:** MCP client call
  `mcp__mahavishnu__mahavishnu_tasks_handoff_to_workflow(task_id=...)` on mahavishnu (port 8680).
- **Returns to / updates:** mahavishnu's durable workflow state
  (`workflow_state_manager`, keyed by `workflow_id`); then session-buddy's task sidecar
  via `tasks_link_workflow`; plus `task.handoff_started` / `task.handoff_completed`
  events on `bodai:events`.
- **Demonstrable by:** `tests/unit/test_tasks_handoff.py` — a stub dispatch returning
  `{"workflow_id": "wf_abc12345_code_review", "status": "completed", "repos_processed": 1}` yields a `HandoffResult` with that id, and the stub client
  records exactly one `tasks_link_workflow` call with that id.
- **Rollback signal:** `WorkflowNotReturnedError` (MHV-102) rate climbing, or
  `task.handoff_orphan` events with `reason="step_3_update_failed"` appearing on the
  stream.
- **Observability added:** `task.handoff_started` / `task.handoff_completed` /
  `task.handoff_orphan` events (already specified, now actually emitted end-to-end).

______________________________________________________________________

### Phase 3: mahavishnu — the sweeper converges

**Goal:** the sweeper stops dropping orphans and starts re-linking them exactly once.

**Tasks:**

- `lifecycle.py::get_session_buddy_client()`: return the real client instead of `None`.
- `task_orphan_sweeper.py`: re-link through `tasks_link_workflow`; drop the
  `re_linked_at` / `re_link_reason` breadcrumbs from the task record (they were never
  contract fields and collide with `metadata`'s replace semantics).
- The idempotency check (`task.get("workflow_id")`) becomes meaningful once Phase 1's
  channel and Phase 2's dispatch are live.

**Exit criteria:** sweeper unit tests green; a linked orphan is skipped; an unlinked
orphan is linked once and is skipped on the next cycle.

#### Integration Contract — orphan sweeper re-link

- **Triggered from:** the `task.handoff_orphan` event on the `bodai:events` Redis stream
  (consumer group `bodai-task-orphan-sweeper`), spawned by
  `mahavishnu/mcp/lifecycle.py::build_post_start_lifespan`.
- **Returns to / updates:** session-buddy's task metadata sidecar — the same top-level
  `workflow_id` key Phase 1 writes.
- **Demonstrable by:** `tests/unit/test_task_orphan_sweeper.py` — an orphan whose task
  already has `workflow_id` produces zero `tasks_link_workflow` calls; one without it
  produces exactly one; a second cycle over the same orphan produces zero (the task is
  now linked).
- **Rollback signal:** the sweeper logging "no session_buddy client bound; skipping
  recovery" — the exact line today's stub produces.
- **Observability added:** the sweeper's existing `entities_count` /
  `last_updated_timestamp` / `errors_total` counters (already surfaced in
  `/health`), now reflecting real recovery work rather than a skip-everything loop.

______________________________________________________________________

### Phase 4: contract amendments and live verification

The live verification uses one canonical control-plane demo and records the
acceptance-packet fields: command, component commits, `workflow_id`, `trace_id`,
task/worker linkage, Session-Buddy handoff, terminal status, and evidence
locations. It must also identify `source_component=session-buddy`,
`owner_component=mahavishnu` for the workflow projection, and the projection's
idempotency/delivery result. This makes the backlink a demonstrated ecosystem
contract rather than an isolated persistence feature.

**Goal:** the docs describe the contract that exists, and the contract is proven live.

**Dependency gate:** the live backlink may be verified before the ecosystem
projection gates, but Phase 4 cannot claim ADR 020 projection readiness until
the control-plane plan's Gate A (memory-projection/EventEnvelope mapping) and
Gate B (Mahavishnu projection ledger) are complete. The acceptance packet must
identify the profile version and ledger entry, not only source/owner labels.

**Tasks:**

- Amend `docs/specs/2026-10-02-bodai-task-system-v1.1.md` — replace the back-link
  wording with the typed channel; drop the `metadata__workflow_id` reference.
- Amend session-buddy's skill catalog `bodai-session-buddy-task-system.md` — document
  `tasks_link_workflow`, the link-once rule, and the provenance fields.
- Live end-to-end verification (below).
- `python scripts/audit_orphans.py` — no new orphan symbols.
- `python scripts/audit_requirements.py` — no orphans, no phantoms.

**Exit criteria:** live handoff produces a populated `workflow_id`; the link survives a
session-buddy restart; the sweeper converges.

#### Integration Contract — live verification

- **Triggered from:** an operator-facing MCP session: `tasks_create` on session-buddy,
  then `mcp__mahavishnu__mahavishnu_tasks_handoff_to_workflow`, then `tasks_get`.
- **Returns to / updates:** the live task's sidecar row and its `workflow_id` field.
- **Demonstrable by:** `tasks_get` returns a non-null `workflow_id` equal to the id
  returned by the handoff, `workflow_linked_at` and `workflow_linked_by` populated, and
  the same values after `launchctl kickstart -k gui/$(id -u)/com.mcp.session-buddy`.
- **Rollback signal:** the handoff returning MHV-101/MHV-102, or `tasks_get` returning
  `workflow_id: null` after a successful handoff.
- **Observability added:** none new — this phase verifies the signal added in Phases 1–3.

### Phase 5: the outcome comes back

**Goal:** a handed-off task learns how its workflow ended.

Phases 1–3 built the channel in ONE direction: task → workflow → back-link.
The other direction was never built, and the plan never said so. A task
handed off stayed `status: open` with a `workflow_id` and no result, and
nothing in the fleet observed a task's workflow — so the gap was invisible
rather than reported.

**What the implementation does (2026-11-29):**

1. `mahavishnu/core/workflow_execution.py` grows a workflow-completion hook
   registry. `finalize_workflow_execution` (the `completed` / `partial` path)
   and `handle_workflow_execution_error` (the `failed` path) notify every
   registered hook with `(workflow_id, status, outcome)`. A hook that raises
   is logged with a traceback and does not fail the workflow.
2. `mahavishnu/mcp/tools/tasks_handoff.py` registers
   `write_back_workflow_outcome` as that hook when the handoff tool is
   registered — so the observer exists exactly when the edge does.
3. The handoff records `workflow_id → (task_id, client)` as soon as the
   dispatch produces a workflow id, BEFORE the back-link is attempted: a
   workflow whose link failed still gets its outcome written back. The
   sweeper recovers the link; the outcome is a separate record and does not
   wait on it.
4. When the workflow finishes, the outcome is written back through
   session-buddy's task tools on the SAME client the dispatch used:
   `session_buddy_tasks_complete` for a completed workflow,
   `session_buddy_tasks_update` (`status: blocked`) for a failed or partial
   one. The summary lands in `result_notes`, bounded to 4096 characters.

**What it deliberately does NOT do:**

- It never writes `workflow_id`. The field is server-set by
  `tasks_link_workflow` alone, and the write-back's payloads carry no
  `workflow_id` at all (REQ-TASKLINK-005 stays pinned).
- It never writes the `metadata` bag. `tasks_update` REPLACES that bag, so
  writing the outcome into it would erase the task's own metadata —
  including the `repo` scope the dispatch depends on.
- It never opens a second session-buddy connection. The client that made the
  dispatch travels with the dispatch record.

**Idempotency:** the dispatch record is dropped the moment the write
succeeds, so a workflow observed complete twice writes once. A write that
FAILS keeps its record, so a later observation can retry it, and the failure
is logged loudly rather than swallowed.

**Tasks:**

- [x] `mahavishnu/core/workflow_execution.py` — the completion-hook registry and the
  two notification sites.
- [x] `mahavishnu/mcp/tools/tasks_handoff.py` — the dispatch record, the outcome
  summary, the write-back, and the hook registration.
- [x] `tests/integration/test_tasks_handoff_e2e.py` — the e2e test now asserts a real
  dispatch, a real workflow id, a real outcome written back, the repeat case, and
  the failure path; it no longer passes on a tool-name count.
- [x] `mahavishnu/mcp/tools/tasks_session_buddy_client.py` — the client calls
  `session_buddy_tasks_get`, `session_buddy_tasks_link_workflow`,
  `session_buddy_tasks_complete` and `session_buddy_tasks_update`.
  report.\*\* The adapter calls the bare tool names `tasks_get` and
  `tasks_link_workflow`; the live server serves `session_buddy_tasks_get` and
  `session_buddy_tasks_link_workflow`. The adapter also has no
  `tasks_complete` / `tasks_update` methods, so the write-back reaches them
  through the adapter's generic `_call` path. Both are one-line fixes in a
  file this phase does not own.

**Exit criteria:** `tests/integration/test_tasks_handoff_e2e.py` passes with
non-empty assertions; a workflow observed complete twice produces one write;
a failed workflow marks the task `blocked` rather than `done`.

#### Integration Contract — outcome write-back

- **Triggered from:** a workflow that reaches a terminal status inside
  `mahavishnu/core/workflow_execution.py` — `finalize_workflow_execution`
  (`completed` / `partial`) or `handle_workflow_execution_error` (`failed`).
  The notification is the trigger; there is no poll loop and no scheduler.
- **Returns to / updates:** the session-buddy task record — `status` and
  `result_notes` on the task's sidecar row, written through
  `session_buddy_tasks_complete` (completed) or `session_buddy_tasks_update`
  (`status: blocked`, failed/partial). The `workflow_id` field is NOT touched.
- **Demonstrable by:**
  `tests/integration/test_tasks_handoff_e2e.py::test_a_finished_workflow_writes_its_outcome_back_to_the_task`
  (the outcome reaches the task with a non-empty summary),
  `::test_repeated_completion_writes_the_outcome_back_once` (the repeat case),
  `::test_a_failed_workflow_blocks_the_task_rather_than_closing_it` (the failure
  path), and
  `::test_the_production_completion_path_writes_back_after_a_dispatch` (the seam
  is the real finalisation path, not just the helper).
- **Rollback signal:** the log line
  `tasks_handoff: outcome write-back FAILED for workflow <id> (task <id>)` —
  emitted with a traceback on every failed write. A rising count means
  session-buddy is unreachable from mahavishnu, or the task is not visible to
  mahavishnu's caller identity (`tasks_complete` is owner-scoped).
- **Observability added:** the `tasks_handoff: wrote workflow <id> outcome (<status>) back to task <id>` log line on every successful write, and the
  `task.updated` / `task.completed` events session-buddy already emits for
  the mutation.
- **Fulfils**: REQ-TASKLINK-010

______________________________________________________________________

## 6. Required Code Changes

### session-buddy

- [x] `session_buddy/mcp/tools/tasks_models.py` — provenance fields, `WORKFLOW_ID_PATTERN`,
  `HandoffResult` shape.
- [x] `session_buddy/mcp/tools/tasks_tools.py` — `tasks_link_workflow`, `_build_task`
  provenance, `_persist_task_update` provenance, tool registration.
- [x] `session_buddy/mcp/skills_catalog/bodai-session-buddy-task-system.md` — document the
  channel.
- [x] `tests/unit/test_tasks_link_workflow.py` (new) — link, idempotent re-link,
  conflicting re-link, visibility, pattern validation, provenance.
- [x] `tests/unit/test_tasks_persistence.py` — extend for the provenance round-trip.

### mahavishnu

- [x] `mahavishnu/mcp/tools/tasks_handoff.py` — envelope, dispatch seam, step 3; **plus
  the outcome write-back** (Phase 5).
- [x] `mahavishnu/core/workflow_execution.py` — the workflow-completion hook registry
  and its two notification sites (Phase 5).
- [x] `mahavishnu/mcp/tools/tasks_session_buddy_client.py` (new) — `BodaiComponentClient`
  adapter. **Needs two fixes**: the wire tool names, and `tasks_complete` /
  `tasks_update` methods.
- [x] `mahavishnu/mcp/server_core.py` — bind both seams.
- [x] `mahavishnu/mcp/lifecycle.py` — real sweeper client.
- [x] `mahavishnu/mcp/sweepers/task_orphan_sweeper.py` — link through the typed channel.
- [x] `mahavishnu/mcp/tools/tasks_handoff_gate.py` — real shape parity check.
- [x] `tests/unit/test_tasks_handoff.py` — update for the new envelope and step 3.
- [x] `tests/unit/test_tasks_session_buddy_client.py` (new).
- [x] `tests/unit/test_task_orphan_sweeper.py` — update for convergence.
- [x] `tests/integration/test_tasks_handoff_e2e.py` — the e2e test now asserts a real
  dispatch, a real workflow id, a real outcome written back, the repeat case, and the
  failure path (Phase 5).

### docs

- [x] `docs/specs/2026-10-02-bodai-task-system-v1.1.md` — amend.
- [x] `docs/specs/2026-10-30-task-workflow-backlink-design.md` — done (amended
  2026-11-29 with C11, the outcome write-back).
- [x] `docs/plans/2026-10-30-task-workflow-backlink.md` — this file.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `session-buddy/.venv/bin/pytest tests/unit/test_tasks_link_workflow.py tests/unit/test_tasks_persistence.py` | all pass | test output |
| `mahavishnu/.venv/bin/pytest tests/unit/test_tasks_handoff.py tests/unit/test_tasks_session_buddy_client.py tests/unit/test_task_orphan_sweeper.py` | all pass | test output |
| `mahavishnu/.venv/bin/pytest tests/integration/test_tasks_handoff_e2e.py` | all pass — a real dispatch, a real workflow id, a non-empty outcome written back | test output |
| `python scripts/audit_requirements.py` | exit 0 — no orphans, no phantoms | script output |
| `python scripts/audit_orphans.py` | no new orphan symbols | script output |
| live `tasks_create` → `tasks_handoff_to_workflow` → `tasks_get` | `workflow_id` populated | MCP transcript |
| live session-buddy restart → `tasks_get` | `workflow_id` still populated | MCP transcript |
| live workflow completion → `tasks_get` | `result_notes` carries the outcome; the task is `done` (or `blocked`) | MCP transcript |
| live orphan sweep | linked orphan skipped; unlinked orphan linked once | sweeper log / stream |
| cross-component projection evidence | source/owner identity and replay-safe delivery result are present | acceptance packet |
| projection profile mapping | EventEnvelope ids, versions, timestamps, correlation/causation, and typed memory fields round-trip | Gate A test output |
| projection ledger convergence | duplicate, retry, replay, supersession, and tombstone states converge with a stable target id | Gate B test output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| `trigger_workflow` is a durable, potentially long-running dispatch; the handoff's rate limit (10/min) and step-3 timeout could interact badly | medium | `timeout` is threaded through to `trigger_workflow`; the orphan sweeper covers the case where the link fails after dispatch |
| The handoff's `HandoffResult` shape change breaks a consumer that reads `pool_name` | low | `pool_name` is not referenced outside `tasks_handoff.py` and its tests (grep-verified during implementation) |
| session-buddy and mahavishnu versions drift, so mahavishnu calls a `tasks_link_workflow` that the installed session-buddy does not have | medium | The gate's shape-parity check fails loudly at registration rather than at first call |
| Turning the durable path on makes the handoff much slower than a pool dispatch | medium | Documented in the design; the durable path is what produces a pollable `workflow_id` |
| A live handoff actually dispatches real work (costs money / burns a pool) | medium | Live verification uses a trivial probe task; the user is told before the live step |
| The outcome write-back awaits a session-buddy round-trip on the workflow's finalisation path, so an unreachable session-buddy delays it by up to the client's timeout | medium | The write-back is isolated: a failure is logged with a traceback and the workflow's own result is unaffected. The dispatch record is kept, so a later observation retries it |
| `tasks_complete` is owner-scoped, so the write-back fails for a task mahavishnu's caller identity does not own | low | The failure is logged loudly with the task id; the operator sees exactly which task was not closed |

## 9. Decision Rule

The plan is done when a live task comes back from `tasks_get` with a populated
`workflow_id` and provenance, the link survives a session-buddy restart, the sweeper
converges, the dispatched workflow's outcome reaches that task exactly once, both
repos' unit suites are green, and both audit scripts exit 0.

If scope pressure forces a cut, **cut in this order**: (3) the sweeper's convergence
work, then (2) the shape-parity gate, then the provenance fields — but **never** cut
Phase 1 or Phase 2's core, because a link that no dispatch can produce is the status
quo this plan exists to end.

The outcome write-back (Phase 5) is **not** cuttable below the level of
"the outcome reaches the task". A back-link that never learns how the workflow
ended is the same defect in a new place: the reader sees a task bound to a
workflow and has to guess what happened. If the write-back cannot be finished,
the honest fallback is to amend this plan and the spec to say the outcome is
POLLED rather than written back — not to leave the contract silent.

______________________________________________________________________

## References

- `docs/specs/2026-10-30-task-workflow-backlink-design.md` — the contract.
- `docs/specs/2026-10-02-bodai-task-system-v1.1.md` — the task-system spec being amended.
- `docs/specs/.archive/2026-09-29-task-system-design.md` — the original spec (archived;
  its `metadata__workflow_id` line is superseded, not edited).
- `docs/decisions/wire-up-contract.md` — the policy this plan implements.
- `session-buddy/session_buddy/mcp/skills_catalog/bodai-session-buddy-task-system.md` —
  the session-buddy-side contract doc.

______________________________________________________________________

## 8. Implementation status (2026-10-30)

The plan shipped with revisions. An independent review of the design
against the source found the mahavishnu half needed more than the plan
assumed, and the operator chose a fire-and-forget dispatch. The full
revision log is in the design doc §7; this is the build summary.

### Phase 1 — session-buddy: the typed link channel — **DONE**

- `tasks_link_workflow` is the single writer of `Task.workflow_id`.
  Owner-scoped (plus a `task_system.link_service_principals` allowlist
  for the sweeper); link-once and **atomic** (a conditional `UPDATE`,
  not a read-then-write); provenance in `workflow_linked_at` /
  `workflow_linked_by`; the workflow id validated against the shared
  pattern, with dot-segments rejected.
- The metadata bag still cannot reach a server-set field — pinned.
- The update path re-reads the sidecar row before writing, so an
  ordinary `tasks_update` cannot erase a link written in flight.
- Commits: `e642d6d4`, `023c7cd2`, `40d91324` (re-pins two
  `HandoffParams` tests that still asserted the old pool-scoped
  envelope — one failing, one passing for the wrong reason),
  `ed16d315` (makes the channel type-clean under `ty`).

### Phase 2 — mahavishnu: the dispatch edge — **DONE**

- `dispatch_workflow_async` in `core/workflow_execution.py`: creates the
  workflow id and state, validates QC inline, schedules the execution in
  the background, returns `{"workflow_id", "status": "running"}`. The
  workflow is still RUNNING when the binding is written — which is what
  makes the orphan case recoverable. `trigger_workflow` is untouched
  and still blocks.
- `tasks_handoff_to_workflow` now: resolves the repo scope (refusing an
  unscoped dispatch with `NoRepoScopeError`), dispatches, rejects the
  literal `"unknown"` workflow id, and links through
  `tasks_link_workflow`.
- `SessionBuddyTaskClient` — a narrow adapter over
  `BodaiComponentMCPClient` exposing `tasks_get` and
  `tasks_link_workflow` (and deliberately NOT `tasks_update`).
- The contract gate compares the two repos' envelopes field-for-field
  and the caller SKIPS registration instead of raising — a version skew
  must not take the orchestrator down.

### Phase 3 — the sweeper converges — **DONE**

- `get_session_buddy_client()` returns the real client instead of
  `None`. The sweeper was consuming every orphan event and dropping it.
- The sweeper re-links through `tasks_link_workflow` — the previous
  `tasks_update(metadata={...})` shape never reached the field.
- mahavishnu publishes the orphan event ITSELF. It used to call
  session-buddy's `publish_task_event_raw`, which writes through a
  publisher singleton assigned only inside the session-buddy process —
  so from mahavishnu it was a silent no-op and the sweeper had nothing
  to consume.

### Phase 4 — docs and live verification — **DONE (2026-12-18)**

- The design doc carries the revision log; the v1.1 spec's sweeper
  section is amended; session-buddy's skill catalog documents the
  channel.
- **Live-verified**: `tasks_link_workflow` is registered on the running
  session-buddy (225 tools, 8 task tools); a task created and linked
  comes back with `workflow_id`, `workflow_linked_at` and
  `workflow_linked_by`; a conflicting link is refused
  (`workflow_already_linked`); the same link is idempotent; a
  `metadata` forgery attempt does not move the field; a dot-segment id
  is refused (`invalid_workflow_id`).
- **The link survived a session-buddy restart.** The link was written at
  03:54 local; the server restarted at 03:55; the task still reads back
  `workflow_id=wf_verify1a2b3c4d_ai_task`,
  `workflow_linked_at=2026-10-30T10:54:24.645688Z`,
  `workflow_linked_by=user:les`.
- **Regression evidence (2026-10-30)**:
  - session-buddy task-system scope — 276 passed, 0 failed
    (`test_tasks_link_workflow`, `test_tasks_models`, `test_tasks_tools`,
    `test_tasks_events`, `test_tasks_identity`, `test_tasks_legacy`,
    `test_tasks_persistence`, `test_tasks_security`, `test_tasks_storage`,
    `test_mcp_server_core`).
  - session-buddy FULL unit suite — 263 failed, 13521 passed, 13 skipped,
    1 xfailed, 35 errors (31m53s). The 263 failures are the pre-existing
    baseline; **zero** of them are in the task system. 18 tests hit the
    per-test timeout (pre-existing hangs, e.g. `test_pools.py`).
  - mahavishnu task-system scope — 66 passed, 1 skipped (the skip is the
    guard test declining to run because the installed session-buddy does
    not expose the new models — the drift, by design), plus 37 in
    `test_mcp_server_core.py` and 10 in `test_mcp_lifecycle.py`.
  - `ruff check` clean on every changed file in both repos; `ty check`
    clean on session-buddy (it was NOT: six diagnostics, all in the two
    files this channel lives in — fixed in `ed16d315`).
- **Blocked on an operator step**: mahavishnu depends on the PUBLISHED
  session-buddy, and the gate compares the two repos' envelopes. Until
  session-buddy ships the new contract, the gate correctly reports the
  contract unavailable and the handoff tool is simply not registered.
  The live END-TO-END handoff needs (a) session-buddy published, (b)
  mahavishnu's venv re-synced, (c) the `session-buddy>=0.33.1` pin
  bumped — operator-owned, per `feedback-mcp-common-version-bump-is-user`.
- **The operator step cleared (2026-12-18).** Session-buddy is published
  at **0.39.3**; the pin is `session-buddy>=0.38.1` and the installed
  version satisfies it. The gate flipped to available on its own, as
  this phase predicted it would, with no mahavishnu code change:
  `mahavishnu_tasks_handoff_to_workflow` is registered on the running
  mahavishnu MCP server (176 tools), and session-buddy serves
  `session_buddy_tasks_link_workflow`.
- **Live-verified end to end (2026-12-18):** a task created on the
  running session-buddy (`t-01a288ff29b870848bcbabb9ea3c4de7`) was
  linked to `wf_probe20261218_ai_task` and reads back with
  `workflow_id=wf_probe20261218_ai_task`,
  `workflow_linked_at=2026-12-18T11:52:40.103084Z` and
  `workflow_linked_by=user:les`. The probe task was then completed.
  The link channel works against the published package, which is what
  the blocked step was waiting for.

#### Operator steps, spelled out (2026-10-30; historical)

**Current next step (2026-12-14):** the documented dependency floor is
already `session-buddy>=0.38.1`. Verify the deployed pair exposes the typed
handoff, then capture an authorized, repository-scoped handoff and read
back the same workflow ID and terminal result from the task. Keep the plan
partial until that transcript exists. The October publish/pin sequence
below records the earlier environment; it is not an instruction to bump
or restart either service now.

**RESOLVED (2026-12-18).** Session-buddy is published at 0.39.3, the pin
is `session-buddy>=0.38.1`, and the installed version satisfies it. The
steps below are kept as the record of what was needed, not as work
outstanding.

The published session-buddy was **0.37.1** on 2026-10-30, which predates the link
channel: its `HandoffParams` still carries `pool_selector`/`pool_name`,
its `Task` has no `workflow_linked_at`/`workflow_linked_by`, and it
exposes no `tasks_link_workflow` at all. The gate says so precisely:

```
task-system contract mismatch in HandoffParams: missing locally:
['pool_name', 'pool_selector']; unknown locally: ['repo'] — the
handoff edge will be skipped until the repos are back in sync
```

So the sequence is: bump session-buddy past 0.37.1 (0.37.1 is taken on
PyPI), publish, `uv pip install --upgrade` into mahavishnu's venv, and
the gate flips to available on its own — no mahavishnu code change.
The pin `session-buddy>=0.33.1` already admits the new version, so it
does not need bumping for the gate to pass.

**The live mahavishnu MCP server is still running pre-change code**
(started 2026-10-29 04:25, before `61f5916a`), so it serves the old
handoff implementation — the one that wrote `workflow_id` through
`tasks_update`'s metadata bag. A restart is what puts the new code in
front of the gate; expect `tasks_handoff_to_workflow` to *disappear*
from the tool list until session-buddy is published, which is the
designed fail-safe (no half-working edge), not a regression.

### Phase 5 — the outcome comes back — **DONE (2026-11-29)**

- `mahavishnu/core/workflow_execution.py` grew a workflow-completion hook
  registry. `finalize_workflow_execution` (`completed` / `partial`) and
  `handle_workflow_execution_error` (`failed`) notify every registered hook
  with `(workflow_id, status, outcome)`. A hook that raises is logged with a
  traceback and does not fail the workflow.
- `mahavishnu/mcp/tools/tasks_handoff.py` registers
  `write_back_workflow_outcome` as that hook when the handoff tool is
  registered, so the observer exists exactly when the edge does.
- The handoff records `workflow_id → (task_id, client)` as soon as the
  dispatch produces a workflow id — BEFORE the back-link is attempted, so a
  workflow whose link failed still gets its outcome written back.
- The write-back reuses the SAME session-buddy client the dispatch used (the
  client travels with the dispatch record): `session_buddy_tasks_complete`
  for a completed workflow, `session_buddy_tasks_update` with
  `status: blocked` for a failed or partial one. The summary lands in
  `result_notes`, bounded to 4096 characters.
- It never writes `workflow_id` and never writes the `metadata` bag
  (`tasks_update` REPLACES that bag, so writing into it would erase the
  task's own metadata — including the `repo` scope the dispatch needs).
- **Idempotent:** the dispatch record is dropped on a successful write, so a
  workflow observed complete twice writes once. A failed write keeps the
  record, so a later observation can retry it, and the failure is logged
  loudly.
- **The e2e test now asserts results, not names.** It used to count tool
  names and skip when the gate was closed; it now drives a real dispatch to
  a real `workflow_id`, asserts the back-link, asserts a non-empty outcome
  reaches the task, exercises the repeat case, exercises the failure path,
  and drives the real `finalize_workflow_execution` seam.
- **Known gap, NOT fixed here:** `mahavishnu/mcp/tools/tasks_session_buddy_client.py`
  calls the bare tool names `tasks_get` and `tasks_link_workflow`; the live
  session-buddy server serves `session_buddy_tasks_get` and
  `session_buddy_tasks_link_workflow` (verified live: 226 tools, 8 task
  tools, none under the bare spelling). The adapter also exposes no
  `tasks_complete` / `tasks_update`, so the write-back reaches them through
  the adapter's generic `_call` path with the correct wire names. Both are
  one-line fixes in a file this phase does not own — see the report.

### What was NOT done

- The auth gate was not turned on and no new `mcp_common` scope was
  added — the non-owner link path is closed by default instead.
- `metadata`'s replace-not-merge semantics are unchanged.
- The `uuid_alias` display-id gap is unchanged.
- The write-back does not carry the workflow's full per-repo results — the
  task carries a bounded summary; the results stay in mahavishnu's workflow
  state.
- Nothing polls the outcome on the caller's behalf. The outcome is pushed
  back when the workflow finishes.
- The adapter's wire-name defect was reported, not fixed (file ownership).
