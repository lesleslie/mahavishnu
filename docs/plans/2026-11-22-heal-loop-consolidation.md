---
status: complete
role: implementation
kind: plan
date: 2026-11-22
last_reviewed: 2026-12-24
superseded_by:
blocks_on: []
topic: routing-composition
requirements:
  - id: REQ-HEAL-001
    title: "Every heal entry point reaches the same healing implementation"
  - id: REQ-HEAL-002
    title: "The heal CLI reports the tasks it found and the tasks it healed"
  - id: REQ-HEAL-003
    title: "The three-layer self-heal protocol is wired into the heal loop"
  - id: REQ-HEAL-004
    title: "The heal loop records what it healed, in a durable store."
title: "Heal loop consolidation — one healing implementation, three entry points"
---

# Heal loop consolidation

## 1. Outcome

There is one healing implementation, and every entry point reaches it.
The three-layer protocol that was built for it is either wired in or
removed. The heal loop records what it healed.

## 2. Goals

1. Make the CLI, the MCP tool and the protocol one system rather than
   three.
2. Stop the CLI reporting "DLQ is empty" when the queue is not empty.
3. Give the self-heal package either a caller or an honest end.

## 3. Non-Goals

- Redesigning the healing policy — what counts as healable, how many
  attempts, when to escalate. This plan fixes the plumbing, not the
  judgement.
- The git-level heal layer the June 2026 plan promised. It has no
  consumer and no live symptom; see §4.4.
- The `self_heal_audit_log` table. Phase 3 makes the record durable; if
  the table stays blocked, the record moves to the store that exists.

## 4. Current Findings

### 4.1 Three entry points, three implementations (original findings; superseded by Phases 1–3)

| Entry point | Reads from | Heals | State |
|---|---|---|---|
| `mahavishnu_heal_workflows` (MCP tool, `mahavishnu/mcp/server_core.py:1348-1405`) | FAILED workflows from `workflow_state_manager` (not the DLQ) | via `app.error_recovery_manager.monitor_and_heal_workflows()` | **wired** to failed workflows, but returns a hard-coded `{"status": "success", "message": "Healing process initiated"}`; description pinned at `tests/fixtures/mcp_surface/tools_list.json:731-732` |
| `mahavishnu workflow heal` (CLI, `mahavishnu/_main_cli.py:219-255` → helper `_async_heal_workflows` at `mahavishnu/_main_cli.py:525-558`) | PENDING tasks from a **fresh local** `DeadLetterQueue()` | loops `dlq.retry_task` | **wired to an empty queue**; checks `result.get("status") == "retried"` while `retry_task` returns `{"success": ...}` |
| `mahavishnu/core/self_heal/` (the protocol package) | — | — | **unwired** |

Phase 1 (2026-12-22) now routes the CLI and MCP tool through the same
`monitor_and_heal_workflows()` implementation and drains pending DLQ tasks;
see the progress note at the end.

Current state (2026-12-24): both entry points reach
`ErrorRecoveryManager.monitor_and_heal_workflows()`, which drains FAILED
workflows and pending DLQ tasks; the CLI reports found/healed counts. Since
tool version 3.0.0 the MCP tool starts the pass in the background and returns
`status: "started" | "already_running" | "error"` — the counts are logged,
not returned.

### 4.2 The CLI cannot see the queue it is meant to drain

The plan's original headline quote was truncated. The helper at
`mahavishnu/_main_cli.py:404-436` **does** loop over tasks and return a
`healed` count. The defects are real, but different:

1. `dlq = DeadLetterQueue()` at `_main_cli.py:411` is a fresh
   **in-memory** queue. `list_tasks` reads only `self._queue`
   (`mahavishnu/core/dead_letter_queue.py:870-890`); there is no persisted
   read path, so the queue is always empty in a new CLI process.
2. `retry_task` raises `RuntimeError` when no retry callback is configured
   (`dead_letter_queue.py:806-809`), and `start_retry_processor` — the only
   way to set that callback — has no production caller.
3. The CLI outcome check at `_main_cli.py:424` tests
   `result.get("status") == "retried"`, but `retry_task` returns
   `{"success": ...}` (`dead_letter_queue.py:826-853`), so `healed` can
   never increment.
4. `app.dlq` is only created by `create_dlq_integration()`
   (`dlq_integration.py:384-423`), which had no production caller:
   `bootstrap.initialize_runtime_services` wired
   `workflow_state_manager`, `resilience_manager` and
   `error_recovery_manager`, but not `dlq`.
5. `monitor_and_heal_workflows` reads only FAILED workflows and returns
   `None` (`resilience.py:986-1012`); the MCP tool ignores that return.

The comment in the CLI documents the cause precisely. What it does not do
is close the gap. **An operator running `mahavishnu workflow heal` is told
there is nothing to heal.** The MCP tool reaches the same queue through
the app (once `app.dlq` is wired), but did not drain it either.

### 4.3 The protocol package has no caller

`mahavishnu/core/self_heal/` exported eight public names at plan time —
`l1_retry`, `L1RetryExhaustedError`, `L2Noop`, `extract_rule`,
`apply_rule`, `record_rule`, `RuleStore`, `RuleRecord` (eleven as of Phase
3, adding `HealRecord`, `HealRecordStore`, `make_heal_record_id`) — and its own
docstring describes the intended shape:

> Three-layer self-heal protocol (Spec #4, Phase 2).
> L1 (transient retry), L2 (no-op), L3 (rule extraction) …
> MCP wiring follows when the `self_heal_audit_log` table is unblocked.
> Substrate status: `sql_blocked`. v0 is in-memory only.

**Nothing in the fleet imports it.** The only importer is
`tests/unit/test_self_heal.py`. The package was last touched on
2026-10-15, so the orphan audit's 30-day window has moved past it and the
gate structurally cannot see it — a fully built, fully tested, entirely
unwired package.

The `self_heal_audit_log` table was never created: no migration mentions
it. So L3's rule store is in-memory and its records go nowhere.

### 4.4 What the archived plan wanted

`docs/plans/.archive/2026-06-22-three-layer-self-heal.md` (2026-06-22)
promised a different shape — `mahavishnu/core/heal/` with `protocol.py`,
`l1.py`, `l2.py`, `l3.py`, `metrics.py`, plus `mahavishnu/core/git_heal.py`
with `push_with_heal`, `rebase_with_heal`, `merge_with_heal`, plus
`mahavishnu/cli/heal_coverage_cli.py`. Its architecture note read:

> Generic protocol in `mahavishnu/core/heal/` … Git-specific
> implementations in `mahavishnu/core/git_heal.py` using the protocol.
> Existing `heal_workflows` (per-workflow) is the outer loop; this is the
> inner loop.

**That intent is still unmet, and the shape is what actually shipped.**
The three layers exist, under different filenames
(`l1_retry.py`, `l2_noop.py`, `l3_rule_store.py`). The outer loop exists and
is wired (`resilience.py:1281`, reachable from the MCP tool and from a
sweeper at `resilience.py:2451`, calling at `:2457`). **The inner loop was
never connected to the outer one.**

The git layer was never built at all — `core/heal/`, `core/git_heal.py`
and `cli/heal_coverage_cli.py` do not exist, and `rebase_with_heal` /
`merge_with_heal` appear nowhere. The merge pipeline's own retry logic
(`merge_to_main.py:430`) retries *review verdicts*, not git failures, so
there is no consumer for a git-heal wrapper.

**Verdict on the archived plan:** superseded by the implementation that
actually shipped, which took a different shape and delivered the outer
half. The inner half — the protocol wired into the outer loop — is still
owed, and that is this plan.

### 4.5 A duplicate implementation in a sibling repo

`crackerjack/core/self_heal/` — a package directory per
`docs/audit-inventory/2026-11-28-doc-contradiction-audit.md` — exists
alongside mahavishnu's, with its own test
(`crackerjack/tests/core/test_self_heal.py`). Two implementations of the
same idea, in two repos, with no shared contract. It is outside this
repo's reach; Phase 4 is a cross-repo decision only.

## 4.5 Requirements

- **REQ-HEAL-001** — Every heal entry point reaches the same healing
  implementation.
- **REQ-HEAL-002** — The heal CLI reports the tasks it found and the
  tasks it healed.
- **REQ-HEAL-003** — The three-layer self-heal protocol is wired into
  the heal loop or removed.
- **REQ-HEAL-004** — The heal loop records what it healed, in a durable
  store.

> `REQ-HEAL-003` moved into the frontmatter list when Phase 2 landed
> (2026-12-24) and is stamped at `mahavishnu/core/resilience.py`.
> `REQ-HEAL-004` moved into the frontmatter list when Phase 3 landed
> (2026-12-24) and is stamped at
> `mahavishnu/core/self_heal/record_store.py` and
> `mahavishnu/core/resilience.py`.

## 5. Implementation Phases

### Phase 1: One healing implementation

**Goal:** the CLI, the MCP tool and the protocol call the same function.

**Tasks:**

1. Choose the single implementation. `resilience.py`'s
   `monitor_and_heal_workflows` is the one with a caller and the one the
   MCP tool already reaches; it becomes *the* healing entry point.
2. Give it a source of truth for "what needs healing" that both surfaces
   can reach — the failed workflows it reads today, plus the dead-letter
   tasks the CLI meant to read. The two are different populations
   (a workflow that failed vs a task whose event could not be
   delivered), so the healing implementation takes both, rather than one
   replacing the other.
3. Fix the CLI to call it. The CLI is a separate process from the running
   server, so it cannot read the server's in-memory `app.dlq`; it reaches
   the same queue through the store the queue is persisted to, or through
   the MCP server's tool. Pick one and record it in the CLI's docstring.
4. Make the CLI report what it found and what it healed, rather than a
   fixed "no_failed_workflows" string.
5. Stamp `REQ-HEAL-001` and `REQ-HEAL-002`.

**Exit criteria:** with pending dead-letter tasks present, `mahavishnu workflow heal` reports them and heals them; the MCP tool reports the
same population.

**Decision (2026-12-22) — persisted read path.** The CLI uses the persisted
read path rather than calling the MCP tool over HTTP. It needs to work
when the MCP server is not running, and the app already has a file-backed
`workflow_state_manager`; adding an optional JSON `state_path` to
`DeadLetterQueue` (defaulted in `create_dlq_integration` to
`<state dir>/dlq/tasks.json`) gives both processes the same pending queue.
`bootstrap.initialize_runtime_services` now constructs `app.dlq` through
`create_dlq_integration`, and `monitor_and_heal_workflows` supplies a retry
callback to `retry_task` so the unconfigured-callback `RuntimeError` is not
hit. The choice is recorded in `_async_heal_workflows`'s docstring.

#### Integration Contract — `mahavishnu workflow heal`

- **Fulfils**: `REQ-HEAL-001`, `REQ-HEAL-002`
- **Triggered from**: the operator running `mahavishnu workflow heal`
  (`mahavishnu/_main_cli.py:219-255`), which calls `_async_heal_workflows()` at
  `mahavishnu/_main_cli.py:525-558`.
- **Returns to / updates**: the dead-letter queue's task states — healed
  tasks leave `PENDING` — and the CLI's own output, which reports the
  `found` and `healed` counts from
  `ErrorRecoveryManager.monitor_and_heal_workflows()`.
- **Demonstrable by**: `pytest tests/unit/test_dead_letter_queue.py -q`
  (state-path persistence) plus
  `pytest tests/unit/test_main_cli.py -k TestWorkflowHeal -q` (seeds a
  pending task and asserts found/healed with the real `retry_task` return
  shape) and `pytest tests/unit/test_resilience_patterns.py -k monitor_heals_dlq -q`.
- **Rollback signal**: the CLI reports `healed: 0` while the queue still
  holds pending tasks — the exact condition Phase 1 removes, and visible
  as a non-zero pending count in the command's own output.
- **Observability added**: the count of tasks found and healed, in the
  command's output, and in the healing implementation's log.

### Phase 2: Wire the protocol in, or take it out

**Goal:** the three-layer protocol either runs inside the heal loop, or
it is gone from the tree.

**Tasks:**

1. Decide, and write the decision down before writing the code:

   - **Wire it.** L1 (`l1_retry`) wraps the heal attempt with bounded
     attempts and exponential backoff; L2 (`L2Noop`) marks a heal that
     deliberately did nothing; L3 (`extract_rule` / `RuleStore`) turns a
     failed heal into a rule. The heal loop calls L1 around each attempt
     and L3 on each failure.
   - **Or remove it.** Delete `mahavishnu/core/self_heal/` and
     `tests/unit/test_self_heal.py`, and note the removal in the
     changelog.

   **Semantic conflict to resolve first:** `execute_with_resilience` never
   raises — it returns `{"success": False, ...}` and already has its own
   retry loop — while `l1_retry` retries only raised exceptions. L1 cannot
   wrap that call as-is; Phase 2 must adapt L1 to inspect the result dict
   or wrap a raising boundary before wiring it. Do not wire L1 without
   resolving this.

2. If wiring it: the outer loop gains the inner loop, which is exactly
   what the June 2026 plan's architecture note described and what never
   happened.

3. If removing it: the L2Noop marker string that "downstream callers
   depend on" has no downstream callers — verify that before deleting,
   and record the verification.

4. Move `REQ-HEAL-003` into the frontmatter `requirements:` list when
   this phase lands, and stamp `REQ-HEAL-003`.

**Exit criteria:** `rg` finds no production module exporting a
self-heal symbol that nothing imports; and the heal loop either retries
through L1 or the package is gone.

#### Integration Contract — the self-heal protocol in the heal loop

- **Triggered from**: the healing implementation's attempt loop, from
  Phase 1.
- **Returns to / updates**: the heal attempt's outcome — retried,
  succeeded, or recorded as a rule — and the rule store's contents.
- **Demonstrable by**: `pytest tests/unit/test_self_heal.py -q` plus
  `pytest tests/unit/test_resilience_patterns.py -k HealLoopSelfHealProtocol -q`
  (failing heal retried with backoff, exhausted heal records one scrubbed
  rule and one failure, result-dict failures cross the raising boundary,
  DLQ callback retries through L1).
- **Rollback signal**: the heal loop's attempt count climbs on a heal
  that previously took one attempt — visible in the heal log's attempt
  count and the pass result's `self_heal.attempts`.
- **Observability added**: attempts per heal (`heal_attempts` and the pass
  result's `self_heal.attempts`) and rules extracted (`self_heal_rules`
  and `self_heal.rules_recorded`), with the L2 marker echoed as
  `self_heal.l2_marker`.
- **Fulfils**: `REQ-HEAL-003`

### Phase 3: Make the record durable

**Goal:** a heal that happened is recorded somewhere that survives the
process.

**Tasks:**

1. The `self_heal_audit_log` table does not exist and no migration
   creates it. Either write the migration, or record into the store that
   does exist — the DLQ's own persistence, or the event stream the
   transport already writes to.
2. A healed task leaves a durable trace: which task, which heal, when,
   and what the outcome was.
3. Move `REQ-HEAL-004` into the frontmatter `requirements:` list when
   this phase lands, and stamp `REQ-HEAL-004`.

**Exit criteria:** a heal performed in one process is visible to a
different process afterwards.

#### Integration Contract — the heal record

- **Triggered from**: the healing implementation, on each completed heal.
- **Returns to / updates**: the durable store — the heal record, with
  task id, timestamp and outcome.
- **Demonstrable by**: a test that performs a heal in one fixture and
  reads the record back from the store.
- **Rollback signal**: the heal record's write count stops climbing while
  heals still happen — visible in the store's own counters.
- **Observability added**: the heal record count and last-heal timestamp,
  exposed on the heal surface.
- **Fulfils**: `REQ-HEAL-004`

### Phase 4: Settle the cross-repo duplicate

**Goal:** the fleet has one self-heal contract, not two implementations
that happen to agree.

**Tasks:**

1. Compare `mahavishnu/core/self_heal/` with
   `crackerjack/core/self_heal/` (a package directory; per the
   doc-contradiction audit it is not a single module) and decide which is
   the reference. The target lives in a sibling repo, outside this repo's
   reach; do not touch sibling repos from this plan's in-repo branch.
2. If one supersedes the other, record the supersession and delete the
   loser — including in the sibling repo, which means a
   `crackerjack` change and a publish.
3. If they genuinely serve different contexts, write the contract both
   satisfy, so the next reader does not assume they are interchangeable.

**Decision (2026-12-24) — Mahavishnu is the reference.** Recorded in
`docs/decisions/2026-12-24-self-heal-cross-repo-reference.md`:
`mahavishnu/core/self_heal/` is the reference implementation (wired into the
heal loop, with durable heal records). `crackerjack/core/self_heal/` is a
stale duplicate with no production importer; crackerjack's own shipped
dead-module plan already lists it for deletion. Its deletion remains a
`crackerjack` change and publish, outside this branch's reach.

**Exit criteria:** one reference implementation, and the other repo either
defers to it or holds a documented distinct contract.

#### Integration Contract — the shared self-heal contract

- **Triggered from**: either repo's heal implementation, at import time.
- **Returns to / updates**: the shared contract's module, and the two
  repos' adapters to it.
- **Demonstrable by**: each repo's own test suite passes against the
  shared contract.
- **Rollback signal**: one repo's heal tests fail after the contract
  change — visible in that repo's suite.
- **Observability added**: none new. The contract is an interface, not a
  signal.
- **Fulfils**: n/a — the phase settles the cross-repo duplicate with crackerjack; the declared requirements are delivered by Phases 1–3 and no declared requirement covers this reconciliation.

## 6. Required Code Changes

- [x] `mahavishnu/_main_cli.py` — the CLI reaches the real queue and
  delegates to the shared healing implementation
- [x] `mahavishnu/core/resilience.py` — the one healing implementation
  (failed workflows plus pending DLQ tasks, structured counts)
- [x] `mahavishnu/core/dead_letter_queue.py` — optional local state-path
  persistence and an explicit retry callback parameter
- [x] `mahavishnu/core/dlq_integration.py` — local state path and
  production wiring helper
- [x] `mahavishnu/core/bootstrap.py` — constructs `app.dlq` via
  `create_dlq_integration`
- [x] `mahavishnu/mcp/server_core.py` — MCP tool starts the shared heal pass
  in the background (version 3.0.0; returns `started`/`already_running`/`error`,
  counts logged)
- [x] `mahavishnu/core/self_heal/` — wired into the heal loop (Phase 2)
- [x] `mahavishnu/core/self_heal/record_store.py` — durable locked JSON heal
  record store (Phase 3)
- [x] `mahavishnu/core/resilience.py` — writes heal records on committed,
  failed and exhausted heals and reports `heal_records`
- [x] `mahavishnu/core/bootstrap.py` — constructs the shared store under
  `STATE_DIR`
- [x] `mahavishnu/core/backup_recovery.py` — backs up and restores heal
  records
- [x] `tests/unit/test_self_heal.py` — kept; the heal-loop wiring is
  covered by `tests/unit/test_resilience_patterns.py`; `TestPublicContract`
  pins the reference surface named in the Phase 4 decision
- [x] `tests/unit/test_heal_record_store.py` — store, corruption,
  concurrency, redaction and failure coverage
- [x] `docs/decisions/2026-12-24-self-heal-cross-repo-reference.md` —
  Phase 4 in-repo decision: Mahavishnu's package is the reference,
  crackerjack's duplicate is superseded
- [ ] `crackerjack/core/self_heal/` — deletion in the sibling repo, tracked
  by crackerjack's own shipped dead-module plan (outside this branch's reach)

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `mahavishnu workflow heal` | names the pending tasks and the healed count | command output |
| `pytest tests/unit/test_self_heal.py -q` | pass | pytest output |
| `pytest tests/unit/test_self_heal.py -k TestPublicContract -q --no-cov` | pass | pytest output |
| `pytest tests/unit/test_dead_letter_queue.py -q` | pass | pytest output |
| `pytest tests/unit/test_main_cli.py -k TestWorkflowHeal -q --no-cov` | pass | pytest output |
| `pytest tests/unit/test_resilience_patterns.py -k monitor_heals_dlq -q --no-cov` | pass | pytest output |
| `pytest tests/unit/test_resilience_patterns.py -k HealLoopSelfHealProtocol -q --no-cov` | pass | pytest output |
| `pytest tests/unit/test_heal_record_store.py -q --no-cov` | pass | pytest output |
| `pytest tests/unit/test_resilience_patterns.py -k HealLoopDurableRecords -q --no-cov` | pass | pytest output |
| `rg -l 'core\.self_heal' --type py mahavishnu/` | the package modules plus the production caller (`mahavishnu/core/resilience.py`); the test lives outside the `mahavishnu/` scope | stdout |
| `python scripts/audit_orphans.py --baseline docs/audit-inventory/orphan-baseline.json` | exit 0 | stdout |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The CLI cannot reach the server's in-memory queue at all | high | This is the bug, not a risk of the fix. Phase 1 must pick the persisted path or the MCP path and record which |
| Removing the self-heal package discards a protocol someone intended to use | medium | Phase 2 requires the decision to be written down first, and a `rg` verification that nothing depends on it — including the L2Noop marker |
| Consolidating with crackerjack requires a publish in that repo | medium | Phase 4 is last and independently shippable; the reference decision can be made without the cross-repo change |
| The `self_heal_audit_log` table stays blocked | medium | Phase 3 has a fallback — the store that exists — so the record is durable either way |

## 9. Decision Rule

Phase 1 ships first and alone: it fixes a command that currently always
says there is nothing to heal. Phases 2 and 3 are separable; Phase 2
requires a written decision before any code. Phase 4 is the last and the
only one that touches a sibling repo.

If Phase 2 is cut, the package stays unwired and the orphan gate cannot
see it — so the *decision* in Phase 2 is the deliverable, and it must
land even if the code does not.

## References

- `docs/plans/.archive/2026-06-22-three-layer-self-heal.md`
- `docs/decisions/2026-12-24-self-heal-cross-repo-reference.md`
- `mahavishnu/core/self_heal/`
- `mahavishnu/core/resilience.py:1281`
- `mahavishnu/_main_cli.py:219,525`
- `mahavishnu/core/dlq_integration.py:456`
- `mahavishnu/core/dead_letter_queue.py:298,1349`
- `mahavishnu/mcp/server_core.py:1348`

## Progress Notes

### 2026-12-22 — Phase 1 implemented

- Verified the command is `mahavishnu workflow heal` (singular), added at
  `_main_cli.py:177`; handler at `:214-218`; helper
  `_async_heal_workflows` at `:404-436`. Corrected stale citations
  (`resilience.py:986-1012`, sweeper `:1174`, call `:1180`;
  `dlq_integration.py:384-423`).
- Corrected the truncated headline quote in §4.2: the CLI did loop and
  return a `healed` count, but the in-memory queue, missing retry
  callback, wrong result key (`status == "retried"` vs `success`), and
  unwired `app.dlq` defects were real.
- Chose the **persisted read path** over an MCP client call: the CLI must
  work when the server is not running, and the app already persists
  workflow state to disk. Added optional JSON `state_path` persistence to
  `DeadLetterQueue`, defaulted to `<state dir>/dlq/tasks.json` in
  `create_dlq_integration`, wired `app.dlq` in
  `bootstrap.initialize_runtime_services`, and passed a retry callback
  from `monitor_and_heal_workflows` into `retry_task`.
- Phase 1 shipped: CLI and MCP tool both reach
  `ErrorRecoveryManager.monitor_and_heal_workflows()`, which now drains
  pending DLQ tasks as well as FAILED workflows and returns a structured
  count dict (`found`, `healed`, `workflows`, `dlq_tasks`, `errors`). The
  MCP tool returns that dict; the CLI reports found/healed counts.
- Tests added/updated: `tests/unit/test_main_cli.py::TestWorkflowHeal`,
  `tests/unit/test_dead_letter_queue.py::TestStatePathPersistence`,
  `tests/unit/test_resilience_patterns.py` DLQ healing count test, MCP
  tool return-shape test, and the workflow CLI pins.
- Open: Phases 2–4. Plan remains `active`; Phase 1 is done.

### 2026-12-23 — Ensemble-review follow-up

- Heal attempts no longer re-enqueue: `_heal_workflow` passes
  `enqueue_on_failure=False` through `execute_with_resilience`, so a failed
  heal cannot mint a synthetic `wf_<uuid>_single` DLQ entry alongside the
  original failure entry. Failed workflows that already have a pending DLQ
  task now defer to that DLQ task, and a successful DLQ drain updates
  `workflow_state_manager` to `completed`, so one failure is healed once.
- `DeadLetterQueue` state persistence is a locked read-modify-write:
  a sidecar `<tasks.json>.lock` holds `fcntl.flock(LOCK_EX)` while merging
  this process's dirty upserts/removals into the on-disk tasks, so the CLI
  and MCP server cannot erase each other's entries. Unpersisted changes
  stay pending after a failed write and are retried by the next persist
  instead of being silently dropped.
- **State-directory migration:** `StateManager._DEFAULT_STATE_DIR` moved
  from the CWD-relative `data/workflow_state` to the XDG state dir
  (`get_state_path("workflow_state")`). Previously written workflow state
  under `data/workflow_state` is no longer in the default path; on first
  load with no new-path file and no explicit `state_dir`, `StateManager`
  now reads the legacy file, logs a warning, and copies it to the new
  state dir so existing state is not orphaned. New writes always go to the
  XDG state dir.
- `_heal_dlq_tasks` now counts only eligible (due) tasks in `found`, reports
  `pending` (total pending) and a `skipped` reason map (`backoff`,
  `policy_never`, `not_scheduled`, `exhausted`), and logs the skipped counts.
- `create_dlq_integration` stays synchronous by design (documented pre-1.0
  API change; in-tree callers updated).
- Tests added for no-re-enqueue, workflow/DLQ dedupe, DLQ state update on
  drain success, skip reasons, concurrent DLQ writers, failed-write retry,
  and legacy workflow-state migration.

### 2026-12-23 — Review-finding cleanup

- `StateManager` (`task_router.py`) persistence now uses the same locked
  read-modify-write discipline as the DLQ store: sidecar `flock`, dirty
  upsert/removal merge, atomic write, and reload-on-change, so the CLI heal
  and server cannot clobber each other's workflow records.
- `DeadLetterQueue.retry_task` claims a task durably as `RETRYING` before
  invoking the callback, refuses a second claim (`reason="in_flight"`), and
  releases the claim on cancelled or unexpected callback failures.
- Per-task work is wrapped in `asyncio.wait_for` against the remaining
  `max_seconds` budget; results now carry `truncated`/`remaining` and aligned
  `found` counts plus `found_ids`/`healed_ids`, and `workflow heal` exposes
  `--max-workflows`, `--max-dlq-tasks`, `--max-seconds` and names the tasks.
- Docs updated: CLI reference, MCP heal return shape, memory-architecture
  storage inventory, `dlq.*` configuration notes, and disaster-recovery
  runbooks.

### 2026-12-23 — Second-round review follow-up

- Exhaustion is no longer bypassed: a FAILED workflow whose DLQ task is
  still on the queue (PENDING, RETRYING or EXHAUSTED) defers to that task,
  and a failed heal attempt appends an error entry (`add_error`), so the
  existing >5-error cap trips instead of re-executing forever.
- A healed workflow is marked `completed` (not `running`) after the retry
  finishes, so the stuck-workflow scan cannot flip it back to failed.
- The heal time budget is a pass deadline: its default rose from 5s to 300s
  (MCP tool, sweeper, alert background heal) and the operator CLI defaults
  to no deadline (`--max-seconds` optional), so a real adapter run is not
  cancelled mid-flight.
- `_process_ready_tasks` (the retry processor) now claims each task durably
  as RETRYING through the same locked `_claim_task_sync` path as
  `retry_task`, and releases the claim on cancellation or unexpected
  failure; `enqueue` rejects a negative `max_retries`.
- A PENDING DLQ task already at its retry cap (`retry_count >= max_retries`)
  is transitioned to `EXHAUSTED` by the heal pass instead of staying pending
  forever under `skipped.exhausted`.

### 2026-12-23 — Third-round review follow-up

- `DeadLetterQueue._persist_state` and `StateManager._persist_state` clear
  the recorded file signature after a merged write, so the next read reloads
  the merged file (including records another process added) instead of
  short-circuiting on the signature this process wrote.
- The heal time budget is now a start deadline: once `max_seconds` passes,
  the pass stops starting new workflows or DLQ tasks, but an attempt already
  in flight runs to completion. It is no longer cancelled by `asyncio.wait_for`.
- A workflow heal takes a durable cross-process claim (`heal_claimed_at` in
  the workflow state file, set under the same `flock` as persistence); a
  second healer skips the workflow instead of running it concurrently. The
  claim is released on a failed attempt and cleared on success.
- DLQ retry claims distinguish `in_flight` from `not_pending` (the task was
  completed or removed by another process), and the heal drain passes
  `persist=False` per task, persisting once at the end.
- `DeadLetterQueue._persist_state` / `persist_state` return whether the write
  succeeded; the heal drain counts a DLQ task as healed and marks its workflow
  completed only after persistence succeeds, otherwise it reports the failed
  write in `errors`.
- Heal state mutations call `_log_recovery_action` (`heal_workflow_completed`,
  `heal_workflow_failed`, `dlq_task_healed`, `dlq_task_exhausted`) so the
  audit stream records them. The background heal catches any exception and
  logs it; the 5-minute sweeper and background heal log the returned summary
  fields. `/health` reports DLQ depth as the `dlq` component check (pending,
  retrying, exhausted, total). A Prometheus alert rule for `EXHAUSTED` is left
  open: no DLQ depth metric exists yet, so there is no series for a rule to read.
- Backups include `${STATE_DIR}/dlq/tasks.json` (as `dlq/tasks.json` in the
  archive) and restore copies it back; a missing DLQ state file is warned about
  on backup and restore. `workflow heal` prints the human summary to stderr
  so stdout is pure JSON.
- Tests added/updated for merged-read visibility after persist, concurrent
  healer skip (DLQ and workflow), deadline semantics, persist-failure
  accounting, recovery-action logging, health DLQ depth, backup DLQ round-trip,
  and CLI stdout JSON.

### 2026-12-23 — Fifth-round review follow-up

- The heal pass now selects stale `RETRYING` DLQ claims (lease expired past
  `claim_stale_after_seconds`) alongside `PENDING` tasks and reclaims them
  through the same durable claim path, so a healer that died mid-retry no
  longer leaves its task — and the FAILED workflow deferred to it — blocking
  forever. Fresh claims stay with their holder. Added
  `DeadLetterQueue.is_retrying_claim_stale`.
- Corrupt JSON state files are quarantined as `<file>.corrupt-<ns>-<pid>`
  under the state lock before a merged write, instead of being parsed as
  empty and overwritten with only this process's dirty records; if the
  quarantine rename fails the write is refused. The DLQ and workflow-state
  `_refresh_state_locked` methods offload their `stat()` call to a worker
  thread.
- The state-file `flock` is now acquired with a bounded wait
  (`STATE_LOCK_TIMEOUT_SECONDS`, default 10s) raising the typed
  `StateLockTimeoutError` (a Mahavishnu `TimeoutError`) instead of blocking
  forever while the DLQ asyncio lock is held; an interrupted claim restores
  the task's previous status/lease in memory and rolls back its dirty
  marker.
- Per-repo result persistence is batched: `update`, `update_progress`,
  `add_result` and `add_error` accept `persist=False`, `StateManager` exposes
  `persist_state()`, and `process_single_repo` / `execute_parallel_workflow`
  commit one wave of repo results with one locked write instead of two
  fsync'd rewrites and three JSON parses per repo. `_persist_state` skips
  the write when nothing is dirty.
- `DeadLetterQueue` keeps a validated task-id index for `get_task` and
  mutation lookups (rebuilding when the queue is replaced or changed
  out-of-band). The pretty `indent=2` state dump and whole-document
  serialization per mutation are left as is: the state file stays
  operator-readable, and bounding it needs a retention policy rather than a
  serializer change.
- Tests added for stale-claim recovery and fresh-claim preservation,
  corrupt-file quarantine (DLQ and workflow state), lock-timeout refusal
  with claim rollback, and batched repo-state persistence.

### 2026-12-23 — Sixth-round review follow-up

- `mahavishnu_heal_workflows` is now `2.0.0` (MAJOR): the tool returns the
  heal pass's structured counts with `status: "completed"` instead of the
  fixed `{"status": "success", "message": ...}`; `message` is gone. The MCP
  tool reference and specification record the break.
- `/metrics` refreshes `mahavishnu_dlq_tasks` from the shared DLQ state file
  on every scrape, so the `DlqTasksExhausted` alert reads a fresh series
  instead of an absent or stale one.
- `DeadLetterQueue.enqueue` is idempotent by `task_id`, records a failed
  local state write on the returned `FailedTask.state_persisted`, and
  `DLQIntegration` reports `dlq_enqueued: false` with `dlq_state_error` plus
  a `state_persist_failed` stat when the write failed.
- `_opensearch_client_usable` relies on the `is_mock` flag alone; production
  no longer imports `unittest.mock`.
- `AlertManager.stop` cancels and awaits background heal tasks,
  `MonitoringService.stop` delegates to it, and `lifecycle.shutdown` stops
  the monitoring service before the DLQ. `_mark_exhausted_dlq_tasks`
  records each transition as it happens so a cancellation mid-loop still
  persists earlier `EXHAUSTED` moves.
- Tests added for duplicate enqueue (same and cross-process), failed-write
  reporting, `/metrics` gauge refresh, degraded DLQ health check,
  failed-write integration reporting, shutdown cancellation and error
  logging, `EXHAUSTED` persistence across cancellation, and
  locked-state-store lock timeout, quarantine refusal, and mutation.

### 2026-12-23 — Eighth-round review follow-up

- The workflow-failure alert handler now targets the alerted workflow id:
  `monitor_and_heal_workflows(workflow_ids=...)` narrows the workflow
  population, so an alert for a failure past the `max_workflows` cap is
  healed instead of dropped; in-flight dedup is per alerted workflow rather
  than one global pass.
- `StateManager._persist_state` / `persist_state` / `update` report whether
  the write succeeded, and the heal commit checks that result (and confirms
  the idempotency marker is persisted) before counting a workflow or DLQ
  task healed or persisting the DLQ removal.
- `DeadLetterQueue.restore_task` counts the uncommittable heal attempt
  against `retry_count` and recomputes `next_retry_at` from the task's
  backoff policy, bounding re-execution at `max_retries` when the
  workflow-state store stays unwritable.
- `mahavishnu_heal_workflows` is now `3.0.0` (MAJOR): it returns immediately
  (`status: "started"` or `"already_running"`, plus `error` when the
  recovery manager is missing), runs the default pass in the background with
  single-flight dedup, and logs its summary; `lifecycle.stop_server` cancels
  an in-flight heal task. The MCP tool reference, specification and surface
  fixture record the change.
- The DLQ runbook documents the shared state file, locked merges, RETRYING
  leases, heal entry points, operator escapes and exhausted-task alerting;
  `MEMORY_ARCHITECTURE`'s backup catalog records the archived workflow-state
  and DLQ files.

### 2026-12-24 — Phase 2 wired the self-heal protocol

- Wrote `docs/decisions/2026-12-24-heal-loop-self-heal-wiring.md` before
  code: wire L1/L2/L3 into the heal loop rather than delete the package,
  and recorded the `L2Noop.MARKER` (`noop_recovery`) verification — no
  production callers exist.
- Resolved the double-retry conflict with a validated `max_attempts`
  override on `execute_with_resilience` (passed as `1` by the heal loop):
  the inner resilience call runs one attempt with no recovery retry or
  fallback, and `l1_retry` (3 attempts, 2 s exponential backoff) is the
  sole retry loop. Only TRANSIENT/NETWORK classifications consume retries
  (the retry predicate reuses the existing classifier); other categories
  stop after one attempt, and the pass deadline stops retries when the
  next backoff would overrun it. A raising `WorkflowExecutionError`
  boundary converts a failed result dict into a raised error for L1.
- `_heal_claimed_workflow` and `_retry_dead_letter_task` now run through
  L1 with `L2Noop.run` and record an L3 rule via
  `extract_rule("heal_workflow", ...)` into `self_heal_rules` on
  exhaustion; DLQ failures record under `heal_dead_letter` and run one
  execution per `retry_task` call so the queue's `max_retries` is not
  multiplied. A failed heal records one heal failure (handled errors
  escaping the body are caught per workflow without aborting the batch),
  returns failure so claims are released, and a failed DLQ callback counts
  one attempt on the task; success is never reported on timeout or
  exhaustion. The pass result adds per-pass `self_heal` counts
  (`attempts`, `rules_recorded`, `l2_marker`); no MCP-facing shape
  changed.
- Stamped `REQ-HEAL-003` in the plan frontmatter, at
  `mahavishnu/core/resilience.py`, and on the new
  `TestHealLoopSelfHealProtocol` tests in
  `tests/unit/test_resilience_patterns.py`. Plan remains `active`; Phases
  3–4 are still open.

### 2026-12-24 — Phase 3 durable heal records

- Wrote `docs/decisions/2026-12-24-heal-record-durable-store.md` before
  code: `self_heal_audit_log` stays `sql_blocked` with no SQL migration;
  durable heal records live in a locked JSON store at
  `${STATE_DIR}/self_heal/heal_records.json`.
- Added `mahavishnu/core/self_heal/record_store.py`: frozen `HealRecord`
  model (`extra="forbid"`), `schema_version: 1` wrapper, `HealRecordStore`
  backed by `locked_state_store.mutate_records_locked` and
  `atomic_write_text`, in-memory when constructed without a path, with
  corrupt-file quarantine, invalid-record skipping, deterministic record
  ids, write-failure counters and redaction via the shared
  `l3_rule_store.scrub_message` helper (raw task payloads are never stored).
- `ErrorRecoveryManager` resolves the store from its constructor,
  `app.heal_record_store`, or an in-memory fallback; `bootstrap` builds
  `app.heal_record_store` before `ResiliencePatterns` and
  `ErrorRecoveryManager` so both share it. Committed workflow heals,
  committed DLQ heals, failures, state-write failures and exhaustion write
  records; non-committed attempts (state-write failure, restore, timeout)
  never write a healed record. Record-write failures are logged and
  surfaced in `result["errors"]` without failing the heal. The pass result
  adds `result["heal_records"]` (`count`, `last_healed_at`,
  `write_failures`) and `log_heal_summary` logs them; the exact-pinned
  `result["self_heal"]` dict and MCP surface are unchanged.
- Backups include `heal_records/heal_records.json` and restore replaces it
  atomically under the same lock; the architecture storage table, DLQ
  runbook and decision index were updated.
- Ensemble review follow-up: heal-record writes and the pass summary read
  are offloaded with `asyncio.to_thread` so lock waits cannot block the MCP
  event loop; `_heal_records_summary` reads the store once; re-recording a
  deterministic id refreshes its timestamp instead of early-returning; the
  store bounds growth to `DEFAULT_MAX_HEAL_RECORDS` (10,000) oldest-first;
  and bootstrap uses `HEAL_RECORD_STATE_PATH` as the single path source.
- Stamped `REQ-HEAL-004` in the plan frontmatter, at the store and at
  `mahavishnu/core/resilience.py`, and on the new tests. Phase 3 is done;
  Phase 4 stays open and the plan remains `active`.

### 2026-12-24 — Phase 4 in-repo reconciliation

- Compared `mahavishnu/core/self_heal/` with crackerjack's
  `crackerjack/core/self_heal/` (a package directory, not a single module)
  and recorded the decision in
  `docs/decisions/2026-12-24-self-heal-cross-repo-reference.md`: Mahavishnu's
  package is the reference (wired into the heal loop, with durable heal
  records); crackerjack's copy has no production importer, differs in API,
  and is already listed for deletion in crackerjack's own shipped
  dead-module plan. The sibling-repo deletion remains a crackerjack change
  and publish and was not touched from this branch.
- Added `TestPublicContract` in `tests/unit/test_self_heal.py` to pin the
  reference public surface and the absence of crackerjack-only names.
- Reconciled stale plan statements with the landed 3.0.0 MCP heal tool
  (starts the pass in the background; returns `started`/`already_running`/
  `error`, counts logged) and refreshed stale citations; corrected the
  self-heal export count (eleven after Phase 3).
- Phase 4's in-repo part is done; the plan moves to `complete` with the
  sibling deletion as the single open external follow-up.
