---
status: active
role: implementation
kind: plan
date: 2026-11-22
last_reviewed: 2026-11-22
superseded_by:
blocks_on: []
topic: mcp-design
requirements:
  - id: REQ-POOLHEALTH-001
    title: "mahavishnu_pool_health and /health report the same feed-state aggregates"
  - id: REQ-POOLHEALTH-002
    title: "The pool health surface reports per-pool feed state, not only a pool count"
  - id: REQ-POOLHEALTH-003
    title: "A parity test asserts the two health surfaces cannot drift"
title: "Pool health reports the canonical aggregate — pool_health and /health must agree"
---

# Pool health reports the canonical aggregate

## 1. Outcome

`mcp__mahavishnu__mahavishnu_pool_health` and the HTTP `GET /health`
route return the same feed-state aggregates. A caller polling either one
sees the same health story, and a parity test makes it impossible for them
to disagree again.

## 2. Goals

1. Make `mahavishnu_pool_health` serve the canonical aggregate, or serve
   it *alongside* its pool inventory.
2. Report the per-pool feed state, so a degraded pool is visible as a
   degraded pool rather than as a count.
3. Add a parity test, because the rule exists in `CLAUDE.md` and in
   `docs/decisions/mcp-backend-wiring-discipline.md` and nothing enforces
   it.

## 3. Non-Goals

- Changing what "healthy" means for a pool, or the pool manager's own
  `health_check()` — that stays a pool-inventory function.
- Changing the HTTP `/health` route. It already calls the canonical
  builder and is the reference implementation.
- The other fleet servers' health surfaces. Oneiric, akosha, session-buddy
  and crackerjack already share one aggregator between their route and
  their tool (verified 2026-11-22).

## 4. Current Findings

### 4.1 Two different health stories

`mahavishnu_pool_health` (`mahavishnu/mcp/tools/pool_tools.py:1666-1698`):

```python
@mcp.tool()
async def mahavishnu_pool_health() -> dict[str, Any]:
    """Get health status of all pools.

    Returns the pool manager's health document unchanged -- its
    ``status``, ``pools_active`` and ``pools`` keys keep their
    meaning and their values -- plus a banner-ready ``pool_summary``
    derived from the same live pool rows.
    ...
    """
    try:
        health = await pool_manager.health_check()
```

The tool has since grown a `pool_summary` of its own — the banner-ready
per-pool rollup the session-start banner formats — and the HTTP body
below has no counterpart for it. The two surfaces have drifted further
apart, not less.

`pool_manager.health_check()` (`mahavishnu/pools/manager.py:2128-2158`)
returns:

```python
{"status": overall_status, "pools_active": len(self._pools), "pools": pools_info}
```

The HTTP route (`mahavishnu/mcp/bootstrap.py:410-421`) builds its body
through a different path entirely:

```python
component_checks = await collect_component_checks(server)
body, status_code = build_mahavishnu_health_body(...)
```

`build_mahavishnu_health_body`
(`mahavishnu/core/health_aggregator.py:419`) is documented as *the*
canonical body:

> This is the single source of truth behind the HTTP `GET /health` route
> on the MCP server's port and the MCP `get_health` tool. Both surfaces
> used to be independent implementations: the route hand-rolled a check
> set from the signer / plan-index / sweeper feeds and never called the
> canonical aggregator, while the tool called
> `aggregate_mahavishnu_health`. One process could therefore answer HTTP
> 200 `"ok"` and MCP 503 `"degraded"` at the same instant. Per
> `docs/decisions/mcp-backend-wiring-discipline.md` that disagreement is
> a bug.

That decision was applied to the route and to `get_health`. It was never
applied to `mahavishnu_pool_health`, which is a fourth surface.

### 4.2 The repo's own contract names this tool explicitly

`CLAUDE.md`, under "Mahavishnu-specific guidance":

> `mcp__mahavishnu__mahavishnu_pool_health` and `/health` must both
> surface the same feed-state aggregates; disagreement between them is a
> bug.

And `docs/decisions/mcp-backend-wiring-discipline.md` §1:

> Every Bodai MCP server's `/health` endpoint MUST: aggregate the state of
> every data feed (`feed.state ∈ {healthy, degraded, dead}`); return 200 +
> `{"status": "ok", "feeds": {...}}` only when all feeds are `healthy`;
> return 503 + `{"status": "degraded", "feeds": {...}}` when any feed is
> not `healthy`.

`mahavishnu_pool_health` returns none of the feed states, carries no
`feeds` key, and — being an MCP tool rather than a route — never signals
degradation through a 503. A client that polls it learns how many pools
exist, not whether any feed is producing.

### 4.3 The failure mode this shape enables

The decision's own motivating case: "a Bodai MCP server can pass all
tests, return 200 OK on `/health`, and register N tools, while being
functionally empty." A pool surface that reports `{"status": "healthy", "pools_active": 3}` while a feed behind those pools is dead is the same
illusion in a smaller window.

### 4.4 No open plan owns this

The 43 open work items contain no plan for the pool-health surface. The
closest, `docs/plans/2026-11-19-fleet-standardisation.md`, discusses
health-envelope *shape* generally but not this split.

## 4.5 Requirements

- **REQ-POOLHEALTH-001** — `mahavishnu_pool_health` and `/health` report
  the same feed-state aggregates.
- **REQ-POOLHEALTH-002** — The pool health surface reports per-pool feed
  state, not only a pool count.
- **REQ-POOLHEALTH-003** — A parity test asserts the two health surfaces
  cannot drift.

## 5. Implementation Phases

### Phase 1: Give the pool manager a feed-state view of each pool

**Goal:** `pool_manager.health_check()` can report a feed state per pool,
so the pool surface carries the same kind of state the canonical
aggregator carries.

**Tasks:**

1. For each pool, resolve a feed state from the pool's own health data:
   `healthy` when the pool's workers are ready and its feeds report
   healthy, `degraded` when some are not, `dead` when the pool has no
   reachable worker. Reuse the existing feed-state vocabulary — do not
   invent a second one.
2. Include the resolved state in each entry of `pools_info`, and derive
   `overall_status` from the per-pool states rather than only from the
   `failed`/`unhealthy` string today
   (`mahavishnu/pools/manager.py:2144-2153`).
3. Stamp `REQ-POOLHEALTH-002`.

**Exit criteria:** `pool_manager.health_check()` returns a feed state for
every pool, and a pool whose worker is unreachable reports `degraded` or
`dead` rather than being counted as healthy.

#### Integration Contract — `PoolManager.health_check`

- **Triggered from**: `mahavishnu_pool_health` (`mcp/tools/pool_tools.py:1667`),
  `mahavishnu_pool_list` and `mahavishnu_pool_monitor`; and the pool
  health feed that `collect_component_checks` reads.
- **Returns to / updates**: the `pools` list and the `status` key of the
  pool-manager health dict, which the pool feed and the pool MCP tools
  both consume.
- **Demonstrable by**: `pytest tests/unit/pools/ -k health -q` shows the
  per-pool state; and a test that constructs a pool with an unreachable
  worker and asserts its state is not `healthy`.
- **Rollback signal**: the pool health feed's `feed.state` drops to
  `degraded` on every poll — visible in the feed's own state, and in
  `/health`'s `worst_status`.
- **Observability added**: each pool's resolved feed state, in the pool
  health payload, so a degraded pool is named rather than counted.

### Phase 2: Serve the canonical aggregate from the pool surface

**Goal:** `mahavishnu_pool_health` reports the same feed-state aggregates
as `/health`.

**Tasks:**

1. Change `mahavishnu_pool_health` to call
   `build_mahavishnu_health_body` — the same function the HTTP route
   calls — and merge the pool inventory into its result, rather than
   replacing it. The tool keeps its pool detail; it gains the canonical
   status and feed states.
2. Decide the degraded signal. The canonical builder returns
   `(body, status_code)`, where the status code is 503 when a feed is
   degraded. An MCP tool has no status code, so the degraded state must
   be legible in the payload: the tool's `status` key carries the
   canonical `ok`/`degraded` value. Record the choice in the tool's
   docstring so a caller knows to read `status`, not to infer from
   `pools_active`.
3. Stamp `REQ-POOLHEALTH-001` on the tool.

**Exit criteria:** `mahavishnu_pool_health` and `GET /health` return the
same `status` value and the same `feeds` map, in the same process, at the
same moment.

#### Integration Contract — `mahavishnu_pool_health`

- **Triggered from**: the MCP client calling
  `mcp__mahavishnu__mahavishnu_pool_health`; and the pool health feed,
  which the canonical aggregator reads.
- **Returns to / updates**: the tool's return payload — now the canonical
  body plus the pool inventory under a `pools` key — and the pool health
  feed's `feed.state`.
- **Demonstrable by**: `pytest tests/unit/mcp/tools/test_pool_tools.py -q`
  asserts the tool's `status` equals the canonical builder's status for
  the same `component_checks`; and
  `pytest tests/integration/test_pool_bootstrap_e2e.py -q` passes.
- **Rollback signal**: the pool health feed reports `degraded` while
  `/health` reports `ok` — the two surfaces disagreeing, which is the
  exact condition this phase removes and the parity test in Phase 3
  catches.
- **Observability added**: the canonical `feeds` map on the pool surface,
  so a caller polling pools learns which feed is producing.

### Phase 3: Enforce the parity

**Goal:** the two surfaces cannot drift.

**Tasks:**

1. Add a parity test that, in one process, calls the canonical builder
   and the pool tool with the same `component_checks` and asserts the
   `status` values and `feeds` maps are equal. Put it in
   `tests/unit/mcp/tools/test_pool_tools.py`.
2. Add an integration assertion to
   `tests/integration/test_ci_gates.py`: `/health` and
   `mahavishnu_pool_health` report the same `worst_status`/`status`.
3. Stamp `REQ-POOLHEALTH-003`.

**Exit criteria:** breaking the parity — by changing the pool tool to
compute its own status — fails a test.

#### Integration Contract — the parity test

- **Triggered from**: the pytest run of
  `tests/unit/mcp/tools/test_pool_tools.py` and the CI-gate suite.
- **Returns to / updates**: nothing persistent — the assertion is the
  deliverable.
- **Demonstrable by**: `pytest tests/unit/mcp/tools/test_pool_tools.py -k parity -q`
  passes; and deleting the canonical call from the pool tool fails it.
- **Rollback signal**: non-zero exit from the parity test in the pytest
  run, naming the two mismatched fields.
- **Observability added**: none. A test-only deliverable — its failure
  message is the signal.

## 6. Required Code Changes

- [ ] `mahavishnu/pools/manager.py` — per-pool feed state
- [ ] `mahavishnu/mcp/tools/pool_tools.py` — canonical aggregate
- [ ] `tests/unit/mcp/tools/test_pool_tools.py` — parity test
- [ ] `tests/integration/test_ci_gates.py` — parity assertion

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/mcp/tools/test_pool_tools.py -q` | pass, including the parity test | pytest output |
| `pytest tests/integration/test_pool_bootstrap_e2e.py -q` | pass | pytest output |
| `mcp__mahavishnu__mahavishnu_pool_health` | `status` matches `GET /health` | tool payload vs HTTP body |
| `pytest tests/integration/test_ci_gates.py -q` | pass | pytest output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Adding a canonical status to the pool tool breaks a caller that reads `pools_active` as a health signal | medium | The pool inventory stays in the payload under `pools`; `pools_active` keeps its meaning. Grep the fleet for `pools_active` consumers before changing anything |
| The pool manager's `health_check()` is called on a hot path and the per-pool state resolution is expensive | low | Resolve state from data the pool already holds; do not probe workers again |
| `build_mahavishnu_health_body` needs arguments the MCP tool does not have | medium | The builder's parameters are all optional with defaults; supply `component_checks` from the same collector the route uses |

## 9. Decision Rule

Phases 1 and 3 ship together and are independently valuable: Phase 1 makes
the pool inventory honest, Phase 3 stops the surfaces diverging again.
Phase 2 is the change that makes the two surfaces agree. If Phase 2 has to
be cut for scope, cut it *after* Phase 1 — never after Phase 3, because
Phase 3's parity assertion would then fail on arrival.

## References

- `docs/decisions/mcp-backend-wiring-discipline.md` §1
- `CLAUDE.md` — "MCP backend wiring discipline (Bodai-wide)"
- `mahavishnu/core/health_aggregator.py`
- `docs/plans/2026-11-07-mcp-tool-disambiguation.md`
