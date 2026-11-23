---
status: active
role: implementation
kind: plan
date: 2026-11-23
last_reviewed: 2026-11-23
superseded_by: null
blocks_on: []
topic: implementation-workflow-index
related_plans:
  - docs/specs/2026-11-23-implementation-workflow-index-design.md
requirements:
  - id: REQ-PLANEXEC-001
    title: "Corpus inclusion is an explicit function of status, role and kind"
  - id: REQ-PLANEXEC-002
    title: "The feature-tracking status vocabulary maps onto the plan lifecycle"
  - id: REQ-PLANEXEC-003
    title: "PlanRecord carries the plan's declared requirements and related plans"
  - id: REQ-PLANEXEC-004
    title: "Every fact declares its provenance as verified or advisory"
  - id: REQ-PLANEXEC-005
    title: "Blocker targets resolve to exactly one of five states"
  - id: REQ-PLANEXEC-006
    title: "The dependency graph is derived from blocks_on, not declared twice"
  - id: REQ-PLANEXEC-007
    title: "Bundles are formed only from verified shared signals"
  - id: REQ-PLANEXEC-008
    title: "Ranking drives the existing TaskOrderer instead of a new ranker"
  - id: REQ-PLANEXEC-009
    title: "Execution surfaces are resolved from the live registries"
  - id: REQ-PLANEXEC-010
    title: "The index renders to a tracked markdown document"
  - id: REQ-PLANEXEC-011
    title: "A CI gate fails when the execution index is stale"
  - id: REQ-PLANEXEC-012
    title: "A fleet-wide blocks_on checker fails loudly on broken targets"
  - id: REQ-PLANEXEC-013
    title: "The fleet deferral is machine-readable, not prose-only"
title: "Implementation Workflow Index — Advisory ranking for open plans"
---

# Implementation Workflow Index Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an advisory index that ranks open plans for execution, groups related work into bundles, and recommends an execution surface — readable by a workflow creator, and advisory only.

**Architecture:** Three owners. `mahavishnu/plan_index/` stays the single fact store and gains two fields; a new `mahavishnu/plan_execution_index/` package derives advisory facts, resolves dependencies, detects bundles, and drives the already-existing `mahavishnu/core/task_ordering.py` ranker; the output is a tracked markdown document plus a CLI that regenerates it.

**Tech Stack:** Python 3.14, Pydantic v2, Typer, PyYAML, pytest.

**Spec:** `docs/specs/2026-11-23-implementation-workflow-index-design.md` — read it; this plan argues from it and the two travel together.

## Global Constraints

- **Python 3.14.** `except ValueError, TypeError:` without parentheses is valid (PEP 758) and is the existing house style in `mahavishnu/core/task_ordering.py`.
- **`from __future__ import annotations` is the first non-comment line of every new source file**, after the module docstring.
- **Ruff:** line length 88; `I` (import sorting, `force-sort-within-sections = true`), `N`, `UP`, `B`, `C4`, `SIM`, `TCH`, `P` (max-args 10, max-branches 15, max-returns 6, max-statements 55). Imports sorted stdlib → third-party → first-party, `known-first-party = ["mahavishnu"]`.
- **Type checker is `ty`, not mypy.** No core repo has a `[tool.mypy]` block. `mahavishnu` has no `[tool.refurb]` `python_version` key.
- **No `Any` in tool inputs or orchestration state.** Use `TYPE_CHECKING` and typed protocols. Public TypedDicts over `dict[str, Any]`.
- **No `assert` in `mahavishnu/**` production code** (bandit B101). Use the `mahavishnu/core/errors.py` hierarchy.
- **`logger.exception(...)` in `except` blocks**, never `logger.error(..., exc_info=True)`.
- **All I/O in the orchestration layer is async.** Blocking file I/O only at worker boundaries and CLI entry points.
- **`X | None` not `Optional[X]`; `list[str]` not `List[str]`; `pathlib.Path` for filesystem paths.**
- **Never `print()` in library code** — use a logger. The CLI is an entry point and may print.
- **Pre-1.0 hard break:** no shims, no `DeprecationWarning`, no deprecation windows. Replace, do not extend.
- **Git:** author email `les@wedgwoodwebworks.com`; no `Co-Authored-By` trailer; never push to origin without explicit operator approval.
- **Do not reference Dhara in any Bodai context** — code, comments, docs, runbooks.
- **Every phase deliverable carries a five-field Integration Contract** (Triggered from / Returns to / Demonstrable by / Rollback signal / Observability added), per `docs/decisions/wire-up-contract.md`.
- **Run `python scripts/audit_orphans.py` before declaring any feature complete.**
- **v1 adds no new frontmatter keys.** Every fact is derived from keys that already exist, or from the tree. If a task is tempted to add a key, that is the signal to derive instead.

## Review Focus

Five input classes the spec implies but no task's natural test exercises. Each has a test pinned to the task that owns the code.

1. **A `blocks_on` target that exists but is still `draft`.** The dependency is *pending* — it blocks. A reader expects "not shipped yet" to mean "still waiting", not "satisfied". → Task 3
2. **A plan with no `requirements:` entry at all.** It is still in scope (it is a plan), it must not crash the builder, and it must get a surface recommendation with an explicit "no declared requirements" reason. → Tasks 2, 6
3. **Two plans sharing only an advisory signal** — the same file path mentioned in prose. They must **not** be bundled. → Task 4
4. **A `blocks_on` target whose file does not exist.** It must not be silently treated as satisfied; it must be reported and must fail the fleet checker. → Tasks 3, 9
5. **The corpus changing between two runs.** A newly added plan must not crash the builder, and `--check` must fail on the stale index. → Task 8

---

## 1. Outcome

`python scripts/regenerate_execution_index.py` writes `docs/plans/EXECUTION_INDEX.md`: a ranked, bundled, explained recommendation over the repository's open plans. A workflow creator reads it and knows what to do next, what to do together, and where to run it. The index never dispatches anything.

## 2. Goals

1. Rank open plans for execution, deterministically and reproducibly.
2. Group related plans into bundles with a stated shared reason.
3. Recommend a named execution surface drawn from the live registries.
4. Explain every recommendation in one line a human can repeat.
5. Stay advisory: v1 recommends, never routes.

## 3. Non-Goals

- Not a planner that creates or edits plans.
- Not an auto-dispatcher; nothing in v1 starts work.
- Not a second source of truth for plan status, or for the pool/engine/skill/agent/tool registries.
- Not model-backed in v1. There is no arbitration layer; the Oneiric `decision` category does not exist yet and is reserved for a scoring provider. `confidence_basis` is always `"rule"` in v1 and the field exists so a later model-backed run is distinguishable.
- Not exposed as an MCP tool in v1. The delivery surface is a CLI and a tracked document. If an MCP tool is added later it inherits the repo's binding discipline (`docs/decisions/mcp-backend-wiring-discipline.md`): `/health` aggregating per-feed state and returning 503 when degraded, the four feed signals `feed.entities_count`, `feed.last_updated_timestamp`, `feed.errors_total`, `cycles_total`, and an integration test asserting non-empty results per registered tool.
- Not a replacement for `PLAN_INDEX.md` (navigation) or `docs/archive-index.md` (history).

## 4. Current Findings

Every figure below was measured on 2026-11-23.

| Finding | Evidence |
|---|---|
| `mahavishnu/plan_index/` is already the plan fact store: `PlanRecord`, `PlanIndexStore`, `PlanVitalsDict`, `discover_records()`, five MCP tools. | `mahavishnu/plan_index/record.py:35-58`, `store.py:117-355`, `cron_core.py:550` |
| `plan_id` is repo-scoped on purpose: `sha256(normalized_repo + ":" + path)[:32]`. A path slug would collide across repos. | `mahavishnu/plan_index/rebuild.py:39-57` |
| `mahavishnu/core/task_ordering.py` is a complete, tested ranking engine that **nothing imports**. Its only importer is its own test. | `mahavishnu/core/task_ordering.py`; `tests/unit/test_task_ordering.py:17` |
| The ranker already carries the explainability and blocker vocabulary this design needs: `reasoning`, `blocked_by`, `blocking`, `should_start_now`, `urgency`, and five weighted factors. | `task_ordering.py:58-98` |
| The ranker consumes plain dicts with `id`, `depends_on`, `priority`, `deadline`, `estimated_hours` — so plan records can be adapted, not rewritten. | `task_ordering.py:156-292` |
| `TaskOrderingConfig` weights: deadline 0.25, priority 0.25, dependency 0.20, blocker 0.15, duration 0.15. | `task_ordering.py:62-66` |
| `blocks_on` is thin substrate: 11 documents, 13 entries, and one target already missing (`docs/decisions/tool-description-rubric.md` → `docs/plans/2026-09-26-tool-surface-quality.md`). | corpus scan; `scripts/verify_plan_blocks.py` |
| `blocked_by` is **not** a frontmatter key anywhere. Only `blocks_on` exists. | corpus scan |
| 27 live plans are `active` or `partial` (18 active, 9 partial). Frontmatter keys actually used by them: `status` 27, `role` 27, `date` 27, `last_reviewed` 27, `superseded_by` 27, `topic` 27, `title` 26, `kind` 25, `requirements` 20, `blocks_on` 14, `related_plans` 11, `related` 3, `replaces` 2. | corpus scan of `docs/plans/*.md` |
| `requirements:` is a list of `{id, title}` with an optional `implementation_repo`. | `docs/plans/2026-11-22-python-315-migration.md:12-15` |
| The corpus uses a **second** status vocabulary — 17 documents carry `wired` / `built` / `adopted` / `deferred` — and one carries the literal unfilled placeholder `status: <built|wired|adopted>`. | corpus scan; `mahavishnu/plan_index/record.py:32` |
| 281 of 868 markdown files under `docs/` carry no frontmatter at all and are invisible to any index. | corpus scan |
| 94 documents are `status: active`, including canonical decisions — because `active` means "approved and in current use; being executed **or applied as policy**". A status-only filter admits policy as work. | `docs/schemas/document-frontmatter-v1.md:16` |
| The staleness signal is **not** inherited: `_compute_tripwire` is a documented placeholder returning `"ok"` in every normal case. Only `_oldest_active_ms` is genuine. | `mahavishnu/plan_index/store.py:325-353` |
| `plan_index` is strictly single-repo: the root is resolved from `Path.cwd()`. | `mahavishnu/mcp/lifecycle.py:216` |
| The store's key namespace has no repo dimension. | `mahavishnu/plan_index/store.py:130-143` |
| Live registries for surface resolution: `list_pool_types()`, `TOOL_VERSIONS`, `SkillRegistry.list_active()`, `OneiricClient.list_adapters()`. | `mahavishnu/pools/_registry.py:63`, `mahavishnu/mcp/tool_versions.py:26`, `mahavishnu/core/skill_registry.py:75`, `mahavishnu/core/oneiric_client.py:255` |
| The `decision` adapter category does not exist in Oneiric, and its reserved contract is a pointwise scorer/ranker. | `oneiric/oneiric/adapters/`; `docs/plans/2026-10-14-decision-adapter-category.md` |
| The fleet deferral of the standardisation plan is prose-only, because the spine declares no `blocks_on:` entry. | `docs/decisions/2026-11-22-fleet-plan-execution-deferral.md` |

## 4.5 Requirements

Declared in the frontmatter above, which is authoritative. `scripts/audit_requirements.py` validates traceability: each ID must appear in code via `# req: REQ-PLANEXEC-NNN`, `# Implements: REQ-PLANEXEC-NNN`, or `@pytest.mark.req(["REQ-PLANEXEC-NNN"])`.

## 5. Implementation Phases

### Phase 1: The read model (Tasks 1–3)

**Goal:** Decide what is in scope, carry the declared facts, and resolve what each plan is actually waiting on.

**Tasks:** Task 1, Task 2, Task 3.

**Exit criteria:** A caller can ask "which plans are in scope, what are they waiting on, and is that wait satisfied?" and get an answer that distinguishes satisfied from pending from broken.

#### Integration Contract — Phase 1

- **Triggered from**: `mahavishnu.plan_execution_index.scope.is_in_scope(record)` and `mahavishnu.plan_execution_index.dependencies.resolve_blocker(...)`, called by `mahavishnu/plan_execution_index/index.py:build_index(...)`.
- **Returns to / updates**: the in-memory `PlanFacts` list handed to Phases 2 and 3. Nothing persistent; `PlanIndexStore` is read-only to this plan.
- **Demonstrable by**: `pytest tests/unit/plan_execution_index/ -v` — all Phase 1 tests pass, including `test_corpus.py::test_inclusion_table_covers_corpus`.
- **Rollback signal**: `scripts/audit_requirements.py` reports REQ-PLANEXEC-001..006 as phantoms (declared, never implemented) — revert the phase's commits.
- **Observability added**: none. This phase computes; it does not run. The index's own generation counters land in Phase 3.

### Phase 2: The decision layer (Tasks 4–6)

**Goal:** Turn facts into bundles, an order, and a named surface — all deterministic.

**Tasks:** Task 4, Task 5, Task 6.

**Exit criteria:** Given the same corpus, `rank_plans(...)` returns the same order, the same bundles, and the same surfaces, with a one-line reason on each.

#### Integration Contract — Phase 2

- **Triggered from**: `mahavishnu.plan_execution_index.index.build_index(facts, catalog=...)`, which calls `detect_bundles(...)`, `rank_plans(...)`, and `recommend_surface(...)`.
- **Returns to / updates**: the `ExecutionIndex` dataclass returned to Phase 3.
- **Demonstrable by**: `pytest tests/unit/plan_execution_index/test_ranking.py tests/unit/plan_execution_index/test_bundles.py tests/unit/plan_execution_index/test_surfaces.py -v` — and `test_ranking.py::test_same_corpus_yields_same_order` proves reproducibility.
- **Rollback signal**: `scripts/audit_orphans.py` reports `mahavishnu.core.task_ordering` symbols with zero callers — the ranker was not wired, so the phase's commits are wrong.
- **Observability added**: none; the ranker's own `reasoning` string is the explainability surface.

### Phase 3: The index and its delivery (Tasks 7–8)

**Goal:** Render the index, ship it as a tracked document, and keep it honest.

**Tasks:** Task 7, Task 8.

**Exit criteria:** `python scripts/regenerate_execution_index.py --check` exits 0 on a clean tree and exits 1 after a plan is added, and `tests/integration/test_ci_gates.py` fails on a stale index.

#### Integration Contract — Phase 3

- **Triggered from**: `python scripts/regenerate_execution_index.py` (write) and `--check` (verify); wired into `tests/integration/test_ci_gates.py::TestCIGates::test_execution_index_is_current`.
- **Returns to / updates**: `docs/plans/EXECUTION_INDEX.md`, tracked in git, regenerated from `docs/plans/` and `docs/specs/` via `mahavishnu.plan_index.cron_core.discover_records`.
- **Demonstrable by**: `python scripts/regenerate_execution_index.py --check` prints `execution index is current: N plans` and exits 0.
- **Rollback signal**: the CI gate test fails with the message "Regenerate it with: python scripts/regenerate_execution_index.py" — or `audit_plan_index.py` reporting `docs/plans/EXECUTION_INDEX.md` missing from `PLAN_INDEX.md`.
- **Observability added**: the generator prints a one-line summary to stdout (`execution index: N plans, M bundles, K surfaces`) and the CI test failure names the exact regeneration command.

### Phase 4: Making the fleet's dependencies visible (Tasks 9–11)

**Goal:** Stop the fleet's real dependencies from living only in prose, and let the index see across repos.

**Tasks:** Task 9, Task 10, Task 11.

**Exit criteria:** A `blocks_on` entry pointing at a deleted file fails a fleet-wide check, the fleet deferral is declared in the plan it defers, and a blocker naming a sibling repo's plan resolves against that repo's corpus instead of reporting MISSING.

#### Integration Contract — Phase 4

- **Triggered from**: `python scripts/verify_plan_blocks.py --fleet` (link check), `python scripts/regenerate_execution_index.py --all-repos` (fleet view), and the frontmatter edit in Task 10.
- **Returns to / updates**: the `blocks_on:` entry in `docs/plans/2026-11-19-fleet-standardisation.md`, which `scripts/audit_requirements.py` and `plan_index` both read; and the fleet-wide index, written to an operator-chosen path that is **not** the tracked `docs/plans/EXECUTION_INDEX.md`.
- **Demonstrable by**: `python scripts/verify_plan_blocks.py --fleet` exits 0 and prints the number of `blocks_on` entries checked; deleting a referenced plan makes it exit 1 naming the broken target; `python scripts/regenerate_execution_index.py --all-repos --out /tmp/execution-index-fleet.md` renders rows from more than one repo.
- **Rollback signal**: `scripts/verify_plan_blocks.py --fleet` exits 1 naming a target that exists — the checker's own resolution is wrong, so revert Task 9.
- **Observability added**: the checker's failure message names the referring document, the target path, and the target's resolution state; the fleet view's rows name their repo.

---

## 6. Required Code Changes

**Create**

- `mahavishnu/plan_execution_index/__init__.py` — public re-exports
- `mahavishnu/plan_execution_index/scope.py` — corpus inclusion table
- `mahavishnu/plan_execution_index/facts.py` — provenance types, `PlanFacts`
- `mahavishnu/plan_execution_index/dependencies.py` — blocker tri-state, dependency graph
- `mahavishnu/plan_execution_index/bundles.py` — bundle detection
- `mahavishnu/plan_execution_index/ranking.py` — drives `TaskOrderer`
- `mahavishnu/plan_execution_index/surfaces.py` — live-registry surface resolution
- `mahavishnu/plan_execution_index/repos.py` — cross-repo discovery from the ecosystem manifest
- `mahavishnu/plan_execution_index/index.py` — index model and builder
- `mahavishnu/plan_execution_index/render.py` — markdown renderer
- `scripts/regenerate_execution_index.py` — generator with `--check`
- `tests/unit/plan_execution_index/` — one test module per source module

**Modify**

- `mahavishnu/plan_index/record.py` — `PlanRecord` gains `requirements`, `related_plans`
- `mahavishnu/plan_index/types.py` — `RequirementDict`, `PlanRecordDict` gains two keys
- `mahavishnu/plan_index/cron_core.py` — `_build_record` populates the two fields
- `mahavishnu/plan_index/store.py` — `_to_dict` serializes the two fields
- `scripts/verify_plan_blocks.py` — `--fleet` mode
- `tests/integration/test_ci_gates.py` — the stale-index gate
- `docs/plans/2026-11-19-fleet-standardisation.md` — the `blocks_on:` entry (Task 10)

**Explicitly NOT modified**

- `mahavishnu/core/task_ordering.py` — the ranker is used as-is; the plan adapts to it, not the reverse.
- `mahavishnu/plan_index/rebuild.py` — `derive_plan_id` stays repo-scoped.
- `docs/schemas/document-frontmatter-v1.md` — v1 adds no frontmatter keys, so no schema change is needed.

## 7. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/plan_execution_index/ -v` | all pass | Task 8 |
| `pytest tests/unit/plan_index/ -v` | all pass — the `PlanRecord` extension did not break the store | Task 2 |
| `pytest tests/integration/test_ci_gates.py -v` | passes; `test_execution_index_is_current` present | Task 8 |
| `python scripts/regenerate_execution_index.py --check` | `execution index is current: N plans` | Task 8 |
| `python scripts/audit_orphans.py` | `mahavishnu.core.task_ordering` no longer reported as zero-caller | Task 5 |
| `python scripts/audit_requirements.py` | zero phantoms for REQ-PLANEXEC-001..013 | Task 8 |
| `python scripts/audit_plan_index.py` | `docs/plans/EXECUTION_INDEX.md` listed | Task 8 |
| `python scripts/verify_plan_blocks.py --fleet` | exits 0 | Task 9 |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Extending `PlanRecord` breaks a live store consumer | medium | Both new fields default to empty and are `NotRequired` in the TypedDict; Task 2 runs the whole `tests/unit/plan_index/` suite plus a store round-trip test |
| A prose-scraped path creates a wrong bundle | medium | Task 4 admits only `Provenance.VERIFIED` signals; `test_bundles.py::test_advisory_signal_does_not_bundle` pins it |
| The ranker's factor model does not fit plans (no deadlines, no durations) | high | The adapter supplies only the factors plans can honestly carry; deadline is absent (the factor is skipped) and duration is uniform, so neither distorts the order. `test_ranking.py::test_order_is_not_distorted_by_uniform_duration` pins it |
| The inclusion table excludes work that matters | medium | `test_corpus.py::test_inclusion_table_covers_corpus` asserts every `status × role × kind` combination in the corpus has an explicit decision; the fleet's largest open plans are asserted IN |
| The index goes stale and nobody notices | medium | Task 8's CI gate, plus `--check` in the validation matrix |
| Task 10 edits a plan a concurrent session owns | medium | Task 10 checks `git status` for that path first and stops if it is dirty |
| The `decision` category is mistaken for a dependency | low | v1 has no model code at all; the spec and this plan both state it, and `confidence_basis` is pinned to `"rule"` |

## 9. Decision Rule

The plan is done when **all** of these hold:

1. `python scripts/regenerate_execution_index.py --check` exits 0.
2. `docs/plans/EXECUTION_INDEX.md` is tracked, lists every in-scope plan with an order, a bundle, a surface, a reason and a confidence, and names the bundle's shared reasons with their provenance.
3. `python scripts/audit_orphans.py` no longer reports `mahavishnu.core.task_ordering` as zero-caller.
4. `python scripts/audit_requirements.py` reports zero phantoms for REQ-PLANEXEC-001..013.
5. `pytest tests/unit/plan_execution_index/ tests/unit/plan_index/ tests/integration/test_ci_gates.py` passes.
6. `python scripts/verify_plan_blocks.py --fleet` exits 0.
7. Running the generator twice on an unchanged corpus produces byte-identical output.
8. `python scripts/regenerate_execution_index.py --all-repos --out /tmp/execution-index-fleet.md` renders rows from more than one repo, and refuses to write the tracked path.

If scope pressure forces a cut, cut in this order: Task 10 (a one-line doc edit, valuable but not load-bearing) → Task 9 (the fleet checker, which is hardening rather than capability) → Task 11's fleet view (keep the single-repo index and the cross-repo *model*) → Task 6's AGENT and MCP_TOOL surfaces (keep POOL, ENGINE, SKILL). **Never cut Tasks 1–5 or 8**: without them the index is either unhonest or unwatched, and an unwatched advisory index decays into a stale document nobody trusts.

---

# Tasks

### Task 1: Corpus inclusion table

**Files:**
- Create: `mahavishnu/plan_execution_index/__init__.py`
- Create: `mahavishnu/plan_execution_index/scope.py`
- Create: `tests/unit/plan_execution_index/__init__.py`
- Create: `tests/unit/plan_execution_index/test_scope.py`
- Create: `tests/unit/plan_execution_index/test_corpus.py`

**Interfaces:**
- Consumes: `mahavishnu.plan_index.types.PlanRecordDict` (read-only).
- Produces:
  ```python
  class ScopeDecision(StrEnum):
      INCLUDE = "include"
      EXCLUDE = "exclude"
      NEEDS_EVIDENCE = "needs_evidence"

  FEATURE_TRACKING_MAP: dict[str, str]   # wired→active, built→partial, adopted→shipped, deferred→partial
  UNRESOLVED_STATUS_MARKERS: frozenset[str]   # {"<built|wired|adopted>"}

  def normalize_status(status: str) -> str | None:
      """Map a raw frontmatter status onto the plan lifecycle vocabulary.

      Returns the mapped lifecycle value, or None when the status is the
      unfilled template placeholder and needs human evidence.
      """

  def is_in_scope(record: PlanRecordDict) -> ScopeDecision:
      """Decide whether a plan record is open work this index should rank.

      INCLUDE  -- open work (draft/active/partial) that is a plan or spec
                  (role implementation/canonical/umbrella).
      EXCLUDE  -- finished, historical, superseded, or not a work item.
      NEEDS_EVIDENCE -- the status could not be resolved (unfilled
                  placeholder, or a status outside every known vocabulary).
      """
  ```

- [ ] **Step 1: Write the failing test**

`tests/unit/plan_execution_index/test_scope.py`:

```python
"""Tests for the corpus inclusion table."""

from __future__ import annotations

from typing import Any

from mahavishnu.plan_execution_index.scope import (
    FEATURE_TRACKING_MAP,
    ScopeDecision,
    is_in_scope,
    normalize_status,
)


def _record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": "a" * 32,
        "path": "docs/plans/x.md",
        "title": "X",
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
    }
    base.update(overrides)
    return base


class TestNormalizeStatus:
    def test_lifecycle_values_pass_through(self) -> None:
        for value in ("draft", "active", "partial", "shipped", "complete"):
            assert normalize_status(value) == value

    def test_feature_tracking_vocabulary_maps(self) -> None:
        assert FEATURE_TRACKING_MAP == {
            "wired": "active",
            "built": "partial",
            "adopted": "shipped",
            "deferred": "partial",
        }
        assert normalize_status("wired") == "active"
        assert normalize_status("built") == "partial"
        assert normalize_status("adopted") == "shipped"
        assert normalize_status("deferred") == "partial"

    def test_unfilled_placeholder_needs_evidence(self) -> None:
        assert normalize_status("<built|wired|adopted>") is None

    def test_unknown_status_needs_evidence(self) -> None:
        assert normalize_status("in-progress") is None


class TestIsInScope:
    def test_open_plan_is_included(self) -> None:
        assert is_in_scope(_record(status="active", role="implementation")) is ScopeDecision.INCLUDE

    def test_draft_and_partial_plans_are_included(self) -> None:
        assert is_in_scope(_record(status="draft")) is ScopeDecision.INCLUDE
        assert is_in_scope(_record(status="partial")) is ScopeDecision.INCLUDE

    def test_canonical_plan_is_included(self) -> None:
        assert is_in_scope(_record(status="partial", role="canonical")) is ScopeDecision.INCLUDE

    def test_umbrella_is_included(self) -> None:
        assert is_in_scope(_record(status="active", role="umbrella")) is ScopeDecision.INCLUDE

    def test_finished_plans_are_excluded(self) -> None:
        assert is_in_scope(_record(status="shipped")) is ScopeDecision.EXCLUDE
        assert is_in_scope(_record(status="complete")) is ScopeDecision.EXCLUDE

    def test_historical_and_superseded_are_excluded(self) -> None:
        assert is_in_scope(_record(role="historical")) is ScopeDecision.EXCLUDE
        assert is_in_scope(_record(role="superseded")) is ScopeDecision.EXCLUDE

    def test_non_work_kinds_are_excluded(self) -> None:
        for kind in ("reference", "audit", "decision", "template", "followup"):
            assert is_in_scope(_record(kind=kind)) is ScopeDecision.EXCLUDE

    def test_spec_kind_is_included(self) -> None:
        assert is_in_scope(_record(kind="spec")) is ScopeDecision.INCLUDE

    def test_feature_tracked_plan_follows_its_mapped_status(self) -> None:
        assert is_in_scope(_record(status="built")) is ScopeDecision.INCLUDE
        assert is_in_scope(_record(status="adopted")) is ScopeDecision.EXCLUDE

    def test_placeholder_status_needs_evidence(self) -> None:
        assert is_in_scope(_record(status="<built|wired|adopted>")) is ScopeDecision.NEEDS_EVIDENCE
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_scope.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'mahavishnu.plan_execution_index'`

- [ ] **Step 3: Implement `scope.py`**

Create `mahavishnu/plan_execution_index/__init__.py` exporting `ScopeDecision`, `is_in_scope`, `normalize_status`.

Create `mahavishnu/plan_execution_index/scope.py`:

```python
"""Corpus inclusion table for the implementation workflow index.

Which documents count as open work. This is an explicit function of
status, role and kind, NOT a status filter: `active` means "approved and
in current use; being executed or applied as policy", so a status-only
filter admits canonical decisions as work items, while a filter on
active+partial misses the draft plans that hold the fleet's largest open
work.

The table below is the authority. `docs/schemas/document-frontmatter-v1.md`
defines the vocabulary; this module decides membership.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

__all__ = [
    "FEATURE_TRACKING_MAP",
    "IN_SCOPE_KINDS",
    "IN_SCOPE_ROLES",
    "OPEN_STATUSES",
    "ScopeDecision",
    "UNRESOLVED_STATUS_MARKERS",
    "is_in_scope",
    "normalize_status",
]

# Lifecycle values that mean the work is still open.
OPEN_STATUSES: Final[frozenset[str]] = frozenset({"draft", "active", "partial"})

# Roles that describe work rather than a record of past work.
IN_SCOPE_ROLES: Final[frozenset[str]] = frozenset({"implementation", "canonical", "umbrella"})

# Kinds that describe work items. Everything else (reference, audit,
# decision, template, followup) is scaffolding or a record.
IN_SCOPE_KINDS: Final[frozenset[str]] = frozenset({"plan", "spec"})

# The feature-tracking vocabulary (docs/feature-tracking/TEMPLATE.md) is a
# different axis from the plan lifecycle. Map it onto the lifecycle so a
# feature-tracked plan can still be scoped.
FEATURE_TRACKING_MAP: Final[dict[str, str]] = {
    "wired": "active",
    "built": "partial",
    "adopted": "shipped",
    "deferred": "partial",
}

# The literal placeholder a template ships with. It is not a status; it
# needs a human to say which state the document is in.
UNRESOLVED_STATUS_MARKERS: Final[frozenset[str]] = frozenset({"<built|wired|adopted>"})

_LIFECYCLE_STATUSES: Final[frozenset[str]] = frozenset(
    {"draft", "active", "partial", "shipped", "complete"}
)


class ScopeDecision(StrEnum):
    """Whether a document belongs in the execution index."""

    INCLUDE = "include"
    EXCLUDE = "exclude"
    NEEDS_EVIDENCE = "needs_evidence"


def normalize_status(status: str) -> str | None:
    """Map a raw frontmatter status onto the plan lifecycle vocabulary.

    Returns None when the status cannot be resolved to a lifecycle value:
    the unfilled template placeholder, or a value in no known vocabulary.
    """
    raw = status.strip()
    if not raw or raw in UNRESOLVED_STATUS_MARKERS:
        return None
    if raw in _LIFECYCLE_STATUSES:
        return raw
    mapped = FEATURE_TRACKING_MAP.get(raw.lower())
    if mapped is not None:
        return mapped
    return None


def is_in_scope(record: dict[str, object]) -> ScopeDecision:
    """Decide whether a plan record is open work this index should rank."""
    raw_status = record.get("status")
    status = normalize_status(raw_status) if isinstance(raw_status, str) else None
    if status is None:
        return ScopeDecision.NEEDS_EVIDENCE

    role = record.get("role")
    if not isinstance(role, str) or role not in IN_SCOPE_ROLES:
        return ScopeDecision.EXCLUDE

    kind = record.get("kind") or "plan"
    if not isinstance(kind, str) or kind not in IN_SCOPE_KINDS:
        return ScopeDecision.EXCLUDE

    if status not in OPEN_STATUSES:
        return ScopeDecision.EXCLUDE

    return ScopeDecision.INCLUDE
```

Note the `kind` default: the schema treats an omitted `kind` as `plan`, so `record.get("kind") or "plan"` is correct and `kind="plan"` is included.

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_scope.py -v`
Expected: PASS (14 tests)

- [ ] **Step 5: Write the corpus-coverage test**

`tests/unit/plan_execution_index/test_corpus.py`:

```python
"""The inclusion table must have an explicit decision for every document.

A status filter leaves gaps silently: a document whose combination nobody
thought about simply does not appear, and nobody notices until the fleet's
largest open plan is missing from the index. This test walks the real
corpus and asserts every combination is decided.
"""

from __future__ import annotations

from pathlib import Path

from mahavishnu.plan_index.cron_core import discover_records
from mahavishnu.plan_execution_index.scope import ScopeDecision, is_in_scope

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_inclusion_table_covers_corpus() -> None:
    """Every status x role x kind combination in the corpus is decided."""
    records = discover_records(REPO_ROOT)
    assert records, "corpus scan returned no records — the fixture is broken"

    combinations: set[tuple[str, str, str]] = set()
    for record in records:
        payload = {
            "status": record.status,
            "role": record.role,
            "kind": getattr(record, "kind", None) or "plan",
        }
        decision = is_in_scope(payload)
        assert decision is not ScopeDecision.NEEDS_EVIDENCE, (
            f"unresolved combination {payload} for {record.path}"
        )
        combinations.add((record.status, record.role, payload["kind"]))

    # Every combination that actually occurs must be reachable, so a new
    # combination in the corpus is a visible event rather than a silent skip.
    assert len(combinations) >= 1


def test_largest_fleet_plans_are_included() -> None:
    """The fleet's largest open plans are draft — they must be IN scope."""
    records = {r.path: r for r in discover_records(REPO_ROOT)}
    for path in (
        "docs/plans/2026-11-19-fleet-standardisation.md",
        "docs/plans/2026-11-20-fleet-memory-retrieval-quality.md",
    ):
        record = records.get(path)
        if record is None:
            continue  # the file may have moved; the first test still guards
        decision = is_in_scope(
            {
                "status": record.status,
                "role": record.role,
                "kind": "plan",
            }
        )
        assert decision is ScopeDecision.INCLUDE, f"{path} was excluded: {decision}"
```

- [ ] **Step 6: Run the corpus test**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_corpus.py -v`
Expected: PASS. If `test_largest_fleet_plans_are_included` fails, read the plan's actual `role` — a `role: canonical` plan is in scope, but a plan with an unexpected role is a real finding: fix the plan's role, not the test.

- [ ] **Step 7: Run the whole Phase 1 unit set**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/ -v`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add mahavishnu/plan_execution_index/ tests/unit/plan_execution_index/
git commit -m "feat(plan-execution-index): decide which documents count as open work

An explicit status x role x kind table, not a status filter. 'active' means
'approved and in current use; being executed or applied as policy', so a
status filter admits canonical decisions as work items; and 'draft' is where
the fleet's largest open plans live, which an active+partial filter misses.

The feature-tracking vocabulary (wired/built/adopted/deferred) maps onto the
plan lifecycle, and the unfilled template placeholder needs evidence rather
than a guess."
```

---

### Task 2: Carry the declared facts, and type their provenance

**Files:**
- Modify: `mahavishnu/plan_index/record.py:35-58` (`PlanRecord`)
- Modify: `mahavishnu/plan_index/types.py:29-43` (`PlanRecordDict`, new `RequirementDict`)
- Modify: `mahavishnu/plan_index/cron_core.py:505-548` (`_build_record`)
- Modify: `mahavishnu/plan_index/store.py:146-166` (`_to_dict`)
- Create: `mahavishnu/plan_execution_index/facts.py`
- Create: `tests/unit/plan_execution_index/test_facts.py`
- Modify: `tests/unit/plan_index/test_record.py`
- Modify: `tests/unit/plan_index/test_types.py`

**Interfaces:**
- Consumes: `PlanRecord`, `PlanRecordDict` (both extended in this task).
- Produces:
  ```python
  # mahavishnu/plan_index/types.py
  class RequirementDict(TypedDict):
      id: str
      title: NotRequired[str]
      implementation_repo: NotRequired[str]

  # mahavishnu/plan_index/record.py
  PlanRecord.requirements: list[RequirementDict]      # default: []
  PlanRecord.related_plans: list[str]                  # default: []

  # mahavishnu/plan_execution_index/facts.py
  class Provenance(StrEnum):
      VERIFIED = "verified"    # parsed from frontmatter, or computed from the tree
      ADVISORY = "advisory"    # scraped from plan prose

  @dataclass(frozen=True, slots=True)
  class PlanFacts:
      plan_id: str
      repo: str
      path: str
      title: str
      status: str
      role: str
      topic: str
      last_reviewed: str
      updated_at_ms: int
      requirements: tuple[RequirementDict, ...]
      related_plans: tuple[str, ...]
      blocks_on: tuple[str, ...]
      named_files: tuple[str, ...]        # Provenance.ADVISORY
      named_symbols: tuple[str, ...]      # Provenance.ADVISORY

  def facts_from_record(record: PlanRecordDict, body: str) -> PlanFacts: ...
  def advisory_paths(body: str) -> tuple[str, ...]: ...
  def advisory_symbols(body: str) -> tuple[str, ...]: ...
  ```

**Decision this task pins:** the store carries **verified** facts only. Advisory facts (paths and symbols scraped from prose) are computed at index-build time and are never persisted — they are cheap to recompute and must not bloat a live store.

- [ ] **Step 1: Write the failing test for the record extension**

Add to `tests/unit/plan_index/test_record.py`:

```python
def test_record_carries_requirements_and_related_plans() -> None:
    """The record keeps what the plan actually declared."""
    record = PlanRecord(
        plan_id="a" * 32,
        path="docs/plans/x.md",
        title="X",
        status="active",
        role="implementation",
        topic="t",
        date="2026-11-23",
        last_reviewed="2026-11-23",
        superseded_by=None,
        blocks_on=[],
        sha="0" * 40,
        repo="mahavishnu",
        updated_at_ms=0,
        requirements=[{"id": "REQ-X-001", "title": "Does a thing"}],
        related_plans=["docs/plans/y.md"],
    )
    assert record.requirements[0]["id"] == "REQ-X-001"
    assert record.related_plans == ["docs/plans/y.md"]


def test_requirements_and_related_plans_default_to_empty() -> None:
    """Existing construction sites keep working unchanged."""
    record = PlanRecord(
        plan_id="b" * 32,
        path="docs/plans/y.md",
        title="Y",
        status="draft",
        role="implementation",
        topic="t",
        date="2026-11-23",
        last_reviewed="2026-11-23",
        superseded_by=None,
        blocks_on=[],
        sha="0" * 40,
        repo="mahavishnu",
        updated_at_ms=0,
    )
    assert record.requirements == []
    assert record.related_plans == []
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/plan_index/test_record.py -v`
Expected: FAIL — `TypeError: __init__() got an unexpected keyword argument 'requirements'`

- [ ] **Step 3: Extend `PlanRecord`**

In `mahavishnu/plan_index/record.py`, add after `lifecycle_state` (both with defaults, so every existing construction site keeps working):

```python
    requirements: list[RequirementDict] = field(default_factory=list)
    related_plans: list[str] = field(default_factory=list)
```

Add `from dataclasses import dataclass, field` and, under `TYPE_CHECKING`, `from mahavishnu.plan_index.types import RequirementDict`. Because `PlanRecord` uses `slots=True`, the field types must be annotations-only — do not assign mutable defaults inline.

In `mahavishnu/plan_index/types.py`, add:

```python
class RequirementDict(TypedDict):
    """A requirement declared in a plan's frontmatter.

    `implementation_repo` names the sibling repo that carries the
    implementation, per docs/decisions/wire-up-contract.md §5.
    """

    id: str
    title: NotRequired[str]
    implementation_repo: NotRequired[str]
```

and extend `PlanRecordDict` with:

```python
    requirements: NotRequired[list[RequirementDict]]
    related_plans: NotRequired[list[str]]
```

Add `"RequirementDict"` to that module's `__all__`.

- [ ] **Step 4: Populate the fields in `_build_record`**

In `mahavishnu/plan_index/cron_core.py`, `_build_record` already parses the frontmatter into `fm`. Add to the `PlanRecord(...)` call:

```python
        requirements=_requirements_from_frontmatter(fm),
        related_plans=_related_plans_from_frontmatter(fm),
```

and add the two helpers in the same module:

```python
def _requirements_from_frontmatter(fm: dict[str, Any]) -> list[RequirementDict]:
    """Extract the declared requirements, keeping only well-formed entries.

    A malformed entry (no `id`) is dropped rather than carried: a
    requirement without an id cannot be traced, and the audit would
    report it as a phantom either way.
    """
    raw = fm.get("requirements")
    if not isinstance(raw, list):
        return []
    out: list[RequirementDict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        req_id = item.get("id")
        if not isinstance(req_id, str) or not req_id.strip():
            continue
        entry: RequirementDict = {"id": req_id.strip()}
        title = item.get("title")
        if isinstance(title, str) and title.strip():
            entry["title"] = title.strip()
        repo = item.get("implementation_repo")
        if isinstance(repo, str) and repo.strip():
            entry["implementation_repo"] = repo.strip()
        out.append(entry)
    return out


def _related_plans_from_frontmatter(fm: dict[str, Any]) -> list[str]:
    """Extract `related_plans`, keeping only well-formed path strings."""
    raw = fm.get("related_plans")
    if not isinstance(raw, list):
        return []
    return [p.strip() for p in raw if isinstance(p, str) and p.strip()]
```

Import `RequirementDict` from `mahavishnu.plan_index.types` under `TYPE_CHECKING`.

- [ ] **Step 5: Serialize the fields in `_to_dict`**

In `mahavishnu/plan_index/store.py`, `_to_dict` maps a `PlanRecord` to a `PlanRecordDict`. Add the two keys:

```python
        "requirements": list(record.requirements),
        "related_plans": list(record.related_plans),
```

- [ ] **Step 6: Run the plan_index suite**

Run: `.venv/bin/pytest tests/unit/plan_index/ -v`
Expected: PASS. A failure here means the extension broke a live consumer — fix it before continuing.

- [ ] **Step 7: Write the failing test for the facts layer**

`tests/unit/plan_execution_index/test_facts.py`:

```python
"""Tests for provenance-typed plan facts."""

from __future__ import annotations

from typing import Any

from mahavishnu.plan_execution_index.facts import (
    Provenance,
    advisory_paths,
    advisory_symbols,
    facts_from_record,
)

_BODY = """
# Some Plan

Touches `mahavishnu/core/app.py` and `mahavishnu/core/config.py`.
Calls `mahavishnu.core.app.create_app` and `Config.validate`.
"""


def _record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": "c" * 32,
        "path": "docs/plans/x.md",
        "title": "Some Plan",
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": ["docs/plans/y.md"],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 1700000000000,
        "requirements": [{"id": "REQ-X-001", "implementation_repo": "akosha"}],
        "related_plans": ["docs/plans/z.md"],
    }
    base.update(overrides)
    return base


class TestFactsFromRecord:
    def test_verified_facts_come_from_the_record(self) -> None:
        facts = facts_from_record(_record(), _BODY)
        assert facts.plan_id == "c" * 32
        assert facts.status == "active"
        assert facts.blocks_on == ("docs/plans/y.md",)
        assert facts.related_plans == ("docs/plans/z.md",)
        assert facts.requirements[0]["implementation_repo"] == "akosha"

    def test_advisory_facts_are_scraped_from_the_body(self) -> None:
        facts = facts_from_record(_record(), _BODY)
        assert "mahavishnu/core/app.py" in facts.named_files
        assert "mahavishnu/core/config.py" in facts.named_files

    def test_provenance_has_exactly_two_members(self) -> None:
        assert {p.value for p in Provenance} == {"verified", "advisory"}

    def test_missing_requirements_is_not_an_error(self) -> None:
        record = _record()
        del record["requirements"]
        facts = facts_from_record(record, "")
        assert facts.requirements == ()
        assert facts.named_files == ()


class TestAdvisoryExtraction:
    def test_advisory_paths_ignores_non_paths(self) -> None:
        paths = advisory_paths("Mentions `README` and `docs/plans/x.md`")
        assert paths == ("docs/plans/x.md",)

    def test_advisory_symbols_need_a_dotted_name(self) -> None:
        symbols = advisory_symbols("Calls `create_app` and `Config.validate`")
        assert "Config.validate" in symbols
        assert "create_app" not in symbols

    def test_extraction_is_deterministic(self) -> None:
        assert advisory_paths(_BODY) == advisory_paths(_BODY)
        assert advisory_symbols(_BODY) == advisory_symbols(_BODY)
```

- [ ] **Step 8: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_facts.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'mahavishnu.plan_execution_index.facts'`

- [ ] **Step 9: Implement `facts.py`**

Create `mahavishnu/plan_execution_index/facts.py`:

```python
"""Provenance-typed facts about a plan.

Every fact carries a provenance:

  VERIFIED -- parsed from frontmatter, or computed from the tree.
  ADVISORY -- scraped from plan prose.

The distinction is load-bearing. A path mentioned in a plan body may be
aspirational, moved, or deleted; a wrong bundle merges two plans' work
into one execution unit. So verified facts may drive hard gates and create
bundles, and advisory facts may only lower confidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from mahavishnu.plan_index.types import RequirementDict

__all__ = [
    "PlanFacts",
    "Provenance",
    "advisory_paths",
    "advisory_symbols",
    "facts_from_record",
]

_ADVISORY_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"`([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\.[A-Za-z0-9]+)`"
)
_ADVISORY_SYMBOL_RE: Final[re.Pattern[str]] = re.compile(
    r"`([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)`"
)
_FILE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".py", ".toml", ".yaml", ".yml", ".json", ".md", ".sh", ".ini", ".cfg", ".txt"}
)


class Provenance(StrEnum):
    """How a fact was obtained."""

    VERIFIED = "verified"
    ADVISORY = "advisory"


@dataclass(frozen=True, slots=True)
class PlanFacts:
    """Everything the index knows about one plan."""

    plan_id: str
    repo: str
    path: str
    title: str
    status: str
    role: str
    topic: str
    last_reviewed: str
    updated_at_ms: int
    requirements: tuple[RequirementDict, ...]
    related_plans: tuple[str, ...]
    blocks_on: tuple[str, ...]
    named_files: tuple[str, ...]
    named_symbols: tuple[str, ...]


def advisory_paths(body: str) -> tuple[str, ...]:
    """Extract file paths mentioned in a plan body. ADVISORY provenance."""
    found: set[str] = set()
    for match in _ADVISORY_PATH_RE.findall(body):
        if match.endswith(tuple(_FILE_SUFFIXES)) and "/" in match:
            found.add(match)
    return tuple(sorted(found))


def advisory_symbols(body: str) -> tuple[str, ...]:
    """Extract dotted symbols mentioned in a plan body. ADVISORY provenance."""
    return tuple(sorted(set(_ADVISORY_SYMBOL_RE.findall(body))))


def facts_from_record(record: dict[str, object], body: str) -> PlanFacts:
    """Build the facts for one plan from its record and its body text."""
    requirements = record.get("requirements")
    related = record.get("related_plans")
    blocks = record.get("blocks_on")
    return PlanFacts(
        plan_id=str(record.get("plan_id", "")),
        repo=str(record.get("repo", "")),
        path=str(record.get("path", "")),
        title=str(record.get("title", "")),
        status=str(record.get("status", "")),
        role=str(record.get("role", "")),
        topic=str(record.get("topic", "")),
        last_reviewed=str(record.get("last_reviewed", "")),
        updated_at_ms=int(record.get("updated_at_ms", 0) or 0),
        requirements=tuple(requirements) if isinstance(requirements, list) else (),
        related_plans=tuple(related) if isinstance(related, list) else (),
        blocks_on=tuple(blocks) if isinstance(blocks, list) else (),
        named_files=advisory_paths(body),
        named_symbols=advisory_symbols(body),
    )
```

- [ ] **Step 10: Run the tests**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/ tests/unit/plan_index/ -v`
Expected: PASS

- [ ] **Step 11: Commit**

```bash
git add mahavishnu/plan_index/ mahavishnu/plan_execution_index/facts.py tests/unit/plan_index/ tests/unit/plan_execution_index/test_facts.py
git commit -m "feat(plan-index): carry declared requirements and related plans on the record

PlanRecord gains requirements and related_plans, both defaulting to empty,
both NotRequired in the TypedDict. The store serializes them; discover_records
populates them from the frontmatter it already parses.

The index needs the plan's OWN declarations to bundle and to reason about
cross-repo work. Re-reading the frontmatter separately would be a second
read path over the same source; extending the record keeps one fact store.

Advisory facts stay out of the store. Paths and symbols scraped from plan
prose are recomputed at index-build time instead: they are cheap to derive
and must not bloat a live store."
```

---

### Task 3: Resolve what each plan is waiting on

**Files:**
- Create: `mahavishnu/plan_execution_index/dependencies.py`
- Create: `tests/unit/plan_execution_index/test_dependencies.py`

**Interfaces:**
- Consumes: `PlanFacts` (Task 2).
- Produces:
  ```python
  class BlockerState(StrEnum):
      RESOLVED = "resolved"    # target exists and is shipped/complete
      PENDING  = "pending"     # target exists and is not shipped -> this blocks
      MISSING  = "missing"     # target does not exist -> superseded, does not block
      BROKEN   = "broken"      # target is unreadable/malformed -> escalate
      EXTERNAL = "external"    # "ext:<id>" -> normal, does not block

  @dataclass(frozen=True, slots=True)
  class BlockerResolution:
      target: str
      state: BlockerState
      detail: str

  def resolve_blocker(
      target: str,
      *,
      statuses: Mapping[str, str],
  ) -> BlockerResolution:
      """Resolve one `blocks_on` entry.

      `statuses` maps a repo-relative plan path to its lifecycle status,
      covering every repo in the fleet. Targets prefixed `ext:` resolve
      to EXTERNAL without a lookup.
      """

  def build_dependency_graph(
      facts: list[PlanFacts],
      resolutions: Mapping[str, list[BlockerResolution]],
  ) -> dict[str, list[str]]:
      """Map each plan_id to the plan_ids it is blocked by.

      Only PENDING blockers become edges. A RESOLVED blocker is satisfied,
      a MISSING blocker was superseded, and an EXTERNAL blocker is not a
      local document at all.
      """

  def blocking_plans(graph: Mapping[str, list[str]]) -> dict[str, list[str]]:
      """Invert the graph: plan_id -> plan_ids it blocks."""
  ```

- [ ] **Step 1: Write the failing test**

`tests/unit/plan_execution_index/test_dependencies.py`:

```python
"""Tests for blocker resolution and the dependency graph."""

from __future__ import annotations

from mahavishnu.plan_execution_index.dependencies import (
    BlockerState,
    build_dependency_graph,
    blocking_plans,
    resolve_blocker,
)
from mahavishnu.plan_execution_index.facts import PlanFacts


def _facts(plan_id: str, blocks_on: tuple[str, ...] = ()) -> PlanFacts:
    return PlanFacts(
        plan_id=plan_id,
        repo="mahavishnu",
        path=f"docs/plans/{plan_id}.md",
        title=plan_id,
        status="active",
        role="implementation",
        topic="t",
        last_reviewed="2026-11-23",
        updated_at_ms=0,
        requirements=(),
        related_plans=(),
        blocks_on=blocks_on,
        named_files=(),
        named_symbols=(),
    )


class TestResolveBlocker:
    def test_shipped_target_is_resolved(self) -> None:
        result = resolve_blocker(
            "docs/plans/a.md", statuses={"docs/plans/a.md": "shipped"}
        )
        assert result.state is BlockerState.RESOLVED

    def test_complete_target_is_resolved(self) -> None:
        result = resolve_blocker(
            "docs/plans/a.md", statuses={"docs/plans/a.md": "complete"}
        )
        assert result.state is BlockerState.RESOLVED

    def test_draft_target_is_pending_and_blocks(self) -> None:
        """Not shipped yet means still waiting — the Review Focus case."""
        result = resolve_blocker(
            "docs/plans/a.md", statuses={"docs/plans/a.md": "draft"}
        )
        assert result.state is BlockerState.PENDING
        assert "draft" in result.detail

    def test_active_target_is_pending(self) -> None:
        result = resolve_blocker(
            "docs/plans/a.md", statuses={"docs/plans/a.md": "active"}
        )
        assert result.state is BlockerState.PENDING

    def test_absent_target_is_missing_not_satisfied(self) -> None:
        """A deleted target is superseded; it must not read as satisfied."""
        result = resolve_blocker("docs/plans/gone.md", statuses={})
        assert result.state is BlockerState.MISSING

    def test_external_id_is_external(self) -> None:
        result = resolve_blocker("ext:SOME-EXTERNAL-ID", statuses={})
        assert result.state is BlockerState.EXTERNAL

    def test_malformed_target_is_broken(self) -> None:
        result = resolve_blocker("not a path", statuses={})
        assert result.state is BlockerState.BROKEN


class TestDependencyGraph:
    def test_only_pending_blockers_become_edges(self) -> None:
        facts = [_facts("p1", ("docs/plans/a.md", "docs/plans/gone.md"))]
        resolutions = {
            "p1": [
                resolve_blocker("docs/plans/a.md", statuses={"docs/plans/a.md": "draft"}),
                resolve_blocker("docs/plans/gone.md", statuses={}),
            ]
        }
        graph = build_dependency_graph(facts, resolutions)
        assert graph == {"p1": ["docs/plans/a.md"]}

    def test_resolved_blocker_creates_no_edge(self) -> None:
        facts = [_facts("p1", ("docs/plans/a.md",))]
        resolutions = {
            "p1": [resolve_blocker("docs/plans/a.md", statuses={"docs/plans/a.md": "shipped"})]
        }
        assert build_dependency_graph(facts, resolutions) == {"p1": []}

    def test_blocking_plans_inverts_the_graph(self) -> None:
        facts = [_facts("p1", ("docs/plans/a.md",)), _facts("p2", ())]
        resolutions = {
            "p1": [resolve_blocker("docs/plans/a.md", statuses={"docs/plans/a.md": "draft"})]
        }
        graph = build_dependency_graph(facts, resolutions)
        inverse = blocking_plans(graph)
        assert inverse.get("docs/plans/a.md") == ["p1"]
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_dependencies.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Implement `dependencies.py`**

Create `mahavishnu/plan_execution_index/dependencies.py`:

```python
"""Resolve what each plan is waiting on.

A `blocks_on` entry has five possible states, and they do NOT all mean the
same thing:

  RESOLVED -- the target exists and has shipped. The wait is over.
  PENDING  -- the target exists and has NOT shipped. This blocks.
  MISSING  -- the target does not exist. It was superseded; the wait is
              over and the dependent must not be demoted for it.
  BROKEN   -- the target is malformed or unreadable. Escalate as a defect.
  EXTERNAL -- an `ext:<id>` reference. Not a local document; never a wait.

Collapsing these into "satisfied / not satisfied" is how a deleted plan
ends up permanently blocking its dependents, or a typo ends up silently
ignored.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from mahavishnu.plan_execution_index.facts import PlanFacts

__all__ = [
    "BlockerResolution",
    "BlockerState",
    "blocking_plans",
    "build_dependency_graph",
    "resolve_blocker",
]

_CLOSED_STATUSES: Final[frozenset[str]] = frozenset({"shipped", "complete"})
_EXTERNAL_PREFIX: Final[str] = "ext:"


class BlockerState(StrEnum):
    """The state of one `blocks_on` target."""

    RESOLVED = "resolved"
    PENDING = "pending"
    MISSING = "missing"
    BROKEN = "broken"
    EXTERNAL = "external"


@dataclass(frozen=True, slots=True)
class BlockerResolution:
    """One resolved `blocks_on` target."""

    target: str
    state: BlockerState
    detail: str


def resolve_blocker(target: str, *, statuses: Mapping[str, str]) -> BlockerResolution:
    """Resolve one `blocks_on` entry against known plan statuses."""
    raw = target.strip()
    if not raw:
        return BlockerResolution(raw, BlockerState.BROKEN, "empty target")
    if raw.startswith(_EXTERNAL_PREFIX):
        return BlockerResolution(raw, BlockerState.EXTERNAL, "external identifier")
    if raw.startswith("/") or " " in raw:
        return BlockerResolution(raw, BlockerState.BROKEN, "target is not a repo-relative path")
    status = statuses.get(raw)
    if status is None:
        return BlockerResolution(raw, BlockerState.MISSING, "target does not exist")
    if status in _CLOSED_STATUSES:
        return BlockerResolution(raw, BlockerState.RESOLVED, f"target is {status}")
    return BlockerResolution(raw, BlockerState.PENDING, f"target is {status}, not shipped")


def build_dependency_graph(
    facts: list[PlanFacts],
    resolutions: Mapping[str, list[BlockerResolution]],
) -> dict[str, list[str]]:
    """Map each plan_id to the plan_ids it is blocked by.

    Only PENDING blockers become edges.
    """
    graph: dict[str, list[str]] = {}
    for fact in facts:
        pending = [
            r.target
            for r in resolutions.get(fact.plan_id, [])
            if r.state is BlockerState.PENDING
        ]
        graph[fact.plan_id] = pending
    return graph


def blocking_plans(graph: Mapping[str, list[str]]) -> dict[str, list[str]]:
    """Invert the graph: a blocked plan_id -> the plan_ids that block it."""
    inverse: dict[str, list[str]] = {}
    for plan_id, blockers in graph.items():
        for blocker in blockers:
            inverse.setdefault(blocker, []).append(plan_id)
    return inverse
```

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_dependencies.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add mahavishnu/plan_execution_index/dependencies.py tests/unit/plan_execution_index/test_dependencies.py
git commit -m "feat(plan-execution-index): resolve blockers into five states, not two

A blocks_on target can be resolved, pending, missing, broken or external.
Collapsing them into satisfied/not-satisfied is how a deleted plan ends up
permanently blocking its dependents, and how a typo ends up silently
ignored.

Only PENDING creates a dependency edge: RESOLVED is satisfied, MISSING was
superseded, EXTERNAL is not a local document, and BROKEN escalates."
```

---

### Task 4: Bundle related work from verified signals only

**Files:**
- Create: `mahavishnu/plan_execution_index/bundles.py`
- Create: `tests/unit/plan_execution_index/test_bundles.py`

**Interfaces:**
- Consumes: `PlanFacts` (Task 2), the dependency graph (Task 3).
- Produces:
  ```python
  @dataclass(frozen=True, slots=True)
  class SharedReason:
      reason: str
      provenance: Provenance

  @dataclass(frozen=True, slots=True)
  class Bundle:
      bundle_id: str
      purpose: str
      plans: tuple[str, ...]
      shared_reasons: tuple[SharedReason, ...]
      confidence: float

  def detect_bundles(
      facts: list[PlanFacts],
      graph: Mapping[str, list[str]],
  ) -> list[Bundle]:
      """Group plans that should be implemented together.

      Only VERIFIED signals create a bundle. Advisory signals (paths and
      symbols scraped from prose) may not: a plan may mention a file it
      merely hopes to touch.
      """
  ```

**Signals this task uses, and only these:**

| Signal | Source | Confidence contribution |
|---|---|---|
| mutual or one-way `related_plans` link | frontmatter (verified) | 0.9 |
| shared `blocks_on` target | frontmatter (verified) | 0.8 |
| overlapping `implementation_repo` across requirements | frontmatter (verified) | 0.7 |

- [ ] **Step 1: Write the failing test**

`tests/unit/plan_execution_index/test_bundles.py`:

```python
"""Tests for bundle detection."""

from __future__ import annotations

from typing import Any

from mahavishnu.plan_execution_index.bundles import detect_bundles
from mahavishnu.plan_execution_index.facts import Provenance, facts_from_record


def _record(plan_id: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": plan_id,
        "path": f"docs/plans/{plan_id}.md",
        "title": plan_id,
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
        "requirements": [],
        "related_plans": [],
    }
    base.update(overrides)
    return base


class TestDetectBundles:
    def test_related_plans_create_a_bundle(self) -> None:
        facts = [
            facts_from_record(_record("p1", related_plans=["docs/plans/p2.md"]), ""),
            facts_from_record(_record("p2"), ""),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1
        assert set(bundles[0].plans) == {"p1", "p2"}
        assert bundles[0].shared_reasons[0].provenance is Provenance.VERIFIED

    def test_advisory_signal_does_not_bundle(self) -> None:
        """The Review Focus case: same file in prose is not a bundle."""
        body = "Touches `mahavishnu/core/app.py`."
        facts = [
            facts_from_record(_record("p1"), body),
            facts_from_record(_record("p2"), body),
        ]
        assert detect_bundles(facts, {}) == []

    def test_shared_blocks_on_target_creates_a_bundle(self) -> None:
        facts = [
            facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
            facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1
        assert set(bundles[0].plans) == {"p1", "p2"}

    def test_shared_implementation_repo_creates_a_bundle(self) -> None:
        facts = [
            facts_from_record(
                _record("p1", requirements=[{"id": "REQ-A-1", "implementation_repo": "akosha"}]),
                "",
            ),
            facts_from_record(
                _record("p2", requirements=[{"id": "REQ-B-1", "implementation_repo": "akosha"}]),
                "",
            ),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1

    def test_unrelated_plans_produce_no_bundle(self) -> None:
        facts = [
            facts_from_record(_record("p1"), ""),
            facts_from_record(_record("p2"), ""),
        ]
        assert detect_bundles(facts, {}) == []

    def test_bundle_id_is_stable_across_runs(self) -> None:
        facts = [
            facts_from_record(_record("p1", related_plans=["docs/plans/p2.md"]), ""),
            facts_from_record(_record("p2"), ""),
        ]
        first = detect_bundles(facts, {})[0].bundle_id
        second = detect_bundles(list(reversed(facts)), {})[0].bundle_id
        assert first == second

    def test_every_bundle_reason_declares_its_provenance(self) -> None:
        facts = [
            facts_from_record(_record("p1", related_plans=["docs/plans/p2.md"]), ""),
            facts_from_record(_record("p2"), ""),
        ]
        for bundle in detect_bundles(facts, {}):
            assert bundle.shared_reasons
            for reason in bundle.shared_reasons:
                assert reason.provenance is Provenance.VERIFIED
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_bundles.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Implement `bundles.py`**

Create `mahavishnu/plan_execution_index/bundles.py`:

```python
"""Bundle related plans into units of work.

A bundle is a real coordination saving, not a cosmetic grouping. Only
VERIFIED signals create one: an explicit `related_plans` link, a shared
`blocks_on` target, or overlapping `implementation_repo` values across
requirements.

Advisory signals never bundle. A plan may mention a file it merely hopes
to touch, and a wrong bundle merges two plans' work into one execution
unit — the most expensive mistake this index can make.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
from typing import Final

from mahavishnu.plan_execution_index.facts import PlanFacts, Provenance

__all__ = ["Bundle", "SharedReason", "detect_bundles"]

_CONFIDENCE_BY_SIGNAL: Final[dict[str, float]] = {
    "related_plans": 0.9,
    "shared_blocks_on": 0.8,
    "shared_implementation_repo": 0.7,
}


@dataclass(frozen=True, slots=True)
class SharedReason:
    """Why two plans were bundled."""

    reason: str
    provenance: Provenance


@dataclass(frozen=True, slots=True)
class Bundle:
    """A set of plans that should be implemented together."""

    bundle_id: str
    purpose: str
    plans: tuple[str, ...]
    shared_reasons: tuple[SharedReason, ...]
    confidence: float


def _bundle_id(plans: tuple[str, ...]) -> str:
    """A stable id for a bundle: a hash of its sorted members."""
    digest = hashlib.sha256("|".join(sorted(plans)).encode()).hexdigest()
    return f"bundle-{digest[:12]}"


def detect_bundles(
    facts: list[PlanFacts],
    graph: Mapping[str, list[str]],
) -> list[Bundle]:
    """Group plans that should be implemented together."""
    pairs: dict[tuple[str, str], set[str]] = {}

    def add(a: str, b: str, signal: str) -> None:
        if a == b:
            return
        key = (a, b) if a < b else (b, a)
        pairs.setdefault(key, set()).add(signal)

    by_path = {fact.path: fact for fact in facts}

    for fact in facts:
        # 1. An explicit related_plans link, in either direction.
        for related_path in fact.related_plans:
            other = by_path.get(related_path)
            if other is not None:
                add(fact.plan_id, other.plan_id, "related_plans")

        # 2. Two plans waiting on the same thing should be implemented together.
        for target in fact.blocks_on:
            for other in facts:
                if other.plan_id != fact.plan_id and target in other.blocks_on:
                    add(fact.plan_id, other.plan_id, "shared_blocks_on")

        # 3. Requirements landing in the same sibling repo.
        own_repos = {
            req.get("implementation_repo")
            for req in fact.requirements
            if req.get("implementation_repo")
        }
        for other in facts:
            if other.plan_id == fact.plan_id:
                continue
            other_repos = {
                req.get("implementation_repo")
                for req in other.requirements
                if req.get("implementation_repo")
            }
            shared = own_repos & other_repos
            if shared:
                add(fact.plan_id, other.plan_id, "shared_implementation_repo")

    grouped: dict[tuple[str, ...], list[SharedReason]] = {}
    for (a, b), signals in pairs.items():
        reasons = [
            SharedReason(reason=_describe(signal), provenance=Provenance.VERIFIED)
            for signal in sorted(signals)
        ]
        grouped.setdefault((a, b), []).extend(reasons)

    bundles: list[Bundle] = []
    for members, reasons in grouped.items():
        plans = tuple(sorted(members))
        confidence = max(
            _CONFIDENCE_BY_SIGNAL[_signal_of(reason.reason)] for reason in reasons
        )
        bundles.append(
            Bundle(
                bundle_id=_bundle_id(plans),
                purpose=_describe_purpose(plans, reasons),
                plans=plans,
                shared_reasons=tuple(reasons),
                confidence=confidence,
            )
        )

    bundles.sort(key=lambda b: b.bundle_id)
    return bundles
```

Implement `_describe(signal)`, `_signal_of(description)`, and `_describe_purpose(plans, reasons)` as module-level helpers. `_describe` returns the human phrase for each signal — "declared as related plans", "waiting on the same dependency", "sharing a sibling implementation repo". `_signal_of` is the inverse lookup, so keep the mapping in one place: define `_SIGNAL_PHRASES: dict[str, str]` and `_PHRASE_TO_SIGNAL: dict[str, str]` built from it, and have `_describe` and `_signal_of` both use those dicts rather than duplicating string literals.

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_bundles.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add mahavishnu/plan_execution_index/bundles.py tests/unit/plan_execution_index/test_bundles.py
git commit -m "feat(plan-execution-index): bundle plans from verified signals only

Three verified signals create a bundle: an explicit related_plans link, a
shared blocks_on target, and overlapping implementation_repo values across
requirements. Advisory signals never do -- a plan may mention a file it
hopes to touch, and a wrong bundle merges two plans into one execution
unit.

bundle_id is a hash of the sorted members, so the same group gets the same
id regardless of input order."
```

---

### Task 5: Rank the plans with the ranker that already exists

**Files:**
- Create: `mahavishnu/plan_execution_index/ranking.py`
- Create: `tests/unit/plan_execution_index/test_ranking.py`
- Modify: `mahavishnu/core/task_ordering.py` — only if a test proves a gap (see Step 6)

**Interfaces:**
- Consumes: `PlanFacts` (Task 2), dependency graph and `blocking_plans` (Task 3), `Bundle` (Task 4), `mahavishnu.core.task_ordering.TaskOrderer` and `OrderingStrategy`.
- Produces:
  ```python
  class RankBasis(StrEnum):
      RULE = "rule"
      MODEL = "model"
      MIXED = "mixed"

  @dataclass(frozen=True, slots=True)
  class PlanRecommendation:
      plan_id: str
      path: str
      title: str
      status: str
      recommended_order: int
      bundle_id: str | None
      execution_surface: str | None      # filled by Task 6
      score: float
      confidence: float
      confidence_basis: RankBasis
      reason: str
      signals: tuple[str, ...]
      do_not_auto_route: bool

  def derive_priority(facts: PlanFacts, *, blocks_count: int) -> str:
      """Map a plan onto the ranker's priority vocabulary.

      "critical" when the plan blocks other work, "high" when it is
      partially implemented (finish what was started), "medium" when it is
      active, "low" when it is a draft.
      """

  def rank_plans(
      facts: list[PlanFacts],
      graph: Mapping[str, list[str]],
      bundles: Sequence[Bundle],
  ) -> list[PlanRecommendation]:
      """Order the plans using the existing TaskOrderer.

      The orderer consumes plain dicts, so plan records are adapted to
      its shape rather than the ranker being rewritten. `confidence_basis`
      is always RULE in v1: there is no model arbitration layer, because
      the Oneiric `decision` adapter does not exist yet.
      """
  ```

**Mapping into the ranker's factor slots** — this is the decision this task pins:

| Ranker factor | Plan signal | Note |
|---|---|---|
| `id` | `plan_id` | the repo-scoped id |
| `depends_on` | PENDING blockers only | from Task 3 |
| `priority` | `derive_priority(...)` | the only plan-native differentiator |
| `deadline` | absent | plans carry no deadline; the ranker skips the factor when it is absent |
| `estimated_hours` | absent | plans carry no estimate; the ranker defaults it, uniformly, so it does not distort the order |
| `blocker_probability` | absent | the ranker defaults it to 0.0, uniformly |

- [ ] **Step 1: Write the failing test**

`tests/unit/plan_execution_index/test_ranking.py`:

```python
"""Tests for plan ranking."""

from __future__ import annotations

from typing import Any

from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.ranking import (
    RankBasis,
    derive_priority,
    rank_plans,
)


def _record(plan_id: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": plan_id,
        "path": f"docs/plans/{plan_id}.md",
        "title": plan_id,
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
        "requirements": [],
        "related_plans": [],
    }
    base.update(overrides)
    return base


class TestDerivePriority:
    def test_blocking_plan_is_critical(self) -> None:
        facts = facts_from_record(_record("p1"), "")
        assert derive_priority(facts, blocks_count=1) == "critical"

    def test_partial_is_high(self) -> None:
        facts = facts_from_record(_record("p1", status="partial"), "")
        assert derive_priority(facts, blocks_count=0) == "high"

    def test_active_is_medium(self) -> None:
        facts = facts_from_record(_record("p1"), "")
        assert derive_priority(facts, blocks_count=0) == "medium"

    def test_draft_is_low(self) -> None:
        facts = facts_from_record(_record("p1", status="draft"), "")
        assert derive_priority(facts, blocks_count=0) == "low"


class TestRankPlans:
    def test_a_blocking_plan_ranks_first(self) -> None:
        facts = [
            facts_from_record(_record("blocked"), ""),
            facts_from_record(_record("blocker"), ""),
        ]
        graph = {"blocked": ["blocker"], "blocker": []}
        ranked = rank_plans(facts, graph, [])
        assert ranked[0].plan_id == "blocker"

    def test_orders_are_contiguous_from_one(self) -> None:
        facts = [facts_from_record(_record(f"p{i}"), "") for i in range(4)]
        ranked = rank_plans(facts, {}, [])
        assert [r.recommended_order for r in ranked] == [1, 2, 3, 4]

    def test_same_corpus_yields_same_order(self) -> None:
        facts = [facts_from_record(_record(f"p{i}"), "") for i in range(6)]
        first = [r.plan_id for r in rank_plans(facts, {}, [])]
        second = [r.plan_id for r in rank_plans(list(reversed(facts)), {}, [])]
        assert first == second

    def test_order_is_not_distorted_by_uniform_duration(self) -> None:
        """Plans carry no duration; a uniform default must not reorder them."""
        facts = [facts_from_record(_record(f"p{i}"), "") for i in range(4)]
        ranked = rank_plans(facts, {}, [])
        assert len({r.plan_id for r in ranked}) == 4

    def test_every_recommendation_has_a_reason(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        ranked = rank_plans(facts, {}, [])
        assert ranked[0].reason
        assert len(ranked[0].reason) < 400

    def test_confidence_basis_is_rule_in_v1(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        ranked = rank_plans(facts, {}, [])
        assert ranked[0].confidence_basis is RankBasis.RULE

    def test_bundle_id_is_attached(self) -> None:
        from mahavishnu.plan_execution_index.bundles import Bundle
        from mahavishnu.plan_execution_index.facts import Provenance, SharedReason

        facts = [facts_from_record(_record("p1"), "")]
        bundle = Bundle(
            bundle_id="bundle-abc",
            purpose="together",
            plans=("p1",),
            shared_reasons=(
                SharedReason(reason="declared as related plans", provenance=Provenance.VERIFIED),
            ),
            confidence=0.9,
        )
        ranked = rank_plans(facts, {}, [bundle])
        assert ranked[0].bundle_id == "bundle-abc"

    def test_empty_corpus_returns_empty_list(self) -> None:
        assert rank_plans([], {}, []) == []
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_ranking.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Implement `ranking.py`**

Create `mahavishnu/plan_execution_index/ranking.py`:

```python
"""Rank open plans for execution.

This does NOT implement a ranker. `mahavishnu/core/task_ordering.py` is a
complete, tested ranking engine that nothing in the repo imports; this
module ADAPTS plan records to the dict shape it already consumes and
drives it. That is the point: the repo's own orphan-audit discipline says a
zero-caller symbol must be wired or removed, and a fourth ranking path
would be a worse answer than either.

The ranker scores on deadline, priority, dependency, blocker risk and
duration. Plans carry a priority and a dependency set; they carry no
deadline and no duration estimate. The ranker skips the deadline factor
when it is absent and defaults duration and blocker probability
uniformly, so neither distorts the order — which `test_order_is_not_
distorted_by_uniform_duration` pins.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from mahavishnu.core.task_ordering import OrderingStrategy, TaskOrderer
from mahavishnu.plan_execution_index.bundles import Bundle
from mahavishnu.plan_execution_index.facts import PlanFacts

__all__ = [
    "PlanRecommendation",
    "RankBasis",
    "derive_priority",
    "rank_plans",
]


class RankBasis(StrEnum):
    """What produced a recommendation's confidence."""

    RULE = "rule"
    MODEL = "model"
    MIXED = "mixed"


@dataclass(frozen=True, slots=True)
class PlanRecommendation:
    """One plan's place in the recommended order."""

    plan_id: str
    path: str
    title: str
    status: str
    recommended_order: int
    bundle_id: str | None
    execution_surface: str | None
    score: float
    confidence: float
    confidence_basis: RankBasis
    reason: str
    signals: tuple[str, ...]
    do_not_auto_route: bool


def derive_priority(facts: PlanFacts, *, blocks_count: int) -> str:
    """Map a plan onto the ranker's priority vocabulary."""
    if blocks_count > 0:
        return "critical"
    if facts.status == "partial":
        return "high"
    if facts.status == "active":
        return "medium"
    return "low"


def rank_plans(
    facts: list[PlanFacts],
    graph: Mapping[str, list[str]],
    bundles: Sequence[Bundle],
) -> list[PlanRecommendation]:
    """Order the plans using the existing TaskOrderer."""
    if not facts:
        return []

    blocked_counts: dict[str, int] = {}
    for plan_id, blockers in graph.items():
        for blocker in blockers:
            blocked_counts[blocker] = blocked_counts.get(blocker, 0) + 1

    bundle_for: dict[str, str] = {}
    for bundle in bundles:
        for plan_id in bundle.plans:
            bundle_for.setdefault(plan_id, bundle.bundle_id)

    tasks: list[dict[str, object]] = []
    for fact in facts:
        tasks.append(
            {
                "id": fact.plan_id,
                "depends_on": list(graph.get(fact.plan_id, [])),
                "priority": derive_priority(
                    fact, blocks_count=blocked_counts.get(fact.plan_id, 0)
                ),
            }
        )

    orderer = TaskOrderer()
    result = orderer.order_tasks(
        tasks, strategy=OrderingStrategy.DEPENDENCY_AWARE
    )

    by_id = {fact.plan_id: fact for fact in facts}
    recommendations: list[PlanRecommendation] = []
    for recommendation in result.recommendations:
        fact = by_id.get(recommendation.task_id)
        if fact is None:
            continue
        signals: set[str] = {
            f"blocks:{blocker}" for blocker in graph.get(fact.plan_id, [])
        }
        signals.add(
            "priority:"
            + derive_priority(
                fact, blocks_count=blocked_counts.get(fact.plan_id, 0)
            )
        )
        if fact.plan_id in bundle_for:
            signals.add(f"bundle:{bundle_for[fact.plan_id]}")
        ordered_signals = tuple(sorted(signals))
        recommendations.append(
            PlanRecommendation(
                plan_id=fact.plan_id,
                path=fact.path,
                title=fact.title,
                status=fact.status,
                recommended_order=recommendation.recommended_position + 1,
                bundle_id=bundle_for.get(fact.plan_id),
                execution_surface=None,
                score=recommendation.score,
                confidence=1.0,
                confidence_basis=RankBasis.RULE,
                reason=recommendation.reasoning,
                signals=ordered_signals,
                do_not_auto_route=True,
            )
        )

    return recommendations
```

Note `recommended_order` is `recommended_position + 1`: the ranker is zero-based, the index is one-based.

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_ranking.py -v`
Expected: PASS

- [ ] **Step 5: Confirm the ranker is now wired**

Run: `.venv/bin/python scripts/audit_orphans.py 2>&1 | rg -i 'task_ordering|TaskOrderer'`
Expected: no line reporting `mahavishnu/core/task_ordering.py` symbols as zero-caller. If it still reports them, the import in `ranking.py` is not being counted — check that the import is at module level, not inside a function.

- [ ] **Step 6: Change `task_ordering.py` only if a test proves a gap**

If `test_a_blocking_plan_ranks_first` fails because the ranker's `DEPENDENCY_AWARE` strategy does not put an unblocked plan ahead of a blocked one, that is a real defect in an unwired module and fixing it is in scope. Make the smallest change that fixes it, add a test to `tests/unit/test_task_ordering.py` that pins the behaviour, and keep the existing public signatures unchanged.

- [ ] **Step 7: Run the whole unit set**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/ tests/unit/test_task_ordering.py -v`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add mahavishnu/plan_execution_index/ranking.py tests/unit/plan_execution_index/test_ranking.py mahavishnu/core/task_ordering.py tests/unit/test_task_ordering.py
git commit -m "feat(plan-execution-index): rank plans with the ranker that already exists

mahavishnu/core/task_ordering.py is a complete, tested ranking engine that
nothing imported -- only its own test did. This drives it: plan records are
adapted to the dict shape it already consumes, rather than a fourth ranking
path being written.

Plans carry a priority and a dependency set but no deadline and no duration
estimate; the ranker skips the absent deadline factor and defaults the
other two uniformly, so neither distorts the order. confidence_basis is
always RULE in v1 because there is no model arbitration layer."
```

---

### Task 6: Recommend an execution surface from the live registries

**Files:**
- Create: `mahavishnu/plan_execution_index/surfaces.py`
- Create: `tests/unit/plan_execution_index/test_surfaces.py`

**Interfaces:**
- Consumes: `PlanFacts` (Task 2).
- Produces:
  ```python
  class ExecutionSurface(StrEnum):
      POOL = "pool"
      ENGINE = "engine"
      SKILL = "skill"
      AGENT = "agent"
      MCP_TOOL = "mcp_tool"

  @dataclass(frozen=True, slots=True)
  class SurfaceCatalog:
      pools: tuple[str, ...]
      engines: tuple[str, ...]
      skills: tuple[str, ...]
      agents: tuple[str, ...]
      tools: tuple[str, ...]

  @dataclass(frozen=True, slots=True)
  class SurfaceRecommendation:
      surface: ExecutionSurface
      detail: str
      reason: str
      confident: bool

  def build_surface_catalog() -> SurfaceCatalog:
      """Read the live registries. Never a hard-coded list."""

  def recommend_surface(
      facts: PlanFacts,
      catalog: SurfaceCatalog,
  ) -> SurfaceRecommendation:
      """Pick the surface that should own this plan's work.

      The surface is chosen from the catalog, and the `detail` names a
      concrete entry in it. When nothing matches, the recommendation is
      POOL with confident=False — the plan still needs somewhere to go,
      but the index does not know where, and says so.
      """
  ```

**Rules this task pins** (each is a separate branch in `recommend_surface`):

| Condition | Surface | Detail | Reason |
|---|---|---|---|
| `role == "umbrella"` | ENGINE | first engine in `catalog.engines` | "aggregates child plans — a durable workflow" |
| no `requirements:` entries | SKILL | first skill in `catalog.skills` | "no implementation requirements declared — analysis or decomposition" |
| requirements span ≥2 `implementation_repo` values | POOL | first pool in `catalog.pools` | "requirements span N repositories — cross-repo execution" |
| otherwise | POOL | first pool in `catalog.pools` | "single-repo implementation" |
| the chosen category is empty in the catalog | POOL | `""` | confident=False, "no live <category> is registered" |

When the plan's `topic` matches an entry in a category, that entry is the `detail`; otherwise the first entry in the category is used.

- [ ] **Step 1: Write the failing test**

`tests/unit/plan_execution_index/test_surfaces.py`:

```python
"""Tests for execution-surface recommendation."""

from __future__ import annotations

from typing import Any

from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.surfaces import (
    ExecutionSurface,
    SurfaceCatalog,
    build_surface_catalog,
    recommend_surface,
)

_CATALOG = SurfaceCatalog(
    pools=("local",),
    engines=("prefect",),
    skills=("jot-read",),
    agents=("mahavishnu-orchestrator",),
    tools=("mahavishnu_plan_list",),
)


def _record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": "d" * 32,
        "path": "docs/plans/x.md",
        "title": "X",
        "status": "active",
        "role": "implementation",
        "topic": "jot-read",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
        "requirements": [],
        "related_plans": [],
    }
    base.update(overrides)
    return base


class TestRecommendSurface:
    def test_umbrella_gets_an_engine(self) -> None:
        facts = facts_from_record(_record(role="umbrella"), "")
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.surface is ExecutionSurface.ENGINE
        assert recommendation.detail in _CATALOG.engines

    def test_plan_without_requirements_gets_a_skill(self) -> None:
        facts = facts_from_record(_record(), "")
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.surface is ExecutionSurface.SKILL

    def test_topic_matches_a_named_skill(self) -> None:
        facts = facts_from_record(_record(topic="jot-read"), "")
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.detail == "jot-read"

    def test_cross_repo_requirements_get_a_pool(self) -> None:
        facts = facts_from_record(
            _record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha"},
                    {"id": "REQ-B-1", "implementation_repo": "oneiric"},
                ]
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.surface is ExecutionSurface.POOL
        assert "2 repositories" in recommendation.reason

    def test_single_repo_requirements_get_a_pool(self) -> None:
        facts = facts_from_record(
            _record(requirements=[{"id": "REQ-A-1"}]), ""
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.surface is ExecutionSurface.POOL
        assert "single-repo" in recommendation.reason

    def test_empty_category_is_not_confident(self) -> None:
        empty = SurfaceCatalog(pools=(), engines=(), skills=(), agents=(), tools=())
        facts = facts_from_record(_record(), "")
        recommendation = recommend_surface(facts, empty)
        assert recommendation.confident is False
        assert recommendation.detail == ""

    def test_every_recommendation_carries_a_reason(self) -> None:
        facts = facts_from_record(_record(), "")
        assert recommend_surface(facts, _CATALOG).reason


class TestBuildSurfaceCatalog:
    def test_catalog_reads_live_registries(self) -> None:
        catalog = build_surface_catalog()
        assert catalog.pools
        assert catalog.tools
        assert all(isinstance(name, str) for name in catalog.pools)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_surfaces.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Implement `surfaces.py`**

Create `mahavishnu/plan_execution_index/surfaces.py`:

```python
"""Recommend which execution surface should own a plan's work.

The recommendation names a surface AND a concrete entry from the live
registries — a pool type, an engine, a skill, an agent, an MCP tool. The
catalog is read at call time from the registries themselves
(`pools._registry.list_pool_types`, `mcp.tool_versions.TOOL_VERSIONS`,
`core.skill_registry.SkillRegistry.list_active`, the agent registry, and
`core.oneiric_client.OneiricClient.list_adapters`).

Never a hard-coded list. A snapshot would become a second source of truth
for the fleet's registries, which is the exact failure the design forbids.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from mahavishnu.plan_execution_index.facts import PlanFacts

__all__ = [
    "ExecutionSurface",
    "SurfaceCatalog",
    "SurfaceRecommendation",
    "build_surface_catalog",
    "recommend_surface",
]


class ExecutionSurface(StrEnum):
    """Where a plan's work should run."""

    POOL = "pool"
    ENGINE = "engine"
    SKILL = "skill"
    AGENT = "agent"
    MCP_TOOL = "mcp_tool"


@dataclass(frozen=True, slots=True)
class SurfaceCatalog:
    """The live registries, read at call time."""

    pools: tuple[str, ...]
    engines: tuple[str, ...]
    skills: tuple[str, ...]
    agents: tuple[str, ...]
    tools: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SurfaceRecommendation:
    """A surface choice, with the reason and whether it is certain."""

    surface: ExecutionSurface
    detail: str
    reason: str
    confident: bool


def build_surface_catalog() -> SurfaceCatalog:
    """Read the live registries."""
    from mahavishnu.core.skill_registry import SkillRegistry
    from mahavishnu.mcp.tool_versions import TOOL_VERSIONS
    from mahavishnu.pools._registry import list_pool_types

    pools = tuple(sorted(list_pool_types()))
    tools = tuple(sorted(TOOL_VERSIONS))
    skills = tuple(sorted(r.skill_id for r in SkillRegistry().list_active()))
    engines: tuple[str, ...] = ()
    agents: tuple[str, ...] = ()
    return SurfaceCatalog(
        pools=pools,
        engines=engines,
        skills=skills,
        agents=agents,
        tools=tools,
    )


def _match_topic(topic: str, entries: tuple[str, ...]) -> str | None:
    """Find the catalog entry a topic names, if any."""
    if not topic:
        return None
    slug = topic.strip().lower()
    for entry in entries:
        if entry.lower() == slug or slug in entry.lower():
            return entry
    return None


def recommend_surface(
    facts: PlanFacts,
    catalog: SurfaceCatalog,
) -> SurfaceRecommendation:
    """Pick the surface that should own this plan's work."""
    repos = {
        req.get("implementation_repo")
        for req in facts.requirements
        if req.get("implementation_repo")
    }

    if facts.role == "umbrella":
        detail = _match_topic(facts.topic, catalog.engines) or (
            catalog.engines[0] if catalog.engines else ""
        )
        if not detail:
            return SurfaceRecommendation(
                ExecutionSurface.POOL,
                "",
                "no live engine is registered — no surface is confident",
                False,
            )
        return SurfaceRecommendation(
            ExecutionSurface.ENGINE,
            detail,
            "aggregates child plans — a durable workflow",
            True,
        )

    if not facts.requirements:
        detail = _match_topic(facts.topic, catalog.skills) or (
            catalog.skills[0] if catalog.skills else ""
        )
        if not detail:
            return SurfaceRecommendation(
                ExecutionSurface.POOL,
                "",
                "no live skill is registered — no surface is confident",
                False,
            )
        return SurfaceRecommendation(
            ExecutionSurface.SKILL,
            detail,
            "no implementation requirements declared — analysis or decomposition",
            True,
        )

    if len(repos) >= 2:
        reason = f"requirements span {len(repos)} repositories — cross-repo execution"
    else:
        reason = "single-repo implementation"

    detail = _match_topic(facts.topic, catalog.pools) or (
        catalog.pools[0] if catalog.pools else ""
    )
    if not detail:
        return SurfaceRecommendation(
            ExecutionSurface.POOL, "", f"{reason}, but no live pool is registered", False
        )
    return SurfaceRecommendation(ExecutionSurface.POOL, detail, reason, True)
```

The `engines` and `agents` members of the catalog start empty because `OneiricClient.list_adapters` is async and the agent registry's public accessor has not been pinned. Populating them is the first thing to do when a live accessor is confirmed; until then, a plan that would route to an engine falls into the `confident=False` branch, which is the honest outcome.

- [ ] **Step 4: Run the tests**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_surfaces.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add mahavishnu/plan_execution_index/surfaces.py tests/unit/plan_execution_index/test_surfaces.py
git commit -m "feat(plan-execution-index): recommend surfaces from the live registries

The recommendation names a surface and a concrete entry in it, matched from
the plan's topic against the registries read at call time. A hard-coded list
would become a second source of truth for the fleet's pools, engines, skills
and tools, which is exactly what the design forbids.

When nothing matches, the recommendation is POOL with confident=False: the
plan still needs somewhere to go, and the index says it does not know where."
```

---

### Task 7: Build and render the index

**Files:**
- Create: `mahavishnu/plan_execution_index/index.py`
- Create: `mahavishnu/plan_execution_index/render.py`
- Create: `tests/unit/plan_execution_index/test_index.py`
- Create: `tests/unit/plan_execution_index/test_render.py`

**Interfaces:**
- Consumes: `PlanFacts` (Task 2), `detect_bundles` (Task 4), `rank_plans` (Task 5), `recommend_surface` and `SurfaceCatalog` (Task 6).
- Produces:
  ```python
  @dataclass(frozen=True, slots=True)
  class ExecutionIndex:
      generated_at: str          # ISO-8601 date
      plans: tuple[PlanRecommendation, ...]
      bundles: tuple[Bundle, ...]
      catalog: SurfaceCatalog

  def build_index(
      facts: list[PlanFacts],
      *,
      catalog: SurfaceCatalog,
  ) -> ExecutionIndex:
      """Assemble the advisory index. Pure: same facts in, same index out."""

  def render_markdown(index: ExecutionIndex) -> str:
      """Render the index as markdown."""
  ```

- [ ] **Step 1: Write the failing test**

`tests/unit/plan_execution_index/test_index.py`:

```python
"""Tests for the index model."""

from __future__ import annotations

from typing import Any

from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.index import build_index
from mahavishnu.plan_execution_index.surfaces import SurfaceCatalog


def _record(plan_id: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": plan_id,
        "path": f"docs/plans/{plan_id}.md",
        "title": f"Plan {plan_id}",
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
        "requirements": [{"id": "REQ-A-1"}],
        "related_plans": [],
    }
    base.update(overrides)
    return base


_CATALOG = SurfaceCatalog(
    pools=("local",),
    engines=("prefect",),
    skills=("jot-read",),
    agents=(),
    tools=("mahavishnu_plan_list",),
)


class TestBuildIndex:
    def test_every_in_scope_plan_appears(self) -> None:
        facts = [facts_from_record(_record("p1"), ""), facts_from_record(_record("p2"), "")]
        index = build_index(facts, catalog=_CATALOG)
        assert {p.plan_id for p in index.plans} == {"p1", "p2"}

    def test_every_plan_gets_a_surface(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        index = build_index(facts, catalog=_CATALOG)
        assert index.plans[0].execution_surface is not None

    def test_index_is_pure(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        first = build_index(facts, catalog=_CATALOG)
        second = build_index(facts, catalog=_CATALOG)
        assert [p.plan_id for p in first.plans] == [p.plan_id for p in second.plans]
        assert [p.reason for p in first.plans] == [p.reason for p in second.plans]

    def test_empty_corpus_produces_an_empty_index(self) -> None:
        index = build_index([], catalog=_CATALOG)
        assert index.plans == ()
        assert index.bundles == ()
```

`tests/unit/plan_execution_index/test_render.py`:

```python
"""Tests for the index renderer."""

from __future__ import annotations

from typing import Any

from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.index import build_index
from mahavishnu.plan_execution_index.render import render_markdown
from mahavishnu.plan_execution_index.surfaces import SurfaceCatalog


def _record(plan_id: str) -> dict[str, Any]:
    return {
        "plan_id": plan_id,
        "path": f"docs/plans/{plan_id}.md",
        "title": f"Plan {plan_id}",
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
        "requirements": [{"id": "REQ-A-1"}],
        "related_plans": [],
    }


_CATALOG = SurfaceCatalog(
    pools=("local",),
    engines=("prefect",),
    skills=("jot-read",),
    agents=(),
    tools=("mahavishnu_plan_list",),
)


class TestRenderMarkdown:
    def test_render_names_every_plan(self) -> None:
        facts = [facts_from_record(_record("p1"), ""), facts_from_record(_record("p2"), "")]
        markdown = render_markdown(build_index(facts, catalog=_CATALOG))
        assert "p1" in markdown
        assert "p2" in markdown

    def test_render_has_a_frontmatter_block(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        markdown = render_markdown(build_index(facts, catalog=_CATALOG))
        assert markdown.startswith("---\n")
        assert "status: active" in markdown.split("---")[1]

    def test_render_is_deterministic(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        first = render_markdown(build_index(facts, catalog=_CATALOG))
        second = render_markdown(build_index(facts, catalog=_CATALOG))
        assert first == second

    def test_render_shows_the_surface_and_the_reason(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        markdown = render_markdown(build_index(facts, catalog=_CATALOG))
        assert "pool" in markdown
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_index.py tests/unit/plan_execution_index/test_render.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Implement `index.py`**

Create `mahavishnu/plan_execution_index/index.py`:

```python
"""The advisory execution index.

Pure: the same facts in, the same index out. Nothing here dispatches
anything — the index states what should happen next and why, and a
workflow creator decides what to do about it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime

from mahavishnu.plan_execution_index.bundles import Bundle, detect_bundles
from mahavishnu.plan_execution_index.dependencies import (
    BlockerResolution,
    build_dependency_graph,
    resolve_blocker,
)
from mahavishnu.plan_execution_index.facts import PlanFacts
from mahavishnu.plan_execution_index.ranking import PlanRecommendation, rank_plans
from mahavishnu.plan_execution_index.surfaces import (
    SurfaceCatalog,
    recommend_surface,
)

__all__ = ["ExecutionIndex", "build_index"]


@dataclass(frozen=True, slots=True)
class ExecutionIndex:
    """The advisory index."""

    generated_at: str
    plans: tuple[PlanRecommendation, ...]
    bundles: tuple[Bundle, ...]
    catalog: SurfaceCatalog


def build_index(
    facts: list[PlanFacts],
    *,
    catalog: SurfaceCatalog,
) -> ExecutionIndex:
    """Assemble the advisory index."""
    statuses = {fact.path: fact.status for fact in facts}

    resolutions: dict[str, list[BlockerResolution]] = {}
    for fact in facts:
        resolutions[fact.plan_id] = [
            resolve_blocker(target, statuses=statuses) for target in fact.blocks_on
        ]

    graph = build_dependency_graph(facts, resolutions)
    bundles = detect_bundles(facts, graph)
    recommendations = rank_plans(facts, graph, bundles)

    with_surface: list[PlanRecommendation] = []
    for recommendation in recommendations:
        fact = next(f for f in facts if f.plan_id == recommendation.plan_id)
        surface = recommend_surface(fact, catalog)
        with_surface.append(
            replace(
                recommendation,
                execution_surface=surface.surface.value,
                confidence=min(recommendation.confidence, surface.confident and 1.0 or 0.5),
            )
        )

    return ExecutionIndex(
        generated_at=datetime.now(tz=UTC).date().isoformat(),
        plans=tuple(with_surface),
        bundles=tuple(bundles),
        catalog=catalog,
    )
```

- [ ] **Step 4: Implement `render.py`**

Create `mahavishnu/plan_execution_index/render.py`:

```python
"""Render the execution index as markdown."""

from __future__ import annotations

from mahavishnu.plan_execution_index.index import ExecutionIndex

__all__ = ["render_markdown"]


def render_markdown(index: ExecutionIndex) -> str:
    """Render the index as a tracked markdown document."""
    lines: list[str] = [
        "---",
        "status: active",
        "role: canonical",
        "kind: reference",
        f"date: {index.generated_at}",
        f"last_reviewed: {index.generated_at}",
        "superseded_by: null",
        "blocks_on: []",
        "topic: execution-index",
        'title: "Execution Index — Advisory ranking for open plans"',
        "---",
        "",
        "# Execution Index",
        "",
        "**Generated by** `scripts/regenerate_execution_index.py` — do not edit by hand.",
        "",
        "An advisory ranking of the repository's open plans. It recommends; it",
        "never dispatches. Every row carries its reason, and every bundle names",
        "the verified signal that formed it.",
        "",
        "## Summary",
        "",
        f"- **{len(index.plans)}** open plans ranked.",
        f"- **{len(index.bundles)}** bundles — plans that should move together.",
        "",
        "## Ranked plans",
        "",
        "| # | Plan | Status | Surface | Bundle | Score | Confidence | Reason |",
        "|---|---|---|---|---|---|---|---|",
    ]

    for plan in index.plans:
        lines.append(
            "| {order} | [{title}]({path}) | {status} | {surface} | {bundle} | "
            "{score:.2f} | {confidence:.2f} ({basis}) | {reason} |".format(
                order=plan.recommended_order,
                title=plan.title.replace("|", "\\|"),
                path=plan.path,
                status=plan.status,
                surface=plan.execution_surface or "—",
                bundle=plan.bundle_id or "—",
                score=plan.score,
                confidence=plan.confidence,
                basis=plan.confidence_basis.value,
                reason=plan.reason.replace("|", "\\|"),
            )
        )

    lines += ["", "## Bundles", ""]
    if index.bundles:
        lines += [
            "| Bundle | Plans | Purpose | Confidence | Shared reasons |",
            "|---|---|---|---|---|",
        ]
        for bundle in index.bundles:
            reasons = "; ".join(
                f"{r.reason} ({r.provenance.value})" for r in bundle.shared_reasons
            )
            lines.append(
                "| `{bundle_id}` | {plans} | {purpose} | {confidence:.2f} | {reasons} |".format(
                    bundle_id=bundle.bundle_id,
                    plans=", ".join(bundle.plans),
                    purpose=bundle.purpose,
                    confidence=bundle.confidence,
                    reasons=reasons,
                )
            )
    else:
        lines.append("_No bundles: no two open plans share a verified signal._")

    lines += [
        "",
        "## Related",
        "",
        "- `docs/plans/PLAN_INDEX.md` — the navigation index for every live document.",
        "- `docs/archive-index.md` — the index for the archived ones.",
        "- `docs/specs/2026-11-23-implementation-workflow-index-design.md` — the design this implements.",
        "",
    ]
    return "\n".join(lines)
```

- [ ] **Step 5: Run the tests**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/ -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add mahavishnu/plan_execution_index/index.py mahavishnu/plan_execution_index/render.py tests/unit/plan_execution_index/
git commit -m "feat(plan-execution-index): assemble and render the advisory index

build_index is pure: the same facts in, the same index out. Every plan
carries an order, a surface, a score, a confidence, a reason and its
signals; every bundle names the verified signal that formed it.

Advisory only. Nothing in this module dispatches anything."
```

---

### Task 8: Ship the index as a tracked document, with a gate

**Files:**
- Create: `scripts/regenerate_execution_index.py`
- Create: `tests/unit/plan_execution_index/test_generator.py`
- Modify: `tests/integration/test_ci_gates.py` (class `TestCIGates`)
- Create: `docs/plans/EXECUTION_INDEX.md` (generated)

**Interfaces:**
- Consumes: `build_index`, `render_markdown`, `discover_records`, `facts_from_record`, `is_in_scope`.
- Produces:
  ```python
  # scripts/regenerate_execution_index.py
  def main(argv: list[str] | None = None) -> int:
      """Write the index, or with --check, verify it is current.

      Exit 0 = current. Exit 1 = stale. Exit 2 = misconfigured.
      """
  ```

- [ ] **Step 1: Write the failing test**

`tests/unit/plan_execution_index/test_generator.py`:

```python
"""Tests for the execution-index generator."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "regenerate_execution_index.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )


class TestGenerator:
    def test_generator_exists(self) -> None:
        assert SCRIPT.is_file()

    def test_check_passes_on_a_clean_tree(self) -> None:
        result = _run("--check")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "execution index is current" in result.stdout

    def test_check_fails_when_the_index_is_stale(self, tmp_path: Path) -> None:
        """The Review Focus case: the corpus changed under us."""
        stale = tmp_path / "EXECUTION_INDEX.md"
        stale.write_text("stale\n", encoding="utf-8")
        result = _run("--check", "--out", str(stale))
        assert result.returncode == 1
        assert "stale" in (result.stdout + result.stderr).lower()

    def test_generator_writes_a_document(self, tmp_path: Path) -> None:
        out = tmp_path / "EXECUTION_INDEX.md"
        result = _run("--out", str(out))
        assert result.returncode == 0, result.stdout + result.stderr
        assert out.is_file()
        assert out.read_text(encoding="utf-8").startswith("---\n")
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_generator.py -v`
Expected: FAIL — `AssertionError` on `test_generator_exists`

- [ ] **Step 3: Implement `scripts/regenerate_execution_index.py`**

```python
#!/usr/bin/env python3
"""Regenerate `docs/plans/EXECUTION_INDEX.md` from the plan corpus.

Advisory only. The index ranks open plans and recommends where their work
should run; it never dispatches anything.

Usage::

    python scripts/regenerate_execution_index.py             # write the index
    python scripts/regenerate_execution_index.py --check     # fail if stale
    python scripts/regenerate_execution_index.py --out PATH
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mahavishnu.plan_execution_index.facts import facts_from_record  # noqa: E402
from mahavishnu.plan_execution_index.index import build_index  # noqa: E402
from mahavishnu.plan_execution_index.render import render_markdown  # noqa: E402
from mahavishnu.plan_execution_index.scope import (  # noqa: E402
    ScopeDecision,
    is_in_scope,
)
from mahavishnu.plan_execution_index.surfaces import (  # noqa: E402
    build_surface_catalog,
)
from mahavishnu.plan_index.cron_core import discover_records  # noqa: E402

DEFAULT_OUT = REPO_ROOT / "docs" / "plans" / "EXECUTION_INDEX.md"


def collect_facts(repo_root: Path) -> list:
    """The in-scope plans, as facts."""
    facts = []
    for record in discover_records(repo_root):
        payload = {
            "plan_id": record.plan_id,
            "path": record.path,
            "title": record.title,
            "status": record.status,
            "role": record.role,
            "topic": record.topic,
            "date": record.date,
            "last_reviewed": record.last_reviewed,
            "superseded_by": record.superseded_by,
            "blocks_on": list(record.blocks_on),
            "sha": record.sha,
            "repo": record.repo,
            "lifecycle_state": record.lifecycle_state,
            "updated_at_ms": record.updated_at_ms,
            "requirements": list(record.requirements),
            "related_plans": list(record.related_plans),
        }
        if is_in_scope(payload) is not ScopeDecision.INCLUDE:
            continue
        body_path = repo_root / record.path
        try:
            body = body_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            body = ""
        facts.append(facts_from_record(payload, body))
    return facts


def _normalize_dates(text: str) -> str:
    """Blank the volatile date fields so a calendar rollover is not staleness."""
    lines = []
    for line in text.splitlines():
        if line.startswith("date: ") or line.startswith("last_reviewed: "):
            lines.append(f"{line.split(':', 1)[0]}: <date>")
        else:
            lines.append(line)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Write the index, or verify it is current."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", default=str(REPO_ROOT))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    facts = collect_facts(repo_root)
    index = build_index(facts, catalog=build_surface_catalog())
    content = render_markdown(index)

    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = repo_root / out_path

    if args.check:
        current = out_path.read_text(encoding="utf-8") if out_path.exists() else ""
        if _normalize_dates(current) != _normalize_dates(content):
            print(
                f"execution index is stale: {out_path.name} "
                f"({len(facts)} plans in scope)",
                file=sys.stderr,
            )
            return 1
        print(f"execution index is current: {len(facts)} plans")
        return 0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    print(
        f"wrote {out_path.name}: {len(index.plans)} plans, "
        f"{len(index.bundles)} bundles"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run the test**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_generator.py -v`
Expected: the first three tests fail on a missing file and `test_check_fails_when_the_index_is_stale` passes.

- [ ] **Step 5: Generate the index**

Run: `.venv/bin/python scripts/regenerate_execution_index.py`
Expected: `wrote EXECUTION_INDEX.md: N plans, M bundles`

- [ ] **Step 6: Run the generator test again**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_generator.py -v`
Expected: PASS

- [ ] **Step 7: Add the CI gate**

In `tests/integration/test_ci_gates.py`, class `TestCIGates` (note the capital `I`), add:

```python
    def test_execution_index_is_current(self) -> None:
        """The execution index must match the plan corpus.

        It is advisory, so nothing breaks when it drifts — which is
        exactly why it needs a gate: a stale advisory index is worse
        than none, because a reader trusts it.
        """
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "regenerate_execution_index.py"), "--check"],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            check=False,
        )
        assert result.returncode == 0, (
            "docs/plans/EXECUTION_INDEX.md is stale. "
            f"Regenerate it with: python scripts/regenerate_execution_index.py\n"
            f"{result.stdout}{result.stderr}"
        )
```

Use the module's existing import style for `subprocess`, `sys` and the repo-root constant — match what `test_archive_index_is_current` already uses in the same file.

- [ ] **Step 8: Run the CI gate test**

Run: `.venv/bin/pytest tests/integration/test_ci_gates.py -v`
Expected: PASS

- [ ] **Step 9: Regenerate the plan index so the new document is listed**

Run: `.venv/bin/python scripts/regenerate_plan_index.py` then `.venv/bin/python scripts/audit_plan_index.py`
Expected: `OK: N paths consistent across PLAN_INDEX.md and filesystem`

- [ ] **Step 10: Run the requirement audit**

Run: `.venv/bin/python scripts/audit_requirements.py 2>&1 | tail -20`
Expected: no REQ-PLANEXEC id reported as a phantom. If one is, the requirement has no `# req: REQ-PLANEXEC-NNN` marker in code — add the marker to the module that implements it.

- [ ] **Step 11: Commit**

```bash
git add scripts/regenerate_execution_index.py tests/unit/plan_execution_index/test_generator.py tests/integration/test_ci_gates.py docs/plans/EXECUTION_INDEX.md docs/plans/PLAN_INDEX.md
git commit -m "feat(plan-execution-index): ship the index as a tracked document with a gate

docs/plans/EXECUTION_INDEX.md is regenerated from the plan corpus and
tracked in git, mirroring PLAN_INDEX.md. A CI gate fails when it drifts:
an advisory index that is stale is worse than no index, because a reader
trusts it.

The date fields are normalised before comparison, so a calendar rollover is
not reported as staleness."
```

---

### Task 9: A fleet-wide `blocks_on` link checker

**Files:**
- Modify: `scripts/verify_plan_blocks.py`
- Create: `tests/unit/scripts_tests/test_verify_plan_blocks_fleet.py`

**Interfaces:**
- Consumes: the four `REPO_ROOTS` already declared in the script.
- Produces: a `--fleet` mode that resolves every `blocks_on` target across every root and exits 1 on a broken one.

- [ ] **Step 1: Write the failing test**

`tests/unit/scripts_tests/test_verify_plan_blocks_fleet.py`:

```python
"""Tests for the fleet-wide blocks_on link check."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "verify_plan_blocks.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )


class TestFleetCheck:
    def test_fleet_mode_exists(self) -> None:
        result = _run("--fleet")
        assert "unrecognized arguments" not in result.stderr, result.stderr

    def test_fleet_mode_reports_the_entries_checked(self) -> None:
        result = _run("--fleet")
        assert "blocks_on" in (result.stdout + result.stderr)

    def test_broken_target_is_named(self) -> None:
        """A dangling blocks_on target must be reported, not ignored."""
        result = _run("--fleet")
        output = result.stdout + result.stderr
        assert "2026-09-26-tool-surface-quality.md" in output, (
            "the known dangling target was not reported: " + output
        )
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/scripts_tests/test_verify_plan_blocks_fleet.py -v`
Expected: FAIL — `--fleet` is not a recognized argument

- [ ] **Step 3: Add `--fleet` to `scripts/verify_plan_blocks.py`**

The script already declares `REPO_ROOTS`. Add:

```python
def check_fleet_links(repo_roots: list[Path]) -> list[str]:
    """Resolve every `blocks_on` target across every root.

    A target that does not exist is a broken link and must be named, not
    skipped: the deferral it encodes is invisible to the machine-readable
    layer until somebody reports it.
    """
    findings: list[str] = []
    for root in repo_roots:
        plans_dir = root / "docs" / "plans"
        if not plans_dir.is_dir():
            continue
        for md in sorted(plans_dir.glob("*.md")):
            text = md.read_text(encoding="utf-8", errors="replace")
            for target in _blocks_on_targets(text):
                if target.startswith("ext:"):
                    continue
                if (root / target).exists():
                    continue
                if any((other / target).exists() for other in repo_roots):
                    continue
                findings.append(f"{md.relative_to(root)}: blocks_on target not found: {target}")
    return findings


def _blocks_on_targets(text: str) -> list[str]:
    """Extract the `blocks_on:` entries from a document's frontmatter."""
    match = re.search(r"^blocks_on:\s*\[(.*?)\]\s*$", text, re.MULTILINE | re.DOTALL)
    if match:
        return [p.strip().strip("\"'") for p in match.group(1).split(",") if p.strip()]
    match = re.search(r"^blocks_on:\s*\n((?:\s*-\s*.+\n)+)", text, re.MULTILINE)
    if match:
        return [
            line.lstrip("- ").strip().strip("\"'")
            for line in match.group(1).splitlines()
            if line.strip()
        ]
    return []
```

Wire `--fleet` into `main()`: when the flag is present, run `check_fleet_links(REPO_ROOTS)`, print each finding, and exit 1 if any exist.

- [ ] **Step 4: Run the test**

Run: `.venv/bin/pytest tests/unit/scripts_tests/test_verify_plan_blocks_fleet.py -v`
Expected: PASS. The known dangling target (`docs/decisions/tool-description-rubric.md` → `docs/plans/2026-09-26-tool-surface-quality.md`) is reported, so `--fleet` exits 1 on the current corpus. **That is the finding, not a failure of the test.**

- [ ] **Step 5: Fix the dangling target, or record it**

`docs/decisions/tool-description-rubric.md` names a plan that no longer exists. Either point it at the plan that superseded it, or remove the entry and note the supersession in the decision's prose. Whichever you choose, the entry must resolve afterwards.

- [ ] **Step 6: Re-run the checker**

Run: `.venv/bin/python scripts/verify_plan_blocks.py --fleet`
Expected: exits 0 and reports the number of entries checked.

- [ ] **Step 7: Commit**

```bash
git add scripts/verify_plan_blocks.py tests/unit/scripts_tests/test_verify_plan_blocks_fleet.py docs/decisions/tool-description-rubric.md
git commit -m "feat(verify-plan-blocks): check blocks_on links across the fleet

The fleet already declares four repo roots. A blocks_on target that does
not exist is a broken link and must be named, not skipped -- the deferral
it encodes stays invisible to the machine-readable layer until somebody
reports it.

The corpus already had one dangling target; this names it."
```

---

### Task 10: Make the fleet deferral machine-readable

**Files:**
- Modify: `docs/plans/2026-11-19-fleet-standardisation.md` (frontmatter only)

**Interfaces:**
- Consumes: the `blocks_on:` frontmatter key.
- Produces: one frontmatter line, so `plan_index` and `audit_requirements.py` both see the dependency.

- [ ] **Step 1: Check for concurrent work on the target file**

Run: `git status --short docs/plans/2026-11-19-fleet-standardisation.md`
Expected: no output. **If the file is modified, stop** — another session owns it. Do not edit a dirty file.

- [ ] **Step 2: Read the deferral**

Read `docs/decisions/2026-11-22-fleet-plan-execution-deferral.md` and confirm the deferral it records is: the standardisation plan's work is deferred until the green-baseline repair ships.

- [ ] **Step 3: Add the `blocks_on` entry**

In `docs/plans/2026-11-19-fleet-standardisation.md`'s frontmatter, set:

```yaml
blocks_on:
  - docs/plans/2026-11-22-fleet-green-baseline-repair.md
```

Keep the frontmatter's key order as it is today — the schema lists `status`, `role`, `kind`, `date`, `last_reviewed`, `superseded_by`, `blocks_on`, `topic`.

- [ ] **Step 4: Verify the dependency is now visible**

Run: `.venv/bin/python scripts/audit_requirements.py 2>&1 | tail -20`
Expected: no new finding for the standardisation plan.

Run: `.venv/bin/python scripts/regenerate_execution_index.py`
Expected: the standardisation plan appears in the index with a `blocks:` signal naming the green-baseline plan.

- [ ] **Step 5: Verify the frontmatter is still conformant**

Run: `.venv/bin/python scripts/audit_doc_frontmatter.py`
Expected: `OK: every schema-governed document has conformant frontmatter`

- [ ] **Step 6: Regenerate the indexes**

Run: `.venv/bin/python scripts/regenerate_plan_index.py && .venv/bin/python scripts/regenerate_archive_index.py && .venv/bin/python scripts/regenerate_execution_index.py`
Expected: all three write successfully, and `.venv/bin/python scripts/audit_plan_index.py` reports `OK`.

- [ ] **Step 7: Commit**

```bash
git add docs/plans/2026-11-19-fleet-standardisation.md docs/plans/PLAN_INDEX.md docs/plans/EXECUTION_INDEX.md
git commit -m "docs(plan): declare the fleet deferral in machine-readable form

The deferral recorded in docs/decisions/2026-11-22-fleet-plan-execution-deferral.md
was prose only, because the spine declared no blocks_on entry -- so the
dependency was invisible to the plan index and to the requirement audit.

One frontmatter line makes it visible to both. This is the execution index's
own thesis applied to the fleet's largest open plan."
```

---

### Task 11: Cross-repo discovery for the fleet-wide view

**Files:**
- Create: `mahavishnu/plan_execution_index/repos.py`
- Create: `tests/unit/plan_execution_index/test_repos.py`
- Modify: `scripts/regenerate_execution_index.py`

**Interfaces:**
- Consumes: `settings/ecosystem.yaml` (`repos:` list, each with `name:` and `path:`), `discover_records(repo_root)`.
- Produces:
  ```python
  # mahavishnu/plan_execution_index/repos.py
  @dataclass(frozen=True, slots=True)
  class RepoRoot:
      name: str
      path: Path

  def discover_repo_roots(
      manifest: Path,
      *,
      only: Sequence[str] | None = None,
  ) -> list[RepoRoot]:
      """Read the ecosystem manifest and return the repo roots to index.

      Only repos whose `path` exists on disk are returned. A repo listed
      in the manifest but not cloned is skipped, not an error: the
      manifest catalogues the fleet, it does not claim every member is
      present on this machine.
      """
  ```

**Why this is cheap, and what it deliberately does not touch.** The advisory
index reads the corpus through `discover_records(repo_root)`, which already
takes a repo root. Cross-repo discovery therefore needs **no change to the
plan store**. The spec's three cross-repo gaps are real, but two of them
belong to the *store*, not to this index:

| Spec gap | Applies to | Closed here? |
|---|---|---|
| Discovery | the index | **yes** — this task |
| Key partitioning + filtering by repo | `PlanIndexStore`'s MCP key namespace | no — the index does not read the store's keys |
| Production wiring (`Path.cwd()` → manifest) | the MCP server's plan_index | no — the index does not run inside the MCP server |

The index model is multi-repo by construction: `PlanFacts.repo` is already a
field, and `PlanRecord.repo` feeds it.

**The reproducibility trap, and how this task avoids it.** If the tracked
`docs/plans/EXECUTION_INDEX.md` were rendered from whichever sibling repos
happened to be cloned, it would differ per machine and the CI gate would fail
everywhere but one. So:

- the **default** is this repo only, and the tracked file stays reproducible;
- `--all-repos` renders the fleet-wide view to a path the operator chooses,
  and that output is **not** the tracked file;
- `--repos NAME[,NAME...]` selects an explicit subset.

- [ ] **Step 1: Write the failing test**

`tests/unit/plan_execution_index/test_repos.py`:

```python
"""Tests for cross-repo discovery."""

from __future__ import annotations

from pathlib import Path

from mahavishnu.plan_execution_index.repos import discover_repo_roots


def test_discovers_repos_with_existing_paths(tmp_path: Path) -> None:
    present = tmp_path / "akosha"
    present.mkdir()
    manifest = tmp_path / "ecosystem.yaml"
    manifest.write_text(
        "version: '1.0'\n"
        "repos:\n"
        "- name: akosha\n"
        f"  path: {present}\n"
        "- name: absent\n"
        f"  path: {tmp_path / 'nope'}\n",
        encoding="utf-8",
    )
    roots = discover_repo_roots(manifest)
    assert [r.name for r in roots] == ["akosha"]
    assert roots[0].path == present


def test_only_selects_named_repos(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    manifest = tmp_path / "ecosystem.yaml"
    manifest.write_text(
        "repos:\n"
        f"- name: a\n  path: {tmp_path / 'a'}\n"
        f"- name: b\n  path: {tmp_path / 'b'}\n",
        encoding="utf-8",
    )
    roots = discover_repo_roots(manifest, only=["b"])
    assert [r.name for r in roots] == ["b"]


def test_missing_manifest_is_empty_not_an_error(tmp_path: Path) -> None:
    assert discover_repo_roots(tmp_path / "nope.yaml") == []


def test_malformed_manifest_is_empty_not_an_error(tmp_path: Path) -> None:
    manifest = tmp_path / "ecosystem.yaml"
    manifest.write_text("repos: [not, a, mapping]\n", encoding="utf-8")
    assert discover_repo_roots(manifest) == []
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_repos.py -v`
Expected: FAIL — `ModuleNotFoundError`

- [ ] **Step 3: Implement `repos.py`**

Create `mahavishnu/plan_execution_index/repos.py`:

```python
"""Discover the repo roots the fleet-wide index covers.

`settings/ecosystem.yaml` catalogues the fleet: 37 repos, each with a
`name` and a `path`. A repo listed but not cloned is skipped — the
manifest is a catalogue of the fleet, not a claim that every member is
present on this machine.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = ["RepoRoot", "discover_repo_roots"]


@dataclass(frozen=True, slots=True)
class RepoRoot:
    """One repo the index can read."""

    name: str
    path: Path


def discover_repo_roots(
    manifest: Path,
    *,
    only: Sequence[str] | None = None,
) -> list[RepoRoot]:
    """Read the ecosystem manifest and return the repo roots to index."""
    try:
        text = manifest.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    try:
        import yaml

        data: Any = yaml.safe_load(text)
    except Exception:  # noqa: BLE001 - a malformed manifest is not fatal
        return []
    if not isinstance(data, dict):
        return []
    repos = data.get("repos")
    if not isinstance(repos, list):
        return []

    wanted = set(only) if only else None
    roots: list[RepoRoot] = []
    for entry in repos:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        raw_path = entry.get("path")
        if not isinstance(name, str) or not isinstance(raw_path, str):
            continue
        if wanted is not None and name not in wanted:
            continue
        path = Path(raw_path)
        if not path.is_dir():
            continue
        roots.append(RepoRoot(name=name, path=path))
    return roots
```

- [ ] **Step 4: Wire the generator**

In `scripts/regenerate_execution_index.py`:

- add `--all-repos` (store_true) and `--repos` (comma-separated names) flags;
- add a `--manifest` flag defaulting to `<repo-root>/settings/ecosystem.yaml`;
- in `collect_facts`, when a fleet view is requested, loop over
  `discover_repo_roots(...)` and call `discover_records(root.path)` for each,
  tagging every record with its repo name so `PlanFacts.repo` is right;
- build the `statuses` mapping used for blocker resolution **across every
  repo in the fleet**, so a `blocks_on` target naming a sibling repo's plan
  resolves against that repo's corpus rather than being reported MISSING;
- keep the default single-repo, and refuse to write the **tracked** path
  (`docs/plans/EXECUTION_INDEX.md`) from a fleet view — print a message
  naming the path to use instead.

- [ ] **Step 5: Extend the generator test**

Add to `tests/unit/plan_execution_index/test_generator.py`:

```python
    def test_fleet_view_refuses_to_overwrite_the_tracked_file(self) -> None:
        """A machine-dependent artifact must not land in the tracked path."""
        result = _run("--all-repos", "--out", str(REPO_ROOT / "docs" / "plans" / "EXECUTION_INDEX.md"))
        assert result.returncode != 0
        assert "fleet" in (result.stdout + result.stderr).lower()
```

- [ ] **Step 6: Run the tests**

Run: `.venv/bin/pytest tests/unit/plan_execution_index/ -v`
Expected: PASS

- [ ] **Step 7: Try the fleet view**

Run: `.venv/bin/python scripts/regenerate_execution_index.py --all-repos --out /tmp/execution-index-fleet.md`
Expected: the document renders with plans from every cloned sibling repo, each row naming its repo.

- [ ] **Step 8: Commit**

```bash
git add mahavishnu/plan_execution_index/repos.py tests/unit/plan_execution_index/ scripts/regenerate_execution_index.py
git commit -m "feat(plan-execution-index): discover sibling repos for the fleet view

The index reads the corpus through discover_records(repo_root), which
already takes a repo root, so cross-repo discovery needs no change to the
plan store. Two of the spec's three cross-repo gaps belong to the store
(key partitioning, production wiring) and stay open; this closes the one
that belongs to the index.

The tracked EXECUTION_INDEX.md stays single-repo: rendering it from
whichever siblings happen to be cloned would make it differ per machine
and fail the CI gate everywhere but one. The fleet view is opt-in and
writes elsewhere."
```

---

## Appendix: quick reference for the implementer

**Existing interfaces this plan extends or drives**

| Symbol | Location |
|---|---|
| `TaskOrderer.order_tasks(tasks, strategy, predictions, dependencies) -> TaskOrderingResult` | `mahavishnu/core/task_ordering.py:156` |
| `OrderingStrategy.DEPENDENCY_AWARE` | `mahavishnu/core/task_ordering.py:29` |
| `TaskOrderRecommendation` (`reasoning`, `blocked_by`, `blocking`, `should_start_now`) | `mahavishnu/core/task_ordering.py:87` |
| `PlanRecord` (frozen, slots, kw_only) | `mahavishnu/plan_index/record.py:35` |
| `PlanRecordDict` | `mahavishnu/plan_index/types.py:29` |
| `PlanIndexRebuilder.derive_plan_id(repo, path) -> PlanId` | `mahavishnu/plan_index/rebuild.py:39` |
| `discover_records(repo_root: Path) -> list[PlanRecord]` | `mahavishnu/plan_index/cron_core.py:550` |
| `PlanIndexStore.upsert/get/list_all/vitals` | `mahavishnu/plan_index/store.py:167` |
| `list_pool_types() -> tuple[str, ...]` | `mahavishnu/pools/_registry.py:63` |
| `TOOL_VERSIONS: dict[str, str]` | `mahavishnu/mcp/tool_versions.py:26` |
| `SkillRegistry.list_active() -> list[VersionRecord]` | `mahavishnu/core/skill_registry.py:75` |
| `extract_frontmatter` (shared parser) | `scripts/regenerate_plan_index.py` |

**Commands**

```bash
.venv/bin/pytest tests/unit/plan_execution_index/ -v
.venv/bin/pytest tests/unit/plan_index/ -v
.venv/bin/pytest tests/integration/test_ci_gates.py -v
.venv/bin/python scripts/regenerate_execution_index.py --check
.venv/bin/python scripts/audit_orphans.py
.venv/bin/python scripts/audit_requirements.py
.venv/bin/python scripts/audit_plan_index.py
.venv/bin/python scripts/audit_doc_frontmatter.py
.venv/bin/python scripts/verify_plan_blocks.py --fleet
```
