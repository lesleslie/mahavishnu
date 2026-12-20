"""Exception-boundary tests for mahavishnu.core.budget_watchdog.

BLE001 Phase 2: the watchdog's fail-open catches now name the specific
store, usage-source, serialization and OTel span exceptions. These tests
pin that expected failures still degrade (fail-open or logged) and that
programming errors propagate.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from mahavishnu.core.budget import (
    BudgetRecord,
    BudgetSpec,
    BudgetState,
    BudgetUsage,
)
from mahavishnu.core.budget_watchdog import (
    InMemoryBudgetStore,
    WatchdogMetrics,
    run_watchdog_cycle,
)


def _active_record(workflow_id: str = "wf-1") -> BudgetRecord:
    return BudgetRecord(
        workflow_id=workflow_id,
        spec=BudgetSpec(budget_tokens=100),
        state=BudgetState.ACTIVE,
        started_at=datetime.now(UTC),
    )


async def _usage_none(_workflow_id: str) -> BudgetUsage | None:
    return None


class _RaisingAsyncSpan:
    """Async span whose ``__aexit__`` raises ``exc``."""

    def __init__(self, exc: type[Exception]) -> None:
        self._exc = exc

    async def __aexit__(self, *_args: object) -> None:
        raise self._exc("async span close failed")


class _RaisingSyncSpan:
    """Sync span whose ``__exit__`` raises ``exc``."""

    def __init__(self, exc: type[Exception]) -> None:
        self._exc = exc

    def __exit__(self, *_args: object) -> None:
        raise self._exc("sync span close failed")


class _RecordingEmitter:
    """Emitter returning one span-like object for every cycle."""

    def __init__(self, span: object) -> None:
        self._span = span

    def start_span(self, name: str, **attrs: Any) -> Any:
        return self._span

    def increment(self, name: str, **attrs: Any) -> None:
        return None


async def _run_cycle(
    *,
    store: InMemoryBudgetStore | None = None,
    usage_source: Any = _usage_none,
    emitter: Any = None,
    metrics: WatchdogMetrics | None = None,
) -> Any:
    return await run_watchdog_cycle(
        store=store or InMemoryBudgetStore(),
        holder="replica-a",
        lease_ttl_seconds=60,
        usage_source=usage_source,
        emitter=emitter,
        metrics=metrics,
    )


async def test_lease_acquire_expected_error_fails_open() -> None:
    store = InMemoryBudgetStore()
    store.fail_next_op = "lease"
    metrics = WatchdogMetrics()

    result = await _run_cycle(store=store, metrics=metrics)

    assert result.mcp_unavailable is True
    assert result.lease_acquired is False
    assert metrics.skipped_mcp_unavailable == 1


async def test_list_keys_expected_error_fails_open() -> None:
    store = InMemoryBudgetStore()
    store.fail_next_op = "list"
    metrics = WatchdogMetrics()

    result = await _run_cycle(store=store, metrics=metrics)

    assert result.mcp_unavailable is True
    assert metrics.skipped_mcp_unavailable == 1


async def test_usage_source_expected_error_skips_record() -> None:
    store = InMemoryBudgetStore()
    store.seed_record(_active_record())

    async def _broken(_workflow_id: str) -> BudgetUsage | None:
        raise RuntimeError("usage source hiccup")

    result = await _run_cycle(store=store, usage_source=_broken)

    assert result.records_scanned == 1
    assert result.records_transitioned == 0


async def test_put_expected_error_is_logged_and_cycle_continues(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = InMemoryBudgetStore()
    store.seed_record(_active_record())
    store.fail_next_op = "put"

    async def _over_budget(_workflow_id: str) -> BudgetUsage | None:
        return BudgetUsage(tokens_used=150)

    with caplog.at_level("WARNING", logger="mahavishnu.core.budget_watchdog"):
        result = await _run_cycle(store=store, usage_source=_over_budget)

    assert result.records_scanned == 1
    assert result.records_transitioned == 1
    assert "budget.mcp_unavailable persisting wf-1" in caplog.text


async def test_record_serialization_expected_error_is_logged(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = InMemoryBudgetStore()
    store.seed_record(_active_record())

    async def _usage(_workflow_id: str) -> BudgetUsage | None:
        return BudgetUsage(tokens_used=50)

    def _broken_to_dict(_self: BudgetRecord) -> dict[str, Any]:
        raise AttributeError("malformed record")

    monkeypatch.setattr(BudgetRecord, "to_dict", _broken_to_dict)

    with caplog.at_level("WARNING", logger="mahavishnu.core.budget_watchdog"):
        result = await _run_cycle(store=store, usage_source=_usage)

    assert result.records_scanned == 1
    assert result.records_transitioned == 0
    assert "budget.mcp_unavailable persisting wf-1" in caplog.text


async def test_lease_acquire_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = InMemoryBudgetStore()

    async def _raising_acquire(*_args: Any, **_kwargs: Any) -> bool:
        raise KeyError("programming error")

    monkeypatch.setattr(store, "try_acquire_lease", _raising_acquire)

    with pytest.raises(KeyError):
        await _run_cycle(store=store)


async def test_list_keys_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = InMemoryBudgetStore()

    async def _raising_list(_prefix: str) -> list[str]:
        raise KeyError("programming error")

    monkeypatch.setattr(store, "list_keys", _raising_list)

    with pytest.raises(KeyError):
        await _run_cycle(store=store)


async def test_get_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = InMemoryBudgetStore()
    store.seed_record(_active_record())

    async def _raising_get(_key: str) -> dict[str, Any] | None:
        raise KeyError("programming error")

    monkeypatch.setattr(store, "get", _raising_get)

    with pytest.raises(KeyError):
        await _run_cycle(store=store)


async def test_usage_source_unexpected_error_propagates() -> None:
    store = InMemoryBudgetStore()
    store.seed_record(_active_record())

    async def _buggy(_workflow_id: str) -> BudgetUsage | None:
        raise ZeroDivisionError("programming error")

    with pytest.raises(ZeroDivisionError):
        await _run_cycle(store=store, usage_source=_buggy)


async def test_put_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = InMemoryBudgetStore()
    store.seed_record(_active_record())

    async def _usage(_workflow_id: str) -> BudgetUsage | None:
        return BudgetUsage(tokens_used=50)

    async def _raising_put(*_args: Any, **_kwargs: Any) -> Any:
        raise KeyError("programming error")

    monkeypatch.setattr(store, "put", _raising_put)

    with pytest.raises(KeyError):
        await _run_cycle(store=store, usage_source=_usage)


async def test_async_span_close_expected_error_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    emitter = _RecordingEmitter(_RaisingAsyncSpan(RuntimeError))

    with caplog.at_level("DEBUG", logger="mahavishnu.core.budget_watchdog"):
        result = await _run_cycle(emitter=emitter)

    assert result.lease_acquired is True
    assert "budget.otel_aexit_failed" in caplog.text


async def test_sync_span_close_expected_error_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    emitter = _RecordingEmitter(_RaisingSyncSpan(ValueError))

    with caplog.at_level("DEBUG", logger="mahavishnu.core.budget_watchdog"):
        result = await _run_cycle(emitter=emitter)

    assert result.lease_acquired is True
    assert "budget.otel_exit_failed" in caplog.text


async def test_async_span_close_unexpected_error_propagates() -> None:
    emitter = _RecordingEmitter(_RaisingAsyncSpan(KeyError))

    with pytest.raises(KeyError):
        await _run_cycle(emitter=emitter)


async def test_sync_span_close_unexpected_error_propagates() -> None:
    emitter = _RecordingEmitter(_RaisingSyncSpan(KeyError))

    with pytest.raises(KeyError):
        await _run_cycle(emitter=emitter)
