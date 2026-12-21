"""Tests for the raw JSON-RPC crow client's narrowed error boundaries."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from mahavishnu.mcp.crow.raw_jsonrpc import _RawJsonRpcClient

pytestmark = pytest.mark.unit


class _FakeStdout:
    def __init__(self, lines: list[bytes | BaseException]) -> None:
        self._lines = list(lines)

    async def readline(self) -> bytes:
        item = self._lines.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _client_with_stdout(lines: list[bytes | BaseException]) -> _RawJsonRpcClient:
    client = _RawJsonRpcClient(cast("Any", MagicMock()))
    client._process = cast("Any", SimpleNamespace(stdout=_FakeStdout(lines)))
    return client


async def test_read_loop_routes_valid_response() -> None:
    client = _client_with_stdout(
        [
            b'{"jsonrpc": "2.0", "id": 7, "result": {"ok": true}}\n',
            b"",
        ]
    )
    fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
    client._pending[7] = fut

    await client._read_loop()

    assert fut.result() == {"jsonrpc": "2.0", "id": 7, "result": {"ok": True}}


@pytest.mark.parametrize(
    "exc_type", [OSError, ValueError], ids=["os-error", "value-error"]
)
async def test_read_loop_swallows_pipe_errors(
    exc_type: type[Exception], caplog: pytest.LogCaptureFixture
) -> None:
    client = _client_with_stdout([exc_type("pipe failed")])
    with caplog.at_level(logging.WARNING):
        await client._read_loop()
    assert any("reader loop crashed" in r.getMessage() for r in caplog.records)


async def test_read_loop_swallows_non_object_frame(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = _client_with_stdout([b'["not", "an", "object"]\n'])
    with caplog.at_level(logging.WARNING):
        await client._read_loop()
    assert any("reader loop crashed" in r.getMessage() for r in caplog.records)


async def test_read_loop_swallows_unhashable_request_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = _client_with_stdout([b'{"jsonrpc": "2.0", "id": [1], "result": {}}\n'])
    fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
    client._pending[7] = fut
    with caplog.at_level(logging.WARNING):
        await client._read_loop()
    assert any("reader loop crashed" in r.getMessage() for r in caplog.records)
    assert not fut.done()


async def test_read_loop_propagates_unexpected_stdout_error() -> None:
    client = _client_with_stdout([KeyError("bug")])

    with pytest.raises(KeyError):
        await client._read_loop()


@pytest.mark.parametrize(
    "stdin_error", [RuntimeError, OSError], ids=["runtime-error", "os-error"]
)
async def test_aclose_survives_reader_cancel_and_stdin_close_error(
    stdin_error: type[Exception],
) -> None:
    async def _never_ends() -> None:
        await asyncio.sleep(3600)

    reader = asyncio.create_task(_never_ends())
    stdin = Mock()
    stdin.close.side_effect = stdin_error("close failed")
    proc = SimpleNamespace(stdin=stdin, returncode=0, wait=AsyncMock(return_value=0))
    client = _RawJsonRpcClient(cast("Any", MagicMock()))
    client._process = cast("Any", proc)
    client._reader_task = reader

    await client.aclose()

    assert reader.cancelled()
    stdin.close.assert_called_once()
    proc.wait.assert_awaited_once()


async def test_aclose_continues_after_reader_wait_timeout() -> None:
    async def _stubborn() -> None:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            await asyncio.sleep(3600)

    reader = asyncio.create_task(_stubborn())
    await asyncio.sleep(0.01)
    stdin = Mock()
    proc = SimpleNamespace(stdin=stdin, returncode=0, wait=AsyncMock(return_value=0))
    client = _RawJsonRpcClient(cast("Any", MagicMock()))
    client._process = cast("Any", proc)
    client._reader_task = reader

    try:
        await client.aclose()
        stdin.close.assert_called_once()
        proc.wait.assert_awaited_once()
    finally:
        reader.cancel()
        try:
            await reader
        except asyncio.CancelledError:
            pass
