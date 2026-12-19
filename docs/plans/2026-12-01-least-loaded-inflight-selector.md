---
status: complete
role: implementation
date: 2026-12-01
last_reviewed: 2026-12-18
superseded_by:
blocks_on: []
topic: pool-routing
requirements:
  - id: REQ-LEASTLOADED-001
    title: "LEAST_LOADED selects the pool with the fewest tasks in flight"
  - id: REQ-LEASTLOADED-002
    title: "Ties break round-robin among equally-least-loaded pools"
  - id: REQ-LEASTLOADED-003
    title: "The allowlist fallback selects on the same load measure"
---

# Least-Loaded Selects On Load, Not Size

**Resume from validation, not implementation (2026-12-14).** In-flight
selection landed on local `main` in `a3fd85c02`. Check the validation
matrix against the shipped implementation and record any missing evidence
before closing the plan. This does not deliver the conductor's separate
capability selection work.

**Goal:** The default router sends a task to the pool with the fewest
tasks running in it, not to the pool with the fewest workers.

**Success signal:** a saturated two-worker pool loses to an idle
eight-worker pool when the router chooses between them.

## 1. Outcome

`PoolSelector.LEAST_LOADED` measures load. Two pools, one carrying two
tasks in flight and one idle, route the next task to the idle one — and
the result does not depend on which pool happens to be smaller.

## 2. Goals

1. The selector counts tasks in flight per pool and picks the fewest.
2. A tie does not resolve to the same pool every time.
3. The allowlist fallback path measures load the same way the main path
   does.
4. The enum docstring says what the selector actually measures.

## 3. Non-Goals

1. **Capacity-weighted selection** (in-flight ÷ pool capacity). The
   capacity of a pool is not reliably knowable — `SessionBuddyPool` is
   fixed at three workers whatever the config says, and `RunPodPool` is
   serverless — so a utilisation denominator would be wrong for some
   pools. A pool that reports its true capacity is a separate change.
2. **Idle-worker selection inside a pool.** `MahavishnuPool.execute_task`
   dispatches to `next(iter(self._workers.keys()))` — always the first
   worker id — so a pool's workers are not individually loadable. That
   is a separate defect in the pool, not in the router.
3. **A truthful `PoolMetrics.active_workers`.** The field is
   `len(self._workers)`, the count of spawned workers. Changing a
   published metrics field is a breaking change to the metrics contract.

## 4. Current Findings

Read from source on 2026-12-01.

- `PoolSelector.LEAST_LOADED`'s docstring promises "fewest **active**
  workers" (`mahavishnu/pools/manager.py:60`). The same class's
  `SIZE_AWARE` docstring says "Where LEAST_LOADED counts **tasks**"
  (`manager.py:64`). The two contradict each other, and the
  implementation matches neither.
- `_get_least_loaded_pool()` (`manager.py:542`) selects on
  `self._pool_worker_counts[pool_id]`. That is set to the spawn count
  (`manager.py:484`) and refreshed only from `len(pool._workers)`
  (`manager.py:991`) — and `pool._workers` is mutated only by `scale()`.
  It is the count of *spawned* workers, never a busy count.
- `_select_least_loaded_in_allowlist()` (`manager.py:733`) has the same
  defect. It is the fallback ADR-014 requires when a peer-model or
  affinity hint is discarded, so the fallback and the main path must
  agree.
- The pool layer has no busy-worker notion to fall back on:
  `PoolMetrics.active_workers` is `len(self._workers)`
  (`mahavishnu_pool.py:712`), and `MahavishnuPool.execute_task` picks
  `next(iter(self._workers.keys()))` — always the first worker id,
  under a comment reading "Get first available worker".

**Reproduced, not inferred.** With a two-worker pool carrying two tasks
in flight and an eight-worker pool idle, `_get_least_loaded_pool()`
returned the saturated two-worker pool.

**Blast radius.** 48 test functions across four files mention the
selector. Only about nine assert *which pool wins* — the semantic
contract — and about eight test the worker-count heap as a data
structure, which this change retires. The rest are incidental: the
enum's string value, a fallback comment, a persist-decision test.

## 4.5 Requirements

- **REQ-LEASTLOADED-001** — LEAST_LOADED selects the pool with the fewest
  tasks in flight.
- **REQ-LEASTLOADED-002** — ties break round-robin among the
  equally-least-loaded pools, so an idle fleet spreads work instead of
  piling it onto one pool.
- **REQ-LEASTLOADED-003** — the allowlist fallback selects on the same
  load measure as the main path.

## 5. Implementation Phases

### Phase 1: The selector measures load

**Goal:** `_get_least_loaded_pool()` and
`_select_least_loaded_in_allowlist()` select on tasks in flight.

**Tasks:**

1. Write the failing tests first: a saturated small pool must lose to an
   idle large pool; the allowlist fallback must agree.
2. Replace the worker-count comparison with the in-flight comparison.
3. Retire the worker-count heap from the selection path.

**Exit criteria:** the new tests fail against the current code with the
expected assertion, then pass; the routing behaviour is unchanged for
every other selector.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `PoolManager.route_task` (`manager.py:1220`) with
  `pool_selector=PoolSelector.LEAST_LOADED`, and
  `_select_least_loaded_in_allowlist` (`manager.py:708`) reached from
  the ADR-014 peer-affinity and affinity fallbacks.
- **Returns to / updates**: the pool id returned to `route_task`, which
  dispatches the task to that pool via `execute_on_pool`.
- **Demonstrable by**:
  `pytest tests/unit/pools/test_least_loaded_selector.py -k saturated`
- **Rollback signal**: a `route_task` decision whose `reason` is
  `least_loaded` but whose pool is not the least-loaded one — logged by
  the routing decision record; revert on any occurrence.
- **Observability added**: the routing decision's `reason` field
  (`least_loaded`) already names the selector that chose; the in-flight
  count it selected on is added to that record.
- **Fulfils**: REQ-LEASTLOADED-001, REQ-LEASTLOADED-003

### Phase 2: Ties spread instead of sticking

**Goal:** when several pools carry the same load, the choice rotates
across them rather than always resolving to the same pool.

**Tasks:**

1. Write the failing test: two idle pools, N successive routes, both
   pools are chosen.
2. Break ties round-robin over the equally-least-loaded set.

**Exit criteria:** the tie test fails before the change and passes
after; the selection remains deterministic within a single call.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `PoolManager.route_task` (`manager.py:1220`).
- **Returns to / updates**: the rotation cursor on `PoolManager`, and
  the pool id returned to `route_task`.
- **Demonstrable by**:
  `pytest tests/unit/pools/test_least_loaded_selector.py -k tie`
- **Rollback signal**: routing decisions that repeat the same pool
  across consecutive idle dispatches — visible in the routing decision
  record; revert on any occurrence.
- **Observability added**: the routing decision record names the
  selector; the tied candidate count is added to it.
- **Fulfils**: REQ-LEASTLOADED-002

### Phase 3: The contract says what the code does

**Goal:** the enum's docstrings describe the selector accurately.

**Tasks:**

1. Correct `PoolSelector.LEAST_LOADED`'s docstring to name the measure
   it uses and the tie-break.
2. Correct `PoolSelector.SIZE_AWARE`'s docstring, which already
   describes the intended behaviour correctly, to match the shipped
   wording.
3. Update `docs/ROUTING_GUIDE.md` and `docs/pools/POOL_REFERENCE.md`.

**Exit criteria:** the docs describe the shipped behaviour; no doc
mentions "active workers" for this selector.

#### Integration Contract ← REQUIRED for every deliverable in this phase

- **Triggered from**: `PoolSelector` docstring rendering, and the two
  routing documents.
- **Returns to / updates**: `mahavishnu/pools/manager.py`,
  `docs/ROUTING_GUIDE.md`, `docs/pools/POOL_REFERENCE.md`.
- **Demonstrable by**: `grep -rn "active workers" mahavishnu/ docs/`
  returns nothing for this selector.
- **Rollback signal**: documentation drift is itself the signal — the
  doc-audit sweep.
- **Observability added**: none; documentation-only.
- **Fulfils**: REQ-LEASTLOADED-001

## 6. Required Code Changes

- [x] `mahavishnu/pools/manager.py` — selection on in-flight count; round-robin tie-break; docstrings
- [x] `tests/unit/pools/test_least_loaded_selector.py` — new tests
- [x] `tests/unit/test_pool_manager.py` — selection assertions updated
- [x] `tests/unit/test_pool_manager_coverage.py` — selection assertions updated; heap-mechanics tests retired
- [x] `tests/unit/test_pools.py` — selection assertion updated
- [x] `tests/integration/test_pool_routing.py` — heap-mechanics tests replaced with load-mechanics tests
- [x] `docs/ROUTING_GUIDE.md`, `docs/pools/POOL_REFERENCE.md`

### 6.1 Tests rewritten for a reason other than the heap

Three assertions named a specific pool that the old size-based
heuristic happened to pick. Their stated intent was about something
else, and rewriting them to assert that intent kept the coverage while
dropping the incidental pool identity.

- `test_working_directory_routing.py::test_a_task_without_a_directory_is_unaffected`
  asserted that the "plain" pool won over the working-directory-capable
  one. The intent was that the *capability* is not a tiebreaker, so it
  now asserts that both pools are chosen over successive routes.
- `test_caller_pool_allowlist.py::test_the_wire_caller_kind_cannot_select_the_policy`
  asserted that the fallback landed on `pool_a`. The fallback is
  deliberately *not* bounded by the operator's pin policy
  (`_fallback_pool_id`'s docstring), so which pool it lands on was
  always the server's own choice; the old code picked `pool_a` only
  because it was smaller. The test now asserts the routing **reason** —
  the refusal reason, the same for every `caller_kind` — which is the
  observable the test was actually about.
- `tests/unit/pools/test_queueing_scorer.py` builds a manager with
  `PoolManager.__new__`, bypassing `__init__`, so it needed the new
  in-flight counters set by hand.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/pools/test_least_loaded_selector.py` | all pass | test output |
| `pytest tests/unit/test_pool_manager.py tests/unit/test_pool_manager_coverage.py tests/unit/test_pools.py tests/integration/test_pool_routing.py tests/unit/pools/` | all pass | test output |
| `pytest tests/unit` | no new failures | test output |
| `crackerjack run -v -f` | 18/18 hooks, 0 issues | gate output |
| `python scripts/audit_orphans.py` | no new orphans | audit output |

### 7.1 Pre-existing failures, not caused by this change

The full unit suite reports three failures in files this change does not
touch, verified against the working tree rather than inferred:

- `tests/unit/test_absolute_path_leaks.py` — eight tracked files carry
  absolute home paths; none of them is in this change.
- `tests/unit/test_registry_sync.py::TestLegacyFileRetired` —
  `docs/schemas/topic-vocabulary-v1.md` references a retired manifest.
- `tests/unit/test_routing_corpus.py::test_the_window_is_relative_to_now`
  — a window relative to the current clock.

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The change alters fleet-wide routing, so a pool that used to get everything now sometimes does not | Certain | That is the point; the routing decision record names the selector so the effect is visible |
| A tie-break that is not round-robin reintroduces concentration | Medium | A test asserts both pools are chosen across idle dispatches |
| `_pool_inflight` is not incremented on every task path | Low | `_mark_pool_busy` sits immediately around `await pool.execute_task(task)` in `execute_on_pool`, the single path `route_task` uses |

## 9. Decision Rule

Done when: a saturated small pool loses to an idle large pool; idle
pools rotate; the allowlist fallback agrees with the main path; the
docstrings match the code; the gate is green. The retired heap is
removed rather than left as dead machinery.
