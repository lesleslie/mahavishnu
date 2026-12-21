"""Tests for the ``WorkerManager.close_worker`` error boundary."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from mahavishnu.workers.manager import WorkerManager


@pytest.fixture
def manager() -> WorkerManager:
    """WorkerManager with a stubbed terminal manager."""
    return WorkerManager(terminal_manager=MagicMock(), max_concurrent=1)


class TestCloseWorkerErrorBoundaries:
    """Typed stop failures are logged; unexpected errors propagate."""

    async def test_typed_stop_error_is_logged_and_worker_removed(
        self, manager: WorkerManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        worker = MagicMock()
        worker.stop = AsyncMock(side_effect=RuntimeError("stop failed"))
        manager._workers["w1"] = worker

        with caplog.at_level("ERROR"):
            await manager.close_worker("w1")

        assert "w1" not in manager._workers
        assert "Failed to close worker w1" in caplog.text

    async def test_os_error_is_swallowed(self, manager: WorkerManager) -> None:
        worker = MagicMock()
        worker.stop = AsyncMock(side_effect=OSError("io failed"))
        manager._workers["w1"] = worker

        await manager.close_worker("w1")

        assert "w1" not in manager._workers

    async def test_unexpected_stop_error_propagates(
        self, manager: WorkerManager
    ) -> None:
        worker = MagicMock()
        worker.stop = AsyncMock(side_effect=ZeroDivisionError("bug"))
        manager._workers["w1"] = worker

        with pytest.raises(ZeroDivisionError):
            await manager.close_worker("w1")

        # The finally block still drops the worker from the registry.
        assert "w1" not in manager._workers
