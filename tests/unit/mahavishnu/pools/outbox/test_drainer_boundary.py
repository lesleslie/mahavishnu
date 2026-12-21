"""DuckDB-independent boundary tests for ``MemoryOutboxDrainer``'s sink catch.

The outbox package imports its DuckDB writer at package import time, so the
full drainer suite needs the optional ``duckdb`` dependency. These tests load
the drainer with a minimal stub when DuckDB is absent so the narrowed
``_SINK_ERRORS`` boundary is still covered in a lean dev environment.
"""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from mahavishnu.pools.memory_aggregator import SinkDeliveryError

pytestmark = pytest.mark.unit


class _Row:
    def __init__(self, row_id: int) -> None:
        self.id = row_id
        self.key = f"reflection:{row_id}"
        self.payload = {"text": "x"}
        self.attempts = 0


class _Breaker:
    def can_execute(self) -> bool:
        return True


class _Writer:
    def __init__(self) -> None:
        self.rows = [_Row(1)]
        self.bumped: list[tuple[list[int], str]] = []
        self.failed: list[tuple[list[int], str]] = []

    async def pending_count(self) -> int:
        return len(self.rows)

    async def pending_batch(self, limit: int) -> list[_Row]:
        return list(self.rows[:limit])

    async def _bump_attempts(self, ids: list[int], error: str) -> None:
        for row in self.rows:
            if row.id in ids:
                row.attempts += 1
        self.bumped.append((ids, error))

    async def mark_failed(self, ids: list[int], error: str) -> None:
        self.failed.append((ids, error))
        self.rows = [row for row in self.rows if row.id not in ids]

    async def mark_drained(self, ids: list[int]) -> None:
        self.rows = [row for row in self.rows if row.id not in ids]


def _load_drainer(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    try:
        import duckdb  # noqa: F401
    except ImportError:
        fake: Any = types.ModuleType("duckdb")

        class _DuckDBError(Exception):
            pass

        fake.Error = _DuckDBError
        monkeypatch.setitem(sys.modules, "duckdb", fake)

    from mahavishnu.pools.outbox.drainer import DrainResult, MemoryOutboxDrainer

    return DrainResult, MemoryOutboxDrainer


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sink_error",
    [RuntimeError("transient"), SinkDeliveryError("no row inserted")],
    ids=["runtime_error", "sink_delivery_error"],
)
async def test_caught_sink_error_leaves_row_pending(
    monkeypatch: pytest.MonkeyPatch, sink_error: Exception
) -> None:
    drain_result, drainer_cls = _load_drainer(monkeypatch)
    writer = _Writer()

    async def sink(key: str, payload: dict[str, object]) -> None:
        raise sink_error

    drainer = drainer_cls(writer, _Breaker(), sink, max_attempts=5)
    result = await drainer.drain_once()

    assert result == drain_result(drained=0, deferred=1, failed=0)
    assert writer.rows[0].attempts == 1
    assert writer.bumped


@pytest.mark.asyncio
async def test_unexpected_sink_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, drainer_cls = _load_drainer(monkeypatch)
    writer = _Writer()

    async def sink(key: str, payload: dict[str, object]) -> None:
        raise ZeroDivisionError("bug")

    drainer = drainer_cls(writer, _Breaker(), sink, max_attempts=5)
    with pytest.raises(ZeroDivisionError, match="bug"):
        await drainer.drain_once()

    assert writer.rows[0].attempts == 0
    assert writer.bumped == []
