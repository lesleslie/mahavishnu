---
status: active
role: canonical
kind: decision
date: 2026-12-10
last_reviewed: 2026-12-10
superseded_by:
topic: review-verdict-contract
---

# A review that never arrived is not a review that objected

## Context

The merge pipeline's ensemble review has three reviewers: a domain
specialist, a code-quality specialist, and a random generalist. Each
dispatch goes to a Mahavishnu worker pool, and the pool can refuse the
task — a saturated quota, a busy worker set, an upstream API that is
rate-limiting.

Until 2026-12-10 the dispatcher synthesised its own failure report as
`<verdict>decision: block note: the dispatch failed: …</verdict>`, and
the parser read it as a `block`. The two were then aggregated by
`aggregate_verdicts`, whose first rule is "any `block` → block".

So a saturated worker pool produced exactly the same pipeline outcome
as a reviewer who read the diff and rejected it: the merge stopped,
and the message said a reviewer objected. It had not. Nobody was
asked.

The symptom showed up as four consecutive merge attempts against
crackerjack's `cj docs` wiring that all stopped at stage 2 with two
`pass` verdicts and one `block` — the third reviewer having never
been reached. The two reviews that had run had both passed. The
review that never arrived was reported as an objection, and the
operator could not tell the two apart from the exit code either.

The retry was too thin to hide behind as well. `run_review` made two
attempts per reviewer and waited exactly the pool's advice — one
second, in the case that surfaced — so a retry fired into the same
saturated window and was refused the same way.

## Decision rule

**A verdict the pipeline reads for itself is never `block`.**

`block` means "a reviewer objected to this change". Everything the
pipeline synthesises on its own behalf — a dispatch the pool refused,
a reply it could not read, a decision word it does not know — is
recorded as `error`, which means "the review did not happen".

The consequences:

- `parse_verdict` returns the `error` decision for the malformed
  family and for any note carrying a dispatch-failure prefix. The
  dispatcher's own reports are still synthesised as `decision: block`
  for compatibility with the reply format; the prefix is what tells
  them apart, and the parser demotes them.
- `aggregate_verdicts` applies the rules in this order: any `block` →
  `block`; any `error` → `error`; ≥2 of 3 `pass` → `proceed`;
  otherwise → `iterate`. **An error still stops the merge.** The
  quorum is not weakened: a review that did not complete is not a
  review that passed.
- The pipeline exits with `EXIT_REVIEW_UNAVAILABLE` (6) for the
  `error` aggregate, distinct from `EXIT_REVIEW_FAILURE` (1), which
  means the review completed and the change was not approved. The
  SessionEnd hook reports the code verbatim, so the two are
  distinguishable.
- The retry budget is `REVIEW_RETRY_ATTEMPTS` (4) rather than two.
  The **first** retry waits exactly what the pool asked for — that is
  the only information the pool has, and the existing contract that a
  refusal with no advice adds no wait is preserved. Each retry after
  that waits `REVIEW_RETRY_BACKOFF_SECONDS` (5s) longer than the one
  before, because the window the pool named is shared and the caller
  that follows can take the slot again before the retry arrives.
- The two "the review never ran" exits -- the main checkout could not
  be located, and no pool could be provisioned that can isolate the
  review -- return the unavailable code too. No reviewer was asked, so
  neither can be reported as a rejection.
- The review exit carries a **reason** into the pipeline outcome, and
  the reason carries the per-reviewer verdicts and their notes. The
  verdicts are printed on stderr, and the MCP merge tool cannot read
  stderr: a surface that reports stage attribution would otherwise say
  the same thing about a saturated pool as about a rejection -- and an
  operator told "the ensemble did not complete" needs to see each
  reviewer's decision and, for one that failed, the cause its note
  holds. The reason does not claim which reviewers answered: an
  `error` verdict is the pipeline's own word, and a reviewer recorded
  as `error` never answered at all. Both the rejected path and the
  incomplete path carry the verdicts: an operator whose merge was
  rejected needs the finding at least as much as one whose review
  never arrived.
- `EXIT_REVIEW_UNAVAILABLE` is registered on the MCP merge tool
  (`_EXIT_TO_FAILED_STAGE` -> `"review"`). A code the tool does not
  recognise takes its "not one of the pipeline's own codes" branch,
  which reports every stage as completed and the failing stage as
  unknown -- for exactly the case the code exists to make legible.
- The pool's advice is judged against `MAX_RETRY_WAIT_SECONDS` **on
  its own**, and the backoff is a separate term added on top. Adding
  the backoff first applied the cap to a figure the pool never gave:
  an advice of 118 seconds inflated to 123 tripped the 120-second cap
  and collapsed the attempt budget back to two dispatches.
- The stage carries its own wall-clock budget,
  `REVIEW_STAGE_TIMEOUT_SECONDS` (2h -- the old worst case). The
  attempt budget is for the failures that come back in seconds; the
  stage budget is for the one that hangs until the dispatch timeout.
  The per-dispatch timeout is capped at the stage's remaining budget,
  so a hung dispatch cannot outlast the stage that asked for it -- but
  it is never below `REVIEW_MIN_DISPATCH_SECONDS` (10s), because a
  dispatch that cannot be given a meaningful timeout is not worth its
  pool slot or its isolated worktree.
- No dispatch is made at all once less than
  `REVIEW_MIN_DISPATCH_SECONDS` of the stage's budget remains. The
  failure then stands with a note that says so, rather than with the
  empty parse's claim that a reviewer replied and said nothing.
- The retry's backoff is clamped to the stage's remaining budget
  less the minimum dispatch window, so a wait cannot carry the merge
  past the time it set for itself and cannot spend the window the
  next dispatch needs.

**Why the merge still stops on an error.** The quorum rule ("≥2 of 3
`pass` → proceed") reads as though a failed third review should not
matter, and two passes with one unreachable reviewer is a case where
proceeding would be defensible. The pipeline does not do it. The
spec's fail-loud posture for an unreadable review predates this
decision, and an incomplete ensemble is a weaker gate than a
complete one. The remedy for `error` is to run the review again, and
the retry budget now makes that likely to work.

**What this does not change.** A reviewer's own `block` still stops the
merge outright, and a reviewer who quotes a verdict block, writes an
unknown decision word, or returns two candidate verdicts is still
refused rather than guessed at. Only the pipeline's own failure
reports move.

## Status

Active — canonical. The contract lives in
`mahavishnu/core/merge_to_main.py` (`DECISION_ERROR`,
`aggregate_verdicts`, `parse_verdict`, `REVIEW_RETRY_ATTEMPTS`,
`REVIEW_RETRY_BACKOFF_SECONDS`, `REVIEW_STAGE_TIMEOUT_SECONDS`,
`REVIEW_MIN_DISPATCH_SECONDS`, `EXIT_REVIEW_UNAVAILABLE`) and is
pinned by `tests/unit/core/test_merge_to_main_dispatch_failure.py` and
its `_round6`, `_round8` and `_round9` companions, together with
`tests/unit/core/test_merge_to_main.py` (which pins the reason that
travels with the exit code) and
`tests/unit/mcp/tools/test_merge_tools.py`.

Related: `2026-10-03-trunk-based-agent-review.md` (the ensemble and
its rule order), `2026-10-03-mainautopush.md` (the merge workflow this
sits inside).
