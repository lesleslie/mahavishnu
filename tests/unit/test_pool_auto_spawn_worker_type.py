"""Tests for the validated ``pools.auto_spawn_worker_type`` setting.

Plan #9 Task 17 wants the local default-pool worker to become a *validated
setting* before any cutover to ``terminal-pax``. This module pins the
wiring contract that setting has to satisfy:

- ``PoolManager._resolve_auto_spawn_defaults`` surfaces the configured
  worker type (settings validate it at load time — see
  ``tests/unit/test_core/test_config.py``);
- the empty-registry auto-spawn in ``route_task`` and the SessionStart
  ``mahavishnu_pool_bootstrap`` tool both hand that worker type to the
  local ``mahavishnu`` pool;
- an unreadable settings object, or a configured worker type the pool
  layer cannot route, falls back to ``terminal-shepherd`` with a warning;
- explicit ``worker_type`` arguments and the nonlocal substrates
  (``session-buddy``, ``runpod``) are unchanged.
"""

from __future__ import annotations

import inspect
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from mahavishnu.core.config import MahavishnuSettings
from mahavishnu.core.config import PoolConfig as SettingsPoolConfig
from mahavishnu.mcp.tools.pool_tools import register_pool_tools
from mahavishnu.pools.base import PoolConfig
from mahavishnu.pools.manager import PoolManager, PoolSelector

_MANAGER_LOGGER = "mahavishnu.pools.manager"


def _settings(**pools: Any) -> MahavishnuSettings:
    """Real settings, so the config-load validator runs on every value."""
    return MahavishnuSettings(pools=SettingsPoolConfig(**pools))


class _NoOpMcp:
    """Stand-in for fastmcp.FastMCP — captures registered tool functions."""

    def __init__(self) -> None:
        self._registered: dict[str, Any] = {}

    def tool(self) -> Any:
        def _decorator(fn: Any) -> Any:
            self._registered[fn.__name__] = fn
            return fn

        return _decorator


def _pool_manager_stub(terminal_manager: Any) -> MagicMock:
    """Pool manager stub with an empty registry and a working spawn."""
    pm = MagicMock()
    pm.terminal_manager = terminal_manager
    pm._pools_by_name = {}
    pm.health_check = AsyncMock(return_value={"pools_active": 0})
    pm.spawn_pool = AsyncMock(return_value="pool_test_1")
    return pm


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == _MANAGER_LOGGER and record.levelno >= logging.WARNING
    ]


# =============================================================================
# PoolManager._resolve_auto_spawn_defaults
# =============================================================================


def test_resolve_auto_spawn_defaults_returns_configured_worker_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The resolved defaults carry the configured worker substrate."""
    settings = _settings(
        auto_spawn=True,
        auto_spawn_type="mahavishnu",
        auto_spawn_min_workers=2,
        auto_spawn_max_workers=5,
        auto_spawn_worker_type="terminal-pax",
    )
    monkeypatch.setattr("mahavishnu.core.config.get_settings", lambda: settings)

    result = PoolManager._resolve_auto_spawn_defaults()

    assert result["worker_type"] == "terminal-pax"
    assert result["spawn_type"] == "mahavishnu"
    assert result["min_workers"] == 2
    assert result["max_workers"] == 5


def test_resolve_auto_spawn_defaults_rolls_back_to_shepherd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dropping the setting — or naming shepherd — restores the safe default."""
    unset = _settings()
    monkeypatch.setattr("mahavishnu.core.config.get_settings", lambda: unset)
    assert (
        PoolManager._resolve_auto_spawn_defaults()["worker_type"] == "terminal-shepherd"
    )

    explicit = _settings(auto_spawn_worker_type="terminal-shepherd")
    monkeypatch.setattr("mahavishnu.core.config.get_settings", lambda: explicit)
    assert (
        PoolManager._resolve_auto_spawn_defaults()["worker_type"] == "terminal-shepherd"
    )


def test_resolve_auto_spawn_defaults_settings_failure_falls_back(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An unreadable settings object lands on the safe defaults, with a warning."""

    def _boom() -> Any:
        raise ValueError("bad config")

    monkeypatch.setattr("mahavishnu.core.config.get_settings", _boom)

    with caplog.at_level(logging.WARNING, logger=_MANAGER_LOGGER):
        result = PoolManager._resolve_auto_spawn_defaults()

    assert result["worker_type"] == "terminal-shepherd"
    assert result["spawn_type"] == "mahavishnu"
    assert result["min_workers"] == 1
    assert result["max_workers"] == 3
    assert any("settings unavailable" in message for message in _warnings(caplog))


def test_resolve_auto_spawn_defaults_invalid_worker_type_falls_back(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A settings object that bypassed validation keeps the safe substrate.

    The rest of the configured sizing still resolves — only the worker
    type degrades, and it degrades loudly.
    """
    stub_pools = SimpleNamespace(
        auto_spawn_type="mahavishnu",
        auto_spawn_worker_type="terminal-qwen",
        auto_spawn_min_workers=2,
        auto_spawn_max_workers=4,
    )
    monkeypatch.setattr(
        "mahavishnu.core.config.get_settings",
        lambda: SimpleNamespace(pools=stub_pools),
    )

    with caplog.at_level(logging.WARNING, logger=_MANAGER_LOGGER):
        result = PoolManager._resolve_auto_spawn_defaults()

    assert result["worker_type"] == "terminal-shepherd"
    assert result["spawn_type"] == "mahavishnu"
    assert result["min_workers"] == 2
    assert result["max_workers"] == 4
    assert any("not pool-capable" in message for message in _warnings(caplog))


# =============================================================================
# route_task — empty-registry auto-spawn
# =============================================================================


def _empty_registry_manager(monkeypatch: pytest.MonkeyPatch) -> PoolManager:
    pm = PoolManager(terminal_manager=MagicMock(), message_bus=MagicMock())
    pm._pools = {}  # force the empty-registry path
    monkeypatch.setattr(pm, "spawn_pool", AsyncMock(return_value="mock-pool-id"))
    return pm


async def test_route_task_auto_spawn_uses_configured_worker_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The auto-spawned local pool runs the configured worker substrate."""
    settings = _settings(
        auto_spawn=True,
        auto_spawn_type="mahavishnu",
        auto_spawn_worker_type="terminal-pax",
    )
    monkeypatch.setattr("mahavishnu.core.config.get_settings", lambda: settings)
    pm = _empty_registry_manager(monkeypatch)

    with pytest.raises(Exception):
        # on a stub registry; the spawn call is what this test pins.
        await pm.route_task(
            task={"prompt": "x"},
            pool_selector=PoolSelector.LEAST_LOADED,
            auto_spawn=True,
        )

    pm.spawn_pool.assert_awaited_once()
    spawn_type, config = pm.spawn_pool.call_args.args
    assert spawn_type == "mahavishnu"
    assert isinstance(config, PoolConfig)
    assert config.pool_type == "mahavishnu"
    assert config.worker_type == "terminal-pax"


async def test_route_task_auto_spawn_leaves_nonlocal_substrate_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """session-buddy keeps substrate-fixed sizing and no worker-type override."""
    settings = _settings(
        auto_spawn=True,
        auto_spawn_type="session-buddy",
        auto_spawn_worker_type="terminal-pax",
    )
    monkeypatch.setattr("mahavishnu.core.config.get_settings", lambda: settings)
    pm = _empty_registry_manager(monkeypatch)

    with pytest.raises(Exception):
        await pm.route_task(
            task={"prompt": "x"},
            pool_selector=PoolSelector.LEAST_LOADED,
            auto_spawn=True,
        )

    pm.spawn_pool.assert_awaited_once()
    spawn_type, config = pm.spawn_pool.call_args.args
    assert spawn_type == "session-buddy"
    assert config.pool_type == "session-buddy"
    assert config.min_workers == 1
    assert config.max_workers == 3
    # The runtime PoolConfig default — the configured worker type never
    # reaches a nonlocal substrate.
    assert config.worker_type == "terminal-shepherd"


# =============================================================================
# mahavishnu_pool_bootstrap — SessionStart bootstrap
# =============================================================================


async def test_pool_bootstrap_passes_configured_worker_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SessionStart bootstrap spawns the local pool on the configured worker."""
    settings = _settings(
        auto_spawn_type="mahavishnu",
        auto_spawn_worker_type="terminal-pax",
    )
    monkeypatch.setattr("mahavishnu.core.config.get_settings", lambda: settings)

    mcp = _NoOpMcp()
    pm = _pool_manager_stub(terminal_manager=MagicMock(name="tmux"))
    register_pool_tools(mcp, pm)
    bootstrap = mcp._registered["mahavishnu_pool_bootstrap"]

    result = await bootstrap()

    assert result["status"] == "spawned"
    assert result["worker_type"] == "terminal-pax"
    pm.spawn_pool.assert_awaited_once()
    spawn_type, config = pm.spawn_pool.call_args.args
    assert spawn_type == "mahavishnu"
    assert config.name == "session-start-bootstrap"
    assert config.worker_type == "terminal-pax"


async def test_pool_bootstrap_leaves_nonlocal_substrate_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A session-buddy bootstrap is unaffected by the worker-type setting."""
    settings = _settings(
        auto_spawn_type="session-buddy",
        auto_spawn_worker_type="terminal-pax",
    )
    monkeypatch.setattr("mahavishnu.core.config.get_settings", lambda: settings)

    mcp = _NoOpMcp()
    pm = _pool_manager_stub(terminal_manager=None)
    register_pool_tools(mcp, pm)
    bootstrap = mcp._registered["mahavishnu_pool_bootstrap"]

    result = await bootstrap()

    assert result["status"] == "warning"
    assert "worker_type" not in result
    pm.spawn_pool.assert_awaited_once()
    spawn_type, config = pm.spawn_pool.call_args.args
    assert spawn_type == "session-buddy"
    assert config.worker_type == "terminal-shepherd"


# =============================================================================
# mahavishnu_pool_spawn — the explicit call contract is unchanged
# =============================================================================


async def test_pool_spawn_explicit_worker_type_wins_over_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit worker_type is honoured; the tool's own default is unchanged."""
    settings = _settings(auto_spawn_worker_type="terminal-pax")
    monkeypatch.setattr("mahavishnu.core.config.get_settings", lambda: settings)

    mcp = _NoOpMcp()
    pm = _pool_manager_stub(terminal_manager=MagicMock(name="tmux"))
    register_pool_tools(mcp, pm)
    spawn = mcp._registered["mahavishnu_pool_spawn"]

    result = await spawn(
        name="explicit",
        pool_type="mahavishnu",
        worker_type="terminal-claude",
    )

    assert result["status"] == "spawned"
    _spawn_type, config = pm.spawn_pool.call_args.args
    assert config.worker_type == "terminal-claude"
    assert (
        inspect.signature(spawn).parameters["worker_type"].default
        == "terminal-shepherd"
    )

    rejected = await spawn(
        name="unknown-worker",
        pool_type="mahavishnu",
        worker_type="terminal-qwen",
    )
    assert rejected["status"] == "failed"
    assert "Unknown worker type" in rejected["error"]
