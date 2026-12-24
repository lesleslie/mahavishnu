---
status: active
role: canonical
kind: decision
date: 2026-12-24
last_reviewed: 2026-12-24
superseded_by:
blocks_on: []
topic: merge-review
title: "A slow reviewer is steered by a file it polls for, not by a message typed into it"
related:
  - docs/plans/2026-11-21-merge-review-convergence.md
  - docs/decisions/2026-11-15-review-capture-window.md
  - docs/decisions/2026-11-21-verdict-parser-single-candidate.md
  - docs/decisions/2026-12-14-pax-only-worker-surfaces.md
---

# A slow reviewer is steered by a file it polls for, not by a message typed into it

## Context

The stage-2 ensemble review dispatches a reviewer and waits for its
verdict. A reviewer that runs past the dispatch's ceiling is cut off,
and a reply cut off by the ceiling has **no verdict in it at all** — the
round records a timeout, and the merge stops on a review that never
answered. The prompt already asks the reviewer to watch its own clock
and stop reading at the 40-minute mark, but that is a statement the
reviewer reads once, at the start; a reviewer deep in a long read may
not act on it.

So the pipeline wants to *steer* a running reviewer: tell it, before
the ceiling, to stop reading and write its verdict with what it has.

The obvious channel is the worker's terminal. It does not exist.

## The worker has no in-flight channel

The review pool runs `terminal-claude`
(`REVIEW_POOL_WORKER_TYPE` in `merge_review_dispatcher.py`), and the
forward row is `terminal-pax`. **Both are one-shot**
(`workers/registry.py`: `one_shot=True`): each takes its whole prompt
on the command line, runs a single turn, and exits.

Three things follow, and each one closes a channel:

1. **The pane is not an input.** The launch command is
   `claude -p …` — print mode. The prompt rides argv, the TUI is out
   of the contract, and the process does not read its stdin.
   `tmux send-keys` types bytes into a pane nobody reads: the trailing
   `read -r _` in the launch command consumes them *after* the CLI
   exits.
2. **The dispatch holds no handle.** The dispatch is a single MCP call
   to `mahavishnu_pool_route_execute`. The reply carries the pool's
   envelope, and the envelope carries no worker id and no pane: there
   is nothing to type at even for a worker that *would* read stdin.
3. **The forward worker has none either.** Pax's one-shot CLI takes
   `-p=$MAHAVISHNU_PROMPT` and runs one turn. The durable session
   substrate that would give a long-lived worker an in-flight channel
   is explicitly **not chosen yet**
   (`2026-12-14-pax-only-worker-surfaces.md`, "Not decided here"), as
   is the merge-review switch date and the result channel's final
   shape.

Claude's CLI does support a channel that would work
(`--input-format stream-json`, where `{"type":"user",…}` frames on
stdin arrive as new turns), but the merge-review plan rules it out as
forward work unless an explicit transitional fallback is approved, and
no such approval exists.

## Decision rule

**The steering request is a file the reviewer polls for.**

The prompt already tells the reviewer to run `date +%s` every few
minutes and to stop reading at the 40-minute mark. The steering
request is read at that same poll: the dispatcher writes a file a
margin before the ceiling, and the prompt names the path, so the
reviewer checks for it and finds it.

The consequences are the whole rule:

- **The request is written for one reviewer.** The path is computed
  per dispatch and carries a per-dispatch token, so a concurrent
  round's request never reaches a reviewer it was not written for, and
  a retry never reads the previous attempt's request — which would
  tell it to stop before it had read anything.
- **The request asks for a verdict; it never gives one.** A request
  that carried a decision word would be a verdict nobody wrote, and
  the parser reads a reply with more than one candidate as malformed
  (`2026-11-21-verdict-parser-single-candidate.md`).
- **A stale request is cleared before the next round.** The reviewer
  cannot tell a stale request from a fresh one: it sees a file at the
  path it was told to check. The round empties the directory before it
  dispatches.
- **The request is written only when there is room for it.** A dispatch
  whose whole budget is shorter than the margin gets no request, and
  its prompt names no file — a prompt that points at a message that is
  never coming only sends the reviewer looking.
- **The channel sits behind a seam.** The pipeline passes a directory;
  the dispatcher owns the timer and the file. A worker that grows a
  real steering channel replaces the file behind the same seam, and
  the pipeline does not change.

The request is written to `.review-steer/` at the worktree root,
gitignored like the review state beside it: an untracked file in the
worktree would make stage 4's rebase see a dirty tree.

## What this does not decide

- **The merge-review pool's worker.** It runs `terminal-claude` today
  and switches when the operator's pilot agrees; this channel works
  for both `terminal-claude` and `terminal-pax`, so it does not
  prejudge that date.
- **The durable session substrate.** A real in-flight channel is the
  better answer, and it belongs to the session-substrate decision this
  one defers to.

## Consequences

- A reviewer still running at the margin is told to stop, and produces
  a verdict instead of being cut off. What that is worth is a live
  measurement, not a fixture: the plan stays `partial` until an
  operator runs a review that would have overrun.
- The prompt grows one paragraph per dispatch, and the reviewer's
  poll grows one file check. Both are cheap; the file check is the
  same shell the clock check already needs.
- The steering request is a file in the worktree. It is gitignored,
  cleared per round, and holds no verdict.

## Rollback signal

A reviewer's reply arrives with **no verdict where one previously
arrived** — the steering is interfering with a reply that would have
completed. The request is a backstop the prompt does not need: the
prompt's own clock contract is the primary channel, and removing the
request costs a timeout, not a verdict.

## Implementation

- `mahavishnu/core/merge_review_dispatcher.py` — `REVIEW_STEER_MARGIN_SECONDS`,
  `REVIEW_STEER_DIRNAME`, `_steer_request_path`, `_write_steer_request`,
  `_steer_after` (the `REQ-MERGEREV-005` marker), `_routed_prompt`, and
  the timer in `dispatch_review_async`.
- `mahavishnu/core/merge_to_main.py` — `_clear_steer_requests`, and the
  directory the pipeline hands the dispatcher.
- `tests/unit/test_merge_review_dispatcher.py` —
  `TestTheReviewerCanBeSteeredBeforeTheCeiling`.
