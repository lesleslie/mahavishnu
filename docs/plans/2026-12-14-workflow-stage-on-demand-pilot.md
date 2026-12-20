---
status: draft
role: implementation
kind: plan
date: 2026-12-14
last_reviewed: 2026-12-19
superseded_by:
blocks_on: []
topic: control-plane-consolidation
title: "Run one workflow stage on demand — pilot"
related:
  - docs/plans/2026-11-01-control-plane-consolidation.md
  - docs/plans/2026-11-28-native-llm-routing-service-implementation.md
---

# Run one workflow stage on demand — pilot

> **2026-12-19 review note:** the governing worker-surface decision,
> `docs/decisions/2026-12-14-pax-only-worker-surfaces.md`, keeps Pax as the
> fleet's only coding-agent harness. This pilot's findings still name the
> `pi-then-local` demo (`mahavishnu/cli/demo_cli.py:4130`); re-evaluate
> whether the on-demand stage target is Pax before implementing.

## Goal

An operator can run one named stage of a defined workflow with explicit input, and gets back a new attempt record that leaves every existing run untouched.

## Why this is a gap

A worker on demand already exists: `mahavishnu_pool_route_execute`
(`mahavishnu/mcp/tools/pool_tools.py:1745`) sends one prompt to a one-shot
worker through the pool manager and tears it down. A *stage* on demand does
not.

- The two stages of the `pi-then-local` demo live inside one function
  (`mahavishnu/cli/demo_cli.py:4130`). The second stage's input is derived
  from the first stage's output at line 4186, so it cannot be supplied from
  outside, and the function cannot be asked for one stage.
- The executor Phase 6 names, `app.execute_workflow_sequence`, does not exist.
- Nothing records that a stage was run, so a run on demand would be
  indistinguishable from the run it was meant to repeat.

## What exists to build on

| Piece | Where | Note |
|---|---|---|
| Outcome record | `WorkflowOutcome` (`mahavishnu/core/models/persistence.py:47`), written by `record_workflow_outcome` (`mahavishnu/core/workflow/outcome_writer.py:54`) | `metadata` is a free dict; `status` is `succeeded` / `failed` / `cancelled` |
| Read-back | `mahavishnu_workflow_get_outcome_tool` (`mahavishnu/mcp/tools/workflow_tools.py:73`) | the id must pass `validate_workflow_id` (`_workflow_id_guard.py`) |
| Store | `ProcessLocalKV` (`mahavishnu/core/kv_store.py:36`) | in-process: the record lives as long as the server does |
| Single-node emission | `emit_node` (`mahavishnu/core/conductor.py:165`) | already takes an explicit `prompt` and may be given no parent envelopes — the shape Phase 6 will use |
| Tool registration | `REGISTRATION_MAP` (`mahavishnu/mcp/tools/profiles.py:221`), `mahavishnu/mcp/tool_versions.py`, `scripts/check_mcp_tool_surface.py` | every registered tool needs a working data feed and an end-to-end test |

## Scope

In, for v1:

1. A stage table for one workflow, `pi-then-local`, as data: each stage has a
   name, its position, the pool type it runs on, and a required text input.
2. One MCP tool, `mahavishnu_workflow_run_stage(workflow, stage, input, parent_workflow_id=None)`, registered beside the read-back tool and gated by
   `Permission.EXECUTE_WORKFLOW`.
3. One dispatch per call, through the same pool-manager path
   `mahavishnu_pool_route_execute` uses. No second dispatch path.
4. One new outcome record per call, under a freshly generated id.
5. Tests: unit tests with a fake pool manager, and one end-to-end test that
   dispatches a real task and reads the record back.

Out of v1:

- Resuming a run, retries, or cancelling a stage.
- Reading a previous attempt's output as the input (the operator pastes it).
- Any workflow other than `pi-then-local`.
- Durable records: a server restart loses the attempt.
- Conductor or DAG integration. Phase 6 re-homes the table onto `emit_node`;
  the pilot must not grow a second executor that makes that harder.
- Any change to worker defaults. The pilot runs on the default worker and must
  not depend on `terminal-pax` (Task 17 of the routing plan).

## Design

**Selection.** The tool resolves `(workflow, stage)` against the table before
anything else happens. An unknown workflow or stage, or a blank input, returns
a structured error that names the stages that do exist, and dispatches nothing.

**Input.** Input is always explicit text. For `local`, the stage's normal input
is the upstream stage's output; on demand the operator supplies it. The stage
still builds its task the way the demo does: text is carried by `echo` with
`shlex.quote`, so the pilot adds no shell surface.

**Isolation.** A call dispatches exactly one task, to the pool type the named
stage declares, and schedules nothing else. If that pool cannot be reached the
call fails with an error naming the stage and the pool type — it does not fall
back to another stage.

**Record.** The id is generated fresh (`uuid4().hex`) and is the only key
written. `parent_workflow_id`, when given, is validated by
`validate_workflow_id` and carried as metadata; it is never the write key, so
an existing record cannot be changed by a stage run. Metadata carries
`workflow`, `stage`, `stage_index`, `stage_count`, `input_source: "explicit"`,
`trigger: "on_demand"`, `parent_workflow_id`, the pool, the pool's own status
and exit code when it reports one, and a truncated output preview. The outcome
`status` is `succeeded` only when the pool reports the task completed.

**Honest limit.** The demo's `local` stage is an `echo`. The pilot proves
selection, explicit input, isolation and the record. It does no real work, and
it is not a production workflow.

## Tasks

1. **Stage table and resolver.** Add the table and a pure resolver
   `(workflow, stage) -> stage | error`. Unit tests for both stages, an unknown
   workflow, an unknown stage, and blank input.
2. **Run-stage tool.** Validate, dispatch once through the pool-manager path,
   write the outcome record, return the new id and the result. Register it in
   `profiles.py` and `tool_versions.py`; `scripts/check_mcp_tool_surface.py`
   must pass. Unit tests with a fake pool manager assert one dispatch, the
   right pool type, and that only the fresh id is written.
3. **End-to-end test.** Against a live local pool, run `local` with a short
   input, assert non-empty output containing the input, and read the record
   back through `mahavishnu_workflow_get_outcome_tool`.
4. **Docs.** Add a recipe to `docs/cookbook/workflows.md` and record the
   process-local limitation there.

## Exit criteria

- `mahavishnu_workflow_run_stage("pi-then-local", "local", "stage pilot")`
  returns `succeeded` with non-empty output, and the returned id reads back as
  a record whose metadata says `stage: local`, `input_source: explicit`.
- A record written earlier under a `parent_workflow_id` is byte-identical
  before and after the stage run.
- Selecting `pi` dispatches to the `pi` pool type and to nothing else.
- Unknown stage or blank input returns an error and makes no dispatch.
- `scripts/check_mcp_tool_surface.py` passes, and `crackerjack run -v -t` is
  green on the branch.

## Verification

A separate verifier, which has not seen the implementation, checks the branch
against these. The builder does not get this list.

- If a stage run dispatches more than one task, or to a pool type other than
  the named stage's, fail.
- If a stage run writes or changes any outcome record other than the fresh id,
  fail.
- If an unknown stage, an unknown workflow, or blank input ends in a dispatch,
  fail.
- If the tool can be called without the `EXECUTE_WORKFLOW` gate, fail.
- If the end-to-end test passes with empty output, fail.

## Integration contract

- **Triggered from:** an MCP client calling `mahavishnu_workflow_run_stage`.
- **Reads:** the stage table, and the pool manager's registered pools.
- **Writes:** `workflow-results/{fresh_id}/` in the server's own store.
  Nothing else.
- **Returns:** the new id, the stage identity, and the pool result.

## Related

- Phase 6 of [Control-plane consolidation](2026-11-01-control-plane-consolidation.md)
  is where stages become a sequence; this pilot is the single-stage case.
- [Native LLM routing — implementation plan](2026-11-28-native-llm-routing-service-implementation.md)
  Task 17 owns `terminal-pax`. The two are independent; neither waits for the
  other.
