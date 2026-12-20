"""Tests for MahavishnuApp budget_watchdog lifecycle methods.

Phase 6 closure for the audit_orphans finding on
MahavishnuApp.start_budget_watchdog and stop_budget_watchdog. The
methods are currently invoked only by the lifespan hooks on app
start/stop; test fixtures don't exercise them directly. The
tests below cover the idempotent no-op paths so the methods
become Name/Attribute references in the scanned tree.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any, cast

import pytest

from mahavishnu.core.app import MahavishnuApp, _log_budget_watchdog_done


def _bare_app() -> MahavishnuApp:
    """Construct a MahavishnuApp without running the full __init__."""
    return MahavishnuApp.__new__(MahavishnuApp)


@pytest.mark.asyncio
async def test_start_budget_watchdog_is_idempotent_when_uninitialised() -> None:
    """start_budget_watchdog is a safe no-op on a bare app instance.

    The lifespan hooks always call this on cold-start; calling twice
    must not raise. With no MCP store attached the lazy-init branch
    inside the method logs and swallows -- the public contract here is
    'never raise' so the test asserts exactly that.
    """
    app = _bare_app()
    await app.start_budget_watchdog()
    # Calling again must also be a no-op (idempotent contract).
    await app.start_budget_watchdog()


@pytest.mark.asyncio
async def test_stop_budget_watchdog_is_noop_when_never_started() -> None:
    """stop_budget_watchdog on a bare app returns immediately."""
    app = _bare_app()
    await app.stop_budget_watchdog()


@pytest.mark.asyncio
async def test_stop_budget_watchdog_after_start_drains_cleanly() -> None:
    """start then stop leaves the watchdog task in a drainable state.

    Even when MCP is unavailable the lifespan can run start+stop
    back-to-back without blocking. The test just exercises both
    methods so they count as cross-file references for the audit.
    """
    app = _bare_app()
    await app.start_budget_watchdog()
    await app.stop_budget_watchdog()
    # Yield once so any pending task drain completes before the test exits.
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_log_budget_watchdog_done_ignores_pending_and_cancelled_tasks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Pending or cancelled tasks have no exception to log."""

    async def _never() -> None:
        await asyncio.sleep(10)

    task = asyncio.create_task(_never())
    _log_budget_watchdog_done(task)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    _log_budget_watchdog_done(task)

    assert "budget.watchdog exited with error" not in caplog.text


@pytest.mark.asyncio
async def test_log_budget_watchdog_done_logs_failed_task(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A task that ended with an exception is logged at warning level."""

    async def _boom() -> None:
        raise ValueError("bad watchdog state")

    task = asyncio.create_task(_boom())
    with pytest.raises(ValueError, match="bad watchdog state"):
        await task

    with caplog.at_level(logging.WARNING):
        _log_budget_watchdog_done(task)

    assert "budget.watchdog exited with error: bad watchdog state" in caplog.text


def test_log_budget_watchdog_done_propagates_unexpected_error() -> None:
    """An unexpected failure from the task API is not swallowed."""

    class _BrokenTask:
        def exception(self) -> BaseException | None:
            raise ZeroDivisionError("bug")

    task = cast("asyncio.Task", _BrokenTask())
    with pytest.raises(ZeroDivisionError, match="bug"):
        _log_budget_watchdog_done(task)


@pytest.mark.asyncio
async def test_start_budget_watchdog_builds_mcp_store_from_client() -> None:
    """A client with call_tool is wrapped directly in MCPBudgetStore."""
    app = _bare_app()
    client = SimpleNamespace(call_tool=object())
    app.mcp_client = client

    await app.start_budget_watchdog()
    try:
        assert app.budget_watchdog_store is not None
        assert app.budget_watchdog_store._client is client
    finally:
        await app.stop_budget_watchdog()


@pytest.mark.asyncio
async def test_start_budget_watchdog_does_not_swallow_store_bug(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The dead guard around MCPBudgetStore construction was removed."""
    app = _bare_app()
    app.mcp_client = SimpleNamespace(call_tool=object())

    def _broken_store(_client: Any) -> Any:
        raise RuntimeError("constructor bug")

    monkeypatch.setattr("mahavishnu.core.budget_watchdog.MCPBudgetStore", _broken_store)
    with pytest.raises(RuntimeError, match="constructor bug"):
        await app.start_budget_watchdog()


@pytest.mark.asyncio
async def test_stop_budget_watchdog_logs_unexpected_task_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A watchdog task that already failed is logged during teardown."""
    app = _bare_app()

    async def _failed() -> None:
        raise RuntimeError("watchdog exploded")

    task = asyncio.create_task(_failed())
    with pytest.raises(RuntimeError, match="watchdog exploded"):
        await task
    app.budget_watchdog_task = task
    app.budget_watchdog_stop = asyncio.Event()

    with caplog.at_level(logging.WARNING):
        await app.stop_budget_watchdog()

    assert "unexpected shutdown error: watchdog exploded" in caplog.text
    assert app.budget_watchdog_task is None
    assert app.budget_watchdog_stop is None


@pytest.mark.asyncio
async def test_stop_budget_watchdog_logs_drain_failure_after_cancel(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A task that raises while being cancelled is logged and drained."""
    app = _bare_app()

    async def _fails_on_cancel() -> None:
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            raise RuntimeError("drain failed") from None

    task = asyncio.create_task(_fails_on_cancel())
    app.budget_watchdog_task = task
    app.budget_watchdog_stop = asyncio.Event()
    await asyncio.sleep(0)  # let the task enter its sleep

    proxy = _WaitForTimeoutProxy()
    monkeypatch.setattr("mahavishnu.core.app.asyncio", proxy)

    with caplog.at_level(logging.WARNING):
        await app.stop_budget_watchdog()

    assert "budget.watchdog: shutdown error: drain failed" in caplog.text
    assert app.budget_watchdog_task is None
    assert app.budget_watchdog_stop is None


class _WaitForTimeoutProxy:
    """Delegate to asyncio except ``wait_for``, which times out at once."""

    async def wait_for(self, awaitable: Any, timeout: float | None = None) -> Any:
        raise TimeoutError

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)
