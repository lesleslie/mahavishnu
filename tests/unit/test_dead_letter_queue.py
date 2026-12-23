"""Unit tests for Dead Letter Queue.

Tests DLQ functionality including:
- Task enqueue and retrieval
- Retry policy calculations
- Automatic retry processing
- Statistics and metrics
- Persistence and recovery
"""

from __future__ import annotations

import asyncio
import builtins
from datetime import UTC, datetime, timedelta
import fcntl
import importlib
import json
import os
import sys
import types
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from mahavishnu.core import locked_state_store
import mahavishnu.core.dead_letter_queue as dlq_module
from mahavishnu.core.dead_letter_queue import (
    DeadLetterQueue,
    DeadLetterStatus,
    FailedTask,
    RetryPolicy,
)
from mahavishnu.core.errors import ExternalServiceError
from mahavishnu.core.locked_state_store import StateLockTimeoutError
import mahavishnu.core.opensearch_constants as osc
from mahavishnu.core.opensearch_integration import MockAsyncOpenSearch


class _FakeOpenSearchClient:
    """Non-mock OpenSearch client double for persistence tests."""

    def __init__(self) -> None:
        self.index = AsyncMock()
        self.update = AsyncMock()
        self.delete = AsyncMock()
        self.delete_by_query = AsyncMock()


class _SpyMockAsyncOpenSearch(MockAsyncOpenSearch):
    def __init__(self) -> None:
        super().__init__()
        self.index_calls = 0

    async def index(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        self.index_calls += 1
        return {"result": "created"}


class TestFailedTask:
    """Test FailedTask dataclass."""

    def test_create_failed_task(self):
        """Test creating a FailedTask."""
        task = FailedTask(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            failed_at=datetime.now(UTC),
        )

        assert task.task_id == "wf_123"
        assert task.error == "Test error"
        assert task.retry_count == 0
        assert task.status == DeadLetterStatus.PENDING

    def test_failed_task_to_dict(self):
        """Test converting FailedTask to dictionary."""
        now = datetime.now(UTC)
        task = FailedTask(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            failed_at=now,
            retry_policy=RetryPolicy.EXPONENTIAL,
        )

        task_dict = task.to_dict()

        assert task_dict["task_id"] == "wf_123"
        assert task_dict["retry_policy"] == "exponential"
        assert task_dict["status"] == "pending"
        assert "failed_at" in task_dict
        assert "updated_at" in task_dict

    def test_failed_task_from_dict(self):
        """Test creating FailedTask from dictionary."""
        task_dict = {
            "task_id": "wf_123",
            "task": {"type": "test"},
            "repos": ["/path/to/repo"],
            "error": "Test error",
            "failed_at": datetime.now(UTC).isoformat(),
            "retry_count": 1,
            "max_retries": 3,
            "retry_policy": "exponential",
            "next_retry_at": datetime.now(UTC).isoformat(),
            "status": "pending",
            "metadata": {},
            "error_category": None,
            "last_error": None,
            "total_attempts": 1,
        }

        task = FailedTask.from_dict(task_dict)

        assert task.task_id == "wf_123"
        assert task.retry_count == 1
        assert task.retry_policy == RetryPolicy.EXPONENTIAL
        assert task.next_retry_at is not None


def test_opensearch_import_success_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = types.ModuleType("opensearchpy")
    fake.AsyncOpenSearch = object
    monkeypatch.setitem(sys.modules, "opensearchpy", fake)
    reloaded_osc = importlib.reload(osc)
    assert reloaded_osc.OPENSEARCH_AVAILABLE is True


def test_opensearch_import_failure_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    original_available = osc.OPENSEARCH_AVAILABLE
    original_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "opensearchpy":
            raise ImportError("opensearch unavailable")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.delitem(sys.modules, "opensearchpy", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)

    reloaded_osc = importlib.reload(osc)

    assert reloaded_osc.OPENSEARCH_AVAILABLE is False
    monkeypatch.setattr(osc, "OPENSEARCH_AVAILABLE", original_available, raising=False)


class TestRetryPolicyCalculations:
    """Test retry policy calculations."""

    def test_never_policy(self):
        """Test NEVER retry policy."""
        dlq = DeadLetterQueue(max_size=100)
        next_retry = dlq._calculate_next_retry(RetryPolicy.NEVER, 0)

        assert next_retry is None

    def test_immediate_policy(self):
        """Test IMMEDIATE retry policy."""
        dlq = DeadLetterQueue(max_size=100)
        now = datetime.now(UTC)
        next_retry = dlq._calculate_next_retry(RetryPolicy.IMMEDIATE, 0)

        assert next_retry is not None
        # Should be within 1 second of now
        assert abs((next_retry - now).total_seconds()) < 1

    def test_unknown_policy_returns_none(self):
        """Test fallback for unknown retry policy values."""
        dlq = DeadLetterQueue(max_size=100)
        assert dlq._calculate_next_retry("unknown", 0) is None

    def test_linear_policy(self):
        """Test LINEAR retry policy."""
        dlq = DeadLetterQueue(max_size=100)
        now = datetime.now(UTC)

        # First retry: 5 minutes
        next_retry_1 = dlq._calculate_next_retry(RetryPolicy.LINEAR, 0)
        assert abs((next_retry_1 - now).total_seconds() - 300) < 1  # 5 minutes

        # Second retry: 10 minutes
        next_retry_2 = dlq._calculate_next_retry(RetryPolicy.LINEAR, 1)
        assert abs((next_retry_2 - now).total_seconds() - 600) < 1  # 10 minutes

        # Third retry: 15 minutes
        next_retry_3 = dlq._calculate_next_retry(RetryPolicy.LINEAR, 2)
        assert abs((next_retry_3 - now).total_seconds() - 900) < 1  # 15 minutes

    def test_exponential_policy(self):
        """Test EXPONENTIAL retry policy."""
        dlq = DeadLetterQueue(max_size=100)
        now = datetime.now(UTC)

        # First retry: 1 minute (2^0)
        next_retry_1 = dlq._calculate_next_retry(RetryPolicy.EXPONENTIAL, 0)
        assert abs((next_retry_1 - now).total_seconds() - 60) < 1  # 1 minute

        # Second retry: 2 minutes (2^1)
        next_retry_2 = dlq._calculate_next_retry(RetryPolicy.EXPONENTIAL, 1)
        assert abs((next_retry_2 - now).total_seconds() - 120) < 1  # 2 minutes

        # Third retry: 4 minutes (2^2)
        next_retry_3 = dlq._calculate_next_retry(RetryPolicy.EXPONENTIAL, 2)
        assert abs((next_retry_3 - now).total_seconds() - 240) < 1  # 4 minutes

        # Capped at 60 minutes
        next_retry_capped = dlq._calculate_next_retry(RetryPolicy.EXPONENTIAL, 10)
        assert abs((next_retry_capped - now).total_seconds() - 3600) < 1  # 60 minutes


class TestDeadLetterQueue:
    """Test DeadLetterQueue functionality."""

    @pytest.fixture
    def dlq(self):
        """Create a DLQ instance for testing."""
        return DeadLetterQueue(max_size=100)

    @pytest.mark.asyncio
    async def test_enqueue_task(self, dlq):
        """Test enqueuing a failed task."""
        task = await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            retry_policy=RetryPolicy.EXPONENTIAL,
            max_retries=3,
        )

        assert task.task_id == "wf_123"
        assert task.status == DeadLetterStatus.PENDING
        assert task.retry_count == 0
        assert task.max_retries == 3
        assert dlq._stats["enqueued_total"] == 1

    @pytest.mark.asyncio
    async def test_queue_full(self, dlq):
        """Test queue full error."""
        # Fill the queue
        for i in range(100):
            await dlq.enqueue(
                task_id=f"wf_{i}",
                task={"type": "test"},
                repos=["/path/to/repo"],
                error=f"Error {i}",
            )

        # Try to enqueue one more
        with pytest.raises(ValueError, match="Dead letter queue is full"):
            await dlq.enqueue(
                task_id="wf_overflow",
                task={"type": "test"},
                repos=["/path/to/repo"],
                error="Overflow",
            )

    @pytest.mark.asyncio
    async def test_get_task(self, dlq):
        """Test retrieving a specific task."""
        # Enqueue a task
        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
        )

        # Get the task
        task = await dlq.get_task("wf_123")
        assert task is not None
        assert task.task_id == "wf_123"

        # Get non-existent task
        task = await dlq.get_task("wf_nonexistent")
        assert task is None

    @pytest.mark.asyncio
    async def test_list_tasks(self, dlq):
        """Test listing tasks."""
        # Enqueue tasks with different statuses
        await dlq.enqueue(
            task_id="wf_1",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Error 1",
        )

        # Modify one task's status
        dlq._queue[0].status = DeadLetterStatus.EXHAUSTED

        await dlq.enqueue(
            task_id="wf_2",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Error 2",
        )

        # List all tasks
        all_tasks = await dlq.list_tasks()
        assert len(all_tasks) == 2

        # Filter by status
        pending_tasks = await dlq.list_tasks(status=DeadLetterStatus.PENDING)
        assert len(pending_tasks) == 1

        exhausted_tasks = await dlq.list_tasks(status=DeadLetterStatus.EXHAUSTED)
        assert len(exhausted_tasks) == 1

    @pytest.mark.asyncio
    async def test_archive_task(self, dlq):
        """Test archiving a task."""
        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
        )

        # Archive the task
        result = await dlq.archive_task("wf_123")
        assert result is True

        # Task should be removed from queue
        task = await dlq.get_task("wf_123")
        assert task is None

        # Stats should be updated
        assert dlq._stats["archived"] == 1

        # Archive non-existent task
        result = await dlq.archive_task("wf_nonexistent")
        assert result is False

    @pytest.mark.asyncio
    async def test_get_statistics(self, dlq):
        """Test getting queue statistics."""
        # Enqueue some tasks
        for i in range(5):
            await dlq.enqueue(
                task_id=f"wf_{i}",
                task={"type": "test"},
                repos=["/path/to/repo"],
                error=f"Error {i}",
                error_category="transient" if i % 2 == 0 else "permanent",
            )

        stats = await dlq.get_statistics()

        assert stats["queue_size"] == 5
        assert stats["max_size"] == 100
        assert stats["utilization_percent"] == 5.0
        assert stats["status_breakdown"]["pending"] == 5
        assert stats["status_breakdown"]["retrying"] == 0
        assert stats["status_breakdown"]["exhausted"] == 0
        assert stats["error_categories"]["transient"] == 3  # 0, 2, 4
        assert stats["error_categories"]["permanent"] == 2  # 1, 3
        assert stats["lifetime_stats"]["enqueued_total"] == 5
        assert stats["retry_policies"]["exponential"] == 5

    @pytest.mark.asyncio
    async def test_get_statistics_running_processor_branch(self, dlq):
        """Test stats when the processor is running."""
        callback = AsyncMock(return_value={"status": "success"})
        await dlq.start_retry_processor(callback, check_interval_seconds=100)
        stats = await dlq.get_statistics()
        assert stats["is_processor_running"] is True
        assert stats["retry_interval_seconds"] == 100
        await dlq.stop_retry_processor()

    @pytest.mark.asyncio
    async def test_clear_all(self, dlq):
        """Test clearing all tasks."""
        # Enqueue some tasks
        for i in range(10):
            await dlq.enqueue(
                task_id=f"wf_{i}",
                task={"type": "test"},
                repos=["/path/to/repo"],
                error=f"Error {i}",
            )

        # Clear all
        count = await dlq.clear_all()
        assert count == 10

        # Queue should be empty
        stats = await dlq.get_statistics()
        assert stats["queue_size"] == 0


class TestRetryProcessor:
    """Test automatic retry processor."""

    @pytest.fixture
    def dlq(self):
        """Create a DLQ instance for testing."""
        return DeadLetterQueue(max_size=100)

    @pytest.mark.asyncio
    async def test_retry_processor_success(self, dlq):
        """Test retry processor with successful retry."""
        # Create a mock callback that succeeds
        callback = AsyncMock(return_value={"status": "success"})
        observability = SimpleNamespace(log_info=Mock(), log_error=Mock())
        dlq._observability = observability

        # Enqueue a task ready for immediate retry
        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            retry_policy=RetryPolicy.IMMEDIATE,
            max_retries=3,
        )

        # Start processor
        await dlq.start_retry_processor(callback, check_interval_seconds=1)

        # Wait for processing
        await asyncio.sleep(2)

        # Stop processor
        await dlq.stop_retry_processor()

        # Task should be removed (successful retry)
        task = await dlq.get_task("wf_123")
        assert task is None

        # Stats should show success
        assert dlq._stats["retry_success"] == 1
        assert observability.log_info.call_count == 2

    @pytest.mark.asyncio
    async def test_retry_processor_failure(self, dlq):
        """Test retry processor with failed retry."""
        # Create a mock callback that fails
        callback = AsyncMock(side_effect=RuntimeError("Retry failed"))

        # Enqueue a task ready for immediate retry
        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            retry_policy=RetryPolicy.IMMEDIATE,
            max_retries=3,
        )

        # Start processor
        await dlq.start_retry_processor(callback, check_interval_seconds=100)

        # Wait for processing
        await asyncio.sleep(0.2)

        # Stop processor
        await dlq.stop_retry_processor()

        # Task should still be in queue with incremented retry count
        task = await dlq.get_task("wf_123")
        assert task is not None
        assert task.retry_count == 1

        # Stats should show failure
        assert dlq._stats["retry_failed"] == 1

    @pytest.mark.asyncio
    async def test_retry_processor_already_running_and_stop_noop(self, dlq):
        """Test already-running and stop-noop branches."""
        callback = AsyncMock(return_value={"status": "success"})

        await dlq.start_retry_processor(callback, check_interval_seconds=100)
        await dlq.start_retry_processor(callback, check_interval_seconds=100)
        await dlq.stop_retry_processor()
        await dlq.stop_retry_processor()
        await dlq.shutdown()

    @pytest.mark.asyncio
    async def test_retry_processor_exhausted(self, dlq):
        """Test retry processor when retries are exhausted."""
        # Create a mock callback that always fails
        callback = AsyncMock(side_effect=RuntimeError("Always fails"))
        observability = SimpleNamespace(log_info=Mock(), log_error=Mock())
        dlq._observability = observability

        # Enqueue a task with only 1 retry allowed
        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            retry_policy=RetryPolicy.IMMEDIATE,
            max_retries=1,
        )

        # Start processor
        await dlq.start_retry_processor(callback, check_interval_seconds=1)

        # Wait for processing (initial attempt + 1 retry)
        await asyncio.sleep(3)

        # Stop processor
        await dlq.stop_retry_processor()

        # Task should be marked as exhausted
        task = await dlq.get_task("wf_123")
        assert task is not None
        assert task.status == DeadLetterStatus.EXHAUSTED
        assert task.retry_count == 1

        # Stats should show exhausted
        assert dlq._stats["exhausted"] == 1
        observability.log_error.assert_called_once()
        assert observability.log_info.call_count == 1

    @pytest.mark.asyncio
    async def test_retry_processor_loop_exception_branch(self, dlq, monkeypatch):
        """Test retry processor loop exception handling."""
        callback = AsyncMock(return_value={"status": "success"})

        async def _boom(_callback):
            raise RuntimeError("loop failed")

        monkeypatch.setattr(dlq, "_process_ready_tasks", _boom)
        await dlq.start_retry_processor(callback, check_interval_seconds=100)
        await asyncio.sleep(0.1)
        await dlq.stop_retry_processor()

    @pytest.mark.asyncio
    async def test_manual_retry(self, dlq):
        """Test manual retry of a specific task."""
        # Create a mock callback
        callback = AsyncMock(return_value={"status": "success"})

        # Enqueue a task that is due now
        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            retry_policy=RetryPolicy.IMMEDIATE,
        )

        # Manually retry
        result = await dlq.retry_task("wf_123", callback=callback)

        assert result["success"] is True
        assert result["task_id"] == "wf_123"

        # Task should be removed
        task = await dlq.get_task("wf_123")
        assert task is None

        # Stats should show manual retry
        assert dlq._stats["manually_retried"] == 1

    @pytest.mark.asyncio
    async def test_manual_retry_not_found(self, dlq):
        """Test manual retry of non-existent task."""
        # Create a mock callback
        callback = AsyncMock()

        # Start processor
        await dlq.start_retry_processor(callback, check_interval_seconds=1)

        # Try to retry non-existent task
        with pytest.raises(ValueError, match="not found in dead letter queue"):
            await dlq.retry_task("wf_nonexistent")

        # Stop processor
        await dlq.stop_retry_processor()

    @pytest.mark.asyncio
    async def test_manual_retry_no_callback(self, dlq):
        """Test manual retry without callback configured."""
        # Enqueue a task
        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
        )

        # Try to retry without starting processor
        with pytest.raises(RuntimeError, match="No retry callback configured"):
            await dlq.retry_task("wf_123")

    @pytest.mark.asyncio
    async def test_manual_retry_failure(self, dlq):
        """Test manual retry failure branch."""
        callback = AsyncMock(side_effect=RuntimeError("manual retry failed"))

        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            retry_policy=RetryPolicy.IMMEDIATE,
        )

        result = await dlq.retry_task("wf_123", callback=callback)

        assert result["success"] is False
        assert "manual retry failed" in result["error"]
        assert result["exhausted"] is False
        assert dlq._stats["retry_failed"] >= 1


class TestPersistence:
    """Test OpenSearch persistence."""

    @pytest.mark.asyncio
    async def test_persist_task(self):
        """Test persisting task to OpenSearch."""
        # OpenSearch client double
        mock_client = _FakeOpenSearchClient()
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
        mock_obs = SimpleNamespace(log_info=Mock())

        dlq = DeadLetterQueue(
            max_size=100, opensearch_client=mock_client, observability_manager=mock_obs
        )

        # Enqueue a task
        try:
            await dlq.enqueue(
                task_id="wf_123",
                task={"type": "test"},
                repos=["/path/to/repo"],
                error="Test error",
            )
        finally:
            monkeypatch.undo()

        # Should have called index
        mock_client.index.assert_called_once()
        mock_obs.log_info.assert_called_once()
        call_args = mock_client.index.call_args
        assert call_args[1]["id"] == "wf_123"
        assert call_args[1]["index"] == "mahavishnu_dlq"

    @pytest.mark.asyncio
    async def test_update_persistence(self):
        """Test updating persisted task."""
        # OpenSearch client double
        mock_client = _FakeOpenSearchClient()
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)

        dlq = DeadLetterQueue(max_size=100, opensearch_client=mock_client)

        # Create a task
        task = FailedTask(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            failed_at=datetime.now(UTC),
        )

        # Update persistence
        try:
            await dlq._update_task_persistence(task)
        finally:
            monkeypatch.undo()

        # Should have called update
        mock_client.update.assert_called_once()
        call_args = mock_client.update.call_args
        assert call_args[1]["id"] == "wf_123"
        assert call_args[1]["index"] == "mahavishnu_dlq"

    @pytest.mark.asyncio
    async def test_update_and_persist_error_branches(self, caplog):
        """Test persistence error branches."""
        opensearch_exceptions = pytest.importorskip("opensearchpy.exceptions")
        os_error = opensearch_exceptions.OpenSearchException
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
        mock_client = _FakeOpenSearchClient()
        mock_client.index.side_effect = os_error("index failed")
        mock_client.update.side_effect = os_error("update failed")
        mock_client.delete.side_effect = os_error("delete failed")
        mock_client.delete_by_query.side_effect = os_error("delete by query failed")
        dlq = DeadLetterQueue(max_size=100, opensearch_client=mock_client)
        task = FailedTask(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            failed_at=datetime.now(UTC),
        )

        try:
            with caplog.at_level("ERROR", logger="mahavishnu.core.dead_letter_queue"):
                await dlq.enqueue(
                    task_id="wf_123a",
                    task={"type": "test"},
                    repos=["/path"],
                    error="x",
                )
                await dlq._update_task_persistence(task)
                await dlq._remove_from_persistence("wf_123")
                cleared = await dlq.clear_all()
            assert cleared >= 0
            assert "Failed to update task in OpenSearch" in caplog.text
            assert "Failed to remove task from OpenSearch" in caplog.text
            assert "Failed to clear OpenSearch index" in caplog.text
        finally:
            monkeypatch.undo()

    @pytest.mark.asyncio
    async def test_remove_from_persistence(self):
        """Test removing task from persistence."""
        # OpenSearch client double
        mock_client = _FakeOpenSearchClient()
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)

        dlq = DeadLetterQueue(max_size=100, opensearch_client=mock_client)

        # Remove from persistence
        try:
            await dlq._remove_from_persistence("wf_123")
        finally:
            monkeypatch.undo()

        # Should have called delete
        mock_client.delete.assert_called_once()
        call_args = mock_client.delete.call_args
        assert call_args[1]["id"] == "wf_123"
        assert call_args[1]["index"] == "mahavishnu_dlq"


# ---------------------------------------------------------------------------
# BLE001 narrowing: expected errors degrade; unexpected errors propagate
# ---------------------------------------------------------------------------


class TestRetryCallbackExceptionBoundaries:
    """Retry callbacks only absorb the documented error set."""

    @pytest.mark.asyncio
    async def test_process_ready_tasks_expected_error_increments_retry(self):
        dlq = DeadLetterQueue(max_size=100)
        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            retry_policy=RetryPolicy.IMMEDIATE,
            max_retries=3,
        )
        callback = AsyncMock(side_effect=RuntimeError("retry failed"))

        await dlq._process_ready_tasks(callback)

        task = await dlq.get_task("wf_123")
        assert task is not None
        assert task.retry_count == 1
        assert task.status == DeadLetterStatus.PENDING
        assert dlq._stats["retry_failed"] == 1

    @pytest.mark.asyncio
    async def test_process_ready_tasks_unexpected_error_propagates(self):
        dlq = DeadLetterQueue(max_size=100)
        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            retry_policy=RetryPolicy.IMMEDIATE,
            max_retries=3,
        )
        callback = AsyncMock(side_effect=ZeroDivisionError("programming error"))

        with pytest.raises(ZeroDivisionError):
            await dlq._process_ready_tasks(callback)

        task = await dlq.get_task("wf_123")
        assert task is not None
        assert task.retry_count == 0
        # The claim is released so the task stays retryable.
        assert task.status == DeadLetterStatus.PENDING

    @pytest.mark.asyncio
    async def test_process_ready_tasks_unexpected_error_releases_durable_claim(
        self, tmp_path
    ):
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_bug",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        callback = AsyncMock(side_effect=ZeroDivisionError("programming error"))

        with pytest.raises(ZeroDivisionError):
            await dlq._process_ready_tasks(callback)

        reader = DeadLetterQueue(state_path=state_path)
        released = await reader.get_task("wf_bug")
        assert released is not None
        assert released.retry_count == 0
        assert released.status == DeadLetterStatus.PENDING

    @pytest.mark.asyncio
    async def test_manual_retry_propagates_unexpected_error(self):
        dlq = DeadLetterQueue(max_size=100)
        await dlq.enqueue(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        callback = AsyncMock(side_effect=ZeroDivisionError("programming error"))
        with pytest.raises(ZeroDivisionError):
            await dlq.retry_task("wf_123", callback=callback)

        task = await dlq.get_task("wf_123")
        assert task is not None
        assert task.retry_count == 0


class TestPersistenceExceptionBoundaries:
    """OpenSearch persistence absorbs driver errors, not programming errors."""

    @staticmethod
    def _task() -> FailedTask:
        return FailedTask(
            task_id="wf_123",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="Test error",
            failed_at=datetime.now(UTC),
        )

    @pytest.mark.asyncio
    async def test_update_serialization_error_is_logged(self, monkeypatch, caplog):
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
        mock_client = _FakeOpenSearchClient()
        dlq = DeadLetterQueue(max_size=100, opensearch_client=mock_client)
        task: Any = self._task()
        task.failed_at = "not-a-datetime"

        with caplog.at_level("ERROR", logger="mahavishnu.core.dead_letter_queue"):
            await dlq._update_task_persistence(task)

        assert "Failed to update task in OpenSearch" in caplog.text
        mock_client.update.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_update_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
        mock_client = _FakeOpenSearchClient()
        mock_client.update.side_effect = ZeroDivisionError("programming error")
        dlq = DeadLetterQueue(max_size=100, opensearch_client=mock_client)

        with pytest.raises(ZeroDivisionError):
            await dlq._update_task_persistence(self._task())

    @pytest.mark.asyncio
    async def test_remove_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
        mock_client = _FakeOpenSearchClient()
        mock_client.delete.side_effect = ZeroDivisionError("programming error")
        dlq = DeadLetterQueue(max_size=100, opensearch_client=mock_client)

        with pytest.raises(ZeroDivisionError):
            await dlq._remove_from_persistence("wf_123")

    @pytest.mark.asyncio
    async def test_clear_all_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
        mock_client = _FakeOpenSearchClient()
        mock_client.delete_by_query.side_effect = ZeroDivisionError("programming error")
        dlq = DeadLetterQueue(max_size=100, opensearch_client=mock_client)

        with pytest.raises(ZeroDivisionError):
            await dlq.clear_all()


class TestStatePathPersistence:
    """Local JSON state path enables cross-process DLQ reads."""

    @pytest.mark.asyncio
    async def test_pending_task_is_visible_to_another_instance(self, tmp_path):
        state_path = tmp_path / "dlq" / "tasks.json"
        producer = DeadLetterQueue(state_path=state_path)
        await producer.enqueue(
            task_id="wf_persisted",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="boom",
        )

        consumer = DeadLetterQueue(state_path=state_path)
        pending = await consumer.list_tasks(status=DeadLetterStatus.PENDING)
        assert [task.task_id for task in pending] == ["wf_persisted"]

    @pytest.mark.asyncio
    async def test_corrupt_state_file_starts_empty(self, tmp_path, caplog):
        state_path = tmp_path / "tasks.json"
        state_path.write_text("{not json", encoding="utf-8")

        with caplog.at_level("ERROR", logger="mahavishnu.core.dead_letter_queue"):
            dlq = DeadLetterQueue(state_path=state_path)

        assert await dlq.list_tasks() == []
        assert "Failed to load dead letter queue state" in caplog.text

    @pytest.mark.asyncio
    async def test_corrupt_state_file_is_quarantined_before_write(self, tmp_path):
        state_path = tmp_path / "tasks.json"
        state_path.write_text("{not json", encoding="utf-8")
        dlq = DeadLetterQueue(state_path=state_path)

        await dlq.enqueue(
            task_id="wf_after_corrupt",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )

        quarantined = list(tmp_path.glob("tasks.json.corrupt-*"))
        assert len(quarantined) == 1
        assert quarantined[0].read_text(encoding="utf-8") == "{not json"
        reader = DeadLetterQueue(state_path=state_path)
        tasks = await reader.list_tasks()
        assert [task.task_id for task in tasks] == ["wf_after_corrupt"]

    @pytest.mark.asyncio
    async def test_persist_failure_does_not_fail_enqueue(self, tmp_path, monkeypatch):
        dlq = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        monkeypatch.setattr(
            dlq_module, "atomic_write_text", Mock(side_effect=OSError("disk full"))
        )

        task = await dlq.enqueue(
            task_id="wf_error",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="boom",
        )

        assert task.task_id == "wf_error"
        assert len(await dlq.list_tasks()) == 1
        assert await dlq.persist_state() is False

    @pytest.mark.asyncio
    async def test_failed_write_is_retried_by_next_persist(
        self, tmp_path, monkeypatch, caplog
    ):
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        original_write = dlq_module.atomic_write_text
        attempts = 0

        def flaky_write(path: Any, text: str, **kwargs: Any) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise OSError("disk full")
            original_write(path, text, **kwargs)

        monkeypatch.setattr(dlq_module, "atomic_write_text", flaky_write)
        with caplog.at_level("ERROR", logger="mahavishnu.core.dead_letter_queue"):
            await dlq.enqueue(
                task_id="wf_retry",
                task={"type": "test"},
                repos=["/path/to/repo"],
                error="boom",
            )

        assert not state_path.exists()
        assert "Failed to persist dead letter queue state" in caplog.text

        await dlq.persist_state()

        reader = DeadLetterQueue(state_path=state_path)
        assert [task.task_id for task in await reader.list_tasks()] == ["wf_retry"]

    @pytest.mark.asyncio
    async def test_stale_persist_does_not_erase_concurrent_entries(self, tmp_path):
        state_path = tmp_path / "tasks.json"
        stale = DeadLetterQueue(state_path=state_path)
        writer = DeadLetterQueue(state_path=state_path)
        await writer.enqueue(
            task_id="wf_writer",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
        )

        await stale.persist_state()

        reader = DeadLetterQueue(state_path=state_path)
        assert [task.task_id for task in await reader.list_tasks()] == ["wf_writer"]

    @pytest.mark.asyncio
    async def test_persist_then_list_sees_other_process_record(self, tmp_path):
        state_path = tmp_path / "tasks.json"
        stale = DeadLetterQueue(state_path=state_path)
        writer = DeadLetterQueue(state_path=state_path)
        await writer.enqueue(
            task_id="wf_other",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
        )

        await stale.persist_state()

        assert [task.task_id for task in await stale.list_tasks()] == ["wf_other"]

    @pytest.mark.asyncio
    async def test_retry_task_reports_not_pending_when_removed_on_disk(
        self, tmp_path, monkeypatch
    ):
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_gone",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        writer = DeadLetterQueue(state_path=state_path)
        await writer.retry_task(
            "wf_gone", callback=AsyncMock(return_value={"status": "ok"})
        )
        # Hold the stale view so the claim sees the changed disk state.
        monkeypatch.setattr(dlq, "_refresh_state_locked", AsyncMock())
        callback = AsyncMock(return_value={"status": "ok"})

        outcome = await dlq.retry_task("wf_gone", callback=callback)

        assert outcome["skipped"] is True
        assert outcome["reason"] == "not_pending"
        callback.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_concurrent_writers_keep_all_entries(self, tmp_path):
        state_path = tmp_path / "tasks.json"
        first = DeadLetterQueue(state_path=state_path)
        second = DeadLetterQueue(state_path=state_path)

        await asyncio.gather(
            *(
                first.enqueue(
                    task_id=f"wf_first_{index}",
                    task={"type": "test"},
                    repos=["/repo"],
                    error="boom",
                )
                for index in range(3)
            ),
            *(
                second.enqueue(
                    task_id=f"wf_second_{index}",
                    task={"type": "test"},
                    repos=["/repo"],
                    error="boom",
                )
                for index in range(3)
            ),
        )

        reader = DeadLetterQueue(state_path=state_path)
        task_ids = {task.task_id for task in await reader.list_tasks()}
        assert task_ids == {
            "wf_first_0",
            "wf_first_1",
            "wf_first_2",
            "wf_second_0",
            "wf_second_1",
            "wf_second_2",
        }

    @pytest.mark.asyncio
    async def test_explicit_retry_callback_overrides_processor_callback(self):
        callback = AsyncMock(return_value={"status": "success"})
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="wf_callback",
            task={"type": "test"},
            repos=["/path/to/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )

        result = await dlq.retry_task("wf_callback", callback=callback)

        assert result["success"] is True
        callback.assert_awaited_once_with({"type": "test"}, ["/path/to/repo"])

    @pytest.mark.asyncio
    async def test_stale_instance_reloads_before_enqueue(self, tmp_path):
        state_path = tmp_path / "tasks.json"
        first = DeadLetterQueue(state_path=state_path)
        second = DeadLetterQueue(state_path=state_path)

        await first.enqueue(
            task_id="wf_first",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        await second.enqueue(
            task_id="wf_second",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )

        reader = DeadLetterQueue(state_path=state_path)
        assert {task.task_id for task in await reader.list_tasks()} == {
            "wf_first",
            "wf_second",
        }

    @pytest.mark.asyncio
    async def test_healed_task_not_resurrected_by_stale_instance(self, tmp_path):
        state_path = tmp_path / "tasks.json"
        writer = DeadLetterQueue(state_path=state_path)
        await writer.enqueue(
            task_id="wf_done",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        stale = DeadLetterQueue(state_path=state_path)
        assert [task.task_id for task in await stale.list_tasks()] == ["wf_done"]

        await writer.retry_task(
            "wf_done", callback=AsyncMock(return_value={"status": "ok"})
        )
        await stale.enqueue(
            task_id="wf_new",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )

        reader = DeadLetterQueue(state_path=state_path)
        assert [task.task_id for task in await reader.list_tasks()] == ["wf_new"]

    @pytest.mark.asyncio
    async def test_batch_retry_persists_once(self, tmp_path, monkeypatch):
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        for index in range(3):
            await dlq.enqueue(
                task_id=f"wf_{index}",
                task={"type": "test"},
                repos=["/repo"],
                error="boom",
                retry_policy=RetryPolicy.IMMEDIATE,
            )
        write_mock = Mock(wraps=dlq_module.atomic_write_text)
        monkeypatch.setattr(dlq_module, "atomic_write_text", write_mock)
        callback = AsyncMock(return_value={"status": "ok"})

        for index in range(3):
            outcome = await dlq.retry_task(
                f"wf_{index}", callback=callback, persist=False
            )
            assert outcome["success"] is True

        # Each task's in-flight claim is persisted before its callback runs.
        assert write_mock.call_count == 3
        await dlq.persist_state()
        assert write_mock.call_count == 4
        reader = DeadLetterQueue(state_path=state_path)
        assert await reader.list_tasks() == []

    @pytest.mark.asyncio
    async def test_process_ready_tasks_claims_durably_so_second_processor_skips(
        self, tmp_path
    ):
        state_path = tmp_path / "tasks.json"
        first = DeadLetterQueue(state_path=state_path)
        await first.enqueue(
            task_id="wf_processor_claim",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        started = asyncio.Event()
        release = asyncio.Event()
        seen_status: list[DeadLetterStatus] = []

        async def _slow_callback(task, repos):
            reader = DeadLetterQueue(state_path=state_path)
            claimed = await reader.get_task("wf_processor_claim")
            assert claimed is not None
            seen_status.append(claimed.status)
            started.set()
            await release.wait()
            return {"status": "ok"}

        first_run = asyncio.create_task(first._process_ready_tasks(_slow_callback))
        await asyncio.wait_for(started.wait(), timeout=2.0)

        second = DeadLetterQueue(state_path=state_path)
        second_callback = AsyncMock(return_value={"status": "ok"})
        await second._process_ready_tasks(second_callback)
        second_callback.assert_not_awaited()

        release.set()
        await asyncio.wait_for(first_run, timeout=2.0)
        assert seen_status == [DeadLetterStatus.RETRYING]
        reader = DeadLetterQueue(state_path=state_path)
        assert await reader.list_tasks() == []

    @pytest.mark.asyncio
    async def test_enqueue_rejects_negative_max_retries(self):
        dlq = DeadLetterQueue(max_size=100)

        with pytest.raises(ValueError, match="max_retries"):
            await dlq.enqueue(
                task_id="wf_negative",
                task={"type": "test"},
                repos=["/repo"],
                error="boom",
                max_retries=-1,
            )

        assert await dlq.list_tasks() == []

    @pytest.mark.asyncio
    async def test_retry_task_claims_durably_and_second_healer_skips(self, tmp_path):
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_claimed",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        started = asyncio.Event()
        release = asyncio.Event()
        seen_status: list[DeadLetterStatus] = []

        async def _slow_callback(task, repos):
            reader = DeadLetterQueue(state_path=state_path)
            claimed_task = await reader.get_task("wf_claimed")
            assert claimed_task is not None
            seen_status.append(claimed_task.status)
            started.set()
            await release.wait()
            return {"status": "ok"}

        first = asyncio.create_task(
            dlq.retry_task("wf_claimed", callback=_slow_callback)
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)

        second_dlq = DeadLetterQueue(state_path=state_path)
        second_callback = AsyncMock(return_value={"status": "ok"})
        skipped = await second_dlq.retry_task("wf_claimed", callback=second_callback)
        assert skipped["skipped"] is True
        assert skipped["reason"] == "in_flight"
        second_callback.assert_not_awaited()

        release.set()
        outcome = await asyncio.wait_for(first, timeout=2.0)
        assert outcome["success"] is True
        assert seen_status == [DeadLetterStatus.RETRYING]
        reader = DeadLetterQueue(state_path=state_path)
        assert await reader.list_tasks() == []

    @pytest.mark.asyncio
    async def test_cancelled_retry_releases_claim(self, tmp_path):
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_cancel",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        started = asyncio.Event()

        async def _hang(task, repos):
            started.set()
            await asyncio.sleep(10)

        retry = asyncio.create_task(dlq.retry_task("wf_cancel", callback=_hang))
        await asyncio.wait_for(started.wait(), timeout=2.0)
        retry.cancel()
        with pytest.raises(asyncio.CancelledError):
            await retry

        reader = DeadLetterQueue(state_path=state_path)
        released = await reader.get_task("wf_cancel")
        assert released is not None
        assert released.status == DeadLetterStatus.PENDING

        outcome = await dlq.retry_task(
            "wf_cancel", callback=AsyncMock(return_value={"status": "ok"})
        )
        assert outcome["success"] is True

    @pytest.mark.asyncio
    async def test_unexpected_callback_error_releases_claim(self, tmp_path):
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_bug",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )

        with pytest.raises(ZeroDivisionError):
            await dlq.retry_task(
                "wf_bug",
                callback=AsyncMock(side_effect=ZeroDivisionError("bug")),
            )

        reader = DeadLetterQueue(state_path=state_path)
        released = await reader.get_task("wf_bug")
        assert released is not None
        assert released.status == DeadLetterStatus.PENDING

    @pytest.mark.asyncio
    async def test_state_lock_timeout_raises_and_rolls_back_claim(
        self, tmp_path, monkeypatch
    ) -> None:
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_locked",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        lock_path = state_path.with_name(state_path.name + ".lock")
        lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            monkeypatch.setattr(locked_state_store, "STATE_LOCK_TIMEOUT_SECONDS", 0.05)
            callback = AsyncMock(return_value={"status": "ok"})

            with pytest.raises(StateLockTimeoutError):
                await dlq.retry_task("wf_locked", callback=callback)

            callback.assert_not_awaited()
            task = await dlq.get_task("wf_locked")
            assert task is not None
            assert task.status == DeadLetterStatus.PENDING
            assert task.claimed_at is None
            assert await dlq.persist_state() is False
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)


class TestRetryPolicyEnforcement:
    """retry_task applies the same exhaustion and backoff rules as the loop."""

    @pytest.mark.asyncio
    async def test_adapter_round_trips_and_reaches_callback(self):
        task = FailedTask(
            task_id="wf_adapter",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            failed_at=datetime.now(UTC),
            adapter="prefect",
        )
        restored = FailedTask.from_dict(task.to_dict())
        assert restored.adapter == "prefect"

        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="wf_adapter",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        callback = AsyncMock(return_value={"status": "ok"})

        result = await dlq.retry_task("wf_adapter", callback=callback)

        assert result["success"] is True
        callback.assert_awaited_once_with(
            {"type": "test", "adapter": "prefect"}, ["/repo"]
        )

    @pytest.mark.asyncio
    async def test_retry_task_exhausts_after_max_retries(self):
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="wf_poison",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
            max_retries=1,
        )
        callback = AsyncMock(side_effect=RuntimeError("always fails"))

        first = await dlq.retry_task("wf_poison", callback=callback)
        assert first["success"] is False
        assert first["exhausted"] is True

        task = await dlq.get_task("wf_poison")
        assert task is not None
        assert task.status == DeadLetterStatus.EXHAUSTED
        assert task.retry_count == 1

        second = await dlq.retry_task("wf_poison", callback=callback)
        assert second["success"] is False
        assert second["skipped"] is True
        assert second["reason"] == "exhausted"
        assert callback.await_count == 1
        assert dlq._stats["exhausted"] == 1

    @pytest.mark.asyncio
    async def test_retry_task_marks_preexisting_exhausted_task(self):
        dlq = DeadLetterQueue()
        task = FailedTask(
            task_id="wf_legacy",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            failed_at=datetime.now(UTC),
            retry_count=3,
            max_retries=3,
            next_retry_at=datetime.now(UTC),
        )
        async with dlq._lock:
            dlq._queue.append(task)
        callback = AsyncMock()

        result = await dlq.retry_task("wf_legacy", callback=callback)

        assert result["skipped"] is True
        assert result["reason"] == "exhausted"
        callback.assert_not_awaited()
        updated = await dlq.get_task("wf_legacy")
        assert updated is not None
        assert updated.status == DeadLetterStatus.EXHAUSTED

    @pytest.mark.asyncio
    async def test_retry_task_respects_backoff(self):
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="wf_backoff",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.EXPONENTIAL,
        )
        callback = AsyncMock(return_value={"status": "ok"})

        result = await dlq.retry_task("wf_backoff", callback=callback)

        assert result["success"] is False
        assert result["skipped"] is True
        assert result["reason"] == "backoff"
        callback.assert_not_awaited()
        task = await dlq.get_task("wf_backoff")
        assert task is not None
        assert task.retry_count == 0
        assert task.status == DeadLetterStatus.PENDING

    @pytest.mark.asyncio
    async def test_failed_retry_schedules_next_backoff(self):
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="wf_linear",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.LINEAR,
            max_retries=3,
        )
        task = await dlq.get_task("wf_linear")
        assert task is not None
        async with dlq._lock:
            task.next_retry_at = datetime.now(UTC) - timedelta(minutes=1)
        callback = AsyncMock(side_effect=RuntimeError("still failing"))

        result = await dlq.retry_task("wf_linear", callback=callback)

        assert result["success"] is False
        assert result["exhausted"] is False
        task = await dlq.get_task("wf_linear")
        assert task is not None
        assert task.retry_count == 1
        assert task.status == DeadLetterStatus.PENDING
        assert task.next_retry_at is not None
        assert task.next_retry_at > datetime.now(UTC)

    @pytest.mark.asyncio
    async def test_retry_task_skips_policy_never(self):
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="wf_never",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.NEVER,
        )
        callback = AsyncMock()

        result = await dlq.retry_task("wf_never", callback=callback)

        assert result["success"] is False
        assert result["skipped"] is True
        assert result["reason"] == "policy_never"
        callback.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_retry_task_skips_not_scheduled(self):
        dlq = DeadLetterQueue()
        task = FailedTask(
            task_id="wf_unscheduled",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            failed_at=datetime.now(UTC),
            retry_policy=RetryPolicy.IMMEDIATE,
            next_retry_at=None,
        )
        async with dlq._lock:
            dlq._queue.append(task)
        callback = AsyncMock()

        result = await dlq.retry_task("wf_unscheduled", callback=callback)

        assert result["success"] is False
        assert result["skipped"] is True
        assert result["reason"] == "not_scheduled"
        callback.assert_not_awaited()


class TestMockOpenSearchClientGuard:
    """Mock OpenSearch clients are treated as unavailable."""

    @pytest.mark.asyncio
    async def test_unittest_mock_client_is_not_written(self, monkeypatch):
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
        mock_client = AsyncMock()
        dlq = DeadLetterQueue(opensearch_client=mock_client)

        await dlq.enqueue(
            task_id="wf_mock",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
        )

        mock_client.index.assert_not_awaited()
        assert [task.task_id for task in await dlq.list_tasks()] == ["wf_mock"]

    @pytest.mark.asyncio
    async def test_mock_client_rejected_when_fail_closed(self, monkeypatch):
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
        mock_client = AsyncMock()
        dlq = DeadLetterQueue(
            opensearch_client=mock_client,
            fail_on_opensearch_unavailable=True,
        )

        with pytest.raises(ExternalServiceError):
            await dlq.enqueue(
                task_id="wf_mock_closed",
                task={"type": "test"},
                repos=["/repo"],
                error="boom",
            )

        mock_client.index.assert_not_awaited()
        assert dlq._queue == []

    @pytest.mark.asyncio
    async def test_fallback_mock_client_is_not_written(self, monkeypatch):
        monkeypatch.setattr(dlq_module, "OPENSEARCH_AVAILABLE", True)
        client = _SpyMockAsyncOpenSearch()
        dlq = DeadLetterQueue(opensearch_client=client)

        await dlq.enqueue(
            task_id="wf_fallback_mock",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
        )

        assert client.index_calls == 0
        assert dlq._has_opensearch_client() is False


@pytest.mark.asyncio
async def test_collect_component_checks_reports_dlq_depth(tmp_path, monkeypatch):
    """The health body carries DLQ pending and exhausted depth."""
    from mahavishnu.core import dlq_integration
    from mahavishnu.mcp.bootstrap import collect_component_checks

    state_path = tmp_path / "dlq" / "tasks.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "tasks": [
                    {"task_id": "wf_pending", "status": "pending"},
                    {"task_id": "wf_exhausted", "status": "exhausted"},
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(dlq_integration, "DLQ_STATE_PATH", state_path)
    monkeypatch.setattr("mahavishnu.mcp.eval_feed.get_eval_feed_state", lambda: None)
    monkeypatch.setattr(
        "mahavishnu.mcp.signer_feed.get_signer_feed_state", lambda: None
    )
    monkeypatch.setattr(
        "mahavishnu.mcp.hook_bridge_feed.get_hook_bridge_feed_state", lambda: None
    )
    monkeypatch.setattr(
        "mahavishnu.plan_index.health.get_plan_index_feed_state", lambda: None
    )

    checks = await collect_component_checks(SimpleNamespace())

    dlq_check = checks["dlq"]
    assert dlq_check["ok"] is True
    assert dlq_check["pending"] == 1
    assert dlq_check["exhausted"] == 1
    assert dlq_check["total"] == 2
    assert dlq_check["source"]


class TestClaimLeaseAndOperatorEscape:
    """RETRYING claims expire, and operators can requeue exhausted tasks."""

    @staticmethod
    def _rewrite_state(state_path: Any, **overrides: Any) -> None:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
        payload["tasks"][0].update(overrides)
        state_path.write_text(json.dumps(payload), encoding="utf-8")

    @pytest.mark.asyncio
    async def test_stale_retrying_claim_is_taken_over_after_lease(
        self, tmp_path
    ) -> None:
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_stale",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        self._rewrite_state(
            state_path,
            status=DeadLetterStatus.RETRYING.value,
            claimed_at=(datetime.now(UTC) - timedelta(hours=2)).isoformat(),
            next_retry_at=(datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        )

        second = DeadLetterQueue(state_path=state_path)
        callback = AsyncMock(return_value={"status": "ok"})

        outcome = await second.retry_task("wf_stale", callback=callback)

        assert outcome["success"] is True
        callback.assert_awaited_once()
        reader = DeadLetterQueue(state_path=state_path)
        assert await reader.list_tasks() == []

    @pytest.mark.asyncio
    async def test_fresh_retrying_claim_is_not_taken_over(self, tmp_path) -> None:
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_live",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        self._rewrite_state(
            state_path,
            status=DeadLetterStatus.RETRYING.value,
            claimed_at=datetime.now(UTC).isoformat(),
            next_retry_at=(datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        )

        second = DeadLetterQueue(state_path=state_path)
        callback = AsyncMock(return_value={"status": "ok"})

        outcome = await second.retry_task("wf_live", callback=callback)

        assert outcome["skipped"] is True
        assert outcome["reason"] == "in_flight"
        callback.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_claimless_legacy_retrying_record_is_stale(self, tmp_path) -> None:
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_legacy",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        self._rewrite_state(
            state_path,
            status=DeadLetterStatus.RETRYING.value,
            claimed_at=None,
            next_retry_at=(datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        )

        second = DeadLetterQueue(state_path=state_path)
        callback = AsyncMock(return_value={"status": "ok"})

        outcome = await second.retry_task("wf_legacy", callback=callback)

        assert outcome["success"] is True
        callback.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_retry_processor_reclaims_stale_retrying_task(self, tmp_path) -> None:
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_processor_stale",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        self._rewrite_state(
            state_path,
            status=DeadLetterStatus.RETRYING.value,
            claimed_at=(datetime.now(UTC) - timedelta(hours=2)).isoformat(),
            next_retry_at=(datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        )

        second = DeadLetterQueue(state_path=state_path)
        callback = AsyncMock(return_value={"status": "ok"})

        await second._process_ready_tasks(callback)

        callback.assert_awaited_once()
        reader = DeadLetterQueue(state_path=state_path)
        assert await reader.list_tasks() == []

    @pytest.mark.asyncio
    async def test_release_claim_returns_stuck_task_to_pending(self, tmp_path) -> None:
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_stuck",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        self._rewrite_state(
            state_path,
            status=DeadLetterStatus.RETRYING.value,
            claimed_at=datetime.now(UTC).isoformat(),
        )
        second = DeadLetterQueue(state_path=state_path)

        released = await second.release_claim("wf_stuck")

        assert released["success"] is True
        assert released["status"] == DeadLetterStatus.PENDING.value
        reader = DeadLetterQueue(state_path=state_path)
        task = await reader.get_task("wf_stuck")
        assert task is not None
        assert task.status == DeadLetterStatus.PENDING
        assert task.claimed_at is None

    @pytest.mark.asyncio
    async def test_requeue_exhausted_task_grants_another_attempt(self) -> None:
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="wf_poison",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
            max_retries=1,
        )
        first = await dlq.retry_task(
            "wf_poison", callback=AsyncMock(side_effect=RuntimeError("poison"))
        )
        assert first["exhausted"] is True
        assert dlq._stats["exhausted"] == 1

        requeued = await dlq.requeue_task("wf_poison")

        assert requeued["success"] is True
        assert requeued["previous_status"] == DeadLetterStatus.EXHAUSTED.value
        task = await dlq.get_task("wf_poison")
        assert task is not None
        assert task.status == DeadLetterStatus.PENDING
        assert task.retry_count == 0
        assert task.max_retries >= 1
        assert task.next_retry_at is not None
        assert task.next_retry_at <= datetime.now(UTC)

        outcome = await dlq.retry_task(
            "wf_poison", callback=AsyncMock(return_value={"status": "ok"})
        )
        assert outcome["success"] is True
        assert await dlq.get_task("wf_poison") is None

    @pytest.mark.asyncio
    async def test_requeue_zero_cap_exhausted_task_raises_cap(self) -> None:
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="wf_zero",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
            max_retries=0,
        )
        capped = await dlq.retry_task("wf_zero", callback=AsyncMock())
        assert capped["reason"] == "exhausted"

        requeued = await dlq.requeue_task("wf_zero")

        assert requeued["success"] is True
        assert requeued["retry_count"] == 0
        assert requeued["max_retries"] == 1
        task = await dlq.get_task("wf_zero")
        assert task is not None
        assert task.status == DeadLetterStatus.PENDING

    @pytest.mark.asyncio
    async def test_requeue_live_retrying_claim_requires_force(self, tmp_path) -> None:
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_live_requeue",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.IMMEDIATE,
        )
        self._rewrite_state(
            state_path,
            status=DeadLetterStatus.RETRYING.value,
            claimed_at=datetime.now(UTC).isoformat(),
        )
        second = DeadLetterQueue(state_path=state_path)

        refused = await second.requeue_task("wf_live_requeue")

        assert refused["success"] is False
        assert refused["reason"] == "in_flight"

        forced = await second.requeue_task("wf_live_requeue", force=True)

        assert forced["success"] is True
        reader = DeadLetterQueue(state_path=state_path)
        task = await reader.get_task("wf_live_requeue")
        assert task is not None
        assert task.status == DeadLetterStatus.PENDING
        assert task.claimed_at is None

    @pytest.mark.asyncio
    async def test_requeue_unknown_task_reports_not_found(self) -> None:
        outcome = await DeadLetterQueue().requeue_task("missing")

        assert outcome["success"] is False
        assert outcome["reason"] == "not_found"

    @pytest.mark.asyncio
    async def test_list_tasks_is_not_capped_by_default(self) -> None:
        dlq = DeadLetterQueue(max_size=1000)
        async with dlq._lock:
            for index in range(105):
                dlq._queue.append(
                    FailedTask(
                        task_id=f"wf_{index}",
                        task={"type": "test"},
                        repos=["/repo"],
                        error="boom",
                        failed_at=datetime.now(UTC),
                    )
                )

        assert len(await dlq.list_tasks()) == 105
        assert len(await dlq.list_tasks(limit=3)) == 3

    @pytest.mark.asyncio
    async def test_restore_task_counts_attempt_and_applies_backoff(
        self, tmp_path
    ) -> None:
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="wf_restore",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
            retry_policy=RetryPolicy.EXPONENTIAL,
            max_retries=3,
        )
        task = await dlq.get_task("wf_restore")
        assert task is not None
        before = datetime.now(UTC)

        await dlq.restore_task(task)

        assert task.status == DeadLetterStatus.PENDING
        assert task.retry_count == 1
        assert task.total_attempts == 2
        assert task.claimed_at is None
        assert task.next_retry_at is not None
        assert task.next_retry_at > before + timedelta(minutes=1)
        reader = DeadLetterQueue(state_path=state_path)
        persisted = await reader.get_task("wf_restore")
        assert persisted is not None
        assert persisted.retry_count == 1


class TestEnqueueIdempotencyAndPersistReporting:
    """Duplicate enqueues are no-ops and failed state writes are reported."""

    @pytest.mark.asyncio
    async def test_duplicate_enqueue_returns_existing_entry(self, tmp_path) -> None:
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        first = await dlq.enqueue(
            task_id="wf_dup",
            task={"type": "test"},
            repos=["/repo"],
            error="first failure",
        )

        second = await dlq.enqueue(
            task_id="wf_dup",
            task={"type": "test"},
            repos=["/repo"],
            error="second failure",
        )

        assert second.task_id == first.task_id == "wf_dup"
        assert second.error == "first failure"
        assert dlq._stats["enqueued_total"] == 1
        assert [task.task_id for task in await dlq.list_tasks()] == ["wf_dup"]
        reader = DeadLetterQueue(state_path=state_path)
        persisted = await reader.list_tasks()
        assert [task.task_id for task in persisted] == ["wf_dup"]
        assert persisted[0].error == "first failure"

    @pytest.mark.asyncio
    async def test_duplicate_enqueue_across_processes_keeps_one_entry(
        self, tmp_path
    ) -> None:
        state_path = tmp_path / "tasks.json"
        first = DeadLetterQueue(state_path=state_path)
        second = DeadLetterQueue(state_path=state_path)
        await first.enqueue(
            task_id="wf_shared",
            task={"type": "test"},
            repos=["/repo"],
            error="boom",
        )

        await second.enqueue(
            task_id="wf_shared",
            task={"type": "test"},
            repos=["/repo"],
            error="boom again",
        )

        reader = DeadLetterQueue(state_path=state_path)
        assert [task.task_id for task in await reader.list_tasks()] == ["wf_shared"]

    @pytest.mark.asyncio
    async def test_enqueue_reports_failed_state_write(
        self, tmp_path, monkeypatch, caplog
    ) -> None:
        dlq = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        monkeypatch.setattr(
            dlq_module, "atomic_write_text", Mock(side_effect=OSError("disk full"))
        )

        with caplog.at_level("ERROR", logger="mahavishnu.core.dead_letter_queue"):
            task = await dlq.enqueue(
                task_id="wf_unpersisted",
                task={"type": "test"},
                repos=["/repo"],
                error="boom",
            )

        assert task.state_persisted is False
        assert "state write failed" in caplog.text
        assert task.to_dict().get("state_persisted") is None


@pytest.mark.asyncio
async def test_metrics_scrape_refreshes_dlq_depth(tmp_path, monkeypatch):
    """A /metrics scrape publishes current DLQ depth for the alert rule."""
    from prometheus_client import generate_latest

    from mahavishnu.core import dlq_integration
    from mahavishnu.mcp import bootstrap

    state_path = tmp_path / "dlq" / "tasks.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text(
        json.dumps(
            {
                "tasks": [
                    {"task_id": "wf_exhausted", "status": "exhausted"},
                    {"task_id": "wf_pending", "status": "pending"},
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(dlq_integration, "DLQ_STATE_PATH", state_path)

    routes: dict[str, Any] = {}

    class _RouteServer:
        def custom_route(self, path: str, methods: list[str]):
            def decorator(handler: Any) -> Any:
                routes[path] = handler
                return handler

            return decorator

    bootstrap.register_health_endpoint(SimpleNamespace(server=_RouteServer()), "test")
    monkeypatch.setattr(
        "monitoring.metrics.metrics_endpoint", AsyncMock(return_value="ok")
    )

    response = await routes["/metrics"]()

    assert response == "ok"
    exposition = generate_latest().decode()
    assert 'mahavishnu_dlq_tasks{status="exhausted"} 1.0' in exposition
    assert 'mahavishnu_dlq_tasks{status="pending"} 1.0' in exposition


@pytest.mark.asyncio
async def test_dlq_depth_check_reports_degraded_on_corrupt_state(tmp_path, monkeypatch):
    """A corrupt state file is degraded and publishes zero depth."""
    from mahavishnu.core import dlq_integration
    from mahavishnu.mcp import bootstrap

    state_path = tmp_path / "dlq" / "tasks.json"
    state_path.parent.mkdir(parents=True)
    state_path.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(dlq_integration, "DLQ_STATE_PATH", state_path)

    check = await bootstrap._dlq_depth_check()

    assert check["ok"] is False
    assert check["status"] == "degraded"
    assert check["total"] == 0
