---
status: active
role: implementation
kind: plan
date: 2026-12-27
last_reviewed: 2026-12-28
superseded_by:
blocks_on: []
authorization: authorized
topic: worktree-management
title: "Treehouse-inspired warm worktree pool with lease/return and .worktreeinclude seeding"
related:
  - docs/specs/2026-12-27-worktree-warm-pool-design.md
  - docs/plans/2026-12-18-worktree-cohort-consolidation.md
review:
  - 2026-12-27: final two-agent review (implementation-readiness + adversarial technical/security) — findings propagated into phases/validation
  - 2026-12-27: second-round multi-agent review (sqlite-specialist, security-auditor, backend-developer, observability-incident-lead, mcp-integration-expert lenses + random data-retention-specialist generalist) — findings reconciled
  - 2026-12-27: independent structure/contract review — findings reconciled
  - 2026-12-27: independent technical/security review — findings reconciled
requirements:
  - id: REQ-WTPOOL-001
    title: "A repo can list gitignored files in .worktreeinclude and Mahavishnu seeds them safely into a leased worktree"
  - id: REQ-WTPOOL-002
    title: "Pool slots live under the canonical external worktree base and are managed by warm/lease/return/status/prune commands and JSON state"
  - id: REQ-WTPOOL-003
    title: "A slot is leased exclusively with a TTL, and worktree-isolated worker dispatch acquires/returns pool slots when the repo is pool-enabled"
  - id: REQ-WTPOOL-004
    title: "Returning a slot refuses dirty or unmerged work without an explicit forced discard, resets the worktree, and preserves only configured keep paths"
  - id: REQ-WTPOOL-005
    title: "Pool operations are audited, visible in worktree safety/status surfaces, and covered by unit and integration tests"
---

# Treehouse-inspired warm worktree pool with lease/return and .worktreeinclude seeding

**Spec:** [`docs/specs/2026-12-27-worktree-warm-pool-design.md`](../specs/2026-12-27-worktree-warm-pool-design.md)

> **Carried forward from the worktree cohort consolidation (2026-12-28).**
> `docs/plans/2026-12-18-worktree-cohort-consolidation.md` is closed; its
> remaining prune/accounting work moves here. The cohort under
> `~/.local/state/mahavishnu/worktrees/mahavishnu/` holds 151 directories /
> 154 registered worktrees (242 git worktrees total on 2026-12-28), many
> with no `.review-state.json` or a `stage_failed` state. Also add the
> merge-gate contract this plan did not name:
> `mahavishnu/core/merge_to_main.py` `_list_repo_worktrees` /
> `_check_sibling_worktree_state` enumerates direct children of
> `<base>/<repo>/` and passes a registered path; nested pool slots at
> `<base>/<repo>/pool/<slot-id>` are seen as a container directory, but the
> gate has no contract or test for nested slots. Cover that in Phase 3.

## 1. Outcome

Repositories that opt in with `.worktreepool.toml` (and optionally
`.worktreeinclude`) get a small warm pool of git worktrees under the
canonical external base path. A CLI or a worktree-isolated worker
(`pool_route_execute(worktree={"isolation":"worktree"})`) leases an idle
slot and gets a clean worktree with configured dependency/build caches
already warm and listed gitignored files seeded. Returning the slot
refuses unmerged or uncommitted work unless explicitly forced, resets the
slot, and keeps only configured `keep` paths; cold worktrees remain the
fallback everywhere else.

Success signal: the spec acceptance tests pass; `mahavishnu worktree pool warm/lease/return/status` works against a temporary repo; a warm
slot retains a configured `.venv` marker across return/lease and drops
uncommitted files; no existing worktree path/safety tests break.

## 2. Goals

1. Add safe `.worktreeinclude` seeding (gitignored files copied from the
   main checkout; traversal/symlink/size validation).
2. Add a flock-protected pool state and slot lifecycle under the existing
   external base path and path validator.
3. Add exclusive leases with TTL, lazy expiry, and dirty/unmerged guards
   on return.
4. Wire pool acquire/return into the worktree dispatch path and existing
   prune/safety/status surfaces; keep cold creation as fallback.

## 3. Non-Goals

- No adoption of the `treehouse` binary or its `~/.treehouse` layout, and
  no remote/S3 pool synchronization (existing `RemoteWorktreeProvider`
  stays as-is).
- No daemon or background pool manager; state updates are on-demand.
- No automatic migration of existing non-pool worktrees into slots.
- No new MCP tool surface beyond existing `worktree_manage`/worker
  dispatch unless added in a later plan; CLI + dispatch first.

## 4. Current Findings

- `mahavishnu/core/worktree_manager.py:WorktreeManager._get_worktree_path`
  places worktrees at `<get_worktree_base_path()>/<repo.name>/<worktree-id>`
  and rejects paths inside the repository; `WorktreeManager.create_worktree`
  always creates a new worktree.
- `mahavishnu/core/worktree_coordination.py:WorktreeCoordinator` owns
  provider fallback, path validation (`WorktreePathValidator`), audit
  (`WorktreeAuditLogger`), backup, lock, and `create_worktree`/remove/
  prune/safety-status; `mahavishnu/core/paths.py:get_worktree_base_path`
  resolves `MAHAVISHNU_WORKTREE_BASE_PATH` / state conventions.
- `mahavishnu/core/worktree_session_registry.py` is the precedent for a
  flock-protected JSON state file under `get_state_path(...)` with a
  schema version, 0600 mode, O_NOFOLLOW, and corrupt-file handling.
- `WorktreeManager.complete_worktree` resolves `worktree_id` only from its
  in-memory `_registry` (`worktree_manager.py:298-300`); pool slots must be
  registered there before completion. `pool_tools._finalize_worktree`
  defaults to `return_diff`; `worktree_providers/lock.py` is Redis-backed
  only (not a local per-worktree lock); `worktree_cli.py` also exposes
  `prune-abandoned`, `prune-stale-metadata`, and `scan`.
- Worker dispatch: `mahavishnu/mcp/tools/pool_tools.py` has
  `_prepare_worktree`, `_finalize_worktree`, `_discard_worktree_branch`,
  `_cleanup_dispatched_worktree`; `mahavishnu/mcp/tools/worktree_tools.py`
  exposes `worktree_manage`; `mahavishnu/cli/worktree_cli.py` provides
  `create/remove/list/prune/prune-merged/safety-status/provider-health`.
- Existing `worktree_prune_merged.py` and `worktree_audit.py` must remain
  aware of pool slots so merge-based pruning does not delete a leased slot
  or orphan idle ones.

## 4.5 Requirements

Mirror of frontmatter: `REQ-WTPOOL-001` (seeding), `REQ-WTPOOL-002`
(pool state + CLI), `REQ-WTPOOL-003` (exclusive lease/TTL + dispatch),
`REQ-WTPOOL-004` (return guards/reset/keep paths),
`REQ-WTPOOL-005` (audit/status/tests).

## 4.6 Second-round review corrections (binding)

- Apply the spec's §3.10 binding rules: manifest-before-copy seeding, delete-on-reset + re-read include, corrupt-state scrub, main-checkout-only trusted `.worktreeinclude`, manifest precedence over keep, keep exclude/bounds, symlink-safe fd seeding, branch/base validation; idle_ttl_hours/keep_max_bytes retention.
- Lease lifecycle: mark leased under lock before checkout; lease_id CAS; pid/heartbeat liveness (auto-reclaim only dead); crash recovery; public `WorktreeManager.register_existing(info)`; always set `worktree_path`; skip `cleanup_worktree` for pooled dispatch slots and release/abandon with lease_id; handle `return_diff`; finalize-after-restart test; prune commands consult pool state and verify directory removal.
- Add metrics/audit naming/runbook references from spec §3.10.
- Correct Phase 3 integration detail: do not mutate private `_registry` directly; call public `register_existing`.

## 5. Implementation Phases

### Phase 1: `.worktreeinclude` seeding and repo config

**Goal:** a safe helper copies configured gitignored files from the main
checkout into a worktree.

**Tasks:**

- Final-review propagation: supersede symlink-parent check with fd-based `openat`/`O_DIRECTORY|O_NOFOLLOW` traversal; manifest-before-copy + delete/reseed on reset + corrupt-state scrub; trusted main-checkout-only `.worktreeinclude`; `git check-ref-format` + `--end-of-options`; 0600 files/0700 dirs regardless of source mode.
- Add `mahavishnu/core/worktree_include.py` (or a section of
  `worktree_pool.py` if small) implementing spec §3.1: parse
  `.worktreeinclude` (newline, `#` comments allowed), resolve relative
  paths under the main checkout, require `git check-ignore -q -- <path>`,
  reject `..`/absolute/symlink sources and symlinked destination parents
  and `.git/**`, enforce 1 MiB per file / 10 MiB total, write mode `0600` files (directories `0700`) regardless of source mode — never group/other-readable,
  never overwrite existing tracked/untracked files except a path in the
  slot's `seeded_manifest` on a new lease, return a report
  (copied/skipped/errors) and refresh `seeded_manifest`.
- Add repo config reader for `.worktreepool.toml` (`keep` list,
  `max_slots` default 2, cap 1..8); repos without the file are not
  pool-enabled.
- Call the seeder after worktree checkout in the pool path (Phase 2) and
  expose a small CLI `mahavishnu worktree pool seed-check --repo <nick>`
  (or a verify action) that reports what would be copied without writing.
- Unit tests for traversal, symlink, non-ignored, size-cap, execute bit,
  and no-overwrite rules.

**Exit criteria:** seeding unit tests pass; a repo with no
`.worktreeinclude` seeds nothing and is a no-op; validation errors are
structured and never leak file contents.

#### Integration Contract

- **Triggered from:** `mahavishnu worktree pool lease` / pool acquire
  path after checkout, and `seed-check` CLI; function
  `seed_worktree_includes(repo_root, worktree_path)`.
- **Returns to / updates:** files inside the leased worktree path (copied
  from the main checkout) plus a returned report; nothing outside the
  worktree is modified.
- **Demonstrable by:** `uv run pytest tests/unit/test_worktree_include.py -q`
  and `mahavishnu worktree pool seed-check --repo <nick>` output.
- **Rollback signal:** seed failure aborts the lease (slot returns to
  `idle`/`pruning`) and logs `worktree.pool.seed-failed` with path and
  reason; no tracked files changed.
- **Observability added:** audit log event for seed copies (counts/paths
  only, no contents) and structured warnings for skipped entries.
- **Fulfils:** `REQ-WTPOOL-001`
- **Code markers:** `# req: REQ-WTPOOL-001` on the seeder and tests.

### Phase 2: Pool state, slot lifecycle, and CLI

**Goal:** pool slots can be warmed, leased, returned, inspected, and
pruned.

**Tasks:**

- Final-review propagation: mark leased under lock before checkout; `lease_id` CAS on return/reclaim; persist pid/start-time or heartbeat liveness and auto-reclaim only dead holders; crash recovery; add `idle_ttl_hours`/`keep_max_bytes` and default keep exclusions.
- Add `mahavishnu/core/worktree_pool.py` with a JSON state file at
  `get_state_path("worktree_pool.json")` using
  `json_state_store.locked_json_modify`/`locked_json_read`, schema
  version 1, 0600, corrupt/version handling copied from
  `worktree_session_registry.py`; slot schema per spec §3.2 includes
  `seeded_manifest`.
- Implement `warm(repo, base_branch, count)`, `acquire(repo, task_id, caller, ttl_seconds, branch)`, `release(lease_id, ...)`,
  `abandon(lease_id, ...)`, `status()`, `prune()`. Under
  `locked_json_modify`, `acquire` **reserves** the slot (`status=leased`
  - fresh `lease_id`) before any git checkout/reseed so a crash cannot
    leave an idle slot double-leased; a failed checkout/seed moves it to
    `pruning` and returns an error. It creates a slot if under `max_slots`,
    else returns structured `pool_exhausted`.
- Slot worktrees are created via the existing provider path
  (`DirectGitWorktreeProvider`/`WorktreeCoordinator`) at
  `<base>/<repo.name>/pool/<slot-id>`; validate with
  `WorktreePathValidator`; register metadata so `worktree list` sees them
  and `WorktreeManager` can complete them.
- Add CLI commands to `mahavishnu/cli/worktree_cli.py`:
  `mahavishnu worktree pool warm --repo <nick> [--count N]`,
  `lease --repo <nick> --task <task_id> [--ttl-minutes M] [--branch B]`,
  `return <lease_id> [--discard-changes --force-reason ...] [--abandon-branch --force-reason ...]`,
  `status [--json]`, `prune [--dry-run] [--yes]`.
- Implement lazy lease expiry in `status`/`acquire`: an expired leased
  slot is reclaimable by `lease` only when no live worker/session-registry
  entry references it; otherwise report for operator action. Support
  corrupt-state quarantine consistent with the session registry.

**Exit criteria:** CLI round-trip works on a temporary git repo; a second
lease gets a distinct slot or `pool_exhausted`; state file schema/corrupt
tests pass; no worktree path outside the canonical base is accepted.

#### Integration Contract

- **Triggered from:** `mahavishnu worktree pool warm|lease|return|status|prune`
  in `mahavishnu/cli/worktree_cli.py` and `worktree_pool.acquire/release`
  called from worktree dispatch (Phase 3).
- **Returns to / updates:** `get_state_path("worktree_pool.json")` slot
  records/leases; git worktrees created/removed under
  `get_worktree_base_path()/.../pool/<slot-id>`.
- **Demonstrable by:** `uv run pytest tests/unit/test_worktree_pool.py -q`
  and a CLI smoke sequence (`warm` → `lease` → `status --json` →
  `return`).
- **Rollback signal:** `worktree.pool.state-error` / `pool_exhausted` /
  `slot-create-failed` log events; pool state file is quarantined rather
  than overwritten on corruption.
- **Observability added:** audit entries through `WorktreeAuditLogger`
  for slot create/lease/return/abandon/prune; `status --json` exposes
  per-slot status, lease holder/expiry, and last-used timestamps.
- **Fulfils:** `REQ-WTPOOL-002`
- **Code markers:** `# req: REQ-WTPOOL-002` on worktree_pool and CLI
  commands.

### Phase 3: Return guards, reset/keep semantics, and worker dispatch wiring

**Goal:** slots recycle safely and dispatch uses them automatically.

**Tasks:**

- Final-review propagation: call public `register_existing(info)` and always set `worktree_path`; skip `cleanup_worktree` for pool slots, release/abandon with `lease_id`; handle `return_diff` by abandoning ephemeral branch or leaving dirty; finalize-after-restart test; prune commands consult pool state and verify directory removal.
- Implement reset in `release`: refuse uncommitted tracked changes or
  untracked non-ignored files unless `--discard-changes` with
  `--force-reason`; refuse branches with commits not merged into
  `base_branch` unless `--abandon-branch --force-reason`; on success
  delete the lease branch after merge/abandon, reset tracked files to
  `base_branch` HEAD, remove untracked non-ignored files and all
  `seeded_manifest` files, keep only paths from `.worktreepool.toml`
  `keep` that remain gitignored, set slot idle and re-seed on next lease.
  Failed reset moves the slot to `pruning` and removes it rather than
  handing it out.
- Integrate with `mahavishnu/mcp/tools/pool_tools.py`:
  `_prepare_worktree` acquires a pool slot when enabled/available,
  **registers it via the new public `WorktreeManager.register_existing(info)`** (so
  `_finalize_worktree`'s `complete_worktree` lookup succeeds), and falls
  back to today's cold creation on any pool error. In the default
  `return_diff` mode, capture the diff then abandon the ephemeral branch
  with audit reason `return-diff` and reset the slot (or mark `dirty` if
  refused); `_discard_worktree_branch`/`_cleanup_dispatched_worktree`
  abandon or remove the slot. Preserve every existing return payload/shape.
- Make `worktree prune-merged`, `worktree prune`, `prune-abandoned`,
  `prune-stale-metadata`, `scan`, `safety-status`, and `worktree list`
  pool-aware: leased slots are never pruned; idle slots beyond
  `max_slots`/age are reported/pruned; merged-branch cleanup collaborates
  with slot reset rather than deleting a live slot.
- Keep audit/force-reason logging consistent with existing
  `remove_worktree`.
- Add the merge-gate contract and tests for nested pool slots:
  `mahavishnu/core/merge_to_main.py` `_list_repo_worktrees` /
  `_check_sibling_worktree_state` must not mistake an idle or leased pool
  slot for an unmerged sibling; cohort prune accounting uses the
  pool-aware prune commands.

**Exit criteria:** dirty/unmerged refusal tests pass; forced paths are
audited; reset preserves a configured `.venv` marker and removes
uncommitted file changes; dispatch tests (with temporary repo) show a
leased slot reused on a second dispatch and cold fallback when pool is
disabled/exhausted; existing worktree prune/safety tests stay green.

#### Integration Contract

- **Triggered from:** `pool_tools._prepare_worktree`,
  `_finalize_worktree`, `_discard_worktree_branch`,
  `_cleanup_dispatched_worktree` in `mahavishnu/mcp/tools/pool_tools.py`;
  `mahavishnu worktree prune-merged` / `prune` / `safety-status`.
- **Returns to / updates:** slot state (`idle`/`pruning`), git worktree
  branch/working tree contents, and existing dispatch result fields;
  audit log via `WorktreeAuditLogger`.
- **Demonstrable by:** `uv run pytest tests/unit/test_worktree_pool.py tests/integration/test_worktree_cli.py -q`
  plus a temporary-repo integration test named
  `test_pool_dispatch_reuses_returned_slot`.
- **Rollback signal:** `worktree.pool.reset-failed` or
  `worktree.pool.lease-conflict` log/audit event; dispatch falls back to
  cold worktree creation on pool error.
- **Observability added:** audit events for lease conflicts, forced
  discard/abandon, reset outcomes; pool slot transitions visible in
  `pool status --json` and existing worktree metrics/logging.
- **Fulfils:** `REQ-WTPOOL-003`, `REQ-WTPOOL-004`
- **Code markers:** `# req: REQ-WTPOOL-003` on pool dispatch wiring,
  `# req: REQ-WTPOOL-004` on release/reset guards.

### Phase 4: Tests, docs, and operational visibility

**Goal:** the pool is documented, tested, and visible to operators.

**Tasks:**

- Final-review propagation: add Prometheus `worktree_pool_lease_total{result}` and `worktree_pool_slots{status}`, alert thresholds, snake_case audit names, `worktree pool status --json`, and `docs/runbooks/WORKTREE_ISOLATION.md`; test leased slot survives prune and symlinked destination fails closed.
- Add/extend tests for CLI commands, pool state corruption/quarantine,
  TTL expiry, seeded-manifest rotation/removal, prune interactions
  (including prune-merged/prune-abandoned), and dispatch fallback; update
  existing worktree tests that enumerate worktree paths/tools to tolerate
  pool-managed slots.
- Document `.worktreeinclude` / `.worktreepool.toml` in the worktree
  docs and CLI reference (`docs/CLI_REFERENCE.md` under the worktree
  command section); update `docs/pools/POOL_ARCHITECTURE.md` or worktree
  docs with the warm-pool lifecycle diagram/description.
- Verify `worktree provider-health`, `safety-status`, `list`, and
  `prune-merged` output includes/handles pool slots; add a short operator
  runbook section for warm/lease/return/prune.
- Run `ruff`, type checks, and the focused + worktree test suites.

**Exit criteria:** spec acceptance checks pass, docs describe opt-in and
safety rules, and no existing worktree behavior changes for repos without
`.worktreepool.toml`.

#### Integration Contract

- **Triggered from:** operator docs/CLI reference and the worktree test
  suite / merge gate.
- **Returns to / updates:** `docs/CLI_REFERENCE.md`, worktree-related
  docs, tests, and audit/status examples.
- **Demonstrable by:** `uv run pytest tests/unit -q -k worktree`,
  `uv run pytest tests/integration/test_worktree_cli.py -q`, and
  `crackerjack run -v -f` (operator gate) clean.
- **Rollback signal:** failing worktree test suite or docs/frontmatter
  audits in the merge gate.
- **Observability added:** documented `pool status --json` fields and
  audit event names.
- **Fulfils:** `REQ-WTPOOL-005`
- **Code markers:** `# req: REQ-WTPOOL-005` on the integration/CLI tests.

## 6. Required Code Changes

- [ ] `mahavishnu/core/worktree_pool.py` — new state/lifecycle module.
- [ ] `mahavishnu/core/worktree_include.py` (or pool helper) — seeded
  .worktreeinclude copy + `.worktreepool.toml` reader.
- [ ] `mahavishnu/cli/worktree_cli.py` — `worktree pool` commands.
- [ ] `mahavishnu/mcp/tools/pool_tools.py` — `_prepare_worktree` /
  `_finalize_worktree` / cleanup pool integration.
- [ ] `mahavishnu/core/worktree_coordination.py`,
  `worktree_manager.py` (register existing slot), `worktree_prune_merged.py`,
  `worktree_audit.py` — pool visibility/safety hooks as needed.
- [ ] `tests/unit/test_worktree_pool.py`, `tests/unit/test_worktree_include.py`,
  related worktree/CLI tests updates (`tests/integration/test_worktree_cli.py`);
  docs updates.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence |
|---|---|---|
| `uv run pytest tests/unit/test_worktree_pool.py tests/unit/test_worktree_include.py -q` | pass | output |
| `uv run pytest tests/unit -q -k worktree` and `tests/integration/test_worktree_cli.py` | existing worktree tests pass | output |
| `mahavishnu worktree pool warm --repo <tmp>` then `lease`/`return`/`status --json` | exit 0, slot transitions | CLI transcript |
| temporary-repo dispatch test | second dispatch reuses returned slot; cold fallback works; default return_diff resets | test name |
| `uv run ruff check mahavishnu/core/worktree_pool.py mahavishnu/core/worktree_include.py mahavishnu/cli/worktree_cli.py` | clean | output |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Warm caches leak secrets/data between agents | Medium | `keep` paths are opt-in and must be gitignored; `.worktreeinclude` seeds only explicit gitignored files from main checkout into a per-slot manifest and deletes manifest files on return/abandon/prune; never copy arbitrary untracked files on return; audit forced discards. |
| Dirty work lost on return | Medium | Refuse without explicit `--discard-changes` + `--force-reason`; audit; move failed reset to pruning. |
| Worktree path/safety regressions | Medium | Reuse `WorktreePathValidator`, existing base path, lock, and tests; cold fallback on pool errors. |
| Pool state races/corruption | Medium | Single flock-protected JSON via `json_state_store`; quarantine on version/corruption; per-slot lock where available. |
| Prune-merged deletes a leased slot | Medium | Pool-aware prune/safety integration and explicit leased-slot guard tests. |
| Disk growth from many slots/caches | Medium | `max_slots` cap (1..8), prune, status/health reporting; default opt-in only. |

## 9. Decision Rule

Done when pool-enabled repos get exclusive, safe lease/return reuse with
the documented guards and all existing worktree paths behave unchanged.
If scope must be cut, defer `.worktreepool.toml` `keep` cache preservation
first — never cut the dirty/unmerged guards, path validation, or leased
slot prune protection.
