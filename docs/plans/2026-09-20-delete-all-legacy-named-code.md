---
date: 2026-09-20
status: complete
role: implementation
topic: delete-all-legacy-named-code
last_reviewed: 2026-10-17
superseded_by:

# Verified complete 2026-10-17 (crackerjack repo):
# - `crackerjack/integration/legacy_mcp_client.py` deleted
# - `LegacyMCPSettings` class gone from `crackerjack/config/settings.py`
# - `LegacySOPPersister` class gone from `crackerjack/sop/persisters.py`
# - Zero `LegacyMCPSettings|LegacyMCPConfig|LegacyMCPClient|LegacyAdapterLearner|
#   LegacyMCPAdapterLearner|LegacySOPPersister` references in crackerjack/ or tests/
# - The `crackerjack/docs/followups/2026-09-14-delete-storage-mcp-client-after-decomposition.md`
#   followup still needs its status flipped to complete (Phase 5 of the plan)
---

# Plan: Delete all remaining legacy-named code

## Context

The previous rename plan (`legacy_integration.py` → `adapter_learning.py`) cleaned up the main integration module, but left four legacy-named surfaces behind because their right answer was **deletion**, not rename. The user has now asked for those deletions to happen:

1. `crackerjack/integration/legacy_mcp_client.py` — legacy MCP transport wrapper
2. `crackerjack/config/settings.py:366 LegacyMCPSettings` — orphan settings class
3. `crackerjack/sop/persisters.py:32 LegacySOPPersister` — unimplemented stub
4. Stale tests that reference symbols removed during the 2026-09-20 decommissioning of the standalone MCP server component

**Verdict from evidence (per Explore agent's mapping)**:

- **All three modules/classes have ZERO production consumers.** `LegacyMCPConfig` / `LegacyMCPClient` has no internal callers (the docstring's claimed consumers — `failure_metrics_repository.py`, `legacy_integration.py` — have already been gutted). `LegacyMCPSettings` is not referenced anywhere except its own definition; not wired into `CrackerjackSettings` root model. `LegacySOPPersister` is a stub where every method raises `NotImplementedError` (the retired server's `project_sops` collection will never land).
- **All stale tests have ZERO surviving test cases.** `test_aio_thread_leak_regression.py`, `legacy_mcp_adapter_learner_test.py`, `legacy_mcp_client_test.py` are 100% obsolete (every test in them dies when the corresponding code is gone).
- **Zero cross-repo blast radius.** Grep across `mahavishnu`, `session-buddy`, `akosha`, `mcp-common`, `oneiric` shows no source-code importers of any of these symbols. Markdown mentions in those repos are historical artifacts.

**Intended outcome**: crackerjack no longer contains a single legacy-named symbol. New readers land on the current state (SQLite-only adapter learner, in-memory SOP persister, settings without the legacy MCP client) without having to learn what the retired standalone MCP server was or why it's gone.

**Out of scope (intentional non-changes)**:

- `crackerjack/services/failure_metrics_repository.py` — flagged by the Explore agent as a related "silent no-op wrapper" left over from the same decommissioning, but the user did not ask for it and it has live consumers (`failure_recorder.py:14,93`, `improvement_generator.py:12,39`). Cleaning it up would require migrating those callers to Mahavishnu's `mcp__mahavishnu__upsert_service` / `mcp__mahavishnu__record_event` per `crackerjack/docs/followups/2026-09-14-delete-storage-mcp-client-after-decomposition.md` § "What to delete" #2a. That's a separate Mahavishnu-tools migration, not a legacy-cleanup task.
- Cross-repo markdown artifacts referencing the legacy MCP client (`mahavishnu/reports/`, `mahavishnu/docs/superpowers/plans/`, etc.) — historical only; the docs-audit convention is to leave historical mentions in place.
- `crackerjack/docs/followups/2026-09-14-delete-storage-mcp-client-after-decomposition.md` — keep the followup document itself but flip its `status: draft` → `status: complete` (or similar) once the deletion lands. This signals to future readers that the work is done.

## Approach

### Phase 1 — delete the three modules/classes

**1a. `crackerjack/integration/legacy_mcp_client.py`**: `git rm`.

**1b. `crackerjack/config/settings.py:366`** — delete the `LegacyMCPSettings` class. Open the file, identify the exact class block (it's 5 lines: class header + 4 field assignments), and remove it. Check whether the file imports `OneiricMCPConfig` *only* for this class — if removing the class leaves `OneiricMCPConfig` unused, remove that import too.

**1c. `crackerjack/sop/persisters.py:32`** — delete the `LegacySOPPersister` class (all three methods raise `NotImplementedError`; the class is documented as a stub awaiting a never-implementing legacy feature). Remove from the same file's import block if it references any now-unused module imports.

**1d. `crackerjack/sop/__init__.py:14,20`** — remove `LegacySOPPersister` from the `from … import …` block and from the `__all__` list.

### Phase 2 — delete three entirely-obsolete test files

All three files contain only tests for symbols being deleted in Phase 1; no test cases survive:

- `git rm crackerjack/tests/integration/legacy_mcp_client_test.py` — 286 lines, all `LegacyMCPClient` / `LegacyMCPConfig` tests
- `git rm crackerjack/tests/integration/legacy_mcp_adapter_learner_test.py` — 204 lines, all `LegacyMCPAdapterLearner` tests
- `git rm crackerjack/tests/integration/test_aio_thread_leak_regression.py` — regression test specifically for the now-deleted `LegacyAdapterLearner`; even its docstring names the regression target

### Phase 3 — trim `crackerjack/tests/integration/test_adapter_learning.py`

The file has ~250 lines of dead tests that pass via `import crackerjack.integration.legacy_integration as mod` (a module that no longer exists). They fail at collection time, blocking the alive tests from being collected.

Delete in order:

- **Line 18**: `from crackerjack.integration.legacy_mcp_client import LegacyMCPConfig` — import is gone with the module
- **Lines 20-32**: `_LEGACY_HAS_ASYNC_CONNECTION` block + `requires_legacy_async_connection` decorator — only used by the dead `TestLegacyAdapterLearner`
- **`TestLegacyAdapterLearner` class** (around lines 364-422, gated by `requires_legacy_async_connection`)
- **`TestFactoryBackendSelection` class** (around lines 460-660, mostly dead — but `test_sqlite_backend_explicit` at lines 416-423 is alive; **lift that one test out** into a new top-level class or append it to an existing alive class like `TestCreateAdapterLearner` before deleting `TestFactoryBackendSelection`)
- **Three module-level tests at the end** (~lines 688-760) — `test_factory_prefers_mcp_when_server_reachable`, `test_factory_falls_back_to_noop_when_everything_fails`, `test_factory_respects_legacy_mcp_disabled_flag` — all monkeypatch `_load_legacy_mcp_config` on a gone module

Keep the alive classes verbatim: `TestAdapterAttemptRecord`, `TestNoOpAdapterLearner`, `TestCreateAdapterLearner` (with my 4 quarantine tests), `TestSQLiteAdapterLearner`, `TestAdapterLearningIntegration`. The lifted `test_sqlite_backend_explicit` test joins the survivors.

### Phase 4 — trim `tests/unit/test_sop_evolution.py`

The `LegacySOPPersister` is deleted in 1c, so its two tests must go too:

- **Import block** (line 34): drop `LegacySOPPersister`
- **Class `TestLegacySOPPersister`** (lines 256-280) — two tests, both stub-validation. `test_stub_raises_not_implemented` and `test_stub_is_sop_persister`. Delete the whole class.
- **Module docstring** (line 13): drop the line "`LegacySOPPersister` stub raises `NotImplementedError` (documented stub)"

### Phase 5 — mark the decomp followup done

Open `crackerjack/docs/followups/2026-09-14-delete-storage-mcp-client-after-decomposition.md` and update the front-matter:

- `status: draft` → `status: complete`
- `last_reviewed: 2026-09-14` → `last_reviewed: 2026-09-20`

This is a low-stakes metadata update so future readers see the work is done. The body stays as historical context.

## Files to modify (summary)

| File | Change |
|---|---|
| `crackerjack/integration/legacy_mcp_client.py` | **delete** |
| `crackerjack/config/settings.py` | remove `LegacyMCPSettings` class (+ clean up `OneiricMCPConfig` import if now unused) |
| `crackerjack/sop/persisters.py` | remove `LegacySOPPersister` class |
| `crackerjack/sop/__init__.py` | remove `LegacySOPPersister` from imports + `__all__` |
| `crackerjack/tests/integration/legacy_mcp_client_test.py` | **delete** |
| `crackerjack/tests/integration/legacy_mcp_adapter_learner_test.py` | **delete** |
| `crackerjack/tests/integration/test_aio_thread_leak_regression.py` | **delete** |
| `crackerjack/tests/integration/test_adapter_learning.py` | trim ~250 lines of dead tests; lift alive `test_sqlite_backend_explicit` test |
| `crackerjack/tests/unit/test_sop_evolution.py` | drop `TestLegacySOPPersister` class + import |
| `crackerjack/docs/followups/2026-09-14-delete-storage-mcp-client-after-decomposition.md` | update `status` to `complete`, `last_reviewed` to today |

## Verification

1. **Zero legacy references survive in production code**:

   ```bash
   rg -l "LegacyMCPSettings|LegacyMCPConfig|LegacyMCPClient|LegacyAdapterLearner|LegacyMCPAdapterLearner|LegacySOPPersister" \
      --type py ~/Projects/crackerjack/crackerjack/
   ```

   Expected: zero hits.

2. **Zero legacy references in intact tests**:

   ```bash
   rg -l "LegacyMCPSettings|LegacyMCPConfig|LegacyMCPClient|LegacyAdapterLearner|LegacyMCPAdapterLearner|LegacySOPPersister|legacy_mcp_client|crackerjack\.integration\.legacy_integration" \
      --type py ~/Projects/crackerjack/tests/
   ```

   Expected: zero hits (only historical CHANGELOG.md / docs/ matches remain).

3. **Tests pass** (the same set that passed before this plan):

   ```bash
   cd ~/Projects/crackerjack && .venv/bin/pytest \
     crackerjack/tests/integration/test_adapter_learning.py \
     crackerjack/tests/unit/core/test_adapter_learning_integration.py \
     crackerjack/tests/unit/test_sop_evolution.py \
     --no-cov -v
   ```

   Expected: all in-scope tests pass. No legacy-related failures or skips (since the dead tests are now deleted, not skipped).

4. **Type check + refurb**:

   ```bash
   cd ~/Projects/crackerjack && .venv/bin/ty check crackerjack/
   .venv/bin/refurb crackerjack/
   ```

   Expected: All checks passed! / exit 0.

5. **End-to-end smoke test** (the renamed factory still works in mahavishnu):

   ```bash
   cd ~/Projects/mahavishnu && ~/Projects/crackerjack/.venv/bin/python -c "
   from pathlib import Path
   from crackerjack.integration.adapter_learning import (
       AdapterLearningIntegration,
       SQLiteAdapterLearner,
       create_adapter_learner,
   )
   learner = create_adapter_learner(
       enabled=True,
       db_path=Path('.crackerjack/adapter_learning.db'),
       min_attempts=5,
   )
   print(f'{type(learner).__name__} enabled={learner.is_enabled()}')
   "
   ```

   Expected: `SQLiteAdapterLearner enabled=True`. (The renamed module from the prior plan still imports cleanly with the surrounding legacy code gone.)

6. **Cross-repo blast radius check**:

   ```bash
   rg "from crackerjack.integration.legacy_mcp_client|from crackerjack.config.settings.*LegacyMCPSettings|LegacySOPPersister" \
      ~/Projects/mahavishnu ~/Projects/session-buddy \
      ~/Projects/akosha ~/Projects/mcp-common ~/Projects/oneiric
   ```

   Expected: zero hits.

## Precedent

- `crackerjack/docs/followups/2026-09-14-delete-storage-mcp-client-after-decomposition.md` — the existing followup already prescribes Phase 1a and the test-file deletions from this plan; we're executing it. Phases 1b-1d extend scope to cover settings and SOP, which the existing followup did not.
- Bodai pre-1.0 policy (`crackerjack/docs/followups/2026-09-14-delete-storage-mcp-client-after-decomposition.md` § "Risks"): "default to 'no alias' per Bodai pre-1.0 policy" — no deprecation shim, no backward-compat re-export. Hard delete.
- `crackerjack/integration/__init__.py` re-export from the prior rename — already clean (verified by the rename plan's verification step).
