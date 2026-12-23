---
status: active
role: implementation
kind: plan
date: 2026-11-22
last_reviewed: 2026-12-22
superseded_by:
blocks_on: []
topic: routing-composition
related_plans:
  - docs/plans/2026-11-01-control-plane-consolidation.md
requirements:
  - id: REQ-CAPSTATE-002
    title: "Every AdapterType has a registered per-engine node dispatch"
title: "Capability Phase 4 closure — the states, the dispatch, the auth and the TTL the worker registry deferred"
---

# Capability Phase 4 closure

## 1. Outcome

The capability registry can express the state vocabulary it actually produces,
every adapter type can run a node, and a capability can expire. The
capability MCP surface is already authenticated through the MCP auth gate; no
auth work belongs in this plan (see §4.4).

## 2. Goals

Close the Phase 4+ items that
`docs/plans/.archive/2026-08-29-worker-registry-capability-refactor.md`
deferred and never built, plus the one live defect the deferral left
behind — with the scopes corrected against the tree on 2026-12-22.

## 3. Non-Goals

- The `WorkflowRuntime` ABC. It was part of the deferred phase and is a
  larger refactor of the conductor's execution model than the other items
  here; it is named in §4.1 but it is not this plan's job. See §9.
- The `PEER_AFFINITY` selector. It exists and is not broken.
- Per-engine dispatch for engines that already have one; Phase 1 completed
  the set by adding `worker`.
- Re-authenticating the capability MCP tools. They already enforce
  `@require_mcp_auth` + `RBACManager` (§4.4); `MultiAuthHandler` is the
  HTTP/CLI auth handler and is not added to MCP tools.
- Extending `CapabilityState` with `UNREACHABLE` or `LLM_SELECT`. Those
  vocabularies belong elsewhere (§4.1, Phase 2).
- Merging `WorkerCapabilityState` into `CapabilityState`; they are separate
  vocabularies.

## 4. Current Findings

### 4.1 The deferred list, re-verified

The archived plan's Phase 4+ items, checked against the tree on
2026-11-22 and corrected on 2026-12-22:

| Deferred item | State now |
|---|---|
| `WorkflowRuntime` ABC | **absent** — 0 references fleet-wide |
| `CapabilityState` member `STATELESS` | **absent** — the only missing `CapabilityState` member |
| `CapabilityState` members `UNREACHABLE`, `LLM_SELECT` | **conflated premise** — not `CapabilityState` members. Reachability is a health concern modelled by `HealthStatus` (`mahavishnu/core/capabilities.py:78-81`, members `HEALTHY`, `DEGRADED`, `UNKNOWN`) and `Capability.health_ref` (`HealthRef`, :125-128, field at :141), both **unwired** today. Selection strategy is `SelectorStrategy` (:84-89, members `LEAST_LOADED`, `ROUND_ROBIN`, `CAPABILITY_SCORE`, `RANDOM`, `AFFINITY`); there is no `LLM_SELECT` member today. Neither belongs on `CapabilityState`. |
| `CapabilityState.deprecated_after` | **conflated premise** — `deprecated_after` is a field on `Capability`, not an enum member; it is absent today |
| `MultiAuthHandler` wiring in `capability_tools.py` | **not needed** — capability tools already gate via `@require_mcp_auth` + `RBACManager` (§4.4); `MultiAuthHandler` is HTTP/CLI auth |
| TTL / sensitivity lifecycle for a capability | **absent** — no capability carries a TTL |
| Per-engine dispatch for every engine | **done** — Phase 1 added `worker` on 2026-12-22; see §4.2 |
| `CapabilityState.INTERACTIVE` runtime handling | **done** — `INTERACTIVE = "interactive"` exists at `mahavishnu/core/capabilities.py:75`, and the archived plan's own note records it as added per spec §2 |

`CapabilityState` today has three members
(`mahavishnu/core/capabilities.py:72-75`): `EPHEMERAL`, `DURABLE`,
`INTERACTIVE`.

`WorkerCapabilityState` (`mahavishnu/workers/capabilities/_states.py:10`,
members `REGISTERED`, `CONFIGURED`, `READY`, `AVAILABLE`) is a separate
worker-readiness vocabulary consumed by the worker manager, CLI and health
code. It stays separate from `CapabilityState`.

### 4.2 One adapter type cannot run a node (resolved by Phase 1)

`AdapterType` (`mahavishnu/core/adapters/base.py:10-18`) has six members:
`prefect`, `agno`, `llamaindex`, `pydantic_ai`, `worker`, `hatchet`.

Before Phase 1 the conductor's per-engine dispatch table
(`mahavishnu/engines/emit_node_dispatch.py:336-342`) had five:
`prefect`, `llamaindex`, `agno`, `hatchet`, `pydantic_ai`. **`worker` had no
entry.** A DAG node whose `engine_id` was `worker` reached
`mahavishnu/core/conductor.py:192-200`, inside `emit_node()` (not `plan()`),
which is reached from `_dispatch_dag_waves()`:

```python
dispatch = _EMIT_NODE_DISPATCH.get(node.engine_id)
if dispatch is None:
    logger.warning(...)
    raise NotImplementedError(
        f"per-engine emit_node dispatch not registered for engine_id={node.engine_id!r}"
    )
```

That was a live `NotImplementedError` on a supported adapter type, reachable
from any DAG that names the worker engine. The `worker` engine is exactly
the one the worker-registry refactor introduced.

Phase 1 (2026-12-22) added `emit_worker_node`, registered `"worker"` in
`_EMIT_TABLE`, and added enum coverage. Note that `register()` still has no
production caller (tests only); Control Plane Phase 6
(`docs/plans/2026-11-01-control-plane-consolidation.md:2802-2806`) owns
wiring the registry and live MCP dispatch.

### 4.3 The fallback selector is a TODO, not a decision

`mahavishnu/core/conductor.py:105`:

```python
# Fallback strategies: TODO when pool telemetry is wired.
return max(candidates, key=lambda c: c.capability.cost_hint.estimated_seconds)
```

The fallback silently behaves as `CAPABILITY_SCORE`. The TODO covers three
strategies that fall through: `LEAST_LOADED`, `ROUND_ROBIN`, `AFFINITY`.
The comment says why it is unfinished, which is honest, but the behaviour is
indistinguishable from a deliberate choice — a caller selecting
`LEAST_LOADED` on a pool with no telemetry gets a capability-score ordering
and no signal that its selection was ignored. There is no "decision record"
field on `Candidate` today; `select_candidates()` returns a `Candidate`
(`mahavishnu/core/conductor.py:83-106`), and
`tests/unit/test_conductor_planner.py:125-144` pins the current fallback
for `LEAST_LOADED`.

### 4.4 The capability surface is already authenticated

`mahavishnu/mcp/tools/capability_tools.py` already gates its tools with
`@require_mcp_auth(rbac_manager=rbac_manager, required_permission=...)`:
`mahavishnu_resolve_capabilities` at ~:239-242 (`MCPPermission.READ`),
`mahavishnu_plan_capability` at ~:291-294 (`MCPPermission.WRITE`), and
`mahavishnu_execute_capability` at ~:359-362 (`MCPPermission.WRITE`). The
bootstrap's capability registration (`mahavishnu/mcp/bootstrap.py:925`)
passes `rbac_manager=getattr(server.app, "rbac_manager", None)`. The
unauthenticated path is already tested at
`tests/unit/mcp/test_capability_tools.py:228-244`, which asserts
`AUTH_REQUIRED`.

`MultiAuthHandler` (`mahavishnu/core/subscription_auth.py:150`) is the
HTTP/CLI request-auth handler used by `_main_cli.py` and
`mahavishnu/webhooks/router.py`. It is not the MCP tool auth gate.
REQ-CAPSTATE-003 and the former Phase 3 are withdrawn for this reason.

### 4.5 Nothing owns this

The archived plan's own Phase 4 was deferred and the plan was archived
without it being built. Control Plane Phase 6 consumes the Phase 1 emitter
and owns live dispatch/wiring; the remaining phases here (2, 4, 5) are not
covered elsewhere.

## 4.5 Requirements

Only `REQ-CAPSTATE-002` is declared in the frontmatter: it is the only
requirement whose Phase 1 marker has landed. The audit keeps a plan that
mixes live and dead requirements and orphans the dead ones (`compute_diff`
in `scripts/audit_requirements.py`), so `REQ-CAPSTATE-001`,
`REQ-CAPSTATE-004` and `REQ-CAPSTATE-005` stay in this section's map as
undeclared requirements. Each is redeclared in the frontmatter in the same
change that lands its marker, as the control-plane plan's §4.14 does.

- **REQ-CAPSTATE-001** — `CapabilityState` carries the states the
  capability registry can actually produce (today that is adding
  `STATELESS`; `UNREACHABLE` and `LLM_SELECT` are not `CapabilityState`
  members — see §4.1 and Phase 2).
- **REQ-CAPSTATE-002** — Every `AdapterType` has a registered per-engine
  node dispatch.
- **REQ-CAPSTATE-003** — *Withdrawn 2026-12-22.* The capability tools
  already authenticate through `@require_mcp_auth` + `RBACManager` (§4.4);
  `MultiAuthHandler` is HTTP/CLI auth and is not added to MCP tools.
- **REQ-CAPSTATE-004** — A capability carries a TTL and a deprecation date
  (`Capability` fields, not enum members).
- **REQ-CAPSTATE-005** — The conductor's fallback selection is explained
  rather than an unreachable TODO.

## 5. Implementation Phases

### Phase 1: Every adapter type can run a node

**Status:** implemented and committed 2026-12-22.

**Goal:** `AdapterType.WORKER` has a registered dispatch, so no supported
adapter type reaches `NotImplementedError`.

This phase owns the emitter, registry entry and enum-coverage test.
[Control Plane Phase 6](2026-11-01-control-plane-consolidation.md#phase-6-composition--engine-leg-and-worker-leg)
consumes the emitter and owns live MCP dispatch, sequencing, identity
and spans, plus the production wiring of `register()`. A registered emitter
alone does not change `planned` to `queued`.

**Tasks:**

1. [x] Implement `emit_worker_node` in
   `mahavishnu/engines/emit_node_dispatch.py`. It builds the task with the
   shared `worker_task_projection` from `mahavishnu/core/task_envelope.py`
   — the same projection `TaskEnvelope.for_adapter` uses for `worker` — so
   every top-level key `WorkerOrchestratorAdapter.execute` reads is
   supplied (`prompt`, `count`, `timeout`, `worker_type`, `task_type`,
   server-derived `permission_mode`), with `count=1` when `repos` is empty
   (`repos=()` is what the conductor passes). `_dispatch_with_envelope`
   returns the `NodeHandle` and flattens the worker adapter's dict results
   (keyed by worker id) into `io_out` entries keyed `result_<worker_id>`.
   Also updated the module docstring to "Six engines" and exported
   `emit_worker_node` in `__all__`.
2. [x] Register it under `"worker"` in `_EMIT_TABLE`.
3. [x] Add a test that every `AdapterType` member has an `_EMIT_TABLE`
   entry — a loop over the enum, so a seventh adapter added later fails
   the test rather than the production path. Added in
   `tests/unit/core/test_conductor_dispatch.py`, alongside a worker-node
   projection test and tests that exercise the real
   `WorkerOrchestratorAdapter` validation with empty repos and its dict
   result shape (plus the `ValueError` contract failure becoming a failed
   envelope).
4. [x] Stamp `# Implements: REQ-CAPSTATE-002`.

**Exit criteria:** `pytest tests/unit/core/test_conductor_dispatch.py -q`
passes with the enum-coverage test; no `AdapterType` member reaches
`conductor.py:198`.

#### Integration Contract — `emit_worker_node`

- **Fulfils**: `REQ-CAPSTATE-002`
- **Triggered from**: `mahavishnu/core/conductor.py:192-200` — the
  `_EMIT_NODE_DISPATCH` lookup inside `emit_node()`, reached from
  `_dispatch_dag_waves()` when a node's `engine_id` is `worker`.
- **Returns to / updates**: the `NodeHandle` the conductor awaits, whose
  `envelope_id` becomes the node's envelope in the workflow envelope
  chain.
- **Demonstrable by**: `pytest tests/unit/core/test_conductor_dispatch.py -q`
  covers the worker node producing a handle, the enum-coverage loop over
  all `AdapterType` members, and the real `WorkerOrchestratorAdapter`
  validation with empty repos and dict results;
  `pytest tests/unit/test_conductor_emit_flow.py -q` covers the
  end-to-end emit flow.
- **Rollback signal**: the conductor's warning
  `"per-engine emit_node dispatch not registered for engine_id='worker'"`
  appears in the log — the exact string `conductor.py:195` emits.
- **Observability added**: the worker envelope's `io_out` carries one
  entry per worker id (`result_<worker_id>`). The dispatch table's
  coverage is visible in the enum-coverage test.

### Phase 2: The capability state vocabulary matches reality

**Goal:** `CapabilityState` can express every state a capability can be
in, and the registry produces those states. The scope is `STATELESS` only.

**Tasks:**

1. Add `STATELESS` to `CapabilityState` (the capability holds no state
   between calls). Do **not** add `UNREACHABLE` or `LLM_SELECT` to
   `CapabilityState`: reachability belongs to the health vocabulary
   (`HealthStatus` at `mahavishnu/core/capabilities.py:78-81` and
   `HealthRef` at `mahavishnu/core/capabilities.py:125-141`, both unwired
   today — wiring them is a separate concern), and model-selection strategy
   belongs to `SelectorStrategy` at `mahavishnu/core/capabilities.py:84-89`.
   `deprecated_after` is a `Capability` field (Phase 4), not an enum member.
   `WorkerCapabilityState`
   (`mahavishnu/workers/capabilities/_states.py:10`) stays a separate
   vocabulary.
2. Name where `STATELESS` is *produced* — a registry that can never emit
   `STATELESS` has not added a state, it has added a word. The capability
   definitions/loader that construct stateless capabilities are the
   producer.
3. Stamp `REQ-CAPSTATE-001`.

**Exit criteria:** every `CapabilityState` member is produced by at least
one code path; a test asserts each member is reachable from the registry
or the loader.

#### Integration Contract — `CapabilityState`

- **Triggered from**: the capability registry/loader and the capability
  MCP tools' status reporting, which read a capability's current state.
- **Returns to / updates**: the `state` field of a capability in the
  registry and in the capability tools' payload.
- **Demonstrable by**: `pytest tests/unit/test_core_capabilities_schema.py -q`
  and `pytest tests/unit/test_capabilities_loader.py -q` assert the enum
  members are producible.
- **Rollback signal**: a capability reports a state the registry does not
  define — the loader/schema validation raises on an unknown state value.
- **Observability added**: the capability's state is visible per
  capability in the capability tools' payload, so an unreachable
  capability is named rather than counted.
- **Fulfils**: n/a — the phase would deliver the capability-state vocabulary requirement mapped in §4.5, which is deliberately kept out of the frontmatter `requirements:` list until its marker lands; no declared requirement is claimed.

### Phase 3: Withdrawn — capability tools already authenticate (2026-12-22)

**Goal:** none. This phase is withdrawn.

`mahavishnu/mcp/tools/capability_tools.py` already gates all three
protected tools with `@require_mcp_auth(rbac_manager=rbac_manager, ...)`
(~:239-242, ~:291-294, ~:359-362), wired from
`mahavishnu/mcp/bootstrap.py:925`, and
`tests/unit/mcp/test_capability_tools.py:228-244` already covers the
unauthenticated `AUTH_REQUIRED` rejection. `MultiAuthHandler`
(`mahavishnu/core/subscription_auth.py:150`) authenticates HTTP/CLI
requests and is not the MCP tool gate, so it is not added to the MCP
tools. REQ-CAPSTATE-003 is withdrawn; no code change is required.

### Phase 4: Capabilities expire

**Goal:** a capability carries a TTL and a deprecation date, and the
conductor honours them.

**Tasks:**

1. Add `deprecated_after` and a TTL field to the `Capability` model
   (`mahavishnu/core/capabilities.py:131-141`) — these are fields, not
   enum members. `idempotency_key` is already established elsewhere in
   the tree; if it is needed on the capability it is metadata alongside
   these fields.
2. There is no persistent capability registry or refresh path today;
   registrations are assembled on demand (e.g. `_all_registrations(settings)`
   in `capability_tools.py`). Interception therefore belongs in
   `conductor.resolve()` (`mahavishnu/core/conductor.py:54`), which builds
   `Candidate`s, and/or `select_candidates()` (`:83`), not in a registry
   refresh loop.
3. Have the selector/candidate resolution drop a capability whose TTL has
   elapsed or whose `deprecated_after` has passed, and report that it did
   so (e.g. in the candidate's `reason` or a skipped reason). Note that
   `tests/unit/test_conductor_planner.py:125-144` pins the current
   selector fallback.
4. Stamp `REQ-CAPSTATE-004`.

**Exit criteria:** a capability with an expired TTL or a passed
`deprecated_after` is not offered to the router, and the reason is
reported.

#### Integration Contract — capability TTL and deprecation

- **Triggered from**: `conductor.resolve()` (candidate construction) and
  `select_candidates()` (per-slot selection), plus the capability tools
  that call them. There is no persistent registry/refresh path.
- **Returns to / updates**: the `Capability` fields (`deprecated_after`,
  TTL) and the candidate list the selector receives.
- **Demonstrable by**: `pytest tests/unit/test_conductor_planner.py -q`
  and `pytest tests/unit/test_core_capabilities_schema.py -q` show an
  expired capability absent from candidates and the reason reported.
- **Rollback signal**: the routing candidate list drops to zero for
  capabilities that were selectable before the TTL landed — visible as
  "no candidates" in `resolve()`/the routing decision log.
- **Observability added**: the capability's remaining TTL and its
  deprecation date, in the capability model, so an expiring capability is
  visible before it expires.
- **Fulfils**: n/a — the phase would deliver the capability TTL requirement mapped in §4.5, which is deliberately kept out of the frontmatter `requirements:` list until its marker lands; no declared requirement is claimed.

### Phase 5: Explain the fallback

**Goal:** the conductor's fallback selection states what it does.

**Tasks:**

1. Replace the TODO at `mahavishnu/core/conductor.py:105` — it covers
   `LEAST_LOADED`, `ROUND_ROBIN` and `AFFINITY`, all of which currently
   fall through to `max(cost_hint.estimated_seconds)` — with the behaviour
   that is actually intended, and record it: either implement the
   pool-telemetry-backed fallback, or document the capability-score
   fallback as the deliberate choice for the no-telemetry case.
2. If it stays a fallback, make the selection say so. There is no
   "decision record" field on `Candidate` today (`select_candidates()`
   returns a `Candidate`); add an explicit field (or use `reason`) to
   name the strategy actually used so a caller reading `LEAST_LOADED` and
   receiving a capability-score ordering can tell that its selection was
   degraded, then update callers/tests.
3. Stamp `REQ-CAPSTATE-005`.

**Exit criteria:** no TODO in the selection path; the strategy actually
used is reported on the returned candidate.

#### Integration Contract — conductor fallback selection

- **Triggered from**: `mahavishnu/core/conductor.py` —
  `select_candidates()`, reached from `conductor.plan()` on every routing
  decision.
- **Returns to / updates**: the chosen `Candidate` and the strategy the
  selector used (via a new/updated field on `Candidate`; no decision
  record exists today).
- **Demonstrable by**: `pytest tests/unit/test_conductor_planner.py -q`
  covers the fallback (existing pinned test at :125-144) and asserts the
  reported strategy.
- **Rollback signal**: the reported strategy changes for routing
  decisions that did not change their input — visible in the candidate
  diff.
- **Observability added**: the strategy actually used, reported per
  routing decision.
- **Fulfils**: n/a — the phase would deliver the fallback-selection requirement mapped in §4.5, which is deliberately kept out of the frontmatter `requirements:` list until its marker lands; no declared requirement is claimed.

## 6. Required Code Changes

- [x] `mahavishnu/engines/emit_node_dispatch.py` — `emit_worker_node`,
  `"worker"` in `_EMIT_TABLE`, "Six engines" docstring,
  `__all__` export, dict-result flattening into `io_out`, and the worker
  adapter's `ValueError` contract failure captured as a failed envelope
  (scoped to the worker emitter)
- [x] `mahavishnu/core/task_envelope.py` — shared
  `worker_task_projection` used by both `TaskEnvelope.for_adapter` and
  `emit_worker_node`
- [x] `tests/unit/core/test_conductor_dispatch.py` — enum-coverage test
  over `AdapterType`, shared-projection test, and real-adapter validation
  plus dict-result tests
- [ ] `mahavishnu/core/capabilities.py` — `CapabilityState.STATELESS`;
  TTL and `deprecated_after` as `Capability` fields
- [ ] `mahavishnu/core/conductor.py` — expire/deprecate filtering in
  `resolve()`/`select_candidates()`; fallback selection for
  `LEAST_LOADED` / `ROUND_ROBIN` / `AFFINITY`
- [ ] `tests/unit/test_core_capabilities_schema.py` (and
  `tests/unit/test_capabilities_loader.py`)
- [ ] `tests/unit/test_conductor_planner.py`
- [ ] `tests/unit/test_conductor_resolver.py`
- [ ] `tests/unit/test_conductor_emit_flow.py` (regression coverage for
  the emit flow)
- ~~`mahavishnu/mcp/tools/capability_tools.py` — `MultiAuthHandler`~~
  withdrawn (§4.4); existing auth covered by
  `tests/unit/mcp/test_capability_tools.py`

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/core/test_conductor_dispatch.py -q` | pass, including the enum-coverage assertion and real worker adapter validation (Phase 1) | pytest output |
| `pytest tests/unit/core/test_task_envelope.py -q` | pass (shared worker projection) | pytest output |
| `pytest tests/unit/test_conductor_emit_flow.py -q` | pass | pytest output |
| `pytest tests/unit/test_conductor_planner.py -q` | pass | pytest output |
| `pytest tests/unit/test_conductor_resolver.py -q` | pass | pytest output |
| `pytest tests/unit/test_capabilities_loader.py -q` | pass | pytest output |
| `pytest tests/unit/test_core_capabilities_schema.py -q` | pass | pytest output |
| `pytest tests/unit/mcp/test_capability_tools.py -q` | pass (existing auth coverage) | pytest output |
| `python scripts/audit_requirements.py --json` | exits 1: 4 pre-existing `REQ-MCP-*` orphans from `2026-11-07-mcp-profile-groups-and-shared-llm-egress.md`, zero `REQ-CAPSTATE-*` orphans and zero phantoms (`REQ-CAPSTATE-002` referenced) | stdout JSON |
| `python scripts/audit_contract_requirements.py --baseline docs/audit-inventory/contract-requirements-baseline.json` | exits 0: 78 baselined findings, 0 new (Phase 4 and Phase 5 contract blocks renumbered to `#3`/`#4`; withdrawn Phase 3 entry removed) | stdout |
| `python scripts/audit_plan_citations.py` | zero findings for this plan; the two `symbol_off_target` violations (`rbac_manager`, `HealthRef`) are fixed | stdout |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Adding `CapabilityState` members breaks a consumer that switches exhaustively over the enum | medium | `rg` the fleet for `CapabilityState` matches before adding; add `STATELESS` with the same defaults the existing ones use; leave `UNREACHABLE`/`LLM_SELECT` out (§4.1) |
| Treating `WorkerCapabilityState` as the same vocabulary | medium | Keep `mahavishnu/workers/capabilities/_states.py` separate; do not merge it into `CapabilityState` |
| `emit_worker_node` duplicates logic the pool already has | medium | It delegates to `WorkerOrchestratorAdapter.execute` via `_dispatch_with_envelope`, building the task with the shared `worker_task_projection` from `core/task_envelope.py` (all six keys, `count=1` when `repos` is empty), and flattens the adapter's dict results keyed by worker id |
| Auth scope creep into MCP tools | low | Phase 3 withdrawn — capability tools already gate via `@require_mcp_auth` + `RBACManager`; `MultiAuthHandler` stays HTTP/CLI |

## 9. Decision Rule

Phase 1 shipped on 2026-12-22 and closed a live `NotImplementedError` on a
supported adapter type; it is independent of every other phase. Phases 2
and 4 are separable and each is independently useful. Phase 5 is the
cheapest and can ship at any point. Phase 3 is withdrawn (§4.4).

**The `WorkflowRuntime` ABC is out of scope.** It is part of the same
deferred phase, it is a larger change to the conductor's execution model
than anything else here, and it has no live symptom — the conductor's
`NodeSpec`/`NodeHandle` pair works today. It needs its own plan when
someone wants it, not a line in this one.

## Progress Log

### 2026-12-22 — Phase 1 shipped; plan re-verified and corrected

- Implemented `emit_worker_node` in
  `mahavishnu/engines/emit_node_dispatch.py` using the shared
  `worker_task_projection` from `mahavishnu/core/task_envelope.py` (all
  keys the worker adapter reads, `count=1` when `repos` is empty),
  registered `"worker"` in `_EMIT_TABLE`, corrected the module docstring to
  "Six engines", and exported the symbol in `__all__`.
- Added the `AdapterType` enum-coverage test and worker-node dispatch
  tests to `tests/unit/core/test_conductor_dispatch.py` (including real
  `WorkerOrchestratorAdapter` validation with empty repos and dict
  results); stamped `# Implements: REQ-CAPSTATE-002`.
- Corrected drifted premises against the tree: the conductor miss raise
  is in `emit_node()` at `mahavishnu/core/conductor.py:192-200`
  (reached via `_dispatch_dag_waves()`), and `register()` has no
  production caller (tests only; Control Plane Phase 6 owns wiring).
  Fixed validation-matrix test paths to their actual homes
  (`tests/unit/core/test_conductor_dispatch.py`,
  `tests/unit/test_conductor_planner.py`,
  `tests/unit/test_conductor_resolver.py`,
  `tests/unit/test_conductor_emit_flow.py`,
  `tests/unit/test_capabilities_loader.py`,
  `tests/unit/test_core_capabilities_schema.py`,
  `tests/unit/mcp/test_capability_tools.py`).
- Withdrew REQ-CAPSTATE-003 and Phase 3: capability tools already gate
  with `@require_mcp_auth` + `RBACManager`
  (`capability_tools.py` ~:239-242, ~:291-294, ~:359-362; bootstrap
  :922-926; existing test at `test_capability_tools.py:228-244`).
  `MultiAuthHandler` is HTTP/CLI auth (`core/subscription_auth.py`).
- Corrected Phase 2: only `STATELESS` belongs on `CapabilityState`;
  `UNREACHABLE` is a health concept (`HealthStatus`/`HealthRef` at
  `capabilities.py:78-81`, :125-141, unwired), `LLM_SELECT` belongs to
  `SelectorStrategy` (:84-89), `deprecated_after` is a `Capability` field,
  and `WorkerCapabilityState` stays separate.
- Corrected Phase 4: there is no persistent registry/refresh path;
  interception is `conductor.resolve()` / `select_candidates()`, with
  `tests/unit/test_conductor_planner.py:125-144` pinning the current
  fallback.
- Corrected Phase 5: the TODO covers `LEAST_LOADED`, `ROUND_ROBIN`,
  `AFFINITY`, and there is no "decision record" field today.
- Remaining: Phases 2, 4 and 5 (and their requirements 001, 004, 005).
  Plan remains `status: active`.

### 2026-12-22 — Ensemble-review fixes for Phase 1

- `emit_worker_node` now builds its task with the shared
  `worker_task_projection` in `mahavishnu/core/task_envelope.py`, the same
  projection `TaskEnvelope.for_adapter` uses for `worker`. It supplies
  `prompt`, `count`, `timeout`, `worker_type`, `task_type` and the
  server-derived `permission_mode`; with `repos=()` the count resolves to
  1 instead of the adapter's `len(repos) == 0`.
- `_dispatch_with_envelope` accepts the worker adapter's `results` dict
  (keyed by worker id) and flattens it into `io_out` entries keyed
  `result_<worker_id>`, leaving list results for the other five emitters
  unchanged. `ValueError`, the worker adapter's documented validation
  failure, is now in `_ADAPTER_EXECUTE_ERRORS`, so a contract failure is
  persisted as a failed envelope rather than escaping `asyncio.gather`.
- Tests in `tests/unit/core/test_conductor_dispatch.py` exercise the real
  `WorkerOrchestratorAdapter` with a stub manager: empty repos succeed
  with `count>=1` and `permission_mode` present, dict results land in the
  envelope, and a validation `ValueError` produces a failed envelope.
- Audit reconciliation: the frontmatter now declares only
  `REQ-CAPSTATE-002` (the shipped marker); `REQ-CAPSTATE-001`, `004` and
  `005` remain in §4.5 as undeclared until their markers land. `python scripts/audit_requirements.py --json` exits 1 with 4 pre-existing
  `REQ-MCP-*` orphans (same as `main`) and zero `REQ-CAPSTATE-*` orphans
  or phantoms; the Validation Matrix now says so instead of claiming a
  clean exit.

### 2026-12-22 — Second ensemble-review fixes for Phase 1

- Scoped `ValueError` tolerance to the worker emitter: `_ADAPTER_EXECUTE_ERRORS`
  is back to `(MahavishnuError,)` and `emit_worker_node` passes
  `_WORKER_ADAPTER_EXECUTE_ERRORS = (MahavishnuError, ValueError)` to
  `_dispatch_with_envelope`. An unrelated engine's `ValueError` propagates;
  the worker's validation `ValueError` still becomes a failed envelope. Added
  `test_emit_node_propagates_valueerror_from_non_worker_engine`.
- Added an autouse save/restore fixture in
  `tests/unit/core/test_conductor_dispatch.py` so the real-adapter tests'
  `register({"worker": adapter})` cannot leak a one-entry registry to later
  tests.
- Corrected plan citations: the capability bootstrap registration at
  `mahavishnu/mcp/bootstrap.py:925`, `HealthStatus` at
  `mahavishnu/core/capabilities.py:78-81`, and `HealthRef` at
  `mahavishnu/core/capabilities.py:125-141`. Updated the four
  `emit_node_dispatch.py` line citations in
  `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md` after the
  Phase 1 code moved.
- Updated `docs/audit-inventory/contract-requirements-baseline.json` for this
  plan's renumbered Integration Contract blocks (Phase 4 `#3`, Phase 5 `#4`)
  and dropped the withdrawn Phase 3 entry; the contract audit with baseline
  exits 0.

## References

- `docs/plans/.archive/2026-08-29-worker-registry-capability-refactor.md`
- `docs/plans/2026-11-01-control-plane-consolidation.md`
- `mahavishnu/core/capabilities.py`
- `mahavishnu/core/conductor.py`
- `mahavishnu/engines/emit_node_dispatch.py`
- `mahavishnu/core/adapters/worker.py`
- `mahavishnu/mcp/tools/capability_tools.py`
- `mahavishnu/workers/capabilities/_states.py`
