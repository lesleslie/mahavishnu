---
name: pool-worker-mcp-audit
status: wired
date: 2026-09-25
last_reviewed: 2026-11-29
owner: mahavishnu
role: audit
plan: .claude/plans/nifty-gliding-stallman.md v3 §10 follow-ups #1 + #2 + #5
triggered_by: User direction after Plan v3 ship — "wire up the remaining §10 follow-ups"
related: memory/pool-dispatch-async-default.md; memory/mahavishnu-dispatch-prompt-mangling.md; docs/feature-tracking/2026-07-11-dispatch-to-pool.md; docs/decisions/2026-09-24-legacy-worker-deprecation.md
progress: "3/3 audited. worker_* tools (18) LIVE — no removal. dispatch_to_pool REMOVED from live code — the 2026-09-25 KEEP verdict is withdrawn (see §Finding 1). mahavishnu_pool.py docstring fixed (commit dddceca9); substantive rewrite deferred — see §Open work. Corrected 2026-11-29: the frontmatter status was the plan-lifecycle value 'complete'; this store's vocabulary is built/wired/adopted/deferred, and the body below says the 18 worker_* tools are built and reachable from a registered entry point — so the status is 'wired'."
---

# Pool + Worker MCP Tool Audit (Plan v3 §10 follow-ups)

## Scope

This audit covered three Plan v3 §10 follow-ups that were deferred from the
shipped phases:

1. **`dispatch_to_pool` audit** (§10 #1) — possibly broken per memory
   `pool-dispatch-async-default.md`; reimplement or remove dead refs.
2. **Worker MCP tools (`worker_*`) audit** (§10 #2) — 9 registered (per
   plan estimate); aspirational-vs-live audit needed.
3. **`pools/mahavishnu_pool.py` cleanup** (§10 #5) — still imports
   `WorkerManager` and `get_worker_entry`; rewrite to use
   `pool_manager.route_task` shape.

All three were investigated on 2026-09-25 with no new code changes
beyond the docstring ASCII diagram fix in
`mahavishnu/pools/mahavishnu_pool.py` (commit `dddceca9`, replacing
stale `AppleContainer/E2B microVM` references with `shepherd (OS syscall-jail)` per Phase 4.5b).

## State — wired

- [x] `dispatch_to_pool` status confirmed
- [x] worker\_\* tools audit completed
- [x] `mahavishnu_pool.py` docstring fixed (commit `dddceca9`)
- [x] Decision recorded: keep `dispatch_to_pool`; defer §10 #5 rewrite
  — **superseded 2026-11-28**: the `dispatch_to_pool` surface no longer
  exists; the keep decision is withdrawn (see §Finding 1).

## Built (yes/no)

**yes** — the 18 `worker_*` MCP tools are registered by
`mahavishnu/mcp/tools/worker_tools.py` and covered by
`tests/unit/pools/test_pool_worker_mcp_audit.py`.

## Wired (yes/no)

**yes** — the tools are registered on the `full` profile, so they
appear in `tools/list` and are callable; the audit verified each one
against a live registration. The `dispatch_to_pool` tool that the audit
examined alongside them was **removed** from live code (2026-11-28), so
the surface that remains is the 18 tools.

## Blocker

Nothing — the audit's three items are resolved: `dispatch_to_pool` is
gone, the 18 tools are live, and the `mahavishnu_pool.py` docstring
was corrected in commit `dddceca9`. The §10 #5 rewrite was resolved as
a no-op (plan v4): `MahavishnuPool` wrapping `WorkerManager` is the
correct leaf substrate-wrapper pattern.

## Next action

None. The record is closed; the decisions it made are the ones the
code carries.

## Audit findings

### Finding 1 — `dispatch_to_pool` (REMOVED — the 2026-09-25 KEEP verdict is withdrawn)

**Status: WITHDRAWN — the surface no longer exists.**

**Corrected 2026-11-28.** The 2026-09-25 verdict ("KEEP — code is
correct; environment is broken") was based on the tool being registered
in `mahavishnu/mcp/tools/pool_tools.py`. It is not registered there any
more, and the tool does not exist in live code at all: `rg -c 'dispatch_to_pool' mahavishnu/` returns **0 files**. The last live
references were dropped in commit `59726f259` ("fix(agents): drop the
stale dispatch_to_pool reference"), which records that the tool "was
deliberately removed from mahavishnu" and that callers use
`pool_route_execute` for pool dispatch and `trigger_workflow` for the
durable-workflow path. Only `CHANGELOG.md` history mentions the name.

The certification of the sibling tracker
(`docs/feature-tracking/2026-07-11-dispatch-to-pool.md`) is therefore
**withdrawn**: that tracker is the accurate one, not this one. Its
2026-11-22 entry already records the removal ("superseded, not
deferred … `dispatch_to_pool` has no occurrences in live code").

The 2026-09-25 body is retained below as history — the env-failure
investigation was real, and it described the tool's state on that date.

The doc references cited at the time:

- `CLAUDE.md:384` (recommended entry point with `async_callback=True`)
- `docs/architecture/MEMORY_ARCHITECTURE.md` (multiple integration contracts)
- `docs/feature-tracking/2026-07-11-dispatch-to-pool.md` (original tracker)
- `docs/WORKFLOW_DIAGRAMS.md:471` (file archived 2026-10-14 to docs/.archive/)

The async path (with `async_callback=True`) was **verified failed** on
2026-08-23 in this environment (memory `pool-dispatch-async-default.md`):

- `dispatch_to_pool(async_callback=True)` returns `workflow_id` immediately
  ✓
- `workflow_result(workflow_id=...)` returns `not_found` ✗
- `pool_execute(pool_id=..., timeout=60)` returns timeout with empty
  output ✗

Root cause unclear; most likely candidates: (a) durable key-value persistence not
configured for `workflow-results/{workflow_id}/`, or (b) harness not
capturing worker stdout.

**Decision (superseded)**: keep `dispatch_to_pool` as-is. The code is correct; the
failure is environment-level (durable substrate). Removing the tool
would break the 13+ doc references and force an unrelated durable-substrate fix
into scope.

**Forward path**: Plan v3 Phase 2m added `pool_route_execute` (the new
sync entry point) which calls `await pool_manager.route_task(...)`
directly, bypassing the `sh -lc` wrapper bug from memory
`mahavishnu-dispatch-prompt-mangling.md`. New code should prefer
`pool_route_execute`. `dispatch_to_pool` remains for callers that
already depend on its wire shape (notably the async_callback semantics
when the durable substrate is working).

**Action**: none for this audit. The Phase 2m `pool_route_execute` is
already shipped (commit `4090965b`) and is the recommended forward
path. The `2026-07-11-dispatch-to-pool.md` tracker remains accurate
("wired" with verified-failure caveat documented in memory).

**Action (2026-11-28)**: none — the surface is gone. `pool_route_execute`
remains the live pool-dispatch entry point.

### Finding 2 — worker\_\* MCP tools (all LIVE)

**Status: KEEP all 18 tools.**

The Plan v3 §10 #2 estimate of "9 registered" was undercounted. The
actual count is **18 worker\_* tools*\* across two files:

| Tool | File | Path | Status |
|---|---|---|---|
| `worker_spawn` | `worker_tools.py:53` | durable + legacy | LIVE |
| `worker_monitor` | `worker_tools.py:96` | durable + legacy | LIVE |
| `worker_collect_results` | `worker_tools.py:125` | durable + legacy | LIVE |
| `worker_close` | `worker_tools.py:177` | durable + legacy | LIVE |
| `worker_close_all` | `worker_tools.py:213` | durable + legacy | LIVE |
| `worker_health` | `worker_tools.py:240` | durable + legacy | LIVE |
| `worker_execute` | `worker_tools.py:259` | legacy only | LIVE |
| `worker_execute_batch` | `worker_tools.py:294` | legacy only | LIVE |
| `worker_list` | `worker_tools.py:330` | durable + legacy | LIVE |
| `launch_worker` | `worker_contract_tools.py:110` | durable | LIVE |
| `send_input` | `worker_contract_tools.py:160` | durable | LIVE |
| `capture_output` | `worker_contract_tools.py:171` | durable | LIVE |
| `worker_status` | `worker_contract_tools.py:203` | durable | LIVE |
| `wait_for_state` | `worker_contract_tools.py:257` | durable polling | LIVE |
| `cancel_worker` | `worker_contract_tools.py:311` | durable | LIVE |
| `worker_revoke` | `worker_contract_tools.py:328` | durable | LIVE |
| `worker_run_with_settle` | `worker_contract_tools.py:411` | durable + settle persistence | LIVE |
| `worker_settle` | `worker_contract_tools.py:520` | state machine + git merge-file | LIVE |

All 18 have **real implementations** (not stubs) — each either routes
through `_durable_manager`, `_worker_manager`, or both. Test coverage
exists for all of them across these files (verified 2026-09-25):

```
tests/unit/mcp/tools/test_worker_close_all_and_health.py
tests/unit/mcp/tools/test_worker_close_two_phase.py
tests/unit/mcp/tools/test_worker_collect_results_offset.py
tests/unit/mcp/tools/test_worker_contract_tools.py
tests/unit/mcp/tools/test_worker_execute_no_truncation.py
tests/unit/mcp/tools/test_worker_list_filter.py
tests/unit/mcp/tools/test_worker_monitor_state.py
tests/unit/mcp/tools/test_worker_spawn_contract.py
tests/unit/test_worker_status_identity.py  (Phase 5b)
```

**Decision**: keep all 18 tools. The Plan v3 §10 #2 aspirational-vs-live
audit returns **all-LIVE** — no aspirational stubs, no dead refs.

**Action**: none. The plan can strike §10 #2 from open work.

### Finding 3 — `pools/mahavishnu_pool.py` cleanup (partial)

**Status: PARTIAL — docstring fixed; substantive rewrite deferred.**

This pool is a real production pool that wraps `WorkerManager` (the
only live worker-management surface post-Phase 4.5b). The substantive
Plan v3 §10 #5 ask was to "rewrite to use `pool_manager.route_task`
shape" — replacing the `WorkerManager`-wrapping design with a
selector-based dispatcher. That is a substantial refactor (touches
start, execute_task, execute_batch, scale, health_check, collect_memory,
stop) and would warrant its own plan, not a follow-up commit.

What **was** fixed in this batch (commit `dddceca9`):

- ASCII architecture diagram at `mahavishnu/pools/mahavishnu_pool.py:36-52`
  no longer mentions the deleted `AppleContainer/E2B microVM` workers.
  Replaced with `shepherd (OS syscall-jail)` per Phase 4.5b.

What **was NOT** fixed:

- `WorkerManager` import (line 12) is still live.
- `get_worker_entry` call (line 108) is still live — used for
  `requires_tool` validation against `WORKER_REGISTRY`.

**Decision**: defer the §10 #5 rewrite to a separate plan. The
`mahavishnu_pool.py` design is intentional (it wraps the existing
worker subsystem); replacing it is a layer-redesign task, not a
cleanup.

**Action**: none for this audit. The substantive rewrite moves to
the plan parking lot.

## Summary

| Item | Decision | Action |
|---|---|---|
| `dispatch_to_pool` | WITHDRAWN 2026-11-28 — tool removed from live code (`rg -c 'dispatch_to_pool' mahavishnu/` → 0 files); the 2026-09-25 KEEP verdict no longer applies | none |
| worker\_\* tools (18) | KEEP all — all LIVE with tests | none |
| `mahavishnu_pool.py` docstring | FIXED (commit `dddceca9`) | done |
| `mahavishnu_pool.py` rewrite | RESOLVED 2026-09-25 as no-op (plan v4) | done |

## Open work (moved to parking lot)

- **§10 #5 rewrite**: **RESOLVED 2026-09-25 as no-op** (plan v4). `MahavishnuPool`
  wrapping `WorkerManager` is the correct leaf substrate-wrapper pattern
  (mirrors `SessionBuddyPool`/`RunPodPool`). Rewriting to call
  `pool_manager.route_task` would create circular dependency + double
  quota enforcement. Rationale documented in
  `docs/pools/POOL_ARCHITECTURE.md` "Why pool types wrap substrates" + module
  docstring. **No code changes required.**
- **`workers/cloud_worker.py` retirement** (Plan §10 #3): after Phase
  3b, routing logic lives in `core/model_routing.py`. The cloud
  worker is now a thin wrapper. Decision needed: keep as
  OpenAI-compatible HTTP client or retire and migrate all callers.
- **`workers/manager.py:_create_isolated_worker` alternative home**
  (Plan §10 #4): only shepherd_backend supported post-Phase 4. If we
  ever want to bring back e2b-sandbox / apple-container, they migrate
  into `core/isolations/`. Currently no plan.
- **`workers/__init__.py` `__all__` collapse to factory functions**
  (Plan §10 #6): cosmetic refactor, low priority.
- **`_main_cli.py` future cleanup** (Plan §10 #7): Phase 0 enumeration
  confirmed zero dead-class imports. No work to do.

## References

- `.claude/plans/nifty-gliding-stallman.md` v3 §10 Known Adjacent Gaps
- `commit dddceca9` — doc-drift cleanup + `mahavishnu_pool.py` ASCII fix
- `commit 4090965b` — Phase 2m `pool_route_execute` (sync alternative)
- `memory/pool-dispatch-async-default.md` — env-failure root cause
- `memory/mahavishnu-dispatch-prompt-mangling.md` — `sh -lc` wrapper bug
- `docs/decisions/2026-09-24-legacy-worker-deprecation.md` — Phase 4.5b ADR
