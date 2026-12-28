---
status: complete
role: canonical
kind: plan
date: 2026-11-01
last_reviewed: 2026-12-26
superseded_by:
topic: control-plane-consolidation
title: "Control-plane consolidation — one registry, one envelope, one workflow lane"
related:
  - "docs/adr/020-bodai-ecosystem-memory-architecture.md"
  - docs/plans/2026-11-02-worker-tool-output-compaction.md
  - docs/plans/2026-11-28-native-llm-routing-service-implementation.md

requirements:
  # Only the requirements whose phase has landed a marker are declared.
  # The audit keeps a plan that has both live and dead requirements and
  # orphans the dead ones (scripts/audit_requirements.py:222-225), so a
  # multi-phase plan declares one requirement at a time, in the same
  # change that lands its marker (plan §4.10). The full map of every
  # requirement and the phase that delivers it is §4.14's table.
  - id: REQ-C01
    title: "Every registered adapter is selectable and documented"
    description: "Every registered adapter appears in at least one routing chain (worker reachable for CLI_TASK and never ahead of model engines for AI_TASK), unregistered or routing-disabled adapters are filtered out at runtime, and an operator can withdraw a substrate from routing without unregistering it or losing its MCP tools."
  - id: REQ-C02
    title: "One task-envelope shape reaches every adapter"
    description: "The MCP tool, the CLI sweep commands, and the router build the same envelope, so an adapter reads the same keys regardless of which entry point dispatched it."
  - id: REQ-C04
    title: "One execution envelope with explicit terminal state and exit code"
    description: "Every adapter result crosses one execution envelope carrying two ids, an explicit terminal state, a distinguishable exit code and structured payload."
  - id: REQ-C05
    title: "The control plane creates the span"
    description: "The workflow execution engine creates the workflow span and propagates trace context across legs."
  - id: REQ-C08
    title: "A settled dispatch's terminal state is final"
    description: "A pool dispatch record settles once; later marks and stale polls cannot change its terminal state."
  - id: REQ-C09
    title: "A dispatch waits for an explicit readiness signal"
    description: "A worker dispatch reports readiness via its own handshake before it is considered running; timeout fails closed."
  - id: REQ-C10
    title: "The prompt the CLI read is verified (delivery fidelity)"
    description: "Prompt bytes and digest reported by the launcher are compared with the expected prompt and recorded as verified, mismatch or unverified."
  - id: REQ-C11
    title: "Every demo routes through the workflow lane"
    description: "Every demo executes through the workflow lane and reports workflow identity and the standard execution envelope."
  - id: REQ-C12
    title: "The demo inventory matches the shipped demo set"
    description: "The shipped demo implementations, sweep specs, CLI reference and help inventory agree."
  - id: REQ-C15
    title: "Every workflow demo has a cookbook recipe, and vice versa"
    description: "The cookbook and demo registry stay in two-way parity, with matching recipe index rows."
  # REQ-C14 ("The openhands worker speaks the current OpenHands SDK API")
  # is no longer declared. Its only implementation,
  # mahavishnu/workers/openhands.py, was retired with the openhands
  # registry row on 2026-12-16
  # (docs/decisions/2026-12-14-pax-only-worker-surfaces.md). The body
  # below keeps the requirement's history.
authorization: authorized
---

> **Concurrent edits to `mahavishnu/workers/registry.py`.** This plan
> modifies that file at Phase 3 task 4 — the `command_argv` shape fix at `:1061` and the removal of the `env_vars` field.
> Two other live plans modify it too:
> [`2026-11-02-worker-tool-output-compaction`](2026-11-02-worker-tool-output-compaction.md) (the worker command template at `:222-227`), and
> [`2026-11-28-native-llm-routing-service-implementation`](2026-11-28-native-llm-routing-service-implementation.md) (the `terminal-pax` / `terminal-ipython` entries in `WORKER_REGISTRY`).
> The regions do not overlap today, but the file is shared: an
> implementer landing one of these should read the other two first,
> and the other two should know this plan exists.

# Control-plane consolidation — one registry, one envelope, one workflow lane

> **Bifrost egress decision retired 2026-11-28.** The Bifrost gateway was shut
> down on 2026-11-27 and is no longer used by the fleet. References in this
> plan that needed re-pointing:
>
> - The task-envelope shape (§4, around line 125) carries
>   `route_provider` — "Resolved model/provider and Bifrost egress decision".
>   With no gateway there is no Bifrost egress decision to record; the field
>   resolves a provider and a model, and that is all.
> - The predecessor table (around line 866) lists
>   `2026-10-29-bifrost-bodai-cache-wiring` (Phase 5) as a live predecessor
>   that must "land before consolidation's `workers/registry.py` and
>   `pools/manager.py` work". That Phase 5 is cancelled with the gateway
>   (see `docs/plans/2026-10-29-bifrost-bodai-cache-wiring.md`), so it is no
>   longer a blocker.
>
> `docs/decisions/2026-11-27-native-llm-routing-service.md` rule 10 governs
> the deletion.
>
> **Re-pointed 2026-11-29.** The note above named two references; the corpus
> carried more. All of them are now corrected: the `route_provider` row and
> the packet's field list (item 4) no longer name an egress decision; the
> predecessor table and the §11 "must land first" list no longer name the
> retired Bifrost Phase 5; §4.12.4 no longer lists the bifrost cache/CLI work
> among the live plans; and the two "frontmatter still says active" sentences
> no longer claim drift the corpus has already closed.

> **Status: complete** (verified 2026-12-26). Phases 1–8 are complete and
> landed on `main` (merge `46a311392`). The live Prefect + Pax demo was
> verified on 2026-12-25: both stages completed in one workflow
> (`wf_2748e3ec_workflow`), the engine leg completed via the Prefect
> worker, and the `terminal-pax` worker returned non-empty output under
> `read-only` permission. Phase 8 task 1 closed on 2026-12-26: Session-Buddy
> 0.42.0 carries the checkpoint `workflow_id`/`workflow_state` contract,
> Mahavishnu's dependency floor is `session-buddy>=0.42.0`, and
> `create_session_checkpoint` / `update_checkpoint` pass workflow identity
> and state. The fastmcp override admitting Session-Buddy 0.41.0+ is
> recorded in `docs/decisions/2026-12-26-fastmcp-4.2.9-override.md`.
>
> **2026-12-25 — Live demo: PrefectAdapter deployment path and result
> persistence.** `PrefectAdapter.execute` now ensures the
> `mahavishnu-repo-processing` deployment on the configured work pool and
> creates the flow run from it (Prefect 3 workers only execute deployments;
> a bare flow run stays Pending). `process_repositories_flow` persists its
> result so the adapter can read the state result from the API. 151
> Prefect adapter tests pass, and the live `workflow-engine-and-worker`
> demo completed both stages (`completed` engine, `completed` worker,
> `derived=True`, `permission_mode=read-only`, non-empty `pong` output).
> The §6
> checklist is 0/100 ticked on both branches and is not a usable progress
> signal. This plan supersedes
> `docs/plans/.archive/2026-11-01-terminal-cli-harness-demos-and-dispatch-trust.md`
> and `docs/plans/2026-11-01-adapter-composition-executor.md`, both of
> which are marked `superseded_by` this file.
>
> **Why superseding rather than adding:** both predecessor plans were
> written before the code was traced, and both are wrong in ways that
> would have produced expensive work. The dispatch-trust plan prices
> building a worker adapter that already exists, asserts engine-leg cost
> accounting that nothing implements, and would add a third worker state
> machine beside an existing one. The composition plan prices a chain
> executor on the assumption that no composition exists, when a proven
> two-stage composition is already in the demo layer. §4 records the
> corrections with evidence.
>
> **2026-12-21 — Pax-only worker refresh.** Per
> `docs/decisions/2026-12-14-pax-only-worker-surfaces.md` and the 2026-12-15
> row review, the forward one-shot CLI is `terminal-pax` (opt-in today;
> default once the merge-review pilot agrees), `terminal-claude` is
> transitional, and `terminal-qwen`/`terminal-codex` are retired. Active
> tasks below target `terminal-pax` and Pax's own result/permission contract;
> dated measurements that name retired rows are kept as history only.

> **2026-12-23 — Phase 2 task 0 landed (enum unification).** On branch
> `feat/control-plane-phase2`, Phase 2 task 0 is complete: `AdapterType` is
> defined only in `core/adapters/base.py` (6 members) and re-exported from
> `core/metrics_schema.py`, and `TaskType` is defined only in
> `core/metrics_schema.py` (6 members) and re-exported from
> `core/task_router.py`. Phase 2 status is still **partial**: tasks 1–7 are
> open, and the `pydantic_ai` work (tasks 1 and 3) must be reconciled with the
> active [`2026-11-28-pydantic-ai-adoption-surface-completion`](2026-11-28-pydantic-ai-adoption-surface-completion.md)
> plan before it lands.

> **2026-12-23 — Phase 2 tasks 3 and 6 landed.** On branch
> `feat/control-plane-health`: task 6 extends the `adapters` health feed —
> `core/health_aggregator.py` reads the resolved settings (callers plumb
> `app.config` from `/health`, `get_health` and `mahavishnu_pool_health`,
> with `get_settings()` as the fallback), counts the adapter enable flags
> for the registration set `core/bootstrap._collect_adapter_classes` checks
> (`prefect`, `llamaindex`, `agno`, `hatchet`, `worker`; an import failure
> is a bootstrap warning and is not reflected in this feed), reports that
> count as `entities_count`, and is healthy only when the count is above
> zero.
> `integrations.pydantic_ai_enabled` stays excluded until a `pydantic_ai`
> registration path lands. Task 3 corrects `mahavishnu_trigger_workflow`'s
> docstring to describe registration-driven resolution, name `hatchet` as
> opt-in, and point at `mahavishnu_list_adapters`; the checked-in MCP
> surface fixture follows. Phase 2 remains **partial**: tasks 1, 2, 4, 5
> and 7 are open (task 4's reachability test depends on task 2's chains;
> task 7 is the routability kill-switch), and the `pydantic_ai` parts of
> tasks 1 and 3 must be reconciled with the active 2026-11-28 pydantic-ai
> adoption plan before landing.

> **2026-12-23 — Phase 2 tasks 2, 4 and 7 landed.** On branch
> `feat/cp-reachability`: task 2 adds `TaskType.CLI_TASK` in
> `core/metrics_schema.py` and adds `AdapterType.WORKER` and
> `AdapterType.HATCHET` to `core/routing.py`'s `DEFAULT_FALLBACK_CHAINS` and
> `core/task_router.py`'s `TASK_PREFERENCE_ORDERS` (both tables carry the same
> composition: `AI_TASK` = agno, llamaindex, prefect, worker;
> `WORKFLOW`/`BATCH_TASK`/`CRITICAL_TASK` = prefect, hatchet, agno,
> llamaindex; `RAG_QUERY` = llamaindex, agno, prefect; `INTERACTIVE_TASK`
> = agno, llamaindex, prefect; `CLI_TASK` = worker, prefect, agno,
> llamaindex), and updates `INTENT_PATTERNS`, adapter scores, capability
> requirements and `analyze_task`; the stale `bounded_routing_type` fallback
> comment in `execute_with_fallback` is corrected. Task 7 adds
> `adapters.routing_disabled: list[AdapterType]` to `AdapterConfig` as the
> non-destructive routability kill-switch: listed adapters stay registered
> in `app.adapters` (MCP tools and the `adapters` health feed count are
> unchanged) but are filtered out of chains and selection at runtime, as are
> unregistered adapters, so no unregistered chain member is attempted or
> recorded as a phantom error. The kill-switch is also enforced in
> `prepare_execution` for direct-dispatch paths and surfaced by
> `mahavishnu_list_adapters` (`routing_disabled` and per-adapter `routable`);
> an empty routable set records a `routing` error rather than an unexplained
> failure. Task 4 adds
> `tests/unit/core/test_adapter_reachability.py` and
> `tests/integration/test_trigger_workflow_e2e.py`, and this change declares
> `REQ-C01` with code and test markers. Phase 2 remains **partial**: task 1,
> task 5 and the `pydantic_ai` parts of task 3 remain open pending
> reconciliation with the active 2026-11-28 pydantic-ai adoption-surface
> plan.

> **2026-12-24 — Phase 2 tasks 1 and 5 landed.** Task 1 registers
> `pydantic_ai` in the dispatch layer: `bootstrap._import_adapter_class` has
> a `pydantic_ai` branch (an absent `ai` dependency group returns `None`
> through the existing `ImportError` catch), `_collect_adapter_classes`
> gates it on the new `adapters.pydantic_ai_enabled` flag, and
> `_instantiate_adapters` gives it its own `PydanticAISettings()`, as
> `hatchet` gets `app.config.hatchet`. `integrations.pydantic_ai_enabled` is
> deleted by rename; its consumer `cli/demo_cli.py` and the `adapters`
> health feed now read `adapters.pydantic_ai_enabled`, and the health feed
> counts it among the six registration flags. Reconciliation with
> `2026-11-28-pydantic-ai-adoption-surface-completion` Phase J task 10: the
> adoption plan's gate fix now targets the renamed flag; the emitter-path
> gate and Phase J's other adapter fixes remain that plan's work. Task 5
> reconciles the listings: `app.adapters` stays the only dispatch registry,
> the capability layer's `_ENGINE_LOCATIONS` listing stays,
> `AdapterManager` remains Phase 3's deletion, and a regression test pins
> that every `_ENGINE_LOCATIONS` engine has a bootstrap registration path
> (the `pydantic_ai` entry that task 1 made true). `pydantic_ai` still has
> no routing-chain entry; Phase J task 12 owns that entry-point decision.
> Phase 2 remains **partial**: the `pydantic_ai` part of task 3 remains open
> pending that reconciliation.

> **2026-12-24 — Phase 2 task 3 completed; Phase 2 is complete.** The
> remaining `pydantic_ai` part of task 3 now names `pydantic_ai` in
> `mahavishnu_trigger_workflow`'s docstring: among the resolved adapters,
> its `adapters.pydantic_ai_enabled` opt-in (with the optional `ai`
> dependency group) and its own adapter-selection entry, still pointing at
> `mahavishnu_list_adapters` for the runtime truth. The checked-in
> `tests/fixtures/mcp_surface/tools_list.json` description was refreshed
> to match. `pydantic_ai` is selectable by explicit name through
> `trigger_workflow` when enabled, but has no routing-chain entry:
> `2026-11-28-pydantic-ai-adoption-surface-completion` Phase J task 12
> owns that entry-point decision. With tasks 0–7 landed, Phase 2 is
> complete; the plan stays `status: partial` until the later phases land.

> **2026-12-25 — Phase 3 task 7 landed (AdapterRegistryConfig ghost removed).**
> Removed the unused `AdapterRegistryConfig` model and its `__all__` export
> from `core/config.py`; no settings field or YAML block remained to delete
> (the `adapter_registry` field and top-level `feature_flags` block named by
> §4.2 row 10 were already absent from `settings/mahavishnu.yaml`). Removed
> its tests from `tests/unit/test_mahavishnu_config.py` and
> `tests/unit/test_config.py`, the stale reference in the
> `core/eval/_registry.py` comment, and the nonexistent
> `core.adapter_registry` assertion in `tests/unit/test_workflow_cli.py`.
> Config suites: 151 passed; ruff clean. Phase 3 remains partial for tasks
> 5, 6/6b, 8, 9 and the active branch's remaining work.

> **2026-12-24 — Phase 3 task 0 landed (StateManager relocated).**
> `StateManager` moved from `core/task_router.py` to
> `core/workflow/state.py` with its own logger; `task_router.py` imports it
> for `TaskRouter`'s default, the bootstrap import is repointed, and the
> tests and fixture importers read the new module. `ruff` and `ty` are
> clean on both modules; the affected suites passed except for three
> failures reproduced on main or caused by this worktree lacking the
> gitignored `settings/ecosystem.yaml`.

> **2026-12-24 — Phase 3 task 1 landed (AdapterManager deleted).**
> `task_router.AdapterManager` is gone. `TaskRouter` now consults a plain
> dispatch mapping passed as `adapter_registry` or, when none is given,
> reads the active `MahavishnuApp.adapters` lazily through
> `core.context.get_app_from_context()`, so construction sites without an
> app (agents, webhooks, the unified orchestrator) still see the app's
> registry once it exists. Adapter execution stats moved into
> `TaskRouter._adapter_stats`; `get_adapter` and `get_adapters` expose the
> lookup. `UnifiedOrchestrator`'s two `adapter_manager` reads call them
> instead. Tests and fixtures pass plain dicts; the deleted class's
> dedicated test class is removed and two context-lookup tests are added.

> **2026-12-24 — Phase 3 task 2 landed (`core/routing.py` folded in).**
> `core/routing.py` is deleted with no re-export shim. `RoutingStrategy`,
> `INTENT_PATTERNS` (typed against the shared `TaskType`),
> `_normalize_registered_adapters`, the five public routing methods (plus
> the private context helper) and the `get_task_router()` /
> `reset_task_router()` singletons now live in `core/task_router.py`. The
> merged `TaskRouter.__init__` accepts both signatures and keeps
> `default_strategy`. The two chain tables were already equal, so
> `DEFAULT_FALLBACK_CHAINS` is the single table and
> `_default_preference_order` reads `self.fallback_chains`; the plan's
> note that `INTERACTIVE_TASK` disagreed was stale. `core/app.py`,
> `core/workflow_execution.py`, `agents/mahavishnu_agent.py`,
> `webhooks/router.py` and the tests import from `core.task_router`.

> **2026-12-24 — Phase 3 task 3a landed (one repository allowlist).**
> `repository_surface.validate_path` is now the one validator and fails
> closed: `None` allows only the process working directory, an explicit
> `[]` denies every path (never widening to `$HOME`), and
> `config.allowed_repo_paths` is the single source (its default is
> already the working directory). `bootstrap._validate_path` is deleted;
> its two call sites use `validate_path`, and the worktree coordinator
> catches `ValidationError` to keep degrading. agno file tools read
> resolved settings via `get_settings()`, drop `DEFAULT_ALLOWED_BASE_DIRS`
> and the personal `PROJECTS_ROOT`, and deny when config loading fails.
> Tests updated; 358 pass across the allowlist suites, plus 65 adjacent
> app and pool-tool tests.

> **2026-12-25 — Phase 3 task 3 landed (orchestration entry point ported).**
> `core/unified_orchestrator.py` is deleted. Its multi-task loop is now
> `workflow_execution.execute_workflow_batch(app, tasks: list[TaskEnvelope], workflow_name="batch")`: one shared workflow id and one state record for
> the whole batch, a per-task fallback chain from the surviving router over
> `app.adapters` (routing-disabled and unregistered adapters excluded), and
> per-task results recorded under the record. `get_workflow_status` and
> `cancel_workflow` are ported too. Cancellation is recorded as a dropped
> capability (option b): no adapter implements `cancel_workflow`, so the
> ported function flips the state record to cancelled and adds no ABI; the
> MCP cancel tool delegates to it. ADR 011 is amended. The tests move to
> `test_workflow_execution.py`. 213 tests pass; one failure is the
> worktree's missing gitignored `settings/ecosystem.yaml`.

> **2026-12-25 — Phase 3 task 4 landed (worker registry split recorded).**
> `WORKER_REGISTRY` stays the dispatch source of truth and the settings
> `worker_registry.entries` block stays capability metadata and
> validation; the split is recorded in the module docstring, with a
> single source left as a larger project. The legacy projection now
> produces the YAML `["sh", "-lc", script]` argv shape instead of a
> one-element list, and the unused `WorkerConfig.env_vars` field is
> removed with its tests. 508 worker tests pass; one unrelated cloud
> worker default-model test fails on main (MiniMax-M4 vs M3).

> **2026-12-25 — Phase 3 task 5 landed (one execution lifecycle).**
> `core/status.py` now defines `ExecutionLifecycle`, the union of
> `WorkflowStatus`, `WorkerStatus`, `ExecutionStatus`, `ProgressState` and
> `RunStatus`, plus `partial`, `input_required` and `blocked`. The store
> vocabulary is pinned to the four surviving strings (`STORE_STATUSES`:
> pending, running, completed, failed); `OUTCOME_TRAIL_STATUSES` (success,
> failure, partial) is left to Phase 4 task 4's mapping table.
> `TERMINAL_EXECUTION_STATES` is absorbing through `EXECUTION_TRANSITIONS`,
> `is_terminal` and `can_transition`. `ProgressState`
> (`core/progress_tracker.py`) and `RunStatus` (`core/repositories/runs.py`)
> are repointed at `ExecutionLifecycle`; `list_workflows` now takes
> `ExecutionLifecycle`, monitoring counts the store statuses, and the MCP
> list-workflows filter coerces to it. The deprecated
> `core/workflow_state.py` re-export is already absent and its former
> importers already read `WorkflowStatus` from `core/status.py`.
> `WorkerLifecycleState`, `PoolStatus`, `PlanStatus`,
> `WorkerCapabilityState` and `SettleState` stay separate. 616 tests pass;
> ruff and ty clean.

> **2026-12-25 — Phase 3 task 7 landed (adapter-registry ghost removed).**
> Deletes `AdapterRegistryConfig` from `core/config.py` and its export, the
> stale `core/eval/_registry.py` comment, and the config tests that pinned
> the class. `settings/mahavishnu.yaml` already had no top-level
> `adapter_registry:` or `feature_flags:` block and `MahavishnuSettings`
> had no `adapter_registry` field on this branch. The standalone
> `tests/unit/test_workflow_cli.py` no longer asserts the nonexistent
> `core.adapter_registry` import. 189 config tests pass; ruff and ty clean.

> **2026-12-25 — Phase 3 task 6 store hardening landed (durable seam
> specified).** Adds `core/workflow/store.py` with the `WorkflowStore`
> protocol: `update` is a merge, `list_workflows` returns all matches by
> default (`limit=None`), and `add_result` takes `progress_total` to fold a
> result append and progress update into one locked mutation.
> `StateManager` satisfies the protocol, caps the store at 500 records
> (evicting oldest terminal records first), the per-repo flow makes one
> `add_result` call and the health feed no longer counts with `limit=1`,
> and backup restore uses create-then-update for the merge semantics.
> The workflow-id guard moved to `core/workflow/id_guard.py` (old module
> and back-compat aliases deleted, importers repointed); the outcome
> writer rejects an invalid id with a `skipped` increment and no raise.
> The durable outcome seam is recorded in
> `docs/decisions/2026-12-25-workflow-outcome-durable-seam.md` (Oneiric
> `PostgresDatabaseAdapter`, `~/.config/secrets.env`, asyncpg, async
> awaited writer); wiring it requires the database and secret file, so
> outcomes remain
> process-local until it lands. 382 tests pass; ruff and ty clean.

> **2026-12-25 — Phase 3 task 6b landed (store pruned, reaper batched).**
> The live production store was backed up (`workflows.json.bak-20261225-072031`)
> and pruned under the cross-process lock from 797 records / 5.9 MB to 45
> recent completed records / 210 KB: 161 stale running, 146 invalid or
> fixture ids, and 445 terminal records older than 30 days (including the
> eight ~390 KB ingest blobs) were removed. `StateManager` retention gains the
> 30-day terminal TTL alongside the 500-record cap. `resilience.py` now uses
> `ExecutionLifecycle` for its store filters, and `_check_stuck_workflows`
> batches all stuck-record updates with `persist=False` and one
> `persist_state()` call. 374 tests pass; ruff and ty clean.

> **2026-12-25 — Phase 3 path pin, task 8 and task 9 landed.**
> `StateManager` drops its CWD-relative legacy `data/workflow_state`
> fallback and resolves only `get_state_path("workflow_state")`; a test
> asserts a CWD legacy file is ignored. Task 8 is recorded in
> `docs/decisions/2026-12-25-worker-wrapper-boundary.md`: the worker
> adapter keeps wrapping `WorkerManager`, pool selection and scaling stay
> at the `PoolManager` lane, and the worker MCP tools stay registered.
> Task 9 defines the execution-envelope field list and vocabulary in
> `core/adapters/base.py` (`ExecutionEnvelope`, `ExecutionCost`,
> `ExecutionCostBasis`, `EXECUTION_ENVELOPE_FIELDS`): two ids
> (`execution_id`, `session_id`), `terminal_state` in the consolidated
> lifecycle vocabulary, `exit_code` nullable, structured `payload`,
> cost-basis nesting, and the permission/derived fields; Phase 4 task 1
> implements the Pydantic model. 49 tests pass; ruff and ty clean.

> **2026-12-25 — Durable outcome wiring landed; Phase 4 task 1 started.**
> Added `core/workflow/outcome_store.py`: a `DurableWorkflowOutcomeStore`
> over Oneiric's `PostgresDatabaseAdapter` (DSN from env or
> `~/.config/secrets.env`; `statement_timeout_ms` set so asyncpg
> statement caching is disabled for pgbouncer). `substrate.aput` writes
> locally and durably, `substrate.get` falls back to Postgres for
> `workflow-results/` misses, and `record_workflow_outcome` is async and
> awaited by both callers. Phase 4 task 1 converts `ExecutionEnvelope`
> and `ExecutionCost` in `core/adapters/base.py` to strict Pydantic
> models (zero exit code distinct from no exit code). 154 tests pass;
> ruff and ty clean. Live-verified against the local `mahavishnu_test`
> database; the DSN is parsed into Oneiric's settings fields because its
> default `database="postgres"` otherwise overrides the DSN. A live DSN
> is still absent from secrets.env, so the host remains on the
> process-local fallback until one is configured.

> **2026-12-25 — Phase 4 tasks 2 and 4 landed.** Added the boundary
> converter `ExecutionEnvelope.from_adapter_result(adapter_type, raw)`
> mapping all six adapter status vocabularies onto `ExecutionLifecycle`,
> converting a success subtype with no structured payload to `failed`,
> carrying worker exit codes through the worker adapter (`exit_code` on
> each worker result and `permission_mode` at the top level), and leaving
> `exit_code` as `None` for the five engines that cannot report one.
> Unknown adapters and statuses raise rather than guessing. Replaced the
> finalization-only status map with the single `OUTCOME_STATUS_MAP` /
> `outcome_status_for` table in `core/workflow/outcome_writer.py`;
> `WorkflowOutcome.status` now includes `partial`, so a partially
> successful workflow is no longer persisted as `cancelled`. 143 tests
> pass; ruff and ty clean.

> **2026-12-25 — Phases 3–8 integrated on `feat/control-plane-integration`.**
> Phase 3 tasks 0–9 landed, including task 6b retention and batched reaper,
> task 8’s worker-wrapper decision, and task 9’s execution-envelope
> vocabulary; Phases 4–8 are implemented: one execution envelope with owned
> spans (Phase 4), pool-lane workflow identity, permissions and redaction
> (Phase 5), conductor composition and `workflow-engine-and-worker`
> (Phase 6), pool-owned dispatch records, settled-is-final, generated
> launcher/readiness handshake and the Pax result contract (Phase 7), and
> workflow-lane demos, cookbook parity and documentation alignment
> (Phase 8). PiPool and all Pi demos/recipes were removed on 2026-12-25;
> the feature-tracking record is historical. Verification: the combined
> integration suite passed **612 tests**; focused envelope/outcome suites
> passed 254, demo/cookbook 197, and pool tests 443. Pending before the
> plan can close: merge gate, live Prefect + Pax demo, and the
> operator-owned session-buddy checkpoint `workflow_id` contract/pin —
> all three closed by 2026-12-26 (gate and live demo 2026-12-25;
> session-buddy 0.42.0 contract 2026-12-26).
> **2026-12-25 — Durable outcome wiring landed; Phase 4 task 1 started.**
> Added `core/workflow/outcome_store.py`: a `DurableWorkflowOutcomeStore`
> over Oneiric's `PostgresDatabaseAdapter` (DSN from env or
> `~/.config/secrets.env`; `statement_timeout_ms` set so asyncpg
> statement caching is disabled for pgbouncer). `substrate.aput` writes
> locally and durably, `substrate.get` falls back to Postgres for
> `workflow-results/` misses, and `record_workflow_outcome` is async and
> awaited by both callers. Phase 4 task 1 converts `ExecutionEnvelope`
> and `ExecutionCost` in `core/adapters/base.py` to strict Pydantic
> models (zero exit code distinct from no exit code). 154 tests pass;
> ruff and ty clean. Live-verified against the local `mahavishnu_test`
> database; the DSN is parsed into Oneiric's settings fields because its
> default `database="postgres"` otherwise overrides the DSN. A live DSN
> is still absent from secrets.env, so the host remains on the
> process-local fallback until one is configured.

> **ADR 020 integration note:** this plan owns the Mahavishnu control-plane
> portion of the ecosystem memory contract. Its task/result/workflow envelope
> is the first implementation boundary for shared provenance; it must carry
> source/owner identity and projection lineage without making Mahavishnu the
> owner of Session-Buddy, Akosha, Crackerjack, or Bodai Kit memory.

> **Contract boundary:** this plan does not invent a second event envelope.
> `EventEnvelope` remains the transport wrapper; the mcp-common
> memory-projection profile supplies the typed owner, project, workflow/session,
> content, sensitivity, and supersession fields. Mahavishnu owns the first
> workflow/session projection ledger and its reconciliation/replay evidence;
> Oneiric/EventBridge owns transport delivery and DLQ mechanics.

## Policy: No backwards compatibility / legacy support

**This plan is forward-only.** Where a shape, a key, a config field, a
module or a stored record changes, it changes — there is **no
deprecation window, no alias, no re-export shim, and no migration of
old data**. Bodai is pre-1.0; no external consumer depends on the
current surface, so defensive scaffolding buys nothing and costs
merge-conflict surface for free.

Concretely, this plan **deletes** rather than deprecates
(`core/routing.py`, `core/workflow_state.py`, `AdapterRegistryConfig`,
`core/unified_orchestrator.py`, the `adapter_registry:` and
`feature_flags:` YAML blocks); **renames** rather than aliases
(`integrations.pydantic_ai_enabled` → `adapters.pydantic_ai_enabled`,
with its one consumer `cli/demo_cli.py:1280` repointed); **prunes**
rather than migrates the 469 stored workflow records (Phase 3 task 6b);
and **bumps** tool versions straight through, with no `DEPRECATED_TOOLS`
entry and no translation shim — the ADR-015 deprecation machinery is
**deliberately not used**. Version numbers stay honest about *what
breaks*, which is the part that matters.

§3 non-goal 10 restates this as a scope boundary.

## 1. Outcome

**Every adapter mahavishnu ships is reachable, returns the same shape,
and produces the same kind of identity.** One workflow id, one span tree,
one cost rollup — whether the work ran on a Prefect flow, a LlamaIndex
query, an Agno agent loop, or a `claude` CLI in a tmux pane.

Success signal:

```bash
# every adapter is selectable, not just the three the router knew about
mahavishnu demo workflow-adapter-swap --engine-a prefect --engine-b worker
# -> one workflow_id, one span tree, both legs settle

# the worker leg participates in the workflow lane
mahavishnu demo terminal-claude
# -> workflow_id: wf_<hex>_terminal
# -> status: completed
# -> answer: DISPATCH-OK

# a composition: engine leg, then worker leg, one identity
mahavishnu demo workflow-engine-and-worker
# -> workflow_id: wf_<hex>_composition
# -> engine leg: completed
# -> worker leg: completed
# -> one span tree covering both legs
```

And the simplification that makes it maintainable: **one dispatch
registry, one router, one task envelope, one result envelope, one
execution lifecycle enum** — instead of two of each.

## 1.1 Ecosystem acceptance packet

This plan is the integration owner for the ecosystem acceptance packet. Every
canonical CLI demo must emit or retain evidence for the same fields:

1. `workflow_id` and one `trace_id` spanning every engine and worker leg;
2. the task/worker backlink, including the Session-Buddy handoff when used;
3. the selected MCP profile and the exact tools exposed by that profile;
4. the resolved route and provider;
5. the namespace label used for the run;
6. terminal workflow status, exit code, and evidence locations;
7. component versions and the commit under test; and
8. the ADR 020 provenance fields for every cross-component projection:
   `source_component`, `owner_component`, `content_hash`, `profile_version`,
   `ledger_entry`, and projection delivery status. Until Gate A and Gate B
   ship, the packet must report those two fields as `not_implemented`, never
   imply that the projection contract has passed.

The packet is assembled from the validation outputs of the supporting plans,
not from a second status store. The generated `Ecosystem Acceptance Status`
section in `docs/plans/PLAN_INDEX.md` is the navigation view for these gates.
The control-plane plan assembles the packet; each supporting plan retains
authority over its own lifecycle and completion status.

| Field | Meaning | Owning evidence |
|---|---|---|
| `workflow_id` | Stable identity for the complete execution | control-plane and backlink validation |
| `trace_id` | One trace tree across engine and worker legs | control-plane and OTel validation |
| `task_link` | Task/worker and Session-Buddy handoff relationship | backlink validation |
| `mcp_profile` | Profile and exact exposed tool surface | MCP profile/disambiguation validation |
| `route_provider` | Resolved model and provider — no egress decision | config validation |
| `namespace_label` | Stable namespace used to identify the acceptance run | control-plane and release/demo harness |
| `terminal_status` | Final status and exit code | control-plane validation |
| `evidence` | Paths or references to the captured outputs | owning validation matrix |
| `component_commits` | Versions/commits under test | release/demo harness |
| `source_component` | Component that authored or first observed the record | event/projection evidence |
| `owner_component` | Canonical semantic owner of the record | ownership matrix / projection evidence |
| `content_hash` | Stable duplicate and integrity key | projection ledger |
| `projection_status` | Delivered, pending, replayed, failed, or stale | projection ledger / health surface |
| `projection_ledger` | Source/target lineage, attempts, errors, target identity, and deletion state | Mahavishnu projection ledger |
| `profile_version` | Published mcp-common memory-projection profile version, or `not_implemented` | Gate A artifact/test output |
| `ledger_entry` | Stable `(event_id, target_component)` entry, or `not_implemented` | Gate B artifact/test output |

## 2. Goals

1. Make every registered adapter **reachable** — selectable by the
   router and named in the MCP tool's own documentation — so "built" and
   "usable" stop being different things.
2. Collapse the duplicated machinery (§4.2) into **one** adapter
   registry, one router, one workflow state store, one worker registry,
   one lifecycle enum, and one task envelope.
3. Give every execution **one result envelope** with an explicit terminal
   state and an exit code — so a caller does not have to know which
   substrate ran.
4. Put the **pool lane inside the workflow lane**, so a terminal-worker
   dispatch has a workflow id and lands in the same span tree as an
   engine dispatch. Today it has neither.
5. Make a **composition** — an engine leg and a worker leg in one
   execution — a first-class, demonstrated capability, promoting the
   pattern already proven in `demo workflow-pi-then-local`.
6. Make the one-shot dispatch protocol **trustworthy**: settled is
   final, readiness is explicit, and the prompt's delivery is verified.
7. Bring the **demos up to date** — they are the product's only
   user-facing surface, and today they bypass the workflow lane, one of
   them does not exercise the adapter it is named after, and one of them
   advertises a stage it does not contain.
8. Keep the whole thing **fast enough to be worth using**. Time and
   efficiency are first-class acceptance criteria, not afterthoughts:
   the workflow lane must not make the hot path slower than the pool
   lane it absorbs, and the consolidation must not add a per-dispatch
   cost that shows up as latency for every agent in the fleet.

### 2.1 Time and efficiency criteria

Cost accounting is **deferred** (§3 non-goal 8). What replaces it as the
optimization lens is time and efficiency, measured at three points:

| Criterion | Where it is measured | Budget |
|---|---|---|
| **Dispatch latency** — the added overhead of joining the pool lane to the workflow lane | `mcp__mahavishnu__mahavishnu_pool_route_execute` wall time, before vs after | the pool lane's documented **~200–500 ms** routing overhead must not grow (§4.5) |
| **Fan-out cost** — what one dispatch costs in *resources*, not dollars | workers spawned, tmux sessions created, wall-clock seconds per leg | `count` bounded (§4.11); one worker per task, never per repo × task |
| **State-write cost** — the workflow record's write path | `StateManager._persist` (`core/task_router.py:217`) rewrites the **entire** JSON file on every mutation, unlocked | the pool lane must not write a full-file-rewrite record per dispatch; either the record is written once at completion, or the store gets a lock + atomic replace first |

The third row is the one that bites. `StateManager._persist` does
`self._state_file().write_text(json.dumps(data, indent=2))` — a full
file rewrite, no lock. Putting the pool lane's high-volume dispatch path
onto that store turns every dispatch into a full-file rewrite. **That is
a reason to fix the store before joining the lane, not after.**

Efficiency also means **not duplicating work**: the plan's §4.2
duplication table is itself an efficiency inventory — every duplicate
is a place where the same decision is made twice, in two places, that
must then be kept in sync.

## 3. Non-Goals

01. **Not** replacing Prefect, Agno, LlamaIndex, Hatchet, or Pydantic-AI.
    They are the fleet's engines. The engines' own workers stay.
02. **Not** building a daemon, rendezvous socket, or lease manager. Our
    workers are one-shot CLI harnesses — a session per prompt, torn down
    when done. A per-task session *is* the lease. What is worth taking
    from Claude Code's background-worker daemon is the **state machine**,
    not the process architecture.
03. **Not** adopting a third-party orchestrator (Temporal, Airflow,
    Prefect-as-composer) to host the composition. Delegating the
    composition to an engine would hand the observability to that engine
    too, which is the thing the composition is supposed to fix.
04. **Not** making the worker adapter a peer *inside* an engine. Engines
    execute flows the engine defines; our workers execute third-party
    agent CLIs no engine knows about. The worker layer earns its place by
    doing what the engines cannot.
05. **Not** changing the `terminal-crow`, `terminal-shell`,
    `terminal-python`, or other non-one-shot worker types.
06. **Not** adding `demo terminal-deepagents` or `demo terminal-clai`.
    The three CLIs with a working binary and a documented non-interactive
    invocation on this host are the scope; the rest are covered by the
    same registry tests.
07. **Not** changing the version numbers of any Bodai package.
08. **Not** building cost accounting in this plan. `ADAPTER_COSTS`
    (`core/cost_optimizer.py:43`) exists but **nothing consults it
    during a workflow run** — `enable_cost_tracking` is a dead parameter
    and `CostOptimizer` has no production consumer (§4.6). Turning it on
    is a *separate* piece of work with its own risk: it has a background
    budget loop that has never run, and a worker leg's real cost is
    wall-clock, not tokens, so no prior art supplies the model. **Getting
    things working comes first**; the cost rollup lands after the
    workflow lane is sound, and lands on a store that can carry it.
    §2.1 carries the optimization criteria in the meantime.
09. **Not** deciding the Oneiric adapter-bridge migration's shape. That
    is owned by `docs/plans/.archive/2026-10-14-decision-adapter-category.md`
    (§4.13); this plan must route *around* it, not duplicate it.
10. **No backwards compatibility.** This plan is **forward-only**
    (the repo's recorded pre-1.0 policy: *replace, not extend*). Where
    a shape, a key, a config field or a module changes, it changes —
    there is **no deprecation window, no alias, no re-export shim, and
    no migration of old data**. Concretely, this plan therefore:
    - **deletes** rather than deprecates (`core/routing.py`,
      `core/workflow_state.py`, `AdapterRegistryConfig`,
      `core/unified_orchestrator.py`, the `adapter_registry:` and
      `feature_flags:` YAML blocks);
    - **renames** rather than aliases
      (`integrations.pydantic_ai_enabled` → `adapters.pydantic_ai_enabled`,
      with its one consumer `cli/demo_cli.py:1280` repointed);
    - **prunes** rather than migrates the 469 stored workflow records
      (Phase 3 task 6b);
    - **bumps** tool versions straight through, with no
      `DEPRECATED_TOOLS` entry and no translation shim — so the
      ADR-015 deprecation machinery the first draft was about to
      inherit is **deliberately not used**. The version numbers stay
      honest about *what breaks*, which is the part that matters.
      This removes the first draft's biggest source of accidental
      complexity: three of round 2's findings were about compatibility
      surfaces that do not need to exist.

## 4. Current Findings

### 4.1 What generates a workflow today

**Nothing declarative.** There is exactly one workflow-record creation
point — `initialize_workflow_state`
(`mahavishnu/core/workflow_execution.py:36`), reached only from
`execute_workflow_parallel` and `dispatch_workflow_async`. The
`workflow_id` is `f"wf_{uuid.uuid4().hex[:8]}_{task.get('type','default')}"`.
The payload is always a raw `dict[str, Any]`, and its content comes from
whichever caller made the request.

There is no workflow DSL in production. The three candidates are all dead
ends:

| Candidate | Verdict |
|---|---|
| `@mahavishnu_workflow` + `WorkflowSpec` (`mahavishnu/distill/decorator.py:46`) | Real, but **zero actual decorator applications** (every grep hit is a docstring or comment) and the spec carries metadata only — `intent`, `schedule`, `work_pool`, `tags`, `repo_filter` — with no steps |
| `examples/workflow_oneiric_examples.yaml` (`workflows:` / `steps:` / `${steps.x}`) | **Nothing loads it** — a dead example |
| `mahavishnu/engines/prefect_schedules.py` | Builds a Prefect schedule dict; creates nothing |

The generation ritual is documented in `docs/cookbook/workflows.md:204`
("How to add a new recipe"): write demo Python, update a CLI comment,
add 4–5 tests, write a cookbook recipe, update `docs/CLI_REFERENCE.md`,
run the gate. **Each "workflow" is hand-written Python plus prose.**

The workflow model's only axis of composition is **repos, not stages**:
`process_single_repo` (`mahavishnu/core/workflow_execution.py:182`) calls
`adapter.execute(task | {"single_repo": repo_path}, [repo_path])` — one
adapter call per repo, gathered in parallel. `execute_workflow_with_fallback`
picks **one** adapter and tries it until one succeeds. Nothing threads
adapter A's output into adapter B.

### 4.2 The duplications

Ten, not eight. The first version of this table named eight; the
multi-agent review (§11) found two more and reversed two of the eight.
Each row names a **winner** — the single place that owns the concept.

| # | Concept | Duplicated in | Winner | Why |
|---|---|---|---|---|
| 1 | **Adapter registry** | **seven** listings: `app.adapters` (`core/app.py:254`), `task_router.AdapterManager.adapters` (`core/task_router.py:127`), `_ENGINE_LOCATIONS` (`engines/__init__.py:104`), `settings.worker_registry.entries`, `AdapterRegistryConfig` (config-only ghost), the **Oneiric entry-point group** `pyproject.toml:140-143` (`[project.entry-points."oneiric.adapters"]` = prefect, agno, worker), and the hardcoded `_import_adapter_class` if/elif chain (`core/bootstrap.py:356-381`) that populates `app.adapters` | `app.adapters` as the single **dispatch** registry | `AdapterManager.register_adapter` is called **only from test modules** — in production that registry is always empty. The other listings have distinct jobs (capability discovery, capability metadata) and are not duplicates of it |
| 2 | **Router** | `core/routing.py:TaskRouter` (chains, live) vs `core/task_router.py:TaskRouter` (registry + stats + `CapabilityRouter`) | **`core/task_router.py` survives**; `core/routing.py`'s chains fold into it | **reversed from the first draft.** `docs/decisions/2026-10-14-decision-adapter-category.md` rule 3 is a hard sequencing rule: the `task_router.py` migration to Oneiric's `AdapterBridge` must complete, and `core/routing.py`'s router is not part of that migration |
| 3 | **Orchestration entry point** | `workflow_execution.execute_workflow_with_fallback` vs `task_router.execute_with_fallback` vs `UnifiedOrchestrator.execute_workflow` | `workflow_execution`, **porting** what `UnifiedOrchestrator` had | `UnifiedOrchestrator` has zero production callers, but it is the only implementation of *N independent tasks each with its own fallback chain*, and the only implementation of **cancellation** — `workflow_execution` has no cancel path at all. Deleting it is an undeclared scope loss |
| 4 | **Worker registry** | legacy `WORKER_REGISTRY` (`workers/registry.py:178`, **43** entries) vs `settings.worker_registry.entries` (`core/config.py:1890`, **16** entries) | **the legacy dict for dispatch**; the settings entries for capability metadata and validation | **reversed from the first draft**, which had it backwards. The YAML is a strict *subset* — 27 types exist only in code, including `shepherd` (the pool's default worker type) and `openhands`. `MahavishnuSettings()` bare does **not** read YAML (`get_settings()` → 16 entries; bare → 0), so the legacy dict is the only unconditionally-populated registry. The two are also **different schemas**: `WorkerEntry` has no `permission_mode`, `category`, `endpoint`, `mcp_server`, or `error_markers`, and has `provides`, which `WorkerConfig` cannot express. `WorkerConfig.env_vars` (`:104`) is read by nobody and is removed in Phase 3 task 4 |
| 5 | **Worker substrate** | `WorkerManager` + `ShellWorker` (one-shot; vocabulary `WorkerStatus`) vs `DurableWorkerManager` + `WorkerLifecycleState` (interactive tmux + settle) vs `SettleState` | decided in Phase 3, as an *execution* vocabulary in `core/status.py` | three vocabularies, not two. `WorkerLifecycleState` has no `TIMEOUT`/`CANCELLED` and legally allows `COMPLETED → READY → RUNNING` — so adopting it unchanged would silently defeat Phase 7's "settled is final" |
| 6 | **Workflow state store** | **two backing stores, five key namespaces** — not four trails. *Store A:* file JSON `data/workflow_state/workflows.json` (`app.workflow_state_manager`, which **is** a `task_router.StateManager` instance, `core/bootstrap.py:620,633`). *Store B:* the **process-local** KV (`core/kv_store.py:87`), holding `workflow-results/{workflow_id}/` (`core/workflow/outcome_writer.py:77`), `workflow/v1/{execution_id}/` (`core/repository_surface.py:72`), `routing/v1/{task_class}/{ts}/` (`core/state_backends/mcp.py:141-145`, written by `core/pools/manager.py:284`), and the approval/webhook/ecosystem namespaces | one store protocol per concern: a `WorkflowStore` for the file store, a per-key `KVBackend` for the substrate; `StateManager` relocates out of `task_router.py` first | **rewritten by round 2.** The first draft called this "four persistence trails" and called one of them "the durable MCP KV". **Both were wrong.** Trails 2 and 4 are the *same* key namespace in the *same* store; trail 3 is the *same process-local dict* — `core/state_backends/mcp.py`'s own docstring says so (*"backed by a process-local thread-safe dict"*; *"All writes are fire-and-forget"*), so it is an HTTP self-call, not a durable store. The trail the inventory **omitted** is the pool lane's own — `routing/v1/`, which Phase 5 touches most. |
| 7 | **Worker wrapper** | `WorkerOrchestratorAdapter` (wraps `WorkerManager`) vs `MahavishnuPool` (wraps the same `WorkerManager`) | the adapter keeps the orchestrator-facing port; the pool keeps its leaf-wrapper rule | `pools/mahavishnu_pool.py:5-12` explicitly warns against inverting the layering ("Do NOT rewrite `execute_task` to call `pool_manager.route_task`"). The fix is a narrow `PoolRouter` port, not the adapter wrapping the pool |
| 8 | **Lifecycle vocabulary** | **14** enum names across **11** modules encode "where is this execution" | one **execution** lifecycle in `core/status.py` — **not** a 14-way superset | `core/status.py` is already the declared home ("Consolidated status enums for Mahavishnu… Issue: MHV-008 - Status Enum Consolidation"). `PoolStatus` (a resource), `PlanStatus` (a document), `WorkerCapabilityState` (a probe), and `SettleState` (a merge run) are **not** execution lifecycles and must stay separate — merging them yields a union where most members are invalid for most subjects |
| 9 | **Adapter/task enums** | `AdapterType` in `core/adapters/base.py:10` (**6** members) vs `AdapterType` in `core/metrics_schema.py:34` (**3**); `TaskType` in `core/metrics_schema.py:42` (**6**) vs `TaskType` in `core/task_router.py:123` (**5**, no `CRITICAL_TASK`) | `core/adapters/base.py:AdapterType` (6 members) for the adapter enum, and `core/metrics_schema.py:TaskType` (6 members) for the task enum — **two different homes, stated separately** | **the most consequential duplication, and the first draft missed it.** `core/routing.py:25`, `core/workflow_execution.py:24` and `core/cost_optimizer.py:31` all import the **3-member** `metrics_schema` enum — so the router literally cannot name `worker`, and the plan's Phase 2 and Phase 4 instructions were `AttributeError`s as written |
| 10 | **`AdapterRegistryConfig`** | `core/config.py:2000-2051` + the `adapter_registry:` YAML block + an untyped `feature_flags:` YAML block | **remove** | a config-only ghost. `HybridAdapterRegistry` was deleted in commit `db06fc87`; the config model outlived its implementation. `settings.adapter_registry` is read by no runtime code, and there is no `core/adapter_registry.py` |
| 11 | **Repository allowlist** | **four** implementations of one concept with **three** different fallbacks, two of them hardcoding a personal path: `core/repository_surface.py:26` `validate_path` (fallback `[cwd, home]`), `core/bootstrap.py:197` `_validate_path` (fallback `[cwd, tmpdir]` — a line-for-line near-duplicate), `core/config.py:3044` `allowed_repo_paths` (default **`["~/Projects"]`**), and `engines/agno_tools/file_tools.py:120` `DEFAULT_ALLOWED_BASE_DIRS` (**`Path("~/Projects")`** + tmp + cwd) | `config.allowed_repo_paths`, with a **non-personal default**; `bootstrap._validate_path` deleted in favour of `repository_surface.validate_path`; agno's list derived from the same field | **new in round 2, and it is security-relevant.** `allowed_repo_paths` is set in **no** settings YAML — not `settings/mahavishnu.yaml`, not the gitignored `settings/local.yaml`. So the engine lane's repository boundary is the hardcoded `["~/Projects"]`: on any other host `validate_path` rejects **every** repository and `execute_workflow_parallel` fails before an adapter runs. Phase 5 task 5 wants to bring the pool lane *inside* this boundary — the boundary must be fixed first, or the pool lane is joined to a placeholder. |
| 12 | **The caller-controlled `task_type`** | one string plays **four** roles: adapter-behaviour selector (`task["type"]`), routing classification (`TaskType`), workflow-id suffix (`core/workflow_execution.py:42`), and Prometheus label (`core/workflow_execution.py:51`) | **split it**: a bounded `routing_type` for routing/labels/ids, and a free-form `operation` for the adapters | **new in round 2.** `trigger_workflow`'s `task_type` is a required, **unvalidated** `str` (`mcp/server_core.py:412`) that reaches a **Prometheus label** and is spliced into the **workflow id** — unbounded metric cardinality from an untrusted input, and an id that can be minted invalid (§4.11). The `TaskType` enum is a *routing* classification (`workflow`/`ai_task`/`rag_query`/…); the adapters branch on `code_sweep`/`quality_check`/`focused_review`/`ingest`/`query` — **zero overlap**. |

**A fourth adapter listing, not a fifth.** `_ENGINE_LOCATIONS`
(`engines/__init__.py:104`) lists the same engines plus `pydantic_ai`.
It feeds the *capability* layer (`mcp/tools/capability_tools.py:117`),
which therefore **advertises `pydantic_ai` while the dispatch layer
cannot run it** — `pydantic_ai` has no branch in
`bootstrap._import_adapter_class` (`core/bootstrap.py:356-381`).
That inconsistency is duplication #9's second half and must be closed
with it.

### 4.3 Three of six adapters are dark

Measured, not asserted:

| adapter | in `app.adapters` | in a routing chain | in router preference orders | named in `trigger_workflow` docs |
|---|---|---|---|---|
| prefect | ✅ | ✅ | ✅ | ✅ |
| agno | ✅ | ✅ | ✅ | ✅ |
| llamaindex | ✅ | ✅ | ✅ | ✅ |
| **worker** | ✅ | ❌ | ❌ | ❌ |
| **hatchet** | ✅ | ❌ | ❌ | ❌ |
| **pydantic_ai** | ❌ | ❌ | ❌ | ❌ |

`worker` is registered by `mahavishnu/core/bootstrap.py:374-377`
(`_import_adapter_class("worker")` → `WorkerOrchestratorAdapter`), gated
on `workers.enabled`, and lands in `app.adapters["worker"]` alongside the
four engines. **The worker adapter already exists and is already
registered.** The predecessor plan priced building it; that was wrong.

`AdapterType.WORKER` appears in **no** chain: `core/routing.py:138`
(`DEFAULT_FALLBACK_CHAINS`) and `core/task_router.py:609`/`:637`
(`TASK_PREFERENCE_ORDERS`, `DEFAULT_PREFERENCE_ORDER`) contain only
prefect, agno, and llamaindex. The router therefore **cannot** select
the worker, and `trigger_workflow`'s docstring advertises only three
adapters.

### 4.4 The payload contract is not uniform

Verified by probe, not by reading:

```
worker adapter reads top-level task keys: ['count', 'prompt', 'task_type', 'timeout', 'worker_type']
trigger_workflow builds task = {"type": task_type, "params": params, "id": ...}
```

**Zero overlap.** Three builders and four expectations coexist:

| Builder | Shape |
|---|---|
| `mcp/server_core.py:477` (`trigger_workflow`) | `{"type", "params", "id"}` |
| `mahavishnu/_main_cli.py:373` and `:638` | `{"task", "id"}` — **wrong key** |
| `core/task_router.py:842` (`execute_with_fallback`) | `{"task_type", "prompt", "repos"}` — it **drops the caller's `params`**, but this is **dead code, not a live `params` loss**. Its only production caller is `core/unified_orchestrator.py:101`, and `UnifiedOrchestrator` has **zero** production callers (only `tests/unit/test_unified_orchestrator.py`). The first draft of this row claimed `agents/mahavishnu_agent.py:283-286` reaches Agno with `params == {}` — **that is wrong**: the agent reaches `execute_workflow_with_fallback` (`core/workflow_execution.py:635`), which passes the **full** task dict, `params` included, to `execute_workflow_parallel` → `process_single_repo` → `adapter.execute(task \| {"single_repo": …})`. `params` survives. The lane is deleted in Phase 3 |
| **`mcp/server_core.py:1554-1562`** (`_dispatch_task_workflow`) | `{"type": "ai_task", "id", "params"}` — **the builder round 1 and round 2 both missed.** It is the only path from a session-buddy task to a running workflow, and the only producer of a value written into another repo's record (`Task.workflow_id`). Its `type` is hard-coded `"ai_task"`, so its id shape does **not** change — but it must still build the envelope |

| Consumer | Reads |
|---|---|
| `core/adapters/worker.py:206-211` | top-level `prompt` / `worker_type` / `count` / `timeout` / `task_type` |
| `engines/llamaindex_adapter_impl.py:1551` | `task["params"]` |
| `engines/agno_adapter_impl.py` | `task["type"]` + `task["params"]` |
| `engines/hatchet_adapter_impl.py:229-233` | top-level `prompt` |

The CLI key bug is live: `_main_cli.py:373` builds
`task = {"task": task_type, "id": ...}` and `:638` builds
`task = {"task": "ai-sweep", "id": ...}`. Because
`initialize_workflow_state` reads `task.get('type', 'default')` and
`execute_workflow_with_fallback` does
`TaskType(task.get("type", "ai_task"))`, both CLI paths mint ids as
`wf_<hex>_default`, route as `ai_task` regardless of the type the
operator asked for, and hand the adapter a dict with no `"type"` key at
all — which Agno reads.

### 4.5 Two more lanes with no workflow identity

- **The pool lane creates no workflow record.**
  `pool_route_execute` → `pool_manager.route_task` →
  `execute_on_pool` → `pool.execute_task` persists a routing-decision
  audit (`pools/manager.py:839`), not a workflow. A terminal-worker
  dispatch therefore has **no workflow id and no span tree** — not a
  different one, none.

- **Workflow outcomes are process-local.**
  `record_workflow_outcome` (`core/workflow/outcome_writer.py:54`)
  writes to `ProcessLocalKV` (`core/kv_store.py`), explicitly
  process-local. "Durable orchestration" is currently aspirational.

- **The workflow state store is not a store.** `StateManager._persist`
  (`core/task_router.py:217`) rewrites the **entire** JSON file on every
  mutation, **unlocked** and **non-atomically**, under a
  **CWD-relative** path (`:189`). Measured on this host:
  `data/workflow_state/workflows.json` is **5.2 MB** holding **469**
  records, of which **77 are stuck in `running`** — 75 of them more than
  an hour old. A server started from a different working directory
  writes a *different* file.

  **Two corrections round 2 made to this bullet.** First, *"no recovery"*
  was wrong: a reaper exists — `_check_stuck_workflows`
  (`core/resilience.py:969`) marks running workflows stale by >1 h as
  failed, and is reachable today through the `heal_workflows` MCP tool
  (`mcp/server_core.py:1120-1128`). What never runs is its **scheduler**:
  `ResiliencePatterns.start_monitoring_service`
  (`core/resilience.py:1057`) has **zero callers**. So the 77 are
  *unreaped*, not unreapable — and if anyone calls `heal_workflows` today
  it performs up to 75 sequential `update()` calls, each a full 5.2 MB
  rewrite: **~390 MB of writes**.

  Second, the real data-loss vector is **two concurrent _processes_, not
  two concurrent workflows**. The running MCP server and any CLI that
  constructs a `MahavishnuApp()` (`_main_cli.py:362` → `core/app.py:296`
  → `core/bootstrap.py:633`) each hold their own 5.2 MB snapshot and
  rewrite the whole file, dropping each other's records. Phase 1 makes
  the CLI a first-class workflow producer (it fixes the `{"task": …}` key
  bug so CLI sweeps mint correct ids *and write records*), so **this plan
  increases that exposure**.

### 4.14 Requirements index

The requirements are declared in the **frontmatter**, which is what
`scripts/audit_requirements.py` reads (`extract_declarations`,
`:95-121`). The audit drops a plan whose every requirement is
unreferenced (`_filter_dead_plans`, `:208-243`), so this plan is
invisible to the gate until Phase 1 lands its first marker — a known
transient, not a defect. This section is the human-readable index.

**The frontmatter declares only the requirements whose phase has landed a
marker** — the one requirement this plan is delivering at a time, added in
the same change that lands its marker. The audit keeps a plan that has
*both* live and dead requirements (`:222-225`), so a plan that declares
all fourteen up front orphans thirteen the moment the first marker lands,
and `main()` returns 1. The table below is therefore the authoritative
map of every requirement and the phase that delivers it; the frontmatter
is the gate's view of the same thing, narrowed to what has landed.
**Cost (REQ-C13) is not declared at all**: it is
deferred (§3 non-goal 8), so it has no marker and must not appear in
the frontmatter, where it would be an orphan from the moment Phase 1
lands.

| ID | Title | Delivered by |
|---|---|---|
| REQ-C01 | Every registered adapter is selectable and documented | Phase 2 |
| REQ-C02 | One typed task envelope reaches every adapter | Phase 1 |
| REQ-C03 | One dispatch registry, one router, one workflow state store | Phase 3 |
| REQ-C04 | One execution envelope with explicit terminal state and exit code | Phase 4 |
| REQ-C05 | The control plane creates the span | Phase 4 |
| REQ-C06 | A pool dispatch carries a workflow id in the same span tree | Phase 5 |
| REQ-C07 | An engine leg and a worker leg compose in one execution | Phase 6 |
| REQ-C08 | A settled dispatch's terminal state is final | Phase 7 |
| REQ-C09 | A dispatch waits for an explicit readiness signal | Phase 7 |
| REQ-C10 | The prompt the CLI read is verified (delivery fidelity) | Phase 7 |
| REQ-C11 | Every demo routes through the workflow lane | Phase 8 |
| REQ-C12 | The demo inventory matches the shipped demo set | Phase 8 |
| REQ-C14 | The openhands worker speaks the current OpenHands SDK API | Phase 1 |
| REQ-C15 | Every workflow demo has a cookbook recipe, and vice versa | Phase 8 |

*(Cost rollup — "a dispatch's cost is recorded and can be rolled up
across legs" — remains a deferral under §3 non-goal 8. It is recorded
here as prose so it is not lost, and it is **not** a declared
requirement, because a declared requirement with no marker is an
orphan.)*

*(Two more requirements are deferred the same way, and are **not**
declared. **REQ-C16** — "cross-component projection evidence uses the
canonical EventEnvelope mapping" — is ADR 020's Gate A, the typed
`memory-projection/1.0.0` profile in mcp-common, and it is not built.
**REQ-C17** — "the Mahavishnu workflow/session projection ledger is
idempotent and replayable" — is ADR 020's Gate B, and no ledger exists.
Both are recorded here as prose so they are not lost, and neither is a
declared requirement, because a declared requirement with no marker is an
orphan. Each is redeclared in the same change that lands its marker, per
§4.10.)*

### 4.6 Nothing is costed

The predecessor plan asserted that the engine leg is costed and the
worker leg is not. **Both are uncosted.**

- `ADAPTER_COSTS` (`core/cost_optimizer.py:43`) holds prefect, agno, and
  llamaindex — but nothing consults it during a workflow run.
- `enable_cost_tracking` is a **dead parameter**: accepted at
  `core/app.py:1251` and `core/workflow_execution.py:641`, referenced in
  neither body.
- `CostOptimizer` has exactly **one** consumer in the repository —
  `tests/integration/test_metrics_integration.py`.
  `get_cost_optimizer()` and `initialize_cost_optimizer()` have zero
  production call sites.
- `PoolMetrics` (`pools/base.py:65`) carries `tasks_completed`,
  `tasks_failed`, `avg_task_duration`, `memory_usage_mb` — and no cost.

So "unified cost rollup" is **not** a worker-versus-engine gap. It is a
pre-existing hole that no substrate fills. The prior-art research (§4.8)
found that **no** framework in the surveyed set has a cost model for
non-LLM substrates either: the only cost rollups that exist anywhere are
computed from LLM tokens. A CLI worker's real cost — tmux session time,
container seconds — has no home in any prior art. Mahavishnu has to
invent it.

### 4.7 Two verified defects

Both independent of any architectural decision, both worth fixing early:

1. **`mahavishnu/workers/openhands.py` targets the deleted OpenHands V0
   API.** It POSTs `{"task": task}` to `/api/conversations`, reads
   `resp.json()["conversation_id"]` (the removed historical workers/openhands.py:45), connects
   to `/ws?conversation_id={conv_id}` (`:61`), and checks
   `event.get("type") in ("FINISHED", "ERROR")` (`:68`, `:127`). The
   current SDK wants `StartConversationRequest` with an
   `initial_message`, a WebSocket at `/sockets/events/{conversation_id}`,
   events discriminated by a `kind` field, and terminal status
   `finished | error | stuck`. **This code cannot work against the
   current SDK.**
2. **The CLI task-key bug** in §4.4.

### 4.8 What prior art says to converge on

Researched 2026-11-01 against Pydantic AI, OpenAI Agents SDK, LangGraph,
Temporal, Airflow, Dagster, CrewAI, AutoGen, Semantic Kernel, Claude
Code's background-worker daemon and Agent SDK, OpenHands, A2A, MCP, ACP,
and Sortie.

**The load-bearing finding:** every LLM framework surveyed unifies the
**model/provider** layer, not the **execution-substrate** layer. In
Pydantic AI, OpenAI Agents SDK, CrewAI, LangGraph, and Semantic Kernel, a
CLI worker is a *tool the model calls* — subordinate, model-triggered,
model-shaped. Mahavishnu's instinct — worker as a peer adapter — is the
*unusual* position. The proven pattern for it lives in durable workflow
engines: **Temporal's Activity + Task Queue split** (a uniform step
contract, plus a substrate-oblivious dispatch where the worker dials the
service), and **Airflow's `BaseOperator` + pluggable `Executor`**.

**The minimal worker contract that four independent implementations agree
on** (Claude Code's `--bg` record, ACP, A2A, MCP tasks, OpenHands,
Sortie):

1. **Two ids** — a short handle plus a durable session UUID, minted by
   the dispatcher and echoed in every reply. This is what makes results
   attributable across a process boundary.
2. **An explicit terminal-state enum**, never inferred from liveness.
   *Cancelled* is distinct from *failed*; *input-required* is distinct
   from both.
3. **Liveness and blocked-reason as a separate axis** from terminal
   state. A worker blocked on a human is not "running" and not "failed" —
   Claude Code splits `state` (working/blocked/done/failed/stopped) from
   `status` (busy/waiting/idle) and adds `waitingFor`; Prefect splits
   the same way with `PAUSED`/`CANCELLING`.
4. **A schema-validated machine-readable result.** The recurring rule:
   *a success subtype with a missing structured payload is a failure.*
5. **An event channel**, so progress is observed rather than polled.
6. **Version negotiation**, because substrates drift.

**Two contracts worth copying verbatim.** Pydantic AI's
`CommandResult(exit_code, stdout, stderr)` and AutoGen's
`CodeResult(exit_code, output)` both encode *"a non-zero exit is a
normal result, not an exception."* That is exactly the rule mahavishnu's
exit-code protocol already follows, independently validated.

**A free win on the worker path.** The Claude Agent SDK's result message
carries `is_error`, `subtype`, `structured_output`, `total_cost_usd`,
`session_id`, `usage`, and `duration_ms`. The `terminal-claude` worker
currently scrapes `{"type":"result"}` off stdout and **discards all of
it** — including the cost figure. The predecessor plan wanted to invent
a result-envelope parser; the SDK already returns one.

**The wire protocol already exists: ACP** (Agent Client Protocol) — 50+
implementers, with third-party CLI adapters for `claude`, `codex`,
`gemini-cli`, `opencode`, and `qwen-code`, implemented by both Sortie and
OpenHands' `ACPAgent`.

**The gap that is ours to fill:** the common interface must **own** span
creation and cost. OpenAI's Agents SDK ships its own `TracingProcessor`,
not OpenTelemetry, so bridging it into a span tree is work to be done,
not inherited. No framework provides a per-step retry contract either —
the Agents SDK retries per *model request*, and `max_turns` is a turn
cap, not a retry. Mahavishnu already owns step-level retry
(`core/resilience.py`: `RetryPolicy`, `retry_async`), a circuit breaker
(`app.circuit_breaker.call`), and OTel spans
(`app.observability.start_workflow_trace`) — **it just does not unify
them across substrates.**

### 4.9 The demos: what is stale

The demos are the product's only user-facing surface, and they have
drifted from the code:

| Demo | Current behaviour | Problem |
|---|---|---|
| `prefect` | uses Prefect's raw client — `get_client`, `run_deployment`, `flow_func.afrom_source(...).adeploy(...)` | **never exercises `PrefectAdapter.execute`** — `grep -n "PrefectAdapter" cli/demo_cli.py` returns zero hits |
| `agno`, `llamaindex`, `pydantic_ai`, `hatchet` | call `adapter.execute(...)` directly | bypass the workflow lane: no workflow id, no span tree, no state, no QC |
| `workflow-pool-worker-terminal` | docstring advertises "Prefect → pool → worker → terminal" | its implementation is three stages with **no Prefect leg** (REQ-010 in the predecessor plan) |
| `workflow-pi-then-local` | a real two-stage composition — stage one's output is folded into stage two's prompt (`cli/demo_cli.py:4098-4108`) | the pattern is **proven** but lives as demo-local code; it is the reference implementation for Phase 6 |
| `workflow-adapter-swap` | swaps the **terminal** adapter (mock ↔ tmux) | the name collides conceptually with an *engine*-adapter swap, which is what consolidation makes possible |
| `workflow-multi-pool-handoff`, `workflow-pi-cascade` | pool lane | no workflow identity (Phase 5) |
| `pool-*` (5 demos) | pool lane | no workflow identity (Phase 5) |
| `demo_all` | sweeps the fast set | the inventory changes as demos are added |

The inventory that must move with them: `_main_cli.py:1471-1480`
(the `DEMO SUB-COMMANDS` block, currently "16 live implementations … +
1 stub"), the stub tally in `cli/demo_cli.py`,
`docs/cookbook/workflows.md` (recipes 1 and 2), the
`### Workflow demos` block at `docs/CLI_REFERENCE.md:110`, and the
wireup invariant tests in `tests/unit/cli/test_cli_wireup_invariants.py`.

### 4.10 Marker placement

`scripts/audit_requirements.py` reads requirement declarations from plan
**frontmatter** (`requirements:`) and references from code via
`# req: REQ-NNN`, `Implements: REQ-NNN`, or
`@pytest.mark.req([...])`. A plan whose every requirement is unreferenced
is dropped from the audit as dead (`_filter_dead_plans`), so this plan
is invisible to the audit until Phase 1 lands its first marker.

**The orphan trap this creates — read before implementing.** The audit's
own docstring (`scripts/audit_requirements.py:222-225`) says it plainly:

> *"Plans that have BOTH live and dead REQs are NOT filtered — the live
> REQs deserve audit visibility and the dead REQs are real drift that
> the operator should surface."*

So this plan passes the audit today **only because every one of its
requirements is unimplemented**. The moment **one** requirement gets a
literal marker, `_filter_dead_plans` keeps the whole plan and the other
fourteen become orphans, and `main()` returns 1. **Every requirement
declared in the frontmatter must acquire its literal marker in the same
change that first references it** — not in a later phase, and not
"eventually". A requirement that will never have a marker must not be
declared; it belongs in §4.14 as a deferral.

The audit scans **`.py` files only** (`_collect_source_paths`, `:189-199`),
so a markdown location is invisible to the gate. The cookbook path below
is a **human index, not a gate marker**.

Requirement ids are **global** across the repository. `REQ-001` through
`REQ-008` are already claimed by production code for other plans
(queueing, health, pool routing), and `REQ-201`–`REQ-210` are taken.
This plan therefore uses a **plan-scoped `REQ-C0n` namespace**, following
the precedent of `REQ-M01` in `docs/plans/.archive/2026-10-27-otel-metrics-service.md`.

Marker placement — every path listed is a **`.py` file that survives the
plan**, because a marker in a deleted file is an orphan by construction:

- REQ-C01 → `mahavishnu/core/task_router.py`, `mahavishnu/mcp/server_core.py`
  (**not** `core/routing.py` — Phase 3 task 2 deletes it, which would
  strip the marker and orphan the requirement)
- REQ-C02 → `mahavishnu/core/workflow_execution.py`, `mahavishnu/mcp/server_core.py`, `mahavishnu/_main_cli.py`
- REQ-C03 → `mahavishnu/core/workflow_execution.py`, `mahavishnu/core/bootstrap.py`
- REQ-C04 → `mahavishnu/core/adapters/base.py`
- REQ-C05 → `mahavishnu/core/observability.py`
- REQ-C06 → `mahavishnu/pools/manager.py`
- REQ-C07 → `mahavishnu/cli/demo_cli.py`
- REQ-C08/009/010 → `mahavishnu/pools/mahavishnu_pool.py`, `mahavishnu/workers/shell_backend.py`
- REQ-C11/012 → `mahavishnu/cli/demo_cli.py`, `mahavishnu/_main_cli.py`
  (+ `docs/cookbook/workflows.md` as a **human index only** — the audit
  does not scan markdown)
- REQ-C14 → `mahavishnu/workers/openhands.py`
- REQ-C15 → `tests/unit/cli/test_cookbook_parity.py`

### 4.11 The envelope is a trust boundary

**Round 2 revised this section twice.** The first draft's prescription —
constrain `task["type"]` to the `TaskType` enum — was itself a defect:
it would have rejected the task types the fleet actually uses (§4.2
row 12). The corrected boundary separates **four** things the plan's
first draft conflated into one string.

The task envelope is where caller input becomes control input. Three
independent review lenses converged on this, and the evidence is
concrete: `core/adapters/worker.py:206-211` reads **top-level**
`worker_type`, `count`, `prompt`, `timeout` and `task_type`, and
`core/workflow_execution.py:203` hands the task dict to the adapter
unchanged. Today the caller **cannot** reach those keys, because
`trigger_workflow` nests the caller's dict under `params`
(`mcp/server_core.py:477-481`) and the worker reads the top level —
the "zero overlap" of §4.4. Today the worker adapter is also
unroutable. **Phase 1 and Phase 2 remove both barriers**, and together
they hand any `trigger_workflow` caller three selectors at once.

| Control | Unbounded today | Becomes |
|---|---|---|
| `worker_type` | `resolve_worker_type` (`workers/registry.py:399`) returns it unchanged; `_create_worker` (`workers/manager.py:483`) rejects *unknown* names, so **every registered type is selectable** — including interactive shells, database clients with credential-shaped command templates (`registry.py:410-425`), and historically `terminal-qwen` (retired 2026-12-15) | an **allowlist of current one-shot agent CLIs only** — `terminal-pax` (forward) and transitional `terminal-claude`; `terminal-qwen` and `terminal-codex` are retired and rejected |
| `count` | `worker.py:217` checks only `count < 1`; the repo's own precedent at `mcp/tools/worker_tools.py:67` bounds it to **1..50** | `Field(ge=1, le=50)` |
| `timeout` | `_resolve_timeout` (`shell_backend.py:188`) — `float("inf") > 0` passes | `Field(gt=0, le=cap)`, finite `float` |
| `type` | `TaskType(task.get("type", "ai_task"))` is an **unguarded enum cast** (`workflow_execution.py:644`) that raises a bare `ValueError`; the string also lands in a Prometheus label (`workflow_execution.py:48-52`) and a workflow id (`:42`) | **split into two fields** — see below |
| `task_type` (as a *Prometheus label*) | `mahavishnu_workflows_total.labels(task_type=task.get("type", "unknown"))` (`workflow_execution.py:51`) — the caller-supplied string lands **directly in a metric label**, with **no bound on cardinality**. Every distinct value a caller passes creates a permanent new time series | the label carries the **bounded** `routing_type` only. The free-form operation never reaches a metric label. **The sink count is nine, not three** — the same string reaches `workflow_execution.py:50`, `:57`, `:384`, `:389`, `:394` and `:470` (three Prometheus families), an OTel counter at `:269`, and OTel span/metadata attributes at `:278` and `:415` |
| `task_type` (as an *analytics attribute*) | `core/workflow_execution.py:54-59` → `core/opensearch_integration.py:402-421` forwards it into `log_event(attributes={"workflow_id": …, "adapter": …, "task_type": task_type})` — a **persistent analytics document**, not a metric. The plan never mentioned opensearch | the bounded `routing_type` reaches the analytics sink too; the free-form operation is either not recorded there or is length-capped |
| `task_type` (as a *metric attribute*, worse) | `core/observability.py:469-476` records the workflow-duration histogram with `attributes={"workflow.id": workflow_id, …}` — and `workflow_id` is `wf_{uuid8}_{type}`, **unique per execution**. One metric series **per workflow execution, forever**, multiplied by the bucket count in the backend. This is *strictly worse* than the `task_type` label and the plan does not mention it | `workflow.id` is **dropped from the histogram** and kept on the span (optionally as an exemplar). An id-bearing metric belongs on a log channel |
| `task_type` (as a *workflow id*) | the same string is spliced into the id: `workflow_id = f"wf_{uuid.uuid4().hex[:8]}_{task.get('type','default')}"` (`workflow_execution.py:42`). `trigger_workflow`'s `task_type` is a required, **unvalidated** `str` (`mcp/server_core.py:412`), so a caller can mint an id containing `/` or a dot-segment. The **write** path does not validate it (`core/workflow/outcome_writer.py:77`); only the **read** path does (`mcp/tools/workflow_tools.py:36-38`). So the outcome is written and **permanently unreadable** — a silent loss, and a `..` segment in a key path that is inert today only because the backing store is a flat `dict` | the id suffix comes from the **bounded** `routing_type`; and the outcome writer **validates the id before writing it** (`validate_workflow_id`), so write and read agree |
| `task["id"]` (the *second* carrier) | the caller's free-form string is **also** in `task["id"]` — `f"{task_type}_{adapter}_{len(target_repos)}_repos"` (`mcp/server_core.py:480`) — and `task["id"]` reaches a **Prefect flow-run name** (`engines/prefect_adapter_impl.py:891`), the **Prefect flow-parameters document** (`:890`, `parameters={"repos": repos, "task_spec": task}` — the whole task dict, persisted in Prefect's DB), **two workflow-id derivations** (`core/dlq_integration.py:298`, `core/resilience.py:1041`), the `workflow/v1/{execution_id}` store key (`workflow_execution.py:650` → `core/repository_surface.py:72`), and the **event bus** (`core/task_notifications.py:310,337,387,412,440,466` → the canonical envelope at `:268-280`). The plan's first draft of §4.11 enumerated only two sinks | `TaskEnvelope.id` is **server-derived and pattern-constrained** (`^[A-Za-z0-9._-]{1,128}$` — the same pattern the read path already enforces) and carries **no** caller-controlled fragment. The Prefect path is **live**; the DLQ and resilience paths are latent (no production caller today) but their `task.get("id", …)` fallbacks must go — a caller-shaped `task["id"]` is never a workflow id |
| `params` (the free-form bag) | `params` is `dict[str, Any]` (`mcp/server_core.py:413`) and reaches the adapters **unchanged**. Adapters read eleven live keys from it — `query`, `index_id`, `top_k`, `file_types`, `exclude_patterns`, `id` (llamaindex); `focus`, `standards`, `target` (agno) — plus `scope` (the tool's own docstring) and `param1` (the repo's own test) | `TaskParams` keeps `extra="allow"` and a passthrough map, so **nothing is dropped**; and it is handed to the adapters as a **plain `dict`**, because agno and llamaindex call `.get()` on it |
| `params` (as an *adapter control*) | three of the keys the adapters read at the **top level** are **controls**, not parameters: `workflow_name` (`engines/hatchet_adapter_impl.py:232` → the Hatchet dispatch target at `:246-249`, `:260-263`), `tools` (`adapters/ai/pydantic_ai_adapter.py:975` → `:976-979` — **which MCP servers the agent carries**), and `system_prompt` (`:973` → `:989` — **the agent's instruction override**). `output_type` (`:974` → `:990`) is adapter-owned. **Today the caller cannot reach them** — the caller's dict is nested under `params` while the adapters read the top level. Phase 1's projection ("hands each adapter the shape it reads") would **expose** them, because `extra="allow"` plus "nothing is dropped" delivers them | an explicit **deny-list** on the projection: `output_type`, `system_prompt`, `tools` and `workflow_name` are **never** sourced from `params`. `workflow_name` is server-derived from the adapter's registry entry; `tools` and `system_prompt` are operator/registry-owned |
| `target` (a *path*) | `engines/agno_adapter_impl.py:2039-2043` joins a **relative** `target` to the repo, but an **absolute** `target` is used **verbatim** — the containment is skipped and the agent is instructed to read an arbitrary absolute path. Its only backstop is agno's file-tool allowlist, whose base list is the hardcoded `Path("~/Projects")` (§4.2 row 11) | `target` is validated at the envelope boundary: repo-relative only, no `..` segment, rejected outright if it resolves outside the validated repo |
| `count` (its *default*) | `worker.py:207` — `count = task.get("count", len(repos))`: one worker **per repo**. The plan's first draft defaulted it to **1**, silently changing a worker dispatch over N repos into a single worker | the default is preserved as `len(repos)`, resolved at **projection** time (the envelope *does* know the scope — `TaskControlParams.repos` is a control field, server-owned, because the scope is what the server computed and validated). **`count` is omitted from the projected dict when it is `None`**, because `dict.get` returns the stored value when the key is *present* and a projected `None` raises `TypeError` at `worker.py:217`. The **effective** count is capped at dispatch (`min(count or len(repos), len(repos), 50)`), and `count` is `1` when `repos` is empty |

There is no command injection from an arbitrary `worker_type` — an
unregistered name fails loudly before a command is built. The exposure
is *which registered substrate*, *which permission mode*, *how many*,
and *which named adapter control*. The envelope therefore must be a
**Pydantic model with separated namespaces**: `TaskEnvelope( routing_type: TaskType, id: str, params: TaskParams, control: TaskControlParams)`, where `routing_type`, `id` and the control fields
are **not** members of `TaskParams`, so caller data cannot shadow a
control field.

**The allowlist is a *substrate* allowlist; the permission mode is a
separate control on top of it.** `terminal-qwen` and `terminal-codex` are
retired (2026-12-15 row review); the forward one-shot CLI is `terminal-pax`
(opt-in today, default after the merge-review pilot agrees) with
`terminal-claude` transitional. Pax's permission vocabulary is
`{full, auto, read-only}` and it has no `--permission-mode` flag, while
transitional `terminal-claude` uses `acceptEdits`; the caller must not
inherit a permissive registry default. So the envelope's worker dispatch
carries an **explicit, server-derived** permission mode per allowlisted
type, drawn from a server-side default table that is **never** `yolo`,
overridable only by operator settings (`workers.permission_modes`), and
mapped to the selected worker's own supported launch contract — never via
a flag that worker does not accept. The effective mode is recorded on the
Phase 4 envelope. `danger-full-access` and `bypassPermissions` stay out
of the allowlists — that exclusion is already fail-closed and tested
(`tests/unit/workers/test_shell_command_safety.py`).

**The corrected split.** One string today plays four roles: the
adapter-behaviour selector (`task["type"]`), the routing classification
(`TaskType`), the workflow-id suffix, and the Prometheus label. Round 2
found that the plan's first draft tried to constrain *the wrong one*:
`TaskType` is a **routing** classification (`workflow`, `ai_task`,
`rag_query`, `batch_task`, `critical_task`, `interactive_task`) while the
adapters branch on `code_sweep`, `quality_check`, `focused_review`,
`ingest`, `query` and `ingest_and_query` — **zero overlap**. Three
lenses found this independently, and it would have broken `llamaindex`'s
query path, `agno`'s task-type selection, `prefect`'s `quality_check`
operation, the shipped `mahavishnu workflow quality-check` CLI command,
the `jot_dispatch` lane, and two live tests.

The envelope therefore carries **two** task-type fields:

- **`routing_type: TaskType`** — enum-constrained and bounded. It is the
  router's key, the workflow-id suffix, and the metric label. It is
  *server-derived*, never caller-supplied.
- **`operation: str`** — free-form, length-capped. It is the adapter's
  behaviour selector and lands in `task["type"]` for agno, llamaindex,
  prefect and hatchet. It **never** reaches a metric label and **never**
  enters a workflow id.

`trigger_workflow`'s public `task_type` argument keeps its current
free-form meaning (the operation), but **the request contract does
change** — and the shipped bump is **2.0.0 (MAJOR)**, not the "MINOR"
this paragraph originally argued for. The narrowing is the params
allowlist, the 100-character `task_type` cap, the repo-relative
`target` rule and the adapter's own task-type vocabulary: a request
that used to succeed can now fail. Keeping `task_type` free-form was
necessary but not sufficient — the allowlist it sits beside is what
makes the whole change breaking. Implementing the first draft's sketch
literally would have been a MAJOR change as well, and a breaking one.

The same discipline applies to the composition (Phase 6): stage-one
output is **untrusted data**. The reference implementation already
treats it that way — `cli/demo_cli.py:4098-4108` wraps it in
`shlex.quote` and an allowlisted command, with a comment saying so. A
composition that folds an engine leg's output into a worker leg's
prompt must preserve that discipline: delimited and labelled as quoted
content, size-capped, never concatenated into a command, and the
second leg runs with a reduced permission mode unless the operator
opts in.

And the prompt-integrity check (Phase 7) is a **delivery-fidelity**
control, not a security one: the digest is computed by the launcher,
compared by the worker, and reported through the same pane the
supervised CLI writes to. It catches truncation, partial writes, and
wrong-file mix-ups. It does **not** catch a malicious caller. The
requirement is renamed accordingly and the threat model is stated, so
nobody reads it as an authenticity guarantee.

### 4.12 Cross-plan integration

Seventeen other plans are live. Three of them collide with this plan;
the rest do not. The collision audit is a **prerequisite** — Phase 1
cannot be written correctly without knowing who owns what.

(Round 1 counted nineteen; the plan's own supersession of two
predecessors is what changed the number. The count is a moving target
by construction, so it is stated with its date.)

#### 4.12.1 `2026-10-14-decision-adapter-category.md` — hard collision

**This is the most important integration constraint in the plan.**

`docs/decisions/2026-10-14-decision-adapter-category.md` rule 3 is a
**hard sequencing rule**:

> *"Mahavishnu cannot consume the new category until the
> HybridAdapterRegistry migration in `task_router.py` is complete. The
> decision adapters exist in the substrate; they are unreachable from
> Mahavishnu's routing layer until the 5 references in
> `task_router.py:394, 403, 430, 493, 591` are ported to Oneiric's
> `AdapterBridge.use(...)`."*

That plan's Task 2 (`docs/plans/.archive/2026-10-14-decision-adapter-category.md:576`)
owns exactly the `core/task_router.py` surface my Phase 3 wanted to
delete, on branch `feat/task-router-adapter-bridge`.

**Consequences for this plan:**

1. **§4.2 row 2's winner is reversed.** `core/task_router.py`'s router
   survives and becomes the Oneiric-bridged router; `core/routing.py`'s
   `TaskRouter` — the fallback-chain builder — folds **into** it. The
   first draft of this plan had it backwards.
2. **`AdapterRegistryConfig` (§4.2 row 10) is not a ghost to invent a
   disposition for — it is the leftover of a migration another plan is
   finishing.** `HybridAdapterRegistry` was deleted in commit `db06fc87`;
   the config model outlived its implementation. That plan's Task 2
   closes the *code* side; the *config* side (the YAML block, the
   untyped `feature_flags:` block) is this plan's to remove.
3. **`pool_route_execute` is shared.** The decision plan's Phase 1 makes
   it route live through the decision category, **gated on a 7-day
   disagreement test** against a hand-coded baseline. This plan's Phase
   5 adds a `workflow_id` to its response. Those are compatible — but
   this plan must not touch the tool's *routing semantics*, and must not
   schedule Phase 5 before the decision plan's gated Phase 1 has
   settled, or the disagreement test measures a moving target.

#### 4.12.2 `2026-10-03-eval-adapter-phase1.md` — low collision, shared seams

The eval plan adds an `EvalPool` extending `BasePool`, an `EvalStorage`,
a `ScoreModelBackend`, and registers its adapter as a Oneiric entry
point. Measured overlap with this plan's surfaces:

| Surface | Overlap |
|---|---|
| `core/app.py`, `core/bootstrap.py`, `app.adapters`, `adapters/base.py`, `AdapterType` | **none** |
| `core/task_router.py`, `core/routing.py`, `core/workflow_execution.py`, `engines/__init__.py` | **none** |
| `pools/base.py` / `BasePool` | shared — the eval plan adds a pool type; this plan does not modify `pools/base.py` (the predecessor plan's `DispatchState` proposal is withdrawn, §4.2 row 5) |
| `core/config.py` | shared — the eval plan adds a nested `eval` settings field; this plan's Phase 2 adds `adapters.pydantic_ai_enabled` and Phase 3 touches the worker-registry schema. Different fields; no conflict |
| `mahavishnu/pools/manager.py` (`:429` — *Modify: `spawn_pool`*) | **shared, and missed by round 1** — this is Phase 5's file |
| `mahavishnu/mcp/bootstrap.py` (`:425-426`, `:491` — `_register_eval_tools` + a health-feed block) | **shared, and missed by round 1** — this is Phase 5's registration path |
| `mahavishnu/core/observability.py` (`:406` — `@observe(span_name="eval.run_suite")`) | **shared, and missed by round 1** — this is Phase 4's file |
| Oneiric entry-point registration | shared *mechanism* — the eval plan, the decision plan, and this plan's capability layer all register through it. **One registry, one owner** (§4.2 row 1) |

**Verdict: largely orthogonal.** The eval plan can proceed in parallel;
the shared seams are `BasePool` and the Oneiric entry-point surface,
and neither requires either plan to wait for the other.

#### 4.12.3 Landed work that constrains the ordering

Two live plans **edit files this plan edits** and must land first:

| Plan | Touches | Constraint |
|---|---|---|
| `2026-10-29-agno-failover-and-gateway-repairs` | `core/config.py` | lands before consolidation's `core/config.py` work (Phase 2's `pydantic_ai_enabled`, Phase 3's `AdapterRegistryConfig` removal) |
| `2026-10-27-otel-metrics-service` (Phase 3) | `core/observability.py`, `core/config.py` | lands immediately before consolidation Phase 4 — same file, disjoint symbols, but a rebase otherwise |

> **2026-11-29 — the Bifrost predecessor is gone from this list.** The list
> used to carry a third row, `2026-10-29-bifrost-bodai-cache-wiring`
> (Phase 5), constrained to land before consolidation's
> `workers/registry.py` and `pools/manager.py` work. That Phase 5 is
> cancelled with the gateway, and the plan it names is `status: complete`,
> `role: superseded`. The constraint pointed at work that will never land,
> so the row is removed rather than marked satisfied. The header note
> above already declared this wording void.

Five plans have **already shipped** — all five now read `status: complete`,
so the "frontmatter still says active" drift this paragraph used to report
is closed:
`mcp-substrate-rewire`, `substrate-calltime-rewire`,
`bifrost-cache-eviction-and-threshold`, `bifrost-cli-consolidation`,
`bodai-producer-span-reporting`. The last of those is the satisfied
prerequisite for REQ-C05 — spans must actually leave the process before
mahavishnu can own the span tree.

#### 4.12.4 The rest

The remaining live plans — the MCP and
substrate rewires, the otel-metrics service, producer span reporting,
the oneiric resolver plans, the task-workflow backlink, the Agno
failover repairs, ruff/BLE001 cleanup, the zsh modernization — do not
touch this plan's surfaces. (The bifrost cache/CLI work this list used
to name is retired with the gateway; it is no longer live.) Two need a
note:

- **`2026-10-30-task-workflow-backlink.md`** binds tasks to workflows.
  **Round 1's sequencing rule for it was unfounded.** The plan is
  **already implemented** — its §8 "Implementation status (2026-10-30)"
  records Phase 1 **DONE**, Phase 2 **DONE**, Phase 3 **DONE**, Phase 4
  **PARTIAL** — and its *own* Phase 2 already moved step 2 off
  `pool_route_execute` and onto `dispatch_workflow_async`
  (`core/workflow_execution.py:574-632`), which returns a
  `workflow_id`. Its remaining blocker is an **operator publish step**
  (publish session-buddy, re-sync mahavishnu's venv), not this plan.
  It binds through a dedicated typed channel (`tasks_link_workflow`),
  not through the workflow task envelope, and its §3 Non-Goal 4
  explicitly excludes *"Changing the pool router's contract or
  `pool_route_execute`."* **No sequencing constraint.**
- **`2026-10-27-bodai-producer-span-reporting.md`** and
  **`2026-10-27-otel-metrics-service.md`** own spans and metrics. Phase
  4 makes mahavishnu the creator of the *workflow* span; those plans
  own the *producer* spans. Phase 4 must not re-home spans those plans
  own.

### 4.13 The state-ownership rule

This is an **invariant**, not a phase task. It was stated inside Phase
6 in the first draft, which was wrong: it is a prerequisite for Phase
3's lifecycle merge and Phase 7's settle-finality, both of which come
earlier.

> **The engine owns *when* a stage is dispatched. The worker owns *how*
> it settles and reports.** One transition, one owner. Two owners of one
> transition is how "a stale poll can assert a completed" happens —
> which is the exact bug Phase 7 exists to close.

A second rule falls out of it, and the review made it explicit:

> **The router selects *within* a stage; it never selects *across*
> stages.** A stage names its adapter. The router's fallback chain is a
> property of the stage, not of the composition.

Naming that rule dissolves most of the ambiguity in the composition
design, and it is the single sentence that makes the peer-adapter
assumption safe.

### 4.15 The composition executor already exists

**Round 2's largest historical finding.** Phase 6 of the first draft
said the sequence executor *"is the piece that does not exist"* and
*"mahavishnu does not need its own DAG engine."* **Both are false.**
The repo **shipped** a DAG composition executor:

| Module | What it does |
|---|---|
| `mahavishnu/core/conductor.py` (317 lines) | `plan()` (`:109`) builds an `ExecutionDAG` with `DAGEdge`s; `emit_node()` (`:165`) dispatches a node to its engine; `_dispatch_dag_waves()` (`:205`) does level-by-level wave dispatch across edges with `asyncio.gather`; `emit_flow()` (`:260`) compiles the DAG into a Prefect flow using `task.submit(..., wait_for=[upstream_future])` — **dependency-ordered data flow across adapters** |
| `mahavishnu/core/capabilities.py` | `CapabilityEnvelope` (`:153`), `DAGNode`, `DAGEdge`, `ExecutionDAG` |
| `mahavishnu/core/conductor_types.py` | `NodeSpec`, `NodeHandle` |
| `mahavishnu/engines/emit_node_dispatch.py` | five per-engine dispatchers |
| `tests/integration/conductor/` | end-to-end DAG tests |

Two shipped plans built it: `docs/plans/.archive/2026-08-29-worker-registry-capability-refactor.md`
(Stage 3a — *"add an engine composition layer where tasks declare required
capabilities and the system picks engines + composes them into a DAG"*)
and `docs/plans/.archive/2026-10-12-per-engine-emit-node-dispatch.md`
(commit `b25876ab`).

**The gap is real, but it is a one-line stub, not a missing capability.**
`mcp/tools/capability_tools.py:362` `execute_capability` still returns
`status="planned"`; its own docstring says *"Actual dispatch lands in
Phase 4 (per-engine dispatch modules) — until then, `status='planned'`
is returned once the DAG compiles."* The conductor's downstream prompt
synthesis is likewise an explicit placeholder (`core/conductor.py:222-227`).

So Phase 6 must **not** build a second executor. It must **extend the
conductor**: add a worker leg to `emit_node`, flip
`execute_capability`'s `status="planned"` to a real dispatch, and give
the DAG the identity and span-tree the control plane owns. The
conductor's DAG is engine-legs-only today, and the *composition* this
plan wants is exactly "a worker leg in the same DAG" — not a new
executor.

**The same history explains the rest of §4.2.** The enum consolidation
was attempted in `docs/plans/.archive/2026-02-20-status-enum-consolidation.md`
(`status: shipped`) — but only **Phase 1** shipped; the 24→4 base-class
design was abandoned, which is why §4.2 row 8 still counts 14 enums
across 11 modules. The prior control-plane convergence program is
`docs/plans/.archive/2026-05-10-bodai-control-plane-convergence-plan.md`
(`status: shipped`), and its C2 "durable operational state" is the
JSON-file `StateManager` this plan calls "not a store". And
`docs/plans/.archive/2026-05-11-remaining-work-execution-order.md`
records the move this plan now **reverses**: *"TaskRouter.StateManager
now owns the live workflow coordination surface"* — which is why Phase 3
task 0 must state its reason explicitly rather than silently undoing a
shipped consolidation.

### 4.16 A verified pool-lane defect, fixed out of band (2026-11-07)

Found while fixing an unrelated pyscn gate failure. **Not** a Phase 1/5
deliverable — Phase 1 unifies the *envelope*; this is the *worker-leg
payload* inside it, and it was broken in a way that made **every**
natural-language pool dispatch fail.

**The defect.** The pool-level task protocol is prompt-shaped
(`{"prompt": ...}`) — `pool_route_execute`, the coordination executor, the
fix orchestrator, and `docs/pools/POOL_ARCHITECTURE.md` all build it. But
worker families disagree about what they accept:

- a **SHELL** worker types the prompt into a live session, so it reads
  `prompt` (`workers/shell_backend.py`);
- an **isolated** worker (`shepherd`) runs a bodyless `task_ref` XOR a
  `command` inside the jail and has **no prompt channel at all**
  (`workers/shepherd_backend.py`).

`MahavishnuPool.execute_task` forwarded the prompt-shaped task to the
worker unchanged. Since `shepherd` is the pool's **default** worker type
(`pools/manager.py:350`), every dispatch died with
`ValueError: Task must specify 'task_ref' or 'command'` — before the task
ever reached the substrate. The pool's own comment already stated the
contract (*"isolated workers … do not consume a prompt at all — they take
a command or a task ref"*), and `cli/demo_cli.py::_task_payload` already
applied the translation on the **caller** side; the pool itself never
acted on either.

**The fix** (`pools/mahavishnu_pool.py`): the pool now maps the task onto
its worker's contract at the boundary it owns. A task that names
`task_ref` passes through untouched; otherwise the task's text is the
command for a MahavishnuPool; a SHELL worker keeps its prompt. Other
keys (`timeout`) survive the mapping.

**The pool fails closed, and that is the security property.** The pool is
the component that reinterprets caller-supplied data as executable text,
so it obtains the exec guard's verdict **before** the value travels —
`workers/_exec_guard.py::validate_command` is now exported as
`mahavishnu.workers.validate_command` because two layers now share the
policy. A prompt whose first word is not on the allowlist is refused at
the pool boundary and never reaches the worker, so the guarantee is
*"no unapproved command leaves the pool"*, not *"the worker eventually
rejects it"*. A caller-chosen `command` is guarded at the pool on the
same terms.

**Measured, before and after, against the real substrate** — a real
`ShepherdBackendWorker`, the real jail, the real provisioned workspace:

| | `status` | `error` |
|---|---|---|
| before | `failed` | `Task must specify 'task_ref' or 'command'` |
| after | `completed` | `None` |

**What this does NOT fix.** The isolated substrate executes **commands**,
and the exec guard allowlists what a command may be
(`workers/_exec_guard.py`). A *natural-language* prompt is not a command,
so prose dispatched to a shepherd-backed pool is refused by the pool with
*"Command 'write' is not in the allowed list"* — accurate and actionable,
but still a refusal. Prose runs on a **SHELL** worker
(`terminal-pax` forward; `terminal-claude` transitional), whose prompt
channel already works; `terminal-qwen` and `terminal-codex` are retired. Which worker type a pool uses is an operator
decision (`MAHAVISHNU__POOLS__WORKER_TYPE`).

**Relationship to this plan.** This is the pool lane's *payload* defect,
not its *envelope* defect. Phase 1 (one typed envelope) and Phase 5 (the
pool lane joins the workflow lane) still own the envelope, the workflow
id, and the dispatch record. **Phase 7's rule — "deliver it as a prompt,
never as a command" — is not satisfied by this fix**, and Phase 7 still
has to decide how a prose prompt reaches an isolated substrate: the
`input=`/`target=` task-kwarg channel documented in
`docs/SHEPHERD_BACKEND.md` is **not implemented**
(`ShepherdBackendWorker._invoke_task` forwards only `repo`, `placement`
and `runtime`), and the repo has no prompt-consuming task body — the only
registered body is `_shell_task.run_shell_command`, the command path.

## 5. Implementation Phases

### Phase 1: One task envelope

**Goal:** every entry point builds the same **typed** envelope, and
every adapter reads the same keys from it — with the envelope acting as
the trust boundary it is now (§4.11).

**Tasks:**

1. **Define the envelope as a Pydantic model** — `core/task_envelope.py`
   — with **separated namespaces**:

   ```python
   # mahavishnu/core/task_envelope.py
   #: The cap on a single leg's budget. 3600.0 s — one hour. It must
   #: exceed the model's own default (:LEG_TIMEOUT_SECONDS = 300) or the
   #: default would be invalid. ``grep -rn MAX_TIMEOUT mahavishnu/`` is
   #: non-zero only after this line lands; the symbol did not exist before.
   MAX_TIMEOUT: float = 3600.0

   #: Per-leg (per-worker, per-adapter-attempt) budget. Today's value is
   #: `core/adapters/worker.py:209` (`task.get("timeout", 300)`).
   LEG_TIMEOUT_SECONDS: float = 300.0


   class TaskControlParams(BaseModel):
       """Server-side control fields. NEVER sourced from the caller's bag."""

       model_config = ConfigDict(extra="forbid")
       count: int | None = Field(default=None, ge=1, le=50)  # omitted when None
       deadline_seconds: float | None = Field(
           default=None, gt=0, allow_inf_nan=False
       )  # NOT capped: the public timeout had no bound before
       leg_timeout_seconds: float = Field(
           default=LEG_TIMEOUT_SECONDS, gt=0, le=MAX_TIMEOUT
       )
       worker_type: str | None = None  # allowlist-checked in TaskEnvelope
       preference_order: list[str] | None = None  # router control
       permission_mode: str | None = None  # validated against the per-CLI allowlist
       repos: list[str] = Field(default_factory=list)  # the SERVER's scope


   class TaskParams(BaseModel):
       """Caller-supplied parameters. Control fields are NOT members.
       Unknown keys are PRESERVED: adapters read them by name."""

       model_config = ConfigDict(extra="allow")
       prompt: str = ""
       operation: str = "general"  # free-form; adapters' behaviour selector


   class TaskEnvelope(BaseModel):
       routing_type: TaskType  # the ROUTING field, constrained
       id: str = Field(pattern=r"^[A-Za-z0-9._-]{1,128}$")  # server-derived
       params: TaskParams = Field(default_factory=TaskParams)
       control: TaskControlParams = Field(default_factory=TaskControlParams)
   ```

   **The timeout is TWO fields, not one.** The system has two
   incompatible timeout semantics today, and one field cannot carry both:

   | field | today's home | semantics | default |
   |---|---|---|---|
   | `deadline_seconds` | `mcp/server_core.py:416` → `:484` `asyncio.wait_for(...)` around the **whole** execution | whole-workflow bound | **`None` = unbounded** (today's behaviour) |
   | `leg_timeout_seconds` | `core/adapters/worker.py:209` `task.get("timeout", 300)` → `workers/manager.py:574-579` | per-worker / per-adapter-attempt bound | `300` |

   `trigger_workflow`'s public `timeout` maps to `deadline_seconds`
   (**unchanged semantics** — `None` stays unbounded, because that
   lane's own docstring advertises workflows that "span repos or need
   durable state across hours or days"). The pool lane's `timeout`
   maps to `leg_timeout_seconds` (**unchanged semantics** — it is
   forwarded into the task dict precisely because the worker's own
   execute timeout is read from `task["timeout"]`,
   `mcp/tools/pool_tools.py:227-231`).

   **A single `timeout: float = Field(default=300)` would be a
   regression in both directions**: it would cap unbounded
   "hours-or-days" workflows at 300 s, *and* leave `trigger_workflow`'s
   public parameter with no home in the envelope — so the contract's
   narrowing would have no field to hang off, and §4.11 could not say
   which of the caller's values the envelope carries. The two fields
   are named so the mapping is checkable.

   **`id` is server-derived and pattern-constrained.** `id` is not a
   free string: it reaches a **Prefect flow-run name**
   (`engines/prefect_adapter_impl.py:891`
   `name=f"mahavishnu-task-{task.get('id', 'unknown')}"`), the Prefect
   flow-parameters document (`:890`
   `parameters={"repos": repos, "task_spec": task}`), **two
   workflow-id derivations** (`core/dlq_integration.py:298`,
   `core/resilience.py:1041`), the `workflow/v1/{execution_id}` store
   key (`core/workflow_execution.py:650` → `core/repository_surface.py:72`),
   and the event bus (`core/task_notifications.py:310,337,387,412,440,466`
   → the canonical envelope at `:268-280`). Today's id is
   `f"{task_type}_{adapter}_{len(target_repos)}_repos"`
   (`mcp/server_core.py:480`) — i.e. it **embeds the caller's
   free-form `task_type`**. The pattern above is the same one the
   read path already enforces (`mcp/tools/_workflow_id_guard.py:21`),
   so the write and the read agree by construction.

   `routing_type` is **server-derived, never coerced from the
   caller's operation.** The derivation table is fixed, per builder:

   | builder | `routing_type` | `id` |
   |---|---|---|
   | MCP tool (`mcp/server_core.py:477`) | `TaskType.AI_TASK` | `wf_<hex>_ai_task` |
   | CLI sweep (`_main_cli.py:638`, `"ai-sweep"`) | `TaskType.AI_TASK` | `wf_<hex>_ai_task` |
   | CLI quality-check (`_main_cli.py:373`, `"quality_check"`) | `TaskType.AI_TASK` | `wf_<hex>_ai_task` |
   | task → workflow handoff (`mcp/server_core.py:1554-1562`) | `TaskType.AI_TASK` | **`^wf_[0-9a-f]{8}_ai_task$` — pinned** |
   | router (`core/task_router.py:842`) | the routing field's own normalisation | `wf_<hex>_<routing_type>` |
   | pool / worker lane | `TaskType.CLI_TASK` (Phase 2 task 2 adds the member) | `wf_<hex>_cli_task` |

   **Coercing the caller's operation is forbidden**: it reproduces the
   exact bug this plan fixes — `core/workflow_execution.py:644`
   `TaskType(task.get("type", "ai_task"))` is an **unguarded enum
   cast** that raises a bare `ValueError` for every operation name the
   adapters actually use (`code_sweep`, `quality_check`,
   `focused_review`, `ingest`, `query`). The enum has **zero overlap**
   with those names (§4.2 row 12).
   **Round 2 rewrote this sketch.** The first draft had one `type`
   field constrained to `TaskType` and a closed six-field `TaskParams`.
   Both were defects — see §4.11 and §4.2 row 12. The corrections:

   - **`routing_type` and `operation` are separate fields** (§4.11).
     `routing_type` is server-derived, enum-constrained, bounded; it is
     the router's key, the workflow-id suffix and the metric label.
     `operation` is free-form and length-capped; it is the adapter's
     behaviour selector and lands in `task["type"]`. `trigger_workflow`'s
     public `task_type` argument keeps its current free-form meaning —
     but the request contract still narrows around it (the params
     allowlist, the 100-character `task_type` cap, the repo-relative
     `target` rule, the adapter's own task-type vocabulary), so the
     shipped bump is **2.0.0 (MAJOR)**.
   - **`TaskParams` keeps `extra="allow"`**, so the eleven live keys
     the adapters read (`query`, `index_id`, `top_k`, `file_types`,
     `exclude_patterns`, `id`, `focus`, `standards`, `target`, `scope`,
     `param1`) are **preserved**. The first draft's closed model would
     have silently dropped them: llamaindex's query path dies with
     *"Query text not provided in task_params"*
     (`engines/llamaindex_adapter_impl.py:1320`) and agno's
     `code_sweep` brief degrades to the generic default
     (`engines/agno_adapter_impl.py:2019-2060`).
   - **"Preserved" is narrowed from "anything not dropped" to "a named
     allowlist, minus a named deny-list".** `extra="allow"` is the
     *mechanism*; the *rule* is: extras reach an adapter only if they
     are on that adapter's declared parameter allowlist, and never if
     they are on the control deny-list (`output_type`, `system_prompt`,
     `tools`, `workflow_name` — see the table below). The eleven live
     keys are exactly the allowlist; the deny-list is exactly the
     adapter-control keys.
   - **`target` is a control, not a free-form parameter.**
     `engines/agno_adapter_impl.py:2039-2043` joins a relative `target`
     to the repo, but an **absolute** `target` is used **verbatim** —
     the containment is skipped, and the agent is instructed to read an
     arbitrary absolute path. Its only backstop is agno's own file-tool
     allowlist, whose base list is the hardcoded
     `Path("~/Projects")` (§4.2 row 11). `target` is therefore
     validated at the envelope boundary: repo-relative only, no `..`
     segment, and rejected outright if it resolves outside the
     validated repo.
   - **The projection hands adapters a plain `dict`**, not the model:
     agno and llamaindex call `.get()` on `params`
     (`agno_adapter_impl.py:2017`, `llamaindex_adapter_impl.py:1548`),
     and a Pydantic instance has no `.get()`.
   - **Control fields live in their own namespace**, so `params` cannot
     shadow them. `preference_order` in particular is a **router
     control** (`core/task_router.py:849`) and must not sit in the
     caller-supplied bag — a caller passing
     `params={"preference_order": ["worker"]}` would otherwise steer
     the router, which §4.11 explicitly forbids.
   - **The repo scope is a control field, not a caller field.** The
     first draft of this plan declared `repos` on `TaskParams`, which put
     the scope in the caller's bag: `params={"repos": [...]}` bound to
     the declared field, and the server's own validated scope never
     reached the envelope at all. That inverted the count cap — it was
     computed from a list the caller chose — and wrote an unvalidated
     path list into the durable workflow record and the Prefect
     flow-parameters document. The scope is server-computed, so it
     belongs in `TaskControlParams`, where a caller's list is an
     ordinary extra that the projection's allowlist drops.
   - `worker_type` is validated against an **allowlist of current one-shot
     agent CLIs only** — `terminal-pax` (forward; opt-in today, default after
     the merge-review pilot agrees) and `terminal-claude` (transitional);
     `terminal-qwen` and `terminal-codex` are retired and rejected.
     Everything else is rejected at the boundary, so the registry
     membership check at `workers/manager.py:483` becomes a backstop
     rather than the only guard. A `None` must resolve to `terminal-pax`
     once the merge-review pilot agrees; update
     `core/adapters/worker.py:206` (currently `"terminal-claude"`) with the
     transition rather than hard-coding it forever. A bare `None` reaching
     `resolve_worker_type` dies with
     `ValueError("Unknown worker type: None")`.
   - `count` is bounded 1..50, matching the existing precedent at
     `mcp/tools/worker_tools.py:67`. **Its default stays `len(repos)`**
     (`core/adapters/worker.py:207`) — one worker per repo — and is
     resolved at **projection** time, because the envelope *does* know
     the scope (`TaskControlParams.repos` — a control field, server-owned).
   - **`count` is OMITTED from the projected dict when it is `None`.**
     This is load-bearing, not cosmetic. The adapter reads
     `count = task.get("count", len(repos))` (`core/adapters/worker.py:207`)
     — `dict.get` returns the **stored** value whenever the key is
     *present*, so a projected `count: None` reaches
     `if count < 1` (`worker.py:217-218`) and raises
     `TypeError: '<' not supported between instances of 'NoneType' and 'int'`,
     not the intended default. Verified by execution. The projection
     emits a control key **only when it is explicitly set**.
   - **`count`'s *effective* value is capped at dispatch, not just its
     declared one.** `Field(ge=1, le=50)` bounds an *explicitly set*
     count; the preserved default is derived from a list the **caller**
     controls (`mcp/server_core.py:475-478` takes `repos` verbatim, and
     `core/workflow_execution.py:116-129` validates each path for
     traversal and allowlist membership but never checks that it is a
     repository). So `trigger_workflow(repos=[…500 allowed paths…])`
     would mint **500** one-shot workers. The effective count is
     therefore `min(count if count is not None else len(repos), len(repos), 50)`.
     **Corrected (fix pass, 2026-11-08):** the cap cannot live only at
     the projection, because the adapter is called with a *different*
     repo list than the scope — the workflow lane dispatches once per
     repo (`core/workflow_execution.py:212` passes `[repo_path]`) while
     the router lane passes the whole scope
     (`core/task_router.py:924`). A count derived from the scope would
     mint one fleet per repo in the workflow lane. The cap therefore
     lives where the workers are minted: `core/adapters/worker.py`
     clamps the count it spawns to `MAX_COUNT`, and the projection
     bounds the explicit count it supplies. What is bounded is **one
     dispatch**; the number of dispatches is the scope, and the scope is
     deliberately not capped at 50 (see §12).
   - **`count` defaults to `1` when `repos` is empty.** `len([]) == 0`
     → `worker.py:217` raises `ValueError("Worker count must be at least 1")`. The pool lane carries **no** `repos` today
     (`mcp/tools/pool_tools.py:809-811` builds `task = {"prompt": …}`)
     and is **one prompt → one worker**
     (`pools/mahavishnu_pool.py:341-344` passes `[prompt]`), so the
     merged lane must resolve `count = len(repos) if repos else 1`.
   - `timeout` is **two fields** (`deadline_seconds`,
     `leg_timeout_seconds`) — see the sketch above. Both are finite
     `float`s — `"inf"` is rejected — and the deadline's `None`
     means *unbounded*, which is today's `trigger_workflow` behaviour.
     **Corrected (fix pass, 2026-11-08):** the *deadline* is finite and
     positive but **not capped above**. The public `timeout` had no
     bound before the envelope existed, so a two-hour workflow
     (`trigger_workflow(timeout=7200)`) worked; capping the deadline at
     the leg cap (`MAX_TIMEOUT`, 3600) broke it in pydantic validation
     before the workflow started. The leg timeout is the capped one.
   - `prompt` is length-capped, following the pattern in
     `core/task_models.py`. The cap must be set from the pydantic-ai
     precedent (`MAX_PROMPT_LENGTH = 100000`,
     `adapters/ai/pydantic_ai_adapter.py:55`) rather than invented, and
     must not truncate the repo contents the pool lane legitimately
     carries.

   **The envelope must also carry the keys adapters read today**:
   `single_repo` (injected by `core/workflow_execution.py:198`), and —
   **missed by the first draft** — `system_prompt`, `output_type` and
   `tools` (`adapters/ai/pydantic_ai_adapter.py:415`, `:972-975`).

   **But three of those are adapter CONTROLS, not caller parameters,
   and the plan must say so — this is a net-new exposure the plan
   would otherwise introduce.** The adapters read these at the **top
   level** of the task dict:

   | key | reader | what it controls |
   |---|---|---|
   | `workflow_name` | `engines/hatchet_adapter_impl.py:232` → the dispatch target at `:246-249` and `:260-263` | **which Hatchet workflow runs** |
   | `tools` | `adapters/ai/pydantic_ai_adapter.py:975` → `:976-979` | **which MCP servers the agent carries** |
   | `system_prompt` | `adapters/ai/pydantic_ai_adapter.py:973` → `:989` | **the agent's instruction override** |
   | `output_type` | `adapters/ai/pydantic_ai_adapter.py:974` → `:990` | the structured-output schema (a `type[BaseModel]`) |

   **Today the caller cannot reach any of them**: `trigger_workflow`
   nests the caller's dict under `params` (`mcp/server_core.py:479`)
   while the adapters read the **top level**. The plan's projection
   "hands each adapter the shape it reads" — which would **expose**
   them, because `TaskParams` has `extra="allow"` and the plan says
   extras are *preserved* and *nothing is dropped*. The plan asserts
   `output_type` "must never be a caller-supplied envelope field" and
   then specifies a mechanism that delivers exactly that. The mechanism
   wins.

   **The fix is an explicit deny-list on the projection.** `TaskEnvelope .for_adapter(adapter_type)` never sources `output_type`,
   `system_prompt`, `tools` or `workflow_name` from `params`:

   - `workflow_name` is **server-derived** from the adapter's registry
     entry, exactly as `worker_type` already is.
   - `tools` and `system_prompt` are **operator/registry-owned**. If a
     per-call override is genuinely wanted later, it is validated
     against an explicit allowlist and the override is recorded.
   - `output_type` stays adapter-owned and is never a caller field.

   This is the same class of control as §4.11's "*which registered
   substrate*, *which permission mode*" — the envelope is the boundary
   that decides it, so the boundary has to say which keys it decides.

2. **Change `trigger_workflow` (`mcp/server_core.py:477`) to build the
   envelope.** The caller's dict goes into `params` and is validated as
   `TaskParams` — it is **not** flattened into the envelope's top level.
   The first draft of this plan flattened it, which would have put
   caller-controlled values directly into the worker's control namespace
   (§4.11).

   - There are **four** envelope builders, not three (§4.4): the MCP
     tool (`mcp/server_core.py:477`), the CLI (`_main_cli.py:373`,
     `:638`), the router (`core/task_router.py:842`), and **the task →
     workflow handoff** (`mcp/server_core.py:1554-1562`,
     `_dispatch_task_workflow`). The handoff is the only path from a
     session-buddy task to a running workflow and the only writer of a
     cross-repo record; its `type` is hard-coded `"ai_task"`, so its id
     shape does not change, but it must still build the envelope.
     There are additionally **three workflow-record creation points**:
     `initialize_workflow_state` (`core/workflow_execution.py:36`),
     `trigger_workflow`'s timeout branch (`mcp/server_core.py:524`, id
     `wf_timeout_<hex>_<type>`), and its exception branch (`:556`, id
     `wf_error_<hex>_<type>`). All must build the envelope.
   - **The handoff's id shape is pinned**: it must remain
     `^wf_[0-9a-f]{8}_ai_task$`, because that value is written into
     session-buddy's `Task.workflow_id`.
   - `adapter` **stays a `str`** — a static enum would advertise
     adapters the running server may not have registered (`hatchet` is
     off by default; `pydantic_ai` is never registered). The docstring
     is updated to name the full `AdapterType` set and point at
     `list_adapters` for runtime truth, and a pre-flight check returns
     a structured error naming the runtime-available adapters rather
     than letting `prepare_execution` raise deep in the call.
   - Bump `tool_versions.py` `"trigger_workflow"` from `1.1.0` to
     `2.0.0` — **MAJOR.** Round 2 reclassified this three times. The
     first draft called it MINOR on the grounds that it was *"additive
     new top-level keys"*, which was factually wrong: the envelope's
     key set is identical to today's `task` dict, and the keys the plan
     called *new* (`workflow_name`, `single_repo`, `preference_order`)
     are internal — the MCP caller never sees them. Round 2's second
     pass settled on MINOR on the grounds that "the request contract
     does not change", citing the corrected design's `extra="allow"`
     **passthrough** — but the same task section narrows that
     passthrough to *"a named allowlist, minus a named deny-list"*,
     which is a different thing. The implemented design is the
     allowlist, and under it the request contract DID change:
     1. `params` keys outside the allowlist no longer reach the
        adapter (the eleven live keys do — no adapter loses a
        parameter it read);
     2. a `task_type` longer than 100 characters is refused;
     3. a `params.target` that is absolute or carries a `..` segment is
        refused.
        (2) and (3) are requests that used to succeed and now fail, and
        (1) changes what `params` means. Under
        `mcp/tool_versions.py:8-10` ("MAJOR: Breaking change (removed
        field, changed type, different semantics)") that is MAJOR. The
        registry exists to tell a consumer that its call may now fail;
        a MINOR bump does not say that.
        **The classification depends on the design, which is why this task
        states the design.**
   - **ADR-015's deprecation recipe is NOT this plan's policy.** Round 2
     consulted it and over-generalised it. `docs/adr/015-worktree-and-cache-storage-v4.md:485-491`
     is the **Phase 5** step of the *worktree* feature's own plan — its
     subject is the `worktree_manage` tool, not the repo's tools in
     general. `docs/reports/deprecation-migration.md:1-4` declares its
     scope as *"Bottom-quintile tool modules identified by I10-1
     ranking"* — three specific ingestion modules. **Neither is a
     repo-wide tool policy, and neither binds this plan.** This plan
     does not use the deprecation machinery (§3 non-goal 10): the
     version is bumped and the key is removed, with no
     `DEPRECATED_TOOLS` entry, no translation shim and no window. The
     earlier draft of this bullet was wrong, and it contradicted the
     Policy section, §3 non-goal 10 and Phase 4 task 6 — all of which
     say the opposite.

2b. **Make every metric label and analytics attribute carry the
bounded `routing_type`, not the caller's string.** §4.11 says the
label carries the bounded routing_type only — and **no phase task
previously implemented it**, so the sink inventory was a statement
of intent with no code behind it. The sites are **nine**, not the
three the first draft named, plus one that is worse than all of
them:

```
| site | what it is |
|---|---|
| `core/workflow_execution.py:50` | `mahavishnu_workflows_total{status="started"}` |
| `core/workflow_execution.py:57` | the same family, second call |
| `core/workflow_execution.py:269` | OTel counter `mahavishnu.workflows.executed` |
| `core/workflow_execution.py:278` | OTel span attribute `workflow.task_type` |
| `core/workflow_execution.py:384` | `mahavishnu_workflows_total{status=final}` |
| `core/workflow_execution.py:389` | `mahavishnu_workflow_duration_seconds` |
| `core/workflow_execution.py:394` | `mahavishnu_repos_processed_total` |
| `core/workflow_execution.py:415` | OTel metadata `task_type` |
| `core/workflow_execution.py:470` | `mahavishnu_workflows_total{status="failed"}` |
| `core/workflow_execution.py:54-59` → `core/opensearch_integration.py:402-421` | the **analytics** sink — a persistent document, not a metric |

The fix is one helper — `bounded_routing_type(task)` — used at every
site, plus a test asserting that **no** `task.get("type")` reaches
any `labels(...)` or OTel attribute call.

**`workflow.id` comes off the histogram.** `core/observability.py:469-476`
records `self.workflow_duration_histogram.record(duration,
attributes={"workflow.id": workflow_id, …})` — and `workflow_id` is
`wf_{uuid8}_{type}`, **unique per execution**. That is **one metric
series per workflow execution, forever**, multiplied by the bucket
count in the backend — strictly worse than the `task_type` label
this task bounds, and the plan never mentioned it. `workflow.id`
is **dropped from the histogram** and kept on the span (optionally
as an exemplar); an id-bearing metric belongs on a log channel.
```

3. **Fix `_main_cli.py:373` and `:638`:** `{"task": task_type, ...}` →
   `{"type": task_type, ...}`. Because
   `initialize_workflow_state` reads `task.get('type', 'default')`
   (`core/workflow_execution.py:42`), both CLI paths currently mint ids
   as `wf_<hex>_default` and hand the adapter a dict with no `"type"`
   key at all — which Agno reads.

   - **Both CLI paths name their `routing_type` explicitly**, because
     neither `"ai-sweep"` (`:638`) nor `"quality_check"` (`:373`) is a
     `TaskType` member — the enum is
     `workflow`/`ai_task`/`rag_query`/`batch_task`/`critical_task`/
     `interactive_task` (`core/metrics_schema.py:42-49`), and the
     adapters branch on names with **zero overlap**. So:
     `"ai-sweep"` → `operation="ai-sweep", routing_type=TaskType.AI_TASK`;
     `"quality_check"` → `operation="quality_check", routing_type=TaskType.AI_TASK`. The resulting id is
     **`wf_<hex>_ai_task`** — the operation lives in
     `task.params.operation` and **never** in the id (§4.11).
   - The rollback signal for this task is therefore *"a CLI sweep id
     ending in `_default` **or** in `_ai-sweep`"* — the second form is
     the failure where the operation leaked into the id.

4. **Change `core/task_router.py:842` (`execution_context`) to build the
   same envelope.** **Which `TaskType` the envelope imports is stated
   here, because Phase 1 and Phase 2 are not independent.** There are
   **two** `TaskType` enums: `core/metrics_schema.py:42` (six members —
   the winner per §4.2 row 9) and `core/task_router.py:123` (five
   members, no `CRITICAL_TASK`), and §4.2 row 9's unification is
   **Phase 2 task 0** — *after* this task edits `core/task_router.py`.
   So: **Phase 1 imports `TaskType` from `mahavishnu.core.metrics_schema`**
   (the winner), and Phase 1 **does not delete** `core/task_router.py`'s
   local enum — Phase 2 task 0 does. The conversion in this task is
   therefore `TaskType(value)` inside a `try/except ValueError` that
   falls back to `TaskType.AI_TASK`, and **Phase 2 task 0 removes the
   fallback**. Without the guard, a 5→6 member conversion raises
   `ValueError` on `critical_task` — the exact `AttributeError`-class
   bug §4.2 row 9 was written to close.
   **This change is a no-op on live traffic, and that lowers Phase 1's
   risk.** The `params`-dropping lane this task fixes —
   `core/task_router.py:831` `execute_with_fallback`, which builds
   `{"task_type", "prompt", "repos"}` and drops the caller's `params` —
   has exactly **one** production caller, `core/unified_orchestrator.py:101`,
   and `UnifiedOrchestrator` has **zero** production callers (only
   `tests/unit/test_unified_orchestrator.py`). So the params loss this
   task repairs is in **dead** code that Phase 3 deletes. The first
   draft of §4.4 blamed this lane for a live `params` loss reaching
   Agno via `agents/mahavishnu_agent.py:283-286` — **that is wrong**:
   the agent reaches `execute_workflow_with_fallback`
   (`core/workflow_execution.py:635`), which passes the **full** task
   dict, `params` included, to `execute_workflow_parallel` →
   `process_single_repo` → `adapter.execute(task | {"single_repo": …})`.
   `params` survives. §4.4's row is corrected there.
   Note the `TaskType(task.get("type", "ai_task"))`
   coercion at `core/workflow_execution.py:644` is on a **different
   lane** — reached from `agents/mahavishnu_agent.py:289` and
   `execute_workflow_with_routing` (`:699`), not from the CLI, which
   passes an explicit adapter to `execute_workflow_parallel`.

5. **Adapter-side coercion at one seam.** The envelope stays
   single-valued; a single `TaskEnvelope.for_adapter(adapter_type)`
   projection hands each adapter the shape it reads, so no adapter keeps
   a second source of truth. The worker adapter
   (`core/adapters/worker.py:206-211`) reads through that projection.

6. **Fix `mahavishnu/workers/openhands.py` for the current OpenHands
   SDK** (REQ-C14): `StartConversationRequest` with `initial_message`,
   the `/sockets/events/{conversation_id}` WebSocket, the `kind`
   discriminator, and the terminal set `finished | error | stuck`. This
   must land **before** any change to the worker registries —
   `openhands` is a legacy-dict-only worker type, so removing the legacy
   dict first would strand this work (§4.12).

**Exit criteria:** the same typed envelope reaches any adapter from the
MCP tool, the CLI, or the router; the CLI sweep commands mint
correctly-named workflow ids; a caller-supplied `params` cannot shadow
`type` or `id`, cannot select an unlisted `worker_type`, and cannot
exceed 50 workers or a finite timeout; the openhands worker completes a
real conversation against the current SDK.

#### Integration Contract

- **Triggered from:** `mcp__mahavishnu__mahavishnu_trigger_workflow`
  (`mcp/server_core.py:410`), `mahavishnu workflow sweep` /
  `quality-check` (`_main_cli.py:373`, `:638`), and
  `core/task_router.py:831` (`execute_with_fallback`).
- **Returns to / updates:** the `task` dict stored in
  `app.workflow_state_manager.create(...)`; the `workflow_id` minted by
  `initialize_workflow_state` (`core/workflow_execution.py:36`) and by
  `trigger_workflow`'s two error branches (`mcp/server_core.py:524`,
  `:556`).
- **Demonstrable by:** `pytest tests/unit/core/test_task_envelope.py` —
  the MCP tool, the CLI, and the router build identical envelopes, and
  a hostile `params` (`{"type": ..., "worker_type": "terminal-shell", "count": 100000, "timeout": "inf"}`) is rejected at the boundary;
  and `mahavishnu workflow sweep --tag <tag>` mints
  **`wf_<hex>_ai_task`** rather than `wf_<hex>_default`.
  The test also asserts that a projected envelope **omits** `count`
  when it is unset (a projected `count: None` would raise `TypeError`
  in `core/adapters/worker.py:217`), that `deadline_seconds` defaults
  to `None` (unbounded) while `leg_timeout_seconds` defaults to `300`,
  and that a params bag carrying `output_type` / `system_prompt` /
  `tools` / `workflow_name` does **not** reach the adapter projection.
- **Rollback signal:** a workflow id ending in `_default` for a CLI sweep
  means the envelope change did not reach `_main_cli.py`; a workflow id
  ending in `_ai-sweep` means the **operation leaked into the id**,
  which §4.11 forbids; a dispatch reaching the worker adapter with an
  unlisted `worker_type` means the allowlist was not applied; a
  `trigger_workflow` with no explicit timeout failing at 300 s means
  `deadline_seconds` was wired to the per-leg budget; the openhands
  worker's conversation never reaching a terminal status means the SDK
  migration is incomplete.
- **Rollback action:** revert the Phase 1 commit(s). The envelope's
  construction is self-contained, so reverting restores the previous
  `task` dict with no migration — but the request contract widens with
  it. `trigger_workflow` goes back from 2.0.0 to 1.1.0, and the 2.0.0
  refusals go with it: the params allowlist, the 100-character
  `task_type` cap, the repo-relative `target` rule and the adapter's
  own task-type vocabulary. A caller that relied on any of them gets
  the wider contract back, which is the opposite direction from the
  narrowing it was given. No flag to flip; the change is inert until
  the Phase 4 adapter migration consumes it.
- **Observability added:** the `task_type` recorded on the
  `mahavishnu.workflows.total` metric (`core/workflow_execution.py:382`)
  becomes meaningful for CLI-originated workflows for the first time,
  and it is now a validated enum member rather than a free-form string.
  **Every label site is fixed in Phase 1, not one range** — the metric
  family carries the caller's string at `core/workflow_execution.py:50`,
  `:57`, `:384`, `:389`, `:394` and `:470`, plus an OTel counter at
  `:269` and OTel span/metadata attributes at `:278` and `:415` — and
  the **analytics** sink at `core/workflow_execution.py:54-59` →
  `core/opensearch_integration.py:402-421` carries it into a persistent
  document. The plan previously named only `:381-391`, which left the
  `started` counter, the `failed` counter and the analytics path
  unbounded.
- **Fulfils**: `REQ-C02`, `REQ-C14`.

### Phase 2: Reachability — every adapter selectable

**Goal:** no adapter is shipped dark, and none is shipped *broken*.

**Tasks:**

0. **Unify the duplicated `AdapterType` / `TaskType` enums FIRST**
   (§4.2 row 9). `core/routing.py:25`, `core/workflow_execution.py:24`
   and `core/cost_optimizer.py:31` import the **3-member**
   `metrics_schema.AdapterType`, so the router literally cannot name
   `worker` today — the first draft's Phase 2 instruction was an
   `AttributeError` as written. Make
   `core/adapters/base.py:AdapterType` (6 members) the single enum and
   re-point the three importers at it; `metrics_schema` imports rather
   than redefines. The same for `TaskType`:
   `core/metrics_schema.py:42` (6 members) wins over
   `core/task_router.py:123` (5 members, no `CRITICAL_TASK`).
   `metrics_schema`'s Pydantic models (`ExecutionRecord:64`,
   `AdapterStats:102`, `TaskTypeStats:150`, `CostTracking:172`,
   `RoutingDecision:202`, `ABTest:245`) are typed against the old enum
   and must be re-pointed in the same change.

1. **Register `pydantic_ai` before chaining it.** `PydanticAIAdapter`
   exists (`mahavishnu/adapters/ai/pydantic_ai_adapter.py`) and appears
   in `_ENGINE_LOCATIONS` (`engines/__init__.py:109`), so the
   *capability* layer advertises an adapter the *dispatch* layer cannot
   run. Add a `pydantic_ai` branch to `bootstrap._import_adapter_class`
   (`core/bootstrap.py:389`) and an entry to
   `_collect_adapter_classes` (`:416`), gated on a new
   `adapters.pydantic_ai_enabled` flag, tolerating the optional `ai`
   PEP-735 group being absent. Reconcile the existing
   `integrations.pydantic_ai_enabled` (`core/config.py:2633`) with the
   new flag — **one of them should die, and it dies by rename, not by
   alias.** `integrations.pydantic_ai_enabled` is **live** today —
   `cli/demo_cli.py:1280` reads it as the `demo pydantic_ai`
   precondition, and `settings/local.yaml:81` sets it `true` on this
   host. So `adapters.pydantic_ai_enabled` becomes the survivor and
   **`integrations.pydantic_ai_enabled` is deleted** — there is **no
   alias**, because an alias *is* a deprecation window under another
   name and the Policy section (§ "No backwards compatibility") forbids
   both. Deleting it outright does silently drop the operator's setting
   (the loader drops unknown sub-keys before validation,
   `core/config.py:3560-3563`) and flip `demo pydantic_ai`
   to "skipped" with **no error anywhere**.

   - **The operator's repoint is theirs to make, and the plan says so.**
     `settings/local.yaml:81` is operator-owned and gitignored; the
     operator moves it to `adapters.pydantic_ai_enabled`. That is the
     point of a rename in a pre-1.0 repo — the alternative (a silent
     alias) is the compatibility machinery the Policy section forbids.
     The plan's obligation is to make the loss **visible**: the
     `demo pydantic_ai` skip must print *why* it skipped (the
     precondition is unset), not silently report "skipped".
   - **`_instantiate_adapters` must be changed too, or the server will
     not boot.** `core/bootstrap.py:441-442` passes `app.config` to
     every adapter except `hatchet`; `PydanticAIAdapter.__init__` wants
     a `PydanticAISettings`
     (`adapters/ai/pydantic_ai_adapter.py:286-297`, model at `:166`), and
     `core/bootstrap.py:449-457` re-raises the resulting `AttributeError`
     as `ConfigurationError`. `pydantic_ai` must get its own settings
     object, exactly as `hatchet` does.

2. **Add `AdapterType.WORKER` and `AdapterType.HATCHET` to the routing
   chains — in BOTH tables, and the live one is `core/routing.py`.**
   **Round 2 corrected the file.** The first draft said to edit
   `core/task_router.py` and *"not `core/routing.py`"*. That table is
   **dead in production**:

   - `core/task_router.py` has **no chain-building method at all**.
     Its five public methods all live in `core/routing.py`
     (`classify_intent` `:233`, `generate_fallback_chain` `:284`,
     `get_adapter_scores` `:340`, `select_adapter` `:478`,
     `get_routing_info` `:560`). Line `:1259` — which the first draft's
     Integration Contract cited — is `def _default_preference_order`.
   - The **live** router is `core/routing.py`'s:
     `core/workflow_execution.py:37` imports it, `:942` calls
     `generate_fallback_chain`, `:1009` calls `select_adapter`.
   - `core/task_router.py`'s `TASK_PREFERENCE_ORDERS` *is* consulted by
     its own `route()` (`:1308`) and `execute_with_fallback()` (`:1365`),
     but both resolve the adapter through
     `self.adapter_registry.get_adapter(...)`, and `AdapterManager`'s
     `register_adapter` is called **only from test modules** — in
     production that registry is always empty, so the loop skips every
     adapter.
     ⇒ Adding WORKER to `core/task_router.py` alone has **zero**
     production effect, and **REQ-C01 would be false the day Phase 2
     lands**. Phase 2 must therefore edit **`core/routing.py`'s
     `DEFAULT_FALLBACK_CHAINS` (`:171-212`)** — which §6 already lists —
     *and* `core/task_router.py`'s preference orders, so Phase 3's fold
     carries the change across. The fold's *direction* is unchanged
     (§4.12.1): `core/routing.py` folds **into** `core/task_router.py`.
     The worker needs a **new `TaskType.CLI_TASK`** (or equivalent). It must **not** be put ahead
     of a model-driven engine for `AI_TASK`: the worker's contract is a
     *command plus a prompt* (`core/adapters/worker.py:206-211`), not a
     model-shaped call, so routing an LLM-shaped task to it removes the
     model from the loop with no signal to the caller — the adapter
     returns `{"status": "completed", ...}` and the loss is invisible.
     That is §4.8 item 4 applied to the routing layer: *a success
     subtype with a missing structured payload is a failure*. If the
     worker is made eligible for `AI_TASK` at all, it goes **after** the
     model engines, and the reachability test asserts **ordering**, not
     just membership.

3. **Update `trigger_workflow`'s docstring** to name every adapter
   `prepare_execution` can resolve, pointing at `list_adapters` for the
   runtime truth (`app.adapters` is config-driven; `hatchet` is opt-in
   via `adapters.hatchet_enabled`).

4. **Add a regression test** asserting that every `AdapterType` member
   that has a registration path is reachable from a chain **and** is in
   `app.adapters` when its enable flag is on. A chain member that is not
   registered is a defect, not a pass — the first draft's exit criterion
   ("every `AdapterType` member is reachable") would have been satisfied
   by a member that could never execute.

5. **Reconcile the four adapter listings** (§4.2 row 1): `app.adapters`
   is the dispatch registry; the capability layer's listings stay (they
   have a different job); `AdapterManager` is deleted in Phase 3; and
   `_ENGINE_LOCATIONS` must not advertise an adapter the dispatch layer
   cannot run.

6. **Extend the `adapters` health feed.**
   `core/health_aggregator.py:153-175` computes
   `any_enabled = prefect_enabled or llamaindex_enabled or agno_enabled`
   and reports `entities_count` as a boolean `0/1`.
   **Round 2 corrected the premise.** The probe builds a **bare**
   `MahavishnuSettings()` (`:162`), and a bare settings has all three
   engine flags at their **defaults** — verified at runtime:
   `prefect_enabled=True, llamaindex_enabled=True, agno_enabled=True`
   (and `hatchet_enabled=False`, against `get_settings()`'s `True` on
   this host). So `any_enabled` is `True` on essentially every host and
   the feed **never** reports degraded. The first draft's claim — *"a
   worker-only deployment would get `errors_total=1` → `/health` returns
   503"* — **cannot occur through the YAML**, and its rollback signal
   (*"/health returning 503 on a worker-only deployment"*) **can never
   fire**. The fix must therefore start with `get_settings()` (or
   `app.config`), not with the flags: read the *resolved* settings, then
   include the worker and hatchet flags, and make `entities_count` the
   **count** of enabled adapters. Until the probe reads resolved
   settings, its rollback signal is unobservable and must be replaced
   with one that is not.

7. **Separate *registration* from *routability*, and give the operator
   a kill-switch.** Round 2 found that the plan conflated two things an
   operator opts into separately.

   - **Registration** is what the operator's flags control.
     `core/bootstrap.py:416-423` builds `app.adapters` from
     `adapters.hatchet_enabled` and `workers.enabled`.
   - **Routability** is what changes production traffic — and the
     chains are **static ClassVars** (`core/task_router.py:1124-1165`,
     `core/routing.py:171-212`). Nothing filters a chain by what is
     registered at runtime.
     ⇒ On a fleet that has not enabled Hatchet, every WORKFLOW-type
     routing attempt tries Hatchet, `prepare_execution` raises
     `ValidationError("Adapter not found: hatchet")`
     (`core/workflow_execution.py:235-243`), the fallback loop swallows it
     (`:951-967`), and the workflow's `errors` list gains a **permanent
     phantom entry** that `trigger_workflow` returns verbatim. On **this**
     host — where `settings/local.yaml:71` already sets
     `adapters.hatchet_enabled: true` and `:81` sets
     `integrations.pydantic_ai_enabled: true` — Phase 2 makes both
     **routable for real production traffic with no configuration change**.
     The operator opted into an *adapter*; they did not opt into a new
     *production substrate*.
     **The fix:** build the chain from `app.adapters` at runtime
     (filtering unregistered members), and add an explicit routability
     flag so an operator can withdraw a substrate without unregistering
     it. Implemented as `adapters.routing_disabled`
     (`core/config.py:1954` `AdapterConfig`): a list of `AdapterType`
     names that stay registered but are excluded from every routing chain
     and from `select_adapter` by `workflow_execution.routable_adapter_types`
     (`core/workflow_execution.py:902`). Phase 2 task 4's test is rewritten
     accordingly — it asserts runtime filtering, not that an unregistered
     chain member is a defect.
     **The kill-switch problem:** `workers.enabled: false` is the only
     knob an operator has, and it is **destructive** — it removes the
     worker from `app.adapters`, which makes `app._worker_manager` `None`
     (`core/bootstrap.py:467-471`), which makes `mcp/bootstrap.py` skip
     **`register_worker_tools`** — **nine worker MCP tools silently
     vanish behind one `logger.warning`**. There must be a way to make the
     worker unroutable without removing nine tools from the server.

**Exit criteria:** every registered adapter is selectable and named in
the MCP tool's documentation; no chain member lacks a registration path;
`/health` does not report degraded on a worker-only deployment;
**an operator can withdraw a substrate from the routing chain without
unregistering it and without losing MCP tools.**

#### Integration Contract

- **Triggered from:** `TaskRouter.generate_fallback_chain`
  (`core/routing.py:284`) and `mcp__mahavishnu__mahavishnu_trigger_workflow`
  (`mahavishnu/mcp/server_core.py:522`).
- **Returns to / updates:** `app.adapters` selection in
  `prepare_execution` (`core/workflow_execution.py:235`) and the
  `adapter_used` field of the fallback result.
- **Demonstrable by:** `pytest tests/unit/core/test_adapter_reachability.py`
  — every registered `AdapterType` appears in ≥1 chain and is in
  `app.adapters` under its enable flag;
  `pytest tests/integration/test_trigger_workflow_e2e.py` — a
  non-empty, adapter-resolving result for each newly reachable adapter
  (the wiring discipline requires an e2e per registered tool).
- **Rollback signal:** **`entities_count` on the `adapters` health feed
  does not equal the number of adapter flags enabled in the resolved
  settings** (a worker-only deployment reporting `entities_count=0`, or
  a three-engine deployment reporting `entities_count=1`) means the
  health feed was not extended. This replaces the earlier draft's
  signal — *"/health returning 503 on a worker-only deployment"* — which
  task 6 of this same phase shows **can never fire**: the probe builds
  a bare `MahavishnuSettings()` whose three engine flags default to
  `True`, so `any_enabled` is `True` on essentially every host and the
  feed never reports degraded. A rollback signal that cannot fire is
  worse than none, because it misdirects a rollback toward the wrong
  phase.
- **Rollback action:** revert the Phase 2 commit(s). The routability
  kill-switch (task 7) is the operator-facing off-ramp if the chains
  must be narrowed without a revert: set `adapters.routing_disabled` and
  the named adapters are excluded from chains and selection at runtime
  while staying registered.
- **Observability added:** the `adapter` label on
  `mahavishnu.workflows.total` and `mahavishnu.workflow.duration_seconds`
  (`core/workflow_execution.py:568-577`) gains `worker` and `hatchet`
  series, which is how a dark adapter becomes visible in production.
- **Fulfils**: `REQ-C01`.

### Phase 3: Collapse the duplications

**Goal:** one of each.

**Tasks:**

0. **Relocate `StateManager` before touching `task_router.py`.**
   `app.workflow_state_manager` **is** a `task_router.StateManager`
   instance (`core/bootstrap.py:620,633`), and that class has ~25
   production consumers across `core/workflow_execution.py`,
   `core/monitoring.py`, `core/resilience.py`,
   `core/backup_recovery.py`, `core/repository_surface.py`,
   `core/production_readiness.py` and `shell/shell_commands.py` — plus
   the MCP workflow surface (`trigger_workflow`, `get_workflow_status`,
   `list_workflows`, `cancel_workflow`) that Phase 5 depends on. Move
   the class to `core/workflow/state.py` and update the bootstrap
   import. **Deleting or reshaping `core/task_router.py` before this
   lands breaks the entire MCP workflow surface.**

1. **Adapter registry (§4.2 row 1):** delete
   `core/task_router.py`'s `AdapterManager`; point the surviving router
   at `app.adapters`.

2. **Router (§4.2 row 2) — direction flipped.** `core/task_router.py`'s
   router **survives** and becomes the Oneiric-bridged router, per the
   hard sequencing rule in
   `docs/decisions/2026-10-14-decision-adapter-category.md`. Fold
   `core/routing.py`'s fallback-chain logic **into** it. The first
   draft had this backwards and would have deleted the file another
   plan is actively migrating. `core/routing.py`'s `TaskRouter` also
   has live callers — `agents/mahavishnu_agent.py:190`,
   `webhooks/router.py:188,273` — so the fold must preserve them.
   `core/routing.py`'s `TaskRouter` has **no `route()` method** (only
   `classify_intent` / `generate_fallback_chain` / `get_adapter_scores`
   / `select_adapter` / `get_routing_info`), so the fold is an
   *addition* of five public methods, not a move — and the four other
   production importers of `core/task_router.py` must be repointed.
   **Round 2 added what the first draft left unsaid**, because the fold
   has **name collisions** and §7's own acceptance check
   (`grep -rn "class TaskRouter" mahavishnu/` → *"one production
   class"*) is otherwise unsatisfiable:

   - `TaskRouter` — **both** classes define that name.
   - `TaskType` — `core/routing.py` *imports* it (from
     `core.metrics_schema`); `core/task_router.py` *defines* it
     (5 members, `:82`). A textual merge shadows one with the other.
   - `AdapterType` — imported from two modules (resolved by Phase 2
     task 0).
   - `RoutingStrategy` — imported by `core/app.py:143`,
     `core/workflow_execution.py:27`, `agents/mahavishnu_agent.py:40`.
   - `logger` — both modules define it.
   - Two singletons — `get_task_router()` / `reset_task_router()`.
     **The task must therefore state:** (a) `core/routing.py` is
     **deleted** — no re-export shim (§3 non-goal 10) — with
     `RoutingStrategy` and the five methods moved into
     `core/task_router.py`, and `core/app.py` /
     `core/workflow_execution.py` / `agents/mahavishnu_agent.py` /
     `webhooks/router.py` repointed (all four go in §6); (b) the merged
     `__init__` must accept **both** signatures — routing's
     `(fallback_chains=None, default_strategy=RoutingStrategy.BALANCED)`
     (`:171-183`) and task_router's `(adapter_registry=None, state_manager=None, router_mode=…, metrics=None)` (`:643-656`) — and
     `self.default_strategy` must survive, because `select_adapter` reads
     it at `:430`; (c) **which chain table the merged
     `generate_fallback_chain` reads**, because they disagree —
     `core/routing.py:164-169` gives
     `INTERACTIVE_TASK = [AGNO, LLAMAINDEX, PREFECT]` and
     `core/task_router.py:630-634` gives `[AGNO, PREFECT, LLAMAINDEX]`;
     and (d) that `INTENT_PATTERNS` (`core/routing.py:47`) is re-typed
     to the winning `TaskType`.
     `core/task_requirements.py:26` (`TaskType`, live, feeding
     `TASK_CAPABILITY_REQUIREMENTS`), `core/bootstrap.py:620`,
     `_main_cli.py:469` (a dead helper whose import is pinned by
     `tests/unit/test_workflow_cli.py:100`), and
     `core/unified_orchestrator.py:21`. `tests/fixtures/chaos_harness.py:14`
     imports `AdapterManager`, `StateManager` and `TaskRouter` together
     and must be repointed with them.

3a. **The repository allowlist (§4.2 row 11) — diagnosed but never
assigned, until now.** Four implementations of one concept exist
with three different fallbacks, two of them hardcoding a personal
path:
\- `core/repository_surface.py:26` `validate_path` — fallback
`[cwd, $HOME]` (`:47`)
\- `core/bootstrap.py:197` `_validate_path` — fallback
`[cwd, tmpdir]` (`:216`), a line-for-line near-duplicate, live
with three call sites (`:238`, `:239`, `:767`)
\- `core/config.py:3044-3047` `allowed_repo_paths` — default
**`["~/Projects"]`**
\- `engines/agno_tools/file_tools.py:120-124` `DEFAULT_ALLOWED_BASE_DIRS`
— **`Path("~/Projects")`** + tmp + cwd

```
**`allowed_repo_paths` is set in no settings YAML** — not
`settings/mahavishnu.yaml`, not the gitignored
`settings/local.yaml`. So the engine lane's repository boundary is
the hardcoded `["~/Projects"]`: on any other host
`validate_path` rejects **every** repository and
`execute_workflow_parallel` fails before an adapter runs. **Phase 5
joins the pool lane to this boundary, so the boundary must be
fixed first — the plan's own row 11 says exactly that, and the
first draft then scheduled Phase 5 without it.**

Four changes:
1. **One source**: `config.allowed_repo_paths`. `bootstrap._validate_path`
   is **deleted** and its three call sites repointed at
   `repository_surface.validate_path`; agno's list is derived from
   the same field and `DEFAULT_ALLOWED_BASE_DIRS` is **deleted**.
2. **The default is non-personal and fails CLOSED.** It is
   specified here, not left as "a non-personal default": the
   running process's repository root, with an explicit setting
   required to widen it. **Not `[]` and not `$HOME`** — see (3).
3. **`validate_path` distinguishes `None` from `[]`.** Today
   `allowed_paths = allowed_base_paths or [str(Path.cwd()),
   Path().home().as_posix()]` — and an **empty list is falsy**, so
   an "empty" configuration silently becomes the user's **entire
   home directory**, which on this host contains `~/.ssh`,
   `~/.aws` and `~/.config/secrets.env`. The fix:
   `None` → the documented default; `[]` → **deny everything**, and
   raise. An empty list must never *widen* the boundary.
4. **agno's file tools read RESOLVED settings.** `file_tools.py:127`
   constructs a **bare** `MahavishnuSettings()`, which does not read
   YAML (YAML flows only through `get_settings()` → Oneiric's
   `load_settings`, `core/config.py:3437-3444`) — so an operator
   who sets `allowed_repo_paths` in YAML has it **ignored**, and an
   empty list falls straight through to the hardcoded personal path.
   Switch it to `get_settings()`.
```

3. **Orchestration entry point (§4.2 row 3) — port, do not delete.**
   Extract `UnifiedOrchestrator`'s multi-task loop into
   `core/workflow_execution.py` as `execute_workflow_batch(tasks: list[TaskEnvelope])` — one fallback chain per task, one shared
   workflow id — reusing `app.adapters` instead of the orphan
   `AdapterManager`. Port `cancel_workflow` too — but **correct the
   justification**. `workflow_execution` has no cancel path, but the
   first draft's reason was wrong: `can_cancel_workflows=True`
   (`core/adapters/worker.py:137`) is a **capability flag, not an
   implementation**. **No adapter implements `cancel_workflow`** —
   `grep -rn "def cancel_workflow" mahavishnu/` returns exactly two
   hits, `core/unified_orchestrator.py:194` and the MCP tool
   `mcp/server_core.py:709`, and the former's loop
   (`if adapter and hasattr(adapter, "cancel_workflow")`) is always
   False. The MCP tool only flips the state record to `"cancelled"`; it
   does not stop running work. So the port must either (a) add a real
   `OrchestratorAdapter.cancel_workflow` — an ABI addition this plan
   does not price — or (b) record cancellation as **not** a preserved
   capability. The plan must say which.
   **Also:** `AdapterManager` is the router's *only* adapter lookup
   (`TaskRouter.route` `:793`, `execute_with_fallback` `:859`), and
   **three of its four construction sites have no `app`**
   (`agents/mahavishnu_agent.py:190`, `webhooks/router.py:188,273`,
   `core/unified_orchestrator.py:56`) — so "point the surviving router
   at `app.adapters`" needs a mechanism (a provider, or a lazily
   supplied adapter mapping). And `get_adapter_health` does **not** come
   free: `UnifiedOrchestrator.get_adapter_health` (`:236-258`) reads the
   orphan registry, and `TaskRouter.get_health` (`:942-953`) reads
   `len(self.adapter_registry.adapters)` — **0** in production.
   **And:** `execute_workflow_batch` must mint **one** id for N tasks
   (the source's behaviour: `core/unified_orchestrator.py:81-93` mints
   one id, one state, and records per-task results under it), or say
   why not — `initialize_workflow_state` mints a new id per call, so a
   batch that calls it N times produces N records and N "started"
   increments.

4. **Worker registry (§4.2 row 4) — winner reversed.** Do **not**
   retire the legacy `WORKER_REGISTRY`. It is the **dispatch** source
   of truth — 43 entries against the settings registry's 16 — and the 27
   legacy-only types include `shepherd` (the pool's default worker
   type) and `openhands`. `MahavishnuSettings()` bare does **not** read
   YAML (`get_settings()` → 16 entries; bare → 0), so the legacy dict
   is the only unconditionally-populated registry: a worker must still
   resolve with no settings object in hand. The two are also different
   schemas — `WorkerEntry` has no `permission_mode`, `category`,
   `endpoint`, `mcp_server` or `error_markers`, and has `provides`,
   which `WorkerConfig` cannot express. The action here is to **record
   the split** (dispatch vs capability-metadata) and fix the
   `command_argv` shape inconsistency at `registry.py:1061` (a
   one-element list holding the whole shell string, against the YAML's
   three-element `["sh", "-lc", "<script>"]`). A single source is a
   larger project, not a Phase-3 task.

   - **Remove the dead `WorkerConfig.env_vars` field** (`:104`, with
     its docstring at `:77`). It has **no consumer anywhere**: the
     YAML-side `WorkerEntry` (`core/config.py:1851`) has no such field
     (`model_config = ConfigDict(extra="forbid")`), and the only
     references in the repository are three test files that assert the
     field exists — `tests/unit/test_workers_registry_coverage.py`
     (`:103`, `:120`, `:130`, and the whole
     `test_env_vars_default_factory_unique` at `:148-152`) and
     `tests/unit/test_worker_registry.py` (`:74`, `:91`, `:102`). The
     historical consumer, the Kubernetes manifest generator, was removed
     in `8d3668af` as dead code. `WorkerConfig.stream_format` (`:101`)
     **stays** — it is equally unread today, but it is a live input
     contract for the worker tool-output compaction plan.

5. **Worker substrate + lifecycle vocabulary (§4.2 rows 5, 8).** Put
   **one execution lifecycle** in `core/status.py` — which is already
   the declared home ("Consolidated status enums for Mahavishnu… Issue:
   MHV-008") — carrying the union of `WorkflowStatus`, `WorkerStatus`,
   `ExecutionStatus`, `ProgressState` and `RunStatus`, **plus**
   `TIMEOUT`, `CANCELLED`, `INPUT_REQUIRED` and `BLOCKED` (the
   worker-side members §4.8 item 3 requires and the engine side lacks).

   - **Terminal states must be absorbing.** The repo already has the
     pattern: `mahavishnu/settle/state_machine.py:79` defines
     `_TERMINAL_STATES` as a frozenset with no outbound edges. Adopt it
     — `WorkerLifecycleState`'s table allows `COMPLETED → READY → RUNNING`, which would silently defeat Phase 7's "settled is final".
   - `WorkerLifecycleState` keeps its **instance** lifecycle and its
     transition table intact; `DurableWorkerManager._transition`
     **raises** `ValueError` on an illegal edge
     (`workers/contract/manager.py:118`), so widening that enum would
     silently widen the legal graph.
   - `PoolStatus` (a resource), `PlanStatus` (a document),
     `WorkerCapabilityState` (a probe) and `SettleState` (a merge run)
     are **not** execution lifecycles and stay separate.
   - **Round 2 added the value the first draft missed and two it got
     wrong.** The store writes **`partial`** today —
     `core/workflow_execution.py:346`:
     `"completed" if not errors else ("partial" if successful_results else "failed")` — and `partial` is in **none** of the five source
     enums. It must be in the superset.
     Worse, a naive *union* would also pull in `success`
     (`ExecutionStatus`) and `failure` alongside `completed` and
     `failed` (`WorkerStatus`) — and the store filters on **exact
     string equality** (`core/task_router.py:315-326`). A record
     written as `"completed"` would then be invisible to a filter for
     `"success"`. The superset must therefore **pin the four
     surviving store strings** (`running`, `pending`, `completed`,
     `failed`) as the *store's* vocabulary, and treat `success` /
     `failure` / `partial` as **outcome-trail** vocabulary that Phase 4
     task 4's mapping table owns.
   - The union also changes the *type* of `list_workflows`'s `status`
     parameter — today `core/status.py:118-129` `WorkflowStatus`, which
     **eight live modules import** (`core/task_router.py:54`,
     `core/monitoring.py:21` and `:506`, `core/repository_surface.py:238`,
     `core/resilience.py:17`, `shell/adapter.py:9`,
     `shell/shell_commands.py:8`, `shell/formatters.py:17`,
     `mcp/server_core.py:653`) — and **none of them is in §6**. The
     deprecated re-export module they import from
     (`core/workflow_state.py:5-8`, documented as *"DEPRECATED … No live
     code path should import this module"*) is **deleted**, and the
     eight importers repointed at `core/status.py`.

6. **Workflow state store (§4.2 row 6).** One store per concern, and a
   **store interface** rather than a file swap. `StateManager._persist`
   (`core/task_router.py:217`) rewrites the **entire** JSON file on
   every mutation, **unlocked**, under a **CWD-relative** path
   (`_DEFAULT_STATE_DIR = Path("data/workflow_state")`, `:189`) — so a
   server started from a different directory writes a different
   `workflows.json`, and two concurrent **processes** can lose each
   other's records (§4.5).
   **Round 2 corrected two claims in the first draft.**

   - **`core/state_backends/mcp.py` is not a durable backend to build
     on.** Its own docstring says the substrate it speaks to is
     *"backed by a process-local thread-safe dict"* and that *"All
     writes are fire-and-forget"* — and it is **mahavishnu's own MCP
     server** (`core/bootstrap.py:892-915`). It is an **HTTP self-call
     into the same in-memory dict**: no durability, plus an event-loop
     HTTP hop on the path §2.1 is trying to make faster.
   - **The durable store the repo already has is `core/event_store.py:317`**
     (`EventStore`, PostgreSQL-backed — `core/database.py:28`
     `import asyncpg`, `:194` `asyncpg.create_pool`), and the pool
     lane's own idempotency path already uses it:
     `core/idempotency.py:81` `class IdempotencyStore: def __init__(self, event_store: EventStore)`.
     So the durability work is **not blocked on another plan**.
   - **The substrate has no backend seam to put anything behind.**
     `core/substrate.py:35` imports the `kv_store` **module-level
     singleton** directly, and `put` (`:67`) is **synchronous by
     contract** (`:70-73`) — *"a sync write cannot be an HTTP
     round-trip without blocking the event loop."* Its caller
     `record_workflow_outcome` is likewise sync
     (`core/workflow/outcome_writer.py:54`), called synchronously from
     the async `finalize_workflow_execution`
     (`core/workflow_execution.py:410`). A network-backed store therefore
     **cannot** go behind that facade without changing the contract:
     either `record_workflow_outcome` becomes async and is awaited, or
     the facade grows a background-flush queue with a durability
     acknowledgement. **The task must specify which.**
     **The `WorkflowStore` protocol must be specified, not just named.**
     **Its home is `mahavishnu/core/workflow/store.py`** — the plan named
     `WorkflowStore` as if it already existed; `grep -rn "WorkflowStore" mahavishnu/` is **zero hits**, and §6 now lists the new module.
     The operations are: `create`, `update`, `get`, `list_workflows`,
     `delete`, `update_progress`, `get_completed_count`, `add_result`,
     `add_error`. Two live semantic ambiguities have to be settled:
   - **`update` is a merge in one caller and a whole-record replace in
     another** — `core/workflow_execution.py:349-354` passes four
     fields; `core/backup_recovery.py:311` passes `**workflow`, the
     entire backed-up record. `core/task_router.py:306` does
     `record.update(updates)`. The protocol must say which it is; if it
     is a merge, the restore path must be rewritten, because it relies
     on replace semantics to restore `results` / `errors` /
     `adapter_states`.
   - **`list_workflows` applies `limit` before the caller counts.**
     `core/task_router.py:320-326` returns `workflows[:limit]`, and
     `core/monitoring.py:1012-1020` calls it once per status with
     **`limit=1`** and then does `counts[status.value] = len(workflows)`
     — so **every workflow count in the health feed is 0 or 1**. A
     protocol that freezes that signature freezes the bug.
     **The store's per-mutation cost is the plan's own §2.1 "one that
     bites", and the interface alone does not fix it.** Measured on this
     host: the file is **5,225,297 bytes** with **471** records (**79**
     stuck in `running`), the largest single records **390 KB** each, and
     one `_persist` cycle costs **40.3 ms** of `json.dumps(indent=2)` plus
     **5.7 ms** of `write_text` — **46 ms**, **synchronously, inside an
     `async def`**. The engine lane persists **2 + 2N + 1** times per
     workflow (§4.5), so with the **31** repositories in
     `settings/repos.yaml` a full sweep is **65 whole-file rewrites ≈
     3.0 s of event-loop stall and 339 MB written**, with every MCP tool
     call, WebSocket broadcast and pool dispatch blocked for that window.
     Three changes, all in this task:
   - **A retention policy.** Cap the record count, or TTL, or evict
     `running`-stuck records older than the reaper's 1 h window
     (`core/resilience.py:969`). Task 6b's one-time prune takes the file
     from 5.2 MB to near-empty — but **without a retention policy the
     store regrows to exactly the size that made it the bottleneck**.
     The bound is stated in §2.1 as the *steady state*, not as a
     one-time cleanup.
   - **Halve the fan-out write burst.** `add_result` and
     `update_progress` each persist per repo (`workflow_execution.py:201`
     and `:205-207`); fold them into **one** `update` carrying both
     `results` and `progress`. 65 persists → 33 for N=31.
   - **Move `_persist` off the event loop** — `asyncio.to_thread`, or
     coalesce writes behind a dirty flag and a single flusher task. The
     file size is the *multiplier*; the blocking `json.dumps` of the
     whole store inside an `async def` is the **latency bug**.
     **Do NOT move the outcome writer off the substrate.** The
     `2026-10-31-substrate-calltime-rewire` plan deliberately rebound
     `core/workflow/outcome_writer.py` to the substrate facade
     (`core/substrate.py`), so a sibling component reading
     `workflow-results/{workflow_id}/` through the `mahavishnu_kv_*` tools
     sees the record — a cross-component contract, not a private store.
     The gap is that the substrate's current backend is process-local
     (`core/kv_store.py:87`), so outcomes do not survive a restart.
     **The write-side id validation is specified here, and its failure
     mode is chosen.** The id is validated **at the mint site**, never at
     the write site — the mint site is the only place that can choose a
     valid id. The writer then **rejects and logs without raising**,
     preserving the documented contract at `core/workflow_execution.py:399`
     (*"substrate failures never raise to the producer"*), and an invalid
     id increments the `skipped` counter (`core/workflow/outcome_writer.py:84`).
     A test asserts an invalid id produces a `skipped` increment and **no
     raise**. Validating at the write site and *raising* would fail a
     workflow at **finalization** — after the adapter work is done — and
     the state record might never be finalized.
     **The durable seam's shape is specified, not left open.** The task
     must name: the **backend** (PostgreSQL `EventStore` is the repo's
     existing one), the **credential source** (`~/.config/secrets.env`,
     per the repo's canonical-secret convention), the **transport**, and
     its **authentication**. A durable backend is **not** a self-call:
     the sibling-component read path becomes a **cross-process network
     call** with its own credential, which makes the namespace-permission
     registry load-bearing (Phase 5 task 0) rather than optional.

6b. **Prune the store; do not migrate it.** **Round 2 added this task,
and it is the cheapest fix in the plan.** The store holds **469**
records (5.2 MB, ten of them ~390 KB each), of which **77** are
stuck `running` and **56** carry the `_default` suffix from the CLI
key bug — plus **six** leaked test-fixture ids
(`test_integration_workflow`, `backup_integration_test`, …) sitting
in the *production* file. Because this plan is **forward-only**
(§3 non-goal 10), those records need no migration: **delete them.**
That takes the file from 5.2 MB to near-empty and removes the store's
worst pathology — the 10 × 390 KB blobs that make every whole-file
rewrite expensive. The task must also:

- **Prune before the store-hardening lands**, because the pruning
  write is itself a full-file rewrite.
- **Repoint the reaper**, or the 77 stay invisible forever:
  `_check_stuck_workflows` (`core/resilience.py:969`) filters on
  `status=WorkflowStatus.RUNNING` (`:974`) and
  `core/monitoring.py:513` does too, and Phase 3 task 5 changes the
  enum those filters use.
- **Batch the reaper.** If anyone calls the `heal_workflows` MCP tool
  today it performs up to 75 sequential `update()` calls, each a
  full-file rewrite — **~390 MB of writes**. A batched reaper (one
  persist for N records) is a precondition for enabling it.
- **Pin the store's canonical path.** The CWD-relative
  `data/workflow_state` is the ground of
  `docs/decisions/2026-08-28-cross-repo-fanout-cwd-isolation.md`
  (CWD inheritance is a recorded failure mode), and the repo has a
  canonical XDG path convention (`core/xdg_paths.py`). The store
  must move to it — this is the only place the plan's own
  "CWD-relative" finding gets fixed rather than merely noted.

7. **Remove the `AdapterRegistryConfig` ghost (§4.2 row 10):** delete
   `core/config.py:2000-2051`, the `adapter_registry` field (`:3337`),
   the `adapter_registry:` YAML block, and the untyped `feature_flags:`
   YAML block. Fix `tests/unit/test_workflow_cli.py:102`, which asserts
   an import of a module that does not exist.

8. **Worker wrapper (§4.2 row 7).** **Do not make the adapter own a
   pool.** Two reasons, both structural:

   - Pool selection, scaling, per-`CallerKind` quota, fitness-aware
     routing and the queueing model all live in **`PoolManager`, above
     the pool** (`pools/manager.py:170`, `:424-425`). A pool constructed
     *inside* the adapter is **invisible to `PoolManager`** — so the
     remedy the first draft proposed would *lose* the cross-pool layer
     rather than recover it.
   - `core/bootstrap.py:434-437` derives `app._worker_manager` from
     `worker_adapter.worker_manager`, and `mcp/bootstrap.py:451` skips
     `register_worker_tools` when that is `None`. If the adapter stops
     exposing a `worker_manager`, **nine worker MCP tools silently
     vanish from the server** behind a `logger.warning`, and the
     `workers_running` gauge (`core/app.py:913`) goes to zero.

   Instead: the adapter keeps wrapping `WorkerManager` (the leaf
   substrate it already is); **pool selection and scaling are recovered
   at the lane level** — a workflow stage dispatches through
   `PoolManager.route_task`; and **workflow identity** comes from Phase
   5, minted in the orchestration layer and passed down as an opaque
   correlation id. This preserves the "pool types wrap substrates"
   invariant (`pools/mahavishnu_pool.py:5-12`,
   `docs/pools/POOL_ARCHITECTURE.md:65-91`) and keeps the nine worker
   tools registered.

9. **Fix the execution envelope's *field list and vocabulary* here**
   (two ids, terminal state, exit code, structured payload, cost-basis
   nesting); **Phase 4 task 1 implements it as a Pydantic model** and
   migrates the adapters. Two "define" instructions for one type, with
   Phase 3's version naming no home file, is an unowned decision — this
   preserves the dependency direction (Phase 3 owns the vocabulary,
   Phase 4 owns the migration) and gives the type one home:
   `mahavishnu/core/adapters/base.py`.

**Exit criteria:** `app.adapters` is the only dispatch registry; one
production router; `StateManager` has moved; `UnifiedOrchestrator`'s
capabilities are preserved in `workflow_execution`; the legacy worker
registry still resolves all 43 types; one execution lifecycle with
absorbing terminals; workflow outcomes survive a process restart.

#### Integration Contract

- **Triggered from:** `mahavishnu/core/bootstrap.py:427`
  (`initialize_adapters`) for the registry; `app.execute_workflow_parallel`
  for the state store.
- **Returns to / updates:** `app.adapters`
  (`core/app.py:254`), `app.workflow_state_manager`, and
  `record_workflow_outcome`'s destination (`core/workflow/outcome_writer.py:54`).
- **Demonstrable by:** `pytest tests/unit/core/test_registry_uniqueness.py`
  — asserts on **imports**, not class names: no module imports
  `AdapterType` from more than one of {`core.adapters.base`,
  `core.metrics_schema`}, exactly one production `TaskRouter`, and one
  workflow state store. `python scripts/audit_orphans.py` reports no
  new orphans.
- **Rollback signal:** `audit_orphans.py` reporting a symbol with zero
  callers after the collapse means a deletion went too far; a workflow
  outcome missing after a restart means the store move is incomplete;
  `get_workflow_status` returning `{"status": "error"}` for every id
  means `StateManager` did not move before `task_router.py` was
  reshaped.
- **Observability added:** workflow outcomes become queryable after a
  restart via the workflow state store — the first durable
  observability signal in the workflow lane.
- **Fulfils**: `REQ-C03`.

### Phase 4: One execution envelope, owned spans

**Goal:** a caller does not need to know which substrate ran.

**Tasks:**

1. Define the execution envelope next to `OrchestratorAdapter`
   (`core/adapters/base.py:43`), carrying the fields §4.8 says every
   worker-side protocol converges on: two ids, an explicit terminal
   state, an exit code, and a structured result payload. Model the
   exit-code and payload fields on Pydantic AI's
   `CommandResult(exit_code, stdout, stderr)` and AutoGen's
   `CodeResult(exit_code, output)` — *a non-zero exit is a result, not
   an exception.*

   - **Cost is not in this phase** (§3 non-goal 8). The envelope may carry a
     `cost` field, but nothing populates it yet — and when it is
     populated it must be **nested with an explicit basis**
     (`ExecutionCost(basis, usd, duration_seconds, tokens)`), because a
     worker leg's real cost is wall-clock and a flat `cost_usd` would
     force it into a fictitious dollar figure. A rollup sums only legs
     with the same basis; mixed legs report `cost_usd=None` explicitly.

   - State the relationship to the two envelopes already live:
     `McpErrorEnvelope` (`mahavishnu/mcp/error_envelope.py:8`) at the
     MCP layer and `WorkflowOutcome` (`core/models/persistence.py:47`)
     at the substrate layer. The execution envelope composes the error
     envelope; it does not replace either.

   - **Three fields the envelope must carry, because Phase 6's exit
     criterion is unmeetable without them.** The composition's second
     leg runs with a reduced permission mode and is marked **derived**
     in the span and metric labels — and a label named nowhere is not a
     control. So the envelope carries:

     - `permission_mode: str | None` — the **effective** mode, resolved
       server-side against the per-CLI allowlist
       (`workers/shell_backend.py:105-133`), never `yolo` by default,
       never `danger-full-access`;
     - `permission_mode_opt_in: bool` — whether a human opted into the
       reduced mode, so the record says *who* chose it;
     - `input_derived: bool` — that this leg's input came from an
       upstream leg rather than a human, which is what the span and
       metric labels key on.

     `permission_mode` is also a field on the Phase 1 envelope's
     `TaskControlParams` (§4.11), so the value exists from Phase 1 and
     Phase 4 records it.

2. **Round 2 picks: the boundary converter.** The two options were
   "have all six adapters return it" or "convert at the boundary via
   `ExecutionEnvelope.from_adapter_result(adapter_type, raw)`". The
   first is rejected because it breaks the state store —
   `StateManager.create` does `record["task"] = dict(task)`
   (`core/task_router.py:280`) and `add_result` does `dict(result)`
   (`:342-348`), and **`dict()` on a Pydantic model raises
   `TypeError`**. Changing `OrchestratorAdapter.execute`'s return type
   is an ABI change to a base class with five implementations, and it
   would have to be a *breaking* one.
   **But the converter must be honest, and it cannot be uniform.** The
   six adapters report **six different status vocabularies**
   (`completed` / `failed`; `completed` / `timeout` / `error`;
   `completed`; `completed`; `AgentStatus`; `completed` / `partial`),
   and **five of six have no exit code at all**. The worker adapter
   *has* one (`WorkerResult.exit_code`, `workers/base.py:36`) but
   `core/adapters/worker.py:290-300` **drops it** on the way out — so
   the fix is to carry it through, and to make `exit_code` honestly
   `None` for the five engines that cannot report one. §4.8's rule
   applies: *a success subtype with a missing structured payload is a
   failure* — so the envelope must distinguish "exit code 0" from
   "no exit code", and the plan must **name the adapters the converter
   cannot honestly convert** rather than guessing.

3. **The control plane creates the span — and propagates the context.**
   The first draft said the workflow span is opened "around the repo
   fan-out" — it is not. The `with` block at
   `core/workflow_execution.py:277-280` contains only
   `_ = workflow_span`, so **the span closes at line 280, before the
   `asyncio.gather` at line 299**. The fan-out is covered by **no span
   at all** today; `end_workflow_trace` (`:308`) records the duration
   out-of-band. So per-leg spans are **new coverage**, not
   re-parenting. Open the workflow span around the gather, and create
   one child span per leg carrying `(adapter, terminal_state, exit_code)`.

   **Context propagation is the hard part, and it does not exist yet.**
   A repo-wide search for `traceparent` / `TRACEPARENT` /
   `propagate.inject` returns **no hits anywhere in `mahavishnu/`** —
   `core/observability.py:441-461` calls `start_as_current_span` with
   no carrier. Without propagation there is no tree, only adjacent
   spans. So:

   - inject `TRACEPARENT` / `TRACESTATE` into the **worker launch
     environment** — `workers/shell_backend.py:399-404` already passes
     `env_overrides` into `terminal_manager.launch_sessions(...)`, so
     this is free **in Phase 4**. The first draft named the *Phase 7
     launcher* as the injection point, but Phase 4 lands before Phase 7
     and the launcher does not exist yet; the launcher will simply
     inherit the variables it already passes through for the prompt.
     `core/observability.py:441-461` `start_workflow_trace` calls
     `start_as_current_span` with **no carrier and no `context=`
     parameter**, so the signature must gain one;
   - inject the same context into **each engine's submission path**
     (the Prefect deployment run, the Hatchet run, the Agno agent call)
     — per engine, since each owns its own tracer;
   - record the exporter target as `http://127.0.0.1:4318` per
     `docs/decisions/2026-10-21-otel-substrate-port-ownership.md`.

   A fragmented tree — mahavishnu's parent span in one producer's
   stream, the engine's and the worker's in others, with no shared
   trace id — is **worse than no tree**: Akosha's `search_spans` would
   show three unrelated traces.

4. **Reconcile the three live terminal-state vocabularies.** The
   MCP surface speaks **three** today: the state-store status written
   by `finalize_workflow_execution` (`completed`/`partial`/`failed`,
   `core/workflow_execution.py:346`), the `WorkflowOutcome.status`
   `Literal["succeeded","failed","cancelled"]`
   (`core/models/persistence.py:55`, msgspec-validated at
   `core/workflow/outcome_writer.py:70`), and `WorkflowStatus`
   (`core/status.py:118`). A client that dispatches via
   `trigger_workflow`, polls `get_workflow_status`, then reads
   `workflow_get_outcome_tool` gets **two different terminal states for
   the same workflow** — and `"partial"` maps to `"cancelled"`, so a
   partially-successful workflow is persisted as CANCELLED. One mapping
   table, in one place, and the corruption fixed.

5. **Persist the envelope** into the workflow-state record at
   finalization (`core/workflow_execution.py:426-441`) so
   `get_workflow_status` can return it. Today that tool reads the state
   record, which stores `results` (a list of per-repo adapter results),
   not an envelope — and the first draft's Phase 4 did not list the
   change.

6. **Decide the envelope's position** in `trigger_workflow`'s tool
   return. The existing `"result": result` key means the envelope would
   otherwise be duplicated at two depths; removing it is a MAJOR shape
   change. **Round 2 corrected the arithmetic and dropped the
   deprecation machinery.** The first draft said `1.1.0 → 2.0.0`; but
   Phase 1 already moves the version (`1.1.0 → 2.0.0`), so Phase 4's
   bump is `2.0.0 → 3.0.0`. And because this plan is **forward-only**
   (§3 non-goal 10), there is **no** `DEPRECATED_TOOLS` entry, **no**
   translation shim, and **no** deprecation window — the key is
   removed and the version says so.
   **Round 2 also found a cheaper shape that avoids the break
   entirely.** The response already carries `workflow_id`, `status`,
   `repos_processed`, `successful_repos`, `failed_repos`,
   `execution_time` and `errors` at the top level
   (`mcp/server_core.py:507-516`) — and the envelope's fields are
   essentially those. So the envelope's fields can be added **at the
   top level** and the `"result"` key dropped in the same change, with
   **no** duplicated shape at two depths. That is the design this task
   should pick; the alternative (keeping `"result"` as a duplicate) is
   what the first draft was arguing against, and with no
   compatibility window the duplication buys nothing.

**Exit criteria:** every execution reaches the caller as one envelope;
one span tree covers the fan-out; the three terminal-state vocabularies
agree for one workflow id; `partial` is no longer persisted as
`cancelled`.

#### Integration Contract

- **Triggered from:** `OrchestratorAdapter.execute`
  (`core/adapters/base.py:77`) via `process_single_repo`
  (`core/workflow_execution.py:182`).
- **Returns to / updates:** the `results` list in
  `finalize_workflow_execution` (`core/workflow_execution.py:334`, the
  `successful_results` parameter at `:341`), the persisted
  `WorkflowOutcome` (`core/models/persistence.py:55`), and the OTel span
  tree.
- **Demonstrable by:** `pytest tests/unit/core/test_execution_envelope.py`
  — all six adapters produce an envelope with the same required fields,
  and one workflow id yields the same terminal state from
  `get_workflow_status` and `workflow_get_outcome_tool`.
- **Rollback signal:** an adapter returning a dict without the envelope's
  required fields fails the contract test; a workflow whose
  `get_workflow_status` and `workflow_get_outcome_tool` disagree on the
  terminal state means the mapping table is not wired.
- **Observability added:** one child span per leg under the workflow
  span, carrying `(adapter, terminal_state, exit_code)`; the workflow
  span now actually covers the fan-out it was opened for.
- **Fulfils**: `REQ-C04`, `REQ-C05`.

### Phase 5: The pool lane joins the workflow lane

**Goal:** a terminal-worker dispatch has a workflow id and the same
observability as an engine dispatch.

**Tasks:**

00. **Put the pool lane's record somewhere that is not the
    whole-document store.** **Round 2 replaced both of the first
    draft's options, because neither satisfies §2.1.** The first draft
    offered *"write the record once at completion"* or *"the store gets
    a lock + atomic replace"*. But `StateManager._persist` rewrites the
    **entire** file on **every** mutation — so "once at completion" is
    still a 5.2 MB rewrite per dispatch, and "lock + atomic replace"
    only makes that *safe*, not *cheap*. **Neither option satisfies the
    criterion the plan itself calls "the one that bites".**
    **The option the first draft missed:** the substrate already
    supports **per-record keys with O(1) writes** —
    `substrate.put(f"<namespace>/{key}/", payload)` is a single dict
    insert (`core/kv_store.py:46-48`). A pool dispatch can write
    `pool-dispatch/v1/{workflow_id}/` — **one dict insert, no file
    rewrite, no lock, no contention** — and `get_workflow_status` gains
    a **fallback read** (state store first, substrate second). That
    single change satisfies §2.1, makes the "lock + atomic replace"
    option unnecessary *for the hot path*, and leaves the file store for
    the engine lane.
    **The store-hardening work is still needed** — for the engine lane,
    and for the two-process data-loss vector (§4.5) — but it is no
    longer on the pool lane's critical path. It must specify: a
    **unique temp name** in the same directory (the repo's own rule: a
    fixed-name `.tmp` is a symlink target), `os.replace`, `fsync` on
    file and directory, and an **inter-process** lock (`fcntl.flock`) —
    a `threading.Lock` is useless when the MCP server and a CLI are the
    two writers.
    `pool_route_execute` is the path `CLAUDE.md` § Tool Preferences tells
    every agent to use; adding a full-file-rewrite write to it would
    regress the documented ~200–500 ms routing overhead.

    **The new namespace must be registered against a permission in the
    same change, or it is forgeable.** `mahavishnu/mcp/tools/kv_tools.py:58-62`
    holds the **only** gate:

    ```python
    _NAMESPACE_READ_PERMISSIONS: tuple[tuple[str, Permission], ...] = (
        ("approval-history/", Permission.READ_APPROVAL),
        ("webhook-ingress/", Permission.READ_WEBHOOK),
        ("workflow-results/", Permission.VIEW_WORKFLOW_STATUS),
    )
    ```

    `_owning_permission(key)` (`:68-77`) decides whether a key needs a
    domain-specific read permission, and `_is_write_protected(key)`
    (`:103-113`) decides whether it may be written through the public
    surface at all. **`pool-dispatch/v1/` is in neither list**, so with
    the namespace unregistered:

    - `mahavishnu_kv_get("pool-dispatch/v1/<id>")` needs only the base
      `READ_ECOSYSTEM_STATE` — **not** `VIEW_WORKFLOW_STATUS` — so any
      principal holding the base read permission can read every pool
      dispatch record (prompt digest, task class, caller kind, state);
    - `mahavishnu_kv_put("pool-dispatch/v1/<id>", …)` is **not** write-
      protected, so a principal holding `WRITE_ECOSYSTEM_STATE` can
      **forge** a pool dispatch record — and Phase 5 makes that record a
      first-class workflow identity that `get_workflow_status` resolves.
      The same change registers `workflow/v1/` (the engine lane's key,
      `core/repository_surface.py:72`) against `VIEW_WORKFLOW_STATUS`; it
      has the same gap today.
      **The pool workflow id is validated before the substrate write**,
      exactly as the outcome writer must be — `validate_workflow_id`, from
      its new home `core/workflow/id_guard.py`.
      **One record, not two.** Phase 7 task 1a adds a second per-dispatch
      record (the pool-owned dispatch record with `dispatch_id`, `state`,
      `terminal_state`, `settled_at`). Two unbounded entries per dispatch
      in a store with no eviction contradicts §2's *"one of each"*. The
      pool's dispatch record **carries** the `workflow_id` — one key,
      `pool-dispatch/v1/{workflow_id}/` — and the substrate's `put` gains a
      `ttl` parameter (the backend underneath already has one:
      `core/state_backends/mcp.py:212`), with `ProcessLocalKV` bounded by
      an `LRUCache(maxsize=1024)` (the repo's own precedent:
      `core/concurrency_gate.py:50`).

01. **Mint the workflow id before the selector gate**, so it exists on
    **every** return path. **Round 2 replaced the first draft's
    inventory, which was wrong.** AST enumeration of `pool_route_execute`
    (`mcp/tools/pool_tools.py:742-1126`) yields **14** returns — L788,
    L793, L844, L865, L874, L889, L900, L951, L1060, L1092, L1098,
    L1100, L1111, L1116 — of which **13** are bare status dicts (only
    **L1060** returns the dispatch result). The first draft cited
    "790, 797, 846, 862, 884, 900, 955, 1010", of which only **884** is
    a return; 797 is a `try:`, 846 a comment, 900 and 955 `raise`s, and
    1010 a dict key inside a `logger.exception`. It also **missed the
    worktree-conflict path** — `{"status": "worktree_conflict", ...}`
    at **L951-952** — the one path where the dispatch never ran. The e2e
    test the plan drives would have been written from those numbers and
    **silently skipped the worktree-conflict path**.
    **The plan's own line list was wrong by 5–6 lines** (it cited L783,
    L788, L839, L860, L869, L884, L895, L946, L1049, L1081, L1087,
    L1089, L1100, L1105) — the *count* of 14 and the shape were right,
    the numbers were stale, and the e2e test would be written from them.
    So a client doing `result["workflow_id"]` gets a `KeyError` on the
    rate-limited and invalid-selector paths. The idempotency-duplicate
    path (`{"status": "duplicate", "result": cached}`, **L889**) must
    return the **original** id, surfaced at the top level. The pool task
    dict is built at **L809-811** (`{"prompt": prompt}` — **no `repos`**
    and no `count`), which is why the merged lane must resolve
    `count = 1` when `repos` is empty.
    **And the rejection paths must not write a record.** Minting an id
    is free; *writing* one is the expensive part (Phase 5 task 0). A
    dispatch that was rejected before it started must answer
    `get_workflow_status` with a **terminal, non-`not_found`** status
    (e.g. `{"status": "rejected", "reason": "rate_limited"}`) — not
    `not_found`, which reads as "never existed".

02. **Give the pool workflow record the fields
    `get_workflow_status` reads** (`mcp/server_core.py:609-621`): set
    `task["type"]` (e.g. `"pool_dispatch"`), populate `results`, and set
    a terminal `status` on completion. Otherwise the demonstration
    "passes" while reporting `task_type: "unknown"`,
    `repos_processed: 0`, `results_count: 0` — the surface-health
    illusion.
    **Round 2 found that Phase 5 cannot write a record at all without
    a wiring change the first draft omitted.** `get_workflow_status`
    reads `self.app.workflow_state_manager.get(workflow_id)`
    (`mcp/server_core.py:585`), but the pool tool block has **no path**
    to that store: `register_pool_tools(mcp, pool_manager)`
    (`mcp/tools/pool_tools.py:278-281`) takes only the server and the
    `PoolManager`, and `PoolManager.__init__`
    (`pools/manager.py:146`) takes no app and no store. So the task must
    include threading the store (or the Phase 3 `WorkflowStore`) into
    `register_pool_tools` / `PoolManager` and into `mcp/bootstrap.py`'s
    `_register_pool_block`. **The `workflow_id` must be minted in the
    orchestration layer** — the plan's own §9 Temporal model — and
    passed down as an opaque correlation id for the substrate to echo.
    Also: setting `task["type"] = "pool_dispatch"` changes the
    routing-decision audit's `task_class` from `"unknown"`
    (`pools/manager.py:262-268`) — a behaviour change the first draft
    did not mention.

03. **Persist a redacted summary, not the prompt.** The pool task is
    `{"prompt": prompt, "timeout": timeout}`
    (`mcp/tools/pool_tools.py:804-806`), and the prompt routinely carries
    repo contents, diffs and file bodies. `StateManager.create` stores
    `dict(task)` verbatim (`core/task_router.py:280`).
    **Round 2 removed the first draft's alternative, because it would
    have written the prompt to disk in full.** The fallback was *"or
    pass it through the existing helper"* — but
    `core/task_audit.py`'s `SENSITIVE_FIELDS` (`:79`) is
    `{"description", "metadata", "tags"}` and its `SENSITIVE_KEYS`
    (`:86`) are credential names; **the string `prompt` appears
    nowhere in that file**. Passing `{"prompt": "…"}` through it
    returns the prompt verbatim — the exact outcome the task exists to
    prevent. **Persist a summary — prompt length, digest, task class,
    caller kind — and that is the only option.**

04. **Surface the id in `pool_monitor`.** `pool_monitor` returns
    `pool_manager.aggregate_results(pool_ids)`
    (`mcp/tools/pool_tools.py:613-621`); the settled-is-final rule in
    Phase 7 must be enforced at that aggregate layer, not only at the
    dispatch record.

05. **The pool lane gets the engine lane's repository boundary — this is
    not a choice, it is a task.** The engine lane validates every repo
    path (`core/workflow_execution.py:116-129`) and enforces
    `Permission.EXECUTE_WORKFLOW` per repo (`:131-147`); the pool lane
    has no equivalent, resolving the worktree from the *prompt text*
    (`mcp/tools/pool_tools.py:931` — the plan cited `:925`; the call is
    at `:931`). Phase 5 elevates the pool lane to a first-class workflow
    producer, so the widest lane cannot keep the narrowest controls.
    The chain is: **repo nickname → path → `validate_path(path, app.config.allowed_repo_paths)` → `Permission.EXECUTE_WORKFLOW`**,
    matching the engine lane exactly.
    **This task is sequenced AFTER the §4.2 row 11 allowlist fix**
    (Phase 3 task 3a below). The plan's own row 11 says *"the boundary
    must be fixed first, or the pool lane is joined to a placeholder"* —
    and the first draft then joined the pool lane anyway. If the answer
    were "the pool lane is deliberately outside", the compensating
    control would have to exist; **it does not exist today**.

06. **Do not repoint `tasks_handoff_to_workflow` onto the pool lane.**
    The handoff is bound to the **workflow** lane's semantics —
    `mcp/server_core.py:1516` binds
    `workflow_dispatch_fn=self._dispatch_task_workflow`, and the typed
    `MHV-102 / WorkflowNotReturnedError` contract and the
    `task.handoff_orphan` sweeper depend on the repo fan-out, the
    outcome store and the durable state. After Phase 5 the pool lane
    *looks* like a first-class workflow producer, and a maintainer
    "simplifying" the handoff onto it would silently drop all three.
    Fix the stale docstring at `mcp/tools/tasks_handoff.py:13` in the
    same change — it already mis-describes step 2 as
    `pool_route_execute(prompt=task.content)`.

07. **The workflow id must satisfy the shared two-repo pattern.**
    `mcp/tools/_workflow_id_guard.py:21` defines
    `^[A-Za-z0-9._-]{1,128}$`, and session-buddy mirrors it byte-for-byte
    with the comment that *"the two repos must agree on what a workflow
    id is, otherwise a value that one side accepts would be rejected (or,
    worse, used unsafely) by the other."* Both sides forbid `.`/`..`
    segments because the id is spliced into
    `workflow-results/{workflow_id}/`. The proposed ids
    (`wf_<hex>_terminal`, `wf_<hex>_composition`) are pattern-safe —
    but any shape change requires a **coordinated session-buddy change**.

08. **Decide the pool lane's identity vs the existing
    `execution_id`.** `pool_tools.py:919` mints an `execution_id` that
    is not surfaced in the response; the worktree branch is named
    `f"feature/{execution_id}-{uuid4().hex[:8]}"`. State whether
    `workflow_id` replaces or derives from it, and surface it under a
    distinct key if it stays distinct.

09. **Keep the routing semantics untouched.** The decision-adapter
    plan's Phase 1 makes this tool route live through the `decision`
    category, gated on a **7-day disagreement test**
    (§4.12.1). This plan adds identity, not routing — and must not
    schedule against a moving target.

10. **Register `pool_route_execute` in `TOOL_VERSIONS`.** It is
    **absent** (`mcp/tool_versions.py:71-78` registers the other seven
    pool tools but not this one), so it has no version to bump and is
    invisible to `discover_tools` — it appears in neither
    `loaded_tools` nor `not_loaded_tools`. Add it (and `pool_spawn` /
    `pool_bootstrap`, the same class of gap) while here.
    **Round 2 widened the class from three tools to nine.** The
    registered-but-unversioned tools are `pool_route_execute`,
    `pool_spawn`, `pool_bootstrap`, **`tasks_handoff_to_workflow`**,
    `audit_health`, `cross_repo_search`,
    `mahavishnu_dispatch_specialist`, `mahavishnu_list_specialists` and
    `mahavishnu_get_publish_url`. `tasks_handoff_to_workflow` is the
    task system's **only** dispatch edge (CLAUDE.md § "Task System
    (Bodai)") and is invisible to the fleet's discovery tool. Register
    all nine, and add a **registry-parity test** that fails when a
    registered tool has no `TOOL_VERSIONS` entry — so the class cannot
    grow again.
    **The version number:** because the tool has been shipping
    **unversioned** and this plan is forward-only (§3 non-goal 10),
    there is no shipped contract to record — so register it at
    **`1.0.0` in the same change that adds the `workflow_id`**, and
    `2.0.0` if the response shape also loses a field. The first draft
    put this task *last*, after the shape had already changed, which
    would have left the registry describing a shape that never shipped.
    **Two other facts about the tool's surface the first draft
    omitted:** its `"Returns:"` docstring (`pool_tools.py:765-775`)
    documents **5** status values while the wire carries **8** —
    `error`, `duplicate` and `worktree_conflict` are undocumented — and
    the tool is **STANDARD-tier**, not always-on
    (`mcp/tools/profiles.py:102`, `:124`; absent from
    `MINIMAL_REGISTRATIONS` `:78-98`), so a MINIMAL deployment has no
    dispatch lane at all. The docstring must be rewritten to the full
    status set, and the tier stated.

**Exit criteria:** every `pool_route_execute` response carries a
`workflow_id`; `get_workflow_status` resolves it and reports real
fields; the prompt is not persisted verbatim; the pool lane's latency
has not regressed.

#### Integration Contract

- **Triggered from:** `mcp__mahavishnu__mahavishnu_pool_route_execute` →
  `pool_manager.route_task` (`mahavishnu/pools/manager.py:663`).
- **Returns to / updates:** `app.workflow_state_manager`,
  `pool_manager.aggregate_results` (`pools/manager.py`), the
  `workflow_id` field of the tool's response, and the OTel span tree.
- **Demonstrable by:** `mahavishnu demo pool-mahavishnu` prints a
  `workflow_id`; `mcp__mahavishnu__mahavishnu_get_workflow_status` with that id
  resolves and reports a non-`unknown` task type;
  `pytest tests/integration/test_pool_route_execute_e2e.py` asserts
  every return path carries the id.
- **Rollback signal:** a `pool_route_execute` response with no
  `workflow_id` means the lane was not joined; `pool_route_execute`
  latency regressing past the stated ~200–500 ms routing overhead means
  the workflow id is being created on a hot path it should not be.
- **Observability added:** pool dispatches become countable by
  `mahavishnu.workflows.total{adapter="worker"}`.
- **Fulfils**: `REQ-C06`.

### Phase 6: Composition — engine leg and worker leg

**Goal:** one workflow, two substrates, one identity.

**Tasks:**

1. **Extend the conductor — do not build a second executor. Round 2
   overturned this task.** The first draft said *"This is the piece
   that does not exist"* and *"mahavishnu does not need its own DAG
   engine."* **Both are false**: the repo **shipped** a DAG composition
   executor (§4.15) — `core/conductor.py`'s `plan()` / `emit_node()` /
   `_dispatch_dag_waves()` / `emit_flow()`, backed by
   `core/capabilities.py`, `core/conductor_types.py`,
   `engines/emit_node_dispatch.py` and
   `tests/integration/conductor/`. `emit_flow()` compiles the DAG into
   a Prefect flow with `task.submit(..., wait_for=[upstream_future])` —
   **dependency-ordered data flow across adapters**, which is exactly
   what the first draft proposed to invent.
   **The real gap is precise:** the conductor's DAG threads **engine
   legs only**, its downstream prompt synthesis is an explicit
   placeholder (`core/conductor.py:222-227`), and its MCP entry point
   is a **one-line stub** — `execute_capability`
   (`mcp/tools/capability_tools.py:362`) returns `status="planned"`,
   with its own docstring saying *"Actual dispatch lands in Phase 4
   (per-engine dispatch modules)"*.
   [Capability Phase 4 Closure, Phase 1](2026-11-22-worker-capability-phase4-closure.md#phase-1-every-adapter-type-can-run-a-node) owns the worker emitter,
   its registration and enum coverage. Consume that emitter here:
   **turn `execute_capability`'s `status="planned"` into real dispatch
   and own the sequencing, workflow identity and span tree.** The fallback chain is still not data flow — that observation
   stands, and it is why the conductor's DAG is the right home rather
   than the fallback chain.
   This remains **distinct** from the multi-task batch loop ported from
   `UnifiedOrchestrator` in Phase 3: a batch runs N independent tasks,
   each with its own fallback; a DAG threads one into the next.

2. **Each stage names its adapter explicitly; the router is not
   consulted inside a stage.** The router selects *within* a stage
   (a stage may have its own fallback chain); it never selects *across*
   stages (§4.13). Without this rule, "prefect by default" and
   "terminal-pax" (or transitional `terminal-claude`) are two different
   selection mechanisms and the composition is not the thing the plan
   describes.

3. **Failure policy:** a failed stage **aborts** the sequence, and the
   workflow reports **which** stage broke. `stage_index` and
   `stage_count` go into the envelope's identity fields.

4. **Reuse the threading** from `demo workflow-pi-then-local`
   (`cli/demo_cli.py:4098-4108`), where stage one's output is folded
   into stage two's prompt — but promote it **with its discipline**.
   The demo's threading is a **string splice, not a data-flow
   contract**: `pi_result.get('output', '')` has a **silent
   empty-string default**, so a stage 1 that produced no output yields
   a *successful but empty* stage 2 — §4.8 item 4's failure mode, in
   the very code the plan wants to promote. **Stage one's output must
   be required**: missing or non-string output ⇒ stage 1 fails ⇒ stage
   2 does not run.

4a. **A sequence is a linear list of stages: no branching, no fan-out,
no cycles.** State it as an invariant and pin it with a test —
otherwise "a sequence, not a second DAG" is unenforceable, and the
executor grows a DAG the moment someone needs a conditional.
The demo's own code treats stage-one output as untrusted: it wraps
it in `shlex.quote` and an allowlisted command, with a comment
saying so. The composition must:

- treat stage-one output as **untrusted data** — delimited and
  labelled as quoted content, never concatenated into the
  instruction region;
- **size-cap** what is folded across;
- deliver it as a **prompt, never as a command** — the executor
  reuses the pool's existing env-var / `shlex.quote` delivery;
- run stage two with a **reduced permission mode** whenever its
  input is derived, unless the operator opts in — and record the
  opt-in. **Round 2 found that this control is unimplementable as
  written**, so it needs an explicit plumbing task: there is **no
  per-dispatch permission-mode path** today.
  `workers/manager.py:412-433` `_resolve_permission_mode` reads
  **settings only**, and `:500-506` constructs
  `ShellWorker(..., permission_mode=...)` while **ignoring
  `kwargs`**. `submit_workers`' `runtime_kwargs` (`:320-326`,
  `:349`) is forwarded only into the **Shepherd** branch (`:507`) —
  so `submit_workers(..., runtime_kwargs={"permission_mode": "plan"})` is **silently dropped** for a RuntimeKind.SHELL worker (`terminal-pax` / transitional `terminal-claude`).
  The leaf is ready (`ShellWorker.__init__(permission_mode=…)`,
  `resolve_permission_mode(config, override)`); the plumbing is not.
  The task must therefore add: (a) the SHELL branch of
  `_create_worker` forwards `permission_mode`; (b) the envelope
  carries a per-task `permission_mode`; (c) the value is mapped to the
  selected worker's own contract — for Pax, its `{full, auto, read-only}`
  permission vocabulary, not Claude's `acceptEdits`/`--permission-mode`;
  and (d) the "record the opt-in" has a named destination (the Phase 4
  envelope and the Phase 4 span/metric labels). **Without this, the exit criterion
  below is unmeetable** — and a "reduced permission mode" that
  silently does nothing is worse than no such control, because the
  plan would be claiming it.
- mark the second leg's input as **derived** in the span and metric
  labels, so an operator can tell an injected leg from a direct one.

5. **Keep the executor *one* DAG, not two.** The first draft said
   *"mahavishnu does not need its own DAG engine"* — but the repo
   already has one, and it is the right one (§4.15). The corrected
   rule is the opposite: **there is exactly one DAG engine
   (`core/conductor.py`), and Phase 6 extends it.** Prefect's presence
   in the stack is a *reason* the conductor should compile to a Prefect
   flow, not a reason to avoid the conductor.

6. Add `demo workflow-engine-and-worker`: an engine leg (prefect by
   default) produces a task, a `terminal-pax` pool (or configured
   transitional `terminal-claude` until the pilot) executes it, both legs
   narrated as stages under one workflow id.

**Exit criteria:** one execution id, one span tree, one envelope
across both legs; the worker leg's prompt contains the engine leg's
output; a failed stage aborts the sequence and names its index; the
derived input is capped, delimited, and the second leg runs with a
reduced permission mode.

#### Integration Contract

- **Triggered from:** `mahavishnu demo workflow-engine-and-worker`;
  the executor is called from `app.execute_workflow_sequence`.
- **Returns to / updates:** the workflow state record and the outcome
  written by `finalize_workflow_execution`.
- **Demonstrable by:** `pytest tests/unit/core/test_workflow_sequence.py`
  — stage two's input contains stage one's output; the demo prints one
  `workflow_id` and one span tree; a failed stage aborts and reports
  `stage_index`.
- **Rollback signal:** two workflow ids for one composition means the
  legs did not share identity; a stage running before its predecessor
  settled means the sequence is not ordered; a workflow reporting no
  stage index means the envelope's identity fields were not extended.
- **Observability added:** one span per stage under the workflow span,
  with the stage's adapter, index, and input/output byte counts, and a
  `derived_input` marker on stages whose input came from a prior stage.
- **Fulfils**: `REQ-C07`.

### Phase 7: Dispatch trustworthiness

**Goal:** a one-shot dispatch is *settled* or it is *not done* — never
inferred from a process exit.

**Tasks:**

1. **Introduce a pool-owned dispatch record, then make settled final.**
   **Round 2 split this task, because the first draft's version has
   nothing to enforce on.** `pool_manager.aggregate_results`
   (`pools/manager.py:1343-1399`) returns
   `{pool_id: {"memory_count": int, "status": PoolStatus.value}}` —
   **per pool, not per dispatch**. There is no dispatch id, no dispatch
   state, and nothing persisted: the pool's per-dispatch result is a
   **transient dict** returned by `MahavishnuPool.execute_task`
   (`pools/mahavishnu_pool.py:307-314`), and the only persistent pool
   trace is the routing-decision audit (`pools/manager.py:246-290`),
   which has no dispatch id and no state field. `route_task` is
   **synchronous** (`pools/manager.py:836`) — there is no "dispatched"
   interval at all.
   So the task is two tasks: **(1a)** introduce a pool-owned dispatch
   record (`dispatch_id`, `state`, `terminal_state`, `settled_at`)
   written by the pool, and surface per-dispatch states so the rule is
   enforceable and testable; **(1b)** enforce settled-is-final at the
   aggregate layer.
   The plan also asserts *"the pool is the single writer of a
   dispatch's state"* — **today the worker writes its own status**
   (`workers/shell_backend.py:411` `self._status = WorkerStatus.RUNNING`;
   `:683` `CANCELLED`). Moving that ownership is exactly what §4.13's
   state-ownership rule requires, and it is what (1a) does.

2. **Parse the selected worker CLI's own result contract rather than
   trusting the exit code alone.** The forward worker is `terminal-pax`;
   Claude's `stream-json` result frame belongs to the transitional worker
   only and is not the forward contract. For Pax, consume the result
   contract exposed by the Pax worker/plugin (final text, usage and exit
   reason; the 2026-12-15 decision records the result-file approach) and
   treat a missing structured result or non-success status as a failure even
   when the process exited 0. §4.8's rule: *a success subtype with a missing
   structured payload is a failure.*

3. **The readiness handshake.** Move the launch protocol out of the
   command string and into a **generated launcher** next to the prompt
   file. The launcher reads the prompt into `MAHAVISHNU_PROMPT`,
   exports it, emits `__MAHAVISHNU_READY__` with the prompt's byte
   count, then `exec`s the registry command. The dispatch stays
   `DISPATCHED` until READY arrives, then becomes `RUNNING`. A
   readiness timeout is a **failure**, not a hang.
   **The READY marker rides a FILE, not the pane — and this is a
   performance requirement, not a style preference.** A one-shot
   dispatch has **no readiness wait today**
   (`workers/shell_backend.py:466-467` goes straight to
   `_await_completion`), so the handshake adds a *new wait phase* to
   every dispatch. The completion poll runs at
   `_POLL_INTERVAL_SECONDS = 1.0` (`shell_backend.py:59`) and each poll
   is a **`tmux capture-pane` subprocess**
   (`workers/contract/tmux_adapter.py:347`). Polling the pane for
   READY therefore adds **~0.5 s mean / up to 1.0 s** to every
   dispatch's observable latency, plus one extra subprocess spawn per
   poll interval per in-flight worker (10 concurrent workers ⇒ 10
   extra spawns/second, sustained). The marker is emitted by the
   launcher *immediately before* `exec`, so the wait adds latency
   without adding information.
   **The codebase already has the exact pattern**: `mkstemp` with mode
   0600 in a private directory (`workers/shell_backend.py:387-397` for
   the prompt and stderr files). The launcher writes the READY line —
   **and the prompt digest** — to a per-dispatch file, and the worker
   polls **that file** at ~25 ms instead of the pane at 1.0 s: ~40×
   fewer polls and ~1 s less latency. The file is the launcher's
   *first* write, so it is present before the CLI starts.
   **The §2.1 budget must then be restated in the quantity that is
   actually experienced.** "The pool lane's documented ~200–500 ms
   routing overhead must not grow" measures `route_task`'s selection
   work (`pools/manager.py:663-838`) — **not** completion-detection
   latency, and the pool's own instrumentation labels the *whole
   dispatch* as "observed wait" (`pools/manager.py:835-837`,
   `observed_wait_s = time.monotonic() - route_start_mono`), which
   includes the entire worker execution. A regression that adds 1 s to
   every dispatch passes the stated budget. The budget becomes
   **p50/p95 wall-clock from `pool_route_execute` entry to
   `status: settled`**, with "routing overhead" as a secondary metric,
   and a second row for **poll subprocess spawns per dispatch**. The
   baseline is measured **before** Phase 5, and the rollback signal is
   `p95 > pre-change p95 + 50 ms`.
   **The launcher inherits the session environment; it does not scrub
   it.** Round 2 recorded this explicitly because another plan depends
   on it: a per-dispatch variable reaches the CLI through the *session*
   environment, and the launcher must pass that environment through to
   the command it `exec`s. The existing mechanism already does this and
   needs no new allowlist:

   - `mahavishnu/terminal/manager.py:366-367` — `env = {**env, **env_overrides}`: an **overlay** on the inherited environment, not
     a replacement and not an allowlist.
   - `mahavishnu/workers/contract/tmux_adapter.py:97-117`
     `_build_env_args` — the per-dispatch variables become
     `tmux new-session -e KEY=VAL` pairs, which **add** to the session
     environment. The only policy on the name is a **shape regex**,
     `re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key)` — not a list of
     permitted variables — so any `MAHAVISHNU_*` name passes without a
     code change.
   - `MAHAVISHNU_PROMPT_FILE` already rides this exact path today
     (`workers/shell_backend.py:375`), so the launcher inherits it
     unless it explicitly clears the environment — which it must not.
     **What the launcher must export, and what it may merely inherit.**
     A variable the launcher **creates** (assigns in the script) must be
     `export`ed, because a plain shell assignment does not cross the
     `exec` boundary. A variable the launcher **inherits** from the
     session environment needs no `export` at all — it is already in the
     environment, and therefore already marked for export. Verified:
     an inherited variable survives `exec` unchanged, while a shell
     assignment without `export` does not. So `MAHAVISHNU_PROMPT` is
     exported (the launcher creates it, from the prompt file), and any
     other `MAHAVISHNU_*` variable the launcher does not create is
     inherited and passes through for free. This is a deliberate rule, not
     an accident of the current implementation — another plan's
     per-dispatch variable depends on it.

   **What the launch protocol does to `PATH` — a behaviour the rewrite
   must not inherit silently.** The registry commands are **login
   shells** (`sh -lc '…'`), and a login shell reads `/etc/profile`,
   which on macOS runs `eval \`/usr/libexec/path_helper -s\`` (`/etc/profile:3-4`). `path_helper`**reorders**`PATH`: the system directories (`/usr/local/bin`, `/usr/bin`, …) move to the front and the inherited entries are **demoted** behind them. Measured on this host, the **set** of directories is unchanged — 26 before, 26 after, none absent and none added, and entries that **do not exist** are preserved exactly like existing ones. The only changes are the **order** and the collapse of duplicate entries. The consequence is therefore **resolution, not membership**: the repository's `.venv/bin`is still on the`PATH`, but it now sits far behind `/usr/local/bin`— position 16 in the measured session. The exact position depends on the inherited`PATH`; what is invariant is that the system directories come first. So a worker dispatch resolves `pytest`and`ruff` to **`/usr/local/bin/*`** — the system copies — while the repository's own gate (`crackerjack run -v -f`) resolves them to the pinned `.venv/bin/*`. The two disagree, and the direction is not uniform: the system `ruff`is *newer* than the pinned one. **The trap in measuring this is checking membership instead of order.** "Is my directory still on`PATH`?" answers yes for every inherited entry, so a membership check cannot detect the problem at all — the whole failure is invisible to it, which is exactly why *resolution* rather than *membership* is the consequence worth naming. A probe that inspects only the front of the path makes the same mistake visible but misdiagnoses it ("replaced" rather than "reordered"). Read the whole path, and compare as a *set*. **Exported environment variables are unaffected** — `PATH`is the only thing the login shell rebuilds, so the prompt and any other`MAHAVISHNU\_\*`variable cross the`exec\` intact. That is what makes
   the env-var contract above safe.
   Phase 7 rewrites this protocol, so it must **state** which
   resolution it preserves rather than inherit one silently. The three
   options are named in §9; this plan does not choose (§9's fourth
   deferral).

   **A per-dispatch value belongs in an environment variable, not in a
   command-template placeholder.** The template's `{prompt}` placeholder
   is the one that raises
   (`workers/shell_backend.py:172-179`); an *unrecognised* placeholder
   would not raise, it would fall through **unsubstituted** and reach
   the CLI as literal text — a silent failure on the dispatch path.
   `render_command` has no general placeholder mechanism, so a new
   placeholder would require growing one; an env var requires nothing.
   The launcher is a new artifact on the trust path, so it must be
   held to the same standard as the prompt file:

   - created with `tempfile.mkstemp` (**O_EXCL**, mode **0600**) in the
     same private directory as the prompt file, and removed with it —
     the repo already documents why (`workers/shell_backend.py:387-392`:
     *"a fixed pathname in a shared directory is a symlink target"*, and
     the default umask would make it world-readable);
   - invoked as `sh <launcher>`, not executed, so it need not carry the
     execute bit;
   - **the stderr decision must be made against the *registry*
     command, not the rendered string.** Today
     `workers/shell_backend.py:393` checks
     `if STDERR_PATH_ENV_VAR in command:` on the **rendered** command,
     and that is the *only* trigger for creating the per-invocation
     stderr file (`:394-396`). With the launcher, the string handed to
     `terminal_manager.launch_sessions` becomes `sh <launcher>` — which
     does **not** contain `MAHAVISHNU_STDERR_PATH` — so the file would
     never be created, the CLI's stderr would silently go to
     `/dev/null`, and the failure diagnostic at `:591` / `:607-610`
     would be lost. `tests/unit/workers/test_shell_command_safety.py:334-343`
     asserts `STDERR_PATH_ENV_VAR in command` and would fail. The
     check must move to `self.config.command` (the registry entry)
     rather than the rendered string;
   - generated **only** via `render_command()` +
     `resolve_permission_mode()`, never by string-formatting the
     registry command — `render_command` raises if a `{prompt}`
     placeholder reappears (`shell_backend.py:172-179`), and
     `resolve_permission_mode` bounds the substituted mode against the
     per-CLI allowlist (`shell_backend.py:105-133`);
   - **`render_command`'s current contract is hardcoded and
     two-placeholder**: it substitutes `{permission_mode}` and *raises*
     on `{prompt}` (`shell_backend.py:136-185`) — there is no general
     placeholder mechanism, and the prompt deliberately does **not**
     ride as one (it rides as `MAHAVISHNU_PROMPT`, referenced by the
     command as `"$MAHAVISHNU_PROMPT"`). **Phase 7 must not silently
     grow a third placeholder**: a per-dispatch value belongs in an
     env var, following the prompt, so the launcher's contract stays
     "the prompt file path, the validated registry command, and the
     environment" — not "the registry command, plus whatever the last
     change wanted to interpolate";
   - containing **no caller-supplied text** — only the prompt file path
     and the validated registry command;
   - with the *"no `;` outside the known separators"* assertion from
     `tests/unit/workers/test_shell_command_safety.py:105-120`
     re-pointed at the launcher's contents. **That test file is
     currently in the plan's blast radius and was missing from its
     Required Code Changes.**
   - an `exec` failure (e.g. `ARG_MAX` on a very large prompt)
     surfacing as a **distinct** failure, not as a readiness timeout —
     a launcher that dies before `exec` produces no READY, and the
     timeout diagnosis would misattribute an argv-size failure to the
     CLI.

4. **Prompt delivery fidelity — not an integrity guarantee.** The
   worker computes the sha256 of the prompt it wrote; the launcher
   computes the sha256 of **what it actually read** and reports it.
   Two specifics:

   - The digest must pin the **exported string**, not the file.
     Command substitution strips trailing newlines
     (`shell_backend.py:180-185`), so the CLI's argv is the file bytes
     *minus* trailing newlines; hashing the file would make the check
     pass while the CLI received different bytes. Record the hashed byte
     length alongside the digest.
   - **State the threat model**: this catches truncation, partial
     writes, and wrong-file mix-ups. It does **not** defend against a
     malicious caller (the caller chooses the prompt), against prompt
     injection through repo content, or against a compromised host. The
     digest rides the same pane the supervised CLI writes to, so it is
     **advisory** — never the basis for "the prompt was authentic".
     Where no portable hashing tool exists, the marker says
     `sha256=unavailable` and the worker records
     `delivery_fidelity: "unverified"` rather than reporting a pass it
     did not perform.

5. Use the **execution vocabulary chosen in Phase 3** — *not* a new
   `DispatchState` in `pools/base.py`. The name is already taken by an
   unrelated concept at `mahavishnu/jot/fold.py:54`, and `pools/base.py`
   carries no dispatch state today.

**Exit criteria:** a CLI that exits 0 with `is_error: true` is reported
FAILED; a settled dispatch stays settled across a later poll and across
`pool_monitor`; a launcher that exits before READY yields FAILED with a
readiness error, not a timeout; a truncated prompt file is detected and
reported as `delivery_fidelity: "mismatch"`.

#### Integration Contract

- **Triggered from:** `mcp__mahavishnu__mahavishnu_pool_route_execute` →
  `MahavishnuPool.execute_task` (`pools/mahavishnu_pool.py`);
  `ShellWorker.start` and `ShellWorker._await_completion`
  (`workers/shell_backend.py`).
- **Returns to / updates:** the dispatch's state in the pool's dispatch
  record, the aggregate view in `pool_manager.aggregate_results`
  (`pools/manager.py`), and the `status` field of the
  `pool_route_execute` response.
- **Demonstrable by:**
  `pytest tests/unit/workers/test_shell_launcher.py`,
  `pytest tests/unit/pools/test_dispatch_states.py`, and the re-pointed
  `tests/unit/workers/test_shell_command_safety.py`.
- **Rollback signal:** a `pool.dispatch.settled` for a dispatch that
  never logged `pool.dispatch.ready` means the handshake was bypassed; a
  dispatch reporting `delivery_fidelity: "unverified"` on a host that
  has `shasum` means the check silently stopped running.
- **Observability added:** `pool.dispatch.ready` (carrying `pool_id`,
  `worker_id`, `prompt_bytes`, `ready_latency_seconds`),
  `pool.dispatch.settled` (carrying `state`, `exit_code`,
  `duration_seconds`), and `pool.dispatch.fidelity` (carrying
  `prompt_sha256`, `delivery_fidelity`).
- **Fulfils**: `REQ-C08`, `REQ-C09`, `REQ-C10`.

### Phase 8: Demos and documentation

**Goal:** the demos are the surface, and they must show the consolidated
system rather than bypass it.

**Tasks — update the existing demos:**

1. **Route every engine demo through the workflow lane.** `agno`,
   `llamaindex`, `pydantic_ai`, and `hatchet` currently call
   `adapter.execute(task, repos)` **once** with a repo list; they must
   call `app.execute_workflow_parallel` so a demo run produces a
   workflow id, a span tree, and a state record — the same thing an
   operator gets from `trigger_workflow` (REQ-C11). **This changes the
   demos' semantics, not just their routing**: `execute_workflow_parallel`
   fans out **one adapter call per repo**
   (`core/workflow_execution.py:182`), so a single multi-repo call
   becomes N single-repo calls — a different invocation count, a
   different per-repo result shape, and for `agno`/`pydantic_ai`
   (multi-agent over repos) and `llamaindex` (RAG over repos) a
   different meaning. It also runs `validate_pre_execution_qc` and
   `create_session_checkpoint` (`:551-552`), so **every demo run would
   write a session checkpoint into Session-Buddy** — a cross-ecosystem
   side effect of the demo surface.
   **Round 2 corrected the first draft's remedy.** The first draft
   offered *"accept it explicitly or add a demo-mode flag that skips
   `create_session_checkpoint`"*. **A skip flag is the wrong answer**,
   for two reasons:
   - **The write is not demo-only.** `execute_workflow_parallel` already
     does it for **every** `trigger_workflow` today
     (`core/workflow_execution.py:551-552` → `core/session/checkpoint.py:59-79`).
     A demo-only flag hides a pre-existing per-workflow side effect
     rather than fixing it — and it would make the demo lane
     observably *different* from the operator lane, which REQ-C11
     explicitly wants to eliminate.
   - **The write is unattributable.** `core/session/checkpoint.py:66-72`
     sends only `{"checkpoint_type": "workflow"}` — no `workflow_id`,
     no `task`, no `adapter`, no `repos`. So every workflow (and every
     demo) produces an indistinguishable snapshot of the *operator's
     session context*, and `demo_all` over the demo set adds one per
     demo to session-buddy's searchable corpus.
     **The fix is a two-repo contract change**: session-buddy's
     `store_conversation_checkpoint` accepts a `workflow_id` (and the
     workflow state), and mahavishnu passes it from
     `create_session_checkpoint` / `update_checkpoint`
     (`core/session/checkpoint.py:81-117`). The session-buddy side is an
     **operator-owned publish** (the `session-buddy>=0.38.0` pin is
     bumped by the operator, not by this change).
     **Until that lands, the demo lane keeps the checkpoint.** The demo
     must exercise the operator's path.
2. **Fix the `prefect` demo to exercise the adapter.** It currently uses
   Prefect's raw client (`get_client`, `run_deployment`,
   `flow.from_source(...).deploy()`) and never calls
   `PrefectAdapter.execute`. The demo named after the adapter must
   exercise the adapter.
3. **Correct the `workflow-multi-pool-handoff` docstring**, not the
   `workflow-pool-worker-terminal` one. The misleading text lives at
   `cli/demo_cli.py:3642-3643` — *"For the operator-facing E2E (Prefect ->
   pool -> worker -> terminal), use `mahavishnu demo workflow-pool-worker-terminal` instead."* `workflow-pool-worker-terminal`'s
   own docstring (`cli/demo_cli.py:3435-3439`) honestly lists three
   substrates and never mentions Prefect — **do not touch it**. Either
   drop the Prefect mention from the cross-reference or point it at
   Phase 6's `workflow-engine-and-worker`. The first draft of this plan
   targeted the wrong docstring and would have left the lie in place.
4. **Retire the Pi demos and promote the sequence demo instead.**
   PiPool and the `pool-pi`, `workflow-pi-cascade`, and
   `workflow-pi-then-local` demos and recipes were removed on 2026-12-25
   under the Pax-only direction; `workflow-engine-and-worker` is the
   Phase 6 sequence demo.
5. **Disambiguate `workflow-adapter-swap`.** It swaps the *terminal*
   adapter (mock ↔ tmux). Rename it (e.g.
   `workflow-terminal-adapter-swap`) or add an engine-adapter variant, so
   the two meanings do not collide.
6. **Give the pool-lane demos workflow ids** (Phase 5):
   `workflow-multi-pool-handoff`, and the four `pool-*` demos.

**Tasks — add the new demos:**

7. `demo terminal-pax` — drives a real one-shot pool dispatch of a prompt
   and asserts Pax's answer through its result contract. It **skips cleanly**
   when Pax is missing, unauthenticated, or usage-limited. Remove the
   retired `terminal-qwen` and `terminal-codex` demos rather than maintaining
   dead rows; keep `demo terminal-claude` only as an explicit transitional
   alias until that row leaves the registry.
8. `demo workflow-engine-and-worker` — the Phase 6 composition.

**Tasks — the inventory that must move with them (REQ-C12):**

09. `_main_cli.py:1471-1480` — the `DEMO SUB-COMMANDS` block, currently
    "16 live implementations … + 1 stub". The live count is **17**:
    `pool-runpod-public` (`cli/demo_cli.py:2938`) is registered and in
    the sweep spec (`:4291`) but appears in **no** documentation, and the
    block says "4 pool demos" where there are 5.
10. `cli/demo_cli.py` — the stub-section tally comment.
11. `docs/CLI_REFERENCE.md` — **both** the `### Pool demos` block
    (`:101`, which omits `pool-runpod-public`) **and** the
    `### Workflow demos` block (`:110`).
12. `docs/mcp/MCP_TOOLS_SPECIFICATION.md` — it omits `pool_route_execute`,
    `pool_spawn` and `pool_bootstrap` entirely, including the tool
    `CLAUDE.md` names as the primary entry point; its hand-maintained
    `Source:` line numbers have also drifted (`trigger_workflow` is
    documented at `:273`; the decorator is at `:409`).
13. `tests/unit/cli/test_cli_wireup_invariants.py` — add the
    live-implementation test for `pool-runpod-public`, which the other
    four pool demos have and it does not.
14. `tests/unit/cli/test_cli_wireup_invariants.py` — the flag/help
    assertions for every new demo (the anti-revert test).
15. `tests/unit/cli/test_demo_workflow_preconditions.py` — precondition
    tests for each new demo's skip path.
16. `demo_all` — decide whether the harness demos belong in the sweep.
    The harness leg alone is ~115 s, so it is a nightly/CI job, not a
    per-commit gate.

**Tasks — the cookbook (`docs/cookbook/workflows.md`):**

The cookbook is the *worked-example layer* — the only place a reader
learns what a workflow actually looks like end to end. It is currently
**not** covered by any automated check: `grep -rn "cookbook" tests/`
returns nothing, so a recipe can describe a command that no longer
exists and nothing fails. (That grep becomes non-empty once this plan
lands `tests/unit/cli/test_cookbook_parity.py` — so this sentence is a
statement about the *pre-plan* state, not a permanent claim.) That drift is the same failure mode as the
dark adapters, one layer down, so this phase closes it.

17. **Recipe 1 (PiPool → MahavishnuPool handoff) — retired 2026-12-25.**
    Removed with PiPool; the cookbook keeps the Pax, engine, and pool recipes
    (including the `pax-then-local` recipe from the workflow-stage pilot).

18. **Recipe 2 (PiPool 2-turn cascade) — retired 2026-12-25.**
    Removed with PiPool.

19. **Add a recipe for each new demo** (task 7 and 8 above), following
    the file's existing structure (Goal, Substrates exercised,
    Prerequisites, The command, What you'll see, Troubleshooting, Notes)
    and adding a row to the recipe index with its flavor:

    - **`terminal-pax`** — the forward one-shot CLI harness: what
      "the prompt rides the launch, not the TUI" looks like from the
      outside; the skip path when Pax is absent or usage-limited; and how
      to read the completion marker/result contract.
    - **`workflow-engine-and-worker`** — the composition: one
      `workflow_id`, two legs, one span tree, and the stage narration.

20. **Add a recipe for the newly-reachable adapters.** Phase 2 makes
    `worker`, `hatchet`, and `pydantic_ai` selectable through
    `trigger_workflow`. The cookbook is where a reader would look for
    "how do I actually run a workflow on a terminal worker", and today
    there is no worked example for it. A recipe showing
    `mcp__mahavishnu__mahavishnu_trigger_workflow(adapter="worker", …)` end to end
    — including the repositories to scope to, and what the result
    envelope looks like — is the missing worked example.

21. **Update the "How to add a new recipe" procedure itself.** It is
    the mechanism by which workflows are generated today (§4.1), so it
    must describe the consolidated system:

    - step 1 currently says to build `_run_workflow_<name>_demo` that
      "constructs `PoolConfig` and the substrate, dispatches, returns
      structured result dict" — it must now say to return the **standard
      result envelope** and to run through the workflow lane, so the
      recipe's output matches every other demo's;
    - step 2 says to update the `=== DEMO SUB-COMMANDS ===` comment in
      `_main_cli.py`. That exact string **does not exist** in the code —
      the real marker is `=== DEMO SUB-COMMANDS (mahavishnu demo <engine|adapter>) ===` at `_main_cli.py:1471`, and the code's own
      anti-revert grep is `git grep -n 'DEMO SUB-COMMANDS'`. The
      cookbook's instruction must name the marker that is actually
      there, or the anti-revert grep it teaches will fail;
    - the recipe structure list must gain the `workflow_id` / result
      envelope, so a recipe written from the template cannot document
      a pre-consolidation shape;
    - it must also require a cookbook recipe for every new workflow
      demo — that is the parity rule in task 22.

22. **Add a cookbook↔demo parity test** (REQ-C15). A new test in
    `tests/unit/cli/test_demo_workflow_preconditions.py` (or a sibling)
    that parses `docs/cookbook/workflows.md` and asserts:

    - every `mahavishnu demo <name>` command appearing in a recipe
      resolves to a real registered demo command, and
    - every workflow demo in `demo_cli.py` has a recipe.

    This is the check whose absence let the cookbook drift silently
    until now. It is small, deterministic, and it is the difference
    between a cookbook that is maintained and a cookbook that is
    archaeology.

23. **Fix the demo docstring that points at the cookbook.**
    `cli/demo_cli.py:4056` says "Demo-recipe flavor (paired with
    `docs/cookbook/workflows.md`)" — if a recipe is renamed, this
    cross-reference must move with it.

**Tasks — the agent-facing surfaces (round 2 added these):**

24. **Fix the published skill that contradicts Phase 5.**
    `mahavishnu/mcp/skills_catalog/workflow-status.md:66-68` says:
    *"For a synchronous single-task dispatch that has already returned,
    use `mcp__mahavishnu__mahavishnu_pool_route_execute` directly — **there is no
    workflow_id to poll.**"* After Phase 5 that is **false**, and the
    file is served to agents over MCP
    (`mcp/tools/skill_tools.py:66`) and materialized into
    `~/.claude/skills/` by the `ecosystem-skill-loader`. Its sibling
    `mahavishnu/mcp/skills_catalog/pool-route.md:94-95` already
    promises a workflow id — Phase 5 makes that true. Both must move
    together.
25. **Fix the published specialist agent body.**
    `mahavishnu/mcp/agents/mahavishnu-specialist.md` names a tool that
    **does not exist** (`mcp__mahavishnu__dispatch_to_pool` — the only
    hits are docstrings) and gives `trigger_workflow`'s second
    parameter as `name` when it is `task_type`
    (`mcp/server_core.py:410-417`). It is also the natural home for
    Phase 5's new `workflow_id` field — and the file the
    `ecosystem-agent-loader` materializes into `~/.claude/agents/`.
26. **Fix the second MCP-tools inventory.** `docs/mcp/MCP_TOOLS_REFERENCE.md`
    documents `trigger_workflow` with the same signature and omits the
    same three pool tools — and `README.md:514` names it as *"the
    detailed inventory"*. Fixing `MCP_TOOLS_SPECIFICATION.md` and not
    this one leaves the fleet with two half-drifted inventories. **Phase 4
    has no documentation task at all for `trigger_workflow`'s response
    shape**; that gap closes here.
27. **Fix `docs/CONFIGURATION.md`.** `:456-470` documents the
    `feature_flags.*` block Phase 3 deletes
    (`use_hybrid_registry`, `use_capability_routing`,
    `fallback_to_legacy`). Operators will keep setting three flags that
    do nothing. (The *typed* `FeatureFlagsConfig` model and its
    `goal_teams.feature_flags` block are a different thing and stay.)

**Exit criteria:** every demo produces a workflow id; `demo --help`
lists every demo; the `DEMO SUB-COMMANDS` count matches the shipped set;
the cookbook and CLI reference describe what the demos actually do; the
cookbook↔demo parity test passes in both directions; **and no published
skill or agent body contradicts the tool's actual surface.**

#### Integration Contract

- **Triggered from:** `mahavishnu demo <name>` (`cli/demo_cli.py`),
  registered at `_main_cli.py:1481-1483`.
- **Returns to / updates:** the workflow state store (every demo now
  writes one), `docs/cookbook/workflows.md`, `docs/CLI_REFERENCE.md`,
  and the `DEMO SUB-COMMANDS` block.
- **Demonstrable by:** `pytest tests/unit/cli/test_cli_wireup_invariants.py`,
  `pytest tests/unit/cli/test_demo_workflow_preconditions.py`, and the
  new cookbook↔demo parity test; `mahavishnu demo --help` lists every
  demo exactly once.
- **Rollback signal:** the `DEMO SUB-COMMANDS` count disagreeing with
  `demo --help` means the inventory drifted — the anti-revert test
  catches this; the cookbook parity test failing means a recipe names a
  command that no longer exists, or a demo has no recipe; a demo that
  fails instead of skipping when its CLI is absent means the skip logic
  regressed.
- **Observability added:** demo runs appear in the workflow state store
  and the span tree, so a demo run is observable like any other
  workflow.
- **Fulfils**: `REQ-C11`, `REQ-C12`, `REQ-C15`.

## 6. Required Code Changes

- [ ] `mahavishnu/core/workflow_execution.py` — envelope construction; sequence executor; the bounded `routing_type` at **every** label/attribute site (`:50`, `:57`, `:269`, `:278`, `:384`, `:389`, `:394`, `:415`, `:470`) and the analytics sink (`:54-59`); the write-side id validation
- [ ] `mahavishnu/core/adapters/base.py` — the result envelope
- [ ] `mahavishnu/core/adapters/worker.py` — envelope reads via the Phase 1 projection; **keeps** wrapping `WorkerManager` (Phase 3 task 8 — the adapter does **not** own a pool; pool selection stays in `PoolManager`)
- [ ] `mahavishnu/core/routing.py` — `AdapterType.WORKER`/`HATCHET`/`PYDANTIC_AI` in the chains — **deleted** in Phase 3 (task 2), no re-export shim
- [ ] `mahavishnu/core/task_router.py` — collapse or delete; envelope
- [ ] `mahavishnu/core/unified_orchestrator.py` — **delete**
- [ ] `mahavishnu/core/bootstrap.py` — registry consolidation; **delete `_validate_path`** (`:197`) in favour of `repository_surface.validate_path` and repoint its three call sites (`:238`, `:239`, `:767`) (§4.2 row 11)
- [ ] `mahavishnu/core/app.py` — the envelope; repoint `from .routing import RoutingStrategy` (`:143`)
- [ ] `mahavishnu/core/cost_optimizer.py` — worker/hatchet cost bases (**deferred**, §3 non-goal 8 — this plan does **not** wire `enable_cost_tracking`)
- [ ] `mahavishnu/core/task_envelope.py` — **new**: the typed envelope (§4.11); also the home of `MAX_TIMEOUT` and `LEG_TIMEOUT_SECONDS`
- [ ] `mahavishnu/core/metrics_schema.py` — re-point at the unified enums (§4.2 row 9)
- [ ] `mahavishnu/core/workflow/state.py` — **new**: `StateManager` relocated out of `core/task_router.py`
- [ ] `mahavishnu/core/workflow/store.py` — **new**: the `WorkflowStore` protocol and its file-backed implementation (Phase 3 task 6) — the plan named `WorkflowStore` as if it existed; `grep -rn "WorkflowStore" mahavishnu/` is zero hits today
- [ ] `mahavishnu/core/workflow/id_guard.py` — **new**: `validate_workflow_id` **moved** here from `mahavishnu/mcp/tools/_workflow_id_guard.py`, so `core/` does not import a private `mcp.tools` module (the dependency runs the other way — `core/kv_store.py:12-16` documents it); the two back-compat aliases (`_WORKFLOW_ID_PATTERN`, `_validate_workflow_id`) are **deleted**, and the stale docstring (`:4-5` names `dispatch_to_pool` and `workflow_result`, neither of which exists) is corrected
- [ ] `mahavishnu/mcp/tools/_workflow_id_guard.py` — **delete** (moved to `core/workflow/id_guard.py`); `mcp/tools/workflow_tools.py:13` repointed
- [ ] `mahavishnu/core/workflow/outcome_writer.py` — the substrate contract (Phase 3 task 6); the write-side id validation
- [ ] `mahavishnu/core/substrate.py`, `mahavishnu/core/kv_store.py` — the durable-backend seam
- [ ] `mahavishnu/core/kv_store.py` — a `ttl` on `put`, and a bounded (`LRUCache(maxsize=1024)`) `ProcessLocalKV` — the store has no eviction today and `list_prefix` is O(n)
- [ ] `mahavishnu/mcp/tools/kv_tools.py` — register `pool-dispatch/v1/` **and** `workflow/v1/` in `_NAMESPACE_READ_PERMISSIONS` (`:58-62`) against `Permission.VIEW_WORKFLOW_STATUS`; today only `approval-history/`, `webhook-ingress/` and `workflow-results/` are gated, so a new namespace is readable and forgeable under the base ecosystem-state permission
- [x] `mahavishnu/core/health_aggregator.py` — the `adapters` feed (§4.5, Phase 2 task 6)
- [ ] `mahavishnu/core/models/persistence.py` — `WorkflowOutcome.status` literal (§4.11, Phase 4 task 4)
- [ ] `mahavishnu/core/config.py` — `adapters.pydantic_ai_enabled`; the `AdapterRegistryConfig` removal; **the `allowed_repo_paths` default** (`:3044-3047`) becomes non-personal and fail-closed (§4.2 row 11)
- [ ] `mahavishnu/core/oneiric_client.py` — `OneiricMCPConfig = MCPAdapterRegistryConfig` (`:170`) is a **name alias, not a second class**; there is one class (`core/config.py:2053`). Out of scope per §3 non-goal 9 — listed so `audit_orphans.py` does not flag it
- [ ] `mahavishnu/engines/__init__.py` — `_ENGINE_LOCATIONS` vs `app.adapters`
- [ ] `mahavishnu/mcp/tool_versions.py` — `trigger_workflow` bump; register `pool_route_execute`
- [ ] `mahavishnu/mcp/tools/capability_tools.py` — the duplicate worker registration; flip `execute_capability` from `status="planned"` to a real dispatch (Phase 6)
- [ ] `mahavishnu/workers/manager.py` — `worker_type` allowlist enforcement for `terminal-pax`/transitional `terminal-claude` (retired qwen/codex rejected); forward `permission_mode` in the SHELL branch of `_create_worker`, mapped to each worker's own contract (Phase 6 task 4a)
- [ ] `mahavishnu/workers/shell_backend.py` — the launcher, readiness, prompt integrity; `resolve_permission_mode`; **drain and unlink the stderr file on the `stop()` path** (`:670-683` calls `_cleanup_prompt_file()` but not `_drain_stderr()`, so every stopped or timed-out dispatch leaks a `/tmp/mahavishnu-worker-stderr-*.log`)
- [ ] `docs/mcp/MCP_TOOLS_SPECIFICATION.md` — the three missing pool tools
- [ ] `settings/mahavishnu.yaml` — `adapter_registry` / `feature_flags` removal
- [ ] `tests/unit/workers/test_shell_command_safety.py` — re-point at the launcher; the `STDERR_PATH_ENV_VAR in command` assertion (`:334-343`) moves to the registry command
- [ ] `mahavishnu/core/observability.py` — per-leg span creation
- [ ] `mahavishnu/core/status.py` — the superset lifecycle enum
- [ ] `mahavishnu/workers/contract/state.py` — `WorkerLifecycleState` keeps its instance lifecycle and transition table intact (Phase 3 task 5) — it is **not** the consolidated vocabulary's home
- [ ] `mahavishnu/workers/openhands.py` — current SDK contract
- [ ] `mahavishnu/workers/registry.py` — **the legacy registry is NOT retired** (Phase 3 task 4 reversed that); the action is the `command_argv` shape fix at `:1061` and the `env_vars` field removal
- [ ] `mahavishnu/pools/mahavishnu_pool.py` — dispatch state ownership
- [ ] `mahavishnu/pools/manager.py` — workflow identity for pool dispatches
- [ ] `mahavishnu/mcp/server_core.py` — envelope; adapter documentation
- [ ] `mahavishnu/mcp/tools/pool_tools.py` — workflow id in the response
- [ ] `mahavishnu/cli/demo_cli.py` — the demo changes above
- [ ] `mahavishnu/_main_cli.py` — the CLI task-key fix; the demo inventory
- [ ] `docs/cookbook/workflows.md` — recipes 1 and 2, the new recipes,
  and the "How to add a new recipe" procedure
- [ ] `docs/CLI_REFERENCE.md` — the workflow-demos block
- [ ] `docs/plans/PLAN_INDEX.md` — regenerated
- [ ] `docs/adr/011-two-router-composition.md` — **amendment** (it names `core/task_router.py` as the Task Router's home and `UnifiedOrchestrator` as a caller; Phase 3 changes both)
- [ ] `CLAUDE.md` § "Pool and Terminal Architecture" — **amendment** (Phase 5 gives the pool lane workflow identity, against "these modules share no imports or state")
- [ ] `docs/pools/POOL_ARCHITECTURE.md` — **amendment** (the leaf-substrate rule, if Phase 3 task 8's shape changes)
- [ ] `docs/decisions/2026-10-14-decision-adapter-category.md` — **sequencing note**
- [ ] `docs/decisions/2026-08-29-settle-vs-langgraph.md` — cite the "avoid hard-coding primitives to a single engine" precedent in Phase 4
- [ ] `mahavishnu/core/task_requirements.py` — the `TaskType` importer
- [ ] `mahavishnu/mcp/bootstrap.py` — the worker-tool registration gate
- [ ] `tests/fixtures/chaos_harness.py` — the three-import fixture
- [ ] `tests/unit/test_workflow_cli.py` — the source-text import pin
- [ ] `tests/unit/core/test_task_envelope.py` — **new**
- [ ] `tests/unit/core/test_adapter_reachability.py` — **new**
- [ ] `tests/unit/core/test_registry_uniqueness.py` — **new**
- [ ] `tests/unit/core/test_execution_envelope.py` — **new**
- [ ] `tests/unit/core/test_workflow_sequence.py` — **new**
- [ ] `tests/unit/workers/test_shell_launcher.py` — **new**
- [ ] `tests/unit/pools/test_dispatch_states.py` — **new**
- [ ] `tests/unit/cli/test_cli_wireup_invariants.py` — extended
- [ ] `tests/unit/cli/test_demo_workflow_preconditions.py` — extended
- [ ] `tests/unit/cli/test_cookbook_parity.py` — **new** (REQ-C15)
- [ ] `mahavishnu/core/conductor.py` — the **existing** DAG executor: add a worker leg (Phase 6)
- [ ] `mahavishnu/core/capabilities.py` — `CapabilityEnvelope`, `DAGNode`, `DAGEdge`, `ExecutionDAG`
- [ ] `mahavishnu/core/conductor_types.py` — `NodeSpec`, `NodeHandle`
- [ ] `mahavishnu/engines/emit_node_dispatch.py` — the per-engine dispatch tables
- [ ] `mahavishnu/core/workflow_state.py` — **delete** (the deprecated re-export). **Seven** modules import `WorkflowStatus` from it — `core/monitoring.py:21,506`, `core/repository_surface.py:238`, `core/resilience.py:17`, `shell/adapter.py:9`, `shell/shell_commands.py:8`, `shell/formatters.py:17`, `mcp/server_core.py:653` — and only `core/task_router.py:54` imports from `core/status.py` directly. Deleting it breaks all seven at import time; all eight are repointed at `core/status.py`
- [ ] `mahavishnu/core/progress_tracker.py` — repoint `ProgressState` (Phase 3 task 5's union)
- [ ] `mahavishnu/core/repositories/runs.py` — repoint `RunStatus` (Phase 3 task 5's union)
- [ ] `mahavishnu/core/resilience.py`, `mahavishnu/core/monitoring.py` — the reaper repoint (Phase 3 task 6b)
- [ ] `mahavishnu/agents/mahavishnu_agent.py` — repoint `from .routing import ...` (`:40`)
- [ ] `mahavishnu/webhooks/router.py` — repoint `from .routing import ...` (`:27`)
- [ ] `mahavishnu/core/task_audit.py` — the redaction field set (Phase 5 task 3)
- [ ] `mahavishnu/engines/agno_tools/file_tools.py` — derive the allowlist from `config.allowed_repo_paths` (§4.2 row 11)
- [ ] `mahavishnu/mcp/skills_catalog/workflow-status.md` — *"there is no workflow_id to poll"* is **false** after Phase 5
- [ ] `mahavishnu/mcp/skills_catalog/pool-route.md` — the workflow-id promise it already makes
- [ ] `mahavishnu/mcp/agents/mahavishnu-specialist.md` — names a nonexistent `dispatch_to_pool` and the wrong parameter name
- [ ] `docs/mcp/MCP_TOOLS_REFERENCE.md` — the **second** MCP-tools inventory (README names it canonical); also omits the three pool tools
- [ ] `docs/CONFIGURATION.md` — documents the `feature_flags.*` block Phase 3 deletes
- [ ] `docs/adr/017-oneiric-shared-persistence-substrate.md` — **amendment** (Phase 3 task 6 introduces a repo-local state path, the shape ADR 017 supersedes)
- [ ] `docs/adr/009-hybrid-adapter-registry.md` — **amendment** (its supersession chain makes the Oneiric entry-point group canonical, which §4.2 row 1 now counts)
- [ ] `docs/decisions/2026-09-25-langgraph-as-engine-adapter.md` — **the successor** to the settle-vs-langgraph decision Phase 4 currently cites; it records the pool-lane workflow-id failure
- [ ] `docs/feature-tracking/2026-09-25-pool-worker-mcp-audit.md` — the **prior failure** of exactly Phase 5's shape (a pool workflow_id that could not be read back)
- [ ] `docs/plans/.archive/2026-08-29-worker-registry-capability-refactor.md`, `docs/plans/.archive/2026-10-12-per-engine-emit-node-dispatch.md` — **cite** in §4.2/Phase 6; they built the conductor
- [ ] `docs/plans/.archive/2026-02-20-status-enum-consolidation.md` — **cite** in §4.2 row 8; the enum consolidation's prior, partial attempt
- [ ] `docs/plans/.archive/2026-05-10-bodai-control-plane-convergence-plan.md`, `docs/plans/.archive/2026-05-11-remaining-work-execution-order.md` — **cite**; the prior convergence program and the `StateManager` move Phase 3 task 0 reverses
- [ ] `tests/unit/test_utility_modules.py` — pins `get_tool_version("trigger_workflow") == "1.1.0"`
- [ ] `tests/unit/mcp/test_server_core.py` — asserts `result["result"]["error"]` (`:257`) and `result["workflow_id"].endswith("_review")` (`:235`)
- [ ] `tests/unit/test_workflow_execution.py` — asserts `"code_review" in workflow_id` (`:140`)
- [ ] `tests/unit/test_mcp_server.py` — the `params={"param1": ...}` (`:337`) and `params={"focus": ...}` (`:424`) calls
- [ ] `tests/unit/test_mahavishnu_config.py` — `:926-933` (the typed `FeatureFlagsConfig`), `:993`, `:1009-1011`, `:1093`
- [ ] `tests/unit/test_config_source_resolution.py` — `:63` (`adapter_registry`), `:74` (`integrations.pydantic_ai_enabled`)
- [ ] `tests/unit/test_config.py` — `:626` (`cfg.pydantic_ai_enabled is False`)
- [ ] `tests/unit/workers/test_registry_lookup.py` — extended (key-set assertion)
- [ ] `tests/unit/test_workers_registry_coverage.py` — the `env_vars` assertions removed (Phase 3 task 4)
- [ ] `tests/unit/test_worker_registry.py` — the `env_vars` assertions removed (Phase 3 task 4)
- [ ] `tests/integration/test_trigger_workflow_e2e.py` — **new** (wiring discipline §4)
- [ ] `tests/integration/test_pool_route_execute_e2e.py` — **new** (wiring discipline §4)

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `mahavishnu demo --help` | every demo listed exactly once | terminal output |
| `pytest tests/unit/cli/test_cookbook_parity.py` | every recipe names a real command; every workflow demo has a recipe | test output |
| `grep -c "DEMO SUB-COMMANDS" mahavishnu/_main_cli.py` | 1 — the marker the cookbook tells implementers to update | command output |
| `mahavishnu demo terminal-pax` | `workflow_id`, `status: completed`, answer echoed | terminal output |
| `mahavishnu demo workflow-engine-and-worker` | one `workflow_id`, one span tree, both legs settle | terminal output |
| `mahavishnu workflow sweep --tag <tag>` | the workflow id carries the **bounded** `routing_type` — `wf_<hex>_ai_task` — **not** the operation (`_ai-sweep` is the failure) | terminal output |
| `grep -rn "class TaskRouter" mahavishnu/` **after** Phase 3 | exactly one production class; `core/routing.py` is gone | command output |
| `grep -rn "AdapterType.WORKER" mahavishnu/core/routing.py` | **non-zero after Phase 2, BEFORE Phase 3 deletes the file** — this is the *live* chain table; the first draft pointed at the dead one. The row is phase-scoped: after Phase 3 the file is gone and this grep returns zero by design | command output |
| `pytest tests/unit/core/test_execution_envelope.py` | the converter's `exit_code` is honestly `None` for the five engines that cannot report one | test output |
| `grep -rn "UnifiedOrchestrator" mahavishnu/` | no production caller | command output |
| `python scripts/audit_orphans.py` | no new orphans | command output |
| `python scripts/audit_requirements.py` | **0 orphans** — and this is the row that fires the moment Phase 1 lands its first marker: every declared requirement must already have its literal `.py` marker (§4.10) | command output |
| `crackerjack run -v -f` | all fast hooks pass | command output |
| `grep -rn "workflow-results/" mahavishnu/core/workflow/outcome_writer.py` | the write path **validates** the id before splicing it | command output |
| a hostile-params test on `TaskEnvelope` | a `timeout` of `inf` or `3601` is **rejected at construction** (the cap is `MAX_TIMEOUT = 3600.0`), and a `count` of `0` or `51` is rejected. **A name-existence grep is not a behaviour check** — the first draft's `grep -rn "MAX_TIMEOUT"` row could only pass if the implementer invented the constant | test output |
| `pytest tests/unit/workers/test_registry_lookup.py` | the YAML registry stays a subset of the code registry | test output |
| `pytest tests/integration/test_trigger_workflow_e2e.py` | each newly reachable adapter resolves and returns non-empty | test output |
| `pytest tests/integration/test_pool_route_execute_e2e.py` | **every one of the 14 return paths** carries a `workflow_id` — including the `worktree_conflict` path at `pool_tools.py:951-952`, which the first draft's inventory missed | test output |
| the two-leg composition demo, asserting **one `trace_id`** | the engine span and the worker span share a trace — the only check that makes REQ-C05 real | demo output |
| `pytest tests/unit/cli/test_cli_wireup_invariants.py` | the boot-time count of registered worker tools is **9** — the regression that would catch Phase 3 task 8 silently dropping them | test output |
| a registry-parity test | every registered MCP tool has a `TOOL_VERSIONS` entry — **9** were missing, including `tasks_handoff_to_workflow` | test output |
| `grep -rn "traceparent" mahavishnu/` | non-zero after Phase 4 — context propagation exists | command output |
| a store-write measurement | **bytes written per workflow** on the workflow-state store, before and after Phase 3 task 6 — the §2.1 criterion this plan's own bottleneck needs | command output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The consolidation touches the executor, the registry, the state store, and the demos at once — a regression in the workflow lane breaks production routing | high | sequence the phases so each lands independently; Phase 1 and Phase 2 change no execution semantics and are the safest first cuts |
| Deleting `UnifiedOrchestrator` removes a capability someone intended to finish | medium | the file has had zero production callers since introduction; its behaviour is recoverable from git; Phase 3 requires the decision be recorded, not assumed |
| One lifecycle enum must serve two substrates with different vocabularies | medium | the superset must include the worker-only members (`input_required`, `blocked`) — §4.8 item 3; the engine-only members are the ones that can be dropped |
| Moving workflow outcomes off `ProcessLocalKV` changes what `get_workflow_status` can find | medium | the file-backed store is a superset of what is kept in memory today; verify the read path before the write path moves |
| The demos grow past a usable length — the harness leg alone is ~115 s | medium | keep the harness demos out of `demo_all`; they are a nightly/CI job |
| Consolidating makes the plan XL and it never ships | medium | §9's decision rule exists to cut scope, not to justify delay; the cut order is documented below |
| `enable_cost_tracking` proves harder to wire than it looks — the cost model has never run | medium | **Deferred, not in this plan** (§3 non-goal 8): the cost rollup lands after the workflow lane is sound, and lands on a store that can carry it. This plan does **not** wire it — §6 no longer lists it |
| **The workflow-state store's per-mutation cost is O(store)** — 5.2 MB rewritten **65 times** for a 31-repo sweep, **~3.0 s of event-loop stall** and 339 MB written, synchronously inside `async def` | **high** | Phase 3 task 6: a **retention policy** (the steady-state bound, not a one-time prune), **one** persist per repo instead of two (`add_result` and `update_progress` folded together), and `_persist` moved **off the event loop**. The §2.1 criterion becomes **bytes written per workflow**, not "the pool lane must not write there" |
| **The merged lane's fan-out is uncapped** — the `count` bound is on the *declared* value, while the preserved default is derived from a caller-supplied repo list, so 500 allowed paths ⇒ 500 one-shot workers | **high** | Phase 1 task 1: the **effective** count is capped at dispatch (`min(count or len(repos), len(repos), 50)`), `len(repos)` is bounded at the envelope boundary, and the pool lane is pinned to `count = 1` |
| **The pool-dispatch KV namespace is unregistered**, so the records the plan makes a first-class workflow identity are readable and **forgeable** under the base ecosystem-state permission | **high** | Phase 5 task 0: register `pool-dispatch/v1/` **and** `workflow/v1/` in `kv_tools.py`'s `_NAMESPACE_READ_PERMISSIONS` against `Permission.VIEW_WORKFLOW_STATUS`, in the same change |
| **Phase 2 makes a substrate routable that an operator only enabled as an *adapter*** — Hatchet and Pydantic-AI are already enabled on this host, and the chains are static | **high** | Phase 2 task 7: build the chain from `app.adapters` at runtime, add an explicit routability flag, and give the operator a kill-switch that does **not** unregister the adapter (unregistering the worker silently drops nine MCP tools) |
| **Two processes write the workflow-state file** — the running server and any CLI that constructs a `MahavishnuApp()` — each holding its own snapshot and rewriting the whole file | **high** | Phase 3 task 6b prunes the file to near-empty and Phase 3 task 6 specifies an **inter-process** lock (`fcntl.flock`), a unique temp name, `os.replace` and `fsync`. Phase 1 *increases* this exposure by making the CLI a first-class workflow producer |
| **Phase 6 collides with the conductor that already exists** — a second composition executor, a second envelope contract, a second data-flow model | **high** | Phase 6 task 1 was rewritten: extend `core/conductor.py`, don't build a second one. Phase 3 deletes `core/unified_orchestrator.py`, which was the *other* orphan in that space |
| **The plan's own §7 acceptance checks were unsatisfiable** — "one production `TaskRouter`" while §6 listed `core/routing.py` for editing; Phase 4 injecting into a Phase 7 artifact | medium | fixed in this revision: `core/routing.py` is deleted in Phase 3, and Phase 4 injects into the worker launch environment that already exists |
| **A worker dispatch runs a different toolchain than the repository's own gate** — the registry commands are login shells, and `path_helper` demotes the inherited `PATH` below `/usr/local/bin`, so `pytest`/`ruff` resolve to the system copies rather than the pinned `.venv/bin` ones (Phase 7 task 3) | **high** — it is pre-existing, but it means a worker's findings can disagree with the gate that verifies them, in both directions | **recorded, not changed** — see §9's fourth deferral. Phase 7 must at minimum state which resolution the rewritten launch protocol preserves, so the behaviour is documented rather than incidental |
| **Every phase carried a "Rollback signal" but no "Rollback action"** — and three of the eight signals described behaviour that was already true, or impossible to observe, before the phase landed | medium | **Partially applied.** Phase 1 and Phase 2 now carry an explicit **Rollback action** (a commit to revert; Phase 2's routability kill-switch is the operator-facing off-ramp). The remaining six contracts still need one — a commit to revert, a flag to flip, or a surface to disable — not a symptom description. **A rollback signal that cannot fire is worse than none**, because it misdirects a rollback toward the wrong phase; Phase 2's signal was repaired for exactly that reason |

### Cut order

If scope has to shrink, cut in this order — the later phases depend on
the earlier ones, not the reverse:

1. **Phase 8's *new* demos and the engine-demo rewiring** — but keep
   the **inventory** edits, and keep the count consistent with the
   shipped set. Cutting the demos while keeping the inventory
   contradicts the plan's own rollback signal.
2. **Phase 7's prompt delivery fidelity** — it is the **cheapest** of
   the three, not the most deferrable: the plumbing already exists
   (`_write_prompt_file` writes an `mkstemp` 0600 file; `render_command`
   already reads it back with the injection property preserved). Only
   the digest handshake is missing. The *readiness* marker is a
   strengthening of an existing mechanism (`_await_ready` already waits
   for the pane to draw — an 8-second heuristic, not an explicit
   marker). Settle-finality is the genuinely new work.
3. **Phase 6's composition** — the demo is the demand signal, and
   nothing else depends on it.
4. **Phase 3's lifecycle-enum merge** — keep the deletion of the
   orphans; the enum merge can follow. **But Phase 7 cannot land before
   the Phase 3 vocabulary exists** — cutting one requires cutting the
   other, or naming Phase 7's vocabulary independently.

**Do not cut:** Phase 1 (the payload trap is live, and it is the trust
boundary), Phase 2 (a dark adapter is worse than an absent one), Phase
3 task 0 (`StateManager` must move before `task_router.py` is
reshaped, or the MCP workflow surface breaks), or Phase 5's workflow
identity (without it the pool lane stays invisible).

**Do not start Phase 2 or Phase 3 until the decision-adapter plan's
`task_router.py` migration has landed** (§4.12.1) — that plan is
mid-flight on the same file, under a hard sequencing rule.

## 9. Decision Rule

**This plan is done when every adapter in `app.adapters` is reachable
from the router and the MCP tool, every execution returns the same
envelope, every demo produces a workflow id, and the ten duplications
in §4.2 have each been resolved to a named winner.**

It is **not** done while a plan says "the adapter exists but the router
cannot select it," or "the demos exercise a path an operator never
takes."

**The model, stated once.** The first draft applied three
incompatible models across Phases 2, 3 and 5 — peer-in-one-registry
(Phase 2), nested-under-the-adapter (Phase 3 task 8), and
owner-of-workflow-identity (Phase 5). Neither prior art the plan
itself cites matches "peer in the same registry": **Temporal** separates
the workflow owner from the activity, and **Airflow** separates the DAG
scheduler from the operator. This plan adopts **Temporal's shape**:

> **Mahavishnu is the Temporal-shaped side. The control plane owns
> workflow identity. A substrate adapter is an Activity — a uniform
> contract — dispatched substrate-obliviously. The substrate never
> owns workflow state.**

Applied uniformly: Phase 2 makes the worker *reachable* (an Activity in
the registry); Phase 3 task 8 keeps the substrate as a leaf the adapter
wraps; Phase 5 mints the pool lane's id **in the orchestration layer**
and passes it down as an opaque correlation id for the substrate to
echo — Temporal's "worker dials the service" shape, and the shape that
satisfies the plan's own §4.8 prior art.

**The decisions this plan does not make for the operator:**

1. **Whether the terminal-worker substrate stays a first-class peer in
   the same registry as the engines**, or becomes a distinct kind of
   step the engines can also call. Both are defensible. This plan
   assumes the first (peer), because it is the smaller change and
   because the engines have no substrate abstraction of their own to be
   unified with (§4.8).
2. **Whether the worker registry is ever consolidated.** The first
   draft said "retire the legacy dict"; the review showed that is a
   schema-union project, not a Phase-3 task (§4.2 row 4). This plan
   records the split and fixes the `command_argv` shape, and leaves the
   union for a separate plan.
3. **How the Oneiric adapter-bridge migration should shape the
   router.** That is owned by the decision-adapter plan (§4.12.1);
   this plan routes around it.
4. **Which toolchain a worker dispatch runs.** Phase 7 rewrites the
   launch protocol, and the current protocol is a *login shell*
   (`sh -lc`), so `path_helper` demotes the inherited `PATH` below
   `/usr/local/bin` and `/usr/bin` — a dispatch resolves `pytest` and
   `ruff` to the system copies while the repository's gate resolves
   them to the pinned `.venv/bin` ones (Phase 7 task 3). Three
   defensible answers, and the choice changes every dispatch:
   - **Keep the login shell** — today's behaviour, documented, and
     workers keep running the system tools.
   - **Drop the `-l`** (`sh -c`) — the pane's `PATH` is preserved
     exactly, which restores the ordering *the pane* had. The pane's
     `PATH` comes from the tmux server, so this is not a guarantee.
   - **Set `PATH` explicitly in the launcher** — deterministic, but
     the launcher does not know which repository it is in, so it needs
     a rule for when a `.venv` applies.
     **This plan does not choose**, because the answer changes the
     behaviour of every dispatch in the fleet and belongs to whoever owns
     the launch protocol's policy — not to a consolidation whose job is
     to make the existing surfaces uniform. Phase 7 must make the
     behaviour **explicit** either way.

**The decisions this plan defers *into* the phases.** The four above
are plan-level and none of them blocks Phase 1. But the plan defers
far more than four decisions, and eleven of them had **no owner, no
§9 entry and no §6 entry** — they were buried inside phase tasks as
"the plan must say which" / "or equivalent", which is an unowned
decision wearing a task's clothes. Each has a named owner here.

| deferred decision | owner | why it matters |
|---|---|---|
| The new `TaskType` member's **name** (`CLI_TASK` "or equivalent") | Phase 2 task 2 | adds a 7th member to the winning enum; the name and the routing semantics are both open |
| The routability kill-switch's **config key name and semantics** | Phase 2 task 7 | §6 has no entry; the implementer would invent a public settings key |
| `cancel_workflow`: add a real `OrchestratorAdapter.cancel_workflow` ABI, **or** record cancellation as a dropped capability | Phase 3 task 3 | operator-visible capability loss; the plan says "the plan must say which" and does not |
| Async outcome writer **vs.** a background-flush queue | Phase 3 task 6 | changes a sync contract on the write path |
| `update` = **merge** or whole-record replace | Phase 3 task 6 | decides whether the restore path must be rewritten |
| Which adapters the boundary converter "cannot honestly convert" | Phase 4 task 2 | "the plan must **name** the adapters" — they are not named |
| Whether the pool lane is inside `allowed_repo_paths` | Phase 5 task 5 | **decided**: it is, and the chain is in Phase 3 task 3a |
| Whether `workflow_id` replaces or derives from `execution_id` | Phase 5 task 8 | public response shape |
| The `permission_mode` / opt-in / derived fields | Phase 6 task 4a | Phase 1 now carries `permission_mode`; the opt-in and derived flags land in Phase 4's envelope |
| The `WorkflowStore`'s home and its two semantic ambiguities | Phase 3 task 6 | **decided**: `core/workflow/store.py`; the two ambiguities are the merge/replace question and the `list_workflows` limit |
| The PATH resolution to preserve | Phase 7 task 3 | the deferral above ✓ |

**Three Phase-1 inputs were decisions the plan never admitted were
decisions**, and they are now **answered inside Phase 1** rather than
deferred: **which `TaskType`** the envelope's `routing_type` uses
(Phase 1 task 1 — `core/metrics_schema.py`'s six-member enum, the
winner per §4.2 row 9, imported explicitly while `core/task_router.py`'s
local five-member `TaskType` survives until Phase 2 task 0 deletes it);
**the CLI's `routing_type`** (Phase 1 task 3 — both CLI paths map to
`TaskType.AI_TASK`); and **`MAX_TIMEOUT`'s value and home** (Phase 1
task 1 — `3600.0`, in `core/task_envelope.py`, above the model's own
`300` default).

**And two decisions this plan makes, which the reviews forced:**

**Cost accounting is out of scope** (§3 non-goal 8). The plan's goal is a
working control plane, and the cost model has never run — turning it on
is a separate piece of work with its own risk. Time and efficiency carry
the optimization load for now (§2.1).

**This plan is forward-only** (§3 non-goal 10). No deprecation window, no
alias, no re-export shim, no migration of old data. Where a shape, key,
config field or module changes, it changes. This is the repo's recorded
pre-1.0 policy (*replace, not extend*), and it is what makes several
of round 2's corrections cheap rather than expensive: pruning the
469 stored workflow records instead of migrating them, deleting
`core/routing.py` instead of keeping a shim, and renaming
`integrations.pydantic_ai_enabled` instead of aliasing it.

**And the one this plan still does not decide:** whether the Oneiric
adapter-bridge migration should shape the router. That is owned by the
decision-adapter plan (§4.12.1); this plan routes around it.

## 10. Supersedes

This plan replaces:

- `docs/plans/.archive/2026-11-01-terminal-cli-harness-demos-and-dispatch-trust.md`
  — its Phases 1 (the three CLI demos) and 3-4 (readiness, integrity)
  become Phase 7 and Phase 8; its Phase 2 (a new `DispatchState` in
  `pools/base.py`) is replaced by Phase 3's reuse of
  `WorkerLifecycleState`; its REQ-009 (engine+worker composition)
  becomes Phase 6; its REQ-010 (the docstring correction) becomes
  Phase 8 task 3.
- `docs/plans/2026-11-01-adapter-composition-executor.md` — its
  Option 3 ("worker as a first-class adapter plus a sequence executor")
  becomes Phase 2 (reachability) plus Phase 6 (sequence), because the
  adapter already exists; its Option 2 (the interop primitive) becomes
  Phase 4's result envelope; its Option 1 ("do not build B, ship the
  demo") is what Phase 6 delivers.

## 11. Multi-agent review record

The plan was reviewed by nine agents on non-overlapping lenses, per the
repo's review protocol (`memory/multi-agent-review-catches-blind-spots`):
seven domain lenses plus two random lenses, with a code-grounding pass
run first and every BLOCKING claim verified against the live code before
acceptance.

| Lens | Agent | Verdict |
|---|---|---|
| Code grounding | `feature-dev:code-explorer` | 2 BLOCKER, 9 IMPORTANT, 10 MINOR |
| Design patterns | `mycelium-core:architect-reviewer` | 3 BLOCKER, 8 IMPORTANT, 5 MINOR |
| Mahavishnu domain | `mahavishnu-specialist` | 1 BLOCKER, 8 IMPORTANT, 8 MINOR |
| Security (random) | `security-auditor` | 1 BLOCKER, 4 IMPORTANT, 3 MINOR |
| MCP surface | `mcp-integration-expert` | 2 BLOCKER, 9 IMPORTANT, 3 MINOR |
| Python implementation (random) | `mycelium-core:python-pro` | 1 BLOCKER + envelope typing |
| Configuration & integration | `oneiric-specialist` | 3 BLOCKER, 8 IMPORTANT, 2 MINOR |
| Cross-ecosystem architecture | `architecture-council` | 5 BLOCKER, 10 IMPORTANT, 5 MINOR — *conditional approve* |
| Reliability / SRE | `mycelium-core:sre-engineer` | 1 BLOCKER + per-phase premise corrections |
| Cross-plan collision audit | `general-purpose` | 19 plans audited; 3 collide, 4 must land first, 5 have shipped but still say active |

### 11.0 The council's model correction

The architecture council's most useful finding was not a bug but a
**model inconsistency**: the plan applied three incompatible models to
the same question — peer-in-one-registry (Phase 2),
nested-under-the-adapter (Phase 3 task 8), and
owner-of-workflow-identity (Phase 5). Neither prior art the plan cites
matches "peer in the same registry": **Temporal** separates the workflow
owner from the activity, **Airflow** separates the DAG scheduler from
the operator. §9 now states **Temporal's shape** once and applies it
uniformly.

It also caught two things that would have been expensive:

- **Phase 3 task 8 would have silently dropped nine MCP tools.**
  `core/bootstrap.py:434-437` derives `app._worker_manager` from
  `worker_adapter.worker_manager`; `mcp/bootstrap.py:451` skips
  `register_worker_tools` when that is `None`. If the adapter stopped
  exposing a `worker_manager` — which is exactly what "the adapter
  wraps the pool" does — **nine worker tools vanish behind a
  `logger.warning`**. It would also have *lost* pool selection rather
  than recovered it, because selection lives in `PoolManager`, above the
  pool.
- **Governance amendments are co-delivered, not follow-up.**
  `docs/decisions/wire-up-contract.md` rule 3 requires that a REQ
  changing a recorded decision amends it **in the same change**. The
  plan changes four: ADR 011 (two-router composition), `CLAUDE.md` §
  "Pool and Terminal Architecture", `docs/pools/POOL_ARCHITECTURE.md`,
  and the 2026-10-14 decision-category plan's sequencing. All four are
  now in §6.

### 11.5 The operability finding

The reliability lens measured the live workflow-state store and found
it is **not a store**: `StateManager._persist` rewrites the entire file
on every mutation, unlocked and non-atomically, under a CWD-relative
path. On this host `data/workflow_state/workflows.json` is **5.2 MB**
with **469** records, of which **77 are permanently stuck in `running`**
— no pruning, no recovery. Phases 4, 5, 6 and 7 each move load onto
it. The plan now states the condition in §4.5, adds the store-hardening
prerequisite to Phase 5, and adds a "one `trace_id` across both legs"
assertion to §7 — the only check that makes REQ-C05 real.

The lens also found that mahavishnu has **zero** OpenTelemetry context
propagation (no `traceparent` anywhere in the package), so "one span
tree" needs explicit `TRACEPARENT`/`TRACESTATE` injection into the
Phase 7 launcher environment and into each engine's submission path.
Phase 4 now says so, and says why a fragmented tree is worse than none.

### 11.6 The cross-plan audit

Nineteen live plans were audited against this one. Three collide:

| Plan | Collision | Resolution |
|---|---|---|
| `2026-10-14-decision-adapter-category` | **hard sequencing rule 3** — the `task_router.py` migration must complete before the `decision/` category is consumable | §4.2 row 2's winner reversed; this plan routes around it |
| `2026-10-03-eval-adapter-phase1` | `core/config.py` allowlist lives inside the `AdapterRegistryConfig` this plan deletes; two of its task anchors point at a module that no longer exists | lands **after** consolidation Phases 1–3, re-anchored. It adds a *fourth* adapter listing, so it does not pre-solve any of this plan's work |
| `2026-10-30-task-workflow-backlink` | none — the id format is compatible with session-buddy's shared `WORKFLOW_ID_PATTERN` | this plan's Phase 5 **unblocks** its live verification (its finding B5 is exactly the missing `workflow_id`) |

Three more must land first, or the consolidation rebases against them:
`agno-failover` (`core/config.py`), `otel-metrics-service`
Phase 3 (`core/observability.py`), and the decision-adapter plan.
*(2026-11-29: this list used to name `bifrost-bodai-cache-wiring` Phase 5
(`workers/registry.py`, `pools/manager.py`) as a fourth. That Phase 5 is
cancelled with the gateway, so the constraint named work that will never
land.)*
Five plans have **already shipped** and now read `status: complete` —
status drift this plan does not inherit (the drift this paragraph reported
was closed in 2026-11-29).

### 11.1 Cross-reviewer BLOCKERs (3+ lenses agreed)

**B1 — The duplicated enums.** The design-patterns, domain,
code-grounding, and Python-implementation lenses all independently found
that `core/routing.py:25`, `core/workflow_execution.py:24` and
`core/cost_optimizer.py:31` import the **3-member**
`metrics_schema.AdapterType`, while `core/adapters/base.py:10` defines
a **6-member** one. The plan's Phase 2 and Phase 4 instructions were
`AttributeError`s as written. Verified by runtime probe:
`metrics_schema.AdapterType.WORKER` → `AttributeError`. **Fix:** §4.2
row 9, Phase 2 task 0.

**B2 — `StateManager` must move before `task_router.py` is reshaped.**
The domain, MCP-surface, and code-grounding lenses all found that
`app.workflow_state_manager` **is** a `task_router.StateManager`
instance (`core/bootstrap.py:620,633`) with ~25 production consumers,
including the MCP workflow surface Phase 5 depends on. The first draft
called this "two duplicate stores" and would have deleted the class.
**Fix:** §4.2 row 6, Phase 3 task 0.

**B3 — The worker-registry winner was inverted.** The domain and
configuration lenses both found that the legacy `WORKER_REGISTRY` (43
entries) is the **dispatch** source of truth and the settings registry
(16 entries) a capability overlay with a **different schema** — and
that `MahavishnuSettings()` bare does not read YAML (0 entries), so the
legacy dict is the only unconditionally-populated registry. The first
draft had it backwards and quoted the docstring backwards too.
**Fix:** §4.2 row 4, Phase 3 task 4.

### 11.2 Single-lens BLOCKERs

**B4 — the envelope is a trust boundary.** The security lens found that
the first draft's "flatten caller `params` into the top level" plus
Phase 2's reachability would hand any `trigger_workflow` caller the
substrate selector, the permission-mode selector, and the fan-out
count — with `count` unbounded (`worker.py:217` checks only `< 1`),
`timeout` accepting `"inf"` (`shell_backend.py:188`), and
`worker_type` selecting any registered type including
`permission_mode="yolo"` ones. **Fix:** §4.11, Phase 1 task 1.

**B5 — the wrong docstring was targeted.** The code-grounding lens
found that the misleading *"Prefect → pool → worker → terminal"*
cross-reference lives in `demo_workflow_multi_pool_handoff`
(`cli/demo_cli.py:3642-3643`), not in `workflow-pool-worker-terminal`,
whose own docstring is honest. **Fix:** Phase 8 task 3.

**B6 — three live terminal-state vocabularies.** The MCP-surface lens
found that `get_workflow_status` and `workflow_get_outcome_tool` report
**different terminal states for the same workflow**, and that
`"partial"` is persisted as `"cancelled"`
(`core/workflow_execution.py:346,405` vs
`core/models/persistence.py:55`). **Fix:** Phase 4 task 4.

**B7 — `AdapterRegistryConfig` is a config-only ghost.** The
configuration lens found no implementation anywhere: no
`core/adapter_registry.py`, `settings.adapter_registry` read by no
runtime code, and `tests/unit/test_workflow_cli.py:102` asserting an
import of a module that does not exist — in a `main()`-based script
that never runs in CI, so the failure is invisible. **Fix:** §4.2
row 10, Phase 3 task 7.

### 11.3 What the review did *not* overturn

Every lens that checked the plan's **findings** confirmed them: the
"zero overlap" payload probe, the CLI `{"task": ...}` key bug, the
OpenHands V0 defect, the three-of-six dark adapters, the dead
`enable_cost_tracking` parameter, the zero-caller
`UnifiedOrchestrator`, the unenforced `enable_cost_tracking`, the
no-dsl finding, the 14-enum count, and the missing
`hatchet_enabled` default. The code-grounding lens independently
checked **34** `file:line` citations and all resolved.

The review's consistent verdict was that the plan's **diagnostics** were
sound and its **prescriptions** were not. That is what §4.2, §4.11,
§4.12 and §4.13 now carry.

### 11.4 Round 2

Round 1 ran **ten** lenses (the table above lists ten rows; the
cross-plan collision audit was the tenth). Round 2 ran **six** lenses
chosen to be *different in kind* from round 1's: persistence and store
semantics, deployment and operational safety, ecosystem-consumer impact,
platform API surface, a "does this actually work" implementation pass,
and a historical-patterns sweep.

**Round 2's own audit corrected its scope claim.** The first draft of
this section asserted that all six were "the lenses round 1 did not
cover". That is **wrong for five of six** — round 1's reliability lens
already produced §2.1's third criterion and §4.5's store findings;
round 1's architecture council was the cross-ecosystem lens; round 1's
MCP lens was the platform-API lens; round 1's code-grounding and
Python lenses were the implementation lenses. **Only the
historical-patterns sweep was genuinely uncovered.** Round 2's value was
therefore not *new ground* but **depth and adversarial intent**: the same
concerns, re-asked against a materially revised plan, by lenses that
knew what round 1 had already found and were told to look past it.
That intent is visible in the results — round 2 found the plan's
*corrections* were themselves wrong in eight places, which round 1,
checking the first draft's findings, could not have done.

Round 2's findings are recorded in §11.7.

### 11.7 Round 2 — six lenses, and what they overturned

Round 2 ran six lenses against this revision. Every BLOCKING claim was
verified against the live code before acceptance — several were
re-verified by hand after the lens reported them, and the lens's own
citations were checked line by line.

| Lens | Agent | Verdict |
|---|---|---|
| Persistence and store semantics | `database-operations-specialist` | 8 BLOCKING, 9 IMPORTANT, 3 MINOR — measured the live store (5,222,377 bytes / 469 records / 77 stuck / 10 × 390 KB blobs) |
| Deployment and operational safety | `deployment-engineer` | 5 BLOCKING, 7 IMPORTANT, 6 MINOR — *conditional approve* |
| Ecosystem-consumer impact | `general-purpose` | 2 BLOCKING, 5 IMPORTANT, 4 MINOR — read session-buddy, crackerjack, mcp-common and `~/.claude` |
| Platform API surface | `mycelium-core:platform-engineer` | 5 BLOCKING, 7 IMPORTANT, 5 MINOR |
| "Does this actually work" (implementation) | `feature-dev:code-architect` | 12 BLOCKING, 11 IMPORTANT, 9 MINOR — *revise before executing* |
| Historical patterns | `Explore` | 4 BLOCKING, 6 IMPORTANT, 8 MINOR — swept 47 decisions, 24 ADRs, 30 live plans, ~250 archived plans |

**Round 2's cross-reviewer BLOCKERs (3+ lenses agreed):**

**R-B1 — the envelope conflated two `type` semantics.** Lenses 2, 3, 4
and 5 found it independently, and it is the load-bearing error of the
whole plan: `TaskType` is a *routing* classification
(`workflow`/`ai_task`/`rag_query`/…) while the adapters branch on
`code_sweep`/`quality_check`/`focused_review`/`ingest`/`query` —
**zero overlap**. Constraining `task["type"]` to the enum would have
broken llamaindex's query path, agno's task-type selection, prefect's
`quality_check` operation, the shipped `mahavishnu workflow quality-check` command, the `jot_dispatch` lane, the tool's own
documented example, and two live tests. **Fix:** §4.11, §4.2 row 12,
Phase 1 task 1 — the envelope carries `routing_type` (bounded,
server-derived) and `operation` (free-form, adapter-facing).

**R-B2 — `TaskParams` as a closed model silently dropped eleven live
adapter keys.** Lenses 2, 4 and 5 agreed, with lens 5 adding that the
adapters call `.get()` on `params`, so it must also be handed over as a
**plain dict**. **Fix:** Phase 1 task 1 — `extra="allow"` plus an
explicit passthrough, and the projection emits a dict.

**R-B3 — both version classifications were wrong.** Lenses 2 and 4
agreed, against the repo's own policy at `mcp/tool_versions.py:8-10`.
Phase 1's request change is not "additive new top-level keys" — the
envelope's key set is unchanged and what changed is the *semantics* of
`params` and `task_type`. Phase 4's arithmetic was also internally
contradictory (`1.1.0 → 2.0.0` while Phase 1 sets `1.2.0`). **Fix:**
Phase 1 task 2 and Phase 4 task 6 — and with the corrected envelope
design the Phase 1 change really is MINOR, so the classification now
follows from the design rather than being asserted.

**R-B4 — Phase 2 pointed at a chain table that is dead in production.**
Lens 5 found it; it is the finding that would have made **REQ-C01 false
on the day Phase 2 landed**. `core/task_router.py` has no
`generate_fallback_chain` at all — the live table is
`core/routing.py:DEFAULT_FALLBACK_CHAINS`, and `task_router.py`'s own
preference orders resolve adapters through an `AdapterManager` that is
**always empty in production**. **Fix:** Phase 2 task 2 — both tables,
with the live one named; and §6's `core/routing.py` line reconciled with
it.

**R-B5 — Phase 6 would have built a second composition executor.** Lens
6 found it against the repo's own history: `core/conductor.py` **is** a
shipped DAG composition executor with dependency-ordered data flow
across adapters, built by two shipped plans, with integration tests —
and the plan asserted twice that "the piece does not exist". The real
gap is a **one-line stub** (`execute_capability` returns
`status="planned"`). **Fix:** §4.15, Phase 6 task 1 — extend the
conductor.

**R-B6 — the store inventory was wrong in a way that drove everything
downstream.** Lens 1 found that the plan's "four persistence trails" are
**two backing stores and five key namespaces**, that the trail the plan
called "the durable MCP KV" is the same process-local dict
(`core/state_backends/mcp.py`'s own docstring says so), and that the
trail the inventory omitted is the pool lane's own (`routing/v1/`). The
durable store the repo already has is `core/event_store.py` (PostgreSQL),
already used by the pool lane's idempotency path. **Fix:** §4.2 row 6,
Phase 3 tasks 6 and 6b.

**R-B7 — the pool lane's workflow record had nowhere to live.** Lens 1
found that Phase 5 task 0's two options both violate §2.1 (even one
write to the whole-document store is a 5.2 MB rewrite) and that the
missed option — per-key substrate records with a `get_workflow_status`
fallback — is the only one that satisfies it. Lens 5 separately found
that `register_pool_tools(mcp, pool_manager)` has **no store access at
all**, so Phase 5 could not write a record as written. **Fix:** Phase 5
tasks 0 and 2.

**R-B8 — Phase 5 repeats a documented 2026-08 failure.** Lens 6 found
`docs/feature-tracking/2026-09-25-pool-worker-mcp-audit.md`: a
pool-lane `workflow_id` that could not be read back, with the cause
recorded as *"durable key-value persistence not configured for
`workflow-results/{workflow_id}/`"*, and
`docs/decisions/2026-09-25-langgraph-as-engine-adapter.md` calling that
prerequisite *"more load-bearing than it appeared"*. **Fix:** Phase 5
depends on the store landing, and the read-back assertion is added to
its Integration Contract.

**Round 2's single-lens BLOCKERs** — the remaining findings are recorded
in the phases they affect: the repository allowlist's four
implementations and hardcoded `~/Projects` (§4.2 row 11,
Phase 5 task 5); the caller-controlled `task_type` reaching a Prometheus
label and the workflow id (§4.11); the write/read validation asymmetry
in the outcome writer (§4.11, Phase 3 task 6); `cancel_workflow` being
a no-op in every adapter (Phase 3 task 3); the missing `PARTIAL` in the
lifecycle superset (Phase 3 task 5); the health feed's bare-settings
probe making its own rollback signal unreachable (Phase 2 task 6); the
missing routability kill-switch (Phase 2 task 7); `pydantic_ai`'s boot
failure (Phase 2 task 1); the unenforced reduced-permission-mode
control (Phase 6 task 4); the launcher's stderr loss (Phase 7 task 3);
the absent dispatch record (Phase 7 task 1); the fourth envelope
builder (§4.4); the unversioned-tool class being nine wide, not three
(Phase 5 task 8); the false cross-plan claims about the backlink plan
(§4.12.4, §11.6); and the task-numbering ambiguities (Phases 5, 6, 8).

**What round 2 did *not* overturn.** The §4.2 duplication table's
*diagnoses* — all ten original rows still name the right duplications,
and two more were added. The §4.11 trust-boundary analysis. The §9
Temporal-shaped model. The §4.5 store measurement. The §4.8 prior-art
convergence. The decision that cost accounting is deferred. And the
core claim of the plan — that the control plane should own workflow
identity and dispatch substrate-obliviously — which no lens disputed.

**Round 2's own caution, recorded for the next reviewer.** Two of the
six lenses re-raised `except TypeError, ValueError:` as a Python 2
syntax error across ~45 files. It is **not** a defect: **PEP 758**
allows unparenthesized multi-exception `except` in **Python 3.14**,
which is this repo's target. Verified by import. No action.

## References

- `mahavishnu/core/adapters/base.py:43` — `OrchestratorAdapter`, the
  interface every engine and the worker adapter already share.
- `mahavishnu/core/adapters/worker.py:33` — `WorkerOrchestratorAdapter`.
- `mahavishnu/core/bootstrap.py:374-377` — the worker adapter's
  registration.
- `mahavishnu/core/workflow_execution.py:36` —
  `initialize_workflow_state`, the one workflow-record creation point.
- `mahavishnu/core/workflow_execution.py:182` — `process_single_repo`,
  the one-adapter-per-repo fan-out.
- `mahavishnu/core/workflow_execution.py:635` —
  `execute_workflow_with_fallback`, the fallback-not-sequence executor.
- `mahavishnu/core/routing.py:138` — `TaskRouter.DEFAULT_FALLBACK_CHAINS`.
- `mahavishnu/core/cost_optimizer.py:43` — `ADAPTER_COSTS`.
- `mahavishnu/workers/contract/state.py:6` — `WorkerLifecycleState` and
  its transition table.
- `mahavishnu/cli/demo_cli.py:4098-4108` — the proven two-stage
  composition.
- `docs/cookbook/workflows.md:204` — how a workflow is "generated" today.
- `docs/decisions/wire-up-contract.md` — the policy this plan implements.
- `scripts/audit_orphans.py`, `scripts/audit_requirements.py` — the
  gates.

## 12. Phase 1 implementation record

Phase 1 lives on `feat/control-plane-consolidation` (branch base
`9ddd2af5`, rebased onto `main` at `0d4987bd`). **It is merged into
`main`** — the squash-merge commit is subject `merge: feat/control-plane-consolidation -> main`.
A fresh reviewer read the whole-branch diff against §4.10, §4.11, §4.14
and §5 Phase 1, traced every consumer of the task dict, and probed the
boundary adversarially. It confirmed the five named controls hold at the
boundary and reported **one Critical, five Important and eight Minor**
findings.

A second ensemble review — three reviewers, dispatched through the
repo's own stage-2 gate — then read the same diff and reported **three
Important** findings and **two documentation** findings. Those are fixed
in the fix pass recorded below.

### Fixed in the Phase 1 whole-branch review

| Finding | What was wrong | The fix |
|---|---|---|
| **C1** | `#: req: REQ-C14` is a Sphinx-style comment; the audit's pattern is `#\s*req:`, so the audit found **zero** references in `workers/openhands.py`. REQ-C14 read as delivered and was untraceable — and declaring it without a visible marker would have made it an *orphan*, taking the audit's exit code to 1 | the marker is a plain comment, and REQ-C14 is declared in the frontmatter in the same change |
| **I2** | `repos` was a declared `TaskParams` field, so `params={"repos": [...]}` bound to it and was projected to the adapter's top level — while the server's *validated* scope never reached the envelope. The count cap was computed from a list the caller chose, and an unvalidated path list landed in the durable workflow record and the Prefect flow-parameters document | the scope moved to `TaskControlParams.repos` (server-owned) and every builder passes the scope it resolved; the `target` containment check moved with it |
| **I1** | the projection wrote `permission_mode` into the task dict and nothing read it, so the mode that reached the CLI was the registry default — `yolo` for `terminal-qwen` | the mode is threaded from the envelope through the worker adapter to the worker factory; the operator's `workers.permission_modes` still wins, the registry default is the last resort |
| **I4** | the OpenHands socket path ends on `finished \| error \| stuck`; the REST fallback looked for `completed`, so a finished conversation fell through to the 600 s timeout | both paths read `TERMINAL_EVENT_KINDS` / `FAILED_EVENT_KINDS` |
| **I5** | `trigger_workflow` was bumped to `1.2.0` (MINOR) on a rationale — *passthrough* — that the same task section had already narrowed to an allowlist. The shipped change filters `params`, refuses an over-long `task_type`, and refuses a `target` that leaves the repo: two of the three make a previously-successful call fail | the version moves to **2.0.0** (MAJOR under the registry's own policy), and this plan's bullet is corrected — Phase 4's bump becomes `2.0.0 → 3.0.0` |

### Fixed in the merge-review fix pass

The stage-2 ensemble review (three reviewers: `python-pro`,
`critical-audit-specialist`, `documentation-review-specialist`) read the
whole-branch diff and returned three `needs_adjustment` verdicts. Each
finding was verified against live code before anything was changed, and
each fix is a RED→GREEN cycle.

| Finding | What was wrong | The fix | Test |
|---|---|---|---|
| **Important — the worker cap was inert** | `MAX_COUNT` was enforced only in the projection's *explicit*-count branch, and **no builder sets an explicit count**: `_effective_count()` returns `None` when unset, the projected dict omits `count`, and `core/adapters/worker.py` fell back to an uncapped `len(repos)`. A 500-repo scope minted 500 workers in one dispatch, and this plan's "enforced in the effective count at projection time" was false | the cap moved to where the workers are minted: `core/adapters/worker.py` clamps the count it spawns to `MAX_COUNT`. The projection cannot supply the default itself — the adapter is called with a *different* repo list than the scope (the workflow lane dispatches once per repo, the router lane passes the whole scope), so a scope-derived count would mint one fleet per repo | `test_the_worker_fan_out_is_capped`, `test_an_explicit_count_above_the_cap_is_clamped` |
| **Important — `deadline_seconds` was capped at one hour** | the field carried `le=MAX_TIMEOUT` (3600), so `trigger_workflow(timeout=7200)` — which worked before the envelope existed — died in pydantic validation before the workflow started. The cap also contradicted the module's own docstring ("hours or days") and the plan's MAJOR rationale did not list the break | the deadline is finite and positive but **not capped above** (`gt=0`, `allow_inf_nan=False`); the leg timeout keeps the cap. The envelope's deadline is also now the bound the tool enforces (`asyncio.wait_for` reads `envelope.control.deadline_seconds`), so the field is not decorative | `test_a_deadline_longer_than_one_hour_is_accepted`, `test_a_timeout_longer_than_one_hour_is_accepted`, `test_the_envelope_owns_the_bound_that_is_enforced` |
| **Important — the CLI's operation collided with llamaindex's vocabulary** | the projection writes the free-form operation into `task["type"]`, which is the adapter's *behaviour selector*. llamaindex's vocabulary is closed (`ingest`, `query`, `ingest_and_query`), so the CLI's `quality_check` / `ai-sweep` and the router's `general` became per-repo "Unknown task type" failures — which llamaindex still reported as a **completed** workflow | every adapter has its own vocabulary, so the projection resolves the operation against the adapter's: an operation the adapter dispatches is passed through, and one it does not own becomes the adapter's own default (what it runs when the key is absent). The MCP tool refuses a `task_type` the adapter does not implement, so a caller is told rather than handed a different task | `test_an_operation_the_adapter_cannot_dispatch_becomes_its_default`, `test_the_quality_check_hands_llamaindex_a_type_it_dispatches`, `test_an_unimplemented_task_type_is_refused` |
| **Documentation — `trigger_workflow`'s docstring** | the tool went `1.1.0 → 2.0.0` and the docstring still described the `1.1.0` contract | the docstring lists the breaking changes: the `params` allowlist, the 100-character `task_type` cap, the repo-relative `target` rule, `adapter="worker"`, the vocabulary rule, and the timeout's new shape | `tests/unit/test_mcp_server_core.py` |
| **Documentation — this plan's status** | the status block claimed Phase 1 "is merged into `main`" — only the branch has it — and §12 still read "offered for merge" | the status block names the branch and says the merge has not happened; §12 records the branch base and head | — |

### Fixed in the post-rebase stage-2 review

The stage-2 ensemble review was re-run against the **rebased** branch,
because the branch changed materially since it last ran: 13 commits
replayed onto `main` at `0d4987bd`, the MCP tool rename sweep, and the
documentation fixes above. Three reviewers were dispatched through the
repo's own gate (`python-pro`, `critical-audit-specialist`, and
`performance-review-specialist` as the random generalist). Two returned
`pass` and one `needs_adjustment`, so the gate's rule (≥2 `pass` →
proceed) opens the merge; the `needs_adjustment` findings are fixed
below.

One reviewer's reply lost the opening `<` of its verdict block to the
pool's capture window, so the parser read it as malformed. The reply's
own text was intact and is what the findings below come from.

| Finding | What was wrong | The fix | Test |
|---|---|---|---|
| **Important — the workflow lane multiplied the fan-out by the scope** | the projection's explicit-count branch computes `min(count, len(scope), MAX_COUNT)` — a **scope-derived** count. The workflow lane dispatches once per repo, and the count travelled into each of those dispatches: a count of 3 over 3 repos minted 3 workers per repo, 9 for the task. This is the exact failure this plan's ledger names ("a scope-derived count ... mints one fleet per repo in the workflow lane — 50 workers per repo instead of one") and the one the previous fix pass recorded as closed. It was closed only on the *unset* path — **no builder sets `control.count` today**, so the path is unreachable — and open on the explicit one | the lane that creates the multiplication is the lane that pins it: `core/workflow_execution.py` `process_single_repo` dispatches with `count: 1`. The lane already fans out one dispatch per repo, so each dispatch is one worker; a count on the task was computed against the whole scope and cannot be honoured per repo without multiplying it | `test_a_count_on_the_task_does_not_multiply_the_fleet` |
| **Important — the request-contract claim was stale in four places** | the shipped tool is `2.0.0` (MAJOR): `params` is filtered to the allowlist, an over-long `task_type` is refused, a `target` that leaves the repo is refused, and a `task_type` the adapter does not implement is refused. The plan's §4.11 still claimed "the request contract does not change" in two places, its Phase-1 rollback note repeated it, and the code comment above the envelope's construction repeated it too — so §12's claim that "this plan's bullet is corrected" was only half true: the version was corrected, the sentence was not | the three plan sentences and the code comment now state what shipped, and the two named fields (`deadline_seconds`, `leg_timeout_seconds`) keep the public `timeout` parameter's home in the envelope, which is what lets §4.11 say which of the caller's values it carries | `test_the_false_claim_appears_nowhere_in_the_package` |

### Ruled on, not changed

- **A reviewer whose verdict was truncated was read from its own text
  rather than re-dispatched.** The pool captures a window of the
  worker's output, and one reviewer's reply lost the opening `<` of
  its verdict block, so the parser read it as malformed — which is a
  fail-loud `block`. The reply's own text was intact (the findings are
  recorded in the table above), and a re-dispatch would have hit the
  same capture window, so the verdict was taken from the text rather
  than re-rolled. *Cost if wrong:* if that reply had been truncated
  further — losing findings rather than one character — a finding would
  have shipped unread. It was checked: the captured reply is the whole
  verdict block, one character short of its opening tag.
- **The `needs_adjustment` findings were fixed even though the gate's
  rule already opened the merge.** Two reviewers passed and one asked
  for an adjustment, so §4.4's rule (≥2 `pass` → proceed) was
  satisfied. The findings were fixed anyway, because one of them —
  the fan-out multiplication — contradicts a security property this
  plan's own ledger records as holding, and a ledger that overstates
  a property is the defect. *Cost if wrong:* the merge waits on two
  small changes instead of shipping on the passes.
- **I3 — Phase 1 opened the worker dispatch path ahead of Phase 2's gate.**
  That is the plan's design: §4.11's "Phase 1 and Phase 2 remove both
  barriers", and §8's cut order puts the trust boundary first. The
  boundary is in place, and the one control that was inert (the
  permission mode) was fixed in the same pass. *Cost if wrong:* a
  `trigger_workflow(adapter="worker")` caller can now spawn a
  `terminal-claude` worker where every such call previously died on
  `ValueError("Task must include 'prompt' field")`.
- **The plan's "one worker per repo" count rule is not the rule the
  workflow lane runs.** The plan's *operative* rule — "`count` is OMITTED
  from the projected dict when it is `None`" — is what the code follows;
  in the workflow lane the adapter is called per repo, so the adapter's own
  default is 1. *Corrected (fix pass, 2026-11-08):* this entry used to
  claim "the security property holds either way". It did not. With the
  count omitted, `core/adapters/worker.py` fell back to an uncapped
  `len(repos)`, so a 500-repo scope minted 500 workers in one dispatch.
  The property now holds **because** the adapter clamps what it spawns
  (see the fix-pass table below). *Cost if wrong:* the projection would
  have to carry a scope-derived count, and that mints one fleet per repo
  in the workflow lane — 50 workers per repo instead of one.
- **The repo list is not hard-bounded at 50.** The scope is the server's,
  and a fleet may legitimately name more than 50 repos; refusing the
  envelope would fail a legitimate workflow. The property the sentence
  protects — never mint more than 50 one-shot workers — is enforced where
  the workers are minted: `core/adapters/worker.py` clamps the count it
  spawns to `MAX_COUNT`, and the projection bounds the explicit count it
  supplies. What is bounded is **one dispatch**; the number of dispatches
  is the scope, and the workflow lane dispatches once per repo.
  *Cost if wrong:* a caller can name more than 50 repos, and each repo
  gets its own worker — the fleet-wide total follows the scope, not the
  count.
- **REQ-C14's exit criterion ("completes a real conversation against the
  current SDK") is unmet for environmental reasons** — no `openhands` SDK
  is installed, it is not a declared dependency, and there is no server on
  `localhost:3000`. The wire contract is pinned by tests instead
  (`initial_message`, `/sockets/events/{conversation_id}`, the `kind`
  discriminator, the `finished | error | stuck` terminal set). The
  criterion stays marked **NOT VERIFIABLE HERE**, not "met".

### Deferred minors

`MAX_OPERATION_LENGTH`'s unsourced number; `deadline_seconds` not being
projected into the persisted record; `preference_order` being declared
but never populated; `_main_cli.py`'s missing `from __future__ import annotations`; the raw caller bag written into the durable record on the
timeout/error branches; `record_repo_processing_time` keeping a parameter
it deletes; and the AST guard test scanning only
`core/workflow_execution.py`.

From the merge-review fix pass:

- `submit_workers` overwrites a `runtime_kwargs` `permission_mode` with
  `None` — the operator's per-call mode does not reach the CLI when the
  caller did not set one. *Cost:* the **registry** default applies
  instead (`registry.py:202`), which is `acceptEdits` for
  `terminal-claude` and **`yolo`** for `terminal-qwen`. The envelope's
  own table (`DEFAULT_PERMISSION_MODES`) is `plan` for `terminal-qwen`,
  but that table only governs the **adapter** path: the pool lane
  (`pools/mahavishnu_pool.py:495`) calls `submit_workers` without a mode
  and never projects an envelope, so a pool-dispatched `terminal-qwen`
  worker runs `yolo`. *Corrected (merge-review fix pass, 2026-11-13):*
  this entry previously claimed the fallback was `plan` and that "the
  `yolo` case the envelope closed is not reopened". The first half was
  wrong (the fallback is the registry default, `yolo`), and the second
  half was true only of the adapter path. The `yolo` case IS reopened on
  the pool path — the envelope closed it for the adapter lane only.
- **llamaindex still reports a workflow as `completed` when every repo
  failed.** The operation is resolved now (the fix pass), so the router
  no longer hands it something it cannot dispatch — but the adapter's
  own aggregate status does not count per-repo failures, so a run where
  every repo failed reads as a success to the router and to
  `trigger_workflow`'s caller. *Cost:* a caller that asks for behaviour
  llamaindex cannot do gets an error at the boundary now (the fix
  pass), but a run that fails for any *other* reason still reports
  success. This is the adapter's own reporting contract, not the
  envelope's.

From the post-rebase stage-2 review:

- **The target-containment validator does blocking path resolution in
  the async path.** `core/task_envelope.py` resolves each repo root and
  each joined target with `Path.resolve()` — two calls per repo, 62 for
  a 31-repo scope — inside a pydantic validator that the async MCP
  handler runs on the event loop. *Cost:* a few milliseconds of blocked
  event loop on a large scope, which the project's own rule ("all I/O
  in the orchestration layer is async") does not allow. *Not fixed
  here:* the resolution is what makes the containment check symlink-safe
  — dropping it re-opens the escape it closes — and the honest fix is to
  move the check off the event loop, which is a change to the
  validator's calling contract rather than a line in it.

### Regression evidence

| Run | Failing | Passed |
|---|---|---|
| After Phase 1 | 189 | 19148 |
| After the fix pass | 185 | 19171 |
| After the merge-review fix pass | 155 | 20015 |

The last row is **not directly comparable** with the rows above: the
worktree has since gained the gitignored artifacts the earlier run
lacked, so more tests are collected now. What it does establish is that
**no failure in a changed file survives**. The only failures in the
files this branch touched are the two in `tests/unit/test_mcp_server_core.py`
that need `session_buddy` importable (it is not installed in the
worktree venv), and the one in `tests/unit/test_main_cli.py`
(`TestPoolSpawn::test_pool_spawn_error`) which fails identically at the
pristine branch head `a4800033` — verified by running it in a detached
worktree at that commit.

One new failure in the diff is an order-dependent Textual test that
passes 120/120 in isolation and touches no changed code; five are the
re-pinned behaviour-change tests. Every remaining failure's signature is
environmental — a fresh worktree lacks the gitignored artifacts
(`settings/repos.yaml`, `settings/ecosystem.yaml`, oneiric caches,
`.crackerjack/`, `docs/plans/.archive/`, the rubric decision files).

### Fix-pass evidence

Each fix was verified by TDD: the test was written first, watched fail
against the unfixed code, and watched pass after the change.

- `Final: fixed the inert worker cap — test_the_worker_fan_out_is_capped RED→GREEN (75 workers minted for a 75-repo list before the fix; 50 after), suite 155 failed / 20015 passed`
- `Final: fixed the one-hour deadline cap — test_a_deadline_longer_than_one_hour_is_accepted RED→GREEN (ValidationError before the fix), suite 155 failed / 20015 passed`
- `Final: fixed the operation/vocabulary collision — test_an_operation_the_adapter_cannot_dispatch_becomes_its_default RED→GREEN (the projection carried "quality_check" to llamaindex before the fix), suite 155 failed / 20015 passed`
- `Final: fixed the two documentation findings — the trigger_workflow docstring and this plan's status block, suite 155 failed / 20015 passed`

From the post-rebase stage-2 review:

- `Final: fixed the workflow lane's fan-out multiplication — test_a_count_on_the_task_does_not_multiply_the_fleet RED→GREEN (the per-repo dispatch carried count 3 into all three dispatches before the fix; 1 after), suite 4 failed / 314 passed`
- `Final: fixed the stale request-contract claim — test_the_false_claim_appears_nowhere_in_the_package RED→GREEN (mcp/server_core.py carried the claim before the fix; nothing in the package does now), suite 4 failed / 314 passed`

The 4 failures in that run are the same 4 that fail at a pristine
`main` (`TestFastMCPServerInit`'s two tracing tests and `TestLifecycle`'s
two start tests), verified by running them in a detached worktree at
`main` — they are pre-existing, not from this branch.

### Not verified here

The automated commit security review could not complete in this session:
its reviewer CLI reports `[claude-code:unrecognized_model]` for the
session's model, so the model's reply could not be read
(`~/.claude/security/log.txt`). A push re-runs it.
