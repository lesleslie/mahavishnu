# B5 review sweep-list measurement runbook

This runbook covers the live acceptance measurement for Plan #13 / B5
(`REQ-REVECON-003`). B5's code and tests are merged on local `main`
(`69c5b16f1`), but the plan stays active until this measurement is recorded.

**Rule:** fixtures and unit tests are not spend evidence. Run the real
review pipeline on the same branch and diff, with at least three rounds in
each arm, and compare the recorded B1 cost fields against the pre-B5
baseline for that branch. One round is not a result.

## What the two arms are

- **Pre-B5 / without-list arm:** a disposable worktree at the last main
  commit before the B5 merge (`94c5cbc9d`), which predates the sweep list
  and still records B1's cost fields. Review the chosen branch for three
  rounds there; rounds derive the diff as before, with no sweep list.
- **B5 / with-list arm:** a disposable worktree at current main (or the
  commit containing `69c5b16f1`), with a fresh branch review state. The
  first round derives and persists `.review-state.json`'s `sweep_list`
  anchored to the branch commit; rounds 2 and 3 reuse that list. Do not
  copy a `.review-state.json` from the other arm or an earlier experiment.

Use the same branch, base, reviewer roster, and diff for both arms. Keep
the branch commit and base fixed for all six rounds. If the branch commit
moves, its sweep list anchor is stale and the run is not a paired
comparison; restart the arm.

## Prerequisites

1. Confirm B5 is on the main commit you will use:

   ```bash
   git -C /Users/les/Projects/mahavishnu merge-base --is-ancestor \
     69c5b16f1 HEAD && echo b5-on-head
   ```

2. Verify a persisted review record is readable and a real captured review
   exists before treating any spend as a measurement (B5's own caveat).

3. Choose a reviewed branch whose diff has not been reviewed in either arm,
   and record its SHA:

   ```bash
   BRANCH=<branch-name>
   BASE=$(git -C <repo> merge-base main "$BRANCH")
   COMMIT=$(git -C <repo> rev-parse "$BRANCH")
   ```

## Running the arms

For each arm create a disposable worktree (outside the repository):

```bash
git -C <repo> worktree add --detach /tmp/review-b5-without <commit>
git -C <repo> worktree add --detach /tmp/review-b5-with    <commit>
```

Use the normal merge-review entry point you use for an operator-run
review (the same entry point used for the B1 baseline) in each disposable
worktree. Run three separate review rounds for the branch in each arm.
Do not edit code during the measurement. In the B5 arm, confirm before
round 1 that the worktree's review state has no `sweep_list`; after round
1 confirm `.review-state.json` has an anchored `sweep_list`, and after
rounds 2 and 3 confirm the same anchors are reused.

## Automation helper

`scripts/measure_review_sweep_list.py` automates worktree preparation,
round capture validation, and the paired report. It never runs the review
rounds or fabricates missing measurements.

```bash
# Prepare the record and the two detached worktrees (outside the repo)
python scripts/measure_review_sweep_list.py prepare \
  --repo /Users/les/Projects/mahavishnu \
  --branch "$BRANCH" --record /tmp/b5-measurement.json \
  --worktrees-dir /tmp/review-b5

# After each real review round, collect its captured log and state
python scripts/measure_review_sweep_list.py collect \
  --record /tmp/b5-measurement.json --arm without --round 1 \
  --log /tmp/review-b5/without-round-1.log \
  --state /tmp/review-b5/without/.review-state.json
python scripts/measure_review_sweep_list.py collect \
  --record /tmp/b5-measurement.json --arm with --round 1 \
  --log /tmp/review-b5/with-round-1.log \
  --state /tmp/review-b5/with/.review-state.json

# Render the report; exits 1 until all six rounds are present and valid
python scripts/measure_review_sweep_list.py report \
  --record /tmp/b5-measurement.json \
  --markdown /tmp/b5-report.md --json-out /tmp/b5-report.json
```

The collector enforces the runbook's invariants: sequential rounds per arm,
no sweep list in the without-list arm, an anchor matching the branch commit
in the with-list arm, and the same sweep-list signature reused across rounds
2 and 3. It preserves `-` for unmeasured fields and refuses to invent zero.

## Recording each round

Capture these from the round's operator output and review artifacts:

- `[merge_to_main] stage 2 review cost:` stderr block, one line per
  reviewer, carrying `duration_ms`, `num_turns`, `total_cost_usd` and
  `usage`;
- `.review-state.json`: `reviewers_invoked`, `review_summary`,
  `open_findings`, and (B5 arm) `sweep_list` with `anchor_commit`,
  `created_at`, `covered_files`, `total_files`, `findings`;
- gateway/dev-log sweep lines: `review sweep list <source>: anchor=... age=...s`.

Record a field as `-` when the capture did not measure it. Do not turn a
missing measurement into zero. A reviewer listed as in flight/budget-
cancelled spent something the record does not attribute; note it and do
not include it as a zero-cost reviewer.

Suggested record table:

```text
arm        round  agent  duration_ms  num_turns  total_cost_usd  usage  sweep_anchor  age_s
without    1      ...
without    2      ...
without    3      ...
with       1      ...
with       2      ...
with       3      ...
```

## Acceptance and closeout

- Compare with-list rounds against the pre-B5 baseline for the same branch
  using B1's recorded fields; report medians and the spread (three rounds
  each), not a single-round difference.
- Confirm the reviewer in the B5 arm received the sweep list and did not
  re-derive the diff, while the without-list arm derived it as before.
- If a reviewer trusts the list and misses a defect the list claimed was
  examined, trigger B5's rollback signal and stop treating the list as
  safe; record the miss instead of closing the measurement.
- Add the measurement and verdict to the Plan #13 document, remove the
  disposable review worktrees and temporary review state, and only then
  close B5's live acceptance item.
