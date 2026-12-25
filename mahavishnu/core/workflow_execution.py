"""Workflow execution helpers for MahavishnuApp.

This module holds the workflow orchestration logic that was previously living
directly on `MahavishnuApp`, keeping the composition root focused on wiring.
"""

from __future__ import annotations

import asyncio
from asyncio import Semaphore
from collections.abc import Awaitable, Callable, Mapping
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
    mahavishnu_workflows_total,
)

from .adapters.base import ExecutionEnvelope
from .errors import (
    AdapterError,
    ConfigurationError,
    ExternalServiceError,
    MahavishnuError,
    ValidationError,
)
from .metrics_schema import AdapterType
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
    app: Any, task: dict[str, Any], adapter_name: str, validated_repos: list[str]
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
                _set_span_attr(leg_span, "adapter", envelope.adapter.value)
                _set_span_attr(
                    leg_span, "terminal_state", envelope.terminal_state.value
                )
                _set_span_attr(leg_span, "exit_code", envelope.exit_code)

                manager = app.workflow_state_manager
                await manager.add_result(workflow_id, result, persist=False)

                repo_processing_time = time.time() - start_repo_time
                completed_repos = await manager.get_completed_count(workflow_id)
                await manager.update_progress(
                    workflow_id,
                    completed_repos + 1,
                    total_repos,
                    persist=False,
                )
                if persist_results:
                    await manager.persist_state()

                if app.observability:
                    app.observability.record_repo_processing_time(
                        repo_path, workflow_id, repo_processing_time
                    )

                if progress_callback:
                    progress_callback(completed_repos + 1, total_repos, repo_path)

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
                await app.workflow_state_manager.add_error(workflow_id, error_info)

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
) -> dict[str, Any]:
    logger = logging.getLogger(__name__)
    final_status = (
        "completed" if not errors else ("partial" if successful_results else "failed")
    )
    task_type = bounded_routing_type(task).value

    # One execution envelope for the workflow, persisted with its state
    # record so get_workflow_status and the outcome writer report the same
    # canonical terminal state.
    terminal_state = canonical_terminal_state(final_status)
    session_id = _workflow_session_id(workflow_id)
    exit_code = _aggregate_exit_codes(successful_results)
    permission_mode = task.get("permission_mode") if isinstance(task, Mapping) else None
    permission_mode_opt_in = bool(
        task.get("permission_mode_opt_in", False)
        if isinstance(task, Mapping)
        else False
    )
    input_derived = bool(
        task.get("input_derived", False) if isinstance(task, Mapping) else False
    )
    envelope_error: McpErrorEnvelope | None = None
    if terminal_state is ExecutionLifecycle.FAILED:
        failure_message = (
            "; ".join(str(item.get("error", "workflow failed")) for item in errors)
            or f"workflow {workflow_id} failed"
        )
        envelope_error = McpErrorEnvelope(
            error_code="WORKFLOW_FAILED",
            message=failure_message,
            details={"workflow_id": workflow_id, "adapter": adapter_name},
        )
    envelope = ExecutionEnvelope(
        execution_id=workflow_id,
        session_id=session_id,
        adapter=AdapterType(adapter_name),
        terminal_state=terminal_state,
        exit_code=exit_code,
        payload={
            "task_type": task_type,
            "adapter": adapter_name,
            "repos": list(validated_repos),
            "results": successful_results,
            "errors": errors,
        },
        error=envelope_error,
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

    if app.config.session.enabled and checkpoint_id:
        await app.session_buddy.update_checkpoint(
            checkpoint_id,
            final_status,
            result={
                "successful_repos": len(successful_results),
                "failed_repos": len(errors),
                "execution_time": execution_time,
            },
        )

    if app.config.qc.enabled:
        qc_result = await app.qc.validate_post_execution(validated_repos)
        if not qc_result:
            logger.warning(
                "Post-execution QC check failed for repos: %s", validated_repos
            )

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
    app.active_workflows.discard(workflow_id)
    app._update_workflow_runtime_gauges()

    # G6 contract: substrate failures never raise to the producer. The
    # terminal-state mapping table in core/status.py is the one place the
    # store, outcome and WorkflowStatus vocabularies meet, so ``partial`` is
    # persisted as ``partial`` (never corrupted into ``cancelled``).
    finished_at = datetime.now(UTC)
    started_at = finished_at - timedelta(seconds=execution_time)
    if _workflow_outcome_v1_enabled():
        try:
            record_workflow_outcome(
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
            checkpoint_id, "failed", result={"error": str(error)}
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
        app, task, adapter_name, validated_repos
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
        app, task, adapter_name, validated_repos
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
            last_error = "All adapters failed"
            succeeded = False
            for adapter_type in chain:
                adapter = _adapter_from_app(app, adapter_type)
                if adapter is None:
                    continue
                try:
                    projected = envelope.for_adapter(adapter_type.value)
                    raw_result = await adapter.execute(task=projected, repos=task_repos)
                    if (
                        isinstance(raw_result, dict)
                        and raw_result.get("success") is False
                    ):
                        raise RuntimeError(
                            raw_result.get("error")
                            or "Adapter returned unsuccessful result"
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
                succeeded = True
                entry = {
                    "task_index": index,
                    "task_id": envelope.id,
                    "adapter": adapter_type.value,
                    "fallback_chain": [a.value for a in chain],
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
                        "fallback_chain": [a.value for a in chain],
                    },
                )
                break
            if not succeeded:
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
