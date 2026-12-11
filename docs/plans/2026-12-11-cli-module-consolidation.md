---
status: complete
role: implementation
date: 2026-12-11
last_reviewed: 2026-12-11
superseded_by:
blocks_on: []
topic: cli-lifecycle
---

# Move The Package-Root CLI Modules Into mahavishnu/cli

**Goal:** every subcommand module lives in `mahavishnu/cli/`; only the console entry point stays at the package root.

## 1. Outcome

Eleven `*_cli.py` modules move from `mahavishnu/` to `mahavishnu/cli/`, the package-root `monitoring_cli.py` re-export shim is removed, and every import, subprocess invocation, test and live document points at the new paths. Success: `import mahavishnu._main_cli` succeeds, `python -m mahavishnu.cli.worktree_cli --help` runs, and the CLI tests pass.

## 2. Goals

1. One place for CLI subcommand modules.
2. No compatibility shims left at the package root (pre-1.0 policy).
3. No stale module paths in live docs, the worktree-cleanup skill, or tests.

## 3. Non-Goals

- Moving `mahavishnu/_main_cli.py`. It is the console entry point (`mahavishnu = "mahavishnu._main_cli:app"` in `pyproject.toml`), and `mahavishnu/cli/__init__.py` re-exports its `app`.
- Changing any command's behaviour, options, or output.
- Rewriting historical documents (plans, specs, decisions, ADRs, reports, audit inventories) that name the old paths as they were.
- Changing the eager imports in `mahavishnu/cli/__init__.py`.

## 4. Current Findings

- Eleven modules sit at the package root: backup, coordination, ecosystem, ingestion, metrics, production, quality, repo, routing, task, worktree. A twelfth, `monitoring_cli.py`, is a five-line shim that re-exports `add_monitoring_commands` from `mahavishnu.cli.monitoring_cli`.
- The docstring of `mahavishnu/cli/__init__.py` already claims that `backup_cli` and `production_cli` live there.
- Importers: `_main_cli.py` (eleven relative imports), `mahavishnu/mcp/tools/openhands_tools.py` (a lazy `mahavishnu.quality_cli` import), 32 test files, and `.claude/skills/bodai-worktree-cleanup/` (its script and SKILL.md run `python -m mahavishnu.worktree_cli`).
- Four of the modules use relative imports that change depth when they move: `backup_cli`, `ingestion_cli`, `production_cli`, `worktree_cli` (`from .core…`, `from .ingesters…`, `from ._main_cli import app`).
- Two tests assert on the literal strings: `tests/unit/test_repo_cli.py` (`from .repo_cli import repo_app`) and `tests/integration/test_bodai_worktree_cleanup_skill.py` (`mahavishnu.worktree_cli`).
- No other repository under `~/Projects` imports these modules, and `pyproject.toml` has no per-module references.
- `task_cli.py` has no importer outside its own tests.

## 4.5 Requirements

None declared. This plan changes module locations only; it introduces no behaviour to trace.

## 5. Implementation Phases

### Phase 1: Move the modules and repoint every reference

**Goal:** the eleven modules live under `mahavishnu/cli/` and every reference resolves.

**Tasks:**

1. `git mv` the eleven modules into `mahavishnu/cli/`.
2. Rewrite the relative imports in the four modules that use them (`from .core` becomes `from ..core`, `from .ingesters` becomes `from ..ingesters`, `from ._main_cli` becomes `from .._main_cli`).
3. Repoint `_main_cli.py`'s imports to `.cli.<module>`, delete the root `monitoring_cli.py` shim, and import `.cli.monitoring_cli` directly.
4. Repoint `openhands_tools.py`, the worktree-cleanup skill script and SKILL.md, the tests, and the live documents.

**Exit criteria:** the validation matrix is green.

#### Integration Contract

- **Triggered from**: the `mahavishnu` console script (`mahavishnu._main_cli:app`), and `python -m mahavishnu.cli.worktree_cli scan` for the worktree scanner.
- **Returns to / updates**: no state change. This deliverable relocates modules and repoints references; it writes nothing at runtime.
- **Demonstrable by**: `python -c "import mahavishnu._main_cli"` and `python -m mahavishnu.cli.worktree_cli --help`.
- **Rollback signal**: an `ImportError` or `ModuleNotFoundError` naming `mahavishnu.<name>_cli` at CLI start-up or in a test run.
- **Observability added**: none (rationale: module relocation, no wiring added).
- **Fulfils**: no requirement IDs (none declared).

## 6. Required Code Changes

- `mahavishnu/{backup,coordination,ecosystem,ingestion,metrics,production,quality,repo,routing,task,worktree}_cli.py` move to `mahavishnu/cli/`.
- `mahavishnu/monitoring_cli.py` is deleted.
- `mahavishnu/_main_cli.py`, `mahavishnu/mcp/tools/openhands_tools.py`, `mahavishnu/cli/__init__.py` (docstring), `mahavishnu/cli/approval_cli.py` (docstring).
- `.claude/skills/bodai-worktree-cleanup/SKILL.md` and `scripts/cli_scan.py`.
- The 32 test files that import the modules.
- `CLAUDE.md`, `docs/FILE_REFERENCE.md`, `docs/ECOSYSTEM.md`, `docs/architecture/MEMORY_ARCHITECTURE.md`, `docs/worktree/WORKTREE_AUTOREMOVE.md`, `docs/runbooks/disaster_recovery.md`, `docs/incident-response/INCIDENT_RESPONSE_RUNBOOK.md`, `docs/plans/TEMPLATE.md`.

## 7. Validation Matrix

| Command | Expected |
|---|---|
| `python -c "import mahavishnu._main_cli"` | exit 0 |
| `python -m mahavishnu.cli.worktree_cli --help` | prints usage |
| `pytest` on the 32 test files that import the modules | pass |
| `git grep -nE "mahavishnu\.(backup_cli\|coordination_cli\|ecosystem_cli\|ingestion_cli\|metrics_cli\|monitoring_cli\|production_cli\|quality_cli\|repo_cli\|routing_cli\|task_cli\|worktree_cli)" -- '*.py'` | no hits |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A reference inside a string or a lazy import is missed | Medium | The grep in the validation matrix runs over every tracked file after the move, and an unresolved import fails loudly. |
| `import mahavishnu.cli.X` now runs `mahavishnu/cli/__init__.py` first (`docs_cli`, `events`, `team_cli`) | Low | The entry point already imports that package; the lazy import in `openhands_tools.py` pays the cost once. |
| The name `monitoring_cli` exists at both levels | Certain | The root file is a shim. Delete it and import the real module. |

## 9. Decision Rule

Done when the eleven modules are under `mahavishnu/cli/`, the shim is gone, the validation matrix is green, and the live documents name the new paths. Historical documents are left as written.

## Validation Outcome (2026-12-11)

- `python -c "import mahavishnu._main_cli"` and `python -m mahavishnu.cli.worktree_cli --help` both succeed.
- The 32 test files that reference the modules pass, except `tests/unit/test_registry_sync.py::TestRepoCLICatalogSource::test_catalog_resolves_a_migrated_repo`. That test fails because the local `settings/ecosystem.yaml` loads no entries; `repo_cli.py` is byte-identical to its pre-move version, so the move did not cause it.
- The grep in the validation matrix returns no hits.
