"""Dead Letter Queue integration with workflow execution.

This module provides integration between the Dead Letter Queue and the
existing workflow execution system. It automatically captures failed
workflows and enqueues them for reprocessing based on configurable policies.

Example:
    >>> from mahavishnu.core import MahavishnuApp
    >>> app = MahavishnuApp()
    >>>
    >>> # DLQ is automatically integrated
    >>> # Failed workflows are automatically enqueued
    >>>
    >>> # Start DLQ retry processor
    >>> await app.start_dlq_processor()
    >>>
    >>> # Check DLQ statistics
    >>> stats = await app.dlq.get_statistics()
    >>> print(f"DLQ size: {stats['queue_size']}")
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
import logging
from typing import Any

from .dead_letter_queue import DeadLetterQueue, FailedTask, RetryPolicy
from .errors import AdapterError
from .paths import get_state_path
from .resilience import ErrorCategory

#: Shared on-disk DLQ state so the CLI and MCP server see the same tasks.
DLQ_STATE_PATH = get_state_path("dlq", "tasks.json")


class DLQIntegrationStrategy(StrEnum):
    """Integration strategy for DLQ with workflow execution."""

    AUTOMATIC = "automatic"  # Automatically enqueue all failed workflows
    SELECTIVE = "selective"  # Enqueue based on error classification
    MANUAL = "manual"  # Only enqueue when explicitly requested
    DISABLED = "disabled"  # Never use DLQ


class DLQIntegration:
    """Integration layer for Dead Letter Queue with workflow execution.

    This class provides:
    - Automatic capture of failed workflows
    - Error classification for intelligent retry decisions
    - Configurable integration strategies
    - Metrics and observability
    - Manual intervention capabilities

    Example:
        >>> integration = DLQIntegration(app, dlq)
        >>>
        >>> # Enable automatic integration
        >>> integration.set_strategy(DLQIntegrationStrategy.AUTOMATIC)
        >>>
        >>> # Execute workflow with DLQ protection
        >>> result = await integration.execute_with_dlq(
        ...     task={"type": "code_sweep"},
        ...     adapter_name="llamaindex",
        ...     repos=["/path/to/repo"]
        ... )
    """

    def __init__(self, app, dlq: DeadLetterQueue):
        """Initialize DLQ integration.

        Args:
            app: MahavishnuApp instance
            dlq: DeadLetterQueue instance
        """
        self.app = app
        self.dlq = dlq
        self._strategy = DLQIntegrationStrategy.AUTOMATIC
        self._logger = logging.getLogger(__name__)

        # Statistics
        self._stats = {
            "workflows_executed": 0,
            "workflows_failed": 0,
            "auto_enqueued": 0,
            "manually_enqueued": 0,
            "skipped_permanent": 0,
            "skipped_permission": 0,
            "state_persist_failed": 0,
        }

    def set_strategy(self, strategy: DLQIntegrationStrategy) -> None:
        """Set the DLQ integration strategy.

        Args:
            strategy: Integration strategy to use
        """
        self._strategy = strategy
        self._logger.info(f"DLQ integration strategy set to: {strategy.value}")

    def get_strategy(self) -> DLQIntegrationStrategy:
        """Get current DLQ integration strategy.

        Returns:
            Current integration strategy
        """
        return self._strategy

    async def should_enqueue(
        self, error: Exception, error_category: ErrorCategory | None = None
    ) -> bool:
        """Determine if a failed workflow should be enqueued in DLQ.

        Args:
            error: The exception that occurred
            error_category: Classified error category

        Returns:
            True if workflow should be enqueued
        """
        # DISABLED strategy - never enqueue
        if self._strategy == DLQIntegrationStrategy.DISABLED:
            return False

        # MANUAL strategy - only enqueue explicitly
        if self._strategy == DLQIntegrationStrategy.MANUAL:
            return False

        # AUTOMATIC strategy - enqueue all failures
        if self._strategy == DLQIntegrationStrategy.AUTOMATIC:
            return True

        # SELECTIVE strategy - enqueue based on error category
        if self._strategy == DLQIntegrationStrategy.SELECTIVE:
            if error_category is None:
                # Classify error if not provided
                error_category = await self.app.error_recovery_manager.classify_error(
                    error
                )

            # Enqueue transient and network errors (likely to succeed on retry)
            # Skip permanent, permission, and validation errors (won't succeed)
            if error_category in (
                ErrorCategory.TRANSIENT,
                ErrorCategory.NETWORK,
            ):
                return True

            # Resource errors - sometimes worth retrying
            return error_category == ErrorCategory.RESOURCE

        return False

    async def determine_retry_policy(
        self, error: Exception, error_category: ErrorCategory | None = None
    ) -> RetryPolicy:
        """Determine appropriate retry policy based on error.

        Args:
            error: The exception that occurred
            error_category: Classified error category

        Returns:
            Recommended retry policy
        """
        if error_category is None:
            error_category = await self.app.error_recovery_manager.classify_error(error)

        # Transient errors - exponential backoff
        if error_category == ErrorCategory.TRANSIENT:
            return RetryPolicy.EXPONENTIAL

        # Network errors - exponential backoff (longer delays)
        if error_category == ErrorCategory.NETWORK:
            return RetryPolicy.EXPONENTIAL

        # Resource errors - linear backoff
        if error_category == ErrorCategory.RESOURCE:
            return RetryPolicy.LINEAR

        # Permission errors - never retry
        if error_category == ErrorCategory.PERMISSION:
            return RetryPolicy.NEVER

        # Validation errors - never retry
        if error_category == ErrorCategory.VALIDATION:
            return RetryPolicy.NEVER

        # Permanent errors - never retry
        if error_category == ErrorCategory.PERMANENT:
            return RetryPolicy.NEVER

        # Default to exponential
        return RetryPolicy.EXPONENTIAL

    async def enqueue_failed_workflow(
        self,
        task_id: str,
        task: dict[str, Any],
        repos: list[str],
        error: Exception,
        retry_policy: RetryPolicy | None = None,
        max_retries: int | None = None,
        metadata: dict[str, Any] | None = None,
        adapter_name: str | None = None,
    ) -> FailedTask | None:
        """Enqueue a failed workflow in the DLQ.

        Args:
            task_id: Workflow ID
            task: Task specification
            repos: Repository paths
            error: Exception that occurred
            retry_policy: Optional retry policy (auto-detected if not provided)
            max_retries: Optional max retries (uses config default if not provided)
            metadata: Optional additional context
            adapter_name: Adapter that failed the workflow, recorded for retries

        Returns:
            FailedTask if enqueued, None if skipped
        """
        # Classify error
        error_category = await self.app.error_recovery_manager.classify_error(error)

        # Check if should enqueue
        should_enqueue = await self.should_enqueue(error, error_category)

        if not should_enqueue:
            self._stats["skipped_permanent"] += 1
            self._logger.info(
                f"Skipping DLQ enqueue for {task_id}: {error_category.value} error"
            )
            return None

        # Determine retry policy if not provided
        if retry_policy is None:
            retry_policy = await self.determine_retry_policy(error, error_category)

        # Determine max retries if not provided
        if max_retries is None:
            max_retries = getattr(self.app.config, "dlq_default_max_retries", 3)

        # Prepare metadata
        dlq_metadata = {
            "enqueued_at": datetime.now(UTC).isoformat(),
            "enqueued_by": "automatic"
            if self._strategy != DLQIntegrationStrategy.MANUAL
            else "manual",
            "original_error_type": type(error).__name__,
        }
        if metadata:
            dlq_metadata.update(metadata)
        if adapter_name:
            dlq_metadata["adapter"] = adapter_name

        # Enqueue in DLQ
        try:
            failed_task = await self.dlq.enqueue(
                task_id=task_id,
                task=task,
                repos=repos,
                error=str(error),
                retry_policy=retry_policy,
                max_retries=max_retries,
                metadata=dlq_metadata,
                error_category=error_category.value,
                adapter=adapter_name,
            )

            self._stats["auto_enqueued"] += 1
            state_persisted = bool(getattr(failed_task, "state_persisted", True))
            if not state_persisted:
                self._stats["state_persist_failed"] += 1
                self._logger.error(
                    "Enqueued workflow %s in DLQ memory, but its state write "
                    "failed; the entry stays pending a later persist",
                    task_id,
                )
            self._logger.warning(
                f"Enqueued workflow {task_id} in DLQ: {error} "
                f"(policy={retry_policy.value}, category={error_category.value})"
            )

            return failed_task

        except ValueError as e:
            # DLQ is full
            self._logger.error(
                f"Failed to enqueue workflow {task_id}: DLQ is full: {e}"
            )
            return None

    async def execute_with_dlq(
        self,
        task: dict[str, Any],
        adapter_name: str,
        repos: list[str] | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute a workflow with automatic DLQ protection.

        If the workflow fails, it will automatically be enqueued in the DLQ
        based on the integration strategy and error classification.

        Args:
            task: Task specification
            adapter_name: Adapter to use
            repos: Optional repositories
            user_id: Optional user ID

        Returns:
            Workflow execution result

        Raises:
            AdapterError: If workflow execution fails and is not enqueued
        """
        import uuid

        self._stats["workflows_executed"] += 1

        # Generate workflow ID
        workflow_id = task.get(
            "id", f"wf_{uuid.uuid4().hex[:8]}_{task.get('type', 'default')}"
        )

        try:
            # Execute the workflow
            result = await self.app.execute_workflow_parallel(
                task=task,
                adapter_name=adapter_name,
                repos=repos,
                user_id=user_id,
            )

            return result

        except Exception as e:
            self._stats["workflows_failed"] += 1

            # Try to enqueue in DLQ
            failed_task = await self.enqueue_failed_workflow(
                task_id=workflow_id,
                task=task,
                repos=repos or [],
                error=e,
                adapter_name=adapter_name,
            )

            if failed_task:
                # Enqueued successfully - return error info. A failed local
                # state write leaves the task only in memory; report that
                # rather than claiming a durable enqueue.
                state_persisted = bool(getattr(failed_task, "state_persisted", True))
                payload: dict[str, Any] = {
                    "workflow_id": workflow_id,
                    "status": "failed",
                    "error": str(e),
                    "error_type": type(e).__name__,
                    "dlq_enqueued": state_persisted,
                    "dlq_task_id": failed_task.task_id,
                    "retry_policy": failed_task.retry_policy.value,
                    "max_retries": failed_task.max_retries,
                }
                if not state_persisted:
                    payload["dlq_state_error"] = (
                        "state write failed; task exists only in memory "
                        "until the next persist"
                    )
                return payload
            else:
                # Not enqueued - re-raise the exception
                raise AdapterError(
                    message=f"Workflow execution failed and not enqueued in DLQ: {e}",
                    details={
                        "workflow_id": workflow_id,
                        "adapter": adapter_name,
                        "error": str(e),
                        "error_type": type(e).__name__,
                        "dlq_reason": "skipped_by_policy",
                    },
                ) from e

    async def get_statistics(self) -> dict[str, Any]:
        """Get integration statistics.

        Returns:
            Dictionary with integration metrics
        """
        return {
            "strategy": self._strategy.value,
            "workflows_executed": self._stats["workflows_executed"],
            "workflows_failed": self._stats["workflows_failed"],
            "auto_enqueued": self._stats["auto_enqueued"],
            "manually_enqueued": self._stats["manually_enqueued"],
            "skipped_permanent": self._stats["skipped_permanent"],
            "skipped_permission": self._stats["skipped_permission"],
            "state_persist_failed": self._stats["state_persist_failed"],
            "enqueue_rate": round(
                self._stats["auto_enqueued"]
                / max(self._stats["workflows_failed"], 1)
                * 100,
                2,
            ),
        }

    def reset_statistics(self) -> None:
        """Reset integration statistics."""
        for key in self._stats:
            self._stats[key] = 0
        self._logger.info("DLQ integration statistics reset")


def _opensearch_client(app: Any) -> Any:
    """Return the app's OpenSearch analytics client, if one is configured."""
    integration = getattr(app, "opensearch_integration", None)
    if integration is None:
        return None
    analytics = getattr(integration, "analytics", None)
    return getattr(analytics, "client", None)


async def enqueue_workflow_failure(
    app: Any,
    *,
    workflow_id: str,
    task: dict[str, Any],
    repos: list[str],
    error: Exception,
    adapter_name: str | None,
) -> FailedTask | None:
    """Enqueue a failed workflow when the app has a DLQ integration.

    Failure paths call this best-effort: DLQ problems must not mask the
    original workflow error or prevent the failure state from being reported.
    """
    integration = getattr(app, "dlq_integration", None)
    if not isinstance(integration, DLQIntegration):
        return None
    try:
        return await integration.enqueue_failed_workflow(
            task_id=workflow_id,
            task=task,
            repos=repos,
            error=error,
            adapter_name=adapter_name,
        )
    except Exception:  # noqa: BLE001, RUF100  # failure hook: DLQ errors must not mask the workflow error
        logging.getLogger(__name__).exception(
            "Failed to enqueue workflow %s in DLQ", workflow_id
        )
        return None


def create_dlq_integration(app: Any) -> DLQIntegration:
    """Create and configure DLQ integration for an app.

    Synchronous by design: it performs no awaitable work and ``bootstrap``
    calls it from synchronous app initialization. Callers that previously
    awaited this coroutine (it was ``async def`` before the heal-loop
    consolidation) should drop the ``await``.

    Args:
        app: MahavishnuApp instance

    Returns:
        Configured DLQIntegration instance
    """
    # Create DLQ if it doesn't exist
    if not hasattr(app, "dlq") or app.dlq is None:
        # ``app.config`` is MahavishnuSettings; ``dlq`` is a DLQConfig (see
        # mahavishnu/core/config.py:DLQConfig). Mirrors the
        # ``dlq.fail_on_opensearch_unavailable`` opt-in policy — see
        # docs/followups/2026-06-29-dlq-silent-fallback.md and
        # docs/plans/2026-07-16-dlq-fail-closed-wiring.md.
        app.dlq = DeadLetterQueue(
            max_size=app.config.dlq.max_size,
            fail_on_opensearch_unavailable=app.config.dlq.fail_on_opensearch_unavailable,
            state_path=DLQ_STATE_PATH,
            opensearch_client=_opensearch_client(app),
            observability_manager=app.observability,
        )

    # Create integration
    integration = DLQIntegration(app, app.dlq)

    # Set strategy from config
    strategy_str = getattr(app.config, "dlq_integration_strategy", "automatic")
    try:
        strategy = DLQIntegrationStrategy(strategy_str)
        integration.set_strategy(strategy)
    except ValueError:
        # Invalid strategy, use automatic as default
        integration.set_strategy(DLQIntegrationStrategy.AUTOMATIC)

    return integration
