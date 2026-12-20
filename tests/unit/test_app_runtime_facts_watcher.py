"""Focused tests for ``MahavishnuApp.start_runtime_facts_watcher`` boundaries."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Self

import httpx
import pytest

from mahavishnu.core.app import MahavishnuApp


def _bare_app() -> MahavishnuApp:
    """Construct a MahavishnuApp without running the full __init__."""
    return MahavishnuApp.__new__(MahavishnuApp)


class _FakeResponse:
    """Minimal httpx.Response double for the watcher probe/poll calls."""

    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        self._payload = payload or {"result": {"cycles_total": 1}}

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload

    @property
    def text(self) -> str:
        return "{}"


def _install_client(
    monkeypatch: pytest.MonkeyPatch,
    script: list[Any],
) -> list[_ScriptedClient]:
    """Replace ``httpx.AsyncClient`` with a scripted double.

    The script is shared across client instances and consumed in ``post``
    order: the probe posts first, then the background poll loop.
    """
    created: list[_ScriptedClient] = []

    def _factory(*, timeout: float) -> _ScriptedClient:
        client = _ScriptedClient(script, timeout=timeout)
        created.append(client)
        return client

    monkeypatch.setattr("httpx.AsyncClient", _factory)
    return created


class _ScriptedClient:
    """AsyncClient double whose ``post`` outcomes come from a shared script."""

    def __init__(self, script: list[Any], *, timeout: float) -> None:
        self._script = script
        self.timeout = timeout

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def post(self, url: str, *, json: dict[str, Any]) -> Any:
        if not self._script:
            raise AssertionError(f"unexpected post to {url}")
        outcome = self._script.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.mark.asyncio
async def test_probe_http_error_disables_watcher(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A transport failure during the probe degrades to watcher-disabled."""
    app = _bare_app()
    _install_client(monkeypatch, [httpx.ConnectError("oneiric down")])

    with caplog.at_level(logging.WARNING):
        await app.start_runtime_facts_watcher()

    assert app.runtime_facts_watcher is None
    assert "probe failed; reconfigure hook disabled" in caplog.text


@pytest.mark.asyncio
async def test_probe_invalid_url_disables_watcher(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A malformed Oneiric URL disables the watcher instead of crashing boot."""
    app = _bare_app()
    _install_client(monkeypatch, [httpx.InvalidURL("bad endpoint")])

    with caplog.at_level(logging.WARNING):
        await app.start_runtime_facts_watcher()

    assert app.runtime_facts_watcher is None
    assert "probe failed; reconfigure hook disabled" in caplog.text


@pytest.mark.asyncio
async def test_probe_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-HTTP bug during the probe is not swallowed."""
    app = _bare_app()
    _install_client(monkeypatch, [ZeroDivisionError("bug")])

    with pytest.raises(ZeroDivisionError, match="bug"):
        await app.start_runtime_facts_watcher()


@pytest.mark.asyncio
async def test_poll_expected_http_error_continues_to_next_tick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A poll HTTP failure is absorbed inside the tick and the loop sleeps."""
    app = _bare_app()
    _install_client(
        monkeypatch,
        [_FakeResponse(), httpx.ConnectError("poll down")],
    )
    sleeps: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        raise asyncio.CancelledError

    proxy = _AsyncioProxy(sleep=_fake_sleep)
    monkeypatch.setattr("mahavishnu.core.app.asyncio", proxy)

    await app.start_runtime_facts_watcher()
    task = app.runtime_facts_watcher
    assert task is not None
    with pytest.raises(asyncio.CancelledError):
        await task

    assert sleeps == [5.0]


@pytest.mark.asyncio
async def test_poll_malformed_payload_continues_to_next_tick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-numeric ``cycles_total`` is absorbed as an expected poll error."""
    app = _bare_app()
    _install_client(
        monkeypatch,
        [
            _FakeResponse(),
            _FakeResponse({"result": {"cycles_total": "not-an-int"}}),
        ],
    )
    sleeps: list[float] = []

    async def _fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        raise asyncio.CancelledError

    monkeypatch.setattr(
        "mahavishnu.core.app.asyncio",
        _AsyncioProxy(sleep=_fake_sleep),
    )

    await app.start_runtime_facts_watcher()
    task = app.runtime_facts_watcher
    assert task is not None
    with pytest.raises(asyncio.CancelledError):
        await task

    assert sleeps == [5.0]


@pytest.mark.asyncio
async def test_poll_unexpected_error_escapes_tick_to_loop_crash_guard(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An unexpected poll error is not absorbed by the per-tick catch."""
    app = _bare_app()
    _install_client(monkeypatch, [_FakeResponse(), ZeroDivisionError("bug")])

    with caplog.at_level(logging.ERROR):
        await app.start_runtime_facts_watcher()
        task = app.runtime_facts_watcher
        assert task is not None
        await asyncio.wait_for(task, timeout=1.0)

    assert not task.cancelled()
    assert "runtime-facts poll loop crashed" in caplog.text


class _AsyncioProxy:
    """Delegate everything to asyncio except ``sleep``."""

    def __init__(self, *, sleep: Any) -> None:
        self._sleep = sleep

    async def sleep(self, seconds: float) -> None:
        await self._sleep(seconds)

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)
