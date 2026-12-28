---
status: complete
role: canonical
topic: worktree-cohort-consolidation
date: 2026-12-18
last_reviewed: 2026-12-28
owner: operator
scope: mahavishnu — the co-located worktree cohort, and the pre-push consolidation gate that reads it
authorization: authorized
---

# Consolidate the co-located worktree cohort, and fix the gate's false positives

**Date**: 2026-12-18

> **Status: complete (2026-12-28).** The gate false-positive fix landed
> (`2256cd38b`, `f78840090`); `_run_consolidation_gate` reports clear on
> the 2026-12-28 cohort; 12 of the 16 listed branches have merged into
> local `main`. The inventory is now stale — 151 directories / 154
> registered worktrees sit under the cohort path (242 git worktrees
> total) — and the remaining prune/accounting work is carried forward to
> `docs/plans/2026-12-27-treehouse-inspired-worktree-pool.md`. Branch rows
> in §5 are historical. Where §5 asks to land
> `fix/execution-index-honest-ranking`, the pax-main-harness Progress Note
> (2026-12-23) records that branch as stale/superseded — do not act on the
> row.
>
> **2026-12-19 note — re-scan before executing this plan.** The
> 2026-12-18 inventory is stale: several branches listed in §5 have since
> merged into local `main` (e.g. `chore/plan-index-status-sync`,
> `feat/review-economics`, `docs/task17-retire-clai`,
> `docs/pax-only-direction`, `fix/execution-index-honest-ranking`,
> `fix/fleetstd-oneiric-floor`), and the pre-push gate passed at
> `3f586d12a` with zero hold-backs
> (`docs/plans/2026-12-19-fresh-session-handoff.md`). Run
> `git worktree list` and `git log origin/main..main` before acting on
> the table.
>
> **Operator decision 2026-12-24.** Authorization granted
> (`authorization: authorized`) after a fresh worktree re-scan: fix the
> gate's false positives, execute the proposed order in §6, and prune
> merged worktrees as they land. Integration branch #1
> (`integration/fanout-2026-12-18-1-mergeable`, with the two branches it
> carries) is **held** for a separate operator decision and is not covered
> by this authorization.

## 1. Outcome

Every co-located worktree in `~/.local/state/mahavishnu/worktrees/mahavishnu/`
is either merged into local `main`, pruned, or recorded as deliberately
held. The pre-push consolidation gate holds a push back only for a
sibling that genuinely has unmerged commits.

## 2. Why now

The pre-push consolidation gate
(`docs/decisions/2026-10-13-prepushconsolidationgate.md`) holds a push
back when any co-located sibling worktree has unmerged commits. It has
been doing so continuously: the fleet's push to `origin/main` has been
blocked while sixteen branches sit unmerged, and the gate's own remedy
— *consolidate the cohort* — has not been run.

The strategy is written down. It is
`docs/decisions/2026-10-13-prepushconsolidationgate.md` §"Re-evaluation
strategy": a sibling passes when it is merged, pruned, mid-review, or
abandoned, and the gate re-reads sibling state at every push. The
tooling exists (`mahavishnu worktree prune-merged`,
`prune-abandoned`, `prune-stale-metadata`, `safety-status`, `scan`).
What is missing is the execution, and a record of *which* work is
outstanding and *why*.

## 3. The measured state (2026-12-18)

Fifty-two sibling directories sit under
`~/.local/state/mahavishnu/worktrees/mahavishnu/`. Mirroring
`_check_sibling_worktree_state` (`mahavishnu/core/merge_to_main.py`)
exactly:

| | count |
|---|---|
| Siblings examined | 52 |
| Would hold the push back | **20** |
| — branches with unmerged commits | 16 |
| — **false positives** (§4) | 4 |
| Pass | 32 (2 pruned, 30 merged) |

**Uncommitted changes do not hold a push back.** The gate asks whether
a sibling's *commits* are in local `main`; it does not look at the
working tree. Eleven siblings are dirty, and none of that is what the
gate sees. Do not conflate the two counts.

## 4. The gate's false positives

Four of the twenty hold-backs are not real: the directories `docs`,
`feat`, `fix` and `test`. They are not git repositories at all — they
are *container* directories holding real worktrees inside them
(`docs/fleet-standardisation-blocker1`,
`fix/execution-index-followups`, `test/merge-fail-closed-arms`, …).

The gate's prune check is a **substring** test against the raw
`git worktree list --porcelain` text:

```python
if str(sibling_path.resolve()) not in worktree_list_output:
    return None  # pruned
```

`…/worktrees/mahavishnu/docs` is a substring of
`…/worktrees/mahavishnu/docs/fleet-standardisation-blocker1`, so the
gate concludes that `docs` is a live worktree, runs `git rev-parse` in
it, gets *"not a git repository"*, and holds the push back with
*"cannot determine branch HEAD"*.

**The fix**: parse the porcelain output into a set of paths and test
membership. The porcelain format emits one `worktree <path>` line per
worktree; the set is the authoritative list.

**This is a false positive that never clears.** Container directories
are a persistent part of the layout, so as long as any worktree lives
inside one, these four entries hold back *every* push on this machine,
for a reason that is not true. Fix it before the cohort is consolidated,
so the gate's report says what it means.

## 5. The sixteen branches, and what each needs

Ordered by size. "Owning plan" is the plan that already owns the work,
where one does.

| # | Branch | Commits | Work | Owning plan / note |
|---|---|---|---|---|
| 1 | `integration/fanout-2026-12-18-1-mergeable` (`pax-fleet-plist`) | 15 | Fleet worker shares the operator's Session-Buddy; restricted Session-Buddy mount; wire-affinity pins observable; allowlist contract pinned at the MCP boundary | **An integration branch, not a feature branch.** It already contains `merge: fix/class4-carveout-expiry` and `merge: feat/pax-sync-policy-command`. Merging it lands those two as well. **Needs the operator's decision — this is the one branch whose merge has consequences beyond itself.** |
| 2 | `chore/plan-index-status-sync` | 19 | Plan-index status sync, pool-health parity, MCP prefix enforcement, the hook registry decision | **This batch.** Under review; lands first so the cohort can be re-measured against a moved `main`. |
| 3 | `feat/slash-command-skills` | 10 | Workflow playbooks moved from commands to skills; the `/jot` wrapper retired; the jot discovery skill added | `docs/plans/.archive/2026-11-28-slash-command-consolidation.md`. Touches `.claude/` (24 files) — likely conflicts with anything else editing skills. |
| 4 | `feat/review-economics` | 9 | Merge-review convergence: recorded rotation instead of a roll for the generalist, stop-signal on a round that dies mid-start, review state kept out of stage 6 | `docs/plans/2026-11-21-merge-review-convergence.md`, `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`. **Overlaps `mahavishnu/core/merge_review_dispatcher.py`, which this batch also changed** — expect a conflict. |
| 5 | `feat/task17-pax-opt-in` | 4 | Opt-in Pax launch contracts; opt-in models resolved through Oneiric; fail closed on Pax permission denials; offline headless verification | `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`. Needs Oneiric published first (it resolves models through Oneiric). |
| 6 | `docs/task17-retire-clai` | 4 | Retire the Claude CLI surface | Same plan family as #5. |
| 7 | `docs/pax-only-direction` | 4 | The Pax-only worker-surface direction, recorded as decisions; the host-integration consolidation scoped | `docs/decisions/2026-12-14-pax-only-worker-surfaces.md`, `docs/plans/2026-12-14-host-integration-consolidation.md`. |
| 8 | `docs/retired-provider-drift` | 4 | The retired embedding-provider claims corrected; the fleet standard's model and width named | **May duplicate oneiric `b393139`** ("the embedding analysis teaches only knobs that exist", 2026-12-18) — the same correction, four weeks later, in two repositories. Check before merging; one of them is redundant. |
| 9 | `fix/execution-index-honest-ranking` | 2 | The execution index publishes Class and Blockers, not Score and Confidence | **Overlaps the index this batch regenerates** — expect a conflict in `docs/plans/EXECUTION_INDEX.md`. |
| 10 | `fix/abs-path-followups-2026-11-25` | 1 | Absolute-path follow-ups complete | Same family as this batch's path work; may now be redundant. |
| 11 | `fix/execution-index-corpus-integrity` | 1 | The index rejects an incomplete tracked corpus and ignores local archives | Same overlap as #9. |
| 12 | `fix/external-review-worktrees` | 1 | The external bucket is honoured for isolated pool workers | Touches worktree handling. |
| 13 | `fix/crow-adapter-integration-tests` | 1 | Crow adapter integration tests rewritten for the one-shot contract | One file. Cheap. |
| 14 | `fix/fleetstd-oneiric-floor` | 1 | Oneiric 0.40 or later required | **Needs Oneiric 0.40 published first.** |
| 15 | `fix/review-completion-marker` | 1 | Wait for the standalone CLI completion record | Overlaps #4's area. |
| 16 | `docs/workflow-stage-pilot` | 1 | The workflow-stage-on-demand pilot plan | A plan document. |

## 6. Order of work

The dependencies are not symmetric, and merging in the wrong order
creates conflicts that did not need to exist.

1. **This batch lands.** `chore/plan-index-status-sync` is under review
   and touches the execution index, the plan index, the pool surface
   and the merge-review dispatcher — the four areas that four other
   branches also touch. Merging it first means the others rebase
   against a moved `main` **before** their conflicts are discovered,
   rather than all four discovering them at once.
2. **Fix the gate's false positives** (§4). Before consolidating, so
   the gate's report says what it means. Three-line change plus a test.
3. **The cheap, independent, one-commit branches**: #10, #11, #12, #13,
   #14, #16. Six small branches, each landing on its own. #14 waits on
   Oneiric 0.40 being published.
4. **The documentation branches**: #7, #8. Check #8 against oneiric
   `b393139` first and drop whichever is redundant.
5. **The skill restructure** (#3): `feat/slash-command-skills`. It edits
   `.claude/` broadly, so it lands alone.
6. **The review-economics family** (#4, #15): one of them touches the
   dispatcher this batch just changed. Land them together, or land #4
   first and rebase #15 onto it.
7. **The task-17 family** (#5, #6): they belong to one plan. Land
   together. #5 needs Oneiric published.
8. **The integration branch** (#1) last, and only with the operator's
   explicit decision, because merging it lands two other branches with
   it.

**After each merge**: `mahavishnu worktree prune-merged --dry-run` then
without it. A pruned sibling stops holding the push back, and the gate
re-reads sibling state at the next push.

## 7. What is deliberately NOT this plan

- **The work in the branches.** Each branch's own review and gate still
  runs. This plan sequences them; it does not approve them.
- **The `--no-consolidation-gate` escape.** It exists
  (`docs/decisions/2026-10-14-bypass-gate-parallel-sessions.md`) for
  parallel sessions. Using it to land a branch that *should* have been
  consolidated would defeat the gate. It is for a session that is
  mid-flight, not for clearing a backlog.
- **The Tier-B `agent-*` worktree cohort.** The gate enumerates
  `<worktree-base>/<basename-of-cwd>/` and the Tier-B cohort lives
  elsewhere — 112 worktrees are registered for this repository, and the
  gate cannot see the ones outside its bucket. That gap is recorded in
  `docs/decisions/2026-10-13-prepushconsolidationgate.md` and is not
  fixed here.

## 8. Exit criteria

- `python3` mirroring `_check_sibling_worktree_state` reports **zero**
  hold-backs whose reason is "cannot determine branch HEAD".
- Every sibling directory is merged, pruned, or named in this plan as
  deliberately held.
- `mahavishnu worktree safety-status` is clean.
- The gate's own held-back report, when it fires, names only branches
  that genuinely have unmerged commits.
- A push is no longer held back for a reason that is not true.

## 9. Decision Rule

This plan is done when the gate holds a push back only for real
unmerged work, and every co-located sibling is accounted for. Cut scope
in this order: the disposition of a single branch may be deferred to the
operator, but the **gate fix (§4) may not** — it is three lines, and
without it the gate's report cannot be trusted. The ordering in §6 may
be relaxed where a branch's own dependency forces it, but the two
dependency chains — Oneiric 0.40 published, and the integration branch
last — may not be broken without the operator saying so.

## References

- `docs/decisions/2026-10-13-prepushconsolidationgate.md` — the gate,
  its four acceptable sibling states, and its re-evaluation strategy
- `docs/decisions/2026-10-14-bypass-gate-parallel-sessions.md` — the
  escape hatch and its limits
- `docs/decisions/2026-10-13-worktree-policy.md` — where worktrees live
- `mahavishnu/core/merge_to_main.py:3620` —
  `_check_sibling_worktree_state`, the rule this plan measures
- `mahavishnu/cli/worktree_cli.py` — `prune-merged`, `prune-abandoned`,
  `prune-stale-metadata`, `safety-status`, `scan`
