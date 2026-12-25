"""Workflow outcome tools — read-back-and-validate plus on-demand stage run."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import msgspec
from oneiric.core.logging import get_logger

from mahavishnu.core import substrate  # req: REQ-SUBSTR-001
from mahavishnu.core.models.persistence import WorkflowOutcome
from mahavishnu.core.permissions import Permission
from mahavishnu.core.status import ExecutionLifecycle, outcome_status_for
from mahavishnu.core.workflow.outcome_writer import record_workflow_outcome
from mahavishnu.core.workflow.stages import (
    STAGE_TASK_TIMEOUT_SECONDS,
    StageSpec,
    build_stage_task,
    resolve_stage,
    stage_count,
    workflow_stage_names,
)
from mahavishnu.mcp.auth import require_mcp_auth
from mahavishnu.mcp.tools._workflow_id_guard import validate_workflow_id
from mahavishnu.pools.manager import CallerKind, PoolSelector

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_common.fastmcp import FastMCP

logger = get_logger(__name__)

#: Maximum characters of worker output carried in metadata and the response.
_OUTPUT_PREVIEW_CHARS = 500

#: Maximum characters of explicit input carried in metadata and the response.
_INPUT_PREVIEW_CHARS = 500

#: Pool statuses that mean a pool can accept a stage task.
_ACTIVE_POOL_STATUSES = frozenset({"running", "scaling"})


async def workflow_get_outcome(
    workflow_id: str,
) -> WorkflowOutcome | dict[str, Any] | None:  # req: REQ-SUBSTR-003
    """Read back the persisted WorkflowOutcome via from_dict, validating the payload.

    Returns ``None`` when no record exists at ``workflow-results/{workflow_id}/``.
    Returns ``{"workflow_id": workflow_id, "status": "invalid_workflow_id"}``
    when ``workflow_id`` is rejected by the conservative path-traversal guard
    (mirrors the shared guard in ``mahavishnu.mcp.tools._workflow_id_guard``);
    the substrate is never queried in that case.
    """
    # Path-traversal guard: caller-supplied workflow_id is spliced into
    # ``f"workflow-results/{workflow_id}/"`` below, so reject anything
    # outside the conservative regex BEFORE the substrate read.
    if not validate_workflow_id(workflow_id):
        return {"workflow_id": workflow_id, "status": "invalid_workflow_id"}

    # The substrate is this server's own in-process store, so it is always
    # bound: there is no "substrate missing" state left to keep distinct
    # from "no record". A miss (payload is None) is the only absent-record
    # signal. The module is imported (not the function) so tests can
    # substitute it via `monkeypatch.setattr(
    # "mahavishnu.mcp.tools.workflow_tools.substrate", ...)`.
    payload = await substrate.get(f"workflow-results/{workflow_id}/")
    if payload is None:
        return None
    return msgspec.convert(payload, WorkflowOutcome)  # ty: ignore[invalid-explicit-return]


def _bounded_preview(text: str, limit: int) -> tuple[str, bool]:
    """Return a bounded preview of ``text`` and whether it was truncated."""
    return text[:limit], len(text) > limit


def _stage_pool_error(
    workflow: str,
    stage: StageSpec,
    error_code: str,
    error: str,
) -> dict[str, Any]:
    """Build the structured error for a stage that found no usable pool."""
    return {
        "status": "error",
        "error_code": error_code,
        "error": error,
        "workflow": workflow,
        "stage": stage.name,
        "pool_type": stage.pool_type,
        "worker_type": stage.worker_type,
        "available_stages": workflow_stage_names(workflow),
    }


def _is_stage_error(payload: dict[str, Any]) -> bool:
    """Whether ``payload`` is a structured stage error, not pool info."""
    return payload.get("status") == "error" and "error_code" in payload


def _validate_parent_workflow_id(
    workflow: str,
    stage: StageSpec,
    parent_workflow_id: str | None,
) -> dict[str, Any] | None:
    """Reject an unsafe ``parent_workflow_id`` before any dispatch."""
    if parent_workflow_id is None or validate_workflow_id(parent_workflow_id):
        return None
    return {
        "status": "error",
        "error_code": "invalid_parent_workflow_id",
        "error": (
            f"parent_workflow_id {parent_workflow_id!r} is not a valid workflow id"
        ),
        "workflow": workflow,
        "stage": stage.name,
        "available_stages": workflow_stage_names(workflow),
    }


def _pool_matches_stage(pool: dict[str, Any], stage: StageSpec) -> bool:
    """Whether a registered pool row matches the stage's type and worker."""
    pool_id = pool.get("pool_id")
    return (
        pool.get("pool_type") == stage.pool_type
        and pool.get("worker_type") == stage.worker_type
        and isinstance(pool_id, str)
        and bool(pool_id)
    )


def _pool_is_live(pool: dict[str, Any]) -> bool:
    """Whether a pool row can accept a stage dispatch now.

    A pre-spawned pool needs at least one worker. A one-shot SHELL pool
    (e.g. ``terminal-pax``) launches its worker per task and reports zero
    pre-spawned workers by design, so its active status is enough.
    """
    status = pool.get("status")
    workers = pool.get("workers")
    if not (isinstance(status, str) and status in _ACTIVE_POOL_STATUSES):
        return False
    if pool.get("one_shot") is True:
        return True
    return isinstance(workers, int) and workers > 0


def _select_stage_pool(
    pools: list[dict[str, Any]],
    stage: StageSpec,
) -> dict[str, Any] | None:
    """Return the first live registered pool matching the stage's types."""
    for pool in pools:
        if _pool_matches_stage(pool, stage) and _pool_is_live(pool):
            return pool
    return None


async def _resolve_stage_pool(
    workflow: str,
    stage: StageSpec,
    pool_manager: Any | None,
) -> dict[str, Any]:
    """Return the matching pool info dict, or a structured error dict.

    Selection reads the manager's static registry listing (cached
    status and worker count, no per-pool probe), filters to pools
    matching ``pool_type`` and ``worker_type``, then keeps only pools
    the server's ADR-014 pin policy allows a caller to choose. A live
    pool (active status, at least one worker) is required; a missing,
    disallowed or unhealthy candidate is a structured error and nothing
    is dispatched.
    """
    if pool_manager is None:
        return _stage_pool_error(
            workflow,
            stage,
            "pool_manager_unavailable",
            (
                f"Cannot dispatch stage {stage.name!r}: no pool manager is "
                f"configured for pool_type={stage.pool_type!r}, "
                f"worker_type={stage.worker_type!r}"
            ),
        )
    try:
        pools = pool_manager.list_pool_registrations()
        matching = [pool for pool in pools if _pool_matches_stage(pool, stage)]
        allowed = [
            pool
            for pool in matching
            if pool_manager.is_pool_pinnable(str(pool["pool_id"]))
        ]
    except Exception as exc:  # pool listing is a boundary; fail structured
        logger.exception("workflow_stage_pool_lookup_failed")
        return _stage_pool_error(
            workflow,
            stage,
            "pool_lookup_failed",
            (
                f"Cannot dispatch stage {stage.name!r}: listing pools for "
                f"pool_type={stage.pool_type!r}, "
                f"worker_type={stage.worker_type!r} failed: {exc}"
            ),
        )
    if not matching:
        return _stage_pool_error(
            workflow,
            stage,
            "no_matching_pool",
            (
                f"No registered pool matches stage {stage.name!r}: needs "
                f"pool_type={stage.pool_type!r}, "
                f"worker_type={stage.worker_type!r}; nothing was dispatched"
            ),
        )
    if not allowed:
        return _stage_pool_error(
            workflow,
            stage,
            "pool_not_allowed",
            (
                f"Stage {stage.name!r} targets a pool that the server's "
                f"pin policy does not allow choosing "
                f"(pools.caller_pool_allowlist or "
                f"MAHAVISHNU_PEER_AFFINITY_ALLOWLIST): "
                f"pool_type={stage.pool_type!r}, "
                f"worker_type={stage.worker_type!r}; nothing was dispatched"
            ),
        )
    pool_info = _select_stage_pool(allowed, stage)
    if pool_info is None:
        candidates = ", ".join(
            f"{pool['pool_id']} (status={pool.get('status')!r}, "
            f"workers={pool.get('workers')!r})"
            for pool in allowed
        )
        return _stage_pool_error(
            workflow,
            stage,
            "no_healthy_pool",
            (
                f"No live pool matches stage {stage.name!r} "
                f"(pool_type={stage.pool_type!r}, "
                f"worker_type={stage.worker_type!r}): {candidates}; "
                "nothing was dispatched"
            ),
        )
    return pool_info


def _stage_metadata(
    *,
    workflow: str,
    stage: StageSpec,
    pool_id: str,
    pool_status: Any,
    result: dict[str, Any],
    parent_workflow_id: str | None,
    input_preview: str,
    output_preview: str,
    dispatch_error: str | None,
) -> dict[str, object]:
    """Build the outcome metadata for one stage attempt."""
    metadata: dict[str, object] = {
        "workflow": workflow,
        "stage": stage.name,
        "stage_index": stage.index,
        "stage_count": stage_count(workflow),
        "input_source": "explicit",
        "input_preview": input_preview,
        "trigger": "on_demand",
        "parent_workflow_id": parent_workflow_id,
        "pool": pool_id,
        "pool_type": stage.pool_type,
        "worker_type": stage.worker_type,
        "output_preview": output_preview,
    }
    if isinstance(pool_status, str):
        metadata["pool_status"] = pool_status
    exit_code = result.get("exit_code")
    if exit_code is not None:
        metadata["exit_code"] = exit_code
    error_text = dispatch_error or result.get("error")
    if isinstance(error_text, str) and error_text:
        metadata["pool_error"] = error_text
    return metadata


def _stage_failure_message(
    workflow: str,
    stage: StageSpec,
    pool_id: str,
    pool_status: Any,
    dispatch_error: str | None,
    result: dict[str, Any],
) -> str | None:
    """Describe a failed stage run, naming stage, pool type and worker type."""
    if pool_status == "completed" and dispatch_error is None:
        return None
    target = (
        f"stage {stage.name!r} of workflow {workflow!r} "
        f"(pool_type={stage.pool_type!r}, worker_type={stage.worker_type!r}, "
        f"pool={pool_id!r})"
    )
    if dispatch_error is not None:
        return f"Dispatch failed for {target}: {dispatch_error}"
    pool_error = result.get("error")
    detail = f": {pool_error}" if isinstance(pool_error, str) and pool_error else ""
    return f"Pool reported status {pool_status!r} for {target}{detail}"


async def _dispatch_and_record(
    *,
    workflow: str,
    stage: StageSpec,
    text: str,
    pool_info: dict[str, Any],
    pool_manager: Any,
    parent_workflow_id: str | None,
) -> dict[str, Any]:
    """Dispatch one task to the selected pool and write one fresh record."""
    pool_id = str(pool_info["pool_id"])
    task = build_stage_task(stage, text)
    started_at = datetime.now(UTC)
    dispatch_error: str | None = None
    result: dict[str, Any] = {}
    try:
        raw_result = await pool_manager.route_task(
            task,
            pool_selector=PoolSelector.AFFINITY,
            pool_affinity=pool_id,
            caller_kind=CallerKind.WORKFLOW,
            estimated_duration_seconds=STAGE_TASK_TIMEOUT_SECONDS,
        )
        if isinstance(raw_result, dict):
            result = raw_result
        else:
            dispatch_error = (
                f"route_task returned {type(raw_result).__name__}, expected dict"
            )
    except Exception as exc:  # dispatch failure is recorded, never a fallback
        logger.exception("workflow_stage_dispatch_failed")
        dispatch_error = str(exc)
    finished_at = datetime.now(UTC)

    pool_status = result.get("status")
    succeeded = pool_status == "completed" and dispatch_error is None
    raw_output = result.get("output")
    output = raw_output if isinstance(raw_output, str) else ""
    output_preview, output_truncated = _bounded_preview(output, _OUTPUT_PREVIEW_CHARS)
    input_preview, input_truncated = _bounded_preview(text, _INPUT_PREVIEW_CHARS)
    attempt_id = uuid4().hex
    metadata = _stage_metadata(
        workflow=workflow,
        stage=stage,
        pool_id=pool_id,
        pool_status=pool_status,
        result=result,
        parent_workflow_id=parent_workflow_id,
        input_preview=input_preview,
        output_preview=output_preview,
        dispatch_error=dispatch_error,
    )
    stage_state = (
        ExecutionLifecycle.COMPLETED if succeeded else ExecutionLifecycle.FAILED
    )
    record_workflow_outcome(
        workflow_id=attempt_id,
        status=outcome_status_for(stage_state),
        started_at=started_at,
        finished_at=finished_at,
        metadata=metadata,
    )
    response: dict[str, Any] = {
        "status": outcome_status_for(stage_state),
        "workflow_id": attempt_id,
        "workflow": workflow,
        "stage": stage.name,
        "stage_index": stage.index,
        "stage_count": stage_count(workflow),
        "pool_id": pool_id,
        "pool_type": stage.pool_type,
        "worker_type": stage.worker_type,
        "input_preview": input_preview,
        "input_truncated": input_truncated,
        "output": output_preview,
        "output_truncated": output_truncated,
    }
    failure = _stage_failure_message(
        workflow, stage, pool_id, pool_status, dispatch_error, result
    )
    if failure is not None:
        response["error"] = failure
    return response


async def workflow_run_stage(
    workflow: str,
    stage: str,
    input: str,
    *,
    pool_manager: Any | None = None,
    parent_workflow_id: str | None = None,
) -> dict[str, Any]:
    """Run one named stage of ``workflow`` with explicit input text.

    Resolves the stage against the table, finds a registered live pool
    whose ``pool_type`` and ``worker_type`` match the stage and that the
    server's ADR-014 pin policy allows choosing, dispatches exactly one
    task through ``PoolManager.route_task`` pinned to that pool, and
    records one new outcome under a fresh id. Validation, policy and
    pool-selection failures return a structured error and dispatch
    nothing; a dispatch is never retried on another stage, pool or
    worker.
    """
    resolved = resolve_stage(workflow, stage, input)
    if not isinstance(resolved, StageSpec):
        return resolved

    guard_error = _validate_parent_workflow_id(workflow, resolved, parent_workflow_id)
    if guard_error is not None:
        return guard_error

    selection = await _resolve_stage_pool(workflow, resolved, pool_manager)
    if _is_stage_error(selection):
        return selection

    return await _dispatch_and_record(
        workflow=workflow,
        stage=resolved,
        text=input,
        pool_info=selection,
        pool_manager=pool_manager,
        parent_workflow_id=parent_workflow_id,
    )


def register_workflow_tools(
    mcp: FastMCP,
    rbac_manager: Any | None = None,
    pool_manager: Any | None = None,
    pool_manager_provider: Callable[[], Any | None] | None = None,
) -> None:
    """Register workflow outcome tools with the FastMCP server.

    ``rbac_manager`` is keyword-friendly and defaults to ``None``; production
    wiring at :func:`mahavishnu.mcp.bootstrap._register_workflow_tools` injects
    the real :class:`~mahavishnu.core.permissions.RBACManager` so the
    :func:`~mahavishnu.mcp.auth.require_mcp_auth` gate is enforced. Tests
    may omit it; the decorator will deny with
    ``error_code == "AUTH_NOT_CONFIGURED"`` rather than silently allow.

    ``pool_manager`` is likewise optional: production wiring resolves the
    server's pool manager through ``pool_manager_provider`` on every call,
    so a pool manager initialized after registration is still visible.
    When no manager is available a stage run returns a structured
    ``pool_manager_unavailable`` error and dispatches nothing.

    Structural C901 suppression: FastMCP's ``@mcp.tool()`` decorator
    requires each tool function to be defined inline so it can introspect
    the function name and signature for the MCP tool schema. The tools
    registered here are intentionally kept inline; the complexity is the
    cost of the FastMCP API contract, not bad code.

    The inner tool functions delegate to the module-level coroutines
    ``workflow_get_outcome`` and ``workflow_run_stage`` so the
    implementations stay testable in isolation without spinning up a
    FastMCP server.
    """

    @mcp.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager, required_permission=Permission.VIEW_WORKFLOW_STATUS
    )
    async def mahavishnu_workflow_get_outcome_tool(
        workflow_id: str,
        user_id: str | None = None,
    ) -> WorkflowOutcome | dict[str, Any] | None:
        """Read back the persisted WorkflowOutcome for ``workflow_id``.

        Returns ``None`` when no record exists. Returns
        ``{"workflow_id": ..., "status": "invalid_workflow_id"}`` when
        the workflow_id is rejected by the path-traversal guard. Validates
        the persisted payload against the substrate ``workflow_outcome``
        schema.

        Auth: requires ``user_id`` with ``VIEW_WORKFLOW_STATUS`` permission
        (mirror of the ``@require_mcp_auth`` contract). Without ``user_id``
        the tool returns ``{"status": "error", "error_code": "AUTH_REQUIRED", ...}``
        before any substrate access.
        """
        return await workflow_get_outcome(workflow_id)

    @mcp.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager, required_permission=Permission.EXECUTE_WORKFLOW
    )
    async def mahavishnu_workflow_run_stage(
        workflow: str,
        stage: str,
        input: str,
        parent_workflow_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Run one named stage of a workflow with explicit input text.

        Resolves ``(workflow, stage)`` from the pilot's stage table
        (``pax-then-local``), finds a live registered pool whose pool
        type and worker type match the stage and that the server's pin
        policy allows choosing, dispatches exactly one task to it, and
        writes one new WorkflowOutcome under a fresh id. An unknown
        workflow or stage, blank input, disallowed or missing matching
        pool, or unhealthy pool returns a structured error and dispatches
        nothing. ``parent_workflow_id`` is validated and carried as
        metadata only; it is never the write key.

        Auth: requires ``user_id`` with ``EXECUTE_WORKFLOW`` permission.
        Without ``user_id`` the tool returns
        ``{"status": "error", "error_code": "AUTH_REQUIRED", ...}``
        before any stage resolution or dispatch.
        """
        manager = (
            pool_manager_provider()
            if pool_manager_provider is not None
            else pool_manager
        )
        return await workflow_run_stage(
            workflow,
            stage,
            input,
            pool_manager=manager,
            parent_workflow_id=parent_workflow_id,
        )
