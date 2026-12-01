"""Tests for the SIZE_AWARE pool selector.

The selector weighs the work a pool is carrying by the duration the
caller expects, so a long task is not handed to a pool that is already
running long work. This is the scheduling idea from Close.com's
orchestrated pytest workers, adapted to a router that dispatches one
task at a time.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from mahavishnu.pools.manager import (
    DEFAULT_TASK_ESTIMATE_SECONDS,
    PoolManager,
    PoolSelector,
)


def _make_manager() -> PoolManager:
    """A PoolManager with no pools registered."""
    return PoolManager(terminal_manager=MagicMock(), message_bus=None)


def _fake_pool(pool_id: str, worker_count: int = 2) -> MagicMock:
    """A stand-in pool with a worker set and a completing execute_task."""
    pool = MagicMock()
    pool.pool_id = pool_id
    pool._workers = {f"w{i}": f"worker_{i}" for i in range(worker_count)}
    pool.execute_task = AsyncMock(return_value={"status": "completed"})
    return pool


def _stub_pool_bookkeeping(mgr: PoolManager) -> None:
    """Silence the post-dispatch bookkeeping the selector does not need."""
    mgr._persist_pool_state = AsyncMock()
    mgr._refresh_pool_worker_metrics = MagicMock()
    mgr.message_bus = MagicMock()
    mgr.message_bus.publish = AsyncMock()


@pytest.mark.unit
class TestSizeAwareSelector:
    """The selector exists, and it weighs work by duration."""

    def test_selector_resolves_from_its_wire_value(self) -> None:
        """``size_aware`` is a distinct, resolvable selector value."""
        assert PoolSelector("size_aware") is PoolSelector.SIZE_AWARE
        assert PoolSelector.SIZE_AWARE.value == "size_aware"
        assert PoolSelector.SIZE_AWARE not in (
            PoolSelector.LEAST_LOADED,
            PoolSelector.ROUND_ROBIN,
            PoolSelector.RANDOM,
        )

    async def test_prefers_the_pool_carrying_less_work(self) -> None:
        """A pool running a long task is less attractive than an idle one."""
        mgr = _make_manager()
        mgr._pools = {"small": _fake_pool("small"), "busy": _fake_pool("busy")}

        mgr._mark_pool_busy("busy", estimated_duration_seconds=600.0)

        assert await mgr._get_size_aware_pool() == "small"

    async def test_a_long_task_makes_its_pool_less_attractive(self) -> None:
        """The estimate is what makes the difference, not the count.

        Both pools have one task in flight. The one holding the long
        task carries more expected work, so it loses.
        """
        mgr = _make_manager()
        mgr._pools = {"quick": _fake_pool("quick"), "slow": _fake_pool("slow")}

        mgr._mark_pool_busy("quick", estimated_duration_seconds=1.0)
        mgr._mark_pool_busy("slow", estimated_duration_seconds=600.0)

        assert await mgr._get_size_aware_pool() == "quick"

    async def test_ties_break_on_in_flight_count_then_pool_size(self) -> None:
        """Equal committed work falls back to count, then to pool size."""
        mgr = _make_manager()
        mgr._pools = {
            "many": _fake_pool("many", worker_count=8),
            "few": _fake_pool("few", worker_count=2),
        }

        mgr._mark_pool_busy("many", estimated_duration_seconds=60.0)
        mgr._mark_pool_busy("few", estimated_duration_seconds=60.0)
        mgr._mark_pool_busy("few", estimated_duration_seconds=60.0)

        assert await mgr._get_size_aware_pool() == "many"

    async def test_an_empty_registry_selects_nothing(self) -> None:
        """With no pools there is nothing to select."""
        mgr = _make_manager()
        mgr._pools = {}

        assert await mgr._get_size_aware_pool() is None

    def test_counters_drain_to_zero(self) -> None:
        """A pool that has finished its work leaves no residue."""
        mgr = _make_manager()
        mgr._pools = {"a": _fake_pool("a")}

        mgr._mark_pool_busy("a", estimated_duration_seconds=30.0)
        assert mgr._pool_inflight["a"] == 1
        assert mgr._pool_committed_seconds["a"] == 30.0

        mgr._mark_pool_idle("a", estimated_duration_seconds=30.0)
        assert "a" not in mgr._pool_inflight
        assert "a" not in mgr._pool_committed_seconds

    def test_a_task_without_an_estimate_contributes_the_default(self) -> None:
        """An unestimated task still has to count for something."""
        mgr = _make_manager()
        mgr._pools = {"a": _fake_pool("a")}

        mgr._mark_pool_busy("a")
        assert mgr._pool_committed_seconds["a"] == DEFAULT_TASK_ESTIMATE_SECONDS

    async def test_execute_on_pool_marks_the_pool_busy_while_it_runs(self) -> None:
        """The pool is marked busy for the duration of the task.

        The marker is what the selector reads, so a task that is
        actually running has to be visible to it — and it has to be
        released when the task ends.
        """
        mgr = _make_manager()
        pool = _fake_pool("a")
        started = asyncio.Event()
        release = asyncio.Event()

        async def _blocking_execute(task: dict) -> dict:
            started.set()
            await release.wait()
            return {"status": "completed"}

        pool.execute_task = AsyncMock(side_effect=_blocking_execute)
        mgr._pools = {"a": pool}
        _stub_pool_bookkeeping(mgr)

        dispatch = asyncio.create_task(
            mgr.execute_on_pool(
                "a", {"prompt": "x"}, estimated_duration_seconds=120.0
            )
        )
        await started.wait()

        assert mgr._pool_inflight["a"] == 1
        assert mgr._pool_committed_seconds["a"] == 120.0

        release.set()
        await dispatch

        assert "a" not in mgr._pool_inflight
        assert "a" not in mgr._pool_committed_seconds

    async def test_a_failing_task_still_releases_the_marker(self) -> None:
        """A task that raises must not leave the pool marked busy."""
        mgr = _make_manager()
        pool = _fake_pool("a")
        pool.execute_task = AsyncMock(side_effect=RuntimeError("boom"))
        mgr._pools = {"a": pool}
        _stub_pool_bookkeeping(mgr)

        with pytest.raises(RuntimeError):
            await mgr.execute_on_pool(
                "a", {"prompt": "x"}, estimated_duration_seconds=120.0
            )

        assert "a" not in mgr._pool_inflight
        assert "a" not in mgr._pool_committed_seconds
