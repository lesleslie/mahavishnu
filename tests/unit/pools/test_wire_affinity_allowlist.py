"""AFFINITY over the MCP wire is honoured only for operator-pinnable pools.

A wire caller (``pool_route_execute``) names a pool but can never supply
the set of pools it may pin -- ADR-014 keeps that set server-side. These
tests drive the wire dispatch helper itself (``_dispatch_internal``, which
calls ``route_task`` with no ``caller_pool_allowlist``) so the contract is
pinned at the boundary a wire caller actually crosses, not only at
``route_task``:

- a pool in ``pools.caller_pool_allowlist`` is honoured;
- a pool outside it is refused with the existing reason and falls back;
- with no policy, the refusal is exactly what it was before the policy
  existed (empty default, fail closed);
- an in-process caller that passes its own allowlist is judged by that
  set, not by the operator's policy.

The observable is the routing *reason* recorded for the decision, plus
the log line an operator reads; which pool a fallback lands on is the
server's choice and is asserted only where it is deterministic.
"""

from __future__ import annotations

import logging
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.core.config import PoolConfig as PoolSettings
from mahavishnu.core.status import PoolStatus
from mahavishnu.mcp.protocols.message_bus import MessageBus
from mahavishnu.mcp.tools.pool_tools import _dispatch_internal
from mahavishnu.pools.base import BasePool, PoolConfig
from mahavishnu.pools.manager import CallerKind, PoolManager, PoolSelector

_ENV = "MAHAVISHNU_PEER_AFFINITY_ALLOWLIST"


def _make_pool(pool_id: str, name: str) -> MagicMock:
    """A pool stand-in the router can select and dispatch into."""
    pool = MagicMock(spec=BasePool)
    pool.pool_id = pool_id
    pool.config = PoolConfig(name=name, pool_type="mahavishnu")
    pool._workers = {"w1": "w1"}

    async def _execute_task(task: dict[str, Any]) -> dict[str, Any]:
        return {"pool_id": pool_id, "worker_id": "w1", "status": "completed"}

    pool.execute_task = _execute_task
    pool.status = AsyncMock(return_value=PoolStatus.RUNNING)
    return pool


@pytest.fixture
def pool_mgr(monkeypatch: pytest.MonkeyPatch) -> PoolManager:
    """A manager with two named pools, ``alpha`` lighter than ``beta``.

    The env var is cleared so the settings value under test is the only
    policy source -- an operator's shell must not leak into the result.
    """
    monkeypatch.delenv(_ENV, raising=False)
    with patch("mahavishnu.core.app.TerminalManager"):
        mgr = PoolManager(
            terminal_manager=MagicMock(),
            session_buddy_client=None,
            message_bus=MessageBus(),
        )
    mgr._pools["pool_a"] = _make_pool("pool_a", "alpha")
    mgr._pools["pool_b"] = _make_pool("pool_b", "beta")
    mgr._pools_by_name["alpha"] = "pool_a"
    mgr._pools_by_name["beta"] = "pool_b"
    mgr._pool_worker_counts["pool_a"] = 1
    mgr._pool_worker_counts["pool_b"] = 2
    mgr._persist_routing_decision = AsyncMock()
    return mgr


def _with_policy(policy: list[str] | None):
    """Serve settings whose pool policy is ``policy``.

    Built from the real settings model so the test exercises the field
    an operator writes, including its default.
    """
    settings = MagicMock()
    pools = (
        PoolSettings() if policy is None else PoolSettings(caller_pool_allowlist=policy)
    )
    settings.pools = pools
    return patch("mahavishnu.core.config.get_settings", return_value=settings)


async def _wire_affinity(mgr: PoolManager, pool_affinity: str | None) -> dict[str, Any]:
    """Dispatch exactly as ``pool_route_execute`` does: no caller allowlist."""
    return await _dispatch_internal(
        prompt="x",
        pool_selector=PoolSelector.AFFINITY,
        workflow_id="wf_test1_pool_dispatch",
        pool_affinity=pool_affinity,
        coerced_kind=CallerKind.CLAUDE_CODE,
        parent_session_id=None,
        auto_spawn=False,
        pool_manager=mgr,
    )


def _reasons(mgr: PoolManager) -> list[str]:
    calls = cast("AsyncMock", mgr._persist_routing_decision).call_args_list
    return [call.args[4] for call in calls]


@pytest.mark.unit
def test_the_pinnable_set_defaults_to_empty() -> None:
    """No configuration must mean no pinnable pool -- the fail-closed default."""
    assert PoolSettings().caller_pool_allowlist is None


@pytest.mark.unit
async def test_wire_affinity_to_a_pinnable_pool_is_honoured(
    pool_mgr: PoolManager, caplog: pytest.LogCaptureFixture
) -> None:
    """A configured pool is reached, by name, and the grant is logged."""
    caplog.set_level(logging.INFO, logger="mahavishnu.pools.manager")
    with _with_policy(["beta"]):
        result = await _wire_affinity(pool_mgr, "beta")

    assert result["pool_id"] == "pool_b"
    assert _reasons(pool_mgr) == ["affinity"]
    assert "affinity_honored" in caplog.text


@pytest.mark.unit
async def test_wire_affinity_to_an_unlisted_pool_is_refused(
    pool_mgr: PoolManager, caplog: pytest.LogCaptureFixture
) -> None:
    """A pool the operator did not name is refused with the existing reason."""
    with _with_policy(["alpha"]):
        result = await _wire_affinity(pool_mgr, "beta")

    assert result["pool_id"] == "pool_a"
    assert _reasons(pool_mgr) == ["affinity_allowlist_filtered_fallback"]
    assert "affinity_not_in_allowlist" in caplog.text


@pytest.mark.unit
async def test_wire_affinity_with_no_policy_is_unchanged(
    pool_mgr: PoolManager, caplog: pytest.LogCaptureFixture
) -> None:
    """With nothing configured the refusal is the pre-policy one.

    The log line names the setting, because a wire caller has no other
    way to make the pin land and the operator needs to know where to
    look.
    """
    with _with_policy(None):
        result = await _wire_affinity(pool_mgr, "beta")

    assert result["pool_id"] == "pool_a"
    assert _reasons(pool_mgr) == ["affinity_no_caller_allowlist_fallback"]
    assert "affinity_no_caller_allowlist" in caplog.text
    assert "pools.caller_pool_allowlist" in caplog.text


@pytest.mark.unit
async def test_wire_affinity_without_a_named_pool_still_raises(
    pool_mgr: PoolManager,
) -> None:
    """The policy authorizes names; it does not invent one."""
    with (
        _with_policy(["*"]),
        pytest.raises(ValueError, match="pool_affinity required"),
    ):
        await _wire_affinity(pool_mgr, None)


@pytest.mark.unit
async def test_an_in_process_allowlist_is_not_widened_by_the_policy(
    pool_mgr: PoolManager,
) -> None:
    """A caller that declared its own set is judged by that set alone.

    The operator's policy names ``beta``, but the caller said its tasks
    may only go to ``pool_a``; the caller's narrower set wins.
    """
    with _with_policy(["beta"]):
        result = await pool_mgr.route_task(
            task={"prompt": "x"},
            pool_selector=PoolSelector.AFFINITY,
            pool_affinity="pool_b",
            caller_pool_allowlist={"pool_a"},
        )

    assert result["pool_id"] == "pool_a"
    assert _reasons(pool_mgr) == ["affinity_allowlist_filtered_fallback"]


@pytest.mark.unit
async def test_an_in_process_allowlist_is_honoured_without_a_policy(
    pool_mgr: PoolManager,
) -> None:
    """In-process pins keep working when the operator declared nothing."""
    with _with_policy(None):
        result = await pool_mgr.route_task(
            task={"prompt": "x"},
            pool_selector=PoolSelector.AFFINITY,
            pool_affinity="pool_b",
            caller_pool_allowlist={"pool_b"},
        )

    assert result["pool_id"] == "pool_b"
    assert _reasons(pool_mgr) == ["affinity"]


@pytest.mark.unit
async def test_the_policy_does_not_touch_server_chosen_selectors(
    pool_mgr: PoolManager,
) -> None:
    """LEAST_LOADED is the server's choice; a pin policy does not gate it."""
    with _with_policy(["beta"]):
        result = await pool_mgr.route_task(
            task={"prompt": "x"},
            pool_selector=PoolSelector.LEAST_LOADED,
        )

    assert result["pool_id"] == "pool_a"
    assert _reasons(pool_mgr) == ["least_loaded"]
