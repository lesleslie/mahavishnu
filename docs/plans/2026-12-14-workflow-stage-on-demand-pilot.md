---
status: active
role: implementation
kind: plan
date: 2026-12-14
last_reviewed: 2026-12-21
superseded_by:
blocks_on: []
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
