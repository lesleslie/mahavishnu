---
status: active
role: canonical
kind: spec
date: 2026-12-27
last_reviewed: 2026-12-27
superseded_by:
blocks_on: []
topic: worktree-management
title: "Warm worktree pool with lease/return and gitignored-file seeding — design"
related:
  - docs/plans/2026-12-27-treehouse-inspired-worktree-pool.md
review:
  - 2026-12-27: final two-agent review (implementation-readiness + adversarial technical/security) — findings propagated into phases/validation
  - 2026-12-27: second-round multi-agent review (sqlite-specialist, security-auditor, backend-developer, observability-incident-lead, mcp-integration-expert lenses + random data-retention-specialist generalist) — findings reconciled
  - 2026-12-27: independent structure/contract review — findings reconciled
  - 2026-12-27: independent technical/security review — findings reconciled
---

# Warm worktree pool with lease/return and gitignored-file seeding — design

## 1. Why

Mahavishnu creates a fresh git worktree for every worker/session
(`mahavishnu/core/worktree_coordination.py`, `worktree_manager.py`, and
`mahavishnu/mcp/tools/pool_tools.py`). A new worktree starts cold: Python
environments, node_modules, build caches, and local-only config (`.env`
style files) must be recreated for every agent session. Treehouse
(`github.com/kunchenguid/treehouse`, v3.1.x) solves this for single-machine
agent workflows with a warm pool: it hands out a worktree per lease,
returns it to the pool on release, keeps dependency/build caches warm,
seeds gitignored files listed in a committed `.worktreeinclude`, and
refuses to recycle worktrees with uncommitted/unmerged work.

Mahavishnu's worktree subsystem already owns path safety, provider
fallbacks, distributed locks, audit, merge-aware pruning, and worker
dispatch; replacing it with an external binary would fork the source of
truth (and Treehouse has its own `~/.treehouse` state directory). This
spec borrows the **warm pool + lease/return + `.worktreeinclude` seeding**
ideas into Mahavishnu's worktree layer.

Outcome: a repo can opt into a small pool of pre-warmed worktrees under
the canonical external base path; a worker/CLI call leases one
exclusively, and returning a clean worktree resets it and keeps only
configured ignored caches warm for the next lease.

## 2. Fresh-reader acceptance bar

- Pool state lives in the existing Mahavishnu state directory via
  `mahavishnu/core/json_state_store.py` primitives (`locked_json_modify`,
  `locked_json_read`, flock + atomic write), like
  `mahavishnu/core/worktree_session_registry.py`; no daemon and no new
  database.
- Pool worktrees live under the existing external base from
  `mahavishnu/core/paths.py:get_worktree_base_path()` (respecting
  `MAHAVISHNU_WORKTREE_BASE_PATH`), structured as
  `<base>/<repo.name>/pool/<slot-id>`, and must pass
  `mahavishnu/core/worktree_validation.py:WorktreePathValidator`.
- Every git mutation goes through `WorktreeCoordinator`'s existing
  audit/lock/safety helpers or `_execute_git_command`-equivalent without
  `shell=True`.

## 3. Design

### 3.1 Configuration and seeding

Per-repository opt-in files at the repository root (both committed):

- `.worktreeinclude` — newline-separated paths of **gitignored** files
  (e.g. `.env`, `.local/config.toml`) copied from the main checkout into
  a leased worktree after checkout. Rules: relative paths only, no `..`,
  no absolute paths, reject `.git/**`, each path must be ignored in the
  main checkout (`git check-ignore -q -- <path>`), source must be a
  regular file (reject symlinks and symlinked destination parents), each
  file ≤ 1 MiB and total ≤ 10 MiB; copy content with mode `0600` files (directories `0700`) regardless of source mode — never group/other-readable.
  Tracked files are never seeded and a seed never overwrites a tracked
  or untracked file that exists in the worktree, except a path recorded
  in the slot's own `seeded_manifest` on a new lease (so rotated `.env`
  files refresh) and only while it is still gitignored.
- **Seeded-file lifecycle:** each slot stores `seeded_manifest` (the
  paths placed by `.worktreeinclude`). On lease, manifest-listed files
  are overwritten with current main-checkout content and the manifest is
  refreshed; on return/abandon/prune those files are deleted from the
  slot so secrets do not persist across leases or agents. Tests cover
  rotation and post-return removal.
- `.worktreepool.toml` (optional) — `keep = [".venv", "node_modules",
  "target"]` lists gitignored directories/files preserved across lease
  resets (warm caches); `max_slots = 2` (cap 1..8). Missing file means
  the repo is not pool-enabled and existing behavior is unchanged. Keep
  paths must be gitignored; the committed file is an explicit trust
  boundary (document that `keep = [".env"]` would preserve secrets in
  the warm slot).

### 3.2 Pool state and slot lifecycle

State file: `get_state_path("worktree_pool.json")` (mode 0600, schema
version 1, same read-only-on-version-mismatch/corruption policy as
`worktree_session_registry.py`). Each entry (`PoolSlot`):

- `slot_id` (`pool-<8 hex>`), `repo_path`, `repo_name`, `base_branch`,
  `worktree_path`, `created_at`, `last_used_at`, `status`
  (`idle|leased|dirty|pruning`), `seeded_manifest: list[str]`, optional
  `lease`: `{lease_id, task_id, session_id, caller, acquired_at,
  expires_at}`.
- Slot creation (`warm`): use the existing worktree provider path
  (`DirectGitWorktreeProvider`) to add a worktree at the pool path on a
  placeholder branch at `base_branch` HEAD; apply `.worktreeinclude`
  seeding. The slot's worktree path and repo path are validated by
  `WorktreePathValidator`; it must stay under the canonical base and
  outside the repo.
- Lease (`lease`): under `locked_json_modify`, first **reserve** the slot
  (`status=leased` + fresh `lease_id` chosen, not yet returned) before
  running any git checkout so a crash cannot leave an idle slot double-
  leased; then assign the branch (new or caller-supplied), checkout,
  re-seed `.worktreeinclude` (delete/replace manifest paths, refresh
  `seeded_manifest`), and return `{lease_id, worktree_path, branch}`. A
  checkout/seed failure moves the slot to `pruning` and returns an error.
  If no idle slot exists and slots are below `max_slots`, create one;
  otherwise return `pool_exhausted`. Lease TTL defaults to 2 hours; an
  expired lease is reclaimable by `lease` (reset then lease) only when no
  live worker/session-registry entry references it, otherwise `status`
  reports it for operator action.
- Return (`return <lease_id>`): caller must own the lease. Refuse with a
  structured error if the worktree has uncommitted tracked changes or
  untracked, non-ignored files, unless `--discard-changes` with an
  explicit reason (audit-logged). A branch with commits not merged into
  `base_branch` is refused unless `--abandon-branch` with an explicit
  reason. On success: delete the leased branch (after merge/abandon),
  reset tracked files to `base_branch` HEAD, remove untracked
  non-ignored files and all `seeded_manifest` files, preserve only
  configured `keep` paths, set `status=idle`, clear lease; a failed reset
  tears the slot down (`pruning` → removed) rather than handing it out.
  After a dispatch in the default `return_diff` mode (no merge), capture
  the diff then abandon the ephemeral branch with audit reason
  `return-diff` and reset the slot; a refused reset marks it `dirty`.
- Prune (`pool prune`): removes `idle` slots beyond `max_slots` or older
  than the configured TTL, and integrates with `worktree prune` /
  `prune-merged`/`prune-abandoned`/`prune-stale-metadata`/`scan`/
  `safety-status` so pool slots are visible and never silently destroyed
  while leased. Uses `WorktreeCoordinator` removal safety checks and
  audit logging.

### 3.3 Integration points

- `WorktreeCoordinator.create_worktree` / worker dispatch
  (`mahavishnu/mcp/tools/pool_tools.py:_prepare_worktree` and
  `_finalize_worktree`): when the repo is pool-enabled and a lease is
  available, acquire a pooled slot instead of a cold worktree **and
  register it in `WorktreeManager`** (equivalent `WorktreeInfo` in
  `_registry`) because `WorktreeManager.complete_worktree` resolves only
  that registry; on successful completion call the pool return path; on
  discard call the pool abandon/remove path. In the default `return_diff`
  dispatch mode, capture the diff then abandon the ephemeral branch with
  audit reason `return-diff` and reset the slot (or mark it `dirty` if
  refused). Cold creation remains the fallback and unchanged when the
  repo is not pool-enabled or the pool is empty.
- New module `mahavishnu/core/worktree_pool.py` owns slot state and
  lease/return/reset logic; `mahavishnu/cli/worktree_cli.py` exposes
  `mahavishnu worktree pool warm|lease|return|status|prune`.
- Pool slots are registered in `worktree_session_registry`/worktree
  metadata so `worktree list`, `safety-status`, and `provider-health`
  show them; `prune-merged` must not treat a leased slot as stale.

### 3.4 Isolation and failure handling

- A slot is leased to exactly one caller at a time; reservation and
  every state transition run inside `json_state_store.locked_json_modify`
  (the sidecar flock). `worktree_providers/lock.py` is Redis-backed only
  and is not a local per-worktree lock; no separate lock is assumed.
- A slot left `leased` with an expired lease is recovered only after
  confirming no session-registry/worker reference; recovery resets or
  prunes it under the same state lock. A corrupt pool file is handled
  like the session registry (empty read + quarantine option); a slot
  whose git metadata is inconsistent is removed rather than reused.
- Warm caches never cross repositories; seeding copies only from the
  same repo's main checkout and only paths listed in `.worktreeinclude`.

## 3.10 Second-round review corrections (binding)

- **Seeded-file security/lifecycle:** record each seeded path in the slot manifest *before* copying (remove entry on copy failure); on every return/abandon/prune delete all stored `seeded_manifest` paths AND re-read `.worktreeinclude` to remove those paths from the slot; on corrupt/quarantined state scrub `<base>/<repo>/pool/*` include paths. Read `.worktreeinclude` only from the main checkout's trusted HEAD/ref, never the leased branch; treat it as a trust boundary with audit of copied paths. Seeded-manifest deletion wins over `keep`; default `keep` excludes `.env*`, `*.db`, `*.sqlite*`, `*.duckdb*`; bound keep size/age.
- **Symlink/TOCTOU hardening:** reject symlink leaf and symlink parent components using `openat`-style fd traversal with `O_DIRECTORY|O_NOFOLLOW` per component, only regular files, write temp + rename in the same directory, cleanup uses `lstat` and unlinks regular files only; reject `.git/**`; write mode 0600 (dirs 0700) regardless of source mode.
- **Git input validation:** validate caller-supplied branch with `git check-ref-format --branch` after rejecting leading `-`; resolve base_branch to `refs/heads/<name>` or a commit SHA; pass `--`/`--end-of-options` to checkout/reset/rev-parse; test `--branch --detach` and `-b` injection.
- **Lease lifecycle and dispatch:** mark the slot `leased` under `locked_json_modify` *before* checkout; require `lease_id` CAS on every return/abandon/reclaim; persist holder liveness (pid+start time or heartbeat) and reclaim only when dead, otherwise explicit `release --force`; define expired-lease reclaim via reset; define crash recovery via `git worktree list`/branch existence; add public `WorktreeManager.register_existing(info)` and always set `worktree_path` on pool slots; dispatch must skip `cleanup_worktree` for pool slots and call release/abandon with lease_id (carry lease_id in WorktreeInfo or lookup by path); handle default `return_diff` by abandoning ephemeral branch with audit or leaving dirty; test finalize-after-restart and return_diff.
- **Pruning/removal:** prune-merged/prune-abandoned/prune-stale-metadata/scan must consult pool state; remove slots only via pool prune under the state lock; a leased slot must survive prune tests. Verify slot directory removal before marking `removed` and keep slot `pruning`/visible on failure (log `worktree.pool.remove-failed`).
- **Retention/settings:** add `idle_ttl_hours` (default 72) and `keep_max_bytes`; prune idle slots/keep contents by TTL/size.
- **Body supersession:** where §3.1/§3.3 say reject symlink destination parents or register in private `_registry`, those are superseded: use per-component `openat`/`O_DIRECTORY|O_NOFOLLOW` fd traversal and public `WorktreeManager.register_existing(info)`; always set `worktree_path`; skip `cleanup_worktree` for pooled dispatch slots; handle `return_diff` by abandoning/dirty path; prune commands consult pool state.
- **Observability/naming:** add Prometheus metrics `worktree_pool_lease_total{result=pool_hit|pool_exhausted|lease_conflict|cold_fallback}` and `worktree_pool_slots{status}`; define `worktree_active_count` with warm idle slots accounted; alert on pool_exhausted/lease_conflict; use snake_case audit names and `worktree pool status --json`; runbook is `docs/runbooks/WORKTREE_ISOLATION.md`.

## 4. Alternatives considered

- **Adopt the `treehouse` binary** — rejected: external `~/.treehouse`
  state, no S3/remote providers, no Mahavishnu merge/prune/audit/safety
  model; would fork worktree ownership.
- **Keep cold worktrees and add a pip cache only** — partially solves
  dependency warm-up but not worktree seeding/lease semantics.
- **Use `git worktree` checkout with no reset** — unsafe: leaks
  uncommitted work and secrets between agents; rejected.
- **Add pool slots under the repository (`.worktrees/`)** — violates the
  external-base rule (`MAHAVISHNU_WORKTREE_BASE_PATH` /
  `get_worktree_base_path()`); rejected.

## 5. Acceptance checks

- Unit tests in `tests/unit/test_worktree_pool.py` and
  `tests/unit/test_worktree_include.py` (new; existing worktree tests live
  at `tests/unit/test_worktree_*.py`) covering: slot create/lease/return
  round-trip with a temporary git repo; exclusive lease conflicts;
  `.worktreeinclude` path validation (traversal, symlink source/dest
  parent, `.git/**`, non-ignored, size cap); seeded-manifest rotation and
  deletion on return; `keep` path preservation on reset; refusal on dirty
  tracked/untracked files and unmerged branches; TTL expiry reclaim;
  corrupt pool file read; prune safety (prune-merged/prune-abandoned/
  prune-stale-metadata leave leased slots).
- Integration-style test with a temporary git repo: two leases do not
  collide; a returned slot keeps a configured `.venv` marker and loses
  uncommitted files; the next lease sees the seeded `.env` (and a rotated
  `.env`); default `return_diff` dispatch resets/abandons safely.
- CLI: `mahavishnu worktree pool warm --repo <nick>` then `lease` then
  `return` exits 0 and `status` shows slot idle/leased transitions;
  `mahavishnu worktree pool status --json` shows lease fields.
- `uv run pytest tests/unit -q -k worktree` and
  `uv run pytest tests/integration/test_worktree_cli.py -q` pass;
  `prune-merged` safety tests remain green.

## 6. Traceability

- Plan: `docs/plans/2026-12-27-treehouse-inspired-worktree-pool.md`
- Requirements: `REQ-WTPOOL-001` … `REQ-WTPOOL-005` (declared in the
  plan frontmatter).
- Related code: `mahavishnu/core/worktree_coordination.py`,
  `worktree_manager.py`, `worktree_validation.py`,
  `worktree_session_registry.py`, `worktree_providers/local.py`,
  `mahavishnu/mcp/tools/worktree_tools.py`,
  `mahavishnu/mcp/tools/pool_tools.py`, `mahavishnu/cli/worktree_cli.py`;
  tests `tests/unit/test_worktree_*.py` and
  `tests/integration/test_worktree_cli.py`.
