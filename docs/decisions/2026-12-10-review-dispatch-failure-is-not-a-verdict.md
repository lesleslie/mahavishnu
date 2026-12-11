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

The rule was amended the same day, on the operator's reading of the
same symptom: those four merges would have proceeded on their two
passes. The `error` verdict stays — it is what keeps the exit code
and the reason honest about *why* a reviewer is missing — but it no
longer outranks a quorum.

## Decision rule

**A verdict the pipeline reads for itself is never `block`, and it is
never read out of the reviewer's text.**

`block` means "a reviewer objected to this change". Everything the
pipeline synthesises on its own behalf is something else, and the two
families are kept apart:

- **`error`** — the review did not happen. A dispatch the pool
  refused, a stage whose budget ran out before the dispatch could be
  made, a pool that could not be provisioned at all. Nobody was asked,
  so there is no claim about the code.
- **`unreadable`** — a reviewer DID answer and the pipeline cannot tell
  what it said. No verdict block, a decision word the pipeline does
  not know, a reply carrying more than one candidate. This might have
  been an objection, and the pipeline refuses to guess.
- **`unsafe`** — a reviewer ran somewhere it was not allowed to run.
  The stage-2 review asks each reviewer for an isolated worktree and
  the pool's reply is CHECKED for it, not assumed: when the pool comes
  back without the worktree it was asked for, the reviewer ran in the
  repository's main checkout — shared with every other session — and
  its verdict was thrown away. That is neither "nobody was asked" nor
  "the answer cannot be read": the review DID run, where the isolation
  exists precisely to stop it running. The pipeline refuses the verdict
  AND the merge.

The consequences:

- `parse_verdict` returns the `unreadable` decision for the malformed
  family. It never demotes a reviewer's verdict, whatever its note
  says.
- The dispatcher's own failure reports travel as a **value**, not as
  text: `dispatch_review` returns a `DispatchFailure` carrying the
  note, and the review loop records it as the `error` decision. The
  provenance is therefore a fact rather than a guess.
- `aggregate_verdicts` applies the rules in this order: any `block` →
  `block`; any `unsafe` → `unsafe`; any `unreadable` → `unreadable`;
  ≥2 of 3 `pass` → `proceed`; any `error` → `error`; otherwise →
  `iterate`. **An `error` does not veto a quorum.** The quorum is two
  passes, and an `error` is not a claim about the change — it is the
  absence of a third voice. Two reviewers who read the change and
  approved it have produced the gate's own answer; the third
  reviewer's silence adds nothing to it and takes nothing from it.
- An `unreadable` reply DOES veto the quorum. Nobody was asked is
  different from "a reviewer answered and the answer is unknown", and
  a quorum cannot be reached on the strength of the reviews that could
  be read while a third one is unknown.
- An `unsafe` reviewer DOES veto the quorum, and it vetoes BEFORE the
  unreadable rule, because the operator has to hear about the breach
  first. Two passes cannot buy a merge over a review that ran
  unsandboxed: the whole point of the isolation is that a reviewer
  must not run where it could disturb another session's work — the
  reviewer running `git stash` in a shared checkout on 2026-11-06 is
  what the isolation was built for. The remedy is to fix the pool's
  isolation, not to run the review again, and the reason says which.
- The pipeline exits with `EXIT_REVIEW_UNAVAILABLE` (6) for the
  `unreadable` aggregate, the `unsafe` aggregate, and the `error`
  aggregate that reached no quorum, distinct from
  `EXIT_REVIEW_FAILURE` (1), which means the review completed and the
  change was not approved. The SessionEnd hook reports the code
  verbatim, so the two are distinguishable, and the reason names which
  of the three it was.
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
- A merge that landed on a **partial review** says so in the
  operator's record. The quorum was reached, so the merge proceeds,
  and the outcome carries a `review_note` naming the reviewer that was
  not reached and the per-reviewer verdicts. The note is not an
  error — the merge succeeded on its quorum — so it travels beside
  the reason, and into the durable dev-log entry. Without it, a
  two-reviewer merge reads afterwards as a full three-reviewer
  approval.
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

**Why the provenance cannot be read out of the text.** The dispatcher
and the parser used to tell each other's reports apart by looking for
`DISPATCH_FAILED_PREFIX` in the note. That string is also in the
source the reviewer is reading, so a reviewer whose analysis quoted it
had its own verdict demoted into the pipeline's error verdict. While
the demotion still stopped the merge, that was a wrong reason rather
than a wrong outcome. Once the error verdict stopped vetoing a
quorum, it became a gate that opened itself: the diff under review
carries the prefix as a literal, and a reviewer's note that began
with it lost the veto. Carrying the failure as a value makes the
distinction a fact — only the dispatcher can produce a
`DispatchFailure`, so only the pipeline's own reports can be read as
"the review did not happen".

**Why an error does not veto a quorum.** The quorum rule ("≥2 of 3
`pass` → proceed") is what the ensemble is for: two reviewers who read
the change and both approved it have produced the gate's own answer.
An `error` records that a third reviewer was never reached — a
saturated pool, a refused dispatch. It is the absence of a voice, not
a claim against the change, and a claim the pipeline never made cannot
outweigh one that two reviewers did make.

The strict reading was also the expensive one. The symptom that
produced this decision was four consecutive merges stopped by exactly
one unreachable reviewer out of three — the two reviewers that ran had
both passed. Treating that silence as a veto means the busiest pools
block the most merges, and the cost lands on the change that was
already read twice and approved twice.

The quorum is not weakened by this. A reviewer who objected still
stops the merge outright: `block` is checked first, so two passes and
one objection still block. An unreadable reply stops it too, because
the pipeline cannot tell whether that reviewer objected. And an
ensemble that produced no quorum at all — one pass and two unreachable
reviewers, or three unreachable reviewers — still stops the merge,
with the unavailable code and the reason that carries each verdict.

**What this does not change.** A reviewer's own `block` still stops the
merge outright, and a reviewer who quotes a verdict block, writes an
unknown decision word, or returns two candidate verdicts is still
refused rather than guessed at. Only the pipeline's own failure
reports move, and they move by provenance rather than by shape. The
isolation breach keeps its fail-closed standing: it vetoed before this
decision and it vetos now, and the two passes it cannot buy its way
past are exactly the ones that made the original symptom worth
fixing.

## Status

Active — canonical. The contract lives in
`mahavishnu/core/merge_to_main.py` (`DECISION_ERROR`,
`DECISION_UNREADABLE`, `DispatchFailure`, `aggregate_verdicts`,
`parse_verdict`, `REVIEW_RETRY_ATTEMPTS`,
`REVIEW_RETRY_BACKOFF_SECONDS`, `REVIEW_STAGE_TIMEOUT_SECONDS`,
`REVIEW_MIN_DISPATCH_SECONDS`, `EXIT_REVIEW_UNAVAILABLE`) and is
pinned by `tests/unit/core/test_merge_to_main_dispatch_failure.py` and
its `_round6`, `_round8` and `_round9` companions, together with
`tests/unit/core/test_merge_to_main.py` (which pins the reason that
travels with the exit code, and the note that travels with a partial
review), `tests/unit/core/test_merge_to_main_verdict_quotes.py` (the
parser's ambiguity rules) and `tests/unit/mcp/tools/test_merge_tools.py`.

Related: `2026-10-03-trunk-based-agent-review.md` (the ensemble and
its rule order), `2026-10-03-mainautopush.md` (the merge workflow this
sits inside).
