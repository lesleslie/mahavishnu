"""Tests for core.resilience — CircuitBreaker, RetryPolicy, retry_async, ResilienceMetrics, ResiliencePatterns."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from functools import partial
import time
from unittest.mock import AsyncMock, Mock, patch

import pytest

from mahavishnu.core.resilience import (
    HEAL_L1_BASE_BACKOFF_SECONDS,
    HEAL_L1_MAX_ATTEMPTS,
    CircuitBreaker,
    CircuitBreakerPolicy,
    CircuitState,
    DependencyProfile,
    ErrorCategory,
    ErrorRecoveryManager,
    RecoveryAction,
    RecoveryStrategy,
    ResilienceMetrics,
    ResiliencePatterns,
    RetryExhaustedError,
    RetryPolicy,
    circuit_breaker,
    retry_async,
)
from mahavishnu.core.self_heal import HealRecordStore

# ---------------------------------------------------------------------------
# RetryPolicy
# ---------------------------------------------------------------------------


class TestRetryPolicy:
    def test_default_values(self):
        p = RetryPolicy()
        assert p.max_attempts == 4
        assert p.initial_delay_seconds == 1.0
        assert p.max_delay_seconds == 30.0
        assert p.backoff_factor == 2.0
        assert p.jitter_ratio == 0.0

    def test_delay_first_attempt(self):
        p = RetryPolicy()
        assert p.delay_for_attempt(1) == 1.0

    def test_delay_exponential_growth(self):
        p = RetryPolicy(initial_delay_seconds=2.0, backoff_factor=3.0)
        assert p.delay_for_attempt(1) == 2.0
        assert p.delay_for_attempt(2) == 6.0
        assert p.delay_for_attempt(3) == 18.0

    def test_delay_capped_at_max(self):
        p = RetryPolicy(
            initial_delay_seconds=10.0, backoff_factor=10.0, max_delay_seconds=50.0
        )
        assert p.delay_for_attempt(1) == 10.0
        assert p.delay_for_attempt(2) == 50.0  # capped
        assert p.delay_for_attempt(3) == 50.0

    def test_delay_with_zero_jitter(self):
        p = RetryPolicy(jitter_ratio=0.0, initial_delay_seconds=10.0)
        assert p.delay_for_attempt(1) == 10.0

    def test_delay_with_jitter_stays_non_negative(self):
        p = RetryPolicy(jitter_ratio=1.0, initial_delay_seconds=1.0)
        for _ in range(100):
            assert p.delay_for_attempt(1) >= 0.0

    def test_delay_for_attempt_zero_clamped(self):
        p = RetryPolicy()
        # attempt 0 → max(0, ...) = 0 * factor^0 = 1.0
        assert p.delay_for_attempt(0) == 1.0

    def test_custom_retryable_exceptions(self):
        p = RetryPolicy(retryable_exceptions=(ValueError, TypeError))
        assert p.retryable_exceptions == (ValueError, TypeError)


# ---------------------------------------------------------------------------
# CircuitBreakerPolicy & DependencyProfile
# ---------------------------------------------------------------------------


class TestCircuitBreakerPolicy:
    def test_defaults(self):
        cbp = CircuitBreakerPolicy()
        assert cbp.failure_threshold == 5
        assert cbp.recovery_timeout_seconds == 60.0
        assert cbp.reset_timeout_seconds == 60.0


class TestDependencyProfile:
    def test_defaults(self):
        dp = DependencyProfile(name="cache")
        assert dp.required is True
        assert isinstance(dp.retry_policy, RetryPolicy)
        assert isinstance(dp.circuit_breaker_policy, CircuitBreakerPolicy)

    def test_custom_policies(self):
        rp = RetryPolicy(max_attempts=10)
        cbp = CircuitBreakerPolicy(failure_threshold=3)
        dp = DependencyProfile(name="db", retry_policy=rp, circuit_breaker_policy=cbp)
        assert dp.retry_policy.max_attempts == 10
        assert dp.circuit_breaker_policy.failure_threshold == 3


# ---------------------------------------------------------------------------
# RetryExhaustedError
# ---------------------------------------------------------------------------


class TestRetryExhaustedError:
    def test_with_exception(self):
        exc = RuntimeError("boom")
        err = RetryExhaustedError(exc, 5)
        assert err.last_exception is exc
        assert err.attempts == 5
        assert "boom" in str(err)

    def test_with_none_exception(self):
        err = RetryExhaustedError(None, 3)
        assert err.last_exception is None
        assert err.attempts == 3
        assert "Retry exhausted" in str(err)


# ---------------------------------------------------------------------------
# CircuitBreaker — state transitions
# ---------------------------------------------------------------------------


class TestCircuitBreaker:
    def test_initial_state_closed(self):
        cb = CircuitBreaker()
        assert cb.state == CircuitState.CLOSED
        assert cb.failure_count == 0

    def test_record_failure_increments_count(self):
        cb = CircuitBreaker(threshold=5)
        for _ in range(3):
            cb.record_failure()
        assert cb.failure_count == 3
        assert cb.state == CircuitState.CLOSED

    def test_opens_after_threshold(self):
        cb = CircuitBreaker(threshold=3)
        for _ in range(2):
            cb.record_failure()
        assert cb.state == CircuitState.CLOSED
        cb.record_failure()
        assert cb.state == CircuitState.OPEN

    def test_record_success_resets_count(self):
        cb = CircuitBreaker(threshold=5)
        cb.record_failure()
        cb.record_failure()
        cb.record_success()
        assert cb.failure_count == 0
        assert cb.state == CircuitState.CLOSED

    def test_record_success_in_half_open_transitions_to_closed(self):
        cb = CircuitBreaker(threshold=1, timeout=0)
        cb.record_failure()  # opens
        assert cb.state == CircuitState.OPEN
        cb.allow_request()  # transitions to half-open
        cb.record_success()
        assert cb.state == CircuitState.CLOSED

    def test_record_failure_in_half_open_reopens(self):
        cb = CircuitBreaker(threshold=1)
        cb.record_failure()  # opens
        cb.allow_request()  # half-open
        cb.record_failure()  # should reopen
        assert cb.state == CircuitState.OPEN

    def test_last_failure_time_set(self):
        cb = CircuitBreaker()
        cb.record_failure()
        assert cb.last_failure_time is not None
        assert isinstance(cb.last_failure_time, datetime)


# ---------------------------------------------------------------------------
# CircuitBreaker — allow_request
# ---------------------------------------------------------------------------


class TestCircuitBreakerAllowRequest:
    def test_closed_allows(self):
        cb = CircuitBreaker()
        assert cb.allow_request() is True

    def test_open_blocks(self):
        cb = CircuitBreaker(threshold=1, timeout=60)
        cb.record_failure()
        assert cb.state == CircuitState.OPEN
        assert cb.allow_request() is False

    def test_open_transitions_to_half_open_after_timeout(self):
        cb = CircuitBreaker(threshold=1, timeout=0)
        cb.record_failure()  # opens
        assert cb.allow_request() is True  # timeout=0, immediate half-open
        assert cb.state == CircuitState.HALF_OPEN

    def test_open_no_last_failure_time_blocks(self):
        cb = CircuitBreaker(threshold=1, timeout=0)
        cb.state = CircuitState.OPEN
        cb.last_failure_time = None
        assert cb.allow_request() is False

    def test_half_open_allows(self):
        cb = CircuitBreaker(threshold=1, timeout=0)
        cb.record_failure()
        cb.allow_request()  # half-open
        assert cb.state == CircuitState.HALF_OPEN
        assert cb.allow_request() is True

    def test_zero_timeout_always_allows(self):
        cb = CircuitBreaker(threshold=1, timeout=0)
        cb.record_failure()
        assert cb.state == CircuitState.OPEN
        assert cb.allow_request() is True  # timeout=0


# ---------------------------------------------------------------------------
# CircuitBreaker — async call
# ---------------------------------------------------------------------------


class TestCircuitBreakerCall:
    @pytest.mark.asyncio
    async def test_call_success(self):
        cb = CircuitBreaker(threshold=3)

        async def ok():
            return "result"

        result = await cb.call(ok)
        assert result == "result"
        assert cb.failure_count == 0

    @pytest.mark.asyncio
    async def test_call_records_failure(self):
        cb = CircuitBreaker(threshold=3)

        async def fail():
            raise RuntimeError("err")

        with pytest.raises(RuntimeError):
            await cb.call(fail)
        assert cb.failure_count == 1

    @pytest.mark.asyncio
    async def test_call_blocked_when_open(self):
        cb = CircuitBreaker(threshold=1, timeout=60)
        cb.record_failure()

        async def ok():
            return "result"

        with pytest.raises(Exception, match="open"):
            await cb.call(ok)

    @pytest.mark.asyncio
    async def test_call_works_with_sync_function(self):
        cb = CircuitBreaker(threshold=3)

        def sync_ok():
            return "sync_result"

        result = await cb.call(sync_ok)
        assert result == "sync_result"
        assert cb.failure_count == 0

    @pytest.mark.asyncio
    async def test_call_sync_failure_records(self):
        cb = CircuitBreaker(threshold=3)

        def sync_fail():
            raise ValueError("v")

        with pytest.raises(ValueError):
            await cb.call(sync_fail)
        assert cb.failure_count == 1


# ---------------------------------------------------------------------------
# CircuitBreaker — sync call_sync
# ---------------------------------------------------------------------------


class TestCircuitBreakerCallSync:
    def test_call_sync_success(self):
        cb = CircuitBreaker(threshold=3)
        assert cb.call_sync(lambda: "ok") == "ok"
        assert cb.failure_count == 0

    def test_call_sync_records_failure(self):
        cb = CircuitBreaker(threshold=3)
        with pytest.raises(RuntimeError):
            cb.call_sync(lambda: (_ for _ in ()).throw(RuntimeError("err")))
        assert cb.failure_count == 1

    def test_call_sync_blocked_when_open(self):
        cb = CircuitBreaker(threshold=1, timeout=60)
        cb.record_failure()
        with pytest.raises(Exception, match="open"):
            cb.call_sync(lambda: "nope")


# ---------------------------------------------------------------------------
# circuit_breaker decorator
# ---------------------------------------------------------------------------


class TestCircuitBreakerDecorator:
    @pytest.mark.asyncio
    async def test_async_function_decorator(self):
        @circuit_breaker(threshold=3)
        async def flaky(n):
            if n < 0:
                raise RuntimeError("neg")
            return n

        result = await flaky(5)
        assert result == 5

    @pytest.mark.asyncio
    async def test_async_function_opens(self):
        call_count = 0

        @circuit_breaker(threshold=2)
        async def fail():
            nonlocal call_count
            call_count += 1
            raise RuntimeError("fail")

        for _ in range(2):
            with pytest.raises(RuntimeError):
                await fail()
        # Now it should be open
        with pytest.raises(Exception, match="open"):
            await fail()

    def test_sync_function_decorator(self):
        @circuit_breaker(threshold=3)
        def ok():
            return 42

        assert ok() == 42

    def test_sync_function_opens(self):
        call_count = 0

        @circuit_breaker(threshold=2)
        def fail():
            nonlocal call_count
            call_count += 1
            raise RuntimeError("fail")

        for _ in range(2):
            with pytest.raises(RuntimeError):
                fail()
        with pytest.raises(Exception, match="open"):
            fail()


# ---------------------------------------------------------------------------
# ResilienceMetrics
# ---------------------------------------------------------------------------


class TestResilienceMetrics:
    def test_record_retry_attempt_no_prometheus(self):
        metrics = ResilienceMetrics()
        metrics._enabled = False  # simulate no prometheus
        metrics.record_retry_attempt("dep", "op", "success")  # no error

    def test_record_retry_amplification_no_prometheus(self):
        metrics = ResilienceMetrics()
        metrics._enabled = False
        metrics.record_retry_amplification("dep", 3)  # no error

    def test_record_circuit_transition_no_prometheus(self):
        metrics = ResilienceMetrics()
        metrics._enabled = False
        metrics.record_circuit_transition("dep", "closed", "open")  # no error


# ---------------------------------------------------------------------------
# retry_async
# ---------------------------------------------------------------------------


class TestRetryAsync:
    @pytest.mark.asyncio
    async def test_success_first_try(self):
        async def ok():
            return "done"

        result, attempts = await retry_async(ok)
        assert result == "done"
        assert attempts == 1

    @pytest.mark.asyncio
    async def test_success_after_retries(self):
        count = 0

        async def flaky():
            nonlocal count
            count += 1
            if count < 3:
                raise ConnectionError("temp")
            return "ok"

        result, attempts = await retry_async(flaky)
        assert result == "ok"
        assert attempts == 3

    @pytest.mark.asyncio
    async def test_exhausted_raises(self):
        async def always_fail():
            raise ConnectionError("nope")

        with pytest.raises(RetryExhaustedError) as exc_info:
            await retry_async(always_fail, policy=RetryPolicy(max_attempts=2))
        assert exc_info.value.attempts == 2
        assert exc_info.value.last_exception is not None

    @pytest.mark.asyncio
    async def test_custom_retry_policy(self):
        policy = RetryPolicy(max_attempts=5, initial_delay_seconds=0.01)
        count = 0

        async def flaky():
            nonlocal count
            count += 1
            if count < 4:
                raise ConnectionError("temp")

        _result, attempts = await retry_async(flaky, policy=policy)
        assert attempts == 4

    @pytest.mark.asyncio
    async def test_cancelled_error_propagates(self):
        async def cancel():
            raise asyncio.CancelledError()

        with pytest.raises(asyncio.CancelledError):
            await retry_async(cancel)

    @pytest.mark.asyncio
    async def test_non_retryable_exception_not_retried(self):
        async def fail():
            raise ValueError("not retryable")

        policy = RetryPolicy(max_attempts=3, retryable_exceptions=(ConnectionError,))

        # retry_async lets non-retryable exceptions propagate directly
        with pytest.raises(ValueError, match="not retryable"):
            await retry_async(fail, policy=policy)

    @pytest.mark.asyncio
    async def test_args_and_kwargs_passed(self):
        async def add(a, b, c=0):
            return a + b + c

        result, attempts = await retry_async(add, 1, 2, c=3)
        assert result == 6
        assert attempts == 1


# ---------------------------------------------------------------------------
# ErrorRecoveryManager — additional coverage
# ---------------------------------------------------------------------------


def _mock_app():
    """Create a mock app suitable for ErrorRecoveryManager tests."""
    app = Mock()
    app.observability = Mock()
    app.opensearch_integration = AsyncMock()
    app.workflow_state_manager = AsyncMock()
    return app


class TestErrorRecoveryManagerFallback:
    @pytest.mark.asyncio
    async def test_fallback_strategy_executes_fallback(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)

        async def always_fail():
            raise MemoryError("oom")

        result = await mgr.execute_with_resilience(always_fail)
        # RESOURCE error → FALLBACK strategy → _resource_fallback
        assert result["success"] is True  # fallback returns success
        assert result["recovered"] is True
        assert result["result"]["status"] == "fallback_executed"

    @pytest.mark.asyncio
    async def test_fallback_failure_returns_false(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)

        # Override the fallback to fail
        async def bad_fallback(*args, **kwargs):
            raise MemoryError("still oom")

        mgr.recovery_actions["RESOURCE"] = RecoveryAction(
            strategy=RecoveryStrategy.FALLBACK,
            category=ErrorCategory.RESOURCE,
            fallback_function=bad_fallback,
        )

        async def always_fail():
            raise MemoryError("oom")

        result = await mgr.execute_with_resilience(always_fail)
        assert result["success"] is False
        assert result["recovered"] is False


class TestErrorRecoveryManagerNotify:
    @pytest.mark.asyncio
    async def test_notify_strategy(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)

        # Override a category to use NOTIFY strategy
        mgr.recovery_actions["PERMANENT"] = RecoveryAction(
            strategy=RecoveryStrategy.NOTIFY,
            category=ErrorCategory.PERMANENT,
            notify_on_failure=True,
        )

        async def permanent_fail():
            raise RuntimeError("hard fail")

        result = await mgr.execute_with_resilience(permanent_fail)
        assert result["success"] is False
        assert result["recovered"] is False


class TestErrorRecoveryManagerHeal:
    @pytest.mark.asyncio
    async def test_heal_workflow_success(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf1",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                },
            ]
        )
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        app.workflow_state_manager.update = AsyncMock()

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert result["found"] == 1
        assert result["healed"] == 1
        app.execute_workflow.assert_awaited_once()
        app.workflow_state_manager.update.assert_awaited_once()
        update_kwargs = app.workflow_state_manager.update.await_args.kwargs
        assert update_kwargs["status"] == "completed"
        assert update_kwargs["healed_from_failure"] is True

    @pytest.mark.asyncio
    async def test_monitor_heals_dlq_tasks_and_returns_counts(self):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="dlq_1",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert result["found"] == 1
        assert result["healed"] == 1
        assert result["truncated"] is False
        assert result["remaining"] == 0
        assert result["dlq_tasks"] == {
            "found": 1,
            "healed": 1,
            "pending": 1,
            "skipped": {},
            "remaining": 0,
            "found_ids": ["dlq_1"],
            "healed_ids": ["dlq_1"],
        }
        assert await dlq.list_tasks(status=DeadLetterStatus.PENDING) == []
        app.execute_workflow.assert_awaited_once()
        assert app.execute_workflow.await_args.args[1] == "prefect"
        assert app.execute_workflow.await_args.kwargs["enqueue_on_failure"] is False
        app.workflow_state_manager.update.assert_awaited_once()
        actions = [
            call.kwargs["attributes"]["action"]
            for call in app.opensearch_integration.log_workflow_update.await_args_list
            if call.kwargs.get("status") == "recovery_action"
        ]
        assert "dlq_task_healed" in actions

    @staticmethod
    async def _claim_crashed_task(state_path, task_id: str):
        from mahavishnu.core.dead_letter_queue import DeadLetterQueue

        crashed = DeadLetterQueue(state_path=state_path)
        async with crashed._lock:
            await crashed._refresh_state_locked()
            index = crashed._find_task_index_locked(task_id)
            assert index is not None
            claimed, _reason = await crashed._claim_for_retry_locked(
                crashed._queue[index]
            )
            assert claimed is not None

    @pytest.mark.asyncio
    async def test_monitor_reclaims_stale_retrying_claim(self, tmp_path):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        state_path = tmp_path / "tasks.json"
        producer = DeadLetterQueue(state_path=state_path)
        await producer.enqueue(
            task_id="dlq_crashed",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        await self._claim_crashed_task(state_path, "dlq_crashed")

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        app.dlq = DeadLetterQueue(state_path=state_path, claim_stale_after_seconds=0.0)

        result = await ErrorRecoveryManager(app).monitor_and_heal_workflows()

        assert result["dlq_tasks"]["found"] == 1
        assert result["dlq_tasks"]["healed"] == 1
        assert result["dlq_tasks"]["found_ids"] == ["dlq_crashed"]
        app.execute_workflow.assert_awaited_once()
        reader = DeadLetterQueue(state_path=state_path)
        assert await reader.list_tasks(status=DeadLetterStatus.RETRYING) == []
        assert await reader.list_tasks() == []

    @pytest.mark.asyncio
    async def test_monitor_leaves_fresh_retrying_claim_in_flight(self, tmp_path):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        state_path = tmp_path / "tasks.json"
        producer = DeadLetterQueue(state_path=state_path)
        await producer.enqueue(
            task_id="dlq_in_flight",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        await self._claim_crashed_task(state_path, "dlq_in_flight")

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        app.dlq = DeadLetterQueue(state_path=state_path)

        result = await ErrorRecoveryManager(app).monitor_and_heal_workflows()

        assert result["dlq_tasks"]["found"] == 0
        assert result["dlq_tasks"]["healed"] == 0
        app.execute_workflow.assert_not_awaited()
        reader = DeadLetterQueue(state_path=state_path)
        still_claimed = await reader.list_tasks(status=DeadLetterStatus.RETRYING)
        assert [task.task_id for task in still_claimed] == ["dlq_in_flight"]

    @pytest.mark.asyncio
    async def test_monitor_skips_dlq_task_in_backoff(self):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="dlq_backoff",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            adapter="prefect",
        )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert result["dlq_tasks"] == {
            "found": 0,
            "healed": 0,
            "pending": 1,
            "skipped": {"backoff": 1},
            "remaining": 0,
            "found_ids": [],
            "healed_ids": [],
        }
        assert result["found"] == 0
        assert result["truncated"] is False
        app.execute_workflow.assert_not_awaited()
        pending = await dlq.list_tasks(status=DeadLetterStatus.PENDING)
        assert [task.task_id for task in pending] == ["dlq_backoff"]

    @pytest.mark.asyncio
    async def test_monitor_caps_exhausted_dlq_task(self):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.execute_workflow = AsyncMock(side_effect=RuntimeError("poison"))
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="dlq_poison",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            max_retries=1,
            adapter="prefect",
        )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        first = await mgr.monitor_and_heal_workflows()
        second = await mgr.monitor_and_heal_workflows()

        assert first["healed"] == 0
        assert second["dlq_tasks"]["found"] == 0
        # The DLQ owns the retry cap: one execution per retry_task attempt,
        # even though the single attempt is wrapped in the self-heal protocol.
        assert app.execute_workflow.await_count == 1
        exhausted = await dlq.list_tasks(status=DeadLetterStatus.EXHAUSTED)
        assert [task.task_id for task in exhausted] == ["dlq_poison"]

    @pytest.mark.asyncio
    async def test_monitor_does_not_guess_missing_dlq_adapter(self):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="dlq_no_adapter",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
        )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert "adapter" in result["errors"][0]["error"]
        app.execute_workflow.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_monitor_bounds_dlq_drain(self):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue()
        for index in range(3):
            await dlq.enqueue(
                task_id=f"dlq_{index}",
                task={"type": "test"},
                repos=["/repo1"],
                error="boom",
                retry_policy=DLQRetryPolicy.IMMEDIATE,
                adapter="prefect",
            )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows(max_dlq_tasks=2)

        assert result["dlq_tasks"] == {
            "found": 3,
            "healed": 2,
            "pending": 3,
            "skipped": {},
            "remaining": 1,
            "found_ids": ["dlq_0", "dlq_1", "dlq_2"],
            "healed_ids": ["dlq_0", "dlq_1"],
        }
        assert result["remaining"] == 1
        assert result["truncated"] is True
        assert app.execute_workflow.await_count == 2
        assert len(await dlq.list_tasks()) == 1

        result = await mgr.monitor_and_heal_workflows(max_seconds=0.0)
        assert result["healed"] == 0
        assert result["dlq_tasks"]["remaining"] == 1
        assert result["truncated"] is True
        assert app.execute_workflow.await_count == 2

    @pytest.mark.asyncio
    async def test_monitor_caps_failed_workflows(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": f"wf{index}",
                    "task": {"adapter": "prefect", "id": f"t{index}"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
                for index in range(3)
            ]
        )
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        app.workflow_state_manager.update = AsyncMock()

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows(max_workflows=2)

        assert result["workflows"] == {
            "found": 3,
            "healed": 2,
            "pending": 3,
            "deferred_to_dlq": 0,
            "remaining": 1,
            "found_ids": ["wf0", "wf1", "wf2"],
            "healed_ids": ["wf0", "wf1"],
        }
        assert result["found"] == 3
        assert result["healed"] == 2
        assert result["remaining"] == 1
        assert result["truncated"] is True
        assert app.execute_workflow.await_count == 2
        assert app.workflow_state_manager.update.await_count == 2

    @pytest.mark.asyncio
    async def test_monitor_heals_failed_workflows_past_fifty(self, tmp_path):
        """Every FAILED workflow is seen; leftover work is reported honestly."""
        import json

        from mahavishnu.core.status import WorkflowStatus
        from mahavishnu.core.workflow.state import StateManager

        state_dir = tmp_path / "workflow_state"
        state_dir.mkdir(parents=True)
        records = {
            f"wf_{index:02d}": {
                "workflow_id": f"wf_{index:02d}",
                "id": f"wf_{index:02d}",
                "status": WorkflowStatus.FAILED.value,
                "task": {"adapter": "prefect", "id": f"t{index}"},
                "repos": ["/repo1"],
                "errors": [],
            }
            for index in range(55)
        }
        (state_dir / "workflows.json").write_text(json.dumps(records), encoding="utf-8")
        app = _mock_app()
        app.workflow_state_manager = StateManager(state_dir=state_dir)
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows(max_workflows=1)

        assert result["workflows"]["pending"] == 55
        assert result["workflows"]["found"] == 55
        assert len(result["workflows"]["found_ids"]) == 55
        assert result["workflows"]["healed"] == 1
        assert result["workflows"]["remaining"] == 54
        assert result["remaining"] == 54
        assert result["truncated"] is True

    @pytest.mark.asyncio
    async def test_monitor_workflow_loop_stops_at_deadline(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf1",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
            ]
        )
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        app.workflow_state_manager.update = AsyncMock()

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows(max_seconds=0.0)

        assert result["workflows"] == {
            "found": 1,
            "healed": 0,
            "pending": 1,
            "deferred_to_dlq": 0,
            "remaining": 1,
            "found_ids": ["wf1"],
            "healed_ids": [],
        }
        assert result["healed"] == 0
        assert result["remaining"] == 1
        assert result["truncated"] is True
        app.execute_workflow.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_heal_workflow_too_many_errors(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf1",
                    "errors": ["e"] * 6,
                    "task": {"adapter": "prefect"},
                    "repos": ["/r"],
                },
            ]
        )

        mgr = ErrorRecoveryManager(app)
        await mgr.monitor_and_heal_workflows()
        app.execute_workflow.assert_not_called()  # skipped

    @pytest.mark.asyncio
    async def test_heal_workflow_missing_task(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {"id": "wf1", "errors": [], "task": {}, "repos": []},
            ]
        )

        mgr = ErrorRecoveryManager(app)
        await mgr.monitor_and_heal_workflows()
        app.execute_workflow.assert_not_called()

    @pytest.mark.asyncio
    async def test_monitor_and_heal_graceful_error(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            side_effect=RuntimeError("db down")
        )

        mgr = ErrorRecoveryManager(app)
        await mgr.monitor_and_heal_workflows()  # no exception

    @pytest.mark.asyncio
    async def test_heal_workflow_does_not_reenqueue_on_failure(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf1",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
            ]
        )
        app.execute_workflow = AsyncMock(side_effect=RuntimeError("boom"))
        app.workflow_state_manager.update = AsyncMock()

        mgr = ErrorRecoveryManager(app)
        await mgr.monitor_and_heal_workflows()

        assert app.execute_workflow.await_count >= 1
        assert all(
            call.kwargs["enqueue_on_failure"] is False
            for call in app.execute_workflow.await_args_list
        )

    @pytest.mark.asyncio
    async def test_failed_workflow_with_pending_dlq_task_healed_once(self):
        from mahavishnu.core.dead_letter_queue import DeadLetterQueue
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf_shared",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
            ]
        )
        app.workflow_state_manager.get = AsyncMock(return_value={"retry_count": 2})
        app.workflow_state_manager.update = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="wf_shared",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert app.execute_workflow.await_count == 1
        assert result["workflows"]["pending"] == 1
        assert result["workflows"]["found"] == 0
        assert result["workflows"]["healed"] == 0
        assert result["workflows"]["deferred_to_dlq"] == 1
        assert result["dlq_tasks"]["healed"] == 1
        app.workflow_state_manager.update.assert_awaited_once()
        update_kwargs = app.workflow_state_manager.update.await_args.kwargs
        assert update_kwargs["workflow_id"] == "wf_shared"
        assert update_kwargs["status"] == "completed"
        assert update_kwargs["retry_count"] == 3

    @pytest.mark.asyncio
    async def test_dlq_skip_reason_policy_never_reported(self):
        from mahavishnu.core.dead_letter_queue import DeadLetterQueue
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="dlq_never",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.NEVER,
            adapter="prefect",
        )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert result["dlq_tasks"] == {
            "found": 0,
            "healed": 0,
            "pending": 1,
            "skipped": {"policy_never": 1},
            "remaining": 0,
            "found_ids": [],
            "healed_ids": [],
        }
        app.execute_workflow.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_deadline_stops_new_workflow_starts_not_in_flight(
        self,
    ):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": f"wf{index}",
                    "task": {"adapter": "prefect", "id": f"t{index}"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
                for index in range(2)
            ]
        )
        app.workflow_state_manager.update = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})

        async def _slow_success(*args, **kwargs):
            await asyncio.sleep(0.3)
            return {"success": True}

        mgr = ErrorRecoveryManager(app)
        started = time.monotonic()
        with patch.object(
            ErrorRecoveryManager,
            "execute_with_resilience",
            new=AsyncMock(side_effect=_slow_success),
        ) as execute:
            result = await mgr.monitor_and_heal_workflows(max_seconds=0.1)
        elapsed = time.monotonic() - started

        # The in-flight heal finishes rather than being cancelled, and the
        # deadline stops the second workflow from starting.
        assert elapsed >= 0.3
        assert execute.await_count == 1
        assert result["healed"] == 1
        assert result["workflows"]["healed_ids"] == ["wf0"]
        assert result["workflows"]["remaining"] == 1
        assert result["truncated"] is True
        assert result["errors"] == []

    @pytest.mark.asyncio
    async def test_deadline_stops_new_dlq_starts_not_in_flight(self, tmp_path):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        started = asyncio.Event()

        async def _slow_success(*args, **kwargs):
            started.set()
            await asyncio.sleep(0.3)
            return {"status": "ok"}

        app.execute_workflow = AsyncMock(side_effect=_slow_success)
        dlq = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        for index in range(2):
            await dlq.enqueue(
                task_id=f"dlq_slow_{index}",
                task={"type": "test"},
                repos=["/repo1"],
                error="boom",
                retry_policy=DLQRetryPolicy.IMMEDIATE,
                adapter="prefect",
            )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        begin = time.monotonic()
        result = await mgr.monitor_and_heal_workflows(max_seconds=0.1)
        elapsed = time.monotonic() - begin

        assert elapsed >= 0.3
        assert started.is_set()
        assert app.execute_workflow.await_count == 1
        assert result["healed"] == 1
        assert result["dlq_tasks"]["healed_ids"] == ["dlq_slow_0"]
        assert result["dlq_tasks"]["remaining"] == 1
        assert result["truncated"] is True
        assert result["errors"] == []
        pending = await dlq.list_tasks(status=DeadLetterStatus.PENDING)
        assert [task.task_id for task in pending] == ["dlq_slow_1"]

    @pytest.mark.asyncio
    async def test_monitor_second_healer_skips_claimed_dlq_task(self, tmp_path):
        from mahavishnu.core.dead_letter_queue import DeadLetterQueue
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        state_path = tmp_path / "tasks.json"
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        started = asyncio.Event()
        release = asyncio.Event()

        async def _held(*args, **kwargs):
            started.set()
            await release.wait()
            return {"status": "ok"}

        app.execute_workflow = AsyncMock(side_effect=_held)
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="dlq_shared",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq

        first = asyncio.create_task(
            ErrorRecoveryManager(app).monitor_and_heal_workflows()
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)

        second_dlq = DeadLetterQueue(state_path=state_path)
        second_callback = AsyncMock(return_value={"status": "ok"})
        skipped = await second_dlq.retry_task("dlq_shared", callback=second_callback)
        assert skipped["skipped"] is True
        assert skipped["reason"] == "in_flight"
        second_callback.assert_not_awaited()

        app2 = _mock_app()
        app2.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app2.execute_workflow = AsyncMock(return_value={"status": "ok"})
        app2.dlq = second_dlq
        second_result = await ErrorRecoveryManager(app2).monitor_and_heal_workflows()
        assert second_result["dlq_tasks"]["pending"] == 0
        assert second_result["dlq_tasks"]["found"] == 0
        app2.execute_workflow.assert_not_awaited()

        release.set()
        first_result = await asyncio.wait_for(first, timeout=2.0)
        assert first_result["dlq_tasks"]["healed"] == 1
        assert app.execute_workflow.await_count == 1

    @pytest.mark.asyncio
    async def test_monitor_defers_workflow_with_exhausted_dlq_task(self):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf_exhausted",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
            ]
        )
        app.workflow_state_manager.update = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="wf_exhausted",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            max_retries=0,
            adapter="prefect",
        )
        app.dlq = dlq
        capped = await dlq.retry_task("wf_exhausted", callback=AsyncMock())
        assert capped["reason"] == "exhausted"
        assert [
            task.task_id
            for task in await dlq.list_tasks(status=DeadLetterStatus.EXHAUSTED)
        ] == ["wf_exhausted"]

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert result["workflows"]["pending"] == 1
        assert result["workflows"]["found"] == 0
        assert result["workflows"]["deferred_to_dlq"] == 1
        assert result["healed"] == 0
        app.execute_workflow.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_heal_failure_is_recorded_on_workflow(self):
        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf_fail",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
            ]
        )
        app.workflow_state_manager.update = AsyncMock()
        app.workflow_state_manager.add_error = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})

        mgr = ErrorRecoveryManager(app)
        with patch.object(
            ErrorRecoveryManager,
            "execute_with_resilience",
            new=AsyncMock(return_value={"success": False, "error": "adapter boom"}),
        ):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        app.workflow_state_manager.add_error.assert_awaited_once()
        workflow_id, entry = app.workflow_state_manager.add_error.await_args.args
        assert workflow_id == "wf_fail"
        assert entry["type"] == "heal"
        assert "adapter boom" in entry["error"]

    @pytest.mark.asyncio
    async def test_monitor_second_healer_skips_claimed_workflow(self, tmp_path):
        from mahavishnu.core.workflow.state import StateManager

        state_dir = tmp_path / "workflow_state"
        manager = StateManager(state_dir=state_dir)
        await manager.create("wf_race", {"adapter": "prefect", "id": "t1"}, ["/r"])
        await manager.update("wf_race", status="failed", errors=[])
        started = asyncio.Event()
        release = asyncio.Event()

        async def _held(*args, **kwargs):
            started.set()
            await release.wait()
            return {"success": True}

        app = _mock_app()
        app.workflow_state_manager = manager
        app.observability = None
        app.opensearch_integration = None
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        mgr = ErrorRecoveryManager(app)
        with patch.object(
            ErrorRecoveryManager,
            "execute_with_resilience",
            new=AsyncMock(side_effect=_held),
        ) as execute:
            first = asyncio.create_task(mgr.monitor_and_heal_workflows())
            await asyncio.wait_for(started.wait(), timeout=2.0)

            app2 = _mock_app()
            app2.workflow_state_manager = StateManager(state_dir=state_dir)
            app2.observability = None
            app2.opensearch_integration = None
            app2.execute_workflow = AsyncMock(return_value={"status": "ok"})
            second_result = await ErrorRecoveryManager(
                app2
            ).monitor_and_heal_workflows()

            assert second_result["healed"] == 0
            assert execute.await_count == 1
            app2.execute_workflow.assert_not_awaited()

            release.set()
            first_result = await asyncio.wait_for(first, timeout=2.0)

        assert first_result["healed"] == 1
        updated = await manager.get("wf_race")
        assert updated is not None
        assert updated["status"] == "completed"

    @pytest.mark.asyncio
    async def test_dlq_heal_persist_failure_not_counted_as_healed(self, tmp_path):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        await dlq.enqueue(
            task_id="dlq_unwritten",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq
        dlq.persist_state = AsyncMock(return_value=False)

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert result["dlq_tasks"]["healed"] == 0
        assert result["dlq_tasks"]["healed_ids"] == []
        assert any(
            error.get("source") == "dlq"
            and error.get("error") == "failed to persist dead letter state"
            for error in result["errors"]
        )
        update_kwargs = app.workflow_state_manager.update.await_args.kwargs
        assert update_kwargs["status"] == "completed"
        assert update_kwargs["healed_from_dlq_task_id"] == "dlq_unwritten"
        # The workflow completion is written before the DLQ removal, so a
        # failed persist leaves the claimed task on disk as the blocking
        # record the next pass can complete using the marker.
        reader = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        retrying = await reader.list_tasks(status=DeadLetterStatus.RETRYING)
        assert [task.task_id for task in retrying] == ["dlq_unwritten"]

    @pytest.mark.asyncio
    async def test_heal_mutations_log_recovery_actions(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf_audit",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
            ]
        )
        app.workflow_state_manager.update = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 1
        actions = [
            call.kwargs["attributes"]["action"]
            for call in app.opensearch_integration.log_workflow_update.await_args_list
            if call.kwargs.get("status") == "recovery_action"
        ]
        assert "heal_workflow_completed" in actions

    def test_log_heal_summary_logs_returned_fields(self, caplog):
        import logging

        from mahavishnu.core.resilience import log_heal_summary

        summary = {
            "found": 2,
            "healed": 1,
            "truncated": True,
            "remaining": 1,
            "errors": [{"source": "dlq", "error": "boom"}],
            "dlq_tasks": {"pending": 3, "skipped": {"exhausted": 2}},
        }
        with caplog.at_level("INFO", logger="mahavishnu.core.resilience"):
            log_heal_summary(
                logging.getLogger("mahavishnu.core.resilience"),
                "Heal sweeper pass",
                summary,
            )

        assert "found=2" in caplog.text
        assert "healed=1" in caplog.text
        assert "dlq_pending=3" in caplog.text
        assert "dlq_exhausted_skipped=2" in caplog.text
        assert "reported errors" in caplog.text

    @pytest.mark.asyncio
    async def test_recorded_heal_failures_stop_retrying(self, tmp_path):
        from mahavishnu.core.workflow.state import StateManager

        manager = StateManager(state_dir=tmp_path / "state")
        await manager.create("wf_cap", {"adapter": "prefect", "id": "t1"}, ["/repo1"])
        await manager.update(
            "wf_cap",
            status="failed",
            errors=[{"error": f"e{index}"} for index in range(5)],
        )
        app = _mock_app()
        app.workflow_state_manager = manager
        app.observability = None
        app.opensearch_integration = None
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        failing = AsyncMock(return_value={"success": False, "error": "boom"})
        mgr = ErrorRecoveryManager(app)

        with patch.object(ErrorRecoveryManager, "execute_with_resilience", new=failing):
            first = await mgr.monitor_and_heal_workflows()
            second = await mgr.monitor_and_heal_workflows()

        assert first["healed"] == 0
        assert second["healed"] == 0
        state = await manager.get("wf_cap")
        assert state is not None
        assert len(state["errors"]) == 6
        # "boom" classifies as permanent, so the failed heal is not retried.
        assert failing.await_count == 1

    @pytest.mark.asyncio
    async def test_default_budget_does_not_cancel_realistic_workflow_heal(self):
        from mahavishnu.core.resilience import DEFAULT_HEAL_TIME_BUDGET_SECONDS

        assert DEFAULT_HEAL_TIME_BUDGET_SECONDS >= 60.0
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf_real",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
            ]
        )
        app.workflow_state_manager.update = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        started = asyncio.Event()

        async def _realistic(*args, **kwargs):
            started.set()
            await asyncio.sleep(0.3)
            return {"success": True}

        mgr = ErrorRecoveryManager(app)
        with patch.object(
            ErrorRecoveryManager,
            "execute_with_resilience",
            new=AsyncMock(side_effect=_realistic),
        ):
            result = await mgr.monitor_and_heal_workflows()

        assert started.is_set()
        assert result["healed"] == 1
        assert result["errors"] == []

    @pytest.mark.asyncio
    async def test_default_budget_does_not_cancel_realistic_dlq_task(self):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        started = asyncio.Event()

        async def _realistic(*args, **kwargs):
            started.set()
            await asyncio.sleep(0.3)
            return {"status": "ok"}

        app.execute_workflow = AsyncMock(side_effect=_realistic)
        dlq = DeadLetterQueue()
        await dlq.enqueue(
            task_id="dlq_real",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert started.is_set()
        assert result["healed"] == 1
        assert result["errors"] == []
        assert await dlq.list_tasks(status=DeadLetterStatus.PENDING) == []

    @pytest.mark.asyncio
    async def test_monitor_transitions_pending_exhausted_dlq_task(self, tmp_path):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="dlq_capped",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            max_retries=0,
            adapter="prefect",
        )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert result["found"] == 0
        assert result["healed"] == 0
        assert result["dlq_tasks"] == {
            "found": 0,
            "healed": 0,
            "pending": 1,
            "skipped": {"exhausted": 1},
            "remaining": 0,
            "found_ids": [],
            "healed_ids": [],
        }
        app.execute_workflow.assert_not_awaited()
        assert await dlq.list_tasks(status=DeadLetterStatus.PENDING) == []
        exhausted = await dlq.list_tasks(status=DeadLetterStatus.EXHAUSTED)
        assert [task.task_id for task in exhausted] == ["dlq_capped"]
        reader = DeadLetterQueue(state_path=state_path)
        persisted = await reader.list_tasks(status=DeadLetterStatus.EXHAUSTED)
        assert [task.task_id for task in persisted] == ["dlq_capped"]

    @pytest.mark.asyncio
    async def test_exhausted_transitions_persist_on_cancellation(
        self, tmp_path, monkeypatch
    ):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        state_path = tmp_path / "tasks.json"
        dlq = DeadLetterQueue(state_path=state_path)
        for task_id in ("dlq_first", "dlq_second"):
            await dlq.enqueue(
                task_id=task_id,
                task={"type": "test"},
                repos=["/repo1"],
                error="boom",
                retry_policy=DLQRetryPolicy.IMMEDIATE,
                max_retries=0,
                adapter="prefect",
            )
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.dlq = dlq

        original_retry = dlq.retry_task
        second_call = asyncio.Event()
        calls = 0

        async def _blocking_retry(task_id, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                second_call.set()
                await asyncio.Event().wait()
            return await original_retry(task_id, **kwargs)

        monkeypatch.setattr(dlq, "retry_task", _blocking_retry)
        heal_task = asyncio.create_task(
            ErrorRecoveryManager(app).monitor_and_heal_workflows()
        )
        await asyncio.wait_for(second_call.wait(), timeout=2.0)
        heal_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await heal_task

        reader = DeadLetterQueue(state_path=state_path)
        exhausted = await reader.list_tasks(status=DeadLetterStatus.EXHAUSTED)
        assert [task.task_id for task in exhausted] == ["dlq_first"]
        pending = await reader.list_tasks(status=DeadLetterStatus.PENDING)
        assert [task.task_id for task in pending] == ["dlq_second"]


class TestErrorRecoveryManagerStuckWorkflows:
    @pytest.mark.asyncio
    async def test_stuck_workflow_marked_failed(self):
        app = _mock_app()
        stuck_time = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {"id": "wf_stuck", "updated_at": stuck_time},
            ]
        )
        app.workflow_state_manager.update = AsyncMock()

        mgr = ErrorRecoveryManager(app)
        await mgr._check_stuck_workflows()

        app.workflow_state_manager.update.assert_awaited_once()
        call_kwargs = app.workflow_state_manager.update.call_args[1]
        assert call_kwargs["status"] == "failed"
        assert "timed_out" in call_kwargs

    @pytest.mark.asyncio
    async def test_recent_workflow_not_marked(self):
        app = _mock_app()
        recent_time = datetime.now(UTC).isoformat()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {"id": "wf_ok", "updated_at": recent_time},
            ]
        )

        mgr = ErrorRecoveryManager(app)
        await mgr._check_stuck_workflows()
        app.workflow_state_manager.update.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_stuck_workflow_bad_timestamp_skipped(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {"id": "wf_bad", "updated_at": "not-a-date"},
            ]
        )

        mgr = ErrorRecoveryManager(app)
        await mgr._check_stuck_workflows()  # no exception

    @pytest.mark.asyncio
    async def test_stuck_check_graceful_error(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            side_effect=RuntimeError("fail")
        )

        mgr = ErrorRecoveryManager(app)
        await mgr._check_stuck_workflows()  # no exception


# ---------------------------------------------------------------------------
# ResiliencePatterns
# ---------------------------------------------------------------------------


class TestResiliencePatterns:
    @pytest.mark.asyncio
    async def test_resilient_workflow_execution(self):
        app = _mock_app()
        app.execute_workflow_parallel = AsyncMock(return_value={"status": "ok"})
        patterns = ResiliencePatterns(app)

        result = await patterns.resilient_workflow_execution(
            task={"id": "t1"}, adapter_name="prefect", repos=["/repo1"]
        )
        app.execute_workflow_parallel.assert_awaited_once()
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_resilient_repo_operation(self):
        app = _mock_app()
        patterns = ResiliencePatterns(app)

        async def op(x):
            return x * 2

        result = await patterns.resilient_repo_operation(op, "/repo", 5)
        assert result["success"] is True
        assert result["result"] == 10

    @pytest.mark.asyncio
    async def test_start_monitoring_service(self):
        app = _mock_app()
        patterns = ResiliencePatterns(app)
        await patterns.start_monitoring_service()
        assert patterns._shutdown_event.is_set() is False

    @pytest.mark.asyncio
    async def test_stop_monitoring_service(self):
        app = _mock_app()
        patterns = ResiliencePatterns(app)
        await patterns.stop_monitoring_service()
        assert patterns._shutdown_event.is_set() is True


# ---------------------------------------------------------------------------
# Additional coverage tests for uncovered lines
# ---------------------------------------------------------------------------


class TestGetResilienceMetrics:
    """Line 176: get_resilience_metrics() returns the shared singleton."""

    def test_returns_shared_instance(self):
        from mahavishnu.core.resilience import (
            RESILIENCE_METRICS,
            get_resilience_metrics,
        )

        assert get_resilience_metrics() is RESILIENCE_METRICS


class TestCircuitBreakerRecordFailureHalfOpen:
    """Lines 216-221: record_failure in HALF_OPEN sets failure_count >= threshold
    and reopens the circuit, then returns early."""

    def test_half_open_failure_sets_count_to_threshold(self):
        cb = CircuitBreaker(threshold=3, timeout=0)
        # Open the circuit with 3 failures
        for _ in range(3):
            cb.record_failure()
        assert cb.state == CircuitState.OPEN
        # Transition to half-open (timeout=0 means immediate)
        cb.allow_request()
        assert cb.state == CircuitState.HALF_OPEN
        cb.failure_count = 0  # allow_request resets to 0
        # Now record a failure while half-open
        cb.record_failure()
        # After half-open failure, count should be >= threshold (line 216)
        assert cb.failure_count >= cb.threshold
        assert cb.state == CircuitState.OPEN


class TestClassifyError:
    """Lines 456, 472, 512, 529: classify_error for TRANSIENT, NETWORK,
    PERMISSION, VALIDATION categories."""

    @pytest.mark.asyncio
    async def test_classify_transient(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        result = await mgr.classify_error(Exception("rate limit exceeded"))
        assert result == ErrorCategory.TRANSIENT

    @pytest.mark.asyncio
    async def test_classify_transient_throttle(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        result = await mgr.classify_error(Exception("request throttled temporarily"))
        assert result == ErrorCategory.TRANSIENT

    @pytest.mark.asyncio
    async def test_classify_network(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        result = await mgr.classify_error(Exception("connection refused"))
        assert result == ErrorCategory.NETWORK

    @pytest.mark.asyncio
    async def test_classify_permission(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        result = await mgr.classify_error(Exception("permission denied for user"))
        assert result == ErrorCategory.PERMISSION

    @pytest.mark.asyncio
    async def test_classify_validation(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        result = await mgr.classify_error(Exception("invalid input schema"))
        assert result == ErrorCategory.VALIDATION


class TestAttemptRecoveryRetryStrategy:
    """Line 623: _attempt_recovery with RETRY strategy calls _retry_operation."""

    @pytest.mark.asyncio
    async def test_retry_strategy_invokes_retry(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        # TRANSIENT uses RETRY strategy by default
        call_count = 0

        async def succeed_on_second():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ConnectionError("temporary failure")
            return "ok"

        result = await mgr.execute_with_resilience(succeed_on_second)
        # Should succeed after retry
        assert result["success"] is True
        assert result["result"] == "ok"
        assert result["recovered"] is True


class TestAttemptRecoveryDefaultFallback:
    """Line 614: _attempt_recovery when no matching category exists creates a
    default RecoveryAction with RETRY strategy.
    Line 636: ROLLBACK (or any unmatched strategy) falls through to default retry."""

    @pytest.mark.asyncio
    async def test_unknown_category_uses_default_retry(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        # Remove all recovery actions so nothing matches
        mgr.recovery_actions.clear()

        call_count = 0

        async def succeed_eventually():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise RuntimeError("fail")
            return "recovered"

        result = await mgr.execute_with_resilience(succeed_eventually)
        assert result["success"] is True
        assert result["result"] == "recovered"

    @pytest.mark.asyncio
    async def test_rollback_strategy_falls_through_to_retry(self):
        """ROLLBACK strategy is not explicitly handled, so it falls through
        to the default retry path (line 636)."""
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        mgr.recovery_actions["TRANSIENT"] = RecoveryAction(
            strategy=RecoveryStrategy.ROLLBACK,
            category=ErrorCategory.TRANSIENT,
            max_attempts=2,
        )

        call_count = 0

        async def succeed_eventually():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ConnectionError("temporary")
            return "ok"

        result = await mgr.execute_with_resilience(succeed_eventually)
        assert result["success"] is True
        assert result["result"] == "ok"


class TestAttemptRecoverySkipStrategy:
    """Line 631: _attempt_recovery with SKIP strategy calls _skip_and_continue."""

    @pytest.mark.asyncio
    async def test_skip_strategy(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        # PERMISSION uses SKIP strategy by default

        async def always_fail():
            raise PermissionError("access denied")

        result = await mgr.execute_with_resilience(always_fail)
        assert result["success"] is False
        assert result["skipped"] is True
        assert result["recovered"] is True


class TestSkipAndContinue:
    """Lines 739-746: _skip_and_continue logs a warning and returns skipped result."""

    @pytest.mark.asyncio
    async def test_skip_and_continue_returns_skipped(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        error = RuntimeError("skip me")

        result = await mgr._skip_and_continue(
            error, workflow_id="wf1", repo_path="/repo"
        )
        assert result["success"] is False
        assert result["error"] == "skip me"
        assert result["attempts"] == 1
        assert result["recovered"] is True
        assert result["skipped"] is True


class TestRetryOperationExhausted:
    """Lines 651-697: _retry_operation full retry loop with backoff and logging,
    including the exhausted path."""

    @pytest.mark.asyncio
    async def test_retry_operation_all_attempts_fail(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)

        async def always_fail():
            raise ConnectionError("always fails")

        result = await mgr._retry_operation(
            always_fail,
            (),
            {},
            max_attempts=3,
            backoff_factor=1.0,
            workflow_id="wf1",
            repo_path="/repo",
        )
        assert result["success"] is False
        assert result["recovered"] is False
        assert result["attempts"] == 3
        assert "always fails" in result["error"]

    @pytest.mark.asyncio
    async def test_retry_operation_succeeds_on_third(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        call_count = 0

        async def flaky():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ConnectionError("flaky")
            return "success"

        result = await mgr._retry_operation(
            flaky,
            (),
            {},
            max_attempts=3,
            backoff_factor=1.0,
            workflow_id="wf1",
            repo_path="/repo",
        )
        assert result["success"] is True
        assert result["result"] == "success"
        assert result["attempts"] == 3
        assert result["recovered"] is True


class TestHealWorkflowFailure:
    """Lines 933-938: _heal_workflow when execute_with_resilience returns
    unsuccessful, and when an exception is raised during healing."""

    @pytest.mark.asyncio
    async def test_heal_workflow_execution_fails(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf1",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                },
            ]
        )
        # execute_workflow raises — so execute_with_resilience recovery fails
        app.execute_workflow = AsyncMock(side_effect=RuntimeError("unrecoverable"))

        mgr = ErrorRecoveryManager(app)
        await mgr.monitor_and_heal_workflows()
        # Workflow was not healed — no update to running
        app.workflow_state_manager.update.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_heal_workflow_exception_during_heal(self):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf2",
                    "task": {"adapter": "prefect", "id": "t2"},
                    "repos": ["/repo1"],
                    "errors": [],
                },
            ]
        )
        # execute_workflow raises an exception that propagates past recovery
        app.execute_workflow = AsyncMock(side_effect=MemoryError("oom during heal"))
        app.workflow_state_manager.update = AsyncMock(
            side_effect=RuntimeError("db down")
        )

        mgr = ErrorRecoveryManager(app)
        # Should not raise — monitor_and_heal_workflows catches exceptions
        await mgr.monitor_and_heal_workflows()


class TestGetRecoveryMetrics:
    """Line 980: get_recovery_metrics returns the metrics dict."""

    @pytest.mark.asyncio
    async def test_get_recovery_metrics(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        metrics = await mgr.get_recovery_metrics()
        assert "total_recovery_attempts" in metrics
        assert "successful_recoveries" in metrics
        assert "failed_recoveries" in metrics
        assert metrics["total_recovery_attempts"] == 0

    @pytest.mark.asyncio
    async def test_get_recovery_metrics_with_history(self):
        app = _mock_app()
        mgr = ErrorRecoveryManager(app)
        mgr.recovery_history.append({"success": True})
        mgr.recovery_history.append({"success": False})
        mgr.recovery_history.append({"success": True})
        metrics = await mgr.get_recovery_metrics()
        assert metrics["total_recovery_attempts"] == 3
        assert metrics["successful_recoveries"] == 2
        assert metrics["failed_recoveries"] == 1


class TestStartMonitoringService:
    """Lines 1038, 1040, 1042-1048: monitoring_loop branches — normal timeout
    continuation and error-in-loop with shutdown/timeout handling."""

    @pytest.mark.asyncio
    async def test_monitoring_loop_shutdown_during_normal_wait(self):
        """Line 1038: shutdown event set during the 5-minute wait causes break."""
        app = _mock_app()
        patterns = ResiliencePatterns(app)

        # Make monitor_and_heal_workflows return quickly
        patterns.recovery_manager.monitor_and_heal_workflows = AsyncMock()

        # Start monitoring, then signal shutdown immediately
        await patterns.start_monitoring_service()
        # Give the loop a moment to start, then stop
        await asyncio.sleep(0.05)
        await patterns.stop_monitoring_service()
        # Allow the loop to notice shutdown
        await asyncio.sleep(0.1)
        assert patterns._shutdown_event.is_set()

    @pytest.mark.asyncio
    async def test_monitoring_loop_error_then_shutdown(self):
        """Lines 1042-1048: exception in loop body triggers error logging and
        wait, then shutdown signal breaks out."""
        app = _mock_app()
        patterns = ResiliencePatterns(app)

        # Make monitor_and_heal_workflows raise
        patterns.recovery_manager.monitor_and_heal_workflows = AsyncMock(
            side_effect=RuntimeError("monitoring error")
        )

        await patterns.start_monitoring_service()
        await asyncio.sleep(0.05)
        await patterns.stop_monitoring_service()
        await asyncio.sleep(0.1)
        assert patterns._shutdown_event.is_set()

    @pytest.mark.asyncio
    async def test_monitoring_loop_error_then_timeout_continues(self):
        """Lines 1047-1048: exception in loop body, then TimeoutError on the
        60s wait means the loop continues."""
        app = _mock_app()
        patterns = ResiliencePatterns(app)

        # Make monitor_and_heal_workflows raise on first call, then set shutdown
        call_count = 0

        async def failing_then_stop():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise RuntimeError("transient monitoring error")
            patterns._shutdown_event.set()

        patterns.recovery_manager.monitor_and_heal_workflows = AsyncMock(
            side_effect=failing_then_stop
        )

        # Patch asyncio.wait_for to use very short timeouts so the loop
        # proceeds quickly through the error-and-continue path.
        #
        # ``asyncio.wait_for`` is a coroutine function that AWAITS the
        # awaitable it is handed. ``patch`` builds an ``AsyncMock`` for an
        # async target, and an AsyncMock never awaits its arguments: it
        # records the ``asyncio.Event.wait()`` coroutine the product
        # passes in and drops it un-awaited ("RuntimeWarning: coroutine
        # 'Event.wait' was never awaited"). Keep the real semantics
        # instead - the awaitable is awaited, cancelled when the (tiny)
        # timeout fires, and ``TimeoutError`` is raised on timeout - so
        # the product's "except TimeoutError: continue" branch is
        # exercised exactly as in production.
        real_wait_for = asyncio.wait_for

        async def _short_wait_for(awaitable, timeout):
            return await real_wait_for(awaitable, timeout=0.01)

        with patch("mahavishnu.core.resilience.asyncio.wait_for", new=_short_wait_for):
            # First call: normal 300s timeout in the try block -> TimeoutError
            # Second call: 60s timeout in the except block -> TimeoutError
            # Third call: normal 300s timeout -> event is set, returns
            await patterns.start_monitoring_service()
            await asyncio.sleep(0.2)
            assert patterns._shutdown_event.is_set()
            assert call_count >= 2


class TestDlqHealCrossStoreCommit:
    """The DLQ and workflow stores commit in an order that cannot strand a task."""

    @pytest.mark.asyncio
    async def test_workflow_mark_failure_restores_blocking_dlq_task(self, tmp_path):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        state_path = tmp_path / "tasks.json"
        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.workflow_state_manager.get = AsyncMock(
            return_value={"status": "failed", "retry_count": 0}
        )
        app.workflow_state_manager.update = AsyncMock(
            side_effect=RuntimeError("workflow state write failed")
        )
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="dlq_retain",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq

        mgr = ErrorRecoveryManager(app)
        result = await mgr.monitor_and_heal_workflows()

        assert result["dlq_tasks"]["healed"] == 0
        assert any(
            "failed to record healed workflow state" in error.get("error", "")
            for error in result["errors"]
        )
        reader = DeadLetterQueue(state_path=state_path)
        pending = await reader.list_tasks(status=DeadLetterStatus.PENDING)
        assert [task.task_id for task in pending] == ["dlq_retain"]

        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "dlq_retain",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
            ]
        )
        second = await mgr.monitor_and_heal_workflows()
        assert second["workflows"]["deferred_to_dlq"] == 1

    @pytest.mark.asyncio
    async def test_completion_marker_skips_rerun_and_second_mark(self, tmp_path):
        from mahavishnu.core.dead_letter_queue import DeadLetterQueue
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        state_path = tmp_path / "tasks.json"
        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.workflow_state_manager.get = AsyncMock(
            return_value={
                "status": "completed",
                "retry_count": 2,
                "healed_from_dlq_task_id": "dlq_done",
            }
        )
        app.workflow_state_manager.update = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="dlq_done",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq

        result = await ErrorRecoveryManager(app).monitor_and_heal_workflows()

        app.execute_workflow.assert_not_awaited()
        app.workflow_state_manager.update.assert_not_awaited()
        assert result["dlq_tasks"]["healed"] == 1
        reader = DeadLetterQueue(state_path=state_path)
        assert await reader.list_tasks() == []

    @pytest.mark.asyncio
    async def test_workflow_completion_precedes_dlq_removal_persist(
        self, tmp_path, monkeypatch
    ):
        from mahavishnu.core.dead_letter_queue import DeadLetterQueue
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        state_path = tmp_path / "tasks.json"
        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.workflow_state_manager.get = AsyncMock(return_value={"retry_count": 0})
        app.workflow_state_manager.update = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue(state_path=state_path)
        await dlq.enqueue(
            task_id="dlq_order",
            task={"type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq
        observed_update_counts: list[int] = []
        original_persist = dlq.persist_state

        async def _spy_persist() -> bool:
            observed_update_counts.append(app.workflow_state_manager.update.await_count)
            return await original_persist()

        monkeypatch.setattr(dlq, "persist_state", _spy_persist)

        result = await ErrorRecoveryManager(app).monitor_and_heal_workflows()

        assert result["dlq_tasks"]["healed"] == 1
        assert observed_update_counts
        assert observed_update_counts[0] == 1

    @pytest.mark.asyncio
    async def test_targeted_pass_heals_alerted_workflow_beyond_cap(self):
        app = _mock_app()
        failed = [
            {
                "id": f"wf_{index}",
                "task": {"adapter": "prefect", "id": f"t{index}"},
                "repos": ["/repo1"],
                "errors": [],
            }
            for index in range(6)
        ]
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=failed)
        app.workflow_state_manager.update = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})

        result = await ErrorRecoveryManager(app).monitor_and_heal_workflows(
            max_workflows=5, workflow_ids=["wf_5"]
        )

        assert result["workflows"]["found_ids"] == ["wf_5"]
        assert result["workflows"]["healed_ids"] == ["wf_5"]
        assert result["healed"] == 1

    @pytest.mark.asyncio
    async def test_workflow_state_write_failure_blocks_dlq_removal_and_bounds_retries(
        self, tmp_path, monkeypatch
    ):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )
        from mahavishnu.core.workflow.state import StateManager

        state_dir = tmp_path / "state"
        manager = StateManager(state_dir=state_dir)
        await manager.create(
            "dlq_unwritable", {"adapter": "prefect", "id": "t1"}, ["/repo1"]
        )
        await manager.update("dlq_unwritable", status="failed")
        app = _mock_app()
        app.workflow_state_manager = manager
        app.observability = None
        app.opensearch_integration = None
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        await dlq.enqueue(
            task_id="dlq_unwritable",
            task={"adapter": "prefect", "id": "t1"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            max_retries=1,
            adapter="prefect",
        )
        app.dlq = dlq

        def _fail_persist(*args, **kwargs):
            raise OSError("disk full")

        monkeypatch.setattr(manager, "_persist_merged_sync", _fail_persist)
        mgr = ErrorRecoveryManager(app)

        first = await mgr.monitor_and_heal_workflows()
        assert first["dlq_tasks"]["healed"] == 0
        assert any(
            "failed to record healed workflow state" in error.get("error", "")
            for error in first["errors"]
        )
        pending = await dlq.list_tasks(status=DeadLetterStatus.PENDING)
        assert [task.task_id for task in pending] == ["dlq_unwritable"]
        assert pending[0].retry_count == 1

        second = await mgr.monitor_and_heal_workflows()

        assert second["dlq_tasks"]["healed"] == 0
        assert app.execute_workflow.await_count == 1
        reader = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        exhausted = await reader.list_tasks(status=DeadLetterStatus.EXHAUSTED)
        assert [task.task_id for task in exhausted] == ["dlq_unwritable"]
        disk = StateManager(state_dir=state_dir)
        state = await disk.get("dlq_unwritable")
        assert state is not None
        assert state["status"] == "failed"


class TestHealLoopSelfHealProtocol:
    """The three-layer self-heal protocol wired into the heal loop."""

    @staticmethod
    def _patch_l1_sleeper(sleeps: list[float]):
        from mahavishnu.core.self_heal import l1_retry as real_l1_retry

        async def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)

        return patch(
            "mahavishnu.core.resilience.l1_retry",
            new=partial(real_l1_retry, sleeper=fake_sleep),
        )

    @staticmethod
    def _single_workflow_app(execute_workflow: AsyncMock, *, errors: int = 0):
        app = _mock_app()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf_self_heal",
                    "task": {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [{"error": f"e{i}"} for i in range(errors)],
                }
            ]
        )
        app.workflow_state_manager.update = AsyncMock(return_value=True)
        app.workflow_state_manager.add_error = AsyncMock()
        app.execute_workflow = execute_workflow
        return app

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_failing_heal_retried_with_backoff_then_succeeds(self):
        calls = 0

        async def flaky(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("temporary unavailable")
            return {"status": "ok"}

        app = self._single_workflow_app(AsyncMock(side_effect=flaky))
        mgr = ErrorRecoveryManager(app)
        sleeps: list[float] = []
        with self._patch_l1_sleeper(sleeps):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 1
        assert app.execute_workflow.await_count == 2
        assert sleeps == [HEAL_L1_BASE_BACKOFF_SECONDS]
        assert result["self_heal"] == {
            "attempts": 2,
            "rules_recorded": 0,
            "l2_marker": "noop_recovery",
        }
        assert mgr.self_heal_rules.records == []
        app.workflow_state_manager.update.assert_awaited_once()
        update_kwargs = app.workflow_state_manager.update.await_args.kwargs
        assert update_kwargs["status"] == "completed"

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_permanent_heal_failure_is_not_retried(self):
        app = self._single_workflow_app(
            AsyncMock(side_effect=RuntimeError("permission denied"))
        )
        mgr = ErrorRecoveryManager(app)
        sleeps: list[float] = []
        with self._patch_l1_sleeper(sleeps):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert app.execute_workflow.await_count == 1
        assert sleeps == []
        assert result["self_heal"]["attempts"] == 1
        assert len(mgr.self_heal_rules.records) == 1

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_deadline_stops_heal_retries(self):
        from time import monotonic

        app = self._single_workflow_app(
            AsyncMock(side_effect=RuntimeError("temporary unavailable"))
        )
        mgr = ErrorRecoveryManager(app)
        sleeps: list[float] = []
        state = {
            "task": {"adapter": "prefect", "id": "t1"},
            "repos": ["/repo1"],
            "errors": [],
        }
        with self._patch_l1_sleeper(sleeps):
            healed = await mgr._heal_claimed_workflow(
                "wf_self_heal", state, deadline=monotonic() - 1
            )

        assert healed is False
        assert app.execute_workflow.await_count == 1
        assert sleeps == []
        assert len(mgr.self_heal_rules.records) == 1

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_exhausted_heal_records_one_scrubbed_rule_and_failure(self):
        secret = "ghp_1234567890abcdef1234567890abcdef1234"
        app = self._single_workflow_app(
            AsyncMock(
                side_effect=RuntimeError(
                    f"timeout adapter boom token=supersecret {secret}"
                )
            )
        )
        mgr = ErrorRecoveryManager(app)
        sleeps: list[float] = []
        with self._patch_l1_sleeper(sleeps):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert result["workflows"]["healed_ids"] == []
        assert app.execute_workflow.await_count == HEAL_L1_MAX_ATTEMPTS == 3
        assert sleeps == [
            HEAL_L1_BASE_BACKOFF_SECONDS,
            HEAL_L1_BASE_BACKOFF_SECONDS * 2,
        ]
        assert result["self_heal"]["attempts"] == HEAL_L1_MAX_ATTEMPTS
        assert result["self_heal"]["rules_recorded"] == 1
        assert len(mgr.self_heal_rules.records) == 1
        rule = mgr.self_heal_rules.records[0]
        assert rule.operation == "heal_workflow"
        assert "supersecret" not in rule.message
        assert secret not in rule.message
        assert "[REDACTED]" in rule.message
        app.workflow_state_manager.add_error.assert_awaited_once()
        workflow_id, entry = app.workflow_state_manager.add_error.await_args.args
        assert workflow_id == "wf_self_heal"
        assert entry["type"] == "heal"
        app.workflow_state_manager.update.assert_not_awaited()
        app.workflow_state_manager.release_heal_claim.assert_awaited_once()
        assert all(
            call.kwargs.get("enqueue_on_failure") is False
            for call in app.execute_workflow.await_args_list
        )

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_failed_result_dict_is_retried_by_l1_boundary(self):
        app = self._single_workflow_app(AsyncMock(return_value={"status": "ok"}))
        mgr = ErrorRecoveryManager(app)
        failing = AsyncMock(
            return_value={"success": False, "error": "temporary unavailable"}
        )
        sleeps: list[float] = []
        with (
            patch.object(ErrorRecoveryManager, "execute_with_resilience", new=failing),
            self._patch_l1_sleeper(sleeps),
        ):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert failing.await_count == HEAL_L1_MAX_ATTEMPTS
        assert result["self_heal"]["attempts"] == HEAL_L1_MAX_ATTEMPTS
        assert mgr.heal_attempts == HEAL_L1_MAX_ATTEMPTS
        assert len(mgr.self_heal_rules.records) == 1
        assert sleeps == [
            HEAL_L1_BASE_BACKOFF_SECONDS,
            HEAL_L1_BASE_BACKOFF_SECONDS * 2,
        ]

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_inner_failed_result_dict_is_retried_and_not_marked_healed(self):
        app = self._single_workflow_app(
            AsyncMock(return_value={"success": False, "error": "temporary unavailable"})
        )
        mgr = ErrorRecoveryManager(app)
        sleeps: list[float] = []
        with self._patch_l1_sleeper(sleeps):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert app.execute_workflow.await_count == HEAL_L1_MAX_ATTEMPTS
        assert result["self_heal"]["attempts"] == HEAL_L1_MAX_ATTEMPTS
        assert len(mgr.self_heal_rules.records) == 1
        app.workflow_state_manager.update.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_empty_timeout_error_is_retried_as_network(self):
        app = self._single_workflow_app(AsyncMock(side_effect=TimeoutError()))
        mgr = ErrorRecoveryManager(app)
        sleeps: list[float] = []
        with self._patch_l1_sleeper(sleeps):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert app.execute_workflow.await_count == HEAL_L1_MAX_ATTEMPTS
        assert result["self_heal"]["attempts"] == HEAL_L1_MAX_ATTEMPTS
        assert len(mgr.self_heal_rules.records) == 1

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_wrapped_adapter_timeout_is_retried_as_network(self):
        from mahavishnu.core.errors import AdapterError

        async def wrapped_timeout(*args, **kwargs):
            try:
                raise TimeoutError()
            except TimeoutError as exc:
                raise AdapterError(
                    message="Adapter execution failed: ",
                    details={"error": "", "error_type": "TimeoutError"},
                ) from exc

        app = self._single_workflow_app(AsyncMock(side_effect=wrapped_timeout))
        mgr = ErrorRecoveryManager(app)
        sleeps: list[float] = []
        with self._patch_l1_sleeper(sleeps):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert app.execute_workflow.await_count == HEAL_L1_MAX_ATTEMPTS
        assert result["self_heal"]["attempts"] == HEAL_L1_MAX_ATTEMPTS
        assert len(mgr.self_heal_rules.records) == 1

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_inner_failed_result_carries_timeout_error_type(self):
        app = self._single_workflow_app(
            AsyncMock(
                return_value={
                    "success": False,
                    "error": "adapter boom",
                    "error_type": "TimeoutError",
                }
            )
        )
        mgr = ErrorRecoveryManager(app)
        sleeps: list[float] = []
        with self._patch_l1_sleeper(sleeps):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert app.execute_workflow.await_count == HEAL_L1_MAX_ATTEMPTS
        assert result["self_heal"]["attempts"] == HEAL_L1_MAX_ATTEMPTS
        assert len(mgr.self_heal_rules.records) == 1

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_single_attempt_inner_resilience_does_not_retry(self):
        calls = 0

        async def always_fail() -> None:
            nonlocal calls
            calls += 1
            raise RuntimeError("inner failure")

        mgr = ErrorRecoveryManager(_mock_app())
        result = await mgr.execute_with_resilience(always_fail, max_attempts=1)

        assert calls == 1
        assert result["success"] is False
        assert result["attempts"] == 1
        assert result["recovered"] is False

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_execute_with_resilience_rejects_non_positive_max_attempts(self):
        mgr = ErrorRecoveryManager(_mock_app())

        async def ok() -> str:
            return "ok"

        with pytest.raises(ValueError, match="max_attempts"):
            await mgr.execute_with_resilience(ok, max_attempts=0)

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_execute_with_resilience_max_attempts_caps_total(self):
        calls = 0

        async def transient() -> None:
            nonlocal calls
            calls += 1
            raise RuntimeError("temporary unavailable")

        mgr = ErrorRecoveryManager(_mock_app())
        result = await mgr.execute_with_resilience(transient, max_attempts=2)

        assert calls == 2
        assert result["success"] is False
        assert result["attempts"] == 2

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_non_dict_heal_result_fails_and_records_rule(self):
        app = self._single_workflow_app(AsyncMock(return_value={"status": "ok"}))
        mgr = ErrorRecoveryManager(app)
        sleeps: list[float] = []
        with (
            patch.object(
                ErrorRecoveryManager,
                "execute_with_resilience",
                new=AsyncMock(return_value="not-a-dict"),
            ),
            self._patch_l1_sleeper(sleeps),
        ):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert result["self_heal"]["attempts"] == 1
        assert len(mgr.self_heal_rules.records) == 1
        assert "non-dict result" in mgr.self_heal_rules.records[0].message

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_dlq_retry_failure_runs_l1_records_rule_and_releases_claim(
        self, tmp_path
    ):
        from mahavishnu.core.dead_letter_queue import (
            DeadLetterQueue,
            DeadLetterStatus,
        )
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        secret = "ghp_abcdef0123456789abcdef0123456789ab"
        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.workflow_state_manager.get = AsyncMock(return_value=None)
        app.workflow_state_manager.update = AsyncMock(return_value=True)
        app.execute_workflow = AsyncMock(
            side_effect=RuntimeError(f"dlq adapter failed token=dlqsecret {secret}")
        )
        dlq = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        await dlq.enqueue(
            task_id="dlq_fail_l1",
            task={"adapter": "prefect", "type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq
        mgr = ErrorRecoveryManager(app)
        sleeps: list[float] = []
        with self._patch_l1_sleeper(sleeps):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert result["dlq_tasks"]["healed"] == 0
        assert app.execute_workflow.await_count == 1
        assert sleeps == []
        assert len(mgr.self_heal_rules.records) == 1
        rule = mgr.self_heal_rules.records[0]
        assert rule.operation == "heal_dead_letter"
        assert "dlqsecret" not in rule.message
        assert secret not in rule.message
        assert "[REDACTED]" in rule.message
        app.workflow_state_manager.update.assert_not_awaited()
        pending = await dlq.list_tasks(status=DeadLetterStatus.PENDING)
        retrying = await dlq.list_tasks(status=DeadLetterStatus.RETRYING)
        assert [task.task_id for task in pending] == ["dlq_fail_l1"]
        assert retrying == []
        assert pending[0].retry_count == 1
        assert pending[0].claimed_at is None
        assert any(
            error.get("task_id") == "dlq_fail_l1"
            and "dlq adapter failed" in error.get("error", "")
            for error in result["errors"]
        )
        assert all(
            call.kwargs.get("enqueue_on_failure") is False
            for call in app.execute_workflow.await_args_list
        )

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_heal_error_cap_still_skips_without_attempts(self):
        app = self._single_workflow_app(
            AsyncMock(return_value={"status": "ok"}), errors=6
        )
        mgr = ErrorRecoveryManager(app)

        result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        assert result["self_heal"]["attempts"] == 0
        assert mgr.heal_attempts == 0
        app.execute_workflow.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-003"])
    async def test_heal_success_marks_completed_once_without_rules(self):
        app = self._single_workflow_app(AsyncMock(return_value={"status": "ok"}))
        mgr = ErrorRecoveryManager(app)

        result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 1
        assert result["self_heal"]["attempts"] == 1
        assert result["self_heal"]["rules_recorded"] == 0
        assert mgr.self_heal_rules.records == []
        app.execute_workflow.assert_awaited_once()
        app.workflow_state_manager.update.assert_awaited_once()
        update_kwargs = app.workflow_state_manager.update.await_args.kwargs
        assert update_kwargs["status"] == "completed"
        assert update_kwargs["healed_from_failure"] is True


class TestHealLoopDurableRecords:
    """The heal loop writes durable heal records (REQ-HEAL-004)."""

    @staticmethod
    def _patch_l1_sleeper(sleeps: list[float]):
        from mahavishnu.core.self_heal import l1_retry as real_l1_retry

        async def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)

        return patch(
            "mahavishnu.core.resilience.l1_retry",
            new=partial(real_l1_retry, sleeper=fake_sleep),
        )

    @staticmethod
    def _workflow_app(
        execute_workflow: AsyncMock,
        *,
        task: dict | None = None,
        update_return: bool = True,
    ):
        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(
            return_value=[
                {
                    "id": "wf_durable",
                    "task": task or {"adapter": "prefect", "id": "t1"},
                    "repos": ["/repo1"],
                    "errors": [],
                }
            ]
        )
        app.workflow_state_manager.update = AsyncMock(return_value=update_return)
        app.workflow_state_manager.add_error = AsyncMock()
        app.execute_workflow = execute_workflow
        return app

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-004"])
    async def test_healed_workflow_record_visible_to_fresh_store(self, tmp_path):
        path = tmp_path / "state" / "self_heal" / "heal_records.json"
        store = HealRecordStore(path)
        app = self._workflow_app(AsyncMock(return_value={"status": "ok"}))

        result = await ErrorRecoveryManager(
            app, heal_record_store=store
        ).monitor_and_heal_workflows()

        assert result["healed"] == 1
        fresh = HealRecordStore(path)
        records = fresh.list_records()
        assert len(records) == 1
        record = records[0]
        assert record.task_id == "wf_durable"
        assert record.task_kind == "workflow"
        assert record.action == "heal_workflow"
        assert record.outcome == "healed"
        assert record.attempts == 1
        assert record.adapter == "prefect"
        assert record.timestamp.tzinfo == UTC
        assert fresh.last_healed_at() == record.timestamp
        assert result["heal_records"] == {
            "count": 1,
            "last_healed_at": record.timestamp.isoformat(),
            "write_failures": 0,
        }
        other = ErrorRecoveryManager(
            _mock_app(), heal_record_store=HealRecordStore(path)
        )
        assert other.heal_record_store.count() == 1

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-004"])
    async def test_dlq_heal_record_written_after_persist(self, tmp_path):
        from mahavishnu.core.dead_letter_queue import DeadLetterQueue
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.workflow_state_manager.get = AsyncMock(return_value=None)
        app.workflow_state_manager.update = AsyncMock(return_value=True)
        app.workflow_state_manager.add_error = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        await dlq.enqueue(
            task_id="dlq_record",
            task={"adapter": "prefect", "type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq
        store = HealRecordStore(tmp_path / "self_heal" / "heal_records.json")

        result = await ErrorRecoveryManager(
            app, heal_record_store=store
        ).monitor_and_heal_workflows()

        assert result["dlq_tasks"]["healed"] == 1
        records = store.list_records()
        assert len(records) == 1
        record = records[0]
        assert record.task_id == "dlq_record"
        assert record.task_kind == "dlq_task"
        assert record.action == "heal_dead_letter"
        assert record.outcome == "healed"
        assert record.dlq_task_id == "dlq_record"
        assert record.adapter == "prefect"
        assert record.attempts == 1

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-004"])
    async def test_dlq_failed_record_redacts_credentials_and_drops_payload(
        self, tmp_path
    ):
        from mahavishnu.core.dead_letter_queue import DeadLetterQueue
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        secret = "ghp_abcdef0123456789abcdef0123456789ab"
        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.workflow_state_manager.get = AsyncMock(return_value=None)
        app.workflow_state_manager.update = AsyncMock(return_value=True)
        app.workflow_state_manager.add_error = AsyncMock()
        app.execute_workflow = AsyncMock(
            side_effect=RuntimeError(f"dlq adapter failed token=dlqsecret {secret}")
        )
        dlq = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        await dlq.enqueue(
            task_id="dlq_fail_secret",
            task={
                "adapter": "prefect",
                "type": "test",
                "token": secret,
                "Authorization": f"Bearer {secret}",
                "password": "payloadsecret",
            },
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            adapter="prefect",
        )
        app.dlq = dlq
        path = tmp_path / "self_heal" / "heal_records.json"
        store = HealRecordStore(path)

        result = await ErrorRecoveryManager(
            app, heal_record_store=store
        ).monitor_and_heal_workflows()

        assert result["healed"] == 0
        records = store.list_records()
        assert len(records) == 1
        record = records[0]
        assert record.task_kind == "dlq_task"
        assert record.action == "heal_dead_letter"
        assert record.outcome == "failed"
        assert record.error is not None
        assert "dlqsecret" not in record.error
        assert secret not in record.error
        assert "[REDACTED]" in record.error
        disk = path.read_text(encoding="utf-8")
        assert secret not in disk
        assert "dlqsecret" not in disk
        assert "payloadsecret" not in disk
        assert "Authorization" not in disk

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-004"])
    async def test_workflow_exhausted_record_redacts_error(self, tmp_path):
        secret = "ghp_1234567890abcdef1234567890abcdef1234"
        app = self._workflow_app(
            AsyncMock(
                side_effect=RuntimeError(
                    f"timeout adapter boom token=supersecret {secret}"
                )
            ),
            task={
                "adapter": "prefect",
                "id": "t1",
                "token": secret,
                "password": "payloadsecret",
            },
        )
        path = tmp_path / "self_heal" / "heal_records.json"
        store = HealRecordStore(path)
        mgr = ErrorRecoveryManager(app, heal_record_store=store)

        with self._patch_l1_sleeper([]):
            result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        records = store.list_records()
        assert len(records) == 1
        record = records[0]
        assert record.task_kind == "workflow"
        assert record.action == "heal_workflow"
        assert record.outcome == "exhausted"
        assert record.attempts == HEAL_L1_MAX_ATTEMPTS
        assert record.error is not None
        assert "supersecret" not in record.error
        assert secret not in record.error
        assert "[REDACTED]" in record.error
        disk = path.read_text(encoding="utf-8")
        assert secret not in disk
        assert "supersecret" not in disk
        assert "payloadsecret" not in disk

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-004"])
    async def test_state_write_failure_records_failed_not_healed(self, tmp_path):
        store = HealRecordStore(tmp_path / "self_heal" / "heal_records.json")
        app = self._workflow_app(
            AsyncMock(return_value={"status": "ok"}), update_return=False
        )
        mgr = ErrorRecoveryManager(app, heal_record_store=store)

        result = await mgr.monitor_and_heal_workflows()

        assert result["healed"] == 0
        records = store.list_records()
        assert len(records) == 1
        assert records[0].outcome == "failed"
        assert records[0].error == "failed to persist healed workflow state"
        assert all(record.outcome != "healed" for record in records)
        assert result["heal_records"]["count"] == 1
        assert result["heal_records"]["last_healed_at"] is None
        app.workflow_state_manager.add_error.assert_awaited_once()

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-004"])
    async def test_dlq_exhausted_records_exhausted_outcome(self, tmp_path):
        from mahavishnu.core.dead_letter_queue import DeadLetterQueue
        from mahavishnu.core.dead_letter_queue import (
            RetryPolicy as DLQRetryPolicy,
        )

        app = _mock_app()
        app.workflow_state_manager = AsyncMock()
        app.workflow_state_manager.list_workflows = AsyncMock(return_value=[])
        app.workflow_state_manager.get = AsyncMock(return_value=None)
        app.workflow_state_manager.update = AsyncMock(return_value=True)
        app.workflow_state_manager.add_error = AsyncMock()
        app.execute_workflow = AsyncMock(return_value={"status": "ok"})
        dlq = DeadLetterQueue(state_path=tmp_path / "tasks.json")
        await dlq.enqueue(
            task_id="dlq_exhaust_record",
            task={"adapter": "prefect", "type": "test"},
            repos=["/repo1"],
            error="boom",
            retry_policy=DLQRetryPolicy.IMMEDIATE,
            max_retries=0,
            adapter="prefect",
        )
        app.dlq = dlq
        store = HealRecordStore(tmp_path / "self_heal" / "heal_records.json")

        result = await ErrorRecoveryManager(
            app, heal_record_store=store
        ).monitor_and_heal_workflows()

        assert result["dlq_tasks"]["healed"] == 0
        assert result["dlq_tasks"]["skipped"] == {"exhausted": 1}
        records = store.list_records()
        assert len(records) == 1
        record = records[0]
        assert record.task_kind == "dlq_task"
        assert record.action == "heal_dead_letter"
        assert record.outcome == "exhausted"
        assert record.task_id == "dlq_exhaust_record"
        assert record.error == "Maximum retries exhausted"

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-004"])
    async def test_idempotent_second_pass_does_not_duplicate_record(self, tmp_path):
        app = self._workflow_app(AsyncMock(return_value={"status": "ok"}))
        store = HealRecordStore(tmp_path / "self_heal" / "heal_records.json")
        mgr = ErrorRecoveryManager(app, heal_record_store=store)

        first = await mgr.monitor_and_heal_workflows()
        second = await mgr.monitor_and_heal_workflows()

        assert first["healed"] == 1
        assert second["healed"] == 1
        assert store.count() == 1
        assert first["heal_records"]["count"] == 1
        assert second["heal_records"]["count"] == 1

    @pytest.mark.asyncio
    @pytest.mark.req(["REQ-HEAL-004"])
    async def test_record_write_failure_does_not_abort_heal(self, tmp_path):
        broken_path = tmp_path / "heal_records.json"
        broken_path.mkdir()
        store = HealRecordStore(broken_path)
        app = self._workflow_app(AsyncMock(return_value={"status": "ok"}))

        result = await ErrorRecoveryManager(
            app, heal_record_store=store
        ).monitor_and_heal_workflows()

        assert result["healed"] == 1
        assert store.write_failures == 1
        assert result["heal_records"]["write_failures"] == 1
        assert result["heal_records"]["count"] == 0
        assert any(error.get("source") == "heal_records" for error in result["errors"])
        app.workflow_state_manager.update.assert_awaited_once()
        app.execute_workflow.assert_awaited_once()

    @pytest.mark.req(["REQ-HEAL-004"])
    def test_manager_defaults_in_memory_and_shares_app_store(self):
        app = _mock_app()
        default_mgr = ErrorRecoveryManager(app)
        assert default_mgr.heal_record_store.path is None

        shared = HealRecordStore()
        app.heal_record_store = shared
        assert ErrorRecoveryManager(app).heal_record_store is shared
        patterns = ResiliencePatterns(app)
        assert patterns.recovery_manager.heal_record_store is shared

    @pytest.mark.req(["REQ-HEAL-004"])
    def test_log_heal_summary_logs_heal_record_fields(self, caplog):
        import logging

        from mahavishnu.core.resilience import log_heal_summary

        summary = {
            "found": 1,
            "healed": 1,
            "truncated": False,
            "remaining": 0,
            "errors": [],
            "dlq_tasks": {"pending": 0, "skipped": {}},
            "heal_records": {
                "count": 4,
                "last_healed_at": "2026-12-24T12:00:00+00:00",
                "write_failures": 2,
            },
        }
        with caplog.at_level("INFO", logger="mahavishnu.core.resilience"):
            log_heal_summary(
                logging.getLogger("mahavishnu.core.resilience"),
                "Heal sweeper pass",
                summary,
            )

        assert "heal_records=4" in caplog.text
        assert "last_healed_at=2026-12-24T12:00:00+00:00" in caplog.text
        assert "heal_record_write_failures=2" in caplog.text
