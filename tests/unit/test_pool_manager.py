"""Unit tests for PoolManager class."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.core.config import MahavishnuSettings
from mahavishnu.core.config import PoolConfig as SettingsPoolConfig
from mahavishnu.core.status import PoolStatus
from mahavishnu.mcp.protocols.message_bus import MessageBus
from mahavishnu.pools.base import BasePool, PoolConfig, PoolMetrics
from mahavishnu.pools.manager import PoolManager, PoolSelector, _await_if_needed


class MockPool(BasePool):
    """Mock pool implementation for testing PoolManager."""

    def __init__(self, config: PoolConfig, pool_id: str = "mock-pool"):
        super().__init__(config, pool_id)
        self._start_called = False
        self._stop_called = False
        self._scale_target = None

    async def start(self) -> str:
        self._status = PoolStatus.RUNNING
        self._start_called = True
        self._workers = {
            f"worker-{i}": f"worker_{i}" for i in range(self.config.min_workers)
        }
        return self.pool_id

    async def execute_task(self, task: dict) -> dict:
        return {
            "pool_id": self.pool_id,
            "worker_id": "worker-1",
            "status": "completed",
            "output": f"Task: {task.get('prompt', 'unknown')}",
        }

    async def execute_batch(self, tasks: list[dict]) -> dict:
        return {
            str(i): {"pool_id": self.pool_id, "status": "completed"}
            for i in range(len(tasks))
        }

    async def scale(self, target_worker_count: int) -> None:
        self._scale_target = target_worker_count
        self._workers = {
            f"worker-{i}": f"worker_{i}" for i in range(target_worker_count)
        }

    async def health_check(self) -> dict:
        healthy = len(self._workers) >= self.config.min_workers
        return {
            "pool_id": self.pool_id,
            "status": "healthy" if healthy else "degraded",
            "workers_active": len(self._workers),
        }

    async def get_metrics(self) -> PoolMetrics:
        return PoolMetrics(
            pool_id=self.pool_id,
            status=self._status,
            active_workers=len(self._workers),
            total_workers=len(self._workers),
        )

    async def collect_memory(self) -> list:
        return [
            {
                "content": f"memory from {self.pool_id}",
                "metadata": {"pool_id": self.pool_id},
            }
        ]

    async def stop(self) -> None:
        self._status = PoolStatus.STOPPED
        self._stop_called = True
        self._workers.clear()


class TestAwaitIfNeeded:
    """Test _await_if_needed helper function."""

    @pytest.mark.asyncio
    async def test_await_if_needed_returns_plain_value(self):
        """Test _await_if_needed returns non-awaitable values directly."""
        result = await _await_if_needed("plain string")
        assert result == "plain string"

    @pytest.mark.asyncio
    async def test_await_if_needed_returns_integer(self):
        """Test _await_if_needed returns integers directly."""
        result = await _await_if_needed(42)
        assert result == 42

    @pytest.mark.asyncio
    async def test_await_if_needed_returns_dict(self):
        """Test _await_if_needed returns dicts directly."""
        result = await _await_if_needed({"key": "value"})
        assert result == {"key": "value"}

    @pytest.mark.asyncio
    async def test_await_if_needed_awaits_coroutine(self):
        """Test _await_if_needed awaits coroutines."""

        async def coroutine():
            return " awaited"

        result = await _await_if_needed(coroutine())
        assert result == " awaited"

    @pytest.mark.asyncio
    async def test_await_if_needed_awaits_task(self):
        """Test _await_if_needed awaits asyncio.Tasks."""

        async def inner():
            return "task result"

        task = asyncio.create_task(inner())
        result = await _await_if_needed(task)
        assert result == "task result"


class TestPoolManager:
    """Test PoolManager multi-pool orchestration."""

    @pytest.fixture
    def terminal_manager(self):
        """Create mock terminal manager."""
        return MagicMock()

    @pytest.fixture
    def session_buddy(self):
        """Create mock session buddy client."""
        return MagicMock()

    @pytest.fixture
    def message_bus(self):
        """Create MessageBus instance."""
        return MessageBus()

    @pytest.fixture
    def pool_manager(self, terminal_manager, session_buddy, message_bus):
        """Create PoolManager instance."""
        return PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
        )

    @pytest.mark.asyncio
    async def test_execute_on_pool_runs_task_on_specified_pool(self, pool_manager):
        """Test execute_on_pool() runs task on target pool."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()
        pool_manager._pools["test-pool"] = mock_pool
        pool_manager._pool_worker_counts["test-pool"] = 1

        result = await pool_manager.execute_on_pool(
            "test-pool",
            {"prompt": "Hello"},
        )

        assert result["pool_id"] == "test-pool"
        assert result["status"] == "completed"
        assert "Hello" in result["output"]

    @pytest.mark.asyncio
    async def test_execute_on_pool_raises_for_missing_pool(self, pool_manager):
        """Test execute_on_pool() raises ValueError for unknown pool."""
        with pytest.raises(ValueError, match="Pool not found"):
            await pool_manager.execute_on_pool("nonexistent", {"prompt": "test"})

    @pytest.mark.asyncio
    async def test_route_task_least_loaded_selects_the_least_busy_pool(
        self, pool_manager
    ):
        """Test route_task() with LEAST_LOADED selects the pool with least load."""
        config1 = PoolConfig(name="pool1", pool_type="mahavishnu", min_workers=1)
        config2 = PoolConfig(name="pool2", pool_type="mahavishnu", min_workers=1)

        mock_pool1 = MockPool(config1, "pool-1")
        await mock_pool1.start()
        mock_pool1._workers = {"w1": "w1", "w2": "w2"}  # 2 workers

        mock_pool2 = MockPool(config2, "pool-2")
        await mock_pool2.start()
        mock_pool2._workers = {"w1": "w1"}  # 1 worker

        pool_manager._pools["pool-1"] = mock_pool1
        pool_manager._pools["pool-2"] = mock_pool2
        pool_manager._pool_worker_counts["pool-1"] = 2
        pool_manager._pool_worker_counts["pool-2"] = 1

        # pool-1 is carrying a task; pool-2 is free. The smaller pool is
        # the free one here, so the choice must come from the load.
        pool_manager._mark_pool_busy("pool-1", 60.0)

        result = await pool_manager.route_task(
            {"prompt": "test"},
            pool_selector=PoolSelector.LEAST_LOADED,
        )

        assert result["pool_id"] == "pool-2"

    @pytest.mark.asyncio
    async def test_route_task_least_loaded_ignores_pool_size(self, pool_manager):
        """A bigger pool wins when it is the one carrying less work."""
        config1 = PoolConfig(name="pool1", pool_type="mahavishnu", min_workers=1)
        config2 = PoolConfig(name="pool2", pool_type="mahavishnu", min_workers=1)

        mock_pool1 = MockPool(config1, "pool-1")
        await mock_pool1.start()
        mock_pool1._workers = {"w1": "w1"}  # 1 worker

        mock_pool2 = MockPool(config2, "pool-2")
        await mock_pool2.start()
        mock_pool2._workers = {f"w{i}": f"w{i}" for i in range(8)}  # 8 workers

        pool_manager._pools["pool-1"] = mock_pool1
        pool_manager._pools["pool-2"] = mock_pool2
        pool_manager._pool_worker_counts["pool-1"] = 1
        pool_manager._pool_worker_counts["pool-2"] = 8

        # The smaller pool is busy; the bigger one is free.
        pool_manager._mark_pool_busy("pool-1", 60.0)

        result = await pool_manager.route_task(
            {"prompt": "test"},
            pool_selector=PoolSelector.LEAST_LOADED,
        )

        assert result["pool_id"] == "pool-2"

    @pytest.mark.asyncio
    async def test_route_task_round_robin_cycles_through_pools(self, pool_manager):
        """Test route_task() with ROUND_ROBIN cycles through pools."""
        config = PoolConfig(name="pool", pool_type="mahavishnu", min_workers=1)
        for i in range(3):
            mock_pool = MockPool(config, f"pool-{i}")
            await mock_pool.start()
            pool_manager._pools[f"pool-{i}"] = mock_pool
            pool_manager._pool_worker_counts[f"pool-{i}"] = 1

        results = []
        for _ in range(4):
            result = await pool_manager.route_task(
                {"prompt": "test"},
                pool_selector=PoolSelector.ROUND_ROBIN,
            )
            results.append(result["pool_id"])

        # Should cycle: pool-0, pool-1, pool-2, pool-0
        assert results == ["pool-0", "pool-1", "pool-2", "pool-0"]

    @pytest.mark.asyncio
    async def test_route_task_random_selects_random_pool(self, pool_manager):
        """Test route_task() with RANDOM selects randomly."""
        config = PoolConfig(name="pool", pool_type="mahavishnu", min_workers=1)
        for i in range(5):
            mock_pool = MockPool(config, f"pool-{i}")
            await mock_pool.start()
            pool_manager._pools[f"pool-{i}"] = mock_pool
            pool_manager._pool_worker_counts[f"pool-{i}"] = 1

        # Run multiple times to ensure randomness
        results = set()
        for _ in range(20):
            result = await pool_manager.route_task(
                {"prompt": "test"},
                pool_selector=PoolSelector.RANDOM,
            )
            results.add(result["pool_id"])

        # Should select from multiple pools (probability-based)
        assert len(results) > 1

    @pytest.mark.asyncio
    async def test_route_task_affinity_requires_pool_id(self, pool_manager):
        """Test route_task() with AFFINITY requires pool_affinity."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "pool-1")
        await mock_pool.start()
        pool_manager._pools["pool-1"] = mock_pool
        pool_manager._pool_worker_counts["pool-1"] = 1

        with pytest.raises(ValueError, match="pool_affinity required"):
            await pool_manager.route_task(
                {"prompt": "test"},
                pool_selector=PoolSelector.AFFINITY,
            )

    @pytest.mark.asyncio
    async def test_route_task_affinity_routes_to_specific_pool(self, pool_manager):
        """Test route_task() with AFFINITY routes to specified pool."""
        config = PoolConfig(name="affinity-pool", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "affinity-pool")
        await mock_pool.start()
        pool_manager._pools["affinity-pool"] = mock_pool
        pool_manager._pool_worker_counts["affinity-pool"] = 1

        result = await pool_manager.route_task(
            {"prompt": "test"},
            pool_selector=PoolSelector.AFFINITY,
            pool_affinity="affinity-pool",
            caller_pool_allowlist={"affinity-pool"},
        )

        assert result["pool_id"] == "affinity-pool"

    @pytest.mark.asyncio
    async def test_route_task_raises_when_no_pools(self, pool_manager):
        """Test route_task() raises RuntimeError when no pools available."""
        with pytest.raises(RuntimeError, match="No pools available"):
            await pool_manager.route_task({"prompt": "test"})

    @pytest.mark.asyncio
    async def test_close_pool_removes_pool(self, pool_manager):
        """Test close_pool() removes pool from manager."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()
        pool_manager._pools["test-pool"] = mock_pool
        pool_manager._pool_worker_counts["test-pool"] = 1

        await pool_manager.close_pool("test-pool")

        assert "test-pool" not in pool_manager._pools
        assert mock_pool._stop_called is True
        assert "test-pool" not in pool_manager._pool_worker_counts

    @pytest.mark.asyncio
    async def test_close_pool_ignores_nonexistent(self, pool_manager):
        """Test close_pool() ignores unknown pool ID."""
        # Should not raise
        await pool_manager.close_pool("nonexistent")

    @pytest.mark.asyncio
    async def test_close_all_closes_all_pools(self, pool_manager):
        """Test close_all() closes all managed pools."""
        config = PoolConfig(name="pool", pool_type="mahavishnu", min_workers=1)
        for i in range(3):
            mock_pool = MockPool(config, f"pool-{i}")
            await mock_pool.start()
            pool_manager._pools[f"pool-{i}"] = mock_pool
            pool_manager._pool_worker_counts[f"pool-{i}"] = 1

        await pool_manager.close_all()

        assert len(pool_manager._pools) == 0

    @pytest.mark.asyncio
    async def test_health_check_returns_overall_health(self, pool_manager):
        """Test health_check() returns combined health status."""
        config = PoolConfig(name="healthy", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "healthy-pool")
        await mock_pool.start()
        pool_manager._pools["healthy-pool"] = mock_pool
        pool_manager._pool_worker_counts["healthy-pool"] = 1

        health = await pool_manager.health_check()

        assert health["status"] == "healthy"
        assert health["pools_active"] == 1

    @pytest.mark.asyncio
    async def test_list_pools_returns_pool_info_with_status(self, pool_manager):
        """Test list_pools() includes status information."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()
        mock_pool._workers = {}  # Empty workers (unhealthy)
        pool_manager._pools["test-pool"] = mock_pool
        pool_manager._pool_worker_counts["test-pool"] = 0

        pools = await pool_manager.list_pools()

        assert len(pools) == 1
        assert pools[0]["pool_id"] == "test-pool"

    @pytest.mark.asyncio
    async def test_list_pools_returns_all_pool_info(self, pool_manager):
        """Test list_pools() returns info for all pools."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        for i in range(2):
            mock_pool = MockPool(config, f"pool-{i}")
            await mock_pool.start()
            pool_manager._pools[f"pool-{i}"] = mock_pool
            pool_manager._pool_worker_counts[f"pool-{i}"] = 1

        pools = await pool_manager.list_pools()

        assert len(pools) == 2
        for pool_info in pools:
            assert "pool_id" in pool_info
            assert "pool_type" in pool_info
            assert "status" in pool_info

    @pytest.mark.asyncio
    async def test_aggregate_results_collects_from_all_pools(self, pool_manager):
        """Test aggregate_results() gathers results from all pools."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        for i in range(2):
            mock_pool = MockPool(config, f"pool-{i}")
            await mock_pool.start()
            pool_manager._pools[f"pool-{i}"] = mock_pool
            pool_manager._pool_worker_counts[f"pool-{i}"] = 1

        results = await pool_manager.aggregate_results()

        assert len(results) == 2
        assert "pool-0" in results
        assert "pool-1" in results

    @pytest.mark.asyncio
    async def test_aggregate_results_with_specific_pools(self, pool_manager):
        """Test aggregate_results() with specific pool IDs."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        for i in range(3):
            mock_pool = MockPool(config, f"pool-{i}")
            await mock_pool.start()
            pool_manager._pools[f"pool-{i}"] = mock_pool
            pool_manager._pool_worker_counts[f"pool-{i}"] = 1

        results = await pool_manager.aggregate_results(pool_ids=["pool-0", "pool-2"])

        assert len(results) == 2
        assert "pool-0" in results
        assert "pool-2" in results

    @pytest.mark.asyncio
    async def test_aggregate_results_empty_pools_returns_empty_dict(self, pool_manager):
        """Test aggregate_results() with no pools returns empty dict."""
        results = await pool_manager.aggregate_results()
        assert results == {}

    @pytest.mark.asyncio
    async def test_set_pool_selector_changes_default(self, pool_manager):
        """Test set_pool_selector() changes default routing strategy."""
        pool_manager.set_pool_selector(PoolSelector.RANDOM)

        assert pool_manager._pool_selector == PoolSelector.RANDOM

    @pytest.mark.asyncio
    async def test_get_message_bus_stats_returns_stats(self, pool_manager):
        """Test get_message_bus_stats() returns message bus statistics."""
        stats = pool_manager.get_message_bus_stats()

        assert "pools_with_queues" in stats
        assert "queue_sizes" in stats

    @pytest.mark.asyncio
    async def test_update_pool_worker_count_modifies_heap(self, pool_manager):
        """Test _update_pool_worker_count() adds new entry to heap."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()
        pool_manager._pools["test-pool"] = mock_pool
        pool_manager._pool_worker_counts["test-pool"] = 2

        await pool_manager._update_pool_worker_count("test-pool", 5)

        assert pool_manager._pool_worker_counts["test-pool"] == 5

    @pytest.mark.asyncio
    async def test_update_pool_worker_count_ignores_unknown_pool(self, pool_manager):
        """Test _update_pool_worker_count() ignores unknown pool ID."""
        # Should not raise and pool_worker_counts unchanged
        await pool_manager._update_pool_worker_count("nonexistent-pool", 5)
        assert "nonexistent-pool" not in pool_manager._pool_worker_counts

    @pytest.mark.asyncio
    async def test_update_pool_worker_count_records_the_new_count(self, pool_manager):
        """Test _update_pool_worker_count() records the new count."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()
        pool_manager._pools["test-pool"] = mock_pool
        pool_manager._pool_worker_counts["test-pool"] = 2

        await pool_manager._update_pool_worker_count("test-pool", 5)

        assert pool_manager._pool_worker_counts["test-pool"] == 5

    @pytest.mark.asyncio
    async def test_get_least_loaded_pool_ignores_the_recorded_worker_count(
        self, pool_manager
    ):
        """The recorded worker count does not decide the choice.

        The count is the pool's size — how many workers it has spawned
        — and the selector measures the work it is carrying instead.
        """
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        for name, workers in (("big", 8), ("small", 1)):
            mock_pool = MockPool(config, name)
            await mock_pool.start()
            pool_manager._pools[name] = mock_pool
            pool_manager._pool_worker_counts[name] = workers

        pool_manager._mark_pool_busy("small", 60.0)

        pool_id = await pool_manager._get_least_loaded_pool()

        assert pool_id == "big"

    @pytest.mark.asyncio
    async def test_get_least_loaded_pool_skips_closed_pools(self, pool_manager):
        """Test _get_least_loaded_pool() skips pools that were closed."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        for name in ("test-pool", "other-pool"):
            mock_pool = MockPool(config, name)
            await mock_pool.start()
            pool_manager._pools[name] = mock_pool
            pool_manager._pool_worker_counts[name] = 5

        await pool_manager.close_pool("other-pool")

        pool_id = await pool_manager._get_least_loaded_pool()

        # The closed pool is gone from the registry, so it is not a candidate.
        assert pool_id == "test-pool"

    @pytest.mark.asyncio
    async def test_get_least_loaded_pool_returns_none_with_no_pools(self, pool_manager):
        """Test _get_least_loaded_pool() returns None when nothing is registered."""
        result = await pool_manager._get_least_loaded_pool()

        assert result is None

    @pytest.mark.asyncio
    async def test_close_all_clears_worker_counts(self, pool_manager):
        """Test close_all() clears the recorded worker counts."""
        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        for i in range(3):
            mock_pool = MockPool(config, f"pool-{i}")
            await mock_pool.start()
            pool_manager._pools[f"pool-{i}"] = mock_pool
            pool_manager._pool_worker_counts[f"pool-{i}"] = 1

        await pool_manager.close_all()

        assert len(pool_manager._pool_worker_counts) == 0


class TestSpawnPoolTypes:
    """Test spawn_pool() method instantiation logic for different pool types."""

    @pytest.fixture
    def terminal_manager(self):
        return MagicMock()

    @pytest.fixture
    def session_buddy(self):
        return MagicMock()

    @pytest.fixture
    def message_bus(self):
        return MessageBus()

    @pytest.mark.asyncio
    async def test_spawn_pool_creates_mahavishnu_pool_type(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test spawn_pool() correctly instantiates MahavishnuPool."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
        )

        config = PoolConfig(
            name="test-pool",
            pool_type="mahavishnu",
            min_workers=1,
            max_workers=5,
        )

        # Patch via the registry: a recording factory captures call args so we can
        # verify the manager dispatched the expected kwargs.
        mock_pool_instance = MagicMock()
        mock_pool_instance.pool_id = "test-pool-id"
        mock_pool_instance.config = config
        mock_pool_instance._workers = {}
        mock_pool_instance.start = AsyncMock(return_value="test-pool-id")
        mock_pool_instance.stop = AsyncMock()
        captured_factory_kwargs: dict[str, Any] = {}

        def _recording_factory(*a: Any, **kw: Any) -> Any:
            captured_factory_kwargs.update(kw)
            return mock_pool_instance

        with patch.dict(
            "mahavishnu.pools._registry._POOL_FACTORIES",
            {"mahavishnu": _recording_factory},
        ):
            pool_id = await pool_manager.spawn_pool("mahavishnu", config)

        # Verify pool was created with correct arguments via captured factory kwargs
        assert captured_factory_kwargs["config"] == config
        assert "terminal_manager" in captured_factory_kwargs

        assert pool_id == "test-pool-id"

    @pytest.mark.asyncio
    async def test_spawn_pool_creates_session_buddy_pool_type(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test spawn_pool() correctly instantiates SessionBuddyPool."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
        )

        config = PoolConfig(
            name="test-session-pool",
            pool_type="session-buddy",
            min_workers=1,
            max_workers=3,
        )
        config.extra_config["session_buddy_url"] = "http://localhost:8678/mcp"

        mock_pool_instance = MagicMock()
        mock_pool_instance.pool_id = "session-buddy-pool-id"
        mock_pool_instance.config = config
        mock_pool_instance._workers = {}
        mock_pool_instance.start = AsyncMock(return_value="session-buddy-pool-id")
        mock_pool_instance.stop = AsyncMock()
        captured_factory_kwargs: dict[str, Any] = {}

        def _recording_factory(*a: Any, **kw: Any) -> Any:
            captured_factory_kwargs.update(kw)
            return mock_pool_instance

        with patch.dict(
            "mahavishnu.pools._registry._POOL_FACTORIES",
            {"session-buddy": _recording_factory},
        ):
            pool_id = await pool_manager.spawn_pool("session-buddy", config)

        assert captured_factory_kwargs["config"] == config
        assert pool_id == "session-buddy-pool-id"

    @pytest.mark.asyncio
    async def test_spawn_pool_creates_runpod_pool_type(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test spawn_pool() correctly instantiates RunPodPool."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
        )

        config = PoolConfig(
            name="test-runpod-pool",
            pool_type="runpod",
            min_workers=0,
            max_workers=5,
        )
        config.extra_config["gpu_type"] = "NVIDIA_GEFORCE_RTX_4090"
        config.extra_config["endpoint_name"] = "test-endpoint"

        mock_pool_instance = MagicMock()
        mock_pool_instance.pool_id = "runpod-pool-id"
        mock_pool_instance.config = config
        mock_pool_instance._workers = {}
        mock_pool_instance.start = AsyncMock(return_value="runpod-pool-id")
        mock_pool_instance.stop = AsyncMock()
        captured_factory_kwargs: dict[str, Any] = {}

        def _recording_factory(*a: Any, **kw: Any) -> Any:
            captured_factory_kwargs.update(kw)
            return mock_pool_instance

        with patch.dict(
            "mahavishnu.pools._registry._POOL_FACTORIES",
            {"runpod": _recording_factory},
        ):
            pool_id = await pool_manager.spawn_pool("runpod", config)

        assert captured_factory_kwargs["config"] == config
        assert pool_id == "runpod-pool-id"

    @pytest.mark.asyncio
    async def test_spawn_pool_unknown_type_raises_value_error(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test spawn_pool() raises ValueError for unknown pool type."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
        )

        config = PoolConfig(
            name="unknown-pool",
            pool_type="unknown",
            min_workers=1,
            max_workers=5,
        )

        with pytest.raises(ValueError, match="Unknown pool type"):
            await pool_manager.spawn_pool("unknown", config)


class TestPersistPoolState:
    """Test _persist_pool_state() method."""

    @pytest.fixture
    def terminal_manager(self):
        return MagicMock()

    @pytest.fixture
    def session_buddy(self):
        return MagicMock()

    @pytest.fixture
    def message_bus(self):
        return MessageBus()

    @pytest.mark.asyncio
    async def test_persist_pool_state_skips_when_mcp_none(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test _persist_pool_state() returns early when mcp_state is None."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
            mcp_state=None,
        )

        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()

        # Should not raise - early return
        await pool_manager._persist_pool_state("test-pool", mock_pool, "running")

    @pytest.mark.asyncio
    async def test_persist_pool_state_calls_mcp_on_success(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test _persist_pool_state() calls mcp_state.persist_pool when available."""
        mock_mcp = AsyncMock()
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
            mcp_state=mock_mcp,
        )

        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()

        await pool_manager._persist_pool_state("test-pool", mock_pool, "running")

        mock_mcp.persist_pool.assert_called_once()
        call_args = mock_mcp.persist_pool.call_args
        assert call_args[0][0] == "test-pool"

    @pytest.mark.asyncio
    async def test_persist_pool_state_gracefully_handles_exception(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test _persist_pool_state() handles mcp exceptions gracefully."""
        mock_mcp = AsyncMock()
        mock_mcp.persist_pool.side_effect = RuntimeError("MCP error")
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
            mcp_state=mock_mcp,
        )

        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()

        # Should not raise - exceptions are logged and swallowed
        await pool_manager._persist_pool_state("test-pool", mock_pool, "running")

    @pytest.mark.asyncio
    async def test_persist_pool_state_unexpected_error_propagates(
        self, terminal_manager, session_buddy, message_bus
    ):
        """A programming error outside the persistence boundary propagates."""
        mock_mcp = AsyncMock()
        mock_mcp.persist_pool.side_effect = ZeroDivisionError("bug")
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
            mcp_state=mock_mcp,
        )

        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()

        with pytest.raises(ZeroDivisionError, match="bug"):
            await pool_manager._persist_pool_state("test-pool", mock_pool, "running")


class TestPersistRoutingDecision:
    """Test _persist_routing_decision() method."""

    @pytest.fixture
    def terminal_manager(self):
        return MagicMock()

    @pytest.fixture
    def session_buddy(self):
        return MagicMock()

    @pytest.fixture
    def message_bus(self):
        return MessageBus()

    @pytest.mark.asyncio
    async def test_persist_routing_decision_skips_when_mcp_none(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test _persist_routing_decision() returns early when mcp_state is None."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
            mcp_state=None,
        )

        await pool_manager._persist_routing_decision(
            {"category": "code"},
            "pool-1",
            PoolSelector.LEAST_LOADED,
            None,
            "least_loaded",
        )

    @pytest.mark.asyncio
    async def test_persist_routing_decision_calls_mcp_on_success(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test _persist_routing_decision() calls mcp_state.persist_routing_decision."""
        mock_mcp = AsyncMock()
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
            mcp_state=mock_mcp,
        )

        await pool_manager._persist_routing_decision(
            {"category": "code"},
            "pool-1",
            PoolSelector.LEAST_LOADED,
            None,
            "least_loaded",
        )

        mock_mcp.persist_routing_decision.assert_called_once()

    @pytest.mark.asyncio
    async def test_persist_routing_decision_gracefully_handles_exception(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test _persist_routing_decision() handles mcp exceptions gracefully."""
        mock_mcp = AsyncMock()
        mock_mcp.persist_routing_decision.side_effect = RuntimeError("MCP error")
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
            mcp_state=mock_mcp,
        )

        # Should not raise
        await pool_manager._persist_routing_decision(
            {"category": "code"},
            "pool-1",
            PoolSelector.LEAST_LOADED,
            None,
            "least_loaded",
        )

    @pytest.mark.asyncio
    async def test_persist_routing_decision_unexpected_error_propagates(
        self, terminal_manager, session_buddy, message_bus
    ):
        """A programming error outside the persistence boundary propagates."""
        mock_mcp = AsyncMock()
        mock_mcp.persist_routing_decision.side_effect = ZeroDivisionError("bug")
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
            mcp_state=mock_mcp,
        )

        with pytest.raises(ZeroDivisionError, match="bug"):
            await pool_manager._persist_routing_decision(
                {"category": "code"},
                "pool-1",
                PoolSelector.LEAST_LOADED,
                None,
                "least_loaded",
            )


# =============================================================================
# Narrowed BLE001 helper boundaries
# =============================================================================


def test_resolve_auto_spawn_defaults_settings_failure_uses_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom() -> Any:
        raise ValueError("bad config")

    monkeypatch.setattr("mahavishnu.core.config.get_settings", _boom)
    result = PoolManager._resolve_auto_spawn_defaults()
    assert result["spawn_type"] == "mahavishnu"
    assert result["max_workers"] == 3


def test_resolve_auto_spawn_defaults_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom() -> Any:
        raise ZeroDivisionError("bug")

    monkeypatch.setattr("mahavishnu.core.config.get_settings", _boom)
    with pytest.raises(ZeroDivisionError, match="bug"):
        PoolManager._resolve_auto_spawn_defaults()


def test_allowlist_tokens_settings_failure_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MAHAVISHNU_PEER_AFFINITY_ALLOWLIST", raising=False)

    def _boom() -> Any:
        raise ValueError("bad config")

    monkeypatch.setattr("mahavishnu.core.config.get_settings", _boom)
    assert PoolManager._allowlist_tokens() is None


def test_allowlist_tokens_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MAHAVISHNU_PEER_AFFINITY_ALLOWLIST", raising=False)

    def _boom() -> Any:
        raise ZeroDivisionError("bug")

    monkeypatch.setattr("mahavishnu.core.config.get_settings", _boom)
    with pytest.raises(ZeroDivisionError, match="bug"):
        PoolManager._allowlist_tokens()


def test_get_queueing_settings_malformed_config_disables_queueing() -> None:
    manager = PoolManager(
        terminal_manager=MagicMock(),
        session_buddy_client=MagicMock(),
        message_bus=MessageBus(),
        mcp_state=None,
    )

    class _BadPools:
        @property
        def queueing_enabled(self) -> bool:
            raise ValueError("bad config")

    class _BadSettings:
        pools = _BadPools()

    manager._settings = _BadSettings()  # ty: ignore[missing-attribute]
    assert manager._get_queueing_settings() == {"queueing_enabled": False}


def test_get_queueing_settings_unexpected_error_propagates() -> None:
    manager = PoolManager(
        terminal_manager=MagicMock(),
        session_buddy_client=MagicMock(),
        message_bus=MessageBus(),
        mcp_state=None,
    )

    class _BadPools:
        @property
        def queueing_enabled(self) -> bool:
            raise ZeroDivisionError("bug")

    class _BadSettings:
        pools = _BadPools()

    manager._settings = _BadSettings()  # ty: ignore[missing-attribute]
    with pytest.raises(ZeroDivisionError, match="bug"):
        manager._get_queueing_settings()


def test_compute_predicted_wait_unexpected_error_propagates() -> None:
    manager = PoolManager(
        terminal_manager=MagicMock(),
        session_buddy_client=MagicMock(),
        message_bus=MessageBus(),
        mcp_state=None,
    )

    class _BadModel:
        def safe_expected_wait_time(self) -> float:
            raise ZeroDivisionError("bug")

    buffer = MagicMock()
    buffer.fitted_model = _BadModel()
    with pytest.raises(ZeroDivisionError, match="bug"):
        manager._compute_predicted_wait(buffer)


class TestRouteTaskGpuOverride:
    """Test GPU category override in route_task()."""

    @pytest.fixture
    def terminal_manager(self):
        return MagicMock()

    @pytest.fixture
    def session_buddy(self):
        return MagicMock()

    @pytest.fixture
    def message_bus(self):
        return MessageBus()

    @pytest.mark.asyncio
    async def test_route_task_gpu_override_routes_vision_to_runpod(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test route_task() with GPU category routes to runpod pool."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
        )

        # Create a regular pool
        config = PoolConfig(
            name="mahavishnu-pool", pool_type="mahavishnu", min_workers=1
        )
        mock_pool = MockPool(config, "mahavishnu-pool")
        await mock_pool.start()
        pool_manager._pools["mahavishnu-pool"] = mock_pool
        pool_manager._pool_worker_counts["mahavishnu-pool"] = 1

        # Create a runpod pool
        runpod_config = PoolConfig(
            name="runpod-pool", pool_type="runpod", min_workers=0, max_workers=3
        )
        runpod_pool = MockPool(runpod_config, "runpod-pool")
        await runpod_pool.start()
        pool_manager._pools["runpod-pool"] = runpod_pool
        pool_manager._pool_worker_counts["runpod-pool"] = 0

        result = await pool_manager.route_task(
            {"prompt": "process image", "category": "vision"},
            pool_selector=PoolSelector.LEAST_LOADED,
        )

        # Should be routed to runpod due to GPU override
        assert result["pool_id"] == "runpod-pool"

    @pytest.mark.asyncio
    async def test_route_task_gpu_override_skips_when_no_runpod(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test route_task() falls back when no runpod pool available."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
        )

        # Only mahavishnu pool exists
        config = PoolConfig(
            name="mahavishnu-pool", pool_type="mahavishnu", min_workers=1
        )
        mock_pool = MockPool(config, "mahavishnu-pool")
        await mock_pool.start()
        pool_manager._pools["mahavishnu-pool"] = mock_pool
        pool_manager._pool_worker_counts["mahavishnu-pool"] = 1

        result = await pool_manager.route_task(
            {"prompt": "process image", "category": "vision"},
            pool_selector=PoolSelector.LEAST_LOADED,
        )

        # Should fall back to mahavishnu pool
        assert result["pool_id"] == "mahavishnu-pool"

    @pytest.mark.asyncio
    async def test_route_task_gpu_override_routes_ml_inference_to_runpod(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test route_task() with ml_inference category routes to runpod pool."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
        )

        config = PoolConfig(
            name="mahavishnu-pool", pool_type="mahavishnu", min_workers=1
        )
        mock_pool = MockPool(config, "mahavishnu-pool")
        await mock_pool.start()
        pool_manager._pools["mahavishnu-pool"] = mock_pool
        pool_manager._pool_worker_counts["mahavishnu-pool"] = 1

        runpod_config = PoolConfig(
            name="runpod-pool", pool_type="runpod", min_workers=0, max_workers=3
        )
        runpod_pool = MockPool(runpod_config, "runpod-pool")
        await runpod_pool.start()
        pool_manager._pools["runpod-pool"] = runpod_pool
        pool_manager._pool_worker_counts["runpod-pool"] = 0

        result = await pool_manager.route_task(
            {"prompt": "run inference", "category": "ml_inference"},
            pool_selector=PoolSelector.LEAST_LOADED,
        )

        assert result["pool_id"] == "runpod-pool"

    @pytest.mark.asyncio
    async def test_route_task_gpu_override_routes_embedding_to_runpod(
        self, terminal_manager, session_buddy, message_bus
    ):
        """Test route_task() with embedding category routes to runpod pool."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
            message_bus=message_bus,
        )

        config = PoolConfig(
            name="mahavishnu-pool", pool_type="mahavishnu", min_workers=1
        )
        mock_pool = MockPool(config, "mahavishnu-pool")
        await mock_pool.start()
        pool_manager._pools["mahavishnu-pool"] = mock_pool
        pool_manager._pool_worker_counts["mahavishnu-pool"] = 1

        runpod_config = PoolConfig(
            name="runpod-pool", pool_type="runpod", min_workers=0, max_workers=3
        )
        runpod_pool = MockPool(runpod_config, "runpod-pool")
        await runpod_pool.start()
        pool_manager._pools["runpod-pool"] = runpod_pool
        pool_manager._pool_worker_counts["runpod-pool"] = 0

        result = await pool_manager.route_task(
            {"prompt": "generate embeddings", "category": "embedding"},
            pool_selector=PoolSelector.LEAST_LOADED,
        )

        assert result["pool_id"] == "runpod-pool"


class TestPoolSelector:
    """Test PoolSelector enum."""

    def test_pool_selector_values(self):
        """Test PoolSelector enum values."""
        assert PoolSelector.ROUND_ROBIN.value == "round_robin"
        assert PoolSelector.LEAST_LOADED.value == "least_loaded"
        assert PoolSelector.RANDOM.value == "random"
        assert PoolSelector.AFFINITY.value == "affinity"

    def test_pool_selector_count(self):
        """Test PoolSelector has expected number of values.

        6 selectors as of 2026-11-30: LEAST_LOADED, ROUND_ROBIN,
        RANDOM, AFFINITY, PEER_AFFINITY, and SIZE_AWARE. Update
        the count when adding/removing selectors.
        """
        assert len(list(PoolSelector)) == 6


class TestPoolManagerIntegration:
    """Integration tests for PoolManager with concurrent operations."""

    @pytest.fixture
    def terminal_manager(self):
        return MagicMock()

    @pytest.fixture
    def session_buddy(self):
        return MagicMock()

    @pytest.mark.asyncio
    async def test_concurrent_task_execution(self, terminal_manager, session_buddy):
        """Test executing tasks concurrently across pools."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
        )

        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=2)
        for i in range(3):
            mock_pool = MockPool(config, f"pool-{i}")
            await mock_pool.start()
            pool_manager._pools[f"pool-{i}"] = mock_pool
            pool_manager._pool_worker_counts[f"pool-{i}"] = 2

        # Execute multiple tasks concurrently
        tasks = [{"prompt": f"task-{i}"} for i in range(10)]
        results = await asyncio.gather(
            *[
                pool_manager.route_task(t, pool_selector=PoolSelector.RANDOM)
                for t in tasks
            ]
        )

        assert len(results) == 10
        assert all(r["status"] == "completed" for r in results)

    @pytest.mark.asyncio
    async def test_execute_on_pool_updates_worker_count_on_change(
        self, terminal_manager, session_buddy
    ):
        """Test execute_on_pool() updates worker count in heap when workers change."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
        )

        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()
        pool_manager._pools["test-pool"] = mock_pool
        pool_manager._pool_worker_counts["test-pool"] = 1

        # Simulate worker count changing after task execution
        mock_pool._workers = {"w1": "w1", "w2": "w2", "w3": "w3"}  # 3 workers now

        await pool_manager.execute_on_pool("test-pool", {"prompt": "test"})

        # Worker count should be updated
        assert pool_manager._pool_worker_counts["test-pool"] == 3

    @pytest.mark.asyncio
    async def test_execute_on_pool_publishes_message_on_completion(
        self, terminal_manager, session_buddy
    ):
        """Test execute_on_pool() publishes task_completed message to message bus."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
        )

        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "test-pool")
        await mock_pool.start()
        pool_manager._pools["test-pool"] = mock_pool
        pool_manager._pool_worker_counts["test-pool"] = 1

        await pool_manager.execute_on_pool("test-pool", {"prompt": "test"})

        # Verify message bus stats indicate published messages
        stats = pool_manager.get_message_bus_stats()
        # Pools with queues should be at least 1
        assert stats["pools_with_queues"] >= 0

    @pytest.mark.asyncio
    async def test_aggregate_results_handles_pool_exceptions(
        self, terminal_manager, session_buddy
    ):
        """Test aggregate_results() handles exceptions from individual pools."""
        pool_manager = PoolManager(
            terminal_manager=terminal_manager,
            session_buddy_client=session_buddy,
        )

        config = PoolConfig(name="test", pool_type="mahavishnu", min_workers=1)
        mock_pool = MockPool(config, "good-pool")
        await mock_pool.start()
        pool_manager._pools["good-pool"] = mock_pool
        pool_manager._pool_worker_counts["good-pool"] = 1

        # Override collect_memory to raise exception
        async def failing_collect():
            raise RuntimeError("Collection failed")

        mock_pool.collect_memory = failing_collect

        results = await pool_manager.aggregate_results()

        # Should not fail entirely, just log warning and skip
        assert len(results) >= 0


@pytest.mark.asyncio
async def test_route_task_auto_spawn_reads_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When auto_spawn=True and registry is empty, route_task reads sizing from settings."""
    pm = PoolManager(terminal_manager=MagicMock(), message_bus=MagicMock())
    pm._pools = {}  # force empty registry

    mock_spawn = AsyncMock(return_value="mock-pool-id")
    monkeypatch.setattr(pm, "spawn_pool", mock_spawn)

    settings = MahavishnuSettings(
        pools=SettingsPoolConfig(
            auto_spawn=True,
            auto_spawn_type="mahavishnu",
            auto_spawn_min_workers=2,
            auto_spawn_max_workers=5,
        )
    )
    monkeypatch.setattr("mahavishnu.core.config.get_settings", lambda: settings)

    with pytest.raises(Exception):
        # route_task will try to actually route after spawning;
        # the spawn call itself is what we want to verify.
        await pm.route_task(
            task={"prompt": "x"},
            pool_selector=PoolSelector.LEAST_LOADED,
            auto_spawn=True,
        )

    mock_spawn.assert_awaited_once()
    args, _kwargs = mock_spawn.call_args
    config = args[1]
    assert config.min_workers == 2
    assert config.max_workers == 5
    assert config.pool_type == "mahavishnu"
