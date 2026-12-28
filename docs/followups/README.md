---
status: active
role: canonical
kind: reference
topic: followups-index
date: 2026-07-16
last_reviewed: 2026-12-28
blocks_on:
---

# `docs/followups/` index

One-line summary: dated follow-up notes — each pairs a bug/task with its
investigation and (when closed) its resolution. This file is the index; its
"Verified state" column records the state confirmed against the current
code (see [Lifecycle](#lifecycle) for how it relates to a note's own
`status:`). Update it whenever a note is added, resolved, or archived.

## Active follow-ups

Sorted newest-first. **Verified state** is the state confirmed against the
*current code* — re-verified 2026-11-28, and it may differ from a note's own
`**Status:**` line (see [Lifecycle](#lifecycle)).

| File | Topic | Verified state (2026-11-28) |
|------|-------|------------------------------|
| `2026-12-28-otel-substrate-corrections-residual.md` | OTel substrate receiver: observe `bifrost-http` spans over a flush interval, and construct `FitnessAnalyzer` with `SpanQuery` + the declared pair inventory in the lifespan (R-6 wiring). | 🟡 **Open (2026-12-28)** — two residual items from `docs/decisions/2026-10-23-otel-substrate-spec-corrections.md`; spec amendments are complete. |
| `2026-09-10-tier2-optimal-transport.md` | Tier 2: optimal transport (Wasserstein) for Akosha cross-system pattern comparison. Re-eval trigger: `akosha.patterns.cross_system_snapshot_count ≥ 10,000` over 30-day window. | 🟡 **Deferred (active followup)** — Tier 1 Phase 9 (`scripts/feature_eligibility.py` + `make tier2-eligibility`) checks the trigger, but **nothing schedules that check**: the repository has no CI (`.github/` holds only `FUNDING.yml`), so the target runs only when an operator invokes it. Plan opens when the trigger fires. |
| `2026-09-10-tier2-hyperbolic-embeddings.md` | Tier 2: hyperbolic embeddings (Poincaré disk) for Session-Buddy code graphs. Re-eval trigger: `session_buddy.code_graph.node_count ≥ 10,000` AND coverage `≥ 0.60`. | 🟡 **Deferred (active followup)** — same machinery as above. |
| `2026-09-10-tier2-phase-d-cross-repo.md` | Tier 2 / Phase D: cross-repo CUSUM/PH detector wiring into Akosha's `pytrendy` slot via `fitness_analyzer.py:279` task_classes extension. Re-eval trigger: Tier 1 Phase 8 `adopted` AND `≥ 1 week` of production operation. | 🟡 **Deferred (active followup, blocks-on: phase-8-adopted-and-stable)** — same machinery. |
| `2026-09-10-tier2-multi-metric-drift.md` | Tier 2: extend Tier 1's single-metric change-point detector to N metrics. Re-eval trigger: `≥ 3` distinct metrics requested by operators in 30-day window. | 🟡 **Deferred (active followup, operational follow-on trigger added in Tier 1 v3.1)** — same machinery. |
| `2026-07-27-acp-v15-followups.md` | 8 v1.5 items deferred from the ACP server build plan: session persistence (`session/load`), MCP-over-ACP tunnel, Remote ACP (Streamable HTTP), UUID v7 session IDs, additional session methods (`list`/`resume`/`set_mode`/`close`/`delete`/`logout`), license declaration reconciliation, Toad-integration smoke, A2UI as an ACP `sessionUpdate` payload carrier. | 🔴 **Open (7 of 8 items)** — v1.5.6 (license reconciliation) **resolved 2026-09-06** (was already fixed in commit `3b38eb24` quality checkpoint 2026-07-27; followup was filed against stale state). The remaining 7 ship in three contexts: persistence bundle (v1.5.1 + v1.5.4 + v1.5.5) once v1.0 is `adopted`; reactive (v1.5.2 MCP-over-ACP, v1.5.3 Remote ACP) when their respective upstream specs stabilize; reactive (v1.5.8 A2UI payload carrier) when an ACP client asks for rich-UI rendering. v1.5.7 (Toad smoke) is adoption-gated on `docs/feature-tracking/tui.md`. |
| `2026-07-15-sb-checkpoint-stash-clobber.md` | Recurring: auto-checkpoint hook re-applies a `git stash` over in-flight subagent edits. | ✅ **Resolved (2026-09-19)** — both halves are now in place. The session-buddy `SubagentDetector` read-side is wired into `policy.py` + `orchestrator.py`, and the **producer** landed in session-buddy commit `149f68e1` (`SubagentDetector.write()` + lifecycle hook + CLI + MCP tool). Mahavishnu wraps `SessionBuddyPool.worker_execute`/`worker_execute_batch` with the `session_buddy_subagent_marker` MCP tool (`mahavishnu/pools/session_buddy_pool.py:219,326`), so spawned workers create and clear the lockfile. The "functionally dormant" caveat was removed from `subagent_detector.py`. Closed by `docs/followups/2026-09-19-sb-subagent-lockfile-producer.md`. |
| `2026-09-05-backup-cli-broad-typer-exit.md` | `_do_backup_restore`/`_do_backup_create` broad `except Exception` catches the `typer.Exit` raised on the False path → user sees both "Restore failed" and "Restore error:" on a benign failure. | ✅ **Resolved** — production fix at `mahavishnu/backup_cli.py:20-31,67-78`; regression test `test_backup_cli_extended.py::test_restore_command_handles_false_result` now asserts `"Restore error:" not in result.output`. |
| `2026-09-05-agno-memory-field-validator-silent-skip.md` | `AgnoMemoryConfig.validate_connection_string` is a `@field_validator` that does NOT run when `connection_string` is omitted → postgres backend silently accepted without connection string. | ✅ **Resolved** — production fix at `mahavishnu/core/config.py:131-149` (model_validator); regression tests `test_mahavishnu_config.py::test_connection_string_required_for_postgres` (tightened) + `test_config_extended.py::TestAgnoMemoryConnectionString::test_postgres_backend_with_explicit_none_raises` (already pinned). |
| `2026-09-05-metrics-schema-batch.md` | Consolidated record of three metrics-schema defects: the `calculate_percentiles` p50 branch returning lower-of-two-middles instead of the textbook median; missing input validation on percentile values; and `calculate_confidence_interval` declaring a `confidence` parameter it never uses (hardcoded `z = 1.96`). | ✅ **Resolved** — all three sections are complete. Fixes: `mahavishnu/core/metrics_schema.py:320` (p50 → `index = len // 2`), `:316-317` (raises `ValueError` outside `[0, 100]`), `:329-342` (new `_Z_SCORES` lookup). The three former notes are archived under `.archive/` — see the Archived table. |
| `2026-09-05-permissions-batch.md` | Consolidated record of three permissions defects: `PermissionChecker`'s dead cache fields; `request_accessibility` hard-coding the macOS trust prompt with no way for a CI caller to suppress it; and the mutable `PermissionInfo` dataclass. | ✅ **Resolved** — all three sections are complete (`mahavishnu/automation/permissions.py:69-71`, `:190-217`, `:26`). The `mahavishnu/automation/` package and its test suite were deleted along with the rest of the desktop-automation backend, so those paths no longer resolve; the batch note preserves them as the record of where each fix landed. The three former notes are archived under `.archive/`. |
| `2026-09-05-beartype-pytest-cov-py314.md` | `pytest --cov` triggers a `beartype.claw._clawstate` partial-initialization `ImportError` on every run after the first, due to a meta-path import-hook re-entrance race under Python 3.14. | ✅ **Resolved** — operational fix at `tests/unit/conftest.py:7-18` (`os.environ.setdefault("BEARTYPE_DISABLE_CLI_HOOKS", "1")`); canonical coverage gate now runs cleanly. The originally-proposed `beartype>=0.23` pin was *not* viable — `0.22.9` is still the latest PyPI release as of 2026-09-05. |
| `2026-09-05-worker-status-isoformat-crash.md` | `worker_status` `try/except` guards the timestamp subtraction but not the subsequent `.isoformat()` call → corrupted records with non-datetime `last_seen_at` crash the call. | ✅ **Resolved** — production fix at `mahavishnu/mcp/tools/worker_contract_tools.py:217-230` (isoformat call moved into the same try block); regression test `test_worker_contract_tools.py::test_workflow_status_handles_malformed_non_datetime`. |
| `2026-09-05-terminal-fixes-batch.md` | Consolidated record of three terminal-subsystem defects: `terminal_close_all` round-tripping empty-string IDs to `manager.close_all`; the `SessionID` regex `[a-zA-Z0-9_-]` rejecting legitimate adapter IDs (e.g. macOS Terminal dots); and `validate_command_safety` substring matching producing real false positives. | ✅ **Resolved (2026-10-18)** — all three sections are complete. Fixes: `mahavishnu/mcp/tools/terminal_tools.py:168-180` (empty-ID filter) and `:20-26` (regex widened to `[a-zA-Z0-9._-]`); `validate_command_safety` closed by commit `13e7bf95` (operator signoff on Shape B — shell-chain with word-boundary — dropping 7 false-positive patterns and tightening the destructive shell-chain regex). The three former notes are archived under `.archive/`. |
| `2026-09-05-websocket-broadcaster-default.md` | `getattr(settings, "websocket_enabled", True)` silently defaults to ON for malformed settings; `WebSocketBroadcaster.__init__` requires `server` positionally. | ✅ **Resolved** — production fixes at `mahavishnu/websocket/integration.py:66` (default flipped to `False`, fail-closed) and `:303` (`server: ... \| None = None`); regression tests `test_websocket_module_integration.py::TestStartWebSocketServerDisabled::test_default_websocket_enabled_setting_is_false` (renamed from `_is_true`) + `::TestWebSocketBroadcasterHelper::test_init_no_args`. |
| `2026-06-29-crow-mcp-client-wiring.md` | `mahavishnu mcp start` crash — crow adapter constructed with `mcp_client=None`. | ✅ **Addressed** for stated scope (helper + 3 call sites + tests). Adjacent gaps: no end-to-end env-precedence test; `core/adapters/worker.py:72-75` non-CLI caller still passes `None`. |
| `2026-06-29-opensearch-diverged-flags.md` | Duplicate `OPENSEARCH_AVAILABLE` flags can diverge and silently swallow tasks. | ✅ **Resolved for live paths** — `opensearch_integration.py` + `dead_letter_queue.py` share `opensearch_constants.py` (guard test enforces it). Residual: the **deprecated, test-only** `workflow_state.py:17-23` keeps its own flag, but its OpenSearch path is retired — no live divergence risk. |
| `2026-09-05-mahavishnu-pool-error-code-attribute.md` | `MahavishnuPool.start()` referenced nonexistent `MahavishnuError.code` attribute (ty error). | ✅ **Resolved** — production fix at `mahavishnu/pools/mahavishnu_pool.py:113` (`exc.code` → `exc.error_code`); regression tests `test_mahavishnu_pool.py::test_start_swallows_resource_not_found_for_unknown_worker_type` + `::test_start_reraises_non_resource_not_found_errors` (both pass). |
| `2026-09-05-ai-dep-group-transitive-bloat.md` | `pydantic-ai-slim[mcp,openai,anthropic,google,groq]` pulls 5 LLM SDKs plus 10+ `google-cloud-*` packages (incl. secret-manager, storage) and 3 overlapping MCP packages. | ✅ **Shipped (closed 2026-10-18)** — reclassified from `active` to `shipped`: no install-footprint problem surfaced in the ~5 weeks since the note was filed, the `ai` group remains optional and opt-in via `uv sync --group ai`, and the split into per-provider sub-groups was filed for "future consideration when the install footprint becomes a real problem". The note is closed; re-file rather than re-open if a constrained CI runner ever surfaces the bloat. |

## Archived (`.archive/`)

Resolved notes, kept for the record.

> **Corrected 2026-11-28 — the archive is NOT git-tracked.** An earlier
> revision of this index claimed these files are "git-tracked and never
> deleted — `.gitignore` re-includes `docs/followups/.archive/`". That
> was false: `.gitignore` has no `!` negation for this path (it carries
> the repo-wide `.archive/` / `**/.archive/` ignores at `.gitignore:498-499`),
> `git ls-files docs/followups/.archive/` returns **0** files, and the
> directory holds 21 **untracked** files. A fresh checkout has none of
> them, so the record does *not* survive a clean checkout unless the
> ignore is changed or the files are committed. See
> `docs/decisions/2026-10-03-plans-specs-canonical-paths.md:68-69`,
> which repeats the same false claim.

| File | Topic | Why archived |
|------|-------|--------------|
| `.archive/2026-09-10-changepoint-two-stage-polish.md` | Tier 1 changepoint two-stage polish — 11 LOW review items. | ✅ **Resolved (2026-12-28)** — 10 items landed in 2026-09-10 commits (`3578991b`, `1e7f82ab`, `f6c96b67`, `c8b73d3a`, `4cf5b4c7`, `378844e0`, `1aadb297`, `4c5b308a`, `e3922054`, `301d9273`), LOW-3 skipped per reviewer ("document but don't change"); verified in the tree 2026-12-28 (116 tests pass). |
| `.archive/2026-06-29-dlq-silent-fallback.md` | DLQ silently falls back to a per-process in-memory deque when OpenSearch is down (data loss). | ✅ **Resolved (2026-07-16)** — the opt-in flag `dlq.fail_on_opensearch_unavailable` now reaches the production DLQ at `dlq_integration.py:387`; runtime write failures honor fail-closed (persist-then-append), so a failing write raises `ExternalServiceError` with no memory-only phantom. Verified by `tests/unit/core/test_dlq_integration.py::test_fail_closed_flag_propagates_from_config` and `tests/unit/core/test_dead_letter_queue_fail_closed.py::test_runtime_write_failure_raises_when_fail_closed`. |
| `.archive/2026-09-05-metrics-schema-p50-formula.md` | `calculate_percentiles` p50 branch returned lower-of-two-middles instead of the textbook median. | ✅ **Resolved (2026-09-05)** — fix at `mahavishnu/core/metrics_schema.py:320` (`index = len // 2`); 9 test assertions updated. Consolidated into `2026-09-05-metrics-schema-batch.md`. |
| `.archive/2026-09-05-metrics-schema-no-input-validation.md` | `calculate_percentiles` silently accepted negative or >100 percentile values. | ✅ **Resolved (2026-09-05)** — fix at `mahavishnu/core/metrics_schema.py:316-317` (raises `ValueError` outside `[0, 100]`); regression tests `test_metrics_schema_extended.py::test_negative_percentile_raises_value_error` + `::test_percentile_over_100_raises_value_error`. Consolidated into `2026-09-05-metrics-schema-batch.md`. |
| `.archive/2026-09-05-metrics-schema-confidence-dead-parameter.md` | `calculate_confidence_interval` declared a `confidence` parameter it always ignored (hardcoded `z = 1.96`). | ✅ **Resolved (2026-09-05)** — fix at `mahavishnu/core/metrics_schema.py:329-342` (new `_Z_SCORES` lookup) + `_MIN_SAMPLE_SIZE_FOR_CI` constant; regression tests `test_metrics_schema_extended.py::test_higher_confidence_yields_wider_interval` + `::test_unknown_confidence_falls_back_to_1_96`. Consolidated into `2026-09-05-metrics-schema-batch.md`. |
| `.archive/2026-09-05-permissions-dead-cache-fields.md` | `PermissionChecker._cached_accessibility` and `_cached_screen_recording` were set in `__init__` but never read or written. | ✅ **Resolved (2026-09-05)** — fix at `mahavishnu/automation/permissions.py:69-71` (fields deleted). The `mahavishnu/automation/` package has since been deleted with the desktop-automation backend, so the path no longer resolves. Consolidated into `2026-09-05-permissions-batch.md`. |
| `.archive/2026-09-05-permissions-accessibility-prompt.md` | `request_accessibility` hard-coded `{"kAXTrustedCheckOptionPrompt": True}` with no way for a CI caller to suppress the dialog. | ✅ **Resolved (2026-09-05)** — fix at `mahavishnu/automation/permissions.py:190-217` (new `prompt: bool = True` parameter). That package has since been deleted with the desktop-automation backend. Consolidated into `2026-09-05-permissions-batch.md`. |
| `.archive/2026-09-05-permissions-mutable-dataclass.md` | `PermissionInfo` dataclass was mutable; `recovery_hint` could be clobbered by a caller sharing the instance. | ✅ **Resolved (2026-09-05)** — fix at `mahavishnu/automation/permissions.py:26` (`@dataclass(frozen=True)`). That package has since been deleted with the desktop-automation backend. Consolidated into `2026-09-05-permissions-batch.md`. |
| `.archive/2026-09-05-terminal-send-regex-mismatch.md` | `SessionID` Annotated regex `[a-zA-Z0-9_-]` rejected legitimate adapter IDs (e.g. macOS Terminal dots). | ✅ **Resolved (2026-09-05)** — fix at `mahavishnu/mcp/tools/terminal_tools.py:20-26` (regex widened to `[a-zA-Z0-9._-]`); regression test `test_terminal_tools.py::TestTerminalSend::test_session_id_with_dots_accepted`. Consolidated into `2026-09-05-terminal-fixes-batch.md`. |
| `.archive/2026-09-05-terminal-close-all-empty-id-roundtrip.md` | `terminal_close_all` coerced missing IDs to `""` and round-tripped them to `manager.close_all`. | ✅ **Resolved (2026-09-05)** — fix at `mahavishnu/mcp/tools/terminal_tools.py:168-180` (filter added); regression tests `test_terminal_tools.py::TestTerminalCloseAll::test_close_all_handles_missing_ids` (updated) + `::test_close_all_skips_all_empty_ids` (new). Consolidated into `2026-09-05-terminal-fixes-batch.md`. |
| `.archive/2026-09-05-terminal-validate-command-safety.md` | `validate_command_safety` substring matching blocked legitimate ops (`pkill`, `killall`, `kill -9`, `&& rm`, `ncat` matching `concat`, etc.). | ✅ **Resolved (2026-10-17, commit `13e7bf95`)** — operator signoff on **Shape B (shell-chain with word-boundary)** landed; the 7 utility-name overlap patterns were dropped from `DANGEROUS_COMMAND_PATTERNS` and the destructive shell-chain patterns tightened to a word-boundary regex. The note's own frontmatter still reads `status: active`; the resolution is recorded in `2026-09-05-terminal-fixes-batch.md` §3. Consolidated into that batch note. |
| `.archive/2026-09-14-akosha-hnsw-on-duckdb.md` | Akosha's `code_graphs_feed` ingester issues `CREATE INDEX ... USING HNSW` against its DuckDB-backed `HotStore`; DuckDB has no native HNSW index type (its documented capability is ART via the `vss` extension), so the planner raises `Binder Error: Unknown index type: HNSW` on every poll cycle. Discovered during the 2026-09-14 akosha `/health=503` investigation. | 🔴 **Open** — frontmatter `status: draft`; the body says "Open". Out of scope for `docs/plans/.archive/2026-09-14-common-mcp-client-transport-unification.md` (Phase 5 stub at §3 + §5.5); tracked here so the discovery is not lost. The likely fix is to port the statement to the DuckDB backend's ART/`vss` capability set rather than copy the pgvector backend's HNSW. |
| `.archive/2026-09-05-integration-test-environmental-blockers.md` | 9 canonical-gate failures all environmental: `duckdb` undeclared (4), `session_buddy` cross-repo (5), `hatchet-sdk` opt-group (1); xdist state contamination in `test_worktree_mcp_tools` (4) remains separately tracked. | ✅ 9 of 13 resolved — commit `d6809e5e` added `pytest.importorskip` / `pytest.mark.skipif` guards to 5 test files. The 4 xdist failures in `test_worktree_mcp_tools` remain open but are isolated to that one test class. Archived 2026-09-06 via `git mv`. |
| `.archive/2026-07-15-comprehensive-hooks-cleanup-checkpoint.md` | Session checkpoint: 3-wave comprehensive-hooks cleanup (complexity refactor, ty/DRY fix, PEP 735 manifest reshuffle). | ✅ All described changes present in `HEAD` (audit-verified). |
| `.archive/2026-07-15-bodai-hooks-sb-debug.md` | Pickup prompt: debug Session-Buddy MCP transport drops (`-32000`) + audit Bodai Claude Code hook firing. | ✅ **Resolved** — root cause is `.claude/settings.json` flat-layout (silently ignored) + multi-session MCP contention, not a server bug. Failing test pinned at `tests/unit/test_claude_settings_hooks_format.py`; fix documented in paired `.archive/2026-07-15-bodai-hooks-sb-debug-resolution.md` (not auto-applied per multi-session safety policy). |
| `.archive/2026-07-15-bodai-hooks-sb-debug-resolution.md` | Paired resolution doc: root-cause + failing test + proposed fix for the flat-layout bug. | ✅ Resolution written and archived together with its pickup note (per lifecycle rule's "2026-07-15 style"). Open follow-up: multi-session MCP contention architectural fix tracked under new followup entry. |
| `.archive/2026-06-29-agno-adapter-config-field-path.md` | Agno adapter rejected user config via duplicated config classes and silently fell back to Ollama. | ✅ Canonical shared classes + 3 regression tests verified in current code. |
| `.archive/2026-06-29-pydantic-settings-source-resolution.md` | pydantic-settings merge order let YAML mask env/`local.yaml` overrides for nested settings. | ✅ Source-order fix + 36-test regression suite + original reproduction all pass. |
| `.archive/2026-07-16-session-worktree-isolation.md` | Per-session git worktree isolation (Phase 1-6 + Phase 8 commit `206f23d`). | ✅ All commits referenced are in `HEAD`; frontmatter `status: complete`. Archived 2026-09-05 via `git mv`. |
| `.archive/2026-07-16-dlq-fail-closed-session-checkpoint.md` | Historical checkpoint from 2026-07-16 session: DLQ fail-closed wiring (Phases 1-3) + followups lifecycle policy. | ✅ Describes completed work, all referenced files in `HEAD`. Archived 2026-09-05 via `git mv`. |
| `.archive/2026-07-16-multi-session-mcp-contention.md` | Multi-Claude-session MCP contention: 4 concurrent Stop hooks fire `sb_checkpoint.py` simultaneously; `session-buddy` singleton `threading.Lock` blocks uvicorn event loop → `-32000 transport dropped`. | ✅ **Resolved** — single-flight coalescing + `asyncio.to_thread` wrappers landed in session-buddy commits `b86fbcbf`/`3c83f33d`/`d67a531c`/`4e661221`/`8b168816`/`1043ffec`. Integration test `tests/integration/test_concurrent_checkpoint_load.py` flips RED → GREEN (~41s for 6 parallel calls, within 1.5× single-call budget). Plan: `docs/plans/2026-07-16-checkpoint-async-refactor.md`. |
| `.archive/2026-09-14-audit-orphans-residual-caller-detection.md` | `audit_orphans.py` residual caller-detection coverage: cross-module `__all__` walker + per-symbol wiring for 13 KEEP+DEFER production methods (auth, app, ecosystem, evidence, worktree-coord, capability-tools, pool-queueing, ws-broadcast). | ✅ All 3 acceptance criteria met. (1) Cross-module `__all__` walker shipped in commit `8c503e30` (`scripts/audit_orphans.py:_add_cross_module_all_refs`). (2) KEEP+DEFER symbols wired via the MCP registrar plan `fea18b7b` (11 tasks); 3 `unsubscribe_from_*` examples marked "leave intact" per the followup's own recommendation. (3) Audit re-run exits 0 with `--include-tests --exclude scripts` at 30/90/365-day lookbacks (verified 2026-09-19). |

## Lifecycle

How a note moves open → resolved → archived, and how you know which state
it's in.

### Status convention

- Every note carries a `**Status:**` line near the top. Values in use:
  `open` / `Recurring defect` / `Partially resolved` / `Resolved`.
- A `Resolved` claim **should cite the fix location and a named regression
  test** so it can be re-verified. Treat an *uncited* `Resolved` as a claim,
  not a guarantee.

### Closing and archiving

- When a note is genuinely resolved (fix **and** test present), `git mv` it
  into `docs/followups/.archive/`. **Never delete it** — the record must
  survive for anyone reading the working tree.
  **But note what `git mv` does not do here:** `.gitignore` ignores
  `**/.archive/` (`.gitignore:499`), so a note moved into
  `docs/followups/.archive/` stops being tracked — it becomes an
  untracked file on disk. `git ls-files docs/followups/.archive/` returns
  0 files today, and a fresh checkout contains none of the 21 archived
  notes. If a note must survive a clean checkout, it has to be committed
  from inside the archive (via a `!` negation or a forced add), not
  merely `git mv`-ed into it.
- Move the note's row from the **Active** table to the **Archived** table in
  this index at the same time.
- 2026-07-15 style: some threads instead close by writing a paired
  `-resolution.md` note; when that lands, archive the pickup prompt and its
  companion notes together.

### How you know a follow-up is addressed

- **This index's "Verified state" column is the *verified* column, not
  the note's own `**Status:**` line** — but it is not, by itself, the
  source of truth. It is the index's record of the state confirmed
  against the current code, and it is only as good as its last review.
  When the two disagree, the note's frontmatter `status:` and the code
  decide, and the column is the thing that was wrong.
- The 2026-07-16 audit found two notes (`dlq-silent-fallback`,
  `opensearch-diverged-flags`) that self-declare `Resolved` while the current
  code is only partially fixed. That gap is exactly why the verified-state
  column exists and why `Resolved` claims should cite a runnable test.
- **Corrected 2026-11-28:** this section previously claimed the column
  "is the source of truth" outright. It was not — the column had drifted
  from the notes it indexed in three places (the
  `sb-checkpoint-stash-clobber` producer claim, the
  `terminal-validate-command-safety` open claim, and the
  `ai-dep-group-transitive-bloat` deferred claim). All three are now
  corrected, and each corrected row cites the evidence.

### Relationship to `docs/decisions/`

This directory follows the same conventions as `docs/decisions/`
(a README index plus archive-on-completion into `.archive/`, never delete).
The policy is recorded at `docs/decisions/followups-lifecycle.md`.
