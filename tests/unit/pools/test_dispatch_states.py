"""Phase 7: pool-owned dispatch records and settled-is-final enforcement."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.core.status import ExecutionLifecycle, PoolStatus, WorkerStatus
from mahavishnu.pools.base import BasePool, PoolConfig, PoolMetrics
from mahavishnu.pools.dispatch_record import DispatchRecord
from mahavishnu.pools.mahavishnu_pool import MahavishnuPool
from mahavishnu.pools.manager import PoolManager
from mahavishnu.workers.base import WorkerResult

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def _pool_config(tmp_path: Path) -> PoolConfig:
    return PoolConfig(
        name="dispatch-test",
        pool_type="mahavishnu",
        worker_type="terminal-claude",
        min_workers=1,
        max_workers=1,
        writable_root=str(tmp_path),
    )


def _mock_worker_manager(result: WorkerResult | None = None) -> MagicMock:
    worker_result = result or WorkerResult(
        worker_id="worker-1",
        status=WorkerStatus.COMPLETED,
        output="done",
        exit_code=0,
        duration_seconds=0.25,
        metadata={
            "delivery_fidelity": "verified",
            "prompt_sha256": hashlib.sha256(b"do the thing").hexdigest(),
            "prompt_bytes": len(b"do the thing"),
            "launcher_prompt_bytes": len(b"do the thing"),
            "ready_latency_seconds": 0.05,
        },
    )
    mock = MagicMock()
    mock.submit_workers = AsyncMock(return_value=["worker-1"])
    mock.execute_batch = AsyncMock(return_value={"worker-1": worker_result})
    mock.execute_task = AsyncMock(return_value=worker_result)
    mock.close_worker = AsyncMock()
    mock.close_all = AsyncMock()
    mock.collect_results = AsyncMock(return_value={})
    mock.health_check = AsyncMock(return_value={"status": "healthy"})
    mock.set_worker_dispatch_observer = MagicMock(return_value=True)
    return mock


def _make_pool(tmp_path: Path, mock_wm: MagicMock) -> MahavishnuPool:
    with patch(
        "mahavishnu.pools.mahavishnu_pool.WorkerManager",
        return_value=mock_wm,
    ):
        return MahavishnuPool(
            config=_pool_config(tmp_path),
            terminal_manager=MagicMock(),
        )


class TestDispatchRecord:
    def test_dispatch_uses_execution_lifecycle_and_absorbs_terminals(self) -> None:
        record = DispatchRecord(dispatch_id="disp_1", pool_id="pool_1")
        assert isinstance(record.state, ExecutionLifecycle)
        assert record.mark_dispatched() is True
        assert record.state is ExecutionLifecycle.STARTING

        assert (
            record.mark_ready(
                prompt_bytes=5,
                ready_latency_seconds=0.12,
                prompt_sha256=hashlib.sha256(b"hello").hexdigest(),
                delivery_fidelity="verified",
            )
            is True
        )
        assert record.state is ExecutionLifecycle.RUNNING
        assert record.terminal_state is None
        assert record.settled_at is None
        assert record.ready_at is not None

        assert record.settle(
            ExecutionLifecycle.COMPLETED,
            exit_code=0,
            duration_seconds=0.5,
        )
        settled_at = record.settled_at
        summary = record.summary()
        assert summary["state"] == "completed"
        assert summary["terminal_state"] == "completed"
        assert summary["settled"] is True
        assert summary["settled_at"] == settled_at
        assert summary["exit_code"] == 0

        # Settled is final: a later settle/ready cannot change it.
        assert record.settle(ExecutionLifecycle.FAILED, error="late") is False
        assert record.mark_ready(prompt_bytes=5) is False
        assert record.state is ExecutionLifecycle.COMPLETED
        assert record.terminal_state is ExecutionLifecycle.COMPLETED
        assert record.settled_at == settled_at
        assert record.error is None

    def test_non_terminal_settle_is_rejected(self) -> None:
        record = DispatchRecord(dispatch_id="disp_1", pool_id="pool_1")
        record.mark_dispatched()
        with pytest.raises(ValueError, match="terminal"):
            record.settle(ExecutionLifecycle.RUNNING)


class TestPoolDispatchStates:
    async def test_one_shot_pool_records_and_surfaces_the_dispatch(
        self, tmp_path: Path
    ) -> None:
        mock_wm = _mock_worker_manager()
        pool = _make_pool(tmp_path, mock_wm)

        result = await pool.execute_task({"prompt": "do the thing"})

        dispatch_id = result["dispatch_id"]
        assert result["dispatch_state"] == "completed"
        states = pool.dispatch_states()
        assert dispatch_id in states
        record = states[dispatch_id]
        assert record["state"] == "completed"
        assert record["terminal_state"] == "completed"
        assert record["settled"] is True
        assert record["settled_at"] is not None
        assert record["worker_id"] == "worker-1"
        assert record["delivery_fidelity"] == "verified"
        assert record["prompt_sha256"] == hashlib.sha256(b"do the thing").hexdigest()
        assert pool.dispatch_record(dispatch_id) is not None

    async def test_ready_callback_moves_dispatch_to_running_before_result(
        self, tmp_path: Path
    ) -> None:
        mock_wm = _mock_worker_manager()
        pool = _make_pool(tmp_path, mock_wm)
        captured: dict[str, Any] = {}

        def capture_observer(worker_id: str, observer: Any) -> None:
            captured["observer"] = observer

        async def execute_batch(worker_ids, tasks):
            observer = captured["observer"]
            observer(
                "ready",
                {
                    "worker_id": worker_ids[0],
                    "prompt_bytes": len(b"do the thing"),
                    "ready_latency_seconds": 0.07,
                    "prompt_sha256": hashlib.sha256(b"do the thing").hexdigest(),
                    "delivery_fidelity": "verified",
                },
            )
            captured["after_ready"] = pool.dispatch_states()
            return {
                worker_ids[0]: WorkerResult(
                    worker_id=worker_ids[0],
                    status=WorkerStatus.COMPLETED,
                    output="done",
                    exit_code=0,
                    duration_seconds=0.2,
                    metadata={"delivery_fidelity": "verified"},
                )
            }

        mock_wm.set_worker_dispatch_observer = capture_observer
        mock_wm.execute_batch = AsyncMock(side_effect=execute_batch)

        result = await pool.execute_task({"prompt": "do the thing"})

        dispatch_id = result["dispatch_id"]
        while_running = captured["after_ready"][dispatch_id]
        assert while_running["state"] == "running"
        assert while_running["terminal_state"] is None
        assert while_running["settled_at"] is None
        assert while_running["ready_latency_seconds"] == pytest.approx(0.07)
        final = pool.dispatch_states()[dispatch_id]
        assert final["state"] == "completed"
        assert final["terminal_state"] == "completed"

    async def test_mismatched_delivery_is_recorded_on_the_dispatch(
        self, tmp_path: Path
    ) -> None:
        result = WorkerResult(
            worker_id="worker-1",
            status=WorkerStatus.COMPLETED,
            output="done",
            exit_code=0,
            duration_seconds=0.1,
            metadata={
                "delivery_fidelity": "mismatch",
                "prompt_sha256": hashlib.sha256(b"full prompt").hexdigest(),
                "prompt_bytes": 11,
                "launcher_prompt_bytes": 4,
            },
        )
        mock_wm = _mock_worker_manager(result)
        pool = _make_pool(tmp_path, mock_wm)

        run = await pool.execute_task({"prompt": "full prompt"})

        assert run["delivery_fidelity"] == "mismatch"
        record = pool.dispatch_states()[run["dispatch_id"]]
        assert record["delivery_fidelity"] == "mismatch"
        assert record["launcher_prompt_bytes"] == 4


class _MutableDispatchPool(BasePool):
    """Pool double whose dispatch snapshot can regress to test the aggregate guard."""

    def __init__(self, config: PoolConfig, snapshots: dict[str, dict[str, Any]]):
        super().__init__(config, pool_id="pool_1")
        self.snapshots = snapshots

    async def start(self) -> str:
        return self.pool_id

    async def execute_task(self, task: dict[str, Any]) -> dict[str, Any]:
        return {}

    async def execute_batch(
        self, tasks: list[dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        return {}

    async def scale(self, target_worker_count: int) -> None:
        return None

    async def health_check(self) -> dict[str, Any]:
        return {"status": "healthy"}

    async def get_metrics(self) -> PoolMetrics:
        return PoolMetrics(
            pool_id=self.pool_id,
            status=PoolStatus.RUNNING,
            active_workers=0,
            total_workers=0,
        )

    async def collect_memory(self) -> list[dict[str, Any]]:
        return []

    async def stop(self) -> None:
        return None

    def dispatch_states(self) -> dict[str, dict[str, Any]]:
        return self.snapshots


class TestSettledIsFinalAtAggregate:
    async def test_settled_dispatch_stays_settled_across_later_polls(self) -> None:
        settled = {
            "dispatch_id": "disp_1",
            "pool_id": "pool_1",
            "worker_id": "worker-1",
            "state": "completed",
            "terminal_state": "completed",
            "settled": True,
            "settled_at": "2026-12-25T00:00:00+00:00",
            "exit_code": 0,
        }
        pool = _MutableDispatchPool(
            PoolConfig(name="p1", pool_type="mahavishnu"), {"disp_1": settled}
        )
        manager = PoolManager(terminal_manager=MagicMock())
        manager._pools["pool_1"] = pool

        first = await manager.aggregate_results(["pool_1"])
        assert first["pool_1"]["dispatches"]["disp_1"]["state"] == "completed"

        # A stale poll reports the dispatch as running again.
        pool.snapshots["disp_1"] = {
            **settled,
            "state": "running",
            "terminal_state": None,
            "settled": False,
            "settled_at": None,
        }
        second = await manager.aggregate_results(["pool_1"])
        record = second["pool_1"]["dispatches"]["disp_1"]
        assert record["state"] == "completed"
        assert record["terminal_state"] == "completed"
        assert record["settled_at"] == "2026-12-25T00:00:00+00:00"

        # Even a poll that drops the record cannot un-surface it.
        pool.snapshots.clear()
        third = await manager.aggregate_results(["pool_1"])
        assert third["pool_1"]["dispatches"]["disp_1"]["terminal_state"] == "completed"

    async def test_real_pool_dispatches_surface_in_aggregate_results(
        self, tmp_path: Path
    ) -> None:
        mock_wm = _mock_worker_manager()
        pool = _make_pool(tmp_path, mock_wm)
        manager = PoolManager(terminal_manager=MagicMock())
        manager._pools[pool.pool_id] = pool

        run = await pool.execute_task({"prompt": "do the thing"})
        aggregated = await manager.aggregate_results([pool.pool_id])

        record = aggregated[pool.pool_id]["dispatches"][run["dispatch_id"]]
        assert record["state"] == "completed"
        assert record["terminal_state"] == "completed"
        assert record["settled"] is True

        # Repeated poll returns the same settled record.
        again = await manager.aggregate_results([pool.pool_id])
        assert again[pool.pool_id]["dispatches"][run["dispatch_id"]] == record
