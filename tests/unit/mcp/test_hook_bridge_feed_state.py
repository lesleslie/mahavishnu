"""Tests for the hook-bridge health feed (``hook_bridge_feed``).

The bridge's ``errors_total`` / ``publish_failures_total`` counters used to
be a permanent no-op: they were looked up on a monitor nothing installed.
These tests pin the production path: the MCP lifespan installs the feed, the
bridge records into it, and ``/health`` reports it.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from mahavishnu import bodai_hook_bridge
from mahavishnu.bodai_hook_bridge import CanonicalEnvelope, _publish
from mahavishnu.mcp.hook_bridge_feed import (
    HOOK_BRIDGE_FEED_NAME,
    HookBridgeFeedState,
    get_hook_bridge_feed_state,
    init_hook_bridge_feed_state,
    reset_hook_bridge_feed_state,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _clean_feed() -> Iterator[None]:
    reset_hook_bridge_feed_state()
    yield
    reset_hook_bridge_feed_state()


def _envelope() -> CanonicalEnvelope:
    return CanonicalEnvelope(
        event="PostToolUse", harness="claude", session_id="s", cwd="/tmp"
    )


def test_feed_name_is_the_one_the_bridge_looks_up() -> None:
    assert HOOK_BRIDGE_FEED_NAME == "hook_bridge_feed"


def test_state_counters_and_as_dict() -> None:
    state = HookBridgeFeedState()
    state.record_cycle()
    state.record_publish_failure()

    body = state.as_dict()
    assert body["feed"] == "hook_bridge_feed"
    assert body["cycles_total"] == 1
    assert body["feed_entities_count"] == 1
    assert body["errors_total"] == 1
    assert body["publish_failures_total"] == 1
    assert "feed_last_updated_timestamp" in body
    # Telemetry, not a gate: failures never flip the verdict.
    assert body["ok"] is True


def test_init_installs_singleton_and_bumps_generation() -> None:
    assert get_hook_bridge_feed_state() is None
    first = init_hook_bridge_feed_state()
    second = init_hook_bridge_feed_state()

    assert get_hook_bridge_feed_state() is second
    assert second.generation == first.generation + 1


def test_failed_publish_increments_the_production_feed() -> None:
    """No injected monitor: the lifespan-installed singleton is used."""
    state = init_hook_bridge_feed_state()
    assert bodai_hook_bridge._health_monitor is None

    with patch(
        "oneiric.adapters.bootstrap.queued_publisher",
        side_effect=RuntimeError("redis down"),
    ):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())

    assert state.errors_total == 1
    assert state.publish_failures_total == 1
    assert state.cycles_total == 0


def test_successful_publish_records_a_cycle_on_the_production_feed() -> None:
    state = init_hook_bridge_feed_state()

    class _Adapter:
        async def publish(self, **_: object) -> None:
            return None

    with patch("oneiric.adapters.bootstrap.queued_publisher", return_value=_Adapter()):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())

    assert state.cycles_total == 1
    assert state.errors_total == 0


def test_publish_without_an_installed_feed_is_a_noop() -> None:
    """A hook process that never started the server must not crash."""
    assert get_hook_bridge_feed_state() is None
    with patch(
        "oneiric.adapters.bootstrap.queued_publisher",
        side_effect=RuntimeError("redis down"),
    ):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())
    assert get_hook_bridge_feed_state() is None


def test_injected_health_monitor_still_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ``_health_monitor`` test hook keeps working and takes precedence."""
    state = init_hook_bridge_feed_state()
    feed = SimpleNamespace(errors_total=0, publish_failures_total=0)
    monitor = SimpleNamespace(
        get_feed=lambda name: feed if name == HOOK_BRIDGE_FEED_NAME else None
    )
    monkeypatch.setattr(bodai_hook_bridge, "_health_monitor", monitor)

    with patch(
        "oneiric.adapters.bootstrap.queued_publisher",
        side_effect=RuntimeError("redis down"),
    ):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())

    assert feed.errors_total == 1
    assert feed.publish_failures_total == 1
    assert state.errors_total == 0


@pytest.mark.asyncio
async def test_collect_component_checks_reports_the_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``/health`` carries ``hook_bridge``: warming up, then the counters."""
    from mahavishnu.mcp.bootstrap import collect_component_checks

    server = SimpleNamespace()
    monkeypatch.setattr("mahavishnu.mcp.eval_feed.get_eval_feed_state", lambda: None)
    monkeypatch.setattr(
        "mahavishnu.mcp.signer_feed.get_signer_feed_state", lambda: None
    )
    monkeypatch.setattr(
        "mahavishnu.plan_index.health.get_plan_index_feed_state", lambda: None
    )

    cold = (await collect_component_checks(server))["hook_bridge"]
    assert cold["status"] == "warming_up"
    assert cold["ok"] is True
    assert cold["source"]

    state = init_hook_bridge_feed_state()
    state.record_publish_failure()
    warm = (await collect_component_checks(server))["hook_bridge"]
    assert warm["errors_total"] == 1
    assert warm["publish_failures_total"] == 1
    assert warm["source"] == cold["source"]


async def _settle() -> None:
    """Let the publish task ``_publish`` scheduled on this loop finish."""
    current = asyncio.current_task()
    pending = [t for t in asyncio.all_tasks() if t is not current]
    await asyncio.gather(*pending, return_exceptions=True)
    # done-callbacks run on the loop iteration after the task completes.
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_background_publish_failure_is_recorded_when_loop_is_running() -> None:
    """In-server path: ``_publish`` only schedules; the failure lands later."""
    state = init_hook_bridge_feed_state()

    class _Adapter:
        async def publish(self, **_: object) -> None:
            raise RuntimeError("redis down")

    with patch("oneiric.adapters.bootstrap.queued_publisher", return_value=_Adapter()):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())
        # Scheduled, not yet run: nothing is counted at the call site.
        assert state.cycles_total == 0
        assert state.errors_total == 0
        await _settle()

    assert state.errors_total == 1
    assert state.publish_failures_total == 1
    assert state.cycles_total == 0


@pytest.mark.asyncio
async def test_background_publish_success_is_recorded_when_loop_is_running() -> None:
    state = init_hook_bridge_feed_state()

    class _Adapter:
        async def publish(self, **_: object) -> None:
            return None

    with patch("oneiric.adapters.bootstrap.queued_publisher", return_value=_Adapter()):
        _publish(channel="bodai.hooks.post-tool-use", envelope=_envelope())
        assert state.cycles_total == 0
        await _settle()

    assert state.cycles_total == 1
    assert state.errors_total == 0
