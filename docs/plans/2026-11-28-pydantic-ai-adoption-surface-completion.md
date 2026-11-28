---
status: active
role: implementation
kind: audit
date: 2026-11-28
last_reviewed: 2026-11-28
superseded_by:
blocks_on: []
topic: pydantic-ai-adoption-surfaces
title: "Pydantic AI adoption across the fleet — the surfaces the first audit did not reach"
related:
  - docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md
  - docs/plans/2026-10-03-eval-adapter-phase1.md
  - docs/plans/2026-11-27-native-llm-routing-evaluation.md
  - docs/specs/2026-11-27-native-llm-routing-service-design.md
  - docs/plans/2026-11-19-fleet-standardisation.md
  - docs/plans/2026-11-27-native-llm-routing-evaluation.md
---

# Pydantic AI adoption across the fleet — the surfaces the first audit did not reach

**Date:** 2026-11-28
**Status:** research record. No implementation is authorised by this document.
**Companion:** `docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md` (the first
audit) covers memory, compaction, code mode, Pax, ACP, durable execution, the
engine adapters, embeddings and the model layer. **This document covers what
that audit did not reach**, and exists because that audit's own Decision Rule
(§10) requires a recorded verdict on *every* adoption surface.

## 1. Outcome

A recorded verdict — replace, wrap, or reject — on the adoption surfaces the
first audit did not examine, with the evidence that produced each verdict.

The two largest gaps are **pydantic-evals** (mentioned once, in a version
baseline) and **pydantic-graph** (dismissed in a single table row). Both gaps
are load-bearing, and they resolve in opposite directions:

- **pydantic-evals: ADOPT.** It hides roughly four thousand lines of live,
  hand-maintained evaluation machinery, about half of which is a direct
  reimplementation of a shipped library feature — including the LLM-as-judge
  capability the fleet's own origin plan deferred to a "Phase 2" that never
  happened.
- **pydantic-graph: REJECT.** A sweep of about 45 fleet state machines, DAGs
  and node-graphs found **zero** clean fits. The corrected verdict is *wider*
  than the first audit's one-row dismissal, not narrower — but it points away
  from the library and toward a consolidation the library would not have
  delivered: five duplicated circuit breakers, two duplicated workflow DAGs,
  two dependency-graph implementations, and nineteen duplicated status enums.

Three findings sit above the library-adoption questions, because they are not
about swapping a library at all:

- **Instrumentation is a free win.** No repo in the fleet emits a single
  `gen_ai.*` span, yet Akosha already parses those columns into its OTel
  receiver. The consumer half exists; the producer half does not.
  pydantic-ai's `Instrumentation` is a **base** dependency, so this is a
  strict addition that deletes no fleet code.
- **The fleet already depends on pydantic-ai and uses about a tenth of it.**
  `mahavishnu/adapters/ai/pydantic_ai_adapter.py` is 1,095 lines that call
  four pydantic-ai APIs. The gap is not duplication; it is incompleteness.
- **Two live bugs in that adapter**, one of which raises `AttributeError` on
  every successful `execute_agent()` call. Neither depends on an adoption
  decision and both are independently shippable.

## 2. Goals

1. Complete the first audit's Decision Rule by covering the surfaces it missed.
2. Record what changes if the fleet adopts pydantic-evals, with a per-file
   deletable-versus-fleet-specific split rather than a general endorsement.
3. Separate the three *different* pydantic-graph questions the first audit
   collapsed into one row.
4. Name the pydantic-ai core and harness capabilities that map onto fleet
   surfaces the first audit never asked about.

## 3. Non-Goals

- **Not a routing decision.** Option D is settled in
  `docs/plans/2026-11-27-native-llm-routing-evaluation.md` §12.
- **Not a memory decision.** §4.4 of the first audit settles it: reject.
- **Not an embeddings decision.** Settled in
  `docs/plans/2026-11-19-fleet-standardisation.md` §1.
- **Not a harness decision.** Phase C of the first audit owns it.
- **Not a spec.** Implementation, if authorised, gets its own spec.

## 4. Current Findings

### 4.1 The availability reality the first audit recorded from a different machine

The first audit (§4.1.1) states `pydantic-ai` **2.76.0**. The mahavishnu venv
on this machine has **2.71.0**. Three of the five packages are in a different
state than the audit assumed:

| Package | First audit (§4.1.1) | This machine, verified by import | Consequence |
|---|---|---|---|
| `pydantic-ai` | 2.76.0 | **2.71.0** | Audit is one release ahead; the API surfaces below were verified against 2.71.0 |
| `pydantic-graph` | 2.76.0 | **2.71.0**, installed transitively (`pydantic-ai-slim==2.71.0` requires `pydantic-graph==2.71.0`) | Present, but **unclaimed** — zero `pydantic_graph` imports in fleet source |
| `pydantic-evals` | 2.76.0 | **not installed** (`ModuleNotFoundError`) | **A new dependency**, not a dormant one |
| `pydantic-ai-harness` | 0.76.0 | `pydantic-ai-harness[ipython]>=0.71.0` (`pyproject.toml:159`) | Present |
| `logfire` | not assessed | installed **only in oneiric** (`oneiric/adapters/monitoring/logfire.py`) | The Logfire-backed eval path carries install + auth friction |

`pydantic-ai-slim[mcp,openai,anthropic,google,groq]>=2.55.0` sits in the
optional `ai` dependency group (`pyproject.toml:344`).

**A version-drift warning, in both directions.** The first audit's 2.76.0
baseline is *newer* than what this machine resolves (2.71.0), and it is
*older* than what upstream now ships — 2.77.0 has superseded it. Any
evaluation must therefore target the pinned version, and note that
`pydantic-graph`'s release train is bound to pydantic-ai's:
`pydantic-ai-slim==2.71.0` declares `Requires-Dist: pydantic-graph==2.71.0`,
so the graph package cannot be upgraded independently.

`pydantic-graph` is also **unclaimed**: it is installed transitively, and
**zero fleet source files import `pydantic_graph`**.

**Every API this document recommends was verified present in the installed
2.71.0**, by import rather than by documentation:

```
Agent.from_file                 YES      DeferredLoadingToolset    YES
AgentSpec                       YES      ApprovalRequiredToolset   YES
IncludeReturnSchemasToolset     YES      SetMetadataToolset        YES
RenamedToolset                  YES      PrefixedToolset           YES
FilteredToolset                 YES      MemoryTool                YES
FileSearchTool                  YES      CodeExecutionTool         YES
WebSearchTool / WebFetchTool    YES      UsageLimits               YES
capture_run_conversation        YES
```

`UsageLimits` fields, verified: `cost_limit`, `request_limit`,
`tool_calls_limit`, `input_tokens_limit`, `output_tokens_limit`,
`total_tokens_limit`, `per_request_input_tokens_limit`,
`count_tokens_before_request`.

### 4.2 pydantic-evals — the largest surface the first audit never examined

The first audit mentions `pydantic-evals` exactly once, in the version
baseline (§4.1.1). It has no adoption-surface analysis at all.

**The fleet maintains a complete evaluation framework, and it is live.**

| File | Lines | Role |
|---|---|---|
| `mahavishnu/core/eval/engine.py` | 656 | `EvalEngine`, `EvalSuite`, `ModelBackend`, `ModelConfig`, `CostBudget`, `TokenUsage` |
| `mahavishnu/core/eval/storage_backends/sqlite.py` | 338 | `SqliteEvalStorage`; tables `runs`, `case_results`, `scores` |
| `mahavishnu/core/eval/report.py` | 232 | `render_run_markdown`, `write_run_markdown` |
| `mahavishnu/core/eval/storage.py` | 218 | `EvalStorage` ABC, `EvalSummary`, `RunRecord`, `CaseRecord`, `ScoreRecord` |
| `mahavishnu/core/eval/_registry.py` | 144 | oneiric entry-point discovery for four extension groups |
| `mahavishnu/core/eval/dataset.py` | 88 | `Dataset`, `DatasetCase`, `DatasetLoader` |
| `mahavishnu/core/eval/scorers/contains.py` | 81 | `ContainsScorer` |
| `mahavishnu/core/eval/scorer.py` | 77 | `Scorer` ABC, `Score` |
| `mahavishnu/core/eval/paths.py` | 73 | path resolution |
| `mahavishnu/core/eval/settings.py` | 67 | `EvalSettings` |
| `mahavishnu/core/eval/scorers/exact_match.py` | 59 | `ExactMatchScorer` |
| `mahavishnu/core/eval/model_backends/mock.py` | 41 | `MockModelBackend` |
| `mahavishnu/core/eval/loaders/jsonl.py` | 94 | JSONL dataset loader |
| `mahavishnu/core/eval/__init__.py`, `_compat.py`, 4 × `__init__.py` | 103 | exports, oneiric-action shim |
| **Total** | **2,266** | |

Plus the surrounding surfaces: `mahavishnu/cli/eval_cli.py` (350),
`mahavishnu/mcp/tools/eval_tools.py` (473), `mahavishnu/mcp/eval_feed.py`
(193), `mahavishnu/pools/eval_pool.py` (323) — **1,887 more lines**.

It is wired, not vestigial: three MCP tools are registered
(`eval_register_dataset`, `eval_run_suite`, `eval_get_run` —
`mahavishnu/mcp/bootstrap.py:796`), three integration tests exist
(`test_eval_cardinality.py`, `test_eval_smoke_subprocess.py`,
`test_eval_tools_e2e.py`), and a 29-case golden set ships at
`docs/eval/dogfood-v0.jsonl`.

#### 4.2.1 The origin plan already deferred the capability pydantic-evals ships

`docs/plans/2026-10-03-eval-adapter-phase1.md` is `status: complete` and
states: *"Phase 1 delivered and merged; Phases 2-5 remain out of scope and are
tracked separately."* Its Non-Goals list names what was deferred:

1. Multi-model A/B comparison (Phase 2).
2. Regression detection across runs (Phase 3).
3. Agent-trajectory / multi-turn evaluation (Phase 5).
4. CI integration / PR gating (Phase 3).
5. LangSmith bidirectional sync (Phase 2).

And `mahavishnu/core/eval/scorer.py` carries the deferral in its own
docstring: *"Scorers that need a model call (LLM-as-judge) land in Phase 2 as
`async def score` with `asyncio.to_thread` dispatch."*

**pydantic-evals ships LLM-as-judge as a first-class evaluator.**
`LLMJudge(rubric=..., score=..., assertion=..., include_input=...)` returns
assertion results (pass/fail), numeric scores, or both, each with a reason —
and `assertion={'evaluation_name': ...}` names the result. There is also a
documented pattern for measuring judge agreement against human labels
(`JudgeAgreement` report evaluator, tabulating the judge's verdict into a
confusion matrix and an agreement percentage).

That is Phases 2-5 — multi-model comparison, regression detection, agent
trajectory evaluation — as a library the fleet already half-built around.

#### 4.2.2 Per-file: what pydantic-evals replaces, and what it must not touch

| Fleet surface | pydantic-evals counterpart | Verdict |
|---|---|---|
| `scorers/exact_match.py` (59) | `EqualsExpected` | **REPLACE** — the same function |
| `scorers/contains.py` (81) | `Contains(value=..., case_sensitive=...)` | **REPLACE** — the same function. Its docstring already calls itself "the honest middle ground between exact match and an LLM judge"; upstream ships the third option |
| `scorer.py` (77) — `Scorer` ABC, `Score` | `Evaluator` → `EvaluationReason(value, reason)`; assertions *and* scores | **REPLACE** — upstream splits pass/fail assertions from numeric scores; the fleet has only scores |
| `dataset.py` `DatasetCase` (88) | `Case(name, inputs, expected_output, metadata)` | **REPLACE** |
| `dataset.py` `Dataset` — `content_hash`, `version`, non-empty validator | `Dataset(name, cases, evaluators, report_evaluators)` | **WRAP** — keep content-hash identity; it is a fleet guarantee, and upstream's `Dataset` has no equivalent |
| `dataset.py` `DatasetLoader` ABC + `loaders/jsonl.py` (94) | `pydantic_evals.datasets` (CSV/JSONL) | **REPLACE** the ABC; keep JSONL as a thin adapter if the fleet wants the hash |
| `model_backends/mock.py` (41) | `TestModel`, `FunctionModel` | **REPLACE** |
| `engine.py` `ModelBackend` Protocol (`:150`) | `Model` / `WrapperModel` | **REPLACE** — the fleet's `complete(prompt, model_config)` is not upstream's `request(messages, model_settings)`; a `WrapperModel` adapter is the clean seam |
| `engine.py` `TokenUsage` (`:113`) | `RunUsage` | **REPLACE** (field names differ) |
| `engine.py` `EvalSuite` (`:187`) | `Dataset` + `Model` | **REPLACE** |
| `engine.py` `_run_one_case` (`:356`), `_score_case` (`:414`), `_build_summary` (`:503`) | `Dataset.evaluate()` / `evaluate_sync()` | **REPLACE** — upstream adds concurrency, assertions, per-case reasons, and report-level analyses the fleet has no concept of |
| `engine.py` `ModelConfig` pricing (`input_cost_per_1k_tokens`, `:133`) | `ModelProfile` | **KEEP** — see §4.2.3. On this fleet's provider shape upstream's pricing is *not* better |
| `engine.py` `CostBudget` (`:178`) | `UsageLimits` | **WRAP** — upstream adds `request_limit` and token caps the fleet lacks; the USD cap stays fleet-side |
| `storage.py` (218) + `storage_backends/sqlite.py` (338) | no first-class persistent store in pydantic-evals core; Logfire is the hosted path | **KEEP** — run history, `eval_get_run`, and the health feed are fleet contracts |
| `report.py` (232) — `render_run_markdown` | `report.print()`, `report.analyses` | **REPLACE** the formatting; the *file* output path is fleet-owned |
| `_registry.py` (144) — four oneiric entry-point groups | direct instantiation of `Evaluator` classes | **REPLACE** the discovery; upstream's model is direct construction |

**Net: roughly 1,200 of the 2,266 lines in `core/eval/` are direct
reimplementations** — about half the package — and the surrounding MCP, CLI,
pool and health-feed surfaces (1,887 lines) stay, because they are the fleet's
integration surface, not the evaluation machinery.

#### 4.2.3 Three places pydantic-evals does *not* win, and must not be adopted naively

1. **Cost.** The fleet's `ModelConfig` prices tokens with
   `input_cost_per_1k_tokens` / `output_cost_per_1k_tokens` and
   `_estimate_cost` (`engine.py:622`). Upstream's `cost_limit` needs a
   `ModelProfile` price and computes `None` for a custom OpenAI-compatible
   endpoint — which is exactly this fleet's MiniMax / llama.cpp shape (first
   audit §4.6.1: *"the cost is `None` and the limit is unenforceable"*).
   **The fleet's hand-rolled pricing table is the better fit here.** Keep it;
   wrap upstream's `UsageLimits` for the token and request caps it does add.
2. **Persistence.** Upstream's report is an in-memory object. The fleet's
   SQLite backend gives run history, queryability, the `eval_get_run` MCP tool
   and the `eval` health feed (`feed.entities_count`, `cycles_total`) that
   `docs/decisions/mcp-backend-wiring-discipline.md` requires. Keep it.
3. **The Logfire path is not free.** Upstream's hosted datasets and
   experiments need the `logfire` SDK, which is installed only in **oneiric**
   (`oneiric/adapters/monitoring/logfire.py`), plus Logfire Cloud auth with
   `project:write_otlp` and `project:read_datasets`. The fleet reaches Logfire
   today through the MCP plugin and the `logfire-*` skills, not the SDK.
   Adopting `pydantic-evals` **without** Logfire is the low-friction path;
   the Logfire-backed path is a separate decision.

#### 4.2.4 The capability the fleet's summary shape cannot express

`EvalSummary` (`storage.py:35`) has exactly eight fields: `total_cases`,
`scored_cases`, `errors`, `duration_seconds`, `cost_usd`, `mean_score`,
`min_score`, `max_score`. There is no pass rate, no per-scorer breakdown, no
assertion concept, and no report-level analysis.

Upstream's report evaluators fill that gap with `ConfusionMatrixEvaluator`,
`PrecisionRecallEvaluator`, `ROCAUCEvaluator`, `KolmogorovSmirnovEvaluator` and
custom `ReportEvaluator`s producing `ScalarResult`, `ConfusionMatrix` and
`ReportAnalysis`. For a golden set that scores *how often the model got the
right answer*, a confusion matrix is the natural report — and the fleet
currently cannot produce one.

### 4.3 pydantic-graph — three questions the first audit collapsed into one row

The first audit dismisses pydantic-graph in a single cell of the §4.9 table:
*"A distributed cross-repo orchestrator | Mahavishnu and Prefect territory,
not `pydantic-graph`."* That verdict is correct for its question and silent on
two others.

**Verified `pydantic_graph` exports:** `Graph`, `GraphBuilder`, `BaseNode`,
`Decision`, `Edge`, `End`, `EndMarker`, `EndNode`, `ErrorMarker`, `Fork`,
`GraphRun`, `GraphRunContext`, `GraphRuntimeError`, `GraphSetupError`,
`GraphTask`, `GraphTaskRequest`, `Join`, `JoinItem`, `JoinNode`, `Step`,
`StepNode`, `ReducerFunction`, `ReducerContext`, `reduce_dict_update`,
`reduce_list_append`, `reduce_list_extend`, `reduce_null`, `reduce_sum`,
`StartNode`, `TypeExpression`.

**`pydantic_graph.persistence` is absent**, confirming the first audit's §4.9.1
note that V2 removed it: graph state is not snapshotted.

#### 4.3.1 Question 1 — the hand-rolled transition tables: **REJECT**

A fleet-wide sweep found **about 45 distinct state machines, transition
tables, DAGs and node-graphs** across the seven repos. **Zero of them are a
clean fit for pydantic-graph**, and the reason is a shape mismatch rather than
a quality gap.

`pydantic-graph` is a **workflow execution** library. `GraphBuilder` registers
node *classes*, infers edges from each node's `run()` return-type hint, and
`graph.run()` executes the graph to completion. The fleet's tables are
overwhelmingly **transition validators** — "is `(PROPOSED, SELECT)` legal?" —
and `settle/state_machine.py` says so in its own module docstring: *"It is
intentionally tiny: a transition table, a small `SettleRunRecord` dataclass,
and a few pure-function helpers. There is NO automatic side-effect... This
split lets the state machine be unit-tested with no IO and no mocking, which
is the property-based test surface."*

A validator that must **execute a graph** to answer a static question is
strictly worse than a dict lookup, and it would put an async engine in the
middle of a pure function that is today unit-testable with no IO.

The survey's breakdown:

| Category | Count | Why it does not fit |
|---|---|---|
| Transition-table validators | ~20 | Answer a static legality question; a graph answers it only by running |
| State stores (no edges) | ~12 | CRUD over records; no topology to model |
| Queryable graph data structures | ~8 | Queried, never executed — `graphlib`/networkx is the right primitive |
| Timer-driven circuit breakers | ~5 | `CLOSED→OPEN→HALF_OPEN` over wall-clock, not run-to-completion |
| Real DAG executors, already served better | 4 | See §4.3.2 |

Representative rejections, each verified by reading the file:

| Fleet surface | Location | Verdict |
|---|---|---|
| `SettleState` / `SettleAction` / `_TRANSITIONS` | `mahavishnu/settle/state_machine.py:72`, `legal_next` `:356` | **REJECT** — pure validator; `transition()` has one production caller (`mcp/tools/worker_contract_tools.py:753`) which also returns `legal_next` |
| `BudgetStateMachine` | `mahavishnu/core/budget.py:292` | **REJECT** — `check()` (`:359`) explicitly does *not* transition; a watchdog **polls** it, and pydantic-graph's `run()` is one-shot |
| worker contract lifecycle | `mahavishnu/workers/contract/state.py:19`, `:77` | **REJECT** — `can_transition` is a membership test used to *reject* a transition; the lifecycle is driven by external events (tmux pane death, `manager.py:289`) |
| ecosystem status sanity table | `mahavishnu/core/ecosystem_status.py:188`, `:233` | **REJECT** — a sanity check on *observed* samples; `is_valid_transition` is called only from tests |
| skill promotion policy | `mahavishnu/core/skill_governance.py:153`, `:178` | **REJECT** — a predicate that raises `ValueError` |
| migration phase machine | `mahavishnu/core/migrator.py:59` | **REJECT** — best-shaped "workflow" in the fleet, but a dual-write migration must resume across restarts with the phase persisted, and V2 removed persistence |
| migration marker ledger | `session-buddy/session_buddy/migrations/runner/marker.py:51` | **REJECT** — the most explicit state machine in the fleet, and the wrong fit: it is a durable checkpoint ledger (idempotent claim, skip-if-done, stuck-reset) doing exactly what V2's persistence removal forbids |
| `StateManager` | `mahavishnu/core/task_router.py:185` | **REJECT** — neither graph nor state machine: a persisted CRUD store over workflow records (in-memory dict + `data/workflow_state/workflows.json`). `WorkflowStatus` (`core/status.py:118`) is a flat enum with no legality rules |
| `ExecutionDAG` model | `mahavishnu/core/capabilities.py:196`/`:205`/`:212` | **REJECT** — a data model, not an executor |
| `DependencyGraph` | `mahavishnu/core/dependency_graph.py:118` (689 lines) | **REJECT** — a queryable structure (`get_ready_tasks`, `topological_sort`, `detect_cycles`), never executed |

#### 4.3.2 Question 2 — the engine DAG: **REJECT, and it is not where it looks**

A correction to the obvious reading: `mahavishnu/engines/emit_node_dispatch.py`
is **not** the DAG. It is a **dispatch table** — `_REGISTRY` (`:43`) maps
engine ids to adapters, `_EMIT_TABLE` (`:329`) maps engine ids to five
dispatchers that differ only in the `task` dict shape
(`emit_prefect_node` `:174` … `emit_pydanticai_node` `:270`).

The DAG lives one layer up, in `mahavishnu/core/conductor.py`: `plan()` (`:109`)
builds the `ExecutionDAG`, `_dispatch_dag_waves()` (`:205`) executes it
wave-by-wave with `asyncio.gather`, and `emit_flow()` (`:262`) compiles the
same DAG into a Prefect flow.

It does not fit, for five reasons:

1. **The topology is runtime-computed, not code-shaped.** `conductor.plan()`
   (`:149-161`) derives edges by matching `TypeSchema` fields, and the node
   set is one node per *required capability* — the engine serving each
   capability is a selector decision (`select_candidates`, `:83`), not fixed
   wiring. pydantic-graph registers node classes and infers edges from return
   hints, so using it means pre-declaring five engine nodes with static
   wiring and shoving the runtime plan inside them — a no-op wrapper.
2. **The five engines are alternative backends, not sequential steps.** A
   5-node graph would misrepresent the topology.
3. **No dataflow through return values.** Each node returns a `NodeHandle`
   written durably to MCP; downstream nodes consume `parent_envelope_ids`, not
   the upstream return value. pydantic-graph threads upstream output into
   downstream inputs; there is no such flow here.
4. **The concurrency model differs.** The conductor is a wave scheduler over a
   *dynamic* DAG with "wait for ALL upstreams" semantics; pydantic-graph's
   parallelism is broadcast/spread over a *static* shape.
5. **The durable path would be lost.** `emit_flow` (`:262`) compiles the same
   DAG into Prefect via `task.submit(..., wait_for=[upstream])` (`:303-307`).

The other three real DAG executors are already served better:

| Executor | Why pydantic-graph is a downgrade |
|---|---|
| `oneiric/oneiric/runtime/dag.py:87` | The fleet's most complete DAG executor: networkx + anyio task-group wave execution, per-node retry with backoff and jitter, checkpoint skip, 9 lifecycle hooks, per-node metrics and OTel spans. pydantic-graph loses durable checkpoints (V2 removal), per-node retry policy, the hook system, and runtime-shaped topology |
| `mahavishnu/mahavishnu/core/conductor.py:205` | As above |
| `mahavishnu/mahavishnu/workflows/clone_refactor_workflow.py:429` | Already on Prefect `@task` with `retries=2` and a transient-retry predicate (`:27`) |
| `oneiric/oneiric/domains/workflows.py:108` | Data-driven DAG specs; pydantic-graph's builder is code-level |

The best *conceptual* fit — `oneiric/oneiric/actions/workflow.py:470`, a
declarative step spec with `depends_on` / `retry_attempts` /
`timeout_seconds` and a parallel-batching compiler — loses to V2's removals
too: `_build_schedule` is a pure schedule generator returning
`list[list[str]]`, and the spec is *data* while the builder is *code*.

**The only two shape-compatible sites** are
`mahavishnu/mahavishnu/core/workflow_execution.py` (785 lines, a fixed linear
pipeline) and `session-buddy/session_buddy/checkpoint/orchestrator.py` (285
lines, 4 phases). Both are linear, where a graph adds only `render()` and two
span names. Not worth a dependency in a core path.

**Dependency cost.** `pydantic-graph` is already installed in mahavishnu's
venv, but only transitively, via `pydantic-ai-slim==2.71.0` in the **optional
`ai` group** (`pyproject.toml:341-344`), which `[project].dependencies` does
not carry. `conductor.py` and `emit_node_dispatch.py` are core modules on the
normal CLI/MCP path, so using pydantic-graph there means promoting it to a
hard dependency for every install, coupled to pydantic-ai's release train.
The other six repos have no pydantic-ai at all.

#### 4.3.3 Question 3 — durable state: **REJECT, and already settled**

V2 removed `pydantic_graph.persistence`. Agent-run state that must survive a
crash needs the Harness's `StepPersistence` or a durable-execution engine —
which is the first audit's Phase E, already scoped. The fleet's own durable
stores (`oneiric/oneiric/runtime/checkpoints.py:12`,
`oneiric/oneiric/runtime/durable.py:24`, `mahavishnu/settle/persistence.py`)
do this job today.

#### 4.3.4 What the fleet should do instead — the consolidation that pydantic-graph would not deliver

The survey surfaced a larger, orthogonal opportunity that pydantic-graph
would **not** have solved, and which the first audit's §4.11 noted but did not
locate:

1. **Five near-duplicate CLOSED/OPEN/HALF_OPEN circuit breakers** —
   `mahavishnu/core/resilience.py:216`, `mahavishnu/core/embedding_cache.py:68`,
   `mahavishnu/core/idempotency.py:216`,
   `akosha/resilience/circuit_breaker.py:69`,
   `crackerjack/core/timeout_manager.py:58`. **Highest value, lowest risk**
   in the survey, and it is a shared-utility problem, not a graph problem.
2. **Two near-duplicate interactive workflow DAGs** in crackerjack —
   `crackerjack/interactive.py:194` vs `crackerjack/cli/interactive.py:79`.
3. **Two dependency-graph implementations**, while `oneiric/runtime/dag.py:67`
   already uses networkx: `mahavishnu/core/dependency_graph.py:118` (689
   lines) vs `crackerjack/services/dependency_analyzer.py:63` (413 lines).
   Standardise *query* graphs on `graphlib.TopologicalSorter` / networkx.
4. **Nineteen duplicated status enums** in `mahavishnu/core/status.py:27-286`
   (327 lines), with siblings in `crackerjack/mcp/persistence.py:54`,
   `mahavishnu/workers/capabilities/_states.py:10`,
   `crackerjack/models/enums.py:33`/`:52`/`:88`,
   `session-buddy/checkpoint/policy.py:25`. This is the prerequisite for any
   state-machine consolidation.
5. **Adopt pydantic-graph's *ideas*, not the library.** Its static structural
   validation — no edges from start, no dead ends, end reachable, all nodes
   reachable — is worth copying into `mahavishnu/core/dependency_graph.py` and
   `oneiric/actions/workflow.py` as assertions. And `Graph.render()`-style
   mermaid rendering would let `conductor.plan()` visualise a *runtime* DAG,
   which static node classes could not.

**Overall pydantic-graph verdict: REJECT.** The first audit's one-row
dismissal was under-scoped, but the corrected verdict is *wider* than that,
not narrower: zero of roughly 45 fleet state machines are a fit.

### 4.4 pydantic-ai core capabilities the first audit did not ask about

The first audit's §4.9 table covers what Pydantic **cannot** absorb. These are
capabilities it **can**, that the first audit never asked about.

**Two API names in circulation do not exist in 2.71.0**, and both are worth
naming before anything else: `DeferredToolset` is absent (the real names are
`ApprovalRequiredToolset`, `CallDeferred`, `DeferredToolRequests`/
`DeferredToolResults`, and the `HandleDeferredToolCalls` capability), and
`cache_strategy` is absent (the real feature is the `Caching` capability over
`ModelSettings.cache` — see §4.4.11).

**The findings, ranked:**

1. **§4.4.7 — Instrumentation is a free win, and the consumer half already
   exists.** No repo in the fleet emits a single `gen_ai.*` span, yet Akosha
   already parses those columns. pydantic-ai supplies the missing producer
   half as a **base** dependency.
2. **§4.4.8 — The fleet already depends on pydantic-ai and uses about a tenth
   of it**, with two live bugs in the adapter.
3. **§4.4.9 — Two other repos hand-roll exactly what `output_type=` plus
   `ModelRetry` give.**
4. **§4.4.10 — The MiniMax structured-output story is narrower than the
   first audit's §4.12 states.**
5. **§4.4.11 — Four areas with no overlap at all**, recorded so they are not
   re-litigated.

#### 4.4.1 Deferred tool loading — a cheaper alternative to Phase D's code mode

The first audit's Phase D proposes **Code Mode** for the 178-tool surface, and
§4.6.1 documents two Code Mode hazards: the IPython variant cannot run under a
durable-execution engine, and Python 3.14 has CPython issue #148874, which can
wedge the IPython kernel's output stream and lose state — *"This fleet targets
Python 3.14."*

Core pydantic-ai has a **third** answer that the first audit does not
mention: **deferred tool loading**. `defer_loading=True` on a tool plus the
`DeferredLoadingToolset` and `ToolAvailabilityDeltaEvent` surface means the
model discovers tool schemas on demand rather than carrying them in every
prompt. The upstream guidance names the exact shape: *"large MCP servers, big
tool catalogs, situations where loading all tool schemas would bloat context."*

That is the fleet's 178-tool surface, described in upstream's own words. It is
core (no sandbox, no 3.14 kernel), it composes with the existing profile
gating, and it is **not** mutually exclusive with `discover_tools` — which
loads a tool *definition* on demand at the MCP level, whereas deferred loading
defers *within* one agent run.

**Verdict: EVALUATE as a Phase D alternative.** It should be measured before
Code Mode, because it is cheaper to adopt and carries neither of Code Mode's
documented hazards. `IncludeReturnSchemasToolset` is a free adjacent win —
it trims return schemas from the tool definitions the model sees.

#### 4.4.2 Declarative agent specs — a second answer to the 48-agent problem

The first audit's §4.7.1 handles the fleet's 48 Markdown agents by examining
**Pax's disk-Markdown parser** and recording its limits: it recognises only
`name`, `description`, `tools`/`allowed-tools`; it ignores `model` and
`color`; and **46 of 48 descriptions use YAML folded-block syntax `description: >-`,
which the parser does not implement**.

There is a second, different mechanism the first audit does not consider:
`Agent.from_file()` / `AgentSpec`, which reads **YAML or JSON** specs with
`model`, `instructions`, `capabilities` and template strings. Verified present
in the installed 2.71.0.

This does **not** fix the folded-YAML problem — `Agent.from_file` is not a
Markdown frontmatter parser, and the existing `.md` files would have to be
converted. But it is a **target format** that the fleet's agent estate could
migrate to, and unlike Pax's parser it does not depend on a 0.x harness that
may change. **Verdict: EVALUATE**, as a possible destination for the agent
catalog, and as a cheaper pilot than the full Pax harness decision.

#### 4.4.3 Usage limits — a cap the fleet does not have

The fleet's budget for the LLM path is `CostBudget(max_usd, max_concurrency)`
(`engine.py:178`), and the workflow budget is `BudgetSpec`
(`mahavishnu/core/budget.py:83`) with `budget_tokens`, `budget_turns`,
`budget_wallclock_seconds`. Neither has a **request count** cap or an
**output-token** cap.

`UsageLimits` adds `request_limit`, `input_tokens_limit`,
`output_tokens_limit`, `total_tokens_limit`, `per_request_input_tokens_limit`
and `tool_calls_limit`. **Verdict: WRAP** — adopt the limits the fleet lacks
on the agent path; keep the fleet's USD pricing table (§4.2.3).

#### 4.4.4 A provider error taxonomy the fleet hand-rolls

Core pydantic-ai ships a typed provider-error taxonomy, verified present:
`ModelRateLimitError`, `ModelOverloadedError`, `ModelQuotaExceededError`,
`ModelContextWindowExceededError`, `ModelTimeoutError`,
`ModelUnavailableError`, `ModelRequestTimeout`, `ModelHTTPError`,
`ModelAPIError`, `ModelAuthenticationError`, `ModelNotFoundError`,
`FallbackExceptionGroup`, plus `UsageLimitExceeded` and `UnexpectedModelBehavior`.

The fleet's MiniMax-primary path (`mahavishnu/workers/cloud_worker.py`) does
its own error classification and fallback selection. **Verdict: EVALUATE** —
the taxonomy is directly useful and needs no behavioural change.

#### 4.4.5 Two more, smaller

- **`capture_run_conversation` / `capture_run_messages` / `CapturedConversation`** —
  capture a run's transcript. Relevant to Session-Buddy's conversation capture
  surface. **Verdict: EVALUATE.**
- **`pydantic_ai.direct.model_request_sync`** — a one-shot model request with
  no agent loop, for "no tools, no retries, no agent state". The fleet's
  `cloud_worker.py` performs exactly this shape. **Verdict: EVALUATE** as a
  replacement for hand-rolled OpenAI-compatible call code.

#### 4.4.6 Human-in-the-loop approval — a new capability, not a replacement

`ApprovalRequired`, `DeferredToolRequests`, `DeferredToolResults`, `ToolDenied`,
`ToolApproved` and `ApprovalRequiredToolset` are upstream's human-in-the-loop
mechanism. The fleet has an approval system, but it is a different product:
`mahavishnu/core/approval_manager.py` (374 lines) is an **operator-facing,
durable publish/version-bump workflow gate** — `ApprovalType` of
`version_bump`/`publish` (`:47`), a 24-hour TTL (`:103`), persistence to MCP
state (`:164`), deletion on resolve (`:181`) — surfaced through
`mahavishnu/mcp/tools/self_improvement_tools.py` (`request_approval` `:217`,
`respond_to_approval` `:284`, `get_pending_approvals` `:367`) and
`mahavishnu/cli/approval_cli.py` (235 lines).

Upstream's is **in-band, per-tool-call, agent-loop-scoped**, resumed through
`message_history`. The fleet has no `CallDeferred`, no `ApprovalRequired` and
no `message_history` resumption anywhere; `mahavishnu/workers/cloud_worker.py`
(534 lines) contains no approval or deferred-tool handling at all, confirmed
by grep. `mahavishnu/workers/contract/` (1,026 lines across 7 files) is a
**worker-lifecycle** contract, not deferred-tool handling.

**Verdict: EVALUATE as an addition, not a replacement.** The worker path has
no human-in-the-loop today; upstream would give it one. The durable publish
gate is a fleet contract that upstream does not touch.

#### 4.4.7 Instrumentation — a free win, and the consumer half already exists

**No repo in the fleet emits a single `gen_ai.*` span.** Yet
`akosha/observability/otlp_receiver.py:1943-1955` already parses
`gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`,
`gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` and
`gen_ai.usage.cost` into columns. The consumer half is built; the producer
half does not exist, so those columns are structurally always empty.

pydantic-ai's `Instrumentation` capability
(`pydantic_ai/capabilities/instrumentation.py:114`) is the producer half, and
it is a **base dependency, not an extra** — `pydantic_ai_slim-2.71.0`'s
METADATA declares `Requires-Dist: opentelemetry-api>=1.28.0` with no extra
marker.

The fleet's own spans are the *outer* layer and stay: `core/observability.py`
emits `workflow.*` and `repo.process.*` spans (`start_workflow_trace` `:592`,
`start_repo_trace` `:642`), `mcp/tool_call_enricher.py:96-100` enriches MCP
tool-call spans, and `core/eval/engine.py:261` emits `eval.run_suite`. Those
are workflow spans, not LLM spans. The pydantic-ai adapter emits nothing:
`grep -c "Instrumentation"` over `pydantic_ai_adapter.py` → **0**.

**Verdict: WRAP — adopt the capability, keep the fleet's span vocabulary.**
Zero fleet code is deleted; the `gen_ai.*` semantic-convention attributes
start landing in Akosha's existing columns.

#### 4.4.8 The adapter is pydantic-ai at roughly 10% usage, and it has two live bugs

`mahavishnu/adapters/ai/pydantic_ai_adapter.py` is **1,095 lines** and calls
exactly four pydantic-ai APIs: `Agent` (`:662`, `:984`),
`Agent(model=, system_prompt=, output_type=, toolsets=)` (`:679-684`,
`:1016-1021`), `agent.run(prompt)` (`:750`, `:1029`), and `MCPToolset` over
`StdioTransport` (`:914-928`).

Everything else is absent, verified by grep over the file: `Instrumentation`,
`usage_limits`, `message_history`, `conversation`/`conversation_id`,
`deps_type`/`RunContext`, `model_settings`, `output_validator`/`ModelRetry`,
`retries`, `agent.override`, `agent.iter`, `run_stream`, `FallbackModel`/
`SelectModel`, `capabilities=`, and every toolset-composition class.

Three consequences worth naming:

1. **Four declared knobs are never read.** `ModelConfig.base_url` (`:95`),
   `temperature` (`:96`), `max_tokens` (`:99`) and `timeout` (`:102`) are
   declared and never passed to the `Agent`. `to_model_string()` (`:106`)
   uses only `provider` and `model_name`. The adapter therefore **cannot**
   point at a non-default endpoint and **cannot** set temperature, max tokens
   or timeout on the model.
2. **Chaining is string concatenation, not message history.**
   `chain_agents` (`:787-844`) passes the previous agent's text output into
   the next prompt (`:842`: `current_prompt = result.output or ""`).
3. **The `context` parameters are dead.** `execute_agent` (`:708`) and
   `chain_agents` (`:791`) accept `context: dict[str, Any]` and never use it;
   both docstrings say "reserved for future use" (`:715`, `:799`).

**Two bugs, both live:**

- **`pydantic_ai_adapter.py:773`** —
  `getattr(result, "usage", {}).get("total_tokens")` raises `AttributeError`
  on every successful `execute_agent()` call, because `result.usage` is a
  `RunUsage` object and `RunUsage` has no `.get` method
  (`hasattr(RunUsage, 'get')` → `False`). The sibling `_execute_with_fallback`
  path (`:1055-1059`) was fixed for exactly this, and its comment
  (`:1048-1054`) says the old shape *"silently broke once the SDK upgraded"* —
  the fix was applied to one call site and not the other. `execute_agent` is
  reached by `chain_agents` (`:826`).
- **`pydantic_ai_adapter.py:361`** — the capability claims
  `can_sync_state=True,  # State management via RunContext`, but the file
  contains no `RunContext` and no `deps_type`.

Neither survives because **no test exercises a real `Agent.run()`**:
`tests/unit/adapters/ai/test_pydantic_ai_adapter.py` is 495 lines with 30
tests that all mock `pydantic_ai`.

A third point on the first audit's coverage claim: the "30.68%" figure (§4.1)
is not reproducible from the repo's `coverage.json` (timestamp
`2026-11-28T00:39:59`) — it contains no `adapters/ai` entry, so the adapter
was not in the measured set.

**Verdict: WRAP — completion work, not migration.** The gap is not "the fleet
reimplements pydantic-ai's agent abstraction"; it is "the fleet already
depends on pydantic-ai and uses a tenth of it." The two bugs are
independently shippable fixes that depend on no adoption decision.

#### 4.4.9 Output validation and retries, in two other repos

Two repos hand-roll exactly what `output_type=` plus `ModelRetry` gives:

- `crackerjack/crackerjack/adapters/ai/base.py` (511 lines) —
  `_extract_json_from_response()` (`:444`) hand-strips markdown ```` ```json ````
  fences, `_parse_fix_response()` (`:176`) does `json.loads` (`:185`), and the
  retry loop `for attempt in range(max_retries)` (`:136`) re-prompts with
  `_enhance_prompt_for_retry()` (`:498`) and `_backoff_delay()` (`:489`).
- `session_buddy/session_buddy/memory/entity_extractor.py` (413 lines) — the
  prompt demands "Return ONLY valid JSON" (`:351-355`), the retry loop is
  at `:377`, and `ProcessedMemory.model_validate_json(resp.content)` parses
  at `:391`.

Inside mahavishnu, the one output-validation implementation is
`core/verification.py:449` `_parse_refuter_response()`, which strips fences,
parses, rejects a non-dict (`:465`) and requires a `"verdict"` key (`:471`).
**The path is unwired**: `_invoke_llm()` (`:320`) is a stub returning `""`, so
the refuter returns `ABSTAIN`/`INTERNAL` in production.

**Verdict: WRAP** for the two targets. Not REPLACE: the fleet's ABSTAIN
taxonomy and session-buddy's provider-cascade fallback carry semantics
pydantic-ai's `ModelRetry` does not model. The mahavishnu adapter's own
`output_type=` path is already correct and should be left alone.

#### 4.4.10 The MiniMax structured-output story is narrower than §4.12 states

**`minimax:` is not a pydantic-ai provider at all.**
`infer_model('minimax:MiniMax-M3')` raises
`UserError: Unknown model: minimax:MiniMax-M3`. The fleet therefore routes
MiniMax as `openai:` with `OPENAI_BASE_URL` set — which
`mahavishnu/cli/demo_cli.py:1491-1503` already does, with a comment at
`:1393-1399` saying pydantic-ai "doesn't have a first-class 'minimax'
provider". `ModelConfig.to_model_string()` (`:106-117`) falls through to
`f"{prefix}:{model_name}"` (`:117`) for unmapped providers, so the adapter
would produce that invalid string.

Against the **OpenAI** profile, `openai_model_profile('MiniMax-M3')` returns
`supports_json_schema_output: True`, and `output_type=` resolves through
`AutoOutputSchema` to the profile's `default_structured_output_mode`, which
defaults to **`'tool'`** (`pydantic_ai/profiles/__init__.py:607`). So the
fleet's `output_type=` path already lands on **Tool Output** and works on
MiniMax.

This **refines** the first audit's §4.12 rather than overturning it. The
`NativeOutput` failure is real for the `minimax:` *provider profile*
(`pydantic_ai/profiles/minimax.py:38`, `:41` omit
`supports_json_schema_output`, inheriting `False` at
`profiles/__init__.py:598`) — a path the fleet never takes. But the
workaround is fragile: structured output now depends on OpenAI's profile
matching a MiniMax model name, so a MiniMax model rename silently changes the
structured-output mode.

**Verdict: the fleet's `output_type=` path is already correct.** The fix is
to make the provider mapping explicit rather than incidental, so a renamed
MiniMax model cannot silently fall back.

#### 4.4.11 Four areas with no overlap at all

Recorded so they are not re-litigated.

| Area | Why there is nothing to adopt |
|---|---|
| **Tool profile gating** | `mcp/tools/profiles.py` (381 lines) is **server-startup registration scoping**, not run-scoped toolset composition: `PROFILE_REGISTRATIONS` (`:169`) maps a profile to `_register_*` method names, and the canonical implementation lives in mcp-common (`mcp_common/tools/profiles.py:28`, `mcp_common/tools/dispatch.py:269` `apply_tool_profile()`), which *removes already-registered* FastMCP tools. `FilteredToolset` filters by a `(RunContext, ToolDefinition) -> bool` predicate *per agent run*. The fleet's only near-analogue is `crackerjack/services/tool_filter.py:37`. **Verdict: REJECT** — pydantic-ai's toolsets would add a second, redundant filtering layer over an already-gated surface |
| **Native tools** | `FileSearchTool` would hand indexing and retrieval to the provider, abandoning the fleet-owned dimension contract the first audit's §4.9.2 settled — the fleet's search stack is 3,590+ lines (`core/search/hybrid_search.py` 704, `core/vector_search.py` 788, `core/cross_repo_search.py` 501, `ingesters/content_ingester.py` 1,035, `mcp/tools/search_tools.py` 562). `CodeExecutionTool` runs in the *provider's* sandbox, conflicting with the fleet's fail-closed local jail (`workers/shepherd_backend.py`, macOS Seatbelt), and the fleet has no agent-facing code-execution tool anyway (`engines/agno_tools/code_tools.py` is AST analysis, not execution). **Verdict: REJECT** |
| **Caching** | The real 2.71.0 feature is the `Caching` capability over `ModelSettings.cache`/`CacheConfig` (`pydantic_ai/settings.py:43`) — **provider prompt-prefix caching** with fixed retention tiers (`'5m'`/`'30m'`/`'1h'`/`'12h'`), not a semantic response cache. `ModelProfile.supports_cache` defaults to `False` (`profiles/__init__.py:611`), and MiniMax's profile sets neither it nor `supported_cache_retentions`, so **MiniMax has no prompt caching in 2.71.0**. Bifrost's semantic cache is a different product with a fleet-owned TTL/Redis store. **Verdict: REJECT** |
| **Multimodal content** | The fleet has none to replace: `BinaryContent`/`FilePart`/`EmbeddedResource`/`data:image` — zero hits fleet-wide. The only `base64` uses are key material (`skills_signer/manifest.py:194`, `:225`) and a KDF (`storage/encrypted_sqlite.py:145`). **Verdict: REJECT**, with a note for the future: MiniMax's profile sets `supports_image_input: True` |

One related negative finding: **`pydantic_ai_harness` is a dead dependency.**
`pyproject.toml:159` declares `pydantic-ai-harness[ipython]>=0.71.0`, but the
package is imported nowhere in `mahavishnu/` or `tests/`. That is consistent
with the first audit's Phase E being unauthorised — but it also means the
harness capabilities in §4.5 would arrive with an already-installed
dependency.

Two smaller drifts found while reading: `mahavishnu/CLAUDE.md:42` claims "39
profile-gated groups" while `mcp/tools/profiles.py` declares **31** distinct
`_register_*` group keys (45 `REGISTRATION_MAP` entries); and the first
audit's "coverage 30.68%" is not reproducible (§4.4.8).

**The largest duplicated body of code is the model layer, not the agent
layer.** `oneiric/oneiric/adapters/llm/` (3,539 lines),
`session_buddy/session_buddy/llm/` plus `llm_providers.py` (~1,300), and
`crackerjack/crackerjack/adapters/ai/` (~641) are a near-1:1 hand-roll of
pydantic-ai's `Model`/`ModelRequest`/`ModelResponse`/`Agent`/
`FallbackProvider` — `oneiric/adapters/llm/fallback.py:141` even hand-rolls
the retry loop that `FallbackModel` provides. This is the **model layer**,
already settled as ADOPT (Option D), so the duplication is expected and
accounted for; it is why the output-validation, budget, instrumentation and
adapter findings all trace back to one place.

### 4.5 pydantic-ai-harness control and safety — the largest untouched capability area

The first audit assessed the harness for **memory** (§4.3, reject),
**compaction** (§4.5, adopt), **code mode** (§4.6) and **Pax** (§4.7). It did
not assess the harness's **control-and-safety** capability family at all.

That family maps onto fleet surfaces the fleet maintains today:

| Harness capability | What it does | Fleet surface it maps to | Verdict |
|---|---|---|---|
| `SpendLimits(budgets=[Budget(...)])` | Caps USD **or** tokens per day / month / run, **per tenant**, **across workers** | `mahavishnu/core/budget.py` `BudgetStateMachine` (`:292`) + `mahavishnu/mcp/tools/budget_tools.py` | **WRAP** — the fleet's `BudgetSpec` (`:83`) caps tokens / turns / wallclock, has **no USD dimension**, and **no cross-worker or per-tenant aggregation** |
| `TrajectoryJudge` | A second model reviews the run's trajectory and steers it when it drifts | `mahavishnu/core/merge_review_dispatcher.py` (988 lines) — the ensemble review that dispatches reviewers and parses `<verdict>decision: ...</verdict>` | **EVALUATE** — this is a judge-model loop, hand-built |
| `ToolCallJudge(model, question=..., tools=...)` | A second model decides whether each selected tool call should run | the fleet's `mahavishnu_review_and_fix` + `request_approval` split | **EVALUATE** |
| `ApprovalReviewer(model, question=..., tools=...)` | A second model approves low-risk calls; a person is asked about the rest | the fleet's review-vs-approve split | **EVALUATE** |
| `PromptInjectionDefender` | Detects indirect prompt injection in content returned by tools | the fleet ingests untrusted content (content ingester, OTel spans, web reader, mail) | **EVALUATE** |
| `InputGuardrail` / `OutputGuardrail` / `ToolGuardrail` | block / replace / retry / approve, with `redact_secrets` and `redact_personal_data` detectors | no fleet equivalent found | **ADOPT-worthy** |
| `RepairToolArguments()` | Runs `json-repair` over raw tool-call argument strings | the fleet's MiniMax / llama.cpp tools can emit malformed JSON | **EVALUATE** — cheap, and `json-repair` is a base dependency |
| `AskUser(answerer=...)` | The model asks the user a multiple-choice question and waits | the fleet's approval flow, but synchronous and in-run | **EVALUATE** |
| `SystemReminders` | Counter instruction fade in long runs, cache-safe | no fleet equivalent found | **EVALUATE** |

**Two structural observations.**

First, the verdict on the ensemble review is not "replace". The fleet's
`merge_review_dispatcher.py` is a *merge-gate* mechanism: it isolates
reviewers in worktrees, bounds the diff context and the reply budget, and
fails loud on a malformed verdict. `TrajectoryJudge` is a *run-time* mechanism:
it reviews an agent's trajectory. They overlap in shape, not in role. The
honest verdict is that `TrajectoryJudge` is available if the fleet ever wants
run-time trajectory judging, and the merge-gate's specific requirements —
worktree isolation, budget ceilings, fail-loud verdict parsing — are not
upstream's.

Second, and more significant: **the fleet parses verdicts out of free text.**
The review prompt asks for `<verdict>decision: pass|needs_adjustment|block
note: ...</verdict>` and the dispatcher extracts it. That fragility is not an
accident — the first audit's §4.12 records that *"MiniMax documents no
`response_format` on its OpenAI-compatible API, so `NativeOutput` raises a
`UserError` for the MiniMax models"*. Upstream's `ToolOutput` is the
structured-output path that **does** work on MiniMax, because it uses
tool-calling rather than `response_format`. So the fleet's string-parsing
verdict handling is a direct, fixable consequence of choosing a provider
without native structured output, and upstream provides the sanctioned
alternative.

### 4.6 The skills estate is already installed, and it is untracked

The pydantic-ai skills are present in three places:

| Location | Contents | Tracked? |
|---|---|---|
| `~/.claude/plugins/cache/claude-plugins-official/pydantic-ai/0.1.0/` | plugin `ai`, skill `building-pydantic-ai-agents` + 10 reference files | n/a (plugin cache) |
| `mahavishnu/.claude/skills/` | `pydantic-ai-harness`, `migrating-deep-agents-to-pydantic-ai-harness`, `logfire-evals` | **no** — `??` untracked |
| `mahavishnu/.agents/skills/` | 23 entries: `building-pydantic-ai-agents`, `pydantic-ai-harness`, all 8 `migrating-*-to-pydantic-ai` skills, and 10 `logfire-*` skills | **no** — `?? .agents/` untracked |

`.gitignore:483` carries `!.claude/skills/**`, so these are *un-ignored but
uncommitted*. A fresh clone gets none of them.

Two consequences, both relevant to the first audit's Phase C:

1. **`.agents/skills/` is one of the skill roots Pax reads** (first audit
   §4.7.1). The fleet's skill estate is therefore *already* in a Pax-compatible
   path, with Pydantic's own migration skills already in it — but only on this
   machine.
2. **The migration skills are untracked.** They are the natural starting point
   for any harness pilot, and the eight `migrating-*-to-pydantic-ai` skills are
   a direct answer to "how would we move our Claude Code / Agno / LangChain
   estates". If Phase C is authorised, deciding whether `.agents/skills/` is
   committed or provisioned is a prerequisite, not an afterthought.

### 4.7 What the fleet's own plan index says about this

`docs/plans/PLAN_INDEX.md` already indexes
`2026-11-27-pydantic-ai-fleet-adoption.md` as `active` / `audit`, and
`2026-11-27-native-llm-routing-evaluation.md` as the settled routing
companion. This document is the third entry in that series and completes it.

## 5. Requirements

None declared. This document is a research record and authorises no
implementation; declaring requirement IDs here would make
`scripts/audit_requirements.py` expect code markers for work that has not been
authorised. Requirements belong with the spec that follows an authorisation.

## 6. Candidate phases

Not authorised. Each carries the Integration Contract it would need, so the
shape is reviewable before anyone commits to it.

### Phase F: Adopt pydantic-evals for the evaluation surface

**Goal:** the fleet's ~1,200 lines of duplicated evaluation machinery become
library calls; the storage, MCP and health surfaces stay fleet-owned; and the
LLM-as-judge capability the origin plan deferred to "Phase 2" arrives as a
dependency rather than a second implementation.

**Tasks:** add `pydantic-evals` to a dependency group; port `Dataset`/`Case`
onto upstream types while keeping the content-hash guarantee as fleet metadata;
replace `ExactMatchScorer` and `ContainsScorer` with `EqualsExpected` and
`Contains`; replace `ModelBackend` with a `WrapperModel` adapter over
`OpenAICompatibleProvider`; keep `SqliteEvalStorage` and the MCP/CLI/pool
surfaces; add `LLMJudge` as the first judge-backed evaluator; add a
report-level evaluator producing a confusion matrix over the golden set.

**Integration Contract (proposed)**

- **Triggered from**: `EvalEngine.run_suite()`
  (`mahavishnu/core/eval/engine.py:248`), reached through the MCP tool
  `eval_run_suite` (`mahavishnu/mcp/tools/eval_tools.py:161`) and the CLI
  `mahavishnu eval run-suite` (`mahavishnu/cli/eval_cli.py`).
- **Returns to / updates**: the same `EvalRunResult` envelope
  (`engine.py:205`) and the same SQLite tables (`storage_backends/sqlite.py:35`),
  `runs` / `case_results` / `scores`. The `eval` health feed
  (`mahavishnu/mcp/eval_feed.py`) keeps reporting the same four signals.
- **Demonstrable by**: `pytest tests/integration/test_eval_tools_e2e.py`
  passing, `pytest tests/integration/test_eval_cardinality.py` passing, and a
  golden-set run producing a report that contains a confusion matrix — an
  artifact today's `EvalSummary` shape cannot express.
- **Rollback signal**: `mahavishnu_list_capabilities` losing the `eval`
  capability, or `checks.eval.feed_entities_count` falling to zero after a
  successful run.
- **Observability added**: one span per evaluator per case (not one per case),
  carrying the assertion name and the reason — the fleet's current
  `eval.*` span carries only counts.

### Phase G: Measure deferred tool loading against code mode

**Goal:** answer the 178-tool context question with the cheapest mechanism
first.

**Tasks:** stand up an agent with `DeferredLoadingToolset` over the
`MAHAVISHNU_TOOL_PROFILE`-gated MCP tools; measure prompt tokens and tool-call
count against the current `discover_tools` baseline **and** against a Code Mode
baseline; add `IncludeReturnSchemasToolset`; only if deferred loading is
insufficient, proceed to the first audit's Phase D.

**Integration Contract (proposed)**

- **Triggered from**: the Pydantic AI agent's tool registration, with the
  active profile's toolsets mounted.
- **Returns to / updates**: per-tool trace spans, so a deferred load does not
  collapse tool visibility.
- **Demonstrable by**: a task requiring N tool calls costing fewer prompt
  tokens under deferred loading than under the `discover_tools` baseline, with
  the same N tools appearing as separate trace spans.
- **Rollback signal**: prompt tokens or tool-call count rising against the
  baseline.
- **Observability added**: a `tool_availability` span attribute carrying
  when a tool's schema was loaded.

### Phase H: Adopt the harness control-and-safety capabilities

**Goal:** the fleet's agent path gains the guardrails, spend limits and
judge-model controls it does not have, without disturbing the merge gate.

**Tasks:** add `pydantic-ai-harness` to the `ai` group; adopt
`RepairToolArguments` on the worker path; evaluate `PromptInjectionDefender`
against the fleet's untrusted-content ingestion points; evaluate `SpendLimits`
against `BudgetStateMachine` for the USD and cross-worker dimensions;
evaluate `TrajectoryJudge` / `ToolCallJudge` for the worker path only — **not**
for the merge gate, whose worktree isolation and budget ceilings are fleet
contracts; adopt `redact_secrets` / `redact_personal_data` in the guardrails.

**Integration Contract (proposed)**

- **Triggered from**: the worker execution path
  (`mahavishnu/workers/cloud_worker.py`), and for spend limits the budget
  enforcement point (`mahavishnu/mcp/tools/budget_tools.py`).
- **Returns to / updates**: the budget record
  (`mahavishnu/core/budget.py` `BudgetRecord`) gains USD and cross-worker
  dimensions; worker results gain a guardrail verdict field.
- **Demonstrable by**: a tool call with malformed JSON arguments succeeding
  after `RepairToolArguments`, asserted by a test that fails against today's
  path; and a run whose spend is capped by `SpendLimits` where the fleet's
  current budget would not have stopped it.
- **Rollback signal**: the `mahavishnu_budget_enforce` tool reporting a run
  as within budget that `SpendLimits` had stopped, or tool-call counts rising
  after `RepairToolArguments` (silent repair masking a bad schema).
- **Observability added**: a span attribute per guardrail verdict
  (block / replace / retry / approve) and the reason.

### Phase I: Structured verdicts on the MiniMax path

**Goal:** stop parsing verdicts out of free text.

**Tasks:** change the review prompt's output contract from a
`<verdict>...</verdict>` text block to `ToolOutput` with a typed verdict model,
because `NativeOutput` raises `UserError` on MiniMax (first audit §4.12) and
`ToolOutput` is the structured-output path that works there; keep the
fail-loud behaviour for a malformed or missing verdict.

**Integration Contract (proposed)**

- **Triggered from**: the review prompt construction in
  `mahavishnu/core/merge_review_dispatcher.py:175` (`build_review_prompt`).
- **Returns to / updates**: the parsed verdict consumed by
  `merge_to_main.parse_verdict`.
- **Demonstrable by**: a review run against MiniMax producing a typed verdict
  object rather than a regex match, asserted by a test that fails when the
  text block is returned without the tool call.
- **Rollback signal**: the merge gate blocking on a malformed verdict more
  often than before — the fail-loud path working, but the structured path not.
- **Observability added**: a span attribute carrying the verdict source
  (`tool_output` vs `text_fallback`).

### Phase J: Complete the Pydantic-AI adapter and emit `gen_ai.*` spans

**Goal:** the fleet already depends on pydantic-ai and uses about a tenth of
it. This phase closes the gap inside the existing adapter, fixes two live
bugs, and turns on the `gen_ai.*` spans that Akosha already expects to
receive.

**Tasks:** fix `pydantic_ai_adapter.py:773`; correct the `can_sync_state`
claim at `:361`; pass `base_url`/`temperature`/`max_tokens`/`timeout` through
to the `Agent` via `model_settings=`; add the `Instrumentation` capability;
add `usage_limits=UsageLimits(request_limit=..., tool_calls_limit=...)`; use
`message_history=` for real chaining in place of the string concatenation at
`:842`; make the provider mapping explicit so a renamed MiniMax model cannot
silently change its structured-output mode; delete or implement the dead
`enable_streaming` field; and add one test that exercises a real
`Agent.run()` so the bugs cannot recur unseen.

**Integration Contract (proposed)**

- **Triggered from**: `execute_agent()` (`pydantic_ai_adapter.py:708`) and
  `chain_agents()` (`:791`), reached through `emit_pydanticai_node`
  (`mahavishnu/engines/emit_node_dispatch.py:270`) and the demo path
  (`mahavishnu/cli/demo_cli.py:1491-1503`).
- **Returns to / updates**: the same `CapabilityEnvelope` and the same
  `NodeHandle`; OTel gains `gen_ai.*` attributes on the LLM spans.
- **Demonstrable by**: `pytest tests/unit/adapters/ai/test_pydantic_ai_adapter.py`
  passing with at least one test that runs a real `Agent.run()` against a
  `TestModel`; and an OTel span from a pydantic-ai run carrying
  `gen_ai.request.model` and `gen_ai.usage.input_tokens`, assertable through
  Akosha's existing `otlp_receiver` columns.
- **Rollback signal**: `mahavishnu_list_capabilities` losing the
  `engine:pydantic-ai-agent` capability, or the adapter's node envelope
  turning `status="failed"` where it previously succeeded.
- **Observability added**: `gen_ai.*` semantic-convention attributes, which
  is the producer half for columns Akosha already parses
  (`akosha/observability/otlp_receiver.py:1943-1955`) and currently never
  receives.

## 7. Required Code Changes

None yet. Section 6 describes candidate phases, not committed work.

One exception worth separating from the adoption question: the two adapter
bugs in §4.4.8 — the `AttributeError` at `pydantic_ai_adapter.py:773` and
the false `can_sync_state` claim at `:361` — are defects, not adoption work.
They are independently shippable and depend on no decision recorded here.

## 8. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `python scripts/audit_orphans.py` | No newly orphaned symbols | Phase F exit criteria |
| `python scripts/regenerate_plan_index.py` | This plan indexed | Repo hygiene |
| `pytest tests/integration/ -k eval` | Passes before and after the Phase F port | Phase F exit criteria |
| `python -c "import pydantic_evals"` | Succeeds in the `ai` group | Phase F prerequisite |
| `pytest tests/unit/ -k budget` | Passes after the `SpendLimits` evaluation | Phase H exit criteria |
| `pytest tests/unit/adapters/ai/test_pydantic_ai_adapter.py` | Passes with at least one test that runs a real `Agent.run()` | Phase J exit criteria |
| `grep -rn "gen_ai\." mahavishnu/` after Phase J | Non-zero — the producer half exists | Phase J exit criteria |

## 9. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| pydantic-evals pulls a different pydantic-ai version than the pinned one | Medium | The resolved version is 2.71.0 and upstream has already moved to 2.77.0; `pydantic-graph` is pinned transitively to the pydantic-ai version, so the three cannot move independently. Pin pydantic-evals to the resolved pydantic-ai version and re-verify |
| The graph verdict is read as "the fleet has no duplication problem" | Medium | §4.3.4 — the problem is real and larger than pydantic-graph would have solved: five duplicated circuit breakers, two duplicated workflow DAGs, two dependency-graph implementations, nineteen duplicated status enums. Route that work on its own merits |
| The SQLite storage half of the eval framework has no upstream equivalent | High | Confirmed — §4.2.3. It is fleet-owned and stays |
| Upstream's `cost_limit` cannot price MiniMax, so a naive port loses cost enforcement | High | Confirmed — §4.2.3. Keep the fleet's per-1k-token pricing table; wrap `UsageLimits` for token and request caps only |
| Adopting `Agent.from_file` for the 48-agent catalog implies a Markdown→YAML migration the folded-YAML problem makes non-trivial | Medium | §4.4.2. It is a candidate target format, not a drop-in; the folded `description: >-` blocker (first audit §4.7.1) applies to any parser, including a fleet-written one |
| Guardrails silently alter tool behaviour on the worker path | Medium | `ToolGuardrail` `replace` and `retry` verdicts change outcomes; assert the verdict in the tool-result envelope so a change is visible rather than silent |
| `RepairToolArguments` masks a malformed tool schema behind a silent repair | Medium | Upstream notes it is heuristic and does not use the tool schema; count repairs in a span attribute and alert on a rising rate |
| The Logfire-backed eval path stalls on auth | Medium | §4.2.3. Adopt pydantic-evals without Logfire first; treat the hosted-dataset path as a separate decision with its own key scopes |
| The pydantic-ai skills are untracked, so a pilot on another machine lacks them | High — already true | §4.6. Decide whether `.agents/skills/` is committed or provisioned **before** Phase C |
| The adapter's mocked test suite keeps a real `Agent.run()` unexercised, so the next SDK upgrade breaks it again | High — this is how the `:773` bug survived | §4.4.8. Add one test that runs a real `Agent.run()` against a `TestModel`; Phase J lists it as a demonstrable-by condition, not an optional extra |
| Enabling `Instrumentation` changes what Akosha receives, and the consumer half was written against an empty column set | Low | §4.4.7. The columns already exist and are parsed; the values were always zero. Rollback signal is a span-count change, not a schema change |

## 10. Decision Rule

This document is complete when every adoption surface named in §4 carries a
recorded verdict, and each candidate phase has either been authorised or
explicitly deferred with a reason. The surfaces are: pydantic-evals
(§4.2), pydantic-graph in three sub-questions (§4.3), pydantic-ai core —
instrumentation, adapter completeness, deferred tool loading, declarative
specs, usage limits, error taxonomy, output validation, the MiniMax
structured-output constraint, deferred-tool approval, and the four
no-overlap areas (§4.4), and pydantic-ai-harness control-and-safety (§4.5).

The candidate phases are F (pydantic-evals), G (deferred tool loading),
H (harness control-and-safety), I (structured verdicts on the MiniMax path)
and J (complete the adapter and emit `gen_ai.*` spans).

Reopening a settled decision requires an operator decision, not a new
argument.

## 11. Related documents

- `docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md` — the first audit;
  this document covers what it did not reach.
- `docs/plans/2026-10-03-eval-adapter-phase1.md` — the origin plan for the
  hand-rolled eval framework; its deferred Phases 2-5 are what pydantic-evals
  would deliver.
- `docs/plans/2026-11-27-native-llm-routing-evaluation.md` — the routing
  surface, resolved to Option D.
- `docs/plans/2026-11-19-fleet-standardisation.md` — the settled embedding
  contract this document must not reopen.
- `docs/decisions/mcp-backend-wiring-discipline.md` — why the eval health feed
  and SQLite history are fleet contracts rather than library features.
