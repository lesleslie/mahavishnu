"""Verify the ``mahavishnu_merge_to_main`` MCP tool.

The merge cycle lives in ``mahavishnu.core.merge_to_main.run_pipeline_detailed``;
this tool exposes it at the protocol level so a client in any harness can
start it. The tests pin the contract that matters most:

* **The tool never pushes.** The ``@require_mcp_auth`` gate resolves the
  caller's identity from a caller-controlled ``user_id`` argument, so it
  documents the capability rather than authorising it. A push to
  ``origin/main`` is therefore not reachable from a tool call at all —
  there is no parameter that turns it on.
* **A stage that was opted out of reports ``skipped``, never
  ``completed``.** A quality gate that never ran must not read as one
  that passed.
* The pipeline's exit code reaches the caller unchanged.
* A pipeline that *raises* is reported, not propagated.
"""

from __future__ import annotations

import inspect
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

from fastmcp import FastMCP
import pytest

from mahavishnu.core.merge_to_main import (
    EXIT_CLEANUP_FAILURE,
    EXIT_CRACKERJACK_FAILURE,
    EXIT_OK,
    EXIT_PUSH_DIVERGENCE,
    EXIT_REBASE_CONFLICT,
    EXIT_REVIEW_FAILURE,
)
from mahavishnu.core.permissions import Permission
from mahavishnu.mcp.tools import merge_tools
from mahavishnu.mcp.tools.merge_tools import register_merge_tools

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit

_EXPECTED_TOOLS = {"mahavishnu_merge_to_main"}


def _fake_rbac_manager(*, allow: bool = True) -> Any:
    """Return a fake RBAC manager that allows (or denies) all checks."""
    rbac = MagicMock()
    rbac.check_permission = AsyncMock(return_value=allow)
    return rbac


def _outcome(
    exit_code: int = EXIT_OK,
    *,
    held_back: bool = False,
    push_result: str = "skipped",
    cleanup_performed: bool = True,
    reason: str | None = None,
    review_note: str | None = None,
) -> dict[str, Any]:
    """Build the pipeline outcome the tool consumes."""
    return {
        "exit_code": exit_code,
        "consolidation_held_back": held_back,
        "push_result": push_result,
        "cleanup_performed": cleanup_performed,
        "reason": reason,
        "review_note": review_note,
    }


def _spy_pipeline(monkeypatch: pytest.MonkeyPatch, result: Any) -> MagicMock:
    """Replace the pipeline with a spy that returns (or raises) ``result``."""
    spy = MagicMock()
    if isinstance(result, Exception):
        spy.side_effect = result
    else:
        spy.return_value = result
    monkeypatch.setattr(merge_tools, "_run_pipeline", spy)
    return spy


# ---------------------------------------------------------------------------
# Leaf-logic tests (no FastMCP layer)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_merge_to_main_always_runs_the_pipeline_with_no_push(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The pipeline is always called with ``no_push=True``.

    There is no caller-facing switch: the push is not the tool's to make.
    """
    spy = _spy_pipeline(monkeypatch, _outcome())

    await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    _args, kwargs = spy.call_args
    assert kwargs["no_push"] is True


@pytest.mark.asyncio
async def test_the_tool_exposes_no_bypass_parameter(
    tmp_path: Path,
) -> None:
    """The registered tool's signature carries no bypass argument.

    A ``no_push`` that could be set to ``False`` would hand the push to
    whoever calls the tool. The same argument covers the checks on the
    path to the shared trunk: the identity the auth gate reads is
    caller-supplied, so it documents the capability rather than
    authorising it, and a parameter any caller could flip would not be a
    mitigation. A caller that could ask for the quality gate to be
    skipped could then land a squash on the shared local ``main`` without
    it.

    The capability is deliberately absent from the surface, not merely
    defaulted.
    """
    mcp = FastMCP(name="test-merge-tools-signature")
    register_merge_tools(mcp, rbac_manager=_fake_rbac_manager())
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_merge_to_main"
    )

    properties = tool.parameters["properties"]
    for name in (
        "no_push",
        "no_crackerjack",
        "no_consolidation_gate",
        "review_mode",
    ):
        assert name not in properties, f"the tool still exposes {name}"
    assert "no_cleanup" in properties


@pytest.mark.asyncio
async def test_merge_to_main_propagates_exit_code(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The pipeline's exit code reaches the caller unchanged."""
    _spy_pipeline(monkeypatch, _outcome(EXIT_CRACKERJACK_FAILURE))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    assert result["exit_code"] == EXIT_CRACKERJACK_FAILURE
    assert result["error"] is None


@pytest.mark.asyncio
async def test_merge_to_main_reports_why_the_pipeline_stopped(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The reason the pipeline stopped reaches the caller.

    The exit code says which stage failed and nothing about why. A
    stage-4 refusal is something the operator has to act on -- a base
    that is not a branch, a conflict, a dirty shared checkout -- and
    without the reason the caller cannot tell it apart from any other
    squash-merge failure.
    """
    _spy_pipeline(
        monkeypatch,
        _outcome(
            EXIT_REBASE_CONFLICT,
            reason="the merge base 'refs/tags/v1' does not leave the checkout on a branch",
        ),
    )

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    assert result["exit_code"] == EXIT_REBASE_CONFLICT
    assert "does not leave the checkout on a branch" in (result["error"] or "")


@pytest.mark.asyncio
async def test_merge_to_main_reports_why_the_quality_gate_stopped(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A stage-3 refusal carries its reason to the caller too.

    The stale execution index is the failure the merge stage exists to
    catch, and the caller is an MCP client that sees the exit code and
    nothing else. Without the reason the client sees "exit 2", which is
    the same answer it gets for a lint error -- and it cannot tell a
    stale document from a style violation.
    """
    _spy_pipeline(
        monkeypatch,
        _outcome(
            EXIT_CRACKERJACK_FAILURE,
            reason=(
                "execution index: docs/plans/EXECUTION_INDEX.md is stale. "
                "Run python scripts/regenerate_execution_index.py"
            ),
        ),
    )

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    assert result["exit_code"] == EXIT_CRACKERJACK_FAILURE
    assert "is stale" in (result["error"] or "")
    assert "regenerate_execution_index.py" in (result["error"] or "")


@pytest.mark.asyncio
async def test_a_partial_review_reaches_the_caller_as_a_note(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A merge that landed on two reviewers says so, and not as an error.

    The quorum was reached, so the merge succeeded -- there is no
    error. But one reviewer was never reached, and the caller must not
    read a two-reviewer merge as a full three-reviewer approval, so
    the note travels on its own key.
    """
    _spy_pipeline(
        monkeypatch,
        _outcome(
            EXIT_OK,
            review_note=(
                "the ensemble review reached its quorum, but one reviewer "
                "was not reached. The per-reviewer verdicts were: "
                "python-pro: pass (ok); performance-review-specialist: "
                "error (the dispatch failed)"
            ),
        ),
    )

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    assert result["exit_code"] == EXIT_OK
    # It is not an error: the merge succeeded on its quorum.
    assert result["error"] is None
    note = result.get("review_note")
    assert note is not None
    assert "reached its quorum" in note
    assert "performance-review-specialist: error" in note


@pytest.mark.asyncio
async def test_merge_to_main_reports_per_stage_outcomes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A failing stage is marked failed and later stages not reached."""
    _spy_pipeline(monkeypatch, _outcome(EXIT_REVIEW_FAILURE))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    outcomes = {entry["stage"]: entry["outcome"] for entry in result["stages"]}
    assert outcomes["review"] == "failed"
    assert outcomes["crackerjack_gate"] == "not_reached"
    assert outcomes["cleanup"] == "not_reached"


@pytest.mark.asyncio
async def test_a_failed_cycle_still_reports_the_push_as_skipped(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An upstream failure must not read as "the push was not skipped".

    The tool cannot push at all, so the push stage is skipped on every
    path. Reporting it as ``not_reached`` after an earlier failure would
    claim that the failure *prevented* a push — a weaker statement, and one
    that leaves an auditor thinking the push was unreachable by accident
    rather than by construction. The stage list and ``push_skipped`` must
    say the same thing on the failure paths too.
    """
    _spy_pipeline(monkeypatch, _outcome(EXIT_REVIEW_FAILURE))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    outcomes = {entry["stage"]: entry["outcome"] for entry in result["stages"]}
    assert result["exit_code"] == EXIT_REVIEW_FAILURE
    assert outcomes["push"] == "skipped"
    assert result["push_skipped"] is True


@pytest.mark.asyncio
async def test_a_push_that_failed_is_reported_as_failed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The one path where the push is not "skipped" is a push that failed.

    This tool never enables the push, so ``EXIT_PUSH_DIVERGENCE`` cannot
    arise from its own calls — but a pipeline that reported it would mean a
    push *was* attempted. Saying "skipped" there would be a lie, and saying
    "skipped" is the whole point of the field.
    """
    _spy_pipeline(monkeypatch, _outcome(EXIT_PUSH_DIVERGENCE))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    outcomes = {entry["stage"]: entry["outcome"] for entry in result["stages"]}
    assert outcomes["push"] == "failed"
    assert result["push_skipped"] is False


@pytest.mark.asyncio
async def test_a_successful_cycle_marks_the_push_skipped(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A green cycle skips the push stage — this tool never pushes."""
    _spy_pipeline(monkeypatch, _outcome())

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    outcomes = {entry["stage"]: entry["outcome"] for entry in result["stages"]}
    assert result["exit_code"] == EXIT_OK
    assert result["push_skipped"] is True
    assert outcomes["push"] == "skipped"
    assert outcomes["review"] == "completed"


def test_the_stage_builder_reports_a_bypassed_stage_as_skipped() -> None:
    """A stage the pipeline skipped must not read as one that ran.

    The pipeline has these knobs; the tool does not expose them. The
    builder still models them, so a report about a pipeline that skipped
    a stage can say the truth about it.
    """
    stages = merge_tools._build_stages(
        EXIT_OK,
        review_mode="none",
        no_crackerjack=True,
        no_consolidation_gate=True,
        no_cleanup=False,
        consolidation_held_back=False,
    )

    outcomes = {entry["stage"]: entry["outcome"] for entry in stages}
    assert outcomes["review"] == "skipped"
    assert outcomes["crackerjack_gate"] == "skipped"
    assert outcomes["consolidation_gate"] == "skipped"
    assert outcomes["cleanup"] == "completed"
    assert outcomes["push"] == "skipped"


@pytest.mark.asyncio
async def test_the_tool_always_runs_the_checks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The pipeline is called with every check enabled.

    The review, the quality gate and the consolidation gate have no
    argument on the tool's surface, so the pipeline cannot be asked to
    skip them.
    """
    spy = _spy_pipeline(monkeypatch, _outcome())

    await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    _args, kwargs = spy.call_args
    assert kwargs["review_mode"] == "default"
    assert kwargs["no_crackerjack"] is False
    assert kwargs["no_consolidation_gate"] is False


@pytest.mark.asyncio
async def test_a_bypassed_cleanup_reads_as_skipped(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """``no_cleanup=True`` means the worktree was not pruned."""
    _spy_pipeline(monkeypatch, _outcome(cleanup_performed=False))

    result = await merge_tools.run_merge_cycle(
        worktree_root=str(tmp_path),
        no_cleanup=True,
    )

    outcomes = {entry["stage"]: entry["outcome"] for entry in result["stages"]}
    assert outcomes["cleanup"] == "skipped"


@pytest.mark.asyncio
async def test_a_held_back_consolidation_gate_is_reported(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A held-back gate reads as ``held_back``, and skips push + cleanup.

    The pipeline exits 0 in this case, so the exit code alone cannot
    distinguish it from a clean run — the stage list has to.
    """
    _spy_pipeline(monkeypatch, _outcome(held_back=True, cleanup_performed=False))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    outcomes = {entry["stage"]: entry["outcome"] for entry in result["stages"]}
    assert result["exit_code"] == EXIT_OK
    assert result["consolidation_held_back"] is True
    assert outcomes["consolidation_gate"] == "held_back"
    assert outcomes["push"] == "skipped"
    assert outcomes["cleanup"] == "skipped"


@pytest.mark.asyncio
async def test_push_skipped_agrees_with_the_push_stage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """``push_skipped`` is derived from the push stage, so they cannot disagree."""
    _spy_pipeline(monkeypatch, _outcome(held_back=True, cleanup_performed=False))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    push_stage = next(entry for entry in result["stages"] if entry["stage"] == "push")
    assert result["push_skipped"] == (push_stage["outcome"] == "skipped")


@pytest.mark.asyncio
async def test_an_unmapped_exit_code_does_not_claim_completed_stages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An exit code outside the pipeline's set is reported, not smoothed over.

    Labelling every stage ``completed`` for a failure the tool cannot
    localise is a false report; the stage list is dropped and the reason
    is in ``error``.
    """
    _spy_pipeline(monkeypatch, _outcome(7))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    assert result["exit_code"] == 7
    assert result["stages"] == []
    assert "7" in (result["error"] or "")


@pytest.mark.asyncio
async def test_a_raising_pipeline_is_reported_not_raised(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A pipeline that raises is reported as exit_code -1 with the message."""
    _spy_pipeline(monkeypatch, RuntimeError("worktree is gone"))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    assert result["exit_code"] == -1
    assert "worktree is gone" in (result["error"] or "")
    assert result["stages"] == []


@pytest.mark.asyncio
async def test_an_unexpected_pipeline_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A programming error outside the pipeline's failure set is not hidden."""
    _spy_pipeline(monkeypatch, ZeroDivisionError("bug"))

    with pytest.raises(ZeroDivisionError, match="bug"):
        await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))


@pytest.mark.asyncio
async def test_a_missing_worktree_root_is_reported(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A path that is not a directory is reported, not raised."""
    spy = _spy_pipeline(monkeypatch, _outcome())

    result = await merge_tools.run_merge_cycle(
        worktree_root=str(tmp_path / "does-not-exist")
    )

    assert result["exit_code"] == -1
    assert "not a directory" in (result["error"] or "")
    spy.assert_not_called()


@pytest.mark.asyncio
async def test_the_pipeline_runs_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """``run_pipeline`` is blocking, so it must not run on the event loop.

    The pipeline is called with ``asyncio.to_thread``; if it ran inline it
    would stall the whole MCP server for the duration of the merge.
    """
    import asyncio

    loop_thread: list[int] = []
    main_thread = __import__("threading").get_ident()

    def blocking_pipeline(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        loop_thread.append(__import__("threading").get_ident())
        return _outcome()

    monkeypatch.setattr(merge_tools, "_run_pipeline", blocking_pipeline)

    await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    assert loop_thread, "the pipeline was never called"
    assert loop_thread[0] != main_thread, (
        "the pipeline must run on a worker thread, not the event loop"
    )
    assert asyncio.get_running_loop() is not None


# ---------------------------------------------------------------------------
# Registration + auth gate
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_registers_the_tool_as_async() -> None:
    """The tool registers on the FastMCP server and is async."""
    mcp = FastMCP(name="test-merge-tools")
    register_merge_tools(mcp)

    tool_names = {t.name for t in await mcp.list_tools()}
    assert not _EXPECTED_TOOLS - tool_names, "the merge tool is missing"

    for name in _EXPECTED_TOOLS:
        tool = next(t for t in await mcp.list_tools() if t.name == name)
        assert inspect.iscoroutinefunction(tool.fn), f"{name} must be async"


@pytest.mark.asyncio
async def test_missing_rbac_manager_is_fail_closed() -> None:
    """No RBAC manager configured is a denial, not an allow."""
    mcp = FastMCP(name="test-merge-tools-auth")
    register_merge_tools(mcp)
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_merge_to_main"
    )

    result = await tool.fn(worktree_root="/tmp", user_id="alice")

    assert result["status"] == "error"
    assert result["error_code"] == "AUTH_NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_missing_user_id_is_denied() -> None:
    """A call with no identity is denied."""
    mcp = FastMCP(name="test-merge-tools-auth")
    register_merge_tools(mcp, rbac_manager=_fake_rbac_manager())
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_merge_to_main"
    )

    result = await tool.fn(worktree_root="/tmp")

    assert result["status"] == "error"
    assert result["error_code"] == "AUTH_REQUIRED"


@pytest.mark.asyncio
async def test_refused_permission_is_denied() -> None:
    """A refused permission check denies the call."""
    mcp = FastMCP(name="test-merge-tools-auth")
    register_merge_tools(mcp, rbac_manager=_fake_rbac_manager(allow=False))
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_merge_to_main"
    )

    result = await tool.fn(worktree_root="/tmp", user_id="mallory")

    assert result["status"] == "error"
    assert result["error_code"] == "PERMISSION_DENIED"


@pytest.mark.asyncio
async def test_the_denial_envelope_survives_the_output_schema() -> None:
    """The denial envelope must reach the client through the MCP surface.

    FastMCP projects a tool's return value onto its declared output
    schema. The auth gate answers a denial with ``status`` / ``error`` /
    ``error_code``, so a schema that does not admit those keys would
    strip the envelope and hand the client an empty successful-looking
    result. This exercises the projection, not ``tool.fn``.
    """
    mcp = FastMCP(name="test-merge-tools-schema")
    register_merge_tools(mcp, rbac_manager=_fake_rbac_manager(allow=False))
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_merge_to_main"
    )

    result = await tool.run({"worktree_root": "/tmp", "user_id": "mallory"})

    structured = result.structured_content
    assert structured is not None
    assert structured.get("error_code") == "PERMISSION_DENIED"
    assert structured.get("status") == "error"


@pytest.mark.asyncio
async def test_the_registered_tool_never_pushes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """End-to-end through the registered tool: the push stays off."""
    spy = _spy_pipeline(monkeypatch, _outcome())

    mcp = FastMCP(name="test-merge-tools-e2e")
    register_merge_tools(mcp, rbac_manager=_fake_rbac_manager())
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_merge_to_main"
    )

    result = await tool.fn(worktree_root=str(tmp_path), user_id="alice")

    _args, kwargs = spy.call_args
    assert kwargs["no_push"] is True
    assert result["push_skipped"] is True


def test_the_exit_code_table_is_stable() -> None:
    """The pipeline's exit codes are what the docstring promises."""
    assert (EXIT_OK, EXIT_REVIEW_FAILURE, EXIT_CRACKERJACK_FAILURE) == (0, 1, 2)
    assert (EXIT_REBASE_CONFLICT, EXIT_PUSH_DIVERGENCE, EXIT_CLEANUP_FAILURE) == (
        3,
        4,
        5,
    )


def test_the_permission_member_exists() -> None:
    """``EXECUTE_MERGE_PIPELINE`` is a registered permission value."""
    assert Permission.EXECUTE_MERGE_PIPELINE == "execute_merge_pipeline"


def test_a_developer_principal_holds_the_merge_permission() -> None:
    """The permission is reachable — a permission no role holds is a dead gate.

    ``admin`` picks up every enum member automatically, but no admin
    principal is registered by default. ``developer`` is the role an
    operator-created principal holds.
    """
    from mahavishnu.core.permissions import RBACManager

    rbac = RBACManager.__new__(RBACManager)
    rbac.config = None
    rbac.users = {}
    rbac.roles = {}
    RBACManager._init_default_roles(rbac)

    developer = rbac.roles["developer"]
    assert Permission.EXECUTE_MERGE_PIPELINE in developer.permissions


@pytest.mark.asyncio
async def test_an_unavailable_review_is_reported_as_a_review_stage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A review that could not be completed is a review-stage failure.

    The exit code is new, and a code the tool does not recognise takes
    its "not one of the pipeline's own codes" branch: every stage is
    reported completed and the failing stage as unknown. That is the
    wrong answer for exactly the case the code exists to make legible.
    """
    from mahavishnu.core.merge_to_main import EXIT_REVIEW_UNAVAILABLE

    _spy_pipeline(monkeypatch, _outcome(EXIT_REVIEW_UNAVAILABLE))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    outcomes = {entry["stage"]: entry["outcome"] for entry in result["stages"]}
    assert result["exit_code"] == EXIT_REVIEW_UNAVAILABLE
    assert outcomes["review"] == "failed"
    assert outcomes["crackerjack_gate"] == "not_reached"


@pytest.mark.asyncio
async def test_formatter_drift_is_reported_as_its_own_stage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A formatter-drift stop belongs to the stage that made the decision."""
    from mahavishnu.core.merge_to_main import EXIT_FORMATTER_DRIFT

    _spy_pipeline(monkeypatch, _outcome(EXIT_FORMATTER_DRIFT))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    outcomes = {entry["stage"]: entry["outcome"] for entry in result["stages"]}
    assert result["exit_code"] == EXIT_FORMATTER_DRIFT
    assert outcomes["formatter_preflight"] == "failed"
    assert outcomes["review"] == "not_reached"
    assert outcomes["crackerjack_gate"] == "not_reached"


@pytest.mark.asyncio
async def test_an_unavailable_review_carries_its_reason(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The reason for the stop reaches this surface.

    The guidance is on stderr, which a tool result cannot carry. The
    caller of the MCP tool reads the result, so the reason has to be
    in the result or the tool says the same thing as every other
    failure.
    """
    from mahavishnu.core.merge_to_main import EXIT_REVIEW_UNAVAILABLE

    reason = "the ensemble review could not be completed"
    _spy_pipeline(monkeypatch, _outcome(EXIT_REVIEW_UNAVAILABLE, reason=reason))

    result = await merge_tools.run_merge_cycle(worktree_root=str(tmp_path))

    assert result["error"] == reason
