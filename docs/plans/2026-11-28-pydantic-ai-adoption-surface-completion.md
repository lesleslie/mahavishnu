---
status: active
role: implementation
kind: plan
date: 2026-11-28
last_reviewed: 2026-12-21
superseded_by:
blocks_on: []
authorization: authorized
requirements:
  - id: REQ-PYAI-010
    title: "A pydantic-ai run's gen_ai.* attributes land in Akosha's span columns"
    implementation_repo: akosha, oneiric, mcp-common
  - id: REQ-PYAI-020
    title: "conversation_id and channel_sessions each carry one meaning fleet-wide"
    implementation_repo: session-buddy, mahavishnu, akosha, oneiric
topic: pydantic-ai-adoption
title: "Pydantic AI adoption across the fleet — the surfaces the first audit did not reach"
related:
  - docs/decisions/2026-11-28-pax-and-bodai-memory.md
  - docs/decisions/2026-12-11-pax-main-harness-adoption.md
  - docs/plans/2026-12-11-pax-main-harness-and-review-economics.md
  - docs/plans/.archive/2026-10-03-eval-adapter-phase1.md
  - docs/analysis/2026-11-27-native-llm-routing-evaluation.md
  - docs/specs/2026-11-27-native-llm-routing-service-design.md
  - docs/plans/2026-11-19-fleet-standardisation.md
---

# Pydantic AI adoption across the fleet — the surfaces the first audit did not reach

**Date:** 2026-11-28
**Status:** active, with **Phase C superseded**. This is an **active plan**:
every surface carries a verdict, and the phases below are sequenced, ready,
and authorised to run, **except Phase C**, which the operator superseded on
2026-12-11 by adopting Pax as the main harness without its pilot — see
`docs/decisions/2026-12-11-pax-main-harness-adoption.md`. The work that
replaces Phase C's gates is
`docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`. What the
authorisation of the remaining phases does **not** settle is the individual
decisions §6.3 lists — a phase whose decision is unmade is `ready` but not
yet executable — and those decisions are consolidated in §6.3.

> **2026-12-21 — Pax-only refresh.** Phase C remains superseded; Agno Phase N
> is not run (D3 = b); Phase R and Phase U target the Pax-preferred
> `.agents/` estate and the `.pax/hooks/` materializer; Phase O targets
> `terminal-pax`/Pax rather than adding a parallel Claude worker; Phase Q
> also evaluates Pax's ACP entry point.

**Companion:** the first audit (`docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md`)
was **folded into this document** on 2026-11-29. It covered memory,
compaction, code mode, Pax, ACP, durable execution, the engine adapters,
embeddings and the model layer; **this document covered what it did not
reach**, and existed because that audit's own Decision Rule (§10) requires a
recorded verdict on *every* adoption surface. Between them the two audits
covered every surface — the merge makes that one document, and the section
numbers this document is cited by now refer to it.

## 1. Outcome

A recorded verdict on the adoption surfaces the first audit did not examine,
with the evidence that produced each verdict — and, for every surface whose
verdict is to adopt, the sequenced phase that delivers it (§6).

**The verdict vocabulary this document uses.** The prior audit's rule said
*"replace, wrap, or reject"*; the body of both documents has long since used
a richer set, and a rule nobody can check mechanically is not a rule. So the
vocabulary is declared here, and §10's completion criterion is checked
against this list:

| Verdict | Meaning |
|---|---|
| **ADOPT** | take the upstream feature as the implementation |
| **WRAP** | take it behind a fleet-owned seam that keeps the fleet's contract |
| **EVALUATE** | a named pilot decides; no commitment yet |
| **REJECT** | do not take it; the fleet's own code stays |
| **COMPOSE** | keep both sides and let each do what it is good at |
| **KEEP** | the fleet's existing thing stays; no upstream involvement |
| **DEFER** | not now; a re-open trigger is recorded |
| **PARTIALLY SUBSUMED** | upstream covers part of it; the rest stays |
| **NARROW** | keep the good parts, drop the rest |
| **NO ADOPTION SURFACE** | there is nothing here to adopt into |

The prior audit's *"replace, wrap, or reject"* maps onto **ADOPT / WRAP /
REJECT**; the extra members record outcomes the prior audit's three words
could not express without contradicting themselves.

The two largest gaps are **pydantic-evals** (mentioned once, in a version
baseline) and **pydantic-graph** (dismissed in a single table row). Both gaps
are load-bearing, and they resolve in opposite directions:

- **pydantic-evals: ADOPT.** It hides roughly three and a half thousand lines of live,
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

The engine and worker layer was surveyed on the same basis, and the verdicts
split along the same seam:

- **The control plane stays.** Prefect's adapter, LlamaIndex's RAG stack, the
  Agno team registry, the terminal adapters, the pools, and the local jail are
  all fleet-owned with no upstream counterpart — and the sweep found no
  Seatbelt, Landlock, SBPL, pledge, chroot, or namespace jail anywhere in
  pydantic-ai or the harness.
- **The agent runtime moves.** The pydantic-ai adapter already exists and
  uses about a tenth of the library; the harness ships the coding-agent,
  sandbox, guardrail and judge capabilities the fleet hand-rolls; and
  `pydantic_evals` covers half of a 4,000-line evaluation framework.
- **Two integrations are unwired rather than obsolete.** Hatchet's
  approval-parking bridge has a near-identical upstream replacement from
  pydantic-ai 2.75.0 — but the bridge has zero production callers on an
  adapter that is disabled by default, so cutting it removes nothing the
  fleet currently uses.

## 2. Goals

1. Complete the first audit's Decision Rule by covering the surfaces it missed.
2. Record what changes if the fleet adopts pydantic-evals, with a per-file
   deletable-versus-fleet-specific split rather than a general endorsement.
3. Separate the three *different* pydantic-graph questions the first audit
   collapsed into one row.
4. Name the pydantic-ai core and harness capabilities that map onto fleet
   surfaces the first audit never asked about.
5. Deliver the surfaces whose verdict is to adopt, in the order §6.1 records.

## 3. Non-Goals

- **Not a routing decision.** Option D is settled in
  `docs/analysis/2026-11-27-native-llm-routing-evaluation.md` §12.
- **Not a memory decision.** §4.4 of the first audit settles it: reject.
- **Not an embeddings decision.** Settled in
  `docs/plans/2026-11-19-fleet-standardisation.md` §1.
- **Not a harness decision.** Pax was adopted as the main harness on
  2026-12-11, Phase C is superseded, and forward work is Pydantic AI and Pax
  only (`docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`). No other
  harness parity is a goal here.
- **Not a spec.** The work below is planned and sequenced here; a design
  specification is not a prerequisite for a phase to run.

## 4. Current Findings

### 4.1 The availability reality the first audit recorded from a different machine

The prior audit's §4.1 states `pydantic-ai` **2.76.0**. The mahavishnu venv
on this machine has **2.71.0**. Three of the five packages are in a different
state than the audit assumed:

| Package | Prior audit (§4.1.1) | This machine, verified by import | Consequence |
|---|---|---|---|
| `pydantic-ai` | 2.76.0 | **2.71.0** | Audit is one release ahead; the API surfaces below were verified against 2.71.0 |
| `pydantic-graph` | 2.76.0 | **2.71.0**, installed transitively (`pydantic-ai-slim==2.71.0` requires `pydantic-graph==2.71.0`) | Present, but **unclaimed** — zero `pydantic_graph` imports in fleet source |
| `pydantic-evals` | 2.76.0 | **not installed** (`ModuleNotFoundError`) | **A new dependency**, not a dormant one |
| `pydantic-ai-harness` | 0.76.0 | **not installed** (`ModuleNotFoundError`), **not declared** in `pyproject.toml`, **0 matches** in `uv.lock` | **A new dependency**, not a dormant one — and the current release (0.77.0) pins `pydantic-ai-slim==2.77.0` exactly, so adding it drags the core from this machine's 2.71.0 |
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
baseline (the prior audit's §4.1). It has no adoption-surface analysis at all.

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
(193), `mahavishnu/pools/eval_pool.py` (323) — **1,339 more lines**.

It is wired, not vestigial: three MCP tools are registered
(`eval_register_dataset`, `eval_run_suite`, `eval_get_run` —
`mahavishnu/mcp/bootstrap.py:796`), three integration tests exist
(`test_eval_cardinality.py`, `test_eval_smoke_subprocess.py`,
`test_eval_tools_e2e.py`), and a 29-case golden set ships at
`docs/eval/dogfood-v0.jsonl`.

#### 4.2.1 The origin plan already deferred the capability pydantic-evals ships

`docs/plans/.archive/2026-10-03-eval-adapter-phase1.md` is `status: complete` and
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
pool and health-feed surfaces (1,339 lines) stay, because they are the fleet's
integration surface, not the evaluation machinery.

#### 4.2.3 Three places pydantic-evals does *not* win, and must not be adopted naively

1. **Cost.** The fleet's `ModelConfig` prices tokens with
   `input_cost_per_1k_tokens` / `output_cost_per_1k_tokens` and
   `_estimate_cost` (`engine.py:622`). Upstream's `cost_limit` needs a
   `ModelProfile` price and computes `None` for a custom OpenAI-compatible
   endpoint — which is exactly this fleet's MiniMax / llama.cpp shape (first
   the prior audit's §4.24: *"the cost is `None` and the limit is unenforceable"*).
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

**`pydantic_graph.persistence` is absent**, confirming the first audit's §4.3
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
| `StateManager` | `mahavishnu/core/task_router.py:219` | **REJECT** — neither graph nor state machine: a persisted CRUD store over workflow records (in-memory dict + `data/workflow_state/workflows.json`). `WorkflowStatus` (`core/status.py:118`) is a flat enum with no legality rules |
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
| `mahavishnu/core/conductor.py:205` | As above |
| `mahavishnu/workflows/clone_refactor_workflow.py:429` | Already on Prefect `@task` with `retries=2` and a transient-retry predicate (`:27`) |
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
which is Phase E, already scoped. The fleet's own durable
stores (`oneiric/oneiric/runtime/checkpoints.py:12`,
`oneiric/oneiric/runtime/durable.py:24`, `mahavishnu/settle/persistence.py`)
do this job today.

#### 4.3.4 What the fleet should do instead — the consolidation that pydantic-graph would not deliver

The survey surfaced a larger, orthogonal opportunity that pydantic-graph
would **not** have solved, and which the first audit's §4.8 noted but did not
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

The first audit's §4.4.11 table covers what Pydantic **cannot** absorb. These are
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
   first audit's §4.4.10 states.**
5. **§4.4.11 — Four areas with no overlap at all**, recorded so they are not
   re-litigated.

#### 4.4.1 Deferred tool loading — a cheaper alternative to Phase D's code mode

Phase D proposes **Code Mode** for the 178-tool surface, and
The prior audit's §4.24 documents two Code Mode hazards: the IPython variant cannot run under a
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

The prior audit's §4.4.2 handles the fleet's **then** 48 Markdown agents by
examining **Pax's disk-Markdown parser** and recording its limits: it
recognises only `name`, `description`, `tools`/`allowed-tools`; it ignores
`model` and `color`; and **46 of 48 descriptions use YAML folded-block syntax
`description: >-`, which the parser does not implement**.

**Measured 2026-11-30, the estate has grown and the gap with it.** There are
now **58** agents, and **56 of the 58** use the folded-block syntax — the two
exceptions are `critical-audit-specialist.md` and
`mahavishnu-orchestrator.md`. The parser still does not implement it, and
there are now four more files for it to fail on.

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
start landing in Akosha's existing columns — **with two caveats this
section initially omitted**: `gen_ai.usage.cost` stays NULL without the
SpanProcessor, because pydantic-ai emits `operation.cost` (§4.12.3), and all
six columns are **write-only** until Akosha's read path projects them
(§4.12.2). The capability is the producer half; it is not yet the whole
story.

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

Four consequences worth naming:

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
   both docstrings say "reserved for future use" (`:715`, `:800`).

4. **The adapter is registered and dispatchable, but nothing routes to it
   automatically, and the one path that does reach it constructs it with no
   model.** `PydanticAIAdapter` **is** registered as an engine
   (`mahavishnu/engines/__init__.py:114-119`), and `emit_pydanticai_node`
   (`mahavishnu/engines/emit_node_dispatch.py:298`) **is** registered and
   reachable from the conductor's `emit_node` (`mahavishnu/core/conductor.py:165`,
   `:243`). So the fleet's own routing plan is right that the adapter is
   "registered as an engine and dispatchable in the DAG runner". Three
   qualifications, each checked against the source:

   - **Nothing selects it automatically.** `AdapterType.PYDANTIC_AI` appears
     in **no** `DEFAULT_FALLBACK_CHAINS` entry
     (`mahavishnu/core/routing.py:138-166` — every chain is AGNO,
     LLAMAINDEX or PREFECT), and no factory in `mahavishnu/factories.py`
     builds one. It is reachable only when a node names the
     `pydantic_ai` engine id explicitly.
   - **The one path that reaches it is broken at its first step.**
     `emit_node_dispatch.py:306` constructs `PydanticAIAdapter()` with **no
     model**, so the `:773` `AttributeError` fires on the first call —
     which makes the DAG path real but non-functional, which is worse than
     either a working path or an absent one.
   - **The named-agent API has no callers.** `create_agent` (`:628`),
     `execute_agent` (`:704`) and `chain_agents` (`:787`) have **zero
     non-test callers**; the only callers are
     `tests/unit/adapters/ai/test_pydantic_ai_adapter.py`. The live public
     entry is `execute()` (`:515`), which is the DAG path. So the
     *per-agent* API — the one D1's "owning agents" reading would build on
     — is entirely unused.

   This matters for the phase list: completing the adapter (Phase J) is
   **necessary but not sufficient**. Fixing the bugs turns a broken DAG
   path into a working one, but nothing routes to it and the per-agent
   API is unused. Phase J therefore needs a fourth item beyond "fix the
   bugs": a decision about the entry point — a routing entry, an explicit
   engine selection, or a recorded decision that the adapter stays a
   demo-only surface.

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
  uses no `RunContext` type and declares no `deps_type`.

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
parses, rejects a non-dict (`:465`) and requires a `"verdict"` key (`:469`).
**The path is unwired**: `_invoke_llm()` (`:320`) is a stub returning `""`, so
the refuter returns `ABSTAIN`/`INTERNAL` in production.

**Verdict: WRAP** for the two targets. Not REPLACE: the fleet's ABSTAIN
taxonomy and session-buddy's provider-cascade fallback carry semantics
pydantic-ai's `ModelRetry` does not model. The mahavishnu adapter's own
`output_type=` path is already correct and should be left alone.

#### 4.4.10 The MiniMax structured-output story is narrower than §4.12 states

**`minimax:` is not a pydantic-ai provider at all.**
`infer_model('minimax:MiniMax-M4')` raises
`UserError: Unknown model: minimax:MiniMax-M4`. The fleet therefore routes
MiniMax as `openai:` with `OPENAI_BASE_URL` set — which
`mahavishnu/cli/demo_cli.py:1491-1503` already does, with a comment at
`:1484-1486` saying pydantic-ai "doesn't have a first-class 'minimax'
provider". `ModelConfig.to_model_string()` (`:106-117`) falls through to
`f"{prefix}:{model_name}"` (`:117`) for unmapped providers, so the adapter
would produce that invalid string.

Against the **OpenAI** profile, `openai_model_profile('MiniMax-M4')` returns
`supports_json_schema_output: True`, and `output_type=` resolves through
`AutoOutputSchema` to the profile's `default_structured_output_mode`, which
defaults to **`'tool'`** (`pydantic_ai/profiles/__init__.py:607`). So the
fleet's `output_type=` path already lands on **Tool Output** and works on
MiniMax.

This **refines** the first audit's §4.4.10 rather than overturning it. The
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
| **Native tools** | `FileSearchTool` would hand indexing and retrieval to the provider, abandoning the fleet-owned dimension contract the first audit's §6.2 settled — the fleet's search stack is 3,590+ lines (`core/search/hybrid_search.py` 704, `core/vector_search.py` 788, `core/cross_repo_search.py` 501, `ingesters/content_ingester.py` 1,035, `mcp/tools/search_tools.py` 562). `CodeExecutionTool` runs in the *provider's* sandbox, conflicting with the fleet's fail-closed local jail (`workers/shepherd_backend.py`, macOS Seatbelt), and the fleet has no agent-facing code-execution tool anyway (`engines/agno_tools/code_tools.py` is AST analysis, not execution). **Verdict: REJECT** |
| **Caching** | The real 2.71.0 feature is the `Caching` capability over `ModelSettings.cache`/`CacheConfig` (`pydantic_ai/settings.py:43`) — **provider prompt-prefix caching** with fixed retention tiers (`'5m'`/`'30m'`/`'1h'`/`'12h'`), not a semantic response cache. `ModelProfile.supports_cache` defaults to `False` (`profiles/__init__.py:611`), and MiniMax's profile sets neither it nor `supported_cache_retentions`, so **MiniMax has no prompt caching in 2.71.0**. Bifrost's semantic cache was a different product with a fleet-owned TTL/Redis store — retired with the gateway on 2026-11-27. **Verdict: REJECT** |
| **Multimodal content** | The fleet has none to replace: `BinaryContent`/`FilePart`/`EmbeddedResource`/`data:image` — zero hits fleet-wide. The only `base64` uses are key material (`skills_signer/manifest.py:194`, `:225`) and a KDF (`storage/encrypted_sqlite.py:145`). **Verdict: REJECT**, with a note for the future: MiniMax's profile sets `supports_image_input: True` |

One related negative finding: **`pydantic_ai_harness` is a dead dependency.**
`pyproject.toml:159` declares `pydantic-ai-harness[ipython]>=0.71.0`, but the
package is imported nowhere in `mahavishnu/` or `tests/`. That is consistent
with Phase E not having run — but it also means the
harness capabilities in §4.5 would arrive with an already-installed
dependency.

Two smaller drifts found while reading: `CLAUDE.md:42` claims "39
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
| `InputGuardrail` / `OutputGuardrail` / `ToolGuardrail` | block / replace / retry / approve, with `redact_secrets` and `redact_personal_data` detectors | **partial** — the fleet has a credential-redaction surface (`core/secrets_scanner.py`, 617 lines; `core/secure_logging.py`, 541 lines) but no injection/PII/policy guardrail | **ADOPT-worthy** — see §4.20.5 for the mapping |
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
The review prompt asks for `<verdict>decision: pass|needs_adjustment|block note: ...</verdict>` and the dispatcher extracts it. That fragility is not an
accident — the first audit's §4.4.10 records that *"MiniMax documents no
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
| `mahavishnu/.agents/skills/` | 24 entries: `building-pydantic-ai-agents`, `pydantic`, `pydantic-ai-harness`, all 9 `migrating-*-to-pydantic-ai*` skills, the 10 `logfire-*` skills, plus `library-skills` and `python-tui-design` | **no** — `?? .agents/` untracked |

`.gitignore:483` carries `!.claude/skills/**`, so these are *un-ignored but
uncommitted*. A fresh clone gets none of them.

Two consequences, both relevant to Phase C:

1. **`.agents/skills/` is one of the skill roots Pax reads** (first audit
   the prior audit's §4.4.2). The fleet's skill estate is therefore *already* in a Pax-compatible
   path, with Pydantic's own migration skills already in it — but only on this
   machine.

2. **The migration skills are untracked.** They are the natural starting point
   for any harness pilot, and the eight `migrating-*-to-pydantic-ai` skills are
   a direct answer to "how would we move our Claude Code / Agno / LangChain
   estates". Phase C's pilot would have made the question of whether
   `.agents/skills/` is committed or provisioned a prerequisite rather than an
   afterthought; that pilot is **superseded** by the operator's decision of
   2026-12-11 (`docs/decisions/2026-12-11-pax-main-harness-adoption.md`), and
   the answer follows.

   **Resolved: committed** (`1d747abde`, 2026-11-28 — D8 below). The
   install's shape is not obvious from a file listing and is worth
   recording: **`.agents/skills/` is the single source of content** (23
   entries, 110 files, 1.1 MB) and every other harness root holds
   **symlinks** into it — `.claude/skills/`, `.crush/skills/`,
   `.goose/skills/`, `.hermes/skills/`, `.junie/skills/`,
   `.minimax/skills/` and `.openhands/skills/`. Committing the content
   alone would have left every harness root empty on a fresh clone, so
   the commit carries the whole unit: 113 files, 145 symlinks (stored as
   mode 120000 with their relative targets intact) and
   `skills-lock.json`, the manifest that pins each of the 22 pinned
   skills to its upstream source and commit sha with a computed content
   hash. That manifest is what makes drift detectable — the failure
   §4.13 already found in `.claude/skills/pydantic-ai-harness/references/CODING-AND-WORKSPACES.md`.

### 4.7 What the fleet's own plan index says about this

`docs/plans/PLAN_INDEX.md` indexes the first audit
(`2026-11-27-pydantic-ai-fleet-adoption.md`) as `complete` / `superseded`
since 2026-11-29, and `2026-11-27-native-llm-routing-evaluation.md` as the
settled routing companion. This document is the surviving entry in that
series and completes it.

### 4.8 The engine layer — six adapters, 11,923 lines

`mahavishnu/engines/` holds **11,923 lines** across six registered engines
(`mahavishnu/engines/__init__.py:104-126`): `prefect`, `llamaindex`, `agno`,
`hatchet`, `pydantic_ai`, `worker`. Each declares `provides` capabilities;
`load_engine_registrations` (`:140`) resolves `requires` against `provides`,
and `settings.engines.disabled` switches any off.

The first audit's §4.8 asked whether Pydantic AI could replace the Prefect
and Agno engines. The fleet-wide answer is now recorded per engine.

#### 4.8.1 Prefect — COMPOSE, and currently inert

`PrefectDurability` (`pydantic_ai/durable_exec/prefect/_durability.py:47`)
makes **one agent run** durable by routing I/O through Prefect tasks. It
journals model requests (`_model.py:58-69`), tool calls, and MCP
communication, plus discovery, validation, token counting, and compaction
(`_operation_names.py:26-54`).

What it does **not** have, verified by grep over the whole `durable_exec/prefect/`
tree: **no deployment surface, no schedule surface, no work-pool surface, no
flow-run record/query surface, no health surface.** It *consumes*
`flow_run.id`; it never lists or reads flow runs. Scheduling and deployment
exist upstream only as **Prefect's own** APIs (`flow.serve(cron=…)`,
`flow.deploy()`), not as pydantic-ai APIs.

Mapping the fleet's adapter feature by feature: `create_deployment` (`:1080`),
`update_deployment` (`:1359`), `delete_deployment` (`:1451`),
`list_deployments` (`:1598`), `trigger_flow_run` (`:1668`), `get_flow_run`
(`:1736`), `list_flow_runs` (`:1777`), `cancel_flow_run` (`:1849`),
`list_work_pools` (`:1904`), `set_deployment_schedule` (`:1985`),
`clear_deployment_schedule` (`:2021`), the health surface (`:994-1078`), the
in-process flow registry (`prefect_registry.py`), and the DAG→Prefect
compilation (`core/conductor.py:262`) — **every one of these is fleet-owned
control-plane surface with no upstream counterpart.**

**And the deeper finding: the fleet's Prefect engine runs no agent.** The
flow body (`prefect_adapter_impl.py:264-271`) is
`asyncio.gather(*[process_repository.fn(repo, task_spec) …])`, and
`process_repository` (`:134-244`) runs `CodeGraphAnalyzer` or Crackerjack
`QualityControl` — **no model call**. `conductor.emit_flow`'s Prefect tasks
return only `f"envelope-of-{node_id}"` (`conductor.py:288-293`). The adapter
says so itself at `:625-626`: *"Prefect does not support multi-agent
orchestration natively. Use the Agno adapter for multi-agent workflows."*

So `PrefectDurability` would delete **nothing** today: there are no model
requests, tool calls, or MCP calls in the fleet's Prefect path to journal.

**Verdict: COMPOSE — and the value is gated, not absent.** `PrefectDurability`
supplies the one thing the fleet lacks: crash-resume for an agent run. It
becomes relevant only when the fleet first puts a pydantic-ai agent inside a
fleet-owned `@flow`. That is a new flow shape, not a capability swap.

Two operational hazards recorded upstream and worth knowing before any such
design: `agent.override(capabilities=...)` **silently drops**
`PrefectDurability` (Prefect then raises `UserError`), and
`default_task_config` ships `retries: 0` (`prefect/_types.py:42-48`), so a
provider error fails the flow with no cushion.

#### 4.8.2 Agno — REJECT as a framework swap; MIGRATE-CANDIDATE for one slice

**Upstream ships a dedicated migration skill** —
`.agents/skills/migrating-agno-to-pydantic-ai/SKILL.md` (60 lines, byte-identical
in the repo and in the installed wheel), with `references/RESEARCH-AND-MAPPING.md`
and `references/VERIFICATION-AND-CUTOVER.md`.

**It does not claim parity. It claims the opposite** (SKILL.md:8):
*"Preserve observable behavior, not Agno's object model. Migrate the smallest
complete caller path and keep application infrastructure in place."* And the
gap rule (SKILL.md:31): *"**Gap:** name behavior that no supported public seam
preserves, explain its impact, and test a bounded adapter. Do not rebuild
Agno's registry, database abstraction, event taxonomy, or AgentOS merely to
hide a difference."*

The mapping is an **ownership map**, not an equivalence table. The two rows
that matter for the fleet:

- SKILL.md:39 — *"Keep routing, broadcast, deterministic fan-out,
  shared-context collaboration, aggregation, and retries in application or
  graph code unless parity is proved."*
- SKILL.md:45 — *"AgentOS routes, auth, session APIs, telemetry, control
  plane, database selection, and deployment are product infrastructure. Keep
  or replace each deliberately rather than treating an agent port as an
  AgentOS port."*

`VERIFICATION-AND-CUTOVER.md` supplies a per-contract **ledger** with
statuses `verified-equivalent | verified-adapter | intentional-change | external-owner | not-applicable | unverified | blocked`, and a completion
criterion (`:76`): cut over only when no required row is `unverified` or
`blocked`, and rollback remains possible.

**The fleet's Agno usage is thinner than its 2,400-line adapter suggests.**
Grep for `db=`, `memory=`, `knowledge=`, `session_id=`, `add_history_to_context`,
`enable_agentic_memory` across `mahavishnu/engines/` returns **nothing** — the
Agno calls are stateless. The migration problem the skill warns about (session
and state schema incompatibility) **does not exist here**. That is a real
reduction in cost, and it is the reason the slice below is viable at all.

Per capability:

| Fleet Agno capability | Location | pydantic-ai counterpart | Verdict |
|---|---|---|---|
| Single agent loop (`Agent(...)` + `arun`) | `agno_adapter_impl.py:1640`, `:1656-1662`, `:1837` | `Agent(instructions=…, model=…, tools=[…])` + `run()` | **Migrates cleanly** |
| Per-member role/model/instructions/tools | `agno_teams/config.py:56-121` | `Agent(...)` + `ModelSettings` | **Migrates cleanly** |
| MCP client tools | `agno_adapter_impl.py:931-1000` | `MCPToolset` (already used by the fleet's own pydantic-ai adapter, `pydantic_ai_adapter.py:915`) | **Migrates cleanly** |
| Native file/code tools | `agno_tools/file_tools.py:667`, `agno_tools/code_tools.py:463` | typed function tools; harness `FileSystem`/`Shell`/`Coder` | **Migrates cleanly** — but the path-validation logic (`file_tools.py:136-345`) is fleet-owned and stays |
| `LLMProviderFactory` | `agno_adapter_impl.py:195` | `FallbackModel`, `ModelFallback`, `SelectModel`, harness `ModelRouter` | **Migrates cleanly** — already settled as Option D |
| `FallbackModel` (Agno `Model` subclass) | `agno_fallback_model.py:41` | core `FallbackModel` | **Migrates cleanly** |
| `TeamMode` coordinate/route/broadcast/collaborate | `agno_teams/config.py:33-53`, `manager.py:530-546` | **No exact counterpart.** `SubAgents` = one isolated delegate per call; `DynamicWorkflow` = sandboxed-script fan-out; `Peers` = shared-context peers but **raises `UserError` with any durable-execution capability** | **Partial / no counterpart** |
| `GoalDrivenTeamFactory` (goal → intent → skills → members → mode) | `goal_team_factory.py:282`, `:333-369`, `:371-427`, `:613-635` | **None.** Harness `Goal` is a completion verifier; `Planning` is task decomposition | **Fleet-owned — keep** |
| Team run orchestration + per-member aggregation | `agno_teams/manager.py:247-347`, `:548-605` | partial — each of `SubAgents`/`DynamicWorkflow`/`Peers` covers one shape; the aggregation envelope is fleet code | **Partial — the envelope stays** |
| Team lifecycle registry | `agno_teams/manager.py:135-202`, `:349-435` | none | **Fleet-owned — keep** |
| Health surface, advertised capabilities, semaphore-bounded multi-repo fan-out | `agno_adapter_impl.py:2255-2298`, `:1282-1315`, `:2169-2253` | none | **Fleet-owned — keep** |

**Verdict: REJECT for a framework swap; MIGRATE-CANDIDATE for one narrow
slice.** Replacing the engine wholesale would mean re-implementing team-mode
semantics upstream explicitly declines to claim, and re-implementing
AgentOS — which the fleet already is.

#### 4.8.3 LlamaIndex — REJECT as a replacement; no upstream support at all

pydantic-ai 2.71.0 contains **zero** LlamaIndex support: the only occurrence
of the string in the entire installed package is the `building-pydantic-ai-agents`
skill's *"Do not use for: Other AI frameworks (LangChain, LlamaIndex,
CrewAI, AutoGen)"* list. There is **no `llamaindex` extra** among the
distribution's 40, **no `migrating-llamaindex-to-pydantic-ai` skill**, and
**no inverse integration** — `llama-index-llms-pydantic-ai` and
`llama-index-pydantic-ai` are both 404 on PyPI.

The one bridge that exists is generic: `pydantic_ai/ext/langchain.py` ships
`tool_from_langchain` and `LangChainToolset`, and upstream's
`docs/third-party-tools.md` covers LangChain. It is a soft import, not an
extra.

The fleet's adapter (`llamaindex_adapter_impl.py`, 1,761 lines) is RAG
*infrastructure*: repository/document ingestion, embedding against the local
llama-server, OpenSearch vector-store management, RAG query, Agno
knowledge-base integration, OTel instrumentation. Dependencies:
`llama-index-core>=0.14.25`, `llama-index-embeddings-openai`,
`llama-index-llms-openai-like`, `llama-index-vector-stores-opensearch`.

**Verdict: REJECT.** pydantic-ai has no vector store, no chunking, no
retrieval, no re-embed helper — exactly the surface the adapter is. The
fleet's own embedding contract (Oneiric as client, 1024 width,
`text-embedding-3-large`) is settled as fleet-owned. The only usable
composition is exposing LlamaIndex *tools* to a pydantic-ai agent through the
LangChain bridge, which is not a replacement.

#### 4.8.4 Hatchet — PARTIALLY SUBSUMED, and gated on a version bump

`hatchet_adapter_impl.py` is 336 lines. Its distinctive role is
`send_approval_event(run_id, approved)` (`:320-333`): push to Hatchet's
`WaitForEvent` completion under event key `mahavishnu.approval.<run_id>`
(`:31`). That is **durable human-approval parking**.

Two facts make the substitution question concrete:

1. **The installed version refuses the wait.** pydantic-ai's
   `external_events.py:20-22` says it plainly: *"In the durable runs of an
   engine that installs none, such as **Temporal, DBOS or Prefect so far**,
   the wait is refused: a wait in process would not be recorded, so a replay
   would ask again, could get a different answer than the one the run already
   acted on, and diverge from the engine's history."* The refusal is
   installed by `BaseDurabilityCapability.wrap_run` at `_base.py:1220`, and
   `TemporalDurability.wrap_run` installs no waiter
   (`temporal/_durability.py:612-633`). Grep across `durable_exec/{temporal,prefect,dbos}/`
   for `external_event_scope|ExternalEventWaiter|wait_for_external_event`
   returns **no matches**. Prefect never will: `pause_flow_run`/`resume_flow_run`
   exist in Prefect itself but are unwrapped, and Prefect's pause is
   cooperative — the flow must call it from inside itself, which an agent run
   nested in a flow cannot do.

2. **Upstream ≥ 2.75.0 implements it.** `durable_exec/temporal/_external_events.py`
   is absent from 2.71.0, 2.73.0 and 2.74.0 and **present in 2.75.0, 2.76.0
   and 2.77.0** (wheel inspection; latest `pydantic-ai-slim` is 2.77.0). It
   exposes `pydantic_ai.durable_exec.temporal.resolve_external_event(client, token, payload)` with token `<workflow ID>:<event key>` — structurally
   near-identical to Hatchet's `client.event.push(key, payload=…)`.

**This is a version-drift finding, not a correction of the first audit.**
Its §4.11 (`:703-705`) states that *"durable **parking** awaiting a human
decision (only Temporal and AWS Lambda durable functions record that
wait)"*. That was **right for the version it cited** — the prior audit's
the prior audit's §4.1 baseline was upstream 2.76.0, which does ship
`durable_exec/temporal/_external_events.py`. The finding here is that **the
fleet's pin is four releases behind upstream** and lacks the external-event
waiter: for the **installed** 2.71.0, Temporal refuses. The upstream
capability is real; the fleet cannot reach it at its current pin.

Two facts about the fleet's own usage bound the prize:

- **`send_approval_event` has zero production callers.** A repo-wide grep
  finds only its definition and a unit test. The archived plan records the
  intent — *"Call it from any approval handler (e.g., MCP
  `respond_to_approval` tool)"* (`docs/plans/.archive/2026-05-08-hatchet-adapter.md:693-698`) —
  but no handler was ever wired.
- **The adapter is disabled by default** (`config.py:1969-1972`,
  `hatchet_enabled: false`; `settings/mahavishnu.yaml:35`) and exercised only
  by `demo hatchet` (`cli/demo_cli.py:2035+`).

**Verdict: PARTIALLY SUBSUMED — upgrade-gated.** The substitute is real and
structurally near-identical, but the thing being replaced is unwired and
off by default, so cutting Hatchet removes nothing the fleet currently uses.
The pilot is a pip bump plus ~40 lines.

### 4.9 Terminal workers, the jail, and Pax

`mahavishnu/terminal/` (1,802 lines), `mahavishnu/workers/` (6,514),
`mahavishnu/pools/` (8,857) — **16,943 lines** surveyed.

#### 4.9.1 The prize is ~12%

| Surface | Lines | Genuinely "drive an external CLI agent" |
|---|---|---|
| terminal adapters + manager | 1,572 | ~60 (and dead — see below) |
| terminal workers | 5,620 | ~930 |
| the jail | 894 | **0** |
| pools | 8,857 | ~1,020 |
| **Total** | **16,943** | **~2,010 (12%)** |

The remaining 88% is session management, worker lifecycle contracts,
capability probing, isolation, routing, scaling, outbox, memory aggregation,
WebSocket broadcast, and settle.

#### 4.9.2 The harness ships no external-CLI runner — verified two ways

Across all ten harness reference files, and across the installed
`pydantic_ai_harness/` 0.71.0 source, there is **no** mechanism that runs
claude/codex/qwen as a subprocess. Everything is in-process Python plus a
provider API. The closest thing is Pax's `/resume claude` / `/resume codex`,
which the first audit already characterised as *"import-and-copy, not shared
state … **lossy translation**."*

**Verdict: Pax replaces none of the four surfaces** (adapters, terminal
workers, jail, pools). It is a new, parallel operator-facing harness.

#### 4.9.3 The jail is a *process* boundary, not a CLI boundary

This is the load-bearing technical fact, and it makes "keep the jail, swap
the agent" an architecturally supported move *today*.

The enforcement is literally a subprocess wrapper — the installed substrate
does `subprocess.run(["/usr/bin/sandbox-exec", "-p", profile, *command])`.
And the installed `shepherd` package already ships the precedent:
`shepherd/_claude_agent_runner.py:1-19` execs the **Claude Agent SDK** under
exactly that profile, with capability pruning at `:41-53`
(`_WRITE_TOOLS = ["Write","Edit","Bash","NotebookEdit"]` hard-removed, and
`permission_mode="dontAsk"` — because *"the SDK's `allowed_tools` is only an
*auto-approve* list … So an allowlist alone does NOT make an agent
read-only."*).

The fleet's own backend already supports both shapes: a `command` string
(`shepherd_backend.py:344-378`, `:502-516`) and a **Python callable** under the
`May[GitRepo, ...]` grant language (`:429-479`). A pydantic-ai `Coder` agent
is a natural `task_ref`.

#### 4.9.4 What the CLI actually buys — only two things

1. **Subscription auth.** All five CLI workers are
   `auth_kind=AuthKind.CLI_SUBSCRIPTION` with `required_env=[]`
   (`workers/registry.py:41`, `:252-367`) — the fleet needs no credential; the
   CLI carries the operator's login. The API path needs `MINIMAX_API_KEY`
   (`cloud_worker.py:256-258`).
2. **Claude Code's own toolset** — `.claude/` skills, subagent roster, hooks,
   MCP servers — which the first audit showed Pax does *not* faithfully load.

**Not the model.** Claude Code's model slots were mapped onto MiniMax by
`CC_MODEL_SLOTS` (`mahavishnu/bifrost/models.py:77` — opus and sonnet →
`MiniMax-M3`, haiku → `MiniMax-M3.1-Flash`; updated 2026-12-06 to opus →
`MiniMax-M4`, sonnet → `MiniMax-M3`, haiku → `MiniMax-M3.1-Flash`); that
module is deleted with the
gateway (2026-11-27), and the native routing service's harness descriptor
takes the seat — it writes the base URL and the three model slots (Task 16 of
`docs/plans/2026-11-28-native-llm-routing-service-implementation.md`).
`cloud_worker.py` is the in-process MiniMax worker.

**Two corrections to the prior picture.** The Bifrost base-URL injection at
`terminal/manager.py:23-94` is **dead in the current deployment** — the
router is disabled by default (`:60-64`), the `bifrost:` block that
`settings/mahavishnu.yaml:111-113` still carries is inert (`bifrost` is not
a `MahavishnuSettings` field, and `MahavishnuSettings` sets `extra="allow"`
at `mahavishnu/core/config.py:3040`, so the block is accepted and read by
nothing), `ai.bifrost.gateway` is not in `launchctl list`, and nothing
listens on `:8471`. **Corrected 2026-11-29:** this paragraph said "there is
no `bifrost:` block in `settings/mahavishnu.yaml`" — there *is* one
(`route_qwen_code: true`, `ssl_show_warn: true`); what is true is that no
code reads it. The whole injection surface is deleted with the gateway
(Task 9 of the routing plan). And `CLAUDE.md:160`'s claim that PiPool is a
*"Single subprocess bridge to `npx @earendil-works/pi-coding-agent --rpc`"* is
**stale** — `pools/pi_pool.py:8-14` says explicitly: *"there is no
long-lived subprocess, no JSON-RPC handshake, and no Content-Length
framing."*

#### 4.9.5 Where the defaults sit — the real story

- **Pool surface** → `worker_type="shepherd"` (the jail) — `pools/base.py:48`,
  `pools/manager.py:356-364`, `mcp/tools/pool_tools.py:1198`/`:1409`
- **MCP/adapter surface** → `worker_type="terminal-claude"` (the CLI) —
  `mcp/tools/worker_tools.py:54`, `worker_contract_tools.py:192`/`:542`,
  `core/adapters/worker.py:209`
- **The review pipeline** → `REVIEW_POOL_WORKER_TYPE = "terminal-claude"` —
  `core/merge_review_dispatcher.py:318`, provisioned at `:411-421`
- **The isolated worker factory** accepts **only** shepherd —
  `workers/manager.py:134`: `WORKER_SUPPORTED_TYPES = frozenset({"shepherd"})`

So the CLI is the default on **two** paths — the MCP/adapter request path
*and* the merge-review pipeline (`core/merge_review_dispatcher.py:318`) —
while the jail is the default for pools and the only type the isolated
worker factory accepts. The fleet distrusts the CLI for unattended work, but
the merge-review pipeline is unattended and uses it anyway.

#### 4.9.6 Verdict

**KEEP (a) adapters, (c) the jail, (d) pools. ADD a harness-backed worker
type. Do not retire the terminal layer.** `LocalWorkspace` is explicitly
*"not a sandbox"* and *"isolates nothing"*; a sandbox provider is required for
any unattended harness worker. Note the harness `Shell` allowlist is
**first-token only** — `python`, `git`, `make`, `uv` can spawn anything —
which is strictly weaker than the fleet's own `workers/_exec_guard.py:14-60`.

### 4.10 shepherd-ai — COMPLEMENTARY, and the most load-bearing of the three

`workers/shepherd_backend.py` (727 lines) wraps the external `shepherd-ai`
SDK: **macOS Seatbelt** (`sandbox-exec`), **Linux Landlock**, and copy/FUSE as
a portable advisory carrier. It is **fail-closed** — `placement="jail"` is
required for the syscall-enforcement contract, and `placement="auto"` aborts
with `ShepherdJailUnavailableError` when the host is not jail-capable: *"There
is **no silent fallback** to a less-secure runtime"* (`:18-22`). Capability
grants use `May[GitRepo, ...]` (`:396-399`, `:480-516`).

**Nothing in pydantic-ai or pydantic-ai-harness provides a local,
kernel-enforced, fail-closed syscall jail with capability grants, at any
version.** The installed harness's sandbox roster is: remote cloud
(`ModalSandbox`, `E2BSandbox`, `SpritesSandbox`, `RenderSandbox`,
`DaytonaSandbox`, `BoxdSandbox`); local microVM (`SmolSandbox`,
`BoxLiteSandbox` — a hypervisor boundary, but no grant language, and it
cannot reach the host workspace without a mount story the harness does not
provide); `DockerContainer` — which the package explicitly renamed because
*"the old names implied a security sandbox, but a container shares the host
kernel"* (`docker_sandbox/__init__.py:19-22`); `BubblewrappedWorkspace` — which
the reference calls *"not a security boundary and not a sandbox for untrusted
code or untrusted agents"* (installed ref `:561-565`), and which is
Linux-only; and `LocalWorkspace` — *"This isolates nothing: tools reach
anywhere on the host this process can"*
(`pydantic_ai/capabilities/local_workspace.py:28`).

`authority` / `path_authority` are **not** syscall grants: `Authority` is
`Literal['operator','user','none']` (`pydantic_ai/messages.py:4733`) and
`capabilities/abstract.py:224-246` defines it as *"the most authority what
this capability enqueues can carry"* — a message-provenance trust ceiling for
prompt labelling.

**The decisive sweep:** there is **no Seatbelt, no Landlock, no SBPL, no
pledge/unveil, no chroot, and no namespace jail anywhere in pydantic-ai or
pydantic-ai-harness.** The single syscall-enforcement mechanism in the whole
tree is `bubblewrap_sandbox` — which the harness itself declares not a
boundary.

The fleet's own substrate, for contrast: `vcs_core/_seatbelt_containment.py:65`
— *"macOS Seatbelt jail (`sandbox-exec`). Native syscall-deny, no
container."*; `:137-140` — the launch is literally
`subprocess.run(["/usr/bin/sandbox-exec", "-p", profile, *command], …)`;
and `vcs_core/_landlock_containment.py:1` — *"Linux Landlock containment
backend — the native syscall-deny tier (no container)"*, with raw syscalls
`_NR_CREATE_RULESET=444`, `_NR_ADD_RULE=445`, `_NR_RESTRICT_SELF=446`.

**Verdict: COMPLEMENTARY — keep.** shepherd is the pool default, the
merge-review substrate, and the only fail-closed local jail in the stack.
A microVM is a partial substitute for the *isolation* half only, at the cost
of the grant model and macOS-native enforcement.

The architecturally supported move is therefore **swap the agent inside the
jail, not the jail itself** — `shepherd/_claude_agent_runner.py:9-17` is the
reference for correct capability attenuation against a real agent SDK
(`allowed_tools` is auto-approve only; true attenuation needs
`disallowed_tools` plus `permission_mode="dontAsk"`).

### 4.11 OpenHands — PARTIALLY SUBSUMED, and its "quality score" is fake

`workers/openhands.py` (230 lines) is an HTTP + WebSocket client to an
external OpenHands server (`base_url` default `http://localhost:3000`), with
`create_conversation`, `get_status`, `stream_events`, `cancel_conversation`,
and `health_check`. `mcp/tools/openhands_tools.py` (143 lines) exposes four
MCP tools (`openhands_run`, `openhands_status`, `openhands_cancel`,
`openhands_health`), STANDARD profile tier. It is a GATEWAY worker —
`runtime_kind=RuntimeKind.NONE`, `command=""` — and **not pool-capable**
(the registry; the historical OpenHands row is no longer present).

Three findings:

1. **`run_quality_check` is not a quality check.**
   `openhands_tools.py:59-68` → `mahavishnu/cli/quality_cli.py:22-38`, whose
   docstring states Crackerjack exposes no module-level `evaluate` callable,
   so it returns `int(len(output.strip()))` — **the byte length of the
   output** as a *"coarse structural signal."* The harness's `Macroscope`
   capability is the real replacement.
2. **`Coder` covers the agent half but not the service half.** `Coder` is a
   capability, not a tool surface: it registers tools *onto an agent*, not
   onto the MCP server. Net tool-surface change: 4 → 0 or 1. `openhands_status`
   and `openhands_cancel` have **no analogue** — a `Coder` run is a coroutine
   you cancel, with no externally-addressable conversation id. That would have
   to be rebuilt as a run registry.
3. **The containment check loses its meaning.** `workspace_dir` must be under
   `workspace_root` (`mahavishnu/core/config.py:1819-1826`, re-checked at
   `openhands_tools.py:46-54`) because the workspace is a real directory on
   disk. Under `LocalWorkspace` the agent reaches the whole host, so the
   path-prefix assertion is unenforceable; under a real sandbox the sandbox
   *is* the boundary, so the check is unnecessary. Either way `workspace_root`
   loses its meaning.

**Neither `CodeMode` (Monty) nor `IPythonCodeMode` is a substitute.**
`IPythonCodeMode` is explicitly *"!!! warning 'Not a sandbox' — Code runs as
a full CPython process with your user's permissions"*
(`ipython_code_mode/_capability.py:19-23`) — strictly worse than an external
service for untrusted work. `CodeMode` is the restricted one, but it is a
code-execution wrapper, not a coding agent, and its `run_code` re-executes on
replay under durable execution.

**Verdict: PARTIALLY SUBSUMED.** Real but partial; the swap needs a chosen
sandbox provider and a decision about rebuilding the cancel/status surface.

**Upstream's own comparison agrees with the shape.** `docs/comparisons/vs-openhands.md`
(pydantic/pydantic-ai @ main, "Last checked: 2026-10-30") compares against
the **OpenHands Software Agent SDK** — the Python SDK behind the OpenHands CLI
and Cloud — rather than the HTTP server the fleet talks to. Its framing
describes the fleet's current posture exactly: *"an agent loop with terminal,
file-editing and browser tools, workspaces on your machine or in Docker, and
an agent server to run them remotely. In Pydantic AI, a coding agent is **one
configuration of a general `Agent`**, so the same sandboxes, skills and
sub-agents serve whatever else you build on it."* Upstream's comparisons
directory has 15 files and includes `vs-openhands.md`, `vs-pi.md`,
`vs-claude-agent-sdk.md` and `vs-agno.md` — but **no `vs-prefect.md`**, because
Prefect is a durable-execution *target*, not a source framework to migrate
from.

### 4.12 OpenTelemetry across the ecosystem

#### 4.12.1 The pipeline is one hop, and it already works

```
mahavishnu ─┐
session-buddy ─┤   OTLP/HTTP
crackerjack ─┤   http://127.0.0.1:4318/v1/traces
oneiric ─────┤──────────────►  akosha OTLPReceiver (:4318 HTTP, :4317 gRPC)
akosha ──────┘                    ├─► spans_substrate (DuckDB)
                                   └─► _dlq_rows (quarantine)
mahavishnu metrics ── :14318/v1/metrics ──► Grafana Alloy ──► Prometheus
```

**No collector is in the live path.** The one collector actually running
(Grafana Alloy) handles **metrics only**. The collector configs in
`config/otel-collector-config.yaml:14-19` and
`docker/docker-compose.buildpacks.yml:22` are docker-compose-only and point at
a *different* topology.

**The single real TracerProvider installer is mcp-common** —
`mcp_common/server/producer_telemetry.py:253` — called from
`mcp_common/server/launcher.py:272` **before** `build_server()` at `:274`.
Every core server goes through it. Resource attributes `service.name` and
`service.namespace` (default `"bodai"`, `:97`, `:286-294`) and
`deployment.environment` are set there.

**Mahavishnu's own provider is a no-op at runtime.**
`mahavishnu/core/observability.py:327` calls `trace.set_tracer_provider(...)`,
but the file documents the outcome at `:283-288`: *"mcp_common.server.launcher
installs its own provider … BEFORE the mahavishnu server is built, so on the
launchd path this processor is not the one carrying mahavishnu's spans — there
`trace.set_tracer_provider` is a no-op."*

**The exporter is opt-in**: `producer_telemetry.py:147` installs nothing unless
`OTEL_EXPORTER_OTLP_ENDPOINT` or `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` is set.
The launchd generator (`~/.claude/scripts/mcp-launchd/mcp-ctl.sh:119-146`)
sets `OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318` and
`OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf` for all four core plists — so the
final URL is `http://127.0.0.1:4318/v1/traces` = Akosha's receiver.

#### 4.12.2 The `gen_ai_*` columns are dead — and write-only

Akosha's receiver promotes six attributes into columns
(`akosha/observability/otlp_receiver.py:1942-1959`): `gen_ai.provider.name`,
`gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`,
`gen_ai.usage.output_tokens`, `gen_ai.usage.cost`, plus a `has_gen_ai_attrs`
boolean. DDL at `oneiric/adapters/vector/duckdb_hot_store.py:96-107`.

**No producer anywhere emits them.** A fleet-wide grep returns only the
consumer (Akosha) and the schema (oneiric). So all six columns are always
NULL and `has_gen_ai_attrs` is always FALSE.

**They are also write-only.** `SpanHit`
(`akosha/storage/span_query.py:25-40`) and `_SELECT_COLS` (`:49-53`) do not
project any `gen_ai_*` column, and `akosha_search_spans`
(`akosha/mcp/tools/otel_span_tools.py:77-136`) filters only on
`service_name`, `service_namespace`, `outcome`, time range, and `trace_id`.
The raw attribute *values* remain reachable through the `attributes` JSON
column (`otlp_receiver.py:1917`).

#### 4.12.3 What pydantic-ai emits, and the two mismatches

Span names (from `InstrumentationNames`, `pydantic_ai/_instrumentation.py:1297`):
`invoke_agent {agent_name}` (`:1350`), `chat {model_name}` (`:1037-1038`,
renamed after the request is prepared at `:1074`/`:1133`), and
`execute_tool {tool_name}` (`:1352`). The chat span is `SpanKind.CLIENT`
(`:1054`). Version 3+ naming applies (`DEFAULT_INSTRUMENTATION_VERSION = 5`,
`:42`).

Attributes include `gen_ai.operation.name`, `gen_ai.provider.name`,
`gen_ai.request.model`, `gen_ai.request.max_tokens`/`top_p`/`seed`/
`temperature`, `gen_ai.tool.definitions`, `gen_ai.input.messages`,
`gen_ai.output.messages`, `gen_ai.system_instructions`,
`gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`,
`gen_ai.usage.cache_creation.input_tokens`, `gen_ai.usage.cache_read.input_tokens`,
`gen_ai.response.model`, `gen_ai.response.id`,
`gen_ai.response.finish_reasons` (a list),
`gen_ai.client.operation.time_to_first_chunk`, and `gen_ai.agent.name` /
`gen_ai.agent.call.id` / `gen_ai.conversation.id` carried onto every span
(`:45-47`, `:263-275`).

**Mismatch 1 — the cost attribute name.** Akosha reads `gen_ai.usage.cost`;
pydantic-ai emits **`operation.cost`** (`_instrumentation.py:861`). As written,
`gen_ai_usage_cost` would stay NULL forever. Fix either at the producer
(a ~20-line `SpanProcessor` copying `operation.cost` → `gen_ai.usage.cost`,
mahavishnu-local) or in the receiver (one line, but a **cross-repo** change
against akosha that must stay in step with the DDL in oneiric).

**Mismatch 2 — provider-name fidelity for MiniMax.** `gen_ai.provider.name`
comes from `model.system` (`_instrumentation.py:51`, `:465-471`). The fleet
routes MiniMax through pydantic-ai's `openai` provider with `OPENAI_BASE_URL`
set in the process env (`cli/demo_cli.py:1495-1500`), so `gen_ai.provider.name`
would read `"openai"` for MiniMax traffic — a fidelity loss for the very
column Akosha is about to start filling. The fix is
`OpenAICompatibleProvider('minimax', base_url=…)`
(`providers/openai_compatible.py:71-99`), which makes `model.system` return
`"minimax"`. The adapter's `ModelConfig.base_url` is **never consulted** —
`to_model_string()` (`pydantic_ai_adapter.py:106-117`) drops it.

#### 4.12.4 Two traps worth knowing before instrumenting

1. **Token double-counting.** `InstrumentationSettings.use_aggregated_usage_attribute_names`
   defaults to **True** (`models/instrumented.py:102`, `:190`), which remaps
   the *run* span's usage to `gen_ai.aggregated_usage.*` while the *chat*
   span keeps `gen_ai.usage.*` (`models/instrumented.py:437-448`). Akosha's
   columns therefore count each token once. **Setting it to False would make
   the run span also carry `gen_ai.usage.*`, and a `SUM()` over Akosha's
   column would double-count.** Keep the default.
2. **`agent.override(model=...)` vs the instrumentation form.** Use the
   **capability** form — `Agent(..., capabilities=[Instrumentation(settings=…)])`
   — not the `InstrumentedModel`-wrapping form. The capability hooks
   `wrap_model_request`/`wrap_tool_execute`/`wrap_run`
   (`capabilities/instrumentation.py:432-495`, `:743-767`, `:268-367`) and
   therefore applies to whatever model the run actually uses; it survives
   `agent.override(model=…)`. The wrapper does not: `_pick_raw_model`
   (`agent/__init__.py:3517-3525`) returns the override first, and at run time
   the `isinstance(model_used, InstrumentedModel)` branch
   (`agent/__init__.py:1965-1974`) is skipped — so with only the wrapper the
   run emits **no spans at all, silently**. Note `Agent.__init__` in 2.71.0 has
   **no `instrument=` keyword** (verified by AST, `agent/__init__.py:685-705`);
   the supported forms are the capability, the `agent.instrument` property
   setter (`:1345-1351`), `Agent.instrument_all(True)` (`:1340-1342`), and an
   explicit `InstrumentedModel` (`:1963-1971`).

#### 4.12.5 The blocker: the adapter has no model on the live path

Instrumenting the adapter alone would yield **zero spans**. The live
emit-node path constructs `PydanticAIAdapter()` with no model
(`engines/emit_node_dispatch.py:306`), and `PydanticAISettings.primary_model`
defaults to `None` (`pydantic_ai_adapter.py:186-188`), so
`_execute_with_fallback` raises *"No models configured"* (`:994-998`) and
`execute()` converts it to a FAILED result (`:561-575`). **The only
production construction of `PydanticAISettings` with a `primary_model` is
`cli/demo_cli.py:1418`.**

This is the same defect Phase J describes as "the flag
gates the wrong thing", seen from the telemetry side: the capability is
reachable in production and always fails.

#### 4.12.6 Verdict

**WRAP — adopt the capability, keep the fleet's span vocabulary.** Ranked:

1. **Instrument the pydantic-ai adapter** — LOW effort, HIGH benefit,
   mahavishnu-local. ~15 lines in one file; no new dependency
   (`opentelemetry-api` is already a base dependency of `pydantic-ai-slim`).
   The adapter runs inside the MCP server, so it inherits the launcher's
   provider → spans satisfy Akosha's `REQUIRED_FIELDS` and the
   `{bodai, cli-tools}` namespace allowlist with no further wiring.
2. **Give the adapter a real model, with a MiniMax-native provider name** —
   MED effort, HIGH benefit, mahavishnu-local. ~30-60 lines across
   `pydantic_ai_adapter.py` and `emit_node_dispatch.py`; removes the
   `OPENAI_BASE_URL` env-var workaround.
3. **Bridge the cost attribute** — LOW effort, MED benefit, mahavishnu-local
   at the producer (recommended) or akosha cross-repo at the consumer.
4. **Give Akosha a read path for the `gen_ai_*` columns** — MED effort,
   MED benefit, **cross-repo (akosha + oneiric)**. Without it, "the columns
   are populated" is provable only by direct SQL.
5. **Align the fleet's span vocabulary** — LOW-MED benefit. The fleet's names
   are already namespaced (`workflow.*`, `repo.process.*`, `mcp.*`) and
   **disjoint** from `gen_ai.*` — no collision. The useful work is narrower:
   stamp `task.class`/`outcome` on `invoke_agent` spans so Akosha's existing
   `akosha_spans_summary(selector=…, task_class=…)` can see them
   (`akosha/mcp/tools/otel_span_tools.py:133-136`), and review mcp-common's
   `rpc.*`/`mcp.*` keys against the current OTel MCP semantic conventions.
6. **Do NOT make mcp-common emit `gen_ai.*`** — negative benefit. `gen_ai.*`
   describes GenAI model and agent operations; an MCP `tools/call` is an RPC.
   mcp-common already uses OTel's own `rpc.*` and `mcp.*` namespaces
   (`mcp-common/mcp_common/server/telemetry.py:113-132`). Overwriting would
   corrupt Akosha's `has_gen_ai_attrs` flag (`otlp_receiver.py:1959`) and
   misclassify MCP tool spans as LLM spans.
7. **Logfire — no.** `logfire.instrument_pydantic_ai()` adds **nothing** to
   the span shape; it is a wrapper that builds `InstrumentationSettings` from
   Logfire's providers. The spans are byte-identical either way. Logfire would
   add a second sink, a cloud dependency, and a version-skew axis (oneiric
   already pins `logfire<6.0` against an OTel skew,
   `oneiric/pyproject.toml:420-424`). Mahavishnu has only the `logfire_api`
   shim — **`import logfire` fails in mahavishnu today**. The connected
   Logfire MCP server is the Logfire Cloud API, not the in-process SDK; it
   cannot make the fleet's spans arrive in Logfire Cloud. If a Logfire UI
   over the existing spans is wanted, the right move is
   `logfire.configure(send_to_logfire=False)` with the OTLP endpoint still
   pointed at Akosha — Logfire as a local wrapper, not a new sink.

**Two latent traps found along the way:**

- **Akosha's own provider has no exporter.** `akosha/mcp/server.py:972` reads
  the *unprefixed* `OTLP_ENDPOINT`, but the plist sets `AKOSHA_OTLP_ENDPOINT`
  (`mcp-ctl.sh:127`), so `setup_telemetry(otlp_endpoint=None)` →
  `akosha/observability/tracing.py:108-114` is skipped. Akosha's spans reach
  the substrate only via the mcp-common launcher's provider.
- **A legacy provider installer with a namespace that would be quarantined.**
  `monitoring/otel.py:67`/`:90` builds a provider with namespace
  `"mcp-ecosystem"`, which is **not** on Akosha's live allowlist
  (`akosha/observability/resource_validator.py:108`).

### 4.13 The stale harness reference in the repo

`.claude/skills/pydantic-ai-harness/references/CODING-AND-WORKSPACES.md`
**differs from the installed package copy by 408 changed lines**. The repo
copy omits eight sandbox providers the installed 0.71.0 ships: `RenderSandbox`,
`DaytonaSandbox`, `BoxdSandbox`, `KubernetesSandbox`, `BoxLiteSandbox`,
`DockerContainer`, `OpenSandbox`, `SmartSearch`.

Any reader consulting the repo copy is working from an incomplete surface —
which is exactly how a "pydantic-ai has no sandbox" conclusion gets reached
wrongly. **Refreshing the repo's copy against the installed package is a
prerequisite for any sandbox decision.**

The same applies to the **plugin's** skill docs (v0.1.0), which are written
against a newer API than the installed 2.71.0. Verified absent from 2.71.0:
`builtin_tools=[...]` (native tools register as
`capabilities=[NativeTool(...)]`); `MCPServerStdio` / `MCPServerSSE` /
`MCPServerStreamableHTTP` (**removed in V2** — `pydantic_ai/mcp.py:2405-2410`;
use `MCPToolset` at `:781`); `agent.to_a2a()`; `tool_from_aci` /
`ACIToolset`; and `history_processors=` (use `ProcessHistory`,
`pydantic_ai/capabilities/process_history.py:26`).

### 4.14 Crow — KEEP-AS-FALLBACK, and the usage is mostly documentation

**Two different servers exist and must not be conflated:**

| Namespace | Server | Source | Transport |
|---|---|---|---|
| `mcp__crow__*` | **external** `crow-mcp` 0.1.34 (uv tool) | `~/.local/share/uv/tools/crow-mcp/lib/python3.14/site-packages/crow_mcp/` | stdio, spawned on demand |
| `mcp__bodai-crow__*` | **fleet-owned re-implementation** | `mahavishnu/mcp/crow_server.py:125` | HTTP `127.0.0.1:8693/mcp` |

The fleet-owned server proxies the external one over raw JSON-RPC
(`mahavishnu/mcp/crow/raw_jsonrpc.py`) and adds **workspace containment and
SSRF mitigation the upstream server lacks**
(`mahavishnu/mcp/crow/path_security.py:1-15`). It is registered in **no**
`.mcp.json` — the `mcp__bodai-crow__*` prefix is aspirational
(`docs/runbooks/BODAI_CROW_SERVER.md:14-17`).

External crow-mcp's eleven tools, read from source:
`read` (line-numbered, binary-refusing, 10 MB cap), `write`, `edit`
(**fuzzy** — nine cascading matchers, `crow_mcp/editor/main.py:337-347`),
`terminal` (a **real PTY** — `pty.openpty()` at
`crow_mcp/terminal/backend.py:90`, one persistent bash per server process),
`web_fetch` (readabilipy → markdownify), `web_search` (**SearXNG** at
`SEARXNG_URL`, default `http://localhost:2946`), `capture_webcam` (OpenCV,
device index 6, MJPG 640×480@30), `read_image_file`, and three memory tools
(`list_sessions`, `query_memory`, `query_session`) reading the crow-cli
SQLite DB at `~/.agents/crow/crow.db` by **BM25/FTS5 keyword**.

#### 4.14.1 The mapping

| crow tool | pydantic-ai / harness counterpart | Verdict |
|---|---|---|
| `read` | harness `FileSystem.read_file` (`file_system/_toolset.py:76`) — adds `expected_hash` CAS, `read_only_patterns`, `max_read_lines=2000` | **KEEP-AS-FALLBACK** |
| `write` | `FileSystem.write_file` (`:77`) — adds `expected_hash` optimistic concurrency | **KEEP-AS-FALLBACK** |
| `edit` | `FileSystem.edit_file` (`:78`) — **exact + hash-guarded**, where crow's is **fuzzy by design** | **KEEP-AS-FALLBACK** |
| `terminal` | harness `Shell.run_command`/`start_command`/`check_command`/`stop_command` (`shell/_toolset.py:39-45`) — **no PTY**, but adds background jobs and an opt-in persistent shell | **KEEP-AS-FALLBACK** |
| `web_fetch` | core `WebFetch` capability (`capabilities/web_fetch.py:17`), `web_fetch_tool()` (`common_tools/web_fetch.py:685`), native `WebFetchTool` | **REPLACE for pydantic-ai agents / KEEP-AS-FALLBACK for the chain** |
| `web_search` | `WebSearch` (`capabilities/web_search.py:19`), `tavily_search_tool()` (`common_tools/tavily.py:92`), `exa_search_tool()` (`:263`), native `WebSearchTool` — **but no SearXNG strategy exists in `pydantic_ai.common_tools`** | **KEEP-AS-FALLBACK** — SearXNG is the fleet's **keyless, always-local bottom tier** |
| `capture_webcam` | **NONE** — Pax's `computer_use` screenshots a **sandbox display**, not a camera | **KEEP** |
| `read_image_file` | message-side `BinaryContent` (`messages.py:793`), `FilePart` (`:4153`), `ImageUrl` (`:549`), `FileUnderstanding` — an *input* shape, not a tool | **KEEP-AS-FALLBACK** |
| `list_sessions` | no model-facing equivalent — `list_runs`/`list_snapshots` are store-level APIs, not tools | **KEEP** |
| `query_memory` / `query_session` | `ConversationSearch.search_conversation_history` (`conversation_search/_toolset.py:423`) — same BM25 family, **different corpus** | **KEEP** |
| **crow terminal adapter** (`terminal/adapters/crow.py`) | **none** — no attachable multi-session PTY anywhere in pydantic-ai, the harness, or Pax | **KEEP** |

#### 4.14.2 The decisive consideration: the usage is documentation, not code

`mcp__crow__*` appears in **7 lines of `mahavishnu/CLAUDE.md`** (`:550`,
`:560-563`, `:565`), plus 4 permission-allowlist entries. **Zero Python
source files in the entire fleet invoke `mcp__crow__*`.** No agent `.md`,
command file, script, or skill references crow's tools.

So if crow went away, what breaks is **documentation debt, not a runtime
break**: the cross-harness alias contract (crow's tools are the portable
substitutes for Claude-Code-only built-ins, so artifacts written for
Goose/OpenHands/Aider would have no portable file tool), and the
**web-search chain's bottom tier** — Tavily (needs `TAVILY_API_KEY`) →
MiniMax MCP (always-on) → crow's SearXNG (keyless, local). DuckDuckGo needs
an extra; Tavily needs a key; there is no SearXNG strategy. **No pydantic-ai
search backend is a drop-in.**

What does **not** break: the terminal adapter (pydantic-ai has no PTY
manager to migrate it *to*), the fleet's own `bodai-crow` server (fleet-owned
source, not a crow dependency), and the Bodai memory layer (untouched — crow's
corpus is crow-cli session transcripts in `~/.agents/crow/crow.db`, not the
Kit).

`★ Insight ─────────────────────────────────────`
The crow terminal adapter is already **a weaker duplicate of tmux**. It calls exactly one MCP method — `call_tool("terminal", {"command": ...})` — and synthesizes session ids locally with UUID4 plus a local output cache (`terminal/adapters/crow.py:113`, `:126`, `:162-165`); `columns`/`rows` are explicitly ignored (`:101-103`). Its own module docstring says the crow-mcp server *"does NOT yet expose the per-session `crow_terminal_open`/`exec`/`read`/`close` family this adapter was originally written against."* `crow_enabled` defaults `False`; the deployed `adapter_preference` is `tmux`. **tmux is the fleet's real PTY** — so this role was never crow's to lose.
`─────────────────────────────────────────────────`

#### 4.14.3 Defects found alongside the survey

1. `crow_mcp/terminal/main.py:39-41` — the `terminal` tool's docstring wrongly
   claims a fresh shell per call; the implementation keeps **one persistent
   PTY bash** (`clear_screen()` only clears the output buffer,
   `terminal/backend.py:201-204`). `docs/runbooks/CROW_MCP_SERVER.md:30` is
   correct; `mahavishnu/terminal/adapters/crow.py:1-11` inherits the error.
2. `docs/runbooks/BODAI_CROW_SERVER.md:44` draws a `pty.openpty()` path the
   shipped adapter never takes.
3. `mahavishnu/mcp/crow/settings.py:39` — `searxng_url` is **dead config**;
   the bundled server ships no `web_search` tool.
4. `mahavishnu/mcp/crow_server.py:71`, `:76` docstrings say port 8675; the
   constants at `:50-51` say 8693.
5. `crow_enabled=false` + `adapter_preference="crow"` **silently degrades to
   mock** (`terminal/adapters/__init__.py:158-160`) rather than erroring.
6. `docs/runbooks/CROW_MCP_SERVER.md:28-35` lists 6 tools; the installed
   build has 11.
7. `mahavishnu/mcp/tools/terminal_tools.py:353` describes crow as *"PTY via
   bodai-crow HTTP MCP bridge"* — the adapter is one-shot.

### 4.15 The ACP surface, head to head — the fleet's server is not ACP v1

The prior audit deferred pydantic-ai's ACP module (§4.8 of that document)
and **never examined the fleet's own ACP server at all** — it is not in that
document. This section examines it. A line-by-line
comparison against `pydantic_ai_harness.experimental.acp/` — verified
empirically against the fleet's own Pydantic models, not inferred from
reading — shows the fleet's `mahavishnu/acp/` is **not an ACP
implementation**. It is a self-consistent JSON-RPC server with ACP-flavoured
method names.

#### 4.15.1 The wire format fails at the first three messages

The ACP v1 spec sends `protocolVersion` as an **integer**, carries
`clientCapabilities` on `initialize`, `cwd` on `session/new`, and `prompt`
(not `content`) on `session/prompt`. Running the fleet's own request models
against those payloads:

```
initialize       REJECTED -> string_type: Input should be a valid string
                           + ('clientInfo',): Field required
                           + ('clientCapabilities',): Extra inputs are not permitted
session/new      REJECTED -> extra_forbidden: Extra inputs are not permitted
                           + ('mcpServers',): Extra inputs are not permitted
session/prompt   REJECTED -> missing: Field required
                           + ('content',): Field required
                           + ('prompt',): Extra inputs are not permitted
```

Four causes, all in `mahavishnu/acp/protocol.py`:

| Location | Defect |
|---|---|
| `protocol.py:100` | `protocolVersion: Annotated[str, ...]` — the spec requires an integer |
| `protocol.py:95-102` | `InitializeRequest` forbids extras, so a real client's `clientCapabilities` is rejected; it also models a request-side `agentCapabilities` (`:102`) the spec has no field for |
| `protocol.py:135-142` | `SessionNewRequest` has **no fields**, so a real client's `cwd` / `mcpServers` are rejected as extras |
| `protocol.py:186-192` | `SessionPromptRequest` expects `content`; the spec field is `prompt` |

The `initialize` **response** omits the spec-required `agentInfo` and
`authMethods` (`server.py:441-450`), and `docs/acp/USAGE.md:35` teaches the
operator the same non-spec shape (`"protocolVersion":"0.0.1"`, no
`clientCapabilities`).

**Net:** `mahavishnu acp serve` cannot be driven by Zed, Toad, Gemini CLI or
`claude-agent-acp`. It fails at `initialize` with `-32602`. No real client has
ever driven it — the fleet's own v1.5.7 Toad smoke is still open after 64+
days (`docs/followups/2026-07-27-acp-v15-followups.md:140-152`).

#### 4.15.2 Cancel is unreachable, by two independent mechanisms

- **`session.task` is never assigned.** `ACPSession` declares it
  (`server.py:174-187`), it is read at `:546` and `:622`, and cancelled at
  `:629` — but nothing ever assigns it. `_handle_session_prompt` awaits
  `self._execute_fn(...)` inline (`server.py:557-580`) and never stores a
  task. So `_handle_session_cancel` always takes the
  `session.task is None` branch (`server.py:622-626`) and returns an
  idempotent ack, **cancelling nothing**.
- **The dispatcher is structurally single-threaded.** The serve loop awaits
  `self._handle_one_line(line, stdout)` (`server.py:296`), which awaits
  `_dispatch` (`:380`), which awaits `_handle_session_prompt` (`:423`),
  which awaits the whole `execute_fn` (`:580`). A `session/cancel` arriving
  mid-prompt is therefore **never even read from stdin**.

`CANCEL_GRACE_SECONDS = 5.0` (`server.py:109`) is stored but never read.

#### 4.15.3 The EventBridge synthesizer is built, tested, and unwired

`mahavishnu/acp/events.py:154-235` is a table-driven mapper:
`workflow.started/completed/failed` → `StatusUpdate`; `stage.completed` and
`crackerjack.gate_raised` → `AgentMessageChunk`; `tool_call.started/completed`
→ `ToolCallUpdate` (`events.py:187-222`); unknown topics fall through to a
JSON-text chunk so nothing is silently dropped (`events.py:224-232`).

**`server.py` never imports it, and never writes a notification to stdout.**
The only stdout writers are `_write_response` and `_write_error_response`
(`server.py:641-676`). The synthesizer is exported at
`mahavishnu/acp/__init__.py:40` and covered by
`tests/unit/acp/test_events.py` (312 lines) — a unit test of a function
nothing calls. This is exactly the "built but not wired" state that
`CLAUDE.md`'s Process Discipline section and `docs/decisions/wire-up-contract.md`
prohibit.

#### 4.15.4 pydantic-ai's harness ACP is built on the official SDK

`pydantic_ai_harness/experimental/acp/` — 10 modules, 2,139 lines. It imports
the official `agent-client-protocol` SDK (`_adapter.py:23-26`) and ends the
stdio server with `await acp.run_agent(adapter, use_unstable_protocol=True)`
(`_server.py:80`). **The SDK owns JSON-RPC framing, method routing and
error codes**, so the wire format *is* the spec's, by construction. It adds
streaming `session/update` (11 update subtypes, `_adapter.py:801-895`),
`session/request_permission` (`_adapter.py:985-1018`), client-backed `fs/*`
and `terminal/*` primitives (`_client_toolsets.py:106-127`, `:208-250`),
`session/load` persistence via a pluggable `SessionStore`
(`_store.py:34-67`), and rich tool presentation with inline diffs
(`_presentation.py:70-164`).

Two constraints on adoption:

- **`agent-client-protocol` is absent from the fleet venv.** The harness
  declares it as an extra (`METADATA:30-31`:
  `agent-client-protocol<0.12,>=0.11; extra == 'acp'`), but the fleet's
  dependency is `pydantic-ai-harness[ipython]>=0.71.0` (`pyproject.toml:159`)
  — **without** the `acp` extra. `import acp` fails today.
- **It is the sole remaining experimental capability upstream.** The harness
  `AGENTS.md` states verbatim: *"The experimental tier is retired; ACP is the
  sole remaining experimental capability."* The other ten `experimental/`
  sub-modules (`authoring`, `compaction`, `context`, `docs`,
  `dynamic_workflow`, `media`, `overflow`, `planning`, `step_persistence`,
  `subagents`) are each a *"Deprecated import location … This capability
  graduated out of `experimental`"* shim. The warning text
  (`experimental/_warn.py:36-42`) says the API *"may change or be removed in
  any release, without a deprecation period."*

#### 4.15.5 What each side is genuinely better at

| Capability | Fleet | pydantic-ai | Better |
|---|---|---|---|
| Wire-compatible with ACP v1 | ✗ verified rejected (§4.15.1) | ✓ official SDK | **pydantic-ai** |
| `session/load` | always `-32003` (`server.py:505-516`) | ✓ replays transcript | **pydantic-ai** |
| `session/update` streaming | ✗ never emitted | ✓ 11 subtypes | **pydantic-ai** |
| `session/request_permission` | ✗ not implemented | ✓ 4 options, session-scoped "always" | **pydantic-ai** |
| `fs/*`, `terminal/*` | ✗ not implemented | ✓ client-backed | **pydantic-ai** |
| `initialize` response | omits `agentInfo`/`authMethods` | ✓ full capability set | **pydantic-ai** |
| Rich tool presentation (kind/locations/diff) | ✗ `ToolCallUpdate` carries only title/content (`protocol.py:224-241`) | ✓ diffs via `acp.tool_diff_content` | **pydantic-ai** |
| Cancel | ✗ broken twice (§4.15.2) | ✓ `stop_reason='cancelled'` | **pydantic-ai** |
| `authenticate` | ✓ bearer, fail-closed, constant-time, env-popped, redacted (`auth.py:56-199`) | no-op (`_adapter.py:1051-1053`) | **Fleet** |
| Input hardening | ✓ `extra="forbid"` + length caps + 1 MB stdin cap + batch rejection (`server.py:97,143-168,361-368`) | SDK-level | **Fleet** |
| Concurrency limits | ✓ 16 sessions ⇒ `-32004` (`server.py:101,492-496`) | per-session lock; **no global cap** | **Fleet** |
| Observability | ✓ OTel `session_span` (`observability.py:125`), `acp.session_completed` | usage counters on `PromptResponse` | **Fleet** |
| Experimental risk | none (fleet-owned) | ✗ removable without deprecation | **Fleet** |
| Install cost | already installed | needs a new extra | **Fleet** |

The honest summary: **the fleet's ACP and pydantic-ai's ACP are the same layer
(agent side of editor↔agent) and are directly comparable. The fleet's is the
weaker of the two on every protocol axis, and the stronger of the two on
auth discipline, input hardening, concurrency caps and observability.** So
the answer is not "pick one" — it is *keep the fleet's discipline, adopt the
other one's wire*.

#### 4.15.6 Two things that are not ACP

The survey had to resolve two near-misses, because both invite the wrong
comparison:

- **`mahavishnu/bodai_hook_bridge.py` — KEEP.** `handle(event_name, *, harness, payload) -> int` over 19 harness events; `CanonicalEnvelope`
  (`:126`), `_normalize` (`:159`), `_publish` (`:190`), `_channel_for`
  (`:371`). It is a **one-way, harness→fleet lifecycle-event publication
  seam**. ACP is a **bidirectional client↔agent request/response protocol**
  with sessions, file primitives and permission round-trips. Different layer,
  different direction, different cardinality. It cannot serve an editor, and
  ACP cannot carry its events.
- **`channel_sessions` — KEEP, but rename.** `mahavishnu/mcp/tools/session_buddy_tools.py:260`
  / `:336`; event types `{channel_session_start, channel_session_end, channel_heartbeat}` (`:21-23`), scopes `{conversation, thread, day}`
  (`:24-25`), fields `channel_type`, `channel_id`, `sender_id`, `thread_id`,
  `workspace`, `platform`, `message_preview` (`:270-282`). It is an
  IRC/Slack/Discord-style *"who is talking in which channel"* tracker. There
  is no editor, no agent, no request/response, no permission. Zero overlap
  with ACP beyond the word "session" — a name collision, not a concept.

#### 4.15.7 Verdict

- **pydantic-ai's ACP module — DEFER, with a re-open trigger.** It is the
  only one of the two that is actually ACP v1 on the wire, and it is a
  *depend on, never build yourself* surface — but it is the sole remaining
  experimental capability upstream (removable without deprecation) and it
  needs an extra the fleet does not declare. Re-open the moment a real
  client (Zed/Toad) is configured; at that point prefer it over building
  anything.
- **The fleet's `mahavishnu/acp/` — NARROW: retire the wire layer, keep the
  discipline.** 4,236 lines (2,019 src + 2,217 tests) currently buy a server
  that (i) rejects the first three messages any real client sends, (ii) never
  streams, (iii) cannot cancel a prompt, and (iv) has an orphaned
  synthesizer. **Keep and port:** the bearer gate (`auth.py` — constant-time
  compare, env-pop, redaction, mode-0600 file), the error-code table
  (`errors.py`), the input-hardening discipline (1 MB stdin cap, batch
  rejection, `extra="forbid"` models, length caps), the 16-session cap, and
  the OTel session span. **Retire:** the bespoke JSON-RPC dispatcher and its
  non-spec wire models.
- **The EventBridge synthesizer is fleet-specific value that pydantic-ai
  cannot replicate.** Its mapping table renders *fleet orchestration* —
  Mahavishnu pools, Crackerjack gates, workflow stages — into a client's
  timeline; no pydantic-ai code path knows about a Crackerjack gate. Adopting
  pydantic-ai's module would lose the **capability**, not the code: the
  mapping must be re-homed as a pydantic-ai `tool_presenter`/event bridge,
  or (cleaner) as an EventBridge subscription the agent calls.

**§4.15 falsifies the premise of Phase P** as originally drafted. Phase P
assumed the fleet's server was a working ACP implementation whose three gaps
could be closed by borrowing pydantic-ai's. It is not; Phase P is rewritten
accordingly, and the decisive question becomes *should the fleet invest in
ACP at all*, not *which three gaps should it close*.

### 4.16 The lowercase `bodai` repository — no adoption surface at all

The question was scoped to *"the bodai core components"*, and the lowercase
`bodai` repository is the meta-project for the wider Bodai ecosystem. It
warrants a verdict so the scope is closed.

**It has no pydantic-ai surface.** The repo carries **16 Python source
files** (an earlier count of 16,909 was inflated by a `.crackerjack/uv/cache`
tree of wheel archives):

| File | Lines | Role |
|---|---|---|
| `bodai/cli.py` | 409 | Typer CLI (`[shell]` extra bundles `ipython` + `textual`) |
| `bodai/core/operations.py` | 677 | `EcosystemOperations` — start/stop components, `ProcessInfo`, `ComponentHealth`, `EcosystemHealth` |
| `bodai/core/config.py` | 117 | `load_ecosystem` / `load_portmap` / `load_storage_map` |
| `bodai/core/health.py` | 92 | `check_all` / `check_component` |
| `bodai/tui/dashboard.py` | 91 | Textual dashboard |
| `bodai/admin/shell.py` | 68 | IPython admin shell |
| `bodai/models/ecosystem.py` | 100 | `Component`, `Ecosystem` |
| `bodai/models/config.py` | 18 | config models |
| `bodai/workers/__init__.py` | 0 | empty |

Its dependencies are `oneiric>=0.19.0`, `typer`, `rich`, `textual`,
`ipython`, `pydantic>=2.0.0`, `pydantic-settings>=2.0.0`, `httpx`, `pyyaml` —
**no `pydantic-ai`, and no `pydantic_ai` import anywhere in the tree.**

**The one surface that could look like a candidate is not.** `bodai/admin/shell.py:11-64`
launches IPython with a pre-loaded namespace (the ecosystem, portmap, storage
map, health functions, every `Component` object) — that is a *human* console
for operating the ecosystem, not an LLM executing code. pydantic-ai's
`IPythonCodeMode` is the opposite: an agent driving an IPython kernel as a
tool. Nothing in the repo runs a model.

**Verdict: NO ADOPTION SURFACE.** The lowercase `bodai` repo is a process
manager, a health model and a TUI. Its dependency footprint stays as it is.
The Bodai *application* (the Kit) is not in these repositories, so its
assessment is out of scope for this document — and its own surfaces are
reached through the MCP servers surveyed above.

### 4.17 The nine pydantic-ai surfaces the earlier passes did not assess

A separate sweep read the installed 2.71.0 package for nine capability areas
neither the first audit nor §4.1-§4.16 examined: AG-UI, the `Skills`
capability, the `Thinking` capability, the toolset algebra, `Hooks`, the
compaction taxonomy, `ConversationStore`, the message model, and
`image_generation` / `TemplateStr`. Verdicts below; the adoptions they
produce become Phase K (adapter runtime: typed retry, hooks, client-side
toolset), Phase S (Session-Buddy's compactor and token-based trigger) and
Phase T (the adapter's zero-LLM trimming tier). §4.19 carries the
cross-component compaction verdict.

#### 4.17.1 Verdict table

| Surface | Verdict | One-line reason |
|---|---|---|
| **AG-UI** | REJECT | A web-UI per-token SSE streaming protocol; the fleet has no web UI, no browser client, and `ag-ui-protocol` is not installed. Structural overlap only — ~3 isomorphic event triples, zero wire overlap |
| **Skills capability** | WRAP (2 narrow adoptions) | Upstream has *no* skill signing and does not implement `allowed-tools`; adopting it wholesale downgrades the fleet's two strongest skill properties. Adopt `ArtifactScanner` and evaluate upstream's loader against `.agents/skills/` |
| **`Thinking`** | WRAP | 5 of 6 levels are already spelled identically. Upstream has **no** value meaning "send no effort field" — fleet `adaptive` maps to *not attaching the capability*, not to `Thinking(effort=True)` |
| **Toolset algebra** | REJECT as replacement; 1 narrow transplant | Upstream's toolsets are per-run composable objects; the fleet's profile is a **server-lifetime registration filter** — and the wiring-discipline contract is written against the word "registered" |
| **`Hooks`** | EVALUATE, scoped to the adapter | 34 in-agent lifecycle slots; the fleet's retry lives *below* the agent boundary in oneiric's `FallbackChain` and serves four engines, not one |
| **`ProcessHistory`** | ADOPT `SlidingWindowCompaction` (+ `ClearToolResults`); WRAP `ProcessHistory` | Upstream's `ProcessHistory` is a 19-line class in a 65-line module, with no mechanism of its own; the *taxonomy* around it contains a zero-LLM trimming tier the fleet has in no form |
| **`ConversationStore`** | REJECT; ADOPT the `conversation_id` semantic contract | Upstream's store is a *transcript*; the fleet's `conversations_v2` is a *memory/knowledge* table with embedding, tier, importance, progressive search and consolidation — a different corpus |
| **Message model** | REJECT | The fleet's flat role/content messages match its provider SDKs; the pydantic-ai adapter already delegates entirely to upstream and never touches `ModelMessage` |
| **`image_generation` / `TemplateStr`** | REJECT | No image-generation implementation and no prompt-template corpus to replace |

#### 4.17.2 The compaction taxonomy changes Phase S

The first audit did **not** map the fleet's `ConversationSummarizer` onto
upstream's `TieredCompaction`; its Phase B said to *"evaluate Pydantic's
`TieredCompaction` and provider-native compaction against it **before
adopting either**"* (§4.19.5). The evaluation now has an answer, and the
answer is that the fleet's summariser is the *only* tier it has — and it is
a **string-in/string-out heuristic**, not a one-LLM-call tier:
`ConversationSummarizer.summarize_conversation(content: str, strategy)`
(`session_buddy/memory_optimizer.py:316-329`) runs extractive
(`:72`), template-based (`:135`) and keyword-based (`:218`) strategies with
**no LLM call at all**. Upstream's
`TieredCompaction` runs the **zero-LLM tiers first**
(`pydantic_ai_harness/compaction/README.md:47`: *"Runs cheap passes first,
summarizes only if still over `target_tokens`"*). The fleet's summariser is
the *last* tier with **no cheap tier in front of it**, because the fleet has
no trimming mechanism at all: `max_messages` / `max_turns` / `token_budget` /
`max_context_tokens` return **zero hits** across session-buddy and mahavishnu.

`SlidingWindowCompaction`
(`pydantic_ai_harness/compaction/_sliding_window_compaction.py:42-82`) is a
capability the fleet does not have in any form: a zero-cost trimmer
(`max_messages`, `max_tokens`, `max_fraction`, `context_window` override)
that **preserves tool-call/tool-result pairs** — a constraint the fleet's
summariser does not even attempt, and one that any fleet-authored trimmer
would have to special-case, because the fleet's own message model cannot
represent tool calls at all (§4.17.4).

This **adds a tier in front of** Phase S conclusion; it does
not replace it.

#### 4.17.3 The fleet has a retry classifier that is never called

Oneiric's `FallbackChain.execute()`
(`oneiric/oneiric/adapters/llm/fallback.py:118-195`) catches **broad
`except Exception`** (`:156-157`) — the only classification is "not
cancelled". The consequence: **a 401 is retried three times with exponential
backoff** before the chain moves on. Backoff is `2**attempt` with **no
jitter** (`:160`), across four engines on one machine.

The fleet already owns the classifier and never wires it in:
`mahavishnu/core/resilience.py:477-578` `classify_error()` — substring
matching on `str(error).lower()` (`:479-578`) over `ErrorCategory`
TRANSIENT/PERMANENT/RESOURCE/PERMISSION/NETWORK/VALIDATION (`:393-402`).
Neither `cloud_worker.py` nor `fallback.py` ever calls it.

`mahavishnu/core/errors.py` carries ~50 `ErrorCode` members (`:42-185`) and
~43 subclasses, and **exactly one retryability flag in the entire file**:
`EvalEngineError.retryable: bool = False` (`:2262-2283`) — which is never set
`True` anywhere.

Upstream's `RetryOnModelErrors`
(`pydantic_ai/capabilities/retry_on_model_errors.py:72`) is the reference
design for the fix: a typed `TRANSIENT_MODEL_ERRORS` set (`:46-51` =
`ModelRateLimitError`, `ModelUnavailableError`, `ModelServerError`,
`ModelConnectionError`), `max_attempts`/`initial_delay`/`max_delay`, and
`_jitter()` (`:332`).

#### 4.17.4 The fleet has two divergent message models, and neither can pair a tool result to its call

Exactly one fleet class is named `Message`:
`mahavishnu/mcp/protocols/message_bus.py:60` — a pool-to-pool pub/sub
envelope, not a conversation message. The two actual LLM message types:

| | oneiric | session-buddy |
|---|---|---|
| Location | `oneiric/adapters/llm/llm_interface.py:46-52` | `session_buddy/llm/models.py:46-59` |
| Role | `MessageRole` StrEnum (`:38-43`) | plain `str` (`:50`) |
| Tool fields | `tool_calls: list[dict[str, Any]] \| None` (`:52`) | **none** |
| Tool *result* | no dedicated field — but `MessageRole.TOOL` (`:43`) makes one representable as a message with `role="tool"` | no dedicated field; `role` is an unconstrained `str` (`:50`), so a `role="tool"` turn *can* be smuggled through the OpenAI-compatible path |
| Tool *pairing* (`tool_call_id`) | **absent** | **absent** |

The two models fail differently, and the difference matters. session-buddy
constructs `LLMMessage` from role/content only
(`session_buddy/llm_providers.py:663`, `:718`), so **tool calls and tool
results are not representable** in Session-Buddy's message model.
oneiric can carry a tool *call* and a tool *result* — but **neither model
can pair a result to its call**, because `tool_call_id` appears in
neither.

**"Not representable at all" is slightly too strong, and the correction
matters.** session-buddy's `role` is an unconstrained `str`, and oneiric's
`OpenAICompatibleProvider` passes `task["messages"]` through verbatim
(`oneiric/adapters/llm/provider.py:222`) — so a `{"role": "tool", "content": "..."}` turn *would* reach the wire. What is genuinely
unrepresentable is a tool **call** (an assistant turn carrying a
`tool_calls` array with name, arguments and id) and a tool result
**correlated to** a specific call. And the smuggling is not portable: the
Anthropic converter drops every role that is not `user`/`assistant`
(`session_buddy/llm/providers/anthropic_provider.py:92-101`) and the
Gemini converter coerces unknown roles to `"user"`
(`gemini_provider.py:65-67`).

The **hard** structural bar is the public MCP surface:
`session_buddy_chat_with_llm(messages: list[dict[str, str]], ...)`
(`session_buddy/mcp/tools/intelligence/llm_tools.py:404-406`) types every
message value as a `str`, so a `tool_calls` array or a `tool_call_id`
cannot be *expressed* through the tool at all — only through the Python
API.

Three near-misses exist in the fleet, and none of them is a chat turn:
`CanonicalEnvelope` carries `tool_name`, `tool_input`, `tool_use_id` and
`tool_call_id` (`mahavishnu/bodai_hook_bridge.py:161`) but models a
**hook event**, not a conversation; `LearningEvidence.tool_calls: list[str]` (`mahavishnu/core/skill_governance.py:58`) records tool *names*
as run evidence; and Agno carries `role="tool"` turns in **its own**
message type (`mahavishnu/engines/agno_fallback_model.py:15-19`).

That pairing is the invariant upstream's compaction strategies exist to
preserve (`_shared.py:837-843`), which is why **none** of them port to a
native-model path (§4.19.1). It is also why the plan's tool-output phase
(Phase T) is unaffected: the adapter's `message_history=` is upstream
`ModelMessage`, not a fleet type.

Upstream's model (`pydantic_ai/messages.py`, 438 KB) is part-level with a
discriminated union: `ModelRequest`/`ModelResponse` (`:3781`, `:5721`) over
`ModelRequestPart`/`ModelResponsePart`, plus `TextPart` (`:3966`),
`ThinkingPart` (`:4015`), `CompactionPart` (`:4076`), `FilePart` (`:4153`),
`ToolCallPart` (`:4446`), `ToolReturnPart` (`:2730`), and the delta types
`TextPartDelta` (`:7521`), `ThinkingPartDelta` (`:7581`),
`ToolCallPartDelta` (`:7698`).

**Verdict on the model itself: REJECT.** Oneiric's and Session-Buddy's flat
`LLMMessage` is a deliberate, minimal chat-completions shape that matches
their provider SDKs. The pydantic-ai adapter already delegates entirely to
upstream — it never touches `ModelMessage`
(`pydantic_ai_adapter.py:679-684`, `:1016-1021`, `:1033` — no
`message_history=`). The one action worth taking is **fleet-internal**:
de-duplicate the two divergent dataclasses.

**One further finding, in the same family.** oneiric's adapters *can*
carry tools on the wire (`oneiric/adapters/llm/openai.py:259-260`,
`anthropic.py:251-252`) and parse tool calls back (`openai.py:264-280`),
and **12 models declare `supports_tools=True`** (`anthropic.py:390-474`,
`openai.py:475-562`) — but **no production caller outside the adapter
layer passes `tools=` or calls `function_call()`**; only tests do. The
sharpest form of it: the tool-capable adapter (`OpenAILLMAdapter`) is
**not the one on the fleet's path at all**.
`FallbackChain.from_settings` constructs `OpenAICompatibleProvider` per
config (`oneiric/adapters/llm/fallback.py:112-116`), and that provider
never sends `tools` and never reads `tool_calls` — it parses
`response.choices[0].message.content` and nothing else
(`oneiric/adapters/llm/provider.py:243-244`). A tool-call payload on that
path would be **silently discarded**, and the model would look like it
returned empty content. That is the "built but not wired" class the
repo's Process Discipline exists to
catch, and unlike the dataclass de-duplication it is a **oneiric-internal**
item with no cross-repo API decision attached. See §6.3's D10.

#### 4.17.5 `conversation_id` has two meanings under one name

Upstream defines `Conversation.conversation_id` as *"The identifier every run
in this conversation shares, and the key to store it under"*
(`pydantic_ai/conversation.py:90-91`). The fleet uses the same name for two
things:

1. **Session-Buddy session identity** (uuid7 hex) —
   `session_buddy/core/session_manager.py:223`, minted `:1278`, persisted
   `:1312`; used as the idempotency key with `repo_name` in
   `session_buddy/core/checkpoint/merge_primitive.py:141-142`; carried into
   `session_buddy/core/lifecycle/handoff_link.py:26`, `:31`. **It is not the
   `conversations_v2` row primary key** — that table's `id` is minted
   independently per stored conversation.
2. **OTel trace id** — `mahavishnu/ingesters/otel_ingester.py:761`
   (`conversation_id=trace_id`), `akosha/ingestion/otel_ingester.py:403`
   (`f"{system_id}:{span.get('spanId','')}"`), `oneiric/adapters/vector/duckdb_hot_store.py:701`.

**Verdict: REJECT `ConversationStore` as a replacement for `conversations_v2`
— and this does not reverse the prior audit.** The prior audit's §4.3
(now §4.23) recorded that
*"the `Conversation` / `ConversationStore` pair is a genuine gap-filler for
Session-Buddy's conversation store"*. That remains **true**: Session-Buddy
has no *transcript* store — it stores conversation blobs, one row per
conversation (`session_buddy/core/conversation_storage.py:217-219`) — and
`ConversationStore` is a transcript store.

The REJECT here is aimed at a **different object**. `conversations_v2` is a
*memory/knowledge* table: embedding, importance score, memory tier,
category, namespace, progressive search, consolidation. Upstream's store has
none of those affordances, and the two solve opposite problems — continuity
vs. recall. So:

- **`ConversationStore` as a replacement for `conversations_v2`: REJECT.**
- **`ConversationStore` as a new transcript surface beside it: the prior
  audit's gap-filler, still open.** If the fleet ever wants multi-turn agent
  continuity through its pydantic-ai adapter, a `ConversationStore` subclass
  over DuckDB is **a new surface**, not a replacement — and note that
  choosing the ACP `SessionStore` path instead would forfeit
  `revision`/`branch`/`fork`/`scope`, because the two protocols do not
  compose upstream either (§4.19.3).

**ADOPT the `conversation_id` semantic contract** alongside both: exactly one
id, one meaning — *"the key to store it under"* — and a different name for
the trace-id usage. That is a naming/ownership fix, not an upstream
dependency, and it is Phase V task 1.

#### 4.17.6 The `Thinking` mapping, and the one line that must be written down

Upstream's `Thinking` (`pydantic_ai/capabilities/thinking.py:12`) carries a
`ThinkingLevel = bool | ThinkingEffort` (`pydantic_ai/settings.py:20`), and
`ThinkingEffort` is
`Literal['minimal','low','medium','high','xhigh','max']` (`:17`). The fleet's
vocabulary is `adaptive|low|medium|high|xhigh|max`, enforced by
`oneiric/adapters/llm/config.py:27-29` `REASONING_EFFORT_LEVELS`.

| Level | Fleet | Upstream | Note |
|---|---|---|---|
| `low` `medium` `high` `xhigh` `max` | ✓ | ✓ | identical spelling and meaning |
| `minimal` | ✗ | ✓ | upstream-only |
| `adaptive` | ✓ | ✗ | fleet-only |
| *(no field)* | ✓ (`adaptive`) | ✓ (`thinking=None` → OMIT) | **semantically identical, differently expressed** |
| `True` (provider default) | ✗ | ✓ | upstream sends `'medium'` — **not** the fleet's `adaptive` |
| `False` (disable) | ✗ (forbidden) | ✓ | MiniMax-M3.1-Flash answers 400 on a disable request |

**Is `adaptive` expressible upstream? Only as absence, not as a value.**
`Thinking(effort=True)` does **not** mean "omit the field" —
`OPENAI_REASONING_EFFORT_MAP[True] == 'medium'`
(`pydantic_ai/profiles/openai.py:42`), so it sends
`reasoning_effort='medium'`. The fleet's `adaptive` maps to upstream's
`thinking` being **unset entirely**
(`pydantic_ai/models/openai/_chat_model.py:461-462` → OMIT). There is no
upstream value meaning "send no effort field" on the OpenAI-compatible path.

Adopting upstream's `Thinking` would therefore **add** a translation layer,
not remove one: the fleet's table is a per-resolved-model-id **operator
policy** read from YAML at chain-build time and passed as a per-provider dict
(`mahavishnu/workers/cloud_worker.py:174`); upstream's `Thinking` is a
single per-agent level applied to whichever model the run picked. It has no
per-model keying and cannot express "M3 → omit, M3.1-Flash → low" in one
agent. **Keep the fleet's table and its `adaptive` sentinel**
(`oneiric/adapters/llm/provider.py:227-232`, the only place `adaptive` is
special-cased in the fleet).

**The one line that must be written down somewhere durable:**

> fleet `adaptive` ≡ upstream `thinking` **unset (OMIT)** — *not*
> `Thinking(effort=True)`.

#### 4.17.7 The toolset algebra would break the wiring-discipline contract

The fleet has **no toolset abstraction**. Its model is a flat group-key →
registrar map resolved once at startup:
`mcp-common/mcp_common/tools/dispatch.py:269-281` `apply_tool_profile(...)`,
which selects group keys (`_select_profile_groups`, `:134-162`) and
**registers** them onto the FastMCP server (`:187-207`). Registered counts
change with the profile — minimal 58 / standard 119 / full 178 — asserted by
exact set equality in `tests/unit/test_wiring.py:27-47`.

Upstream's algebra (`pydantic_ai/toolsets/__init__.py:19-40` — 17 names)
is *per-run composable objects* with a wrapper base (`wrapper.py:14`
`WrapperToolset`), `CombinedToolset` (`combined.py:25`), `PreparedToolset`
(`prepared.py:15`), `RenamedToolset` (`renamed.py:13`), `PrefixedToolset`
(`prefixed.py:12`), `SetMetadataToolset` (`set_metadata.py:13`),
`DynamicToolset` (`_dynamic.py:19`), `ExternalToolset` (`external.py:15`).

**Per-run composition would violate the contract.** Four clauses of
`docs/decisions/mcp-backend-wiring-discipline.md` are written against the
word *"registered"*:

- §4 (`:66`, `:68`) — "For every MCP tool registration, a corresponding
  integration test … MUST exist" and "CI fails if a tool is registered without
  an integration test." Registration-time gating is precisely what scopes
  this trigger to the running profile; per-run composition registers all 178
  tools at every profile, so §4 fires for all 178 (the fleet carries ~22
  `*_e2e.py` files today).
- §2 (`:48`, `:51`) and §5 (`:77`) — the same reasoning: enumeration becomes
  profile-independent, so tools deliberately excluded from MINIMAL would still
  be called and would have to return non-empty.
- §1 (`:32-40`) and §3 (`:55-60`) are not affected, but
  `MAHAVISHNU_MANDATORY_GROUPS` (`mahavishnu/mcp/tools/profiles.py:330-363`)
  must be preserved or the `/health` aggregate regresses at MINIMAL.

**The line to hold: this objection is about *server-side registration*, not
client-side composition.** The prior audit's §4.4.1 says *"profile gating
survives unchanged"* for its Phase D, and this document's Phase G (deferred
tool loading) composes *client-side* over a still-gated server — so Phase G
and Phase D are **not** in conflict with this verdict.
What would violate the contract is moving the gate itself to run-time
composition, which composes all 178 tools at every profile. Every transplant
this document proposes (Phase G, Phase K task 3) is client-side for exactly
that reason.

**One narrow, safe transplant:** `PrefixedToolset` + `SetMetadataToolset` on
the **client side** of the pydantic-ai adapter.
`pydantic_ai_adapter.py:915-930` builds `MCPToolset(StdioTransport(...))` per
configured server and passes it straight to `Agent(toolsets=...)` (`:683`)
with no filtering, renaming, prefixing or metadata — so the fleet's
component-prefix convention
(`docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md:44-45`)
is unenforced on that surface. Wrapping it touches only the client side and
does not disturb the server's registration-time gate.

#### 4.17.8 The fleet's signing plane proves origin, not safety

`mahavishnu/skills_signer/` is the fleet's distinctive asset and upstream
has no counterpart: `SkillsSigner` (`sign.py:32`, Ed25519),
`verify_signature()` (`verify.py:35-95`), a pubkey manifest
(`manifest.py:43-168`), canonicalization (`canonicalize.py:46-74`), and a
20-field canonical schema with `signature`, `tool_refs`, `dependencies`,
`content_hash`, `allowed_tools` and `server_pubkey_id`
(`mcp-common/mcp_common/canonical_schemas/skill.py:122` — `server_pubkey_id`; `:27` — the class; `:60-126` — the field block).
Algorithm is ed25519 only (`skills_signer/manifest.py:39`); `key_id` is the
first 8 bytes of SHA-256 of the raw public key (`keys.py:90-104`); the private
key is PKCS8 PEM at `~/.mahavishnu/state/skills_signer/private_key.pem`
(`mahavishnu/mcp/signer_feed.py:146-156`), directory `0o700`, file `0o600`.

**But the fleet signs and nothing verifies.** `verify_signature()` exists and
its module docstring (`verify.py:1-17`) states it *"is the trust boundary"*
and that every client MUST call it before writing to `~/.claude/skills/` or
`~/.claude/agents/`, and "must NEVER silently fall back to 'unsigned but
trust me'". A fleet-wide grep finds **zero non-test callers** — only the
definition, the `__init__` re-export, and
`tests/test_skills_signer.py`. (The other production hits are an
unrelated adapter-registry `verify_signatures: false` at
`settings/mahavishnu.yaml:413`.) The Phase 2/6 installer does not
exist in any of the seven repos; the only materializer is
`.claude/hooks/bodai-agent-mirror.py` (14 KB, 7 Nov), which handles **agents
only** (`_stub_for_agent :158`, `_materialize :201`) and does not install
skills.

So the fleet has **attestation without enforcement**: signing answers "who
published this"; nothing answers "is this the thing that was published" at
the point of installation, because there is no installation step that checks.
The `signature` / `server_pubkey_id` / `content_hash` fields on
`SkillCanonicalSchema` are currently decorative on the consumer side.

Upstream's complement is `ArtifactScanner`
(`pydantic_ai_harness/artifact_scanning/_scanner.py:190`) — it
pattern-matches skill descriptions and bodies for `injection`, `exfiltration`,
`invisible_unicode` and `custom` threats, and a flagged skill is excluded
from the catalog with `SkippedSkill(reason='flagged')`
(`skills/_capability.py:556`, `:212-215`). **A signed skill can still carry a
malicious body.** The scanner is the exact complement to the fleet's signer.

Two further upstream properties the fleet lacks: `read_skill_file` (the model
can actually read a skill's bundled `references/`, guarded to stay inside the
skill's directory — `skills/_capability.py:216-221`; no `..`, no symlink
escape) — the fleet's 9 `migrating-*` skills ship `references/` directories
the model currently cannot reach; and the `${CLAUDE_SKILL_DIR}` /
`${SKILL_DIR}` / `$ARGUMENTS` placeholder contract
(`skills/_loader.py:102-106`).

**And `allowed-tools` is accepted but NOT implemented upstream.**
`skills/_loader.py:31-47` `_BEHAVIORAL_FRONTMATTER_FIELDS` includes
`allowed-tools` (and `agent`, `argument-hint`, `arguments`, `context`, `dependencies`, `disallowed-tools`, `effort`, `hooks`, `model`,
`paths`, `shell`, `tools`), and `_loader.py:125-126` says so in as many
words: *"Frontmatter fields such as `allowed-tools` whose behavior `Skills`
does not implement."* Each skill records them in `ignored_behavioral_fields`.
So the fleet's `allowed-tools` convention is **the fleet's to own** — see
§4.18.

### 4.18 The frontmatter gap — no plan covers it

A separate question: does any plan cover making the fleet's agent, skill,
doc, spec and plan **frontmatter** compatible with pydantic-ai? **No.** This
section records the gap.

#### 4.18.1 What exists today

| Surface | Frontmatter key sets observed | Count |
|---|---|---|
| `SKILL.md` (fleet-wide) | `{name, description}` (30 files); the repo-native skill shape `{category, description, id, last_reviewed, name, owner, …}` (28 files — 17 with `risk`, 2 also with `related_tools`); `{name, description, license, compatibility, metadata}` (2 files — both pydantic-ai's own vendored skills) | **60** total; 53 in mahavishnu (29 in `.claude/skills/`, 24 in `.agents/skills/`), 7 in siblings (crackerjack 2, session-buddy 2, oneiric 3); akosha and mcp-common have **0** each |
| `.claude/agents/*.md` | `allowed-tools:` (hyphen) in **0** files; `tools:` (bare) in **11** (`.claude/agents/mahavishnu-orchestrator.md:11` plus the ten reviewers and specialists promoted into the repo) | **58** agent files, **47 declare no tool restriction at all** |
| `mahavishnu/mcp/agents/*.md` | `tools:` (bare) in **3**, all at `:5` | 3 MCP-published agents |
| `.claude/commands/*.md`, `mahavishnu/commands/*.md` | — | **0 files: neither directory exists.** The command markdown that does exist is **plugin-provided** (111 `.md` under the plugins' `commands/` directories) or global (9 under `~/.claude/commands/`) — the fleet owns none of it |
| `mahavishnu/mcp/skills_catalog/*.md` | `name` / `description` / `allowed-tools` | 3 server-published skills |
| `.claude/hooks/*.py` | — | **13** python hooks |

Measured 2026-11-30. The two rows that moved most are the agent row and
the commands row: the agent estate has grown from 48 to 58 files — ten of
them promoted in from the plugin and the global scope — and the commands
row is not stale, it is **wrong**: the three `.claude/commands/` files it
names were consolidated away, and the directory no longer exists.

`allowed-tools` appears in **zero** `SKILL.md` files. The keys `scripts`,
`resources`, `references` and `bundled` appear **nowhere** in the fleet.

#### 4.18.2 Four defects

1. **Two spellings, three copies, no validator.** The same list exists as
   `allowed-tools` (hyphen) in Markdown frontmatter, `allowed_tools`
   (underscore) in the Python static catalog
   (`mahavishnu/mcp/tools/skill_tools.py:206` — where `allowed_tools` is bound; the dict keys are at `:93`, `:116`, `:140`) and in the
   canonical schema
   (`mcp-common/mcp_common/canonical_schemas/skill.py:114`). It is
   duplicated per repo — `crackerjack/mcp/tools/skill_registry.py:98,117,136,160`,
   `session_buddy/mcp/tools/skill_tools.py:98,121,144,179`,
   `akosha/mcp/tools/skill_tools.py:85,105,123`,
   `mcp-common/mcp_common/skills_tools.py:134`. **No validator reads it:**
   `scripts/agent_metadata_audit.py` (382 lines) and
   `scripts/tool_frontmatter_validator.py` (829 lines) both return
   **zero hits** for "allowed". The closest is
   `mahavishnu/core/skill_mcp_validator.py:176-195` `validate_agent_file()`,
   which checks description length ≤ 300 (`:188-190`) and MCP-ref liveness
   (`:171-173`, `:194`) and never reads `allowed-tools`/`tools`.
2. **Stale entries.** `mcp__crackerjack__smart_error_analysis` does not
   exist — the live names are `mcp__crackerjack__crackerjack_suggest_patterns`
   and `mcp__crackerjack__crackerjack_get_comprehensive_status`.
   `mcp__session-buddy__code_search_symbols` does not exist — the live name is
   `mcp__session-buddy__session_buddy_code_search_symbols`. A stale
   allowlist entry is a *permission that silently does not apply*.
3. **The folded-YAML blocker applies only to non-YAML parsers.** 56 of 58
   `.claude/agents/` descriptions use `description: >-` (YAML folded-block
   syntax); the three MCP-published agents
   (`mahavishnu/mcp/agents/`) use none. **The folded form is valid YAML** —
   `yaml.safe_load` parses it and returns the joined string — so any
   frontmatter reader that hands the block to a YAML library is unaffected.
   The only consumer that trips on it is Pax's disk-Markdown parser, which
   implements its own scanner and does not use one (§4.4.2). Upstream's
   `Agent.from_file()` is **not** a Markdown frontmatter parser at all — it
   reads YAML or JSON specs — so it does not fix this either, and is not
   blocked by it. **So the folded form is a portability wart, not a
   correctness bug**, and the reason to remove it is that it makes the
   catalogue depend on the reader using a YAML parser.
4. **The value vocabulary is unnormalised.** Observed values: `Read` (24),
   `Bash` (4), `Bash(echo:*)` (4), `Write` (1), fully-qualified
   `mcp__<server>__<tool>`, wildcards (`mcp__session-buddy__tasks_*`,
   `mcp__akosha__tasks_*`), and `allowed-tools: []`. The separator is
   comma-space in a **flat scalar**, not a YAML list (except
   `.claude/agents/mahavishnu-orchestrator.md:11-16`, which uses the
   block-list form). The MCP-tool entries must match the
   component-prefix convention
   (`docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md`),
   and there is no check that they do.

#### 4.18.3 What upstream actually requires

`Agent.from_file()` reads a **YAML or JSON** spec with `model`,
`instructions`, `capabilities` and template strings — not Markdown
frontmatter. The `Skills` capability accepts `allowed-tools` in frontmatter
but explicitly **does not implement** it (§4.17.8). The `ArtifactScanner`
reads skill bodies, not frontmatter.

So "make the frontmatter pydantic-ai compatible" is not one thing. It is
three separable jobs, and only the third involves pydantic-ai at all:

| Job | pydantic-ai involvement | Verdict |
|---|---|---|
| **J1.** One spelling, one source of truth, one validator for the tool-restriction key | **None** — upstream does not implement `allowed-tools` at all | Fleet's to own. **Adopt** |
| **J2.** Frontmatter that a Markdown parser can read (fold the 46 folded-block descriptions, normalise the value vocabulary, detect stale MCP names) | **None** — but it is the precondition for any parser, Pax's or upstream's | Fleet's to own. **Adopt** |
| **J3.** An agent-spec format pydantic-ai can load directly (`Agent.from_file` YAML/JSON) | **Direct** — the only genuinely pydantic-ai-shaped job | **EVALUATE** — already covered by §4.4.2, but only as a *target format*, with no migration path and no decision on whether the fleet wants it |

#### 4.18.4 Verdict

**There is no plan today for J1 or J2.** §4.4.2 covers J3 as a candidate
destination and explicitly notes the folded-YAML blocker; nothing covers the
tool-restriction key's two spellings, its three duplicated copies, its
absent validator, or its stale entries. Phase R adds them.

This is a **fleet-internal** gap, and it is the one gap in this document that
does not depend on an upstream decision — it can be closed on its own merits.

### 4.19 Compaction across the core components — the taxonomy is message-list-shaped, and almost nothing in the fleet has a message list

This section answers the question *"would pydantic-ai's compaction features be
useful in Session-Buddy and the other core components?"* It also settles the
prior audit's highest-confidence adoption (§4.5: *"This is the highest-
confidence adoption in the whole assessment"*) and its Phase B, which this
document had left dangling.

#### 4.19.1 The upstream contract: one Protocol, one shape

Every compaction strategy in `pydantic_ai_harness/compaction/` (22 modules)
implements a single public Protocol — `CompactionStrategy`
(`_shared.py:836`):

```python
async def compact(
    self, messages: list[ModelMessage], ctx: RunContext[AgentDepsT]
) -> list[ModelMessage]: ...
```

The docstring (`_shared.py:837-843`) states the invariant every
implementation must honour: *"Implementations must preserve tool-call /
tool-return pairing."* All twelve components match that signature exactly
(`_clamp_oversized_messages.py:159`, `_clear_tool_results.py:130`,
`_deduplicate_file_reads.py:103`, `_sliding_window_compaction.py:141`,
`_summarizing_compaction.py:853`, `_relevance_compaction.py:342`,
`_tiered_compaction.py:254`, `_fallback_compaction.py:182`, plus
`ReportContextUsage` (`:121`), `WarnNearLimits` (`:250`),
`PruneToolResults` (`:78`), `CompactOnRequest` (`:217`)).

**There is no text-blob-shaped or dict-shaped entry point.** The three public
estimators are all message-list typed (`_shared.py:314`, `:329`, `:387`), and
the one text-level function — `estimate_text_tokens(text, tokenizer)`
(`_shared.py:298`) — is **private**: `from pydantic_ai_harness.compaction import estimate_text_tokens` raises `ImportError`.

The one genuinely type-agnostic public function is
`resolve_context_window(model: AbstractModel | str) -> int | None`
(`_context_window.py:45`). Its string path has **no runtime `pydantic_ai`
import** (`AbstractModel` is `TYPE_CHECKING`-only, `:18-19`); its only
runtime dependency is `genai_prices` (`:59`). Verified live:
`resolve_context_window('minimax:MiniMax-M4')` → `1000000`.

`compact_now(strategy, messages, *, model, ...)`
(`_manual.py:51-62`) is the standalone entry point — but it still takes a
message list and a model.

#### 4.19.2 Session-Buddy has no message list to compact

Session-Buddy's message type is `LLMMessage`
(`session_buddy/llm/models.py:47-58`): `role: str`, `content: str`,
`timestamp`, `metadata` — **no tool-call field, no tool-result field, no
parts**. And the history is never long-lived: every LLM call site constructs
one or two messages inline.

| Call site | Messages |
|---|---|
| `session_buddy/mcp/tools/intelligence/llm_tools.py:278-302` | 1 user message |
| `session_buddy/mcp/tools/intelligence/llm_tools.py:305-327` | caller-supplied, short |
| `session_buddy/rewriting/query_rewriter.py:509-524` | exactly 2 (system + user) |
| `session_buddy/memory/entity_extractor.py:361-368` | exactly 2 (system + user) |
| `session_buddy/llm_providers.py:683` | 1 |

**The provider boundary is oneiric's, not session-buddy's.** The three
session-buddy adapters this section used to cite —
`session_buddy/llm/providers/openai_provider.py:75-77`,
`anthropic_provider.py:84-100`, `gemini_provider.py:45-67` — are **dead
code**: nothing in production instantiates those classes (the only
non-test import is the re-export at `session_buddy/llm/__init__.py:19-22`),
and the swap to oneiric is in git history (`2e4e65f3`,
`merge: feature/phase4-oneiric-llm-swap -> main`). The live transport for
**both** session-buddy's `LLMManager` and mahavishnu's cloud worker is
oneiric's `OpenAICompatibleProvider`
(`oneiric/adapters/llm/provider.py:46`): its `execute` method
(`:200-248`) builds a request carrying
`model`, `messages`, `max_tokens`, `temperature` and optionally
`reasoning_effort`/`extra_headers` — **never a `tools` array** — and the
response is parsed as `response.choices[0].message.content` alone, never
`tool_calls`.

The consequence for compaction is unchanged, and now better grounded: the
fleet's own LLM path is a **plain text-completion path with no tool loop at
all**. `tool_calls` and `tools=` return **zero** hits across
`session_buddy/llm_providers.py` and `session_buddy/llm/`.

Note that this is **session-buddy's** limit, not the fleet's generally.
oneiric's `LLMMessage` *can* carry a tool call and a tool result
(`§4.17.4`), but neither native model can **pair** them, and pairing is
what upstream's strategies manipulate — see §6.3's D10 for the full
statement and the recorded trigger.

What Session-Buddy stores is a **text blob**:
`session_buddy/core/conversation_storage.py:175` captures
`conversation_text`, truncated at `conversation_storage_max_length`
(`:203-210`), and stored as one row (`:217-219`).

**The gap is real, and it is a different gap from upstream's.** Two facts
about the fleet's existing "compaction" surface:

1. `session_buddy/server_optimized.py:1138-1147` `_execute_auto_compact()` is
   a **stub**: the body is a comment plus
   `return "✅ Context automatically optimized via intelligent memory management"`. It compacts nothing, writes nothing, and reads nothing.
   The tool wrapper is `session_buddy/mcp/tools/session/session_tools.py:682-705`
   (calling the stub at `:695`, invoked from `:957`).
2. Its **trigger is a file-count and git-activity heuristic, not a token
   measurement**: `should_suggest_compact()`
   (`session_buddy/server_optimized.py:1101-1135`) counts *source files*
   (`_count_significant_files`), *git commits*, and *project type*; the
   thresholds live in `session_buddy/utils/quality/compaction.py:114-135`
   (`file_count > 50` → recommend compaction; `recent_commits >= 3`).

And the closest thing Session-Buddy has to a context assembler is
`session_buddy/context/optimizer.py:186-253` `optimize_context_for_task()`,
which assembles a **single text blob** (project context + patterns + task
guidance) and truncates it, against a hardcoded
`max_tokens=180000` (`session_buddy/context/optimizer.py:17-20`) and a
`len(text)//4` token estimate (`:72-82`).

**Verdict: WRAP — the algorithms are portable, the machinery is not.**
Upstream's message-list strategies have no input here. But the *taxonomy* is
exactly the right shape for the gap that does exist, and two pieces port
cleanly:

- **`resolve_context_window(model_id)`** (`_context_window.py:45`) — turns
  Session-Buddy's hardcoded `180000` into a per-model number drawn from the
  real context window, which is the exact mechanism upstream uses to replace
  "an absolute budget" with "a fraction of the real window". Its runtime
  dependency is `genai_prices`, not pydantic-ai.
- **`estimate_text_tokens`'s pricing behaviour** (`_shared.py:250-295`) — a
  *dense-surcharge* correction for non-ASCII, base64-like runs and compact
  JSON, which `len(text)//4` under-counts on exactly the content
  Session-Buddy stores (JSON reflections, code, embeddings). The function is
  private, so this is a port of the algorithm, not a dependency.

#### 4.19.3 The rest of the core components

| Component | Verdict | Reason | Insertion point |
|---|---|---|---|
| **mahavishnu's pydantic-ai adapter** | **ADOPT as capability configuration** | The only place in the fleet running a real pydantic-ai `Agent`. Upstream compaction is a `capabilities=[...]` argument, not an invasive change | `pydantic_ai_adapter.py:679` and `:1016` — `Agent(..., capabilities=[TieredCompaction(tiers=[...])])`; `message_history` would be plumbed at `:750` / `:1029` |
| **akosha** | **REJECT** | It makes **no LLM calls at all** — a grep for `openai\|anthropic\|llm\|LLM` across `akosha/akosha/**.py` matches only inside `allowlist`/`fullmatch`. No context window, no message list | none exists |
| **crackerjack** | **REJECT** | Its only LLM path is a **single-message** call — `crackerjack/adapters/ai/unified.py:111` `"messages": [{"role": "user", "content": prompt}]` | none exists |
| **mcp-common** | **REJECT** | Holds no message list and makes no LLM calls; its `anthropic`/`openai` references are auth-provider modules only (`mcp_common/auth/providers/anthropic.py`) | none exists |
| **oneiric** | **REJECT** upstream; **WRAP** one helper | It *has* the fleet's only tool-capable message model (`llm_interface.py:47-52`) and knows each model's `context_length` (`:96`) — but **never acts on it**: a grep for `truncate\|compact\|overflow\|too long` across `oneiric/adapters/llm/*.py` returns zero hits. Adopting upstream would mean fabricating pydantic-ai parts and adding a `pydantic-ai` dependency to a repo that deliberately has none | `oneiric/adapters/llm/llm_interface.py:377-385` (`_count_tokens`) is where a token-budget check against `llm_interface.py:96`'s `context_length` would go |

**The dependency reality is decisive:** `pydantic_ai` and
`pydantic_ai_harness` are installed in **mahavishnu's venv only**. The
session-buddy, akosha, crackerjack, oneiric and mcp-common venvs have
neither. In mahavishnu's own `pyproject.toml`, `pydantic-ai-harness[ipython]>=0.71.0`
is a **core** dependency (`:159`) while `pydantic-ai-slim` sits in the
optional `ai` group (`:341-344`). **No other fleet repo's `pyproject.toml`
mentions `pydantic-ai` at all.**

#### 4.19.4 Provider-native compaction is unavailable on the fleet's path

- **`CompactionPart`** (`pydantic_ai/messages.py:4076-4134`): Anthropic puts
  readable text in `content`; OpenAI puts an encrypted blob in
  `provider_details` with `content is None`. A summary written by an
  app-level capability (e.g. `SummarizingCompaction`) lives in a
  `ModelRequest` with no `provider_name`/`id`/`provider_details` — and
  validation (`messages.py:4614`, `:4631-4636`) rejects a `CompactionPart`
  in a request that claims a provider produced it.
- **Anthropic-native**: the `compact-2026-09-04` beta
  (`pydantic_ai/models/anthropic/_compaction.py:16`), with its own
  summarization prompt (`:19-38`).
- **OpenAI-native**: `OpenAICompaction`
  (`pydantic_ai/models/openai/_compaction.py:22`), in two modes —
  stateful server-side `context_management` on `/responses` (`:137-154`) and
  stateless `POST /responses/compact` (`:165-201`).
  **Chat Completions does not support it**:
  `pydantic_ai/models/openai/_chat_model.py:1092-1093` — *"Provider-produced
  compaction parts are not sent back to the Chat Completions API."*
- **The fleet's MiniMax path is Chat Completions.** `settings/models.yaml:36`
  sets `base_url: "https://api.minimax.io/v1"`, and oneiric's OpenAI adapter
  calls `client.chat.completions.create(**params)`
  (`oneiric/adapters/llm/openai.py:167`, `:306`) — never `/responses`, never
  `/responses/compact`. The fleet's Claude Code sessions go through
  MiniMax's Anthropic-compatible proxy (`https://api.minimax.io/anthropic`),
  which is not Anthropic's API either.

**Net: on the fleet's default path, every compaction capability must be
client-side.** That is an argument for the client-side taxonomy — and
against the provider-native path, which is unreachable here.

#### 4.19.5 What this does to Phase S

The prior audit's §4.19 called compaction *"the highest-confidence adoption
in the whole assessment"*, and its **Phase B** proposed wiring
`session_buddy/memory_optimizer.py`'s `ConversationSummarizer` into
`auto_compact`, *then evaluating* pydantic-ai's `TieredCompaction` and
provider-native compaction **before adopting either**.

**Phase B's own ordering was right, and this document does not overturn
it.** What it adds is that the evaluation now has an answer, and the answer
is narrower than the prior audit assumed:

| Phase S expectation | What this survey found |
|---|---|
| Wire `ConversationSummarizer` into `auto_compact` | Still correct — the stub at `server_optimized.py:1138-1147` is the hole. But note `ConversationSummarizer.summarize_conversation(content: str, strategy)` (`memory_optimizer.py:316-329`) is **string in / string out** with **no LLM call**; it is a heuristic summariser, not upstream's `SummarizingCompaction` |
| Evaluate pydantic-ai's `TieredCompaction` | Evaluated: **WRAP.** The taxonomy is message-list-shaped; Session-Buddy has no message list. Its *algorithms* port, its machinery does not |
| Evaluate provider-native compaction | Evaluated: **REJECT on this path.** Chat Completions cannot carry provider compaction parts; the Anthropic beta is Anthropic-only; MiniMax is neither |

**Phase S therefore stands, with one correction to its
trigger.** The prior audit described the fleet's summariser as mapping onto
`TieredCompaction`; the accurate statement is that the fleet has *no*
trimming tier at all (§4.17.2), so its summariser is the only tier and
therefore the expensive one. Adding `SlidingWindowCompaction` in the
pydantic-ai adapter (Phase T) puts a cheap tier in front of the *adapter's*
history — **which is not Session-Buddy's history**, and does not discharge
Phase B.

Phase B's trigger is also worth fixing on its own: a file-count heuristic is
not a context-pressure signal. `should_suggest_compact()`
(`server_optimized.py:1101-1135`) should become token-based.

### 4.20 What the coverage sweep found — the misses this document had

A coverage reviewer enumerated the installed public API by AST-parsing each
package's `__all__` and module-level public names, and compared it against
both plans. The result: the audit assessed the *headline* surfaces and did
genuinely new work, but it did not sweep the whole API. Fourteen of the 43
`pydantic_ai/capabilities/` modules and most of the 128
`pydantic_ai_harness` top-level names were never named. Most are
out-of-scope — 60 of the 69 unassessed `pydantic_ai/models/` names are
provider-specific model classes (Bedrock, Cerebras, Groq, Mistral, xAI…) for
a MiniMax-primary fleet, and most of the harness names are third-party SaaS
integrations (Exa, Notion, Posthog, Slack, Macroscope).

Three of the gaps are not cosmetic.

#### 4.20.1 The sharpest miss: the fleet already has a plan for this, and upstream solves it better

`docs/plans/2026-11-02-worker-tool-output-compaction.md` — *"Worker
tool-output compaction — RTK-style savings without a second gateway"* — was
the fleet plan for this problem: `status: draft`, `role: implementation`,
`last_reviewed: 2026-11-28` when this audit was written. It has six
requirements, and at the time **neither plan mentioned it** (grep: 0 hits
for the plan's filename, for `ToolOutputLimits`, for `OverflowingToolOutput`,
for `Spill`). D4 below now resolves it as superseded.

Upstream ships precisely that mechanism as `ToolOutputLimits`
(`pydantic_ai_harness/tool_output_limits/_capability.py:138`), with three
modes:

- **`Truncate`** — zero-LLM, lossy.
- **`Spill`** — zero-LLM, **lossless**: the full payload is persisted to a
  `WorkspaceOverflowStore` and the model is given a handle plus a preview,
  readable back through `read_tool_result` / `grep_tool_result`
  (`_capability.py:149`). The default band is `Spill(then=Truncate())`
  (`:120`), so a store failure degrades to truncation rather than losing the
  result.
- **`Summarize`** — one LLM call.

**Why this is the sharpest gap and not merely a duplicate.** The fleet plan's
REQ-COMP-02 says *"compaction changes only what the model reads, never what
the worker does"*, and §4.17.4 records that the fleet's own message model
**cannot represent tool calls or tool results at all** — so a fleet-authored
trimmer would have to special-case tool-call/tool-result pairs. Upstream's
`Spill` is lossless and has that pairing for free. REQ-COMP-06's *"no
gateway, no second failure-management stack, and no second envelope"* also
fits: `ToolOutputLimits` is a local capability, not a hop.

**Verdict: ADOPT — D4 option (a), resolved 2026-12-21.** Upstream's `Spill`
answers the fleet plan's hardest constraint better than a fleet-authored
filter could. The fleet plan's own Phase 1 is measurement-first ("nothing
ships until Phase 1 establishes how much of a worker's billed context is
tool output"), which is exactly what upstream's zero-LLM tier should be
measured against. **Phase T gains this as its tool-output half; the fleet
plan is superseded and not run in parallel.**

#### 4.20.2 The Decisions protocol — a better answer to the verdict-parsing problem than `ToolOutput`

`pydantic_ai/models/decision.py` (14 public names) is never mentioned in
either plan, despite the audit naming the fleet's free-text verdict parsing
as its most fragile hand-rolled code in three places:
`mahavishnu/core/merge_review_dispatcher.py` (988 lines, parsing
`<verdict>decision: pass|needs_adjustment|block</verdict>` out of prose),
`mahavishnu/core/verification.py:449` `_parse_refuter_response()`, and
`mahavishnu/core/eval/scorer.py`.

A decision model is sent a *state* plus named typed questions — yes/no
(`NoulQuestion`, answered with a probability), pick-one (`ChoiceQuestion`,
answered with a confidence and a full probability distribution), rubric
(`ScoreQuestion`) — and answers each in one piece, with route hand-off for
`UnfillableRoute` (→ `FallbackModel`) and low-confidence `UnsureRoute`.

**It works on MiniMax, which is what makes it interesting.** The decision
protocol rides on **tool calls**, not `response_format`:
`decision.py:915` and `:1027` build `ToolCallPart(route.name, args, …)`, and
`decision_model_profile` (`pydantic_ai/profiles/decision.py:47`) sets
`default_structured_output_mode='tool'` and `supports_tools=True`. That
sidesteps the whole MiniMax structured-output constraint §4.4.10 /
§4.4.11 documents — `NativeOutput` raises `UserError` on MiniMax because
MiniMax has no `response_format`, and the Decisions protocol never asks for
one.

**The catch the audit must record:** upstream ships decision backends only
for OpenAI's Decisions API (`models/openai_decisions.py:141`), Google Gemini
(`models/google_decisions.py:67`), SystemOne and TypeSafe. **There is no
MiniMax or generic OpenAI-compatible backend**, so the fleet would have to
write a `DecisionModel` subclass (the `decide()` method at `decision.py:685`).

**Verdict: ADOPT, and prefer it over `ToolOutput` for verdict surfaces.**
`ToolOutput` gives the model a typed envelope to *return*; the Decisions
protocol gives the model typed *questions* with probabilities, which is what
a verdict surface actually needs — and it is the only one of the two that
works on MiniMax's structured-output path. Phase I gains it.

#### 4.20.3 Four seams the audit foreclosed without recording they existed

| Seam | file:line | What it is | Why it matters here |
|---|---|---|---|
| **`ResolveModelId`** | `pydantic_ai/capabilities/resolve_model_id.py:20` | A sync/async callable resolving a model id to a `Model`, per request | The sanctioned seam for the fleet's 781-line `mahavishnu/core/model_routing.py`. Phase N says "keep the fleet's routing by handing pydantic-ai an already-resolved provider" — which forecloses the upstream hook **without the audit ever recording that it exists** |
| **`ReinjectSystemPrompt`** | `pydantic_ai/capabilities/reinject_system_prompt.py:22` | Re-injects the agent's `system_prompt` at the head of the first `ModelRequest` when a reconstructed history lacks it; `replace_existing=True` makes the server's prompt win over an untrusted history | The fleet reconstructs history from a **stored single-blob row** (`session_buddy/core/conversation_storage.py:175`) — exactly upstream's stated use case ("UI frontends, database persistence layers, conversation compaction pipelines"). The plan's grep for "system prompt" returns **0 hits**: the hole was never named |
| **`NativeOrLocalTool`** | `pydantic_ai/capabilities/native_or_local.py:26` | Pairs a provider-native tool with a local fallback; when the model supports the native one the local is removed, and vice versa | The fleet's search is Tavily MCP (local) while MiniMax/OpenAI have native web search. Upstream's pairing rule is exactly the mechanism that picks the better one |
| **`UseThreadExecutor`** | `pydantic_ai/capabilities/thread_executor.py:17` | Replaces the default ephemeral `anyio.to_thread` threads with a bounded `ThreadPoolExecutor` scoped to agent runs | Upstream names **thread accumulation in long-running servers** as the motivation. The fleet runs three long-lived MCP servers full of sync tool functions, and its own `mahavishnu/core/process_pool_executor.py` is a *process* pool, not a thread pool. The plan's grep for "ThreadPoolExecutor" returns **0 hits** |

**Verdict: EVALUATE each;** `ResolveModelId` and `ReinjectSystemPrompt` are
the two that close a hole the audit opened and never named. Phase K gains
them.

#### 4.20.4 Five more capability shapes, and one the plan missed entirely

| Capability | file:line | Verdict | Reason |
|---|---|---|---|
| **`ToolBudgets`** | `pydantic_ai_harness/tool_budgets/_capability.py:26` | EVALUATE | Caps how many times the model may call each tool in one run, and refuses an exact repeat. §4.4.3 records that the fleet's `BudgetSpec` caps tokens/turns/wallclock with **no request-count cap** — this is the per-tool analogue and the natural companion to `UsageLimits.tool_calls_limit` (Phase J task 6) |
| **`DetectLoops`** | `pydantic_ai_harness/detect_loops/_capability.py:250` | EVALUATE | Interrupts the agent repeating the same action with the same result 3×, before the budget is spent. Distinct from §4.17.3's finding: that one is about the *provider* retrying a 401, this is about the *agent loop* repeating itself. The fleet's autonomous paths have no such guard |
| **`RefineOutput`** | `pydantic_ai_harness/refine_output/_capability.py:35` | EVALUATE | An iterative output-refinement loop. The fleet has `mahavishnu_review_and_fix` and `mahavishnu_self_improvement_generate` — both hand-rolled refine loops the audit never compared |
| **`Advisor`** | `pydantic_ai_harness/advisor/_capability.py:80` | EVALUATE | An executor model consults a *separate* advisor model first. The audit assessed `TrajectoryJudge`, `ToolCallJudge` and `ApprovalReviewer` (§4.5) but not this fourth judge shape; the fleet's `merge_review_dispatcher.py` is a judge loop |
| **`PGTaskDurability`** | `pydantic_ai_harness/pgtask/_capability.py:34` | EVALUATE | Crash-resume with each finished model request and tool call saved as a Postgres step. §4.3.3 rejects durable state as "already settled" and names `StepPersistence` as the alternative — **without mentioning this one**. The fleet runs Postgres (session-buddy, akosha). Grep "pgtask" in the plan: **0 hits** |
| **`RaiseContentFilterError`** | `pydantic_ai/capabilities/content_filter.py:18` | ADOPT (small) | Raises `ContentFilterError` when a response has `finish_reason='content_filter'`, serialising the partial response into the error body. **§4.4.4's provider-error taxonomy of 14 errors does not include `ContentFilterError`**, and `mahavishnu/workers/cloud_worker.py` classifies provider errors by hand. MiniMax does content-filter. Phase K gains it |

#### 4.20.5 A correction to §4.5: the fleet does have a redaction surface

§4.5 called the guardrail family *"ADOPT-worthy — no fleet equivalent
found"*. That is **wrong for the redaction half**, and the sweep found it:

- `mahavishnu/core/secrets_scanner.py` — **617 lines** —
  `class SecretsScanner` (`:147`), `async def scan_directory()` (`:190`),
  and a `SECRET REDACTOR` section (`:461`) with `redact_code()` (`:476`),
  `redact_file()` (`:501`), and a placeholder format
  `[REDACTED:{SECRET_TYPE}]` (`:496`).
- `mahavishnu/core/secure_logging.py` — **541 lines**.

Upstream's counterparts are `redact_secrets` / `redact_personal_data`
(`pydantic_ai_harness/guardrails/detectors.py:346`, `:349`). So the mapping
exists, and §4.5 should have named the fleet side. The other guardrail
families in §4.5 (injection, PII beyond redaction, policy) still have no
fleet equivalent.

#### 4.20.6 A naming collision the plan never flagged

Upstream's "capability" means a composable unit of agent behaviour
(`AbstractCapability`, `Agent(capabilities=[...])`). The fleet's
`mahavishnu/core/capabilities.py` means the **orchestration capability
registry** — `CapabilityId`, `CapabilityKind`, `CostHint` — plus
`core/capabilities_loader.py`. Upstream's `CapabilityCreation` /
`RuntimeAuthoring` (`pydantic_ai_harness/capability_creation/_capability.py:43`)
extend the *upstream* sense. This document uses "capability" in the upstream
sense throughout §4.4, §4.5, §4.17 and §4.19 without noting that the fleet
already owns a different concept by the same name — and the fleet's own
`CapabilityRegistration` / `provides` machinery (`mahavishnu/core/capabilities.py`)
is what §4.8's engine verdicts are actually about.

**Verdict: a documentation hazard, not a design conflict.** The two senses
never meet in code — upstream's capabilities live inside an `Agent`, the
fleet's inside a workflow. But any future reader crossing §4.8 and §4.17
will collide on the word. Phase R's decision record is the natural place to
fix the vocabulary.

#### 4.20.7 The sweep's verdict table

| Group | Verdict | Note |
|---|---|---|
| `ToolOutputLimits` | **ADOPT** — replaces the fleet's own plan (D4 option (a), 2026-12-21) | §4.20.1. The sharpest miss |
| `models/decision.py` (Decisions protocol) | **ADOPT** — prefer it over `ToolOutput` for verdicts | §4.20.2. The only verdict mechanism that works on MiniMax's structured-output path |
| `ResolveModelId`, `ReinjectSystemPrompt`, `NativeOrLocalTool`, `UseThreadExecutor` | **EVALUATE** | §4.20.3 |
| `ToolBudgets`, `DetectLoops`, `RefineOutput`, `Advisor`, `PGTaskDurability` | **EVALUATE** | §4.20.4 |
| `RaiseContentFilterError` | **ADOPT** (small) | §4.20.4 — a gap in §4.4.4's taxonomy |
| `Citations`, `BatchModelRequests`, `XSearch`, `WindowsWorkspace` | REJECT | MiniMax has no citations endpoint; no batch API; no X integration; macOS fleet |
| `PrefixTools`, `PrepareTools`/`PrepareOutputTools`, `IncludeToolReturnSchemas`, `SetToolMetadata` | REJECT | Capability twins of toolsets already ruled on (§4.4.1, §4.17.7) |
| `models/concurrency.py` (`ConcurrencyLimitedModel`) | EVALUATE | The fleet has `mahavishnu/core/concurrency_gate.py` (98 lines) with a documented per-process limitation; never assessed |
| `models/mcp_sampling.py` | REJECT | Speculative for the fleet |
| `capabilities/abstract.py`, `capabilities/combined.py` internal helpers | REJECT | Internal mechanics |
| Harness `ModelRouter` | REJECT (with a note) | Upstream's chooses the model with *another LLM*; the fleet's `core/model_routing.py` is rule-based (category → model). Different mechanism — not a drop-in |
| `CapabilityCreation` / `RuntimeAuthoring` | DEFER | See §4.20.6's naming collision |
| Harness third-party SaaS integrations (Exa, Notion, Slack, Macroscope, Posthog…) | REJECT | Out of scope |

### 4.21 The agent catalogue — twelve consumers, and none of them executes

§6.3's D1 asks whether the fleet should run its own pydantic-ai agents. That
decision needs one fact first: **does anything in the fleet execute an agent
definition today?** The answer was checked across every fleet repo, and it
is unambiguous.

**Twelve distinct consumers read agent markdown. Zero of them execute an
agent.**

| Class | Count | What they do |
|---|---|---|
| **Catalogue** | 2 | `mahavishnu_list_agents` / `mahavishnu_get_agent` (delegated to the shared factory `mcp_common/agents_tools.py`) and `mahavishnu_dispatch_specialist` (`mahavishnu/mcp/tools/dispatch_specialist.py:241`) with `mahavishnu_list_specialists` (`mahavishnu/mcp/tools/dispatch_specialist.py:354`) — read the body, hash it, sign it, **return it** |
| **Mirror** | 1 | `.claude/hooks/bodai-agent-mirror.py` — writes a YAML-only stub to `~/.claude/agents/` for the Claude Code picker; never fetches a body, never runs anything |
| **Validate** | 3 | `mahavishnu/core/skill_mcp_validator.py:176,224`, `mahavishnu/cli/config_validator.py:605,653`, `scripts/agent_metadata_audit.py` |
| **List / metrics / version / search** | 4 | `scripts/auto_agent_metrics.py`, `scripts/agent_versioning.py`, `scripts/discover_agent.py`, `scripts/batch_version_init.py` — all over `~/.claude/agents/*.md` |
| **Packaging / manifest** | 2 | `scripts/package_remaining_agents.py` (+ `fix_plugin_manifests.py`, `verify_plugin_files.py`, `validate_plugin_schema.py`) |
| **Docstring only** | 1 | `mahavishnu/mcp/tools/pool_tools.py:1632` — no read at all |

The single strongest piece of evidence is that the **only** place fleet code
ever touches an agent *body* is the shared factory's `_build_unsigned_metadata`
(`mcp_common/agents_tools.py:151-192`), whose result becomes a `system_prompt`
string inside a metadata dict. The body is returned alongside it at
`mcp_common/agents_tools.py:342-346`. It is read, SHA-256'd,
ed25519-signed and returned. It is **never** handed to a model, a
subprocess, or an `Agent()` constructor. The only thing in the entire fleet
that ever *runs* an agent definition is the **Claude Code harness** reading
`~/.claude/agents/*.md`.

`mahavishnu_dispatch_specialist` is the sharpest case of a name that
promises more than the code does: its docstring is *"Return the matching
specialist agent's full definition"*, and its own module docstring says the
fleet's agents are *"discoverable via `list_agents` but no automated
workflow can select them"* (`dispatch_specialist.py:11-13`).

**The same pattern holds in every sibling repo** — akosha, session-buddy
and crackerjack all use the same `_STATIC_AGENTS` + `_body_loader` factory
pattern (3 published bodies each); oneiric synthesises **17** "specialists"
from its adapter tree (`oneiric/mcp/agents_tools.py:96-98`), with zero
markdown and zero LLM.

**What exists, counted:**

| Artifact | Count | Executed by |
|---|---|---|
| Claude Code subagents — project `.claude/agents/` | 48 | the Claude Code harness |
| Claude Code subagents — user-global `~/.claude/agents/` | 62 | the Claude Code harness |
| Server-published agent bodies (mahavishnu, akosha, session-buddy, crackerjack) | 12 (3 each) | fleet code returns them; the harness consumes them |
| Oneiric adapter-domain "specialists" | 17 synthetic | nothing |

**The verdict D1 needs: the runtime side is GREENFIELD, the catalogue side
is a MIGRATION.**

- **Runtime: greenfield.** "Load a spec file → build an `Agent` → run it →
  keep per-agent state" exists nowhere. `PydanticAIAdapter` has no
  catalogue, no spec file, no name-keyed identity (only a runtime UUID7 at
  `:664`), and no per-agent persistent state — `self._agents` is an
  in-memory dict keyed by that UUID and cleared at `:877`. Building "the
  fleet owns its own pydantic-ai agents" means writing the spec loader, the
  name-keyed registry, the per-agent state store, and the wiring into
  pools/workers. None of that exists.
- **Catalogue: a migration.** The fleet already has a federated, signed,
  five-server agent catalogue with a settled wire shape
  (`AgentCanonicalSchema`), a path-traversal allowlist, a body content
  hash, a signer feed, and a working installer
  (`~/.claude/skills/ecosystem-agent-loader`). An `AgentSpec` YAML could
  ride that as the metadata source — but it would still have to be
  translated into whatever the runtime consumes, and there is no runtime
  consumer yet.

**One cost the "just point at a different spec format" framing understates:
"agent" already means three different things in this codebase** — a Claude
Code subagent, a Claude Code picker entry, and an oneiric adapter-domain
specialist (which has no LLM at all). Any `AgentSpec` migration has to
disambiguate that first. Relatedly, `mahavishnu/agents/mahavishnu_agent.py`
is a module named "agent" whose `MahavishnuAgent` (`:146`) is a plain typed
tool façade over `MahavishnuApp` with four methods and **no LLM in it**.

### 4.22 The fleet's memory surface

> **Carried from the first audit** (`docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md`, folded in on 2026-11-29). The first audit is `status: complete` / `role: superseded`; this section is its content, kept here so the audit's own conclusions live with the surfaces they are about.

**Pydantic AI's memory is thinner than it looks, and thinner than advertised.**

- `pydantic_ai.messages.MessageHistory` **does not exist** — not in the current
  release, and not in any published tag from v0.0.1 to v2.76.0. The only
  `MessageHistory`-named symbol in pydantic-ai 2.x is
  `MessageHistoryMutatedWarning`, a `Warning`. `message_history` is a plain
  `list[ModelMessage]` parameter.
- There is no `pydantic_ai.memory` module. Agent memory lives in the separate
  `pydantic-ai-harness` distribution.
- The session analogue is `Conversation` / `ConversationStore` /
  `conversation_id`, and **core ships only `InMemoryConversationStore`**. The
  docs tell you to implement `ConversationStore` on your own database.
- The Harness `Memory` capability is a **namespaced Markdown notebook**
  (`MEMORY.md` plus focused files), with four model tools, compare-and-swap
  idempotent writes, and a bounded excerpt auto-injected each run as an
  explicitly *untrusted, agent-written* snapshot that "may contain stale or
  false claims". The namespace is a tenant partition and is **not** an
  authorisation mechanism. Stores: in-memory, file, SQLite, Postgres,
  Pixeltable.
- Search is **literal**: "Semantic ranking is not built in."
  `ConversationSearch` is **BM25**.
- Durable execution **does not store the transcript**. It journals model
  requests and wrapped function-tool calls and replays them; `StepPersistence`
  or a `ConversationStore` must be added on top.

What Pydantic's memory does **not** have: tiers, promotion or demotion, a
review gate on writes, a knowledge graph, cross-agent/cross-project sharing,
deletion propagation, or durable provenance.

### 4.23 What the fleet has instead — the memory verdict, corrected

> **Carried from the first audit** (`docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md`, folded in on 2026-11-29). The first audit is `status: complete` / `role: superseded`; this section is its content, kept here so the audit's own conclusions live with the surfaces they are about.

The earlier framing of this comparison understated the Bodai Kit. It is a full
memory lifecycle, not a flat store, and the lowercase `bodai` meta-repo is
blind to the app it fronts.

**Bodai Kit** (proprietary; facts from published vendor documentation, the
meta-repo, ADR 020 and the live public MCP contract — no decompilation):

| Capability | Detail |
|---|---|
| Storage | Bundled **PostgreSQL 16 + pgvector**, **384-dim**, local ONNX via fastembed — on a dedicated instance (`127.0.0.1:5441`), distinct from the fleet's other Postgres |
| Retrieval | **RRF-fused hybrid** — FTS `ts_rank_cd` + vector cosine, k=60 — then agent-side similarity filtering with bounded bonuses for exact words, titles and named entities; **plus graph-BFS subgraph recall**; plus importance×decay boosting from `access_count` and `search_hit_count`; plus an explicit lexical-miss probe (`ranking missed these`) |
| Lifecycle | **Nightly dream cycle**, 36 stages in four chapters (tidying, settling, dreaming, checking) |
| Decay | **Per-category half-life** — sessions 5d, decisions 90d, preferences 365d |
| Promotion | `deepen` recall→archival→core; promotion to **core requires operator clearance** |
| Demotion | **Never deletion** — `forget` preserves the row, content and embedding; `weight: less`/`again` evicts from core without leaving the store |
| Graph | kNN edge promotion at cosine ≥ 0.55; dedup on write at 0.92 |
| Corrections | Receipt chain — discover → propose → staged selection → **explicit Apply confirmation** → digest, with undo and `request_key` idempotency. "No automatic apply." |
| Destructive ops | `dry_run=true` on **every** one, dream cycle included; plus a Tier-3 ingest exclusion gate |
| Sharing | Signed, scoped, **expiring** cross-Kit grants; disagreement preserved rather than resolved |
| Validity | Real windows (`at`/`until`/`true_until`/`current`/`ended`), with explicit gap reporting |

**Session-Buddy** (v0.39.1) holds session evidence in **DuckDB** (`vss` + HNSW),
768-dim, with tiers `working`/`short_term`/`long_term`, a 7-day demotion, tiered
`progressive_search` with early stopping, entity/relationship graph traversal
via DuckPGQ, causal chains with time-decayed evidence, provenance lineage, and
179 MCP tools.

**Akosha** holds searchable embeddings in pgvector hot (0–7d) / warm (7–90d)
and S3 cold (90d+).

Three physically separate stores. Per **ADR 020**, direct cross-repository
database access is explicitly rejected; components integrate over MCP/HTTP,
shared contracts, the event spine, or Oneiric adapters.

**Verdict — memory: `bodai-is-stronger`.** Pydantic's memory is not a
migration candidate for any part of the fleet. Standing it up as the fleet
layer would collapse a governed multi-owner design — with a reviewable
promotion lifecycle, per-category decay, operator-cleared core promotion, and
a correction receipt chain — into a single writer with unilateral writes and no
review. That is a governance regression dressed as a simplification.

**The one legitimate use** is a per-agent scratch notebook for Pydantic-hosted
runs, which the fleet's stateless adapter currently lacks entirely. That is a
small, additive capability — not a substrate.

### 4.24 The code-mode operational contract, and three findings that bite

> **Carried from the first audit** (`docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md`, folded in on 2026-11-29). The first audit is `status: complete` / `role: superseded`; this section is its content, kept here so the audit's own conclusions live with the surfaces they are about.

The `run_code` tool takes `{code: str, restart?: bool}` and returns a
structured shape: the result alone, `{}`, `{'output': ...}`,
`{'output': ..., 'result': ...}`, or a list when images are displayed. Output
includes stdout, stderr and textual displays in encounter order, and is
**capped at 10 MiB per call** with the truncation amount reported.

Agent tools are injected into the kernel as **synchronous, keyword-only**
Python functions and execute **sequentially** — the kernel waits for each
result. Their signatures are listed in the `run_code` description.
Non-Python identifiers are adapted (`get-weather` → `get_weather()`), though
that conversion is documented only here. A selected tool that shadows a
builtin raises `UserError`.

Failure handling: an exception returns a **model retry** carrying the
traceback, consuming one of `max_retries` (default **3**); state produced
before the exception normally survives. `timeout` defaults to **60 s per
`run_code` call**, excluding time inside tool calls; on timeout the running
code receives `KeyboardInterrupt`, the model gets a retry, and state is
normally preserved. Code that ignores the interrupt for 5 s causes the
kernel to be **shut down**. A process crash (`os._exit()`) costs the kernel
and the next attempt restarts it. `restart: true` resets the namespace
deliberately. `max_tool_calls` defaults to **100** per `run_code`, and nested
calls also count against the run's `tool_calls_limit`.

Three findings that bear directly on this fleet:

1. **Python 3.14 has an upstream defect that can wedge the kernel.** CPython
   issue #148874: an interrupted print can hold the kernel's output stream.
   3.11–3.13 are unaffected; 3.15 fixes it; roughly **3% of interrupts in
   tight printing loops** trigger it on 3.14 — and it then kills the kernel
   and loses state. **This fleet targets Python 3.14.**
   `IPythonKernel` takes a `kernel_name`, so a pinned 3.13 interpreter is
   the mitigation; the default `python3` kernelspec is the risk.
2. **IPython Code Mode does not support durable execution.** A Temporal, DBOS
   or Prefect run fails with `UserError` *before* any code executes. Code Mode
   (Monty) does support it, with the REPL rebuilt by replaying recorded
   snippets. If a fleet agent must be resumable, that is the Monty path.
3. **The two modes differ in concurrency, not only in safety.** IPython's
   injected functions are synchronous and sequential; Monty's are **async and
   potentially concurrent** via `asyncio.gather`. A fleet whose tools are
   network-bound wants Monty's shape.

Two operational numbers worth internalising for any Pydantic-AI adoption:
retries multiply — the docs' own example is **18 wire requests per logical
call**, doubling with a fallback chain — and `cost_limit` is explicitly
**not** a billing guarantee. With a custom OpenAI-compatible endpoint, which
is exactly this fleet's MiniMax / llama.cpp shape, the cost is
`None` and the limit is **unenforceable**. *(2026-11-29: this sentence
listed "MiniMax / Bifrost / llama.cpp". The Bifrost gateway was retired on
2026-11-27; the fleet's OpenAI-compatible shape is MiniMax / llama.cpp, and
the native routing service that replaces the gateway is
OpenAI-compatible too.)*

### 4.25 Empirical comparison: the two cloned MCP Python REPLs

> **Carried from the first audit** (`docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md`, folded in on 2026-11-29). The first audit is `status: complete` / `role: superseded`; this section is its content, kept here so the audit's own conclusions live with the surfaces they are about.

Both candidates were cloned from GitHub and run locally, driven through a raw
JSON-RPC 2.0 stdio client.

| Behaviour | `hdresearch/mcp-python` v0.1.3 | `ConorForgie/ipython-mcp` v0.1.0 |
|---|---|---|
| State across calls | Yes | Yes |
| Bare expression result | Source-line `eval()` fallback | Correctly captured (`2 + 2` → `4`) |
| Assignment result | **Invisible** (`x = 42` → no output) | No output for assignment; next call inspects state |
| Side effect exactly once | **No** — `bump()` returned `2`; the actual list was `[1, 1]` | Yes, ordinary IPython cell execution |
| Exceptions | Traceback text, but no MCP `isError` bit | Proper MCP error with ANSI IPython traceback |
| Timeout | **None** — `sleep(8)` took 8.01 s | Working: 8 s sleep with `timeout_s=3` timed out in 3.38 s, returned partial stdout, and kernel state survived |
| Env selection | None — host `HOME`, cwd and uid visible | Per-session env selection, but default `env=None` is broken in a venv |
| Session lifecycle | `reset` only | `interrupt`, `reset`, `shutdown`, `list_sessions` all exposed and verified |
| Sandbox | None | None — full user privileges; kernel warns local TCP transport is unencrypted |
| MCP SDK resolution | `uv.lock` pins `mcp==1.1.2`; console-script launch works | `uv.lock` pins `mcp==2.3.0`, incompatible with its `FastMCP` import; overlay `mcp<2` (tested with 1.30.0) is required to start |

**`hdresearch/mcp-python` verdict: don't adopt.** The last-line `eval()`
executes side effects twice, assignments are invisible, there is no timeout,
and `list_variables` rejects an empty arguments object because `if not arguments` is true for `{}`. Its documented Claude Desktop command
`uv run mcp_python` also fails (`mcp_python` is not the installed console
script name); however **the actual `[project.scripts]` entry `mcp-python = mcp_python:main` works**. `src/mcp_python/__init__.py` defines a synchronous
`main()` wrapper that calls `asyncio.run(server.main())`. A live JSON-RPC
session through `uv run --project <dir> mcp-python` initialized correctly and
served all three tools. The earlier claim that the console-script entry point
was broken was an incorrect inference from an empty-stdin launch; a stdio
server given EOF exits, so that test proved nothing about the entry point.

An outbound HTTPS probe failed at TLS certificate validation in the
uv-managed interpreter, so this evaluation **does not establish whether
network egress succeeds**. The source provides no sandbox or network policy.

**`ConorForgie/ipython-mcp` verdict: best of the two, but not ready as-is.**
REPL behaviour is strong: state survives, bare expressions return values, a
3-second timeout returned partial output and preserved state, errors are
structured, and session reset/shutdown worked. Three deployment defects need
fixing before a fleet trial: pin `mcp<2`; resolve `sys.executable` without
following the venv symlink for the default environment; and use IPC or
CurveZMQ instead of the observed unencrypted local TCP kernel transport. It
must be started as a module (`python -m ipython_mcp.server`) because executing
the file path directly fails its relative imports. Sessions have no TTL or
maximum count.

**Decision implication for Pax:** IPython Code Mode remains strictly better
for a Pydantic agent because it injects the agent's own tools as Python
functions and returns structured values/images; these MCP servers know
nothing about the agent's toolset. `ipython-mcp` remains a real option if the
REPL must be callable from a non-Pydantic harness. That is now a harness-
strategy decision, not a Python execution feature-gap decision.

### 4.26 The extraction bottleneck — the number that reframes the whole question

> **Carried from the first audit** (`docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md`, folded in on 2026-11-29). The first audit is `status: complete` / `role: superseded`; this section is its content, kept here so the audit's own conclusions live with the surfaces they are about.

Kit's **capture** surface is very broad: 11+ live coding tools (Claude Code,
Codex, Cursor, VS Code, Gemini CLI, Qwen Code, Ollama Code, CodeWhale,
Antigravity, OpenCode, and more), chat exports, live IMAP mail, documents
(PDF/DOCX/PPTX/XLSX/EPUB/RTF/HTML), calendars, Obsidian, and a
`POST /ingest/session` endpoint that accepts any transcript, structured event
or custom record.

And yet the ArtifactMemoryLink layer holds **1 linked file and 0 linked
transcripts out of 323,416 artifacts**.

**The bottleneck is not capture. It is extraction and linkage.** The corpus
arrives and never becomes memory.

This is the sharpest answer to "where would Pydantic AI help here": it has
nothing to say about turning an un-extracted corpus into memories. The
highest-leverage work on the Bodai side is a **Bodai extraction and link
pipeline**, not a framework swap — and that work is unchanged by anything in
this document.

Two consequences worth acting on separately:

- Kit ships an **MCP client** (`mcp>=1.2.0` in its runtime requirements, with
  an `mcp_connections` route). It is a live but unused option for pulling
  Session-Buddy and Akosha content in as artifacts — which would feed the
  extraction pipeline a corpus it does not already have.
- ADR 020's designed promotion path — evidence → Session-Buddy capture →
  Akosha indexing → outcome validation → **reviewed** promotion → Kit durable
  continuity — remains **proposed, not implemented**, and the live state
  reflects it: 0 connected business systems, 0 linked Kits, and the designed
  contract's review gate never fires. The federation is designed; the
  federation is not built.

## 5. Requirements

Two ids are declared; the other eighteen are reserved, not minted.

`REQ-PYAI-010` and `REQ-PYAI-020` name the deliverables of Phase L and
Phase V. They are the only two that can be declared today: each phase's
deliverable is settled, and each lands in a repository other than this one,
so the declaration names that repository in `implementation_repo` and the
audit looks for the marker there.

**The numbering is one id per phase, in document order**, so nothing
renumbers: `REQ-PYAI-001` is Phase C, `REQ-PYAI-020` is Phase V, and a
phase that starts takes the number it was reserved.

**Why the other phases are not declared.** Two reasons, and they are
different. Several phases wait on an open decision in §6.3 — Phases D and E
on D13, J on D1 and D5, O on D9, P and Q on D2, R on D5, D6 and D7, S on
D10 — and an id whose title states a deliverable the decision has not chosen
describes a phase that does not exist yet. Phase C is superseded and Phase N
is not run (D3 = b), so neither needs an id. Phase T was freed by D4's
closure on 2026-12-21 (option (a)) but is sequenced behind J's
`message_history=` work, like Phase K, which is sequenced behind J and
inherits J's gate. The remaining six — F, G, H, I, M and U — land in this
repository, and the audit files an id implemented here as an orphan the
moment any id in this plan carries a marker, so those ids are minted with
the marker that implements them, in the same change, when their phase
starts.

**Minting is the operator's call, and it is not bookkeeping.**
`scripts/audit_requirements.py` reads the frontmatter `requirements:` key and
nothing else, so an id becomes traceable only once it is declared here and
stamped in code — `# req: REQ-...`, `# implements: REQ-...`, or
`@pytest.mark.req([...])`. The two ids above carry `implementation_repo`,
which is what lets the audit look for their markers in the sibling
repositories that own them; until those markers land they are reported
`unstamped`, which is the fleet's existing state for twenty-six other
declared requirements rather than a new gap. The only `REQ-` ids this
document *cites* belong to another plan — `REQ-COMP-02` and `REQ-COMP-06`,
from the now-superseded `docs/plans/2026-11-02-worker-tool-output-compaction.md`
— and D4 (resolved to option (a) on 2026-12-21) retires that plan in favour
of Phase T's `ToolOutputLimits`; adopting those ids here would be a
decision, not a lookup.

## 6. Phases

The phases below are the body of work: sequenced, ready, and authorised to
run. Each phase carries the Integration Contract it needs.

**Feature-tracking entries are created when a phase starts, not now.**
CLAUDE.md's Process Discipline requires a `{built, wired, adopted}` entry per
feature using `docs/feature-tracking/TEMPLATE.md`, and the
`feature-delivery-lifecycle` workflow's **Wiring** phase sits between Design
and Validate. No entry exists yet because no phase has started — but **a
phase that runs must land with its tracking entry and its Wiring phase**, or
the delivery is incomplete by the repo's own definition.

### 6.1 Phase status and ordering

**The first audit is folded into this document.** The first audit
(`docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md`) was merged here on
2026-11-29 and is `status: complete` / `role: superseded`. Its findings that
only it had are now §4.22–§4.26, its Phases C, D and E are now Phases C, D
and E here, and **the section numbers it is cited by now refer to this
document** — an earlier "the first audit's §4.9" reads as "§4.4.11" here.

Two of its phases are carried by *other* phases here, and this document
supersedes them. The first audit still lists them as live candidate phases;
they are not, and the record must say so on both sides:

| Prior audit phase | Carried by | Change |
|---|---|---|
| **Phase A** — gate the adapter and the emitter with `pydantic_ai_enabled`; raise coverage; decide `emit_pydanticai_node`'s liveness | **Phase J**, task 10 | Unchanged in substance; J also fixes the two live adapter bugs |
| **Phase B** — wire `ConversationSummarizer` into `auto_compact` | **Phase S** | **The destination changes.** The prior audit wrote the summary to `reflections_v2`; Phase S writes it to the stored conversation in `conversations_v2`, because `auto_compact` operates on the conversation text (`session_buddy/core/conversation_storage.py:175-219`). Phase S also corrects the trigger from a file-count heuristic to a token measurement (§4.19.5) |

The first audit's Phases C, D and E are carried here as Phases C, D and E:
C is the Pax decision, D the code-mode decision, E the durable execution
scope. Their letters are unchanged, because they were never superseded —
only relocated.

The phases are **not** independent, and this document does not leave the
ordering to the reader. Three rules govern the sequence:

1. **J is first.** The adapter cannot run, so nothing that depends on a real
   pydantic-ai run -- L (spans), T (compaction) -- can be demonstrated
   before it lands.
2. **L and T are sequenced after J**, not merely "after". L's
   demonstrable-by needs `gen_ai.request.model` on a span from a
   *successful* run; T needs `message_history=` (J task 7), because the
   adapter is stateless today.
3. **P is conditional on Q.** P repairs the dispatcher Q's likely outcome
   retires; the discipline assets P protects are kept either way.

| Phase | Status | Waits on |
|---|---|---|
| C | **superseded** | not run — the operator adopted Pax as the main harness without the pilot on 2026-12-11; see `docs/decisions/2026-12-11-pax-main-harness-adoption.md`. The gates it carried are now Phases A1 to A3 of `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md` |
| D | conditional | Phase G — deferred tool loading must prove insufficient first |
| E | ready | -- (the durable-execution scope decision) |
| F | ready | `pydantic-evals` installed in the `ai` group (a prerequisite, not a phase) |
| G | conditional | Phase D of the prior audit, and only if deferred tool loading proves insufficient |
| H | ready | -- |
| I | ready | -- |
| **J** | **first** | -- (prerequisite for L and T) |
| K | sequenced | J task 3 (a runnable model) |
| L | sequenced | J task 5 (the `Instrumentation` capability) |
| M | ready | -- |
| N | **not run** | D3 closed (b), 2026-12-21 — Agno is a legacy surface under the Pax-only focus; no pilot |
| O | ready | D9 — targets `terminal-pax`/Pax, not a parallel Claude worker |
| P | conditional | likely discarded if Q's outcome adopts pydantic-ai's wire |
| Q | ready | nothing external — but its outcome authorises the `acp` extra, which is why it gates P's successor |
| R | ready | **no upstream dependency** -- the fleet's to own |
| S | ready | cross-repo: session-buddy |
| T | sequenced | J task 7 (`message_history=`) |
| U | ready | -- |
| V | ready | -- |

### Phase C: Harness decision

> **Superseded by operator decision on 2026-12-11.** Phase C is not run and
> is not ready work: the operator adopted Pax as the main harness without
> the paired pilot. See
> `docs/decisions/2026-12-11-pax-main-harness-adoption.md`. The gates this
> phase carried are now Phases A1 to A3 of
> `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`. What
> follows is kept as the historical record of what the pilot would have
> been.

> **Carried from the first audit** (`docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md`, folded in on 2026-11-29). The phase keeps its letter: the first audit's Phases C, D and E were never superseded, only relocated.

**Goal:** decide whether **a measured candidate** becomes a primary harness
candidate. Two are measured here — Pax and Hermes Agent — and Claude Code and
Codex are incumbent comparison points only; this pilot assumes neither is
retained.

**Time box:** two days, **eight person-hours maximum**, plus one separate
45-minute session-import probe. Do not mass-convert assets during the pilot.

**Setup gates:** pin the Pax package/source version; use identical disposable
repo snapshots; no pushes, merges or production data. Use the XDG worktree
location created externally and launch Pax in it; do **not** use Pax's native
`--worktree` until its `.worktrees` path/cleanup behavior matches the fleet.
Set `/permissions auto` or stricter and record the policy. First run an
OpenAI-compatible model smoke test; use the same backend/model on both sides
if it works. If providers differ, label that as a confound, not a harness
result.

**The shipped configuration does not satisfy those gates as written.**
`pax config show` reports `permissions: "full"` and
`repo_context_walk_up_roots: ["~"]` — a **home-wide** read scope. Both must
be tightened for the pilot: `permissions` to `auto` or stricter, and the
walk-up roots pinned to the disposable worktree, so the pilot cannot read the
operator's home.

**The three arms, and how each is wired.** Pax is a uv tool on this machine
(`pax` 0.77.0); note that `/bin/pax` — the macOS archiver — shadows it on
`PATH`, so the harness must be invoked by its absolute path. Hermes Agent
(NousResearch/hermes-agent, MIT, v0.23.5) is installed and answers on
MiniMax using **only** the ambient `MINIMAX_API_KEY`: no config file, no
secret file, no `~/.hermes/.env`. Its provider config is
`providers: {api, key_env, default_model, api_mode}` — the native routing
service's shape — so it sits behind the routing gateway with no secret of its
own. `api_mode` must be set explicitly for MiniMax (the Hermes docs name
MiniMax as an endpoint where URL auto-detection fails; use `chat_completions`
for an OpenAI-compatible `/v1` endpoint). The one-shot flag is `hermes -z`
(long form `--oneshot`), **not** `-p`.

**Four paired task cases, twelve runs (Pax + current-harness reference +
Hermes Agent):**

1. **Instruction and agent routing:** invoke one named Mahavishnu agent with
   repo instructions; verify the role, description and declared tools actually
   reach the run. Include a folded `description: >-` agent, because 56 of the
   58 use that syntax, and test a disk subagent that declares tools.
2. **Single-repo code change:** make a bounded Mahavishnu configuration or
   model-routing regression fix in the disposable worktree; run its focused
   unit test and report the exact diff.
3. **MCP/profile integration:** perform a task requiring 3–5 calls across
   Mahavishnu and Session-Buddy/Akosha; verify the `standard` profile and use
   `full` only as a separate context-size probe. Check the actual `tools/list`
   surface, not an assumed tool catalog.
4. **Quality-gated delivery:** resolve a small existing Python failure under a
   specified pytest + Ruff/ty contract. Do not merge or push; verify the
   externally located worktree remained isolated.

Repeat the two most variable/high-risk paired tasks once (six more runs — one
per arm).
Capture a **separate 45-minute import probe**: import one Claude Code session
with a tool call, attachment and subagent result using `/resume claude`, then
ask a factual follow-up and compare fidelity. This tests lossy content import,
not shared live-session resumption. Optionally repeat with Codex if it matters
as a target.

**Metrics:** task requirements met; focused tests pass; independent diff
acceptance; wall-clock and time-to-first-useful-output; input/output/cached
tokens and provider-reported cost; top-level and *inner* tool calls separately
(Code Mode can package many inner calls in one `run_code`); retries/fallbacks;
approval/deny events; shell commands; recovery behavior; and setup/maintenance
hours. Record model/provider differences explicitly.

**Decision rule:** only consider **a candidate** primary if all required
safety, worktree-isolation and MCP-profile checks pass; at least 3/4 task
cases meet the same independent acceptance rubric with no MCP-task
regression; and **the candidate** shows a measurable benefit (suggested bar:
≥15% median cost or wall-clock improvement, or a required model/sandbox
capability) without >10% worsening of the other metric. The rule is
**candidate-agnostic**: it is applied to each measured arm on the same
rubric, and the candidate it selects is the one that satisfies it. This
small pilot is a practical go/no-go, not statistical proof. If agent routing,
hooks or worktree controls fail, keep the architecture harness-agnostic and
scope the candidate to tasks where its gains are real. A missing
Claude-specific feature is not itself failure; a missing *required operator
control* is.

**Integration Contract (proposed)**

- **Triggered from**: stock `pax` (Coder stack), `hermes -z` for the Hermes
  arm, and separately `pax --agent <module>:<factory>` for the imported
  fleet `Agent` path. **The `--agent` arm is not the same harness, and must
  not be read as one:** `-a MODULE:ATTR` "loads no plugins for this session
  and keeps the agent's model unless `-m` is given" (`pax --help`). On this
  machine `pax plugins list` reports *"No plugins"*, so the plugin half of
  that difference is currently empty — the difference that actually bites
  is the **model**: the imported agent keeps its own unless `-m` is given,
  while the stock arm takes the pilot's model. So the two Pax arms must be
  run with the **same model passed explicitly**, or the pilot measures the
  model rather than the harness — which is the confound this phase's own
  setup gate already names.
- **Returns to / updates**: the Pax SQLite session store; the fleet's own
  conversation and step records stay in Session-Buddy unless Phase B lands.
- **Demonstrable by**: the paired pilot matrix above, including the folded-YAML
  agent case, tool-routing check, MCP profile check, test-backed worktree task,
  and session-import fidelity probe; record all stated metrics.
- **Rollback signal**: any required operator boundary (approval, external
  worktree isolation, or MCP profile scoping) cannot be reproduced, Pax fails
  the predeclared task-success floor, or any file change escapes the disposable
  worktree.
- **Observability added**: the existing Logfire spans for the agent, plus a
  `harness` dimension on the run records.
- **Fulfils**: n/a — this phase is superseded by the 2026-12-11 decision; its replacement gates are in `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`.

### Phase D: Code mode for the tool surface

> **Carried from the first audit** (`docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md`, folded in on 2026-11-29). The phase keeps its letter: the first audit's Phases C, D and E were never superseded, only relocated.

**Goal:** decide whether the 178-tool surface is served better by code mode
than by `discover_tools` plus profile gating.

**Tasks:** stand up a `CodeMode` capability with the fleet's MCP tools
mounted as functions; measure context cost and tool-call count against the
current `discover_tools` path.

**Integration Contract (proposed)**

- **Triggered from**: the Pydantic AI agent's `run_code` tool, with
  `MCPToolset` mounted per the active `MAHAVISHNU_TOOL_PROFILE`.
- **Returns to / updates**: per-tool trace spans, so the code-mode call does
  not collapse tool visibility.
- **Demonstrable by**: a task that currently costs N tool-call round trips
  costing 1 `run_code` call, with the same N tools appearing as separate
  trace spans.
- **Rollback signal**: tool-call count or context tokens rising under code
  mode against the `discover_tools` baseline.
- **Observability added**: a `code_mode` span attribute carrying the number
  of tools called inside the script.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5), and the phase waits on D13

### Phase E: Consolidate the durable and state layer beneath the engines

> **Carried from the first audit** (`docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md`, folded in on 2026-11-29). The phase keeps its letter: the first audit's Phases C, D and E were never superseded, only relocated.

**Goal:** the adapters keep their control-plane surfaces; the *state* layer
underneath them stops being hand-rolled.

**Tasks:** inventory the homegrown state layer — `StateManager`
(`mahavishnu/core/task_router.py:219`, an in-memory dict plus a JSON file at
`data/workflow_state/workflows.json`), `SettleState` / `SettleAction` /
`_TRANSITIONS` (`mahavishnu/settle/state_machine.py:72`), `BudgetStateMachine`
(`mahavishnu/core/budget.py:292`), `WorkflowExecutionStore`
(`oneiric/runtime/durable.py:24`, a SQLite run/node store) and
`oneiric/runtime/checkpoints.py` — and decide per surface whether it stays or
moves under `PrefectDurability` / `TemporalDurability` / `DBOSDurability` plus
`StepPersistence`.

**Note before starting:** the durable engines **do not store the transcript**.
They journal model requests and the tool calls they wrap; `StepPersistence`
or a `ConversationStore` still has to be added on top. A migration that
assumes otherwise loses the conversation.

**Integration Contract (proposed)**

- **Triggered from**: `StateManager.create()`
  (`mahavishnu/core/task_router.py:283`), wired at
  `mahavishnu/core/bootstrap.py:642`; and the settle transition table
  (`mahavishnu/settle/state_machine.py:72`).
- **Returns to / updates**: today an in-memory dict plus
  `data/workflow_state/workflows.json`; after, the engine's own store —
  `StepPersistence`'s `SqliteStepStore` / `PostgresStepStore` for run records
  and the append-only step-event log, with continuable snapshots and a
  tool-effect ledger (`started`/`returned`/`raised`, `unknown_after_crash`).
- **Demonstrable by**: a run killed mid-flight and resumed from the engine's
  store, asserting the resumed run replays the recorded model request instead
  of issuing a second one.
- **Rollback signal**: `mahavishnu/core/monitoring.py:520` reporting workflow
  state absent or the state file no longer being written, while a
  `workflow.state` span count drops to zero.
- **Observability added**: an OTel span per journaled model request and per
  wrapped tool call, so the durability layer is visible rather than inferred.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5), and the phase waits on D13

**Risks specific to this phase:** the durable engines are *capabilities*, so
the durable container has to be written by the application; `agent.override( capabilities=...)` silently drops `PrefectDurability`; `durable=False` and
tool-placement changes invalidate in-flight flow caches; and result storage
must be shared across workers or a resumed run sees nothing.

### Phase F: Adopt pydantic-evals for the evaluation surface

> **Also in scope:** `pyproject.toml:179-198` declares four entry-point
> groups — `[project.entry-points."mahavishnu.eval.scorers"]` (→
> `ExactMatchScorer`, `ContainsScorer`), `"mahavishnu.eval.dataset_loaders"`
> (→ `JsonlDatasetLoader`), `"mahavishnu.eval.storage"` (→
> `SqliteEvalStorage`) and `"mahavishnu.eval.model_backends"` (→
> `MockModelBackend`). Phase F replaces the discovery that loads them, so
> two of these groups would name deleted classes and two would name classes
> nothing loads — dead configuration of exactly the kind the orphan rule
> targets. **Task: remove or repoint all four groups, and state how
> `SqliteEvalStorage` is obtained** (it is explicitly kept — §4.2.3 — so it
> needs a named path, not a dangling entry point).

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

**Exit criteria:** `python -c "import pydantic_evals"` succeeds in the `ai` group; `pytest tests/integration/ -k eval` passes; and the four `mahavishnu.eval.*` entry-point groups in `pyproject.toml` no longer name a deleted class.

**Integration Contract (proposed)**

- **Triggered from**: `EvalEngine.run_suite()`
  (`mahavishnu/core/eval/engine.py:248`), reached through the MCP tool
  `eval_run_suite` (`mahavishnu/mcp/tools/eval_tools.py:161`) and the CLI
  `mahavishnu eval run-suite` (`mahavishnu/cli/eval_cli.py`).
- **Returns to / updates**: the same `EvalRunResult` envelope
  (`engine.py:205`) and the same SQLite tables (`mahavishnu/core/eval/storage_backends/sqlite.py:35`),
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
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5)

### Phase G: Measure deferred tool loading against code mode

**Goal:** answer the 178-tool context question with the cheapest mechanism
first.

**Tasks:** stand up an agent with `DeferredLoadingToolset` over the
`MAHAVISHNU_TOOL_PROFILE`-gated MCP tools; measure prompt tokens and tool-call
count against the current `discover_tools` baseline **and** against a Code Mode
baseline; add `IncludeReturnSchemasToolset`; only if deferred loading is
insufficient, proceed to Phase D.

**Exit criteria:** the deferred-tool-loading measurement is recorded next to the code-mode baseline, and the decision — deferred loading or code mode — is written down rather than left implicit.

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
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5)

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

**Exit criteria:** `pytest tests/unit/ -k budget` passes, and the `SpendLimits` evaluation runs against the fleet's own per-1k-token pricing table (upstream's `cost_limit` cannot price MiniMax — §4.2.3).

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
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5)

### Phase I: Structured verdicts on the MiniMax path

**Goal:** stop parsing verdicts out of free text.

**Tasks:**

1. Change the review prompt's output contract from a
   `<verdict>...</verdict>` text block to `ToolOutput` with a typed verdict model,
   because `NativeOutput` raises `UserError` on MiniMax (first audit §4.12) and
   `ToolOutput` is the structured-output path that works there; keep the
   fail-loud behaviour for a malformed or missing verdict.

2. **Evaluate the Decisions protocol as the better mechanism**
   (`pydantic_ai/models/decision.py`, §4.20.2). It sends the model named
   typed questions — `NoulQuestion` (yes/no, answered with a probability),
   `ChoiceQuestion` (pick-one, answered with a confidence and a full
   probability distribution), `ScoreQuestion` (rubric) — and takes a route
   hand-off for `UnfillableRoute` (→ `FallbackModel`) and low-confidence
   `UnsureRoute`. It **works on MiniMax**, because it rides on tool calls
   (`decision.py:915`, `:1027` build `ToolCallPart(route.name, args, …)`) and
   `decision_model_profile` (`pydantic_ai/profiles/decision.py:47`) sets
   `default_structured_output_mode='tool'`, `supports_tools=True` — so it
   never asks for a `response_format` and never trips MiniMax's
   structured-output gap.

   The catch, which the fleet must record: upstream ships decision backends
   only for OpenAI's Decisions API (`models/openai_decisions.py:141`),
   Google Gemini (`models/google_decisions.py:67`), SystemOne and TypeSafe.
   **There is no MiniMax or generic OpenAI-compatible backend**, so adopting
   it means writing one `DecisionModel` subclass (the `decide()` method at
   `decision.py:685`).

**Why the Decisions protocol and not `ToolOutput`:** `ToolOutput` gives the
model a typed envelope to *return*; the Decisions protocol gives it typed
*questions with probabilities*, which is what a verdict surface actually
needs, and it is the only one of the two that works on MiniMax's path. Task
1 is the cheap version; task 2 is the better one.

**Exit criteria:** the merge-review verdict arrives as a typed object; a case in `tests/unit/core/test_merge_review_dispatcher.py` fails when the `<verdict>` text block is returned without the tool call.

**Integration Contract (proposed)**

- **Triggered from**: the review prompt construction in
  `mahavishnu/core/merge_review_dispatcher.py:175` (`build_review_prompt`).
- **Returns to / updates**: the parsed verdict consumed by
  `merge_to_main.parse_verdict`.
- **Demonstrable by**: a review run against MiniMax producing a typed verdict
  object rather than a regex match, asserted by a case in
  `tests/unit/core/test_merge_review_dispatcher.py` that fails when the
  `<verdict>` text block is returned without the tool call.
- **Rollback signal**: the merge gate blocking on a malformed verdict more
  often than before — the fail-loud path working, but the structured path not.
- **Observability added**: a span attribute carrying the verdict source
  (`tool_output` vs `text_fallback`).
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5)

### Phase J: Complete the pydantic-ai adapter — one file, one ordered task list

**Goal:** the fleet's pydantic-ai adapter is its only pydantic-ai caller, and
it is broken in four independent ways: it cannot run on the live emit-node
path, it raises `AttributeError` on every successful `execute_agent()`, it
silently drops four operator-facing knobs, and its on/off gate is wired to
the wrong thing. None of this depends on an adoption decision, so it lands
first.

**This phase absorbs what was previously two phases (J and K).** They were
near-duplicates — six of eight tasks in common — and they disagreed on a
material point: `model_settings=` cannot carry `base_url`, so the
"pass the knobs via `model_settings=`" instruction and the "use an
`OpenAICompatibleProvider`" instruction are *different changes*, and applying
both double-applies. The merged task list resolves it: **`model_settings=`
for `temperature` / `max_tokens` / `timeout`, and an
`OpenAICompatibleProvider('minimax', …)` for `base_url` and the provider
identity.**

**Tasks (ordered — later tasks depend on earlier ones):**

01. Fix the `AttributeError` at `pydantic_ai_adapter.py:773`
    (`getattr(result, "usage", {}).get("total_tokens")` on a `RunUsage`).
02. Correct the false `can_sync_state=True` claim at `:361` — there is no
    `RunContext` and no `deps_type`.
03. Give `emit_node_dispatch.py:306` a real `primary_model`, and construct the
    model with `OpenAICompatibleProvider('minimax', …)` so
    `gen_ai.provider.name` reads `minimax`.
04. Pass the four dropped knobs: `temperature`, `max_tokens` and `timeout`
    via `model_settings=`, `base_url` via the provider.
05. Add the `Instrumentation` **capability** on the adapter's two `Agent`
    constructions (`:679-684`, `:1016-1021`) — the capability form, not the
    `InstrumentedModel` wrapper, so it survives `agent.override(model=…)`.
    **Phase L depends on this**; L does not add it.
06. Add `usage_limits=UsageLimits(request_limit=..., tool_calls_limit=...)`.
07. Use `message_history=` for real chaining in place of the string
    concatenation at `:842`. This is also what makes Phase T's compaction tier
    meaningful — without a history there is nothing to compact.
08. Make the provider mapping explicit so a renamed MiniMax model cannot
    silently change its structured-output mode.
09. Delete or implement the dead `enable_streaming` field (`:207`).
10. **Fix the `pydantic_ai_enabled` gate.** The flag gates the demo CLI, not
    the adapter and the emitter — so a capability advertised as disabled is
    reachable in production and always fails (Phase J, which
    this document had dropped).
11. Add one test that exercises a real `Agent.run()` against a `TestModel`,
    so the bugs cannot recur unseen.
12. **Decide the entry point, or say plainly that there is none.** §4.4.8's
    fourth consequence: the adapter **is** registered as an engine
    (`mahavishnu/engines/__init__.py:114-119`) and **is** dispatchable
    through the DAG path (`emit_pydanticai_node`,
    `mahavishnu/engines/emit_node_dispatch.py:298`, reached from
    `mahavishnu/core/conductor.py:243`) — but **nothing selects it
    automatically**: `AdapterType.PYDANTIC_AI` is in no
    `DEFAULT_FALLBACK_CHAINS` entry
    (`mahavishnu/core/routing.py:138-166`), and the one path that does
    reach it builds the adapter with **no model**
    (`emit_node_dispatch.py:306`), so it fails at the first call. Separately,
    the adapter's per-agent API — `create_agent` (`:628`), `execute_agent`
    (`:704`), `chain_agents` (`:787`) — has **zero non-test callers**; the
    live entry is `execute()` (`:515`). Task 10's gate fix makes the path
    *safe*; tasks 1-2 and 3 make it *work*; neither makes it *selected*,
    and D1's "owning agents" reading would build on the per-agent API that
    nothing calls.
    **Task: pick one — add a routing entry, add an explicit engine
    selection, or record that the adapter stays a demo and a library
    reference — and write the answer down.** Do not ship a correct adapter
    that nothing routes to.

**Exit criteria:** `pytest tests/unit/adapters/ai/test_pydantic_ai_adapter.py` passes with a real `Agent.run()` case; a pydantic-ai node dispatch returns a non-failed envelope; `MAHAVISHNU_PYDANTIC_AI_ENABLED=0` makes the emit-node path unreachable; the entry-point decision is recorded (task 12); and `grep -rn "gen_ai\." mahavishnu/` is non-zero.

**Integration Contract (proposed)**

- **Triggered from**: `execute_agent()` (`pydantic_ai_adapter.py:708`) and
  `chain_agents()` (`:791`), reached through `emit_pydanticai_node`
  (`mahavishnu/engines/emit_node_dispatch.py:298`) and the demo path
  (`mahavishnu/cli/demo_cli.py:1491-1503`).
- **Returns to / updates**: the same `CapabilityEnvelope` and the same
  `NodeHandle`; the node envelope stops reporting `status="failed"` for the
  "No models configured" path (`:994-998`, `:561-575`); OTel gains
  `gen_ai.*` attributes on the LLM spans.
- **Demonstrable by**: `pytest tests/unit/adapters/ai/test_pydantic_ai_adapter.py`
  passing with at least one test that runs a real `Agent.run()` against a
  `TestModel`; a pydantic-ai node dispatch returning a non-failed envelope;
  a `usage.total_tokens` value present on the node's result rather than an
  `AttributeError`; `pydantic_ai_enabled=false` making the emit-node path
  unreachable; and an OTel span from a pydantic-ai run carrying
  `gen_ai.request.model` and `gen_ai.usage.input_tokens`.
- **Rollback signal**: `mahavishnu_list_capabilities` losing the
  `engine:pydantic-ai-agent` capability, or the adapter's node envelope
  turning `status="failed"` where it previously succeeded.
- **Observability added**: `gen_ai.*` semantic-convention attributes, which
  is the producer half for columns Akosha already parses
  (`akosha/observability/otlp_receiver.py:1943-1955`) and currently never
  receives.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5), and the phase waits on D1 and D5

### Phase K: The adapter's own runtime — typed retry, hooks, and the client-side toolset

**Goal:** with the adapter runnable (Phase J), three of its own behaviours
are still wrong. They are scoped to this one file, which is what makes them
safe: the fleet's *provider-level* retry lives below the agent boundary in
oneiric's `FallbackChain` and serves four engines, and must not be replaced.

**Tasks:**

1. **Replace the hand-rolled retry with `RetryOnModelErrors`.** The
   adapter's fallback loop (`pydantic_ai_adapter.py:1014-1074`) catches
   `except Exception` (`:1062`) and `continue`s to the next model — so it
   retries a **401 identically to a 503**. Adopt
   `pydantic_ai/capabilities/retry_on_model_errors.py:72` with its typed
   `TRANSIENT_MODEL_ERRORS` (`:46-51`) and `_jitter()` (`:332`).
2. **Wire the fleet's own classifier into oneiric's LLM path.**
   `oneiric/adapters/llm/fallback.py:156-157` catches broad
   `except Exception`, so a 401 is retried three times with exponential
   backoff before the chain moves on, and the backoff (`:160`) has **no
   jitter** across four engines on one machine. The fleet already owns
   `classify_error()` (`mahavishnu/core/resilience.py:477-578`) and never
   calls it from the LLM path. Upstream's typed taxonomy is the reference
   design for the fix; the fix belongs in oneiric, and it is a **cross-repo**
   change.
3. **Enforce the component-prefix convention on the adapter's client side.**
   `pydantic_ai_adapter.py:915-930` builds `MCPToolset(StdioTransport(...))`
   per configured server and passes it straight to `Agent(toolsets=...)`
   (`:683`) with no filtering, renaming, prefixing or metadata. Wrap it in
   `PrefixedToolset` + `SetMetadataToolset`
   (`pydantic_ai/toolsets/prefixed.py:12`, `set_metadata.py:13`) so the
   convention in
   `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md:44-45`
   is enforced on the fleet's own client-side view. **Client side only** —
   this must not touch the server's registration-time gate, which the
   wiring-discipline contract depends on (§4.17.7).
4. **Add the hooks that earn their keep.** `Hooks`
   (`pydantic_ai/capabilities/hooks.py:773`) gives 34 lifecycle slots.
   The four with a fleet counterpart: `prepare_model_request` (inject the
   per-model `reasoning_effort` policy into `ModelSettings`),
   `prepare_tools` (the component-prefix convention),
   `before_tool_execute` / `on_tool_execute_error` (route failures into the
   DLQ at `mahavishnu/core/dead_letter_queue.py:293` instead of swallowing
   them), and `on_event` (bridge run events into the pool broadcaster).
5. **Close the taxonomy gap.** `ContentFilterError` is missing from §4.4.4's
   provider-error taxonomy, and `mahavishnu/workers/cloud_worker.py`
   classifies provider errors by hand. Adopt
   `RaiseContentFilterError`
   (`pydantic_ai/capabilities/content_filter.py:18`), which raises when a
   response has `finish_reason='content_filter'` and serialises the partial
   response into the error body.
6. **Evaluate the four seams the audit foreclosed without recording**
   (§4.20.3): `ResolveModelId`
   (`pydantic_ai/capabilities/resolve_model_id.py:20`) — the sanctioned seam
   for the fleet's 781-line `core/model_routing.py`, which Phase N's
   "hand pydantic-ai an already-resolved provider" forecloses;
   `ReinjectSystemPrompt`
   (`capabilities/reinject_system_prompt.py:22`) — the fleet reconstructs
   history from a stored single-blob row
   (`session_buddy/core/conversation_storage.py:175`), which is upstream's
   stated use case; `NativeOrLocalTool`
   (`capabilities/native_or_local.py:26`) — the native-vs-local pairing rule
   the fleet's Tavily-MCP-plus-native-search mix needs; and
   `UseThreadExecutor` (`capabilities/thread_executor.py:17`) — bounded
   threads in long-running MCP servers.

**Non-goal for this phase:** replacing oneiric's `FallbackChain` with
upstream hooks. It sits below the agent boundary and serves the Agno,
Prefect, LlamaIndex and worker adapters too. Task 2 is a fix *inside*
oneiric, not a migration of it.

**Exit criteria:** a 401 from the provider is not retried (asserted in the adapter's test); a tool failure produces a `FailedTask` row in the DLQ; and the adapter's MCP tool names carry the component prefix.

**Integration Contract (proposed)**

- **Triggered from**: `mahavishnu/adapters/ai/pydantic_ai_adapter.py` — the
  `Agent(...)` construction (`:679-684`, `:1016-1021`), the fallback loop
  (`:1014-1074`), and the client-side toolset build (`:915-930`).
- **Returns to / updates**: the same adapter contract, plus oneiric's
  `FallbackChain` classification and the DLQ's intake.
- **Demonstrable by**: a 401 from the provider is **not** retried three
  times before the chain advances; a tool failure reaches the DLQ with a
  `FailedTask` record; and the adapter's MCP tool names carry the component
  prefix.
- **Rollback signal**: the adapter's success rate on the MiniMax path
  regresses, or a tool error that used to be swallowed now surfaces as an
  unhandled failure in a worker.
- **Observability added**: the DLQ's intake becomes countable for the
  pydantic-ai path, and per-reason retry counts become derivable from the
  typed taxonomy rather than from a string match.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5)

### Phase L: Land the `gen_ai.*` spans in Akosha's existing columns

**Goal:** Akosha already has six `gen_ai_*` columns and a
`has_gen_ai_attrs` flag; they are structurally always NULL. This is the one
place where the fleet has built the consumer half and not the producer half.

**This phase is telemetry-only.** The `Instrumentation` capability itself is
Phase J task 5; L owns what happens to the spans after they are produced.

**Tasks:** install a small `SpanProcessor` that copies `operation.cost` →
`gen_ai.usage.cost` on `chat` spans and stamps `task.class="agent_run"` plus
`outcome` on `invoke_agent` spans; **keep**
`use_aggregated_usage_attribute_names` at its default `True`; then open the
cross-repo Akosha change to project the six columns into `SpanHit` and
`_SELECT_COLS`, and add `has_gen_ai_attrs` as a filter on
`akosha_search_spans`.

**Why the Akosha read-path change is not optional:** the columns are
**write-only** today. `akosha/storage/span_query.py` — `SpanHit` (`:25-40`)
and `_SELECT_COLS` (`:49-53`) — projects no `gen_ai_*` column, so the
receiver stores them (`akosha/observability/otlp_receiver.py:1942-1959`) and
no query can read them back. Without this change the producer half is
unobservable.

**Exit criteria:** `SELECT has_gen_ai_attrs, count(*) FROM spans_substrate GROUP BY 1` shows a non-zero true count, and Akosha's `_dlq_rows` is empty.

**Integration Contract (proposed)**

- **Triggered from**: the pydantic-ai adapter, inside the Mahavishnu MCP
  server, which inherits the launcher's TracerProvider
  (`mcp_common/server/producer_telemetry.py:253`).
- **Returns to / updates**: `spans_substrate` in Akosha's DuckDB — the
  `gen_ai_provider_name`, `gen_ai_request_model`, `gen_ai_response_model`,
  `gen_ai_usage_input_tokens`, `gen_ai_usage_output_tokens`,
  `gen_ai_usage_cost` columns and the `has_gen_ai_attrs` boolean.
- **Demonstrable by**: `SELECT span_name, gen_ai_provider_name, gen_ai_request_model, gen_ai_usage_input_tokens, has_gen_ai_attrs FROM spans_substrate WHERE span_name LIKE 'chat %'` returns rows with
  `has_gen_ai_attrs = true` and `gen_ai_provider_name = 'minimax'`; and
  Akosha's `_dlq_rows` stays empty.
- **Rollback signal**: a non-zero count in Akosha's `_dlq_rows` attributable
  to the new spans, or the `gen_ai_*` columns remaining NULL after a
  confirmed agent run.
- **Observability added**: the `gen_ai.*` semantic-convention attributes,
  plus `gen_ai.usage.cost` and `task.class`/`outcome` so the existing
  `akosha_spans_summary` aggregation can see agent runs.
- **Fulfils**: `REQ-PYAI-010`.

**The `SpanProcessor` needs an installation point, and the provider is
owned by another repo.** A processor must be added to the provider's
processor list, and the only real `TracerProvider` installer is **mcp-common**
— `mcp_common/server/producer_telemetry.py:253`, called from
`mcp_common/server/launcher.py:272` *before* `build_server()` — so
mahavishnu's own `trace.set_tracer_provider` (`core/observability.py:327`)
is a no-op on the launchd path. A processor installed inside the adapter
cannot reach a provider mcp-common owns. **Name the installation site
explicitly**: either mcp-common gains a processor-registration hook, or the
cost bridge (`operation.cost` → `gen_ai.usage.cost`) moves to the consumer
side in Akosha's receiver, which is where the column is written anyway.

**Cross-repo flags:** the Akosha read-path change touches
`akosha/storage/span_query.py` and `akosha/mcp/tools/otel_span_tools.py`; the
mirrored DDL in `oneiric/adapters/vector/duckdb_hot_store.py:78-113` and
`akosha/tests/_support/spans_ddl.py:26-53` must move in step if the schema
changes, and **mcp-common** must change if the processor is installed on the
provider rather than bridged in Akosha.

### Phase M: Settle the durable-approval question with a Temporal pilot

**Goal:** Hatchet's approval-parking bridge has a near-identical upstream
replacement — but only from pydantic-ai **2.75.0**, and only for a wait the
installed 2.71.0 refuses outright. This pilot settles it for ~40 lines and a
version bump.

**Tasks:** bump `pydantic-ai-slim` to ≥ 2.75.0 and `pydantic-ai-harness` to
≥ 0.75.0 (the floor is already `>=2.55.0`, `pyproject.toml:344`); write a
Temporal workflow hosting a `TemporalDurability()` agent with a
`HandleDeferredToolCalls` handler whose `ask` returns `None` (the park); from
outside the workflow process, call
`resolve_external_event(client, token, {"approved": True})` — the exact
analogue of `hatchet_adapter_impl.py:329-332`'s `client.event.push(...)`.

**Exit criteria:** the pilot's recorded outcome is a written verdict — Temporal's external-event waiter works, or it does not — with the version gate (≥ 2.75.0) stated.

**Integration Contract (proposed)**

- **Triggered from**: a Temporal workflow, invoked by the pilot; in the
  target state, the fleet's approval handler.
- **Returns to / updates**: the paused agent run, resumed with the approval
  payload. No fleet state changes in the pilot.
- **Demonstrable by**: the run parks without holding compute, survives a
  worker restart, and the external `resolve_external_event` resumes it with
  the payload — asserted by a test that fails against the installed 2.71.0
  refusal (`external_events.py:190-205`).
- **Rollback signal**: the wait raises `UserError` naming the engine, or the
  resumed run does not observe the payload.
- **Observability added**: a Temporal workflow span and a
  `resolve_external_event` call recorded against the paused run id.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5)

### Phase N: Pilot one Agno single-agent slice on pydantic-ai — NOT RUN

> **Not run (D3 = b, decided 2026-12-21).** Agno is a legacy surface under
> `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`; no Agno pilot is
> authorised. The body below is kept as the record of the deferred pilot.

**Goal:** find out empirically whether the six-way LLM-routing duplication
shrinks, and whether pydantic-ai's typed-output path works against the
fleet's MiniMax endpoint — without touching the team surface.

**Tasks:** pick **one** Agno task type and port **one** `_create_agent` +
`_run_agent` path to a `pydantic_ai.Agent` running through the
already-registered `PydanticAIAdapter` (`engines/__init__.py:115-117`); port
**one** native tool, keeping the fleet's path-validation logic
(`agno_tools/file_tools.py:136-345`) verbatim; use **ToolOutput**, never
`NativeOutput`; keep the fleet's routing by handing pydantic-ai an
already-resolved provider (Option D, already settled). **Do not** touch
`TeamMode`, `GoalDrivenTeamFactory`, `agno_teams/`, or the Prefect engine.
Build the cutover ledger from upstream's
`VERIFICATION-AND-CUTOVER.md` for the ported contracts.

**Exit criteria:** the pilot agent envelope carries the same MiniMax structured-output mode the Agno path produces today.

**Integration Contract (proposed)**

- **Triggered from**: the existing `emit_agno_node`
  (`mahavishnu/engines/emit_node_dispatch.py:249`) for the one ported task
  type, dispatched to the pydantic-ai engine instead.
- **Returns to / updates**: the same `CapabilityEnvelope` and `NodeHandle`;
  the fleet's tool semantics and path validation unchanged.
- **Demonstrable by**: the ported task type producing a scored result through
  the pydantic-ai engine with no behaviour change, plus a ledger in which every
  ported contract is `verified-equivalent` or `verified-adapter`.
- **Rollback signal**: any ledger row left `unverified` or `blocked`, or the
  task type's output diverging from the Agno path on the characterisation
  fixture.
- **Observability added**: the same `gen_ai.*` spans Phase L turns on, so the
  two engines' token use and latency are directly comparable.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5); the phase is not run because D3 = (b) closed on 2026-12-21.

### Phase O: Add a harness-backed worker type without retiring the jail

**Goal:** make the CLI body replaceable without losing the isolation, the
contract, or the audit envelope.

**Tasks:** make the coding-agent body replaceable inside the existing
isolation contract, targeting Pax rather than adding a parallel Claude
worker. Evaluate the pydantic-ai `Coder` module entry point and the existing
`terminal-pax` row (`mahavishnu/workers/registry.py:299`) as the forward
harness-backed path; `shepherd/_claude_agent_runner.py` is a historical
example of exec-under-Seatbelt only, not a template for a new worker beside
`terminal-claude`. Keep `workers/contract/`, `_exec_guard.py`, and the
changeset settle untouched; **do not** use the harness `Shell` allowlist as
the command guard — it is first-token only, where `_exec_guard.py:14-60` is
not.

**Pin the runtime kind and the gate, or the phase's own exit criterion is
unreachable.** `WorkerManager._create_worker` (`mahavishnu/workers/manager.py:150` for the class, `:460` for the method)
dispatches on `WorkerConfig.runtime_kind` (`workers/registry.py:47-53`:
`NONE` / `SHELL` / `APPLE_CONTAINER` / `E2B`). The manager's
`WORKER_SUPPORTED_TYPES` contains the Shepherd worker type (currently
`terminal-shepherd`; verify the constant before editing). Both `terminal-pax`
(the forward Pax row added by routing Task 17) and transitional
`terminal-claude` are `runtime_kind=RuntimeKind.SHELL`. So any new worker
type must declare: its `runtime_kind`; whether it is jail-backed, and if so
that `WORKER_SUPPORTED_TYPES` is extended to include it; and which
`worker_type` string it registers under. **Without those three, the phase has
no reachable spawn path.** Prefer extending `terminal-pax` or a Pax-capable
jail wrapper over adding a second forward worker beside the transitional
`terminal-claude`.

**And the phase cannot exit without a dependency it does not have.**
As of 2026-12-21, `pydantic_ai_harness` is still **not installed** in
`mahavishnu/.venv` (`ModuleNotFoundError`) and is **not declared** in
`pyproject.toml` (`uv.lock` has no match); the optional `ai` group carries
`pydantic-ai-slim`, not the harness. Installed Pax ships
`pydantic-ai-harness` 0.83.1.dev19, so re-check the current release's
`pydantic-ai-slim` pin rather than the earlier 0.77.0/2.77.0 snapshot. The
dependency, the core version it forces, and the group it goes in are one
decision, and the phase's exit criterion is unreachable until it is made.

**Exit criteria:** a pool task runs under the new worker type inside the same Seatbelt profile and the jail refuses a write outside the granted root; `WORKER_SUPPORTED_TYPES` contains the new type.

**Integration Contract (proposed)**

- **Triggered from**: `WorkerManager` spawning the new worker type
  (`mahavishnu/workers/manager.py:150` for the class, `:460-538` for `_create_worker`) and pool dispatch
  (`pools/manager.py:356-364`).
- **Returns to / updates**: the same `WorkerResult` envelope, the same
  `workers/contract/` records, the same changeset metadata
  (`shepherd_backend.py:544-555`).
- **Demonstrable by**: a pool task running under the new worker type inside
  the same Seatbelt profile, with the jail refusing a write outside the
  granted root — asserted by a case in
  `tests/unit/workers/test_harness_worker.py` (new) that fails against a
  non-jailed run.
- **Rollback signal**: the jail's refusal semantics not reproducing under the
  new worker type, or the changeset settle losing its `merged`/`retained`
  outcome.
- **Observability added**: the new worker's spans carry the same
  `service.name`/`service.namespace` as the CLI path, so the two are
  comparable in Akosha.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5), and the phase waits on D9

### Phase P: Repair the two live defects in the ACP server the fleet ships

**Goal:** `mahavishnu acp serve` is a shipped CLI command with two live
defects and one unwired capability (§4.15.2, §4.15.3). These are defects and
a wire-up-contract violation, **not** adoption work: they are independently
shippable and depend on no decision recorded in §4.15.7.

**Expect the dispatcher work to be discarded if Phase Q succeeds.** §4.15.7's
verdict is to *retire the bespoke wire layer* in favour of pydantic-ai's, and
Phase Q's likely outcome deletes the dispatcher this phase repairs. That is
stated here rather than left implicit: Phase P buys a **shipped server that
is correct** in the interval before any real client is configured, and it
buys the *discipline* assets (auth gate, error table, input hardening,
session cap, OTel span) that Phase Q's outcome **keeps and ports**. The
dispatcher work itself is the discardable part.

**Tasks:**

1. **Make `session/cancel` reachable.** Assign the prompt's `asyncio.Task` to
   `ACPSession.task` in `_handle_session_prompt` (`server.py:557-580`), and
   move the prompt handling off the serve loop's inline await
   (`server.py:296` → `:380` → `:423` → `:580`) so the dispatcher can read a
   `session/cancel` frame while a prompt is in flight. Honour the stored
   `CANCEL_GRACE_SECONDS` (`server.py:109`), which today is never read.
2. **Wire the EventSynthesizer into the dispatcher.** `server.py` does
   **not** import `mahavishnu/acp/events.py` today, and the only writers to
   stdout are `_write_response` and `_write_error_response`
   (`server.py:641-676`) — so **no `session/update` notification is ever
   emitted**. Add the import and a notification writer alongside the
   JSON-RPC responses, and route `EventSynthesizer` (`events.py:154-235`)
   through it. Unknown topics keep their JSON-text fallback
   (`events.py:224-232`) so nothing is dropped.
   **Non-goal for this phase:** making the server ACP-v1 wire compatible. That
   is Phase Q's gate, and doing it here would commit the fleet to a bespoke
   wire implementation before the pilot has answered whether it should have
   one at all.

**Exit criteria:** `pytest tests/unit/acp/` covers a cancel-while-a-prompt-is-in-flight case and an event-to-notification case, and both fail against the pre-fix code.

**Integration Contract (proposed)**

- **Triggered from**: `mahavishnu/acp/server.py` — the ACP method dispatch
  for `session/prompt` and `session/cancel` (`_dispatch`, `:380`) and the
  stdout writers `_write_response` / `_write_error_response` (`:641-676`),
  which are where the notification writer is added.
- **Returns to / updates**: the same ACP session model, and the
  EventBridge → `session/update` synthesis (`mahavishnu/acp/events.py`) now
  actually reachable from the dispatcher.
- **Demonstrable by**: a cancel issued while a prompt is in flight returns
  promptly with the prompt's result marked cancelled rather than an
  idempotent ack that cancels nothing; and a `tool_call.started` EventBridge
  event produces a `tool_call_update` notification on the server's stdout —
  both asserted by tests that fail against the current code.
- **Rollback signal**: the ACP method coverage regresses, or the `session/update`
  notification stream stops carrying `tool_call_update`.
- **Observability added**: the existing ACP observability module
  (`mahavishnu/acp/observability.py`) unchanged, plus a `session_cancelled`
  span so a cancelled turn is distinguishable from an idle one.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5), and the phase waits on D2

### Phase Q: Settle ACP with a pilot, then choose the wire

**Goal:** answer *should the fleet invest in ACP at all* — and, in one pass,
*whose wire*. Phase P makes the shipped server correct; this phase decides
whether it should exist, and against which implementation.

**Tasks:**

1. **Run the decisive pilot (≈30 minutes, no fleet code changes).**
   - First evaluate Pax's own ACP entry point (`pydantic-ai-pax acp`, as
     documented by installed Pax) as the forward candidate under the
     Pax-only focus; if it already provides a suitable editor-facing shell,
     prefer testing/reusing it over building a new bespoke shell. Record why
     it is or is not suitable for the fleet's MCP/orchestration path.
   - Install the ACP SDK into a scratch environment:
     `uv pip install "agent-client-protocol>=0.11,<0.12"`, then verify
     `python -c "import acp; print(acp.PROTOCOL_VERSION)"`. (The fleet's
     declared dependency `pydantic-ai-harness[ipython]>=0.71.0`,
     `pyproject.toml:159`, omits the `acp` extra; adopting the module means
     adding it.)
   - Write a throwaway script **outside every repo** that builds a minimal
     pydantic-ai `Agent` and calls `run_acp_stdio_sync(agent, session_config=...)`, with the `session_config` wiring one
     `mcp__mahavishnu__*` tool so the agent exercises the fleet's actual
     orchestration.
   - Point Zed at it (`settings.json` → `agent_servers`), and exercise five
     cases: a plain prompt; a prompt that triggers a fleet tool; a tool that
     requires approval (`session/request_permission`); a long prompt cancelled
     mid-flight (`session/cancel`); and a session reopen (`session/load`).
   - **Control arm, same client, one command:** point Zed at the fleet's own
     server and send Zed's `initialize` frame. Expect `-32602` at the first
     request (§4.15.1). Capture the exact error — that is the evidence for
     "the fleet server is not ACP v1".
2. **Record the verdict**, which has three outcomes:
   - *Pilot works, fleet arm fails at `initialize`* → adopt pydantic-ai's
     module as the editor-facing shell, port the fleet's bearer gate, error
     table, input hardening, concurrency cap and OTel span into it, and
     re-home the EventBridge synthesizer as a `tool_presenter`/event bridge.
     Retire the bespoke dispatcher and its non-spec wire models.
   - *Pilot works but the `MahavishnuApp`-backed `execute_fn` is unusably
     slow or too coarse for an editor loop* → narrow to "ACP shell yes,
     fleet orchestration behind it no".
   - *Pilot fails inside the harness while Zed's error is unambiguous* → the
     harness is the blocker, not ACP. Defer ACP entirely and archive the
     bespoke server with a recorded re-open trigger.
3. **Set the re-open trigger either way.** Re-open the moment a real client
   (Zed/Toad) is configured for the fleet. Until then, pydantic-ai's ACP
   module stays **DEFER** — it is the sole remaining experimental capability
   upstream and may be removed without deprecation (§4.15.4).

**Non-goal for this phase:** implementing `session/load` persistence, MCP
bridging, remote ACP/HTTP, UUID v7, or the additional session methods. Those
are the fleet's own v1.5.1-v1.5.5 roadmap
(`docs/followups/2026-07-27-acp-v15-followups.md:86-138`) and stay deferred
behind the pilot's verdict.

**Exit criteria:** the pilot log shows the pydantic-ai arm streaming text, invoking a fleet tool, honouring an approval prompt, cancelling promptly and reopening a session — with the control arm's `-32602` captured verbatim.

**Integration Contract (proposed)**

- **Triggered from**: a scratch ACP agent script and the `mahavishnu acp serve` entry point — both outside the fleet's declared dependencies
  until the pilot's verdict authorises the extra.
- **Returns to / updates**: a recorded ACP verdict in this plan, and either
  the `acp` extra added to `pyproject.toml:159` or an archived bespoke
  server with a re-open trigger.
- **Demonstrable by**: a pilot log showing the pydantic-ai arm streaming
  text, invoking a fleet tool, honouring an approval prompt, cancelling
  promptly and reopening a session — with the control arm's `-32602` captured
  verbatim.
- **Rollback signal**: the pilot's positive arm cannot be reproduced in Zed,
  or the fleet's MCP tools prove unusable behind the ACP session loop.
- **Observability added**: the ACP pilot's own traces; the fleet's OTel
  session span carries over unchanged if the shell is replaced.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5), and the phase waits on D2

### Phase R: Normalize the fleet's frontmatter — one spelling, one source, one validator

**Goal:** close the J1/J2 gap from §4.18.3. This is the one gap in this
document that depends on **no** upstream decision — upstream accepts
`allowed-tools` in frontmatter and explicitly does not implement it
(§4.17.8), so the fleet owns the whole problem. It is also the precondition
for J3 (`Agent.from_file`) and for any Markdown frontmatter parser, Pax's
included (§4.4.2).

**Tasks:**

1. **Fix the spelling split.** Adopt **`allowed-tools`** (hyphen) in Markdown
   frontmatter — it matches the legacy Claude Code convention and upstream's
   `_BEHAVIORAL_FRONTMATTER_FIELDS` — and keep **`allowed_tools`**
   (underscore) in Python, which is what the canonical schema already uses
   (`mcp-common/mcp_common/canonical_schemas/skill.py:114`). Target the
   Pax-preferred `.agents/agents/` estate (`.claude/agents/` is the legacy
   copy; keep it in sync only if retained). Convert the four bare-`tools:`
   agent files (`.agents/agents/mahavishnu-orchestrator.md:11-16`,
   `mahavishnu/mcp/agents/{mahavishnu-specialist,workflow-monitor,pool-router-agent}.md:5`)
   to the hyphen form, and make bare `tools:` a **validation error** rather
   than a third accepted spelling.
2. **Write the validator that does not exist.** Extend
   `scripts/tool_frontmatter_validator.py` (currently 829 lines,
   zero hits for "allowed") with a tool-restriction check that:
   - rejects an unknown key spelling;
   - rejects an unnormalised value (`mcp__<server>__<tool>` fully qualified,
     one separator form, no bare tool names);
   - **resolves every `mcp__<server>__<tool>` name against the fleet's live
     tool surface and fails on an unknown name** — this is the check that
     catches `mcp__crackerjack__smart_error_analysis` and
     `mcp__session-buddy__code_search_symbols` today;
   - **reports** (does not fail) the agent files that declare no tool
     restriction — 47 of 58 today. Making that an error would block the
     fleet on a decision nobody has made; making it invisible loses the
     signal.
     Add the same check to `scripts/agent_metadata_audit.py`.
3. **Confirm the folded-block question.** As of 2026-12-21 there are
   **0** `description: >-` entries in both `.agents/agents/` (the
   Pax-preferred estate) and `.claude/agents/` (legacy copy); the earlier
   56-file folded state was already normalized. Keep D5's options on record,
   but verify the estate and treat task 3 as satisfied unless folded entries
   reappear; do not re-run a 56-file diff. If one does reappear, either
   normalize it to a single-line scalar or require every reader to use a
   YAML parser — do not fold "because folded YAML is broken"; it is not.
   `Agent.from_file` is unaffected either way (it reads YAML/JSON, not
   Markdown frontmatter).
4. **Decide the three-copy question.** The tool-restriction list exists as
   Markdown frontmatter, as the Python static catalog
   (`mahavishnu/mcp/tools/skill_tools.py:206` — where `allowed_tools` is bound; the dict keys are at `:93`, `:116`, `:140`) and as the
   canonical schema — and is duplicated per repo in crackerjack, session-buddy,
   akosha and mcp-common. The canonical schema is the natural single source;
   the per-repo Python tables become thin wrappers over it. The validator
   enforces the agreement so the copies cannot drift again.
5. **Record the decision.** Add `docs/decisions/frontmatter-tool-restriction-convention.md`
   recording the spelling, the value vocabulary, the separator form, the
   validator's home, and the answer to the 47-unrestricted-agents question.

**Non-goal for this phase:** converting the agent estate to
`Agent.from_file` YAML/JSON specs. That is J3, it is still EVALUATE
(§4.4.2), and it depends on the answer to "does the fleet want its own
pydantic-ai agents to load the fleet's agent catalogue as-is?" — a question
Phase R only makes answerable, by removing the folded-YAML blocker.

**Exit criteria:** `python scripts/tool_frontmatter_validator.py` passes on the fleet's estate and fails on a file with a stale MCP tool name and on a bare `tools:` key; `scripts/check_mcp_tool_surface.py` still reports no drift.

**Integration Contract (proposed)**

- **Triggered from**: the agent, command and skill frontmatter across the
  fleet's markdown estate, plus
  `scripts/tool_frontmatter_validator.py` and
  `scripts/agent_metadata_audit.py`.
- **Returns to / updates**: the canonical schema's `allowed_tools` field
  (`mcp-common/mcp_common/canonical_schemas/skill.py:114`) becomes the
  single source; the per-repo static catalogs and every Markdown frontmatter
  list in the Pax-preferred `.agents/` estate (and legacy `.claude/` if kept)
  are validated against it.
- **Demonstrable by**: the validator fails on a file carrying a stale
  `mcp__<server>__<tool>` name and on a file using the bare `tools:` key,
  and passes on the fleet's own estate; a folded-block agent description is
  read correctly by a Markdown frontmatter parser.
- **Rollback signal**: the validator's failure count on the fleet's own
  estate stops being zero, or an agent file's tool restriction changes
  behaviourally after the spelling change.
- **Observability added**: the validator's report of unrestricted agents
  becomes a countable signal, so "how many agents can touch the fleet" is
  answerable from the repo rather than from memory.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5), and the phase waits on D5, D6 and D7

### Phase S: Give Session-Buddy a real compactor, and a token-based trigger

**Goal:** the prior audit's highest-confidence adoption — *"compaction is the
highest-confidence adoption in the whole assessment"* (§4.5) — needs a
carrier. Session-Buddy's `auto_compact` is a **stub** that returns a fixed
string and compacts nothing
(`session_buddy/server_optimized.py:1138-1147`), and its trigger is a
**file-count and git-activity heuristic**, not a context-pressure signal
(`should_suggest_compact()`, `:1101-1135`;
`session_buddy/utils/quality/compaction.py:114-135`).

This phase implements Phase S — wire the fleet's own
`ConversationSummarizer` into `auto_compact` — with one correction: the
trigger becomes token-based (§4.19.2, §4.19.5). It does **not** adopt
pydantic-ai's compaction machinery, which §4.19.1 shows is message-list-shaped
and Session-Buddy has no message list to feed it.

**Tasks:**

1. **Make `auto_compact` real.** Replace the stub at
   `session_buddy/server_optimized.py:1138-1147` with a path that
   summarises-and-truncates the conversation text and writes the result —
   currently `session_buddy/core/conversation_storage.py:175-219` captures
   `conversation_text` and stores it as one blob, truncated at
   `conversation_storage_max_length` (`:203-210`).
2. **Make the trigger token-based.** Replace the file-count/git heuristic at
   `server_optimized.py:1101-1135` with a token measurement against the real
   context window. Use `resolve_context_window(model_id)`
   (`pydantic_ai_harness/compaction/_context_window.py:45`) to derive the
   budget per model — its string path has **no runtime `pydantic_ai`
   import** (`AbstractModel` is `TYPE_CHECKING`-only, `:18-19`), so it is a
   `genai_prices` dependency, not a pydantic-ai one. This replaces
   Session-Buddy's hardcoded `max_tokens=180000`
   (`session_buddy/context/optimizer.py:17-20`).
3. **Replace `len(text)//4` with a real estimate.**
   `session_buddy/context/optimizer.py:72-82` and
   `oneiric/adapters/llm/llm_interface.py:377-386` both use
   `len(text)//4`, which under-counts the dense non-ASCII, base64-like and
   compact-JSON content Session-Buddy actually stores. Upstream's estimator
   carries a dense-surcharge correction
   (`pydantic_ai_harness/compaction/_shared.py:250-295`); it is **private**
   (`estimate_text_tokens` raises `ImportError` on a public import), so this
   is a port of the algorithm, not a dependency.
4. **Keep `pre_compact_sync` as a metadata checkpoint.**
   `session_buddy/mcp/tools/session/session_tools.py:1049-1138` stores a
   reflection before compaction. That behaviour is right; it is not
   compaction, and this phase does not change it.

**Non-goal for this phase:** adopting pydantic-ai's `SummarizingCompaction`
or `TieredCompaction` in Session-Buddy. §4.19.1: every upstream strategy
takes `list[ModelMessage] -> list[ModelMessage]`, and Session-Buddy's
message model has no tool fields and no growing history. **Session-Buddy
has no `pydantic-ai` dependency at all**, and adding one for a strategy that
cannot accept its data would be the wrong trade.

**Exit criteria:** `session_buddy_auto_compact` writes a shorter stored conversation, and the suggestion heuristic fires on token pressure rather than on `file_count > 50`.

**Integration Contract (proposed)**

- **Triggered from**: `session_buddy_auto_compact`
  (`session_buddy/mcp/tools/session/session_tools.py:682-705`, invoked at
  `:957`) and the suggestion heuristic at
  `session_buddy/server_optimized.py:1101-1135`.
- **Returns to / updates**: the stored conversation in `conversations_v2` —
  today one truncated blob per row; after this phase, a summarised one.
- **Demonstrable by**: `session_buddy_auto_compact` returning a summary that
  differs from the input and writing a row whose content is shorter than the
  pre-compaction capture; and the suggestion heuristic firing on **token
  pressure** rather than on `file_count > 50` — asserted by a case in
  `tests/unit/memory/test_auto_compact.py` (new) that presents a 51-file
  project with a small context and expects no recommendation.
- **Rollback signal**: the summarised conversation loses information the
  later search path needs, or the suggestion heuristic stops firing on a
  genuinely over-budget context.
- **Observability added**: compaction becomes countable — tokens before and
  after, and how often it fires — so "is the context actually under
  pressure" becomes answerable instead of guessed from file counts.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5), and the phase waits on D10

### Phase T: Put a zero-LLM trimming tier in front of the fleet's summariser

**Goal:** the fleet has **no** message-history trimming in any form
(`max_messages` / `max_turns` / `token_budget` / `max_context_tokens` return
zero hits across session-buddy and mahavishnu), and its summariser is the
*expensive* tier with no cheap tier in front of it (§4.17.2). This phase
adds the cheap tier.

**Tasks:**

1. **Adopt `SlidingWindowCompaction`** as the first tier in the pydantic-ai
   adapter's context path. It is zero-LLM, threshold-driven
   (`max_messages`, `max_tokens`, `max_fraction`, `context_window`
   override — `pydantic_ai_harness/compaction/_sliding_window_compaction.py:64-82`),
   and it **preserves tool-call/tool-result pairs**. The limitation in
   §4.17.4 belongs to oneiric's and Session-Buddy's flat `LLMMessage`, which
   cannot represent tool calls at all — *not* to the adapter, whose
   `message_history=` (J task 7) **is** upstream `ModelMessage` and does
   represent them. So the pairing constraint is one upstream already honours
   for free, and one a fleet-authored trimmer would have to special-case if
   it were written against the fleet's own message model instead.

2. **Adopt `ClearToolResults`** (`_clear_tool_results.py`) as the
   companion tier — it blanks old tool *results* in place while keeping the
   last `keep_pairs`.

3. **Keep the fleet's summariser as the last tier**, not the first. The
   prior audit did **not** map the fleet's `ConversationSummarizer` onto
   `TieredCompaction`; its Phase B said to *"evaluate Pydantic's
   `TieredCompaction` and provider-native compaction against it **before
   adopting either**"* (§4.19.5). This phase supplies the tier that
   evaluation was waiting on, and puts it *in front of* the summariser.

4. **Adopt `ToolOutputLimits` as the tool-output half; the fleet's own plan is
   superseded** (§4.20.1). `ToolOutputLimits`
   (`pydantic_ai_harness/tool_output_limits/_capability.py:138`) reduces a
   tool return *once* and lets the reduced form persist, in three modes:
   `Truncate` (zero-LLM, lossy), `Spill` (zero-LLM, **lossless** — the full
   payload is persisted and the model gets a handle plus a preview, readable
   via `read_tool_result` / `grep_tool_result`), and `Summarize` (one LLM
   call). The default band is `Spill(then=Truncate())` (`:120`), so a store
   failure degrades to truncation rather than losing the result.

   Tasks 1-3 are **message-history** trimming; task 4 is **tool-output**
   reduction, and it is the mechanism the fleet's own
   `docs/plans/2026-11-02-worker-tool-output-compaction.md` was trying to
   build. **D4 was resolved on 2026-12-21 to option (a):** upstream's
   capability replaces the fleet plan's mechanism. `Spill` answers that
   plan's REQ-COMP-02 — *"compaction changes only what the model reads,
   never what the worker does"* — in a way a fleet-authored filter could
   not, because the fleet's message model cannot represent tool results at
   all (§4.17.4). The fleet plan is marked superseded by this phase and is
   not to be run in parallel.

**Dependency:** Phase T needs Phase J task 7 — `message_history=` — because
the adapter is stateless today and has no history to trim
(`pydantic_ai_adapter.py:750`, `:1029`; §4.19.3). Without it, tasks 1-3
are a no-op.

**Non-goal for this phase:** the summariser itself, and any change to
Session-Buddy's memory store. Session-Buddy's compaction is **Phase S**, and
§4.19.1 shows why it is a different job: upstream's strategies take
`list[ModelMessage] -> list[ModelMessage]`, and Session-Buddy has no
message list to feed them.

**Exit criteria:** a run whose history exceeds the threshold is trimmed with zero summariser calls and every tool call still paired with its result; `ToolOutputLimits` is configured with `Spill(then=Truncate())`.

**Integration Contract (proposed)**

- **Triggered from**: the pydantic-ai adapter's agent construction and its
  per-request history assembly.
- **Returns to / updates**: the same adapter contract, plus the fleet's
  first context-trimming tier.
- **Demonstrable by**: a run whose history exceeds the configured
  `max_messages`/`max_tokens` is trimmed with **zero** summariser calls, and
  the trimmed history still contains every tool call paired with its result.
- **Rollback signal**: the token cost of a long run rises because the
  summariser is no longer being reached, or a trimmed history produces a
  tool call whose result was cleared.
- **Observability added**: trim events become countable (messages dropped,
  tokens saved), so "how much is compaction actually saving" is answerable
  from the fleet's own telemetry.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5).

### Phase U: Scan skill bodies before install, and enforce the signature the signer already produces

**Goal:** the fleet's signing plane proves **origin**, not **safety**, and its
verification half is unwired (§4.17.8). Upstream's `ArtifactScanner` is the
exact complement: it matches skill descriptions and bodies for `injection`,
`exfiltration`, `invisible_unicode` and `custom` threats, and a flagged
skill is excluded from the catalog with `SkippedSkill(reason='flagged')`
(`pydantic_ai_harness/artifact_scanning/_scanner.py:190`;
`pydantic_ai_harness/skills/_capability.py:556`, `:212-215`). **A signed
skill can still carry a malicious body.**

**Tasks:**

1. **Scan third-party and federated skill bodies before install.** Run the
   upstream scanner over a candidate skill's description and body, and refuse
   to install a flagged one. The scanner is upstream's only safety
   primitive; upstream has *no* signing, so the two are complements rather
   than alternatives.
2. **Make `verify_signature()` actually called.**
   `mahavishnu/skills_signer/verify.py:35` exists and its module
   docstring (`:1-17`) states that it *"is the trust boundary"* and that
   every client MUST call it before writing to the install targets, and "must
   NEVER silently fall back to 'unsigned but trust me'". It has **zero
   non-test callers** fleet-wide — the signature, `server_pubkey_id` and
   `content_hash` fields on `SkillCanonicalSchema` are decorative on the
   consumer side. Build the missing install path that verifies against the
   published pubkey manifest (`skills_signer/manifest.py:85-121`, surfaced
   at `/health` → `checks.skills_signer.pubkeys`), and retarget the docstring's
   legacy `~/.claude/skills/` / `~/.claude/agents/` paths to Pax's
   `~/.agents/skills/` and `~/.agents/agents/`.
3. **Build the skills half of the Pax materializer.**
   `.pax/hooks/bodai-agent-mirror.py` handles **agents only** (mirroring to
   `~/.agents/agents/`) and installs no skills; the legacy
   `.claude/hooks/bodai-agent-mirror.py` copy is not the forward target. The
   Phase 2/6 installer does not exist in any of the seven repos. **Task: add
   skill installation to `.pax/hooks/bodai-agent-mirror.py` — writing to
   `~/.agents/skills/` (the Pax-read user skill folder) — so that tasks 1 and
   2 have a path to run in.** As written without this task, the phase cannot
   meet its own demonstrable-by, which is about what is (not) written to the
   Pax skill folders.

**Non-goal for this phase:** replacing the fleet's distribution plane with
upstream's `Skills` capability. Upstream has no signing and does not
implement `allowed-tools` — adopting it wholesale would be a strict downgrade
on the fleet's two strongest skill properties (§4.17.8).

**Exit criteria:** a skill whose signature does not verify is not written to `~/.agents/skills/`, and a scanner-flagged skill is refused with the scanner's reason recorded.

**Integration Contract (proposed)**

- **Triggered from**: the skill install path that task 3 builds into
  `.pax/hooks/bodai-agent-mirror.py` (today: the hook that mirrors fleet
  *agents* into `~/.agents/agents/`, and installs no skills).
- **Returns to / updates**: the same `SkillCanonicalSchema` contract
  (`mcp-common/mcp_common/canonical_schemas/skill.py:27`), now with its
  `signature`, `server_pubkey_id` and `content_hash` fields actually
  enforced at the point of installation.
- **Demonstrable by**: a skill whose signature does not verify against the
  published manifest is **not** written to `~/.agents/skills/`; and a skill
  body carrying an injection pattern is refused with the scanner's reason
  recorded — both asserted by cases in
  `tests/unit/test_skill_install.py` (new) that fail against the current
  code, since today nothing verifies and nothing installs skills.
- **Rollback signal**: legitimate skills stop installing, or the install
  path begins accepting an unverified skill (the exact failure the
  `verify.py` docstring forbids).
- **Observability added**: installs become countable by outcome — verified,
  signature-failed, scanner-flagged, unsigned — so "how much of the skill
  estate is actually trusted" becomes answerable.
- **Fulfils**: n/a — this phase's id is minted with the marker that implements it (§5)

### Phase V: Two fleet-internal naming fixes

**Goal:** two names in the fleet carry more than one meaning, and both
invite exactly the confusion this audit had to resolve. Neither depends on
an upstream decision.

**Tasks:**

1. **Give `conversation_id` one meaning.** Upstream defines
   `Conversation.conversation_id` as *"The identifier every run in this
   conversation shares, and the key to store it under"*
   (`pydantic_ai/conversation.py:90-91`). The fleet uses the name for two
   things: Session-Buddy's session uuid7
   (`session_buddy/core/session_manager.py:223`, minted `:1278`, persisted
   `:1312`; the idempotency key with `repo_name` in
   `session_buddy/core/checkpoint/merge_primitive.py:141-142`) and the **OTel trace id**
   (`mahavishnu/ingesters/otel_ingester.py:761`;
   `akosha/ingestion/otel_ingester.py:403`;
   `oneiric/adapters/vector/duckdb_hot_store.py:701`). Adopt the upstream
   semantic contract for the first and **rename the second**. Note that the
   session uuid7 is *not* the `conversations_v2` row primary key — that
   table's `id` is minted independently per stored conversation, so the
   naming fix is not optional bookkeeping.

2. **Rename `channel_sessions`.** The multi-channel messaging tracker
   (`mahavishnu/mcp/tools/session_buddy_tools.py:260`, `:336`) has zero
   overlap with the agent protocol beyond the word "session" (§4.15.6) —
   its vocabulary is `{channel_session_start, channel_session_end, channel_heartbeat}` (`:21-23`) over scopes `{conversation, thread, day}`
   (`:24-25`). Rename it so it cannot be mistaken for one. Its behaviour
   does not change.

   **This renames a live, registered MCP tool**, so the rename is not one
   edit. It touches the tool-surface registry
   (`mahavishnu/mcp/tool_versions.py:160`), the surface snapshot
   (`tests/fixtures/<profile>/tool_names.json`, asserted by exact set
   equality in `tests/unit/test_wiring.py:27-47`), the guard script
   (`scripts/check_mcp_tool_surface.py`), the e2e test filename
   (`tests/integration/test_<tool>_e2e.py`, required by
   `docs/decisions/mcp-backend-wiring-discipline.md` §4), and the tool
   documentation (`docs/mcp/MCP_TOOLS_SPECIFICATION.md`). **Task: walk all
   five, and run `scripts/check_mcp_tool_surface.py` afterwards** — a rename
   done without them fails the registry-drift check.

**Exit criteria:** the renamed trace-id attribute has zero hits in the session-minting path; the tool-surface registry and its snapshot test agree; and the renamed MCP tool's e2e test is renamed with it.

**Integration Contract (proposed)**

- **Triggered from**: the Session-Buddy session minting path
  (`session_buddy/core/session_manager.py:1278`, `:1312`) and the three OTel
  ingestion paths that write a `conversation_id`.
- **Returns to / updates**: the same row and span shapes, with unambiguous
  column and attribute names.
- **Demonstrable by**: a `grep` for the renamed trace-id attribute returns
  zero hits in the session-minting path; `scripts/check_mcp_tool_surface.py`
  reports no registry drift after the tool rename; and the renamed tool's
  e2e test file is present under its new name in
  `tests/integration/`.
- **Rollback signal**: a stored session or a recorded span loses the
  attribute it was written with, or a migration drops historical rows.
- **Observability added**: the two identifiers become separately countable,
  so "sessions" and "traces" stop sharing a metric.
- **Fulfils**: `REQ-PYAI-020`.

### 6.2 Deliberately not phased

Every verdict in §4 has a carrier or appears below. These are the ones that
do not, with the reason each is not carried:

| Verdict | Where | Why no phase |
|---|---|---|
| pydantic-graph consolidation (5 circuit breakers, 2 workflow DAGs, 2 dependency graphs, 19 status enums) | §4.3.4 | Real duplication, but pydantic-graph is the wrong tool for it. Route on its own merits — the duplication is larger than pydantic-graph would have solved |
| Output validation WRAP (crackerjack `_extract_json_from_response`, session-buddy `entity_extractor.py`) | §4.4.9 | Cross-repo and needs each call site's own answer-type; a wrapper cannot infer it |
| OpenHands PARTIALLY SUBSUMED, `Macroscope` for `run_quality_check` | §4.11 | Its replacement needs a chosen sandbox provider — which is Phase O's output, so it is sequenced behind O rather than carried here |
| Stale harness reference refresh | §4.13 | A prerequisite for any sandbox decision, with no owner; it belongs with whoever owns Phase O |
| `capture_run_conversation` / `direct.model_request_sync` | §4.4.5 | EVALUATE, small, and independent of any decision here |
| `AskUser`, `SystemReminders` | §4.5 | EVALUATE; the human-in-the-loop approval surface is Phase M's subject, and these two are not in its path |
| Prefect COMPOSE (compose `PrefectDurability` once an agent lives in a fleet `@flow`) | §4.8.1 | The composition point does not exist yet — it requires an agent inside a Prefect flow, which no phase creates |
| Fleet-side human-in-the-loop approval | §4.4.6 | Phase M uses upstream's `HandleDeferredToolCalls` only as the Temporal-pilot mechanism; the fleet-side approval system is a separate design |
| The prior audit's per-agent scratch notebook | prior audit §4.4 | A sanctioned, additive allowance with no carrier here; it needs a decision on whether the fleet runs its own pydantic-ai agents at all |
| The prior audit's Embedder provider fan-out inside Oneiric's chain | prior audit §4.9.2 | The client seat is reaffirmed in §4.8.3; the fan-out replacement is a oneiric-internal change with its own owner |
| `ConversationStore` as a store replacement | §4.17.5 | REJECTED, and the `conversation_id` half it did yield is Phase V task 1 |
| AG-UI, `TemplateStr`, image generation | §4.17.1 | REJECTED with no surviving half |
| `ConversationStore` / `SessionStore` as persistence for ACP | §4.19 | The ACP `SessionStore` would forfeit `revision`/`branch`/`fork`/`scope`; it is Phase Q's decision if the pilot succeeds |
| `Citations`, `BatchModelRequests`, `XSearch`, `WindowsWorkspace` | §4.20.7 | MiniMax has no citations endpoint; no batch API on the fleet's path; no X integration; a macOS fleet does not need `WindowsWorkspace` |
| `PrefixTools`, `PrepareTools`/`PrepareOutputTools`, `IncludeToolReturnSchemas`, `SetToolMetadata` | §4.20.7 | Capability twins of toolsets already ruled on (§4.4.1, §4.17.7) |
| `models/mcp_sampling.py`, harness `ModelRouter` | §4.20.7 | Sampling-over-MCP is speculative here; upstream's `ModelRouter` chooses the model with *another LLM*, while the fleet's `core/model_routing.py` is rule-based (category to model) — a different mechanism, not a drop-in |
| `CapabilityCreation` / `RuntimeAuthoring` | §4.20.6 | Deferred behind the "capability" naming collision being settled in Phase R's decision record |
| The harness's third-party SaaS integrations (Exa, Notion, Slack, Macroscope, Posthog, …) | §4.20.7 | Out of scope for a fleet whose integrations are its own MCP servers |
| `core/concurrency_gate.py` vs `models/concurrency.py` (`ConcurrencyLimitedModel`) | §4.20.7 | EVALUATE, but the fleet's 98-line gate has a documented per-process limitation and no pydantic-ai caller yet |
| De-duplicating the two divergent fleet message models | §4.17.4 | It is a **cross-repo API change** — the two differ in more than tool fields (`role` typing, `timestamp`, `metadata`), and unifying them couples session-buddy to oneiric's API in a repo that deliberately carries no pydantic-ai dependency. It needs an owner and an answer to D12, not a compaction phase |
| oneiric's declared-but-unwired tool support (`supports_tools=True` on 12 models, zero production callers) | §4.17.4 | A **oneiric-internal** hygiene item with no cross-repo decision attached: either wire `function_call()` into a real caller, or stop advertising the capability. It is neither an upstream adoption nor a pydantic-ai surface — see §6.3's D10 |
| session-buddy's dead legacy provider layer (`llm/providers/{openai,anthropic,gemini}_provider.py`) | §4.19.2 | **Dead code**: instantiated only in tests; the live transport is oneiric's `OpenAICompatibleProvider` since `2e4e65f3`. Deleting it is a session-buddy-internal cleanup with its own owner, and it changes no behaviour — see §6.3's D14 |

### 6.3 Decisions the operator still owns

**Status: 11 open, 3 closed (D8, D4, D3).** The plan is authorised and its phases
are ready, but each phase still waits on the decision it depends on, and
that decision is the operator's. Each of these currently lives inside a task
list or a footnote, so an operator reading only §6.1's status table would
not know the plan is waiting on them. This section consolidates them.

| # | Decision | Where | Options | What each option costs | Blocks |
|---|---|---|---|---|---|
| **D1** | Does the fleet run *its own* pydantic-ai agents, or does pydantic-ai only ever sit behind the fleet's existing runners? | §4.4.2 (J3), §4.21 (the consumption inventory), §6.2's scratch-notebook row | (a) the fleet **runs** agents — it hosts them, gives each an identity, keeps per-agent state, and exposes them over MCP; (b) the fleet **authors** agents in a pydantic-ai-native format (`AgentSpec`) while someone else's runtime executes them; (c) pydantic-ai is only ever a library the fleet's runners call; (d) undecided, so nothing depending on it starts | (a) is greenfield — a catalogue, a runtime, a per-agent lifecycle — and competes with the fleet's MCP-first posture; (b) is a 48-file format conversion plus a registry, and the target runtimes do not read `AgentSpec` today; (c) keeps J3 permanently EVALUATE and makes the notebook allowance moot | **No phase.** It gates two *unphased* items: J3 and the prior audit's per-agent scratch notebook |
| **D2** | ACP: adopt upstream's module, narrow to a shell, or defer? | Phase Q | (a) adopt upstream's module as the editor-facing shell and retire the bespoke dispatcher; (b) narrow to "ACP shell yes, fleet orchestration behind it no"; (c) defer ACP and archive the bespoke server with a re-open trigger | (a) and (b) both add the `acp` extra to `pyproject.toml:159`; (c) keeps the fleet's own server, which is **not** ACP v1 (§4.15.1) | Phase P's successor; the `acp` extra |
| **D3** | Is an Agno single-agent slice worth a pilot? **→ DECIDED: (b), skip the pilot** (2026-12-21) | Phase N | (a) pilot one slice; (b) skip the pilot and treat the six-way routing duplication on its own merits; (c) scope a full Agno → pydantic-ai migration | (a) answers only the pydantic-ai half of the duplication question — §4.3.4 already rules that pydantic-graph is the wrong tool for the rest; (c) is the open question the prior audit left | **Closed.** Agno is a legacy surface under `docs/decisions/2026-12-19-pydantic-ai-pax-only-focus.md`; Phase N is not run |
| **D4** | Does upstream's `ToolOutputLimits` replace the fleet's own worker-tool-output plan, or sit under it? **→ DECIDED: (a), upstream replaces the fleet plan's mechanism** (2026-12-21) | Phase T task 4; `docs/plans/2026-11-02-worker-tool-output-compaction.md` | (a) upstream's capability replaces the fleet plan's mechanism; (b) the fleet plan's filter stands; (c) compose — upstream's tier for tool output, the fleet's for everything else | only (a) satisfies REQ-COMP-02 losslessly: upstream's `Spill` is zero-LLM and persists the full payload, which a fleet-authored filter could not do against a message model that cannot pair a tool result to its call (§4.17.4) | **Closed.** `docs/plans/2026-11-02-worker-tool-output-compaction.md` is marked `role: superseded`; Phase T task 4 adopts `ToolOutputLimits` and the two plans do not run in parallel |
| **D5** | Folded YAML in agent descriptions: normalise, or require a YAML-aware reader? | Phase R task 3 | (a) normalise any remaining folded descriptions to single-line scalars; (b) keep the folded form and require every reader to use a YAML parser | Current state (2026-12-21): 0 folded descriptions in both `.agents/agents/` and legacy `.claude/agents/`; treat this as a verification rather than a 56-file diff. The fleet's own auditors already use `yaml` — only Pax's disk-Markdown parser does not | Phase R; J3; any Markdown frontmatter reader |
| **D6** | Which copy of the tool-restriction list is the single source? | Phase R task 4 | (a) the canonical schema in mcp-common; (b) keep the per-repo Python tables and enforce agreement with the validator | (a) makes the per-repo tables thin wrappers; (b) keeps the duplication and relies on the validator forever | Phase R |
| **D7** | Must every agent declare a tool restriction? | Phase R task 2 and the decision record | (a) yes — an agent with no restriction is a validator error; (b) no — report the count, do not fail | 47 of 58 agents declare none today. (a) blocks the fleet on an unmade decision; (b) loses nothing and keeps the count visible | Phase R's exit criteria; the "how many agents can touch the fleet" signal |
| **D8** | Are the pydantic-ai skills committed or provisioned? **→ DECIDED: (a), committed** (`1d747abde`, 2026-11-28) | §4.6 | (a) commit `.agents/skills/`; (b) provision them with a script; (c) leave them machine-local | (c) is the status quo, and it is why "a pilot on another machine lacks them" is the one §9 risk that is already true | **Closed.** The prior audit's Phase C (Pax) and any harness pilot now find the estate on any machine |
| **D9** | Which sandbox/body backs Phase O? | §4.13; Phase O | (a) keep the Seatbelt/Landlock jail and run Pax/pydantic-ai Coder inside it; (b) use `terminal-pax` with Shepherd isolation (Pax as the harness worker); (c) an Apple container | The stale harness reference must be refreshed first (§4.13); `terminal-claude` is transitional and not a forward target | Phase O; OpenHands' `Macroscope` replacement (§6.2) |
| **D10** | Must the fleet's native message model learn to pair a tool result to its call? | §4.17.4; §4.19.2 | (a) accept the constraint and record a trigger; (b) extend the model now; (c) separately, wire or stop advertising oneiric's declared tool support | see the note below — (b) adds a field nothing reads, in a repo that deliberately has no pydantic-ai dependency | Session-Buddy's compaction (Phase S); **nothing** in the pydantic-ai path |
| **D11** | Does the fleet want its own human-in-the-loop approval system? | §4.4.6 | (a) yes — design one; (b) no — upstream's deferred-tool approval covers it | Phase M uses `HandleDeferredToolCalls` only as the pilot mechanism | nothing today; it is a separate design |
| **D12** | Should the two divergent fleet message models be unified? | §4.17.4 | (a) one shared dataclass; (b) leave them separate | (a) couples session-buddy to oneiric's API, and the two differ in more than tool fields (`role` typing, `timestamp`, `metadata`) | nothing today — §6.2 records why it has no carrier |
| **D13** | Phases D and E stay open: code mode and durable-execution scope | §6 | — | Phase C (Pax) was closed by the 2026-12-11 decision; this document does not close D or E | — |
| **D14** | session-buddy's dead legacy provider layer: delete it or keep it? | §4.19.2; §6.2 | (a) delete the three modules; (b) keep them as a fallback | (a) is behaviour-neutral — nothing instantiates them — and removes three modules that invite the belief the fleet has a tool-capable provider path; (b) preserves a re-entry point if oneiric's transport ever stops sufficing | nothing today — a session-buddy-internal cleanup |

#### D10 in detail — the fleet's message model and tool results

The plan's phrasing — *"the fleet's message model can't represent tool
results at all"* — is **narrower than the truth, and the truth is more
useful**. The fleet has **two** native message models, and they fail
differently:

| | oneiric | session-buddy |
|---|---|---|
| Message type | `LLMMessage` (`oneiric/adapters/llm/llm_interface.py:46-52`) | `LLMMessage` (`session_buddy/llm/models.py:46-59`) |
| Role vocabulary | `MessageRole` StrEnum (`:38-43`), **including `TOOL = "tool"`** | unconstrained `str` (`:50`) |
| Tool *call* field | `tool_calls: list[dict[str, Any]] \| None` (`:52`) | **none** |
| Tool *result* | representable as a message with `role="tool"` — no dedicated field | no dedicated field, but the unconstrained `role` means a `role="tool"` turn *can* be smuggled through the OpenAI-compatible path |
| Tool *pairing* | **no `tool_call_id` anywhere** | **no `tool_call_id` anywhere** |

What neither model has is the field that **pairs** a result to its call.
That is the invariant upstream states verbatim — *"Implementations must
preserve tool-call / tool-return pairing"*
(`pydantic_ai_harness/compaction/_shared.py:837-843`) — and it is what
upstream's strategies actually manipulate. Upstream represents it
structurally, as `ToolCallPart` / `ToolReturnPart` in a discriminated
union (`pydantic_ai/messages.py:4446`, `:2730`).

So the precise constraint is:

> **The fleet's native message models cannot pair a tool result to its
> call. Upstream's compaction strategies exist to manipulate exactly that
> pairing, which is why they do not port to a native-model path.**

**"Not representable at all" is one notch too strong.** session-buddy's
`role` is an unconstrained `str` and oneiric's `OpenAICompatibleProvider`
passes `task["messages"]` through verbatim
(`oneiric/adapters/llm/provider.py:222`), so a `{"role": "tool", "content": "..."}` turn *would* reach the wire. What is genuinely
unrepresentable is a tool **call** and a tool result **correlated to**
one — and the smuggling is not portable anyway: the Anthropic converter
drops non-`user`/`assistant` roles and the Gemini converter coerces them
to `"user"` (`§4.17.4`).

Four further facts bound the blast radius, and all four were checked
against the source rather than inferred:

1. **The fleet's live tool-calling path is not a native-model path.** It is
   the pydantic-ai adapter, whose `message_history=` is upstream
   `ModelMessage` and which never touches a fleet message type
   (`pydantic_ai_adapter.py:679-684`, `:1016-1021`). Phase T — the phase
   that actually needs the pairing invariant — is therefore unaffected.
2. **Nothing in the fleet persists a message list at all.** Stored
   conversations are flat text (`session_buddy/core/conversation_storage.py:217-220`
   → `store_conversation(content: str, ...)`), Claude Code transcript turns
   are TEXT rows in `conversations_v2`, and the pydantic-ai adapter keeps
   its history in pydantic-ai's own types, in memory
   (`pydantic_ai_adapter.py:156-177`, `:744-745`). **No live code would
   break if the message model were extended, and no data is at risk.**
3. **`auto_compact` is a no-op stub** (`session_buddy/server_optimized.py:1138-1146`
   — a comment plus a success string), so it is not a blast-radius site at
   all; even implemented, its input would be a flat text blob.
4. **The constraint bites in three specific, predictable ways**, the moment
   someone adds a tool loop to `chat_with_llm` or the cloud worker: the MCP
   signature `messages: list[dict[str, str]]`
   (`session_buddy/mcp/tools/intelligence/llm_tools.py:404-406`) cannot
   express a `tool_calls` array; `LLMMessage` has nowhere to put it; and
   the response parsers read only `.message.content`
   (`oneiric/adapters/llm/provider.py:243-244`), so a tool call would be
   **silently dropped** and the model would look like it returned empty
   content.

A fifth finding is adjacent and worth separating out, because it is a
**different defect class** — oneiric's tool support is *declared and
unwired*. Its adapters can carry tools on the wire
(`oneiric/adapters/llm/openai.py:259-260`, `anthropic.py:251-252`) and
parse tool calls back (`openai.py:264-280`), and **12 models declare
`supports_tools=True`** (`anthropic.py:390-474`, `openai.py:475-562`) — but
no production caller passes `tools=` or calls `function_call()`, and the
tool-capable adapter is not even the one on the fleet's path
(`FallbackChain.from_settings` builds `OpenAICompatibleProvider`,
`oneiric/adapters/llm/fallback.py:112-116`). This is the "built but not
wired" class the repo's Process Discipline exists to catch, in the same
family as the ACP synthesizer (§4.15.3).

**Recommendation: (a) plus (c).** Accept the constraint and record the
trigger — *the first fleet component that needs to run a tool-calling loop
on a native model path must, in that same change, add `tool_call_id`
pairing to whichever model it uses, widen the MCP signature, and handle
`tool_calls` in the response parser* — and handle oneiric's advertised tool
support separately, as a small hygiene item: wire `function_call()` into a
real caller, or stop advertising `supports_tools=True`. Option (b),
extending the model now, would add a field nothing reads, in a repo that
deliberately carries no pydantic-ai dependency, and would force a decision
about *which* of the two models is canonical — which is D12, and D12's
answer should not be forced by a compaction phase.

**So: should this be addressed? Not now — and not as a defect.** It is a
forward-looking constraint with a recorded trigger, and the plan's own
phases are unaffected by it. What *is* worth addressing is the adjacent
hygiene item in (c), and D14's dead provider layer.

#### D1 in detail — the question that sounds load-bearing and is not

D1 is the one the plan cannot answer from the source. The prior audit's
per-agent scratch notebook was left open for exactly this reason (§6.2's
first two rows): *"it needs a decision on whether the fleet runs its own
pydantic-ai agents at all."*

**First, a correction to this plan's own earlier framing of D1.** An
earlier revision of this section claimed D1 "silently gates four of the
plan's seventeen phases", and listed N and O among them. It does not.
Phase N is an *engine* question — porting one Agno task type to
pydantic-ai — and Phase O packages **upstream's own `Coder` agent** as a
worker entry point, not a fleet-authored one. Neither needs the fleet to
own agents. Phase J does not care either. So:

> **D1 gates no phase at all.** It gates two *unphased* items: **J3**
> (§4.18.3's "an agent-spec format pydantic-ai can load directly") and
> the prior audit's per-agent scratch notebook.

That changes how D1 should be read: it is a **future** question, not a
blocker, and it can be answered at leisure.

**Second, D1 as originally written conflated two different readings of
"owns", with an order-of-magnitude difference in cost:**

| | Reading | What it means | What it costs |
|---|---|---|---|
| **(a)** | the fleet **runs** agents | The fleet hosts them: loads a catalogue, gives each an identity, keeps per-agent state, exposes them over MCP | Greenfield — a catalogue, a runtime, a per-agent lifecycle, and an agent surface competing with the 178 MCP tools the fleet exposes today |
| **(b)** | the fleet **authors** agents | The fleet writes specs in a pydantic-ai-native format (`AgentSpec` YAML/JSON); someone else's runtime executes them | A 48-file conversion plus a registry — but note the target runtimes do not read `AgentSpec` today either, so it is a build, not a config change |

Under (a) and (b) alike, J3 stops being hypothetical and the scratch
notebook gains a subject. Under (c) both stay EVALUATE.

**Third, the factual input D1 needed has now been gathered (§4.21).**
Twelve code paths read agent markdown across the fleet and **zero of them
execute an agent** — the catalogue is federated, signed and complete, and
the only thing that ever runs an agent definition is the Claude Code
harness. So the fleet *catalogues* agents and does not *run* them, which
splits the cost of the two readings of "owns":

- **Reading (a), the fleet runs agents — GREENFIELD.** The runtime half
  ("load a spec → build an `Agent` → run it → keep per-agent state")
  exists nowhere. `PydanticAIAdapter` has no catalogue, no spec file, no
  name-keyed identity (only a runtime UUID7), and no per-agent state — and
  per §4.4.8's fourth consequence its **per-agent API is entirely unused**
  (`create_agent` / `execute_agent` / `chain_agents` have zero non-test
  callers). What *does* exist is a DAG-dispatchable engine that nothing
  selects automatically.
- **Reading (b), the fleet authors agents — MIGRATION on the catalogue
  side, still a build on the runtime side.** The federated, signed
  five-server catalogue and its `AgentCanonicalSchema` are the vehicle;
  but the target runtimes do not read `AgentSpec` today, so pointing at a
  different format does not by itself produce a running agent.

**Fourth, D1 does not need to be answered in a vacuum — two steps already
scheduled produce its evidence as a byproduct:**

- **Phase C's pilot** (Pax), case 1, was a direct test — and the pilot is
  **superseded** by the operator's decision of 2026-12-11
  (`docs/decisions/2026-12-11-pax-main-harness-adoption.md`), so it was
  never run:
  *"invoke one named Mahavishnu agent with repo instructions; verify the
  role, description and declared tools actually reach the run. Include a
  folded `description: >-` agent, because 56 of the 58 use that syntax."* Had a
  fleet agent definition survived that, the estate would have had a second
  consumer and J3 would have stopped being hypothetical. (It is also the same
  folded-YAML question Phase R's J2 closes — which is why D8 and D5 were
  prerequisites for a Phase C that measured anything.)
- **Phase C's own decision rule already contained an implicit answer**:
  *"If agent routing, hooks or worktree controls fail, keep the
  architecture harness-agnostic and scope Pax to tasks where its gains are
  real."* "Harness-agnostic" **is** option (c) — pydantic-ai as a library.

**So the recommended sequence is: answer D1 with (d) — undecided — now,
and revisit it when there is evidence rather than a preference — the
evidence the superseded pilot would have produced, which ordinary Pax use
now supplies.** Nothing in F–V waits on it. What genuinely unlocks work is
elsewhere in this table: **D8** (commit `.agents/skills/` — one `git add`)
unblocks any harness pilot on another machine; **D5/D6/D7** (Phase R) are
unconditional and cheap; and **Phase J** fixes two live adapter bugs with
no decision required at all.

## 7. Required Code Changes

By phase, and stated with the phase that owns them: each phase in §6 names
its own files and tasks — Phase J's adapter list, Phase R's 46 agent
descriptions, and so on. This document is the sequence, not a merged
changelist.

One exception worth separating from the adoption question: the two adapter
bugs in §4.4.8 — the `AttributeError` at `pydantic_ai_adapter.py:773` and
the false `can_sync_state` claim at `:361` — are defects, not adoption work.
They are independently shippable and depend on no decision recorded here.

## 8. Validation Matrix

**A note on the citation auditor.** `scripts/audit_plan_citations.py` is
repo-scoped, so it reports `missing_path` for every citation into an
installed third-party package (`pydantic_ai/...`,
`pydantic_ai_harness/...`, `crow_mcp/...`), for a bare path *relative to*
one of those packages (`openai_provider.py:75-77` with no package prefix),
and for a fleet repo that is not a sibling checkout (`shepherd/...`,
`vcs_core/...`, the lowercase `bodai/`). Those are **not** errors — they
are the auditor's resolution boundary.

The auditor **does** resolve the five sibling repos
(`crackerjack`, `session-buddy`, `akosha`, `oneiric`, `mcp-common` — see
`SIBLING_REPOS` at `scripts/audit_plan_citations.py:81` and
`_SIBLING_ALIASES` at `scripts/audit_plan_citations.py:89`), by either
directory name or by the package name inside it. So a citation into
`oneiric/` or `session_buddy/` is machine-checked, not hand-waved: **this
plan currently has 0 unresolved sibling-repo paths and 0
`symbol_off_target` findings.** What the auditor cannot check, it still
gets right by hand — the third-party paths are verified against the
installed packages at
`~/Projects/mahavishnu/.venv/lib/python3.14/site-packages/`, and
the non-sibling repos against their own trees.

| Tool / command | Expected outcome | Evidence location | Phase |
|---|---|---|---|
| `python scripts/audit_orphans.py --root <package> --days 900` | No newly orphaned symbols, run for **every** symbol-adding phase (F, K, L, O, R, S, U, V) — not only F | Repo hygiene | F, K, L, O, R, S, U, V |
| `pytest tests/integration/ -k eval` | Passes before and after the Phase F port | Phase F exit criteria | F |
| `python -c "import pydantic_evals"` | Succeeds in the `ai` group | Phase F prerequisite | F |
| `pytest tests/unit/ -k deferred_tool` (new) | Deferred tool loading measured against the code-mode baseline | Phase G exit criteria | G |
| `pytest tests/unit/ -k budget` | Passes after the `SpendLimits` evaluation | Phase H exit criteria | H |
| merge-review verdict parsing returns a typed verdict | The structured verdict replaces free-text parsing on the MiniMax path | Phase I exit criteria | I |
| `pytest tests/unit/adapters/ai/test_pydantic_ai_adapter.py` | Passes with at least one test that runs a real `Agent.run()` | Phase J exit criteria | J |
| `grep -rn "gen_ai\." mahavishnu/` | Non-zero — the producer half exists | Phase J exit criteria | J |
| `MAHAVISHNU_PYDANTIC_AI_ENABLED=0` then a pydantic-ai node dispatch | The emit-node path is unreachable — the flag gates the capability, not just the demo CLI | Phase J exit criteria | J |
| `grep -rn "AdapterType.PYDANTIC_AI" mahavishnu/core/routing.py` | Either non-zero — a routing entry exists — or the entry-point decision records that the adapter stays a demo. Today it is zero: the adapter is registered and DAG-dispatchable, but nothing selects it automatically (§4.4.8 consequence 4) | Phase J exit criteria | J |
| `pytest tests/unit/adapters/ai/test_pydantic_ai_adapter.py` | A 401 from the provider is not retried; a tool failure lands a `FailedTask` in the DLQ | Phase K exit criteria | K |
| `SELECT has_gen_ai_attrs, count(*) FROM spans_substrate GROUP BY 1` | Non-zero true count after Phase L | Phase L exit criteria | L |
| `python -c "from pydantic_ai.durable_exec.temporal import resolve_external_event"` | Succeeds (requires ≥ 2.75.0) | Phase M prerequisite | M |
| — (not run) | Phase N is not run: D3 = (b), closed 2026-12-21; Agno is legacy under the Pax-only focus | D3 closed | N |
| a pool task runs under the new worker type inside the same Seatbelt profile | The jail refuses a write outside the granted root — asserted by a test that fails against a non-jailed run | Phase O exit criteria | O |
| `pytest tests/unit/acp/` | Passes with a cancel test and a synthesizer-wiring test covered | Phase P exit criteria | P |
| `python -c "from mahavishnu.acp.protocol import InitializeRequest; InitializeRequest.model_validate({'protocolVersion': 1, 'clientCapabilities': {}})"` | Fails with `extra_forbidden` — the fleet server is not ACP v1 | §4.15.1 evidence; Phase Q gate | Q |
| `python -c "import acp"` | Fails today (extra not declared at `pyproject.toml:159`); succeeds after the Phase Q verdict authorises it | Phase Q prerequisite | Q |
| `python scripts/tool_frontmatter_validator.py` | Passes on the fleet's estate; fails on a file with a stale `mcp__<server>__<tool>` name and on a bare `tools:` key | Phase R exit criteria | R |
| `grep -rn "^description: >-" .agents/agents/ .claude/agents/` | Zero hits (current estate is already clean) — or unchanged if the Phase R decision was to require a YAML-parsing reader | Phase R exit criteria | R |
| `session_buddy_auto_compact` on a long conversation | Returns a summary that differs from the input and writes a shorter row; the suggestion heuristic fires on token pressure, not on `file_count > 50` | Phase S exit criteria | S |
| `grep -rn "max_messages\|max_turns\|token_budget\|max_context_tokens" mahavishnu/adapters/` | Non-zero after Phase T — the adapter has a trimming tier | Phase T exit criteria | T |
| an unverified skill and a scanner-flagged skill | Neither is written to `~/.agents/skills/`; the refusal reason is recorded | Phase U exit criteria | U |
| `grep -rn "conversation_id" session_buddy/core/ akosha/ingestion/ oneiric/adapters/vector/` | The trace-id usage no longer shares the session-id name | Phase V exit criteria | V |
| `python scripts/regenerate_plan_index.py` | This plan indexed | Repo hygiene | — |
| `python scripts/audit_doc_frontmatter.py` | Passes, except for peer files another session has in flight | Repo hygiene | — |
| `diff .claude/skills/pydantic-ai-harness/references/CODING-AND-WORKSPACES.md` vs the installed package | Empty — the repo copy is current | Prerequisite for any sandbox decision (§4.13) | — |
| `docs/decisions/frontmatter-tool-restriction-convention.md` exists | The D5, D6 and D7 answers are recorded **once**, in the decision record — not only inside Phase R's task list, where they would otherwise have no home of their own | Phase R task 5 | R |
| the D10 trigger is written down and reachable | §4.17.4 states the trigger in the form *"the first component that needs a tool-calling loop on a native model path must, in that same change, add `tool_call_id` pairing, widen the MCP signature, and handle `tool_calls` in the response parser"* — so a future author finds it without re-deriving the pairing argument | §6.3's D10; §4.17.4 | — |

## 9. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| pydantic-evals pulls a different pydantic-ai version than the pinned one | Medium | The resolved version is 2.71.0 and upstream has already moved to 2.77.0; `pydantic-graph` is pinned transitively to the pydantic-ai version, so the three cannot move independently. Pin pydantic-evals to the resolved pydantic-ai version and re-verify |
| The graph verdict is read as "the fleet has no duplication problem" | Medium | §4.3.4 — the problem is real and larger than pydantic-graph would have solved: five duplicated circuit breakers, two duplicated workflow DAGs, two dependency-graph implementations, nineteen duplicated status enums. Route that work on its own merits |
| The SQLite storage half of the eval framework has no upstream equivalent | High | Confirmed — §4.2.3. It is fleet-owned and stays |
| Upstream's `cost_limit` cannot price MiniMax, so a naive port loses cost enforcement | High | Confirmed — §4.2.3. Keep the fleet's per-1k-token pricing table; wrap `UsageLimits` for token and request caps only |
| Adopting `Agent.from_file` for the 48-agent catalog implies a Markdown→YAML migration the folded-YAML problem makes non-trivial | Medium | §4.4.2. It is a candidate target format, not a drop-in; the folded `description: >-` blocker (the prior audit's §4.4.2) applies to any parser, including a fleet-written one |
| Guardrails silently alter tool behaviour on the worker path | Medium | `ToolGuardrail` `replace` and `retry` verdicts change outcomes; assert the verdict in the tool-result envelope so a change is visible rather than silent |
| `RepairToolArguments` masks a malformed tool schema behind a silent repair | Medium | Upstream notes it is heuristic and does not use the tool schema; count repairs in a span attribute and alert on a rising rate |
| The Logfire-backed eval path stalls on auth | Medium | §4.2.3. Adopt pydantic-evals without Logfire first; treat the hosted-dataset path as a separate decision with its own key scopes |
| The pydantic-ai skills are untracked, so a pilot on another machine lacks them | **Closed** — committed as `1d747abde` (2026-11-28) | §4.6. The estate, its six harness symlink roots and `skills-lock.json` are now in the repo, so the skills travel with a clone and the lockfile makes upstream drift detectable |
| The adapter's mocked test suite keeps a real `Agent.run()` unexercised, so the next SDK upgrade breaks it again | High — this is how the `:773` bug survived | §4.4.8. Add one test that runs a real `Agent.run()` against a `TestModel`; Phase J lists it as a demonstrable-by condition, not an optional extra |
| Enabling `Instrumentation` changes what Akosha receives, and the consumer half was written against an empty column set | Low | §4.4.7. The columns already exist and are parsed; the values were always zero. Rollback signal is a span-count change, not a schema change |

## 10. Decision Rule

This document is complete when every adoption surface named in §4 carries a
recorded verdict, and every phase carries a recorded status in
§6.1 -- `first`, `ready`, `conditional`, or `sequenced` -- with the
condition named.

A second, separate completeness condition applies to the *operator*, not
to the document: every decision a phase depends on is listed in **§6.3**
with its options and what each option costs. A phase whose decision is
unmade is `ready` but not yet executable — the gate is that decision, not
an authorisation, because the plan itself is authorised — and §6.3's
"Blocks" column names which phases that is. §6.3 is the list to work
through, in order.
The surfaces are:

- **availability and version drift** (§4.1 — the fleet's pin is four
  releases behind upstream, and one capability is unreachable at it)
- **pydantic-evals** (§4.2)
- **pydantic-graph** in three sub-questions (§4.3)
- **pydantic-ai core** — instrumentation, adapter completeness, deferred tool
  loading, declarative specs, usage limits, error taxonomy, output
  validation, the MiniMax structured-output constraint, deferred-tool
  approval, and the four no-overlap areas (§4.4)
- **pydantic-ai-harness control-and-safety** (§4.5)
- **the skills estate** (§4.6 — installed, untracked, and the signing plane's
  verification half unwired)
- **the engine layer** — Prefect, Agno, LlamaIndex, Hatchet (§4.8)
- **terminal workers, the jail, and Pax** (§4.9)
- **shepherd-ai** (§4.10)
- **OpenHands** (§4.11)
- **OpenTelemetry across the ecosystem** (§4.12)
- **the stale harness reference** (§4.13 — a prerequisite for any sandbox
  decision, with no owner)
- **crow** (§4.14)
- **the ACP surface** (§4.15 — the fleet's server vs. pydantic-ai's, with a
  re-open trigger)
- **the lowercase `bodai` repository** (§4.16 — no adoption surface)
- **the nine unassessed capability surfaces** (§4.17 — AG-UI, Skills,
  Thinking, the toolset algebra, Hooks, ProcessHistory/compaction,
  ConversationStore, the message model, image generation and TemplateStr)
- **the frontmatter question** (§4.18 — one spelling, one source, one
  validator across agents, skills, commands, docs, specs and plans)
- **compaction across the core components** (§4.19 — what pydantic-ai's
  compaction taxonomy can and cannot reach in Session-Buddy and the rest)
- **the API coverage sweep** (§4.20 — the surfaces a full enumeration of the
  installed public API found missing: tool-output limits, the Decisions
  protocol, four seams, five more capability shapes, the guardrail mapping
  correction, and the "capability" naming collision)
- **the agent catalogue** (§4.21 — twelve consumers read agent markdown and
  none of them execute an agent, so D1's runtime side is a greenfield build
  while its catalogue side is a migration)

§4.7 (the plan index) is **not** an adoption surface and carries no verdict;
it is repo hygiene, listed in §8's validation rows.

The phases are F (pydantic-evals), G (deferred tool loading),
H (harness control-and-safety), I (structured verdicts on the MiniMax path),
J (complete the pydantic-ai adapter — one ordered task list, absorbing the
old K), K (the adapter's own runtime: typed retry, hooks, client-side
toolset), L (land the `gen_ai.*` spans in Akosha's existing columns — the
`Instrumentation` capability itself is J task 5), M (settle the
durable-approval question with a Temporal pilot), N (pilot one Agno
single-agent slice), O (add a harness-backed worker type without retiring the
jail), P (repair the two live defects in the ACP server the fleet ships),
Q (settle ACP with a pilot, then choose the wire), R (normalize the fleet's
frontmatter), S (give Session-Buddy a real compactor and a token-based
trigger), T (put a zero-LLM trimming tier in front of the fleet's summariser),
U (scan skill bodies before install, and enforce the signature the signer
already produces), and V (two fleet-internal naming fixes).

Reopening a settled decision requires an operator decision, not a new
argument.

## 11. Related documents

- `docs/plans/2026-11-27-pydantic-ai-fleet-adoption.md` — the first audit,
  folded into this document on 2026-11-29.
- `docs/plans/.archive/2026-10-03-eval-adapter-phase1.md` — the origin plan for the
  hand-rolled eval framework; its deferred Phases 2-5 are what pydantic-evals
  would deliver.
- `docs/analysis/2026-11-27-native-llm-routing-evaluation.md` — the routing
  surface, resolved to Option D.
- `docs/plans/2026-11-19-fleet-standardisation.md` — the settled embedding
  contract this document must not reopen.
- `docs/decisions/mcp-backend-wiring-discipline.md` — why the eval health feed
  and SQLite history are fleet contracts rather than library features.
- `docs/plans/2026-11-02-worker-tool-output-compaction.md` — superseded by
  Phase T task 4 under D4 option (a) (2026-12-21); retained for the
  measurement-first history it records.
- `docs/followups/2026-07-27-acp-v15-followups.md` — the fleet's ACP roadmap;
  §4.15 reads against it, and v1.5.7's Toad smoke is the re-open trigger for
  Phase Q.
- `docs/decisions/2026-11-08-mcp-tool-component-prefix-convention.md` — the
  convention Phase K task 3 enforces on the adapter's client side.
- `docs/decisions/2026-10-09-slash-commands-multi-call-only.md` — why skills
  are the cross-harness layer (§4.17.8).
