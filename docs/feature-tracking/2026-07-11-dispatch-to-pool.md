---
name: dispatch-to-pool
status: deferred
date: 2026-07-11
last_reviewed: 2026-11-29
owner: mahavishnu core
role: superseded
superseded_by: docs/plans/.archive/2026-10-30-task-workflow-backlink.md
scope: "Superseded — the dispatch_to_pool surface no longer exists. The task-to-workflow dispatch edge replaced it."
---

# Feature: dispatch-to-pool

**Owner:** mahavishnu core
**Created:** 2026-07-11
**Last updated:** 2026-11-22
**Repo(s):** ~/Projects/mahavishnu

## Decision

- **2026-09-25:** `decision: deferred` — the local MCP substrate, then on the
  retired port `http://localhost:8683` (the substrate default has since moved
  to `http://localhost:8680/mcp`, Mahavishnu's own MCP server),
  is unreachable in this dev environment (`MCPStateBackend.probe()` returns
  `False`; emits log line `MCP unavailable — state persistence disabled` before
  returning). Per Task 1 of the 2026-09-25 clone-refactor wire-up plan, this
  surface failure does **not** block Task 1; full structured probe
  (`try_put_with_log_context`) is deferred to Task 2 Step 1 where it will run
  against the new symbols. Task 1's gate is "is the substrate reachable at
  all" — answer is currently `False`, expected to flip to `True` once the
  dev-env's MCP substrate is started. No code change required; the feature
  is still un-built per the State checklist below.
- **2026-11-22: superseded, not deferred.** The deferral above was decided
  against a surface that no longer exists — `dispatch_to_pool` has **no
  occurrences in live code** under `mahavishnu/`; the last live references
  were removed in `59726f259` ("fix(agents): drop the stale
  dispatch_to_pool reference"), and only `CHANGELOG.md` history remains.
  The capability was not deferred for a quarter and then built: it was
  **replaced**. The task→workflow dispatch edge is its successor —
  `docs/plans/.archive/2026-10-30-task-workflow-backlink.md` — which reaches the pool
  through `dispatch_workflow_async` (`mahavishnu/core/workflow_execution.py:625`)
  and `mcp__mahavishnu__mahavishnu_tasks_handoff_to_workflow`, rather than
  through a direct pool call from a task.
  The 2026-09-25 deferral and the checklist below are retained as history.
  This entry is closed.

## State — pick one

- [ ] **built** (code merged, no callers wired)
- [ ] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

None of the three applies: the surface was removed, not left unwired.

**Corrected 2026-11-29.** The frontmatter status was `complete` — a
**plan-lifecycle** value, which is not one of this store's four
(`built | wired | adopted | deferred` — see
`docs/schemas/document-frontmatter-v1.md` § "The `docs/feature-tracking/`
store"). This entry is not built and not wired (both answers below are
`no`), so `built` and `wired` would be false, and `adopted` is
excluded by the same paragraph. `deferred` is the only legal value the
body supports: the code was deliberately not built, and the reason —
replacement by the task→workflow dispatch edge — is recorded above and
in `superseded_by`. The `role: superseded` key carries the *why*; the
`status:` key carries the store's own axis.

## Wiring checklist

- [ ] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [ ] Trigger path identified (who calls this, and from where)
- [ ] Returns / state updates land in expected destination
- [ ] End-to-end smoke check documented (one command that proves it works)
- [ ] Observability hook in place (log/metric/trace)
- [ ] Rollback signal defined

## Built (yes/no)

no

## Wired (yes/no)

no

## Trigger path

New `mcp__mahavishnu__dispatch_to_pool(prompt=..., caller_kind="ultracode", parent_session_id="ses_abc", async_callback=True)` MCP tool (registered in `mahavishnu/mcp/tools/pool_tools.py`). Also extended on existing `pool_route_execute` to forward `caller_kind` and `parent_session_id`.

## Integration point

Extends `PoolManager.route_task` (`mahavishnu/pools/manager.py:460-512`) with `caller_kind` and `parent_session_id` parameters. New per-caller quota tracking via `_caller_quota: dict[str, _QuotaState]` in `PoolManager.__init__`. New durable key-value prefix `workflow-results/{workflow_id}/` for async-callback results.

## End-to-end check

`pytest tests/unit/test_pool_tools.py::test_dispatch_to_pool_async_callback_returns_workflow_id -v` — assert that calling `dispatch_to_pool(..., async_callback=True)` returns `{"workflow_id": "...", "status": "queued"}` immediately and that the durable key-value store has a corresponding record.

Plus integration: from an ultracode subagent, call `dispatch_to_pool(prompt="...", caller_kind="ultracode", parent_session_id="ses_abc", async_callback=True)` and verify the response contains `workflow_id` and that the durable key-value store has a `routing-decisions/{workflow_id}/` record with `caller_kind=ultracode`, `parent_session_id=ses_abc`.

## Blocker

None — and none pending. The "implementation pending Phase 3 of
`docs/plans/2026-07-11-ultracode-integration-wiring.md`" line that stood
here was decided against a surface that no longer exists (see the
2026-11-22 entry in §Decision). The `Trigger path`, `Integration point`
and `End-to-end check` sections above are the original 2026-07-11
proposal, retained as history; none of them describes live code.

## Next action

None — this entry is closed. The `dispatch_to_pool` surface was removed
rather than deferred, and its successor (the task→workflow dispatch edge,
`docs/plans/.archive/2026-10-30-task-workflow-backlink.md`) is tracked there.
Reopening this entry would mean re-adding the MCP tool, which the
2026-11-22 decision explicitly declined.

## Related

- Plan: `docs/plans/2026-07-11-ultracode-integration-wiring.md` (Phase 3)
- ADR-014: caller-side authorization for pool selection (foundation for `caller_pool_allowlist`)
- `mahavishnu/pools/manager.py::PoolManager.route_task` (the extended method)
- `mahavishnu/mcp/tools/pool_tools.py::pool_route_execute` (the extended sibling)
- Parking lot: `docs/feature-tracking/2026-07-11-ultracode-tier2-parking-lot.md` (entry 2.2 — token-budget caps — extends this with budget-side rate limiting)

## Session-Buddy

- Reflection ID: <to be filled>
- Saved at: <ISO timestamp>
