---
status: active
role: canonical
kind: decision
date: 2026-12-13
last_reviewed: 2026-12-13
superseded_by:
blocks_on: []
topic: merge-execution
title: "How a merge is actually executed: the pipeline runs in the branch's worktree, and the gate's output is committed"
related:
  - docs/decisions/2026-10-03-trunk-based-agent-review.md
  - docs/decisions/2026-10-03-mainautopush.md
  - docs/decisions/2026-12-12-execution-index-generator-direct-commit.md
  - docs/plans/2026-12-11-pax-main-harness-and-review-economics.md
---

# How a merge is actually executed: the pipeline runs in the branch's worktree, and the gate's output is committed

## Context

`docs/decisions/2026-10-03-trunk-based-agent-review.md` says what a
merge **is** — branch, ensemble review, `crackerjack run -v -f`,
squash-merge — and
`docs/decisions/2026-10-03-mainautopush.md` pins the gate's exact
invocation. Neither says **where the pipeline is invoked from**, and
neither says what happens to the tree the gate leaves behind. Both
omissions cost a failed merge on 2026-12-13 and 2026-12-14, each time
with an error message (`cannot rebase: You have unstaged changes`,
exit code 3) that named a symptom and not a cause. This record is the
missing half: the execution procedure.

Two facts produce every failure recorded here.

**The pipeline's tree is the current directory.**
`mahavishnu/core/merge_to_main.py`'s `main()` calls
`run_pipeline(Path.cwd(), ...)`, so `worktree_root` **is** the process's
working directory. There is no worktree discovery anywhere in the path.
Stage 4's **first** step is `git rebase <base>` with `cwd=worktree_root`,
and it happens before anything else.

**The gate mutates the tree it validates.** `crackerjack run -v -f`
runs the fast hooks, and the formatting hooks write: `ruff-format`
(`.py`), `mdformat` (`.md`), `format-json` (`.json`), `trailing-whitespace`
and `end-of-file-fixer` (every file). They select their files by
**extension over the changed files**
(`crackerjack/executors/hook_executor.py:466-482`), so they reach
`tests/` — the gate is not confined to the package. And stage 4 rebases
with **no autostash**.

So "the gate reported success" and "the tree is clean" are different
claims, and only the second one decides whether the merge lands. A gate
that both reports success and leaves a dirty tree is the normal case,
not a contradiction.

## Decision

**Three rules. They apply to every merge of every branch, and to the
one route that bypasses the pipeline.**

### 1. Invoke the pipeline from the branch's own worktree

```bash
cd <worktree-base>/<basename-of-cwd>/<branch> && { \
  python -m mahavishnu.core.merge_to_main \
    --branch <branch> --from main --review none --no-push --no-cleanup \
    > /tmp/<log> 2>&1; \
  echo "MERGE_RC=$?" >> /tmp/<log>; }
```

The stash that protects the main checkout is stage 4's **step 2.6**: it
runs **after** the rebase, and it covers the main checkout found
*separately* by `_find_main_checkout_path(worktree_root)`, not
`worktree_root` itself. The two protections are asymmetric in time and
in scope.

Invoke the pipeline from the main checkout and the rebase runs in the
dirty main checkout — which is the normal state of a shared checkout —
and git refuses with `cannot rebase: You have unstaged changes` and
exit code 3. **The stash never runs**, so the tree it was written to
protect is left as it was. Invoke the pipeline from the branch's
worktree and the rebase runs in a clean tree, and the main checkout's
dirty state is stashed and later restored **by identity**.

The tell is in the log. A failing run's **first** line is the rebase
error and there is no `captured main_checkout dirty tree` line at all; a
succeeding run shows `captured main_checkout dirty tree` and then
`restored main_checkout dirty tree from stash`.

The exit code is captured **into** the log file. A shell whose last
command is a pipe reports the pipe's status, and `MERGE_RC=3` has been
invisible that way.

### 2. Snapshot-test every changed file before merging, and commit the gate's output

The gate's formatting hooks select by extension over the changed files,
so a branch whose own earlier commit introduced a formatting violation
will be rewritten by the gate — and the rewrite lands as a dirty tree
that stage 4's rebase refuses.

**The test.** Before merging, copy the branch's changed files to a
temporary directory; run `ruff format` over the `.py` copies and
`mdformat --no-codeformatters --number` over the `.md` copies; `diff`
each copy against its original; and check trailing whitespace and the
final newline. Any file that would change is a file the gate will
rewrite.

**Skip the generated documents.** The gate's own mdformat wrapper skips
a document that declares itself generated — it looks for the marker
**"Do not edit by hand"** in the document's first 4096 characters
(`crackerjack/tools/mdformat_wrapper.py::_declares_itself_generated`),
because "a formatter must not own a generated document: the
generator's output is canonical, so reformatting a generated file makes
the tracked document differ from what the generator would write". A
snapshot test that applies mdformat to `docs/plans/PLAN_INDEX.md`
therefore reports a false positive: the generator emits
`superseded_by: null` and numbers a list `1. 1. 1.`, and mdformat would
"fix" both — on `main` as well as on any branch, because the tracked
file *is* the generator's output. The canonical form of a generated
document is the **generator's** output, so the test for a generated file
is `regenerate_*.py --check`, not a formatter.

**The fix.** Commit the formatter's canonical output as its own
`style:` commit, because the formatter's output **is** the repo's
canonical form. Precedents on `main`: `0440b7c48` (the JSON fixture's
key order and indentation) and `c267db820` (a ruff-formatted assert).

**When to run the test.** After the branch's rebase, against the
**current** `main`, and only over files that **exist in the branch**. A
diff taken against a stale base lists files the branch does not have,
and `diff` against a missing file returns non-zero — so a stale-base
diff invents churn *and* hides real churn. It has produced a wrong
answer in both directions.

**Never run `mdformat` over a `.py` file.** mdformat is a Markdown
formatter: handed a Python file it rewrites the module docstring into
Markdown, converts the code into fenced blocks and renumbers the
lists. It destroys the file. The gate's own hook selects `".md"` only.

### 3. A generated index's date stamp is the time of generation, not a fact about the corpus

`mahavishnu/plan_execution_index/index.py:139` stamps the execution
index's frontmatter `date` and `last_reviewed` from
`datetime.now(tz=UTC)`, and the plan index renders that stamp. So a
regeneration differs from the tracked file by the date alone once the
clock has moved on — with no score, rank, phase or surface moved.

`regenerate_execution_index.py --check` **normalises dates**, so this
drift is invisible to the gate, and the gate's `plan_index_sync` phase
**writes** the regenerated plan index — so a tracked stamp that is
behind the clock leaves the tree dirty for the *next* merge too.

A date-only index diff is **not** drift. Restore the file to `HEAD` and
do not commit it — unless the tracked stamp is behind the clock, in
which case the next merge inherits a dirty tree (below), and the stamp
should be refreshed deliberately: commit the regenerated execution index
**and** the regenerated plan index beside it.

**The two indexes are coupled, and that coupling is the failure path.**
The plan index renders the execution index's date stamp, so the tracked
plan index is stale whenever the tracked execution index's stamp is.
The gate's `plan_index_sync` phase **writes** the regenerated plan
index, so a stale stamp means the gate rewrites a tracked document and
the tree is dirty — and stage 4's rebase, which has no autostash,
refuses. The execution index itself is only *checked* by the pipeline
(`regenerate_execution_index.py --check`), and that check **normalises
dates**, so the execution index's staleness is invisible to it.

A commit that carries a regenerated execution index and omits the plan
index therefore leaves the tracked plan index stale against its own
corpus, and the next `regenerate_plan_index.py --check` fails.

## The route that bypasses the pipeline

`docs/decisions/2026-12-12-execution-index-generator-direct-commit.md`
records the one exception: the execution-index generator and its inputs
are committed **directly to `main`** by the operator, because a branch
that changes the generator cannot pass stage 3's generator check.

That route has no stage 4 and therefore no rebase to fail — but it has
the same gate, and the gate still mutates the tree. So the same two
rules apply to it, with these adjustments:

- **Rule 1 does not apply** (there is no pipeline to invoke), but
  rule 1's *reason* is the reason the route exists, and the direct
  commit is made on `main`'s own tree — where the shared checkout's
  dirty state must be handled by the operator, not by a stash.
- **Rule 2 applies with more force**, because there is no rebase to
  absorb a dirty tree: the direct commit simply carries whatever the
  gate rewrote. The snapshot test is what tells the operator *what*
  will be rewritten, so that the commit's contents are the gate's
  canonical output and not an accident.
- **Rule 3 applies in full**, and the regenerated indexes are part of
  the direct commit's scope — both of them, per the coupling above.

## Cross-references

- **The workflow this executes:**
  `docs/decisions/2026-10-03-trunk-based-agent-review.md`.
- **The gate's exact invocation:**
  `docs/decisions/2026-10-03-mainautopush.md` —
  `crackerjack run -v -f`, pinned at
  `mahavishnu/core/merge_to_main.py::CRACKERJACK_INVOCATION`.
- **The route that bypasses the pipeline:**
  `docs/decisions/2026-12-12-execution-index-generator-direct-commit.md`.
- **The code:**
  `mahavishnu/core/merge_to_main.py` — `main()`'s `Path.cwd()`,
  stage 4's step 1 rebase and step 2.6 stash.
- **The gate's file selection:**
  `crackerjack/executors/hook_executor.py` — the extension map.

## Revisit triggers

| Rule | What would change it |
|---|---|
| The pipeline runs in the branch's worktree | The pipeline discovers the branch's worktree itself, instead of taking the working directory as the tree — at which point the invocation site stops mattering |
| The gate's output is committed | The gate stops mutating the tree, or stage 4 gains an autostash, or the rebase tolerates a dirty tree |
| A generated index's date stamp is the time of generation | The generator stops stamping the clock, or the `--check` stops normalising dates — either would make the stamp a fact about the corpus and worth asserting |
