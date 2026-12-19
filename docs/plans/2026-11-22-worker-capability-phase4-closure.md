---
status: active
role: implementation
kind: plan
date: 2026-11-22
last_reviewed: 2026-11-22
superseded_by:
blocks_on: []
topic: routing-composition
related_plans:
  - docs/plans/2026-11-01-control-plane-consolidation.md
requirements:
  - id: REQ-CAPSTATE-001
    title: "CapabilityState carries the states the capability registry can actually produce"
  - id: REQ-CAPSTATE-002
    title: "Every AdapterType has a registered per-engine node dispatch"
  - id: REQ-CAPSTATE-003
    title: "The capability surface authenticates through the fleet's MultiAuthHandler"
  - id: REQ-CAPSTATE-004
    title: "A capability carries a TTL and a deprecation date"
  - id: REQ-CAPSTATE-005
    title: "The conductor's fallback selection is explained rather than an unreachable TODO"
title: "Capability Phase 4 closure — the states, the dispatch, the auth and the TTL the worker registry deferred"
---

# Capability Phase 4 closure

## 1. Outcome

The capability registry can express every state a worker can be in, every
adapter type can run a node, the capability surface authenticates the way
the rest of the fleet does, and a capability can expire.

## 2. Goals

Close the four Phase 4+ items that
`docs/plans/.archive/2026-08-29-worker-registry-capability-refactor.md`
deferred and never built, plus the one live defect the deferral left
behind.

## 3. Non-Goals

- The `WorkflowRuntime` ABC. It was part of the deferred phase and is a
  larger refactor of the conductor's execution model than the other items
  here; it is named in §4.1 but it is not this plan's job. See §9.
- The `PEER_AFFINITY` selector. It exists (24 references) and is not
  broken.
- Per-engine dispatch for engines that already have one. Five of the six
  `AdapterType` members work today.

## 4. Current Findings

### 4.1 The deferred list, re-verified

The archived plan's Phase 4+ items, checked against the tree on
2026-11-22:

| Deferred item | State now |
|---|---|
| `WorkflowRuntime` ABC | **absent** — 0 references fleet-wide |
| `CapabilityState` members `STATELESS`, `UNREACHABLE`, `LLM_SELECT` | **absent** — 0 references fleet-wide |
| `CapabilityState.deprecated_after` | **absent** — 0 references |
| `MultiAuthHandler` wiring in `capability_tools.py` | **absent** — 0 references |
| TTL / sensitivity lifecycle for a capability | **absent** — no capability carries a TTL |
| Per-engine dispatch for every engine | **partly done** — see §4.2 |
| `CapabilityState.INTERACTIVE` runtime handling | **done** — `INTERACTIVE = "interactive"` exists at `mahavishnu/core/capabilities.py:75`, and the archived plan's own note records it as added per spec §2 |

`CapabilityState` today has three members
(`mahavishnu/core/capabilities.py:72-75`): `EPHEMERAL`, `DURABLE`,
`INTERACTIVE`.

### 4.2 One adapter type cannot run a node

`AdapterType` (`mahavishnu/core/adapters/base.py:10-18`) has six members:
`prefect`, `agno`, `llamaindex`, `pydantic_ai`, `worker`, `hatchet`.

The conductor's per-engine dispatch table
(`mahavishnu/engines/emit_node_dispatch.py:329-335`) has five:

```python
_EMIT_TABLE: dict[str, Any] = {
    "prefect": emit_prefect_node,
    "llamaindex": emit_llamaindex_node,
    "agno": emit_agno_node,
    "hatchet": emit_hatchet_node,
    "pydantic_ai": emit_pydanticai_node,
}
```

**`worker` has no entry.** A DAG node whose `engine_id` is `worker`
reaches `mahavishnu/core/conductor.py:192-199`:

```python
dispatch = _EMIT_NODE_DISPATCH.get(node.engine_id)
if dispatch is None:
    logger.warning(...)
    raise NotImplementedError(
        f"per-engine emit_node dispatch not registered for engine_id={node.engine_id!r}"
    )
```

That is a live `NotImplementedError` on a supported adapter type, reachable
from any DAG that names the worker engine. The `worker` engine is exactly
the one the worker-registry refactor introduced.

### 4.3 The fallback selector is a TODO, not a decision

`mahavishnu/core/conductor.py:105`:

```python
# Fallback strategies: TODO when pool telemetry is wired.
return max(candidates, key=lambda c: c.capability.cost_hint.estimated_seconds)
```

The fallback silently behaves as `CAPABILITY_SCORE`. The comment says why
it is unfinished, which is honest, but the behaviour is indistinguishable
from a deliberate choice — a caller selecting `LEAST_LOADED` on a pool
with no telemetry gets a capability-score ordering and no signal that its
selection was ignored.

### 4.4 The capability surface does not use the fleet's auth

`mahavishnu/mcp/tools/capability_tools.py` has no `MultiAuthHandler`
reference. Every other authenticated surface in the fleet does. The
capability tools are the ones that expose what the fleet can do and what
it costs.

### 4.5 Nothing owns this

The archived plan's own Phase 4 was deferred and the plan was archived
without it being built. No open plan in the 43 covers any of the above.

## 4.5 Requirements

- **REQ-CAPSTATE-001** — `CapabilityState` carries the states the
  capability registry can actually produce.
- **REQ-CAPSTATE-002** — Every `AdapterType` has a registered per-engine
  node dispatch.
- **REQ-CAPSTATE-003** — The capability surface authenticates through the
  fleet's `MultiAuthHandler`.
- **REQ-CAPSTATE-004** — A capability carries a TTL and a deprecation date.
- **REQ-CAPSTATE-005** — The conductor's fallback selection is explained
  rather than an unreachable TODO.

## 5. Implementation Phases

### Phase 1: Every adapter type can run a node

**Goal:** `AdapterType.WORKER` has a registered dispatch, so no supported
adapter type reaches `NotImplementedError`.

This phase owns the emitter, registry entry and enum-coverage test.
[Control Plane Phase 6](2026-11-01-control-plane-consolidation.md#phase-6-composition--engine-leg-and-worker-leg)
consumes the emitter and owns live MCP dispatch, sequencing, identity
and spans. A registered emitter alone does not change `planned` to `queued`.

**Tasks:**

1. Implement `emit_worker_node` in
   `mahavishnu/engines/emit_node_dispatch.py`, following the shape of the
   existing five: it submits the work to the worker pool and returns a
   `NodeHandle` carrying the envelope id.
2. Register it under `"worker"` in `_EMIT_TABLE`.
3. Add a test that every `AdapterType` member has an `_EMIT_TABLE`
   entry — a loop over the enum, so a seventh adapter added later fails
   the test rather than the production path.
4. Stamp `REQ-CAPSTATE-002`.

**Exit criteria:** `pytest tests/unit/core/test_conductor.py -q` passes
with the enum-coverage assertion; no `AdapterType` member reaches
`conductor.py:198`.

#### Integration Contract — `emit_worker_node`

- **Triggered from**: `mahavishnu/core/conductor.py:192` — the
  `_EMIT_NODE_DISPATCH` lookup, reached from `conductor.plan()` when a
  node's `engine_id` is `worker`.
- **Returns to / updates**: the `NodeHandle` the conductor awaits, whose
  `envelope_id` becomes the node's envelope in the workflow envelope
  chain.
- **Demonstrable by**: `pytest tests/unit/core/test_conductor.py -k worker -q`
  shows a `worker` node producing a handle rather than raising; and
  `pytest tests/unit/engines/ -q` passes.
- **Rollback signal**: the conductor's warning
  `"per-engine emit_node dispatch not registered for engine_id='worker'"`
  appears in the log — the exact string `conductor.py:196` emits.
- **Observability added**: none new. The dispatch table's coverage is
  visible in the enum-coverage test.

### Phase 2: The capability state vocabulary matches reality

**Goal:** `CapabilityState` can express every state a capability can be
in, and the registry produces those states.

**Tasks:**

1. Add the missing members with their meanings: `STATELESS` (the
   capability holds no state between calls), `UNREACHABLE` (the
   capability's backing service is not reachable), `LLM_SELECT` (the
   capability is a model selector rather than a callable).
2. For each new member, name where it is *produced* — a registry that
   can never emit `UNREACHABLE` has not added a state, it has added a
   word. The health probe that reports a capability's reachability is the
   natural producer of `UNREACHABLE`.
3. Stamp `REQ-CAPSTATE-001`.

**Exit criteria:** every `CapabilityState` member is produced by at least
one code path; a test asserts each member is reachable from the registry
or the health probe.

#### Integration Contract — `CapabilityState`

- **Triggered from**: the capability registry's health probe and the
  capability MCP tools' status reporting, which read a capability's
  current state.
- **Returns to / updates**: the `state` field of a capability in the
  registry and in the capability tools' payload.
- **Demonstrable by**: `pytest tests/unit/core/test_capabilities.py -q`
  asserts every enum member is producible.
- **Rollback signal**: a capability reports a state the registry does not
  define — the health probe raises on an unknown state value.
- **Observability added**: the capability's state is visible per
  capability in the capability tools' payload, so an unreachable
  capability is named rather than counted.

### Phase 3: Authenticate the capability surface

**Goal:** `capability_tools.py` authenticates the way the rest of the
fleet does.

**Tasks:**

1. Route the capability tools' auth check through `MultiAuthHandler`
   (`mahavishnu/core/auth.py`), the same way the other authenticated
   surfaces do.
2. Check what the capability tools currently do for auth and keep every
   existing behaviour that is stricter — this phase adds the fleet's
   handler, it does not relax anything.
3. Stamp `REQ-CAPSTATE-003`.

**Exit criteria:** an unauthenticated call to a capability tool is
rejected the same way an unauthenticated call to any other protected
surface is.

#### Integration Contract — `capability_tools.py` authentication

- **Triggered from**: every tool in `mahavishnu/mcp/tools/capability_tools.py`
  — the same auth gate the other authenticated surfaces call.
- **Returns to / updates**: the tool's auth decision — allow or reject —
  and the `MultiAuthHandler`'s own counters for accepted and rejected
  calls.
- **Demonstrable by**: `pytest tests/unit/mcp/tools/test_capability_tools.py -q`
  covers an unauthenticated call and an authenticated one.
- **Rollback signal**: `MultiAuthHandler`'s rejection counter climbs on
  calls that previously succeeded — the handler's own metric, per the
  auth handler's existing instrumentation.
- **Observability added**: the capability tools' auth decisions are
  counted by the same `MultiAuthHandler` counters as every other surface,
  so they stop being invisible.

### Phase 4: Capabilities expire

**Goal:** a capability carries a TTL and a deprecation date, and the
registry honours them.

**Tasks:**

1. Add `idempotency_key` and `deprecated_after` to the capability
   metadata — `idempotency_key` already appears 33 times in the tree
   elsewhere, so the field's shape is established; `deprecated_after` is
   new.
2. Add a TTL to the capability registration, and have the registry stop
   offering an expired capability to the router.
3. Have the selector drop a capability whose `deprecated_after` has
   passed, and report that it did so.
4. Stamp `REQ-CAPSTATE-004`.

**Exit criteria:** a capability with an expired TTL or a passed
`deprecated_after` is not offered to the router, and the reason is
reported.

#### Integration Contract — capability TTL and deprecation

- **Triggered from**: the capability registry's registration and refresh
  path, and the router's candidate selection.
- **Returns to / updates**: the registry's stored capability metadata —
  the TTL and `deprecated_after` fields — and the candidate list the
  selector receives.
- **Demonstrable by**: `pytest tests/unit/core/test_capabilities.py -k ttl -q`
  shows an expired capability absent from the candidate list.
- **Rollback signal**: the router's candidate count drops to zero for
  capabilities that were selectable before the TTL landed — visible as
  "no candidates" in the routing decision log.
- **Observability added**: the capability's remaining TTL and its
  deprecation date, in the registry's state, so an expiring capability is
  visible before it expires.

### Phase 5: Explain the fallback

**Goal:** the conductor's fallback selection states what it does.

**Tasks:**

1. Replace the TODO at `mahavishnu/core/conductor.py:105` with the
   behaviour that is actually intended, and record it: either implement
   the pool-telemetry-backed fallback, or document the capability-score
   fallback as the deliberate choice for the no-telemetry case.
2. If it stays a fallback, make the selection say so — the conductor's
   decision record should name the strategy it used, so a caller reading
   `LEAST_LOADED` and receiving a capability-score ordering can tell that
   its selection was degraded.
3. Stamp `REQ-CAPSTATE-005`.

**Exit criteria:** no TODO in the selection path; the strategy actually
used is recorded in the decision.

#### Integration Contract — conductor fallback selection

- **Triggered from**: `mahavishnu/core/conductor.py` — the candidate
  selection, reached from `conductor.plan()` on every routing decision.
- **Returns to / updates**: the chosen candidate and the strategy the
  selector used, in the conductor's decision record.
- **Demonstrable by**: `pytest tests/unit/core/test_conductor.py -k fallback -q`
  asserts the recorded strategy name.
- **Rollback signal**: the recorded strategy name changes for routing
  decisions that did not change their input — visible in the decision
  record diff.
- **Observability added**: the strategy actually used, recorded per
  routing decision.

## 6. Required Code Changes

- [ ] `mahavishnu/engines/emit_node_dispatch.py` — `emit_worker_node`
- [ ] `mahavishnu/core/capabilities.py` — new `CapabilityState` members,
  TTL, `deprecated_after`
- [ ] `mahavishnu/mcp/tools/capability_tools.py` — `MultiAuthHandler`
- [ ] `mahavishnu/core/conductor.py` — the fallback selection
- [ ] `tests/unit/core/test_conductor.py`
- [ ] `tests/unit/core/test_capabilities.py`
- [ ] `tests/unit/mcp/tools/test_capability_tools.py`

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/core/test_conductor.py -q` | pass, including the enum-coverage assertion | pytest output |
| `pytest tests/unit/core/test_capabilities.py -q` | pass | pytest output |
| `pytest tests/unit/mcp/tools/test_capability_tools.py -q` | pass | pytest output |
| `python scripts/audit_requirements.py --json` | every `REQ-CAPSTATE-*` referenced | stdout JSON |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Adding `CapabilityState` members breaks a consumer that switches exhaustively over the enum | medium | `rg` the fleet for `CapabilityState` matches before adding; add the members with the same defaults the existing ones use |
| The capability tools are currently unauthenticated on purpose | low | Phase 3 keeps every existing check and adds the fleet's handler; read the current auth path before changing it |
| `emit_worker_node` duplicates logic the pool already has | medium | Read `mahavishnu/pools/` before writing it — the pool's own submit path is the thing to reuse, not to re-implement |

## 9. Decision Rule

Phase 1 ships first and alone: it closes a live `NotImplementedError` on
a supported adapter type, and it is independent of every other phase.
Phases 2–4 are separable and each is independently useful. Phase 5 is the
cheapest and can ship at any point.

**The `WorkflowRuntime` ABC is out of scope.** It is part of the same
deferred phase, it is a larger change to the conductor's execution model
than anything else here, and it has no live symptom — the conductor's
`NodeSpec`/`NodeHandle` pair works today. It needs its own plan when
someone wants it, not a line in this one.

## References

- `docs/plans/.archive/2026-08-29-worker-registry-capability-refactor.md`
- `docs/plans/2026-11-01-control-plane-consolidation.md`
- `mahavishnu/core/capabilities.py`
- `mahavishnu/core/conductor.py`
