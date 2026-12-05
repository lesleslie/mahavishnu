---
status: complete
role: implementation
kind: plan
date: 2026-11-30
last_reviewed: 2026-11-30
superseded_by:
blocks_on: []
topic: execution-index
title: "Execution Index — consumable surface, callable surface, and corpus scope"
related_plans:
  - docs/plans/2026-11-23-execution-index.md
requirements:
  - id: REQ-EXECIDX-001
    title: "The Surface column names the shape of the work and never a registry entry"
  - id: REQ-EXECIDX-002
    title: "Every ranked row states the capability it needs"
  - id: REQ-EXECIDX-003
    title: "The render path reads no live registry"
  - id: REQ-EXECIDX-004
    title: "The ranking reads the mapped lifecycle status, not the raw one"
  - id: REQ-EXECIDX-005
    title: "Confidence is 0.5 per pending blocker and nothing else"
  - id: REQ-EXECIDX-006
    title: "The corpus includes docs/feature-tracking/"
  - id: REQ-EXECIDX-007
    title: "A feature row states its own requirement and its own priority"
  - id: REQ-EXECIDX-008
    title: "The corpus directory set is declared once and drives the walk, the pathspec and the disclosure"
  - id: REQ-EXECIDX-009
    title: "The ranked result is obtainable as data from one implementation"
  - id: REQ-EXECIDX-010
    title: "The callable surface distinguishes no-corpus from an empty ranking"
  - id: REQ-EXECIDX-011
    title: "The MCP tool is registered, authorized and e2e-covered"
  - id: REQ-EXECIDX-012
    title: "The CLI command mirrors the MCP tool"
  - id: REQ-EXECIDX-013
    title: "The tracked document and the callable result agree"
  - id: REQ-EXECIDX-014
    title: "The plan-index surfaces are not reachable by name alone"
---

# Execution Index — consumable surface, callable surface, and corpus scope

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the execution index consumable — the ranking states a requirement
for every row instead of failing to name a surface, the result is obtainable as
data from an agent or a terminal, and the corpus covers the same live stores the
plan index's registry lists.

**Architecture:** The requirement rule replaces the surface lookup in
`mahavishnu/plan_execution_index/surfaces.py` and the live-registry catalogue
leaves the render path entirely. A new `api.py` owns the one implementation
that builds the index; the generator, a new MCP tool and a new CLI command all
call it. The corpus widens to three stores, declared once and threaded through
the walker.

**Tech Stack:** Python 3.14, `StrEnum`, frozen dataclasses, Typer, FastMCP,
pytest, ruff, `ty`.

**Spec:** `docs/specs/2026-11-30-execution-index-consumable-surface-design.md`
— read it; this plan argues from it and the two travel together. The spec's
"Implementation traps" section is binding on this plan.

## Global Constraints

- The index stays **advisory**. Nothing in this plan dispatches work, starts a
  pool, or creates a task.
- The tracked document `docs/plans/EXECUTION_INDEX.md` is written **only** by
  `scripts/regenerate_execution_index.py`. Never hand-edit it.
- The generator walks the **git-tracked** corpus. `tracked_only=True` is
  explicit everywhere it matters; `discover_records` defaults to the
  filesystem because the sibling plan index matches the filesystem, and that
  default must not change.
- The scope table owns the status and role vocabularies. The ranker and the
  requirement rule read the **mapped** lifecycle value, never a raw foreign
  one.
- No new frontmatter key is added to any document schema.
- `kind:` values stay as `docs/schemas/document-frontmatter-v1.md` defines
  them. `kind: audit` is **not** added to the ranking.
- Every function has `from __future__ import annotations` as its first
  non-comment line, after any module docstring.
- Type annotations: `X | None` (not `Optional[X]`), `list[str]` (not
  `List[str]`), `pathlib.Path` for filesystem paths. Line length 88.
- Suppress type-checker diagnostics with `# ty: ignore[<code>]`. There is no
  mypy in this repo.
- `from oneiric.core.logging import get_logger` is the logger in
  `mahavishnu/mcp/tools/`; `logging.getLogger(__name__)` is the logger in
  `mahavishnu/plan_execution_index/`. Match the surrounding module.
- No `assert` in `mahavishnu/**`. No `print()` in library code.
- Every registered MCP tool needs an e2e test at
  `tests/integration/test_<tool>_e2e.py` that asserts non-empty results, or
  `scripts/audit_mcp_tool_e2e.py` fails.
- Every requirement ID below must appear in code as `# req: REQ-EXECIDX-NNN`
  (inline comment), `# Implements: REQ-EXECIDX-NNN` (docstring), or
  `@pytest.mark.req(["REQ-EXECIDX-NNN"])` (test marker). `audit_requirements.py`
  reads the frontmatter `requirements:` block and nothing else.

## Review Focus

The spec's silence on an input is not permission for that input to break the
program. Each line here is a failure a reasonable person would call a bug,
most likely first. Each one gets a test in the task that owns the code.

1. **A feature row that claims it needs "analysis".** A `built` feature is
   partly delivered, not unanalysed; a `deferred` one is deferred by choice,
   not blocked on a dependency. A row that says "resolve the named
   dependency" for a document that says *"deliberately deferred, not
   blocked"* states something false.
2. **A row whose Confidence is 0.500 with no pending blocker.** The old
   uniform 0.500 came from the unnameable surface. If it survives after this
   plan, the surface gate was not actually removed.
3. **A row whose Needs is empty.** Every ranked row states a capability. An
   empty Needs cell is a row the reader cannot act on.
4. **The tool's answer differing from the tracked document on the same
   corpus.** The two surfaces must not drift; the tool walks the tracked
   corpus, the tracked document is built from it.
5. **"No corpus" rendering as "no open plans".** When git cannot list the
   tracked corpus, the corpus is empty — which looks exactly like a
   repository with nothing open. The reason must travel with the answer.
6. **A document with an unmapped status vanishing instead of failing.** A
   template placeholder must exit 2 naming the file, not shrink the table.
7. **A new plan that lands without the index being regenerated.** The merge
   gate refuses a stale index; the failure mode to watch is the gate's own
   "the generator inputs diverged" message.

______________________________________________________________________

## 1. Outcome

`mahavishnu plan execution` and
`mcp__mahavishnu__mahavishnu_plan_execution` return the advisory ranking as
data, and `docs/plans/EXECUTION_INDEX.md` states a requirement for every row
instead of saying it could not name a surface. The corpus covers
`docs/feature-tracking/` alongside `docs/plans/` and `docs/specs/`.

**How we will know it succeeded.** The tracked document's Confidence column
shows `1.000` for unblocked rows (today every row reads `0.500`); every row
has a non-empty Needs cell; `mahavishnu plan execution --limit 3` prints three
ranked rows; the tool returns the same rows as JSON; and
`scripts/regenerate_execution_index.py --check` exits 0.

## 2. Goals

1. The Surface column names the shape of the work; a Needs column states the
   capability the reader must supply.
2. The render path reads no live registry, so the tracked document is a pure
   function of the corpus and the rules.
3. The ranking reads the mapped lifecycle value, so a `built` feature scores
   as partial work rather than as a draft.
4. The ranked result is obtainable from one implementation, by an agent and
   from a terminal.
5. The corpus covers the three live stores the plan index's registry lists.
6. The corpus directory set is declared once and drives the walk, the
   git-tracked pathspec and the disclosure.

## 3. Non-Goals

1. Dispatching. No tool, CLI command or plan step starts work.
2. A `surface:` frontmatter key, or any other schema change.
3. A named registry entry per row. The `Runs on` column is not added.
4. Changing the plan index's own corpus. `docs/plans/PLAN_INDEX.md` keeps
   covering what it covers today.
5. Fleet-wide multi-repo ranking beyond the existing `--all-repos` view.
6. Changing `IN_SCOPE_KINDS`.

## 4. Current Findings

- **The topic vocabulary and the surface catalogue are orthogonal.** 231
  distinct `topic:` values across the corpus versus 43 skill names, 6 pool
  types and 180 MCP tool names. The match is a substring test between them, so
  it fails structurally.
- **Deriving surfaces from plan bodies was measured and rejected.** `pi`
  appears in 94 of 94 documents, `mahavishnu` in 90, `jot` in 15.
- **Every row's Confidence is capped at 0.500** because the surface could not
  be named; 0 rows name a live surface, a workflow or an MCP tool.
- **The catalogue is a machine-dependence the code itself flags.**
  `mahavishnu/core/merge_to_main.py` protects the generator's inputs and says
  the pool registry and skills catalogue are deliberately *outside* that set,
  because they are *"a reason to fix that finding, not to widen this set"*
  (audit finding #9).
- **`mcp/tool_versions.py` is in the protected set only because the
  catalogue reads `TOOL_VERSIONS`.** Removing the catalogue removes that file
  from the set, so registering the new MCP tool does not force an extra
  landing step.
- **The scope check order is status → role → kind**
  (`mahavishnu/plan_execution_index/scope.py`). The feature-tracking
  template's `status: <built|wired|adopted>` is unresolvable, so it returns
  `NEEDS_EVIDENCE` at the *first* check and never reaches the kind check.
- **`derive_priority` reads the raw status** (`ranking.py`), while
  `facts_from_record` deliberately keeps the raw status too. A `built`
  feature would therefore score LOW instead of HIGH.
- **The generator's import graph costs the merge gate about seven seconds**:
  `surfaces.py` imports `mahavishnu.pools` for the pool registry
  (`docs/decisions/2026-11-29-execution-index-gate-enforcement.md` §1c).
- **The measured corpus**: 94 documents, 33 ranked, 61 excluded (55 closed, 5
  kind, 1 role), 0 needing evidence. `kind: audit` adds 0 rows — both audit
  documents are `status: complete`. Adding `docs/feature-tracking/` adds 4.

## 4.5 Requirements

Declared in this plan's frontmatter (`requirements:` block above), which is
the authoritative declaration `scripts/audit_requirements.py` reads.

| ID | Title |
|---|---|
| REQ-EXECIDX-001 | The Surface column names the shape of the work and never a registry entry |
| REQ-EXECIDX-002 | Every ranked row states the capability it needs |
| REQ-EXECIDX-003 | The render path reads no live registry |
| REQ-EXECIDX-004 | The ranking reads the mapped lifecycle status, not the raw one |
| REQ-EXECIDX-005 | Confidence is 0.5 per pending blocker and nothing else |
| REQ-EXECIDX-006 | The corpus includes docs/feature-tracking/ |
| REQ-EXECIDX-007 | A feature row states its own requirement and its own priority |
| REQ-EXECIDX-008 | The corpus directory set is declared once and drives the walk, the pathspec and the disclosure |
| REQ-EXECIDX-009 | The ranked result is obtainable as data from one implementation |
| REQ-EXECIDX-010 | The callable surface distinguishes no-corpus from an empty ranking |
| REQ-EXECIDX-011 | The MCP tool is registered, authorized and e2e-covered |
| REQ-EXECIDX-012 | The CLI command mirrors the MCP tool |
| REQ-EXECIDX-013 | The tracked document and the callable result agree |
| REQ-EXECIDX-014 | The plan-index surfaces are not reachable by name alone |

## 5. Implementation Phases

### Phase 1: The requirement rule

**Goal:** The Surface column names the shape of the work; a Needs column
states the capability; the live-registry catalogue leaves the render path.

**Tasks:** Task 1.

**Exit criteria:** `pytest tests/unit/plan_execution_index/` is green; the
tracked document has a non-empty Needs cell on every row and a Confidence of
`1.000` on every unblocked row; `mahavishnu/mcp/tool_versions.py` is no
longer in `GENERATOR_INPUT_FILES`.

### Task 1: The requirement rule

**Files:**

- Modify: `mahavishnu/plan_execution_index/surfaces.py`
- Modify: `mahavishnu/plan_execution_index/facts.py`
- Modify: `mahavishnu/plan_execution_index/ranking.py`
- Modify: `mahavishnu/plan_execution_index/index.py`
- Modify: `mahavishnu/plan_execution_index/render.py`
- Modify: `mahavishnu/plan_execution_index/__init__.py`
- Modify: `mahavishnu/core/merge_to_main.py`
- Test: `tests/unit/plan_execution_index/test_surfaces.py`,
  `test_facts.py`, `test_ranking.py`, `test_index.py`, `test_render.py`,
  `test_index_document.py`

**Interfaces:**

- Consumes: `PlanFacts` (`facts.py`), `normalize_status` (`scope.py`),
  `Priority` (`mahavishnu/core/task_ordering.py`)

- Produces:

  - `facts.PlanFacts.store: str` — `"plans"`, `"specs"` or
    `"feature-tracking"`; empty when the path says neither.
  - `surfaces.ExecutionSurface` (StrEnum): `CROSS_REPO = "cross-repo orchestration"`, `SINGLE_REPO = "single-repo implementation"`,
    `ANALYSIS = "analysis"`, `UMBRELLA = "umbrella workflow"`,
    `FEATURE_COMPLETION = "feature completion"`.
  - `surfaces.Requirement` (frozen dataclass, slots): `surface: ExecutionSurface`, `needs: str`.
  - `surfaces.recommend_requirement(facts: PlanFacts) -> Requirement`.
  - `ranking.confidence_for(*, pending_blockers: int) -> float`.
  - `ranking.PlanRecommendation`: gains `needs: str = ""`; loses
    `surface_detail: str` and `surface_reason: str`.
  - `index.build_index(facts, *, corpus=None, generated_at=None) -> ExecutionIndex` — the `catalog` keyword is gone.
  - `index.ExecutionIndex`: loses `catalog: SurfaceCatalog`.
  - Deleted: `surfaces.SurfaceCatalog`, `surfaces.SurfaceRecommendation`,
    `surfaces.build_surface_catalog`, `surfaces.recommend_surface`.

- [ ] **Step 1: Confirm the deleted symbols have no consumer outside the
  package**

  Run:
  `grep -rn "SurfaceCatalog\|build_surface_catalog\|SurfaceRecommendation\|recommend_surface" --include='*.py' . | grep -v "\.venv" | grep -v __pycache__`
  Expected: hits only in `mahavishnu/plan_execution_index/`,
  `scripts/regenerate_execution_index.py`, and
  `tests/unit/plan_execution_index/`. **If any hit is outside those three
  places, stop and report it** — a consumer elsewhere changes this task's
  shape.

- [ ] **Step 2: Write the failing test for the five branches**

  In `tests/unit/plan_execution_index/test_surfaces.py`:

  ```python
  def test_the_five_branches_each_state_their_own_requirement() -> None:
      feature = recommend_requirement(_facts(store="feature-tracking", status="built"))
      assert feature.surface is ExecutionSurface.FEATURE_COMPLETION
      assert feature.needs == "complete the wiring and reach adoption"

      umbrella = recommend_requirement(_facts(role="umbrella"))
      assert umbrella.surface is ExecutionSurface.UMBRELLA
      assert umbrella.needs == "durable workflow spanning the child plans"

      analysis = recommend_requirement(_facts(requirements=()))
      assert analysis.surface is ExecutionSurface.ANALYSIS
      assert analysis.needs == "analysis or decomposition before implementation"

      cross = recommend_requirement(_facts(requirements=_reqs("oneiric", "akosha")))
      assert cross.surface is ExecutionSurface.CROSS_REPO
      assert cross.needs == "2-repo coordination + pool routing"

      single = recommend_requirement(_facts(requirements=_reqs("mahavishnu")))
      assert single.surface is ExecutionSurface.SINGLE_REPO
      assert single.needs == "local worker + repo checkout"
  ```

  `_facts` is a local helper that builds a `PlanFacts` with the named fields
  overridden; `_reqs` builds requirement dicts whose
  `implementation_repo` is the given comma-joined string.

- [ ] **Step 3: Write the failing test for a deferred feature row**

  ```python
  def test_a_deferred_feature_is_deferred_by_choice_not_by_dependency() -> None:
      requirement = recommend_requirement(
          _facts(store="feature-tracking", status="deferred")
      )
      assert requirement.surface is ExecutionSurface.FEATURE_COMPLETION
      assert requirement.needs == "reconsider the deferral, then implement"
      assert "dependency" not in requirement.needs
  ```

- [ ] **Step 4: Run the tests and watch them fail**

  Run: `pytest tests/unit/plan_execution_index/test_surfaces.py -q --no-cov`
  Expected: FAIL — `ImportError: cannot import name 'recommend_requirement'`.

- [ ] **Step 5: Implement `surfaces.py`**

  Delete `SurfaceCatalog`, `SurfaceRecommendation`, `build_surface_catalog`,
  `_read_pools`, `_read_skills`, `_read_skills`, `_skill_roots`,
  `_skill_names_in`, `_project_root`, `_match_entry`,
  `_matches_at_boundary`, `_MIN_SUBSTRING_LENGTH` and the `bundles`
  import. Replace `ExecutionSurface` with the five-member enum above.
  Add:

  ```python
  @dataclass(frozen=True, slots=True)
  class Requirement:
      """What kind of work this is, and what the reader must supply."""
      surface: ExecutionSurface
      needs: str
  ```

  and

  ```python
  def recommend_requirement(facts: PlanFacts) -> Requirement:
  ```

  whose branches are evaluated in this order — the feature branch **first**,
  because a feature record carries no `requirements:` and no `topic:` and
  would otherwise land on the analysis branch:

  1. `facts.store == "feature-tracking"` → `FEATURE_COMPLETION`, with
     `needs` chosen by the mapped status: `"built"` → `"complete the wiring and reach adoption"`; `"deferred"` → `"reconsider the deferral, then implement"`. A feature row whose mapped status is neither is
     `FEATURE_COMPLETION` with `needs = "complete the wiring and reach adoption"`.
  2. `facts.role == "umbrella"` → `UMBRELLA`.
  3. `facts.requirements` empty → `ANALYSIS`.
  4. `len(implementation_repos(facts)) >= 2` → `CROSS_REPO`, with the
     needs string `"N-repo coordination + pool routing"`.
  5. otherwise → `SINGLE_REPO`.

  Read the mapped status with `normalize_status(facts.status)`; `surfaces.py`
  gains `from mahavishnu.plan_execution_index.scope import normalize_status`.

- [ ] **Step 6: Run the tests and watch them pass**

  Run: `pytest tests/unit/plan_execution_index/test_surfaces.py -q --no-cov`
  Expected: PASS.

- [ ] **Step 7: Add `PlanFacts.store` and populate it**

  In `facts.py`, add `store: str = ""` to `PlanFacts`, and in
  `facts_from_record` set it from the record's path: a path under
  `docs/feature-tracking/` → `"feature-tracking"`, under `docs/plans/` →
  `"plans"`, under `docs/specs/` → `"specs"`, anything else → `""`.
  Add a test in `test_facts.py` asserting all four cases.

- [ ] **Step 8: Make the ranker read the mapped status**

  In `ranking.py`, `derive_priority` compares
  `normalize_status(facts.status)` instead of `facts.status`, so a `built`
  feature (`partial` on the lifecycle axis) scores HIGH rather than LOW.
  Add a test in `test_ranking.py`: a fact whose raw status is `"built"`
  gets `Priority.HIGH`; one whose raw status is `"deferred"` gets
  `Priority.LOW`.

- [ ] **Step 9: Drop the surface gate from the confidence**

  In `ranking.py`, `confidence_for` takes only `pending_blockers`; the
  `surface_named` parameter and its penalty are deleted. Add a test
  asserting `confidence_for(pending_blockers=0) == 1.0`,
  `confidence_for(pending_blockers=1) == 0.5`,
  `confidence_for(pending_blockers=2) == 0.25`.

- [ ] **Step 10: Rewire `index.py`**

  `build_index` loses the `catalog` keyword; `ExecutionIndex` loses the
  `catalog` field; `_attach_surface` becomes `_attach_requirement` and
  sets `execution_surface` to the shape's value and `needs` to the
  requirement's text; the `_UNCONFIDENT_SURFACE_SIGNAL` constant and the
  code that appends it are deleted; `confidence_for` is called with
  `pending_blockers` only. Update the module docstring: the confidence now
  has one gate, not two.

- [ ] **Step 11: Rewire `render.py`**

  The table header becomes
  `| Order | Plan | Status | Surface | Needs | Bundle | Score | Confidence | Reason | Signals |`.
  The Detail column is deleted; the Surface cell shows the shape and the
  Needs cell the requirement. The Confidence cell drops its
  "surface not named" note and shows the basis only. The legend is rewritten
  so it states what Surface and Needs mean, and states that Confidence is
  the probability that the recommendation is *actionable* — halved once per
  pending blocker, and nothing else.

- [ ] **Step 12: Delete the catalogue's last consumers**

  Update `mahavishnu/plan_execution_index/__init__.py` to the new export
  names. Update `scripts/regenerate_execution_index.py` to stop building a
  catalogue and to stop passing one.

- [ ] **Step 13: Take `tool_versions.py` out of the gate's protected set**

  In `mahavishnu/core/merge_to_main.py`, remove
  `Path("mahavishnu") / "mcp" / "tool_versions.py"` from
  `GENERATOR_INPUT_FILES`, and update the comment above it — the catalogue
  was the only reason that file was an input.

- [ ] **Step 14: Regenerate the tracked document**

  Run: `python scripts/regenerate_execution_index.py`
  Expected: `wrote EXECUTION_INDEX.md: N plans, 3 bundles`. Then:
  `grep -c "no live pool entry matches" docs/plans/EXECUTION_INDEX.md`
  returns `0`, and every row's Confidence cell reads `1.000 (rule)` except
  the rows with pending blockers.

- [ ] **Step 15: Run the package's tests**

  Run: `pytest tests/unit/plan_execution_index/ -q --no-cov`
  Expected: PASS. Any test that asserted the old Detail column or the
  `0.500` cap is a test of the old contract — update it to the new one
  rather than weakening it.

- [ ] **Step 16: Commit**

  ```bash
  git add mahavishnu/plan_execution_index/ mahavishnu/core/merge_to_main.py \
    scripts/regenerate_execution_index.py tests/unit/plan_execution_index/ \
    docs/plans/EXECUTION_INDEX.md
  git commit -m "feat(index): the ranking states a requirement, not a surface"
  ```

#### Integration Contract

- **Triggered from**: `scripts/regenerate_execution_index.py` (the tracked
  document) and, from Phase 3, `build_execution_index()`.
- **Returns to / updates**: `docs/plans/EXECUTION_INDEX.md` — the ranked
  table's Surface, Needs and Confidence columns.
- **Demonstrable by**: `python scripts/regenerate_execution_index.py` then
  `grep -c 'no live pool entry matches' docs/plans/EXECUTION_INDEX.md`
  returns `0`; `grep -c '0.500 (rule' docs/plans/EXECUTION_INDEX.md`
  returns `0` for the unblocked rows.
- **Rollback signal**: `python scripts/regenerate_execution_index.py --check`
  exits 1, or a row's Needs cell is empty.
- **Observability added**: none — this deliverable is a document generator,
  not a runtime path, so there is no production traffic to observe. The
  signal a reader gets is in the document itself: every Confidence cell
  carries its basis (`1.000 (rule)`), so a rule-derived number is never
  mistaken for a measurement, and the exclusion breakdown names why each
  document was left out.
- **Fulfils**: REQ-EXECIDX-001, REQ-EXECIDX-002, REQ-EXECIDX-003,
  REQ-EXECIDX-004, REQ-EXECIDX-005.

______________________________________________________________________

### Phase 2: The corpus widens

**Goal:** The corpus covers `docs/feature-tracking/` alongside `docs/plans/`
and `docs/specs/`, declared once.

**Tasks:** Task 2.

**Exit criteria:** `included + excluded + needs_evidence == total`; the
feature-tracking template is excluded by kind, not by needs-evidence; the
plan index's own corpus is unchanged.

### Task 2: The corpus widens

**Files:**

- Modify: `mahavishnu/plan_execution_index/scope.py`
- Modify: `mahavishnu/plan_index/cron_core.py`
- Modify: `docs/feature-tracking/TEMPLATE.md`
- Test: `tests/unit/plan_execution_index/test_scope.py`,
  `tests/unit/plan_index/test_cron_core.py`

**Interfaces:**

- Consumes: the corpus directories as bare names under `docs/`

- Produces:

  - `scope.CORPUS_DIR_NAMES: Final[tuple[str, ...]] = ("plans", "specs", "feature-tracking")` — the single declaration of the execution index's
    corpus. `scope.CORPUS_DIRECTORIES` is deleted.
  - `scope.corpus_directory_labels(corpus_dirs: Sequence[str] = CORPUS_DIR_NAMES) -> tuple[str, ...]` — the disclosure spelling,
    `("docs/plans/", "docs/specs/", "docs/feature-tracking/")`, derived from
    the bare names.
  - `scope.scope_summary_lines(summary, *, corpus_dirs: Sequence[str] = CORPUS_DIR_NAMES) -> tuple[str, ...]` — gains the parameter; it reads
    the module constant today.
  - `cron_core.discover_records(repo_root, *, tracked_only=False, keep_unmapped_status=False, corpus_dirs: Sequence[str] | None = None)`
    — `corpus_dirs` defaults to `None`, which means `("plans", "specs")`:
    the plan index's corpus, unchanged. The git pathspec is derived as
    `tuple(f"docs/{name}" for name in corpus_dirs)`.
  - `cron_core._iter_plan_documents(repo_root, *, tracked=None, dirs: Sequence[str] = ("plans", "specs"))`.

- [ ] **Step 1: Write the failing test for the widened scope**

  In `tests/unit/plan_execution_index/test_scope.py`:

  ```python
  def test_the_declared_corpus_names_the_three_live_stores() -> None:
      assert CORPUS_DIR_NAMES == ("plans", "specs", "feature-tracking")
      assert corpus_directory_labels() == (
          "docs/plans/",
          "docs/specs/",
          "docs/feature-tracking/",
      )
  ```

- [ ] **Step 2: Write the failing test for the template's exclusion reason**

  ```python
  def test_the_feature_tracking_template_is_excluded_by_kind_not_evidence() -> None:
      outcome = scope_outcome(
          {"status": "active", "role": "canonical", "kind": "template"}
      )
      assert outcome.decision is ScopeDecision.EXCLUDE
      assert outcome.reason is ScopeReason.KIND_OUT_OF_SCOPE
  ```

  This test pins the *mechanism*: the status must resolve before the kind
  is reached, because `scope_outcome` checks status → role → kind.

- [ ] **Step 3: Run the tests and watch them fail**

  Run: `pytest tests/unit/plan_execution_index/test_scope.py -q --no-cov`
  Expected: FAIL — `ImportError: cannot import name 'CORPUS_DIR_NAMES'`.

- [ ] **Step 4: Implement the scope constants**

  In `scope.py`, replace `CORPUS_DIRECTORIES` with `CORPUS_DIR_NAMES` and
  add `corpus_directory_labels`. Give `scope_summary_lines` the
  `corpus_dirs` parameter and have it use `corpus_directory_labels(corpus_dirs)`.
  `render.py`'s call to `scope_summary_lines` keeps calling it with no
  argument, so it picks up the module default — the renderer must not
  hard-code a corpus of its own.

- [ ] **Step 5: Thread `corpus_dirs` through the walker**

  In `cron_core.py`, give `_iter_plan_documents` a `dirs` parameter
  (default `("plans", "specs")`) and have it walk
  `repo_root / "docs" / name` for each. Give `discover_records` a
  `corpus_dirs` parameter (default `None` → `("plans", "specs")`), pass it to
  `_iter_plan_documents`, and derive the git pathspec from it:
  `pathspecs = tuple(f"docs/{name}" for name in corpus_dirs)` instead of
  the module-level `_CORPUS_PATHSPECS`. **Do not widen `_CORPUS_PATHSPECS`
  in place** — it is shared with the plan index's Phase B upsert and with
  `scripts/audit_plan_index.py`.

- [ ] **Step 6: Fix the feature-tracking template**

  In `docs/feature-tracking/TEMPLATE.md`, set `status: active` and add
  `kind: template`. **Both keys are required.** The scope check order is
  status → role → kind: the template's `status: <built|wired|adopted>` is
  unresolvable, so with the status left as the placeholder the document
  returns `NEEDS_EVIDENCE` at the first check and `scope_or_raise` exits
  2 — the generator cannot build the index at all. With a resolvable
  status it reaches the kind check and is excluded by kind, exactly as
  `docs/plans/TEMPLATE.md` is.

  The existing `TestUnmappedStatusCarry` in
  `tests/unit/plan_index/test_cron_core.py` guards the other half of this:
  a document whose status nobody can read must reach the scope table and
  fail loudly, not vanish. Keep it green — it is the test that would catch
  a widened corpus quietly dropping documents.

- [ ] **Step 7: Rewrite the corpus-correspondence test**

  In `tests/unit/plan_index/test_cron_core.py`, the test asserting
  `CORPUS_DIRECTORIES == set(_CORPUS_PATHSPECS)` no longer holds — the
  execution index's corpus is three stores and the plan index's is two.
  Replace it with two assertions: the plan index's default corpus still
  corresponds to `_CORPUS_PATHSPECS`, and
  `set(CORPUS_DIR_NAMES) == {"plans", "specs", "feature-tracking"}`. The
  test's own docstring — *"the scope table is what the document tells the
  reader it covers; the walk is what actually covers it"* — stays true; it
  is now checked per corpus rather than across two corpora.

- [ ] **Step 8: Add the corpus-invariant test**

  In `tests/unit/plan_execution_index/test_corpus_e2e.py`, assert over the
  real corpus that `summary.included + summary.excluded + summary.needs_evidence == summary.total`, and that the summary's
  `by_reason` counts sum to `total`.

- [ ] **Step 9: Regenerate and check both indexes**

  Run: `python scripts/regenerate_execution_index.py`
  Expected: the plan count is higher than before, and the document names
  `docs/feature-tracking/` in its scope line. Then:
  `python scripts/regenerate_plan_index.py --check` must still exit 0 — the
  plan index's corpus did not change.

- [ ] **Step 10: Run the tests**

  Run: `pytest tests/unit/plan_execution_index/ tests/unit/plan_index/ -q --no-cov`
  Expected: PASS.

- [ ] **Step 11: Commit**

  ```bash
  git add mahavishnu/plan_execution_index/scope.py mahavishnu/plan_index/cron_core.py \
    docs/feature-tracking/TEMPLATE.md tests/unit/plan_execution_index/ \
    tests/unit/plan_index/test_cron_core.py docs/plans/EXECUTION_INDEX.md
  git commit -m "feat(index): the corpus covers the feature-tracking store"
  ```

#### Integration Contract

- **Triggered from**: `scripts/regenerate_execution_index.py` → the corpus
  walk.
- **Returns to / updates**: `docs/plans/EXECUTION_INDEX.md` — four more
  ranked rows, and the scope disclosure line naming three directories.
- **Demonstrable by**: `python scripts/regenerate_execution_index.py` then
  `grep -c 'docs/feature-tracking' docs/plans/EXECUTION_INDEX.md` returns a
  non-zero count; `python scripts/regenerate_plan_index.py --check` still
  exits 0.
- **Rollback signal**: the generator exits 2 with
  `UnmappedStatusError`, or `scripts/audit_plan_index.py` reports a path
  inconsistency.
- **Observability added**: none — a corpus change is not a runtime path.
  The disclosure is in the document: the scope line names the directories
  searched, and the exclusion breakdown names the reason counts, so a
  reader can see what the ranking did not consider.
- **Fulfils**: REQ-EXECIDX-006, REQ-EXECIDX-007, REQ-EXECIDX-008.

______________________________________________________________________

### Phase 3: The callable API

**Goal:** One function builds the index and returns it as data; the generator
becomes a caller of it.

**Tasks:** Task 3.

**Exit criteria:** `build_execution_index()` returns rows the renderer can
render; the document rendered from it is byte-identical to the tracked file
after date normalisation.

### Task 3: The callable API

**Files:**

- Create: `mahavishnu/plan_execution_index/api.py`
- Modify: `scripts/regenerate_execution_index.py`
- Test: `tests/unit/plan_execution_index/test_api.py`

**Interfaces:**

- Consumes: `build_index` (`index.py`), `render_markdown` (`render.py`),
  `summarize_scope` and `scope_or_raise` (`scope.py`), `discover_records`
  and `collect_facts` (`plan_index/cron_core.py`, `scripts/`)

- Produces:

  - `api.CorpusState` (frozen dataclass, slots): `available: bool`,
    `root: str`, `reason: str`.
  - `api.ExecutionIndexResult` (frozen dataclass, slots): `corpus: CorpusState`, `summary: ScopeSummary`, `index: ExecutionIndex`,
    `ranked: tuple[PlanRecommendation, ...]`, `bundles: tuple[Bundle, ...]`,
    `generated_at: str`.
  - `api.build_execution_index(repo_root: Path, *, corpus_dirs: Sequence[str] | None = None, limit: int | None = None, bundle: str | None = None, needs: str | None = None, status: str | None = None) -> ExecutionIndexResult`.

- [ ] **Step 1: Write the failing test for the corpus state**

  In `tests/unit/plan_execution_index/test_api.py`:

  ```python
  def test_a_missing_corpus_is_not_an_empty_ranking(tmp_path: Path) -> None:
      # tmp_path is not a git repository, so git cannot answer the
      # tracked-path query: the corpus is empty for a reason, and the
      # reason travels with the answer.
      result = build_execution_index(tmp_path)
      assert result.corpus.available is False
      assert result.corpus.reason
      assert result.ranked == ()
  ```

  and the converse:

  ```python
  def test_an_empty_corpus_is_available_and_empty(repo_root: Path) -> None:
      result = build_execution_index(repo_root)
      assert result.corpus.available is True
      assert result.corpus.reason == ""
  ```

- [ ] **Step 2: Write the failing test for the corpus invariant**

  ```python
  def test_the_result_accounts_for_every_document(repo_root: Path) -> None:
      result = build_execution_index(repo_root)
      summary = result.summary
      assert summary.included + summary.excluded + summary.needs_evidence == summary.total
  ```

- [ ] **Step 3: Run the tests and watch them fail**

  Run: `pytest tests/unit/plan_execution_index/test_api.py -q --no-cov`
  Expected: FAIL — `ModuleNotFoundError: No module named 'mahavishnu.plan_execution_index.api'`.

- [ ] **Step 4: Implement `api.py`**

  `build_execution_index` walks the corpus with
  `discover_records(repo_root, tracked_only=True, keep_unmapped_status=True, corpus_dirs=corpus_dirs)` — **tracked only**,
  because the tracked document is built from the tracked corpus and the two
  must agree. It then builds the facts, calls `build_index`, and returns
  the result.

  The corpus state has three distinguishable cases, and the reason travels
  with the answer:

  | Case | `available` | `reason` |
  |---|---|---|
  | the root does not resolve | `False` | `"repository root not found"` |
  | the root resolves but git cannot answer | `False` | `"git could not list the tracked corpus"` |
  | the corpus is genuinely empty | `True` | `""` |

  The middle case is the trap: `discover_records` logs an error and returns
  an empty corpus when git cannot answer, which is indistinguishable from
  "there are no open plans" unless the reason is carried.

- [ ] **Step 5: Write the failing test for the document equality**

  ```python
  def test_the_rendered_document_matches_the_tracked_file(repo_root: Path) -> None:
      result = build_execution_index(repo_root, generated_at="<normalised>")
      rendered = render_markdown(result.index, scope_summary=result.summary)
      tracked = (repo_root / "docs" / "plans" / "EXECUTION_INDEX.md").read_text()
      assert _normalise_dates(rendered) == _normalise_dates(tracked)
  ```

  The date fields must be normalised on both sides: the tracked document
  embeds the generation date, so a literal byte comparison passes on the
  generation day and fails the next. **Reuse the generator's existing
  `_normalize_dates`** (`scripts/regenerate_execution_index.py:95`) — do not
  write a second implementation of it, and do not spell it with a `z`: the
  helper is `_normalize_dates`. The result must therefore expose the
  `ExecutionIndex` it built, so
  `render_markdown(result.index, scope_summary=result.summary)` works with
  the renderer's existing signature.

- [ ] **Step 6: Run the tests and watch them fail**

  Run: `pytest tests/unit/plan_execution_index/test_api.py -q --no-cov`
  Expected: FAIL — `AttributeError: 'ExecutionIndexResult' object has no attribute 'index'`.

- [ ] **Step 7: Expose the index and the summary on the result**

  Add `index: ExecutionIndex` to `ExecutionIndexResult`, alongside the
  derived `ranked` and `bundles`. Keep `render_markdown`'s signature
  unchanged.

- [ ] **Step 8: Run the tests and watch them pass**

  Run: `pytest tests/unit/plan_execution_index/test_api.py -q --no-cov`
  Expected: PASS.

- [ ] **Step 9: Make the generator a caller of the API**

  In `scripts/regenerate_execution_index.py`, replace the hand-rolled
  corpus-walk → facts → index → render chain with a call to
  `build_execution_index`. The generator's behaviour must not change: same
  document, same exit codes (0 current, 1 stale, 2 misconfigured). The
  `--check` comparison keeps using the existing `_normalise_dates`.

- [ ] **Step 10: Verify the generator still produces the same document**

  Run: `python scripts/regenerate_execution_index.py --check`
  Expected: exit 0 — the generator's output is unchanged by the refactor.

- [ ] **Step 11: Commit**

  ```bash
  git add mahavishnu/plan_execution_index/api.py scripts/regenerate_execution_index.py \
    tests/unit/plan_execution_index/test_api.py
  git commit -m "feat(index): one implementation builds the ranking for every caller"
  ```

#### Integration Contract

- **Triggered from**: `scripts/regenerate_execution_index.py` (the tracked
  document), and from Phases 4 and 5, the MCP tool and the CLI command.
- **Returns to / updates**: the in-memory `ExecutionIndexResult`; and
  through the generator, `docs/plans/EXECUTION_INDEX.md`.
- **Demonstrable by**: `pytest tests/unit/plan_execution_index/test_api.py`
  — the document-equality test passes.
- **Rollback signal**: the generator's output stops matching the tracked
  file, or the equality test fails on a clean tree.
- **Observability added**: the result carries the corpus state
  (`available`, `root`, `reason`) and the scope summary, so a caller can
  see what was excluded and why without reading the document.
- **Fulfils**: REQ-EXECIDX-009, REQ-EXECIDX-010, REQ-EXECIDX-013.

______________________________________________________________________

### Phase 4: The MCP tool

**Goal:** An agent can obtain the ranking.

**Tasks:** Task 4.

**Exit criteria:** `mcp__mahavishnu__mahavishnu_plan_execution` is served,
authorized with `Permission.READ_PLAN_INDEX`, listed in the tool registry and
the served-surface fixture, and covered by an e2e test.

### Task 4: The MCP tool

**Files:**

- Modify: `mahavishnu/mcp/tools/plan_tools.py`
- Modify: `mahavishnu/mcp/bootstrap.py`
- Modify: `mahavishnu/mcp/tool_versions.py`
- Modify: `tests/fixtures/mcp_surface/tools_list.json`
- Modify: `tests/unit/mcp/test_plan_tools_auth_gate.py`
- Create: `tests/integration/test_mahavishnu_plan_execution_e2e.py`
- Test: `tests/unit/mcp/test_plan_tools_auth_gate.py`

**Interfaces:**

- Consumes: `build_execution_index` (`api.py`), `Permission.READ_PLAN_INDEX`
  (`mahavishnu/core/permissions.py`), `require_mcp_auth`
  (`mahavishnu/mcp/auth.py`)

- Produces:

  - `plan_tools.CorpusRootProvider` — a type alias,
    `Callable[[], Path | None]`: it returns the repository root to walk, or
    `None` when there is none.
  - `plan_tools.register_plan_tools(mcp, *, store_provider, rbac_manager=None, corpus_root_provider: CorpusRootProvider | None = None)` — a new
    keyword-only parameter, optional, defaulting to `None`. Injecting it —
    the way `store_provider` is injected — makes the tool testable without
    `chdir` or environment fiddling, and stops it depending on
    `Path.cwd()`.
  - The tool `mahavishnu_plan_execution(limit: int = 10, bundle: str | None = None, needs: str | None = None, status: str | None = None, user_id: str | None = None) -> dict[str, Any]`.

- [ ] **Step 1: Write the failing e2e test**

  Create `tests/integration/test_mahavishnu_plan_execution_e2e.py`.

  **The file must live directly in `tests/integration/`, not in a
  subdirectory.** `scripts/audit_mcp_tool_e2e.py` sets
  `INTEGRATION_DIR = Path("tests") / "integration"` and looks for
  `test_{stem}_e2e.py` there **without recursing**. The five existing
  plan tools are baselined e2e gaps for exactly this reason: their tests
  live in `tests/integration/plan_index/`, one level too deep. A new tool
  is a *new* gap, and a new gap fails the gate — so this file must not
  repeat their placement mistake.

  `candidate_stems("mahavishnu_plan_execution")` is
  `("mahavishnu_plan_execution", "plan_execution")`, so either spelling of
  the file name satisfies the audit.

  The test must call the registered tool and assert a non-empty result —
  the audit rejects a file that asserts nothing:

  ```python
  async def test_the_execution_tool_returns_ranked_rows(repo_root: Path) -> None:
      server = FastMCP("test")
      register_plan_tools(
          server,
          store_provider=plan_tools_default_store_provider(),
          corpus_root_provider=lambda: repo_root,
      )
      result = await call_tool(server, "mahavishnu_plan_execution", {"limit": 5})
      assert result["ranked"]
      assert result["corpus"]["available"] is True
      assert all(row["needs"] for row in result["ranked"])
  ```

  Add the row-equality assertion alongside it, so the tool cannot drift
  from the tracked document:

  ```python
  async def test_the_tool_agrees_with_the_api(repo_root: Path) -> None:
      expected = build_execution_index(repo_root)
      result = await call_tool(server, "mahavishnu_plan_execution", {"limit": 5})
      assert result["ranked"] == [
          asdict(row) for row in expected.ranked[:5]
      ]
  ```

  Follow the call pattern of the existing
  `tests/integration/plan_index/test_plan_list_e2e.py` (which covers
  `mahavishnu_plan_list`) rather than inventing one — but put the new file
  at the `tests/integration/` root, as above.

- [ ] **Step 2: Run the test and watch it fail**

  Run: `pytest tests/integration/test_mahavishnu_plan_execution_e2e.py -q --no-cov`
  Expected: FAIL — the tool is not registered.

- [ ] **Step 3: Register the tool**

  In `plan_tools.py`, add the tool inside `register_plan_tools`, next to the
  existing five. It must:

  - be decorated with `@mcp.tool(name="mahavishnu_plan_execution")` and
    `@require_mcp_auth(rbac_manager=rbac_manager, required_permission=Permission.READ_PLAN_INDEX)`;
  - accept a trailing `user_id: str | None = None` — `require_mcp_auth`
    forwards **all** kwargs to the wrapped function, so without it an
    authenticated call raises `TypeError`;
  - run the corpus walk **off the event loop**. The walk forks git three
    ways and reads files synchronously; the repo rule is that I/O in the
    orchestration layer is async. Use `asyncio.get_running_loop().run_in_executor(None, ...)`;
  - **bound the walk.** `discover_records` shells out to git with no
    timeout, so a hung `git` would hang the MCP server's event loop
    indefinitely. Give the executor call a timeout (60 s is the
    wire-up contract's budget for an audit script) and return the "git
    could not list the tracked corpus" corpus state when it expires — the
    same answer the walk gives when git cannot answer;
  - return `{"corpus": {...}, "summary": {...}, "ranked": [...], "bundles": [...], "status": "ok"}`.

- [ ] **Step 4: Inject the corpus root in production**

  In `mahavishnu/mcp/bootstrap.py`, `_register_plan_tools` gains a
  `corpus_root_provider` that returns the repository root — resolved with
  `resolve_project_root()` from `mahavishnu/plan_index/cron_core.py`, which
  honours `MAHAVISHNU_PROJECT_ROOT`. **Do not** resolve it from
  `Path.cwd()`: the server's working directory is not the checkout in every
  launch configuration.

- [ ] **Step 5: Run the e2e test and watch it pass**

  Run: `pytest tests/integration/test_mahavishnu_plan_execution_e2e.py -q --no-cov`
  Expected: PASS.

- [ ] **Step 6: Add the tool to the registry and the served-surface fixture**

  In `mahavishnu/mcp/tool_versions.py`, add `mahavishnu_plan_execution` to
  the served names.

  In `tests/fixtures/mcp_surface/tools_list.json`, the file is a mapping of
  server name to that server's served tools:

  ```json
  {"servers": {"mahavishnu": {"tools": [...], "url": "..."}}}
  ```

  Add the name to the `servers.mahavishnu.tools` list — the mahavishnu
  entry holds 180 names today. **`scripts/check_mcp_tool_surface.py`
  reports drift in both directions** — a registry entry with no served
  tool, and a served tool with no registry entry, are both failures.

- [ ] **Step 7: Extend the auth-gate test**

  In `tests/unit/mcp/test_plan_tools_auth_gate.py`, add
  `"mahavishnu_plan_execution"` to the `TOOL_NAMES` tuple. Without it the
  gate keeps covering only the old five, and the tool's auth decoration goes
  unchecked.

- [ ] **Step 8: Run the surface gates**

  Run:
  `python scripts/check_mcp_tool_surface.py` and
  `python scripts/audit_mcp_tool_e2e.py --baseline docs/audit-inventory/mcp-tool-e2e-baseline.json`
  Expected: both exit 0.

- [ ] **Step 9: Run the auth-gate test**

  Run: `pytest tests/unit/mcp/test_plan_tools_auth_gate.py -q --no-cov`
  Expected: PASS.

- [ ] **Step 10: Commit**

  ```bash
  git add mahavishnu/mcp/tools/plan_tools.py mahavishnu/mcp/bootstrap.py \
    mahavishnu/mcp/tool_versions.py tests/fixtures/mcp_surface/tools_list.json \
    tests/unit/mcp/test_plan_tools_auth_gate.py \
    tests/integration/test_mahavishnu_plan_execution_e2e.py
  git commit -m "feat(mcp): the execution index is callable by an agent"
  ```

#### Integration Contract

- **Triggered from**: an MCP client calling
  `mcp__mahavishnu__mahavishnu_plan_execution`.
- **Returns to / updates**: nothing persistent — the tool returns
  `{corpus, summary, ranked, bundles}` and writes no state. Say so in the
  tool's docstring: it is a read-only advisory query.
- **Demonstrable by**:
  `pytest tests/integration/test_mahavishnu_plan_execution_e2e.py` — green,
  asserting a non-empty `ranked` list.
- **Rollback signal**: `python scripts/check_mcp_tool_surface.py` reports
  drift between the registry and the served surface, or
  `python scripts/audit_mcp_tool_e2e.py` reports the new tool as missing an
  e2e test.
- **Observability added**: the tool's payload carries the corpus state, so a
  caller that gets an empty ranking can tell "no corpus" from "nothing open".
- **Fulfils**: REQ-EXECIDX-009, REQ-EXECIDX-010, REQ-EXECIDX-011.

______________________________________________________________________

### Phase 5: The CLI command

**Goal:** You can read the ranking from a terminal.

**Tasks:** Task 5.

**Exit criteria:** `mahavishnu plan execution --limit 3` prints three ranked
rows with a Surface and a Needs; `--json` emits the same rows the tool
returns.

### Task 5: The CLI command

**Files:**

- Modify: `mahavishnu/cli/plan_cli.py`
- Modify: `tests/unit/cli/test_plan_cli.py` (the file exists and already
  covers `plan_cli`)

**Interfaces:**

- Consumes: `build_execution_index` (`api.py`), `render_markdown`
  (`render.py`)

- Produces: the command
  `mahavishnu plan execution [--limit N] [--bundle ID] [--needs TEXT] [--status STATUS] [--json|--markdown]`.

- [ ] **Step 1: Write the failing test**

  The command calls the same function the MCP tool calls, so the test
  exercises it with an injected root rather than shelling out:

  ```python
  def test_execution_prints_ranked_rows(repo_root: Path, capsys) -> None:
      result = runner().invoke(app, ["plan", "execution", "--limit", "3"])
      assert result.exit_code == 0
      assert "Surface" in result.output
      assert "Needs" in result.output
  ```

  If the CLI cannot take an injected root, add a
  `MAHAVISHNU_PROJECT_ROOT` override for the test rather than chdir-ing —
  the CLI's root resolution must match the tool's.

- [ ] **Step 2: Run the test and watch it fail**

  Run: `pytest tests/unit/cli/test_plan_cli.py -q --no-cov`
  Expected: FAIL — "No such command 'execution'".

- [ ] **Step 3: Implement the command**

  In `plan_cli.py`, add an `execution` command to `plan_app`. It calls
  `build_execution_index` with the same filters the MCP tool accepts and
  prints:

  - by default, the markdown the renderer produces for the filtered rows;
  - with `--json`, the same payload the MCP tool returns.

  When the corpus is unavailable, print the corpus reason and exit
  non-zero — **an empty ranking and "no corpus" must not look alike**.

- [ ] **Step 4: Run the test and watch it pass**

  Run: `pytest tests/unit/cli/test_plan_cli.py -q --no-cov`
  Expected: PASS.

- [ ] **Step 5: Check the command by hand**

  Run: `mahavishnu plan execution --limit 3`
  Expected: three numbered rows, each with a Surface and a Needs. Then:
  `mahavishnu plan execution --limit 3 --json` parses as JSON with a
  `ranked` array of length 3.

- [ ] **Step 6: Commit**

  ```bash
  git add mahavishnu/cli/plan_cli.py tests/unit/cli/test_plan_cli.py
  git commit -m "feat(cli): mahavishnu plan execution reads the ranking"
  ```

#### Integration Contract

- **Triggered from**: the `mahavishnu plan execution` CLI command.
- **Returns to / updates**: stdout only — no state. The command is a
  read-only query.
- **Demonstrable by**: `mahavishnu plan execution --limit 3` prints three
  rows; `mahavishnu plan execution --limit 3 --json` parses as JSON with a
  `ranked` array of length 3.
- **Rollback signal**: the command exits non-zero, or prints an empty
  `ranked` array against a corpus that has ranked rows.
- **Observability added**: the command prints the corpus state line when the
  corpus is unavailable, so an empty answer is never ambiguous.
- **Fulfils**: REQ-EXECIDX-009, REQ-EXECIDX-012.

______________________________________________________________________

### Phase 6: The landing and the gates

**Goal:** The tracked artifacts are regenerated and every gate is green; the
landing step the merge gate cannot perform is handed to the operator.

**Tasks:** Task 6.

**Exit criteria:** every command in the Validation Matrix passes; the
landing note names the operator's step.

### Task 6: The landing and the gates

**Files:**

- Modify: `docs/plans/EXECUTION_INDEX.md` (regenerated)
- Modify: `docs/plans/PLAN_INDEX.md` (regenerated)
- Modify: this plan file (its own status)

**Interfaces:**

- Consumes: every command in the Validation Matrix

- Produces: the regenerated tracked artifacts, and the operator's landing
  step.

- [ ] **Step 1: Regenerate both tracked indexes**

  Run:

  ```bash
  python scripts/regenerate_execution_index.py
  python scripts/regenerate_plan_index.py
  ```

  Expected: both write their files. The execution index's plan count is
  higher than it was before this plan (this plan is itself a document in
  the corpus).

- [ ] **Step 2: Run the full Validation Matrix**

  Run every command in section 7. Expected: each exits 0.

- [ ] **Step 3: Run the gate-relevant test suites**

  Run:

  ```bash
  pytest tests/unit/plan_execution_index/ tests/unit/plan_index/ \
    tests/unit/mcp/test_plan_tools_auth_gate.py \
    tests/integration/test_ci_gates.py \
    tests/integration/test_mahavishnu_plan_execution_e2e.py -q --no-cov
  ```

  Expected: PASS.

- [ ] **Step 4: Verify the corpus invariant on the live corpus**

  Run: `python scripts/regenerate_execution_index.py --check`
  Expected: exit 0. The document's summary line must satisfy
  `included + excluded + needs_evidence == total`; read the three numbers
  off the document and check the sum by hand once.

- [ ] **Step 5: Verify the Confidence column**

  Run:
  `grep -c '0.500 (rule — surface not named)' docs/plans/EXECUTION_INDEX.md`
  Expected: `0`. Every row's Confidence is `1.000 (rule)` unless the row has
  a pending blocker, in which case it is `0.500 (rule — 1 pending blocker)`
  or lower.

- [ ] **Step 6: Write the landing note**

  The merge gate refuses to referee a branch that changes the generator's
  inputs, and this plan changes them. The refusal is by design —
  `docs/decisions/2026-11-29-execution-index-gate-enforcement.md` §1b
  compares the trusted tree's copy of each input with the candidate tree's
  byte-wise, so the trusted generator and the candidate's generator are not
  the same program, and it names the remedy: **"land the generator change
  on the target branch first, then rebase."**

  The consequence for this plan: the implementation lands on a branch
  carrying the code, the widened corpus and the regenerated index; the
  pipeline refuses to merge it; and **the operator lands it on `main` by a
  path that does not run the pipeline's stage 3**. `main` is self-consistent
  afterwards, because the branch carries the index regenerated under the
  new rules.

  There is no separate artifact-only stage. Subsequent branches merge
  normally, because the trusted tree's generator now equals the
  candidate's.

  Record this in the plan's "Implementation status" section, or in the
  commit message for the final commit — **wherever the operator will
  actually read it.**

- [ ] **Step 7: Commit**

  ```bash
  git add docs/plans/EXECUTION_INDEX.md docs/plans/PLAN_INDEX.md \
    docs/plans/2026-11-30-execution-index-consumable-surface.md
  git commit -m "chore(index): regenerate the tracked indexes"
  ```

- [ ] **Step 8: Record the feature's lifecycle state**

  `docs/decisions/wire-up-contract.md` rule 4 requires every feature to
  carry a `{built, wired, adopted}` state in
  `docs/feature-tracking/<slug>.md`. Create
  `docs/feature-tracking/execution-index-consumable-surface.md` from
  `docs/feature-tracking/TEMPLATE.md`, with `status: wired` — the code and
  the CLI command are wired; adoption is the operator's call, not the
  implementer's.

  Note that this file joins the corpus in Task 2: it carries
  `status: wired`, which the scope table maps to `complete`, so it is
  excluded from the ranking as a closed status. That is correct — a wired
  feature is not open work.

  The contract also asks for a one-line state summary in Session-Buddy
  via `mcp__session-buddy__session_buddy_store_reflection` with tags
  `["feature-tracking", "<slug>", "wire-up-state"]`. Ask the operator
  before writing to Session-Buddy: it is a write outside this repository.

- [ ] **Step 9: Hand the landing to the operator**

  Say plainly in the session's closing message: the branch changes the
  generator, the pipeline will refuse it, and the operator lands it. Name
  the exact command the operator runs and what "landed" looks like
  (`python scripts/regenerate_execution_index.py --check` exits 0 on
  `main`).

## Implementation status

**All six tasks shipped on 2026-11-30**, on the branch
`feat/execution-index-consumable`.

| Task | Commit | What landed |
|---|---|---|
| 1 | `70dd7af91` | The Surface column became the *shape* of the work, and a new Needs column states the capability the reader must supply. The surface catalogue is **deleted** — with no column left to report its absence it had no consumer, and deleting it also removed `tool_versions.py` from the merge gate's protected input set. |
| 2 | `af225b55d` | The corpus covers `docs/feature-tracking/` as a third store, and `CORPUS_DIR_NAMES` is declared once and drives the walk, the pathspec and the disclosure. |
| 3 | `b306cd281` | One implementation: `mahavishnu/plan_execution_index/api.py::build_execution_index`. The generator is now a caller, not the thing that knows how to build it. |
| 4 | `fa7c35949` | `mcp__mahavishnu__mahavishnu_plan_execution` — gated by `Permission.READ_PLAN_INDEX`, the corpus walk off the event loop and bounded at 60 s. |
| 5 | `10f281d25` | `mahavishnu plan execution [--limit N] [--bundle ID] [--needs TEXT] [--status STATUS] [--json \| --markdown]`. |
| 6 | `03b912313` | Both tracked indexes regenerated, the validation matrix run, and the feature-tracking record written. |

**The branch was rebased onto `main` after `main` moved** (two commits:
a size-aware pool selector and the gate's formatting churn). Both added
a plan to the corpus, so the tracked index was regenerated again on top
of them. The rebase's only conflicts were in *generated* files, and each
was resolved by regenerating rather than by merging.

**`main` then moved three more times** while the branch was in review —
a feature-tracking commit, an ingest-quality commit, and a new plan —
each adding to the corpus. The landing was therefore prepared against
`main`'s final tip rather than by rebasing the branch again, and the
tracked index was regenerated in the merged tree. **The live counts are
in `docs/plans/EXECUTION_INDEX.md`** — as of 2026-12-05, 49 ranked plans
over 137 corpus documents. A count written here is a count that rots:
the corpus grows under it, and nothing in this plan keeps it in step.

### The landing

**This branch changes the generator's inputs, so the merge pipeline will
refuse it.** That refusal is by design:
`docs/decisions/2026-11-29-execution-index-gate-enforcement.md` §1b
compares the trusted tree's copy of each generator input with the
candidate tree's byte-wise, so the trusted generator and the candidate's
generator would not be the same program. §1b names the remedy: *"land the
generator change on the target branch first, then rebase."*

**Landed on 2026-12-01** as `644a04f61` — one commit on `main`, parent
`589f3bec8`. It was prepared in a worktree: the branch was squash-merged
onto `main`'s tip there, the two conflicted *generated* files were
regenerated rather than merged, and the result was fast-forwarded onto
`main`. That path rewrites no history and touches no file another
session had staged.

`main` is self-consistent afterwards, because the branch carries the
index regenerated under the new rules. There is no separate
artifact-only stage: subsequent branches merge normally, because the
trusted tree's generator then equals the candidate's.

**"Landed" looks like this**: on `main`,
`python scripts/regenerate_execution_index.py --check` exits 0, and
`mahavishnu_plan_execution` is mounted by the server bootstrap.

**Verified on `main` after the landing** (2026-12-01): both index `--check`
gates exit 0; the eight gates of the validation matrix pass; the CLI
answers a ranked view with a corpus count beside it; and the tool
payload carries `surface`, `needs` and `confidence: 1.0`. The corpus
count in that answer was 45 rows over 132 documents; the live counts
are in `docs/plans/EXECUTION_INDEX.md`.

**The running MCP server serves the tool** after a restart: the launchd
job was restarted on 2026-12-01, and the server advertised **181**
tools — the new one among them — against the fleet's **180** on
2026-12-05. Its auth gate is fail-closed, so it answers only for a
principal carrying `read_plan_index`. The CLI entry point has no such
gate.

### The plan-index surfaces are not reachable by name alone

**REQ-EXECIDX-014** (added 2026-12-03): the ranking says what the
control plane believes should be worked on next. Every other permission
in this codebase is satisfied by an identity the *caller* supplies —
`AuthContextMiddleware` reads `user_id` from the tool-call arguments,
and `require_mcp_auth`'s own docstring says the RBAC check "is not by
itself an identity proof … a caller that names an existing user id
would pass it." A name is not a credential.

Three facts made that concrete:

1. **`RBACManager` keeps its users in memory.** `self.users` is a plain
   dict (`mahavishnu/core/permissions.py:79`) with no store behind it,
   so a principal minted through `mahavishnu_create_user` is gone when
   the process ends.
2. **`mahavishnu_create_user` was a privilege-escalation path.** It
   carried no auth gate at all, and its only authorization check sat
   inside `if user_id_caller:` — a parameter that defaults to `None`. A
   caller that omitted it could mint a principal with *any* registered
   role, `admin` included. It was removed from the MCP surface on
   2026-12-04; user provisioning is now the CLI
   (`mahavishnu user create`), which runs where the caller already
   holds full trust. See
   `docs/decisions/2026-12-04-verified-identity-channel.md`.
3. **`admin` carries every permission** (`list(Permission) + …`), so it
   carries `read_plan_index` too.

So a name was never going to be a boundary. The change makes it one:

- A new `plan_reader` role carries exactly `READ_PLAN_INDEX`, and a
  principal with it is registered **at startup**
  (`_register_plan_reader_user`), so it exists after every restart —
  the same shape as the internal service principal.
- A shared credential (`MAHAVISHNU_FLEET_CREDENTIAL`, in
  `~/.config/secrets.env` for the server and in the shell environment
  for the fleet) is presented in the `Authorization` header and
  verified with `hmac.compare_digest`.
- The gate requires that credential for `READ_PLAN_INDEX`
  **on top of** the RBAC check, for *every* principal — so a
  self-minted `admin` still cannot read the ranking without the secret.

The RBAC check stays the primary gate: it runs first, so "no such
permission" still answers `PERMISSION_DENIED` and a broken RBAC still
fails closed the way it did. The credential is an additional layer, and
its refusal is a distinct error code — `AUTH_CREDENTIAL_REQUIRED` —
so a caller can tell "you may not" from "you did not prove it".

**This changed a pinned contract.** The tests that assert "RBAC allows
⇒ the tool runs" for `READ_PLAN_INDEX` were asserting the old rule;
they now present the credential, and the generic decorator contract is
pinned against a permission that has no credential requirement.

**Verified over the wire on 2026-12-03**, against a restarted server
whose health check answered 200: a plan-index call with no credential
was refused; the same call with the credential answered `status: ok`
with three ranked rows and `corpus.available: true`; and
`discover_tools` — which needs no credential — still answered without
one, so the requirement has no blast radius beyond the plan-index
surfaces.

**The refusal code moved on 2026-12-05.** The identity channel is now
verified, so a request that presents no credential is refused with
`AUTH_IDENTITY_UNVERIFIED` — the identity could not be verified — and
never reaches the fleet-credential check that answers
`AUTH_CREDENTIAL_REQUIRED`. The observation above is dated, so it
records what the server answered that day.

The credential is installed in `~/.config/secrets.env` (server) and
`~/.zshenv` (fleet), the same 43-character value in both. The
`Authorization` header that carries it lives in the **local** MCP scope
(`~/.claude.json`), not in the tracked `.mcp.json`: the repository's
remote is public, and the tracked file would publish the
credential-bearing rule to it. A Claude Code restart is needed for the
fleet's client to pick that entry up; until then the client connects
without the header and the plan-index surfaces refuse.

### Deviations from this plan

1. **The corpus numbers in Part 3 were wrong, and the plan was corrected
   before implementation.** `kind: audit` adds **0** rows (both audit
   documents are `status: complete`, and the scope check reads the status
   before the kind), and `docs/feature-tracking/` adds **4**, not 6 —
   `dispatch-to-pool` is `role: superseded` and `cloud-worker-decision` is
   `role: decision`. The corpus therefore moved 33 → 37 rows, and this
   plan's own document took it to 38 while it was still `active`; the
   count at the landing was **38**, because this plan moved to
   `complete` in Task 6 (deviation 5) and a closed plan is not open work.
   The live count is in `docs/plans/EXECUTION_INDEX.md`.
2. **The API grew a `None` root and a public `unavailable_result`.** The
   tool has to answer "there is no corpus here" without walking, and the
   CLI has to answer it too — so the unavailable state is one
   implementation in `api.py` rather than two.
3. **The e2e harness was extracted.** The execution-index e2e test has to
   sit at the `tests/integration/` root, because
   `scripts/audit_mcp_tool_e2e.py` does not recurse. The permissive RBAC
   fake and the envelope-unwrapping call helper therefore moved out of
   `tests/integration/plan_index/conftest.py` into
   `tests/integration/mcp_tool_harness.py`, which both suites import —
   one implementation of "build a server, call a tool, unwrap the
   envelope".
4. **`docs/mcp/MCP_TOOLS_*.md` were not updated.** Neither document
   describes the plan-tool family at all — the five existing tools are
   absent too — so the new tool adds no new inconsistency. Those
   documents have no generator behind them and still need the manual
   attention `tool_versions.py` got.
5. **The plan's own status is `complete`, not `active`.** The
   implementation is done; the outstanding operator step is recorded
   above, in `docs/feature-tracking/execution-index-consumable-surface.md`
   under "Blocker", and in the session's closing message — not by
   leaving a finished plan in the ranking as if it were open work.
6. **The index was regenerated *after* the new corpus member was
   tracked.** The corpus is what git tracks — `git ls-files`, not the
   filesystem — so a brand-new document is invisible to the generator
   until it is in the index. Regenerating before staging the new
   feature-tracking file produced a document whose corpus count was
   short by one, and committing that would have left the tracked
   document stale against the tree it was committed with. The file was
   staged, the index regenerated, and everything committed together: the
   committed tree and the committed document agree, because
   `git ls-files` reads the same index the generator read.

### The review round

Two reviewers read the finished branch — one for **error handling and
silent failures**, one for **correctness against this plan and the
spec**. Both found real gaps. Every finding below was verified against
the code before anything was changed, and every one that is listed as
fixed was fixed and re-verified.

**Fixed, and the one that mattered most:**

1. **The generator wrote an empty index over a real one, and exited 0.**
   The generator is the only thing that writes the tracked document, and
   it ignored `corpus.available` — so a corpus it could not read (git
   missing, git timing out, the wrong `--repo-root`) rendered "Corpus
   documents: 0 / Ranked plans: 0", overwrote a document describing 121
   documents, and reported success. The `--check` mode said "current"
   about the truncated document, so the CI gate and the merge gate both
   went green on it. Both reviewers found it independently. The CLI and
   the MCP tool checked the corpus state; the generator did not. It now
   refuses with exit 2 and writes nothing.

2. **"The corpus is empty" was inferred from two independent git forks.**
   The walk forks git; the state was then decided by a *second* fork.
   When the first failed and the second succeeded, the corpus was
   reported as genuinely empty — for a repository holding 38 open plans.
   Now one fork answers both, and its answer travels with the records.

3. **The Reason column could contradict the Confidence cell in the same
   row.** Confidence and the pending-blocker count came from the
   *resolutions*; the Reason's "blocked by N pending plans" clause came
   from the *graph*, which is closed over the ranked set. A plan waiting
   on an unranked plan would have said "no pending blockers" beside
   "1 pending blocker". Latent for the current corpus — no member
   triggers it — and now fixed at the source.

4. **The disclosure line did not name the corpus the walk read.** The
   walk and the pathspec came from `CORPUS_DIR_NAMES`; the disclosure
   line came from a module default. A caller passing a narrower corpus
   would have been told three stores were searched when one was.

5. **No `REQ-EXECIDX-*` marker existed in any code file.** The plan's
   Global Constraints require one per requirement, and
   `audit_requirements.py` reads them — but the audit only passed
   because this plan's status is `complete`, and a closed plan's
   requirements are skipped. Reopening the plan would have reported 13
   orphans. The markers are in place, and the audit with the plan
   reopened reports **0 orphans**.

6. **The CLI's numbers did not reconcile.** "Corpus documents: 121"
   beside "Ranked plans: 3" reads as "three plans are open". The view
   now says "Ranked plans: 3 (of 38 in the corpus)".

**Also fixed:** the corpus's own root is now reported when a *later*
repository in a fleet view fails (it used to report the first); the MCP
payload says `degraded` for an unreadable corpus instead of `ok`; the
walk runs in a private executor, so a timed-out walk cannot exhaust the
server's shared pool; a negative `--limit` no longer prints every row.

**Guards added**, each of which fails if its defect returns: the
generator refuses an unreadable corpus (write *and* check); the empty
corpus is available and empty; the CLI's `--json` payload *is* the
API's payload; the walk's timeout answers with the unreadable-corpus
state; the tool answers the git-failure state; the Reason and the
Confidence agree; the registry guard forbids the whole `pools` package
rather than one module of it.

### The validation matrix, run on 2026-11-30

| Command | Result |
|---|---|
| `python scripts/regenerate_execution_index.py --check` | exit 0 |
| `python scripts/regenerate_plan_index.py --check` | exit 0 |
| `python scripts/audit_plan_index.py` | exit 0 |
| `python scripts/audit_requirements.py` | exit 0 — 0 orphans, 0 phantoms, 0 `REQ-EXECIDX` findings |
| `python scripts/audit_mcp_tool_e2e.py --baseline …` | exit 0 — 181 registered, 6 covered, **0 new gaps** |
| `python scripts/check_mcp_tool_surface.py --fixture …` | exit 0 — no drift |
| `python scripts/audit_orphans.py --baseline …` | exit 0 |
| `pytest tests/unit/plan_execution_index/ tests/unit/plan_index/ tests/unit/mcp/test_plan_tools_auth_gate.py` | 547 passed |
| `pytest tests/integration/test_ci_gates.py tests/integration/test_mahavishnu_plan_execution_e2e.py` | 17 passed, 1 failed — **the failure is a worktree artifact, not this change** (see below) |
| `mahavishnu plan execution --limit 3` | three rows, each with a Surface and a Needs |

**The one failing row, and why it is not this change.**
`tests/integration/test_ci_gates.py::test_audit_doc_drift_gate` fails in a
git worktree with three findings: `.git/HEAD` (twice) and
`mahavishnu/.git/hooks/`. In a worktree `.git` is a **file**, so those
paths do not resolve. The same gate, with the same baseline, run in the
main checkout reports **0 errors and exit 0**. The real merge runs the
gate from the trusted root, where it passes.

#### Integration Contract

- **Triggered from**: the SessionEnd hook or the operator running
  `python -m mahavishnu.core.merge_to_main`.
- **Returns to / updates**: `docs/plans/EXECUTION_INDEX.md` and
  `docs/plans/PLAN_INDEX.md`, both regenerated from the corpus.
- **Demonstrable by**: `python scripts/regenerate_execution_index.py --check`
  exits 0 and `python scripts/regenerate_plan_index.py --check` exits 0, on
  `main` after the landing.
- **Rollback signal**: the merge pipeline prints *"this branch changes the
  generator … so the trusted generator cannot referee its index"*.
- **Observability added**: the generator prints its plan and bundle counts
  on every write, so a regeneration is visible in the shell.
- **Fulfils**: REQ-EXECIDX-013.

______________________________________________________________________

## 6. Required Code Changes

**`mahavishnu/plan_execution_index/`**

- [ ] `surfaces.py` — rewritten. `ExecutionSurface` gains the shape
  vocabulary; `SurfaceRecommendation` becomes `Requirement`;
  `recommend_surface` becomes `recommend_requirement`; the catalogue
  and its three readers are deleted.
- [ ] `facts.py` — `PlanFacts` gains `store`.
- [ ] `ranking.py` — `derive_priority` reads the mapped status;
  `confidence_for` loses `surface_named`; `PlanRecommendation` loses
  `surface_detail` and `surface_reason`, gains `needs`.
- [ ] `index.py` — `build_index` loses `catalog`; `ExecutionIndex` loses
  `catalog`; the `surface_unconfident` signal is deleted.
- [ ] `render.py` — the table becomes Surface / Needs; the Detail column and
  the "surface not named" note are deleted; the legend is rewritten.
- [ ] `scope.py` — `CORPUS_DIRECTORIES` becomes `CORPUS_DIR_NAMES` plus a
  derived label form; `scope_summary_lines` takes the corpus.
- [ ] `api.py` — **new**. `build_execution_index()` and its result types.
- [ ] `__init__.py` — the exports follow the new names.

**`mahavishnu/plan_index/`**

- [ ] `cron_core.py` — `discover_records` and `_iter_plan_documents` take
  `corpus_dirs`; the git pathspec is derived from it.

**`mahavishnu/core/`**

- [ ] `merge_to_main.py` — `mcp/tool_versions.py` leaves
  `GENERATOR_INPUT_FILES`.

**`mahavishnu/mcp/`**

- [ ] `tools/plan_tools.py` — the new tool and its provider.
- [ ] `tool_versions.py` — the new tool's name.
- [ ] `bootstrap.py` — the corpus-root provider is injected.

**`mahavishnu/cli/`**

- [ ] `plan_cli.py` — the `execution` command.

**`scripts/`**

- [ ] `regenerate_execution_index.py` — becomes a caller of
  `build_execution_index()`.

**`docs/`**

- [ ] `feature-tracking/TEMPLATE.md` — a resolvable status and
  `kind: template`.
- [ ] `plans/EXECUTION_INDEX.md`, `plans/PLAN_INDEX.md` — regenerated.

## 7. Validation Matrix

| Command | Expected outcome | Evidence location |
|---|---|---|
| `python scripts/regenerate_execution_index.py --check` | exit 0 | stdout |
| `python scripts/regenerate_plan_index.py --check` | exit 0 | stdout |
| `python scripts/audit_plan_index.py` | paths consistent | stdout |
| `python scripts/audit_requirements.py` | no phantom or orphan ids | stdout |
| `python scripts/audit_mcp_tool_e2e.py --baseline docs/audit-inventory/mcp-tool-e2e-baseline.json` | exit 0 | stdout |
| `python scripts/check_mcp_tool_surface.py` | no drift | stdout |
| `python scripts/audit_orphans.py --baseline docs/audit-inventory/orphan-baseline.json` | exit 0 | stdout |
| `pytest tests/unit/plan_execution_index/ tests/unit/plan_index/ tests/unit/mcp/test_plan_tools_auth_gate.py` | green | pytest |
| `pytest tests/integration/test_ci_gates.py tests/integration/test_mahavishnu_plan_execution_e2e.py` | green | pytest |
| `mahavishnu plan execution --limit 3` | three rows, each with Surface and Needs | stdout |

## 8. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| The requirement rule's wording is vague, so Needs says the same thing for every row | medium | Task 1's tests assert distinct Needs strings for the five branches, and the feature table's two rows |
| Removing the catalogue breaks a consumer outside `mahavishnu/` | low | Task 1 step 1 greps the whole repo for the deleted symbols before deleting them |
| The widened corpus makes the ranking noisy with feature rows | medium | The four rows are stated in the spec's measured result; the Needs strings distinguish them from plans |
| The tool's answer drifts from the tracked document | medium | Task 3's date-normalised equality test; Task 4's row-equality test |
| The plan index's corpus changes as a side effect | medium | `corpus_dirs` defaults to `("plans", "specs")`; Task 2 asserts `regenerate_plan_index.py --check` still exits 0 |
| The merge gate refuses the branch and the work stalls | high | Phase 6 hands the landing to the operator explicitly, with the decision record cited |
| A new tool breaks the served-surface fixture | medium | Task 4 updates both the registry and `tests/fixtures/mcp_surface/tools_list.json` |
| The tracked document's table shape changes and something downstream parses it | low | The Detail column is removed. The only reader of that table is `tests/unit/plan_execution_index/test_index_document.py`, which parses it — Task 1 step 15 updates it. No other consumer parses the document; the corpus and the index are separate files with separate readers |
| The new e2e test lands one directory too deep, and the audit keeps reporting a gap | medium | Task 4 step 1 names the exact directory and says why: `scripts/audit_mcp_tool_e2e.py` scans `tests/integration/` without recursing, and the five existing plan tools are baselined gaps for exactly this reason |

## 9. Decision Rule

This plan is done when all ten Validation Matrix commands pass on `main`
after the landing, **and** the tracked document's rows each carry a
non-empty Needs, **and** the corpus invariant holds
(`included + excluded + needs_evidence == total`).

If scope pressure forces a cut, cut in this order:

1. **Cut the CLI command (Phase 5).** The MCP tool is the surface an agent
   consumes and the one the fleet can reach; the CLI is a convenience. The
   plan index's `plan list`/`show` commands remain available.
2. **Cut the corpus widening (Phase 2).** It adds four rows and a corpus
   parameter; the semantics change (Phase 1) and the callable surface
   (Phase 3) are independent of it.
3. **Never cut Phase 1's catalogue removal.** Leaving the catalogue in place
   keeps the machine-dependence, keeps `tool_versions.py` in the gate's
   protected set, and leaves the Confidence column capped at 0.500 — the
   defect this plan exists to close.

______________________________________________________________________

## References

- `docs/specs/2026-11-30-execution-index-consumable-surface-design.md` — the
  design this plan implements.
- `docs/plans/2026-11-23-execution-index.md` — the plan that shipped the
  subsystem.
- `docs/audit-inventory/2026-11-29-execution-index-audit.md` — the audit
  whose findings this plan closes.
- `docs/decisions/2026-11-29-execution-index-gate-enforcement.md` — the
  gate, the trust boundary, and the landing remedy (§1b) and the
  machine-dependence note (§1c).
- `docs/decisions/wire-up-contract.md` — the policy the Integration Contract
  blocks implement.
- `docs/schemas/document-frontmatter-v1.md` — the status, role and kind
  vocabularies.
- `docs/plans/TEMPLATE.md` — the plan template this plan follows.
