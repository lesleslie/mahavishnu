"""Tests for PoolConfig (settings) — defaults and bounds for the new
auto_spawn* fields added in Task 1 of the pool-bootstrap plan
(2026-10-09-pool-bootstrap-mcp-tool.md), plus the validated
``auto_spawn_worker_type`` setting added for Plan #9 Task 17.
"""

from __future__ import annotations

from pydantic import ValidationError
import pytest

from mahavishnu.core.config import PoolConfig
from mahavishnu.workers.registry import pool_capable_worker_types


def test_pools_settings_auto_spawn_defaults() -> None:
    """PoolConfig (settings) auto_spawn* fields default to safe off + sensible sizes."""
    settings = PoolConfig()
    assert settings.auto_spawn is False
    assert settings.auto_spawn_type == "mahavishnu"
    assert settings.auto_spawn_min_workers == 1
    assert settings.auto_spawn_max_workers == 3


def test_pools_settings_auto_spawn_min_workers_bounds() -> None:
    """auto_spawn_min_workers rejects values outside [1, 10]."""
    with pytest.raises(ValidationError):
        PoolConfig(auto_spawn_min_workers=0)
    with pytest.raises(ValidationError):
        PoolConfig(auto_spawn_min_workers=11)


def test_pools_settings_auto_spawn_max_workers_bounds() -> None:
    """auto_spawn_max_workers rejects values outside [1, 100]."""
    with pytest.raises(ValidationError):
        PoolConfig(auto_spawn_max_workers=0)
    with pytest.raises(ValidationError):
        PoolConfig(auto_spawn_max_workers=101)


def test_pools_settings_auto_spawn_worker_type_defaults_to_shepherd() -> None:
    """The worker-type setting defaults to the safe post-deprecation substrate.

    The default must stay ``terminal-shepherd`` until the ``terminal-pax``
    canary passes; it must also be a worker the pool layer can route.
    """
    settings = PoolConfig()

    assert settings.auto_spawn_worker_type == "terminal-shepherd"
    assert settings.auto_spawn_worker_type in pool_capable_worker_types()


@pytest.mark.parametrize("worker_type", ["terminal-pax", "terminal-claude"])
def test_pools_settings_auto_spawn_worker_type_accepts_pool_capable(
    worker_type: str,
) -> None:
    """Both opt-in shell substrates pass config-load validation."""
    settings = PoolConfig(auto_spawn_worker_type=worker_type)

    assert settings.auto_spawn_worker_type == worker_type


@pytest.mark.parametrize("worker_type", ["terminal-qwen", "terminal-crow", ""])
def test_pools_settings_auto_spawn_worker_type_rejects_unroutable(
    worker_type: str,
) -> None:
    """An unusable worker type fails at config load, naming the supported set.

    ``terminal-crow`` is registered but NOT pool-capable (it is an ACP
    agent with no shell command), so it must be rejected here too.
    """
    with pytest.raises(ValidationError) as excinfo:
        PoolConfig(auto_spawn_worker_type=worker_type)

    message = str(excinfo.value)
    assert "auto_spawn_worker_type" in message
    for supported in pool_capable_worker_types():
        assert supported in message
