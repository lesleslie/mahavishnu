"""The pool manager reports a state per pool, and a verdict from them.

REQ-POOLHEALTH-002: a degraded pool has to be visible as a degraded
pool, not as one healthy pool in a count. The count was always
right -- it counted every pool the manager holds -- and it was never
enough, because a caller asking "is the fleet healthy?" got a number
instead of a state.

The vocabulary is the canonical feed vocabulary
(``mcp_common.health.feed.StatusValue``): ``healthy``, ``warming_up``,
``degraded``, ``failed``. A pool is not "dead" -- a feed that cannot
run is ``failed``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from mahavishnu.pools.manager import (
    PoolManager,
    _overall_status_from_states,
    _pool_feed_state,
)


def _pool(**overrides: Any) -> dict[str, Any]:
    """One pool row, shaped like the one ``list_pools`` returns."""
    row = {
        "pool_id": "pool_1",
        "pool_type": "mahavishnu",
        "name": "merge-review",
        "status": "running",
        "workers": 2,
        "min_workers": 1,
        "max_workers": 5,
    }
    row.update(overrides)
    return row


def _manager(pools: list[dict[str, Any]]) -> PoolManager:
    """A pool manager whose pool list is fixed."""
    manager = PoolManager(terminal_manager=AsyncMock())
    manager.list_pools = AsyncMock(return_value=pools)  # ty: ignore[invalid-assignment]
    return manager


class TestPoolFeedState:
    """One pool's state, resolved from the pool's own row."""

    def test_a_running_pool_with_workers_is_healthy(self) -> None:
        assert _pool_feed_state(_pool()) == "healthy"

    def test_a_running_pool_with_no_worker_object_is_healthy(self) -> None:
        """Zero worker *objects* is not the same as no reachable worker.

        A one-shot CLI pool launches one worker per task and keeps none
        resident; the RunPod pools hold a remote endpoint rather than
        local workers. Both run and both serve, and both report zero
        workers while they do. Reading that as "cannot serve" reported
        a running merge-review pool as ``failed`` and the fleet as
        ``unhealthy``.
        """
        assert _pool_feed_state(_pool(workers=0)) == "healthy"

    def test_a_pool_that_is_still_booting_is_warming_up(self) -> None:
        """``warming_up`` has to be reachable.

        A pool that has not finished starting has no workers yet, so a
        worker-count check placed ahead of the lifecycle check made this
        state unreachable -- a booting pool read as ``failed``.
        """
        assert _pool_feed_state(_pool(status="pending", workers=0)) == "warming_up"
        assert _pool_feed_state(_pool(status="initializing", workers=0)) == "warming_up"

    def test_a_failed_pool_is_failed(self) -> None:
        assert _pool_feed_state(_pool(status="failed")) == "failed"

    def test_a_failed_pool_with_no_workers_is_failed(self) -> None:
        """The failed verdict does not depend on the worker count."""
        assert _pool_feed_state(_pool(status="failed", workers=0)) == "failed"

    def test_a_stopped_pool_is_failed(self) -> None:
        assert _pool_feed_state(_pool(status="stopped")) == "failed"

    def test_a_degraded_pool_is_degraded(self) -> None:
        assert _pool_feed_state(_pool(status="degraded")) == "degraded"

    def test_a_scaling_pool_is_degraded(self) -> None:
        assert _pool_feed_state(_pool(status="scaling")) == "degraded"

    def test_a_pool_that_has_not_started_is_warming_up(self) -> None:
        assert _pool_feed_state(_pool(status="pending")) == "warming_up"
        assert _pool_feed_state(_pool(status="initializing")) == "warming_up"


class TestOverallStatus:
    """The fleet verdict, derived from the per-pool states."""

    def test_no_pools_is_healthy(self) -> None:
        assert _overall_status_from_states([]) == "healthy"

    def test_all_healthy_is_healthy(self) -> None:
        assert _overall_status_from_states(["healthy", "healthy"]) == "healthy"

    def test_one_healthy_pool_among_unhealthy_ones_is_degraded(self) -> None:
        assert _overall_status_from_states(["healthy", "failed"]) == "degraded"

    def test_no_healthy_pool_is_not_unhealthy(self) -> None:
        """``unhealthy`` means every pool is failed.

        A fleet with one failed pool and one degraded pool is still
        serving something, so it is ``degraded``. Reporting it as
        ``unhealthy`` told the operator the fleet was down while a pool
        was answering.
        """
        assert _overall_status_from_states(["failed", "degraded"]) == "degraded"

    def test_every_pool_failed_is_unhealthy(self) -> None:
        assert _overall_status_from_states(["failed", "failed"]) == "unhealthy"

    def test_a_warming_up_fleet_is_degraded(self) -> None:
        """A fleet that has not finished booting is not a broken fleet.

        ``warming_up`` is a state the operator renders, not a failure.
        """
        assert _overall_status_from_states(["warming_up"]) == "degraded"
        assert _overall_status_from_states(["warming_up", "warming_up"]) == "degraded"


class TestHealthCheckCarriesTheState:
    """``health_check`` reports the state per pool and the verdict from them."""

    @pytest.mark.asyncio
    async def test_every_pool_carries_a_state(self) -> None:
        manager = _manager([_pool(), _pool(pool_id="pool_2", status="degraded")])
        health = await manager.health_check()

        assert [row["state"] for row in health["pools"]] == ["healthy", "degraded"]

    @pytest.mark.asyncio
    async def test_the_verdict_comes_from_the_states(self) -> None:
        manager = _manager([_pool(), _pool(pool_id="pool_2", status="degraded")])
        health = await manager.health_check()

        assert health["status"] == "degraded"

    @pytest.mark.asyncio
    async def test_a_running_pool_with_no_worker_object_still_serves(self) -> None:
        """The one-shot pool case, which is what the fleet actually runs.

        The merge-review pool is a one-shot CLI pool: it launches one
        worker per task and keeps none resident, so its row carries
        zero workers while it runs and serves. Counting that as a
        failure reported the fleet as unhealthy.
        """
        manager = _manager([_pool(workers=0, status="running")])
        health = await manager.health_check()

        assert health["pools"][0]["state"] == "healthy"
        assert health["status"] == "healthy"

    @pytest.mark.asyncio
    async def test_a_pool_that_failed_is_not_counted_as_healthy(self) -> None:
        """The exit criterion: a pool that failed reports ``failed``.

        A pool whose own status is ``failed`` is not serving, and the
        fleet verdict has to say so.
        """
        manager = _manager([_pool(workers=0, status="failed")])
        health = await manager.health_check()

        assert health["pools"][0]["state"] == "failed"
        assert health["status"] == "unhealthy"

    @pytest.mark.asyncio
    async def test_an_empty_fleet_is_healthy(self) -> None:
        manager = _manager([])
        health = await manager.health_check()

        assert health["status"] == "healthy"
        assert health["pools"] == []
