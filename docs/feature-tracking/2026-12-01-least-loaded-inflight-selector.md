---
name: least-loaded-inflight-selector
status: adopted
date: 2026-12-01
last_reviewed: 2026-12-01
owner: mahavishnu core
role: canonical
---

# Feature: least-loaded-inflight-selector

**Owner:** mahavishnu core
**Created:** 2026-12-01
**Last updated:** 2026-12-01
**Repo(s):** ~/Projects/mahavishnu

## Decision

- **2026-12-01:** the `LEAST_LOADED` pool selector measured pool
  *size* — the number of workers spawned — where the contract says
  *load* — the number of tasks in flight. The default router therefore
  preferred the smallest pool, deterministically. The selector now reads
  `_pool_inflight`, and ties are broken by rotation rather than by a
  static order, because a static tie-break makes "least loaded"
  degenerate into "sticky". Shipped in `a3fd85c02`; plan
  `docs/plans/2026-12-01-least-loaded-inflight-selector.md`.

## State — pick one

- [ ] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [x] **adopted** (in active use by ≥1 user/workflow/agent)

Adoption is claimed on the dispatch path: `LEAST_LOADED` is the
default pool-routing strategy (`mahavishnu/pools/manager.py:214`,
`mahavishnu/core/config.py:619`), so every route resolves through the
corrected selector.

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [x] Trigger path identified (who calls this, and from where)
- [x] Returns / state updates land in expected destination
- [x] End-to-end smoke check documented (one command that proves it works)
- [x] Observability hook in place (log/metric/trace)
- [x] Rollback signal defined

## Built (yes/no)

yes — `a3fd85c02`.

## Wired (yes/no)

yes.

- **Entry points**: `mahavishnu/pools/manager.py` —
  `_least_loaded_pick()`, reached by `_get_least_loaded_pool()` and by
  `_select_least_loaded_in_allowlist()`.
- **Trigger path**: `PoolManager.route_task()` → the selector branch at
  `manager.py:1237` → `_least_loaded_pick()`; reached by `mahavishnu
  pool route`, by the `pool_route_execute` MCP tool, and by the
  `mahavishnu-orchestrator` subagent.
- **Integration point**: the pool id chosen in
  `mahavishnu/pools/manager.py` — the task is dispatched into that
  pool's worker set.
- **End-to-end check**:
  `pytest tests/unit/pools/test_least_loaded_selector.py` — 12 tests
  covering load measurement and tie rotation. The property that
  matters: a saturated small pool must lose to an idle large pool.
- **Observability**: the chosen pool id is returned in the routing
  result and is visible in the pool metrics and the
  `pool:{pool_id}` WebSocket channel.
- **Rollback signal**: the selector tests failing on the
  saturated-small-pool case, or a routing distribution that keeps
  returning the same pool while several are idle — that is the
  static-tie-break signature.

## Blocker

None for the selector itself. The ADR-014 fallback path
(`_fallback_pool_id`) is deliberately *not* bounded by the operator's
pin policy, so it can still name a pool outside the allowlist; that is
its documented behaviour, not a regression from this change.

## Next action

Watch the routing distribution for a week and confirm the smallest pool
no longer wins by default. Owner: mahavishnu core, by 2026-12-08.

## Related

- Plan: `docs/plans/2026-12-01-least-loaded-inflight-selector.md`
- Integration contract: the phase blocks in that plan
- Audit evidence: `python scripts/audit_orphans.py` — no orphans in
  `mahavishnu/pools/manager.py`

## Session-Buddy

- Reflection ID: `01a231df60b7724c8f5f3af89cf81b55`
- Saved at: 2026-12-01
