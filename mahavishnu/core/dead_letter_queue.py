"""Dead Letter Queue for failed workflow reprocessing.

This module provides a robust dead letter queue (DLQ) system for handling failed
workflow executions with configurable retry policies, exponential backoff, and
automatic reprocessing. Failed workflows are never lost and can be recovered
manually or automatically.

Key Features:
- Configurable retry policies (never, linear, exponential, immediate)
- Automatic retry with exponential backoff
- Persistent queue storage (OpenSearch + in-memory fallback)
- Circuit breaker integration
- Observability and metrics
- Manual reprocessing capabilities
- Dead letter archival

Example:
    >>> from mahavishnu.core import MahavishnuApp
    >>> app = MahavishnuApp()
    >>> dlq = app.dlq
    >>>
    >>> # Enqueue failed task
    >>> await dlq.enqueue(
    ...     task_id="wf_abc123",
    ...     task={"type": "code_sweep"},
    ...     repos=["/path/to/repo"],
    ...     error="Connection timeout",
    ...     retry_policy=RetryPolicy.EXPONENTIAL,
    ...     max_retries=3
    ... )
    >>>
    >>> # Start automatic retry processor
    >>> await dlq.start_retry_processor()
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx2 as httpx

# Imported here for the fail-closed helper. See followup
# ``docs/followups/2026-06-29-dlq-silent-fallback.md`` for the opt-in flag.
from mahavishnu.core.atomic import atomic_write_text
from mahavishnu.core.errors import ExternalServiceError, MahavishnuError
from mahavishnu.core.locked_state_store import (
    StateLockTimeoutError,
    merge_records_locked,
    mutate_records_locked,
    state_file_signature,
)
from mahavishnu.core.opensearch_constants import OPENSEARCH_AVAILABLE
from mahavishnu.core.status import DeadLetterStatus

if TYPE_CHECKING:
    from mahavishnu.core.dlq_metrics import DLQMetrics

if TYPE_CHECKING:
    from collections.abc import Callable

    try:
        from opensearchpy import AsyncOpenSearch
    except ImportError:
        AsyncOpenSearch = Any


#: Failures of a pluggable retry callback (the production callback runs a
#: workflow, whose ``execute_workflow`` raises ``AdapterError`` /
#: ``ValidationError`` / ``ExternalServiceError`` — all ``MahavishnuError``):
#: network/IO failures (``httpx.HTTPError``/``OSError``), runtime and
#: malformed-payload errors (``RuntimeError``/``ValueError``/``TypeError``),
#: lookup and attribute errors. Anything else is a programming error and
#: propagates to the retry loop's own background-task guard.
_CALLBACK_ERRORS: tuple[type[Exception], ...] = (
    MahavishnuError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
)

#: Failures serializing a ``FailedTask`` for persistence: a corrupted record
#: with a non-datetime timestamp or non-enum policy/status raises
#: ``AttributeError`` or ``TypeError``/``ValueError``.
_TASK_SERIALIZE_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    TypeError,
    ValueError,
)


def _opensearch_errors() -> tuple[type[Exception], ...]:
    """Return OpenSearch's exception bases, or nothing when absent.

    ``OpenSearchException`` covers transport and HTTP status errors and
    response serialization; ``ImproperlyConfigured`` is the client's error
    when no connection can be selected. Resolved when a handler runs rather
    than at import: the package is optional and exception classes match by
    identity.
    """
    try:
        from opensearchpy.exceptions import (
            ImproperlyConfigured,
            OpenSearchException,
        )
    except ImportError:
        return ()
    return (OpenSearchException, ImproperlyConfigured)


def _opensearch_client_usable(client: Any) -> bool:
    """Return True when ``client`` is a live, non-mock OpenSearch client.

    ``unittest.mock`` doubles and the ``MockAsyncOpenSearch`` fallback are
    not a live index: writing to them reports success while dropping the
    task, so availability checks treat them as absent. Mock objects expose
    a truthy ``is_mock`` attribute and the fallback sets it explicitly.
    """
    if client is None or not OPENSEARCH_AVAILABLE:
        return False
    return not bool(getattr(client, "is_mock", False))


class RetryPolicy(StrEnum):
    """Retry policy strategies for failed tasks."""

    NEVER = "never"  # Never retry - manual intervention only
    LINEAR = "linear"  # Linear backoff: 5min, 10min, 15min, ...
    EXPONENTIAL = "exponential"  # Exponential backoff: 1min, 2min, 4min, 8min, ... (capped at 60min)
    IMMEDIATE = "immediate"  # Retry immediately on next processor cycle


@dataclass
class FailedTask:
    """A failed workflow task awaiting retry or recovery.

    Attributes:
        task_id: Unique identifier for the task
        task: Original task specification
        repos: List of repository paths the task was processing
        error: Error message from the failure
        failed_at: Timestamp when the task first failed
        retry_count: Number of retry attempts made
        max_retries: Maximum number of retry attempts allowed
        retry_policy: Strategy for calculating retry delays
        next_retry_at: Timestamp when the next retry should be attempted
        status: Current status in the DLQ
        metadata: Additional context about the failure
        error_category: Categorized error type (transient, permanent, etc.)
        last_error: Most recent error message
        total_attempts: Total number of execution attempts
        adapter: Adapter that failed the workflow, when known
        claimed_at: When a healer claimed this task as RETRYING, for lease expiry
    """

    task_id: str
    task: dict[str, Any]
    repos: list[str]
    error: str
    failed_at: datetime
    retry_count: int = 0
    max_retries: int = 3
    retry_policy: RetryPolicy = RetryPolicy.EXPONENTIAL
    next_retry_at: datetime | None = None
    status: DeadLetterStatus = DeadLetterStatus.PENDING
    metadata: dict[str, Any] = field(default_factory=dict)
    error_category: str | None = None
    last_error: str | None = None
    total_attempts: int = 1
    adapter: str | None = None
    claimed_at: datetime | None = None
    #: Whether the local state-file write that recorded this task succeeded.
    #: Runtime-only signal (not serialized): ``False`` means the task is held
    #: only in memory until a later persist retries the write.
    state_persisted: bool = field(default=True, compare=False, repr=False)

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for storage/serialization."""
        return {
            "task_id": self.task_id,
            "task": self.task,
            "repos": self.repos,
            "error": self.error,
            "failed_at": self.failed_at.isoformat(),
            "retry_count": self.retry_count,
            "max_retries": self.max_retries,
            "retry_policy": self.retry_policy.value,
            "next_retry_at": self.next_retry_at.isoformat()
            if self.next_retry_at
            else None,
            "status": self.status.value,
            "metadata": self.metadata,
            "error_category": self.error_category,
            "last_error": self.last_error,
            "total_attempts": self.total_attempts,
            "adapter": self.adapter,
            "claimed_at": self.claimed_at.isoformat() if self.claimed_at else None,
            "updated_at": datetime.now(UTC).isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FailedTask:
        """Create FailedTask from dictionary."""
        # Convert ISO format strings back to datetime objects
        failed_at = (
            datetime.fromisoformat(data["failed_at"])
            if data.get("failed_at")
            else datetime.now(UTC)
        )

        next_retry_at = None
        if data.get("next_retry_at"):
            next_retry_at = datetime.fromisoformat(data["next_retry_at"])

        claimed_at = None
        claimed_at_value = data.get("claimed_at")
        if isinstance(claimed_at_value, str) and claimed_at_value:
            claimed_at = datetime.fromisoformat(claimed_at_value)

        # Convert string enums back to enums
        retry_policy = RetryPolicy(data.get("retry_policy", RetryPolicy.EXPONENTIAL))
        status = DeadLetterStatus(data.get("status", DeadLetterStatus.PENDING))

        return cls(
            task_id=data["task_id"],
            task=data["task"],
            repos=data["repos"],
            error=data["error"],
            failed_at=failed_at,
            retry_count=data.get("retry_count", 0),
            max_retries=data.get("max_retries", 3),
            retry_policy=retry_policy,
            next_retry_at=next_retry_at,
            status=status,
            metadata=data.get("metadata", {}),
            error_category=data.get("error_category"),
            last_error=data.get("last_error"),
            total_attempts=data.get("total_attempts", 1),
            adapter=data.get("adapter"),
            claimed_at=claimed_at,
        )

    def is_due(self, now: datetime | None = None) -> bool:
        """Return whether this task is due for an automatic retry attempt."""
        if self.status != DeadLetterStatus.PENDING:
            return False
        if self.retry_count >= self.max_retries:
            return False
        if self.retry_policy == RetryPolicy.NEVER or self.next_retry_at is None:
            return False
        return self.next_retry_at <= (now or datetime.now(UTC))


class DeadLetterQueue:
    """Dead Letter Queue for failed workflow reprocessing.

    The DLQ provides robust handling of failed workflows with:
    - Configurable retry policies with exponential backoff
    - Persistent storage (OpenSearch) with in-memory fallback
    - Automatic background retry processor
    - Manual reprocessing and inspection capabilities
    - Full observability and metrics

    Example:
        >>> dlq = DeadLetterQueue(max_size=10000)
        >>>
        >>> # Enqueue a failed task
        >>> await dlq.enqueue(
        ...     task_id="wf_abc123",
        ...     task={"type": "code_sweep"},
        ...     repos=["/path/to/repo"],
        ...     error="Connection timeout",
        ...     retry_policy=RetryPolicy.EXPONENTIAL,
        ...     max_retries=3
        ... )
        >>>
        >>> # Start automatic retry processor
        >>> await dlq.start_retry_processor(callback=retry_callback)
        >>>
        >>> # Or manually retry a specific task
        >>> await dlq.retry_task("wf_abc123")
        >>>
        >>> # Get queue statistics
        >>> stats = await dlq.get_statistics()
    """

    def __init__(
        self,
        max_size: int = 10000,
        opensearch_client: AsyncOpenSearch | None = None,
        observability_manager: Any = None,
        *,
        fail_on_opensearch_unavailable: bool = False,
        state_path: Path | str | None = None,
        claim_stale_after_seconds: float = 3600.0,
    ):
        """Initialize the Dead Letter Queue.

        Args:
            max_size: Maximum number of tasks to keep in queue
            opensearch_client: Optional OpenSearch client for persistent storage
            observability_manager: Optional observability manager for metrics
            fail_on_opensearch_unavailable: When True, ``enqueue`` raises
                :class:`ExternalServiceError` instead of silently dropping the
                task to the per-process in-memory fallback when OpenSearch is
                unavailable. Default ``False`` preserves the original silent
                fallback (back-compat). Mirrors the
                ``dlq.fail_on_opensearch_unavailable`` setting in
                ``MahavishnuSettings``.
            state_path: Optional JSON file used to persist the queue across
                processes. When omitted, the queue stays in memory (plus
                OpenSearch when configured).
            claim_stale_after_seconds: How long a RETRYING claim is honoured
                before another healer may take the task over. A healer killed
                mid-retry leaves its claim behind; after this window the task
                is reclaimable instead of stuck forever.
        """
        self._max_size = max_size
        self._opensearch: Any = opensearch_client
        self._observability = observability_manager
        self._fail_on_opensearch_unavailable = fail_on_opensearch_unavailable
        self._state_path = Path(state_path) if state_path is not None else None
        self._claim_stale_after_seconds = claim_stale_after_seconds
        self._state_signature: tuple[int, int, int] | None = None
        self._queue: list[FailedTask] = []
        self._task_index: dict[str, int] = {}
        self._mutation_counter = 0
        self._dirty: dict[str, int] = {}
        self._removed: dict[str, int] = {}
        self._metrics: DLQMetrics | None = None  # lazy: get_dlq_metrics() on first use
        self._lock = asyncio.Lock()
        self._persist_lock = asyncio.Lock()
        self._retry_task: asyncio.Task | None = None
        self._is_running = False
        self._retry_callback: Callable | None = None
        self._retry_interval_seconds = 60  # Check every minute
        self._logger = logging.getLogger(__name__)

        # Statistics
        self._stats = {
            "enqueued_total": 0,
            "retry_success": 0,
            "retry_failed": 0,
            "exhausted": 0,
            "manually_retried": 0,
            "archived": 0,
        }

        if self._state_path is not None:
            self._load_state()

    def _has_opensearch_client(self) -> bool:
        """Return True when a live OpenSearch client is configured."""
        return _opensearch_client_usable(self._opensearch)

    def _file_signature(self) -> tuple[int, int, int] | None:
        """Return the state file's identity, or None when it does not exist."""
        if self._state_path is None:
            return None
        return state_file_signature(
            self._state_path, logger=self._logger, label="dead letter queue state"
        )

    @staticmethod
    def _extract_task_records(payload: Any) -> dict[str, Any]:
        """Extract task-id-keyed records from a persisted state document."""
        if not isinstance(payload, dict):
            return {}
        items = payload.get("tasks", [])
        if not isinstance(items, list):
            return {}
        records: dict[str, Any] = {}
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("task_id"), str):
                records[item["task_id"]] = item
        return records

    @staticmethod
    def _build_task_payload(records: dict[str, Any]) -> dict[str, Any]:
        """Rebuild the persisted state document from keyed task records."""
        return {"tasks": list(records.values())}

    @staticmethod
    def _parse_state_text(text: str) -> list[FailedTask]:
        """Parse persisted JSON state into failed tasks."""
        payload = json.loads(text)
        items = payload.get("tasks", []) if isinstance(payload, dict) else []
        return [FailedTask.from_dict(item) for item in items if isinstance(item, dict)]

    def _load_state(self) -> None:
        """Load persisted tasks from the local state file, if present."""
        if self._state_path is None:
            return
        signature = self._file_signature()
        if signature is None or not self._state_path.is_file():
            return
        try:
            text = self._state_path.read_text(encoding="utf-8")
            self._queue = self._parse_state_text(text)
            self._rebuild_task_index_locked()
        except OSError, ValueError, KeyError, TypeError, AttributeError:
            self._logger.exception(
                "Failed to load dead letter queue state from %s", self._state_path
            )
        self._state_signature = signature

    def _mark_dirty_locked(self, task_id: str) -> None:
        """Record an upsert that still needs to reach the state file."""
        self._mutation_counter += 1
        self._dirty[task_id] = self._mutation_counter
        self._removed.pop(task_id, None)

    def _mark_removed_locked(self, task_id: str) -> None:
        """Record a removal that still needs to reach the state file."""
        self._mutation_counter += 1
        self._removed[task_id] = self._mutation_counter
        self._dirty.pop(task_id, None)

    def _apply_local_pending_locked(self, loaded: list[FailedTask]) -> list[FailedTask]:
        """Overlay unpersisted local mutations on tasks loaded from disk."""
        by_id = {task.task_id: task for task in loaded}
        for task_id in self._removed:
            by_id.pop(task_id, None)
        current = {task.task_id: task for task in self._queue}
        for task_id in self._dirty:
            task = current.get(task_id)
            if task is not None:
                by_id[task_id] = task
        return list(by_id.values())

    async def _refresh_state_locked(self) -> None:
        """Reload the state file when another process has changed it.

        The caller must hold ``self._lock``. A stat check keeps the common
        unchanged case cheap; when the file changed, the in-memory queue is
        replaced with the persisted state so the next mutation applies on top
        of the other process's writes instead of overwriting them. Local
        mutations that have not been persisted yet are re-applied on top.
        """
        if self._state_path is None:
            return
        try:
            stat = await asyncio.to_thread(self._state_path.stat)
        except FileNotFoundError:
            if self._state_signature is not None:
                self._queue = self._apply_local_pending_locked([])
                self._rebuild_task_index_locked()
                self._state_signature = None
            return
        except OSError:
            self._logger.exception(
                "Failed to stat dead letter queue state %s", self._state_path
            )
            return
        signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        if signature == self._state_signature:
            return
        try:
            text = await asyncio.to_thread(self._state_path.read_text, encoding="utf-8")
            self._queue = self._apply_local_pending_locked(self._parse_state_text(text))
            self._rebuild_task_index_locked()
        except OSError, ValueError, KeyError, TypeError, AttributeError:
            self._logger.exception(
                "Failed to reload dead letter queue state from %s",
                self._state_path,
            )
        self._state_signature = signature

    @staticmethod
    def _retry_payload(failed_task: FailedTask) -> dict[str, Any]:
        """Return the callback task payload with the failed adapter preserved."""
        if failed_task.adapter is None:
            return failed_task.task
        if failed_task.task.get("adapter") == failed_task.adapter:
            return failed_task.task
        return {**failed_task.task, "adapter": failed_task.adapter}

    def _persist_merged_sync(
        self,
        dirty_payloads: dict[str, dict[str, Any]],
        removed_ids: set[str],
    ) -> None:
        """Merge local changes into the on-disk state under a file lock."""
        if self._state_path is None:
            return
        merge_records_locked(
            self._state_path,
            dirty_payloads,
            removed_ids,
            parse_records=self._extract_task_records,
            build_payload=self._build_task_payload,
            writer=atomic_write_text,
            logger=self._logger,
            parse_error_message=(
                "Failed to parse dead letter queue state for merge: %s"
            ),
        )

    def _claim_age_seconds(
        self,
        claimed_at: datetime | str | None,
        *,
        now: datetime | None = None,
    ) -> float | None:
        """Return how long ago a claim was taken, or None when unreadable."""
        if claimed_at is None:
            return None
        if isinstance(claimed_at, str):
            try:
                parsed = datetime.fromisoformat(claimed_at)
            except ValueError:
                return None
        else:
            parsed = claimed_at
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return ((now or datetime.now(UTC)) - parsed).total_seconds()

    def _is_claim_stale(
        self,
        claimed_at: datetime | str | None,
        *,
        now: datetime | None = None,
    ) -> bool:
        """Return whether a RETRYING claim is past its lease window."""
        age = self._claim_age_seconds(claimed_at, now=now)
        if age is None:
            # A legacy or malformed RETRYING record has no usable lease.
            return True
        return age >= self._claim_stale_after_seconds

    def _is_stale_retrying(self, task: FailedTask, *, now: datetime) -> bool:
        """Return whether ``task`` is a RETRYING task whose claim expired."""
        return task.status == DeadLetterStatus.RETRYING and self._is_claim_stale(
            task.claimed_at, now=now
        )

    def is_retrying_claim_stale(
        self, task: FailedTask, *, now: datetime | None = None
    ) -> bool:
        """Return whether ``task`` holds a RETRYING claim past its lease."""
        return self._is_stale_retrying(task, now=now or datetime.now(UTC))

    def _claim_task_sync(
        self,
        task_id: str,
        payload: dict[str, Any],
        *,
        allow_insert: bool,
    ) -> tuple[bool, tuple[int, int, int] | None, str | None]:
        """Mark a task RETRYING on disk under the shared lock, or refuse.

        The claim is accepted when the task is still PENDING on disk (or was
        never persisted by this process, ``allow_insert``) or when a previous
        RETRYING lease has expired past ``claim_stale_after_seconds``, so a
        second healer cannot execute the same task and a healer killed
        mid-retry does not leave the task stuck forever. Returns
        ``(claimed, signature, refusal_reason)``; the reason is
        ``"in_flight"`` when another healer holds a live RETRYING claim and
        ``"not_pending"`` when the task was completed, removed or otherwise
        left the pending state.
        """
        if self._state_path is None:
            return True, None, None

        def _claim(
            records: dict[str, Any], file_exists: bool
        ) -> tuple[dict[str, Any] | None, tuple[bool, str | None]]:
            current = records.get(task_id)
            if current is None:
                if file_exists and not allow_insert:
                    return None, (False, "not_pending")
            elif current.get("status") != DeadLetterStatus.PENDING.value:
                is_retrying = current.get("status") == DeadLetterStatus.RETRYING.value
                if not (
                    is_retrying and self._is_claim_stale(current.get("claimed_at"))
                ):
                    reason = "in_flight" if is_retrying else "not_pending"
                    return None, (False, reason)
            records[task_id] = payload
            return records, (True, None)

        (claimed, reason), wrote = mutate_records_locked(
            self._state_path,
            _claim,
            parse_records=self._extract_task_records,
            build_payload=self._build_task_payload,
            writer=atomic_write_text,
            logger=self._logger,
            parse_error_message=(
                "Failed to parse dead letter queue state for claim: %s"
            ),
        )
        return claimed, self._file_signature() if wrote else None, reason

    async def _claim_for_retry_locked(
        self, failed_task: FailedTask
    ) -> tuple[FailedTask | None, str | None]:
        """Claim ``failed_task`` durably as RETRYING; caller holds ``self._lock``.

        Returns ``(claimed task, None)`` on success, or ``(None, reason)`` when
        another process already claimed (``"in_flight"``) or completed,
        removed or otherwise left the task non-pending (``"not_pending"``);
        the in-memory queue is refreshed from disk in that case.
        """
        task_id = failed_task.task_id
        was_dirty = task_id in self._dirty
        previous_status = failed_task.status
        previous_claimed_at = failed_task.claimed_at
        failed_task.status = DeadLetterStatus.RETRYING
        failed_task.claimed_at = datetime.now(UTC)
        self._mark_dirty_locked(task_id)
        try:
            claimed, _signature, reason = await asyncio.to_thread(
                self._claim_task_sync,
                task_id,
                failed_task.to_dict(),
                allow_insert=was_dirty,
            )
        except Exception:
            self._restore_claim_state_locked(
                failed_task,
                was_dirty=was_dirty,
                previous_status=previous_status,
                previous_claimed_at=previous_claimed_at,
            )
            self._logger.exception(
                "Failed to claim dead letter task %s for retry", task_id
            )
            raise
        except BaseException:
            self._restore_claim_state_locked(
                failed_task,
                was_dirty=was_dirty,
                previous_status=previous_status,
                previous_claimed_at=previous_claimed_at,
            )
            raise
        if claimed:
            self._dirty.pop(task_id, None)
            self._removed.pop(task_id, None)
            # Leave the signature unset so the next read reloads the merged
            # file and sees records other processes wrote meanwhile.
            self._state_signature = None
            return failed_task, None
        failed_task.status = DeadLetterStatus.PENDING
        failed_task.claimed_at = None
        self._dirty.pop(task_id, None)
        self._removed.pop(task_id, None)
        await self._refresh_state_locked()
        return None, reason or "in_flight"

    def _restore_claim_state_locked(
        self,
        failed_task: FailedTask,
        *,
        was_dirty: bool,
        previous_status: DeadLetterStatus,
        previous_claimed_at: datetime | None,
    ) -> None:
        """Roll back an in-memory claim whose durable write did not happen."""
        task_id = failed_task.task_id
        failed_task.status = previous_status
        failed_task.claimed_at = previous_claimed_at
        if was_dirty:
            self._mark_dirty_locked(task_id)
        else:
            self._dirty.pop(task_id, None)
            self._removed.pop(task_id, None)

    async def _persist_state(self) -> bool:
        """Merge pending local changes into the state file atomically.

        Read-modify-write runs under a cross-process ``flock`` sidecar lock
        and merges only this process's unpersisted upserts and removals, so
        a CLI heal cannot erase tasks the server enqueued concurrently (and
        vice versa). Failed writes keep the pending changes so a later
        persist can retry them instead of silently dropping the task.

        Returns:
            ``True`` when the write succeeded (or there is no state file),
            ``False`` when it failed and the pending changes remain unsaved.
        """
        if self._state_path is None:
            return True
        async with self._persist_lock:
            try:
                async with self._lock:
                    dirty_versions = dict(self._dirty)
                    removed_versions = dict(self._removed)
                    by_id = {task.task_id: task for task in self._queue}
                    dirty_payloads = {
                        task_id: by_id[task_id].to_dict()
                        for task_id in dirty_versions
                        if task_id in by_id
                    }
                    removed_ids = set(removed_versions)
            except OSError, TypeError, ValueError, AttributeError:
                self._logger.exception(
                    "Failed to snapshot dead letter queue state for %s",
                    self._state_path,
                )
                return False
            try:
                await asyncio.to_thread(
                    self._persist_merged_sync, dirty_payloads, removed_ids
                )
            except (
                OSError,
                TypeError,
                ValueError,
                AttributeError,
                StateLockTimeoutError,
            ):
                self._logger.exception(
                    "Failed to persist dead letter queue state to %s",
                    self._state_path,
                )
                return False
            async with self._lock:
                for task_id, version in dirty_versions.items():
                    if (
                        task_id in dirty_payloads
                        and self._dirty.get(task_id) == version
                    ):
                        del self._dirty[task_id]
                for task_id, version in removed_versions.items():
                    if self._removed.get(task_id) == version:
                        del self._removed[task_id]
                # The merged file may hold another process's records that
                # this instance has not loaded; force a reload on next read
                # instead of trusting the signature this write recorded.
                self._state_signature = None
            return True

    async def persist_state(self) -> bool:
        """Persist the queue now; batch callers persist once after mutating.

        Returns whether the write succeeded; see :meth:`_persist_state`.
        """
        return await self._persist_state()

    def _get_metrics(self) -> DLQMetrics:
        """Lazy accessor for the DLQ metrics singleton.

        Imports the module locally to avoid a top-level import cycle
        (dlq_metrics imports prometheus_client at init time, which
        dead_letter_queue must not block on during normal startup).
        """
        if self._metrics is None:
            from .dlq_metrics import get_dlq_metrics

            self._metrics = get_dlq_metrics()
        return self._metrics

    def _calculate_next_retry(
        self, policy: RetryPolicy, retry_count: int
    ) -> datetime | None:
        """Calculate the next retry timestamp based on policy.

        Args:
            policy: Retry policy to use
            retry_count: Number of retries already attempted

        Returns:
            Next retry timestamp or None if never retry
        """
        if policy == RetryPolicy.NEVER:
            return None

        now = datetime.now(UTC)

        if policy == RetryPolicy.IMMEDIATE:
            return now

        elif policy == RetryPolicy.LINEAR:
            # Linear backoff: 5min, 10min, 15min, ...
            delay_minutes = 5 * (retry_count + 1)
            return now + timedelta(minutes=delay_minutes)

        elif policy == RetryPolicy.EXPONENTIAL:
            # Exponential backoff: 1min, 2min, 4min, 8min, ... (capped at 60min)
            delay_minutes = min(2**retry_count, 60)
            return now + timedelta(minutes=delay_minutes)

        return None

    async def enqueue(
        self,
        task_id: str,
        task: dict[str, Any],
        repos: list[str],
        error: str,
        retry_policy: RetryPolicy = RetryPolicy.EXPONENTIAL,
        max_retries: int = 3,
        metadata: dict[str, Any] | None = None,
        error_category: str | None = None,
        adapter: str | None = None,
    ) -> FailedTask:
        """Add a failed task to the dead letter queue.

        Args:
            task_id: Unique identifier for the task
            task: Original task specification
            repos: List of repository paths
            error: Error message
            retry_policy: Strategy for retry attempts
            max_retries: Maximum number of retry attempts
            metadata: Additional context
            error_category: Categorized error type
            adapter: Adapter that failed the task, recorded for retries

        Returns:
            The created FailedTask object, or the existing entry when
            ``task_id`` is already queued (idempotent).

        Raises:
            ValueError: If queue is at maximum capacity or ``max_retries`` is
                negative.
            ExternalServiceError: If ``fail_on_opensearch_unavailable=True`` and
                either (a) no usable OpenSearch backend is configured
                (raised by :meth:`_assert_opensearch_or_fail_closed`), or
                (b) the OpenSearch write itself fails (raised by
                :meth:`_persist_task` in strict mode). In both cases, the
                task is **not** appended to the in-memory queue and
                ``stats["enqueued_total"]`` is not incremented.
        """
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")

        async with self._lock:
            await self._refresh_state_locked()
            existing_index = self._find_task_index_locked(task_id)
            if existing_index is not None:
                existing = self._queue[existing_index]
                self._logger.info(
                    "Task %s is already in DLQ; skipping duplicate enqueue",
                    task_id,
                )
                return existing
            # Check queue size
            if len(self._queue) >= self._max_size:
                self._logger.error(
                    f"Dead letter queue is full (max_size={self._max_size})"
                )
                raise ValueError(
                    f"Dead letter queue is full (max_size={self._max_size}). "
                    f"Please manually process or archive tasks before adding more."
                )

            # Fail-closed opt-in: when the operator has set
            # ``dlq.fail_on_opensearch_unavailable`` to True, refuse to enqueue
            # if no usable OpenSearch client is configured. This trades the
            # original silent in-memory fallback for an explicit error so that
            # multi-node deployments do not silently drop failed tasks.
            self._assert_opensearch_or_fail_closed(task_id)

            # Create failed task
            failed_task = FailedTask(
                task_id=task_id,
                task=task,
                repos=repos,
                error=error,
                failed_at=datetime.now(UTC),
                retry_count=0,
                max_retries=max_retries,
                retry_policy=retry_policy,
                next_retry_at=self._calculate_next_retry(retry_policy, 0),
                status=DeadLetterStatus.PENDING,
                metadata=metadata or {},
                error_category=error_category,
                last_error=error,
                total_attempts=1,
                adapter=adapter,
            )

            # Persist FIRST when fail-closed: a runtime OpenSearch write
            # failure must NOT leave a memory-only phantom. With
            # fail_on_opensearch_unavailable=False, the legacy order is
            # preserved exactly (append-then-best-effort-persist) so the
            # silent in-memory fallback still works for the back-compat
            # default. See docs/plans/2026-07-16-dlq-fail-closed-wiring.md.
            if self._fail_on_opensearch_unavailable:
                # Strict persist: any write failure re-raises
                # ExternalServiceError. We do NOT append in that case, so
                # the task survives only if OpenSearch accepted it.
                try:
                    persist_outcome = await self._persist_task(failed_task, strict=True)
                except ExternalServiceError:
                    self._get_metrics().record_rejected()
                    raise
                # If we reach here, the strict persist returned cleanly,
                # which (given strict=True) means "persisted".
                self._append_task_locked(failed_task)
                self._stats["enqueued_total"] += 1
                if persist_outcome == "persisted":
                    self._get_metrics().record_persisted()
                # (strict=True can't return the in_memory_* outcomes — it
                # would have raised ExternalServiceError instead.)
            else:
                # Legacy silent-fallback path (byte-for-byte unchanged).
                self._append_task_locked(failed_task)
                self._stats["enqueued_total"] += 1
                persist_outcome = await self._persist_task(failed_task)
                if persist_outcome == "persisted":
                    self._get_metrics().record_persisted()
                else:
                    self._get_metrics().record_in_memory_fallback()
            self._mark_dirty_locked(failed_task.task_id)

        # Persist outside the DLQ lock so local state writes do not serialize
        # every other DLQ operation behind an fsync.
        persisted = await self.persist_state()
        failed_task.state_persisted = persisted
        if not persisted:
            self._logger.error(
                "Enqueued task %s in memory but its DLQ state write failed; "
                "the entry stays pending a later persist",
                task_id,
            )

        # Log enqueue event
        self._logger.warning(
            f"Task {task_id} enqueued in DLQ: {error} "
            f"(policy={retry_policy.value}, max_retries={max_retries})"
        )

        # Record metrics
        if self._observability:
            self._observability.log_info(
                "Task enqueued in dead letter queue",
                attributes={
                    "task_id": task_id,
                    "error": error[:200],  # Truncate long errors
                    "retry_policy": retry_policy.value,
                    "max_retries": max_retries,
                    "error_category": error_category,
                },
            )

        return failed_task

    def _assert_opensearch_or_fail_closed(self, task_id: str) -> None:
        """Raise when fail-closed is enabled and OpenSearch is unavailable.

        When ``self._fail_on_opensearch_unavailable`` is ``False`` (the default),
        this is a no-op and the original silent in-memory fallback is preserved.
        When ``True`` and no working OpenSearch backend is configured, raise
        :class:`ExternalServiceError` so callers can decide to retry, fail the
        upstream task, or surface an ops alert instead of silently dropping the
        failed task.

        See ``docs/followups/2026-06-29-dlq-silent-fallback.md`` for context.
        """
        if not self._fail_on_opensearch_unavailable:
            return  # opt-in flag off — preserve legacy silent-fallback behavior
        if self._has_opensearch_client():
            return  # OpenSearch client is live and the library is importable
        self._logger.error(
            "DLQ fail-closed: refusing to enqueue task %s because OpenSearch "
            "is unavailable and dlq.fail_on_opensearch_unavailable=True",
            task_id,
        )
        raise ExternalServiceError(
            service="opensearch",
            message=(
                "Dead-letter queue cannot accept task: OpenSearch is unavailable "
                "and fail_on_opensearch_unavailable=True. The orchestrator refuses "
                "the silent in-memory fallback to prevent data loss in multi-node "
                "deployments."
            ),
            details={
                "task_id": task_id,
                "opensearch_available": OPENSEARCH_AVAILABLE,
                "opensearch_client_configured": self._opensearch is not None,
            },
        )

    async def _persist_task(
        self, failed_task: FailedTask, *, strict: bool = False
    ) -> str:
        """Persist task to OpenSearch if available.

        Args:
            failed_task: Task to persist
            strict: When True, re-raise any write failure (used by the
                fail-closed path in ``enqueue`` so a runtime write failure
                surfaces as ``ExternalServiceError`` rather than leaving a
                memory-only phantom). When False (default), the legacy
                silent-and-log behavior is preserved exactly.

        Returns:
            One of three outcome strings (used by the enqueue path to
            drive ``mahavishnu_dlq_fallback_total``):
              - ``"persisted"``: OpenSearch accepted the write.
              - ``"in_memory_no_client"``: no client configured; the
                task survives only in the in-memory queue.
              - ``"in_memory_write_failed"``: a write was attempted and
                failed; the task is now only in the in-memory queue
                (legacy silent-fallback path).

        Raises:
            ExternalServiceError: only when ``strict`` is True and the
                OpenSearch ``index`` call raises. The exception's
                ``__cause__`` preserves the underlying driver exception.
        """
        if not self._has_opensearch_client():
            # No live client / library not installed → in-memory only.
            return "in_memory_no_client"

        try:
            await self._opensearch.index(
                index="mahavishnu_dlq",
                id=failed_task.task_id,
                body=failed_task.to_dict(),
            )
        except (
            Exception
        ) as e:  # background task — broad catch is the documented contract
            if strict:
                self._logger.error(
                    f"DLQ fail-closed: OpenSearch write failed for {failed_task.task_id}: {e}"
                )
                raise ExternalServiceError(
                    service="opensearch",
                    message=(
                        "Dead-letter queue cannot persist task: OpenSearch "
                        "write failed and fail_on_opensearch_unavailable=True. "
                        "The orchestrator refuses to leave a memory-only phantom "
                        "that would be lost on process restart."
                    ),
                    details={
                        "task_id": failed_task.task_id,
                        "underlying_error": type(e).__name__,
                    },
                ) from e
            self._logger.error(f"Failed to persist task to OpenSearch: {e}")
            return "in_memory_write_failed"
        return "persisted"
        # In-memory storage is already handled by _queue list

    async def _update_task_persistence(self, failed_task: FailedTask) -> None:
        """Update persisted task in OpenSearch.

        Args:
            failed_task: Task with updated state
        """
        if self._has_opensearch_client():
            try:
                await self._opensearch.update(
                    index="mahavishnu_dlq",
                    id=failed_task.task_id,
                    body={"doc": failed_task.to_dict()},
                )
            except (
                *_opensearch_errors(),
                *_TASK_SERIALIZE_ERRORS,
            ) as e:  # best-effort persistence update
                self._logger.error(f"Failed to update task in OpenSearch: {e}")

    async def start_retry_processor(
        self,
        callback: Callable[[dict[str, Any], list[str]], Any],
        check_interval_seconds: int = 60,
    ) -> None:
        """Start the background retry processor.

        The processor will periodically check for tasks ready for retry
        and attempt to re-execute them using the provided callback.

        Args:
            callback: Async function to call for retry attempts.
                     Should accept (task, repos) and return result.
            check_interval_seconds: How often to check for retries (default 60s)

        Example:
            >>> async def retry_callback(task, repos):
            ...     return await app.execute_workflow(task, "llamaindex", repos)
            >>>
            >>> await dlq.start_retry_processor(retry_callback)
        """
        if self._is_running:
            self._logger.warning("Retry processor is already running")
            return

        self._is_running = True
        self._retry_callback = callback
        self._retry_interval_seconds = check_interval_seconds

        async def retry_loop():
            """Main retry processing loop."""
            while self._is_running:
                try:
                    await self._process_ready_tasks(callback)
                    await asyncio.sleep(self._retry_interval_seconds)
                except (
                    Exception
                ):  # background task — broad catch is the documented contract
                    self._logger.exception("Error in retry processor loop")
                    # Wait before retrying to avoid tight error loop
                    await asyncio.sleep(10)

        self._retry_task = asyncio.create_task(retry_loop())
        self._logger.info(
            f"Started DLQ retry processor (check_interval={check_interval_seconds}s)"
        )

    async def stop_retry_processor(self) -> None:
        """Stop the background retry processor.

        Waits for the current retry cycle to complete before stopping.
        """
        if not self._is_running:
            return

        self._is_running = False

        if self._retry_task:
            self._retry_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._retry_task

        self._retry_task = None
        self._logger.info("Stopped DLQ retry processor")

    def _rebuild_task_index_locked(self) -> dict[str, int]:
        """Rebuild the task-id-to-queue-index map; caller holds the lock."""
        self._task_index = {
            task.task_id: index for index, task in enumerate(self._queue)
        }
        return self._task_index

    def _append_task_locked(self, failed_task: FailedTask) -> None:
        """Append a task and record its queue index."""
        self._queue.append(failed_task)
        self._task_index[failed_task.task_id] = len(self._queue) - 1

    def _drop_task_at_locked(self, index: int) -> FailedTask:
        """Remove the task at ``index`` and keep the index map aligned."""
        task = self._queue.pop(index)
        self._task_index.pop(task.task_id, None)
        for task_id, position in self._task_index.items():
            if position > index:
                self._task_index[task_id] = position - 1
        return task

    def _find_task_index_locked(self, task_id: str) -> int | None:
        """Return the queue index of ``task_id``; caller holds the lock."""
        index = self._task_index.get(task_id)
        if (
            index is not None
            and index < len(self._queue)
            and self._queue[index].task_id == task_id
        ):
            return index
        return self._rebuild_task_index_locked().get(task_id)

    async def _record_retry_failure_locked(
        self,
        task_id: str,
        error: Exception,
        *,
        notify_exhausted: bool = False,
    ) -> FailedTask | None:
        """Record a failed retry with exhaustion/backoff policy.

        The caller must hold ``self._lock``. Returns the updated task, or
        ``None`` if another process removed it from the queue meanwhile.
        """
        index = self._find_task_index_locked(task_id)
        if index is None:
            return None
        failed_task = self._queue[index]
        failed_task.retry_count += 1
        failed_task.total_attempts += 1
        failed_task.last_error = str(error)
        failed_task.claimed_at = None
        if failed_task.retry_count >= failed_task.max_retries:
            failed_task.status = DeadLetterStatus.EXHAUSTED
            self._stats["exhausted"] += 1
            self._logger.error(
                "Task %s exhausted all retries (%s/%s)",
                failed_task.task_id,
                failed_task.retry_count,
                failed_task.max_retries,
            )
            if notify_exhausted and self._observability:
                self._observability.log_error(
                    "Task retries exhausted",
                    attributes={
                        "task_id": failed_task.task_id,
                        "retry_count": failed_task.retry_count,
                        "max_retries": failed_task.max_retries,
                        "final_error": str(error)[:200],
                    },
                )
        else:
            failed_task.next_retry_at = self._calculate_next_retry(
                failed_task.retry_policy, failed_task.retry_count
            )
            failed_task.status = DeadLetterStatus.PENDING
        self._queue[index] = failed_task
        self._mark_dirty_locked(failed_task.task_id)
        await self._update_task_persistence(failed_task)
        return failed_task

    async def _claim_ready_task(self, task_id: str) -> FailedTask | None:
        """Claim one due pending task for the retry processor."""
        async with self._lock:
            await self._refresh_state_locked()
            index = self._find_task_index_locked(task_id)
            if index is None:
                return None
            failed_task = self._queue[index]
            now = datetime.now(UTC)
            if failed_task.status == DeadLetterStatus.RETRYING:
                if not self._is_claim_stale(failed_task.claimed_at, now=now):
                    return None
                if (
                    failed_task.retry_count >= failed_task.max_retries
                    or failed_task.retry_policy == RetryPolicy.NEVER
                ):
                    return None
            elif not failed_task.is_due(now):
                return None
            claimed, _reason = await self._claim_for_retry_locked(failed_task)
            return claimed

    async def _complete_claimed_task(self, failed_task: FailedTask) -> None:
        """Remove a successfully retried task from the queue and storage."""
        task_id = failed_task.task_id
        async with self._lock:
            await self._refresh_state_locked()
            index = self._find_task_index_locked(task_id)
            if index is not None:
                self._drop_task_at_locked(index)
                self._mark_removed_locked(task_id)
        failed_task.status = DeadLetterStatus.COMPLETED
        await self._update_task_persistence(failed_task)
        await self._remove_from_persistence(task_id)

    async def _process_ready_tasks(
        self, callback: Callable[[dict[str, Any], list[str]], Any]
    ) -> None:
        """Process all tasks ready for retry.

        Each task is claimed durably as RETRYING under the cross-process
        state lock before its callback runs, so a sweeper, MCP tool or CLI
        sharing the state file cannot execute the same task twice.

        Args:
            callback: Function to call for retry attempts
        """
        async with self._lock:
            await self._refresh_state_locked()
            now = datetime.now(UTC)
            ready_ids = [
                task.task_id
                for task in self._queue
                if task.is_due(now) or self._is_stale_retrying(task, now=now)
            ]

        if not ready_ids:
            return

        self._logger.info(f"Processing {len(ready_ids)} tasks ready for retry")
        changed = False
        # Process tasks outside the lock to avoid blocking
        try:
            for task_id in ready_ids:
                failed_task = await self._claim_ready_task(task_id)
                if failed_task is None:
                    self._logger.debug(
                        "Skipping dead letter task %s: claimed elsewhere", task_id
                    )
                    continue
                try:
                    # Attempt retry
                    await callback(self._retry_payload(failed_task), failed_task.repos)

                    # Success! Remove from queue
                    await self._complete_claimed_task(failed_task)
                    self._stats["retry_success"] += 1
                    changed = True

                    self._logger.info(f"Successfully retried task {task_id}")

                    # Record success metrics
                    if self._observability:
                        self._observability.log_info(
                            "Task retry succeeded",
                            attributes={
                                "task_id": task_id,
                                "retry_count": failed_task.retry_count + 1,
                                "total_attempts": failed_task.total_attempts + 1,
                            },
                        )

                except _CALLBACK_ERRORS as e:  # retry failed - update error info
                    async with self._lock:
                        await self._refresh_state_locked()
                        await self._record_retry_failure_locked(
                            task_id, e, notify_exhausted=True
                        )

                    self._stats["retry_failed"] += 1
                    changed = True

                    self._logger.warning(
                        f"Retry {failed_task.retry_count + 1} failed for task "
                        f"{task_id}: {e}"
                    )
                except asyncio.CancelledError:
                    await self._release_claim(task_id)
                    raise
                except BaseException:
                    self._logger.exception(
                        "Unexpected error retrying dead letter task %s", task_id
                    )
                    await self._release_claim(task_id)
                    raise
        finally:
            if changed:
                await self.persist_state()

    async def _remove_from_persistence(self, task_id: str) -> None:
        """Remove task from persistent storage.

        Args:
            task_id: ID of task to remove
        """
        if self._has_opensearch_client():
            try:
                await self._opensearch.delete(index="mahavishnu_dlq", id=task_id)
            except _opensearch_errors() as e:  # best-effort persistence delete
                self._logger.error(f"Failed to remove task from OpenSearch: {e}")

    def _retry_skip_result(
        self, task_id: str, reason: str, message: str, **extra: Any
    ) -> dict[str, Any]:
        """Build the result dictionary for a retry that was skipped."""
        result: dict[str, Any] = {
            "success": False,
            "skipped": True,
            "reason": reason,
            "task_id": task_id,
            "message": message,
        }
        result.update(extra)
        return result

    async def _claim_task_for_manual_retry_locked(
        self, task_id: str, retry_callback: Callable | None
    ) -> tuple[FailedTask | None, dict[str, Any] | None]:
        """Claim a task for manual retry, or return why it was skipped."""
        await self._refresh_state_locked()
        index = self._find_task_index_locked(task_id)
        if index is None:
            raise ValueError(f"Task {task_id} not found in dead letter queue")
        failed_task = self._queue[index]

        if not retry_callback:
            raise RuntimeError(
                "No retry callback configured. Use start_retry_processor() first."
            )

        if failed_task.status == DeadLetterStatus.RETRYING and not (
            self._is_claim_stale(failed_task.claimed_at)
        ):
            return None, self._retry_skip_result(
                task_id,
                "in_flight",
                "Task retry skipped: another healer holds the claim",
            )
        if failed_task.retry_count >= failed_task.max_retries:
            if failed_task.status != DeadLetterStatus.EXHAUSTED:
                failed_task.status = DeadLetterStatus.EXHAUSTED
                failed_task.claimed_at = None
                self._stats["exhausted"] += 1
                self._mark_dirty_locked(task_id)
                await self._update_task_persistence(failed_task)
            return None, {
                "success": False,
                "skipped": True,
                "reason": "exhausted",
                "task_id": task_id,
                "error": "Maximum retries exhausted",
                "message": "Task retry skipped: retries exhausted",
            }
        if failed_task.retry_policy == RetryPolicy.NEVER:
            return None, self._retry_skip_result(
                task_id,
                "policy_never",
                "Task retry skipped: retry policy is never",
            )
        if failed_task.next_retry_at is None:
            return None, self._retry_skip_result(
                task_id,
                "not_scheduled",
                "Task retry skipped: no retry scheduled",
            )
        if failed_task.next_retry_at > datetime.now(UTC):
            return None, self._retry_skip_result(
                task_id,
                "backoff",
                "Task retry deferred until backoff window elapses",
                next_retry_at=failed_task.next_retry_at.isoformat(),
            )

        claimed_task, claim_refusal = await self._claim_for_retry_locked(failed_task)
        if claimed_task is not None:
            self._stats["manually_retried"] += 1
        if claimed_task is None:
            reason = claim_refusal or "in_flight"
            message = (
                "Task retry skipped: another healer holds the claim"
                if reason == "in_flight"
                else "Task retry skipped: task is no longer pending on disk"
            )
            return None, self._retry_skip_result(task_id, reason, message)
        return claimed_task, None

    async def _run_claimed_retry(
        self,
        task_id: str,
        failed_task: FailedTask,
        retry_callback: Callable[[dict[str, Any], list[str]], Any],
        *,
        persist: bool,
    ) -> dict[str, Any]:
        """Run the retry callback for a claimed task and record the outcome."""
        try:
            result = await retry_callback(
                self._retry_payload(failed_task), failed_task.repos
            )

            async with self._lock:
                await self._refresh_state_locked()
                queue_index = self._find_task_index_locked(task_id)
                if queue_index is not None:
                    self._drop_task_at_locked(queue_index)
                    self._mark_removed_locked(task_id)

            failed_task.status = DeadLetterStatus.COMPLETED
            await self._update_task_persistence(failed_task)
            await self._remove_from_persistence(task_id)

            self._stats["retry_success"] += 1
            if persist:
                await self.persist_state()

            return {
                "success": True,
                "task_id": task_id,
                "result": result,
                "message": "Task successfully retried",
            }

        except _CALLBACK_ERRORS as e:  # retry failed - update error info
            async with self._lock:
                await self._refresh_state_locked()
                updated_task = await self._record_retry_failure_locked(task_id, e)

            self._stats["retry_failed"] += 1
            if persist:
                await self.persist_state()

            return {
                "success": False,
                "task_id": task_id,
                "error": str(e),
                "message": "Task retry failed",
                "exhausted": updated_task is not None
                and updated_task.status == DeadLetterStatus.EXHAUSTED,
            }
        except asyncio.CancelledError:
            await self._release_claim(task_id)
            raise
        except BaseException:
            self._logger.exception(
                "Unexpected error retrying dead letter task %s", task_id
            )
            await self._release_claim(task_id)
            raise

    async def retry_task(
        self,
        task_id: str,
        callback: Callable[[dict[str, Any], list[str]], Any] | None = None,
        *,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Retry a specific task, respecting its retry policy and backoff.

        .. note:: **Golden Path**: Prefer ``mahavishnu workflow heal`` (CLI) or
           ``mahavishnu_heal_workflows`` MCP tool over calling this method directly.
           See ``docs/reports/golden-paths-guide.md`` for canonical pathways.

        The task is claimed durably before the callback runs: its status
        becomes ``RETRYING`` under the cross-process state lock, so another
        healer sharing the same state file skips it (``reason="in_flight"``)
        instead of re-executing it. A failed callback records the retry
        failure (backoff or exhaustion); an interrupted or unexpected failure
        releases the claim back to ``PENDING``.

        Args:
            task_id: ID of task to retry
            callback: Optional retry callback, overriding the processor's
                configured callback.
            persist: Persist the final success/failure state after this
                mutation. The in-flight claim is always persisted first.
                Batch callers may pass ``False`` and call
                :meth:`persist_state` once at the end.

        Returns:
            Result dictionary with success status. Tasks that are exhausted,
            already claimed, or still inside their backoff window return
            ``success=False``, ``skipped=True`` and a ``reason`` without
            invoking the callback.

        Raises:
            ValueError: If task not found in queue
            RuntimeError: If no retry callback is configured
        """
        retry_callback = callback or self._retry_callback
        async with self._lock:
            claimed_task, skip_outcome = await self._claim_task_for_manual_retry_locked(
                task_id, retry_callback
            )

        if skip_outcome is not None:
            if persist and skip_outcome.get("reason") == "exhausted":
                await self.persist_state()
            return skip_outcome
        if claimed_task is None:
            raise RuntimeError("Task claim did not return a task")
        if retry_callback is None:
            raise RuntimeError(
                "No retry callback configured. Use start_retry_processor() first."
            )
        return await self._run_claimed_retry(
            task_id, claimed_task, retry_callback, persist=persist
        )

    async def _release_claim(self, task_id: str) -> None:
        """Return an interrupted claim to PENDING so the task stays retryable."""
        try:
            released = False
            async with self._lock:
                await self._refresh_state_locked()
                index = self._find_task_index_locked(task_id)
                if index is not None:
                    failed_task = self._queue[index]
                    if failed_task.status == DeadLetterStatus.RETRYING:
                        failed_task.status = DeadLetterStatus.PENDING
                        failed_task.claimed_at = None
                        self._mark_dirty_locked(task_id)
                        released = True
            if released:
                await self.persist_state()
        except _CALLBACK_ERRORS:
            self._logger.exception(
                "Failed to release dead letter claim for %s", task_id
            )

    async def release_claim(self, task_id: str) -> dict[str, Any]:
        """Operator escape: return a stuck RETRYING claim to PENDING."""
        async with self._lock:
            await self._refresh_state_locked()
            index = self._find_task_index_locked(task_id)
            if index is None:
                return {
                    "success": False,
                    "task_id": task_id,
                    "reason": "not_found",
                    "message": "Task not found in dead letter queue",
                }
            task = self._queue[index]
            if task.status != DeadLetterStatus.RETRYING:
                return {
                    "success": False,
                    "task_id": task_id,
                    "reason": "not_retrying",
                    "status": task.status.value,
                    "message": "Task is not in the RETRYING state",
                }
            task.status = DeadLetterStatus.PENDING
            task.claimed_at = None
            self._mark_dirty_locked(task_id)
        await self.persist_state()
        return {
            "success": True,
            "task_id": task_id,
            "status": DeadLetterStatus.PENDING.value,
            "message": "Task claim released",
        }

    async def requeue_task(
        self,
        task_id: str,
        *,
        reset_retries: bool = True,
        force: bool = False,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Operator escape: make an EXHAUSTED or stuck task retryable again.

        An EXHAUSTED task is a terminal sink for the automatic heal pass, so
        an operator needs an explicit way to give it another attempt. With
        ``reset_retries`` the retry counter is cleared; otherwise the cap is
        raised just enough for one more attempt. A live RETRYING claim is
        refused unless ``force`` is passed; a stale claim is always eligible.
        """
        async with self._lock:
            await self._refresh_state_locked()
            index = self._find_task_index_locked(task_id)
            if index is None:
                return {
                    "success": False,
                    "task_id": task_id,
                    "reason": "not_found",
                    "message": "Task not found in dead letter queue",
                }
            task = self._queue[index]
            previous_status = task.status.value
            if (
                task.status == DeadLetterStatus.RETRYING
                and not force
                and not self._is_claim_stale(task.claimed_at)
            ):
                return {
                    "success": False,
                    "skipped": True,
                    "task_id": task_id,
                    "reason": "in_flight",
                    "message": "Task retry skipped: another healer holds the claim",
                }
            if task.status not in (
                DeadLetterStatus.PENDING,
                DeadLetterStatus.RETRYING,
                DeadLetterStatus.EXHAUSTED,
            ):
                return {
                    "success": False,
                    "skipped": True,
                    "task_id": task_id,
                    "reason": "not_requeueable",
                    "status": previous_status,
                    "message": "Task cannot be requeued from this state",
                }
            if reset_retries:
                task.retry_count = 0
            task.max_retries = max(task.max_retries, task.retry_count + 1)
            task.status = DeadLetterStatus.PENDING
            task.claimed_at = None
            task.next_retry_at = datetime.now(UTC)
            self._mark_dirty_locked(task_id)
            outcome = {
                "success": True,
                "task_id": task_id,
                "previous_status": previous_status,
                "status": DeadLetterStatus.PENDING.value,
                "retry_count": task.retry_count,
                "max_retries": task.max_retries,
                "message": "Task requeued for retry",
            }
        if persist:
            await self.persist_state()
        return outcome

    async def restore_task(
        self, failed_task: FailedTask, *, persist: bool = True
    ) -> None:
        """Put back a task whose heal result could not be committed.

        Used when the workflow completion write fails after a DLQ retry
        succeeded: the task returns to PENDING so the workflow stays blocked
        by its queued DLQ task instead of being re-executed directly. The
        attempt is counted against ``retry_count`` and ``next_retry_at`` is
        recomputed from the task's backoff policy, so a persistently
        unwritable workflow-state store cannot re-execute the workflow once
        per heal pass forever: it exhausts at ``max_retries`` like any other
        failed attempt.
        """
        async with self._lock:
            failed_task.status = DeadLetterStatus.PENDING
            failed_task.claimed_at = None
            failed_task.retry_count += 1
            failed_task.total_attempts += 1
            failed_task.next_retry_at = self._calculate_next_retry(
                failed_task.retry_policy, failed_task.retry_count
            )
            index = self._find_task_index_locked(failed_task.task_id)
            if index is None:
                self._append_task_locked(failed_task)
            else:
                self._queue[index] = failed_task
            self._removed.pop(failed_task.task_id, None)
            self._mark_dirty_locked(failed_task.task_id)
        if persist:
            await self.persist_state()

    async def get_task(self, task_id: str) -> FailedTask | None:
        """Get a specific task from the queue.

        Args:
            task_id: ID of task to retrieve

        Returns:
            FailedTask object or None if not found
        """
        async with self._lock:
            await self._refresh_state_locked()
            index = self._find_task_index_locked(task_id)
            return self._queue[index] if index is not None else None

    async def list_tasks(
        self,
        status: DeadLetterStatus | None = None,
        limit: int | None = None,
    ) -> list[FailedTask]:
        """List tasks in the queue, optionally filtered by status.

        Args:
            status: Optional status filter
            limit: Maximum number of tasks to return; ``None`` returns all
                tasks so callers counting or draining the queue are not
                silently truncated.

        Returns:
            List of FailedTask objects
        """
        async with self._lock:
            await self._refresh_state_locked()
            tasks = self._queue.copy()

            if status:
                tasks = [t for t in tasks if t.status == status]

            return tasks if limit is None else tasks[:limit]

    async def archive_task(self, task_id: str) -> bool:
        """Archive a task (remove from active queue but keep record).

        Args:
            task_id: ID of task to archive

        Returns:
            True if task was archived, False if not found
        """
        archived = False
        async with self._lock:
            await self._refresh_state_locked()
            for i, task in enumerate(self._queue):
                if task.task_id == task_id:
                    # Update status to archived
                    task.status = DeadLetterStatus.ARCHIVED
                    self._stats["archived"] += 1

                    # Update persistence
                    await self._update_task_persistence(task)

                    # Remove from active queue
                    self._drop_task_at_locked(i)
                    self._mark_removed_locked(task_id)
                    archived = True
                    break

        if archived:
            await self.persist_state()
            self._logger.info(f"Archived task {task_id}")
        return archived

    async def get_statistics(self) -> dict[str, Any]:
        """Get queue statistics.

        Returns:
            Dictionary with queue metrics
        """
        async with self._lock:
            await self._refresh_state_locked()
            pending_count = sum(
                1 for t in self._queue if t.status == DeadLetterStatus.PENDING
            )
            retrying_count = sum(
                1 for t in self._queue if t.status == DeadLetterStatus.RETRYING
            )
            exhausted_count = sum(
                1 for t in self._queue if t.status == DeadLetterStatus.EXHAUSTED
            )

            # Calculate error category distribution
            error_categories: dict[str, int] = {}
            for task in self._queue:
                if task.error_category:
                    error_categories[task.error_category] = (
                        error_categories.get(task.error_category, 0) + 1
                    )

            # Calculate retry policy distribution
            retry_policies: dict[str, int] = {}
            for task in self._queue:
                policy = task.retry_policy.value
                retry_policies[policy] = retry_policies.get(policy, 0) + 1

            return {
                "queue_size": len(self._queue),
                "max_size": self._max_size,
                "utilization_percent": round(
                    len(self._queue) / self._max_size * 100, 2
                ),
                "status_breakdown": {
                    "pending": pending_count,
                    "retrying": retrying_count,
                    "exhausted": exhausted_count,
                },
                "error_categories": error_categories,
                "retry_policies": retry_policies,
                "lifetime_stats": self._stats.copy(),
                "is_processor_running": self._is_running,
                "retry_interval_seconds": self._retry_interval_seconds
                if self._is_running
                else None,
            }

    async def clear_all(self) -> int:
        """Clear all tasks from the queue.

        WARNING: This is a destructive operation. Use with caution.

        Returns:
            Number of tasks cleared
        """
        async with self._lock:
            await self._refresh_state_locked()
            count = len(self._queue)
            for task in self._queue:
                self._mark_removed_locked(task.task_id)
            self._queue.clear()
            self._task_index.clear()

            # Clear from OpenSearch if available
            if self._has_opensearch_client():
                try:
                    # Delete all documents in index
                    await self._opensearch.delete_by_query(
                        index="mahavishnu_dlq",
                        body={"query": {"match_all": {}}},
                    )
                except _opensearch_errors() as e:  # best-effort index clear
                    self._logger.error(f"Failed to clear OpenSearch index: {e}")

        await self.persist_state()
        self._logger.warning(f"Cleared {count} tasks from dead letter queue")
        return count

    async def shutdown(self) -> None:
        """Shutdown the DLQ and cleanup resources.

        Stops the retry processor and performs cleanup.
        """
        await self.stop_retry_processor()
        self._logger.info("Dead letter queue shutdown complete")
