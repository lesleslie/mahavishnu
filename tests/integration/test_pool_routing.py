"""Integration tests for least-loaded pool routing.

The selector measures the work a pool is carrying — the tasks running in
it — not the number of workers it has. These tests cover that at the
integration level: the choice follows load, a closed pool is never
chosen, an idle fleet spreads its work, and the selection stays cheap
with a hundred pools registered.
"""

import time
from unittest.mock import MagicMock, patch

import pytest

from mahavishnu.pools import PoolConfig, PoolManager, PoolSelector


def _make_manager():
    """A PoolManager with the message bus the routing path expects."""
    from mahavishnu.mcp.protocols.message_bus import MessageBus

    with patch("mahavishnu.core.app.TerminalManager"):
        return PoolManager(
            terminal_manager=MagicMock(),
            session_buddy_client=None,
            message_bus=MessageBus(),
        )


def _register_pool(pool_mgr, pool_id, worker_count):
    """Register a pool with a given number of workers."""
    mock_pool = MagicMock()
    mock_pool.pool_id = pool_id
    mock_pool.config = PoolConfig(
        name=pool_id,
        pool_type="mahavishnu",
        min_workers=worker_count,
        max_workers=worker_count * 2,
    )
    mock_pool._workers = {f"w{j}": f"w{j}" for j in range(worker_count)}

    async def mock_execute(task, pool_id=pool_id):
        return {"pool_id": pool_id, "status": "completed"}

    mock_pool.execute_task = mock_execute
    pool_mgr._pools[pool_id] = mock_pool
    pool_mgr._pool_worker_counts[pool_id] = worker_count
    return mock_pool


def _load(pool_mgr, pool_id, tasks):
    """Give a pool ``tasks`` tasks in flight."""
    for _ in range(tasks):
        pool_mgr._mark_pool_busy(pool_id, 60.0)


class TestLeastLoadedSelection:
    """The selector follows load, not pool size."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_least_loaded_scalability_100_pools(self):
        """Selection stays cheap with 100 pools registered."""
        pool_mgr = _make_manager()

        for i in range(100):
            _register_pool(pool_mgr, f"pool{i}", i % 10)

        start = time.time()
        for _ in range(1000):
            pool_id = await pool_mgr._get_least_loaded_pool()
            assert pool_id is not None
        elapsed = time.time() - start

        assert elapsed < 1.0, f"1000 route operations took {elapsed:.2f}s"

        print(
            f"Least-loaded routing (100 pools): 1000 routes in {elapsed:.3f}s "
            f"({1000 / elapsed:.0f} routes/sec)"
        )

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_least_loaded_correctness(self):
        """The pool with the fewest tasks in flight wins, whatever its size."""
        pool_mgr = _make_manager()

        # Deliberately mixed: the smallest pool carries the most work.
        _register_pool(pool_mgr, "pool0", 5)
        _register_pool(pool_mgr, "pool1", 8)
        _register_pool(pool_mgr, "pool2", 1)
        _load(pool_mgr, "pool0", 4)
        _load(pool_mgr, "pool1", 2)
        _load(pool_mgr, "pool2", 1)

        least_loaded = await pool_mgr._get_least_loaded_pool()

        assert least_loaded == "pool2", f"Expected pool2, got {least_loaded}"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_least_loaded_ignores_pool_size(self):
        """A recorded worker count does not decide the choice."""
        pool_mgr = _make_manager()

        _register_pool(pool_mgr, "small", 1)
        _register_pool(pool_mgr, "large", 32)
        _load(pool_mgr, "small", 3)

        least_loaded = await pool_mgr._get_least_loaded_pool()

        assert least_loaded == "large"

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_least_loaded_ignores_closed_pool(self):
        """A closed pool is never chosen."""
        pool_mgr = _make_manager()

        for i in range(3):
            _register_pool(pool_mgr, f"pool{i}", 5)

        async def mock_stop():
            pass

        pool_mgr._pools["pool0"].stop = mock_stop
        await pool_mgr.close_pool("pool0")

        least_loaded = await pool_mgr._get_least_loaded_pool()

        assert least_loaded in ["pool1", "pool2"], (
            f"Expected pool1 or pool2, got {least_loaded}"
        )
        assert "pool0" not in pool_mgr._pools

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_least_loaded_spreads_an_idle_fleet(self):
        """Idle pools are worked through in turn, not piled onto one."""
        pool_mgr = _make_manager()

        for name in ("a", "b", "c"):
            _register_pool(pool_mgr, name, 4)

        picks = [await pool_mgr._get_least_loaded_pool() for _ in range(6)]

        assert set(picks) == {"a", "b", "c"}

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_least_loaded_prefers_the_free_pool(self):
        """The busy pool is skipped while the free one takes the task."""
        pool_mgr = _make_manager()

        _register_pool(pool_mgr, "busy", 4)
        _register_pool(pool_mgr, "free", 4)
        _load(pool_mgr, "busy", 3)

        least_loaded = await pool_mgr._get_least_loaded_pool()

        assert least_loaded == "free"


class TestLeastLoadedRouting:
    """Test least-loaded routing integration."""

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_route_least_loaded_integration(self):
        """Test full route_task with LEAST_LOADED selector."""
        pool_mgr = _make_manager()

        _register_pool(pool_mgr, "pool0", 5)
        _register_pool(pool_mgr, "pool1", 8)
        _register_pool(pool_mgr, "pool2", 1)
        _load(pool_mgr, "pool0", 2)
        _load(pool_mgr, "pool1", 1)

        result = await pool_mgr.route_task(
            {"prompt": "Test"},
            pool_selector=PoolSelector.LEAST_LOADED,
        )

        # pool2 carries the least work.
        assert result["pool_id"] == "pool2"
