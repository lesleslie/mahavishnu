---
status: complete
role: implementation
date: 2026-11-30
last_reviewed: 2026-12-18
superseded_by:
blocks_on: []
topic: pool-routing
requirements:
  - id: REQ-SIZEAWARE-001
    title: "A SIZE_AWARE pool selector weighs a pool's committed work by duration"
  - id: REQ-SIZEAWARE-002
    title: "A route request can state the expected duration of its task"
  - id: REQ-SIZEAWARE-003
    title: "A pool is marked busy while a task runs and released when it ends"
---

# Size-Aware Pool Selector

**Resume from validation, not implementation (2026-12-14).** The selector
landed on local `main` in `88e2756c6`. Re-run the verification below and
capture the two-pool acceptance evidence before closing this plan; do not
build a second selector. This is pool selection, not conductor candidate
selection in Capability Phase 4 Closure.

**Goal:** The router can weigh the work a pool is carrying by how long
that work is expected to take, so a long task is not handed to a pool
that is already running long work.

**Success signal:** two pools each running one task; the pool holding
the long task is not chosen for the next long task.

## 1. Outcome

`PoolSelector.SIZE_AWARE` picks the pool carrying the least expected
work. `route_task` and the `pool_route_execute` MCP tool accept an
optional `estimated_duration_seconds`, which is how a caller states
the size of what it is dispatching.

## 2. Goals

1. A selector that distinguishes "one long task" from "many short ones".
2. A route request that can state the expected duration of its task.
3. In-flight accounting that is exact: a pool is marked busy while a
   task runs and released when it ends, including when the task fails.

## 3. Non-Goals

- **Changing any existing selector.** `LEAST_LOADED`, `ROUND_ROBIN`,
  `RANDOM`, `AFFINITY` and `PEER_AFFINITY` keep their behaviour and
  their tests. This is additive.
- **Replacing `LEAST_LOADED`.** See §4.2 — the default selector's
  contract is a separate question with a separate blast radius.
- **Enforcing the estimate.** It is a scheduling hint. The task's own
  `timeout` still bounds the execution.
- **Persisting the accounting.** The counters are process-local and
  describe this process's in-flight work.

## 4. Current Findings

### 4.1 The source

Close.com's engineering write-up on orchestrated pytest workers
(https://making.close.com/posts/faster-ci-with-orchestrated-pytest-workers/)
reports cutting roughly 58,000 integration tests to about 2.5 minutes.
The mechanism is an orchestrator that hands batches to disposable
workers as they free up, with batches **sorted largest-first** so a
large batch is not claimed last and strands the remaining workers idle.

The transferable idea is the size ordering. Mahavishnu's router
dispatches one task at a time, so the analogue is not "sort the queue"
but "do not add a long task to a pool that is already carrying long
work".

### 4.2 A neighbouring finding, deliberately not fixed here

`PoolSelector.LEAST_LOADED` is documented as "Route to pool with fewest
**active** workers". The implementation selects on
`_pool_worker_counts`, which tracks `len(pool._workers)`
(`mahavishnu/pools/manager.py`, `_get_least_loaded_pool`), and
`pool._workers` is the set of *spawned* workers — it changes only when
a pool is scaled
(`mahavishnu/pools/mahavishnu_pool.py`, `_workers` is mutated only in
`scale`). Nothing tracks a busy worker: `MahavishnuPool.execute_task`
picks `next(iter(self._workers.keys()))` and never removes it.

So the default selector measures pool **size**, not load, and with two
pools of different sizes it deterministically prefers the smaller one.
The pool's own `health()` reports `active_workers == total_workers`
for the same reason.

This is a real divergence between the documented contract and the
implementation, but changing it alters routing behaviour fleet-wide and
would invalidate the nine integration tests in
`tests/integration/test_pool_routing.py` that drive the selection
through the worker-count heap. That is its own change with its own
review, not a rider on this one. The new in-flight accounting here is
the machinery such a change would need.

## 5. Design

**Two counters per pool**, both in `PoolManager`:

- `_pool_inflight[pool_id]` — the number of tasks running now.
- `_pool_committed_seconds[pool_id]` — the expected duration of those
  tasks. A task with a known duration contributes that; one without
  contributes `DEFAULT_TASK_ESTIMATE_SECONDS`, so the measure stays
  comparable across pools.

**The window is exact.** Both counters are incremented immediately
before `await pool.execute_task(task)` and decremented in a `finally`,
so a task that raises still releases its marker.

**Selection.** `SIZE_AWARE` takes the pool with the smallest committed
seconds, breaking ties on the in-flight count and then on pool size.
The tiebreaks make the choice deterministic when two pools carry the
same expected work.

**Why committed seconds rather than the estimate alone.** An estimate
that is the same for every pool cannot change which pool wins — adding
a constant to every candidate leaves the ordering untouched. The
estimate only becomes a routing signal once it is compared against
work a pool is *already* carrying, which is what the committed total
provides.

## 6. Integration Contract

| | |
|---|---|
| **Triggered from** | `mcp__mahavishnu__mahavishnu_pool_route_execute` with `pool_selector="size_aware"`, and `PoolManager.route_task(..., estimated_duration_seconds=...)` directly. The selector value resolves through the existing `_resolve_pool_selector`, which builds the enum from the wire string — no separate allowlist of selector strings to keep in sync. |
| **Returns to / updates** | The dispatch result is unchanged. `route_task` gains one optional keyword argument; `execute_on_pool` gains one optional keyword argument; `mahavishnu_pool_route_execute` gains one optional wire parameter. The routing-decision audit trail records `reason="size_aware"` in the existing `reason` field, so the choice is visible in the same place as every other selector's. |
| **Demonstrable by** | `tests/unit/pools/test_size_aware_selector.py`. It drives the real `PoolManager` and asserts the selection outcome: a pool holding a 600-second task loses to one holding a 1-second task even though both have exactly one task in flight. It also asserts the marker is released when a task raises. |
| **Rollback signal** | The selector is additive and the counters are inert unless `SIZE_AWARE` is selected. Removing the enum member, the dispatch branch and the two counters restores the previous behaviour exactly; no persisted state, no migration, no change to any other selector's routing. |
| **Observability added** | The existing routing-decision audit gains `reason="size_aware"`. The in-flight and committed-seconds totals are available on the manager for a health or metrics surface; they are not yet exposed over MCP, which is a deliberate omission for an additive first landing. |

## 7. Verification

- The new tests pass.
- The existing pool unit tests and `tests/integration/test_pool_routing.py`
  pass unchanged — the selector is additive, so no existing routing
  behaviour may move.
- `ty` reports no diagnostics on the changed modules.
- `crackerjack run -v -f` passes.

## 8. Risks

- **A caller that lies about the duration.** The estimate is a hint.
  A caller that understates its task size gets worse scheduling and
  nothing worse — the task still runs under its own timeout.
- **Counters drifting.** They are incremented and decremented in
  pairs around the same `await`, and a test asserts the release path
  when the task raises.
- **The estimate not reaching the manager.** It crosses three
  boundaries (MCP tool → dispatch helper → `route_task` →
  `execute_on_pool`), so a dropped keyword would silently degrade the
  selector to counting tasks. The unit test drives `execute_on_pool`
  directly, and the tool-level parameter is covered by the tool's own
  signature.
