"""Workflow execution helpers for MahavishnuApp.

This module holds the workflow orchestration logic that was previously living
directly on `MahavishnuApp`, keeping the composition root focused on wiring.
"""

from __future__ import annotations

import asyncio
from asyncio import Semaphore
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
import logging
import time
from typing import Any
import uuid

import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.exceptions import MCPServerError

from mahavishnu.mcp.error_envelope import McpErrorEnvelope
from monitoring.metrics import (
    mahavishnu_repos_processed_total,
    mahavishnu_workflow_duration_seconds,
    mahavishnu_workflow_stage_duration_seconds,
    mahavishnu_workflow_stages_total,
    mahavishnu_workflows_total,
)

from .adapters_contract.base import ExecutionEnvelope
from .capabilities import _TRACE_ID_ADAPTER, TraceId
from .conductor import StageExecutionError, _dispatch_dag_waves
from .conductor_types import NodeControl, NodeHandle
from .errors import (
    AdapterError,
    ConfigurationError,
    ExternalServiceError,
    MahavishnuError,
    ValidationError,
)
from .metrics_schema import AdapterType, TaskType
from .permissions import Permission
from .repository_surface import validate_path
from .status import (
    ExecutionLifecycle,
    canonical_terminal_state,
    outcome_status_for,
)
from .task_envelope import TaskEnvelope, bounded_routing_type
from .task_router import RoutingStrategy, TaskRouter
from .workflow.outcome_writer import (
    _workflow_outcome_v1_enabled,
    record_workflow_outcome,
)
from .workflow_sequence import (
    LocalEnvelopeSink,
    WorkflowSequence,
    coerce_sequence,
    compile_sequence_dag,
    effective_worker_type,
    resolve_stage_permission,
    sequence_node_prompts,
    stage_node_id,
)

logger = logging.getLogger(__name__)


def _workflow_session_id(workflow_id: str) -> str:
    """The durable session UUID for a workflow, derived from its handle."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"mahavishnu:workflow:{workflow_id}"))


def _set_span_attr(span: Any, key: str, value: Any) -> None:
    """Best-effort span attribute write (``None`` reads as no value)."""
    if span is None:
        return
    attr_value: Any = "" if value is None else value
    if not isinstance(attr_value, (str, int, float, bool)):
        attr_value = str(attr_value)
    try:
        span.set_attribute(key, attr_value)
    except AttributeError, OSError, RuntimeError, TypeError, ValueError:
        return


def _aggregate_exit_codes(results: list[Any]) -> int | None:
    """The workflow exit code from its leg envelopes, when every leg agrees."""
    codes: list[int] = []
    for item in results:
        if not isinstance(item, Mapping):
            continue
        code = item.get("exit_code")
        if isinstance(code, int) and not isinstance(code, bool):
            codes.append(code)
    if not codes:
        return None
    nonzero = next((code for code in codes if code != 0), None)
    if nonzero is not None:
        return nonzero
    if results and len(codes) == len(results):
        return 0
    return None


async def _record_failed_workflow_in_dlq(
    app: Any,
    workflow_id: str,
    task: dict[str, Any],
    repos: list[str],
    error: Exception,
    adapter_name: str,
) -> None:
    """Best-effort DLQ enqueue for a failed workflow execution."""
    from .dlq_integration import enqueue_workflow_failure

    await enqueue_workflow_failure(
        app,
        workflow_id=workflow_id,
        task=task,
        repos=repos,
        error=error,
        adapter_name=adapter_name,
    )


#: Failures the workflow's services and observer hooks can raise: the core
#: error hierarchy, MCP client errors (``MCPServerError`` subclasses and the
#: transport's ``MCPError``), HTTP/socket failures, malformed task/outcome/
#: service records (``ValueError``/``TypeError``/``LookupError``/
#: ``AttributeError``), session/setup ``RuntimeError``, and the
#: ``ExceptionGroup`` an async transport surfaces. A programming error
#: outside this set propagates.
_WORKFLOW_SERVICE_ERRORS: tuple[type[Exception], ...] = (
    MahavishnuError,
    MCPServerError,
    MCPError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    ExceptionGroup,
)

#: What ``record_workflow_outcome`` can raise: ``msgspec.convert`` validates
#: the payload (``msgspec.ValidationError`` is a ``ValueError``) and rejects a
#: bad argument shape (``TypeError``). ``substrate.put`` swallows its own
#: write failures and returns ``False``.
_OUTCOME_WRITE_ERRORS: tuple[type[Exception], ...] = (ValueError, TypeError)


# ---------------------------------------------------------------------------
# Workflow-completion hooks
# ---------------------------------------------------------------------------
#
# A workflow that reaches a terminal status notifies every registered
# hook. The task->workflow edge installs one so a finished workflow's
# OUTCOME is written back to the session-buddy task that dispatched it
# -- the back-link records WHICH workflow a task runs under; the
# write-back records HOW IT WENT. Without the second half a task stays
# ``open`` with a workflow id and no result.
#
# The hook lives in core and the implementation in the MCP layer
# (``mahavishnu/mcp/tools/tasks_handoff.py``) because the session-buddy
# client is an MCP-layer concern: core must not import from ``mcp``.

#: A completion hook: ``(workflow_id, status, outcome) -> awaitable``.
WorkflowCompletionHook = Callable[[str, str, dict[str, Any]], Awaitable[None]]

#: How many per-repo errors a completion outcome carries. The summary
#: written back to a task is bounded, so the list is bounded here too.
_MAX_REPORTED_ERRORS = 5

#: The registered hooks. A list, not a single slot: more than one
#: consumer may want to observe a workflow's terminal status.
_WORKFLOW_COMPLETION_HOOKS: list[WorkflowCompletionHook] = []


def register_workflow_completion_hook(hook: WorkflowCompletionHook) -> None:
    """Register a hook to run when a workflow reaches a terminal status.

    Idempotent: registering the same hook twice registers it once, so a
    server that re-registers its tools does not double-notify.
    """
    if hook not in _WORKFLOW_COMPLETION_HOOKS:
        _WORKFLOW_COMPLETION_HOOKS.append(hook)


async def notify_workflow_completion(
    workflow_id: str,
    status: str,
    outcome: dict[str, Any],
) -> None:
    """Notify every registered completion hook.

    Each hook is isolated: one that raises is logged with a traceback
    and the remaining hooks still run. A workflow that has already
    finished must not be reported as failed because an observer failed.

    Implements: REQ-TASKLINK-010
    """
    for hook in _WORKFLOW_COMPLETION_HOOKS[:]:
        try:
            await hook(workflow_id, status, outcome)
        except _WORKFLOW_SERVICE_ERRORS:  # isolate one observer's failure
            logger.exception(
                "workflow completion hook failed for workflow %s", workflow_id
            )


async def initialize_workflow_state(
    app: Any,
    task: dict[str, Any],
    adapter_name: str,
    validated_repos: list[str],
) -> str:
    # The id suffix and both label sinks carry the BOUNDED routing type.
    # The task's "type" is the caller's operation: putting it in an id
    # (a substrate key path) or in a metric label (a permanent series per
    # distinct caller string) is exactly what the envelope closes.
    #
    # req: REQ-C02
    routing_type = bounded_routing_type(task)
    workflow_id = f"wf_{uuid.uuid4().hex[:8]}_{routing_type.value}"
    await app.workflow_state_manager.create(
        workflow_id=workflow_id, task=task, repos=validated_repos
    )
    app.active_workflows.add(workflow_id)
    app._update_workflow_runtime_gauges()
    mahavishnu_workflows_total.labels(
        adapter=adapter_name,
        task_type=routing_type.value,
        status="started",
    ).inc()
    await app.workflow_state_manager.update(workflow_id=workflow_id, status="running")
    await app.opensearch_integration.log_workflow_start(
        workflow_id=workflow_id,
        adapter=adapter_name,
        task_type=routing_type.value,
        repos=validated_repos,
    )
    return workflow_id


async def validate_pre_execution_qc(
    app: Any, workflow_id: str, validated_repos: list[str]
) -> None:
    if not app.config.qc.enabled:
        return

    qc_result = await app.qc.validate_pre_execution(validated_repos)
    if not qc_result:
        await app.workflow_state_manager.update(
            workflow_id=workflow_id,
            status="failed",
            error="Pre-execution QC check failed",
        )
        raise ValidationError(
            message="Pre-execution QC check failed",
            details={
                "repos": validated_repos,
                "qc_result": "Failed to meet minimum quality standards",
            },
        )


async def create_session_checkpoint(
    app: Any,
    task: dict[str, Any],
    adapter_name: str,
    validated_repos: list[str],
    workflow_id: str | None = None,
) -> str | None:
    if not app.config.session.enabled:
        return None

    return await app.session_buddy.create_checkpoint(
        session_id=f"workflow_{task.get('id', 'default')}",
        state={
            "task": task,
            "adapter": adapter_name,
            "repos": validated_repos,
            "status": "started",
        },
        workflow_id=workflow_id,
    )


async def prepare_execution(
    app: Any,
    adapter_name: str,
    task: dict[str, Any],
    repos: list[str] | None,
    user_id: str | None,
) -> tuple[Any, list[str]]:
    if adapter_name not in app.adapters:
        raise ValidationError(
            message=f"Adapter not found: {adapter_name}",
            details={
                "adapter": adapter_name,
                "available_adapters": list(app.adapters.keys()),
                "suggestion": "Check adapter is enabled in configuration",
            },
        )

    routable = routable_adapter_types(app)
    adapter_type = _coerce_adapter_type(adapter_name)
    if adapter_type is None or adapter_type not in routable:
        raise ValidationError(
            message=f"Adapter withdrawn from routing: {adapter_name}",
            details={
                "adapter": adapter_name,
                "routable_adapters": sorted(a.value for a in routable),
                "suggestion": (
                    "Remove the adapter from adapters.routing_disabled "
                    "or enable/register it"
                ),
            },
        )

    if repos is None:
        repos = app.get_repos(user_id=user_id)

    validated_repos: list[str] = []
    for repo_path in repos:
        try:
            validated_path = validate_path(repo_path, app.config.allowed_repo_paths)
            validated_repos.append(str(validated_path))
        except ValidationError as exc:
            raise ValidationError(
                message=f"Invalid repository path: {repo_path}",
                details={
                    "repo_path": repo_path,
                    "error": str(exc),
                    "suggestion": "Ensure repository path is valid and does not contain directory traversal sequences",
                },
            ) from exc

    if user_id:
        for repo_path in validated_repos:
            has_permission = await app.rbac_manager.check_permission(
                user_id, repo_path, Permission.EXECUTE_WORKFLOW
            )
            if not has_permission:
                raise ValidationError(
                    message=(
                        f"User {user_id} does not have permission to execute workflows on {repo_path}"
                    ),
                    details={
                        "user": user_id,
                        "repo": repo_path,
                        "permission": "EXECUTE_WORKFLOW",
                        "suggestion": "Contact administrator to grant required permissions",
                    },
                )

    adapter = app.adapters[adapter_name]
    await check_dependency_health(app)
    return adapter, validated_repos


async def check_dependency_health(app: Any) -> None:
    """Check health of QC and Session-Buddy before execution."""
    import logging

    logger = logging.getLogger(__name__)

    async def _true() -> bool:
        return True

    qc_healthy, sb_healthy = await asyncio.gather(
        app.qc.is_healthy() if app.config.qc.enabled else _true(),
        app.session_buddy.is_healthy() if app.config.session.enabled else _true(),
    )

    if not sb_healthy and app.config.session.enabled:
        logger.warning(
            "Session-Buddy is unreachable — checkpoints will not persist (degraded mode)"
        )

    if not qc_healthy and app.config.qc.enabled:
        raise ExternalServiceError(
            "crackerjack",
            "QC service is unreachable — block execution to prevent unvalidated runs. "
            "Set qc.enabled=false to allow degraded-mode execution without quality gates.",
            details={"url": app.config.qc.crackerjack_url},
        )


async def process_single_repo(
    app: Any,
    adapter: Any,
    task: dict[str, Any],
    adapter_name: str,
    workflow_id: str,
    repo_path: str,
    total_repos: int,
    semaphore: Semaphore,
    progress_callback=None,
    persist_results: bool = True,
) -> Any:
    async with semaphore:
        start_repo_time = time.time()
        permission_mode = (
            task.get("permission_mode") if isinstance(task, Mapping) else None
        )
        permission_mode_opt_in = bool(
            task.get("permission_mode_opt_in", False)
            if isinstance(task, Mapping)
            else False
        )
        input_derived = bool(
            task.get("input_derived", False) if isinstance(task, Mapping) else False
        )
        session_id = _workflow_session_id(workflow_id)
        leg_span_cm = (
            app.observability.start_leg_trace(
                repo_path,
                workflow_id,
                adapter_name,
                permission_mode=permission_mode,
                input_derived=input_derived,
            )
            if app.observability
            else nullcontext(None)
        )

        with leg_span_cm as leg_span:
            try:
                # The lane fans the task out across the scope: one dispatch
                # per repo. A ``count`` on the task was computed against the
                # whole scope, so honouring it here mints one fleet per repo
                # -- ``count`` workers for every repo in the scope, and
                # ``count x repos`` workers for the task. The plan's fan-out
                # row forbids that ("one worker per task, never per repo x
                # task"), so the per-repo dispatch pins the count to one.
                #
                # The count is absent from the task today (no builder sets
                # it), which is why the adapter's own default -- one worker,
                # because the adapter is handed a one-element repo list -- is
                # what runs. Pinning it here keeps that true for the first
                # builder that does set a count.
                raw_result = await app.circuit_breaker.call(
                    adapter.execute,
                    task | {"single_repo": repo_path, "count": 1},
                    [repo_path],
                )

                # Convert at the boundary: the adapters keep their raw
                # ``dict`` ABI and the converter gives one envelope shape.
                envelope = ExecutionEnvelope.from_adapter_result(
                    adapter_name,
                    raw_result,
                    execution_id=workflow_id,
                    session_id=session_id,
                    permission_mode=permission_mode,
                    permission_mode_opt_in=permission_mode_opt_in,
                    input_derived=input_derived,
                )
                result = envelope.model_dump(mode="json")
                adapter_attr = (
                    envelope.adapter.value if envelope.adapter is not None else None
                )
                _set_span_attr(leg_span, "adapter", adapter_attr)
                _set_span_attr(
                    leg_span, "terminal_state", envelope.terminal_state.value
                )
                _set_span_attr(leg_span, "exit_code", envelope.exit_code)

                manager = app.workflow_state_manager
                completed_repos = await manager.add_result(
                    workflow_id,
                    result,
                    progress_total=total_repos,
                    persist=persist_results,
                )
                if not isinstance(completed_repos, int):
                    completed_repos = 0

                repo_processing_time = time.time() - start_repo_time
                if app.observability:
                    app.observability.record_repo_processing_time(
                        repo_path, workflow_id, repo_processing_time
                    )

                if progress_callback:
                    progress_callback(completed_repos, total_repos, repo_path)

                return result

            except Exception as exc:  # workflow execution — broad catch records any failure into circuit breaker + error envelope
                _set_span_attr(
                    leg_span, "terminal_state", ExecutionLifecycle.FAILED.value
                )
                _set_span_attr(leg_span, "exit_code", None)
                app.circuit_breaker.record_failure()

                error_info = {
                    "repo": repo_path,
                    "error": str(exc),
                    "type": type(exc).__name__,
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
                }
                await app.workflow_state_manager.add_error(
                    workflow_id, error_info, persist=persist_results
                )

                if app.observability:
                    error_counter = app.observability.create_error_counter()
                    if error_counter:
                        error_counter.add(
                            1,
                            {
                                "adapter": adapter_name,
                                "error_type": type(exc).__name__,
                                "repo": repo_path,
                            },
                        )

                await app.opensearch_integration.log_error(
                    workflow_id=workflow_id,
                    error_msg=str(exc),
                    repo_path=repo_path,
                    adapter=adapter_name,
                )

                raise


async def execute_parallel_workflow(
    app: Any,
    adapter: Any,
    task: dict[str, Any],
    adapter_name: str,
    workflow_id: str,
    validated_repos: list[str],
    progress_callback=None,
) -> tuple[float, list[Any], list[dict[str, Any]]]:
    start_time = time.time()

    # The OTel sinks carry the BOUNDED routing type, not the caller's
    # operation string: an unbounded attribute is one series per value.
    routing_type = bounded_routing_type(task).value

    if app.observability:
        workflow_counter = app.observability.create_workflow_counter()
        if workflow_counter:
            workflow_counter.add(
                1, {"adapter": adapter_name, "task_type": routing_type}
            )

        repo_counter = app.observability.create_repo_counter()
        if repo_counter:
            repo_counter.add(len(validated_repos), {"adapter": adapter_name})

    semaphore = app.semaphore
    total_repos = len(validated_repos)
    # The workflow span must cover the fan-out it was opened for: previously
    # the ``with`` block closed before ``asyncio.gather`` ran, so the legs
    # had no parent span at all. Opening it around the gather parents each
    # leg span under the workflow span.
    span_cm = (
        app.observability.start_workflow_trace(workflow_id, adapter_name, routing_type)
        if app.observability
        else nullcontext(None)
    )
    with span_cm as workflow_span:
        tasks = [
            process_single_repo(
                app=app,
                adapter=adapter,
                task=task,
                adapter_name=adapter_name,
                workflow_id=workflow_id,
                repo_path=repo_path,
                total_repos=total_repos,
                semaphore=semaphore,
                progress_callback=progress_callback,
                persist_results=False,
            )
            for repo_path in validated_repos
        ]

        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            # One state write commits the whole wave of per-repo results.
            await app.workflow_state_manager.persist_state()
        execution_time = time.time() - start_time

        if app.observability:
            errors_count = sum(1 for r in results if isinstance(r, Exception))
            successful_count = len(results) - errors_count
            final_status = (
                "completed"
                if errors_count == 0
                else ("partial" if successful_count > 0 else "failed")
            )
            _set_span_attr(workflow_span, "workflow.status", final_status)
            app.observability.end_workflow_trace(workflow_id, final_status)

        errors: list[dict[str, Any]] = []
        successful_results: list[Any] = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                errors.append(
                    {
                        "repo": validated_repos[i],
                        "error": str(result),
                        "type": type(result).__name__,
                    }
                )
                if app.observability:
                    error_counter = app.observability.create_error_counter()
                    if error_counter:
                        error_counter.add(
                            1,
                            {
                                "adapter": adapter_name,
                                "error_type": type(result).__name__,
                                "repo": validated_repos[i],
                            },
                        )
            else:
                successful_results.append(result)

    return execution_time, successful_results, errors


def _resolve_final_status(
    errors: list[dict[str, Any]],
    successful_results: list[Any],
    *,
    force_failed: bool,
) -> str:
    """Derive the terminal workflow status from errors and results."""
    if not errors:
        return "completed"
    if force_failed:
        # A composed sequence aborts on its first failed stage; earlier
        # stage successes do not turn the workflow into a partial success.
        return "failed"
    return "partial" if successful_results else "failed"


def _task_mapping_value(task: dict[str, Any], key: str, default: Any) -> Any:
    """Read a task option, tolerating a non-mapping task payload."""
    if isinstance(task, Mapping):
        return task.get(key, default)
    return default


def _workflow_envelope_error(
    workflow_id: str,
    adapter_name: str,
    errors: list[dict[str, Any]],
    terminal_state: ExecutionLifecycle,
) -> McpErrorEnvelope | None:
    """Build the error envelope for a failed terminal state."""
    if terminal_state is not ExecutionLifecycle.FAILED:
        return None
    failure_message = (
        "; ".join(str(item.get("error", "workflow failed")) for item in errors)
        or f"workflow {workflow_id} failed"
    )
    return McpErrorEnvelope(
        error_code="WORKFLOW_FAILED",
        message=failure_message,
        details={"workflow_id": workflow_id, "adapter": adapter_name},
    )


def _resolve_envelope_adapter(adapter_name: str) -> AdapterType | None:
    """Resolve the adapter enum for the envelope, or None when unknown."""
    try:
        return AdapterType(adapter_name)
    except ValueError:
        return None


async def _update_session_checkpoint(
    app: Any,
    workflow_id: str,
    final_status: str,
    adapter_name: str,
    validated_repos: list[str],
    execution_time: float,
    successful_results: list[Any],
    errors: list[dict[str, Any]],
    checkpoint_id: str | None,
) -> None:
    """Update the Session-Buddy checkpoint when sessions are enabled."""
    if not (app.config.session.enabled and checkpoint_id):
        return
    workflow_state = {
        "status": final_status,
        "adapter": adapter_name,
        "repos": list(validated_repos),
        "successful_repos": len(successful_results),
        "failed_repos": len(errors),
        "execution_time": execution_time,
    }
    await app.session_buddy.update_checkpoint(
        checkpoint_id,
        final_status,
        result={
            "successful_repos": len(successful_results),
            "failed_repos": len(errors),
            "execution_time": execution_time,
        },
        workflow_id=workflow_id,
        workflow_state=workflow_state,
    )


async def _run_post_execution_qc(
    app: Any, validated_repos: list[str], logger: Any
) -> None:
    """Run the post-execution QC check when quality control is enabled."""
    if not app.config.qc.enabled:
        return
    qc_result = await app.qc.validate_post_execution(validated_repos)
    if not qc_result:
        logger.warning("Post-execution QC check failed for repos: %s", validated_repos)


def _record_workflow_metrics(
    adapter_name: str,
    task_type: str,
    final_status: str,
    execution_time: float,
    validated_repos: list[str],
) -> None:
    """Record Prometheus metrics for a finished workflow execution."""
    mahavishnu_workflows_total.labels(
        adapter=adapter_name,
        task_type=task_type,
        status=final_status,
    ).inc()
    mahavishnu_workflow_duration_seconds.labels(
        adapter=adapter_name,
        task_type=task_type,
        status=final_status,
    ).observe(execution_time)
    mahavishnu_repos_processed_total.labels(
        adapter=adapter_name,
        task_type=task_type,
        status=final_status,
    ).inc(len(validated_repos))


async def _persist_workflow_outcome(
    *,
    workflow_id: str,
    task_type: str,
    adapter_name: str,
    session_id: str,
    exit_code: int | None,
    terminal_state: ExecutionLifecycle,
    execution_time: float,
    logger: Any,
) -> None:
    """Write the workflow outcome record when the outcome writer is enabled."""
    if not _workflow_outcome_v1_enabled():
        return
    finished_at = datetime.now(UTC)
    started_at = finished_at - timedelta(seconds=execution_time)
    try:
        await record_workflow_outcome(
            workflow_id=workflow_id,
            status=outcome_status_for(terminal_state),
            started_at=started_at,
            finished_at=finished_at,
            metadata={
                "adapter": adapter_name,
                "task_type": task_type,
                "terminal_state": terminal_state.value,
                "execution_id": workflow_id,
                "session_id": session_id,
                "exit_code": exit_code,
            },
        )
    except _OUTCOME_WRITE_ERRORS as outcome_err:  # log, keep result
        logger.warning(
            "record_workflow_outcome_failed",
            extra={
                "workflow_id": workflow_id,
                "error_type": type(outcome_err).__name__,
            },
        )


async def finalize_workflow_execution(
    app: Any,
    workflow_id: str,
    adapter_name: str,
    task: dict[str, Any],
    validated_repos: list[str],
    execution_time: float,
    successful_results: list[Any],
    errors: list[dict[str, Any]],
    checkpoint_id: str | None,
    *,
    force_failed: bool = False,
) -> dict[str, Any]:
    logger = logging.getLogger(__name__)
    final_status = _resolve_final_status(
        errors, successful_results, force_failed=force_failed
    )
    task_type = bounded_routing_type(task).value

    # One execution envelope for the workflow, persisted with its state
    # record so get_workflow_status and the outcome writer report the same
    # canonical terminal state.
    terminal_state = canonical_terminal_state(final_status)
    session_id = _workflow_session_id(workflow_id)
    exit_code = _aggregate_exit_codes(successful_results)
    permission_mode = _task_mapping_value(task, "permission_mode", None)
    permission_mode_opt_in = bool(
        _task_mapping_value(task, "permission_mode_opt_in", False)
    )
    input_derived = bool(_task_mapping_value(task, "input_derived", False))
    envelope = ExecutionEnvelope(
        execution_id=workflow_id,
        session_id=session_id,
        adapter=_resolve_envelope_adapter(adapter_name),
        terminal_state=terminal_state,
        exit_code=exit_code,
        payload={
            "task_type": task_type,
            "adapter": adapter_name,
            "repos": list(validated_repos),
            "results": successful_results,
            "errors": errors,
        },
        error=_workflow_envelope_error(
            workflow_id, adapter_name, errors, terminal_state
        ),
        permission_mode=permission_mode,
        permission_mode_opt_in=permission_mode_opt_in,
        input_derived=input_derived,
    )
    envelope_dict = envelope.model_dump(mode="json")

    await app.workflow_state_manager.update(
        workflow_id=workflow_id,
        status=final_status,
        terminal_state=terminal_state.value,
        envelope=envelope_dict,
        execution_time_seconds=execution_time,
        completed_at=datetime.now(UTC).isoformat(),
    )

    if final_status == "failed":
        failure_details = "; ".join(
            str(item.get("error", "workflow failed")) for item in errors
        )
        await _record_failed_workflow_in_dlq(
            app,
            workflow_id,
            task,
            validated_repos,
            RuntimeError(failure_details or "Workflow failed"),
            adapter_name,
        )

    await app.opensearch_integration.log_workflow_completion(
        workflow_id=workflow_id,
        status=final_status,
        execution_time=execution_time,
        results_count=len(successful_results),
        errors_count=len(errors),
        adapter=adapter_name,
        task_type=task_type,
    )

    await _update_session_checkpoint(
        app,
        workflow_id,
        final_status,
        adapter_name,
        validated_repos,
        execution_time,
        successful_results,
        errors,
        checkpoint_id,
    )

    await _run_post_execution_qc(app, validated_repos, logger)

    _record_workflow_metrics(
        adapter_name, task_type, final_status, execution_time, validated_repos
    )
    app.active_workflows.discard(workflow_id)
    app._update_workflow_runtime_gauges()

    # G6 contract: substrate failures never raise to the producer. The
    # terminal-state mapping table in core/status.py is the one place the
    # store, outcome and WorkflowStatus vocabularies meet, so ``partial`` is
    # persisted as ``partial`` (never corrupted into ``cancelled``).
    await _persist_workflow_outcome(
        workflow_id=workflow_id,
        task_type=task_type,
        adapter_name=adapter_name,
        session_id=session_id,
        exit_code=exit_code,
        terminal_state=terminal_state,
        execution_time=execution_time,
        logger=logger,
    )

    # The terminal status is now durable, so the observers can be told.
    # A hook that fails is isolated by notify_workflow_completion: the
    # workflow's own result must not depend on an observer.
    await notify_workflow_completion(
        workflow_id=workflow_id,
        status=final_status,
        outcome={
            "status": final_status,
            "terminal_state": terminal_state.value,
            "adapter": adapter_name,
            "task_type": task_type,
            "repos_processed": len(validated_repos),
            "successful_repos": len(successful_results),
            "failed_repos": len(errors),
            "execution_time_seconds": execution_time,
            "errors": errors[:_MAX_REPORTED_ERRORS],
        },
    )

    response = {
        "workflow_id": workflow_id,
        "status": final_status,
        "adapter": adapter_name,
        "task": task,
        "repos_processed": len(validated_repos),
        "successful_repos": len(successful_results),
        "failed_repos": len(errors),
        "execution_time_seconds": execution_time,
        "results": successful_results,
        "errors": errors or None,
        "concurrency_limit": app.config.max_concurrent_workflows,
        "qc_enabled": app.config.qc.enabled,
        "session_enabled": app.config.session.enabled,
    }
    # The execution envelope's fields live at the top level, not duplicated
    # under a nested result key (Phase 4 task 6).
    response.update(envelope_dict)
    response["status"] = final_status
    return response


async def handle_workflow_execution_error(
    app: Any,
    workflow_id: str,
    adapter_name: str,
    task: dict[str, Any],
    validated_repos: list[str],
    error: Exception,
    checkpoint_id: str | None,
) -> None:
    failure_envelope = ExecutionEnvelope(
        execution_id=workflow_id,
        session_id=_workflow_session_id(workflow_id),
        adapter=AdapterType(adapter_name),
        terminal_state=ExecutionLifecycle.FAILED,
        payload={"error": str(error), "error_type": type(error).__name__},
        error=McpErrorEnvelope(
            error_code="WORKFLOW_FAILED",
            message=str(error),
            details={"workflow_id": workflow_id, "adapter": adapter_name},
        ),
        permission_mode=(
            task.get("permission_mode") if isinstance(task, Mapping) else None
        ),
        permission_mode_opt_in=bool(
            task.get("permission_mode_opt_in", False)
            if isinstance(task, Mapping)
            else False
        ),
        input_derived=bool(
            task.get("input_derived", False) if isinstance(task, Mapping) else False
        ),
    )
    await app.workflow_state_manager.update(
        workflow_id=workflow_id,
        status="failed",
        terminal_state=ExecutionLifecycle.FAILED.value,
        envelope=failure_envelope.model_dump(mode="json"),
        error=str(error),
        completed_at=datetime.now(UTC).isoformat(),
    )

    await app.opensearch_integration.log_error(
        workflow_id=workflow_id, error_msg=str(error), adapter=adapter_name
    )

    if app.config.session.enabled and checkpoint_id:
        await app.session_buddy.update_checkpoint(
            checkpoint_id,
            "failed",
            result={"error": str(error)},
            workflow_id=workflow_id,
            workflow_state={
                "status": "failed",
                "adapter": adapter_name,
                "repos": list(validated_repos),
                "error": str(error),
            },
        )

    mahavishnu_workflows_total.labels(
        adapter=adapter_name,
        task_type=bounded_routing_type(task).value,
        status="failed",
    ).inc()
    app.active_workflows.discard(workflow_id)
    app._update_workflow_runtime_gauges()

    # The failure is the workflow's terminal status, so the observers are
    # told here too — a task dispatched into a failed workflow must learn
    # that, exactly as one dispatched into a completed workflow does.
    await notify_workflow_completion(
        workflow_id=workflow_id,
        status="failed",
        outcome={
            "status": "failed",
            "adapter": adapter_name,
            "task_type": bounded_routing_type(task).value,
            "error": str(error),
            "error_type": type(error).__name__,
        },
    )

    await _record_failed_workflow_in_dlq(
        app,
        workflow_id,
        task,
        validated_repos,
        error,
        adapter_name,
    )

    raise AdapterError(
        message=f"Adapter execution failed: {error}",
        details={
            "adapter": adapter_name,
            "task": task,
            "repos_count": len(validated_repos),
            "error": str(error),
            "error_type": type(error).__name__,
        },
    ) from error


async def _run_initialized_workflow(
    app: Any,
    task: dict[str, Any],
    adapter_name: str,
    adapter: Any,
    validated_repos: list[str],
    workflow_id: str,
    checkpoint_id: str | None,
    progress_callback=None,
) -> dict[str, Any] | None:
    """Run an ALREADY-INITIALIZED workflow to completion.

    Split out of :func:`execute_workflow_parallel` so the same execution
    body can be driven two ways: inline (the caller waits) and scheduled
    in the background (:func:`dispatch_workflow_async`). Both share one
    implementation, so the two paths cannot drift.
    """
    try:
        execution_time, successful_results, errors = await execute_parallel_workflow(
            app=app,
            adapter=adapter,
            task=task,
            adapter_name=adapter_name,
            workflow_id=workflow_id,
            validated_repos=validated_repos,
            progress_callback=progress_callback,
        )
        return await finalize_workflow_execution(
            app=app,
            workflow_id=workflow_id,
            adapter_name=adapter_name,
            task=task,
            validated_repos=validated_repos,
            execution_time=execution_time,
            successful_results=successful_results,
            errors=errors,
            checkpoint_id=checkpoint_id,
        )
    except _WORKFLOW_SERVICE_ERRORS as exc:  # delegate to error handler
        # handle_workflow_execution_error normally re-raises after recording
        # the failure. If a caller substitutes an error handler that
        # swallows the exception (returning None), return None so callers
        # see a deterministic signal that the error was handled.
        result = await handle_workflow_execution_error(
            app=app,
            workflow_id=workflow_id,
            adapter_name=adapter_name,
            task=task,
            validated_repos=validated_repos,
            error=exc,
            checkpoint_id=checkpoint_id,
        )
        return result


async def execute_workflow_parallel(
    app: Any,
    task: dict[str, Any],
    adapter_name: str,
    repos: list[str] | None = None,
    progress_callback=None,
    user_id: str | None = None,
) -> dict[str, Any] | None:
    adapter, validated_repos = await app._prepare_execution(
        adapter_name, task, repos, user_id
    )
    workflow_id = await initialize_workflow_state(
        app, task, adapter_name, validated_repos
    )
    await validate_pre_execution_qc(app, workflow_id, validated_repos)
    checkpoint_id = await create_session_checkpoint(
        app,
        task,
        adapter_name,
        validated_repos,
        workflow_id=workflow_id,
    )

    return await _run_initialized_workflow(
        app=app,
        task=task,
        adapter_name=adapter_name,
        adapter=adapter,
        validated_repos=validated_repos,
        workflow_id=workflow_id,
        checkpoint_id=checkpoint_id,
        progress_callback=progress_callback,
    )


#: Strong references to scheduled workflow tasks. ``asyncio.create_task``
#: keeps only a weak reference, so without this a background workflow can
#: be garbage-collected mid-flight and silently never finish.
_BACKGROUND_WORKFLOW_TASKS: set[asyncio.Task[Any]] = set()


async def dispatch_workflow_async(
    app: Any,
    task: dict[str, Any],
    adapter_name: str,
    repos: list[str] | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Create a durable workflow and schedule its execution.

    Returns IMMEDIATELY with the workflow id and status ``"running"``;
    the execution continues in the background. The outcome is polled with
    ``get_workflow_status(workflow_id=...)``.

    This is the fire-and-forget counterpart to
    :func:`execute_workflow_parallel`, which blocks for the whole
    workflow. The task system's handoff needs the former: it binds a
    task to a workflow that is still RUNNING, so that a failure to
    record the binding leaves a recoverable orphan rather than a
    finished workflow nobody is waiting on.

    ``repos`` MUST be an explicit scope. Callers that pass ``None`` get
    the whole repository catalog, which for a single task dispatch is a
    fleet-wide fan-out — see the handoff's ``no_repo_scope`` guard.

    Implements: REQ-007
    """
    adapter, validated_repos = await app._prepare_execution(
        adapter_name, task, repos, user_id
    )
    workflow_id = await initialize_workflow_state(
        app, task, adapter_name, validated_repos
    )
    # QC runs inline so a pre-execution failure is reported to the
    # caller instead of leaving a "running" workflow that never runs.
    # It marks the workflow state failed and re-raises.
    await validate_pre_execution_qc(app, workflow_id, validated_repos)
    checkpoint_id = await create_session_checkpoint(
        app,
        task,
        adapter_name,
        validated_repos,
        workflow_id=workflow_id,
    )

    scheduled = asyncio.create_task(
        _run_initialized_workflow(
            app=app,
            task=task,
            adapter_name=adapter_name,
            adapter=adapter,
            validated_repos=validated_repos,
            workflow_id=workflow_id,
            checkpoint_id=checkpoint_id,
        ),
        name=f"workflow-{workflow_id}",
    )
    _BACKGROUND_WORKFLOW_TASKS.add(scheduled)
    scheduled.add_done_callback(_BACKGROUND_WORKFLOW_TASKS.discard)

    return {
        "workflow_id": workflow_id,
        "status": "running",
        "adapter": adapter_name,
        "repos_processed": len(validated_repos),
        "successful_repos": 0,
        "failed_repos": 0,
        "result": {},
        "errors": [],
    }


def _coerce_adapter_type(value: Any) -> AdapterType | None:
    """Resolve an adapter name or enum member to ``AdapterType``."""
    if isinstance(value, AdapterType):
        return value
    if not isinstance(value, str):
        return None
    try:
        return AdapterType(value)
    except ValueError:
        return None


def _routing_disabled_types(app: Any) -> set[AdapterType]:
    """Adapter types withdrawn from routing via ``adapters.routing_disabled``."""
    config = getattr(app, "config", None)
    adapters_config = getattr(config, "adapters", None)
    raw = getattr(adapters_config, "routing_disabled", None)
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return set()
    disabled: set[AdapterType] = set()
    for item in raw:
        adapter_type = _coerce_adapter_type(item)
        if adapter_type is not None:
            disabled.add(adapter_type)
    return disabled


def routable_adapter_types(app: Any) -> set[AdapterType]:
    """Adapter types registered on the app and not withdrawn from routing.

    Registration comes from ``app.adapters`` (built by bootstrap from the
    enable flags). ``adapters.routing_disabled`` withdraws an adapter from
    routing without unregistering it, so its MCP tools and the ``adapters``
    health feed count stay intact.

    Implements: REQ-C01
    """
    adapters = getattr(app, "adapters", None)
    if not isinstance(adapters, Mapping):
        logger.warning(
            "routable_adapter_types: app.adapters is not a mapping (%s); "
            "treating no adapter as routable",
            type(adapters).__name__,
        )
        return set()
    disabled = _routing_disabled_types(app)
    routable: set[AdapterType] = set()
    for name in adapters:
        adapter_type = _coerce_adapter_type(name)
        if adapter_type is not None and adapter_type not in disabled:
            routable.add(adapter_type)
    return routable


async def execute_workflow_with_fallback(
    app: Any,
    task: dict[str, Any],
    repos: list[str],
    adapter_preference: list[str] | None = None,
    routing_strategy: RoutingStrategy = RoutingStrategy.BALANCED,
    enable_cost_tracking: bool = False,
) -> dict[str, Any]:
    router = TaskRouter()
    # An unguarded enum cast raises a bare ValueError for every operation
    # name the adapters actually use ("code_sweep", "quality_check",
    # "focused_review", "ingest", "query") — the routing vocabulary and
    # the operation vocabulary have zero overlap.
    task_type = bounded_routing_type(task)

    # req: REQ-C01
    registered = routable_adapter_types(app)
    preferred = AdapterType(adapter_preference[0]) if adapter_preference else None
    fallback_chain = router.generate_fallback_chain(
        task_type, preferred, registered=registered
    )

    execution_id = str(uuid.uuid4())
    workflow_name = task.get("type", "workflow")
    app._persist_workflow_start(execution_id, workflow_name, {"repos": repos})

    errors: list[tuple[str, str]] = []
    if not fallback_chain:
        message = f"No routable adapter available for {task_type.value}"
        logger.warning(message)
        app._persist_workflow_end(execution_id, workflow_name, "failed", error=message)
        return {
            "success": False,
            "adapter_used": None,
            "fallback_chain": [],
            "repo_results": {},
            "errors": [("routing", message)],
        }
    for adapter_name in fallback_chain:
        try:
            result = await app.execute_workflow_parallel(
                task=task,
                adapter_name=adapter_name.value,
                repos=repos,
            )
            app._persist_workflow_end(execution_id, workflow_name, "completed")
            return {
                "success": True,
                "adapter_used": adapter_name.value,
                "fallback_chain": [a.value for a in fallback_chain],
                "repo_results": result,
                "errors": [],
            }
        except _WORKFLOW_SERVICE_ERRORS as exc:  # record failure, try next
            errors.append((adapter_name.value, str(exc)))
            logger.warning("Adapter %s failed: %s", adapter_name.value, exc)
            continue

    app._persist_workflow_end(
        execution_id,
        workflow_name,
        "failed",
        error="; ".join(f"{a}: {e}" for a, e in errors),
    )
    return {
        "success": False,
        "adapter_used": None,
        "fallback_chain": [a.value for a in fallback_chain],
        "repo_results": {},
        "errors": errors,
    }


async def execute_workflow_with_routing(
    app: Any,
    task: dict[str, Any],
    repos: list[str],
    routing_strategy: str = "balanced",
    enable_fallback: bool = True,
) -> dict[str, Any]:
    strategy = RoutingStrategy(routing_strategy)

    if enable_fallback:
        return await app.execute_workflow_with_fallback(
            task=task,
            repos=repos,
            routing_strategy=strategy,
        )

    router = TaskRouter()
    # An unguarded enum cast raises a bare ValueError for every operation
    # name the adapters actually use ("code_sweep", "quality_check",
    # "focused_review", "ingest", "query") — the routing vocabulary and
    # the operation vocabulary have zero overlap.
    task_type = bounded_routing_type(task)
    registered = routable_adapter_types(app)
    adapter = await router.select_adapter(task_type, strategy, registered=registered)

    result = await app.execute_workflow_parallel(
        task=task,
        adapter_name=adapter.value,
        repos=repos,
    )

    return {
        "success": result.get("success", False),
        "adapter_used": adapter.value,
        "repo_results": result,
        "fallback_chain": [adapter.value],
    }


def _adapter_from_app(app: Any, adapter_type: AdapterType) -> Any | None:
    """Resolve ``adapter_type`` in the app's dispatch registry."""
    adapters = getattr(app, "adapters", None)
    if not isinstance(adapters, Mapping):
        return None
    adapter = adapters.get(adapter_type.value)
    if adapter is None:
        adapter = adapters.get(adapter_type)
    return adapter


async def _execute_batch_task_on_chain(
    app: Any,
    envelope: TaskEnvelope,
    *,
    chain: list[AdapterType],
    task_repos: list[str],
) -> tuple[AdapterType | None, Any, str]:
    """Try each adapter in the chain; return the first success or last error."""
    last_error = "All adapters failed"
    for adapter_type in chain:
        adapter = _adapter_from_app(app, adapter_type)
        if adapter is None:
            continue
        try:
            projected = envelope.for_adapter(adapter_type.value)
            raw_result = await adapter.execute(task=projected, repos=task_repos)
            if isinstance(raw_result, dict) and raw_result.get("success") is False:
                raise RuntimeError(
                    raw_result.get("error") or "Adapter returned unsuccessful result"
                )
        except _WORKFLOW_SERVICE_ERRORS as exc:
            last_error = str(exc)
            logger.warning(
                "Batch task %s failed on adapter %s: %s",
                envelope.id,
                adapter_type.value,
                exc,
            )
            continue
        return adapter_type, raw_result, last_error
    return None, None, last_error


async def _record_batch_task_success(
    app: Any,
    workflow_id: str,
    index: int,
    envelope: TaskEnvelope,
    adapter_type: AdapterType,
    raw_result: Any,
    chain: list[AdapterType],
) -> None:
    """Record one successful batch task result and adapter state."""
    chain_values = [a.value for a in chain]
    entry = {
        "task_index": index,
        "task_id": envelope.id,
        "adapter": adapter_type.value,
        "fallback_chain": chain_values,
        "result": raw_result,
    }
    await app.workflow_state_manager.add_result(workflow_id, entry)
    execution_id = (
        raw_result.get("execution_id")
        if isinstance(raw_result, dict) and "execution_id" in raw_result
        else raw_result
    )
    await app.workflow_state_manager.update_adapter_state(
        workflow_id=workflow_id,
        adapter_type=adapter_type.value,
        state={
            "status": "completed",
            "execution_id": execution_id,
            "fallback_chain": chain_values,
        },
    )


async def execute_workflow_batch(
    app: Any,
    tasks: list[TaskEnvelope],
    workflow_name: str = "batch",
) -> str:
    """Run N independent envelopes under one shared workflow id.

    Each envelope gets its own fallback chain built from the router over the
    adapters registered on ``app`` and not withdrawn from routing. One state
    record is created for the batch and every task result is recorded under
    it. Returns the shared workflow id.
    """
    routing_type = (
        tasks[0].routing_type if tasks else bounded_routing_type({"type": "workflow"})
    )
    workflow_id = f"wf_{uuid.uuid4().hex[:8]}_{routing_type.value}"
    repos = list(dict.fromkeys(repo for task in tasks for repo in task.control.repos))
    await app.workflow_state_manager.create(
        workflow_id=workflow_id,
        task={
            "type": "batch",
            "workflow_name": workflow_name,
            "task_count": len(tasks),
        },
        repos=repos,
    )
    await app.workflow_state_manager.update(workflow_id=workflow_id, status="running")

    router = TaskRouter(adapter_registry=app.adapters)
    registered = routable_adapter_types(app)
    completed = 0
    try:
        for index, envelope in enumerate(tasks):
            preferred = None
            if envelope.control.preference_order:
                preferred = _coerce_adapter_type(envelope.control.preference_order[0])
            chain = router.generate_fallback_chain(
                envelope.routing_type, preferred, registered=registered
            )
            task_repos = list(envelope.control.repos)
            adapter_type, raw_result, last_error = await _execute_batch_task_on_chain(
                app, envelope, chain=chain, task_repos=task_repos
            )
            if adapter_type is None:
                await app.workflow_state_manager.add_error(
                    workflow_id,
                    {
                        "task_index": index,
                        "task_id": envelope.id,
                        "error": last_error,
                    },
                )
                raise ConfigurationError(
                    f"Workflow execution failed: All adapters failed for task "
                    f"{envelope.id}: {last_error}"
                )
            await _record_batch_task_success(
                app,
                workflow_id,
                index,
                envelope,
                adapter_type,
                raw_result,
                chain,
            )
            completed += 1
            await app.workflow_state_manager.update_progress(
                workflow_id, completed=completed, total=len(tasks)
            )
    except _WORKFLOW_SERVICE_ERRORS as exc:
        await app.workflow_state_manager.update(
            workflow_id=workflow_id, status="failed", error=str(exc)
        )
        if isinstance(exc, ConfigurationError):
            raise
        raise ConfigurationError(f"Workflow execution failed: {exc}") from exc

    await app.workflow_state_manager.update(
        workflow_id=workflow_id,
        status="completed",
        completed_at=datetime.now(UTC).isoformat(),
    )
    return workflow_id


#: Metric/log label for a composed workflow sequence. Bounded constant, never
#: a caller-supplied string.
SEQUENCE_ADAPTER_NAME = "sequence"

#: Preview cap for stage records written to the workflow state store.
_STAGE_OUTPUT_PREVIEW_CHARS = 500


def _sequence_trace_id(trace_id: str | TraceId | None) -> TraceId:
    """Return a validated trace id (one identity for both legs)."""
    raw = uuid.uuid4().hex if trace_id is None else trace_id
    return _TRACE_ID_ADAPTER.validate_python(raw)


def _sequence_repos(
    workflow: WorkflowSequence, repos: Sequence[str] | None, app: Any
) -> list[str]:
    """Collect and (when policy is concrete) validate the sequence's repos."""
    collected: list[str] = []
    if repos is not None:
        collected.extend(repos)
    for stage in workflow.stages:
        for repo in stage.repos:
            if repo not in collected:
                collected.append(repo)
    if not collected:
        return []
    config = getattr(app, "config", None)
    allowed = (
        getattr(config, "allowed_repo_paths", None) if config is not None else None
    )
    if not isinstance(allowed, (list, tuple, set, frozenset)):
        return collected
    return [str(validate_path(repo, list(allowed))) for repo in collected]


def _resolve_sequence_mcp(app: Any, mcp: Any | None) -> Any:
    """The envelope sink for a sequence: explicit, app's client, or local."""
    if mcp is not None:
        return mcp
    state = getattr(app, "__dict__", {})
    if isinstance(state, Mapping):
        for attr in ("mcp_client", "_mcp_client"):
            candidate = state.get(attr)
            if candidate is not None and callable(getattr(candidate, "put", None)):
                return candidate
    return LocalEnvelopeSink()


def _register_sequence_adapters(app: Any) -> None:
    """Point the conductor's dispatch table at the app's live adapters."""
    from mahavishnu.engines import emit_node_dispatch

    adapters = getattr(app, "adapters", None)
    adapter_map = dict(adapters) if isinstance(adapters, Mapping) else {}
    emit_node_dispatch.register(adapter_map)


def _sequence_workflow_span(app: Any, workflow_id: str) -> Any:
    """Open the one workflow span that every stage span nests under."""
    observability = getattr(app, "observability", None)
    starter = (
        getattr(observability, "start_workflow_trace", None)
        if observability is not None
        else None
    )
    if not callable(starter):
        return nullcontext(None)
    candidate = starter(workflow_id, SEQUENCE_ADAPTER_NAME, TaskType.WORKFLOW.value)
    if hasattr(candidate, "__enter__"):
        return candidate
    return nullcontext(None)


def _sequence_stage_span_factory(
    app: Any, workflow_id: str, workflow: WorkflowSequence
) -> Any:
    """Build the conductor's per-stage span factory from the app tracer."""
    observability = getattr(app, "observability", None)
    starter = (
        getattr(observability, "start_stage_trace", None)
        if observability is not None
        else None
    )
    if not callable(starter):
        return None

    def factory(node_id: str, control: NodeControl, prompt: str) -> Any:
        index = control.stage_index
        stage = (
            workflow.stages[index]
            if index is not None and 0 <= index < len(workflow.stages)
            else None
        )
        result = starter(
            workflow_id,
            stage_index=index,
            stage_count=control.stage_count,
            stage_name=control.stage_name or (stage.name if stage else node_id),
            adapter=stage.adapter if stage else node_id,
            input_bytes=len(prompt.encode("utf-8")),
            derived_input=control.derived_input,
            permission_mode=control.permission_mode,
            permission_mode_opt_in=control.permission_mode_opt_in,
        )
        return result if hasattr(result, "__enter__") else None

    return factory


def _stage_metric_labels(record: Mapping[str, Any]) -> dict[str, str]:
    """The bounded metric-label set for one stage."""
    return {
        "adapter": str(record.get("adapter") or "unknown"),
        "derived_input": "true" if record.get("derived_input") else "false",
        "permission_mode": str(record.get("permission_mode") or "none"),
        "cost_basis": str(record.get("cost_basis") or "wall_clock"),
    }


def _record_stage_metrics(record: Mapping[str, Any]) -> None:
    """Count one stage and observe its duration with bounded labels."""
    labels = _stage_metric_labels(record)
    mahavishnu_workflow_stages_total.labels(
        **labels, status=str(record.get("status") or "unknown")
    ).inc()
    mahavishnu_workflow_stage_duration_seconds.labels(**labels).observe(
        float(record.get("duration_seconds") or 0.0)
    )


def _stage_record(
    *,
    workflow_id: str,
    index: int,
    stage_count: int,
    stage: Any,
    handle: NodeHandle | None,
    control: NodeControl | None,
    prompt_bytes: int,
    duration_seconds: float,
    status: str,
    error: str | None,
) -> dict[str, Any]:
    """Build the state/metric/span record for one settled stage."""
    output = (handle.output if handle is not None else None) or ""
    record: dict[str, Any] = {
        "stage_index": index,
        "stage_count": stage_count,
        "stage": stage.name if stage is not None else None,
        "adapter": stage.adapter if stage is not None else None,
        "worker_type": effective_worker_type(stage) if stage is not None else None,
        "status": status,
        "derived_input": bool(control.derived_input)
        if control is not None
        else index > 0,
        "permission_mode": (control.permission_mode if control is not None else None),
        "permission_mode_opt_in": (
            bool(control.permission_mode_opt_in) if control is not None else False
        ),
        "input_bytes": prompt_bytes,
        "output_bytes": len(output.encode("utf-8")),
        "duration_seconds": round(max(0.0, duration_seconds), 4),
        "cost_basis": "wall_clock",
        "envelope_id": handle.envelope_id if handle is not None else None,
        "workflow_id": workflow_id,
        "output_preview": output[:_STAGE_OUTPUT_PREVIEW_CHARS],
    }
    if error:
        record["error"] = error
    return record


def _build_span_tree(
    workflow_id: str,
    trace_id: TraceId,
    stage_count: int,
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """The one span tree for a composition: workflow span + stage children."""
    return {
        "name": f"workflow.{workflow_id}",
        "attributes": {
            "workflow.id": workflow_id,
            "workflow.adapter": SEQUENCE_ADAPTER_NAME,
            "workflow.task_type": TaskType.WORKFLOW.value,
            "workflow.stage_count": stage_count,
            "workflow.trace_id": str(trace_id),
        },
        "children": [
            {
                "name": (
                    f"workflow.{workflow_id}.stage."
                    f"{record.get('stage_index')}.{record.get('stage')}"
                ),
                "attributes": {
                    "workflow.id": workflow_id,
                    "stage.index": record.get("stage_index"),
                    "stage.count": stage_count,
                    "stage.name": record.get("stage"),
                    "stage.adapter": record.get("adapter"),
                    "stage.input_bytes": record.get("input_bytes", 0),
                    "stage.output_bytes": record.get("output_bytes", 0),
                    "derived_input": bool(record.get("derived_input")),
                    "permission_mode": record.get("permission_mode") or "none",
                    "permission_mode_opt_in": bool(
                        record.get("permission_mode_opt_in")
                    ),
                    "cost.basis": "wall_clock",
                    "stage.status": record.get("status"),
                },
            }
            for record in records
        ],
    }


def _build_sequence_controls(
    workflow: WorkflowSequence,
    *,
    workflow_id: str,
    stage_count: int,
    validated_repos: list[str],
    derived_permission_opt_in: bool,
) -> dict[str, NodeControl]:
    """Build one NodeControl per sequence stage."""
    controls: dict[str, NodeControl] = {}
    for index, stage in enumerate(workflow.stages):
        derived = index > 0
        permission_mode, opt_in = resolve_stage_permission(
            stage, derived=derived, opt_in=derived_permission_opt_in
        )
        controls[stage_node_id(index)] = NodeControl(
            stage_index=index,
            stage_count=stage_count,
            stage_name=stage.name,
            workflow_id=workflow_id,
            derived_input=derived,
            permission_mode=permission_mode,
            permission_mode_opt_in=opt_in,
            worker_type=stage.worker_type,
            timeout_seconds=stage.timeout_seconds,
            repos=tuple(stage.repos) or tuple(validated_repos),
        )
    return controls


async def _dispatch_sequence_waves(
    *,
    dag: Any,
    tid: TraceId,
    sequence_mcp: Any,
    workflow: WorkflowSequence,
    controls: Mapping[str, NodeControl],
    on_node_start: Any,
    on_node_complete: Any,
    span_factory: Any,
) -> StageExecutionError | None:
    """Dispatch the sequence DAG, returning any stage failure."""
    try:
        await _dispatch_dag_waves(
            dag,
            trace_id=tid,
            mcp=sequence_mcp,
            prompt_for_root=workflow.stages[0].prompt,
            node_prompts=sequence_node_prompts(workflow),
            node_controls=controls,
            on_node_start=on_node_start,
            on_node_complete=on_node_complete,
            node_span_factory=span_factory,
        )
    except StageExecutionError as exc:
        return exc
    return None


def _build_failed_stage_record(
    failed: StageExecutionError,
    *,
    workflow: WorkflowSequence,
    workflow_id: str,
    stage_count: int,
    control: NodeControl | None,
    prompt_bytes: int,
    duration_seconds: float,
) -> dict[str, Any]:
    """Build the stage record for a stage that aborted the sequence."""
    failed_index = failed.stage_index
    stage = (
        workflow.stages[failed_index]
        if failed_index is not None and 0 <= failed_index < stage_count
        else None
    )
    record = _stage_record(
        workflow_id=workflow_id,
        index=failed_index if failed_index is not None else 0,
        stage_count=stage_count,
        stage=stage,
        handle=None,
        control=control,
        prompt_bytes=prompt_bytes,
        duration_seconds=duration_seconds,
        status="failed",
        error=str(failed),
    )
    record["envelope_id"] = failed.envelope_id or record.get("envelope_id")
    return record


async def _record_failed_sequence_stage(
    app: Any,
    failed: StageExecutionError,
    workflow: WorkflowSequence,
    *,
    workflow_id: str,
    stage_count: int,
    controls: Mapping[str, NodeControl],
    stage_started: dict[str, float],
    stage_prompt_bytes: dict[str, int],
    envelope_ids: dict[str, str],
    stage_records: list[dict[str, Any]],
) -> None:
    """Record the failed stage's record, metrics, and manager error."""
    failed_index = failed.stage_index
    failed_node = stage_node_id(failed_index) if failed_index is not None else None
    control = controls.get(failed_node) if failed_node is not None else None
    started = stage_started.pop(failed_node, None) if failed_node is not None else None
    prompt_bytes = (
        stage_prompt_bytes.pop(failed_node, 0) if failed_node is not None else 0
    )
    failed_record = _build_failed_stage_record(
        failed,
        workflow=workflow,
        workflow_id=workflow_id,
        stage_count=stage_count,
        control=control,
        prompt_bytes=prompt_bytes,
        duration_seconds=(time.monotonic() - started if started is not None else 0.0),
    )
    if failed_node is not None and failed.envelope_id is not None:
        envelope_ids[failed_node] = failed.envelope_id
    stage_records.append(failed_record)
    _record_stage_metrics(failed_record)
    manager = getattr(app, "workflow_state_manager", None)
    if manager is not None:
        await_result = manager.add_error(workflow_id, failed_record, persist=False)
        if hasattr(await_result, "__await__"):
            await await_result


async def _persist_sequence_progress(
    manager: Any,
    *,
    workflow_id: str,
    stage_count: int,
    stage_index: int,
    stages: list[dict[str, Any]],
    envelope_ids: dict[str, str],
    span_tree: dict[str, Any],
) -> None:
    """Persist the sequence's stage records when a state manager exists."""
    if manager is None:
        return
    await_result = manager.update(
        workflow_id=workflow_id,
        stage_count=stage_count,
        stage_index=stage_index,
        stages=stages,
        envelope_ids=envelope_ids,
        span_tree=span_tree,
    )
    if hasattr(await_result, "__await__"):
        await await_result


async def execute_workflow_sequence(
    app: Any,
    sequence: WorkflowSequence | Sequence[Any],
    *,
    repos: Sequence[str] | None = None,
    trace_id: str | TraceId | None = None,
    derived_permission_opt_in: bool = False,
    mcp: Any | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """Execute a linear workflow sequence through the conductor.

    One workflow id, one trace id, one span tree: every stage compiles into
    the conductor's linear DAG, dispatches through ``_dispatch_dag_waves``
    with its explicitly named adapter, and persists its envelope under the
    shared trace id. The first stage runs with the caller's instruction;
    each later stage's prompt folds its predecessor's output in as
    delimited, size-capped quoted data and runs with the reduced permission
    mode for its worker contract unless ``derived_permission_opt_in``.

    A failed stage aborts the sequence (no later stage runs) and the result
    names ``stage_index`` and ``stage_count``. The workflow state record and
    the outcome written by ``finalize_workflow_execution`` are the durable
    record.
    """
    workflow = (
        sequence
        if isinstance(sequence, WorkflowSequence)
        else coerce_sequence(sequence, name=name or "sequence")
    )
    tid = _sequence_trace_id(trace_id)
    stage_count = len(workflow.stages)
    validated_repos = _sequence_repos(workflow, repos, app)
    task = {
        "type": TaskType.WORKFLOW.value,
        "workflow": workflow.name,
        "stage_count": stage_count,
        "stages": [
            {"index": index, "name": stage.name, "adapter": stage.adapter}
            for index, stage in enumerate(workflow.stages)
        ],
    }
    workflow_id = await initialize_workflow_state(
        app, task, SEQUENCE_ADAPTER_NAME, validated_repos
    )
    qc_config = getattr(getattr(app, "config", None), "qc", None)
    if getattr(qc_config, "enabled", False) is True:
        await validate_pre_execution_qc(app, workflow_id, validated_repos)

    _register_sequence_adapters(app)
    sequence_mcp = _resolve_sequence_mcp(app, mcp)
    dag = compile_sequence_dag(workflow, tid)
    controls = _build_sequence_controls(
        workflow,
        workflow_id=workflow_id,
        stage_count=stage_count,
        validated_repos=validated_repos,
        derived_permission_opt_in=derived_permission_opt_in,
    )

    stage_records: list[dict[str, Any]] = []
    envelope_ids: dict[str, str] = {}
    stage_started: dict[str, float] = {}
    stage_prompt_bytes: dict[str, int] = {}
    manager = getattr(app, "workflow_state_manager", None)

    def _on_node_start(node_id: str, control: NodeControl, prompt: str) -> None:
        stage_started[node_id] = time.monotonic()
        stage_prompt_bytes[node_id] = len(prompt.encode("utf-8"))

    async def _on_node_complete(
        node_id: str, handle: NodeHandle, control: NodeControl | None, prompt: str
    ) -> None:
        index = (
            control.stage_index
            if control is not None and control.stage_index is not None
            else 0
        )
        stage = workflow.stages[index] if 0 <= index < stage_count else None
        prompt_bytes = stage_prompt_bytes.pop(node_id, len(prompt.encode("utf-8")))
        started = stage_started.pop(node_id, time.monotonic())
        record = _stage_record(
            workflow_id=workflow_id,
            index=index,
            stage_count=stage_count,
            stage=stage,
            handle=handle,
            control=control,
            prompt_bytes=prompt_bytes,
            duration_seconds=time.monotonic() - started,
            status=handle.status,
            error=None,
        )
        stage_records.append(record)
        envelope_ids[node_id] = handle.envelope_id
        _record_stage_metrics(record)
        if manager is not None:
            await_result = manager.add_result(workflow_id, record, persist=False)
            if hasattr(await_result, "__await__"):
                await await_result

    span_factory = _sequence_stage_span_factory(app, workflow_id, workflow)
    started_at = time.monotonic()
    with _sequence_workflow_span(app, workflow_id):
        failed = await _dispatch_sequence_waves(
            dag=dag,
            tid=tid,
            sequence_mcp=sequence_mcp,
            workflow=workflow,
            controls=controls,
            on_node_start=_on_node_start,
            on_node_complete=_on_node_complete,
            span_factory=span_factory,
        )

    errors: list[dict[str, Any]] = []
    failed_index: int | None = None
    if failed is not None:
        failed_index = failed.stage_index
        await _record_failed_sequence_stage(
            app,
            failed,
            workflow,
            workflow_id=workflow_id,
            stage_count=stage_count,
            controls=controls,
            stage_started=stage_started,
            stage_prompt_bytes=stage_prompt_bytes,
            envelope_ids=envelope_ids,
            stage_records=stage_records,
        )
        failed_record = stage_records[-1]
        errors.append(
            {
                "stage_index": failed_index,
                "stage": failed_record.get("stage"),
                "adapter": failed_record.get("adapter"),
                "error": str(failed),
            }
        )
        successful = [
            r
            for r in stage_records
            if r.get("status") in ("completed", "success", "succeeded", "ok")
        ]
    else:
        successful = list(stage_records)

    stage_index = failed_index if failed_index is not None else stage_count - 1
    span_tree = _build_span_tree(workflow_id, tid, stage_count, stage_records)
    await _persist_sequence_progress(
        manager,
        workflow_id=workflow_id,
        stage_count=stage_count,
        stage_index=stage_index,
        stages=stage_records,
        envelope_ids=envelope_ids,
        span_tree=span_tree,
    )

    execution_time = time.monotonic() - started_at
    result = await finalize_workflow_execution(
        app=app,
        workflow_id=workflow_id,
        adapter_name=SEQUENCE_ADAPTER_NAME,
        task=task,
        validated_repos=validated_repos,
        execution_time=execution_time,
        successful_results=successful,
        errors=errors,
        checkpoint_id=None,
        force_failed=failed is not None,
    )
    result.update(
        {
            "workflow": workflow.name,
            "trace_id": str(tid),
            "stage_index": stage_index,
            "stage_count": stage_count,
            "stages": stage_records,
            "envelope_ids": envelope_ids,
            "span_tree": span_tree,
        }
    )
    if failed is not None:
        result["error"] = str(failed)
        result["failed_stage"] = {
            "stage_index": failed_index,
            "stage": failed.stage_name,
            "adapter": failed.adapter,
        }
    return result


async def get_workflow_status(app: Any, workflow_id: str) -> dict[str, Any]:
    """Return a workflow state record, raising when it does not exist."""
    state = await app.workflow_state_manager.get(workflow_id)
    if state is None:
        raise ConfigurationError(f"Workflow {workflow_id} not found")
    return state


async def cancel_workflow(app: Any, workflow_id: str) -> bool:
    """Record a workflow as cancelled in the state store.

    Recorded as a dropped capability in the control-plane consolidation plan
    (Phase 3 task 3): no adapter implements ``cancel_workflow``, so this
    flips the state record only and does not stop running adapter work.
    """
    state = await app.workflow_state_manager.get(workflow_id)
    if state is None:
        raise ConfigurationError(f"Workflow {workflow_id} not found")
    await app.workflow_state_manager.update(
        workflow_id=workflow_id,
        status="cancelled",
        cancelled_at=datetime.now(UTC).isoformat(),
    )
    return True
