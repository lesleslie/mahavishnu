---
status: complete
role: superseded
kind: decision
date: 2026-12-12
last_reviewed: 2026-12-23
superseded_by: docs/decisions/2026-10-03-trunk-based-agent-review.md
blocks_on: []
topic: trunk-based-agent-review
title: "The execution-index generator's direct commit is the one exception to the ensemble-review workflow"
related:
  - docs/decisions/2026-10-03-trunk-based-agent-review.md
  - docs/decisions/2026-12-11-pax-main-harness-adoption.md
  - docs/plans/2026-12-11-pax-main-harness-and-review-economics.md
---

# The execution-index generator's direct commit is the one exception to the ensemble-review workflow

> **Superseded (2026-12-23)** by `docs/decisions/2026-10-03-trunk-based-agent-review.md`: B6 landed on `main` at `0a239c065`, so the pipeline now compares against the committed generator and the exception has expired per its own revisit trigger. The workflow stands unqualified again.

## Context

The trunk-based agent-review workflow
(`docs/decisions/2026-10-03-trunk-based-agent-review.md`) is this
repository's canonical merge path: a worker commits on an ephemeral
branch, an AI ensemble reviews the change, `crackerjack run -v -f` gates
it, and the branch is squash-merged to `main`. Every code change has
gone that way.

Phase B6 of
`docs/plans/2026-12-11-pax-main-harness-and-review-economics.md` cannot.
It changes the execution-index generator itself, and the merge
pipeline's stage 3 protects the generator's inputs:
`GENERATOR_INPUT_DIRS` (in `mahavishnu/core/merge_to_main.py`) covers
`mahavishnu/plan_execution_index/` and `mahavishnu/plan_index/`, and
`GENERATOR_INPUT_FILES` covers `scripts/regenerate_execution_index.py`
and `mahavishnu/core/task_ordering.py`. When a candidate's generator
inputs differ from the trusted checkout, stage 3 refuses and says "Land
the generator change on the target branch first, then rebase" — a
remediation no single commit can satisfy, because the commit that
changes the generator is the one the gate refuses. There is no bypass
flag; `--no-crackerjack` keeps the check.

So the route the operator chose on 2026-12-11 commits the generator, its
inputs and the regenerated `docs/plans/EXECUTION_INDEX.md` directly to
`main`, and a **fresh branch** then carries the specs and the test files
through the normal pipeline: no generator input differs from the trusted
checkout there, so stage 3 has nothing to refuse.

Until this record, that exception lived only in the plan's phase text,
while the workflow decision stayed canonical and unqualified — a
canonical decision and the plan describing the merge path differently.
This record is the workflow's amendment, and it is the only clause the
workflow carries.

## Decision

**The execution-index generator and its inputs are the one exception to
the ensemble-review workflow.** Six things follow from that, and they
are the whole of it.

1. **Scope.** The exception covers the execution-index generator and its
   inputs only: `mahavishnu/plan_execution_index/`,
   `mahavishnu/plan_index/`, `scripts/regenerate_execution_index.py`,
   `mahavishnu/core/task_ordering.py`, and the regenerated
   `docs/plans/EXECUTION_INDEX.md`. It does **not** extend to any other
   code, however closely that code is related to the index: a change to
   the index's consumers, to the MCP envelope it feeds, or to the plan
   corpus the index reads is an ordinary branch and gets the ordinary
   review.
   **The regenerated `docs/plans/PLAN_INDEX.md` travels with the
   regenerated execution index**, and the reason is mechanical: the plan
   index renders the execution index's date stamp
   (`mahavishnu/plan_execution_index/index.py:139` stamps it from the UTC
   clock, and `docs/plans/PLAN_INDEX.md` lists that stamp). The two
   generated documents are therefore coupled, and a direct commit that
   carries one and omits the other leaves the tracked plan index stale
   against its own corpus — the next `regenerate_plan_index.py --check`
   fails, and the gate's `plan_index_sync` phase writes the corrected
   plan index into the tree, leaving it dirty. Both belong to the
   direct commit.
2. **Why the operator chose it.** A branch that changes the generator
   cannot pass stage 3's generator check, and the check is there to stop
   a candidate from rendering an index the trusted checkout would not
   produce. Committing the generator first is what makes the later
   branch passable; the route exists to resolve that deadlock, not to
   route around review in general.
3. **What verifies the direct commit.** Three things, and the gate is
   only one of them: the gate's static checks (`crackerjack run -v -f`),
   the index's own tests (`pytest tests/unit/plan_execution_index`), and
   the index check (`python scripts/regenerate_execution_index.py --check`). The gate's static checks do not run the index's own tests, so the test run is
   what exercises the change; the gate alone would not be sufficient.
   **And the direct commit carries the gate's output, not the tree as it
   was before the gate ran.** The gate's fast hooks mutate the tree they
   validate, so a direct commit that omits what the gate rewrote leaves
   the tracked files in a form the repo's own formatters disagree with.
   The procedure for knowing *what* the gate will rewrite — a snapshot
   test over the changed files, and the rule that a formatter's output
   is the repo's canonical form — is in
   `docs/decisions/2026-12-13-merge-execution-procedure.md`, and it
   applies to this route unchanged.
4. **Who takes the path.** The operator takes it, as a deliberate commit
   to `main`. The SessionEnd hook
   (`.claude/hooks/agent-merge-on-end.py`) and the
   `mahavishnu_merge_to_main` MCP tool **never** take it: both drive the
   workflow's own stages, and neither has a route that lands a
   generator change on `main`. An unattended session end therefore
   cannot produce this commit.
5. **No standing hole.** The exception is reviewed with the plan's other
   phases, in the plan's own review, and it does not survive the plan.
   Once the generator change has landed and the pipeline compares
   against it, there is no route left that needs the exception, and this
   record is superseded.
6. **The workflow is otherwise unchanged.** Every other code change —
   every phase of every plan — goes through branch, ensemble review,
   `crackerjack run -v -f`, and squash-merge. This record adds a clause
   to that decision; it does not amend it.

## Cross-references

- **The decision this amends:**
  `docs/decisions/2026-10-03-trunk-based-agent-review.md` — the
  trunk-based agent-review workflow; amended to point at this record as
  the one exception.
- **The plan that needs the exception:**
  `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md` —
  Phase B6 states the route and points at this record; §3 names it.
- **The stage-3 check that forces it:**
  `mahavishnu/core/merge_to_main.py` — `GENERATOR_INPUT_DIRS` and
  `GENERATOR_INPUT_FILES`.
- **The gate:**
  `docs/decisions/2026-10-03-mainautopush.md` — the merge gate's exact
  invocation, `crackerjack run -v -f`.
- **The execution procedure:**
  `docs/decisions/2026-12-13-merge-execution-procedure.md` — where the
  pipeline is invoked from, what to do with the tree the gate leaves
  behind, and why a generated index's date stamp is not drift.

## Revisit triggers

| Rule | What would change it |
|---|---|
| The exception is scoped to the generator and its inputs | A second change of the same kind — a generator whose stage-3 check cannot be satisfied — would need its own record, not an extension of this one |
| The direct commit is verified by the gate, the index's tests and the index check | The gate's test behaviour changes, or the index's own tests stop covering the changed generator |
| The regenerated plan index travels with the regenerated execution index | The plan index stops rendering the execution index's date stamp, or the generator stops stamping the clock |
| The SessionEnd hook and the MCP tool never take the path | Either surface grows a route that lands a generator change on `main` |
| The exception does not survive the plan | B6 lands, and the pipeline compares against the committed generator |
