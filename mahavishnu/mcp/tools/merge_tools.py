"""Merge-pipeline MCP tool — the trunk-based merge cycle, portably.

``mahavishnu_merge_to_main`` runs the per-worktree merge cycle that
``mahavishnu.core.merge_to_main`` implements: ensemble review → crackerjack
gate → squash-merge → pre-push consolidation gate → push → cleanup.

The cycle used to be reachable only from a Claude Code slash command whose
body was documentation over that module. An MCP client in any other harness
could not start it. The orchestration logic already lived in Python; this
module exposes it at the protocol level.

The push stage
--------------

**This tool never pushes.** There is no ``no_push`` parameter to set to
``False`` and no way to ask for the push from a tool call.

The ``@require_mcp_auth`` gate resolves the caller's identity from the
tool-call arguments — the ``user_id`` field is caller-controlled, and
``mahavishnu/mcp/internal_auth.py`` says so explicitly. A client that can
reach the server can therefore claim any registered user id, which means
the RBAC gate is a *naming* mechanism, not a defence. The permission this
tool requires (``Permission.EXECUTE_MERGE_PIPELINE``) documents the
capability; it does not authorise it.

Pushing to ``origin/main`` is outward-facing and hard to reverse, so it
stays on the human-authorised path: the CLI (``python -m
mahavishnu.core.merge_to_main``), which the operator runs from a
terminal. The SessionEnd hook used to be the second one; it stopped
pushing on 2026-11-30 (it passes ``--no-push`` — see
``docs/decisions/2026-10-03-mainautopush.md``), so this tool and the
hook are the two paths that merge without publishing. A parameter that
let an MCP client opt into the push would have turned "the caller says
so" into authorisation.

What the tool does instead is the whole cycle up to the push: the
ensemble review, the quality gate, the squash-merge onto the local base
branch, and the consolidation gate that decides whether a later human-run
push is safe.

The checks are not bypassable either
------------------------------------

The same argument covers the checks on the path to the shared trunk. The
tool has no ``review_mode``, no ``no_crackerjack`` and no
``no_consolidation_gate`` argument: a caller whose ``user_id`` is
forgeable cannot ask for the ensemble review, the quality gate or the
consolidation gate to be skipped, and then land a squash on the shared
local ``main`` without them. They are the operator's to skip, on the
operator's own surface — the CLI. The SessionEnd hook runs every check
too; it only declines the push.

``no_cleanup`` is the one bypass that survives, and it is the harmless
kind: skipping the cleanup leaves the merged worktree and its branch in
place. It cannot make a check stop running.

Honest stage reporting
----------------------

Every stage reports what actually happened. A stage the caller explicitly
opted out of reports ``"skipped"``, never ``"completed"`` — the only one
a caller can reach is the cleanup. The push reports ``"skipped"`` on every
path, because it never runs. A stage an earlier failure kept from running
reports ``"not_reached"``. The consolidation gate that held the push back
reports ``"held_back"``. Reporting a bypassed quality gate as completed
would be the worst thing this module could do: a reader concludes the gate
ran.

The pipeline is synchronous and blocking, so it runs on a worker thread
(``asyncio.to_thread``) rather than on the event loop.

Auth: the tool is gated by :func:`require_mcp_auth` and requires
``Permission.EXECUTE_MERGE_PIPELINE``.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict

import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.exceptions import MCPServerError
from oneiric.core.logging import get_logger

from mahavishnu.core.merge_to_main import (
    EXIT_CLEANUP_FAILURE,
    EXIT_CRACKERJACK_FAILURE,
    EXIT_FORMATTER_DRIFT,
    EXIT_PUSH_DIVERGENCE,
    EXIT_REBASE_CONFLICT,
    EXIT_REVIEW_FAILURE,
    EXIT_REVIEW_UNAVAILABLE,
)
from mahavishnu.core.merge_to_main import run_pipeline_detailed as _run_pipeline
from mahavishnu.core.permissions import Permission
from mahavishnu.mcp.auth import require_mcp_auth

if TYPE_CHECKING:
    from mcp_common.fastmcp import FastMCP

logger = get_logger(__name__)

#: The pipeline's stages, in the order they run.
_STAGES: tuple[str, ...] = (
    "formatter_preflight",
    "review",
    "crackerjack_gate",
    "squash_merge",
    "consolidation_gate",
    "push",
    "cleanup",
)

#: Which stage each non-zero exit code means.
_EXIT_TO_FAILED_STAGE: dict[int, str] = {
    EXIT_FORMATTER_DRIFT: "formatter_preflight",
    EXIT_REVIEW_FAILURE: "review",
    EXIT_REVIEW_UNAVAILABLE: "review",
    EXIT_CRACKERJACK_FAILURE: "crackerjack_gate",
    EXIT_REBASE_CONFLICT: "squash_merge",
    EXIT_PUSH_DIVERGENCE: "push",
    EXIT_CLEANUP_FAILURE: "cleanup",
}

#: Exit code the tool reports when the pipeline raised rather than
#: returning a code. The pipeline's own codes are 0-8.
_EXIT_PIPELINE_RAISED = -1

#: Failures the merge pipeline can raise instead of returning an outcome:
#: subprocess/git I/O (``OSError``/``subprocess.SubprocessError``), a review
#: dispatcher's MCP/HTTP error (``MCPServerError``/``MCPError``/
#: ``httpx.HTTPError``/``ExceptionGroup``), session or thread setup
#: (``RuntimeError``), malformed stage payloads or configuration
#: (``ValueError``/``TypeError``/``LookupError``/``AttributeError``), and a
#: lazy import of an optional stage dependency (``ImportError``). A
#: programming error outside this set propagates.
_PIPELINE_ERRORS: tuple[type[Exception], ...] = (
    MCPServerError,
    MCPError,
    httpx.HTTPError,
    subprocess.SubprocessError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    ImportError,
    ExceptionGroup,
)


# ---------------------------------------------------------------------------
# TypedDicts (no Any in the tool's I/O shape)
# ---------------------------------------------------------------------------


class MergeStageDict(TypedDict):
    """The outcome of one pipeline stage."""

    stage: str
    outcome: str


class MergeResultDict(TypedDict):
    """The tool's return shape.

    ``status`` / ``error`` / ``error_code`` are optional because the
    ``@require_mcp_auth`` gate answers a denied call with exactly those
    three keys. FastMCP projects the returned mapping onto this declared
    schema, so a schema that does not admit them would strip the denial
    envelope and hand the client an empty successful-looking result.
    """

    exit_code: int
    push_skipped: bool
    stages: list[MergeStageDict]
    consolidation_held_back: bool
    worktree_root: str
    branch: str | None
    error: str | None
    review_note: NotRequired[str | None]
    """The note a merge that landed on a partial review carries.

    A merge that reached its quorum with one reviewer never reached is
    a two-reviewer merge. The note names the reviewer that was not
    reached and carries the per-reviewer verdicts, so the surface
    cannot present a partial review as a full three-reviewer approval.
    """
    status: NotRequired[str]
    error_code: NotRequired[str]


# ---------------------------------------------------------------------------
# Leaf logic
# ---------------------------------------------------------------------------


def _build_stages(
    exit_code: int,
    *,
    review_mode: str,
    no_crackerjack: bool,
    no_consolidation_gate: bool,
    no_cleanup: bool,
    consolidation_held_back: bool,
) -> list[MergeStageDict]:
    """Derive each stage's outcome from the pipeline's exit code.

    A stage the caller opted out of reads as ``"skipped"``; a stage an
    earlier failure kept from running reads as ``"not_reached"``; the
    consolidation gate that held the push back reads as ``"held_back"``.
    Only a stage that actually ran and succeeded reads as ``"completed"``.

    The push stage is the exception that proves the rule: it reads as
    ``"skipped"`` on every path, including the failure paths. ``"not_reached"``
    would say the push was prevented by an earlier failure, which is a
    different and weaker claim than the truth — the push is structurally
    unreachable from this tool. The one exception is a pipeline that reports
    the push itself as the failed stage: then a push *was* attempted, and
    saying so is the honest report.

    The bypass arguments mirror the pipeline's own knobs, so this stays a
    faithful model of what the pipeline can produce. Only ``no_cleanup``
    is reachable from the tool: the review, the quality gate and the
    consolidation gate have no argument on the tool's surface, so a
    caller cannot ask for them to be skipped.
    """
    failed_stage = _EXIT_TO_FAILED_STAGE.get(exit_code)
    failed_index = _STAGES.index(failed_stage) if failed_stage is not None else -1
    # The push stage is always bypassed: this tool has no way to ask for
    # it. The push stays on the human-authorised paths.
    bypassed = {
        "formatter_preflight": False,
        "review": review_mode == "none",
        "crackerjack_gate": no_crackerjack,
        "consolidation_gate": no_consolidation_gate,
        "cleanup": no_cleanup,
    }
    if consolidation_held_back:
        # The branch and its worktree must survive until a later run can
        # push, so the cleanup does not happen either.
        bypassed["cleanup"] = True
    stages: list[MergeStageDict] = []
    for index, name in enumerate(_STAGES):
        if failed_stage is not None and name == failed_stage:
            outcome = "failed"
        elif name == "push":
            # Never enabled — see the docstring.
            outcome = "skipped"
        elif failed_stage is not None and index > failed_index:
            outcome = "not_reached"
        elif name == "consolidation_gate" and consolidation_held_back:
            outcome = "held_back"
        elif bypassed.get(name):
            outcome = "skipped"
        else:
            outcome = "completed"
        stages.append({"stage": name, "outcome": outcome})
    return stages


def _log_stages(stages: list[MergeStageDict], exit_code: int) -> None:
    """Emit one structured log line per stage, then a summary line."""
    for stage in stages:
        logger.info(
            "mahavishnu.merge.stage",
            stage=stage["stage"],
            outcome=stage["outcome"],
        )
    logger.info("mahavishnu.merge.cycle", exit_code=exit_code, stage_count=len(stages))


async def run_merge_cycle(
    worktree_root: str,
    branch: str | None = None,
    no_cleanup: bool = False,
    base: str | None = None,
) -> MergeResultDict:
    """Run the merge cycle up to (not including) the push, and describe it.

    Never raises: a pipeline that raises is reported as
    ``exit_code == -1`` with the message in ``error``.

    The review, the quality gate and the consolidation gate are not
    parameters here. They run, always — the same rule that keeps the push
    off this tool applies to every check on the path to the shared
    trunk. ``no_cleanup`` survives because it can only leave *more*
    behind; it cannot skip a check.
    """
    root = Path(worktree_root).expanduser()
    if not root.is_dir():
        return {
            "exit_code": _EXIT_PIPELINE_RAISED,
            "push_skipped": True,
            "stages": [],
            "consolidation_held_back": False,
            "worktree_root": str(root),
            "branch": branch,
            "error": f"worktree_root is not a directory: {root}",
        }

    try:
        outcome = await asyncio.to_thread(
            _run_pipeline,
            root,
            branch=branch,
            # The push is not the tool's to make. See the module docstring.
            no_push=True,
            no_cleanup=no_cleanup,
            base=base,
            # The checks on the path to the shared trunk are not the
            # caller's to skip. The RBAC gate resolves the caller's
            # identity from a caller-supplied argument, so it documents
            # the capability rather than authorising it; a parameter any
            # caller could flip would not be a mitigation.
            review_mode="default",
            no_consolidation_gate=False,
            no_crackerjack=False,
        )
    except _PIPELINE_ERRORS as exc:  # reported as a result, not raised
        logger.warning("merge_to_main: pipeline raised", error=str(exc))
        return {
            "exit_code": _EXIT_PIPELINE_RAISED,
            "push_skipped": True,
            "stages": [],
            "consolidation_held_back": False,
            "worktree_root": str(root),
            "branch": branch,
            "error": str(exc),
        }

    exit_code = outcome["exit_code"]
    held_back = outcome["consolidation_held_back"]
    # The reason the pipeline stopped, when it stopped with a failure.
    # Without it the caller sees "squash_merge failed" and nothing else,
    # which is the same answer it gets for a rebase conflict -- and the
    # two need different things from the operator.
    reason = outcome.get("reason")

    if exit_code != 0 and exit_code not in _EXIT_TO_FAILED_STAGE:
        # The pipeline's exit codes are a closed set (0-8). A code outside
        # it means the pipeline was swapped for something this tool does
        # not understand, so the failing stage cannot be localised. Say
        # that rather than label every stage "completed".
        logger.warning(
            "merge_to_main: unmapped exit code",
            exit_code=exit_code,
        )
        return {
            "exit_code": exit_code,
            "push_skipped": True,
            "stages": [],
            "consolidation_held_back": held_back,
            "worktree_root": str(root),
            "branch": branch,
            "error": (
                f"pipeline returned exit code {exit_code}, which is not one of "
                f"the pipeline's own codes; the failing stage is unknown"
            ),
        }

    stages = _build_stages(
        exit_code,
        # The tool cannot ask for these to be skipped, so the builder
        # always sees them enabled.
        review_mode="default",
        no_crackerjack=False,
        no_consolidation_gate=False,
        no_cleanup=no_cleanup,
        consolidation_held_back=held_back,
    )
    _log_stages(stages, exit_code)
    # Derived from the push stage's own outcome, so the field and the
    # stage list cannot contradict each other.
    push_skipped = True
    for stage in stages:
        if stage["stage"] == "push":
            push_skipped = stage["outcome"] == "skipped"
            break
    return {
        "exit_code": exit_code,
        "push_skipped": push_skipped,
        "stages": stages,
        "consolidation_held_back": held_back,
        "worktree_root": str(root),
        "branch": branch,
        "error": reason,
        # A merge that landed on a partial review says so here. It is
        # not an error -- the merge succeeded on its quorum -- so it
        # does not go in the `error` field.
        "review_note": outcome.get("review_note"),
    }


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register_merge_tools(
    mcp: FastMCP,
    rbac_manager: Any | None = None,
) -> None:
    """Register the merge-pipeline tool with the FastMCP server.

    ``rbac_manager`` defaults to ``None``; production wiring at
    :func:`mahavishnu.mcp.bootstrap._register_merge_tools` injects the real
    :class:`~mahavishnu.core.permissions.RBACManager`. Tests may omit it;
    the decorator denies with ``error_code == "AUTH_NOT_CONFIGURED"``
    (fail-closed).

    Structural C901 suppression: FastMCP's ``@mcp.tool()`` decorator
    requires the tool function to be inline so it can introspect the
    function name + signature for the MCP tool schema.
    """

    @mcp.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=Permission.EXECUTE_MERGE_PIPELINE,
    )
    async def mahavishnu_merge_to_main(
        worktree_root: str,
        branch: str | None = None,
        no_cleanup: bool = False,
        base: str | None = None,
        user_id: str | None = None,
    ) -> MergeResultDict:
        """Run the trunk-based merge cycle for one worktree, minus the push.

        REVIEW → GATE → SQUASH → CONSOLIDATION GATE → (push) → CLEANUP.

        Stage 2 dispatches the 3-agent ensemble review and aggregates the
        verdicts. Stage 3 runs the crackerjack quality gate
        (``crackerjack run -v -f``; never ``-p``). Stage 4 squash-merges
        the worktree's branch onto the base branch. Stage 4.5 is the
        pre-push consolidation gate: it checks co-located worktrees for
        unmerged WIP and holds the push back when it finds any. Stage 6
        prunes the merged worktree.

        **This tool never pushes to ``origin/main``, and it never skips a
        check.** The push stays on the human-authorised path — the CLI
        (``python -m mahavishnu.core.merge_to_main``), run by the
        operator from a terminal. The SessionEnd hook stopped pushing on
        2026-11-30; it merges and stops. The review, the quality gate
        and the consolidation gate are not parameters here either: the
        identity the auth gate reads is caller-supplied, so it documents
        the capability rather than authorising it, and a parameter any
        caller could flip would not be a mitigation.

        Args:
            worktree_root: Absolute path to the worktree holding the branch
                to merge.
            branch: The ephemeral branch to merge. Defaults to the current
                branch of the worktree.
            no_cleanup: Skip stage 6. This is the only bypass left, and
                it can only leave *more* behind — it cannot skip a check.
            base: Override the rebase base. Defaults to ``origin/main`` when
                the remote exists, else ``main``.

        Returns:
            The pipeline's exit code, each stage's outcome, and whether the
            push was skipped. ``exit_code`` is 0 on success, 1-6 for the
            pipeline's own failures (1 review, 2 crackerjack, 3 rebase
            conflict, 4 push divergence, 5 cleanup, 6 review unavailable),
            and -1 when the pipeline raised — the message is in
            ``error``. ``error`` also carries the reason a stage-2,
            stage-3 or stage-4 failure stopped the pipeline (a review
            that could not be completed, a stale execution index, a base
            that is not a branch, a conflict): the exit code says which
            stage failed and nothing about why. A review-stage reason
            carries the per-reviewer verdicts and their notes wherever
            reviewers were dispatched, because the console's copy is not
            reachable from here. Code 6 means the ensemble review could
            not be completed — no reviewer was asked, or a reply could
            not be read — AND the quorum was not reached. An unreachable
            reviewer alone does not stop a merge: two passes reach the
            quorum and the merge proceeds on them. A reply that could
            not be read DOES stop the merge: a reviewer that answered
            and whose answer is unknown might have objected. So does a
            reviewer that ran without the isolated checkout it was
            asked for: that review ran in the shared checkout and was
            thrown away, and two passes cannot buy a merge over it.
            Code 6 is distinct from code 1, which means the review
            completed and did not approve the change.

            ``review_note`` carries the note of a merge that landed on
            a partial review: the quorum was reached, but one reviewer
            was never reached, and the note names which one and why.
            It is not an error — the merge succeeded on its quorum.

            A stage an earlier failure kept from running reports
            ``"not_reached"``, the push reports ``"skipped"`` on every
            path, and the consolidation gate reports ``"held_back"`` when
            it held the push back (which still exits 0, because the squash
            landed).

        Auth: requires ``user_id`` with ``EXECUTE_MERGE_PIPELINE``
        permission. Note that the identity is caller-supplied, so this
        permission documents the capability rather than authorising it —
        which is why the push is not reachable from here at all.
        """
        # req: REQ-SLASHCMD-004
        return await run_merge_cycle(
            worktree_root=worktree_root,
            branch=branch,
            no_cleanup=no_cleanup,
            base=base,
        )


__all__ = [
    "MergeResultDict",
    "MergeStageDict",
    "register_merge_tools",
    "run_merge_cycle",
]
