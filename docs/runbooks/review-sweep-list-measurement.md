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
  commit before the B5 merge (`388cce18a`, the first parent of the B5
  merge `0d50ef630`; the later `69c5b16f1` re-merge sits on `94c5cbc9d`,
  which already contains the sweep-list code), which predates the sweep
  list and still records B1's cost fields. Review the chosen branch for
  three rounds there; rounds derive the diff as before, with no sweep
  list.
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

## Pin the generalist for a same-roster pair

The operator decision is that both arms must use the same three-reviewer
roster across all six rounds. The generalist is one of those three and
it rotates per worktree, so a paired run must pin it; the rotation
itself is not changed.

How the rotation reads the state (`mahavishnu/core/merge_to_main.py`):

- `read_review_generalist` returns the worktree's `.review-state.json`
  `generalist` value, or `None` when the file or key is missing.
- `select_generalist(AGENT_POOL, last_generalist)` picks the entry
  *after* `last_generalist` in `AGENT_POOL`, wrapping at the end; `None`
  or an entry not in the pool selects `AGENT_POOL[0]`.
- `AGENT_POOL` order: `performance-review-specialist`,
  `test-coverage-review-specialist`, `critical-audit-specialist`,
  `documentation-review-specialist`, `qa-strategist`,
  `observability-incident-lead`, `architecture-council`.
- At the end of every round `record_review_round` rewrites the whole
  state and records the generalist that actually ran, so a pin applies
  to the next round only and is re-applied before every round.

To select a fixed generalist (for example
`test-coverage-review-specialist`), set the state's `generalist` to the
pool entry immediately *before* it (`performance-review-specialist`);
the round reads that as the last generalist and selects the target. For
`performance-review-specialist` (the head of the pool) the predecessor
is `architecture-council`, because the rotation wraps.

Reset the rest of the state between rounds too, so every round is a
fresh full three-reviewer ensemble instead of a reused or narrowed one:
a recorded `proceed` verdict with the same tree hash and base lets
stage 2 reuse the review with zero reviewers dispatched
(`_review_state_is_reusable`), and a recorded `iterate` verdict narrows
the next round to the reviewers with open findings
(`_focused_reviewers`). The reset keeps only the pinned `generalist`,
plus the with arm's recorded `sweep_list` unchanged after round 1 so
rounds 2 and 3 reuse its anchors. The without arm never carries a
`sweep_list`.

Run this in each arm before every round, with the same `target` in both
arms:

```bash
pin_generalist() {
  local worktree="$1" keep_sweep="$2"
  python - "$worktree" "$keep_sweep" <<'PY'
import json
import sys
from pathlib import Path

pool = [
    "performance-review-specialist",
    "test-coverage-review-specialist",
    "critical-audit-specialist",
    "documentation-review-specialist",
    "qa-strategist",
    "observability-incident-lead",
    "architecture-council",
]
target = "test-coverage-review-specialist"
worktree = Path(sys.argv[1])
keep_sweep = sys.argv[2] == "keep"
state_path = worktree / ".review-state.json"
previous = json.loads(state_path.read_text()) if state_path.exists() else {}
state = {
    "schema_version": previous.get("schema_version", 1),
    "ephemeral_branch": previous.get("ephemeral_branch"),
    "base": previous.get("base"),
    "pre_rebase_base_sha": previous.get("pre_rebase_base_sha", ""),
    "stages_completed": [],
    "current_stage": "stage_2_review",
    "stage_failed": None,
    "reviewers_invoked": [],
    "audit_log_path": None,
    "session_buddy_reflection_id": None,
    "generalist": pool[(pool.index(target) - 1) % len(pool)],
    "tree_hash": None,
    "base_sha": None,
    "verdict": None,
    "open_findings": [],
    "review_summary": None,
}
if keep_sweep and isinstance(previous.get("sweep_list"), dict):
    state["sweep_list"] = previous["sweep_list"]
state_path.write_text(
    json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8"
)
print(
    f"{state_path}: generalist={state['generalist']!r} -> next round "
    f"selects {target}; sweep_list="
    f"{state.get('sweep_list', {}).get('anchor_commit', '-')}"
)
PY
}

# Before round 1: the worktrees are fresh, so there is no sweep list to
# keep in either arm.
pin_generalist /tmp/review-b5/without drop
pin_generalist /tmp/review-b5/with drop

# Before rounds 2 and 3: keep the with arm's recorded sweep_list.
pin_generalist /tmp/review-b5/without drop
pin_generalist /tmp/review-b5/with keep
```

After each round confirm the state's `generalist` names the pinned
reviewer and the round's reviewer records carry the same three agents
(`python-pro`, `critical-audit-specialist` and the pinned generalist);
confirm the with arm's `sweep_list` anchor is unchanged before rounds 2
and 3. The collector's `same_reviewer_roster` check passes only when all
six rounds dispatched that same roster.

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
  `created_at`, `covered_files`, `total_files`, and `findings` when the
  round had prior findings (the key is absent on a round-1 list);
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
