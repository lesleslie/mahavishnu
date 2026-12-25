"""Unit tests for mahavishnu.mcp.tools.pool_tools.

The module exposes ``register_pool_tools`` which attaches 8 FastMCP tools
(``pool_list``, ``pool_monitor``, ``pool_scale``, ``pool_close``,
``pool_close_all``, ``pool_health``, ``pool_search_memory``, and
``budget_enforce``).

The FastMCP API requires each tool function to be defined inline so the
decorator can introspect the function name and signature. We therefore
register against a stub ``FastMCP`` instance that captures the decorated
callables in a dict, then invoke each registered function directly with
mocked dependencies. This avoids re-implementing the tools in test bodies.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.mcp.tools import pool_tools
from mahavishnu.mcp.tools.pool_tools import register_pool_tools

pytestmark = pytest.mark.unit


# =============================================================================
# Stub MCP and fixtures
# =============================================================================


class _StubMCP:
    """Minimal FastMCP stand-in that captures tool functions by name."""

    def __init__(self) -> None:
        self.tools: dict[str, Any] = {}

    def tool(self):
        def decorator(fn):
            self.tools[fn.__name__] = fn
            return fn

        return decorator


@pytest.fixture
def stub_mcp() -> _StubMCP:
    return _StubMCP()


@pytest.fixture
def mock_pool_manager() -> AsyncMock:
    """Build an AsyncMock pool manager with realistic defaults."""
    manager = AsyncMock()
    manager.spawn_pool = AsyncMock(return_value="pool_test_id")
    manager.execute_on_pool = AsyncMock(
        return_value={"status": "completed", "output": "test output"}
    )
    manager.route_task = AsyncMock(
        return_value={"pool_id": "pool_test_id", "status": "completed"}
    )
    manager.list_pools = AsyncMock(
        return_value=[
            {"pool_id": "pool_1", "pool_type": "mahavishnu", "status": "active"},
            {"pool_id": "pool_2", "pool_type": "session-buddy", "status": "active"},
        ]
    )
    manager.aggregate_results = AsyncMock(
        return_value={
            "pool_1": {"status": "healthy", "workers": 5},
            "pool_2": {"status": "healthy", "workers": 3},
        }
    )
    manager.health_check = AsyncMock(
        return_value={"status": "healthy", "pools_active": 2}
    )
    manager.close_pool = AsyncMock(return_value=None)
    manager.close_all = AsyncMock(return_value=None)
    # ``pool_scale`` reaches into ``pool_manager._pools`` to look up the
    # concrete pool object so it can call ``.scale(target_workers)``.
    pool_one = MagicMock()
    pool_one.scale = AsyncMock(return_value=None)
    pool_one._workers = [1, 2, 3, 4, 5]
    pool_two = MagicMock()
    pool_two.scale = AsyncMock(return_value=None)
    pool_two._workers = [1, 2, 3]
    manager._pools = {"pool_1": pool_one, "pool_2": pool_two}
    return manager


@pytest.fixture
def registered_mcp(stub_mcp: _StubMCP, mock_pool_manager: AsyncMock) -> _StubMCP:
    """Register pool tools on a stub MCP for inspection / invocation."""
    register_pool_tools(stub_mcp, mock_pool_manager)
    return stub_mcp


EXPECTED_TOOL_NAMES = {
    "mahavishnu_pool_list",
    "mahavishnu_pool_spawn",
    "mahavishnu_pool_bootstrap",
    "mahavishnu_pool_monitor",
    "mahavishnu_pool_scale",
    "mahavishnu_pool_close",
    "mahavishnu_pool_close_all",
    "mahavishnu_pool_health",
    "mahavishnu_pool_search_memory",
    "mahavishnu_pool_route_execute",
}
# ``mahavishnu_budget_enforce`` is NOT in this set. It was extracted out of
# ``register_pool_tools`` into ``mahavishnu.mcp.tools.budget_tools`` and is
# registered by ``register_budget_tools`` from ``mahavishnu.mcp.bootstrap``.
# The wire name is unchanged; the owner of the registration changed.


# =============================================================================
# TestRegistration
# =============================================================================


class TestRegistration:
    """register_pool_tools attaches every documented tool to the FastMCP."""

    def test_all_seven_tools_registered(self, registered_mcp: _StubMCP) -> None:
        assert EXPECTED_TOOL_NAMES.issubset(set(registered_mcp.tools))

    def test_registers_exactly_expected_tools(self, registered_mcp: _StubMCP) -> None:
        assert set(registered_mcp.tools) == EXPECTED_TOOL_NAMES


# =============================================================================
# TestPoolList
# =============================================================================


class TestPoolList:
    """``pool_list`` returns all active pools from the manager."""

    async def test_returns_pool_list(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        fn = registered_mcp.tools["mahavishnu_pool_list"]
        pools = await fn()
        assert pools == [
            {"pool_id": "pool_1", "pool_type": "mahavishnu", "status": "active"},
            {"pool_id": "pool_2", "pool_type": "session-buddy", "status": "active"},
        ]

    async def test_empty_list(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_pool_manager.list_pools = AsyncMock(return_value=[])
        fn = registered_mcp.tools["mahavishnu_pool_list"]
        assert await fn() == []

    async def test_exception_returns_empty_list(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_pool_manager.list_pools = AsyncMock(
            side_effect=RuntimeError("list failed")
        )
        fn = registered_mcp.tools["mahavishnu_pool_list"]
        assert await fn() == []


# =============================================================================
# TestPoolMonitor
# =============================================================================


class TestPoolMonitor:
    """``pool_monitor`` aggregates pool metrics."""

    async def test_returns_all_pools_when_pool_ids_is_none(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        fn = registered_mcp.tools["mahavishnu_pool_monitor"]
        metrics = await fn()
        assert "pool_1" in metrics
        assert "pool_2" in metrics
        # None is the documented "all pools" signal.
        mock_pool_manager.aggregate_results.assert_awaited_with(None)

    async def test_passes_specific_pool_ids(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        fn = registered_mcp.tools["mahavishnu_pool_monitor"]
        await fn(pool_ids=["pool_1"])
        mock_pool_manager.aggregate_results.assert_awaited_with(["pool_1"])

    async def test_exception_returns_empty_dict(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_pool_manager.aggregate_results = AsyncMock(
            side_effect=RuntimeError("monitor failed")
        )
        fn = registered_mcp.tools["mahavishnu_pool_monitor"]
        assert await fn() == {}


# =============================================================================
# TestPoolScale
# =============================================================================


class TestPoolScale:
    """``pool_scale`` adjusts a pool's worker count."""

    async def test_scale_success(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        fn = registered_mcp.tools["mahavishnu_pool_scale"]
        result = await fn(pool_id="pool_1", target_workers=10)
        assert result["status"] == "scaled"
        assert result["pool_id"] == "pool_1"
        assert result["target_workers"] == 10
        assert result["actual_workers"] == 5
        mock_pool_manager._pools["pool_1"].scale.assert_awaited_with(10)

    async def test_pool_not_found(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        fn = registered_mcp.tools["mahavishnu_pool_scale"]
        result = await fn(pool_id="nope", target_workers=5)
        assert result["status"] == "failed"
        assert "not found" in result["error"]
        assert result["pool_id"] == "nope"

    async def test_not_implemented_returns_descriptive_failure(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_pool_manager._pools["pool_1"].scale = AsyncMock(
            side_effect=NotImplementedError("fixed at 3")
        )
        fn = registered_mcp.tools["mahavishnu_pool_scale"]
        result = await fn(pool_id="pool_1", target_workers=10)
        assert result["status"] == "failed"
        assert "does not support scaling" in result["error"]

    async def test_unexpected_exception_returns_failure(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_pool_manager._pools["pool_1"].scale = AsyncMock(
            side_effect=RuntimeError("scale exploded")
        )
        fn = registered_mcp.tools["mahavishnu_pool_scale"]
        result = await fn(pool_id="pool_1", target_workers=10)
        assert result["status"] == "failed"
        assert "scale exploded" in result["error"]


# =============================================================================
# TestPoolClose
# =============================================================================


class TestPoolClose:
    """``pool_close`` shuts down a single pool."""

    async def test_close_success(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        fn = registered_mcp.tools["mahavishnu_pool_close"]
        result = await fn(pool_id="pool_1")
        assert result == {"pool_id": "pool_1", "status": "closed"}
        mock_pool_manager.close_pool.assert_awaited_with("pool_1")

    async def test_close_failure(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_pool_manager.close_pool = AsyncMock(
            side_effect=RuntimeError("close failed")
        )
        fn = registered_mcp.tools["mahavishnu_pool_close"]
        result = await fn(pool_id="pool_1")
        assert result["status"] == "failed"
        assert "close failed" in result["error"]
        assert result["pool_id"] == "pool_1"


# =============================================================================
# TestPoolCloseAll
# =============================================================================


class TestPoolCloseAll:
    """``pool_close_all`` shuts down every active pool."""

    async def test_close_all_with_pools(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        fn = registered_mcp.tools["mahavishnu_pool_close_all"]
        result = await fn()
        assert result == {"pools_closed": 2, "status": "all_closed"}
        mock_pool_manager.close_all.assert_awaited_once()

    async def test_close_all_with_no_pools(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_pool_manager.list_pools = AsyncMock(return_value=[])
        fn = registered_mcp.tools["mahavishnu_pool_close_all"]
        result = await fn()
        assert result == {"pools_closed": 0, "status": "all_closed"}

    async def test_close_all_failure(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_pool_manager.close_all = AsyncMock(
            side_effect=RuntimeError("close all failed")
        )
        fn = registered_mcp.tools["mahavishnu_pool_close_all"]
        result = await fn()
        assert result["status"] == "failed"
        assert result["pools_closed"] == 0
        assert "close all failed" in result["error"]


# =============================================================================
# TestPoolHealth
# =============================================================================


class TestPoolHealth:
    """``pool_health`` reports health of all pools."""

    async def test_health_success(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()
        # The pool inventory passes through: the manager's own verdict
        # travels as ``pool_status`` and its counts as ``pools_active``.
        # The summary is additive. What the response's ``status`` says is
        # the canonical verdict, not the pool manager's -- that is the
        # parity, pinned by the tests below.
        assert result["pool_status"] == "healthy"
        assert result["pools_active"] == 2
        assert "pool_summary" in result

    async def test_the_status_is_the_canonical_verdict_not_the_pool_managers(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """REQ-POOLHEALTH-001 -- the tool serves the canonical aggregate.

        The pool manager's own verdict and the canonical health verdict
        are two different questions. A caller polling this tool and a
        caller polling ``GET /health`` must not get two different
        answers to the same question, so the tool's ``status`` is the
        canonical one and the pool verdict travels beside it.

        The pool verdict is set to ``degraded`` on purpose: if it were
        the same value as the canonical verdict, a tool that answered
        with the pool's verdict would still pass.
        """
        from mahavishnu.core.health_aggregator import build_mahavishnu_health_body

        mock_pool_manager.health_check = AsyncMock(
            return_value={
                "status": "degraded",
                "pools_active": 2,
                "pools": [
                    {
                        "pool_id": "pool_1",
                        "pool_type": "mahavishnu",
                        "name": "merge-review",
                        "status": "degraded",
                        "workers": 1,
                        "min_workers": 1,
                        "max_workers": 3,
                    }
                ],
            }
        )
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()
        canonical, _status_code = build_mahavishnu_health_body(
            repo="mahavishnu", service_name="mahavishnu"
        )
        assert result["pool_status"] == "degraded", (
            "the pool manager's own verdict must still travel, as pool_status"
        )
        assert result["status"] == canonical["status"], (
            "the tool's status must be the canonical verdict, not the pool "
            f"manager's: {result['status']!r} != {canonical['status']!r}"
        )
        assert result["canonical_status"] == canonical["canonical_status"]
        assert result["worst_status"] == canonical["worst_status"]

    async def test_the_feed_map_is_the_canonical_one(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """REQ-POOLHEALTH-001 -- the same feeds, not a second set.

        The feed names and their states are the parity: a feed the tool
        reports at a different state from ``GET /health`` is the
        disagreement this plan exists to prevent.
        """
        from mahavishnu.core.health_aggregator import build_mahavishnu_health_body

        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()
        canonical, _status_code = build_mahavishnu_health_body(
            repo="mahavishnu", service_name="mahavishnu"
        )
        assert set(result["checks"]) == set(canonical["checks"])
        assert set(result["feed_states"]) == set(canonical["feed_states"])
        for name, check in canonical["checks"].items():
            assert result["checks"][name]["status"] == check["status"], (
                f"feed {name!r} reports a different state from the canonical "
                f"body: {result['checks'][name]['status']!r} != {check['status']!r}"
            )

    async def test_health_failure(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_pool_manager.health_check = AsyncMock(
            side_effect=RuntimeError("health failed")
        )
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()
        assert result["status"] == "unhealthy"
        assert "health failed" in result["error"]


# =============================================================================
# TestPoolHealthSummary
# =============================================================================


#: A live health document, shaped like the one ``PoolManager.health_check()``
#: returns: the banner-ready summary is projected from these same rows.
HEALTH_WITH_POOLS: dict[str, Any] = {
    "status": "healthy",
    "pools_active": 2,
    "pools": [
        {
            "pool_id": "mahavishnu_4684937744",
            "pool_type": "mahavishnu",
            "name": "session-start-bootstrap",
            "status": "running",
            "workers": 1,
            "min_workers": 1,
            "max_workers": 3,
            "supports_working_directory": False,
            "worker_type": "terminal-shepherd",
        },
        {
            "pool_id": "mahavishnu_4782373328",
            "pool_type": "mahavishnu",
            "name": "merge-review",
            "status": "running",
            "workers": 0,
            "min_workers": 1,
            "max_workers": 10,
            "supports_working_directory": True,
            "worker_type": "terminal-claude",
        },
    ],
}


#: The summary's own key set, and the key set of each pool row in it.
SUMMARY_KEYS = {"pools_active", "pools"}
SUMMARY_POOL_KEYS = {
    "name",
    "pool_type",
    "status",
    "workers",
    "min_workers",
    "max_workers",
}


class TestPoolHealthSummary:
    """``pool_health`` carries a banner-ready pool summary.

    The banner script formats the result; the tool returns structured
    data. These tests pin that contract.
    """

    async def test_summary_is_present_with_the_documented_shape(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """GUARD: the summary exists, and carries every documented key.

        This test asserts the side effect -- the summary is there, with
        the expected keys, types and values -- so it fails if the
        summary disappears, loses a key, or changes a value's type. The
        banner script relies on exactly this shape.

        REQ-FLEETHOOK-002: the Mahavishnu banner names active pools and
        their worker counts, so the tool must hand the banner the names
        and the counts it needs.
        """
        # req: REQ-FLEETHOOK-002 — the pool names and worker counts the
        # Mahavishnu banner prints are proven here.
        mock_pool_manager.health_check = AsyncMock(return_value=HEALTH_WITH_POOLS)
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()

        summary = result["pool_summary"]
        assert set(summary) == SUMMARY_KEYS
        assert summary["pools_active"] == 2
        assert len(summary["pools"]) == 2
        for row in summary["pools"]:
            assert set(row) == SUMMARY_POOL_KEYS
            assert isinstance(row["name"], str)
            assert isinstance(row["pool_type"], str)
            assert isinstance(row["status"], str)
            assert isinstance(row["workers"], int)
            assert isinstance(row["min_workers"], int)
            assert isinstance(row["max_workers"], int)

        assert summary["pools"][0] == {
            "name": "session-start-bootstrap",
            "pool_type": "mahavishnu",
            "status": "running",
            "workers": 1,
            "min_workers": 1,
            "max_workers": 3,
        }
        assert summary["pools"][1] == {
            "name": "merge-review",
            "pool_type": "mahavishnu",
            "status": "running",
            "workers": 0,
            "min_workers": 1,
            "max_workers": 10,
        }

    async def test_summary_counts_match_the_pools_array(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """The summary measures the same rows the response carries.

        This is the property that makes the summary trustworthy rather
        than decorative: every count in it is the count in the same
        response's ``pools`` array.
        """
        mock_pool_manager.health_check = AsyncMock(return_value=HEALTH_WITH_POOLS)
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()

        summary = result["pool_summary"]
        assert summary["pools_active"] == len(result["pools"])
        assert len(summary["pools"]) == len(result["pools"])
        for summary_row, pool_row in zip(
            summary["pools"], result["pools"], strict=True
        ):
            assert summary_row["name"] == pool_row["name"]
            assert summary_row["pool_type"] == pool_row["pool_type"]
            assert summary_row["status"] == pool_row["status"]
            assert summary_row["workers"] == pool_row["workers"]
            assert summary_row["min_workers"] == pool_row["min_workers"]
            assert summary_row["max_workers"] == pool_row["max_workers"]

    async def test_empty_fleet_still_returns_a_well_shaped_summary(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """An empty fleet is a state the banner renders, not an error."""
        mock_pool_manager.health_check = AsyncMock(
            return_value={"status": "healthy", "pools_active": 0, "pools": []}
        )
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()

        assert result["status"] == "healthy"
        assert result["pools_active"] == 0
        assert result["pools"] == []
        summary = result["pool_summary"]
        assert set(summary) == SUMMARY_KEYS
        assert summary["pools_active"] == 0
        assert summary["pools"] == []

    async def test_an_idle_pool_is_distinguishable_from_a_stopped_one(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """A pool at 0 of 10 workers keeps its state beside its counts.

        The banner needs to tell "running but idle" from "not running";
        the state travels with the counts so it can.
        """
        mock_pool_manager.health_check = AsyncMock(
            return_value={
                "status": "healthy",
                "pools_active": 2,
                "pools": [
                    {
                        "pool_id": "mahavishnu_1",
                        "pool_type": "mahavishnu",
                        "name": "merge-review",
                        "status": "running",
                        "workers": 0,
                        "min_workers": 1,
                        "max_workers": 10,
                    },
                    {
                        "pool_id": "mahavishnu_2",
                        "pool_type": "mahavishnu",
                        "name": "test-pool",
                        "status": "stopped",
                        "workers": 0,
                        "min_workers": 1,
                        "max_workers": 10,
                    },
                ],
            }
        )
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()

        idle, stopped = result["pool_summary"]["pools"]
        assert (idle["workers"], idle["max_workers"], idle["status"]) == (
            0,
            10,
            "running",
        )
        assert (stopped["workers"], stopped["max_workers"], stopped["status"]) == (
            0,
            10,
            "stopped",
        )

    async def test_partial_pool_rows_still_produce_the_documented_types(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """A row that omits a field still projects onto the fixed shape.

        The summary promises fixed keys with fixed types, so a live row
        that is missing a count reports zero rather than dropping the
        key, and a value that is not a count is not passed through as
        one.
        """
        mock_pool_manager.health_check = AsyncMock(
            return_value={
                "status": "degraded",
                "pools_active": 2,
                "pools": [
                    {},
                    {
                        "name": 42,
                        "pool_type": None,
                        "status": "running",
                        "workers": True,
                        "min_workers": 1.0,
                        "max_workers": "10",
                    },
                ],
            }
        )
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()

        empty_row, odd_row = result["pool_summary"]["pools"]
        for row in (empty_row, odd_row):
            assert set(row) == SUMMARY_POOL_KEYS
            assert isinstance(row["name"], str)
            assert isinstance(row["pool_type"], str)
            assert isinstance(row["status"], str)
            assert isinstance(row["workers"], int)
            assert isinstance(row["min_workers"], int)
            assert isinstance(row["max_workers"], int)

        assert empty_row == {
            "name": "",
            "pool_type": "",
            "status": "",
            "workers": 0,
            "min_workers": 0,
            "max_workers": 0,
        }
        assert odd_row == {
            "name": "",
            "pool_type": "",
            "status": "running",
            "workers": 0,
            "min_workers": 1,
            "max_workers": 0,
        }

    async def test_pre_existing_keys_are_unchanged(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """The change is additive: the manager's document is untouched."""
        mock_pool_manager.health_check = AsyncMock(return_value=HEALTH_WITH_POOLS)
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()

        assert result["status"] == "healthy"
        assert result["pools_active"] == 2
        assert result["pools"] == HEALTH_WITH_POOLS["pools"]
        # The manager's own document was not mutated in place.
        assert "pool_summary" not in HEALTH_WITH_POOLS

    async def test_failure_shape_carries_no_summary(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """An unreadable pool set is not reported as an empty one.

        The failure shape is unchanged and carries no summary: claiming
        "0 pools" for a pool set nobody could read would be a lie.
        """
        mock_pool_manager.health_check = AsyncMock(
            side_effect=RuntimeError("health failed")
        )
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()

        assert result["status"] == "unhealthy"
        assert "pool_summary" not in result

    async def test_a_non_mapping_health_document_is_an_error_not_an_empty_fleet(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """GUARD: a health document that is not a mapping is an error.

        ``PoolManager.health_check`` returns a mapping, so this path is
        unreachable with the real manager -- but it is reachable with any
        other implementation of the same interface, and the old return
        value there was ``{"pool_summary": {... "pools_active": 0}}``: no
        ``status`` key at all, and a summary claiming an empty fleet. That
        is exactly the reading the docstring forbids, so the non-mapping
        case now returns the same failure shape the exception path
        returns.
        """
        mock_pool_manager.health_check = AsyncMock(return_value=["not", "a", "mapping"])
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()

        assert result["status"] == "unhealthy"
        assert "list" in result["error"]
        assert "pool_summary" not in result

    async def test_a_divergent_pool_count_does_not_change_the_summary(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """GUARD: the summary counts the pools it describes, not the document's.

        ``health_check()`` reports ``pools_active`` as every pool the
        manager holds, while its ``pools`` array drops any pool whose own
        status check raised -- so the two can disagree. The summary
        deliberately keeps counting its own rows: a count that disagrees
        with the list beside it is not a measurement, and the banner
        prints the list. This test pins that, so the two counts cannot
        be reconciled by making the summary echo the document's number.
        """
        divergent = {
            "status": "degraded",
            "pools_active": 3,
            "pools": [HEALTH_WITH_POOLS["pools"][0]],
        }
        mock_pool_manager.health_check = AsyncMock(return_value=divergent)
        fn = registered_mcp.tools["mahavishnu_pool_health"]
        result = await fn()

        # The document's own count is passed through untouched.
        assert result["pools_active"] == 3
        # The summary counts what it describes, and agrees with itself.
        summary = result["pool_summary"]
        assert summary["pools_active"] == 1
        assert len(summary["pools"]) == 1
        assert summary["pools_active"] == len(summary["pools"])


# =============================================================================
# TestPoolHealthToolVersion
# =============================================================================


class TestPoolHealthToolVersion:
    """The pool-health response shape is advertised to consumers."""

    def test_version_is_bumped_for_the_new_response_shape(self) -> None:
        """The semantics of ``status`` changed, so the version moved MAJOR.

        REQ-FLEETHOOK-002: consumers that read the pool summary need the
        registry to say the response shape changed.

        The registry's policy is MAJOR for "removed field, changed type,
        **different semantics**", and the semantics of ``status``
        changed: it was the pool verdict and is now the canonical service
        verdict, with the pool verdict at ``pool_status``. A MINOR bump
        would have told a consumer that nothing broke, and something
        did.
        """
        # req: REQ-FLEETHOOK-002 — the advertised version has to move with
        # the response shape.
        from mahavishnu.mcp.tool_versions import get_tool_version

        assert get_tool_version("mahavishnu_pool_health") == "2.0.0"

    def test_every_record_of_the_contract_carries_the_same_version(self) -> None:
        """The registry, the published contract and the records agree.

        The docstring is what ``tools/list`` publishes, and the two MCP
        documents record it by hand. A version that moves without those
        moving with it leaves a consumer reading a version that does not
        describe the contract in front of it -- which is how the
        mismatch survived from 2026-11-28 to now.
        """
        import json
        from pathlib import Path

        from mahavishnu.mcp.tool_versions import get_tool_version

        version = get_tool_version("mahavishnu_pool_health")
        root = Path(__file__).resolve().parents[3]

        fixture = json.loads(
            (root / "tests/fixtures/mcp_surface/tools_list.json").read_text()
        )
        description = next(
            tool["description"]
            for tool in fixture["servers"]["mahavishnu"]["tools"]
            if tool["name"] == "mahavishnu_pool_health"
        )
        assert version in description, (
            "the published description does not carry the tool's version"
        )

        for doc in (
            "docs/mcp/MCP_TOOLS_REFERENCE.md",
            "docs/mcp/MCP_TOOLS_SPECIFICATION.md",
        ):
            assert version in (root / doc).read_text(), (
                f"{doc} does not carry the tool's version"
            )


# =============================================================================
# TestPoolSearchMemory
# =============================================================================


class TestPoolSearchMemory:
    """``pool_search_memory`` delegates to MemoryAggregator."""

    async def test_returns_aggregator_results(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_aggregator = MagicMock()
        mock_aggregator.cross_pool_search = AsyncMock(
            return_value=[
                {"content": "API implementation code", "score": 0.95},
                {"content": "Test code", "score": 0.85},
            ]
        )
        with patch(
            "mahavishnu.mcp.tools.pool_tools.MemoryAggregator",
            return_value=mock_aggregator,
        ):
            fn = registered_mcp.tools["mahavishnu_pool_search_memory"]
            results = await fn(query="API", limit=50)
        assert results == [
            {"content": "API implementation code", "score": 0.95},
            {"content": "Test code", "score": 0.85},
        ]
        mock_aggregator.cross_pool_search.assert_awaited_once_with(
            query="API",
            pool_manager=mock_pool_manager,
            limit=50,
        )

    async def test_exception_returns_empty_list(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        mock_aggregator = MagicMock()
        mock_aggregator.cross_pool_search = AsyncMock(
            side_effect=RuntimeError("search failed")
        )
        with patch(
            "mahavishnu.mcp.tools.pool_tools.MemoryAggregator",
            return_value=mock_aggregator,
        ):
            fn = registered_mcp.tools["mahavishnu_pool_search_memory"]
            assert await fn(query="x") == []

    async def test_returns_empty_when_aggregator_unavailable(
        self, registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
    ) -> None:
        """If MemoryAggregator failed to import, the tool guards
        against ``aggregator_cls is None`` and returns ``[]``."""
        with patch("mahavishnu.mcp.tools.pool_tools.MemoryAggregator", None):
            fn = registered_mcp.tools["mahavishnu_pool_search_memory"]
            assert await fn(query="x") == []


# =============================================================================
# TestPoolSelectorEnum
# =============================================================================


class TestPoolSelectorEnum:
    """Sanity check the documented PoolSelector enum members."""

    def test_expected_selectors_exist(self) -> None:
        from mahavishnu.pools.manager import PoolSelector

        # The MCP tool accepts a string and forwards a PoolSelector
        # constructed from that string. All strings in this set must
        # therefore be valid ``PoolSelector(<value>)`` arguments.
        expected = {
            "round_robin",
            "least_loaded",
            "random",
            "affinity",
            "peer_affinity",
        }
        actual = {member.value for member in PoolSelector}
        assert expected.issubset(actual)


# =============================================================================
# pool_spawn tests (Task 4 of 2026-10-09-pool-bootstrap-mcp-tool.md)
# =============================================================================


@pytest.mark.asyncio
async def test_pool_spawn_idempotent_returns_existing(
    registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
) -> None:
    """If a pool with this name already exists in _pools_by_name, return status='exists'."""
    mock_pool_manager._pools_by_name = {"existing-pool": "pid-123"}
    mock_pool_manager.spawn_pool = AsyncMock()  # must NOT be called

    result = await registered_mcp.tools["mahavishnu_pool_spawn"](
        name="existing-pool", pool_type="mahavishnu"
    )
    assert result["status"] == "exists"
    assert result["pool_id"] == "pid-123"
    mock_pool_manager.spawn_pool.assert_not_called()


@pytest.mark.asyncio
async def test_pool_spawn_warns_when_sizing_ignored_for_non_mahavishnu(
    registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
) -> None:
    """When pool_type is not 'mahavishnu' and sizing params are passed, return status='warning'."""
    mock_pool_manager._pools_by_name = {}  # no existing pool
    mock_pool_manager.spawn_pool = AsyncMock(return_value="pid-new")

    result = await registered_mcp.tools["mahavishnu_pool_spawn"](
        name="new-sb-pool",
        pool_type="session-buddy",
        min_workers=5,
        max_workers=10,
    )
    assert result["status"] == "warning"
    assert "session-buddy" in result["warning"]
    assert result["pool_id"] == "pid-new"
    # min/max in the response reflect the substrate-fixed values
    assert result["max_workers"] == 3  # session-buddy is fixed at 3


@pytest.mark.asyncio
async def test_pool_spawn_rejects_unknown_pool_type(
    registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
) -> None:
    """Unknown pool types fail with status='failed' and a clear error."""
    result = await registered_mcp.tools["mahavishnu_pool_spawn"](
        name="bogus", pool_type="nonexistent-pool-type"
    )
    assert result["status"] == "failed"
    assert "nonexistent-pool-type" in result["error"]


# =============================================================================
# pool_route_execute auto_spawn config-driven (Task 5 of 2026-10-09-pool-bootstrap-mcp-tool.md)
# =============================================================================


@pytest.mark.asyncio
async def test_pool_route_execute_auto_spawn_default_from_config(
    registered_mcp: _StubMCP,
    mock_pool_manager: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When auto_spawn is None, pool_route_execute reads pools.auto_spawn from settings."""
    from mahavishnu.core.config import (
        MahavishnuSettings,
    )
    from mahavishnu.core.config import (
        PoolConfig as SettingsPoolConfig,
    )

    settings = MahavishnuSettings(
        pools=SettingsPoolConfig(
            auto_spawn=True,
            auto_spawn_max_workers=4,
        )
    )
    # patch the module-level get_settings reference (Task 5 Step 3)
    import mahavishnu.mcp.tools.pool_tools as pool_tools_module

    monkeypatch.setattr(pool_tools_module, "get_settings", lambda: settings)

    # Force the auto-spawn branch by leaving the registry empty
    mock_pool_manager._pools_by_name = {}
    mock_pool_manager._pools = {}
    mock_pool_manager.spawn_pool = AsyncMock(return_value="auto-id")
    mock_pool_manager.route_task = AsyncMock(
        side_effect=RuntimeError("stub: route_task reached")
    )

    pool_route_execute = registered_mcp.tools["mahavishnu_pool_route_execute"]
    # The real PoolManager.route_task is what reads `_pools` and calls
    # spawn_pool. But on a mock_pool_manager, route_task is itself a mock.
    # So the cleanest assertion is: route_task was invoked with auto_spawn=True
    # (resolved from settings), not auto_spawn=False (the old hardcoded default).
    await pool_route_execute(prompt="hello", pool_selector="least_loaded")

    mock_pool_manager.route_task.assert_awaited_once()
    _args, kwargs = mock_pool_manager.route_task.call_args
    assert kwargs.get("auto_spawn") is True  # came from settings.auto_spawn=True


# =============================================================================
# pool_bootstrap tests (Task 9 of 2026-10-09-pool-bootstrap-mcp-tool.md)
# =============================================================================


@pytest.mark.asyncio
async def test_pool_bootstrap_no_op_when_pool_exists(
    registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
) -> None:
    """If pools_active > 0, pool_bootstrap returns status='skipped' without spawning."""
    mock_pool_manager._pools_by_name = {"existing": "pid-1"}  # registry non-empty
    mock_pool_manager.health_check = AsyncMock(return_value={"pools_active": 1})
    mock_pool_manager.spawn_pool = AsyncMock()  # must NOT be called

    result = await registered_mcp.tools["mahavishnu_pool_bootstrap"]()
    assert result["status"] == "skipped"
    assert result["pools_active_before"] == 1
    mock_pool_manager.spawn_pool.assert_not_called()


@pytest.mark.asyncio
async def test_pool_bootstrap_spawns_when_registry_empty(
    registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
) -> None:
    """If pools_active == 0, pool_bootstrap calls pool_manager.spawn_pool."""
    mock_pool_manager._pools_by_name = {}  # empty registry
    mock_pool_manager.health_check = AsyncMock(return_value={"pools_active": 0})
    mock_pool_manager.spawn_pool = AsyncMock(return_value="auto-id")

    result = await registered_mcp.tools["mahavishnu_pool_bootstrap"]()
    assert result["status"] == "spawned"
    assert result["pool_id"] == "auto-id"
    assert result["pools_active_before"] == 0
    assert result["pools_active_after"] == 1
    mock_pool_manager.spawn_pool.assert_awaited_once()


@pytest.mark.asyncio
async def test_pool_bootstrap_returns_failed_on_spawn_error(
    registered_mcp: _StubMCP, mock_pool_manager: AsyncMock
) -> None:
    """If spawn_pool raises, pool_bootstrap returns status='failed' (never raises)."""
    mock_pool_manager._pools_by_name = {}
    mock_pool_manager.health_check = AsyncMock(return_value={"pools_active": 0})
    mock_pool_manager.spawn_pool = AsyncMock(side_effect=RuntimeError("spawn failed"))

    result = await registered_mcp.tools["mahavishnu_pool_bootstrap"]()
    assert result["status"] == "failed"
    assert "spawn failed" in result["error"]


# =============================================================================
# Narrowed BLE001 helper boundaries
# =============================================================================


def test_coerce_caller_kind_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(_value: Any) -> Any:
        raise ZeroDivisionError("bug")

    monkeypatch.setattr(pool_tools, "coerce_caller_kind", _boom)
    with pytest.raises(ZeroDivisionError, match="bug"):
        pool_tools._coerce_caller_kind("claude_code")


@pytest.mark.parametrize("error", [TypeError("bad"), ValueError("bad")])
def test_coerce_caller_kind_typed_error_degrades_to_none(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def _boom(_value: Any) -> Any:
        raise error

    monkeypatch.setattr(pool_tools, "coerce_caller_kind", _boom)
    assert pool_tools._coerce_caller_kind("claude_code") is None


def test_classify_prompt_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(_prompt: str) -> Any:
        raise ZeroDivisionError("bug")

    monkeypatch.setattr(pool_tools, "classify_task", _boom)
    with pytest.raises(ZeroDivisionError, match="bug"):
        pool_tools._classify_prompt("prompt")


def test_classify_prompt_non_string_prompt_degrades_to_none() -> None:
    assert pool_tools._classify_prompt(123) is None  # ty: ignore[invalid-argument-type]


def test_resolve_auto_spawn_settings_failure_returns_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom() -> Any:
        raise ValueError("bad config")

    monkeypatch.setattr(pool_tools, "get_settings", _boom)
    assert pool_tools._resolve_auto_spawn(None) is False


def test_resolve_auto_spawn_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom() -> Any:
        raise ZeroDivisionError("bug")

    monkeypatch.setattr(pool_tools, "get_settings", _boom)
    with pytest.raises(ZeroDivisionError, match="bug"):
        pool_tools._resolve_auto_spawn(None)


@pytest.mark.asyncio
async def test_path_is_git_repo_spawn_oserror_returns_false(
    tmp_path: Any,
) -> None:
    spawn = AsyncMock(side_effect=FileNotFoundError("git"))
    with patch(
        "mahavishnu.mcp.tools.pool_tools.asyncio.create_subprocess_exec",
        new=spawn,
    ):
        assert await pool_tools._path_is_git_repo(tmp_path) is False


@pytest.mark.asyncio
async def test_path_is_git_repo_unexpected_error_propagates(
    tmp_path: Any,
) -> None:
    spawn = AsyncMock(side_effect=ZeroDivisionError("bug"))
    with patch(
        "mahavishnu.mcp.tools.pool_tools.asyncio.create_subprocess_exec",
        new=spawn,
    ):
        with pytest.raises(ZeroDivisionError, match="bug"):
            await pool_tools._path_is_git_repo(tmp_path)


@pytest.mark.asyncio
async def test_discard_worktree_branch_spawn_oserror_is_non_fatal(
    tmp_path: Any,
) -> None:
    info = MagicMock(branch_name="feature/ephemeral")
    spawn = AsyncMock(side_effect=OSError("no git"))
    with patch(
        "mahavishnu.mcp.tools.pool_tools.asyncio.create_subprocess_exec",
        new=spawn,
    ):
        await pool_tools._discard_worktree_branch(info, tmp_path)


@pytest.mark.asyncio
async def test_discard_worktree_branch_unexpected_error_propagates(
    tmp_path: Any,
) -> None:
    info = MagicMock(branch_name="feature/ephemeral")
    spawn = AsyncMock(side_effect=ZeroDivisionError("bug"))
    with patch(
        "mahavishnu.mcp.tools.pool_tools.asyncio.create_subprocess_exec",
        new=spawn,
    ):
        with pytest.raises(ZeroDivisionError, match="bug"):
            await pool_tools._discard_worktree_branch(info, tmp_path)


@pytest.mark.asyncio
async def test_cleanup_worktree_mahavishnu_error_is_non_fatal() -> None:
    from mahavishnu.core.errors import WorktreeError

    manager = MagicMock()
    manager.cleanup_worktree = AsyncMock(side_effect=WorktreeError("gone"))
    await pool_tools._cleanup_worktree(manager, MagicMock(worktree_id="wt-1"), None)


@pytest.mark.asyncio
async def test_cleanup_worktree_unexpected_error_propagates() -> None:
    manager = MagicMock()
    manager.cleanup_worktree = AsyncMock(side_effect=ZeroDivisionError("bug"))
    with pytest.raises(ZeroDivisionError, match="bug"):
        await pool_tools._cleanup_worktree(manager, MagicMock(worktree_id="wt-1"), None)


def test_validate_repo_path_unexpected_error_propagates(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mahavishnu.core import repository_surface

    settings = MagicMock(allowed_repo_paths=[str(tmp_path)])
    monkeypatch.setattr(pool_tools, "get_settings", lambda: settings)

    def _boom(path_str: str, allowed_base_paths: list[str] | None = None) -> Any:
        raise ZeroDivisionError("bug")

    monkeypatch.setattr(repository_surface, "validate_path", _boom)
    with pytest.raises(ZeroDivisionError, match="bug"):
        pool_tools._validate_repo_path(tmp_path)
