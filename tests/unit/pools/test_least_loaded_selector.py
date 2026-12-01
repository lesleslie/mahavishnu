"""Tests for the LEAST_LOADED pool selector.

The selector measures the work a pool is carrying — the tasks running in
it right now — rather than the number of workers it happens to have. A
pool with eight idle workers is less loaded than a pool with two workers
both running a task, and the selector has to say so.

A tie does not resolve to the same pool every time either: an idle fleet
should spread work, not pile it onto whichever pool sorts first.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from mahavishnu.pools.manager import PoolManager, PoolSelector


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


def _register(
    mgr: PoolManager,
    pool_id: str,
    worker_count: int,
    inflight: int = 0,
) -> None:
    """Register a pool with a worker count and a number of tasks running."""
    mgr._pools[pool_id] = _fake_pool(pool_id, worker_count=worker_count)
    mgr._pool_worker_counts[pool_id] = worker_count
    for _ in range(inflight):
        mgr._mark_pool_busy(pool_id, 60.0)


@pytest.mark.unit
class TestLeastLoadedMeasuresLoad:
    """The selector weighs what a pool is carrying, not how big it is."""

    def test_selector_resolves_from_its_wire_value(self) -> None:
        """``least_loaded`` is a distinct, resolvable selector value."""
        assert PoolSelector("least_loaded") is PoolSelector.LEAST_LOADED
        assert PoolSelector.LEAST_LOADED.value == "least_loaded"

    async def test_saturated_small_pool_loses_to_idle_large_pool(self) -> None:
        """A pool carrying two tasks is more loaded than an idle bigger one.

        This is the contract violation: the selector used to compare
        worker counts, so the two-worker pool won because it was
        smaller, however busy it was.
        """
        mgr = _make_manager()
        _register(mgr, "small_2w", worker_count=2, inflight=2)
        _register(mgr, "big_8w", worker_count=8, inflight=0)

        assert await mgr._get_least_loaded_pool() == "big_8w"

    async def test_idle_small_pool_still_wins_over_busy_large_pool(self) -> None:
        """Pool size must not decide the outcome in the other direction."""
        mgr = _make_manager()
        _register(mgr, "small_2w", worker_count=2, inflight=0)
        _register(mgr, "big_8w", worker_count=8, inflight=5)

        assert await mgr._get_least_loaded_pool() == "small_2w"

    async def test_one_more_task_makes_a_pool_loser(self) -> None:
        """The measure counts tasks, so a single extra task changes the pick."""
        mgr = _make_manager()
        _register(mgr, "a", worker_count=4, inflight=0)
        _register(mgr, "b", worker_count=4, inflight=1)

        assert await mgr._get_least_loaded_pool() == "a"

    async def test_no_pools_returns_none(self) -> None:
        """Nothing registered means nothing to choose."""
        mgr = _make_manager()

        assert await mgr._get_least_loaded_pool() is None

    async def test_allowlist_fallback_measures_load_too(self) -> None:
        """The ADR-014 fallback must agree with the main path.

        The allowlist is the security boundary, so the fallback picks
        from inside it — but it still has to pick the least-loaded pool
        in there, not the smallest one.
        """
        mgr = _make_manager()
        _register(mgr, "small_2w", worker_count=2, inflight=2)
        _register(mgr, "big_8w", worker_count=8, inflight=0)

        chosen = await mgr._select_least_loaded_in_allowlist(
            {"small_2w", "big_8w"}
        )

        assert chosen == "big_8w"

    async def test_allowlist_fallback_respects_the_allowlist(self) -> None:
        """A pool outside the allowlist is never chosen."""
        mgr = _make_manager()
        _register(mgr, "allowed", worker_count=8, inflight=0)
        _register(mgr, "forbidden", worker_count=1, inflight=0)

        chosen = await mgr._select_least_loaded_in_allowlist({"allowed"})

        assert chosen == "allowed"

    async def test_allowlist_fallback_empty_returns_none(self) -> None:
        """No intersection means no choice."""
        mgr = _make_manager()
        _register(mgr, "a", worker_count=2, inflight=0)

        assert await mgr._select_least_loaded_in_allowlist({"no_such_pool"}) is None


@pytest.mark.unit
class TestLeastLoadedTiesSpread:
    """An idle fleet spreads work instead of piling it onto one pool."""

    async def test_ties_rotate_between_equally_loaded_pools(self) -> None:
        """Two idle pools, several routes: both pools get chosen."""
        mgr = _make_manager()
        _register(mgr, "a", worker_count=4, inflight=0)
        _register(mgr, "b", worker_count=4, inflight=0)

        picks = [await mgr._get_least_loaded_pool() for _ in range(4)]

        assert set(picks) == {"a", "b"}

    async def test_rotation_alternates_rather_than_repeating(self) -> None:
        """Consecutive idle routes do not land on the same pool twice."""
        mgr = _make_manager()
        _register(mgr, "a", worker_count=4, inflight=0)
        _register(mgr, "b", worker_count=4, inflight=0)

        picks = [await mgr._get_least_loaded_pool() for _ in range(4)]

        assert all(first != second for first, second in zip(picks, picks[1:]))

    async def test_ties_rotate_with_three_pools(self) -> None:
        """The rotation covers every tied pool, not just two."""
        mgr = _make_manager()
        for name in ("a", "b", "c"):
            _register(mgr, name, worker_count=4, inflight=0)

        picks = [await mgr._get_least_loaded_pool() for _ in range(6)]

        assert set(picks) == {"a", "b", "c"}

    async def test_a_busy_pool_is_skipped_while_idle_ones_rotate(self) -> None:
        """Rotation only applies among the equally-least-loaded pools."""
        mgr = _make_manager()
        _register(mgr, "a", worker_count=4, inflight=0)
        _register(mgr, "b", worker_count=4, inflight=0)
        _register(mgr, "busy", worker_count=4, inflight=3)

        picks = [await mgr._get_least_loaded_pool() for _ in range(4)]

        assert set(picks) == {"a", "b"}
