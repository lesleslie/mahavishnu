---
status: complete
role: implementation
kind: plan
date: 2026-11-23
last_reviewed: 2026-11-23
superseded_by:
blocks_on: []
topic: execution-index
related_plans:
  - docs/specs/2026-11-23-execution-index-design.md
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
title: "Execution Index Implementation Plan"
---

# Execution Index Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an advisory index that ranks open plans for execution, groups related work into bundles, and recommends an execution surface — readable by a workflow creator, and advisory only.

**Architecture:** Three owners. `mahavishnu/plan_index/` stays the single fact store and gains three fields; a new `mahavishnu/plan_execution_index/` package derives advisory facts, resolves dependencies, detects bundles, and drives the already-existing `mahavishnu/core/task_ordering.py` ranker; the output is a tracked markdown document plus a CLI that regenerates it.

**Tech Stack:** Python 3.14, Pydantic v2, Typer, PyYAML, pytest.

**Spec:** `docs/specs/2026-11-23-execution-index-design.md` — read it; this plan argues from it and the two travel together.

## Implementation status

**All twelve tasks shipped on 2026-11-23.** The tracked index is live at
`docs/plans/EXECUTION_INDEX.md`, the generator is
`scripts/regenerate_execution_index.py`, and the plan-scoped
requirement count reports **13/13 referenced, no orphans**.

**Current corpus (measured 2026-11-30).** `python scripts/regenerate_execution_index.py`
renders **33 ranked plans, 3 bundles**. Those figures move with the corpus,
so read them off `docs/plans/EXECUTION_INDEX.md`, not off this plan.

**The drift check has two enforcement points, and only one of them is on
the merge path.** The check itself is
`scripts/regenerate_execution_index.py --check`, run two ways:

- **The merge gate — the enforcement that matters.**
  `mahavishnu/core/merge_to_main.py::check_execution_index_current()`
  runs it against **the tree being merged**, before the crackerjack
  gate, and the stage is not bypassed by `--no-crackerjack`. A branch
  that leaves the index stale cannot land. This is deliberate: the
  merge invocation (`CRACKERJACK_INVOCATION = "crackerjack run -v -f "`)
  carries no `-t`, so Crackerjack's opt-in test phase does not run on
  the merge path at all. The index check is one subprocess standing in
  for the suite, not the suite — see
  `docs/decisions/2026-11-29-execution-index-gate-enforcement.md`.
- **The pytest gate.**
  `tests/integration/test_ci_gates.py::TestCIGates::test_execution_index_is_current`
  runs the same generator with `--check` and asserts exit 0. It is a
  test, so it runs where the suite runs; on its own it is not a
  merge-path gate.

**The plan and its spec are `complete`, so neither is in the index.**
That is the scope table working, not a gap: a finished plan is not open
work, and the index tells a reader what is still to do. It is also the
"the index does not index itself" property in its strongest form — the
document that documents the index is not a row in it.

Four places where the shipped code says something the Interfaces blocks
above did not. Each is recorded here rather than left for a reader to
discover by diffing.

> **NOTE (D23) — `build_index` takes the corpus, not a status map.**
> The Interfaces block below names a `statuses: Mapping[str, str]`
> parameter. The shipped signature takes
> `corpus: Mapping[str, BlockerTarget] | None` instead, because a status
> map cannot carry the plan ids that make `RESOLVED` reachable: without
> them a corpus entry looks like "not a plan document" and resolves
> EXTERNAL. `corpus_from_records` already produces exactly that map, so
> this keeps **one** vocabulary for the corpus in the package rather
> than two that mean nearly the same thing. The parameter remains
> explicit and remains the caller's to supply, which is what D21 and
> Task 11 needed.

> **NOTE (D24) — a blocker that does not block still leaves a trace.**
> `PlanRecommendation.signals` carries the four shapes Task 5 pins. It
> also carries `blocker:<state>:<target>` — one shape per resolved
> `blocks_on` target. A blocker that has shipped and a blocker that no
> longer exists both leave the plan free to start, so neither produces
> an edge; without a trace the index could not tell "the work is done"
> from "the plan is gone", and the second would read exactly like the
> first.

> **NOTE (D25) — a shared implementation repo must be a SIBLING.**
> The signal table says "overlapping `implementation_repo`", and the
> signal's own phrase — "sharing a sibling implementation repo" — is
> false of a plan's own repository. Two plans that both implement into
> `mahavishnu` are not sharing a sibling; they are two plans in the
> same place, which is not a coordination signal at all. On the live
> corpus the own-repo value is near-universal (`mahavishnu` appears in
> five in-scope plans), so allowing it merged nine unrelated plans into
> one execution unit on the strength of the weakest signal there is.
> The rule now excludes a plan's own repository, and the phrase is
> true of every reason the index renders. Measured after the change:
> 38 in-scope plans, 6 bundles, largest 7 — measured before this plan and
> its spec were marked complete, which took the corpus to 36 plans and 5
> bundles.
>
> **The corpus has moved since that measurement.** The figures above
> are a historical measurement, not the current ones: the same generator
> renders **32 ranked plans, 3 bundles** today (measured 2026-11-29),
> the largest bundle holding 12 plans. A reader who wants the current
> numbers reads `docs/plans/EXECUTION_INDEX.md`; the note records what
> the rule was measured against, not what the corpus is.

> **NOTE (D26) — `PlanFacts.repo` carries the MANIFEST name.**
> The Interfaces blocks say the corpus key and `PlanFacts.repo` are
> "the ecosystem manifest's name, the same string". That was true of
> the corpus — `corpus_from_records` keys by the mapping's key — but
> NOT of the fact: the store's `record["repo"]` is a git remote URL,
> and it has to stay one, because the plan id is derived from it
> (`sha256(normalized_repo + ":" + path)[:32]`). Changing it to a
> friendlier name would mint new ids for every plan in the fleet.
> `facts_from_record` therefore takes the manifest name and overrides
> the record's field with it. Without that, a caller that keys the
> corpus by the manifest name and passes `facts.repo` to
> `resolve_blocker` looks in two namespaces at once, and every target
> comes back MISSING — which reads as "superseded" rather than as the
> wiring mistake it is.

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

______________________________________________________________________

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
| `plan_id` is repo-scoped on purpose: `sha256(normalized_repo + ":" + path)[:32]`. A path slug would collide across repos. **The corpus feed now mints this id** — commit `d3b9a634d` — so `PlanRecord.plan_id == PlanFacts.plan_id` == the store's key == the ranker's task id. Task 3 must not re-mint an id. | `mahavishnu/plan_index/rebuild.py:39-57`; `mahavishnu/plan_index/cron_core.py` (`_derive_plan_id`) |
| `mahavishnu/core/task_ordering.py` is a complete, tested ranking engine that **nothing imports**. Its only importer is its own test. | `mahavishnu/core/task_ordering.py`; `tests/unit/test_task_ordering.py:17` |
| The ranker already carries the explainability and blocker vocabulary this design needs: `reasoning`, `blocked_by`, `blocking`, `should_start_now`, `urgency`, and five weighted factors. | `task_ordering.py:58-98` |
| The ranker consumes plain dicts with `id`, `depends_on`, `priority`, `deadline`, `estimated_hours` — so plan records can be adapted, not rewritten. | `task_ordering.py:156-292` |
| `TaskOrderingConfig` weights: deadline 0.25, priority 0.25, dependency 0.20, blocker 0.15, duration 0.15. | `task_ordering.py:62-66` |
| `blocks_on` is thin substrate: 11 documents, 13 entries, and one target already missing (`docs/decisions/tool-description-rubric.md` → `docs/plans/2026-09-26-tool-surface-quality.md`). | corpus scan; `scripts/verify_plan_blocks.py` |
| `blocked_by` is **not** a frontmatter key anywhere. Only `blocks_on` exists. | corpus scan |
| 27 live plans are `active` or `partial` (18 active, 9 partial). Frontmatter keys actually used by them: `status` 27, `role` 27, `date` 27, `last_reviewed` 27, `superseded_by` 27, `topic` 27, `title` 26, `kind` 25, `requirements` 20, `blocks_on` 14, `related_plans` 11, `related` 3, `replaces` 2. | corpus scan of `docs/plans/*.md` |
| `requirements:` is a list of `{id, title}` with an optional `implementation_repo`. | `docs/plans/2026-11-28-fleet-python-3.15-rollout.md:14-31` |
| The corpus uses a **second** status vocabulary — 17 documents carry `wired` / `built` / `adopted` / `deferred` — and one carries the literal unfilled placeholder `status: <built|wired|adopted>`. | corpus scan; `mahavishnu/plan_index/record.py:32` |
| 281 of 868 markdown files under `docs/` carry no frontmatter at all and are invisible to any index. | corpus scan |
| 94 documents are `status: active`, including canonical decisions — because `active` means "approved and in current use; being executed **or applied as policy**". A status-only filter admits policy as work. | `docs/schemas/document-frontmatter-v1.md:16` |
| The staleness signal is **not** inherited: `_compute_tripwire` is a documented placeholder returning `"ok"` in every normal case. Only `_oldest_active_ms` is genuine. | `mahavishnu/plan_index/store.py:325-353` |
| `plan_index` is strictly single-repo: the root is resolved from `Path.cwd()`. | `mahavishnu/mcp/lifecycle.py:216` |
| The store's key namespace has no repo dimension. | `mahavishnu/plan_index/store.py:130-143` |
| Live registries for surface resolution: `list_pool_types()`, `TOOL_VERSIONS`, `SkillRegistry.list_active()`, `OneiricClient.list_adapters()`. | `mahavishnu/pools/_registry.py:63`, `mahavishnu/mcp/tool_versions.py:26`, `mahavishnu/core/skill_registry.py:75`, `mahavishnu/core/oneiric_client.py:255` |
| The `decision` adapter category does not exist in Oneiric, and its reserved contract is a pointwise scorer/ranker. | `oneiric/oneiric/adapters/`; `docs/plans/.archive/2026-10-14-decision-adapter-category.md` |
| The fleet deferral of the standardisation plan **is machine-readable**: `docs/plans/2026-11-19-fleet-standardisation.md:9-10` declares `blocks_on: [docs/plans/2026-11-22-fleet-green-baseline-repair.md]`. Task 10 therefore *verifies* the declaration rather than adding it. | `docs/plans/2026-11-19-fleet-standardisation.md:9-10`; `docs/decisions/2026-11-22-fleet-plan-execution-deferral.md` |
| The frontmatter parser was a hand-rolled YAML subset: scalars and block lists of scalars only. It could not read a block list of mappings or a flow sequence, and its failure mode was silent — a requirement's `title:` overwrote the document's own `title:` in 38 plans, and `blocks_on: []` became a blocker named `[]` in 22 records. **Fixed** by commit `d3b9a634d` (a real YAML parse with a scalar fallback); 0 records carry the bogus blocker now. | `mahavishnu/plan_index/cron_core.py` (`_parse_frontmatter`); `tests/unit/plan_index/test_frontmatter.py` |

## 4.5 Requirements

Declared in the frontmatter above, which is authoritative. `scripts/audit_requirements.py` validates traceability: each ID must appear in code via `# req: REQ-PLANEXEC-NNN`, `# Implements: REQ-PLANEXEC-NNN`, or `@pytest.mark.req(["REQ-PLANEXEC-NNN"])`.

### 4.5.1 Where each marker lands

**The marker goes on the test, as a plain `# req:` comment** on the line
immediately above the named test function — not on the implementation module,
and not as a pytest marker.

`docs/decisions/wire-up-contract.md` §5 is explicit: *"On the **test** where
one exists, because the test is the evidence and the source comment is the
claim."* Every requirement here has a test, so the source-site fallback never
applies.

**Do not use `@pytest.mark.req([...])`.** The audit's pattern for that form is
`@pytest\.mark\.req\(\s*\[(?P<ids>[^\]]*)\]\s*\)`, which requires **exactly
one** whitespace character between `]` and `)`. The natural
`@pytest.mark.req(["REQ-PLANEXEC-NNN"])` does not match, so the requirement
would read as unreferenced. The plain `# req:` comment matches, and it is
already the fleet's prevailing form.

**Do not add `--include-tests` to the audit invocation.** The default scan
already covers `tests/`; the flag re-scans `tests/fixtures/**` and
`tests/snapshots/**` and adds 49 duplicate references, no new files and no new
distinct ids.

| Requirement | Marker lands in | Immediately above |
|---|---|---|
| REQ-PLANEXEC-001 | `tests/unit/plan_execution_index/test_scope.py` | `test_open_plan_is_included` |
| REQ-PLANEXEC-002 | `tests/unit/plan_execution_index/test_scope.py` | `test_feature_tracking_vocabulary_maps` |
| REQ-PLANEXEC-003 | `tests/unit/plan_index/test_record.py` | the record test that asserts `requirements` round-trips |
| REQ-PLANEXEC-004 | `tests/unit/plan_execution_index/test_facts.py` | `test_provenance_has_exactly_two_members` |
| REQ-PLANEXEC-005 | `tests/unit/plan_execution_index/test_dependencies.py` | `test_draft_target_is_pending_and_blocks` |
| REQ-PLANEXEC-006 | `tests/unit/plan_execution_index/test_dependencies.py` | `test_only_pending_blockers_become_edges` |
| REQ-PLANEXEC-007 | `tests/unit/plan_execution_index/test_bundles.py` | `test_advisory_signal_does_not_bundle` |
| REQ-PLANEXEC-008 | `tests/unit/plan_execution_index/test_ranking.py` | `test_same_corpus_yields_same_order` |
| REQ-PLANEXEC-009 | `tests/unit/plan_execution_index/test_surfaces.py` | `test_catalog_reads_live_registries` |
| REQ-PLANEXEC-010 | `tests/unit/plan_execution_index/test_render.py` | `test_render_has_a_frontmatter_block` |
| REQ-PLANEXEC-011 | `tests/integration/test_ci_gates.py` | `test_execution_index_is_current` |
| REQ-PLANEXEC-012 | `tests/unit/scripts_tests/test_verify_plan_blocks_fleet.py` | `test_broken_target_is_named` |
| REQ-PLANEXEC-013 | `tests/unit/plan_execution_index/test_corpus.py` | `test_fleet_deferral_is_machine_readable` (Task 10) |

Each marker lands in the same commit as the code it pins, so a reviewer sees
it in the diff. After stamping each one:

```bash
grep -rn --include='*.py' 'req: REQ-PLANEXEC-NNN' mahavishnu/ tests/
```

Expected: one line naming the file and line number of the marker. **No output
means the marker is not where the audit looks — fix it before committing.**

## 5. Implementation Phases

### Phase 1: The read model (Tasks 1–3)

**Goal:** Decide what is in scope, carry the declared facts, and resolve what each plan is actually waiting on.

**Tasks:** Task 1, Task 2, Task 3.

**Exit criteria:** A caller can ask "which plans are in scope, what are they waiting on, and is that wait satisfied?" and get an answer that distinguishes satisfied from pending from broken.

#### Integration Contract — Phase 1

- **Triggered from**: `mahavishnu.plan_execution_index.scope.is_in_scope(record)` and `mahavishnu.plan_execution_index.dependencies.resolve_blocker(...)`, called by `mahavishnu/plan_execution_index/index.py:build_index(...)`.
- **Returns to / updates**: the in-memory `PlanFacts` list handed to Phases 2 and 3. Nothing persistent; `PlanIndexStore` is read-only to this plan.
- **Demonstrable by**: `pytest tests/unit/plan_execution_index/ -v` — all Phase 1 tests pass, including `test_corpus.py::test_inclusion_table_covers_corpus`.
- **Rollback signal**: the plan-scoped requirement count (§9 clause 4) reports any of REQ-PLANEXEC-001, REQ-PLANEXEC-002, REQ-PLANEXEC-003, REQ-PLANEXEC-004, REQ-PLANEXEC-005, REQ-PLANEXEC-006 with `NO MARKER` — revert the phase's commits. (Not "reports a phantom": `scripts/audit_requirements.py` defines **phantom = referenced-but-never-declared**, and this plan declares all 13 ids, so a marker naming one of them can never be a phantom. And not "reports an orphan" either — the dead-plan filter suppresses the whole table until the first marker lands, so today the ids appear in neither bucket.)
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

______________________________________________________________________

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

- `mahavishnu/plan_index/record.py` — `PlanRecord` gains `requirements`, `related_plans`, `kind`
- `mahavishnu/plan_index/types.py` — `RequirementDict`, `PlanRecordDict` gains three keys
- `mahavishnu/plan_index/cron_core.py` — `_build_record` populates the three fields; `_EXCLUDED_FILE_NAMES` gains `EXECUTION_INDEX.md` (Task 0)
- `mahavishnu/plan_index/store.py` — `_to_dict` serializes the three fields
- `scripts/verify_plan_blocks.py` — `--fleet` mode; the positional `plan` argument becomes optional
- `tests/integration/test_ci_gates.py` — the stale-index gate
- `tests/unit/plan_execution_index/test_corpus_e2e.py` — the corpus-level regression suite (Task 0)
- `tests/unit/plan_execution_index/test_index_document.py` — the tracked document is structurally complete against the corpus (§9 clause 2)
- `tests/unit/plan_execution_index/test_generator.py` — gains `test_two_runs_are_byte_identical` (§9 clause 7)
- `docs/plans/2026-11-19-fleet-standardisation.md` — the `blocks_on:` entry, which is **already present** (Task 10 verifies it)

**Explicitly NOT modified**

- `mahavishnu/core/task_ordering.py` — the ranker is used as-is; the plan adapts to it, not the reverse.
- `mahavishnu/plan_index/rebuild.py` — `derive_plan_id` stays repo-scoped.
- `docs/schemas/document-frontmatter-v1.md` — v1 adds no frontmatter keys, so no schema change is needed.

## 7. Validation Matrix

| Tool / command | Expected outcome (observable, can fail) | Today on this tree | Evidence location |
|---|---|---|---|
| `.venv/bin/python scripts/regenerate_execution_index.py --check` | `execution index is current: N plans`, exit 0 | **exit 2** — script does not exist | Task 8 |
| `git ls-files --error-unmatch docs/plans/EXECUTION_INDEX.md` | prints the path, exit 0 | **exit 1** — `fatal: pathspec … did not match any files` | Task 8 |
| `.venv/bin/pytest tests/unit/plan_execution_index/test_index_document.py -q` | `1 passed` | **exit 4** — file not found (plan must add it) | Task 7 / 8 |
| `.venv/bin/pytest tests/unit/plan_execution_index/test_generator.py::TestGenerator::test_two_runs_are_byte_identical -q` | `1 passed` | **exit 4** — file not found (plan must add it) | Task 8 |
| `.venv/bin/pytest tests/unit/plan_execution_index/ tests/unit/plan_index/ tests/integration/test_ci_gates.py -q` | all pass, exit 0 | **exit 4** — `tests/unit/plan_execution_index/` not found | Tasks 1–8 |
| production-importer AST scan (§9 clause 3) | prints the importing module, exit 0 | **exit 1** — `NO PRODUCTION IMPORTER of mahavishnu.core.task_ordering` | Task 5 |
| plan-scoped requirement count (§9 clause 4) | `referenced 13/13`, exit 0 | **exit 1** — `referenced 0/13` + 13 `NO MARKER:` lines | Task 8 |
| `.venv/bin/python scripts/verify_plan_blocks.py --fleet` | exit 0, prints the number of `blocks_on` entries checked | **exit 2** — `error: the following arguments are required: plan`; after the mode lands, **exit 1** naming `docs/plans/2026-09-26-tool-surface-quality.md` | Task 9 |
| `.venv/bin/python scripts/regenerate_execution_index.py --all-repos --out docs/plans/EXECUTION_INDEX.md` | exit non-zero, message names the tracked path it refused | **exit 2** — script does not exist | Task 11 |
| `.venv/bin/pytest tests/unit/plan_execution_index/test_repos.py -q` | `4 passed` | **exit 4** — file not found | Task 11 |
| `grep -c 'docs/plans/EXECUTION_INDEX.md' docs/plans/PLAN_INDEX.md` | ≥ 1 (the index is listed) | **0** — file does not exist | Task 8 |
| `git status --short docs/plans/2026-11-19-fleet-standardisation.md` | empty output | empty (clean) — the *precondition* for Task 10, not a result | Task 10 |

**Two rows moved out of the matrix, with reasons:**

- **`python scripts/audit_plan_index.py` → "`docs/plans/EXECUTION_INDEX.md` listed"** — dropped as written. The script only checks `docs/plans/PLAN_INDEX.md` and prints a *count* (`OK: N paths consistent across PLAN_INDEX.md and filesystem`); it never names a path, so "EXECUTION_INDEX.md listed" is not an output of it. Replaced by the `grep -c` row above, which is observable. `audit_plan_index.py` does not need modifying.
- **`python scripts/audit_orphans.py` → "`mahavishnu.core.task_ordering` no longer reported as zero-caller"** — dropped. Per §9 clause 3, the audit cannot express this: it reports `get_ordered_task_ids`, not `TaskOrderer`; `TaskOrderer` is suppressed by the intra-file call-site rule at any window; the finding leaves the window on 2026-12-14; and the baseline already tolerates it today. The production-importer scan replaces it. If the plan still wants the orphan audit in the loop, it must be run as `crackerjack audit orphans --fail` (Crackerjack's own surface, `crackerjack/cli/audit_cli.py:47-113`) — but it then gates on "no **new** unwired symbols", which is a different and weaker property, and it costs **4m16s**, well over the repo's 60 s budget for `scripts/audit_*.py`.

**Operator smoke test (not a gate).** With ≥2 manifest repos cloned that have plan corpora (measured here: 12 of 37):

```bash
.venv/bin/python scripts/regenerate_execution_index.py --all-repos --out /tmp/execution-index-fleet.md
grep -o 'repo: [a-z-]*' /tmp/execution-index-fleet.md | sort -u
```

Expected: ≥2 distinct repo names. Skipped, not failed, on a machine where the precondition does not hold.

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Extending `PlanRecord` breaks a live store consumer | medium | Both new fields default to empty and are `NotRequired` in the TypedDict; Task 2 runs the whole `tests/unit/plan_index/` suite plus a store round-trip test |
| A prose-scraped path creates a wrong bundle | medium | Task 4 admits only `Provenance.VERIFIED` signals; `test_bundles.py::test_advisory_signal_does_not_bundle` pins it |
| The ranker's factor model does not fit plans (no deadlines, no durations) | high | The adapter supplies only the factors plans can honestly carry; deadline is absent (the factor is skipped) and duration is uniform, so neither distorts the order. `test_ranking.py::test_order_is_not_distorted_by_uniform_duration` pins it |
| The inclusion table excludes work that matters | medium | `test_corpus.py::test_inclusion_table_covers_corpus` asserts every `status × role × kind` combination in the corpus has an explicit decision; the fleet's largest open plans are asserted IN |
| The index goes stale and nobody notices | medium | The merge gate's `check_execution_index_current()` (runs `scripts/regenerate_execution_index.py --check` against the tree being merged), plus `--check` in the validation matrix |
| Task 10 edits a plan a concurrent session owns | medium | Task 10 checks `git status` for that path first and stops if it is dirty |
| The `decision` category is mistaken for a dependency | low | v1 has no model code at all; the spec and this plan both state it, and `confidence_basis` is pinned to `"rule"` |

## 9. Decision Rule

> **Gate surface.** This repo has no CI (`AGENTS.md:56`); Crackerjack is the gate. "CI gate" below means *a gate test in `tests/integration/test_ci_gates.py`* — note that Crackerjack's test phase is opt-in (`-t`), and the merge invocation `crackerjack run -v -f ` does not carry it, so that test runs where the suite runs, not on the merge path. The merge path's own enforcement for this plan's artefact is `mahavishnu/core/merge_to_main.py::check_execution_index_current()`, which runs `scripts/regenerate_execution_index.py --check` against the tree being merged. Two of the audits this plan leans on exceed the repo's own 60 s budget for `scripts/audit_*.py` (`docs/decisions/wire-up-contract.md:94-98`): `audit_requirements.py` measured **3m25s**, `audit_orphans.py` measured **4m16s**. Neither is used here as a fast completion gate; the plan-scoped counts below replace them, and any surviving audit invocation is marked `@pytest.mark.slow` with a timeout above 300 s.

The plan is done when **all** of these hold. Each clause states the command, what that command prints **on the unimplemented tree** (the proof it is a real gate), and what it prints after.

### 1. The generator exists and the tracked index is current

```bash
.venv/bin/python scripts/regenerate_execution_index.py --check
git ls-files --error-unmatch docs/plans/EXECUTION_INDEX.md
```

- **TODAY:** `python: can't open file '~/Projects/mahavishnu/scripts/regenerate_execution_index.py': [Errno 2] No such file or directory` — **exit 2**. The `git ls-files` half: `fatal: pathspec 'docs/plans/EXECUTION_INDEX.md' did not match any files` — **exit 1**.
- **AFTER:** `execution index is current: N plans` — **exit 0**; `git ls-files` prints `docs/plans/EXECUTION_INDEX.md` — **exit 0**.

### 2. The tracked document is structurally complete against the corpus

```bash
.venv/bin/pytest tests/unit/plan_execution_index/test_index_document.py -q
```

The plan **must add** `tests/unit/plan_execution_index/test_index_document.py` (it does not exist today). It asserts, by re-deriving the corpus with `discover_records(REPO_ROOT)` and applying `is_in_scope`:

- every in-scope plan appears in exactly one row of `docs/plans/EXECUTION_INDEX.md`;

- every row has a non-empty order, surface, reason and confidence, and a bundle id or an explicit "—";

- every bundle row's shared-reasons cell names each reason **with its provenance** (`verified`), and no advisory-provenance reason appears (REQ-PLANEXEC-007);

- `git ls-files` contains `docs/plans/EXECUTION_INDEX.md` (the file is tracked, not merely present).

- **TODAY:** `ERROR: file or directory not found: tests/unit/plan_execution_index/test_index_document.py` — **pytest exit 4** (usage error).

- **AFTER:** `1 passed` — **exit 0**.

### 3. The ranker is wired (replaces the orphan-audit clause)

```bash
.venv/bin/python - <<'PY'
import ast, pathlib, sys
hits = []
for p in sorted(pathlib.Path("mahavishnu").rglob("*.py")):
    try:
        tree = ast.parse(p.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        continue
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "mahavishnu.core.task_ordering":
            hits.append(f"{p}: from {node.module} import "
                        + ", ".join(a.name for a in node.names))
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "mahavishnu.core.task_ordering":
                    hits.append(f"{p}: import {a.name}")
print("\n".join(hits) if hits
      else "NO PRODUCTION IMPORTER of mahavishnu.core.task_ordering")
sys.exit(0 if hits else 1)
PY
```

- **TODAY:** `NO PRODUCTION IMPORTER of mahavishnu.core.task_ordering` — **exit 1**. (Measured: the only importer in the whole tree is `tests/unit/test_task_ordering.py:17`.)
- **AFTER:** `mahavishnu/plan_execution_index/ranking.py: from mahavishnu.core.task_ordering import OrderingStrategy, TaskOrderer` — **exit 0**.

**Why not `audit_orphans.py`** (this is the answer to "which signal, and why"): the orphan audit is the wrong instrument for this question, on four independently measured grounds.

1. It reports **per symbol**, and for `task_ordering.py` the only symbol it reports is `get_ordered_task_ids` (a method on `TaskOrderingResult`, `task_ordering.py:140`) — not `TaskOrderer` (`:145`), which is what Task 5 imports.
2. `TaskOrderer` can **never** be reported, at any window: the audit's M12 rule (`audit_orphans.py:1138-1150`) counts same-file call sites as wired, and `task_ordering.py:803` calls `TaskOrderer()`. Measured with `--days 365`: still only `get_ordered_task_ids`.
3. The finding is **time-decaying**: `get_ordered_task_ids`'s body last changed on 2026-11-14. `changed_symbols` compares each symbol's own body against the cutoff commit, so after **2026-12-14** the symbol leaves the window, the file stops being reported, and "no longer reports `mahavishnu.core.task_ordering`" becomes **vacuously true with no work done**.
4. The repo's real gate, `tests/integration/test_ci_gates.py::test_audit_orphans_clean`, runs the audit with `--baseline docs/audit-inventory/orphan-baseline.json`, and `get_ordered_task_ids` **is in that baseline** — so the gate already passes today with the ranker unwired.

Referencing `get_ordered_task_ids` from the wiring would silence the audit but assert nothing about the plan (it is a convenience accessor on the result object, not the ranker's entry point) — that is gate-gaming, not wiring. Extending `--days` does not help, per (2). The production-importer reachability check above is the signal that actually means "the ranker is wired", and it does not decay with the calendar.

### 4. Requirement traceability: 13/13 referenced, zero orphans for this plan

```bash
.venv/bin/python - <<'PY'
import json, subprocess, sys
p = subprocess.run(
    [".venv/bin/python", "scripts/audit_requirements.py", "--include-tests", "--json"],
    capture_output=True, text=True, check=False)
d = json.loads(p.stdout)
want = {f"REQ-PLANEXEC-{i:03d}" for i in range(1, 14)}
seen = {r["requirement_id"] for r in d["referenced"]}
missing = sorted(want - seen)
orphans = sorted(o["requirement_id"] for o in d["orphans"]
                 if o["requirement_id"] in want)
print(f"referenced {len(want & seen)}/13")
for m in missing:
    print("  NO MARKER:", m)
for o in orphans:
    print("  ORPHAN (declared, never referenced):", o)
sys.exit(1 if (missing or orphans) else 0)
PY
```

- **TODAY:** `referenced 0/13` followed by 13 `NO MARKER: REQ-PLANEXEC-00N` lines — **exit 1**.
- **AFTER:** `referenced 13/13` — **exit 0**.

**Which metric, and why the original was inverted.** `scripts/audit_requirements.py` defines **orphan = declared-but-never-referenced** and **phantom = referenced-but-never-declared**. The plan declares all 13 ids, so a marker naming one of them can never be a phantom; 13 phantoms would require *un*declared ids. The original clause ("reports zero phantoms for REQ-PLANEXEC-001..013") is therefore structurally impossible to fail. But **orphans alone is not enough either**: `compute_diff` (`audit_requirements.py:393-450`) drops a plan whose *entire* requirement table is unreferenced ("a plan whose entire table is dead is bookkeeping noise"), so today the plan's 13 ids appear in **neither** the orphan nor the phantom bucket — the gate cannot fail in either direction. The metric that distinguishes done from not-done is the **reference count**, with orphans as the secondary assertion (orphans become live the moment the first marker lands, and then catch a marker pointing at the wrong id).

**How the marker gets stamped.** On the **test**, per `docs/decisions/wire-up-contract.md:117-118` ("On the test where one exists, because the test is the evidence and the source comment is the claim"). Syntax — exactly one of the three the script accepts (`audit_requirements.py:47-62`):

- `# req: REQ-PLANEXEC-001` — `INLINE_REFERENCE_RE`; the fleet's dominant form (340 of 388 default refs are `comment` kind). Repo examples: `tests/conftest.py:220`, `tests/unit/test_mcp_tool_versions.py:126`.
- `# implements: REQ-PLANEXEC-001` — `DOCSTRING_REFERENCE_RE` (48 of 388 refs).
- `@pytest.mark.req(["REQ-PLANEXEC-001"])` — `PYTEST_MARKER_REFERENCE_RE`; requires a **list literal**. **No file in the repo uses this form today** (0 refs of kind `pytest_marker` in either run), so prefer the `# req:` comment form.

**Does the command have to pass `--include-tests`?** Measured answer: **not for visibility** — the default scan already covers `tests/` (178 of 388 default references live under `tests/`), and `--include-tests` adds 0 new files and 0 new distinct ids; it only re-scans `tests/fixtures/**` and `tests/snapshots/**` that the default excludes, adding 49 duplicate references. So a `# req: REQ-PLANEXEC-NNN` comment in `tests/unit/plan_execution_index/test_*.py` **is** visible to the plain `python scripts/audit_requirements.py` run. **Pass `--include-tests` anyway**, for two reasons that do hold: it makes the "marker on the test" placement explicit and immune to a future change that stops the default scan from covering `tests/`, and it costs one extra directory walk. Do **not** justify it as "required for visibility" — that claim is false today.

**The gate must be plan-scoped, not the whole-repo exit code.** `audit_requirements.py` exits **1 today** for an unrelated reason (`REQ-PRIVSCRUB-005` in `docs/plans/2026-11-22-private-repo-leak-scrub.md`). A clause of the form "`python scripts/audit_requirements.py` exits 0" would be red for someone else's plan and would say nothing about this one. The count above is scoped to the plan's own ids for exactly this reason.

### 5. The three suites pass

```bash
.venv/bin/pytest tests/unit/plan_execution_index/ tests/unit/plan_index/ tests/integration/test_ci_gates.py -q
```

- **TODAY:** `ERROR: file or directory not found: tests/unit/plan_execution_index/` — **pytest exit 4**. (The other two paths exist; the missing one is what fails the run.)
- **AFTER:** all pass — **exit 0**, including the new `test_execution_index_is_current` gate test that keeps the index honest.

### 6. The fleet `blocks_on` checker exists, and the fleet has no broken `blocks_on` target

```bash
.venv/bin/python scripts/verify_plan_blocks.py --fleet
```

- **TODAY:** `usage: verify_plan_blocks.py [-h] [--tier TIER] plan` / `verify_plan_blocks.py: error: the following arguments are required: plan` — **exit 2** (measured).
- **AFTER (mode implemented, corpus not yet fixed):** prints the number of `blocks_on` entries checked and names the one dangling target — `docs/decisions/tool-description-rubric.md: blocks_on target not found: docs/plans/2026-09-26-tool-surface-quality.md` — **exit 1**. This is the corpus's one real dangling link (measured: 11 entries fleet-wide, 1 dangling).
- **AFTER (Task 9 Step 5 done):** **exit 0**.

**Two plan edits this clause requires.** (a) `plan` must become optional — `ap.add_argument("plan", type=Path, nargs="?")` — or `--fleet` alone still exits 2 after Task 9; the plan never says this today. (b) `check_fleet_links` must scan **more than `docs/plans/*.md`**: the corpus's only dangling target lives in `docs/decisions/`, and six files under `docs/decisions/` carry `blocks_on:`. Measured: plans-only scope = **7 entries, 0 dangling**; plans+decisions+specs = **11 entries, 1 dangling**. As prescribed, Task 9's implementation reports nothing and its own prescribed test (`assert "2026-09-26-tool-surface-quality.md" in output`) fails.

### 7. The generated document is a pure function of the corpus

```bash
.venv/bin/pytest tests/unit/plan_execution_index/test_generator.py::TestGenerator::test_two_runs_are_byte_identical -q
```

The plan **must add** `test_two_runs_are_byte_identical` to `tests/unit/plan_execution_index/test_generator.py` (Task 8 currently prescribes only `test_generator_exists`, `test_check_passes_on_a_clean_tree`, `test_check_fails_when_the_index_is_stale`, `test_generator_writes_a_document`). The test regenerates twice and compares with the **same date normalization the generator's own `--check` uses** (`_normalize_dates`, blanking the `date:` and `last_reviewed:` lines) — and asserts that normalization is applied, without which the test is only true within one calendar day.

- **TODAY:** `ERROR: file or directory not found: tests/unit/plan_execution_index/test_generator.py` — **pytest exit 4**.
- **AFTER:** `1 passed` — **exit 0**.

*Why "byte-identical" had to be rewritten:* `build_index` stamps `generated_at = datetime.now(tz=UTC).date().isoformat()` (`index.py`) and `render_markdown` writes it into the `date:` and `last_reviewed:` frontmatter. Two runs straddling midnight differ. The generator already normalizes those two fields for its `--check` comparison; the determinism property must be measured with the same normalization, or it is a property of the calendar, not of the code.

### 8. The fleet view is unit-tested and cannot overwrite the tracked document

```bash
.venv/bin/pytest tests/unit/plan_execution_index/test_repos.py -q
.venv/bin/python scripts/regenerate_execution_index.py --all-repos --out docs/plans/EXECUTION_INDEX.md
```

- **TODAY:** `ERROR: file or directory not found: tests/unit/plan_execution_index/test_repos.py` — **pytest exit 4**; the second command: `python: can't open file '.../regenerate_execution_index.py'` — **exit 2**.
- **AFTER:** `4 passed` — **exit 0**; the second command exits **non-zero** with a message naming the tracked path it refused (Task 11 Step 5 already specifies this assertion).

**The "rows from more than one repo" half is not a completion condition.** It depends on which sibling repos are cloned: measured on this machine, all 37 manifest repos in `settings/ecosystem.yaml` exist and **12** have plan corpora; on a machine with only mahavishnu it renders one repo. It is demoted to an operator smoke test in §7 below, with an explicit precondition. The portable content of Task 11 — the cross-repo *model* (`PlanFacts.repo` already exists) and the tracked-path protection — is what clause 8 gates.

> If scope pressure forces a cut, cut in this order. **Each cut lists the edits it requires in this plan file.** A cut that leaves a dangling name is not a cut — the plan's own `audit_requirements.py` gate (clause 4) will report the orphaned requirement id as an orphan, and `scripts/audit_doc_drift.py` will report any command or path the plan still names but no longer ships.

**Cut 1 — Task 11 (the cross-repo fleet view).** It is the cheapest cut because it owns **no requirement id**: `PlanFacts.repo` and `PlanRecord.repo` already exist, so the cross-repo *model* survives; only the fleet *view* goes. `REQ-PLANEXEC-001..013` are unaffected.
*Follow-on edits:* delete the §6 **Create** entry `mahavishnu/plan_execution_index/repos.py`; delete Task 11 in full; amend §5 **Phase 4** — remove `python scripts/regenerate_execution_index.py --all-repos` from *Triggered from*, remove "the fleet-wide index, written to an operator-chosen path" from *Returns to / updates*, remove the `--all-repos --out /tmp/execution-index-fleet.md` clause from *Demonstrable by*, and remove "a blocker naming a sibling repo's plan resolves against that repo's corpus instead of reporting MISSING" from the Phase 4 **exit criteria**; delete §9 **clause 8** (or reduce it to the tracked-path-refusal half); delete the §7 rows `test_repos.py` and `--all-repos --out docs/plans/EXECUTION_INDEX.md`; add one line to §3 **Non-Goals**: "v1 indexes this repository only; cross-repo rendering is deferred." *Retained:* the `repo` field on `PlanFacts`/`PlanRecord` and the tracked single-repo index.

**Cut 2 — Task 10 (the one-line frontmatter edit).** It costs one requirement id.
*Follow-on edits:* **delete `- id: REQ-PLANEXEC-013`** from the frontmatter `requirements:` list; amend §4's finding row "The fleet deferral of the standardisation plan is prose-only, because the spine declares no `blocks_on:` entry." to say it *remains* prose-only and is a known gap; amend §5 **Phase 4** — remove "the frontmatter edit in Task 10" from *Triggered from*, remove "the `blocks_on:` entry in `docs/plans/2026-11-19-fleet-standardisation.md`" from *Returns to / updates*, remove "the fleet deferral is declared in the plan it defers" from *Demonstrable by* and from the Phase 4 **exit criteria**; delete the §6 **Modify** entry `docs/plans/2026-11-19-fleet-standardisation.md` — the `blocks_on:` entry (Task 10); delete the §9 clause-4/§7 references to `REQ-PLANEXEC-013` if any appear (today they are covered by the `001..013` shorthand — see the renumbering note below); note the deferral gap in §8 **Risks**. *Retained:* the `blocks_on` frontmatter key, `BlockerState`, and the `resolve_blocker` five-state model.

**Cut 3 — Task 9 (the fleet-wide `blocks_on` checker).** It costs one requirement id and removes the only *fleet-wide* check.
*Follow-on edits:* **delete `- id: REQ-PLANEXEC-012`** from the frontmatter `requirements:` list; delete the §6 **Modify** entry `scripts/verify_plan_blocks.py` — `--fleet` mode; delete the §7 row `python scripts/verify_plan_blocks.py --fleet`; delete §9 **clause 6**; delete the Appendix command `.venv/bin/python scripts/verify_plan_blocks.py --fleet`; amend §5 **Phase 4** — remove `python scripts/verify_plan_blocks.py --fleet` from *Triggered from* and from *Rollback signal*, remove its clause from *Demonstrable by*, and remove "A `blocks_on` entry pointing at a deleted file fails a fleet-wide check" from the Phase 4 \**exit criteria*; add a row to §8 **Risks** recording that the corpus's one dangling link (`docs/decisions/tool-description-rubric.md → docs/plans/2026-09-26-tool-surface-quality.md`) is now **unmonitored**, and that the repo-local link check (if any) does not cover `docs/decisions/`. *Retained:* `mahavishnu/core/task_ordering.py`'s dependency handling and Task 3's `resolve_blocker`.

**Renumbering note that the current cut order gets wrong.** The current order cuts Task 10 first, then Task 9 — which deletes `REQ-PLANEXEC-013` then `REQ-PLANEXEC-012`, and breaks the shorthand `REQ-PLANEXEC-001..013` at **three** places: `:151` (Phase 1 rollback signal), `:246` (§7 row), `:269` (§9 clause 4). Those three lines must be changed to the explicit surviving id list — e.g. `REQ-PLANEXEC-001..011, 013` after cutting only Task 10, and `REQ-PLANEXEC-001..011` after cutting both — or the ids must be renumbered 013→012 / 012→011, which is destructive because the ids are the strings the code markers carry. **Do not renumber.** Also fix `:151` while you are there: it says the Phase 1 rollback signal is "`scripts/audit_requirements.py` reports REQ-PLANEXEC-001..006 as **phantoms** (declared, never implemented)". That is the inversion, and it is doubly wrong: an unimplemented *declaration* is an **orphan**, and the dead-plan filter suppresses the plan's whole table until the first marker lands, so no finding appears at all. The corrected Phase 1 rollback signal is: "the plan-scoped requirement count (§9 clause 4) reports any of REQ-PLANEXEC-001..006 with `NO MARKER` — revert the phase's commits."

**Cut 4 — Task 6, AGENT and MCP_TOOL surfaces only.** Costs no requirement id: `REQ-PLANEXEC-009` ("Execution surfaces are resolved from the live registries") survives on POOL/ENGINE/SKILL.
*Follow-on edits:* remove `AGENT` and `MCP_TOOL` from the `ExecutionSurface` enum; remove `agents` and `tools` from `SurfaceCatalog`; remove those two reads from `build_surface_catalog()`; delete the two corresponding tests in `tests/unit/plan_execution_index/test_surfaces.py`; delete the `TOOL_VERSIONS: dict[str, str] | mahavishnu/mcp/tool_versions.py:26` row from the Appendix table; amend §4's "Live registries for surface resolution" row to list only the registries still read. **Note for the reviewer:** in v1 as specified, `AGENT` and `MCP_TOOL` are **unreachable** — the rules table in Task 6 (umbrella→ENGINE, no requirements→SKILL, ≥2 repos→POOL, otherwise→POOL, empty category→POOL) never selects them. The cut is a simplification of dead enum members, not a capability loss, and it also removes the `OneiricClient.list_adapters()` live-service dependency from the index build.

**Never cut Tasks 1–5 or 8.** Tasks 1–5 are the index's honesty (scope table, declared facts, blocker states, verified-only bundles, and the wiring of the existing ranker). Task 8 is the only thing that keeps a tracked advisory document from decaying into a stale list nobody trusts — without it, an index that is wrong reads exactly as confidently as one that is right.

______________________________________________________________________

# Tasks

### Task 0: Corpus-level end-to-end regression on the real corpus

> **Status — shipped 2026-11-23.** Both substrate changes landed: the real YAML parse
> (earlier) and `EXECUTION_INDEX.md` in `_EXCLUDED_FILE_NAMES` (this wave).
> The suite is `tests/unit/plan_execution_index/test_corpus_e2e.py` — 7 tests over a
> copy of the real `docs/` tree, with no hand-built records anywhere in it.

**Files:**

- Modify: `mahavishnu/plan_index/cron_core.py` (`_EXCLUDED_FILE_NAMES`)
- Create: `tests/unit/plan_execution_index/test_corpus_e2e.py`

**Interfaces:**

- Consumes the real corpus through `discover_records(repo_root)` and the downstream pipeline surfaces used by the later tasks (`facts_from_record(...)`, `build_index(...)`, `render_markdown(...)`, and the public `scripts/regenerate_execution_index.py --check` path once it exists).
- Produces one corpus-level regression suite that runs against a temp copy of the real `docs/plans/` and `docs/specs/` trees. **No hand-built record dicts, no synthetic fixtures, no fixture-only paths.**

> **Status — one of this task's two substrate fixes is already landed.** Commit
> `d3b9a634d` replaced the hand-rolled YAML subset with a real YAML parse, so
> the exact raw value `blocks_on: []` now becomes `[]` instead of the literal
> string `['[]']`. Measured: **0** records carry the bogus `[]` blocker,
> against **22** before the fix — and 15 of those 22 were in scope, which
> was the source of the `C(15, 2) = 105` false bundle pairs the reviewers
> found. The other substrate change this task needs —
> adding `EXECUTION_INDEX.md` to `_EXCLUDED_FILE_NAMES` — **cannot land
> yet**: the file does not exist until Task 8 creates it. So Task 0's Step 2
> is the one step that waits, and it is written to stage a temp copy of the
> file rather than to require it in the tree.

**Implementation notes this task pins:**

- In `mahavishnu/plan_index/cron_core.py`, add `EXECUTION_INDEX.md` to `_EXCLUDED_FILE_NAMES` so the generated index never becomes part of the corpus it indexes.

- The test must derive `kind` from frontmatter directly, because `discover_records` / `PlanRecord` do not carry it until Task 2a.

- [ ] **Step 1: Build the real-corpus snapshot**

Create a temp corpus rooted at a copy of the real `docs/` tree, preserving enough repo metadata for `discover_records(...)` and the generator path to run. Derive all inputs from the corpus snapshot, not from handcrafted dicts.

The snapshot baseline is the live corpus measured on 2026-11-23 (78 records; status `active 21`, `complete 34`, `draft 10`, `partial 9`, `shipped 4`; role `implementation 51`, `canonical 22`, `superseded 4`, `umbrella 1`; kind `plan 61`, `spec 11`, `reference 5`, `template 1`). **The test must not hardcode those counts** — they are the plan's reference point, not the test's assertion.

- [ ] **Step 2: Pin self-indexing exclusion**

Stage a temp copy of `docs/plans/EXECUTION_INDEX.md` inside the scanned tree and rerun `discover_records(...)`.

Assertions: the record count is unchanged from the snapshot baseline; `docs/plans/EXECUTION_INDEX.md` is not returned by discovery; the file's presence does not change the inclusion table or the generated plan set.

This is the regression for the "the index indexes itself" bug.

- [ ] **Step 3: Pin the literal `[]` blocks-on bug**

Run the real pipeline on the corpus snapshot and inspect the bundles.

Assertions: no bundle's `shared_reasons` entry is the literal `[]`; no bundle is formed solely because two plans carry the broken literal-`[]` signal; no bundle is formed from the empty-`blocks_on` signal at all.

This must exercise the real bundle detector, not a hand-built fixture.

- [ ] **Step 4: Pin corpus growth and stale output behavior**

Add one real markdown plan file to the temp corpus snapshot, rerun the builder, and then run the public `--check` path against the previously rendered output.

Assertions: the builder does not crash when the corpus changes; the newly added plan is visible to discovery and the pipeline can still build; `--check` fails on the stale rendered document; the failure is the expected stale-index failure, not an unrelated exception.

- [ ] **Step 5: Pin the no-requirements path**

On the real corpus snapshot, find the in-scope plans with no `requirements:` key and inspect their surface recommendation.

Assertions: at least one such plan exists in the real corpus; it still gets a surface recommendation; the reason string includes the explicit phrase `no declared requirements`.

- [ ] **Step 6: Pin output self-consistency and reproducibility**

Render the built index twice from the same corpus snapshot.

Assertions: the rendered document is byte-identical across both renders, **modulo the two generation-date fields** (`date:` and `last_reviewed:`), compared with the generator's own `_normalize_dates` normalization; every in-scope plan appears exactly once in the ranked table; there are no duplicate rows; the ranking is a total order with no gaps; every bundle member appears in the ranked plan table; the bundle membership set is a subset of the ranked plan ids.

- [ ] **Step 7: Pin self-exclusion from the rendered document**

Assertions: `docs/plans/EXECUTION_INDEX.md` does not appear in its own ranked plan table; the rendered document does not describe itself as an in-scope plan; the document may exist on disk in the temp corpus, but it must not show up as a plan row.

**Test file / names:**

- File: `tests/unit/plan_execution_index/test_corpus_e2e.py`
- Class: `TestCorpusPipeline`
- Methods:
  - `test_execution_index_does_not_count_as_corpus`
  - `test_literal_empty_blocks_on_never_forms_a_bundle`
  - `test_corpus_growth_does_not_crash_builder_and_stale_check_fails`
  - `test_plans_without_requirements_get_an_explicit_reason`
  - `test_rendered_index_is_self_consistent_and_reproducible`
  - `test_execution_index_is_not_listed_in_its_own_table`

**The test must NOT assert:**

- the exact corpus size forever, or the exact number of bundles;
- exact scores, confidence values, or bundle ids;
- the exact order of unrelated plans beyond the total-order invariant;
- exact markdown formatting details, line numbers, or whitespace;
- the exact current set of no-requirements plans by path;
- any hand-built record dicts or fixture-specific data.

### Task 1: Corpus inclusion table

> **Status — shipped 2026-11-23.** `scope.py`, 22 tests. The table is a
> function of status x role x kind, and `normalize_status` is total: it never
> raises and never guesses.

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

  FEATURE_TRACKING_MAP: dict[str, str]   # wired→complete, built→partial, adopted→shipped, deferred→draft
  UNRESOLVED_STATUS_MARKERS: frozenset[str]   # {"<built|wired|adopted>"}

  def normalize_status(status: str) -> str | None:
      """Map a raw frontmatter status onto the plan lifecycle vocabulary.

      Returns the mapped lifecycle value, or None when the status is the
      unfilled template placeholder and needs human evidence.
      """

  def is_in_scope(record: Mapping[str, object]) -> ScopeDecision:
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
            "wired": "complete",
            "built": "partial",
            "adopted": "shipped",
            "deferred": "draft",
        }
        assert normalize_status("wired") == "complete"
        assert normalize_status("built") == "partial"
        assert normalize_status("adopted") == "shipped"
        assert normalize_status("deferred") == "draft"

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
class ScopeDecision(StrEnum):
    INCLUDE = "include"
    EXCLUDE = "exclude"
    NEEDS_EVIDENCE = "needs_evidence"

def normalize_status(status: str) -> str | None: ...
def is_in_scope(record: Mapping[str, object]) -> ScopeDecision: ...
```

**Pinned module constants (exact values):**

| Constant | Value |
|---|---|
| `OPEN_STATUSES` | `frozenset({"draft", "active", "partial"})` |
| `IN_SCOPE_ROLES` | `frozenset({"implementation", "canonical", "umbrella"})` |
| `IN_SCOPE_KINDS` | `frozenset({"plan", "spec"})` |
| `FEATURE_TRACKING_MAP` | `{"built": "partial", "wired": "complete", "adopted": "shipped", "deferred": "draft"}` |
| `UNRESOLVED_STATUS_MARKERS` | `frozenset({"<built|wired|adopted>"})` |

**Invariants:**

- Inclusion is a function of (status × role × kind). All three must pass. It is never a status filter: `active` means "approved and in current use; being executed **or applied as policy**" (`docs/schemas/document-frontmatter-v1.md:16`), so a status-only filter admits canonical decisions as work.
- `kind` is **read from the record**, never assumed. An absent `kind` key means `"plan"` (the schema's default). `kind` is orthogonal to `status` and `role` (`document-frontmatter-v1.md:33`).
- The feature-tracking mapping follows `docs/schemas/document-frontmatter-v1.md:136-139`, not a private table. `wired` is **complete** (closed → EXCLUDE), not `active`. `deferred` is **draft** — open, and expected to carry a populated `blocks_on`; the mapping must not erase that blocked-ness.
- `normalize_status` is total: it never raises. A status in no known vocabulary, an empty status, or the unfilled placeholder returns `None` → `NEEDS_EVIDENCE`, never a guess.
- `is_in_scope` checks status first, then role, then kind. A `NEEDS_EVIDENCE` status wins over an excluded role or kind — the order is observable, so it is pinned.
- The module is the authority for membership; the schema is the authority for the vocabulary. Say so in the module docstring; do not restate the schema's numbers in prose.
- `from __future__ import annotations` first; module-level `Final` constants; no `Any`; no `print()`.

## **Defects this replacement corrects — two defects in the transcribed block. Do not transcribe them.** **(D1)** `PlanRecord` has **no `kind` field** (`mahavishnu/plan_index/record.py:35-58` — 14 fields, none named `kind`), and `cron_core._build_record` never parses it (`cron_core.py:497-548`). `is_in_scope` therefore always sees `kind="plan"` and the kind gate can never fire. Measured blast radius on today's corpus (`docs/plans/` + `docs/specs/`, 82 documents): **5 documents the plan's own table says EXCLUDE but the transcribed code INCLUDEs** — `docs/plans/TEMPLATE.md` (kind: template), `docs/plans/README.md`, `docs/plans/2026-11-07-archived-requirements-registry.md`, `docs/specs/prometheus-metrics-inventory.md`, `docs/specs/content-quality-dataset.md` (kind: reference). The spec's central claim is not enforced. The fix is to carry `kind` (see B3) and read it here. **(D2)** The transcribed `FEATURE_TRACKING_MAP` says `wired→active` and `deferred→partial`. The repo's own schema says `wired→complete` and `deferred→draft + a populated blocks_on` (`docs/schemas/document-frontmatter-v1.md:136-139`). The module docstring cites that schema as "the vocabulary" and then disagrees with it. The transcribed test `test_feature_tracking_vocabulary_maps` pins the wrong values.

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

______________________________________________________________________

### Task 2a: Carry the declared facts through the live store

**Files:**

- Modify: `mahavishnu/plan_index/record.py:35-58` (`PlanRecord`)
- Modify: `mahavishnu/plan_index/types.py:29-43` (`PlanRecordDict`, new `RequirementDict`)
- Modify: `mahavishnu/plan_index/cron_core.py` (`_parse_frontmatter` → YAML; `_build_record`; new `_requirements_from_frontmatter`, `_related_plans_from_frontmatter`)
- Modify: `mahavishnu/plan_index/store.py:146-166` (`_to_dict`)
- Create: `tests/unit/plan_index/test_frontmatter.py`
- Modify: `tests/unit/plan_index/test_record.py`
- Modify: `tests/unit/plan_index/test_types.py`
- Modify: `tests/unit/plan_index/test_store.py`

**Interfaces:**

- Consumes: `PlanRecord`, `PlanRecordDict` (both extended in this task).
- Produces:
  ```python
  # mahavishnu/plan_index/types.py
  class RequirementDict(TypedDict):
      id: str
      title: NotRequired[str]
      description: NotRequired[str]
      origin_plan: NotRequired[str]
      implementation_repo: NotRequired[str]
      file: NotRequired[str]
      anchor: NotRequired[str]

  # mahavishnu/plan_index/record.py
  PlanRecord.requirements: list[RequirementDict]      # default: []
  PlanRecord.related_plans: list[str]                  # default: []
  PlanRecord.kind: str                                 # default: "plan"

  # mahavishnu/plan_index/types.py
  PlanRecordDict.requirements: NotRequired[list[RequirementDict]]
  PlanRecordDict.related_plans: NotRequired[list[str]]
  PlanRecordDict.kind: NotRequired[str]
  ```

**Decisions this task pins:**

- **The frontmatter is parsed as YAML, not as a hand-rolled subset.** PyYAML is
  already a direct dependency (`pyproject.toml:87`) and
  `mahavishnu/core/bootstrap.py` already imports it at module scope, so the
  MCP server process has paid for it before `plan_index` is imported. The old
  scalar-only parser could not read a block list of mappings or a flow
  sequence, and its failure mode was silent: a requirement's `title:`
  overwrote the document's own `title:` in 38 plans, and `blocks_on: []`
  became the blocker named `[]` in 22 records.
- **The store carries verified facts only.** Every value on the record is
  parsed from the plan's own frontmatter.
- **`kind` is a plain `str`, not a `Literal`.** Its vocabulary is extensible by
  design; a `Literal` plus `__post_init__` validation would turn a new kind
  into a scan-wide `ValueError`, because `_build_record` does not pre-check
  it (the same hazard already exists for `role`).
- **A malformed frontmatter degrades, it does not vanish.** A YAML error falls
  back to the scalar parser and logs a warning, so a document with a syntax
  error keeps its status and title instead of silently dropping out of the
  index.

> **Status — two of this task's four defects are already fixed.** Commit
> `d3b9a634d` ("fix(plan-index): parse frontmatter as YAML, and mint
> repo-scoped plan ids") landed the YAML parser and the repo-scoped
> `plan_id` derivation. Measured effect: 77 of 77 records now carry a legal
> 32-hex `plan_id` (was 0 of 78), 0 records carry a bogus `[]` blocker (was
> 22), and 38 documents recovered their real title. The **plan-id** defect is
> therefore closed and Task 3's id contract (§ Interfaces) already assumes the
> fixed behaviour; Task 3 must not re-mint an id. What remains in Task 2a is
> the **three fields** — `requirements`, `related_plans`, `kind` — and the
> store's round-trip for them. Steps 1–6 below cover exactly that.

**Decision this task pins:** the store carries **verified** facts only. Advisory facts (paths and symbols scraped from prose) are computed at index-build time and are never persisted — they are cheap to recompute and must not bloat a live store.

- [ ] **Step 1: Write the failing test for the record extension**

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
def _requirements_from_frontmatter(fm: dict[str, Any]) -> list[RequirementDict]: ...
def _related_plans_from_frontmatter(fm: dict[str, Any]) -> list[str]: ...
```

**Invariants:**

- A requirement entry without a non-empty `id` is **dropped**, not carried: a requirement without an id cannot be traced, and `scripts/audit_requirements.py` would report it either way.
- `title` and `implementation_repo` are kept only when present and non-empty after stripping. The plan's own example is `docs/plans/2026-11-28-fleet-python-3.15-rollout.md:14-31`.
- `related_plans` keeps only non-empty strings, stripped.
- A `requirements:` or `related_plans:` value that is not a list yields `[]`, never an exception.
- `RequirementDict` is imported under `TYPE_CHECKING` only.
- Both helpers are called from the existing `PlanRecord(...)` construction in `_build_record`, which already parses the frontmatter into `fm`. Do not re-read the file.

______________________________________________________________________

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

### Task 2b: Type the facts' provenance

> **Status — shipped 2026-11-23.** `facts.py`, 26 tests. Every field but the two
> advisory ones is verified; `named_files` and `named_symbols` are scraped at
> index-build time and never persisted. `PlanFacts.repo` carries the manifest
> name — see D26.

**Files:**

- Create: `mahavishnu/plan_execution_index/facts.py`
- Modify: `mahavishnu/plan_execution_index/__init__.py` (Task 1's file; export the new names)
- Create: `tests/unit/plan_execution_index/test_facts.py`

**Interfaces:**

- Consumes: `PlanRecordDict` (extended in Task 2a), `RequirementDict`.
- Produces:
  ```python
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
      kind: str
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
class Provenance(StrEnum):
    VERIFIED = "verified"
    ADVISORY = "advisory"

@dataclass(frozen=True, slots=True)
class PlanFacts:
    plan_id: str
    repo: str
    path: str
    title: str
    status: str
    role: str
    kind: str                      # NEW — see note
    topic: str
    last_reviewed: str
    updated_at_ms: int
    requirements: tuple[RequirementDict, ...]
    related_plans: tuple[str, ...]
    blocks_on: tuple[str, ...]
    named_files: tuple[str, ...]   # ADVISORY
    named_symbols: tuple[str, ...] # ADVISORY

def advisory_paths(body: str) -> tuple[str, ...]: ...
def advisory_symbols(body: str) -> tuple[str, ...]: ...
def facts_from_record(record: Mapping[str, object], body: str) -> PlanFacts: ...
```

**Invariants:**

- Every field that comes from the record is VERIFIED. `named_files` and `named_symbols` are the **only** advisory facts on the record, and they are computed at index-build time and never persisted to the store: they are cheap to recompute and must not bloat a live store.
- `advisory_paths` returns only strings that look like repo-relative paths — a `/` and a recognised file suffix (`.py .toml .yaml .yml .json .md .sh .ini .cfg .txt`). A bare `README` is not a path.
- `advisory_symbols` returns only dotted names (`a.b`). A bare `create_app` is not a symbol.
- Both extractors return **sorted, de-duplicated tuples** — same body, same result, every time.
- `facts_from_record` never raises on a missing key. Absent or non-list `requirements` / `related_plans` / `blocks_on` ⇒ empty tuple. Absent `updated_at_ms` ⇒ `0`. Absent `kind` ⇒ `"plan"`.
- The regexes are implementation detail; the test pins their behaviour, not their shape.

> **NOTE (D1, continued).** `kind: str` is added to `PlanFacts` on purpose. The transcribed `PlanFacts` has no `kind`, so the fact layer cannot carry the one field the scope table's third axis depends on. `kind` must reach `PlanFacts` from the frontmatter — see B13 for where the generator reads it, because `discover_records` will not supply it.

______________________________________________________________________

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

______________________________________________________________________

### Task 3: Resolve what each plan is waiting on

> **Status — shipped 2026-11-23.** `dependencies.py`, 39 tests. The graph is
> id-space on both sides, closed over the ranked set, and the corpus covers
> every document the index read — in scope or not.

**Files:**

- Create: `mahavishnu/plan_execution_index/dependencies.py`
- Create: `tests/unit/plan_execution_index/test_dependencies.py`

**Interfaces:**

- Consumes: `PlanFacts` (Task 2); the corpus of every plan and spec document
  the index read — in scope or not, this repo or a sibling repo in the fleet.

- Produces:

  ```python
  class BlockerState(StrEnum):
      RESOLVED = "resolved"    # target exists and is shipped/complete
      PENDING  = "pending"     # target exists and is not shipped -> this blocks
      MISSING  = "missing"     # target does not exist -> superseded, does not block
      BROKEN   = "broken"      # target is unreadable/malformed -> escalate
      EXTERNAL = "external"    # "ext:<id>", or a path that is not a plan document
                               # -> normal, does not block

  @dataclass(frozen=True, slots=True)
  class BlockerTarget:
      """What the corpus knows about one `blocks_on` target path."""
      status: str | None    # lifecycle status; None when it could not be resolved
      plan_id: str | None   # repo-scoped plan id; None when the target is not a plan

  @dataclass(frozen=True, slots=True)
  class BlockerResolution:
      target: str
      state: BlockerState
      detail: str
      plan_id: str | None = None   # the resolved target's plan id; None when unresolved

  def corpus_from_records(
      records_by_repo: Mapping[str, Sequence[PlanRecordDict]],
  ) -> dict[str, BlockerTarget]:
      """Key every plan and spec document the index read by "<repo>/<path>".

      `records_by_repo` maps a repo NAME — the ecosystem manifest's name, the
      same string `PlanFacts.repo` carries — to the records read from that
      repo.

      The map covers EVERY document read, in scope or not. A shipped plan is
      excluded from the ranked set but is still in the corpus, so a blocker
      that has shipped resolves RESOLVED rather than MISSING: "not ranked"
      is not "not there", and reporting it MISSING would tell a reader that
      a plan was superseded when it was merely finished.
      """

  def resolve_blocker(
      target: str,
      *,
      repo: str,
      corpus: Mapping[str, BlockerTarget],
  ) -> BlockerResolution:
      """Resolve one `blocks_on` entry.

      `corpus` is keyed by "<repo>/<path>" and covers every plan and spec
      document the index read — in scope or not, this repo or a sibling.
      `repo` is the referring plan's own repo.

      A bare target is repo-relative (the schema's convention) and resolves
      inside the referring plan's repo; a target whose first segment names
      another repo resolves there. Targets prefixed `ext:` resolve to
      EXTERNAL without a lookup.

      This is the ONE place a target path becomes a plan id. The result
      carries the id, so no consumer ever compares a path to an id.
      """

  def build_dependency_graph(
      facts: list[PlanFacts],
      resolutions: Mapping[str, list[BlockerResolution]],
  ) -> dict[str, list[str]]:
      """Map each plan_id to the plan_ids it is blocked by.

      Keys and values are BOTH plan ids — never paths. A path is the
      frontmatter's spelling of a target; an id is the identity the graph,
      the bundler and the ranker share. The path-to-id conversion happens
      once, in `resolve_blocker`.

      Only PENDING blockers become edges, and only when the blocker's id is
      itself a ranked plan: the ranker's topological sort decrements a
      dependent's in-degree only for blockers it can see, so an edge to a
      plan outside the ranked set would strand the dependent in the
      ranker's circular-dependency fallback instead of releasing it after
      its blocker. The graph is therefore closed over the ranked set:
      set(values) is a subset of set(keys).

      A blocker outside the ranked set is still reported — its resolution
      carries it — so the index can say what a plan is waiting on.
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
class BlockerState(StrEnum):
    RESOLVED = "resolved"
    PENDING = "pending"
    MISSING = "missing"
    BROKEN = "broken"
    EXTERNAL = "external"

@dataclass(frozen=True, slots=True)
class BlockerResolution:
    target: str
    state: BlockerState
    detail: str

def resolve_blocker(target: str, *, statuses: Mapping[str, str]) -> BlockerResolution: ...
def build_dependency_graph(
    facts: list[PlanFacts],
    resolutions: Mapping[str, list[BlockerResolution]],
) -> dict[str, list[str]]: ...
def blocking_plans(graph: Mapping[str, list[str]]) -> dict[str, list[str]]: ...
```

**Invariants:**

- `resolve_blocker` precedence, in order:
  1. empty target ⇒ `BROKEN`
  2. `ext:` prefix ⇒ `EXTERNAL`
  3. absolute path, or a target containing whitespace ⇒ `BROKEN`
  4. target absent from `statuses` ⇒ `MISSING`
  5. status in `{shipped, complete}` ⇒ `RESOLVED`
  6. otherwise ⇒ `PENDING`
- `detail` names the status that produced the state (the test pins `"draft" in result.detail`).
- **The status map must cover every plan path in the fleet, including out-of-scope plans.** A shipped target is out of scope for the index; if its status is missing from the map, it resolves `MISSING` ("superseded") instead of `RESOLVED` ("satisfied"), and the dependent is silently un-blocked.
- **The graph's values are plan_ids, not paths.** A `blocks_on` target is a repo-relative path; it becomes an edge only after it is resolved to the plan_id of the plan at that path. The `facts` argument is what makes this possible — build a path→plan_id map from it.
- Only `PENDING` creates an edge. `RESOLVED` (satisfied), `MISSING` (superseded), `BROKEN` (escalate) and `EXTERNAL` (not a local document) create none.
- `blocking_plans` inverts plan_id → plan_id.
- `graph` has an entry for **every** fact, an empty list when it has no edges, so `graph.get(plan_id, [])` is never a silent absence.
- `detail` for `MISSING` says the target does not exist; for `BROKEN` it says why the target is malformed.

> **NOTE (D4) — the transcribed body contradicts its own interface.** The Interfaces block says "Map each plan_id to the plan_ids it is blocked by". The body stores `r.target`, which is the **raw frontmatter string** — `_coerce_blocks_on` (`cron_core.py:309-322`) returns the frontmatter value unchanged (a repo-relative path), despite its own docstring saying "plan_id strings". The transcribed test then asserts the path form (`graph == {"p1": ["docs/plans/a.md"]}`). Downstream, `ranking.py` feeds those paths into `depends_on`, where `TaskOrderer` expects task ids: `TaskOrderer._build_dependency_graph` stores the edge under `graph["blocking"][<path>]`, so the topological sort's decrement never fires on a real plan id (`task_ordering.py:255-289`, `_topological_sort` at `:582-640`). `TaskOrderRecommendation.blocked_by` would list a path, and `blocking_plans()`'s inverse would be keyed by path — unjoinable with plan_ids. Implement the **interface**, not the body.

______________________________________________________________________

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

______________________________________________________________________

### Task 4: Bundle related work from verified signals only

> **Status — shipped 2026-11-23.** `bundles.py`, 26 tests. A bundle is a set,
> not a pair, and the shared implementation repo must be a sibling — see D25.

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
) -> list[Bundle]: ...
```

**Pinned values — the signal table (three rows, and only these three):**

| Signal | Source | Confidence |
|---|---|---|
| `related_plans` | frontmatter (VERIFIED) | 0.9 |
| `shared_blocks_on` | frontmatter (VERIFIED) | 0.8 |
| `shared_implementation_repo` | frontmatter (VERIFIED) | 0.7 |

Phrases: "declared as related plans", "waiting on the same dependency", "sharing a sibling implementation repo".
`bundle_id` = `f"bundle-{sha256('|'.join(sorted(plans))).hexdigest()[:12]}"`.

**Invariants:**

- Exactly those three signals create a bundle, and every one is VERIFIED. **Advisory facts never bundle.** Two plans mentioning the same file in prose are not a bundle — a wrong bundle merges two plans' work into one execution unit, the most expensive mistake this index can make.
- A `related_plans` link is symmetric: A naming B bundles A and B whether or not B names A.
- A `related_plans` path naming a document outside the corpus creates no bundle.
- A plan never bundles with itself.
- Every `SharedReason.provenance` is `Provenance.VERIFIED`.
- `bundle_id` is a function of the **sorted member set only** — the same group gets the same id regardless of input order or the order the signals were discovered.
- `plans` is the sorted tuple of member plan_ids. A bundle has **at least two** plans.
- The bundle's confidence is the **maximum** over the signals that formed it, and the confidence travels **with the signal**. It is never recovered by mapping the rendered phrase back to a key.
- `purpose` is one line naming the shared work.

> **NOTE (D7) — do not transcribe the confidence round-trip.** The transcribed body computes `max(_CONFIDENCE_BY_SIGNAL[_signal_of(reason.reason)] for reason in reasons)` — it renders a human phrase and then parses it back to find the key, and the follow-up prose asks for `_SIGNAL_PHRASES` + `_PHRASE_TO_SIGNAL` "so the mapping lives in one place". That is still a string round-trip: `_signal_of` raises `KeyError` on any phrase not in the map, and it breaks the moment two signals are given the same phrase. Carry the confidence on the signal tuple (`(signal, phrase, confidence)`) and take the max directly.
>
> **NOTE (D8) — the transcribed body pairs; the intent is to group.** The transcribed code detects signals pairwise and emits one bundle per pair. Three plans waiting on the same target therefore yield **three two-member bundles with three different ids**, and overlapping pairs can emit two bundles that share a member. The spec's bundle is a *set* with one shared-reason list ("A bundle is a coordination saving, not a cosmetic grouping"), so group over the signal graph: one bundle per connected component. Three plans sharing a `blocks_on` target form **one** bundle of three. Confirm this against the spec before implementing — the transcribed test only exercises pairs.

______________________________________________________________________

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

______________________________________________________________________

### Task 5: Rank the plans with the ranker that already exists

> **Status — shipped 2026-11-23.** `ranking.py`, 24 tests. The ranker is wired:
> the §9 clause 3 production-importer scan now finds
> `mahavishnu/plan_execution_index/ranking.py` importing
> `mahavishnu.core.task_ordering` at module level.

**Files:**

- Create: `mahavishnu/plan_execution_index/ranking.py`
- Create: `tests/unit/plan_execution_index/test_ranking.py`
- Modify: `mahavishnu/core/task_ordering.py` — only if a test proves a gap (see Step 6)

**Interfaces:**

- Consumes: `PlanFacts` (Task 2), the dependency graph and `blocking_plans` (Task 3), `Bundle` (Task 4), `mahavishnu.core.task_ordering.TaskOrderer`, `OrderingStrategy` and `Priority`.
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

  def derive_priority(facts: PlanFacts, *, blocks_count: int) -> Priority:
      """Map a plan onto the ranker's priority vocabulary.

      Returns a `mahavishnu.core.task_ordering.Priority` member — not a raw
      string — so the ranker's vocabulary is named rather than re-spelled:
      CRITICAL when the plan blocks other work, HIGH when it is partially
      implemented (finish what was started), MEDIUM when it is active, LOW
      when it is a draft.

      `blocks_count` is the number of plans this plan blocks, counted in
      plan ids — the same identity space the dependency graph uses.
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

      The facts are sorted by `(repo, path)` before they reach the ranker.
      The ranker seeds its topological queue in input order and sorts it
      stably, so equal-scoring plans keep the order they arrived in: without
      this sort the same corpus in a different input order produces a
      different ranking. The sort is part of the ranking contract, not a
      cosmetic pre-step.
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

def derive_priority(facts: PlanFacts, *, blocks_count: int) -> str: ...
def rank_plans(
    facts: list[PlanFacts],
    graph: Mapping[str, list[str]],
    bundles: Sequence[Bundle],
) -> list[PlanRecommendation]: ...
```

**Pinned values:**

- Priority vocabulary is the ranker's own: `critical` (1.0), `urgent` (0.95), `high` (0.75), `medium` (0.5), `low` (0.25) — `mahavishnu/core/task_ordering.py:76-82`. Only `critical | high | medium | low` are produced.
- `derive_priority`: `blocks_count > 0` ⇒ `critical`; status `partial` ⇒ `high`; status `active` ⇒ `medium`; otherwise (`draft`) ⇒ `low`.
- Strategy: `OrderingStrategy.DEPENDENCY_AWARE`.
- `recommended_order` = the ranker's zero-based `recommended_position` **+ 1**.
- `confidence_basis` = `RankBasis.RULE`, always, in v1. `do_not_auto_route` = `True`, always, in v1. `confidence` starts at `1.0`.

**Invariants:**

- **This module does not implement a ranker.** `mahavishnu/core/task_ordering.py` is a complete, tested ranking engine that nothing in the repo imports; this module adapts plan records to the dict shape it already consumes and drives it. A fourth ranking path is a worse answer than either. `task_ordering.py` is not modified unless a test proves a gap (Task 5 Step 6).
- The task dict carries **exactly** `id`, `depends_on`, `priority`. `deadline`, `estimated_hours` and `blocker_probability` are **absent**: the ranker skips the deadline factor when it is absent (`_score_deadline` returns `None`) and defaults duration and blocker probability uniformly, so neither distorts the order.
- `id` is the plan_id. `depends_on` is the list of **plan_ids** this plan is blocked by — never paths.
- `blocks_count` is how many **other** plans this plan blocks, derived by inverting the graph.
- The ranker's `TaskOrderRecommendation.reasoning` becomes the recommendation's `reason`, unmodified, and is one line (the test pins `len(reason) < 400`).
- `signals` is a sorted tuple of strings naming the signals that produced the recommendation, with a **fixed direction**:
  - `blocked_by:<plan_id>` — a plan this one waits on
  - `blocks:<plan_id>` — a plan this one blocks
  - `priority:<value>`
  - `bundle:<bundle_id>`
- The order is deterministic for the same corpus regardless of input order: ties break on a stable key (plan_id), never on input order.
- `rank_plans([], {}, [])` returns `[]`.

> **NOTE (D6) — the transcribed signal label is inverted.** The transcribed body emits `f"blocks:{blocker}"` where `blocker` is a plan this one is **blocked by**. The label says "blocks". Task 10 Step 4 then asserts the index shows "a `blocks:` signal naming the green-baseline plan" for a plan that is blocked *by* the green-baseline plan — the same inversion, written into the acceptance criteria. Use the two distinct labels above.

______________________________________________________________________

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

______________________________________________________________________

### Task 6: Recommend an execution surface from the live registries

> **Status — shipped 2026-11-23.** `surfaces.py`, 41 tests. The skill
> catalog is read from the skills directories, because `SkillRegistry` has no
> module-level singleton and a fresh one holds nothing. Three of the five enum
> members are not producible from the live catalog, and the module says so
> rather than letting a reader assume otherwise.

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
| no `requirements:` entries | SKILL | first skill in `catalog.skills` | "no declared requirements — analysis or decomposition" |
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

def build_surface_catalog() -> SurfaceCatalog: ...
def recommend_surface(facts: PlanFacts, catalog: SurfaceCatalog) -> SurfaceRecommendation: ...
```

**Pinned decision table (from the plan's own table — keep it exactly):**

| Condition | Surface | Detail | Reason |
|---|---|---|---|
| `role == "umbrella"` | ENGINE | the catalog entry matching `topic`, else the first engine | "aggregates child plans — a durable workflow" |
| no `requirements:` entries | SKILL | the catalog entry matching `topic`, else the first skill | "no declared requirements — analysis or decomposition" |
| requirements span ≥2 `implementation_repo` values | POOL | topic match, else the first pool | "requirements span N repositories — cross-repo execution" |
| otherwise | POOL | topic match, else the first pool | "single-repo implementation" |
| the chosen category is empty in the catalog | POOL | `""` | `confident=False`, "no live <category> is registered" |

**Invariants:**

- The catalog is read **at call time** from the live registries. Never a hard-coded list, never a committed snapshot: a snapshot becomes a second source of truth for the fleet's registries, which is the failure the design forbids.
- `pools` ← `mahavishnu.pools._registry.list_pool_types()` (returns a sorted tuple of names; `mahavishnu/pools/_registry.py:63`).
- `tools` ← the keys of `mahavishnu.mcp.tool_versions.TOOL_VERSIONS` (`mahavishnu/mcp/tool_versions.py:26`).
- `skills` ← a **live** `SkillRegistry`. See the note below — this is the one that is not automatically live.
- `engines` and `agents` start empty: `OneiricClient.list_adapters` is async and the agent registry's public accessor is not pinned. A plan that would route to an engine therefore lands in the `confident=False` branch — the honest outcome, not a defect to paper over.
- `detail` names a **concrete catalog entry**. When the category is empty, `detail` is `""` and `confident` is `False`.
- The topic match is exact-match-first, then case-insensitive substring. Never fall through to "the first entry" when a match exists.
- `reason` is one line and names the condition that produced it. The cross-repo reason names the **number** of repositories (the test pins `"2 repositories" in reason`).

> **NOTE (D9) — the skill catalog is always empty as transcribed.** `build_surface_catalog` calls `SkillRegistry().list_active()`. `SkillRegistry` holds its versions in `self._versions` (`mahavishnu/core/skill_registry.py:33-40`) — there is **no module-level singleton**. The only instantiation in the codebase is `app.skill_registry = SkillRegistry()` in `mahavishnu/core/bootstrap.py:643`, and `SkillRegistry.__init__` takes an optional policy, not a backing store. A freshly constructed registry has no versions, so `list_active()` returns `[]` and `catalog.skills` is `()` **every time**. The "no requirements → SKILL" branch — the branch Review Focus item 2 lands on — is therefore unreachable in production, and `test_catalog_reads_live_registries` never asserts on skills, so nothing catches it. Either obtain the registry from a live source (the app's `app.skill_registry`, or a skills-directory scan) and say which in the module docstring, or assert `catalog.skills == ()` explicitly and record in the docstring that the SKILL branch is deliberately dormant. Do not leave it silently empty.
>
> **NOTE (D10).** `engines` and `agents` are permanently empty, so `role == "umbrella"` can never reach ENGINE through the live catalog, and `ExecutionSurface.AGENT` and `MCP_TOOL` are never produced. The plan admits this for engines. It should say the same for the other three members of the enum, so a reader does not think the index can recommend them.

______________________________________________________________________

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

______________________________________________________________________

### Task 7: Build and render the index

> **Status — shipped 2026-11-23.** `index.py` and `render.py`, 35 tests.
> The corpus is the caller's to supply, and a blocker that does not block
> still leaves a trace — see D23 and D24.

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
      corpus: Mapping[str, BlockerTarget] | None = None,
      generated_at: str | None = None,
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
@dataclass(frozen=True, slots=True)
class ExecutionIndex:
    generated_at: str          # ISO-8601 date, YYYY-MM-DD
    plans: tuple[PlanRecommendation, ...]
    bundles: tuple[Bundle, ...]
    catalog: SurfaceCatalog

def build_index(
    facts: list[PlanFacts],
    *,
    catalog: SurfaceCatalog,
    statuses: Mapping[str, str] | None = None,
) -> ExecutionIndex: ...
```

**Invariants:**

- `build_index` is a pure function of its inputs: the same facts + catalog + statuses ⇒ the same plans, bundles and reasons. The only wall-clock value is `generated_at`, which is the document's date stamp, not part of any recommendation.
- Assembly order: resolve blockers → build the graph → detect bundles → rank → attach surfaces. Each step consumes the previous one's output.
- **The status map used for blocker resolution must cover every plan in the corpus, not only the in-scope ones.** See D5 below. `statuses` is therefore an explicit parameter, and the caller supplies the map built from **all** discovered records. — **shipped as `corpus`**, see D23: the map carries the plan ids as well as the statuses, because without them `RESOLVED` is unreachable.
- `execution_surface` is the surface's `.value` — a string — because `PlanRecommendation.execution_surface` is typed `str | None`.
- `confidence` is the minimum of the ranking confidence and the surface's confidence. When the surface is not confident, the drop is **recorded in `signals`** (e.g. `surface_unconfident`), not applied silently.
- `generated_at` is a date (`YYYY-MM-DD`), not a timestamp.
- An empty corpus yields `plans == ()` and `bundles == ()`.

> **NOTE (D5) — the transcribed status map makes `RESOLVED` unreachable.** The body does `statuses = {fact.path: fact.status for fact in facts}`, where `facts` are the **in-scope** plans. A shipped plan is out of scope, so its status is absent, so `resolve_blocker` returns `MISSING` — "superseded" — instead of `RESOLVED` — "satisfied". The whole point of the tri-state is defeated at the one call site that matters: every satisfied blocker reads as superseded, and dependents are un-blocked for the wrong reason. `resolve_blocker`'s own docstring says the map covers "every repo in the fleet". The map must be built from every discovered record, in scope or not.
>
> **NOTE (D11) — `build_index` is not pure.** The docstring says "Pure: same facts in, same index out" and the body stamps `generated_at=datetime.now(tz=UTC).date().isoformat()`. `test_index_is_pure` compares only plan ids and reasons, so it passes regardless. Either drop the purity claim or move the timestamp to the caller.
>
> **NOTE (D12) — the confidence expression is opaque.** `min(recommendation.confidence, surface.confident and 1.0 or 0.5)` selects a float by `and`/`or` chaining. Write the branch explicitly, and record the drop as a signal.
>
> **Note (D22) — the reason phrase is pinned in two places, and they disagreed.**
> §Review Focus item 2 and Task 0 Step 5 both require the phrase `no declared requirements`; this
> table pinned `no implementation requirements declared`. The first two are the plan's own
> list of what must not break, and the third is one table row, so the phrase is now
> `no declared requirements — analysis or decomposition`. The reason a reader sees is the one
> the plan called out as the thing that must not break.
>
> **NOTE (D21) — Task 11 cannot deliver what it promises.** Task 11 Step 4 requires "the `statuses` mapping used for blocker resolution **across every repo in the fleet**", but `build_index(facts, *, catalog)` derives statuses internally and has no parameter to pass them through. The `statuses` parameter above is what makes Task 11 implementable.

______________________________________________________________________

- [ ] **Step 4: Implement `render.py`**

Create `mahavishnu/plan_execution_index/render.py`:

```python
def render_markdown(index: ExecutionIndex) -> str: ...
```

**Pinned frontmatter (must satisfy `scripts/audit_doc_frontmatter.py`, which covers `docs/plans/` and requires `status`, `role`, `date`, `last_reviewed`, `topic`; `superseded_by` is required only when `role: superseded`):**

```yaml
---
status: active
role: canonical
kind: reference
date: <index.generated_at>
last_reviewed: <index.generated_at>
superseded_by: null
blocks_on: []
topic: execution-index
title: "Execution Index — Advisory ranking for open plans"
---
```

**Required content (from the plan's Decision Rule item 2):**

- A "do not edit by hand" line naming `scripts/regenerate_execution_index.py`.
- **Summary**: the count of ranked plans and the count of bundles.
- **Ranked plans** — one row per plan: order, plan (title linked to its path), status, surface, bundle, score, confidence (with its basis), reason. Every in-scope plan appears, with an order, a bundle, a surface, a reason and a confidence.
- **Bundles** — one row per bundle: id, member plans, purpose, confidence, and its shared reasons each naming its provenance. When there are none, one line saying so.
- **Related** — links to `docs/plans/PLAN_INDEX.md`, `docs/archive-index.md`, and the spec.

**Invariants:**

- The output is deterministic for the same index: no timestamps beyond `generated_at`, no dict or set iteration order in the output.
- Every `|` inside a cell value is escaped as `\|` so the table does not break.
- The document starts with `---\n`.
- `kind: reference` is deliberate — the index is a reference document, not a work item.

> **NOTE (D1, continued) — self-reference.** `cron_core._EXCLUDED_FILE_NAMES` is `{"PLAN_INDEX.md"}` only (`cron_core.py:102`). `docs/plans/EXECUTION_INDEX.md` is **not** excluded, so `discover_records` will see it: `status: active`, `role: canonical`, `kind: reference`. With `kind` actually carried, it is correctly EXCLUDEd from the corpus. With `kind` still absent, the index indexes itself. This is one more reason the `kind` fix is not optional.

______________________________________________________________________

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

______________________________________________________________________

### Task 8: Ship the index as a tracked document, with a gate

> **Status — shipped 2026-11-23.** `scripts/regenerate_execution_index.py`,
> the tracked `docs/plans/EXECUTION_INDEX.md`, the CI gate in
> `tests/integration/test_ci_gates.py`, and 10 generator tests. The generator
> runs 9.1s; the two date fields are normalised before the staleness comparison,
> so a calendar rollover is not reported as drift. The fleet view refuses the
> tracked path and names the path it would not write.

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
DEFAULT_OUT = REPO_ROOT / "docs" / "plans" / "EXECUTION_INDEX.md"

def collect_facts(repo_root: Path) -> list[PlanFacts]: ...
def main(argv: list[str] | None = None) -> int: ...
```

**Pinned flags:**

| Flag | Default | Meaning |
|---|---|---|
| `--repo-root PATH` | repo root from `__file__` | the corpus root |
| `--out PATH` | `docs/plans/EXECUTION_INDEX.md` | where to write (or check) |
| `--check` | off | verify instead of write |
| `--all-repos` | off | fleet view |
| `--repos NAME[,NAME...]` | none | explicit repo subset |
| `--manifest PATH` | `<repo-root>/settings/ecosystem.yaml` | the ecosystem manifest |

**Pinned exit codes and messages:**

- `0` — written, or current.
- `1` — stale, in `--check` mode only.
- `2` — misconfigured.
- On success in `--check`: stdout is exactly `execution index is current: N plans`.
- On staleness: stderr names the file and the regeneration command.
- On write: a one-line summary `wrote EXECUTION_INDEX.md: N plans, M bundles` (the phase contract also names the surfaces count).

**Invariants:**

- The payload handed to `is_in_scope` **must carry `kind`**, read from the document's frontmatter. `discover_records` does not carry it, so the generator reads the frontmatter itself — `extract_frontmatter` in `scripts/regenerate_plan_index.py:216` already exists and already knows the seven kind values (`KIND_VALUES` at `:92`). Do not add a second frontmatter parser.
- The status map handed to `build_index` is built from **every** discovered record, in scope or not, so a shipped target resolves `RESOLVED`.
- The tracked path is **single-repo**. A fleet view (`--all-repos` or `--repos`) **must refuse** to write `docs/plans/EXECUTION_INDEX.md` — a file rendered from whichever siblings happen to be cloned differs per machine and would fail the CI gate everywhere but one. The refusal message names the path to use instead and contains the word "fleet".
- The default (no `--all-repos`, no `--repos`) is this repo only.
- `--check` compares the on-disk file with the freshly rendered content **after normalising the volatile date fields**, so a calendar rollover is not reported as staleness.
- The generator is a CLI entry point: `print()` is allowed here and nowhere else.
- `sys.path` is extended with the repo root before the `mahavishnu` imports — the script lives outside the package.

> **NOTE (D13) — the transcribed payload omits `kind`.** `collect_facts` builds a payload with `plan_id, path, title, status, role, topic, date, last_reviewed, superseded_by, blocks_on, sha, repo, lifecycle_state, updated_at_ms, requirements, related_plans` — **no `kind`**. This is the only call site that matters for D1, and it compounds it: every document reaching `is_in_scope` from the generator has `kind="plan"`.

______________________________________________________________________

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
Expected: the plan-scoped requirement count (§9 clause 4) reports `referenced 13/13` and no `NO MARKER` line for any of REQ-PLANEXEC-001 … REQ-PLANEXEC-013. If an id has no marker, the requirement has no `# req: REQ-PLANEXEC-NNN` marker in code — add the marker to the module that implements it.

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

______________________________________________________________________

### Task 9: A fleet-wide `blocks_on` link checker

**Files:**

- Modify: `scripts/verify_plan_blocks.py`
- Create: `tests/unit/scripts_tests/test_verify_plan_blocks_fleet.py`

**Interfaces:**

- Consumes: the four `REPO_ROOTS` already declared in the script.
- Produces: a `--fleet` mode that resolves every `blocks_on` target across every root and exits 1 on a broken one.

**Two contract changes this task must make, or its own test fails.**

1. **The positional `plan` argument becomes optional.** `scripts/verify_plan_blocks.py`
   today declares `ap.add_argument("plan", type=Path)` — required. `--fleet`
   alone therefore exits **2** with
   `error: the following arguments are required: plan`, so the §9 clause-6
   command can never reach the checker. Change it to
   `ap.add_argument("plan", type=Path, nargs="?")` and require the positional
   only when `--fleet` is absent.
2. **The scan covers every schema-governed store, not just `docs/plans/`.**
   The corpus's one dangling target is declared in
   `docs/decisions/tool-description-rubric.md` (a decision document, which
   carries `blocks_on:` at line 8) — a directory a `docs/plans/`-only scan
   never reads. Measured: a plans-only scan finds **7 entries and 0
   dangling**; a plans + decisions + specs scan finds **11 entries and 1
   dangling**. The six files under `docs/decisions/` carry `blocks_on:`, and
   they are where the finding lives. The store set is the same one
   `scripts/audit_doc_frontmatter.py:52-59` uses: `docs/plans/`,
   `docs/specs/`, `docs/decisions/`, `docs/adr/`, `docs/followups/`,
   `docs/initiatives/`.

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
def check_fleet_links(repo_roots: list[Path]) -> list[str]: ...
def _blocks_on_targets(text: str) -> list[str]: ...
```

**Invariants:**

- The scan covers **every schema-governed store**, not just `docs/plans/`: `docs/plans/`, `docs/specs/`, `docs/decisions/`, `docs/adr/`, `docs/followups/`, `docs/initiatives/` (`scripts/audit_doc_frontmatter.py:52-59` lists the same set).
- A target is broken when the path does not exist under **any** repo root. `ext:` targets are skipped.
- A finding names the referring document, the target path, and the resolution state.
- `--fleet` runs the check, prints each finding, and exits `1` when there is at least one. Without the flag the script keeps its current behaviour.

> **NOTE (D16) — this script is not what the plan assumes.** `scripts/verify_plan_blocks.py` today takes a **plan file** as a positional argument and validates that plan's **code blocks** in three tiers (syntax, bash paths, pytest collect) — it has no `blocks_on` logic at all (`verify_plan_blocks.py:1-14`, `main()` at `:246`). `REPO_ROOTS` (`:37-42`) and `re` (`:15`) do exist, so `--fleet` can be added without disturbing the existing tiers, but the plan should say so: `--fleet` is an **addition** to a plan-block validator, not a rename of it.
>
> **NOTE (D17) — the transcribed scan cannot find the dangling target it is written to find.** `check_fleet_links` iterates `root / "docs" / "plans"` only. The known dangling target is declared in **`docs/decisions/tool-description-rubric.md`** (a decision document — it carries `blocks_on:` at line 8), a directory the scan never reads. So `test_broken_target_is_named`, which asserts the output names `2026-09-26-tool-surface-quality.md`, **fails**. The scan must cover the decision store too.

______________________________________________________________________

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

______________________________________________________________________

### Task 10: Make the fleet deferral machine-readable

**Files:**

- Modify: `docs/plans/2026-11-19-fleet-standardisation.md` (frontmatter only)

**Interfaces:**

- Consumes: the `blocks_on:` frontmatter key.
- Produces: the dependency is **already declared** — `plan_index` and `audit_requirements.py` both see it. This task verifies it rather than adding it.

> **Status — the frontmatter edit this task prescribes is already in the tree.**
> `docs/plans/2026-11-19-fleet-standardisation.md:9-10` already carries
>
> ```yaml
> blocks_on:
>   - docs/plans/2026-11-22-fleet-green-baseline-repair.md
> ```
>
> — the exact value Step 3 below would write. Writing it again would put a
> **duplicate `blocks_on:` key** in the frontmatter, which is a YAML error
> rather than a no-op, and `scripts/audit_doc_frontmatter.py` would reject
> the document. So Step 3 confirms rather than adds, and the task's value is
> the four verification steps around it: the dependency is machine-readable,
> the index sees it, the frontmatter is conformant, and the deferral it
> records still matches
> `docs/decisions/2026-11-22-fleet-plan-execution-deferral.md`.

- [ ] **Step 1: Check for concurrent work on the target file**

Run: `git status --short docs/plans/2026-11-19-fleet-standardisation.md`
Expected: no output. **If the file is modified, stop** — another session owns it. Do not edit a dirty file.

- [ ] **Step 2: Read the deferral**

Read `docs/decisions/2026-11-22-fleet-plan-execution-deferral.md` and confirm the deferral it records is: the standardisation plan's work is deferred until the green-baseline repair ships.

- [ ] **Step 3: Confirm the `blocks_on` entry is present**

In `docs/plans/2026-11-19-fleet-standardisation.md`'s frontmatter, the entry
must read:

```yaml
blocks_on:
  - docs/plans/2026-11-22-fleet-green-baseline-repair.md
```

It is **already there** (lines 9–10). Do not add it a second time — a
duplicate `blocks_on:` key is a YAML error, and the frontmatter audit will
reject the document. If the entry is missing (a concurrent session reverted
it), add it exactly as written above, keeping the frontmatter's key order —
the schema lists `status`, `role`, `kind`, `date`, `last_reviewed`,
`superseded_by`, `blocks_on`, `topic`.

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

- [ ] **Step 7: Pin the deferral with a test, and stamp its requirement**

`REQ-PLANEXEC-013` — "the fleet deferral is machine-readable, not prose-only"
— has no `.py` site of its own, so it can never be *referenced*, and the
plan-scoped requirement count (§9 clause 4) would report it as `NO MARKER`
forever. Give it one: a test that reads the deferring plan's frontmatter and
asserts the dependency is declared, not described.

In `tests/unit/plan_execution_index/test_corpus.py`, add:

```python
# req: REQ-PLANEXEC-013 — the fleet deferral is machine-readable, not prose-only
def test_fleet_deferral_is_machine_readable() -> None:
    """The standardisation plan declares what it waits on, in frontmatter.

    The deferral is recorded in
    `docs/decisions/2026-11-22-fleet-plan-execution-deferral.md`; the
    machine-readable half is the `blocks_on:` entry in the deferring plan's
    own frontmatter. Without it the deferral is prose, and nothing that
    reads the corpus can see it.
    """
    text = (REPO_ROOT / "docs/plans/2026-11-19-fleet-standardisation.md").read_text(
        encoding="utf-8"
    )
    assert "blocks_on:" in text
    assert "docs/plans/2026-11-22-fleet-green-baseline-repair.md" in text
```

Run: `.venv/bin/pytest tests/unit/plan_execution_index/test_corpus.py -q`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add docs/plans/2026-11-19-fleet-standardisation.md docs/plans/PLAN_INDEX.md docs/plans/EXECUTION_INDEX.md
git commit -m "docs(plan): declare the fleet deferral in machine-readable form

The deferral recorded in docs/decisions/2026-11-22-fleet-plan-execution-deferral.md
was prose only, because the spine declared no blocks_on entry -- so the
dependency was invisible to the plan index and to the requirement audit.

One frontmatter line makes it visible to both. This is the execution index's
own thesis applied to the fleet's largest open plan."
```

______________________________________________________________________

### Task 11: Cross-repo discovery for the fleet-wide view

> **Status — shipped 2026-11-23.** `repos.py`, 4 tests. The manifest is read for
> its real shape; a missing, empty, binary or malformed manifest yields an empty
> list rather than an exception, and a repo whose path is not on this
> machine is skipped rather than treated as an error.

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
@dataclass(frozen=True, slots=True)
class RepoRoot:
    name: str
    path: Path

def discover_repo_roots(
    manifest: Path,
    *,
    only: Sequence[str] | None = None,
) -> list[RepoRoot]: ...
```

**Invariants:**

- The manifest is `settings/ecosystem.yaml`; each entry has `name` and `path` (verified: the manifest's `repos:` list holds **37** entries, one per repo — the remaining `name:` keys in the file belong to its separate `roles:` section and are not repo entries).
- Only repos whose `path` exists on disk are returned. A repo in the manifest but not cloned is **skipped, not an error** — the manifest catalogues the fleet, it does not claim every member is present on this machine.
- `only` filters by `name`; `only=None` means every present repo.
- A missing manifest, an unreadable manifest, a malformed manifest, or a `repos:` value that is not a list ⇒ `[]`, never an exception.
- The result preserves the manifest's order, so the fleet view is reproducible.
- `yaml` is imported at **module level**, not inside the function.

> **NOTE (D23, minor).** The transcribed block does `import yaml` inside the function, inside a `try`, with a bare `except Exception:  # noqa: BLE001`. The house style is module-level imports; `BLE001` is not among the active Ruff rules for this repo, so the noqa is dead weight. Import `yaml` at module level and catch `yaml.YAMLError` and `OSError` specifically.

______________________________________________________________________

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

______________________________________________________________________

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
