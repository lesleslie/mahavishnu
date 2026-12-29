"""Orchestration of the trunk-based agent-review workflow.

Per spec §4 (Components). Stages 2-6: ensemble review, crackerjack gate,
squash-merge, auto-push, cleanup. Cross-session resume via
.review-state.json at the worktree root. Idempotent and re-entrant.

Implements: REQ-004, REQ-009, REQ-013, REQ-014
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
import fcntl
from functools import partial
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import (
    TYPE_CHECKING,
    Any,
    Literal,
    NamedTuple,
    Protocol,
    TypedDict,
    runtime_checkable,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    # The dispatcher's reply record. Imported for typing only:
    # ``merge_review_dispatcher`` imports this module at runtime, so a
    # runtime import back would be a cycle. The reply is therefore read
    # duck-typed (``text`` / ``cost``) rather than by isinstance.
    from .merge_review_dispatcher import DispatchReply

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .gate_format_drift import format_drift_report, scan_gate_formatter_drift
from .paths import get_worktree_base_path

#: The deadline of the reviewer whose dispatch is currently running on
#: this thread. ``run_review`` sets it around each dispatcher call so the
#: default dispatcher can clamp the dispatch timeout to the reviewer's
#: own remaining budget, not only the stage deadline. A custom dispatcher
#: never sees it.
_REVIEWER_DISPATCH_DEADLINE: ContextVar[float | None] = ContextVar(
    "mahavishnu_reviewer_dispatch_deadline", default=None
)

#: The stop signal of the round whose dispatch is currently running on
#: this thread. ``run_review`` sets it around each dispatcher call, and
#: the default dispatcher hands it to the dispatch, which cancels itself
#: when the round stops waiting -- so a reviewer the round settled
#: without does not keep its pool slot and spend until it finishes.
_REVIEWER_DISPATCH_CANCEL: ContextVar[threading.Event | None] = ContextVar(
    "mahavishnu_reviewer_dispatch_cancel", default=None
)

REVIEW_STATE_SCHEMA_VERSION: int = 1
REVIEW_STATE_FILENAME: str = ".review-state.json"

#: The lock :func:`write_review_state` creates beside the state file.
#: Named as a constant because it is one of the two untracked files the
#: review state puts in a worktree root, and stage 6 has to know both
#: names to take them off before ``prune-merged`` classifies the
#: worktree (see :func:`_clear_review_state_for_cleanup`).
REVIEW_STATE_LOCK_FILENAME: str = ".review-state.lock"

#: The review-state key naming the generalist the last review round
#: used. The rotation reads it to pick the next generalist, so the key
#: is written in one place (``make_review_state``) and read in one
#: place (``read_review_generalist``).
REVIEW_STATE_GENERALIST_KEY: str = "generalist"

#: The review-state key recording the tree hash the review judged.
REVIEW_STATE_TREE_KEY: str = "tree_hash"

#: The review-state key recording the base SHA the review was taken against.
REVIEW_STATE_BASE_SHA_KEY: str = "base_sha"

#: The review-state key recording the aggregate verdict of the last round,
#: exactly as ``aggregate_verdicts`` returned it. Only ``"proceed"`` is a
#: passing review that stage 2 may reuse.
REVIEW_STATE_VERDICT_KEY: str = "verdict"

#: The review-state key recording the findings a round left open, each
#: naming the reviewer that raised it. A focused re-review answers these.
REVIEW_STATE_OPEN_FINDINGS_KEY: str = "open_findings"

#: The review-state key recording the branch's sweep list: what was
#: already examined and what was found, anchored to the commit it was
#: derived from. A later round trusts it instead of re-deriving the diff
#: (REQ-REVECON-003).
REVIEW_STATE_SWEEP_LIST_KEY: str = "sweep_list"

#: The reviewer verdict words that leave a finding open for the next round.
#: A failure to dispatch, a timeout or an unreadable reply is not a finding
#: about the code, so it does not scope the next round to that reviewer.
OPEN_FINDING_DECISIONS: frozenset[str] = frozenset({"needs_adjustment", "block"})

# The reviewer's verdict vocabulary, per spec §4.4. A decision word
# outside it is not a verdict the pipeline can act on, so the reply is
# read as an error -- the review did not happen -- rather than as a
# rejection the reviewer never made.
VALID_DECISIONS: frozenset[str] = frozenset({"pass", "needs_adjustment", "block"})

#: The verdict the pipeline records when **the review did not happen**.
#:
#: It is not a word a reviewer can write: ``VALID_DECISIONS`` is the
#: reviewer's vocabulary and this is not part of it. It is what the
#: pipeline records for itself -- a dispatch the pool refused.
#:
#: It exists because those cases used to be recorded as ``block``, and
#: ``block`` means "a reviewer objected to this change". A saturated
#: worker pool looked exactly like a reviewer rejecting the diff, and
#: the merge stopped on a verdict nobody wrote. The two are different
#: claims about the code, and the pipeline now keeps them apart: an
#: ``error`` says the review never arrived, and the remedy is to run
#: it again.
#:
#: The provenance is not read out of the reply's text: the dispatcher
#: returns a :class:`DispatchFailure` instead of a verdict block, so
#: only the pipeline's own failure reports can be read as an ``error``.
#: A reviewer whose note happened to quote the dispatch-failure prefix
#: used to have its own verdict demoted into one, and a demotion that
#: turns an objection into a non-veto is a gate that opens by itself.
DECISION_ERROR: str = "error"

#: The verdict the pipeline records when **a reviewer's answer could not
#: be read** -- no verdict block, a decision word the pipeline does not
#: know, or a reply carrying more than one candidate.
#:
#: It is not a word a reviewer can write: ``VALID_DECISIONS`` is the
#: reviewer's vocabulary and this is not part of it.
#:
#: It is NOT the same as ``DECISION_ERROR``, and the difference is the
#: whole point of the two. An ``error`` says nobody was asked: the
#: dispatch failed, so there is no opinion about the code at all, and
#: the quorum rule decides the merge. An ``unreadable`` says a
#: reviewer DID answer and the pipeline cannot tell what it said --
#: which might have been an objection. A quorum cannot be reached on
#: the strength of the reviews that could be read while a third one is
#: unknown, so this one vetoes.
DECISION_UNREADABLE: str = "unreadable"

#: The verdict the pipeline records when **a reviewer ran somewhere it
#: was not allowed to run**.
#:
#: It is not a word a reviewer can write: ``VALID_DECISIONS`` is the
#: reviewer's vocabulary and this is not part of it.
#:
#: The stage-2 review asks each reviewer for an isolated worktree, and
#: the pool's reply is checked for it rather than assumed. When the
#: pool comes back without the worktree it was asked for, the reviewer
#: ran in the repository's MAIN checkout -- shared with every other
#: session -- and its verdict is discarded. That is not "nobody was
#: asked" (an ``error``) and not "the answer cannot be read" (an
#: ``unreadable``): the review DID run, where the isolation exists
#: precisely to stop it running. The pipeline refuses the verdict AND
#: the merge, because a review that ran unsandboxed is not a review
#: the gate may count.
#:
#: It vetoes, and it vetoes before the quorum rule: two passes cannot
#: buy a merge on the strength of a third review that was never
#: allowed to happen.
DECISION_UNSAFE: str = "unsafe"

#: The verdict the pipeline records when **a reviewer was dispatched and
#: never answered within the stage's budget**.
#:
#: It is not a word a reviewer can write: ``VALID_DECISIONS`` is the
#: reviewer's vocabulary and this is not part of it.
#:
#: It is NOT the same as :data:`DECISION_ERROR`, and the difference is
#: what keeps a partial round from passing. An ``error`` is a dispatch
#: that failed and came back: nobody was asked, and the quorum rule
#: decides -- two reviewers who did read the change and approved it are
#: still a quorum. A ``timeout`` is a reviewer that was asked, ran, and
#: never returned. The round returns what the reviewers that did answer
#: said, but it must not aggregate to ``pass`` on their strength: the
#: missing voice is not known to be silent, only unheard.
#:
#: Its note carries :data:`DISPATCH_FAILED_PREFIX`, so it is a dispatch
#: failure rather than a verdict about the code, and the convergence
#: plan's retry path treats it as a retry.
DECISION_TIMEOUT: str = "timeout"

#: The verdict the pipeline records for a reviewer it **stopped awaiting**
#: because the ensemble's outcome was already settled by the reviewers
#: that answered.
#:
#: It is not a verdict about the code and not a dispatch failure: the
#: reviewer was asked and may still answer, but its answer cannot change
#: the outcome the round already has. A ``block``, ``unsafe`` or
#: ``unreadable`` reply already fixes the aggregate, and a
#: ``needs_adjustment`` with no possible quorum left fixes it too -- once
#: any of those is known, waiting for the remaining reviewer spends the
#: stage's budget to learn nothing.
#:
#: It does not affect the aggregate: it is neither a veto, nor a pass, nor
#: an error, so it is ignored as a vote and never counts toward the quorum.
#: Its note does NOT carry :data:`DISPATCH_FAILED_PREFIX` -- nothing
#: failed, and a retry path that treated it as a dispatch failure would
#: rerun a review that already has its answer.
DECISION_NOT_AWAITED: str = "not_awaited"


@dataclass(frozen=True)
class DispatchFailure:
    """The dispatcher's own failure report, carried out of band.

    The text a reviewer writes and the text this pipeline writes about
    its own failure used to travel through the same channel, and the
    parser told them apart by looking for a prefix in the note -- a
    string that also appears in the source the reviewer is reading. A
    reply that quoted the prefix therefore had its own verdict demoted
    to the ``error`` decision, and once the ``error`` decision stopped
    vetoing a quorum, a quoted prefix was enough to open the gate.

    Carrying the failure as a value instead of as text makes the
    distinction a fact rather than a guess: only the dispatcher can
    produce one, so only the pipeline's own reports can be read as
    "the review did not happen".

    The note is the same text the dispatcher used to wrap in a verdict
    block, so the operator still reads what actually happened, and
    :func:`_is_retryable` still recognises the failure by its prefix.

    ``veto`` marks the failure that must not be counted toward the
    quorum: the isolation breach, where a reviewer ran in the shared
    checkout and its verdict was thrown away. Every other failure is
    "nobody was asked", which the quorum rule decides.

    The report is recognised by its shape rather than by this class,
    because the pipeline and the dispatcher can hold two different
    copies of this module: see :class:`_DispatchFailureShape`.
    """

    note: str
    veto: bool = False


@runtime_checkable
class _DispatchFailureShape(Protocol):
    """The shape the dispatcher's failure report carries.

    The pipeline and the dispatcher can hold **different copies of
    this module**. ``python -m mahavishnu.core.merge_to_main`` runs
    the file as ``__main__`` and leaves the dotted name unregistered,
    so the dispatcher's ``from . import merge_to_main`` imports the
    module a second time, under its dotted name. Two module objects
    mean two :class:`DispatchFailure` classes, and the failure the
    dispatcher raises is not an instance of the pipeline's own class.

    A guard that checks the class therefore does not see the failure
    it exists to catch: the failure falls through to the verdict
    parser, which raises on a reply that is not a string, and the
    whole pipeline dies with a traceback instead of recording a
    failed review and carrying on to the next stage.

    The failure is recognised by the attributes it carries instead.
    The shape is the dispatcher's contract -- a note saying what
    happened, and a veto flag saying whether the failure may be
    counted toward the quorum -- and it survives the duplication: the
    copy of the module the dispatcher holds raises the same shape as
    the copy the pipeline holds, even though they are two different
    classes.
    """

    note: str
    veto: bool


# Parses `<verdict>decision: <word> note: <text></verdict>`. The note group
# is optional; surrounding whitespace and case are tolerated so a slightly
# sloppy agent still gets a parse instead of a malformed block.
VERDICT_RE = re.compile(
    r"<verdict>\s*decision:\s*(\S+)(?:\s+note:\s*(.*?))?\s*</verdict>",
    re.IGNORECASE | re.DOTALL,
)

#: A note carrying this prefix is not a reviewer's answer: the
#: dispatch itself failed, so there is no verdict about the code to
#: read. It is retried exactly like an unreadable verdict — a server
#: that could not be reached is worth another try — and the reason
#: travels with it so the operator is told what actually happened.
#:
#: It lives here because it is a PARSER contract, not a dispatcher's
#: one: it says how to tell a dispatch failure from a reviewer's
#: verdict. The dispatcher puts it on every verdict it synthesises, and
#: :func:`_is_retryable` reads it to decide whether the failure is
#: worth another attempt.
DISPATCH_FAILED_PREFIX: str = "the dispatch failed: "

#: The same contract, for a dispatch that failed for a reason that
#: does not change between attempts: the pool refused the task's
#: shape, or it cannot honour the isolation the review asked for. It
#: is still not a reviewer's answer — so :func:`parse_verdict` reads it
#: as an ``error`` whose note names the failure — but it is NOT retried,
#: because a second dispatch would spend a full review cycle to learn
#: the same thing. The word differs from
#: :data:`DISPATCH_FAILED_PREFIX` (``permanently`` against a colon), so
#: the two are distinguishable by prefix alone.
DISPATCH_FAILED_PERMANENT_PREFIX: str = "the dispatch failed permanently: "

#: The marker the dispatcher writes when the pool refused the task and
#: said when to come back.
#:
#: The pool answers a refusal with ``retry_after_seconds`` -- the
#: seconds until its window opens -- and its own contract says the
#: caller consumes that value to back off. A retry that fires
#: immediately is the same request in the same saturated window, so it
#: fails the same way: without the wait it is not a retry at all.
#:
#: It is a marker rather than prose because the verdict block is a
#: string channel, and a number read back out of prose is a number
#: that can be misread. It lives here because this is where the parser
#: reads it -- the dispatcher writes it, this module reads it.
RETRY_AFTER_MARKER_TEMPLATE: str = "[retry_after={seconds}]"

#: Reads the marker back. The template above and this pattern must
#: agree, so the pattern is written in the template's own shape. The
#: number may be fractional: the pool's advice is a float on one of
#: its two refusal paths, and a pattern that read only the integer
#: part would quietly shorten the wait it was told to take.
RETRY_AFTER_MARKER_RE: re.Pattern[str] = re.compile(r"\[retry_after=(\d+(?:\.\d+)?)\]")


#: The longest the pool's own advice may be before the pipeline stops
#: and says when to come back.
#:
#: The pool's advice is bounded by this. The backoff the pipeline adds
#: on top of that advice is bounded by its own term, so the total wait
#: is this plus that. It is a ceiling, not a policy: a shorter wait
#: would not help, and an unbounded one would turn a refused reviewer
#: into a hung merge.
MAX_RETRY_WAIT_SECONDS: float = 120.0

#: The ensemble stage's wall-clock budget, in seconds.
#:
#: The attempt budget exists for the failures that come back in
#: seconds -- a saturated pool refuses a task immediately, and four
#: attempts at a one-second cadence clear it. The slow failure, the one
#: that hangs until the dispatch timeout, is what this is for: the
#: stage gives up at its budget instead of running four hours of
#: attempts. It is the old worst case, so the wider attempt budget does
#: not make the slow path slower.
REVIEW_STAGE_TIMEOUT_SECONDS: float = 2 * 3600.0

#: The least the round waits for a reviewer once the stage's budget is
#: spent, in seconds.
#:
#: A round that gives up the instant its budget runs out can abandon a
#: reviewer that was microseconds from finishing, and a reviewer that
#: has not finished a second past the stage's budget is not going to.
#: The floor is what separates "has not been scheduled yet" from
#: "never returns", and it is the only wait the round adds to the
#: stage's own budget.
REVIEW_JOIN_FLOOR_SECONDS: float = 1.0

#: How often a join re-checks whether a sibling reviewer has failed, in
#: seconds.
#:
#: The round must notice an exception from any reviewer without first
#: joining a hung one ahead of it, and the standard library has no wait
#: on two events at once. A short poll keeps that reaction prompt
#: without spinning; it is a wake-up interval, not a budget.
_JOIN_POLL_SECONDS: float = 0.1

#: How long one reviewer's attempts may spend in total, in seconds.
#:
#: The dispatch ceiling (:data:`REVIEW_DISPATCH_TIMEOUT`) bounds one
#: attempt, not a reviewer's retry loop: without this, four attempts at an
#: hour each let a single reviewer hold the round for four hours. The
#: retries share this ceiling with the first attempt -- it is the reviewer's
#: own clock, and the stage's deadline still bounds the round as a whole.
#: It bounds each attempt's TIMEOUT as well as its start: the default
#: dispatcher clamps every dispatch to the reviewer's remaining clock, so
#: an attempt begun near the end of the hour is not handed a fresh hour
#: (up to the :data:`REVIEW_MIN_DISPATCH_SECONDS` floor).
REVIEW_REVIEWER_TIMEOUT_SECONDS: float = 3600.0

#: The least budget a dispatch is worth making with, in seconds.
#:
#: The fastest useful dispatch is a refusal: a saturated pool answers
#: in about three seconds. A dispatch with less than that cannot clear
#: a window, and it would spend a pool slot and an isolated worktree
#: to fail against a window that has already closed.
REVIEW_MIN_DISPATCH_SECONDS: float = 10.0

#: How many times a reviewer is dispatched before its failure stands.
#:
#: Two was not enough: a pool that was refusing for a minute refused
#: the second attempt too, because the retry landed in the same
#: saturated window. A wider budget gives the window a chance to open
#: between attempts.
REVIEW_RETRY_ATTEMPTS: int = 4

#: How much longer each retry waits than the one before it, in seconds.
#:
#: The pool's advice is honoured exactly on the FIRST retry: it names
#: the moment its window opens, and a caller that waits longer than
#: that is ignoring the only information the pool has. But the window
#: is shared with every other caller, and the caller that follows can
#: take the slot again before the retry arrives -- so each retry after
#: that waits a little longer than the one before it.
#:
#: A refusal that carried no advice adds no wait on the FIRST retry:
#: the pool did not say it was saturated, so there is nothing to wait for.
#: The later attempts are still spaced, which is where the wider attempt
#: budget earns itself.
REVIEW_RETRY_BACKOFF_SECONDS: float = 5.0

#: A decision word carrying this separator is the PROMPT's contract — the
#: alternatives joined by a pipe — copied back by a reviewer that repeated
#: the instruction. A reviewer's own decision word is one word.
VERDICT_CONTRACT_SEPARATOR: str = "|"

#: A note that is nothing but template placeholders — ``{failure}`` — is a
#: quoted source line, not prose. A reviewer's note is prose.
PLACEHOLDER_NOTE_RE = re.compile(r"^(?:\{[^{}]*\}\s*)+$")

#: The phrase the parser puts in the note of an AMBIGUOUS reply -- one
#: carrying more than one candidate verdict block. The retry says what
#: to change, so it recognises the phrase.
_AMBIGUOUS_NOTE: str = "more than one verdict block"

#: The phrase the parser puts in the note of a reply whose decision
#: word is not one the pipeline knows.
_UNKNOWN_DECISION_NOTE: str = "unknown decision"

#: The phrase the parser puts in the note of a reply that carried only
#: a quotation of the verdict block and no verdict of the reviewer's
#: own.
_QUOTED_ONLY_NOTE: str = "only quoted verdict templates"

#: What to tell the reviewer on a retry, keyed by the phrase in the
#: note that says what went wrong. Without it the retry repeats the
#: same instruction, the reviewer makes the same mistake, and the
#: merge blocks for a reason nobody was told about.
_RETRY_HINTS: dict[str, str] = {
    _AMBIGUOUS_NOTE: (
        "\n\nYour previous reply carried more than one verdict block, so it "
        "could not be read: which one was yours could not be told. Reply "
        "with the verdict block ALONE -- no analysis, and no quotation of "
        "the block's shape anywhere in the reply."
    ),
    _UNKNOWN_DECISION_NOTE: (
        "\n\nYour previous reply named a decision the pipeline does not "
        "know, so it could not be read. Name one of: pass, "
        "needs_adjustment, block -- and name it as one word, with no "
        "other text in place of it."
    ),
    _QUOTED_ONLY_NOTE: (
        "\n\nYour previous reply carried only a quotation of the verdict "
        "block and no verdict of your own, so it could not be read. Reply "
        "with your own verdict block."
    ),
}

# Exit codes (spec §4.1 Outputs)
EXIT_OK = 0
EXIT_REVIEW_FAILURE = 1
EXIT_CRACKERJACK_FAILURE = 2
EXIT_REBASE_CONFLICT = 3
EXIT_PUSH_DIVERGENCE = 4
EXIT_CLEANUP_FAILURE = 5
#: The ensemble review could not be completed -- no reviewer was asked,
#: or a reply could not be read -- AND the quorum was not reached. An
#: unreachable reviewer does not stop a merge on its own: two passes
#: reach the quorum, and the merge proceeds on them. This code is for
#: the case where the ensemble could not produce a quorum. Distinct
#: from ``EXIT_REVIEW_FAILURE``, which means the review completed and
#: the change was not approved. Both carry a reason with the
#: per-reviewer verdicts; this one says only that the ensemble is
#: incomplete, and the remedy is to run the review again.
EXIT_REVIEW_UNAVAILABLE = 6
#: The branch's content is already on the base -- the merge would change
#: nothing, so there was nothing to review and nothing to land. This is
#: not a failure: the work is already merged.
EXIT_NOTHING_TO_LAND = 7
#: The gate's formatting hooks would rewrite tracked files in the worktree,
#: leaving it dirty for stage 4's rebase (which has no autostash). The
#: operator fixes it by committing the formatter's canonical output as a
#: ``style:`` commit and running the merge again.
EXIT_FORMATTER_DRIFT = 8

#: The local branch stage 5 pushes. ``run_push`` hard-codes ``main``, so
#: the consolidation gate's eligibility range is anchored here rather
#: than to the pipeline's ``base``: the range must describe the commits
#: that are actually about to be pushed.
PUSHED_BRANCH: str = "main"

# Pinned crackerjack invocation for the merge gate (spec REQ-013).
# The trailing space separates the verb from any appended flags; the
# CI-guard test in tests/unit/core/test_merge_to_main.py asserts this
# starts with "crackerjack run -v -f " and never contains "-p". The
# publish stage (`-p`) must never fire on the merge path. The
# ``-f`` flag (fast hooks only) was added so the merge gate runs in
# seconds rather than the ~5 minutes the comprehensive suite takes;
# the comprehensive suite is still expected to pass via the
# SessionEnd hook's pre-merge check (or CI), not on the merge path
# itself.
#
# Do NOT add ``-t`` (--run-tests) to this constant. The test suite takes
# five-plus minutes, and the merge gate is deliberately fast: it runs on
# every squash-merge, so its cost is paid on every merge. The suite is
# still expected to pass via the SessionEnd hook's pre-merge check (or
# CI). What the merge path *does* need is a check on the artifacts the
# merge is about to publish -- see ``EXECUTION_INDEX_CHECK`` below, which
# is a targeted single-subprocess check rather than the whole suite.
CRACKERJACK_INVOCATION: str = "crackerjack run -v -f "

#: The tracked execution index's drift gate, relative to the repository
#: root. ``docs/plans/EXECUTION_INDEX.md`` is a tracked document that
#: describes the plan corpus; the index is advisory, so nothing breaks
#: when it drifts -- which is exactly why it needs a gate, because a
#: stale advisory index is worse than none: a reader trusts it.
#:
#: The gate runs ``scripts/regenerate_execution_index.py --check`` over
#: the tree being merged. It is deliberately *not* part of the crackerjack
#: invocation: ``-t`` would drag the whole five-minute suite onto the
#: merge path, and the suite does not run on the merge path at all today,
#: so the index drifted across seven corpus commits without anyone
#: noticing.
#:
#: **The generator that runs is the TRUSTED one** — the copy in the
#: checkout that is running the pipeline — with the candidate tree
#: handed to it as data. See ``check_execution_index_current``.
# req: REQ-PLANEXEC-011 — the tracked execution index matches the corpus.
EXECUTION_INDEX_CHECK: Path = Path("scripts") / "regenerate_execution_index.py"

#: The tracked document the check compares against, relative to the root.
EXECUTION_INDEX_DOCUMENT: Path = Path("docs") / "plans" / "EXECUTION_INDEX.md"

#: Seconds the *generator* subprocess may take before the merge gives
#: up on it. The generator renders the corpus; it measures at roughly
#: ten to fifteen seconds on this machine, most of it spent importing
#: the generator's own dependencies. The ceiling keeps a wedged
#: generator from hanging the merge pipeline forever.
#:
#: This bounds **that one subprocess** and nothing else. The check as a
#: whole makes up to three subprocess calls (two applicability probes
#: and the generator), so a ceiling shared by all three turned a
#: 300-second wedge into a 900-second one -- twice over, since the
#: check runs once before the rebase and once after it.
EXECUTION_INDEX_CHECK_TIMEOUT: int = 300

#: The generator's exit code for "I cannot judge this corpus" -- an
#: unreadable or incomplete corpus, an unmappable status, a
#: misconfiguration -- as opposed to exit 1, "judged, and stale". The
#: gate reports the two differently: a stale document is fixed by
#: regenerating it, and an unjudgeable corpus is not.
EXECUTION_INDEX_CHECK_UNJUDGEABLE: int = 2

#: Seconds an applicability *probe* may take before the check gives up
#: on it. A probe is ``git ls-tree`` reading one path; it measures at
#: roughly 17 ms on this machine. The ceiling is deliberately an order
#: of magnitude tighter than
#: :data:`EXECUTION_INDEX_CHECK_TIMEOUT`: it exists to stop a wedged
#: git from holding the merge open, not to measure the probe.
EXECUTION_INDEX_PROBE_TIMEOUT: int = 30

#: Seconds any other short read-only git probe may take before it is
#: given up on. The same reasoning as
#: :data:`EXECUTION_INDEX_PROBE_TIMEOUT`: a probe reads one thing, so a
#: wedged git must not hold the merge open. A probe that times out
#: answers "cannot tell", and every caller treats that as a refusal to
#: proceed rather than as a reason to carry on.
GIT_PROBE_TIMEOUT: int = 30

#: The repository root of the checkout running the pipeline. This is a
#: *fallback* for the trusted root, and it is only right when the
#: pipeline is imported from the main checkout. It is **not** right when
#: the pipeline is imported from the tree under judgement -- which is
#: what ``python -m mahavishnu.core.merge_to_main`` does, because
#: ``-m`` puts the current directory first on ``sys.path`` and this
#: repo's editable install is a plain path ``.pth`` that loses to it.
#: The candidate's own package then wins the import, and a root derived
#: from the imported module's location is the candidate's own tree.
#: :func:`_trusted_repo_root` resolves the trusted root from the tree
#: under judgement instead, which is the only resolution that holds on
#: every path.
TRUSTED_REPO_ROOT: Path = Path(__file__).resolve().parents[2]

#: The files and directories whose contents decide what the generator
#: renders. A candidate that changes any of them cannot be refereed by
#: the trusted generator — the two answer the question differently — so
#: the check reports the divergence instead of comparing two different
#: rulesets and calling the difference "staleness".
#:
#: The set is the generator's own inputs: its entry point, the package
#: that ranks and renders (``plan_execution_index``), the package that
#: walks the corpus (``plan_index``), the ranker that produces the
#: Reason column (``core/task_ordering``). All three leaf modules are
#: leaves: they import nothing else from this package, so the set is
#: closed.
#:
#: The MCP tool registry used to be in this set, because the surface
#: catalogue read ``TOOL_VERSIONS``. The catalogue is gone -- the index
#: states a requirement rather than naming a registry entry -- so the
#: registry is no longer an input, and a branch that registers a new MCP
#: tool no longer needs an extra landing step.
#:
#: Two content inputs are deliberately *not* in the set, because they
#: are data rather than rules: the pool registry and the skills
#: catalogue. The trusted generator reads the trusted checkout's copies
#: of both, so a branch that adds a pool type or a skill can produce a
#: stale verdict that no corpus change caused. That is the
#: machine-dependence the 2026-11-29 audit records as finding #9, and
#: it is a reason to fix that finding, not to widen this set.
#:
#: The **ecosystem manifest** is a third content input, and it is not in
#: the set either -- for the opposite reason. The generator reads it
#: from the tree it is rendering (``--repo-root`` selects it), so the
#: trusted generator and the candidate agree on it by construction: a
#: branch that changes the manifest renders its own index under the same
#: manifest, and the comparison is between two answers to the same
#: question. Only an input read from the *trusted* checkout needs
#: protecting, because only that one can differ from the candidate's.
GENERATOR_INPUT_FILES: tuple[Path, ...] = (
    EXECUTION_INDEX_CHECK,
    Path("mahavishnu") / "core" / "task_ordering.py",
)
GENERATOR_INPUT_DIRS: tuple[Path, ...] = (
    Path("mahavishnu") / "plan_execution_index",
    Path("mahavishnu") / "plan_index",
)

#: The repository's MCP tool-surface guard, relative to the repository
#: root. It analyses the tool names the fleet serves and fails on a
#: duplicate bare name, an empty description, registry drift, a
#: parameter-signature drift, a stale ``KNOWN_TOOLS`` entry, or a
#: missing component prefix.
# req: REQ-MCPTD-012 — the surface guard runs in the build, not only in a test.
MCP_SURFACE_GUARD: Path = Path("scripts") / "check_mcp_tool_surface.py"

#: The snapshot the guard reads in fixture mode, relative to the root.
MCP_SURFACE_FIXTURE: Path = (
    Path("tests") / "fixtures" / "mcp_surface" / "tools_list.json"
)


def write_review_state(worktree_root: Path, state: dict[str, Any]) -> None:
    """Atomically write the review-state JSON for a worktree.

    Uses fcntl.flock for cross-process safety (in case two merge
    invocations run concurrently on the same worktree).
    """
    target = worktree_root / REVIEW_STATE_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, indent=2, sort_keys=True)
    lock_path = worktree_root / REVIEW_STATE_LOCK_FILENAME
    lock_path.touch(exist_ok=True)
    with open(lock_path, "w") as lock_fd:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            tmp = target.with_suffix(".json.tmp")
            tmp.write_text(payload)
            tmp.rename(target)
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)


def read_review_state(worktree_root: Path) -> dict[str, Any] | None:
    """Read the review-state JSON. Returns None if missing or corrupt."""
    target = worktree_root / REVIEW_STATE_FILENAME
    if not target.exists():
        return None
    try:
        return json.loads(target.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        # Corrupt or unreadable; spec REQ-014 graceful fallback.
        print(
            f"[merge_to_main] corrupt .review-state.json: {exc!r}; falling back to stage 2.",
            file=sys.stderr,
        )
        return None


def update_review_state(
    worktree_root: Path,
    update: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    """Read-modify-write the review-state JSON under the state lock.

    ``write_review_state`` takes the same lock but only around its write,
    so a caller that reads, changes one key and writes back would clobber
    a concurrent writer's fields. This helper holds ``LOCK_EX`` across the
    read, the change and the temp-file rename, so updating the sweep list
    does not erase the generalist, verdict, open findings or reviewers
    another round recorded. Returns the state it wrote.
    """
    target = worktree_root / REVIEW_STATE_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = worktree_root / REVIEW_STATE_LOCK_FILENAME
    lock_path.touch(exist_ok=True)
    state: dict[str, Any] = {}
    with open(lock_path, "w") as lock_fd:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            if target.exists():
                try:
                    loaded = json.loads(target.read_text())
                except json.JSONDecodeError, OSError:
                    loaded = None
                if isinstance(loaded, dict):
                    state = loaded
            update(state)
            payload = json.dumps(state, indent=2, sort_keys=True)
            tmp = target.with_suffix(".json.tmp")
            tmp.write_text(payload)
            tmp.rename(target)
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    return state


# req: REQ-REVECON-003
def record_review_sweep_list(
    worktree_root: Path,
    sweep_list: dict[str, Any],
) -> None:
    """Record the branch's sweep list in the review state, under the lock."""

    def _set_sweep_list(state: dict[str, Any]) -> None:
        state[REVIEW_STATE_SWEEP_LIST_KEY] = sweep_list

    update_review_state(worktree_root, _set_sweep_list)


def _git_rev_parse(worktree_root: Path, rev: str) -> str | None:
    """Best-effort ``git rev-parse`` for a review-state field.

    Returns ``None`` when git cannot answer -- a non-git directory, an
    unresolvable ref, a timeout -- so a missing hash never blocks the
    state write and never compares equal to anything for the skip: a
    tree the pipeline cannot identify is reviewed rather than reused.
    """
    return _git_output(worktree_root, ["rev-parse", rev]) or None


# req: REQ-MERGEREV-002
def make_review_state(
    ephemeral_branch: str,
    base: str,
    pre_rebase_base_sha: str,
    stages_completed: list[str],
    current_stage: str,
    stage_failed: str | None,
    reviewers_invoked: list[dict[str, Any]],
    audit_log_path: str | None,
    session_buddy_reflection_id: str | None,
    *,
    generalist: str | None = None,
    tree_hash: str | None = None,
    base_sha: str | None = None,
    verdict: str | None = None,
    open_findings: list[dict[str, Any]] | None = None,
    review_summary: dict[str, Any] | None = None,
    sweep_list: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct a fresh review-state dict per spec §4.4 schema.

    ``generalist`` names the generalist the review round used. It is
    the rotation's "last generalist": the next round reads it and picks
    the entry after it. The key is added here, in the constructor, so
    a later phase extends the state through the same seam rather than
    through a second, parallel file.

    ``tree_hash`` is the git tree hash the review judged, ``base_sha``
    the commit the diff was taken against, and ``verdict`` the aggregate
    verdict the round returned. Together they bind the review to the
    content it judged: stage 2 reuses the review only when both hashes
    still match and the verdict was a pass. ``open_findings`` names the
    findings a non-passing round left open, with the reviewer that
    raised each, so the next round can answer them. ``review_summary``
    records the round's dispatch count, wall-clock and the number of
    findings it was scoped to, for the dev-log entry. ``sweep_list`` is
    the branch's recorded sweep list, anchored to a commit, which a later
    round trusts instead of re-deriving the diff.
    """
    return {
        "schema_version": REVIEW_STATE_SCHEMA_VERSION,
        "ephemeral_branch": ephemeral_branch,
        "base": base,
        "pre_rebase_base_sha": pre_rebase_base_sha,
        "stages_completed": stages_completed,
        "current_stage": current_stage,
        "stage_failed": stage_failed,
        "reviewers_invoked": reviewers_invoked,
        "audit_log_path": audit_log_path,
        "session_buddy_reflection_id": session_buddy_reflection_id,
        REVIEW_STATE_GENERALIST_KEY: generalist,
        REVIEW_STATE_TREE_KEY: tree_hash,
        REVIEW_STATE_BASE_SHA_KEY: base_sha,
        REVIEW_STATE_VERDICT_KEY: verdict,
        REVIEW_STATE_OPEN_FINDINGS_KEY: open_findings or [],
        "review_summary": review_summary,
        REVIEW_STATE_SWEEP_LIST_KEY: sweep_list,
    }


# req: REQ-REVECON-002
def read_review_generalist(worktree_root: Path) -> str | None:
    """The generalist the last review round on this worktree used.

    ``None`` when the worktree has no review state, or when the state
    does not name a generalist -- a rotation with nothing to advance
    from starts at the head of the pool.
    """
    state = read_review_state(worktree_root)
    if state is None:
        return None
    recorded = state.get(REVIEW_STATE_GENERALIST_KEY)
    if isinstance(recorded, str) and recorded:
        return recorded
    return None


# req: REQ-MERGEREV-003
def _review_state_is_reusable(
    state: dict[str, Any] | None,
    worktree_root: Path,
    branch: str,
    base: str,
) -> bool:
    """Whether the last passing review still describes this tree and base.

    Three conditions must all hold, and each one is a separate reason a
    needed review must run again:

    1. the tree hash matches the branch's current tree -- a tracked file
       changed moves it, so the content judged is no longer the content
       under review;
    2. the base SHA matches the branch's current base -- the diff is
       ``base...branch``, so the same tree against a different base is a
       different review;
    3. the last recorded aggregate verdict is ``proceed`` -- an
       ``iterate`` or ``block`` round left findings open, so there is
       nothing to reuse.

    A missing hash on either side never matches: a tree the pipeline
    cannot identify is reviewed rather than reused.
    """
    if not isinstance(state, dict):
        return False
    recorded_tree = state.get(REVIEW_STATE_TREE_KEY)
    recorded_base = state.get(REVIEW_STATE_BASE_SHA_KEY)
    verdict = state.get(REVIEW_STATE_VERDICT_KEY)
    if not recorded_tree or not recorded_base or verdict != "proceed":
        return False
    current_tree = _git_rev_parse(worktree_root, f"{branch}^{{tree}}")
    if not current_tree or current_tree != recorded_tree:
        return False
    current_base = _git_rev_parse(worktree_root, base)
    return bool(current_base) and current_base == recorded_base


def _open_findings_of(verdicts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The findings a round left open, each naming the reviewer that raised it.

    Only a reviewer verdict that asks for a change (``needs_adjustment``)
    or blocks (``block``) is a finding. A dispatch that failed, timed out
    or could not be read is not a finding about the code, so it does not
    scope the next round to that reviewer. Whether the findings narrow
    the next round at all is decided by :func:`_focused_reviewers`, which
    reads the recorded aggregate verdict as well as these findings.
    """
    findings: list[dict[str, Any]] = []
    for verdict in verdicts:
        decision = verdict.get("decision")
        agent = verdict.get("agent")
        if decision not in OPEN_FINDING_DECISIONS:
            continue
        if not isinstance(agent, str) or not agent:
            continue
        findings.append(
            {
                "agent": agent,
                "decision": str(decision),
                "note": str(verdict.get("note", "")),
            }
        )
    return findings


def _state_open_findings(state: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The open findings recorded in a review state, or ``[]``."""
    if not isinstance(state, dict):
        return []
    raw = state.get(REVIEW_STATE_OPEN_FINDINGS_KEY)
    if not isinstance(raw, list):
        return []
    findings: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        agent = item.get("agent")
        if isinstance(agent, str) and agent:
            findings.append(
                {
                    "agent": agent,
                    "decision": str(item.get("decision", "")),
                    "note": str(item.get("note", "")),
                }
            )
    return findings


def _focused_reviewers(
    findings: list[dict[str, Any]],
    *,
    recorded_verdict: str | None = None,
) -> list[str] | None:
    """The reviewers whose findings are open, in first-seen order.

    Returns ``None`` when no finding names a reviewer: the full ensemble
    runs. A re-review whose findings came from the whole ensemble still
    dispatches the whole ensemble.

    Narrowing also requires the last recorded aggregate verdict to be
    ``iterate``. A round that ended ``error``, ``timeout``,
    ``unreadable``, ``unsafe`` or ``block`` was not a complete
    ``needs_adjustment`` round -- an error or timeout round can still
    have recorded the one reviewer that did answer as a finding -- so
    the next round runs the full ensemble. Narrowing after such a round
    would let one pass outrank a reviewer that was never reached.
    """
    if recorded_verdict != "iterate":
        return None
    reviewers: list[str] = []
    for finding in findings:
        agent = finding.get("agent")
        if isinstance(agent, str) and agent and agent not in reviewers:
            reviewers.append(agent)
    return reviewers or None


def _normalise_focused_reviewers(
    reviewers: list[str] | None,
) -> list[str] | None:
    """Normalise a reviewer subset once: empty or absent means full ensemble.

    ``None`` and ``[]`` both mean "no subset": every caller that turns
    this into a dispatch and a focused rule must read the same answer,
    or an empty subset would dispatch the full ensemble under the
    one-reviewer focused aggregate rule.
    """
    if not reviewers:
        return None
    return list(dict.fromkeys(reviewers))


def _review_summary_from_state(worktree_root: Path) -> dict[str, Any] | None:
    """The last round's review summary for the dev-log entry, or ``None``.

    Reads what the review stage recorded: the reviewed tree, the
    aggregate verdict, the round's reviewer-dispatch count and
    wall-clock, and how many open findings the re-review was scoped to.
    """
    state = read_review_state(worktree_root)
    if not isinstance(state, dict):
        return None
    recorded = state.get("review_summary")
    summary = recorded if isinstance(recorded, dict) else {}
    return {
        "tree_hash": state.get(REVIEW_STATE_TREE_KEY),
        "verdict": state.get(REVIEW_STATE_VERDICT_KEY),
        "dispatch_count": summary.get("dispatch_count"),
        "wall_clock_s": summary.get("wall_clock_s"),
        "findings_count": summary.get("findings_count"),
    }


def record_review_round(
    worktree_root: Path,
    *,
    generalist: str | None = None,
    ephemeral_branch: str,
    base: str,
    current_stage: str,
    reviewers_invoked: list[dict[str, Any]],
    tree_hash: str | None = None,
    base_sha: str | None = None,
    verdict: str | None = None,
    open_findings: list[dict[str, Any]] | None = None,
    review_summary: dict[str, Any] | None = None,
    sweep_list: dict[str, Any] | None = None,
) -> None:
    """Write the review round's record to the worktree's review state.

    This is the production write of the review state. It goes through
    :func:`update_review_state` -- the locked read-modify-write -- and
    not through :func:`write_review_state`, which takes the lock only
    around its write and would clobber a concurrent writer's fields.
    The round's fields go in through :func:`make_review_state` -- the
    constructor every reader of that file already goes through.

    ``tree_hash`` and ``base_sha`` are computed best-effort from git
    when the caller does not pass them. On a non-git directory both stay
    ``None``, which is written as-is and never satisfies the skip.

    Two fields are deliberately left empty:

    - ``pre_rebase_base_sha`` is empty because the base SHA before the
      rebase is not known at review time. Stage 4's re-verification
      reads it and stays inert until some phase records it.
    - ``stages_completed`` is empty because the pipeline does not track
      the stages it has completed. Filling it in would change how the
      pre-push consolidation gate classifies a sibling worktree, and
      that classification is not this phase's to change.

    The round's fields replace the state wholesale, so a marker another
    writer left is erased by this round. Inside one pipeline run that
    cannot bite -- stage 2 precedes the stage-4.5 gate that writes the
    marker, and the two are never concurrent. Across runs it is the "the
    operator re-ran the merge by hand" path, where clearing the marker is
    arguably the right answer: they resolved it.

    **The sweep list is the exception.** When the caller does not pass
    ``sweep_list``, the one already on disk is carried through the locked
    read-modify-write: the prompt builder records a fresh list before the
    round is dispatched, and this writer must not erase it. Passing
    ``sweep_list`` explicitly replaces it.

    Concurrency still bites the sticky marker: ``write_review_state``
    takes the lock only around the write, and
    :func:`_write_sticky_failure_marker` takes no lock at all and writes
    in place. Two merge invocations on one worktree -- one at stage 2,
    one at stage 4.5 -- can each lose the other's write. That weakness
    in the marker writer predates this phase; what this phase adds is
    the second writer that makes it reachable.
    """
    resolved_tree = tree_hash or _git_rev_parse(
        worktree_root, f"{ephemeral_branch}^{{tree}}"
    )
    resolved_base = base_sha or _git_rev_parse(worktree_root, base)
    new_state = make_review_state(
        ephemeral_branch=ephemeral_branch,
        base=base,
        pre_rebase_base_sha="",
        stages_completed=[],
        current_stage=current_stage,
        stage_failed=None,
        reviewers_invoked=reviewers_invoked,
        audit_log_path=None,
        session_buddy_reflection_id=None,
        generalist=generalist,
        tree_hash=resolved_tree,
        base_sha=resolved_base,
        verdict=verdict,
        open_findings=open_findings,
        review_summary=review_summary,
        sweep_list=sweep_list,
    )

    def _replace(state: dict[str, Any]) -> None:
        if sweep_list is None:
            recorded_sweep = state.get(REVIEW_STATE_SWEEP_LIST_KEY)
            if isinstance(recorded_sweep, dict):
                new_state[REVIEW_STATE_SWEEP_LIST_KEY] = recorded_sweep
        state.clear()
        state.update(new_state)

    update_review_state(worktree_root, _replace)


#: Control characters, including ESC (0x1b) which opens an ANSI escape.
#: Newlines are excluded here on purpose -- they are handled by the
#: whitespace collapse below, which turns them into a space rather than
#: deleting them (deleting would join two words into one).
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

#: Credential-shaped substrings. A reviewer that copies a secret out of
#: the diff under review would otherwise land it in the operator's log --
#: a log the operator reads, greps and pastes from.
_CREDENTIAL_RE = re.compile(
    r"\b(?:sk|pk|ghp|gho|github_pat|xox[baprs])[-_][A-Za-z0-9_-]{12,}\b",
    re.IGNORECASE,
)

#: The longest reviewer note printed to the operator's stderr. A note is
#: model-authored free text, so its length is bounded: one reviewer must
#: not be able to flood the log.
#:
#: The bound has to leave the finding room to FIT. The note is where the
#: finding that justifies the verdict goes -- the prompt says so -- and
#: the reply budget the prompt declares
#: (``REVIEW_REPLY_BUDGET_CHARS``, 1,500) is the whole reply: the
#: verdict block, the note inside it, and whatever analysis precedes
#: it. A 500-character note was a third of that budget, so a reviewer
#: writing a fuller finding had it cut mid-sentence: a real
#: architectural finding arrived as its first half and a guess. The
#: note is now 1,200 -- most of the reply budget, leaving room for the
#: analysis and the block itself -- and the number the reviewer is
#: told is read from this constant, so the two cannot drift.
#:
#: What the cap does NOT do is sanitise: control characters are
#: stripped, credential-shaped substrings are masked and whitespace is
#: collapsed BEFORE the length is taken, so a longer note carries no
#: more injection or secret-leak risk than a short one. The cap's own
#: cost is the length of the stderr line it allows, and that is the
#: whole of it.
MAX_NOTE_LENGTH: int = 1_200

#: How much of a reviewer's note the stage-2 reason carries.
#:
#: The same cap the stderr path applies, so the MCP surface carries
#: exactly what the console carries. A shorter limit here was a
#: false economy: the reason exists to deliver the finding, and an
#: operator who cannot read stderr was getting 200 characters of a
#: note the console shows in full.
#:
#: The bound is applied by ``sanitize_note``, which masks
#: credential-shaped substrings and strips control characters on the
#: way through. The total length of the reason scales with the number
#: of reviewers, so it is this per note and not a separate ceiling.
REASON_NOTE_LIMIT: int = MAX_NOTE_LENGTH


def sanitize_note(note: str, *, limit: int = MAX_NOTE_LENGTH) -> str:
    """Make a reviewer's free-form note safe to print.

    The note is the remainder of a reviewer's reply -- model-authored text
    we did not write -- and it reaches the operator's stderr verbatim (see
    ``_format_verdicts`` and the retry message in ``run_review``). So it
    is made safe before it is trusted:

    * control characters are stripped, so an ANSI escape cannot repaint
      the terminal;
    * credential-shaped substrings are masked, so a secret copied out of
      the diff under review does not reach a log;
    * whitespace is collapsed to one line, so a note carrying a newline
      cannot forge a second verdict's log line;
    * the length is capped, and a truncated note keeps a trailing ``...``
      so a cut note is not mistaken for a whole one.

    The note is *kept*, not dropped. It is what tells a reviewer that had
    no opinion apart from one that never finished; dropping it would
    regress the reason the note was surfaced in the first place.
    """
    cleaned = _CONTROL_CHAR_RE.sub(" ", note)
    cleaned = _CREDENTIAL_RE.sub("<redacted>", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > limit:
        cleaned = cleaned[:limit].rstrip() + "..."
    return cleaned


#: The name of the structured-output tool call the dispatcher accepts
#: opportunistically when a harness emits one. The prompt does not name it:
#: the shipped review worker is a one-shot ``claude -p`` session whose
#: command (``mahavishnu/workers/registry.py``) exposes no
#: ``submit_verdict`` tool, and the pool route has no flag through which a
#: JSON schema could be handed to the CLI. The ``<verdict>`` text block
#: therefore remains the contract the prompt asks for.
REVIEW_VERDICT_TOOL_NAME: str = "submit_verdict"


class MergeReviewVerdict(BaseModel):
    """The typed verdict validated when a harness emits a verdict tool call.

    The ``<verdict>`` text block is STILL the contract: the shipped
    review worker is a one-shot ``claude -p`` session with no
    ``submit_verdict`` tool, so the prompt asks for the text block and
    never names a tool its harness does not expose. This model is the
    schema a structured verdict is validated through when a harness does
    emit a ``submit_verdict`` tool call -- an intentional opportunistic
    seam accepted by :func:`parse_verdict` and the dispatcher's
    ``extract_structured_verdict``, not a replacement for the block.

    The pydantic-ai ``ToolOutput`` spec that would hand this model to an
    agent has no production caller (the review worker cannot take it),
    so it was removed rather than left as a built-not-wired spec.
    """

    model_config = ConfigDict(extra="forbid")

    decision: Literal["pass", "needs_adjustment", "block"] = Field(
        description=(
            "pass when the change is ready to merge; needs_adjustment when "
            "it should be revised and re-reviewed; block when it must not "
            "merge."
        )
    )
    note: str = Field(
        min_length=1,
        description="The findings that justify the decision, in prose.",
    )

    @field_validator("note")
    @classmethod
    def _note_must_not_be_blank(cls, value: str) -> str:
        """Reject a blank note: a verdict has to carry its findings."""
        if not value.strip():
            raise ValueError("note must carry the findings for the decision")
        return value


def _verdict_from_structured(structured: Any) -> dict[str, str]:
    """Normalise a structured verdict object into the pipeline verdict dict.

    The dispatcher can hold a different copy of this module than the
    pipeline (``python -m mahavishnu.core.merge_to_main`` loads it as
    ``__main__``), so its :class:`MergeReviewVerdict` class can differ from
    this one. The payload is read by its fields and re-validated through
    this module's model rather than by ``isinstance``. A payload that does
    not validate is a fail-loud ``unreadable`` verdict.
    """
    payload = (
        dict(structured)
        if isinstance(structured, Mapping)
        else {
            "decision": getattr(structured, "decision", None),
            "note": getattr(structured, "note", ""),
        }
    )
    try:
        verdict = MergeReviewVerdict.model_validate(payload)
    except ValidationError as exc:
        return {
            "decision": DECISION_UNREADABLE,
            "note": sanitize_note(f"malformed: structured verdict was invalid: {exc}"),
        }
    return {"decision": verdict.decision, "note": sanitize_note(verdict.note)}


def parse_verdict(
    agent_text: str | MergeReviewVerdict | Mapping[str, Any],
) -> dict[str, str]:
    """Read a reviewer's verdict: its ``<verdict>`` text block, or a typed
    object when a dispatcher attaches one.

    The worker is a one-shot ``claude -p`` session with no
    ``submit_verdict`` tool, so the text block is the contract the prompt
    asks for. A :class:`MergeReviewVerdict` (or mapping) extracted by the
    dispatcher from a ``submit_verdict`` tool call -- present only when a
    harness emits the output tool -- is validated here; whether it agrees
    with any ``<verdict>`` block in the same reply is
    :func:`_reply_verdict`'s check.

    Per spec §4.4 the review gates on the parser: a reply that cannot be
    read returns the error verdict (fail-loud), so the merge stops without
    claiming that a reviewer objected. The 'note' field carries either
    the agent's explanation (on success) or a 'malformed: ...' string
    describing what was wrong (on failure).

    The agent's explanation is model-authored free text, so it is
    sanitized on the way in -- this is the only point where a note
    enters the pipeline, so sanitizing here covers every consumer of a
    verdict (the retry message, the operator-facing summary, and the
    persisted review state).

    **One block, or none.** The reply is read only when exactly one
    block could be the reviewer's answer. The prompt asks the reviewer
    to put its verdict block last, with any analysis before it -- and an
    analysis that quotes a line of code can carry a literal
    ``<verdict>...</verdict>`` in it. A review of this branch quoted
    the integration test's own reply-builder line, and the parser took
    the quote as the verdict: the reviewer had said ``decision: pass``,
    and the merge read a note that was a fragment of Python. So a
    reply carrying two possible answers is refused rather than parsed,
    and the reviewer is asked again.

    **Two blocks, and the parser refuses.** A quoted block with a
    single-word decision and a prose note is indistinguishable from a
    verdict the reviewer wrote, and reviewers of this repo quote source
    lines verbatim. Picking one of two candidates could open the
    ensemble gate on a verdict nobody wrote -- two passes are enough to
    proceed -- so the parser refuses: more than one candidate is a
    fail-loud ``malformed`` note, and the retry path gives the
    reviewer another chance to answer unambiguously.

    There is no tie-break to fall back on, and that is deliberate. A
    block standing on its own line is usually the reviewer's, but a
    quotation of a verdict block also stands on its own line -- and the
    mirror of that mistake is the same mistake: a reviewer that wrote
    its verdict inside a sentence and quoted a block beneath it would
    have the QUOTE read as the answer. Position cannot separate those
    two replies, so the parser refuses both.

    The same reasoning rules out the OTHER way of telling them apart:
    by their surroundings. A block inside a quoted literal is usually
    a quotation, but a reviewer that wraps its own verdict in quote
    marks would be hidden by that rule -- and what a rule hides, a rule
    can promote to be the only candidate, which is how a quoted
    ``pass`` opens the gate.

    So the only shapes the parser acts on are the ones a genuine
    verdict **cannot** have: a note that is nothing but template
    placeholders (``{failure}``), and a decision word that is the
    prompt's alternatives joined by a pipe. A reviewer's note is prose
    and its decision word is one word. Everything else is either the
    answer or a reason to refuse.

    A block that names no known decision decides nothing on its own,
    and it does not poison the blocks around it: a reviewer whose last
    block is fine has answered, whatever it quoted earlier. But it is
    not skipped in favour of an earlier block either -- when the LAST
    block is one the pipeline cannot read, the parser reports it,
    because reporting an earlier quote as the verdict would hide the
    reviewer's own answer and let the review pass on the strength of a
    line of code.

    A reply that cannot be read is recorded as
    :data:`DECISION_UNREADABLE`, not as :data:`DECISION_ERROR`: the
    review DID happen, and the pipeline cannot tell whether that
    reviewer objected. The dispatcher's own failure reports no longer
    travel as text at all -- they arrive as a
    :class:`DispatchFailure` -- so a reviewer's verdict is never
    demoted by the shape of its own note. The prefix
    ``DISPATCH_FAILED_PREFIX`` survives on the failure's note, where
    :func:`_is_retryable` reads it: a dispatch that failed says
    nothing about the code, and is worth another try. A dispatch that
    failed *permanently* carries the sibling prefix and is not
    retried.
    """
    if not isinstance(agent_text, str):
        return _verdict_from_structured(agent_text)
    matches = list(VERDICT_RE.finditer(agent_text))
    # req: REQ-MERGEREV-006
    blocks: list[tuple[str, str, bool]] = []
    for match in matches:
        decision_raw = match.group(1).strip().lower()
        note_raw = (match.group(2) or "").strip()
        if PLACEHOLDER_NOTE_RE.match(note_raw):
            # A quoted template: the note is a placeholder, not prose.
            # A reviewer's note is prose, so a genuine verdict cannot
            # have this shape -- skipping it cannot hide one.
            continue
        if VERDICT_CONTRACT_SEPARATOR in decision_raw:
            # The prompt's contract, quoted back. A genuine decision
            # word is one word, so this cannot hide one either.
            continue
        blocks.append((decision_raw, note_raw, decision_raw in VALID_DECISIONS))
    if not blocks:
        if matches:
            return {
                "decision": DECISION_UNREADABLE,
                "note": (
                    "malformed: the reply carried only quoted verdict templates, "
                    "no verdict of the reviewer's own"
                ),
            }
        return {
            "decision": DECISION_UNREADABLE,
            "note": "malformed: <verdict> block not found in agent response",
        }
    last_decision, _last_note, last_known = blocks[-1]
    if not last_known:
        # The LAST block the reviewer wrote names a decision the
        # pipeline does not know. Fail loud rather than read an earlier
        # block: reporting an earlier quote as the verdict would hide
        # the reviewer's own answer, and the review would pass on the
        # strength of a line of code.
        #
        # An unknown decision word EARLIER in the reply does not
        # poison it: a reviewer whose last block is fine has answered,
        # whatever it quoted earlier.
        return {
            "decision": DECISION_UNREADABLE,
            "note": f"malformed: unknown decision {last_decision!r}",
        }
    reviewer_verdicts: list[tuple[str, str]] = [
        (d, n) for d, n, known in blocks if known
    ]
    if len(reviewer_verdicts) > 1:
        # More than one block could be the reviewer's own verdict, so
        # which one it is cannot be told from the reply -- a quoted
        # line with a prose note looks exactly like a verdict, and
        # reviewers of this repo quote source lines verbatim. Fail loud
        # rather than pick one: a wrong pick can open the ensemble
        # gate on a verdict nobody wrote.
        #
        # There is no tie-break to fall back on. A block that stands
        # on its own line is usually the reviewer's, but a quotation
        # of a verdict block also stands on its own line -- and the
        # mirror of that mistake is the same mistake: a reviewer that
        # writes its verdict inside a sentence and quotes a block
        # beneath it would have the QUOTE read as the answer. Position
        # cannot separate the two, so the reply is refused and the
        # reviewer is asked again.
        return {
            "decision": DECISION_UNREADABLE,
            "note": (
                "malformed: the reply carried more than one verdict block, "
                "so the reviewer's own cannot be identified"
            ),
        }
    decision_raw, note_raw = reviewer_verdicts[0]
    # A reviewer's own verdict is never demoted by the shape of its
    # note. The dispatcher's failure reports arrive as a
    # ``DispatchFailure`` value, so the pipeline's own failures are
    # told apart by provenance rather than by a prefix a reply could
    # quote.
    return {"decision": decision_raw, "note": sanitize_note(note_raw)}


# In-repo generalist pool per spec §4.4 (verified 2026-10-03). The
# generalist is not rolled: it is the next entry in this list after the
# one the last round used, wrapping around the end.
#: A review that produced no answer is worth another try: the
#: reply could not be read, or the dispatch itself failed. Both mean
#: the review did not happen, which is not the same as a reviewer
#: that had no opinion.
_RETRYABLE_NOTE_PREFIXES: tuple[str, ...] = ("malformed",)


# req: REQ-MERGEREV-001
def _is_retryable(note: str) -> bool:
    """Whether a reply that produced this note should be retried.

    Two ways a review fails to arrive: the reply could not be read
    (``malformed: ...``), or the dispatch itself failed
    (``the dispatch failed: ...``). Both are retried, because a server
    that could not be reached and a reviewer whose reply was cut off
    are both worth another try — and a failure that survives the retry
    budget still stops the merge, so the gate is not weakened.

    A dispatch that failed **permanently** is not retried: the pool
    refused the task's shape, or it cannot honour the isolation the
    review asked for, and neither changes between attempts. The
    permanent prefix deliberately does not start with the transient one
    — ``permanently`` where the transient form has a colon — so this
    check does not match it.
    """
    return note.startswith(_RETRYABLE_NOTE_PREFIXES) or note.startswith(
        DISPATCH_FAILED_PREFIX
    )


def _retry_wait_seconds(note: str) -> float:
    """The pool's own advice on when to come back, in seconds.

    The pool answers a refusal with the seconds until its window
    opens, and its own contract says the caller consumes that value to
    back off. A retry that fires immediately is the same request in the
    same saturated window, so it fails the same way -- the retry has
    to wait for the window the pool named, or it is not a retry at all.

    Returns ``0.0`` when the pool gave no advice: there is nothing to
    wait for, and waiting an arbitrary interval would only make the
    pipeline slower without making the next attempt more likely to
    succeed. The pool treats ``0`` as no-hint too, so the two agree.
    """
    match = RETRY_AFTER_MARKER_RE.search(note)
    if match is None:
        return 0.0
    return float(match.group(1))


AGENT_POOL: list[str] = [
    "performance-review-specialist",
    "test-coverage-review-specialist",
    "critical-audit-specialist",
    "documentation-review-specialist",
    "qa-strategist",
    "observability-incident-lead",
    "architecture-council",
]

# Code-quality specialist per spec §4.4. The spec leaves room for a
# plugin-supplied pr-review-toolkit:code-reviewer fallback; for v1 the
# in-repo critical-audit-specialist is the only available code-reviewer.
_CODE_QUALITY_AGENT: str = "critical-audit-specialist"


# req: REQ-REVECON-002
def select_generalist(generalist_pool: list[str], last_generalist: str | None) -> str:
    """The next generalist in the pool after the one used last.

    The rotation is deterministic and auditable: the entry after the
    one the last round used, wrapping around the end of the pool. A
    pool of one entry selects that entry -- the rotation of a single
    entry is itself -- so a caller can still pin the generalist by
    pinning the pool.

    ``last_generalist`` that is not in the pool (the pool changed under
    the state, or a caller pinned a pool of its own) starts the
    rotation at the head of the pool rather than guessing.
    """
    if not generalist_pool:
        raise ValueError("the generalist pool is empty; there is nobody to select")
    if last_generalist is None or last_generalist not in generalist_pool:
        return generalist_pool[0]
    index = generalist_pool.index(last_generalist)
    return generalist_pool[(index + 1) % len(generalist_pool)]


def _ensemble_outcome_is_settled(decisions: list[str], total: int) -> bool:
    """Whether the reviewers that answered have already fixed the outcome.

    A reviewer still running can only change the round's outcome if it
    could still produce it -- and once the outcome is settled, waiting for
    it spends the stage's budget to learn nothing. The settled cases are:

    - any ``block`` reply: it outranks every other verdict, so no pending
      reply can change the aggregate or replace its finding;
    - every reviewer has answered: there is nobody left to await.

    Every other decision leaves a pending ``block`` able to outrank it and
    replace the aggregate verdict and note, so the round keeps waiting.
    That includes ``unsafe``, ``unreadable`` and the ``needs_adjustment``
    with no quorum left: those prove the merge will not proceed, but a
    pending block still carries the finding the operator most needs.
    An ``error`` does NOT settle the round either: a failed dispatch means
    nobody was asked, so the reviewers that have not answered yet can
    still decide the aggregate.
    """
    if "block" in decisions:
        return True
    return len(decisions) >= total


def run_review(
    domain_specialist: str,
    generalist_pool: list[str],
    prompt: str,
    dispatcher: Callable[[str, str], str | DispatchReply | DispatchFailure],
    *,
    attempts: int = REVIEW_RETRY_ATTEMPTS,
    deadline: float | None = None,
    last_generalist: str | None = None,
    reviewers: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Run a 3-agent ensemble review (REQ-004, spec §4.4).

    Dispatches the prompt to three reviewers:
      1. ``domain_specialist`` (worker-supplied; default ``python-pro`` upstream)
      2. ``_CODE_QUALITY_AGENT`` (constant)
      3. the generalist the rotation picks from ``generalist_pool``
         (default ``AGENT_POOL``): the entry after the one used last,
         wrapping around the end of the pool.

    ``last_generalist`` is the generalist the previous round used, as
    the review state records it. The choice is a rotation, not a roll:
    the same pool and the same recorded state always select the same
    generalist, and what a round paid is attributable to a named
    agent. A pool of one entry still selects that entry, so a caller
    can still pin the generalist by pinning the pool.

    ``reviewers`` scopes the round to an explicit subset -- Phase 3's
    focused re-review dispatches only the reviewers whose findings are
    open. When given, those reviewers (and only those) are dispatched,
    and the returned list holds one record per reviewer in that order.
    ``None`` and an empty list (normalised to ``None``) keep the
    three-reviewer ensemble.

    The three run **concurrently**. Each dispatch is an I/O-bound MCP
    round trip to a Mahavishnu worker pool, so dispatching them one
    after another paid the slowest reviewer's latency three times over —
    a twenty-minute review that was really three concurrent reviews.
    Threading keeps the synchronous dispatcher signature and the
    per-agent retry loop exactly as they were, and each dispatch already
    owns its event loop (``asyncio.run`` per call), so the three do not
    share one.

    Each agent's response is parsed via ``parse_verdict``; missing or
    malformed verdict blocks already fail-loud to ``decision='error'``,
    which stops the merge without claiming a reviewer objected.

    A reviewer whose reply could not be *read* is retried. A review
    that never arrived is not a review that had no opinion: the MCP
    server restarting mid-dispatch and the reviewer's CLI being
    interrupted both read exactly like a reviewer with no opinion, and
    both are worth another attempt. A failure that survives the retry
    budget still stops the merge, so the gate is not weakened -- it is
    just no longer decided by a dropped connection, and it says which
    of the two happened.

    ``deadline`` bounds the stage's wall clock: once less than
    ``REVIEW_MIN_DISPATCH_SECONDS`` remains, no further attempt is
    made, because a dispatch that cannot be given a meaningful timeout
    is not worth its pool slot. The attempt budget and the stage budget
    answer different questions -- the first is about how many times to
    ask, the second about how long the merge may spend asking -- and
    only the second keeps a hung dispatch from turning into a
    multi-hour merge.

    Returns a list of three ``{'agent', 'decision', 'note'}`` dicts in
    dispatch order, each carrying the wall-clock seconds that reviewer's
    dispatch took and what the dispatch's result event said it cost
    (``usage``, ``total_cost_usd``, ``duration_ms``, ``num_turns`` --
    each ``None`` when the dispatch measured nothing, never ``0``). The
    caller is responsible for applying the verdict rule order (any
    block → block; any error → error; ≥2 pass → proceed; else iterate).

    **The round settles as soon as the outcome is fixed.** A reviewer
    that answers is recorded the moment it answers, and once a reviewer
    returns ``block`` -- which outranks every other verdict -- or every
    reviewer has answered, the round stops awaiting the rest: pending
    reviewers are recorded as :data:`DECISION_NOT_AWAITED` and the round
    returns without waiting out the settlement's budget. Their dispatches
    are not left running: the round's stop signal is set as it returns,
    and the default dispatcher's in-flight dispatch cancels itself on it,
    releasing its connection and pool slot. An ``unsafe``,
    ``unreadable``, ``needs_adjustment`` or ``error`` reply does not
    settle the round while a pending reviewer could still return the
    higher-priority ``block`` finding.

    **A hung reviewer costs one slot and a partial verdict.** The round
    waits for each reviewer up to the stage's budget and then returns
    what the reviewers that did answer said; a reviewer still running at
    that point is recorded as :data:`DECISION_TIMEOUT` and named in its
    note, rather than holding the round silent until it returns. Its
    dispatch may still be holding a concurrency slot, which the gate's
    own watchdog gives back -- see
    :class:`mahavishnu.core.concurrency_gate.ConcurrencyLease`.
    """
    generalist = select_generalist(generalist_pool, last_generalist)
    focused_reviewers = _normalise_focused_reviewers(reviewers)
    if focused_reviewers is not None:
        selected = tuple(focused_reviewers)
    else:
        selected = (domain_specialist, _CODE_QUALITY_AGENT, generalist)

    # Set the moment the round decides to return, for ANY reason --
    # normal return, the stage's deadline, or the error waiver. A
    # reviewer this round has stopped waiting for must never start a new
    # dispatch: the round returns about a second into a two-hour budget
    # on the waiver path, so a reviewer between retries would otherwise
    # wake, see the deadline far away, and spend a real slot, a real
    # isolated worktree and real money on a record nobody reads.
    round_stop = threading.Event()

    def _round_has_returned() -> bool:
        """Whether this round has already decided to return."""
        return round_stop.is_set()

    def _review_one(agent: str) -> dict[str, Any]:
        verdict = parse_verdict("")
        started = time.monotonic()
        # This reviewer's own clock: the retries share one ceiling with
        # the first attempt, so a reviewer that keeps getting refused
        # cannot spend the stage's whole budget by itself. The stage's
        # deadline still bounds the round as a whole.
        reviewer_deadline = started + REVIEW_REVIEWER_TIMEOUT_SECONDS
        if deadline is not None:
            reviewer_deadline = min(deadline, reviewer_deadline)
        # What the reply the verdict was parsed from says the dispatch
        # cost. A dispatcher that is not this repo's returns a plain
        # ``str``, which carries no measurement, and a dispatch that
        # failed returns a ``DispatchFailure``, which measured nothing:
        # both leave every cost field ``None``.
        cost: Any = None
        # Local to this reviewer: the prompt is shared by the three
        # concurrent dispatches, so it must not be rebound here.
        attempt_prompt = prompt
        for attempt in range(1, max(1, attempts) + 1):
            remaining = reviewer_deadline - time.monotonic()
            if remaining < REVIEW_MIN_DISPATCH_SECONDS:
                # The stage's budget is spent, or too nearly spent for a
                # dispatch to be worth its pool slot and its isolated
                # worktree. The failure stands -- and the note says so,
                # because the empty parse would otherwise claim that a
                # reviewer replied and said nothing, which is a cause
                # the operator never had.
                verdict = {
                    "decision": DECISION_ERROR,
                    "note": (
                        "the ensemble review had too little time left to "
                        "dispatch this reviewer"
                    ),
                }
                # The verdict is the pipeline's own, not a reviewer's: no
                # dispatch was made for it, so it carries no
                # measurement. A cost measured on an earlier attempt
                # would otherwise be attributed to a verdict that no
                # dispatch produced -- the quiet mis-attribution this
                # record exists to prevent. The spend that earlier
                # attempt incurred was real, but it belongs to a
                # dispatch that produced no verdict, and the field
                # here says what the dispatch whose reply became this
                # verdict cost.
                cost = None
                break
            # The one stop check, and it sits immediately before the
            # dispatch because that is the only place a new dispatch can
            # start. It covers every attempt, including the ones that
            # come after a backoff: the sleep is at the end of the loop
            # body, so the next iteration reaches this line before it
            # dispatches. The round returns about a second into a
            # two-hour budget on the failure path, so without this a
            # reviewer between retries would wake, read a stage deadline
            # that is still far away, and spend a real slot, a real
            # isolated worktree and real money on a record nobody reads.
            if _round_has_returned():
                verdict = {
                    "decision": DECISION_TIMEOUT,
                    "note": (
                        f"{DISPATCH_FAILED_PREFIX}the ensemble review had already "
                        "returned, so no further dispatch was made for this "
                        "reviewer"
                    ),
                }
                cost = None
                break
            deadline_token = _REVIEWER_DISPATCH_DEADLINE.set(reviewer_deadline)
            cancel_token = _REVIEWER_DISPATCH_CANCEL.set(round_stop)
            try:
                response = dispatcher(agent, attempt_prompt)
            finally:
                _REVIEWER_DISPATCH_CANCEL.reset(cancel_token)
                _REVIEWER_DISPATCH_DEADLINE.reset(deadline_token)
            # The dispatcher's own failure report. It arrives as a
            # value rather than as text, so it cannot be confused with
            # a reviewer's answer -- and a reviewer's answer is never
            # demoted by the shape of its own note.
            #
            # The class check is the fast path, and it is the one that
            # fires when the dispatcher holds this module. The shape
            # check is what fires when it does not: the dispatcher may
            # hold ANOTHER copy of this module (see
            # ``_DispatchFailureShape``), and then the failure it
            # raises is not an instance of this module's class, so the
            # class check alone would not see it.
            if isinstance(response, (DispatchFailure, _DispatchFailureShape)):
                # A vetoing failure is the isolation breach, where the
                # reviewer ran in the shared checkout: that is not
                # "nobody was asked", and the quorum must not be
                # reached over it.
                if response.veto:
                    decision = DECISION_UNSAFE
                else:
                    decision = DECISION_ERROR
                verdict = {
                    "decision": decision,
                    "note": sanitize_note(response.note),
                }
                cost = None
            else:
                verdict = _reply_verdict(response)
                # Duck-typed on purpose: ``merge_review_dispatcher``
                # imports this module, so importing its reply type back
                # would be a cycle. A reply that carries no measurement
                # leaves every cost field ``None``.
                cost = _reply_cost(response)
            if not _is_retryable(verdict["note"]):
                break
            if attempt < attempts:
                print(
                    f"[merge_to_main] reviewer {agent!r} returned an unreadable "
                    f"verdict ({verdict['note']}); retrying",
                    file=sys.stderr,
                )
                # The pool's advice is judged on its own, and the
                # backoff this pipeline adds on top of it is a separate
                # term. Adding the backoff first applied the cap to a
                # figure the pool never gave: an advice of 118 seconds
                # inflated to 123 tripped the 120-second cap and
                # collapsed the attempt budget back to two dispatches.
                advice = _retry_wait_seconds(verdict["note"])
                if advice > MAX_RETRY_WAIT_SECONDS:
                    # The pool asked for a wait this pipeline will not
                    # take. Retrying inside the saturated window would
                    # be refused the same way, so the merge says when
                    # to come back instead of pretending it tried.
                    print(
                        f"[merge_to_main] the pool asked to come back in "
                        f"{advice:.0f}s, which is beyond the "
                        f"{MAX_RETRY_WAIT_SECONDS:.0f}s this pipeline will "
                        "wait for the pool's advice; this reviewer is not "
                        "retried and the round records an error verdict "
                        "for it",
                        file=sys.stderr,
                    )
                    break
                # The first retry waits exactly what the pool asked for;
                # each one after it waits a little longer, because the
                # window the pool named is shared and the next caller
                # can take the slot again. The backoff term is zero on
                # the first retry, so a refusal that carried no advice
                # adds no wait there -- but the later attempts are still
                # spaced, which is where the wider budget earns itself.
                wait = advice + REVIEW_RETRY_BACKOFF_SECONDS * (attempt - 1)
                # A backoff that outlasts this reviewer's budget spends
                # the budget on waiting rather than on reviewing -- and it
                # must leave the minimum dispatch window behind, or the
                # sleep burns the whole budget and the dispatch it was
                # waiting for is then skipped.
                wait = min(
                    wait,
                    max(
                        0.0,
                        reviewer_deadline
                        - time.monotonic()
                        - REVIEW_MIN_DISPATCH_SECONDS,
                    ),
                )
                if wait > 0:
                    print(
                        f"[merge_to_main] waiting {wait:.0f}s for the pool's "
                        "window to open before retrying",
                        file=sys.stderr,
                    )
                    time.sleep(wait)
                attempt_prompt = prompt
                for marker, hint in _RETRY_HINTS.items():
                    if marker in verdict["note"]:
                        attempt_prompt = prompt + hint
                        break
        elapsed = time.monotonic() - started
        return {
            "agent": agent,
            "decision": verdict["decision"],
            "note": verdict["note"],
            "elapsed_s": f"{elapsed:.1f}",
            # What the dispatch whose reply became this verdict said it
            # cost, under the stream's own field names. A retried
            # reviewer records the attempt whose reply was kept; every
            # field is ``None`` when nothing was measured.
            "usage": getattr(cost, "usage", None),
            "total_cost_usd": getattr(cost, "total_cost_usd", None),
            "duration_ms": getattr(cost, "duration_ms", None),
            "num_turns": getattr(cost, "num_turns", None),
        }

    # The three reviewers run on daemon threads rather than in a
    # ThreadPoolExecutor: an executor joins its worker threads at
    # interpreter exit, so a reviewer that never returns would hold the
    # merge process open after the round had already returned. A daemon
    # thread cannot.
    #
    # The round waits for each reviewer up to the stage's budget, in
    # submission order, and returns what the reviewers that did answer
    # said. A reviewer still running when the budget is spent is named
    # as a dispatch failure, not as a verdict about the code.
    stage_deadline = (
        deadline
        if deadline is not None
        else time.monotonic() + REVIEW_STAGE_TIMEOUT_SECONDS
    )
    # Set by ANY attempt the moment it ends in an exception, so the round
    # notices a raising reviewer without waiting for an earlier hung one.
    # Joins run in submission order, and the raising reviewer is commonly
    # the second or third -- without this the round would sit behind the
    # first hung reviewer for the whole stage budget to reach a one-line
    # bug.
    attempt_failed = threading.Event()
    wake = threading.Event()
    review_attempts = [_ReviewAttempt(agent) for agent in selected]
    for attempt in review_attempts:
        attempt.wake = wake
    try:
        # The start loop is INSIDE the try: ``Thread.start()`` raises
        # ``RuntimeError("can't start new thread")`` under thread
        # exhaustion, and a reviewer started before the failure would
        # otherwise keep dispatching after ``run_review`` had propagated
        # the exception with the stop signal never set.
        for attempt in review_attempts:
            attempt.start(_review_one, attempt_failed)

        records = _collect_review_records(
            review_attempts,
            stage_deadline=stage_deadline,
            attempt_failed=attempt_failed,
            wake=wake,
        )
        for attempt in review_attempts:
            # A dispatcher that raised is a bug, not a review: it is
            # re-raised here, exactly as ``future.result()`` used to
            # re-raise it. What changed is that a reviewer that never
            # returns no longer hides behind it.
            if attempt.error is not None:
                raise attempt.error
        return [
            record if record is not None else attempt.record_or_abandon()
            for record, attempt in zip(records, review_attempts, strict=True)
        ]
    finally:
        # Set on every exit path -- normal return, the deadline, a
        # sibling's failure, the re-raise, and a failure while the
        # attempts were being started. A reviewer this round stopped
        # waiting for consults it before making another dispatch.
        round_stop.set()


def _record_finished_attempts(
    pending: list[tuple[int, _ReviewAttempt]],
    records: list[dict[str, Any] | None],
    decisions: list[str],
) -> None:
    """Move finished attempts out of ``pending`` and record their verdicts."""
    for index, attempt in list(pending):
        if attempt.finished.is_set():
            record = attempt.record_or_abandon()
            records[index] = record
            decisions.append(record["decision"])
            pending.remove((index, attempt))


def _record_settled_pending(
    pending: list[tuple[int, _ReviewAttempt]],
    records: list[dict[str, Any] | None],
) -> None:
    """Record settled-round attempts, including those still in flight."""
    for index, attempt in pending:
        if attempt.finished.is_set():
            records[index] = attempt.record_or_abandon()
        else:
            records[index] = _not_awaited_record(attempt.agent, attempt.elapsed())
    pending.clear()


def _join_pending_attempts(
    pending: list[tuple[int, _ReviewAttempt]],
    records: list[dict[str, Any] | None],
    *,
    stage_deadline: float,
    attempt_failed: threading.Event,
) -> None:
    """Join attempts left pending at failure or stage deadline."""
    for index, attempt in pending:
        wait = max(stage_deadline - time.monotonic(), REVIEW_JOIN_FLOOR_SECONDS)
        attempt.join(wait, attempt_failed)
        records[index] = attempt.record_or_abandon()


def _collect_review_records(
    review_attempts: list[_ReviewAttempt],
    *,
    stage_deadline: float,
    attempt_failed: threading.Event,
    wake: threading.Event,
) -> list[dict[str, Any] | None]:
    """Collect reviewer records in completion order until settled."""
    # Collect records in completion order rather than submission
    # order, so a round can settle as soon as the answers that
    # already decide the outcome have arrived. ``wake`` is set by
    # every attempt as it ends, so the round reacts without polling
    # the whole interval.
    records: list[dict[str, Any] | None] = [None] * len(review_attempts)
    pending = list(enumerate(review_attempts))
    decisions: list[str] = []
    while pending:
        _record_finished_attempts(pending, records, decisions)
        if attempt_failed.is_set():
            break
        if decisions and _ensemble_outcome_is_settled(decisions, len(review_attempts)):
            _record_settled_pending(pending, records)
            break
        if not pending:
            break
        now = time.monotonic()
        if now >= stage_deadline:
            break
        wake.clear()
        wake.wait(min(_JOIN_POLL_SECONDS, stage_deadline - now))
    if pending:
        # Either a reviewer raised (the round cannot pass, and the
        # exception is re-raised by the caller) or the stage deadline
        # has passed. Each remaining attempt gets at most the join
        # floor past the deadline -- the old per-attempt join
        # behaviour -- and an unfinished one is reported as a dispatch
        # timeout.
        _join_pending_attempts(
            pending,
            records,
            stage_deadline=stage_deadline,
            attempt_failed=attempt_failed,
        )
    return records


class _ReviewAttempt:
    """One reviewer's dispatch, run on a daemon thread.

    Holds the record the reviewer produced, the exception it raised, or
    nothing at all when it never came back. The last of those is the
    case this class exists for: a thread that is still alive when the
    stage's budget is spent is abandoned and reported as a dispatch
    failure, and the thread is left to finish or die on its own -- it is
    a daemon, so it cannot hold the process open.
    """

    def __init__(self, agent: str) -> None:
        self.agent = agent
        self.thread: threading.Thread | None = None
        self.record: dict[str, Any] | None = None
        self.error: BaseException | None = None
        self.waited: float = 0.0
        self.dispatched_at: float | None = None
        self.finished = threading.Event()
        self.wake: threading.Event = threading.Event()

    def start(
        self,
        review_one: Callable[[str], dict[str, Any]],
        failed: threading.Event,
    ) -> None:
        """Run ``review_one(agent)`` on a daemon thread.

        ``failed`` is shared by every attempt and is set the moment this
        one ends in an exception, so the round can notice a raising
        reviewer without first joining a hung one ahead of it.
        """
        self.dispatched_at = time.monotonic()
        self.thread = threading.Thread(
            target=self._run,
            args=(review_one, failed),
            name=f"merge-review-{self.agent}",
            daemon=True,
        )
        self.thread.start()

    def _run(
        self,
        review_one: Callable[[str], dict[str, Any]],
        failed: threading.Event,
    ) -> None:
        try:
            self.record = review_one(self.agent)
        except BaseException as exc:  # noqa: BLE001, RUF100  # background_task: reviewer runs on a daemon thread; the error is captured and re-raised on the caller thread
            self.error = exc
            failed.set()
        finally:
            self.finished.set()
            self.wake.set()

    def join(self, timeout: float, failed: threading.Event) -> None:
        """Wait up to ``timeout`` seconds for the reviewer to answer.

        The wait also ends the moment ANY attempt has failed: the round
        cannot pass once one has, so waiting out the rest of the budget
        for a hung sibling ahead of it tells the operator nothing they
        can act on.
        """
        if self.thread is None:
            return
        started = time.monotonic()
        limit = started + max(0.0, timeout)
        while not self.finished.is_set():
            if failed.is_set():
                break
            remaining = limit - time.monotonic()
            if remaining <= 0:
                break
            # Polled rather than waited on two events at once: the
            # stdlib has no multi-event wait, and a short step keeps the
            # round's reaction to a sibling's failure prompt without
            # spinning.
            self.finished.wait(min(_JOIN_POLL_SECONDS, remaining))
        self.waited = time.monotonic() - started

    def elapsed(self) -> float:
        """Seconds since this reviewer was dispatched.

        The join window is NOT the elapsed time: with two hung reviewers
        the second is joined only for the floor, so reporting the window
        would tell the operator a two-hour reviewer waited one second.
        """
        if self.dispatched_at is None:
            return self.waited
        return time.monotonic() - self.dispatched_at

    def record_or_abandon(self) -> dict[str, Any]:
        """The reviewer's record, or the record that says it never came back."""
        if self.record is not None:
            return self.record
        if self.error is not None:
            # The caller re-raises it; the placeholder keeps the list
            # shape honest if it does not.
            return _abandoned_record(self.agent, self.elapsed())
        if self.thread is not None and not self.thread.is_alive():
            # The thread ended without a record and without an
            # exception. Nothing produced a verdict, so it is reported
            # as the dispatch failure it is rather than as silence.
            return _abandoned_record(self.agent, self.elapsed())
        print(
            f"[merge_to_main] reviewer {self.agent!r} did not answer within the "
            f"ensemble review's budget ({self.elapsed():.1f}s since it was "
            "dispatched); it is still running and is reported as a dispatch "
            "failure",
            file=sys.stderr,
        )
        return _abandoned_record(self.agent, self.elapsed())


# req: REQ-REVECON-004
def _abandoned_record(agent: str, elapsed: float) -> dict[str, Any]:
    """The record for a reviewer the round stopped waiting for.

    ``elapsed`` is the time since the reviewer was DISPATCHED, not the
    window the round spent joining it: with two hung reviewers the
    second is joined only for the join floor, and reporting that window
    would tell the operator a two-hour reviewer waited one second.

    The decision is :data:`DECISION_TIMEOUT`, which no quorum can be
    reached over: the reviewer was asked and never answered, so what it
    would have said is unknown rather than absent. The note carries
    :data:`DISPATCH_FAILED_PREFIX` because this is a dispatch failure --
    it says nothing about the code, and the convergence plan's retry
    path retries it.

    Every cost field is ``None``: no reply became this verdict, so there
    is no dispatch whose measurement it could carry. The dispatch may
    well have spent money; the record does not attribute it, and
    :class:`~mahavishnu.core.merge_review_dispatcher.ReviewCost` says so
    in the place the record's semantics are defined.
    """
    return {
        "agent": agent,
        "decision": DECISION_TIMEOUT,
        "note": sanitize_note(
            f"{DISPATCH_FAILED_PREFIX}the dispatch for {agent!r} did not answer "
            f"within the ensemble review's budget ({elapsed:.1f}s since it was "
            "dispatched); it is still running and was abandoned, so this round "
            "carries only the reviewers that did answer"
        ),
        "elapsed_s": f"{elapsed:.1f}",
        "usage": None,
        "total_cost_usd": None,
        "duration_ms": None,
        "num_turns": None,
    }


def _not_awaited_record(agent: str, elapsed: float) -> dict[str, Any]:
    """The record for a reviewer the round stopped awaiting.

    The ensemble's outcome was already settled by the reviewers that
    answered, so this reviewer's answer could not change it. The record
    deliberately carries no :data:`DISPATCH_FAILED_PREFIX`: nothing
    failed, and a retry path that treated it as a dispatch failure would
    rerun a review that already has its answer. It is ignored as a vote
    by :func:`aggregate_verdicts` -- neither a veto, nor a pass, nor an
    error.

    Every cost field is ``None``, and that is NOT a claim that the
    dispatch cost nothing: it was still in flight when the round
    settled, so it had spent something and reported no measurement. The
    round's stop signal cancels it (the default dispatcher hands that
    signal to the dispatch), and :func:`_format_review_costs` names it
    as in flight and unmeasured rather than leaving it out.
    """
    return {
        "agent": agent,
        "decision": DECISION_NOT_AWAITED,
        "note": sanitize_note(
            f"the ensemble review settled on the reviewers that answered, "
            f"so {agent!r} was not awaited ({elapsed:.1f}s since it was issued); "
            "its dispatch was still in flight and was told to cancel"
        ),
        "elapsed_s": f"{elapsed:.1f}",
        "usage": None,
        "total_cost_usd": None,
        "duration_ms": None,
        "num_turns": None,
    }


def _reply_text(response: Any) -> str:
    """The reviewer's text, whatever shape the dispatcher returned.

    The production dispatcher returns a record carrying ``text`` and
    ``cost``; a dispatcher that is not this repo's returns a plain
    ``str``. Both are read here, so the verdict path takes text and
    only text -- which is what keeps a measurement from being dropped
    by a string operation somewhere in the chain.
    """
    text = getattr(response, "text", None)
    return text if isinstance(text, str) else str(response)


def _reply_verdict(response: Any) -> dict[str, str]:
    """The reviewer's verdict from a dispatcher's reply.

    The dispatcher attaches the typed verdict it extracted from the
    reviewer's ``submit_verdict`` tool call (``.verdict``), and a
    ``.verdict_error`` when that call was malformed. A reply that carries
    neither -- a plain ``str`` from a custom dispatcher, or a capture with
    no tool call -- falls back to parsing the reply text.

    When a reply carries BOTH a structured verdict and a ``<verdict>``
    block, the two must agree: a text ``block`` must not be discarded for
    a tool call that says ``pass`` (or the reverse). A disagreement, or a
    text block the parser cannot read, is refused as malformed -- the
    same fail-loud rule the text parser applies to two disagreeing
    blocks, because two passes open the ensemble gate.
    """
    structured = getattr(response, "verdict", None)
    error = getattr(response, "verdict_error", None)
    if structured is not None:
        verdict = parse_verdict(structured)
    elif isinstance(error, str) and error:
        return {"decision": DECISION_UNREADABLE, "note": sanitize_note(error)}
    else:
        return parse_verdict(_reply_text(response))
    if verdict["decision"] == DECISION_UNREADABLE:
        return verdict
    text = _reply_text(response)
    if not VERDICT_RE.search(text):
        return verdict
    text_verdict = parse_verdict(text)
    if text_verdict["decision"] != verdict["decision"]:
        return {
            "decision": DECISION_UNREADABLE,
            "note": sanitize_note(
                "malformed: the verdict tool call and the <verdict> block "
                f"disagree (tool: {verdict['decision']!r}, "
                f"text: {text_verdict['decision']!r})"
            ),
        }
    return verdict


def _reply_cost(response: Any) -> Any:
    """What the dispatch measured, or ``None`` when it measured nothing.

    A plain ``str`` reply carries no measurement, and neither does a
    reply record whose capture had no result event; both read as
    ``None`` rather than as ``0``.
    """
    return getattr(response, "cost", None)


#: The cost fields a reviewer's record carries, under the stream's own
#: names.
_REVIEW_COST_FIELDS: tuple[str, ...] = (
    "usage",
    "total_cost_usd",
    "duration_ms",
    "num_turns",
)


def _cost_field_is_measured(entry: dict[str, Any], field: str) -> bool:
    """Whether a reviewer's record measured this cost field.

    An absent field is unmeasured. So is an **empty** mapping: a
    ``usage`` of ``{}`` says the event carried no usage at all, and
    printing it as ``usage={}`` reads as a measurement of zero tokens
    -- which is what a later sum over it would compute. A measurement
    that was not taken is reported as absent, never as ``0``.
    """
    value = entry.get(field)
    if value is None:
        return False
    if isinstance(value, Mapping):
        return bool(value)
    return True


def _format_review_costs(verdicts: list[dict[str, Any]]) -> str | None:
    """What each reviewer's dispatch cost, one line each, or ``None``.

    The record carries the measurement whether or not anyone reads it;
    this is the operator's side of the same record, printed beside the
    verdicts. A field that was not measured is written as ``-`` and
    never as ``0``: a dispatch that cost nothing and a dispatch that
    measured nothing are different facts, and only one of them is an
    efficiency claim.

    A reviewer the round stopped awaiting (:data:`DECISION_NOT_AWAITED`)
    is listed too, as in flight and unmeasured: its dispatch was running
    when the round settled, so it spent something this line cannot
    measure, and leaving it out would read as a smaller bill.

    Returns ``None`` when no reviewer measured anything and none was left
    in flight, so a worker that is not Claude Code adds no line at all
    rather than a table of dashes.
    """
    measured = [
        entry
        for entry in verdicts
        if any(_cost_field_is_measured(entry, field) for field in _REVIEW_COST_FIELDS)
        or entry.get("decision") == DECISION_NOT_AWAITED
    ]
    if not measured:
        return None
    lines = ["[merge_to_main] stage 2 review cost:"]
    for entry in measured:
        if entry.get("decision") == DECISION_NOT_AWAITED:
            lines.append(
                f"  {entry.get('agent', 'a reviewer')}: in flight when the round "
                "settled; cancelled, spend unmeasured and not included"
            )
            continue
        fields = []
        for field in ("duration_ms", "num_turns", "total_cost_usd", "usage"):
            value = entry.get(field)
            if not _cost_field_is_measured(entry, field):
                fields.append(f"{field}=-")
            elif field == "usage":
                fields.append(f"usage={json.dumps(value, sort_keys=True)}")
            else:
                fields.append(f"{field}={value}")
        lines.append(f"  {entry.get('agent', 'a reviewer')}: " + " ".join(fields))
    return "\n".join(lines)


def _format_verdicts(verdicts: list[dict[str, Any]]) -> str:
    """The reviewer verdicts, one line each, for the operator's stderr.

    Spec §4.4 asks for a stderr message naming the reviewer that
    failed. Without it a blocked merge says only "review failure": the
    operator has to guess which reviewer was unhappy and why -- and a
    reviewer that timed out looks exactly like one that had no opinion.
    """
    lines = ["[merge_to_main] stage 2 ensemble review:"]
    for verdict in verdicts:
        elapsed = verdict.get("elapsed_s")
        suffix = f" ({elapsed}s)" if elapsed else ""
        lines.append(
            f"  {verdict['agent']}: {verdict['decision']} - {verdict['note']}{suffix}"
        )
    return "\n".join(lines)


def aggregate_verdicts(verdicts: list[dict[str, Any]], *, focused: bool = False) -> str:
    """Apply the spec §4.4 verdict rule order (priority high to low).

    Returns one of: "proceed", "iterate", "block", "error",
    "unreadable", "unsafe", "timeout".

    ``focused`` is Phase 3's focused re-review: the round dispatched
    only the reviewers whose findings were open. Its aggregate rule
    scales with the reviewers actually dispatched -- any ``block`` still
    blocks, all dispatched reviewers passing proceeds, anything else
    iterates -- because the full ensemble's ``pass_count >= 2`` quorum
    can never be reached by a one-reviewer focused round. The full
    ensemble keeps its own two-of-three threshold.
    """
    decisions = [v["decision"] for v in verdicts]
    # Rule 1: any block → block (highest priority)
    if "block" in decisions:
        return "block"
    # Rule 2: any unsafe → unsafe. A reviewer ran where it was not
    # allowed to run -- in the shared checkout -- and its verdict was
    # thrown away. Two passes cannot buy a merge on the strength of a
    # third review that was never allowed to happen. It is checked
    # before the unreadable rule because the operator has to hear about
    # the breach first.
    if DECISION_UNSAFE in decisions:
        return DECISION_UNSAFE
    # Rule 3: any unreadable → unreadable. A reviewer DID answer and
    # the pipeline cannot tell what it said, so the quorum cannot be
    # reached on the strength of the reviews that could be read. This
    # is where an unreadable reply differs from a dispatch failure:
    # nobody was asked, versus a reviewer whose answer is unknown.
    if DECISION_UNREADABLE in decisions:
        return DECISION_UNREADABLE
    # Rule 3b: any timeout → timeout. A reviewer that was dispatched and
    # never answered is not a missing voice the quorum can be reached
    # over: what it would have said is unknown, not absent, so two
    # passes cannot buy a merge on the strength of the reviewers that
    # did answer. It sits below the unreadable rule because both stop
    # the merge and an unreadable reply is the stronger claim -- that
    # reviewer DID answer and the pipeline could not read it.
    if DECISION_TIMEOUT in decisions:
        return DECISION_TIMEOUT
    if focused:
        # Focused rule: relative to the reviewers dispatched. The gate
        # is complete over its smaller scope -- every dispatched
        # reviewer must pass -- and a round whose reviewer was never
        # reached is still an error, not a quiet iterate.
        if decisions and all(decision == "pass" for decision in decisions):
            return "proceed"
        if DECISION_ERROR in decisions:
            return DECISION_ERROR
        return "iterate"
    # Rule 4: ≥2 pass → proceed. The quorum is two passes, and an
    # `error` is not a veto: it records that a reviewer was never
    # reached, which is the absence of a third voice rather than a
    # claim about the change. A quorum reached with one reviewer
    # unreachable is still a quorum.
    pass_count = decisions.count("pass")
    if pass_count >= 2:
        return "proceed"
    # Rule 5: an error → error. WITHOUT a quorum, the ensemble did not
    # complete, so the merge does not proceed -- but the reason is that
    # a reviewer was never reached, not that the change was rejected.
    # The two are different claims about the code, and the pipeline's
    # exit code tells them apart.
    if DECISION_ERROR in decisions:
        return DECISION_ERROR
    # Rule 6: otherwise → iterate
    return "iterate"


def run_crackerjack_gate(worktree_root: Path) -> tuple[int, str]:
    """Run ``crackerjack run -v`` in ``worktree_root`` (REQ-013).

    Per spec REQ-013, the merge-gate invocation is ``crackerjack run -v``
    (NEVER ``-p``; the publish stage must never fire on the merge path).
    Any non-zero returncode blocks the merge — the call site maps that to
    ``EXIT_CRACKERJACK_FAILURE = 2``.

    Returns ``(returncode, output)``: the gate's **stdout followed by its
    stderr**. Both streams are returned because crackerjack writes its
    failure detail to stdout — a caller that kept only stderr got an exit
    code and no diagnostic at all, which is how a gate failure became an
    unexplained ``2``. The split form (shell=False) is used so the
    constant's content cannot trigger shell injection if it is ever
    extended.
    """
    full_cmd = CRACKERJACK_INVOCATION.strip().split()
    result = subprocess.run(
        full_cmd,
        cwd=worktree_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return (result.returncode, f"{result.stdout}{result.stderr}")


def _compare_generator_file(
    trusted_root: Path,
    candidate_root: Path,
    relative: Path,
) -> str | None:
    """Compare one generator input file between the two trees.

    Returns the divergence description, or ``None`` when both trees hold
    the same bytes.
    """
    trusted_file = trusted_root / relative
    candidate_file = candidate_root / relative
    if not candidate_file.is_file():
        return f"{relative.as_posix()} (removed)"
    if not trusted_file.is_file():
        return f"{relative.as_posix()} (added)"
    if trusted_file.read_bytes() != candidate_file.read_bytes():
        return relative.as_posix()
    return None


def _generator_input_python_files(root: Path, relative_dir: Path) -> dict[str, Path]:
    """Map repository-relative paths to the ``*.py`` files under ``relative_dir``."""
    directory = root / relative_dir
    if not directory.is_dir():
        return {}
    return {
        path.relative_to(root).as_posix(): path
        for path in sorted(directory.rglob("*.py"))
        if "__pycache__" not in path.parts
    }


def _compare_generator_dir(
    trusted_root: Path,
    candidate_root: Path,
    relative_dir: Path,
) -> list[str]:
    """Compare one generator input directory between the two trees."""
    divergent: list[str] = []
    trusted_files = _generator_input_python_files(trusted_root, relative_dir)
    candidate_files = _generator_input_python_files(candidate_root, relative_dir)
    for name in sorted(set(trusted_files) | set(candidate_files)):
        trusted_file = trusted_files.get(name)
        candidate_file = candidate_files.get(name)
        if trusted_file is None:
            divergent.append(f"{name} (added)")
        elif candidate_file is None:
            divergent.append(f"{name} (removed)")
        elif trusted_file.read_bytes() != candidate_file.read_bytes():
            divergent.append(name)
    return divergent


def _generator_divergence(trusted_root: Path, candidate_root: Path) -> list[str]:
    """The generator inputs the candidate changed, relative to the trusted tree.

    Returns a list of repository-relative paths. An empty list means the
    candidate changed nothing the generator's output depends on, so the
    trusted generator answers the same question about the candidate's
    corpus that the candidate's own generator would.

    The comparison is byte-wise over the files the generator reads, not
    over the diff of the branch: the question is not "did the branch
    touch these files" but "would the two generators render the same
    document".
    """
    divergent: list[str] = []

    try:
        for relative in GENERATOR_INPUT_FILES:
            changed = _compare_generator_file(trusted_root, candidate_root, relative)
            if changed is not None:
                divergent.append(changed)
        for relative_dir in GENERATOR_INPUT_DIRS:
            divergent.extend(
                _compare_generator_dir(trusted_root, candidate_root, relative_dir)
            )
    except OSError as error:
        # The comparison itself could not be completed, so the check
        # cannot know whether the two generators agree. That is a
        # divergence for the purpose of the gate.
        divergent.append(f"the generator inputs could not be compared ({error!r})")

    return divergent


def _tracks_execution_index(root: Path, ref: str) -> bool | None:
    """Whether ``ref`` in ``root`` tracks the index.

    Returns ``True`` when it does, ``False`` when it does not, and ``None``
    when that **cannot be established** -- a root that is not a readable
    git repository, a wedged git, or a git that is not installed all
    answer ``None``, not ``False``. The two are not the same answer:
    "this repository tracks no index" means there is nothing to judge,
    while "I could not read the repository" means the check cannot run,
    and a check that cannot run is not a check that passed.

    ``git ls-tree --name-only`` is what makes the three answers
    distinguishable, and the choice is deliberate. ``git cat-file -e
    <ref>:<path>`` exits **128** for a path that is simply absent -- the
    same code it exits with for a missing directory or a path that is not
    a repository -- so it cannot tell "no index" from "unreadable root",
    and collapsing the two would turn a fail-closed check into a
    fail-open one. ``ls-tree`` exits ``0`` for both a present and an
    absent path, printing the path only when it is present, and reserves
    a non-zero exit for a root that cannot be read at all.

    It reads the object database and writes nothing, so this stays
    read-only like the rest of the check.

    The pathspec carries the ``:(top)`` magic prefix, which makes it
    relative to the **top of the repository** rather than to the
    current directory inside it. A plain path is interpreted relative
    to the cwd, so a root that is a subdirectory of its repository
    would look for the document *inside that subdirectory*, find
    nothing, and exit 0 -- a silent "tracks nothing" where the answer
    should have been "tracks it".

    ``--full-name`` is a separate thing: it makes the *output*
    root-relative, where a plain path would print it relative to the
    cwd. It does not change how the pathspec is matched.
    """
    try:
        result = subprocess.run(  # nosec B603 — argv-list, no shell
            [
                "git",
                "-C",
                str(root),
                "ls-tree",
                "--name-only",
                "--full-name",
                ref,
                "--",
                f":(top){EXECUTION_INDEX_DOCUMENT.as_posix()}",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=EXECUTION_INDEX_PROBE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return None
    except OSError:
        # git is not installed, or the root cannot be reached at all.
        return None
    if result.returncode != 0:
        return None
    return bool(result.stdout.strip())


def _target_ref(base: str) -> str | None:
    """The ref of ``base`` inside the repository being merged into.

    ``base`` is the branch the squash lands on, resolved by
    :func:`_resolve_base` and :func:`_resolve_local_branch`. A local
    branch name names ``refs/heads/<name>``; a remote-tracking ref
    names ``refs/remotes/<name>``, which is what it resolves to when
    the repository carries the branch only as ``origin/<name>``.

    The ref is spelled out in full rather than handed to ``ls-tree``
    as a bare name because a bare name is ambiguous: ``main`` could
    mean the local branch or, once a remote is involved, the
    remote-tracking one. The anti-skip property of the probe depends
    on naming the ref exactly, so the spelling is not left to git's
    disambiguation rules.

    Only ``origin/`` is recognised as a remote-tracking prefix, which
    is the convention :func:`_resolve_local_branch` already uses: the
    pipeline resolves a base to a local branch name, and the only
    remote-tracking ref it produces is ``origin/<name>``. An override
    naming some other remote is not a value the pipeline produces, so
    a spelling that would name it is refused rather than read as a
    local branch name -- which is what stage 4 would do with it too,
    and which leaves HEAD detached.

    A base already spelled as a full ref is taken as it is when it
    names a branch the merge can land on -- ``refs/heads/<name>`` or
    ``refs/remotes/origin/<name>``. Prefixing ``refs/heads/`` onto
    ``refs/heads/main`` would name a ref that cannot exist, and the
    probe would answer "cannot tell" -- a failure with a misleading
    reason for a ref that is perfectly readable.

    A full ref that does **not** name such a branch -- a tag, or
    another remote's tracking ref -- is answered ``None`` instead.
    The reason is that stage 4 checks the base out **by name**, and
    ``git checkout`` on a full ref that is not a local branch leaves
    HEAD detached: the squash would land on a floating ref that
    ``git gc`` reclaims, ``main`` would never move, stage 5 would push
    a ``main`` without the work, and the pipeline would report success.
    The probe and the landing have to agree about what the base names,
    so a spelling the landing cannot use is one the probe refuses to
    answer.

    In the pipeline the ``refs/heads/`` and ``refs/remotes/origin/``
    cases are a defence rather than a live path:
    :func:`_resolve_local_branch` normalises both to a branch name
    first.
    """
    if base.startswith("refs/heads/"):
        return base
    if base.startswith("refs/remotes/origin/"):
        return base
    if base.startswith("refs/"):
        # A tag, or a remote-tracking ref of a remote other than
        # origin: neither names a branch the landing can use.
        return None
    if base.startswith("origin/"):
        return f"refs/remotes/{base}"
    return f"refs/heads/{base}"


def _repository_tracks_execution_index(root: Path, base: str) -> bool | None:
    """Whether ``root``'s repository tracks the index on the merge target.

    Applicability is a question about **the repository being merged
    into**, so it is asked of the candidate's own repository -- not of the
    trusted root, which may be a different repository entirely. The
    trusted root is the checkout holding ``main`` (the mahavishnu
    checkout, when the pipeline runs inside mahavishnu), and its
    ``main`` does track the index. Asking applicability there answers
    "tracks it" for every repository, so the skip would never fire and a
    repository that tracks nothing still could not merge.

    The ref is the **merge target**, not the working ``HEAD``. A
    checkout is not guaranteed to be sitting on the target branch: it
    can be on another branch, or on a target that predates the index
    entirely, and both are documented states of this pipeline. Reading
    ``HEAD`` there answers "no index", the check skips, and a stale
    candidate index is published unjudged with output identical to a
    real pass.

    The target is also not necessarily ``main``. The base is operator
    overridable (``--from``, and the merge MCP tool's ``base``
    parameter), and a merge into a trunk named something else is judged
    against that trunk -- asking about ``main`` there answers about a
    branch the merge never touches.

    A candidate branch cannot move the target ref -- it is a different
    ref, and the ephemeral branch never becomes the target -- so
    asking here is not asking the contestant.
    """
    ref = _target_ref(base)
    if ref is None:
        # The base does not name a branch the landing can use, so the
        # probe has no ref to read. "Cannot tell" is the honest answer
        # here, and it is the answer that stops the merge: the landing
        # would check out a full ref and detach HEAD.
        return None
    return _tracks_execution_index(root, ref)


def _candidate_tracks_execution_index(worktree_root: Path) -> bool | None:
    """Whether the candidate branch tracks the index.

    Asked so that a branch *introducing* the first index into a
    repository that has none does not skip: applicability is only
    "nothing to judge" when neither side tracks the document. A
    candidate that adds one reaches the trusted-generator requirement
    instead, which is the right answer -- introducing an index means
    vendoring the generator that renders it.
    """
    return _tracks_execution_index(worktree_root, "HEAD")


def _execution_index_tracking_outcome(
    worktree_root: Path,
    base: str,
    target_ref: str | None,
) -> tuple[bool, str | None]:
    """Decide whether the tracking probe settles the execution-index check.

    Returns ``(settled, reason)``. When ``settled`` is true, ``reason`` is
    the value :func:`check_execution_index_current` returns: a failure
    message, or ``None`` after announcing that neither side tracks the
    index. When false, the merge target tracks the index and the trusted
    generator still has to run.
    """
    tracked = _repository_tracks_execution_index(worktree_root, base)
    if tracked is None:
        # Could not tell, which is a failure and not a skip. The usual
        # causes are a root that is not a git repository, a wedged or
        # absent git, and a repository with no such ref -- a different
        # default branch, or the target carried only as origin/<name>.
        # None of those is "known to track nothing", and answering
        # "nothing to judge" there would let an unreadable or misnamed
        # merge target pass silently.
        if target_ref is None:
            return True, (
                f"execution index: the merge base {base!r} does not name a "
                "branch the merge can land on -- a tag, or a remote-tracking "
                "ref of a remote other than origin -- so the check cannot "
                "run"
            )
        return True, (
            "execution index: whether "
            f"{worktree_root} tracks {EXECUTION_INDEX_DOCUMENT.as_posix()} "
            f"on {target_ref} could not be established -- the ref may be "
            "missing (a different default branch, or the target carried "
            "only as origin/<name>), or the repository could not be read. "
            "Either way the merge target is unknown, so the check cannot run"
        )
    if tracked:
        return False, None
    candidate_tracked = _candidate_tracks_execution_index(worktree_root)
    if candidate_tracked is None:
        return True, (
            f"execution index: {target_ref} in "
            f"{worktree_root} does not track "
            f"{EXECUTION_INDEX_DOCUMENT.as_posix()}, and whether the "
            "candidate tracks it could not be established either, so "
            "the check cannot run"
        )
    if candidate_tracked:
        return False, None
    # Nothing to judge: neither the merge target nor the candidate
    # tracks an execution index, so there is no document whose
    # drift this check could detect. This is the same "nothing to
    # judge" answer the not-a-checkout case gives, not a "could
    # not tell".
    #
    # The anti-skip property comes from the **ref**, not from the
    # trusted root: applicability is asked of the merge target's
    # ref in the candidate's own repository, and an ephemeral
    # branch cannot move that ref, so a branch cannot make this
    # check skip by deleting its own tracked index. Keying on the
    # trusted root instead would be the original cross-repo bug --
    # mahavishnu's main tracks the index, so no repository that
    # tracks nothing would ever skip.
    #
    # The skip says so on stderr. Returning ``None`` for both
    # "equal" and "not applicable" would otherwise leave an
    # operator debugging a stale index unable to tell whether the
    # gate ran at all.
    print(
        f"[merge_to_main] execution index: neither {target_ref} "
        f"nor the candidate in {worktree_root} tracks "
        f"{EXECUTION_INDEX_DOCUMENT.as_posix()} -- nothing to "
        "judge, skipping",
        file=sys.stderr,
    )
    return True, None


def _run_execution_index_check(
    worktree_root: Path,
    trusted_root: Path,
    trusted_script: Path,
) -> str | None:
    """Run the trusted generator's read-only check and translate its result."""
    # The trusted generator, the trusted working directory, and the
    # candidate tree as data. ``-I`` drops the script's directory and
    # PYTHONPATH from ``sys.path``; the generator puts its own trusted
    # root back at the front, so the trusted ``mahavishnu`` package is
    # what gets imported.
    cmd = [
        sys.executable,
        "-I",
        str(trusted_script),
        "--check",
        "--repo-root",
        str(worktree_root),
        "--out",
        str(worktree_root / EXECUTION_INDEX_DOCUMENT),
    ]
    try:
        result = subprocess.run(
            cmd,
            cwd=trusted_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=EXECUTION_INDEX_CHECK_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return (
            "execution index: the check timed out after "
            f"{EXECUTION_INDEX_CHECK_TIMEOUT}s -- the check cannot run"
        )
    except OSError as error:
        return (
            "execution index: the check could not be started "
            f"({error!r}) -- the check cannot run"
        )

    if result.returncode == 0:
        return None

    detail = (result.stderr or result.stdout).strip()
    if result.returncode == EXECUTION_INDEX_CHECK_UNJUDGEABLE:
        # The generator refused to judge: the corpus is incomplete or
        # unreadable (a tracked plan deleted without staging the
        # deletion, an unreadable candidate, git failing). Regenerating
        # would abort for the same reason, so "stale, regenerate it" is
        # the wrong remediation; the generator's message names the path.
        reason = (
            f"execution index: {EXECUTION_INDEX_DOCUMENT.as_posix()} cannot "
            "be judged -- the corpus is incomplete or unreadable, so the "
            "merge is stopped rather than compared against a smaller corpus"
        )
        return f"{reason}\n{detail}" if detail else reason
    reason = (
        f"execution index: {EXECUTION_INDEX_DOCUMENT.as_posix()} is stale. "
        "Regenerate it with: python scripts/regenerate_execution_index.py"
    )
    if detail:
        reason = f"{reason}\n{detail}"
    return reason


def check_execution_index_current(worktree_root: Path, base: str) -> str | None:
    """Check that the tracked execution index matches the corpus.

    ``docs/plans/EXECUTION_INDEX.md`` is a tracked document that
    describes the plan corpus. It is advisory, so nothing breaks when it
    drifts -- which is exactly why it needs a gate: a stale advisory
    index is worse than none, because a reader trusts it.

    ``base`` is the branch the squash lands on -- the merge target. It
    decides which ref the applicability probe reads, so the check
    judges the trunk this merge is actually going into rather than a
    trunk named ``main`` that the merge may never touch.

    **The generator that runs is the trusted one.** The merge pipeline
    takes an agent-authored branch and merges it, so the candidate tree
    is untrusted code. Running the candidate's own
    ``scripts/regenerate_execution_index.py`` during the gate would give
    that branch the operator's full privileges -- secrets, credentials,
    network, write access -- at exactly the moment the pipeline is
    deciding whether to trust it. It would also make the check
    self-defeating: a referee that the contestant can rewrite is not a
    referee.

    So the trusted generator (the copy in the checkout running the
    pipeline) is run with the candidate tree handed to it as **data**:
    ``--repo-root`` selects the corpus to walk, ``--out`` selects the
    tracked file to compare against. The candidate's tree is only ever
    read -- the corpus walker parses frontmatter with ``yaml.safe_load``
    and shells out to ``git`` with a fixed argv -- and never executed.

    The candidate's own copy of the generator is compared byte-wise
    against the trusted one. If they differ, the trusted generator would
    render the candidate's corpus under *different* rules than the
    candidate used to render its tracked file, so the comparison would
    be between two different questions and a difference would be called
    "staleness" when it is not. That case fails the merge with a loud,
    actionable message rather than skipping the check: a branch that
    changes the rules for the tracked index has to land those rules
    first, and a check that quietly stops checking is the gap this whole
    arrangement exists to close.

    The check is read-only. ``--check`` never writes, so the merge path
    cannot mutate the tree it is judging.

    Ordering matters, and this function is called *before* the
    crackerjack gate for that reason: crackerjack's mdformat hook
    reaches frontmatter'd files and rewrites generated indexes, so
    running this check afterwards would judge the gate's own output
    rather than the committed bytes. The bytes that are about to be
    published are the ones that must match the corpus.

    Returns ``None`` when the index is current, or a one-line reason
    naming the remediation when it is not. The reason is a string
    rather than a return code because the caller prints it verbatim and
    the operator needs the remediation, not just a number.

    **Applicability is decided by the repository, not by the branch.**
    A repository that tracks no execution index has no document whose
    drift this check could detect, so there is nothing to judge and the
    check returns ``None``. That is a definite answer about the
    repository, not a "could not tell" about the candidate: it is asked
    of the candidate's own repository on the merge target's ref -- a ref
    the ephemeral branch cannot move -- so a branch cannot make the
    check skip by deleting its own tracked index. It is deliberately
    *not* asked of the trusted root, which may be a different repository
    entirely. Five of the six core repos (akosha, crackerjack,
    session-buddy, oneiric, mcp-common) carry plan corpora but no tracked
    index, so before this rule they could not be merged through the
    pipeline at all: the check failed on a missing trusted generator that
    no such repository is expected to have.

    **Neither side tracking it is what makes the skip reachable.** The
    skip needs the merge target to track no index *and* the candidate
    to track none either, and the candidate is consulted for exactly
    that: a branch that introduces the first execution index into a
    repository that has none is **judged**, not skipped, because
    introducing an index means vendoring the generator that renders it.
    So "the repository tracks no index" is not by itself a licence to
    skip -- it is a licence to skip once the candidate has been asked
    and has nothing either.

    **It never returns "could not tell" as anything but a failure.**
    A check that cannot run is not a check that passed: this returns
    ``None`` only by having compared the tracked document with a fresh
    rendering of the corpus and found them equal, or by having
    established that the repository tracks no such document.

    **Fail closed inside a checkout that tracks an index.** When the
    tree is a git checkout whose merge target tracks an execution
    index, a missing or divergent generator is a failure, not a skip: a
    gate that quietly passes when its check cannot run is not a gate.
    Outside a checkout there is no tracked index and no corpus, so
    there is nothing to check and the check is skipped. So is a
    checkout where **neither** the merge target nor the candidate
    tracks an index, because there is no document there whose drift
    could be detected. That skip says so on stderr, so it is never
    mistaken for a pass.
    ``.git`` is created by ``git worktree add`` and is not a tracked
    file, so a branch cannot delete it to slip past the gate.
    """
    if not (worktree_root / ".git").exists():
        # Not a checkout: no tracked index, no corpus, nothing to judge.
        return None

    target_ref = _target_ref(base)

    settled, reason = _execution_index_tracking_outcome(worktree_root, base, target_ref)
    if settled:
        return reason

    # A trusted generator is needed only now. A repository that tracks
    # no index has nothing to judge, so the question of who may judge
    # it does not arise -- asking it first made a repository with
    # nothing to judge fail closed on a generator it would never have
    # run. A repository that *does* track one reaches this line with
    # the self-referee guard still in force.
    trusted_root = _trusted_repo_root(worktree_root)
    if trusted_root is None:
        return (
            "execution index: no trusted generator could be established "
            f"for {worktree_root} -- the only checkout this pipeline "
            "knows is the tree under judgement, so the candidate would "
            "be refereeing its own index, and the check cannot run"
        )

    trusted_script = trusted_root / EXECUTION_INDEX_CHECK
    if not trusted_script.is_file():
        # Never fall back to the candidate's copy: that is the whole
        # point of the trust boundary.
        return (
            "execution index: the trusted generator "
            f"{EXECUTION_INDEX_CHECK.as_posix()} is missing from "
            f"{trusted_root} -- the check cannot run"
        )

    divergent = _generator_divergence(trusted_root, worktree_root)
    if divergent:
        listed = ", ".join(divergent[:8])
        more = "" if len(divergent) <= 8 else f" (and {len(divergent) - 8} more)"
        return (
            "execution index: this branch changes the generator "
            f"({listed}{more}), so the trusted generator cannot referee "
            "its index. Land the generator change on the target branch "
            "first, then rebase this branch onto it; the check then "
            "judges the index under the new rules."
        )

    return _run_execution_index_check(worktree_root, trusted_root, trusted_script)


def _find_main_checkout_path(worktree_root: Path) -> Path | None:
    """Locate the main checkout in the same git repo as ``worktree_root``.

    Uses ``git worktree list --porcelain`` to enumerate every worktree
    in the shared git repository. Returns the path of the worktree
    whose branch is ``refs/heads/main`` — i.e., where ``main`` is
    checked out as a real branch (not detached). Returns ``None`` if
    no worktree has ``main`` checked out (bare repo, detached main,
    or no main branch at all).

    The squash-merge commit must land in a real ``main`` checkout:
    a detached HEAD on ``origin/main`` would lose the commit on
    ``git gc`` (and the auto-cleanup prunes the worktree anyway).
    """
    list_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "worktree", "list", "--porcelain"],
        cwd=worktree_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if list_result.returncode != 0:
        return None

    # Porcelain format: blocks separated by blank lines. Each block
    # starts with ``worktree <path>`` and may include ``branch <ref>``
    # (or ``detached``). The block whose branch is refs/heads/main is
    # the main checkout.
    candidate: Path | None = None
    for line in list_result.stdout.splitlines():
        if line.startswith("worktree "):
            candidate = Path(line.split(" ", 1)[1])
        elif line.startswith("branch refs/heads/main") and candidate is not None:
            return candidate
    return None


def _trusted_repo_root(worktree_root: Path) -> Path | None:
    """The tree whose generator may judge ``worktree_root``.

    The generator must come from a tree the candidate cannot write. The
    main checkout is that tree: it holds ``main`` checked out, and the
    candidate branch lives in a worktree, so the candidate has no way
    to change the files the generator is read from.

    Resolving this from the *import* would not do, and the difference
    is the whole boundary. ``python -m mahavishnu.core.merge_to_main``
    puts the current directory first on ``sys.path``, and this repo's
    editable install is a plain path ``.pth``, so the current directory
    wins. A root derived from the imported module's location is then
    the candidate's own tree: the "trusted" generator becomes the
    candidate's script, and the divergence guard that exists to catch
    exactly that compares the tree with itself and reports nothing.

    Resolving from the tree under judgement holds on every path. When
    the tree under judgement *is* the main checkout, the main checkout
    is the answer, and the import-derived root agrees with it. When it
    is a worktree, the main checkout is the answer and the import-
    derived root is the worktree -- which is the case this fixes.

    Returns ``None`` when the trust cannot be established: no checkout
    holds ``main``, and the import-derived root is the tree under
    judgement, so the candidate would be refereeing itself.
    """
    main_checkout = _find_main_checkout_path(worktree_root)
    if main_checkout is not None:
        return main_checkout
    # No checkout holds ``main``. The import-derived root is the next
    # best answer -- but not when it IS the tree under judgement, which
    # is the worktree case this whole function exists to handle.
    if TRUSTED_REPO_ROOT.resolve() == worktree_root.resolve():
        return None
    return TRUSTED_REPO_ROOT


#: The squash body is passed as a single argv element, and macOS caps one
#: argument string well below ARG_MAX. A branch whose joined messages
#: exceed this commits with the subject alone rather than failing the
#: merge with E2BIG after the squash is already staged.
MAX_SQUASH_BODY_BYTES = 96 * 1024


def _squash_commit_body(worktree_root: Path, base: str, branch: str) -> str:
    """The squash commit's body: the branch's own commit messages.

    A squash collapses the branch into a single commit, and the ephemeral
    branch is pruned at cleanup, so the squash commit is the last place the
    reasoning can live. Copying the branch tip's message alone would
    attribute the whole merge to its last commit — for a four-commit branch
    that silently drops three quarters of the record. The faithful body is
    every **non-merge** message on ``base..branch``, oldest first, so a
    worktree's ``Merge branch 'main' into ...`` commit contributes nothing.

    The messages are the author's own text, already reviewed. Nothing here
    is summarised or generated: no gate reads the body, so a generated
    rationale would enter the permanent record unchecked.

    Returns ``""`` when the branch carries no non-merge commits, when the
    log cannot be read, and when the joined body would exceed
    ``MAX_SQUASH_BODY_BYTES`` — the caller then commits with the subject
    alone rather than failing a merge over provenance.

    Nothing here raises. The body is built *after* ``git merge --squash``
    has staged changes in the shared main checkout, so an exception
    escaping this function would abandon a staged squash for every
    session sharing that checkout. That covers more than an unreadable
    ``git``: the log is decoded with ``errors="replace"``, because git
    stores whatever bytes a message carries and a stray non-UTF-8 byte
    would otherwise raise ``UnicodeDecodeError`` — a ``ValueError``, not
    an ``OSError`` — after the squash is staged.
    """
    try:
        result = subprocess.run(  # nosec B603 — argv-list, no shell
            [
                "git",
                "log",
                "--format=%B%x00",
                "--no-merges",
                "--reverse",
                f"{base}..{branch}",
            ],
            cwd=worktree_root,
            capture_output=True,
            text=True,
            # git stores whatever bytes a message carries, so a stray
            # latin-1 byte in an old commit is not hypothetical. Strict
            # decoding would raise UnicodeDecodeError -- a ValueError,
            # not an OSError -- and escape with the squash already staged.
            errors="replace",
            check=False,
        )
    except (OSError, ValueError) as exc:
        print(
            f"[merge_to_main] squash body unavailable ({exc}); "
            "committing with the subject alone",
            file=sys.stderr,
        )
        return ""

    if result.returncode != 0:
        print(
            "[merge_to_main] squash body unavailable "
            f"({result.stderr.strip()}); committing with the subject alone",
            file=sys.stderr,
        )
        return ""

    messages = [message.strip() for message in result.stdout.split("\x00")]
    body = "\n\n".join(message for message in messages if message)
    if len(body.encode()) > MAX_SQUASH_BODY_BYTES:
        print(
            f"[merge_to_main] squash body is {len(body.encode())} bytes, over "
            f"the {MAX_SQUASH_BODY_BYTES}-byte limit; committing with the "
            "subject alone — the reasoning stays on the branch commits",
            file=sys.stderr,
        )
        return ""
    return body


class _HeadAttachment(NamedTuple):
    """Whether a checkout's HEAD is attached to a branch, and to which one.

    ``detached`` is True only when HEAD is *known* to be detached. It is
    False both when HEAD is attached and when the question could not be
    answered -- a wedged git, a timeout, a root that is not a
    repository. The two are different: "detached" is a fact about the
    checkout, while "cannot tell" means the check could not run, and a
    caller that reports a cause must not claim one it does not have.
    """

    branch: str | None
    detached: bool


#: HEAD is attached to no branch and no branch could be named.
_UNKNOWN_HEAD = _HeadAttachment(branch=None, detached=False)


def _head_attachment(root: Path) -> _HeadAttachment:
    """Whether ``root``'s HEAD is attached to a branch, and to which one.

    ``git symbolic-ref --quiet --short HEAD`` exits 0 and prints the
    short branch name when HEAD is a symbolic ref -- that is, when it
    is *attached* to a branch. It exits **1** with no output when HEAD
    is detached at a commit, and **128** with an error when the root is
    not a repository at all. Those are three different answers, and the
    middle one is the fact the squash must never meet: a detached HEAD
    means the commit would sit on a floating ref that ``git gc``
    reclaims, so the branch that was supposed to receive it would never
    move.

    A probe that cannot answer returns the "cannot tell" state, and
    every caller treats that as a refusal to proceed -- never as a
    reason to carry on.
    """
    try:
        result = subprocess.run(  # nosec B603 — argv-list, no shell
            ["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_PROBE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return _UNKNOWN_HEAD
    except OSError:
        return _UNKNOWN_HEAD
    if result.returncode == 0:
        name = result.stdout.strip()
        if name:
            return _HeadAttachment(branch=name, detached=False)
        return _UNKNOWN_HEAD
    if result.returncode == 1:
        # git says nothing under --quiet when HEAD is not a symbolic
        # ref, so exit 1 with no output means detached.
        return _HeadAttachment(branch=None, detached=True)
    return _UNKNOWN_HEAD


def _verify_squash_base_sha(
    worktree_root: Path,
    base: str,
) -> tuple[int, str] | None:
    """Re-verify the base SHA against the pre-rebase snapshot.

    Returns ``None`` when the base had not moved (or no snapshot was
    recorded); otherwise the failure tuple the squash step returns.
    """
    state = read_review_state(worktree_root) or {}
    pre_rebase_sha = state.get("pre_rebase_base_sha")
    if not pre_rebase_sha:
        return None
    sha_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "rev-parse", base],
        cwd=worktree_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if sha_result.returncode != 0:
        return (EXIT_REBASE_CONFLICT, sha_result.stderr)
    current_sha = sha_result.stdout.strip()
    if current_sha != pre_rebase_sha:
        return (
            EXIT_REBASE_CONFLICT,
            (
                f"base SHA moved during rebase: was {pre_rebase_sha}, "
                f"now {current_sha}; aborting squash and starting over"
            ),
        )
    return None


def _capture_main_checkout_stash(
    main_checkout: Path,
    branch: str,
    base: str,
) -> str | None:
    """Capture the main checkout's dirty tree state.

    Returns the unique stash message when an entry was created, or
    ``None`` when the checkout was clean or the stash could not be made.
    """
    # Step 2.6: capture the main checkout's dirty tree state.
    # The main_checkout is shared across sessions and accumulates
    # staged-but-uncommitted files from prior work. Step 4's
    # ``git merge --squash`` adds my files to that index, and Step 5's
    # bare ``git commit`` would then sweep everything in (the
    # ``feedback-squash-merge-pollutes-parent-index`` failure mode).
    # Stash first, restore after the commit lands.
    #
    # The stash stack is shared by every worktree and every session in
    # the repo, so the entry this pipeline creates has to be restored by
    # identity, not by position. ``stash_ref`` holds the unique message
    # that identifies the entry.
    status_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "status", "--porcelain"],
        cwd=main_checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    if not status_result.stdout.strip():
        return None
    stash_message = (
        f"merge-to-main auto-stash: {branch} -> {base} "
        f"({datetime.now(UTC).isoformat()})"
    )
    stash_result = subprocess.run(  # nosec B603 — argv-list, no shell
        [
            "git",
            "stash",
            "push",
            "--include-untracked",
            "-m",
            stash_message,
        ],
        cwd=main_checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    # ``git stash push`` exits 0 when it had nothing to save -- it
    # prints "No local changes to save" and creates no entry. A
    # dirty tree can still be unstaged away by the time the push
    # runs (another session committing under us), so the exit code
    # alone does not say an entry exists. Recording a stash that was
    # never created is what made the restore step pop whatever
    # happened to be on top of the shared stack.
    stash_created = "No local changes to save" not in stash_result.stdout
    if stash_result.returncode == 0 and stash_created:
        print(
            f"[merge_to_main] captured main_checkout dirty tree: {stash_message}",
            file=sys.stderr,
        )
        return stash_message
    if stash_result.returncode == 0:
        print(
            "[merge_to_main] main_checkout had no changes to stash "
            "after all; nothing captured",
            file=sys.stderr,
        )
        return None
    print(
        f"[merge_to_main] warning: git stash push failed in "
        f"main_checkout; proceeding without stash. stderr: "
        f"{stash_result.stderr!r}",
        file=sys.stderr,
    )
    return None


def _restore_original_head(
    main_checkout: Path,
    original_head: _HeadAttachment,
    base: str,
) -> None:
    """Put the shared checkout back on the branch it was on before the merge."""
    if original_head.branch is not None:
        restore_result = subprocess.run(  # nosec B603 — argv-list, no shell
            ["git", "checkout", original_head.branch],
            cwd=main_checkout,
            capture_output=True,
            text=True,
            check=False,
        )
        if restore_result.returncode != 0:
            print(
                f"[merge_to_main] warning: the main_checkout was left on "
                f"a detached HEAD because restoring "
                f"{original_head.branch!r} failed: "
                f"{restore_result.stderr.strip()!r}. Check it out by hand "
                "before the next merge.",
                file=sys.stderr,
            )
    elif original_head.detached:
        print(
            f"[merge_to_main] warning: the main_checkout was already on a "
            "detached HEAD before the merge, and checking out "
            f"{base!r} left it detached. It was left where it was.",
            file=sys.stderr,
        )
    else:
        # The checkout's state could not be established, so the
        # branch it was on is unknown and it cannot be restored.
        # That is worth saying: the checkout may still be detached.
        print(
            f"[merge_to_main] warning: the main_checkout's HEAD could not "
            f"be established before the merge, so checking out {base!r} "
            "could not be undone. Check that it is on a branch before the "
            "next merge.",
            file=sys.stderr,
        )


def _landed_base_failure_reason(
    base: str,
    landed_head: _HeadAttachment,
) -> str:
    """Explain why a checkout did not land on the merge base."""
    if landed_head.branch is not None:
        return (
            f"the merge base {base!r} left the checkout on "
            f"{landed_head.branch!r} instead of the base, so "
            "the squash would have landed on the wrong branch"
        )
    if landed_head.detached:
        return (
            f"the merge base {base!r} does not leave the checkout on a "
            "branch: checking it out detached HEAD, so the squash would "
            "have landed on a floating ref that the branch would never "
            "receive. Pass a branch that exists locally (for example "
            "'main'), or create it first with `git branch <name> "
            "<remote>/<name>` -- checking out a remote-tracking ref such "
            "as 'origin/main' detaches HEAD too"
        )
    return (
        f"the merge base {base!r} left the checkout on no branch, or "
        "whether it did could not be established, so the squash "
        "could not be landed safely. Pass a branch that exists "
        "locally (for example 'main')"
    )


def _checkout_base_in_main_checkout(
    main_checkout: Path,
    base: str,
    stash_ref: str | None,
) -> tuple[int, str] | None:
    """Check out ``base`` and verify HEAD landed on it.

    Returns the failure tuple when the checkout failed or landed
    somewhere else, restoring the stash and previous branch as needed;
    ``None`` when the checkout is attached to ``base``.
    """
    # Step 3: switch the main checkout onto the base branch.
    #
    # The base is checked out **by name**, so it has to name a branch.
    # ``git checkout`` on a full ref that is not a local branch -- a
    # tag, or another remote's tracking ref -- leaves HEAD detached,
    # and the squash would then land on a floating ref that ``git gc``
    # reclaims: ``main`` would never move, stage 5 would push a
    # ``main`` without the work, and the pipeline would report
    # success with the work lost.
    #
    # So the checkout is **verified**, not trusted. The probe's
    # refusal of such a spelling (see :func:`_target_ref`) covers the
    # judged path, but the skip path never asks the probe anything, so
    # the landing has to check its own result.
    original_head = _head_attachment(main_checkout)
    checkout_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "checkout", base],
        cwd=main_checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    if checkout_result.returncode != 0:
        if stash_ref is not None:
            _pop_stash_safely(main_checkout, stash_ref)
        return (EXIT_REBASE_CONFLICT, checkout_result.stderr)

    landed_head = _head_attachment(main_checkout)
    if landed_head.branch == base:
        return None
    # The checkout succeeded but did not leave the checkout on the
    # base: the base named something that is not a branch, or the
    # checkout landed on a different one. Put the shared checkout
    # back where it was, so the next session does not find a
    # detached HEAD in it, and refuse the merge rather than land on
    # a floating ref.
    _restore_original_head(main_checkout, original_head, base)
    if stash_ref is not None:
        _pop_stash_safely(main_checkout, stash_ref)
    return (
        EXIT_REBASE_CONFLICT,
        _landed_base_failure_reason(base, landed_head),
    )


def _commit_squash_merge(
    main_checkout: Path,
    worktree_root: Path,
    base: str,
    branch: str,
    stash_ref: str | None,
) -> tuple[int, str]:
    """Create the semantic squash commit and restore the captured stash."""
    # Step 5: semantic commit. The subject is the machine-readable
    # contract — the consolidation gate's eligibility check matches
    # ``merge: <branch> -> <base>``, and nothing reads the body — so the
    # subject stays exactly that and the branch's own messages ride along
    # as the body.
    subject = f"merge: {branch} -> {base}"
    body = _squash_commit_body(worktree_root, base, branch)
    # ``--cleanup=whitespace`` is pinned rather than inherited: an operator
    # with ``commit.cleanup=strip`` would otherwise lose every ``#`` line
    # from the body, which is the one thing this commit exists to preserve.
    commit_argv = ["git", "commit", "--cleanup=whitespace", "-m", subject]
    if body:
        commit_argv.extend(["-m", body])
    commit_result = subprocess.run(  # nosec B603 — argv-list, no shell
        commit_argv,
        cwd=main_checkout,
        capture_output=True,
        text=True,
        check=False,
    )

    # Step 6: restore the captured dirty tree (only on commit success).
    # If the commit failed, leave the stash in place so the user can
    # inspect it via ``git stash list`` and recover manually.
    if commit_result.returncode == 0 and stash_ref is not None:
        _pop_stash_safely(main_checkout, stash_ref)
    if commit_result.returncode == 0:
        # The branch has landed. Any OTHER pipeline still running for
        # it is now reviewing code that is already on the base, and
        # it keeps stashing and restoring the shared checkout while
        # it does. Stop it.
        _terminate_stale_pipelines_for_branch(branch)
    elif commit_result.returncode != 0 and stash_ref is not None:
        print(
            "[merge_to_main] commit failed; auto-stash preserved in "
            "main_checkout. Run `git stash list` to inspect, "
            "`git stash pop` to restore.",
            file=sys.stderr,
        )

    return (commit_result.returncode, commit_result.stderr)


def _terminate_stale_pipelines_for_branch(
    branch: str, keep_pid: int | None = None
) -> list[int]:
    """Stop any other merge pipeline still running for ``branch``.

    Returns the PIDs it signalled.

    **Why this exists.** A pipeline outlives its merge unless it is
    stopped. A merge lands the branch and the pipeline keeps going --
    reviewing code that is already on the base, spending the review's
    cost on a diff that will never land, and stashing and restoring the
    shared checkout's dirty tree while it does. On 2026-12-19 a
    ``--review default`` pipeline was still running 52 minutes after its
    branch had landed, with five reviewer processes burning tokens on a
    diff whose content was already on ``main``.

    The signal is ``SIGTERM``, not ``SIGKILL``: the pipeline's own
    cleanup (restoring the stash it took, clearing its review state) is
    worth more than the few milliseconds a kill would save.

    Only processes whose command line names this exact ``--branch`` are
    signalled, and never the calling process. A pipeline for a
    *different* branch is left alone -- it may be landing that branch's
    work.
    """
    marker = f"--branch {branch}"
    signalled: list[int] = []
    try:
        result = subprocess.run(  # nosec B603 — argv-list, no shell
            ["ps", "-eo", "pid=,args="],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except OSError, subprocess.SubprocessError:
        return signalled
    if result.returncode != 0:
        return signalled
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        pid_text, _, args = line.partition(" ")
        if not pid_text.isdigit():
            continue
        pid = int(pid_text)
        if pid == keep_pid or pid == os.getpid():
            continue
        if "merge_to_main" not in args or marker not in args:
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue
        signalled.append(pid)
    if signalled:
        print(
            f"[merge_to_main] stopped {len(signalled)} pipeline(s) still running "
            f"for {branch}: {', '.join(str(p) for p in signalled)}",
            file=sys.stderr,
        )
    return signalled


def run_squash_merge(
    worktree_root: Path,
    base: str,
    branch: str,
) -> tuple[int, str]:
    """Stage 4: rebase → re-verify base SHA → squash-merge → semantic commit.

    Per spec §4.5:

    1. ``git rebase <base>`` in ``worktree_root`` to replay the branch
       onto the latest base.
    2. Re-verify the base SHA has not moved (compare ``git rev-parse
       <base>`` against the ``pre_rebase_base_sha`` stored in
       ``.review-state.json``). If it moved, the squash result would
       not be a fast-forward of the new base — abort.
    3. ``git checkout <base>`` in the main checkout (NOT the worktree)
       so the commit lands on local ``main``. The worktree has the
       ephemeral branch; the main checkout has the real ``main``
       ref. This used to fail: ``git checkout origin/main`` in the
       worktree is a detached HEAD, so the squash commit was a
       floating ref GC'd on cleanup. The base is resolved to a local
       branch by ``_resolve_local_branch`` before it reaches this
       step.
    3a. **Verify that the checkout landed on the base.** The
       resolution above is a promise about what *should* happen; this
       step is the check that it did. ``git symbolic-ref --quiet
       --short HEAD`` names the branch the checkout is attached to,
       and a merge that is not attached to the base is refused.
       ``git checkout`` can leave HEAD detached — ``origin/main`` does
       — and the squash would then land on a floating ref the branch
       never receives, with the pipeline reporting success. A checkout
       that landed on some *other* branch is refused for the same
       reason: the squash would land on the wrong branch. When the
       merge is refused, the shared checkout is put back on the branch
       it was on before, so the next session does not find it
       detached.
    4. ``git merge --squash <branch>`` in the main checkout (stages
       changes, does NOT auto-commit).
    5. Semantic commit (``merge: <branch> → <base>``) in the main
       checkout.

    Plus a pair of pre-/post- capture steps that protect the main
    checkout's index from pollution across sessions:

    - **Step 2.6** (before step 3): ``git status --porcelain`` in the
      main checkout. If dirty (staged, modified, or untracked files
      from prior sessions), ``git stash push --include-untracked``
      captures the state into a dated stash entry. Without this,
      step 4's ``git merge --squash`` adds the branch's files to
      the already-polluted index, and step 5's bare ``git commit``
      sweeps everything in (the
      ``feedback-squash-merge-pollutes-parent-index`` failure mode —
      observed 2026-10-16 in mcp-common: 24 unintended files,
      6,535 lines).
    - **Step 6** (after step 5): the captured state is restored from
      the stash **by identity**, not by position — the shared stack
      may hold another session's entry on top, and a bare ``git stash
      pop`` would take that one instead. Only fires on commit success;
      if the commit fails, the stash is preserved so the user can
      inspect it via ``git stash list`` and recover manually.

    Returns ``(returncode, stderr)`` verbatim. The call site maps any
    non-zero returncode to ``EXIT_REBASE_CONFLICT = 3``. The rebase
    step is the most likely failure point; the squash-merge step is
    a no-op after a clean rebase.

    The pre-rebase work (steps 1-2) stays in the worktree because
    the ephemeral branch only exists there. Stages 2.6, 3-6
    relocate to the main checkout so the squash-merge lands on the
    real ``main`` branch and the user's prior dirty state is
    preserved across the merge.
    """
    # Step 1: rebase the branch onto the latest base.
    rebase_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "rebase", base],
        cwd=worktree_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if rebase_result.returncode != 0:
        return (EXIT_REBASE_CONFLICT, rebase_result.stderr)

    # Step 1.5: re-check the execution index against the tree that will
    # land. The pre-merge check judged the PRE-rebase tree; a rebase can
    # graft in corpus documents the check never saw, and the document
    # that lands beside them is then stale. The check is read-only and
    # costs one generator subprocess plus up to three read-only git
    # probes -- a worktree lookup for the trusted root, and two
    # applicability probes -- so it runs
    # again over the tree that is about to become ``main``.
    #
    # It fails closed, like every other run of it: a re-check that
    # cannot run is a failure, not a pass. The check is what stands
    # between a stale document and ``main``, and a second opinion that
    # quietly withholds itself is not a second opinion.
    index_failure = check_execution_index_current(worktree_root, base)
    if index_failure is not None:
        return (EXIT_REBASE_CONFLICT, index_failure)

    # Step 2: re-verify the base SHA against the pre-rebase snapshot.
    sha_failure = _verify_squash_base_sha(worktree_root, base)
    if sha_failure is not None:
        return sha_failure

    # Step 2.5: locate the main checkout so the squash-merge lands
    # on the real ``main`` branch (not a detached HEAD on
    # ``origin/main`` inside the worktree).
    main_checkout = _find_main_checkout_path(worktree_root)
    if main_checkout is None:
        return (
            EXIT_REBASE_CONFLICT,
            (
                "no worktree with branch refs/heads/main found; "
                "cannot land squash-merge on local main"
            ),
        )

    stash_ref = _capture_main_checkout_stash(main_checkout, branch, base)

    checkout_failure = _checkout_base_in_main_checkout(main_checkout, base, stash_ref)
    if checkout_failure is not None:
        return checkout_failure

    # Step 4: stage the squash-merge (does NOT auto-commit).
    squash_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "merge", "--squash", branch],
        cwd=main_checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    if squash_result.returncode != 0:
        if stash_ref is not None:
            _pop_stash_safely(main_checkout, stash_ref)
        return (EXIT_REBASE_CONFLICT, squash_result.stderr)

    return _commit_squash_merge(main_checkout, worktree_root, base, branch, stash_ref)


def _find_stash_entry(main_checkout: Path, message: str) -> tuple[str, str] | None:
    """Find the stash entry carrying ``message``.

    Returns ``(sha, ref)`` — the entry's commit SHA and its
    ``stash@{n}`` selector — or ``None`` when no entry matches.

    The stash stack is shared by every worktree and every session in
    the repo, so an entry is only addressable by identity. ``%gd``
    gives the positional selector git's ``drop`` wants, ``%H`` the
    SHA that ``apply`` accepts, and ``%gs`` the reflog subject the
    message is a substring of (``stash push -m`` prefixes the subject
    with ``On <branch>:``).
    """
    list_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "stash", "list", "--format=%gd %H %gs"],
        cwd=main_checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    if list_result.returncode != 0:
        return None
    for line in list_result.stdout.splitlines():
        parts = line.split(" ", 2)
        if len(parts) != 3:
            continue
        ref, sha, subject = parts
        if message in subject:
            return sha, ref
    return None


def _git_output_lines(repo_root: Path, args: list[str]) -> list[str] | None:
    """Return a git command's stdout as a list of non-empty lines.

    ``None`` means the probe **could not answer** -- git failed, could
    not start, or did not answer within
    :data:`GIT_PROBE_TIMEOUT`. An empty list means git answered and
    printed nothing, which is an answer.

    The distinction is the whole point. A caller that reads "cannot
    tell" as "nothing there" turns an unreadable probe into a
    destructive one: the stash entry holding the only copy of another
    session's staged work gets dropped because the probe could not say
    whether it was still needed.
    """
    try:
        result = subprocess.run(  # nosec B603 — argv-list, no shell
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_PROBE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return None
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return [line for line in result.stdout.splitlines() if line.strip()]


def _staged_paths_lost(main_checkout: Path, sha: str) -> list[str] | None:
    """The paths the stash had staged that are not staged now.

    A stash commit carries the operator's staged state in its second
    parent: the index commit. The paths that differ between the
    stash's base tree and that index tree are the paths that were
    staged when the stash was taken.

    Comparing them with the paths staged in the checkout *now* answers
    the question the operator actually has -- "is my staged work still
    staged?" -- without asking git to explain itself in prose, which
    would be both localised and version-dependent.

    Returns the lost paths, an empty list when everything the stash
    had staged is staged again (or when the stash had nothing staged:
    there was no staged state to lose), and ``None`` when a probe
    could not answer -- which is *not* the same answer, and a caller
    that treats it as one drops the only copy of the staged work.
    """
    stash_paths = _git_output_lines(
        main_checkout, ["diff", "--name-only", f"{sha}^1", f"{sha}^2"]
    )
    if stash_paths is None:
        # The probe could not say what the stash had staged. That is
        # not "it had nothing staged": the difference is the only
        # copy of the operator's staged work.
        return None
    if not stash_paths:
        return []
    now_staged = _git_output_lines(main_checkout, ["diff", "--cached", "--name-only"])
    if now_staged is None:
        return None
    staged_now = set(now_staged)
    return [path for path in stash_paths if path not in staged_now]


def _pop_stash_safely(main_checkout: Path, stash_ref: str) -> None:
    """Restore the stash entry this pipeline created, and drop it.

    ``stash_ref`` is the unique message the entry was created with.
    The entry is restored by **identity**, never by position: a bare
    ``git stash pop`` pops whatever is on top of the shared stack,
    which — if another session stashed in between — is not this
    pipeline's entry at all. Popping it would land another session's
    work in the main checkout and leave this pipeline's own entry
    buried. That is the failure the ``stash_ref`` parameter was
    always meant to prevent.

    So the entry is resolved to its SHA, applied by SHA (git accepts
    any stash commit here), and then dropped by a ``stash@{n}`` that
    is re-resolved and re-verified against the SHA immediately
    beforehand — ``drop`` takes no SHA, only a position.

    Stash pop conflicts are common when the user's prior dirty tree
    state overlapped with files modified by the squash-merge (e.g.
    the user had staged changes to the same files the branch was
    editing). Standard merge conflict markers surface; the user
    resolves them via normal git tooling. We never want to fail the
    entire merge pipeline just because the user's pre-existing
    work overlapped with the new commit — the commit has already
    landed on ``main`` and is the source of truth going forward.

    The restore carries the **index** state as well as the worktree,
    because a plain ``git stash apply`` brings staged work back
    unstaged. That silently changes another session's work: the content
    survives, the staging does not, and nothing says so.

    When the index-bearing apply is refused and the plain fallback
    succeeds, the staged state is **asked about** rather than assumed:
    the fallback may have brought the changes back unstaged, or it may
    have restored nothing at all. In the second case the staged work is
    still only in the stash, so the entry is **kept** -- dropping it
    would leave the operator's staged work with no discoverable copy --
    and the operator is told how to recover it.
    """
    entry = _find_stash_entry(main_checkout, stash_ref)
    if entry is None:
        print(
            f"[merge_to_main] warning: no stash entry matching "
            f"{stash_ref!r} was found; the main_checkout's pre-merge "
            f"state was not restored automatically. Inspect the stack "
            f"with `git stash list`.",
            file=sys.stderr,
        )
        return
    sha, _ref = entry

    # Restore the index state as well as the worktree. A plain
    # ``git stash apply`` brings the changes back as **unstaged**
    # modifications, so work another session had staged would come back
    # with its content intact and its staging gone -- a silent change
    # to someone else's work that nothing announces. ``--index``
    # restores both.
    #
    # ``--index`` refuses to apply at all when the stash conflicts with
    # the worktree, so the plain apply is kept as the fallback: it
    # produces the conflict markers the operator resolves, exactly as
    # before.
    #
    # The refusal does **not** always leave the worktree untouched.
    # ``git stash apply --index`` can fail *after* it has applied the
    # tracked changes -- the "could not restore untracked files from
    # stash" path, which is reachable because the pipeline stashes with
    # ``--include-untracked`` -- so the fallback may run on a worktree
    # that is already modified. That is bounded rather than safe: the
    # fallback either restores the content (and the staged state is
    # then checked for, below) or fails, in which case the entry stays
    # in the stack and the operator's work is still there to recover.
    index_apply = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "stash", "apply", "--index", sha],
        cwd=main_checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    if index_apply.returncode != 0:
        apply_result = subprocess.run(  # nosec B603 — argv-list, no shell
            ["git", "stash", "apply", sha],
            cwd=main_checkout,
            capture_output=True,
            text=True,
            check=False,
        )
        if apply_result.returncode == 0:
            # The fallback restored the worktree. It does not restore
            # the *staged* state -- a plain apply brings changes back
            # as unstaged modifications -- so whether the staging
            # survived is asked rather than assumed, because the two
            # answers need opposite treatment.
            #
            # The answer is not always "the staging was lost". A plain
            # apply can also succeed having restored nothing: when the
            # stash's worktree state matches what the merge left
            # behind, git reports "Already up to date" and exits 0
            # without changing anything. The operator's staged change
            # is then still missing -- not restored unstaged, but not
            # restored at all -- and the entry is the only copy of it.
            lost = _staged_paths_lost(main_checkout, sha)
            if lost is None:
                # "Cannot tell" is not "nothing to lose". The probe
                # could not say whether the staged state came back, so
                # the entry stays: it may be the only copy of the
                # operator's staged work, and nothing has said
                # otherwise.
                print(
                    f"[merge_to_main] warning: the main_checkout's dirty "
                    f"tree was restored from stash {sha[:12]}, but whether "
                    "the staged state was restored could not be "
                    "established. The entry is left in the stack, because "
                    "it may be the only copy of the staged work.",
                    file=sys.stderr,
                )
                return
            if lost:
                print(
                    f"[merge_to_main] warning: the main_checkout's dirty "
                    f"tree was restored from stash {sha[:12]}, but the "
                    f"staged state of {len(lost)} path(s) was NOT "
                    f"restored: {', '.join(lost)}. The entry is left in "
                    "the stack, because it is the only copy of that "
                    f"staged work; recover it with `git stash apply "
                    f"--index {sha[:12]}` and drop the entry afterwards.",
                    file=sys.stderr,
                )
                return
    else:
        apply_result = index_apply
    if apply_result.returncode != 0:
        print(
            f"[merge_to_main] warning: restoring the main_checkout "
            f"dirty tree from stash {sha[:12]} failed. The user's "
            f"pre-existing dirty tree state is still in the stash; "
            f"manual resolution required. git stash apply stdout: "
            f"{apply_result.stdout!r}; stderr: {apply_result.stderr!r}",
            file=sys.stderr,
        )
        return

    # The apply succeeded. Drop the entry — but only the entry just
    # applied. ``drop`` accepts a positional ``stash@{n}``, so the
    # position is re-resolved from the message and re-checked against
    # the SHA before it is used. A push by another session appends and
    # leaves positions alone; only a concurrent pop could shift one,
    # and that is a single-command window rather than the whole merge.
    drop_target = _find_stash_entry(main_checkout, stash_ref)
    if drop_target is None:
        print(
            f"[merge_to_main] restored the main_checkout dirty tree, but "
            f"the stash entry {sha[:12]} could not be re-resolved for "
            f"removal; it is still in the stack. Drop it with "
            f"`git stash drop` once you have confirmed it is the right "
            f"entry.",
            file=sys.stderr,
        )
        return
    drop_sha, drop_ref = drop_target
    if drop_sha != sha:
        print(
            f"[merge_to_main] warning: the stash position {drop_ref!r} "
            f"holds {drop_sha[:12]} rather than the entry that was "
            f"applied ({sha[:12]}); leaving the stack untouched.",
            file=sys.stderr,
        )
        return
    drop_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "stash", "drop", drop_ref],
        cwd=main_checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    if drop_result.returncode != 0:
        print(
            f"[merge_to_main] restored the main_checkout dirty tree, but "
            f"dropping the stash entry {drop_ref} failed; it is still in "
            f"the stack. git stash drop stderr: {drop_result.stderr!r}",
            file=sys.stderr,
        )
        return
    print(
        "[merge_to_main] restored main_checkout dirty tree from stash",
        file=sys.stderr,
    )


def run_push(base_ref: str = "main") -> tuple[int, str]:
    """Stage 5: ``git push origin <base_ref>`` (the ONLY auto-push entry point).

    Per decision doc ``docs/decisions/2026-10-03-mainautopush.md`` and
    spec §4.6: this helper is the only place in the repo where
    ``git push origin main`` is invoked without explicit user opt-in.
    The command is hard-coded with no flags — no force-push, no
    other remote, no other branch. Any future flag in this argv would
    fail the multi-agent review (the review specifically checks for
    ``--force`` / ``-f`` / ``--force-with-lease``).

    Returns ``(returncode, stderr)`` verbatim. Non-fast-forward errors
    surface as non-zero; the call site maps them to
    ``EXIT_PUSH_DIVERGENCE = 4``. Per the decision doc, the module
    does NOT retry, force-push, rebase, or merge on divergence — the
    operator resolves manually.

    No-remote case (e.g. fresh worktree without ``origin``): per
    decision rule 5, the push is a silent no-op success. This is the
    only silent-success path in the workflow.
    """
    # No-remote case: silent success (decision doc rule 5).
    remote_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    if remote_result.returncode != 0:
        return (0, "")

    # Push (hard-coded command, no flags).
    push_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "push", "origin", base_ref],
        capture_output=True,
        text=True,
        check=False,
    )
    return (push_result.returncode, push_result.stderr)


def _list_repo_worktrees(worktree_root: Path) -> list[Path]:
    """List co-located worktrees for the current repo's worktree-base.

    Per `docs/decisions/2026-10-13-prepushconsolidationgate.md` and
    `~/.claude/CLAUDE.md` "Worktree location preference": Bodai repos
    place their worktrees at
    ``<worktree-base>/<basename-of-cwd>/<worktree-name>/``. So the
    *parent* of the worktree path is the repo dir under the worktree
    base; siblings of the current worktree live there. The cwd
    worktree itself is excluded from the returned list.

    Public for testability via monkeypatch.
    """
    base = get_worktree_base_path()
    repo_dir = worktree_root.parent
    # Verify the parent is directly under the configured worktree base.
    # If the worktree is elsewhere (e.g. fresh checkout), there are no
    # co-located siblings to check.
    if repo_dir.parent != base:
        return []
    try:
        worktree_root_resolved = worktree_root.resolve()
    except OSError, RuntimeError:
        worktree_root_resolved = worktree_root
    siblings: list[Path] = []
    for p in repo_dir.iterdir():
        if not p.is_dir():
            continue
        try:
            if p.resolve() == worktree_root_resolved:
                continue
        except OSError, RuntimeError:
            pass
        siblings.append(p)
    return sorted(siblings)


def _parse_worktree_paths(porcelain: str) -> frozenset[str]:
    """The resolved path of every worktree in ``git worktree list --porcelain``.

    The porcelain format emits exactly one ``worktree <path>`` line per
    worktree, so the set of those paths is the authoritative list of
    live worktrees. The gate must test *membership* in this set, never
    substring presence in the raw text: the worktree base holds
    container directories (``docs``, ``feat``, ``fix``, ``test``) whose
    path is a prefix of the real worktrees nested inside them, and a
    substring test mistook every such container for a live worktree.

    Each path is resolved so it compares equal to a resolved sibling
    path even when git recorded it through a symlink (``/var`` versus
    ``/private/var`` on macOS).
    """
    paths: set[str] = set()
    for line in porcelain.splitlines():
        if not line.startswith("worktree "):
            continue
        raw = line.removeprefix("worktree ")
        try:
            paths.add(str(Path(raw).resolve()))
        except OSError, RuntimeError:
            paths.add(raw)
    return frozenset(paths)


def _check_sibling_worktree_state(
    worktree_root: Path,
    sibling_path: Path,
    base: str,
    live_worktree_paths: frozenset[str] | str,
) -> str | None:
    """Check if a sibling worktree is in one of the four acceptable states.

    Returns ``None`` if the sibling passes (merge / pruned / mid-review /
    abandoned); returns a reason string if the sibling holds back the push.

    ``live_worktree_paths`` is ``_parse_worktree_paths`` of one cached
    ``git worktree list --porcelain`` run, shared across all siblings so
    the caller makes a single subprocess call per gate run. The raw
    porcelain *text* is also accepted and parsed here: this parameter
    used to be that text, and a caller still handing it over would make
    ``path in text`` a substring test again -- every container directory
    (``docs/``, ``feat/``…) is a prefix of the worktrees nested inside
    it, so it would fall through to ``rev-parse`` and be held back as
    "not a git repository" although it holds no branch of its own.

    A directory that is not in that set is not a worktree of this
    repository, so it cannot hold unmerged work the push would strand.
    That covers a pruned worktree whose directory survived, and equally
    a *container* directory (``docs/``, ``feat/``…) that only holds
    worktrees nested inside it. Neither is held back.

    The reason strings are distinct so a held-back report says what it
    means: ``has unmerged commits`` is real WIP; ``not a git
    repository`` is a registered worktree whose checkout is broken;
    ``cannot determine branch HEAD`` is any other ``rev-parse`` failure.
    """
    try:
        if sibling_path.resolve() == worktree_root.resolve():
            return None  # self, skip
    except OSError, RuntimeError:
        pass

    # State (b): pruned — not in `git worktree list --porcelain` output.
    # Membership in the parsed set, not a substring of the raw text: a
    # container directory's path is a prefix of the worktrees inside it.
    if isinstance(live_worktree_paths, str):
        live_worktree_paths = _parse_worktree_paths(live_worktree_paths)
    if str(sibling_path.resolve()) not in live_worktree_paths:
        return None

    # State (c) / (d): `.review-state.json` mid-review or sticky-failed.
    state_path = sibling_path / ".review-state.json"
    if state_path.exists():
        try:
            data = json.loads(state_path.read_text())
        except json.JSONDecodeError, OSError:
            data = None
        if isinstance(data, dict):
            if data.get("stage_failed") is not None:
                return None  # (d) explicitly abandoned
            stages_completed = data.get("stages_completed") or []
            if stages_completed:
                return None  # (c) mid-review in progress

    # State (a): branch HEAD is "merged" into local main.
    # Two sub-checks:
    #   (a1) branch HEAD is an ancestor of local main HEAD (regular
    #        merge or fast-forward case)
    #   (a2) local main has a commit with subject "merge: <branch> -> <base>"
    #        (squash-merge case — the squash-merge creates a NEW commit,
    #        so the branch tip is NOT an ancestor of local main)
    branch_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "-C", str(sibling_path), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if branch_result.returncode != 0 or not branch_result.stdout.strip():
        # A registered worktree whose `.git` link is gone still holds the
        # push back (its branch may carry WIP), but the report names the
        # actual fault rather than a generic HEAD failure.
        if "not a git repository" in (branch_result.stderr or ""):
            return f"sibling {sibling_path.name}: not a git repository"
        return f"sibling {sibling_path.name}: cannot determine branch HEAD"
    branch = branch_result.stdout.strip()
    ancestor_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "merge-base", "--is-ancestor", branch, base],
        capture_output=True,
        text=True,
        check=False,
    )
    if ancestor_result.returncode == 0:
        return None  # (a1) branch is ancestor of main

    # (a2) Look for a squash-merge commit on local main whose subject
    # matches the squash-merge template for this branch.
    squash_subject = f"merge: {branch} -> {base}"
    log_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "log", "--format=%s", base],
        capture_output=True,
        text=True,
        check=False,
        cwd=sibling_path,
    )
    if log_result.returncode == 0 and squash_subject in log_result.stdout:
        return None  # (a2) squash-merge commit exists on local main

    return f"sibling {sibling_path.name}: branch {branch!r} has unmerged commits"


def _check_pending_commit_eligibility(
    branch: str = PUSHED_BRANCH,
    *,
    cwd: Path | None = None,
) -> list[str]:
    """Check the pending-commit eligibility per the gate's check (2).

    Per `docs/decisions/2026-10-13-prepushconsolidationgate.md` §2, the
    range is the set of commits stage 5 will actually push::

        git log origin/main..main

    — the commits on local ``main`` that the remote does not yet have.

    The range is deliberately NOT ``<base>..HEAD``. At stage 4.5 the
    worktree's HEAD is still the ephemeral branch: stage 4 lands the
    squash-merge in the *main checkout*, so the worktree never moves off
    the branch. ``<base>..HEAD`` therefore enumerates exactly the
    commits the squash-merge just consumed into ``main`` — the branch's
    own history. Every branch with an ordinary commit history produced
    at least one "ineligible" commit, and the gate held back every push.

    For v1: accepts commits whose subject matches the squash-merge
    template ``merge: <branch> -> <base>`` (eligibility check α).
    Checks (β) fast-forward replay and (γ) authorized version bump are
    documented in the decision doc but not enforced in v1 to keep the
    eligibility check simple — operators use `--no-consolidation-gate`
    for the rare non-squash case.

    Args:
        branch: The local branch whose unpushed commits are checked.
        cwd: The repository to inspect. Defaults to the process cwd.

    Returns the list of ineligible commit SHAs (empty list = all eligible).
    """
    remote_ref = f"origin/{branch}"
    log_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "log", "--format=%H|%s", f"{remote_ref}..{branch}"],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )
    if log_result.returncode != 0:
        return []  # git failure — assume eligible (don't block on git error)
    ineligible: list[str] = []
    for line in log_result.stdout.splitlines():
        if "|" not in line:
            continue
        sha, subject = line.split("|", 1)
        if subject.startswith("merge: ") and " -> " in subject:
            continue  # (α) squash-merge commit
        ineligible.append(sha)
    return ineligible


def _parse_guard_failures(stdout: str) -> list[str]:
    """Extract one reason per failing check from the guard's report.

    The guard prints ``  ok    <label>`` and ``  FAIL  <label> (n)``
    lines, with each offending item indented ten spaces under its
    ``FAIL`` block. Everything else on the line — the summary counts,
    the trailing "no violations" line — closes the block it follows
    rather than becoming an item of it.
    """
    reasons: list[str] = []
    label: str | None = None
    items: list[str] = []

    def flush() -> None:
        nonlocal label, items
        if label is not None:
            detail = f": {', '.join(items)}" if items else ""
            reasons.append(f"{label}{detail}")
        label = None
        items = []

    for raw in stdout.splitlines():
        if raw.startswith(" " * 10):
            if label is not None:
                items.append(raw.strip())
            continue
        stripped = raw.strip()
        if stripped.startswith("FAIL"):
            flush()
            label = stripped
            continue
        if stripped.startswith("ok"):
            flush()
            continue
        flush()
    flush()
    return reasons


def _git_output(repo_root: Path, args: list[str]) -> str | None:
    """Return a git command's stripped stdout, or ``None`` if it failed.

    ``None`` is also the answer for a probe that ran out of time: a
    wedged git must not hold the merge open, and a probe that cannot
    answer is a refusal to proceed, not a reason to carry on.
    """
    try:
        result = subprocess.run(  # nosec B603 — argv-list, no shell
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_PROBE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return None
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _path_is_tracked(repo_root: Path, rel: Path) -> bool:
    """Whether ``rel`` is a tracked file in ``repo_root``'s working tree."""
    result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "ls-files", "-z", "--", rel.as_posix()],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return False
    tracked = {name for name in result.stdout.split("\x00") if name}
    return rel.as_posix() in tracked


def _path_matches_head(repo_root: Path, rel: Path) -> bool:
    """Whether the working tree and the index both match HEAD for ``rel``.

    Trackedness alone is not enough. ``git ls-files`` lists index
    entries, so a file that was staged and then edited again counts as
    tracked while its working-tree content is no longer what was
    committed — and the gate executes the working-tree content. Both
    differences have to be rejected: the unstaged one
    (``git diff HEAD``) and the staged one (``git diff --cached HEAD``).
    """
    for args in (
        ["diff", "--quiet", "HEAD", "--", rel.as_posix()],
        ["diff", "--cached", "--quiet", "HEAD", "--", rel.as_posix()],
    ):
        result = subprocess.run(  # nosec B603 — argv-list, no shell
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            return False
    return True


def _is_regular_blob(repo_root: Path, tree: str, rel: Path) -> bool:
    """Whether ``rel`` is a regular file blob in the git tree ``tree``.

    A symlink (mode ``120000``) is not a file the repository accepted
    as source — it is a pointer, and following it would run whatever
    it names, wherever that is. A submodule pointer (``160000``) is a
    directory reference, not source at all. Only ``100644`` and
    ``100755`` qualify.
    """
    result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "ls-tree", tree, "--", rel.as_posix()],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return False
    for line in result.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 4:
            continue
        mode, obj_type, path = parts[0], parts[1], parts[3]
        if path != rel.as_posix():
            continue
        return obj_type == "blob" and mode in {"100644", "100755"}
    return False


def _committed_bytes(repo_root: Path, tree: str, rel: Path) -> bytes | None:
    """The exact bytes of ``rel`` as committed in the git tree ``tree``.

    ``cat-file`` rather than ``show``: the bytes the tree holds, with
    no text conversion applied, so a comparison against the working
    tree is exact rather than approximate.

    ``tree`` is a commit-ish, so the caller names the commit it trusts.
    ``None`` means the bytes could not be read — which is a different
    condition from "the path is not in this tree", and the caller has
    to tell them apart.
    """
    result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "cat-file", "blob", f"{tree}:{rel.as_posix()}"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout


def _resolve_commit(repo_root: Path, ref: str) -> str | None:
    """Resolve ``ref`` to a commit SHA, or ``None`` if it does not resolve.

    This runs before anything else, because "the ref does not exist" and
    "the path is not in that ref" both come back from git as a
    non-zero exit, and only one of them is a reason to skip the check.
    """
    result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "rev-parse", "--verify", f"{ref}^{{commit}}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _path_exists(repo_root: Path, tree: str, rel: Path) -> bool | None:
    """Whether ``rel`` is present in the git tree ``tree``.

    ``True`` and ``False`` are both answers from git: the path is
    there, or git positively reported that it is not. ``None`` means
    git could not answer at all — a broken tree, a missing object — and
    that is a different condition, because "there is no guard to run"
    is a reason to skip while "git would not say" is a reason to hold
    the push back.
    """
    result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "cat-file", "-e", f"{tree}:{rel.as_posix()}"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if result.returncode == 0:
        return True
    if result.returncode == 128:
        return False
    return None


def _surface_guard_authority_failure(
    repo_root: Path,
    authority: str,
    resolved: str,
) -> tuple[bool, str | None]:
    """Validate the protected branch's guard and this branch's copy.

    Returns ``(skip, failure)``: ``skip`` when the protected branch never
    carried a guard (nothing to judge), otherwise ``failure`` is the
    summary when the guard cannot be trusted, was removed, or was
    modified by the branch.
    """
    guard = repo_root / MCP_SURFACE_GUARD
    guard_exists = _path_exists(repo_root, resolved, MCP_SURFACE_GUARD)
    if guard_exists is None:
        return False, (
            "MCP tool-surface: could not read the protected branch's "
            f"guard at {authority} — the check cannot run"
        )
    if not guard_exists:
        # The protected branch never carried a guard: nothing to judge by.
        return True, None

    if not _is_regular_blob(repo_root, resolved, MCP_SURFACE_GUARD):
        return False, (
            "MCP tool-surface: the guard committed at "
            f"{authority} ({MCP_SURFACE_GUARD.as_posix()}) is not a "
            "regular file — the check cannot run"
        )

    trusted_bytes = _committed_bytes(repo_root, resolved, MCP_SURFACE_GUARD)
    if trusted_bytes is None:
        return False, (
            "MCP tool-surface: could not read the protected branch's guard "
            f"at {authority} — the check cannot run"
        )

    if not guard.exists():
        return False, (
            "MCP tool-surface: this branch removed the surface guard "
            f"({MCP_SURFACE_GUARD.as_posix()}) — the check cannot run"
        )
    if guard.is_symlink() or not guard.is_file():
        return False, (
            "MCP tool-surface: the guard "
            f"({MCP_SURFACE_GUARD.as_posix()}) is not a regular file — the "
            "check cannot run"
        )
    try:
        worktree_bytes = guard.read_bytes()
    except OSError as exc:
        return False, f"MCP tool-surface: could not read the guard: {exc}"
    if worktree_bytes != trusted_bytes:
        return False, (
            "MCP tool-surface: this branch modifies the surface guard "
            f"({MCP_SURFACE_GUARD.as_posix()}) — the gate runs the version "
            "committed on the protected branch, not this one"
        )
    return False, None


def _surface_fixture_failure(
    repo_root: Path,
    fixture: Path,
) -> str | None:
    """Validate the snapshot: a regular committed file matching HEAD."""
    if not fixture.exists():
        return (
            "MCP tool-surface: this branch removed the snapshot "
            f"({MCP_SURFACE_FIXTURE.as_posix()}) — the check cannot run"
        )
    if fixture.is_symlink() or not fixture.is_file():
        return (
            "MCP tool-surface: the snapshot "
            f"({MCP_SURFACE_FIXTURE.as_posix()}) is not a regular file — "
            "the check cannot run"
        )
    if not _is_regular_blob(repo_root, "HEAD", MCP_SURFACE_FIXTURE):
        return (
            "MCP tool-surface: the snapshot "
            f"({MCP_SURFACE_FIXTURE.as_posix()}) is not a regular committed "
            "file — the check cannot run"
        )
    head_bytes = _committed_bytes(repo_root, "HEAD", MCP_SURFACE_FIXTURE)
    if head_bytes is None:
        return (
            "MCP tool-surface: could not read the committed snapshot — "
            "the check cannot run"
        )
    try:
        on_disk = fixture.read_bytes()
    except OSError as exc:
        return f"MCP tool-surface: could not read the snapshot: {exc}"
    if on_disk != head_bytes:
        return (
            "MCP tool-surface: the guard reads committed data only — "
            f"{MCP_SURFACE_FIXTURE.as_posix()} is not the file HEAD holds"
        )
    return None


def _run_mcp_surface_guard(
    repo_root: Path,
    guard: Path,
    fixture: Path,
) -> list[str]:
    """Run the surface guard in fixture mode and parse its report."""
    try:
        completed = subprocess.run(  # nosec B603 — argv-list, no shell
            [sys.executable, "-I", str(guard), "--fixture", str(fixture)],
            capture_output=True,
            text=True,
            check=False,
            cwd=repo_root,
        )
    except OSError as exc:
        return [f"MCP tool-surface guard could not run: {exc}"]

    if completed.returncode == 0:
        return []

    reasons = _parse_guard_failures(completed.stdout)
    if not reasons:
        summary = (
            f"MCP tool-surface guard failed (exit {completed.returncode}) "
            "without a parseable report"
        )
        return [summary]
    return [f"MCP tool-surface: {reason}" for reason in reasons]


def _check_mcp_tool_surface(repo_root: Path, authority: str) -> list[str]:
    """Run the MCP tool-surface guard in fixture mode.

    ``authority`` is the commit the check judges against: the tip of the
    protected branch as it stood *before* this branch's work landed on
    it. The pipeline captures that SHA before stage 4, so the branch
    under review cannot choose it.

    Returns a list of failure reasons — empty when the surface is
    clean, or when the protected branch never carried a guard at all.
    The script is the same one Cracker's ``mcp-surface-guard`` fast
    hook runs, so the two checks cannot disagree about what "clean"
    means.

    Fixture mode, not live mode: the guard would otherwise probe the
    running fleet over MCP HTTP, and a push gate whose verdict depends
    on the fleet being up is a push gate that fails for the wrong
    reason.

    This is not redundant with the fast hook. The fast hook lives in
    stage 3 and is skipped when the operator passes
    ``--no-crackerjack``; this check lives in stage 4.5 and runs
    independently of that flag, so the served surface is still checked
    before anything reaches ``origin/main``.

    **Fail closed.** A gate that quietly passes when its check cannot
    run is not a gate, so every way the check could be neutered is
    reported rather than skipped:

    - the authority cannot be resolved, or its guard cannot be read —
      reported;
    - the guard is not a regular file there, or the working copy is
      not byte-identical to it — reported. A branch must not be able
      to edit the thing that judges it;
    - the snapshot is not a regular committed file, or the bytes on
      disk are not the bytes HEAD holds — reported.

    The one case that skips is the one where there is nothing to judge
    by: the protected branch never carried a guard.

    **What the guard reads, and why it is the branch's own.** The guard
    consults the repository's own registries — ``TOOL_VERSIONS`` and
    ``KNOWN_TOOLS`` — and it reads them from the branch under review,
    deliberately. The check is about *this branch's* surface: a branch
    that renames a tool necessarily renames it in the registry too, and
    pinning the registry to the protected branch would fail every
    legitimate rename. What the gate catches is the accidental
    regression — a duplicate bare name, an empty description, a
    snapshot that disagrees with the registry. What it cannot catch is
    a branch that edits the snapshot and the registry together, and
    nothing inside the repository can catch that: the truth is what the
    servers serve, which only the live mode and the review stage can
    see.
    """
    guard = repo_root / MCP_SURFACE_GUARD
    fixture = repo_root / MCP_SURFACE_FIXTURE

    resolved = _resolve_commit(repo_root, authority)
    if resolved is None:
        summary = (
            "MCP tool-surface: could not resolve the protected branch's "
            f"guard at {authority} — the check cannot run"
        )
        return [summary]

    skip, guard_failure = _surface_guard_authority_failure(
        repo_root, authority, resolved
    )
    if skip:
        return []
    if guard_failure is not None:
        return [guard_failure]

    # The snapshot is the subject under test, so it may differ from the
    # authority: that is how a new tool reaches the check. It must
    # still be a regular committed file whose bytes on disk are the
    # bytes HEAD holds.
    fixture_failure = _surface_fixture_failure(repo_root, fixture)
    if fixture_failure is not None:
        return [fixture_failure]

    return _run_mcp_surface_guard(repo_root, guard, fixture)


def _run_consolidation_gate(
    worktree_root: Path,
    base: str,
) -> tuple[bool, list[str], list[str]]:
    """Pre-push consolidation gate.

    Per `docs/decisions/2026-10-13-prepushconsolidationgate.md`:
    checks (1) co-located worktrees for unmerged WIP and (2) pending
    commit eligibility. Returns ``(gate_clear, held_back_sibling_reasons,
    ineligible_commit_shas)``. ``gate_clear=True`` means push is
    authorized; ``gate_clear=False`` means the push is held back (the
    caller writes the held-back dev-log entry and sticky-failure marker).
    """
    held_back_siblings: list[str] = []

    # Cache `git worktree list --porcelain` output once per gate run.
    wt_list_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
        cwd=worktree_root,
    )
    live_worktree_paths = _parse_worktree_paths(
        wt_list_result.stdout if wt_list_result.returncode == 0 else ""
    )

    for sibling in _list_repo_worktrees(worktree_root):
        reason = _check_sibling_worktree_state(
            worktree_root,
            sibling,
            base,
            live_worktree_paths,
        )
        if reason is not None:
            held_back_siblings.append(reason)

    # The range is the commits stage 5 will push — anchored to the
    # pushed branch, not to ``base`` and not to the worktree's HEAD.
    ineligible = _check_pending_commit_eligibility(
        PUSHED_BRANCH,
        cwd=worktree_root,
    )

    return (
        not held_back_siblings and not ineligible,
        held_back_siblings,
        ineligible,
    )


def _write_held_back_log(
    worktree_root: Path,
    branch: str,
    base: str,
    held_back_siblings: list[str],
    ineligible_commits: list[str],
    surface_failures: list[str] | None = None,
) -> None:
    """Write the dev-log entry for a held-back gate (best-effort).

    Per the new decision doc: ``push.result: "error:consolidation_gate_held_back"``
    reuses the parent's existing ``error:<message>`` enum value (no new
    enum value added). Local file is canonical; session-buddy mirror is
    best-effort (existing `dev_log.write_entry()` behavior).
    """
    try:
        from .dev_log import write_entry
    except ImportError:
        return  # dev_log not available; skip silently
    metadata: dict[str, Any] = {
        "date": datetime.now(tz=UTC).strftime("%Y-%m-%d"),
        "branch": branch,
        "push": {
            "result": "error:consolidation_gate_held_back",
            "remote": "origin",
            "branch": "main",
        },
        "base": base,
    }
    if held_back_siblings:
        metadata["held_back_sibling_worktrees"] = held_back_siblings
    if ineligible_commits:
        metadata["held_back_pending_commits"] = ineligible_commits
    if surface_failures:
        metadata["held_back_mcp_surface_failures"] = surface_failures
    body = (
        f"# merge-to-main held back by pre-push consolidation gate\n\n"
        f"Branch: {branch}\n"
        f"Base: {base}\n"
        f"Held-back sibling worktrees: {len(held_back_siblings)}\n"
        f"Ineligible pending commits: {len(ineligible_commits)}\n"
        f"MCP tool-surface failures: {len(surface_failures or [])}\n\n"
        f"Per `docs/decisions/2026-10-13-prepushconsolidationgate.md`. "
        f"Stage 6 cleanup was skipped; `.review-state.json` carries the "
        f"sticky-failure marker (`stage_failed: "
        f"'stage_5_push_held_back_by_consolidation_gate'`).\n"
    )
    write_entry(metadata, body, mirror_to_session_buddy=True)


def _origin_remote_exists() -> bool:
    """Return True when the repo has an ``origin`` remote configured.

    ``run_push`` treats a missing remote as a silent success (per
    decision rule 5), so the caller cannot tell "pushed" from "no remote"
    by its return code alone. The dev-log entry needs the distinction.
    """
    result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0


def _write_merge_log(
    worktree_root: Path,
    branch: str,
    base: str,
    *,
    push_result: str,
    cleanup_performed: bool,
    outcome: str,
    cleanup_error: str | None = None,
    review_note: str | None = None,
    review_summary: dict[str, Any] | None = None,
) -> None:
    """Write the dev-log entry for a merge that ran to a terminal outcome.

    Mirrors :func:`_write_held_back_log`, which only covers the
    pre-push consolidation gate's hold-back path. Without this, the audit
    trail recorded merges that were *deferred* but none of the merges that
    actually landed.

    ``push.result`` uses the enum from
    `docs/decisions/2026-10-03-mainautopush.md`: ``ok``, ``diverged``,
    ``error:<message>``, ``no_remote`` — plus ``skipped`` for an
    operator-deferred push (``--no-push``).

    ``cleanup_error`` carries the reason a cleanup failed. The entry
    used to record only that the cleanup failed, which left the reason
    in transient stderr — the operator's durable trail said "something
    went wrong" and nothing else. One line is enough: the full
    diagnostic is on stderr, and this is the copy that survives.

    Local file is canonical; the session-buddy mirror is best-effort
    (existing ``dev_log.write_entry()`` behavior).

    ``review_summary`` carries what the review round cost and what it
    judged: the reviewed tree hash, the aggregate verdict, the reviewer
    dispatch count, the round's wall-clock, and how many open findings
    a focused re-review was scoped to. A merge that stopped at stage 2
    writes the entry too, so a rejected or unavailable review leaves the
    same durable record as a landed merge.
    """
    try:
        from .dev_log import write_entry
    except ImportError:
        return  # dev_log not available; skip silently
    metadata: dict[str, Any] = {
        "date": datetime.now(tz=UTC).strftime("%Y-%m-%d"),
        "branch": branch,
        "base": base,
        "outcome": outcome,
        "push": {
            "result": push_result,
            "remote": "origin",
            "branch": "main",
        },
        "cleanup_performed": cleanup_performed,
    }
    body = (
        f"# merge-to-main {outcome}\n\n"
        f"Branch: {branch}\n"
        f"Base: {base}\n"
        f"Push result: {push_result}\n"
        f"Cleanup performed: {cleanup_performed}\n"
    )
    if cleanup_error:
        metadata["cleanup_error"] = cleanup_error
        body += f"Cleanup error: {cleanup_error}\n"
    if review_note:
        metadata["review_note"] = review_note
        body += f"Review note: {review_note}\n"
    if review_summary:
        metadata["review"] = review_summary
        body += (
            f"Reviewed tree: {review_summary.get('tree_hash')}\n"
            f"Review verdict: {review_summary.get('verdict')}\n"
            f"Review dispatch count: {review_summary.get('dispatch_count')}\n"
            f"Review wall clock (s): {review_summary.get('wall_clock_s')}\n"
            f"Review findings scoped: {review_summary.get('findings_count')}\n"
        )
    write_entry(metadata, body, mirror_to_session_buddy=True)


def _write_sticky_failure_marker(
    worktree_root: Path,
    branch: str,
    held_back_siblings: list[str],
    ineligible_commits: list[str],
    surface_failures: list[str] | None = None,
) -> None:
    """Write the sticky-failure marker for a held-back gate.

    Per the decision doc: the current worktree's `.review-state.json`
    gets ``stage_failed: "stage_5_push_held_back_by_consolidation_gate"``
    and ``stages_completed`` is appended with
    ``stage_5_consolidation_gate_held_back``. Subsequent
    `agent-merge-on-end.py` invocations see ``is_sticky_failed() == True``
    and skip the pipeline until the user resolves.

    Best-effort: if `.review-state.json` doesn't exist (fresh
    worktree, never reviewed), this is a no-op — the gate's held-back
    state is still recorded in the dev log.
    """
    state_path = worktree_root / ".review-state.json"
    if not state_path.exists():
        return
    try:
        state = json.loads(state_path.read_text())
    except json.JSONDecodeError, OSError:
        return
    if not isinstance(state, dict):
        return
    state["stage_failed"] = "stage_5_push_held_back_by_consolidation_gate"
    completed = state.get("stages_completed") or []
    if "stage_5_consolidation_gate_held_back" not in completed:
        completed.append("stage_5_consolidation_gate_held_back")
    state["stages_completed"] = completed
    state["held_back_sibling_worktrees"] = held_back_siblings
    state["held_back_pending_commits"] = ineligible_commits
    state["held_back_mcp_surface_failures"] = surface_failures or []
    state["current_stage"] = "stage_5_push_held_back"
    try:
        state_path.write_text(json.dumps(state, indent=2, sort_keys=True))
    except OSError:
        pass  # best-effort; dev log still captures the state


def _default_dispatcher(
    agent: str,
    prompt: str,
    *,
    worktree: dict[str, Any] | None = None,
    deadline: float | None = None,
    steer_dir: Path | None = None,
) -> DispatchReply | DispatchFailure:
    """Default stage-2 dispatcher.

    Routes the prompt to ``agent`` via the Mahavishnu pool — the
    ``pool_route_execute`` MCP tool — and returns the reviewer's reply
    record (``text`` and ``cost``). The routing itself lives in
    :mod:`mahavishnu.core.merge_review_dispatcher`.

    ``worktree`` is forwarded to the pool tool. The pipeline sets it
    because the three reviewers run concurrently: the repo's rule for
    parallel agents on one repo is worktree isolation, and a reviewer
    that ran ``git stash`` in the shared checkout on 2026-11-06
    disturbed another reviewer's work.

    Fail-loud: a dispatch failure returns a reply carrying no parseable
    verdict, which :func:`parse_verdict` maps to the error verdict. A
    merge whose reviewers could not be reached is aborted, not waved
    through.

    ``deadline`` caps this dispatch at the stage's remaining budget (or
    the reviewer's own remaining clock, whichever is sooner, when called
    from :func:`run_review`), so a dispatch that hangs cannot outlast
    either budget -- approximately: the floor means a dispatch begun with
    less than ``REVIEW_MIN_DISPATCH_SECONDS`` left is given that much
    anyway, so it can overrun the deadline by up to the floor. The floor
    is the price of the retry loop's rule that a dispatch is not made at
    all once less than the floor remains: a dispatch that cannot be given
    a meaningful timeout is not worth making.

    ``steer_dir`` is where this dispatch's steering request is written.
    The worker it reaches is one-shot and cannot be typed at, so the
    request is a file the reviewer polls for; the dispatcher owns that
    channel, and this pipeline only says where the file goes.
    """
    from .merge_review_dispatcher import REVIEW_DISPATCH_TIMEOUT, dispatch_review

    reviewer_deadline = _REVIEWER_DISPATCH_DEADLINE.get()
    if reviewer_deadline is not None:
        deadline = (
            reviewer_deadline if deadline is None else min(deadline, reviewer_deadline)
        )
    # The round's stop signal, when called from ``run_review``: the
    # dispatch cancels itself once the round stops waiting for it.
    cancel = _REVIEWER_DISPATCH_CANCEL.get()

    timeout = REVIEW_DISPATCH_TIMEOUT
    if deadline is not None:
        # The stage's or reviewer's remaining budget caps this dispatch,
        # so a dispatch that hangs cannot outlast the budget that asked
        # for it. The floor is the minimum useful window: the retry loop
        # does not dispatch at all below it, so a dispatch here always
        # has enough budget to be worth making.
        timeout = max(
            REVIEW_MIN_DISPATCH_SECONDS,
            min(timeout, deadline - time.monotonic()),
        )
    return dispatch_review(
        agent,
        prompt,
        worktree=worktree,
        timeout=timeout,
        cancel=cancel,
        steer_dir=steer_dir,
    )


def _one_line_reason(stderr: str | None) -> str | None:
    """Return the first non-empty line of a diagnostic, or None.

    The dev-log entry is YAML frontmatter plus a Markdown body, so a
    multi-line diagnostic does not belong there. One line carries the
    reason; the full text is on stderr, where it was printed.
    """
    if not stderr:
        return None
    for line in stderr.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def _run_cleanup(worktree_root: Path) -> tuple[int, str]:
    """Stage 6: route through the existing ``mahavishnu worktree prune-merged``.

    Per spec REQ-012, cleanup uses the existing tier-rubric classifier
    (NOT silent removal). The CLI emits JSON on success and refuses
    ``not_merged`` worktrees (which is the desired fail-loud behavior
    for the merge cycle). The call site maps any non-zero returncode
    to ``EXIT_CLEANUP_FAILURE = 5`` and prints the CLI's stderr, so
    the reason for the failure reaches the operator rather than
    arriving as a bare exit code.

    **There is no sticky marker on this path.** The ``.review-state.json``
    marker is written by the stage-5 consolidation gate (the
    held-back path), not by a cleanup failure. A cleanup failure
    therefore leaves no marker, and stage 6 is re-attempted on the next
    SessionEnd. That is deliberate -- the worktree is still there, so
    retrying it is the right thing -- but it means the failure is not
    sticky, and the docstring used to claim otherwise.

    ``--path`` scopes the sweep to the worktree this pipeline just
    merged. Without it the command sweeps EVERY configured repository
    and removes, unattended, on every merge — which is not what stage
    6 is for ("cleanup the ephemeral worktree"), and which the
    worktree policy decision reserves for explicit invocation. The
    classifier's own guards (dirty status, the lock guard) bound what
    a sweep can remove, but they are not a substitute for the operator
    deciding that an unattended fleet sweep should happen at all.

    **A non-zero return code has more than one cause.** The CLI exits
    non-zero when the named worktree is owned by no configured
    repository, when the owning repository's scan fails, and when the
    scan succeeds but yields no removal candidate for a worktree that
    still exists. The first is a configuration gap — the repository is
    not in ``settings/ecosystem.yaml``, so the cleanup was never possible —
    and the other two are unknown answers. All three land on
    ``EXIT_CLEANUP_FAILURE = 5``, and all three land AFTER the squash
    merge and the push have already succeeded: the merge itself
    stands, and the operator is told the cleanup did not happen.
    That is the intended reading of exit 5 ("the user must verify"),
    not a failed merge.

    Private helper (leading underscore) so the test suite can
    monkeypatch it without touching the public API.
    """
    cleanup_result = subprocess.run(  # nosec B603 — argv-list, no shell
        [
            "mahavishnu",
            "worktree",
            "prune-merged",
            "--path",
            str(worktree_root),
            "--json",
        ],
        cwd=worktree_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return (cleanup_result.returncode, cleanup_result.stderr)


def _resolve_base(base_override: str | None, worktree_root: Path) -> str:
    """Resolve the merge base: explicit override, else ``origin/main``, else ``main``.

    Mirrors the spec §4.4 default: ``origin/main`` if the remote
    exists, else ``main`` (the local ref). Called once at the top of
    ``run_pipeline`` so the same value threads through stage 4
    (rebase target) without re-querying the remote.

    The remote is asked of ``worktree_root`` -- the repository the work
    lives in -- and not of the process's current directory. The base
    names a ref of that repository, and the applicability probe reads
    that ref from the same repository; a base resolved somewhere else
    would name a branch the candidate's repository may not have, and
    the probe would then read a ref that is not the merge target.

    Args:
        base_override: An explicit base, used verbatim when given.
        worktree_root: The repository the work lives in, and the one
            whose remote decides the default.

    Returns:
        The base ref to merge onto.
    """
    if base_override is not None:
        return base_override
    remote_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "remote", "get-url", "origin"],
        cwd=worktree_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if remote_result.returncode == 0:
        return "origin/main"
    return "main"


def _resolve_local_branch(base: str, worktree_root: Path) -> str:
    """Resolve a base ref to the local branch that will carry the squash.

    ``git checkout origin/main`` leaves a **detached HEAD**: the
    squash-merge then commits onto a floating ref that ``git gc``
    reclaims, so local ``main`` never moves. Stage 5 pushes ``main``,
    so the pipeline would report success while shipping nothing — and
    stage 6 would prune the branch that held the work.

    So a remote-tracking base resolves to its local counterpart when
    that branch exists. The resolved ref is used for *both* the rebase
    target and the landing branch, so the branch is replayed onto the
    same trunk the squash lands on. Rebasing onto a stale
    ``origin/main`` while landing on local ``main`` would sweep the
    trunk's unpushed commits into the squash.

    A base spelled as a full ref is normalised to the branch it names,
    because stage 4 checks it out **by name** in the main checkout and
    ``git checkout refs/heads/main`` leaves a detached HEAD exactly as
    ``git checkout origin/main`` does -- the squash would land on a
    floating ref, ``main`` would never move, and stage 5 would push a
    ``main`` that does not contain the work, while the pipeline
    reported success. Normalising here rather than in each consumer is
    what keeps them in agreement: a spelling one consumer accepts and
    another does not is how a loud failure turns into a silent bad
    landing.

    A base that is already a local branch is returned unchanged, and a
    remote-tracking ref with no local counterpart is returned unchanged
    (there is no local branch to land on).

    Args:
        base: The base ref to resolve.
        worktree_root: The repository the work lives in, and the one
            whose refs decide whether the base names a local branch.

    Returns:
        The local branch to use as the merge base, when one exists.
    """
    if base.startswith("refs/heads/"):
        return base[len("refs/heads/") :]
    if base.startswith("refs/remotes/origin/"):
        base = f"origin/{base[len('refs/remotes/origin/') :]}"
    if not base.startswith("origin/"):
        return base
    local_name = base[len("origin/") :]
    show_ref_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{local_name}"],
        cwd=worktree_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if show_ref_result.returncode == 0:
        return local_name
    return base


def _resolve_branch(worktree_root: Path, branch_override: str | None) -> str:
    """Resolve the merge branch: explicit override, else current branch of ``worktree_root``.

    Mirrors the slash-command default: ``--branch`` is optional; the
    SessionEnd hook and the CLI both fall back to the current branch
    of the worktree.
    """
    if branch_override is not None:
        return branch_override
    branch_result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=worktree_root,
        capture_output=True,
        text=True,
        check=False,
    )
    return branch_result.stdout.strip() or "main"


def _summarise_verdicts(verdicts: list[dict[str, Any]]) -> str:
    """The per-reviewer verdicts, one clause each, for an outcome.

    Each verdict's NOTE is bounded -- by ``REASON_NOTE_LIMIT``, the
    same cap the stderr path applies -- because the summary travels
    with the exit code to every surface that reads the outcome,
    including ones this code does not control. The summary as a whole
    scales with the number of reviewers, so there is no separate
    ceiling on it; the ensemble dispatches three, and three notes at
    the cap is the whole of it.

    Each verdict's note is sanitised here as well as upstream:
    the note arrives already sanitised (parse_verdict runs every note
    through sanitize_note), but a guarantee that lives in a caller's
    promise is invisible here, and sanitize_note is cheap enough to
    apply twice.
    """
    parts: list[str] = []
    for entry in verdicts:
        note = sanitize_note(str(entry.get("note", "")), limit=REASON_NOTE_LIMIT)
        clause = f"{entry.get('agent', 'a reviewer')}: {entry['decision']}"
        parts.append(f"{clause} ({note})" if note else clause)
    return "; ".join(parts)


#: The position of the generalist's record in a round's records.
#: ``run_review`` dispatches the domain specialist, the code-quality
#: specialist and the generalist, and returns one record per reviewer
#: in that order.
_GENERALIST_RECORD_INDEX: int = 2


def _generalist_of(records: list[dict[str, Any]]) -> str | None:
    """The generalist that ran in the round, read off the round's records.

    The name is read from the record rather than recomputed from the
    pool, so what the review state records is what actually ran.
    ``None`` when the round returned no generalist record at all.
    """
    if len(records) <= _GENERALIST_RECORD_INDEX:
        return None
    agent = records[_GENERALIST_RECORD_INDEX].get("agent")
    if isinstance(agent, str) and agent:
        return agent
    return None


def _focused_generalist(reviewers: list[str] | None) -> str | None:
    """The generalist among a focused round's reviewers, if it was dispatched.

    A focused round's records hold only the reviewers whose findings
    were open, so the generalist is not at the ensemble's fixed index.
    It is the dispatched agent drawn from ``AGENT_POOL`` other than the
    fixed code-quality specialist.
    """
    for agent in reviewers or []:
        if agent in AGENT_POOL and agent != _CODE_QUALITY_AGENT:
            return agent
    return None


def _merge_tree_result(repo_root: Path, base: str, branch: str) -> str | None:
    """The tree ``git merge-tree`` would produce, or ``None``.

    ``None`` means git could not answer at all -- the command failed to
    start, timed out, or printed no tree. A merge that CONFLICTS is not
    a failure here: ``merge-tree`` exits 1 in that case and still prints
    the tree it computed, which is the tree the review would judge.
    """
    try:
        result = subprocess.run(  # nosec B603 — argv-list, no shell
            ["git", "merge-tree", "--write-tree", base, branch],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_PROBE_TIMEOUT,
        )
    except OSError, subprocess.SubprocessError:
        return None
    first = result.stdout.strip().splitlines()
    if not first:
        return None
    tree = first[0].strip()
    return tree or None


def _merge_would_change_anything(
    repo_root: Path, base: str, branch: str
) -> bool | None:
    """Whether merging ``branch`` into ``base`` would change any file.

    ``None`` means the probe could not answer -- git failed, the merge
    conflicts, or the refs do not resolve. The caller must then proceed
    with the merge, because a probe that cannot tell is not a reason to
    skip the review.

    **Why this exists.** The ensemble review is the most expensive stage
    in the pipeline: three specialist reviewers, roughly $45 and forty
    minutes. The diff those reviewers are shown is
    ``git diff base...branch`` -- the three-dot form, which diffs from
    the MERGE-BASE. So when a branch's content already reached ``base``
    by another route (a squash merge, or a sibling branch landing the
    same work), the review is handed the branch's original diff again
    and asked to judge code that is already on the base. The reviewers
    re-derive findings about landed work, and the stage's cost buys
    nothing.

    This probe computes the merge itself, in the object store, without
    touching a worktree or an index: ``git merge-tree --write-tree``
    produces the tree the merge would result in, and a diff against
    ``base`` says whether anything would actually land. An empty diff
    means the merge is a no-op and there is nothing to review.

    ``merge-tree`` is the right instrument because it accounts for what
    the merge would do -- it is not a proxy for the merge, it is the
    merge -- and it needs no checkout, no worktree, and no index lock,
    so it can run before the review is dispatched at no token cost.
    """
    # ``merge-tree`` exits 1 when the merge CONFLICTS, and its stdout
    # still carries the tree it computed. The generic git helper treats a
    # non-zero exit as "could not answer", which would make every
    # conflicting branch -- the ones that most need a review -- look
    # unanswerable. So this reads stdout directly and takes the tree from
    # the first line, which is the tree whether or not the merge
    # conflicted.
    tree_hash = _merge_tree_result(repo_root, base, branch)
    if tree_hash is None:
        return None
    changed = _git_output_lines(repo_root, ["diff", "--name-only", base, tree_hash])
    if changed is None:
        return None
    return bool(changed)


def _run_formatter_drift_preflight(worktree_root: Path) -> str | None:
    """Refuse a merge the gate's formatters would dirty the tree for.

    Stage 3 runs ``crackerjack run -v -f``, whose formatting hooks rewrite
    tracked files in place. Stage 4 then rebases without an autostash, so
    any tracked file committed in a non-canonical form leaves the tree
    dirty and the rebase refuses it -- on this merge and every later one.
    The scan rewrites only a temporary mirror and reads the worktree.

    Returns the failure reason when at least one tracked file would be
    rewritten, otherwise ``None``. A scan that fails with a documented
    scanner error (``OSError`` for mirror I/O, ``RuntimeError`` for an
    unavailable scan) is reported on stderr and does not block: a probe
    that cannot tell is not a reason to stop the merge, and stage 3
    re-runs every hook anyway. Any other error is a bug in the scan and
    propagates.
    """
    try:
        result = scan_gate_formatter_drift(worktree_root)
    except (OSError, RuntimeError) as exc:
        # OSError: mirror/temp-file I/O; RuntimeError: the scan's
        # _ScanUnavailableError or a recursion limit. Other errors are
        # bugs in the scan and propagate rather than mask the merge.
        print(
            f"[merge_to_main] formatter pre-flight could not run: {exc}",
            file=sys.stderr,
        )
        return None
    for problem in result.problems:
        print(
            f"[merge_to_main] formatter pre-flight problem: {problem}",
            file=sys.stderr,
        )
    if not result.findings:
        return None
    report = format_drift_report(result)
    print(f"[merge_to_main] {report}", file=sys.stderr)
    paths = sorted({finding.path for finding in result.findings})
    hooks = ", ".join(sorted({finding.hook for finding in result.findings}))
    listed = ", ".join(paths[:10])
    more = f" (+{len(paths) - 10} more)" if len(paths) > 10 else ""
    return (
        f"the gate's formatters would rewrite {len(paths)} tracked file(s) "
        f"({hooks}): {listed}{more}; commit the formatter's canonical output "
        "as a style: commit and run the merge again"
    )


def _record_reused_review(
    worktree_root: Path,
    state: dict[str, Any],
    branch: str,
    base: str,
) -> None:
    """Record a reused review round: zero reviewers dispatched.

    The reviewed tree, base, verdict and what ran are kept so the next
    run can skip again; only the round's telemetry moves, to a
    zero-dispatch round, so the dev-log entry says the review was reused
    rather than crediting a previous round's dispatch to this merge.
    """
    recorded_generalist = state.get(REVIEW_STATE_GENERALIST_KEY)
    generalist = recorded_generalist if isinstance(recorded_generalist, str) else None
    reviewers_invoked = state.get("reviewers_invoked")
    record_review_round(
        worktree_root,
        generalist=generalist,
        ephemeral_branch=branch,
        base=base,
        current_stage="stage_2_review",
        reviewers_invoked=(
            reviewers_invoked if isinstance(reviewers_invoked, list) else []
        ),
        tree_hash=state.get(REVIEW_STATE_TREE_KEY),
        base_sha=state.get(REVIEW_STATE_BASE_SHA_KEY),
        verdict="proceed",
        open_findings=[],
        review_summary={
            "dispatch_count": 0,
            "wall_clock_s": 0.0,
            "findings_count": 0,
        },
        sweep_list=(
            state[REVIEW_STATE_SWEEP_LIST_KEY]
            if isinstance(state.get(REVIEW_STATE_SWEEP_LIST_KEY), dict)
            else None
        ),
    )


def _clear_steer_requests(steer_dir: Path) -> None:
    """Remove the steering requests an earlier round left behind.

    The directory holds nothing but the requests: the pipeline writes
    them, the reviewer reads the one whose path the prompt named, and
    the next round empties it. A request whose dispatch has ended would
    otherwise still be there, and a reviewer cannot tell a stale request
    from a fresh one -- it sees a file at the path it was told to check.
    """
    if not steer_dir.is_dir():
        return
    shutil.rmtree(steer_dir, ignore_errors=True)


_REVIEW_NO_REPO_ROOT_REASON: str = (
    "the main checkout of the repository under review could not "
    "be located, so the review was not dispatched"
)

_REVIEW_NO_POOL_REASON: str = (
    "no pool could be provisioned that can isolate the review, "
    "so no reviewer was dispatched"
)


class _ReviewPromptContext(NamedTuple):
    """What the review dispatch needs from the worktree's prior state."""

    reviewers: list[str] | None
    steer_dir: Path
    prompt: str


def _reuse_recorded_review(
    state: dict[str, Any] | None, worktree_root: Path, branch: str, base: str
) -> bool:
    """Reuse a recorded review whose tree, base and verdict still match."""
    if state is None or not _review_state_is_reusable(
        state, worktree_root, branch, base
    ):
        return False
    tree_hash = state.get(REVIEW_STATE_TREE_KEY)
    print(
        f"[merge_to_main] reusing the review of tree {tree_hash}",
        file=sys.stderr,
    )
    _record_reused_review(worktree_root, state, branch, base)
    return True


def _resolve_review_repo_root(worktree_root: Path) -> Path | None:
    """Locate the main checkout the review's repository belongs to."""
    repo_root = _find_main_checkout_path(worktree_root)
    if repo_root is None:
        print(
            "[merge_to_main] cannot locate the main checkout of "
            f"{worktree_root}; the review needs the repository the "
            "branch belongs to",
            file=sys.stderr,
        )
    return repo_root


def _prepare_review_prompt(
    worktree_root: Path,
    branch: str,
    base: str,
    repo_root: Path,
    state: dict[str, Any] | None,
) -> _ReviewPromptContext:
    """Build the review prompt and clear the steering directory."""
    from .merge_review_dispatcher import REVIEW_STEER_DIRNAME, build_review_prompt

    open_findings = _state_open_findings(state)
    recorded_verdict = (
        state.get(REVIEW_STATE_VERDICT_KEY) if isinstance(state, dict) else None
    )
    # The steering requests an earlier round left behind are cleared
    # before this round dispatches. A stale request would tell a
    # reviewer to stop reading before it had read anything at all, and
    # the reviewer cannot tell a stale request from a fresh one: it only
    # sees a file at the path the prompt named.
    steer_dir = worktree_root / REVIEW_STEER_DIRNAME
    _clear_steer_requests(steer_dir)
    reviewers = _normalise_focused_reviewers(
        _focused_reviewers(
            open_findings,
            recorded_verdict=(
                recorded_verdict if isinstance(recorded_verdict, str) else None
            ),
        )
    )
    recorded_sweep = (
        state.get(REVIEW_STATE_SWEEP_LIST_KEY) if isinstance(state, dict) else None
    )
    prior_sweep_list = recorded_sweep if isinstance(recorded_sweep, dict) else None
    prompt = build_review_prompt(
        branch,
        base,
        worktree_root,
        repo_root,
        findings=open_findings or None,
        sweep_list=prior_sweep_list,
    )
    return _ReviewPromptContext(reviewers=reviewers, steer_dir=steer_dir, prompt=prompt)


def _require_review_pool() -> bool:
    """Provision the isolated review pool, explaining failure to stderr."""
    from .merge_review_dispatcher import ensure_review_pool

    if ensure_review_pool():
        return True
    print(
        "[merge_to_main] could not provision a pool that can "
        "isolate the review; the review was not dispatched",
        file=sys.stderr,
    )
    return False


def _record_review_round(
    worktree_root: Path,
    branch: str,
    base: str,
    state: dict[str, Any] | None,
    reviewers: list[str] | None,
    verdicts: list[dict[str, Any]],
    verdict: str | None,
    last_generalist: str | None,
    stage_started: float,
) -> None:
    """Record the round's generalist, verdict and sweep list."""
    round_generalist = _generalist_of(verdicts)
    if round_generalist is None:
        round_generalist = _focused_generalist(reviewers) or (
            last_generalist
            if reviewers is not None
            else select_generalist(AGENT_POOL, last_generalist)
        )
    current_state = read_review_state(worktree_root)
    current_sweep = (
        current_state.get(REVIEW_STATE_SWEEP_LIST_KEY)
        if isinstance(current_state, dict)
        else None
    )
    recorded_sweep = (
        state.get(REVIEW_STATE_SWEEP_LIST_KEY) if isinstance(state, dict) else None
    )
    prior_sweep_list = recorded_sweep if isinstance(recorded_sweep, dict) else None
    round_sweep_list = (
        current_sweep if isinstance(current_sweep, dict) else prior_sweep_list
    )
    open_findings = _state_open_findings(state)
    record_review_round(
        worktree_root,
        generalist=round_generalist,
        ephemeral_branch=branch,
        base=base,
        current_stage="stage_2_review",
        reviewers_invoked=verdicts,
        verdict=verdict,
        open_findings=_open_findings_of(verdicts) if verdict is not None else None,
        review_summary={
            "dispatch_count": len(verdicts),
            "wall_clock_s": round(time.monotonic() - stage_started, 3),
            "findings_count": len(open_findings),
        },
        sweep_list=round_sweep_list,
    )


def _review_stage_outcome(
    verdict: str | None, verdicts: list[dict[str, Any]]
) -> tuple[int | None, str | None, str | None]:
    """Translate the round's verdict into the stage's (code, reason, note)."""
    summary = _summarise_verdicts(verdicts)
    unavailable_reasons = {
        DECISION_UNSAFE: (
            "the ensemble review could not be completed safely: a reviewer "
            "ran without the isolated checkout it was asked for. The "
            f"per-reviewer verdicts were: {summary}."
        ),
        DECISION_UNREADABLE: (
            "the ensemble review did not complete: a reviewer's reply could "
            f"not be read. The per-reviewer verdicts were: {summary}. "
            "Run the review again."
        ),
        DECISION_ERROR: (
            "the ensemble review did not complete: one or more reviewers "
            f"were never reached. The per-reviewer verdicts were: {summary}. "
            "Run the review again."
        ),
        DECISION_TIMEOUT: (
            "the ensemble review did not complete: one or more reviewers "
            "were dispatched and did not answer within the stage's budget. "
            f"The per-reviewer verdicts were: {summary}. Run the review again."
        ),
    }
    if verdict in unavailable_reasons:
        reason = unavailable_reasons[verdict]
        print(f"[merge_to_main] {reason}", file=sys.stderr)
        return EXIT_REVIEW_UNAVAILABLE, reason, None
    if verdict in {"iterate", "block"}:
        reason = (
            "the ensemble review did not approve the change. The "
            f"per-reviewer verdicts were: {summary}."
        )
        print(f"[merge_to_main] {reason}", file=sys.stderr)
        return EXIT_REVIEW_FAILURE, reason, None
    if any(entry.get("decision") == DECISION_ERROR for entry in verdicts):
        note = (
            "the ensemble review reached its quorum, but one reviewer was "
            f"not reached. The per-reviewer verdicts were: {summary}"
        )
        print(f"[merge_to_main] {note}", file=sys.stderr)
        return None, None, note
    return None, None, None


def _run_review_stage(
    worktree_root: Path,
    branch: str,
    base: str,
    review_mode: str,
) -> tuple[int | None, str | None, str | None]:
    """Stage 2 — ensemble review (REQ-004).

    Returns the exit code when the stage failed, or ``None`` when the
    pipeline may continue, together with the reason for the failure.
    The reason travels in the outcome because the surface that reports
    it cannot read stderr.

    ``review_mode == "none"`` skips the stage entirely (user
    responsibility; explicit opt-in required per the slash-command
    contract).

    A review whose recorded tree hash, base SHA and passing verdict all
    still match the worktree is reused: the stage returns success without
    dispatching a reviewer and says which tree it reused. Any of the
    three moving invalidates the reuse and the review runs. When the
    recorded state holds open findings, the round is focused: the prompt
    carries those findings as its primary question and only the
    reviewers that raised them are dispatched.
    """
    if review_mode == "none":
        return None, None, None

    state = read_review_state(worktree_root)
    if _reuse_recorded_review(state, worktree_root, branch, base):
        return None, None, None

    # The repository the branch belongs to. The pool forks the
    # reviewer's isolated worktree from it, and it resolves that
    # from the prompt — without it the pool falls back to its own
    # working directory, so a merge reviewing a branch in another
    # repository asked for a worktree of a branch that does not
    # exist there. The main checkout is the right answer: it is
    # the same repository the branch belongs to, and it is inside
    # the operator's allowed repository roots (a worktree under
    # ``~/.local/state`` is not).
    repo_root = _resolve_review_repo_root(worktree_root)
    if repo_root is None:
        # Stage 2 could not run, so this is a review that was never
        # had. The rebase-conflict code means "stage 4 could not land
        # the merge", and reporting that here sent the operator looking
        # for a conflict that does not exist. The unavailable code says
        # the review did not happen, which is what happened.
        return EXIT_REVIEW_UNAVAILABLE, _REVIEW_NO_REPO_ROOT_REASON, None

    context = _prepare_review_prompt(worktree_root, branch, base, repo_root, state)
    # The three reviewers run concurrently, so each gets its own
    # checkout: the repo's rule for parallel agents on one repo is
    # worktree isolation, and a reviewer that ran ``git stash`` in
    # the shared checkout on 2026-11-06 disturbed another
    # reviewer's work. ``on_completion="discard"`` — a reviewer
    # must not merge anything back.
    #
    # ``base_branch`` is the branch **under review**, not the merge
    # base. The worktree is created from that ref, so a checkout of
    # the merge base would put the reviewer on the trunk's code and
    # not on the code it was asked to judge — the reviewer would
    # have to read the diff by absolute path to see the change at
    # all. The branch is created *from* the reviewed ref (the
    # worktree manager makes a new branch), so the reviewed branch
    # staying checked out elsewhere is not a conflict.
    worktree_options: dict[str, Any] = {
        "isolation": "worktree",
        "base_branch": branch,
        "on_completion": "discard",
    }
    # Isolation needs a pool whose worker session starts in the
    # worktree, and only a one-shot SHELL worker does that. The
    # auto-spawned pool is a pre-spawned terminal-shepherd pool, which
    # cannot, so without this the dispatch below finds no pool
    # able to honour the directory and every merge stops at stage
    # 2 with an instruction to spawn one by hand. The pipeline
    # knows it needs the capability, so the pipeline provides it.
    if not _require_review_pool():
        return EXIT_REVIEW_UNAVAILABLE, _REVIEW_NO_POOL_REASON, None
    # The stage's wall clock is bounded, so the wider attempt budget
    # cannot turn a hung dispatch into a multi-hour merge.
    stage_deadline = time.monotonic() + REVIEW_STAGE_TIMEOUT_SECONDS
    # The generalist is not rolled. It is the next entry in the pool
    # after the one the last round on this worktree used, and the
    # choice is recorded below, so the next round reads it and
    # advances again.
    last_generalist = read_review_generalist(worktree_root)
    verdicts: list[dict[str, Any]] = []
    verdict: str | None = None
    stage_started = time.monotonic()
    try:
        verdicts = run_review(
            domain_specialist="python-pro",
            generalist_pool=AGENT_POOL,
            prompt=context.prompt,
            dispatcher=partial(
                _default_dispatcher,
                worktree=worktree_options,
                deadline=stage_deadline,
                steer_dir=context.steer_dir,
            ),
            deadline=stage_deadline,
            last_generalist=last_generalist,
            reviewers=context.reviewers,
        )
        verdict = aggregate_verdicts(verdicts, focused=context.reviewers is not None)
    finally:
        # Record the round whatever the round did: the generalist ran
        # whichever way it went, and a round that rejected the change is
        # exactly the round whose next attempt should not pick the same
        # generalist again.
        #
        # When the records came back, the name is read off them -- what
        # actually ran, not what was asked for. When ``run_review``
        # re-raised a dispatcher's exception there are no records, and
        # the round has already spent the generalist's pool slot and its
        # isolated worktree; recording the selected name keeps the next
        # round on this worktree advancing past it instead of selecting
        # the same generalist again, which is what the plan's rollback
        # signal ("the same generalist twice in a row on one worktree")
        # would otherwise fire on. A focused round that did not dispatch
        # the generalist records the generalist it had, so the rotation
        # does not advance for a reviewer that never ran.
        #
        # The aggregate verdict is recorded here, after aggregating: the
        # skip reads it, so recording it before the verdict exists would
        # leave the state unable to tell a passing review from one that
        # left findings open. The dispatch count, wall-clock and the
        # number of findings the round was scoped to go with it for the
        # dev-log entry.
        _record_review_round(
            worktree_root,
            branch,
            base,
            state,
            context.reviewers,
            verdicts,
            verdict,
            last_generalist,
            stage_started,
        )
        # The round is over, so no reviewer is polling any more. Clearing
        # the steering requests here keeps a successful merge from
        # leaving runtime files behind; the next round also clears the
        # directory before dispatching.
        _clear_steer_requests(context.steer_dir)
    print(_format_verdicts(verdicts), file=sys.stderr)
    # What the dispatches cost, beside what they said. Nothing is
    # printed when no reviewer measured anything.
    costs = _format_review_costs(verdicts)
    if costs is not None:
        print(costs, file=sys.stderr)
    # The per-reviewer verdicts are printed to stderr, and the MCP
    # surface cannot read stderr -- so the reason carries them. Both
    # outcomes carry them: an operator whose merge was rejected needs
    # the finding at least as much as one whose review never arrived.
    return _review_stage_outcome(verdict, verdicts)


def _run_crackerjack_stage(
    worktree_root: Path,
    base: str,
    no_crackerjack: bool,
) -> tuple[int | None, str | None]:
    """Stage 3 — quality gate (REQ-013, plus the execution-index gate).

    Two checks, in this order:

    1. **The tracked execution index** must match the corpus that is
       being merged. This runs first because its failure is precise and
       names the remedy, and because crackerjack's mdformat hook
       rewrites generated indexes — running this check second would
       judge the gate's own output rather than the committed bytes.
    2. **The crackerjack gate** (``crackerjack run -v -f``), which the
       operator may bypass with ``--no-crackerjack``.

    The index check is *not* bypassed by ``--no-crackerjack``: that
    flag is about the code-quality gate, and the index check is a
    read-only document-drift check that costs one generator subprocess
    plus up to three read-only git probes. A
    stale tracked document is what this stage exists to prevent.

    ``base`` is the merge target, and the index check reads it to
    decide which ref the applicability probe asks about.

    Returns ``(exit_code, reason)`` -- the exit code when the gate
    failed, or ``None`` when the pipeline may continue, together with
    the reason it failed.

    **The reason is carried, not only printed.** A caller that cannot
    see stderr -- the MCP surface -- would otherwise get "exit 2" and
    nothing else, which is the same answer it gets for every other
    stage-3 failure. The execution-index failure is the one this stage
    exists for, and its reason names the remediation, so it is the one
    most worth carrying to the operator.
    """
    index_failure = check_execution_index_current(worktree_root, base)
    if index_failure is not None:
        print(f"[merge_to_main] {index_failure}", file=sys.stderr)
        return EXIT_CRACKERJACK_FAILURE, index_failure

    if no_crackerjack:
        # Explicit operator opt-out (fail-loud bypass per
        # `feedback-bodai-push-is-user-controlled`). Logged here, not
        # silently — the dev-log entry captures the bypass.
        print(
            "[merge_to_main] --no-crackerjack set: skipping stage 3 "
            "crackerjack gate (operator-approved bypass; per "
            "docs/decisions/2026-10-14-fast-hooks-vs-comprehensive.md); "
            "the execution-index check still ran",
            file=sys.stderr,
        )
        return None, None
    gate_rc, gate_output = run_crackerjack_gate(worktree_root)
    if gate_rc != 0:
        print(
            f"[merge_to_main] crackerjack gate failed (exit {gate_rc}); "
            "its output follows",
            file=sys.stderr,
        )
        print(gate_output, file=sys.stderr)
        return EXIT_CRACKERJACK_FAILURE, _crackerjack_failure_reason(
            gate_rc, gate_output
        )
    return None, None


def _crackerjack_failure_reason(gate_rc: int, gate_output: str) -> str:
    """One line naming why the quality gate failed.

    The gate's own output is printed in full to stderr, where it
    belongs; what travels to a caller that cannot read stderr is one
    line that says which check failed and what it said.
    """
    reason = f"the crackerjack quality gate failed (exit {gate_rc})"
    detail = _one_line_reason(gate_output)
    if detail:
        reason = f"{reason}: {detail}"
    return reason


def _run_consolidation_stage(
    worktree_root: Path,
    branch: str,
    base: str,
    no_consolidation_gate: bool,
    *,
    authority: str | None = None,
) -> bool:
    """Stage 4.5 — pre-push consolidation gate (per new decision doc).

    Returns ``True`` when the push was **held back**: the sticky-failure
    marker is written, stages 5 and 6 are skipped, and the pipeline
    stops with ``EXIT_OK``. Held back is not a failure — the squash
    landed locally and a later run pushes it.
    """
    if no_consolidation_gate:
        return False
    gate_clear, held_back_siblings, ineligible_commits = _run_consolidation_gate(
        worktree_root,
        base,
    )
    surface_failures = _check_mcp_tool_surface(worktree_root, authority or base)
    if gate_clear and not surface_failures:
        return False
    _write_held_back_log(
        worktree_root,
        branch,
        base,
        held_back_siblings,
        ineligible_commits,
        surface_failures,
    )
    _write_sticky_failure_marker(
        worktree_root,
        branch,
        held_back_siblings,
        ineligible_commits,
        surface_failures,
    )
    print(
        f"[merge_to_main] push held back: pre-push consolidation gate "
        f"(siblings={len(held_back_siblings)}, "
        f"ineligible={len(ineligible_commits)}, "
        f"surface={len(surface_failures)}); "
        f"see dev-log entry and .review-state.json for details",
        file=sys.stderr,
    )
    return True


def _run_push_stage(
    worktree_root: Path,
    branch: str,
    base: str,
    no_push: bool,
) -> tuple[str, int | None]:
    """Stage 5 — auto-push (skippable via ``--no-push``; spec §4.6).

    Returns ``(push_result, exit_code)``. The exit code is ``None``
    when the push succeeded or was skipped.

    The dev-log entry for a failed push is written here: the entry
    records the push result, and the result is not known to the
    caller any more once the stage has returned.
    """
    if no_push:
        return "skipped", None
    push_rc, _push_stderr = run_push("main")
    if push_rc != 0:
        _write_merge_log(
            worktree_root,
            branch,
            base,
            push_result="diverged",
            cleanup_performed=False,
            outcome="push_failed",
        )
        return "diverged", EXIT_PUSH_DIVERGENCE
    return ("ok" if _origin_remote_exists() else "no_remote"), None


def _clear_review_state_for_cleanup(worktree_root: Path) -> None:
    """Take the review state off the worktree so stage 6 can see it clean.

    Stage 6 removes the worktree through ``prune-merged``, whose dirty
    guard runs ``git status --short`` and counts **untracked** files.
    The review state is untracked files in the worktree root -- the
    state file, the lock :func:`write_review_state` creates beside it,
    and the temp file an interrupted write would have left -- and no
    Bodai repository ignores those names. So a worktree this pipeline
    has just reviewed reads as ``dirty``, ``_prune_candidate_for``
    drops it, the CLI's ``--path`` branch exits 1 because the named
    worktree still exists and was not removed, and the merge ends at
    ``EXIT_CLEANUP_FAILURE`` with the worktree and its ephemeral branch
    still on disk. That is every merge with ``review_mode != "none"``.

    Removing the files here is the fix. The alternative the review
    names -- passing ``--include-dirty`` -- would withdraw the dirty
    guard for this worktree, and that guard is what stops a sweep from
    deleting uncommitted work. A review state being on disk is not a
    reason to remove that protection.

    **The rotation does not lose a round on the path that matters.**
    The state is read by the next round on this worktree, and the next
    round is stage 2, which runs before stage 6. On the path where the
    cleanup succeeds the worktree itself is removed, so the cursor was
    never going to outlive this call.

    **The one case that costs something is a cleanup that FAILS.** The
    worktree then survives without its state, and a later round on it
    reads nothing and starts at the head of the pool instead of
    advancing. That is a rotation reset, not a wrong generalist. The
    alternative -- putting the files back -- would re-dirty the very
    worktree stage 6 has to see clean on its next attempt, so the
    reset is the cheaper of the two.
    """
    state_path = worktree_root / REVIEW_STATE_FILENAME
    for leftover in (
        state_path,
        worktree_root / REVIEW_STATE_LOCK_FILENAME,
        state_path.with_suffix(".json.tmp"),
    ):
        try:
            leftover.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            # The merge has already landed and pushed. Failing here
            # would turn a cleanup problem into a failed merge, so the
            # removal is best-effort and says what it could not do --
            # prune-merged will then refuse the worktree and stage 6
            # will report the CLI's own reason, which is the honest
            # outcome.
            print(
                f"[merge_to_main] could not remove {leftover.name} before "
                f"cleanup ({exc!r}); prune-merged may refuse the worktree "
                "as dirty",
                file=sys.stderr,
            )


def _run_cleanup_stage(
    worktree_root: Path,
    branch: str,
    base: str,
    push_result: str,
    no_cleanup: bool,
    held_back: bool,
) -> tuple[bool, int | None]:
    """Stage 6 — cleanup (skippable via ``--no-cleanup``; spec REQ-012).

    Returns ``(cleanup_performed, exit_code)``. The exit code is
    ``None`` when the cleanup ran clean or was skipped.

    ALSO skipped when the consolidation gate held back (stage 4.5):
    the branch and worktree must remain until the push lands;
    otherwise the squash-commit gets orphaned.
    """
    if no_cleanup or held_back:
        return False, None
    # The review state this run wrote is untracked, and prune-merged's
    # dirty guard counts untracked files: without this the worktree the
    # pipeline just merged reads as dirty and is never removed.
    _clear_review_state_for_cleanup(worktree_root)
    cleanup_rc, cleanup_stderr = _run_cleanup(worktree_root)
    if cleanup_rc != 0:
        # The REASON reaches the operator. Exit 5 says "the cleanup
        # did not happen"; without the reason it is a code to look
        # up rather than a diagnosis. The CLI's own diagnostic is
        # on stderr, and it is the only place it exists.
        if cleanup_stderr.strip():
            print(cleanup_stderr.rstrip(), file=sys.stderr)
        else:
            print(
                "[merge_to_main] cleanup failed with no diagnostic "
                "(prune-merged exited non-zero and said nothing)",
                file=sys.stderr,
            )
        _write_merge_log(
            worktree_root,
            branch,
            base,
            push_result=push_result,
            cleanup_performed=False,
            outcome="cleanup_failed",
            cleanup_error=_one_line_reason(cleanup_stderr),
        )
        return False, EXIT_CLEANUP_FAILURE
    return True, None


class PipelineOutcome(TypedDict):
    """What the pipeline did, in more detail than the exit code carries.

    The exit code alone cannot distinguish a clean run from a run whose
    pre-push consolidation gate held the push back: both return
    ``EXIT_OK``. A caller that reports per-stage outcomes — the MCP
    tool — needs the difference, and reading it back out of a state
    file nothing writes is not a way to learn it.
    """

    exit_code: int
    consolidation_held_back: bool
    push_result: str
    cleanup_performed: bool
    reason: str | None
    review_note: str | None
    """The note a merge that landed on a partial review carries.

    A merge that reached its quorum with one reviewer never reached is
    a two-reviewer merge, and the operator's record must not read it as
    a full three-reviewer approval. The note names the reviewer that
    was not reached and carries the per-reviewer verdicts.
    """
    """Why the pipeline stopped, when it stopped with a failure.

    The exit code says *which* stage failed; it cannot say why. A
    stage-4 refusal in particular is something the operator has to act
    on — a base that is not a branch, a conflict, a dirty shared
    checkout — and "exit 3" alone says none of that. The reason is
    printed on the CLI, and carried here so the MCP surface can report
    it too.

    Carried for the stages whose failure is the operator's to act on:
    stage 2 (the ensemble review — the reason says whether the review
    was rejected or never arrived, and carries the per-reviewer
    verdicts), stage 3 (the execution-index check, whose reason names
    the remediation, and the quality gate) and stage 4 (the landing).
    ``None`` for the stages that deliver their own diagnostics
    elsewhere — stages 5 and 6 print their own.
    """


def _pipeline_outcome(
    exit_code: int,
    *,
    held_back: bool = False,
    push_result: str = "not_reached",
    cleanup_performed: bool = False,
    reason: str | None = None,
    review_note: str | None = None,
) -> PipelineOutcome:
    """Build a :class:`PipelineOutcome` for one pipeline exit."""
    return {
        "exit_code": exit_code,
        "consolidation_held_back": held_back,
        "push_result": push_result,
        "cleanup_performed": cleanup_performed,
        "reason": reason,
        "review_note": review_note,
    }


def run_pipeline_detailed(
    worktree_root: Path,
    *,
    branch: str | None = None,
    review_mode: str = "default",
    no_push: bool = False,
    no_cleanup: bool = False,
    base: str | None = None,
    no_consolidation_gate: bool = False,
    no_crackerjack: bool = False,
) -> PipelineOutcome:
    """End-to-end merge-to-main pipeline (spec §4.4 stages 2-6).

    Composes the existing ``run_review`` / ``aggregate_verdicts`` /
    ``run_crackerjack_gate`` helpers with the new
    ``run_squash_merge`` / ``run_push`` / ``_run_cleanup`` helpers.
    Returns a :class:`PipelineOutcome` whose ``exit_code`` is one of the
    spec §4.1 ``EXIT_*`` codes:

    - ``EXIT_OK = 0`` — full success.
    - ``EXIT_REVIEW_FAILURE = 1`` — ensemble review returned
      ``iterate`` or ``block`` (no progress made).
    - ``EXIT_CRACKERJACK_FAILURE = 2`` — ``crackerjack run -v`` non-zero.
    - ``EXIT_REBASE_CONFLICT = 3`` — stage 4 rebase / squash failed.
    - ``EXIT_PUSH_DIVERGENCE = 4`` — ``git push origin main`` non-FF.
    - ``EXIT_CLEANUP_FAILURE = 5`` — ``prune-merged`` refused.
    - ``EXIT_REVIEW_UNAVAILABLE = 6`` — the ensemble review could not
      be completed (no reviewer was asked, or a reply could not be
      read) and the quorum was not reached. An unreachable reviewer
      alone does not stop a merge: two passes reach the quorum.
    - ``EXIT_FORMATTER_DRIFT = 8`` — the gate's formatters would rewrite
      tracked files, so stage 4's rebase would refuse the dirty tree.

    ``review_mode`` selects the stage-2 behavior:

    - ``"default"`` (or any other value): invoke the 3-agent ensemble
      via ``run_review`` + ``aggregate_verdicts``.
    - ``"none"``: skip stage 2 entirely (user responsibility; explicit
      opt-in required per the slash-command contract).
    - ``"quick"``: treated as ``"default"`` in v1 — a future spec
      revision will distinguish (smaller pool, no code-quality
      specialist).

    The remaining fields say what the exit code cannot: whether the
    consolidation gate held the push back (also ``EXIT_OK``), what the
    push stage did (``"ok"``, ``"no_remote"``, ``"skipped"``,
    ``"diverged"``), and whether the worktree was pruned.
    """
    base = _resolve_base(base, worktree_root)
    # The base must name a real local branch: stage 4 checks it out in
    # the main checkout to land the squash-merge, and `git checkout
    # origin/main` would leave a detached HEAD — the commit would land
    # on a floating ref, `main` would never move, and stage 5 would
    # push a `main` that does not contain the work.
    base = _resolve_local_branch(base, worktree_root)
    branch = _resolve_branch(worktree_root, branch)

    # Stage 2 — ensemble review (REQ-004).
    #
    # The pre-flight asks whether the merge would change anything at all.
    # A branch whose content already reached `base` by another route --
    # a squash merge, or a sibling branch landing the same work -- would
    # otherwise send three specialist reviewers (roughly $45, forty
    # minutes) to re-derive findings about code that is already on the
    # base. The probe costs one git command and no tokens.
    #
    # `None` from the probe means it could not answer, and a probe that
    # cannot tell is a reason to proceed with the review, not to skip
    # it. Only a definitive "nothing would change" skips the stage.
    if review_mode != "none":
        would_change = _merge_would_change_anything(
            _find_main_checkout_path(worktree_root) or worktree_root, base, branch
        )
        if would_change is False:
            print(
                f"[merge_to_main] {branch} is already on {base}: the merge would "
                "change nothing, so the review was not dispatched",
                file=sys.stderr,
            )
            return _pipeline_outcome(
                EXIT_NOTHING_TO_LAND,
                reason=(
                    f"{branch} is already on {base}; the merge would change no "
                    "files, so there was nothing to review or land"
                ),
            )

    # Pre-flight — gate formatter drift (before the review is spent).
    #
    # Stage 3's fast hooks write to the tracked files they check and
    # stage 4 rebases without an autostash. Any file committed in a form
    # the gate's formatters would change leaves the tree dirty, so the
    # rebase refuses it -- on this merge and on every later one. Catch it
    # here, before the ensemble review spends its turns on a branch that
    # cannot land as committed.
    drift_reason = _run_formatter_drift_preflight(worktree_root)
    if drift_reason is not None:
        return _pipeline_outcome(EXIT_FORMATTER_DRIFT, reason=drift_reason)

    review_rc, review_reason, review_note = _run_review_stage(
        worktree_root, branch, base, review_mode
    )
    review_summary = (
        _review_summary_from_state(worktree_root) if review_mode != "none" else None
    )
    if review_rc is not None:
        # A merge that stopped at stage 2 leaves the same durable record
        # as one that landed: the review's dispatch count and wall-clock
        # belong in the audit trail whichever way the verdict went.
        _write_merge_log(
            worktree_root,
            branch,
            base,
            push_result="not_reached",
            cleanup_performed=False,
            outcome="review_failed",
            review_note=review_reason,
            review_summary=review_summary,
        )
        return _pipeline_outcome(review_rc, reason=review_reason)

    # Stage 3 — crackerjack gate (REQ-013).
    crackerjack_rc, crackerjack_reason = _run_crackerjack_stage(
        worktree_root, base, no_crackerjack
    )
    if crackerjack_rc is not None:
        # The reason travels with the outcome, not only to stderr: the
        # MCP surface cannot read stderr, and "exit 2" on its own says
        # nothing about which check refused the merge. The
        # execution-index failure is the one this stage exists for, and
        # its reason names the remediation.
        return _pipeline_outcome(crackerjack_rc, reason=crackerjack_reason)

    # The authority the surface check judges against: the tip of the
    # protected branch as it stands *before* this pipeline's squash
    # commit lands on it. Captured here, before stage 4 moves anything,
    # so the branch under review cannot choose it.
    authority = _git_output(worktree_root, ["rev-parse", base])

    # Stage 4 — squash-merge (spec §4.5).
    squash_rc, squash_stderr = run_squash_merge(worktree_root, base, branch)
    if squash_rc != 0:
        # EXIT_REBASE_CONFLICT typically
        #
        # The reason is printed, not just returned: the stage-4 failure
        # is the one an operator has to act on (a base that is not a
        # branch, a conflict, a dirty shared checkout), and the exit
        # code alone says none of that. Stage 3 carries its reason the
        # same way.
        if squash_stderr:
            print(f"[merge_to_main] {squash_stderr}", file=sys.stderr)
        return _pipeline_outcome(squash_rc, reason=squash_stderr or None)

    # Stage 4.5 — pre-push consolidation gate (per new decision doc).
    # Held back = sticky-failure marker, stage 6 skipped, EXIT_OK.
    held_back = _run_consolidation_stage(
        worktree_root,
        branch,
        base,
        no_consolidation_gate,
        authority=authority,
    )
    if held_back:
        return _pipeline_outcome(EXIT_OK, held_back=True)

    # Stage 5 — auto-push (skippable via --no-push; spec §4.6).
    push_result, push_rc = _run_push_stage(worktree_root, branch, base, no_push)
    if push_rc is not None:
        return _pipeline_outcome(push_rc, push_result=push_result)

    # Stage 6 — cleanup (skippable via --no-cleanup; spec REQ-012).
    cleanup_performed, cleanup_rc = _run_cleanup_stage(
        worktree_root,
        branch,
        base,
        push_result,
        no_cleanup,
        held_back,
    )
    if cleanup_rc is not None:
        return _pipeline_outcome(cleanup_rc, push_result=push_result)

    _write_merge_log(
        worktree_root,
        branch,
        base,
        push_result=push_result,
        cleanup_performed=cleanup_performed,
        outcome="merged",
        review_note=review_note,
        review_summary=review_summary,
    )
    return _pipeline_outcome(
        EXIT_OK,
        push_result=push_result,
        cleanup_performed=cleanup_performed,
        review_note=review_note,
    )


def run_pipeline(
    worktree_root: Path,
    *,
    branch: str | None = None,
    review_mode: str = "default",
    no_push: bool = False,
    no_cleanup: bool = False,
    base: str | None = None,
    no_consolidation_gate: bool = False,
    no_crackerjack: bool = False,
) -> int:
    """End-to-end merge-to-main pipeline (spec §4.4 stages 2-6).

    The exit-code-only view of the pipeline. See
    :func:`run_pipeline_detailed` for the outcome fields the exit code
    cannot carry — notably the consolidation gate's hold-back, which
    also returns ``EXIT_OK``.
    """
    outcome = run_pipeline_detailed(
        worktree_root,
        branch=branch,
        review_mode=review_mode,
        no_push=no_push,
        no_cleanup=no_cleanup,
        base=base,
        no_consolidation_gate=no_consolidation_gate,
        no_crackerjack=no_crackerjack,
    )
    return outcome["exit_code"]


def _build_arg_parser() -> argparse.ArgumentParser:
    """Build the ``__main__`` argument parser.

    Args:

    - ``--branch <name>`` — ephemeral branch to merge (default: current branch).
    - ``--review <mode>`` — ``default`` (3-agent ensemble), ``quick``
      (alias for default in v1), ``none`` (skip review; user opt-in).
    - ``--no-push`` — skip stage 5.
    - ``--no-cleanup`` — skip stage 6.
    - ``--from <base>`` — override rebase base (default: ``origin/main``,
      else ``main``).
    """
    parser = argparse.ArgumentParser(
        prog="python -m mahavishnu.core.merge_to_main",
        description=(
            "End-to-end merge-to-main pipeline (stages 2-6 of the "
            "trunk-based agent-review workflow per spec §4.4)."
        ),
    )
    parser.add_argument(
        "--branch",
        default=None,
        help="ephemeral branch to merge (default: current branch of cwd)",
    )
    parser.add_argument(
        "--review",
        choices=("quick", "default", "none"),
        default="default",
        help="stage-2 review mode: default|quick|none (default: default)",
    )
    parser.add_argument(
        "--no-push",
        action="store_true",
        help="skip stage 5 (default: push to origin/main)",
    )
    parser.add_argument(
        "--no-consolidation-gate",
        action="store_true",
        help=(
            "skip stage 4.5 pre-push consolidation gate (default: gate "
            "runs between squash-merge and push; held back writes a "
            "sticky-failure marker and skips stage 6)"
        ),
    )
    parser.add_argument(
        "--no-cleanup",
        action="store_true",
        help="skip stage 6 (default: prune the merged worktree)",
    )
    parser.add_argument(
        "--no-crackerjack",
        action="store_true",
        help=(
            "skip stage 3 crackerjack gate (operator-approved bypass; "
            "logged in dev-log per docs/decisions/2026-10-14-fast-hooks-vs-comprehensive.md). "
            "The stage's execution-index drift check still runs."
        ),
    )
    parser.add_argument(
        "--from",
        dest="base",
        default=None,
        help=(
            "rebase base override (default: origin/main if remote exists, else "
            "main; a remote-tracking ref resolves to its local branch so the "
            "squash-merge lands on a real branch)"
        ),
    )
    return parser


def main() -> int:
    """``__main__`` entry point — argparse + ``run_pipeline`` invocation.

    Per spec §4.4 demonstrable check: ``python -m
    mahavishnu.core.merge_to_main --help`` (smoke) shows the arg
    parser; ``--branch <name>`` triggers the full pipeline against
    the worktree at ``Path.cwd()``. Exit code propagates verbatim
    from ``run_pipeline`` (spec §4.1 outputs).
    """
    parser = _build_arg_parser()
    args = parser.parse_args()
    # The CLI is a process entry point, so this is where the log level is
    # set: the dispatcher logs the verdict source and the worktree it ran
    # in through the stdlib logger, and the root logger's WARNING default
    # dropped every INFO line (the counter was recorded nowhere). An
    # existing handler (a test harness, oneiric's basicConfig) is left
    # alone -- basicConfig is a no-op when one is installed.
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    return run_pipeline(
        Path.cwd(),
        branch=args.branch,
        review_mode=args.review,
        no_push=args.no_push,
        no_cleanup=args.no_cleanup,
        base=args.base,
        no_consolidation_gate=args.no_consolidation_gate,
        no_crackerjack=args.no_crackerjack,
    )


if __name__ == "__main__":
    sys.exit(main())
