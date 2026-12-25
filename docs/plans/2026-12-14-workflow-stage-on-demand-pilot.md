---
status: complete
role: implementation
kind: plan
date: 2026-12-14
last_reviewed: 2026-12-25
superseded_by:
blocks_on: []
authorization: authorized
topic: control-plane-consolidation
title: "Run one workflow stage on demand — pilot"
related:
  - docs/plans/2026-11-01-control-plane-consolidation.md
  - docs/plans/2026-11-28-native-llm-routing-service-implementation.md
---

# Run one workflow stage on demand — pilot

> **2026-12-21 — Pax rewrite.** Per the 2026-12-15 walkthrough in
> `docs/decisions/2026-12-14-pax-only-worker-surfaces.md` and
> `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`, the pilot is
> redesigned around Pax. The `pi-then-local` demo is not the target: `pi`
> is retired, and the workflow's first stage runs on the `terminal-pax`
> worker (`pax-then-local`, stages `pax` and `local`).

## Goal

An operator can run one named stage of a defined workflow with explicit input, and gets back a new attempt record that leaves every existing run untouched.

## Why this is a gap

A worker on demand already exists: `mahavishnu_pool_route_execute`
(`mahavishnu/mcp/tools/pool_tools.py:1900`) sends one prompt to a one-shot
worker through the pool manager and tears it down. A *stage* on demand does
not.

- The old `pi-then-local` demo lives inside one function
  (`mahavishnu/cli/demo_cli.py:4130`), and its first stage depends on the
  retired `pi` pool. Under the Pax-only direction the pilot replaces it with
  `pax-then-local`: a `pax` stage that runs on the `terminal-pax` worker
  (`mahavishnu/workers/registry.py:299`) and a `local` stage that runs on
  `terminal-shepherd`.
- The executor Phase 6 names, `app.execute_workflow_sequence`, does not exist.
- Nothing records that a stage was run, so a run on demand would be
  indistinguishable from the run it was meant to repeat.

## What exists to build on

| Piece | Where | Note |
|---|---|---|
| Outcome record | `WorkflowOutcome` (`mahavishnu/core/models/persistence.py:47`), written by `record_workflow_outcome` (`mahavishnu/core/workflow/outcome_writer.py:54`) | `metadata` is a free dict; `status` is `succeeded` / `failed` / `cancelled` |
| Read-back | `mahavishnu_workflow_get_outcome_tool` (`mahavishnu/mcp/tools/workflow_tools.py:73`) | the id must pass `validate_workflow_id` (`_workflow_id_guard.py`) |
| Store | `ProcessLocalKV` (`mahavishnu/core/kv_store.py:36`) | in-process: the record lives as long as the server does |
| One-shot workers | `terminal-pax` (`mahavishnu/workers/registry.py:299`) and `terminal-shepherd`; `mahavishnu_pool_spawn(worker_type=...)` accepts both (`pool_capable_worker_types()`) | a `pax` stage needs a pool spawned with `worker_type="terminal-pax"`; the local stage uses `terminal-shepherd` |
| Pool dispatch | `mahavishnu_pool_route_execute` (`mahavishnu/mcp/tools/pool_tools.py:1900`) | one dispatch through `PoolManager.route_task` |
| Single-node emission | `emit_node` (`mahavishnu/core/conductor.py:165`) | already takes an explicit `prompt` and may be given no parent envelopes — the shape Phase 6 will use |
| Tool registration | `REGISTRATION_MAP` (`mahavishnu/mcp/tools/profiles.py:221`), `mahavishnu/mcp/tool_versions.py`, `scripts/check_mcp_tool_surface.py` | every registered tool needs a working data feed and an end-to-end test |

## Scope

In, for v1:

1. A stage table for one workflow, `pax-then-local`, as data: each stage has a
   name, its position, the pool type it runs on, its worker type, and a
   required text input. `pax` declares pool type `mahavishnu` and worker type
   `terminal-pax`; `local` declares pool type `mahavishnu` and worker type
   `terminal-shepherd`.
2. One MCP tool, `mahavishnu_workflow_run_stage(workflow, stage, input, parent_workflow_id=None)`, registered beside the read-back tool and gated by
   `Permission.EXECUTE_WORKFLOW`.
3. One dispatch per call, through the same pool-manager path
   `mahavishnu_pool_route_execute` uses (`PoolManager.route_task`). No second
   dispatch path and no fallback to another stage, pool type or worker type.
4. One new outcome record per call, under a freshly generated id.
5. Tests: unit tests with a fake pool manager, and one end-to-end test that
   dispatches a real task and reads the record back.

Out of v1:

- Resuming a run, retries, or cancelling a stage.
- Reading a previous attempt's output as the input (the operator pastes it).
- Any workflow other than `pax-then-local`.
- Durable records: a server restart loses the attempt.
- Conductor or DAG integration. Phase 6 re-homes the table onto `emit_node`;
  the pilot must not grow a second executor that makes that harder.
- Any change to worker defaults. The pilot dispatches to a pool whose
  worker type matches the stage; it does not change the default worker.

## Design

**Selection.** The tool resolves `(workflow, stage)` against the table before
anything else happens. An unknown workflow or stage, or a blank input, returns
a structured error that names the stages that do exist, and dispatches nothing.

**Target pool.** The stage names the pool type and worker type it requires.
The call targets a registered pool with that pool type and worker type; for
`pax` that is a pool spawned with `worker_type="terminal-pax"`, not the
default shepherd pool. If no matching pool is registered, the call fails
with a structured error naming the stage, pool type and worker type, and
dispatches nothing.

**Input.** Input is always explicit text. For the `local` stage the pool is a
shell worker whose contract is a shell command, so the text is carried by
`echo` with `shlex.quote`, the way the retired demo did; the pilot adds no
shell surface. For the `pax` stage the input is the `prompt` field that
`terminal-pax` requires.

**Isolation.** A call dispatches exactly one task, to the pool type and worker
type the named stage declares, and schedules nothing else. If that pool cannot
be reached the call fails with an error naming the stage, the pool type and
the worker type — it does not fall back to another stage or worker.

**Record.** The id is generated fresh (`uuid4().hex`) and is the only key
written. `parent_workflow_id`, when given, is validated by
`validate_workflow_id` and carried as metadata; it is never the write key, so
an existing record cannot be changed by a stage run. Metadata carries
`workflow`, `stage`, `stage_index`, `stage_count`, `input_source: "explicit"`,
`trigger: "on_demand"`, `parent_workflow_id`, the pool, pool type and worker
type, the pool's own status and exit code when it reports one, and a truncated
output preview. The outcome `status` is `succeeded` only when the pool reports
the task completed.

**Honest limit.** The `local` stage is an `echo`. The pilot proves selection,
explicit input, isolation and the record; it does not compose the two stages
in v1. It does no real work, and it is not a production workflow.

## Tasks

1. **Stage table and resolver.** Add the table and a pure resolver
   `(workflow, stage) -> stage | error`. Unit tests for both stages (`pax` on
   `terminal-pax`, `local` on `terminal-shepherd`), an unknown workflow, an
   unknown stage, and blank input.
2. **Run-stage tool.** Validate, resolve a matching pool, dispatch once
   through the pool-manager path, write the outcome record, return the new id
   and the result. Register it in `profiles.py` and `tool_versions.py`;
   `scripts/check_mcp_tool_surface.py` must pass. Unit tests with a fake pool
   manager assert one dispatch, the right pool type and worker type, and that
   only the fresh id is written.
3. **End-to-end test.** Against a live local pool, run `local` with a short
   input, assert non-empty output containing the input, and read the record
   back through `mahavishnu_workflow_get_outcome_tool`.
4. **Docs.** Add a recipe to `docs/cookbook/workflows.md` and record the
   process-local limitation there.

## Exit criteria

- `mahavishnu_workflow_run_stage("pax-then-local", "local", "stage pilot")`
  returns `succeeded` with non-empty output, and the returned id reads back as
  a record whose metadata says `stage: local`, `input_source: explicit`.
- A record written earlier under a `parent_workflow_id` is byte-identical
  before and after the stage run.
- Selecting `pax` dispatches to a pool with `worker_type="terminal-pax"` and
  to nothing else.
- Selecting `local` dispatches to a pool with `worker_type="terminal-shepherd"`
  and to nothing else.
- Unknown stage or blank input returns an error and makes no dispatch.
- `scripts/check_mcp_tool_surface.py` passes, and `crackerjack run -v -t` is
  green on the branch.

## Verification

A separate verifier, which has not seen the implementation, checks the branch
against these. The builder does not get this list.

- If a stage run dispatches more than one task, or to a pool type or worker
  type other than the named stage's, fail.
- If a stage run writes or changes any outcome record other than the fresh id,
  fail.
- If an unknown stage, an unknown workflow, or blank input ends in a dispatch,
  fail.
- If the tool can be called without the `EXECUTE_WORKFLOW` gate, fail.
- If the end-to-end test passes with empty output, fail.

## Integration Contract

- **Triggered from**: an MCP client calling `mahavishnu_workflow_run_stage`.
- **Returns to / updates**: `workflow-results/{fresh_id}/` in the server's own
  store; one new outcome record per call and nothing else.
- **Demonstrable by**: `mahavishnu_workflow_run_stage("pax-then-local", "local", "stage pilot")`
  returns `succeeded` with non-empty output, and the returned id reads back
  through `mahavishnu_workflow_get_outcome_tool` with `stage: local` and
  `input_source: explicit`.
- **Rollback signal**: a stage run writes any record other than its fresh id,
  or a call fails without its structured error — revert the tool registration
  and the stage table; the store is in-process, so there is nothing to migrate
  back.
- **Observability added**: the outcome record carries `workflow`, `stage`,
  `stage_index`, `stage_count`, `pool`, `pool_type`, `worker_type`, `status`
  and the pool's exit code, readable through the existing outcome read-back.
- **Fulfils**: n/a — the pilot declares no requirements in its frontmatter.

## Progress Notes

### 2026-12-23 — First-round review fixes

**Done this pass:**

- **ADR-014 pin policy.** Removed the self-supplied
  `caller_pool_allowlist={pool_id}` from the `route_task` call. A wire
  caller never supplies an allowlist; the operator's
  `pools.caller_pool_allowlist` / `MAHAVISHNU_PEER_AFFINITY_ALLOWLIST`
  policy is the pin gate. `PoolManager.is_pool_pinnable` checks the
  policy before dispatch, candidates are filtered to allowed pools, and
  a stage whose matching pools are all disallowed returns the structured
  `pool_not_allowed` error with nothing dispatched. The dispatch also
  passes `caller_kind=CallerKind.WORKFLOW`.
- **Healthy pool preference.** `_select_stage_pool` now only picks a
  live pool (active status, at least one worker); a degraded or
  zero-worker sibling can never win over a live match, and only unhealthy
  matches return the structured `no_healthy_pool` error.
- **Static registry selection.** `_resolve_stage_pool` reads
  `PoolManager.list_pool_registrations()` (cached status and worker
  count) instead of awaiting `list_pools()`, which gathered live status
  from every pool per request.
- **Late-initialised pool manager.** `register_workflow_tools` accepts
  `pool_manager_provider`; bootstrap passes a per-call
  `getattr(server.app, "pool_manager", None)` lookup so the in-process
  server's tool does not capture `None` at registration.
- **Bounded payloads.** Response `output` and metadata `output_preview`
  are capped at 500 chars with an `output_truncated` flag on the
  response; input is echoed only as a 500-char `input_preview` with
  `input_truncated`, in both response and metadata.
- **Bounded execution.** Stage tasks carry a 300-second `timeout`
  (`STAGE_TASK_TIMEOUT_SECONDS`) matching the worker manager default,
  and `route_task` receives `estimated_duration_seconds` from it.
- **Error handling.** Stage error detection now requires the structured
  error shape (`status == "error"` plus `error_code`) instead of key
  presence alone, and a non-dict `route_task` result is recorded as a
  failed attempt instead of an empty result.
- **Docs.** `docs/cookbook/workflows.md` records the ADR-014
  prerequisite, new error codes and response preview fields.

### 2026-12-23 — Pilot tasks 1–4 landed

**Done this pass:**

- **Task 1 — stage table and resolver.** `mahavishnu/core/workflow/stages.py`
  declares `pax-then-local` as data (`pax` → pool type `mahavishnu`,
  worker type `terminal-pax`, prompt payload; `local` → pool type
  `mahavishnu`, worker type `terminal-shepherd`, `echo` + `shlex.quote`
  command payload) and the pure `resolve_stage(workflow, stage, text)`
  that returns a `StageSpec` or a structured error naming the stages
  that exist (unknown workflow, unknown stage, blank input). Unit tests:
  `tests/unit/workflow/test_stage_table.py`.
- **Task 2 — run-stage tool.** `mahavishnu_workflow_run_stage` is
  registered in `register_workflow_tools` (`workflow_tools.py`, the
  mandatory workflow group, so it is in every profile without a
  per-tool `profiles.py` entry), gated by
  `@require_mcp_auth(required_permission=Permission.EXECUTE_WORKFLOW)`.
  `register_workflow_tools` takes an optional `pool_manager` plus a
  `pool_manager_provider` resolved per call, threaded from both
  bootstrap call sites (`bootstrap.py` legacy dispatcher and
  `_register_workflow_tools`) as `getattr(server.app, "pool_manager", None)`, so a late-initialised manager is visible. It selects a live
  pool by `(pool_type, worker_type)` from the static registry view
  (`PoolManager.list_pool_registrations`), fails structured with no
  dispatch when none matches or none is allowed/healthy, and dispatches
  exactly once via `PoolManager.route_task` with
  `PoolSelector.AFFINITY`, `pool_affinity=pool_id`,
  `caller_kind=CallerKind.WORKFLOW` and no caller-supplied allowlist:
  ADR-014 makes the operator's pin policy (`pools.caller_pool_allowlist`
  or `MAHAVISHNU_PEER_AFFINITY_ALLOWLIST`) the gate, checked through
  `PoolManager.is_pool_pinnable` before dispatch, so a disallowed pool
  returns a structured `pool_not_allowed` error instead of silently
  falling back. It writes one fresh `uuid4().hex` outcome record via
  `record_workflow_outcome`, with `parent_workflow_id` validated and
  carried as metadata only. `mahavishnu_workflow_run_stage` was added to
  `tool_versions.py`; profile and MCP-surface snapshots were refreshed.
  Unit tests: `tests/unit/mcp/tools/test_workflow_run_stage.py`.
- **Task 3 — end-to-end test.** `tests/integration/test_workflow_run_stage_e2e.py`
  wires the registered tools to a real `PoolManager` and the real
  process-local store (documented fake pool execution) and asserts a
  single dispatch, non-empty output containing the input, and read-back
  through `mahavishnu_workflow_get_outcome_tool`.
- **Task 4 — docs.** Added the `pax-then-local` on-demand recipe and the
  process-local limitation to `docs/cookbook/workflows.md`.

**Caveats:**

- The `EXECUTION_INDEX.md` row still describes this plan's surface as
  `analysis` ("analysis or decomposition before implementation"). That
  is the generated index's advisory classification, not the plan's
  frontmatter (`role: implementation`); it was left for the index
  generator rather than hand-edited.
- **Live dispatches (resolved 2026-12-25).** Both live paths now return
  non-empty output: the Shepherd backend executes the command and maps
  stdout/stderr/exit code into `WorkerResult`, and the live e2e test
  asserts non-empty output instead of skipping. See the 2026-12-25
  progress note.

### 2026-12-25 — Shepherd output fix, live pax dispatch, independent verifier

- **Shepherd shell command execution fixed.** `_shell_task.run_shell_command`
  now runs the command inside the jail and writes `stdout`/`stderr`/`exit_code`
  to `.mahavishnu-shepherd-result.json`; `ShepherdBackendWorker` passes the
  command as a task argument (module-global staging could not cross the
  confined subprocess boundary) and maps the recorded result into
  `WorkerResult`. A failing command reports `failed` with stderr as `error`.
  The live `test_workflow_run_stage_e2e.py` now passes both tests, 0 skipped.
- **One-shot pool selection fixed.** `PoolManager.list_pool_registrations`
  reports `one_shot`; `_pool_is_live` accepts an active one-shot SHELL pool
  even though it pre-spawns zero workers (a `terminal-pax` pool launches
  its worker per task).
- **Live `pax` stage dispatch confirmed.** Against a real `terminal-pax`
  pool and tmux terminal manager (isolated Pax profile, read-only,
  `minimax:MiniMax-M3.1-Flash`), `mahavishnu_workflow_run_stage` for stage
  `pax` returned `succeeded`, output `pong`, `worker_type: terminal-pax`,
  `exit_code: 0`, and the outcome record read back.
- **Independent verification.** A fresh verifier checked the exit criteria
  and verification list; functional criteria passed. Its findings were
  fixed: Ruff `RUF100`, the live e2e empty-output guard now asserts instead
  of skipping, and the result-file docstring was corrected. The operator
  confirmed the gate run for the branch.

## Related

- Phase 6 of [Control-plane consolidation](2026-11-01-control-plane-consolidation.md)
  is where stages become a sequence; this pilot is the single-stage case.
- [Native LLM routing — implementation plan](2026-11-28-native-llm-routing-service-implementation.md)
  Task 17 owns `terminal-pax`; the pilot consumes it and changes nothing in its
  launch path. The two are independent; neither waits for the other.
- `docs/decisions/2026-12-14-pax-only-worker-surfaces.md` — the 2026-12-15
  walkthrough that redirected this pilot to Pax.
- `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md` — the Pax-only
  forward direction.
