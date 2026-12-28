"""Resilience and error recovery patterns for Mahavishnu."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from functools import partial
import inspect
import logging
import random
import time
from typing import TYPE_CHECKING, Any, Final, Literal

import httpx2 as httpx

from mahavishnu.core.errors import (
    AdapterError,
    ErrorCode,
    MahavishnuError,
    WorkflowExecutionError,
)
from mahavishnu.core.self_heal import (
    HealRecord,
    HealRecordStore,
    L1RetryExhaustedError,
    L2Noop,
    RuleStore,
    extract_rule,
    l1_retry,
    make_heal_record_id,
    record_rule,
)

from .dead_letter_queue import (
    DeadLetterQueue,
    FailedTask,
)
from .dead_letter_queue import (
    RetryPolicy as DLQRetryPolicy,
)
from .status import DeadLetterStatus, ExecutionLifecycle

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

try:
    from prometheus_client import Counter, Gauge

    PROMETHEUS_AVAILABLE = True
except ImportError:  # pragma: no cover - optional dependency
    PROMETHEUS_AVAILABLE = False

    class _NoopMetric:
        def __init__(self, *args, **kwargs):
            pass

        def labels(self, **kwargs):
            return self

        def inc(self, amount: float = 1) -> None:
            return None

        def set(self, value: float) -> None:
            return None

    # If metrics are disabled, rebind Counter and Gauge to a no-op shim so
    # call sites can stay unconditional. mypy classifies this reassignment
    # of imported names as both `[misc]` and `[assignment]` violations; the
    # runtime is correct.
    Counter = Gauge = _NoopMetric  # ty: ignore[invalid-assignment]


logger = logging.getLogger(__name__)

#: Bounds for one heal drain so MCP and alert-driven calls cannot stall.
#: The time budget is a start deadline for the whole drain: once it passes the
#: pass stops starting new heals, but an in-flight attempt is allowed to finish
#: rather than being cancelled mid-flight (a cancelled attempt used to leave no
#: failure recorded and re-run on the next cycle). 5 seconds was too short for
#: a real adapter run; the operator CLI defaults to no deadline (see
#: ``_async_heal_workflows``).
DEFAULT_HEAL_MAX_WORKFLOWS = 10
DEFAULT_HEAL_MAX_DLQ_TASKS = 10
DEFAULT_HEAL_TIME_BUDGET_SECONDS = 300.0

#: Self-heal protocol bounds for one heal attempt. L1 is the sole retry loop
#: for a heal: the inner ``execute_with_resilience`` call runs single-attempt
#: (``max_attempts=1``) so its own recovery retry does not stack under L1.
#: Only transient/network failures may consume the retries; other categories
#: stop after one attempt. The pass deadline stops further retries when the
#: backoff would overrun it.
HEAL_L1_MAX_ATTEMPTS: Final[int] = 3
HEAL_L1_BASE_BACKOFF_SECONDS: Final[float] = 2.0
HEAL_RULE_OPERATION: Final[str] = "heal_workflow"
HEAL_DLQ_RULE_OPERATION: Final[str] = "heal_dead_letter"

# HTTP failures an HTTP-backed operation can raise: transport errors and
# malformed URLs (``InvalidURL`` is not an ``HTTPError`` subclass).
_HTTPX_ERRORS: tuple[type[Exception], ...] = (httpx.HTTPError, httpx.InvalidURL)

# Failures a resilience boundary handles: core errors, I/O and socket/HTTP
# failures (``TimeoutError`` is an ``OSError``), malformed payloads
# (``ValueError``, ``TypeError``, ``LookupError``, ``AttributeError``), and
# resource exhaustion (``MemoryError``, which has a dedicated RESOURCE recovery
# action). Anything else is a programming error and propagates.
_HANDLED_ERRORS: tuple[type[Exception], ...] = (
    MahavishnuError,
    MemoryError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    *_HTTPX_ERRORS,
)


def log_heal_summary(logger_obj: logging.Logger, label: str, summary: Any) -> None:
    """Log a heal pass summary so fire-and-forget passes are visible."""
    if not isinstance(summary, dict):
        return
    dlq_tasks = summary.get("dlq_tasks")
    dlq_counts = dlq_tasks if isinstance(dlq_tasks, dict) else {}
    skipped = dlq_counts.get("skipped")
    skipped_counts = skipped if isinstance(skipped, dict) else {}
    errors = summary.get("errors")
    error_count = len(errors) if isinstance(errors, list) else errors
    self_heal = summary.get("self_heal")
    self_heal_counts = self_heal if isinstance(self_heal, dict) else {}
    heal_records = summary.get("heal_records")
    heal_record_counts = heal_records if isinstance(heal_records, dict) else {}
    logger_obj.info(
        "%s: found=%s healed=%s truncated=%s remaining=%s errors=%s "
        "dlq_pending=%s dlq_exhausted_skipped=%s self_heal_attempts=%s "
        "rules_recorded=%s heal_records=%s last_healed_at=%s "
        "heal_record_write_failures=%s",
        label,
        summary.get("found"),
        summary.get("healed"),
        summary.get("truncated"),
        summary.get("remaining"),
        error_count,
        dlq_counts.get("pending"),
        skipped_counts.get("exhausted", 0),
        self_heal_counts.get("attempts"),
        self_heal_counts.get("rules_recorded"),
        heal_record_counts.get("count"),
        heal_record_counts.get("last_healed_at"),
        heal_record_counts.get("write_failures"),
    )
    if errors:
        logger_obj.warning("%s reported errors: %s", label, errors)


class CircuitBreakerOpenError(MahavishnuError):
    """Raised when an open circuit breaker rejects an operation."""

    def __init__(self, state: CircuitState) -> None:
        super().__init__(
            f"Circuit breaker is {state.value}, request denied",
            ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE,
        )


class CircuitState(Enum):
    """Possible states of the circuit breaker."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(slots=True)
class RetryPolicy:
    """Shared retry policy for transient failures."""

    max_attempts: int = 4
    initial_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0
    backoff_factor: float = 2.0
    jitter_ratio: float = 0.0
    retryable_exceptions: tuple[type[BaseException], ...] = (Exception,)

    def delay_for_attempt(self, attempt_number: int) -> float:
        """Compute retry delay for a failed attempt number."""
        delay = min(
            self.initial_delay_seconds
            * (self.backoff_factor ** max(attempt_number - 1, 0)),
            self.max_delay_seconds,
        )
        if self.jitter_ratio > 0:
            jitter = delay * self.jitter_ratio * random.uniform(-1.0, 1.0)
            delay = max(0.0, delay + jitter)
        return delay


@dataclass(slots=True)
class CircuitBreakerPolicy:
    """Shared circuit-breaker policy for dependency classes."""

    failure_threshold: int = 5
    recovery_timeout_seconds: float = 60.0
    reset_timeout_seconds: float = 60.0


@dataclass(slots=True)
class DependencyProfile:
    """Classify a dependency by retry and circuit-breaking behavior."""

    name: str
    required: bool = True
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)
    circuit_breaker_policy: CircuitBreakerPolicy = field(
        default_factory=CircuitBreakerPolicy
    )


class RetryExhaustedError(Exception):
    """Raised when a retry policy exhausts all attempts."""

    def __init__(self, last_exception: Exception | None, attempts: int) -> None:
        self.last_exception = last_exception
        self.attempts = attempts
        super().__init__(
            str(last_exception) if last_exception is not None else "Retry exhausted"
        )


class ResilienceMetrics:
    """Prometheus metrics for retry and circuit-breaker operations."""

    def __init__(self, namespace: str = "mahavishnu") -> None:
        self.namespace = namespace
        self._enabled = PROMETHEUS_AVAILABLE
        self._metrics_initialized = False
        self._retry_attempts_total: Counter | None = None
        self._retry_amplification_gauge: Gauge | None = None
        self._circuit_transitions_total: Counter | None = None

    def _initialize(self) -> None:
        if self._metrics_initialized:
            return

        self._retry_attempts_total = Counter(
            "mahavishnu_resilience_retry_attempts_total",
            "Retry attempts performed by shared resilience helpers",
            ["dependency", "operation", "outcome"],
        )
        self._retry_amplification_gauge = Gauge(
            "mahavishnu_resilience_retry_amplification_ratio",
            "Observed retry amplification ratio by dependency",
            ["dependency"],
        )
        self._circuit_transitions_total = Counter(
            "mahavishnu_resilience_circuit_transitions_total",
            "Circuit breaker state transitions by dependency",
            ["dependency", "from_state", "to_state"],
        )
        self._metrics_initialized = True

    def record_retry_attempt(
        self,
        dependency: str,
        operation: str,
        outcome: str,
        attempts: int = 1,
    ) -> None:
        if not self._enabled:
            return
        self._initialize()
        if self._retry_attempts_total is None:
            raise RuntimeError(
                "invariant violated: _retry_attempts_total must be set after _initialize"
            )
        self._retry_attempts_total.labels(
            dependency=dependency,
            operation=operation,
            outcome=outcome,
        ).inc(attempts)

    def record_retry_amplification(
        self, dependency: str, attempts: int, successes: int = 1
    ) -> None:
        if not self._enabled:
            return
        self._initialize()
        if self._retry_amplification_gauge is None:
            raise RuntimeError(
                "invariant violated: _retry_amplification_gauge must be set after _initialize"
            )
        ratio = attempts / max(successes, 1)
        self._retry_amplification_gauge.labels(dependency=dependency).set(ratio)

    def record_circuit_transition(
        self, dependency: str, from_state: str, to_state: str
    ) -> None:
        if not self._enabled:
            return
        self._initialize()
        if self._circuit_transitions_total is None:
            raise RuntimeError(
                "invariant violated: _circuit_transitions_total must be set after _initialize"
            )
        self._circuit_transitions_total.labels(
            dependency=dependency,
            from_state=from_state,
            to_state=to_state,
        ).inc()


RESILIENCE_METRICS = ResilienceMetrics()


def get_resilience_metrics() -> ResilienceMetrics:
    """Return the shared resilience metrics collector."""
    return RESILIENCE_METRICS


class CircuitBreaker:
    """Circuit breaker with explicit CLOSED/OPEN/HALF_OPEN transitions."""

    def __init__(
        self,
        threshold: int = 5,
        timeout: int = 60,
        reset_timeout: int = 60,
        dependency_name: str = "generic",
        metrics: ResilienceMetrics | None = None,
    ) -> None:
        self.threshold = threshold
        self.timeout = timeout
        self.reset_timeout = reset_timeout
        self.dependency_name = dependency_name
        self.metrics = metrics or RESILIENCE_METRICS

        self.failure_count = 0
        self.state = CircuitState.CLOSED
        self.last_failure_time: datetime | None = None
        self.logger = logging.getLogger(__name__)

    def _transition(self, new_state: CircuitState) -> None:
        if self.state != new_state:
            self.metrics.record_circuit_transition(
                self.dependency_name,
                self.state.value,
                new_state.value,
            )
            self.state = new_state

    def record_failure(self) -> None:
        """Record a failure and potentially open the circuit."""
        self.failure_count += 1
        self.last_failure_time = datetime.now(UTC)

        if self.state == CircuitState.HALF_OPEN:
            self.failure_count = max(self.failure_count, self.threshold)
            self._transition(CircuitState.OPEN)
            self.logger.warning(
                "Circuit breaker reopened after failure while half-open"
            )
            return

        if self.failure_count >= self.threshold and self.state != CircuitState.OPEN:
            self._transition(CircuitState.OPEN)
            self.logger.warning(
                f"Circuit breaker opened after {self.failure_count} failures"
            )

    def record_success(self) -> None:
        """Record a success and reset failure count."""
        self.failure_count = 0
        if self.state == CircuitState.HALF_OPEN:
            self._transition(CircuitState.CLOSED)
            self.logger.info("Circuit breaker closed after successful request")

    def allow_request(self) -> bool:
        """Check if request is allowed."""
        if self.state == CircuitState.CLOSED:
            return True

        if self.state == CircuitState.OPEN:
            if self.last_failure_time is None:
                return False

            now = datetime.now(UTC)
            elapsed = (now - self.last_failure_time).total_seconds()
            if elapsed >= max(self.timeout, 0):
                self._transition(CircuitState.HALF_OPEN)
                self.failure_count = 0
                self.logger.info("Circuit breaker transitioning to half-open for test")
                return True
            return False

        return True

    async def call(self, func: Callable, *args, **kwargs) -> Any:
        """Call a function with circuit breaker protection."""
        if not self.allow_request():
            raise CircuitBreakerOpenError(self.state)

        try:
            result = (
                await func(*args, **kwargs)
                if inspect.iscoroutinefunction(func)
                else func(*args, **kwargs)
            )
            self.record_success()
            return result
        except Exception:  # circuit breaker wrapper — broad catch records failure on the breaker then re-raises the original exception
            self.record_failure()
            raise

    def call_sync(self, func: Callable, *args, **kwargs) -> Any:
        """Call a synchronous function with circuit breaker protection."""
        if not self.allow_request():
            raise CircuitBreakerOpenError(self.state)

        try:
            result = func(*args, **kwargs)
            self.record_success()
            return result
        except Exception:  # circuit breaker wrapper — broad catch records failure on the breaker then re-raises the original exception
            self.record_failure()
            raise


def circuit_breaker(threshold: int = 5, timeout: int = 60, reset_timeout: int = 60):
    """Decorator to apply circuit breaker pattern to a function."""
    cb = CircuitBreaker(threshold, timeout, reset_timeout)

    def decorator(func):
        async def async_wrapper(*args, **kwargs):
            return await cb.call(func, *args, **kwargs)

        def sync_wrapper(*args, **kwargs):
            return cb.call_sync(func, *args, **kwargs)

        return async_wrapper if inspect.iscoroutinefunction(func) else sync_wrapper

    return decorator


async def retry_async(
    func: Callable[..., Awaitable[Any]],
    *args,
    policy: RetryPolicy | None = None,
    operation: str = "operation",
    dependency: str = "generic",
    metrics: ResilienceMetrics | None = None,
    **kwargs,
) -> tuple[Any, int]:
    """Execute an async function with shared retry policy."""
    retry_policy = policy or RetryPolicy()
    attempts = 0
    last_exception: Exception | None = None
    metrics_collector = metrics or RESILIENCE_METRICS

    for attempt in range(1, retry_policy.max_attempts + 1):
        attempts = attempt
        try:
            result = await func(*args, **kwargs)
            metrics_collector.record_retry_attempt(dependency, operation, "success")
            metrics_collector.record_retry_amplification(
                dependency, attempts, successes=1
            )
            return result, attempts
        except asyncio.CancelledError:
            raise
        except retry_policy.retryable_exceptions as exc:
            last_exception = exc  # ty: ignore[invalid-assignment]
            metrics_collector.record_retry_attempt(dependency, operation, "failure")
            if attempt >= retry_policy.max_attempts:
                break

            delay = retry_policy.delay_for_attempt(attempt)
            logger.warning(
                f"{operation} failed on attempt {attempt}/{retry_policy.max_attempts} "
                f"for {dependency}: {exc}. Retrying in {delay:.1f}s"
            )
            await asyncio.sleep(delay)

    metrics_collector.record_retry_attempt(dependency, operation, "exhausted")
    raise RetryExhaustedError(last_exception, attempts)


class RecoveryStrategy(Enum):
    """Different strategies for error recovery."""

    RETRY = "retry"
    FALLBACK = "fallback"
    SKIP = "skip"
    ROLLBACK = "rollback"
    NOTIFY = "notify"


class ErrorCategory(Enum):
    """Categories of errors for appropriate handling."""

    TRANSIENT = "transient"  # Temporary issues that might resolve
    PERMANENT = "permanent"  # Issues that won't resolve automatically
    RESOURCE = "resource"  # Resource exhaustion
    PERMISSION = "permission"  # Access denied
    NETWORK = "network"  # Connectivity issues
    VALIDATION = "validation"  # Input validation errors


def _classify_error_text(error_str: str) -> ErrorCategory:
    """Classify an error message into a category."""
    error_str = error_str.lower()

    # Check for transient issues first (most specific patterns)
    # Must check before resource to catch "rate limit" before "limit"
    if any(
        keyword in error_str
        for keyword in (
            "rate limit",
            "ratelimit",
            "rate-limit",
            "throttle",
            "throttling",
            "temporary",
            "temporaryerror",
            "busy",
            "servicebusy",
            "service busy",
            "unavailable",
            "offline",
            "retryable",
            "retryableerror",
        )
    ):
        return ErrorCategory.TRANSIENT

    # Check for network-related errors
    if any(
        keyword in error_str
        for keyword in (
            "connection",
            "timeout",
            "timed out",
            "network",
            "connectivity",
            "socket",
            "ssl",
            "certificate",
            "handshake",
        )
    ):
        return ErrorCategory.NETWORK

    # Check for resource-related errors (but not "rate limit" or "range")
    if any(
        keyword in error_str
        for keyword in (
            "memory",
            "disk",
            "quota",
            "capacity",
            "resource",
            "oom",
            "out of memory",
            "out of",
            "exceeded",
            "space",
            "device",
        )
    ) and not any(
        exclude in error_str
        for exclude in (
            "index",
            "range",  # Exclude index/range errors which are usually permanent
        )
    ):
        return ErrorCategory.RESOURCE

    # Check for permission-related errors
    if any(
        keyword in error_str
        for keyword in (
            "permission",
            "denied",
            "forbidden",
            "unauthorized",
            "access",
            "auth",
            "credential",
        )
    ):
        return ErrorCategory.PERMISSION

    # Check for validation-related errors
    if any(
        keyword in error_str
        for keyword in (
            "invalid",
            "malformed",
            "validation",
            "format",
            "valueerror",
            "typeerror",
            "schema",
            "assertion",
            "assertionerror",
        )
    ):
        return ErrorCategory.VALIDATION

    # Default to permanent for unknown errors
    return ErrorCategory.PERMANENT


_NETWORK_ERROR_TYPES: Final[frozenset[str]] = frozenset(
    {
        "TimeoutError",
        "TimeoutException",
        "ReadTimeout",
        "ConnectTimeout",
        "ConnectError",
        "ConnectionError",
        "ConnectionResetError",
        "ConnectionRefusedError",
    }
)


def _classify_exception(error: BaseException) -> ErrorCategory:
    """Classify by exception type/cause/details first, then message keywords."""
    if isinstance(error, (TimeoutError, ConnectionError)):
        return ErrorCategory.NETWORK
    details = getattr(error, "details", None)
    if isinstance(details, dict):
        error_type = details.get("error_type")
        if isinstance(error_type, str) and error_type in _NETWORK_ERROR_TYPES:
            return ErrorCategory.NETWORK
        detail_error = details.get("error")
        if isinstance(detail_error, str) and detail_error:
            category = _classify_error_text(detail_error)
            if category is not ErrorCategory.PERMANENT:
                return category
    category = _classify_error_text(str(error))
    if category is not ErrorCategory.PERMANENT:
        return category
    cause = error.__cause__ or error.__context__
    if cause is not None and cause is not error:
        cause_category = _classify_exception(cause)
        if cause_category is not ErrorCategory.PERMANENT:
            return cause_category
    return category


def _heal_retryable(error: BaseException) -> bool:
    """Only transient/network failures may consume the L1 retry budget."""
    retryable = getattr(error, "retryable", None)
    if isinstance(retryable, bool):
        return retryable
    return _classify_exception(error) in (
        ErrorCategory.TRANSIENT,
        ErrorCategory.NETWORK,
    )


class _HealAttemptError(WorkflowExecutionError):
    """A heal failure carrying whether L1 may retry it."""

    def __init__(
        self,
        *,
        workflow_id: str,
        message: str,
        details: dict[str, Any],
        retryable: bool,
    ) -> None:
        super().__init__(workflow_id=workflow_id, message=message, details=details)
        self.retryable = retryable


class RecoveryAction:
    """Definition of a recovery action."""

    def __init__(
        self,
        strategy: RecoveryStrategy,
        category: ErrorCategory,
        max_attempts: int = 3,
        backoff_factor: float = 2.0,
        notify_on_failure: bool = False,
        fallback_function: Callable | None = None,
    ):
        self.strategy = strategy
        self.category = category
        self.max_attempts = max_attempts
        self.backoff_factor = backoff_factor
        self.notify_on_failure = notify_on_failure
        self.fallback_function = fallback_function


class ErrorRecoveryManager:
    """Manages error recovery and resilience patterns."""

    def __init__(self, app, heal_record_store: HealRecordStore | None = None):
        self.app = app
        self.logger = logging.getLogger(__name__)
        self.recovery_actions: dict[str, RecoveryAction] = {}
        self.failed_workflows: dict[str, dict[str, Any]] = {}
        self.recovery_history: list[dict[str, Any]] = []
        self.self_heal_rules: RuleStore = RuleStore()
        self.heal_attempts: int = 0
        self.heal_record_store: HealRecordStore = self._resolve_heal_record_store(
            heal_record_store
        )

        # Initialize default recovery patterns
        self._init_default_recovery_patterns()

    def _resolve_heal_record_store(
        self, store: HealRecordStore | None
    ) -> HealRecordStore:
        """Resolve the durable store, defaulting to an in-memory store.

        Only a real :class:`HealRecordStore` is accepted from the app, so a
        mocked app in unit tests cannot accidentally point a manager at the
        real ``STATE_DIR`` file.
        """
        if isinstance(store, HealRecordStore):
            return store
        candidate = getattr(self.app, "heal_record_store", None)
        if isinstance(candidate, HealRecordStore):
            return candidate
        return HealRecordStore()

    async def _record_heal_record(
        self,
        *,
        task_id: str,
        task_kind: Literal["workflow", "dlq_task"],
        action: Literal["heal_workflow", "heal_dead_letter"],
        outcome: Literal["healed", "failed", "exhausted"],
        attempts: int | None = None,
        dlq_task_id: str | None = None,
        error: str | None = None,
        adapter: str | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        """Persist one heal record; a write failure never fails the heal."""
        try:
            record = HealRecord(
                record_id=make_heal_record_id(
                    task_kind=task_kind,
                    task_id=task_id,
                    action=action,
                    outcome=outcome,
                    dlq_task_id=dlq_task_id,
                ),
                task_id=task_id,
                task_kind=task_kind,
                action=action,
                outcome=outcome,
                attempts=attempts,
                dlq_task_id=dlq_task_id,
                error=error,
                adapter=adapter,
            )
        except ValueError as exc:
            self.logger.exception("Failed to build heal record for %s", task_id)
            if errors is not None:
                errors.append(
                    {
                        "source": "heal_records",
                        "task_id": task_id,
                        "error": f"invalid heal record: {exc}",
                    }
                )
            return
        if not await asyncio.to_thread(self.heal_record_store.append, record):
            detail = (
                self.heal_record_store.last_write_error or "failed to write heal record"
            )
            self.logger.error(
                "Failed to persist heal record for %s: %s", task_id, detail
            )
            if errors is not None:
                errors.append(
                    {
                        "source": "heal_records",
                        "task_id": task_id,
                        "error": detail,
                    }
                )

    async def _heal_records_summary(self) -> dict[str, Any]:
        """Count and latest-heal timestamp exposed on the heal surface."""
        store = self.heal_record_store
        try:
            records = await asyncio.to_thread(store.list_records)
            healed = [r.timestamp for r in records if r.outcome == "healed"]
            count = len(records)
            last_healed_at = max(healed) if healed else None
        except _HANDLED_ERRORS:
            self.logger.exception("Failed to read heal records")
            count = 0
            last_healed_at = None
        return {
            "count": count,
            "last_healed_at": (
                last_healed_at.isoformat() if last_healed_at is not None else None
            ),
            "write_failures": store.write_failures,
        }

    def _init_default_recovery_patterns(self):
        """Initialize default recovery patterns for common error types."""
        # Transient errors - retry with exponential backoff
        self.recovery_actions["TRANSIENT"] = RecoveryAction(
            strategy=RecoveryStrategy.RETRY,
            category=ErrorCategory.TRANSIENT,
            max_attempts=5,
            backoff_factor=2.0,
        )

        # Network errors - retry with longer backoff
        self.recovery_actions["NETWORK"] = RecoveryAction(
            strategy=RecoveryStrategy.RETRY,
            category=ErrorCategory.NETWORK,
            max_attempts=3,
            backoff_factor=3.0,
        )

        # Resource errors - try fallback or skip
        self.recovery_actions["RESOURCE"] = RecoveryAction(
            strategy=RecoveryStrategy.FALLBACK,
            category=ErrorCategory.RESOURCE,
            max_attempts=1,
            fallback_function=self._resource_fallback,
        )

        # Permission errors - skip and continue (no point retrying)
        self.recovery_actions["PERMISSION"] = RecoveryAction(
            strategy=RecoveryStrategy.SKIP,
            category=ErrorCategory.PERMISSION,
            max_attempts=1,
        )

        # Permanent errors - skip and continue
        self.recovery_actions["PERMANENT"] = RecoveryAction(
            strategy=RecoveryStrategy.SKIP,
            category=ErrorCategory.PERMANENT,
            max_attempts=1,
        )

    async def classify_error(self, error: Exception) -> ErrorCategory:
        """Classify an error into a category."""
        return _classify_exception(error)

    async def execute_with_resilience(
        self,
        operation: Callable[..., Awaitable[Any]],
        *args,
        workflow_id: str | None = None,
        repo_path: str | None = None,
        max_attempts: int | None = None,
        **kwargs,
    ) -> dict[str, Any]:
        """Execute an operation with resilience and error recovery.

        ``max_attempts`` bounds the total operation executions, including
        the initial call. ``None`` preserves the recovery action's retry
        budget; the heal loop passes ``1`` so its outer ``l1_retry`` is the
        only retry loop and a single attempt never invokes recovery retries
        or fallbacks.
        """
        if max_attempts is not None and max_attempts < 1:
            raise ValueError(
                f"max_attempts must be >= 1 when provided, got {max_attempts}"
            )
        start_time = time.time()

        try:
            result = await operation(*args, **kwargs)
            execution_time = time.time() - start_time

            # Log successful execution
            await self._log_operation_result(
                workflow_id=workflow_id,
                repo_path=repo_path,
                success=True,
                execution_time=execution_time,
                result=result,
            )

            return {
                "success": True,
                "result": result,
                "attempts": 1,
                "execution_time": execution_time,
            }
        except _HANDLED_ERRORS as error:  # classify and recover
            execution_time = time.time() - start_time
            error_category = await self.classify_error(error)

            # Log failed execution
            await self._log_operation_result(
                workflow_id=workflow_id,
                repo_path=repo_path,
                success=False,
                execution_time=execution_time,
                error=str(error),
                error_category=error_category.value,
            )

            if max_attempts is not None and max_attempts <= 1:
                return {
                    "success": False,
                    "result": None,
                    "error": str(error),
                    "error_category": error_category.value,
                    "attempts": 1,
                    "execution_time": execution_time,
                    "recovered": False,
                    "skipped": False,
                }

            # Attempt recovery based on error category
            recovery_result = await self._attempt_recovery(
                error=error,
                error_category=error_category,
                operation=operation,
                args=args,
                kwargs=kwargs,
                workflow_id=workflow_id,
                repo_path=repo_path,
                attempt_limit=max_attempts,
            )

            return {
                "success": recovery_result["success"],
                "result": recovery_result.get("result"),
                "error": recovery_result.get("error"),
                "attempts": recovery_result["attempts"]
                + 1,  # Add 1 for the initial failed attempt
                "execution_time": execution_time,
                "recovered": recovery_result["recovered"],
                "skipped": recovery_result.get("skipped", False),
            }

    async def _attempt_recovery(
        self,
        error: Exception,
        error_category: ErrorCategory,
        operation: Callable[..., Awaitable[Any]],
        args: tuple,
        kwargs: dict,
        workflow_id: str | None = None,
        repo_path: str | None = None,
        attempt_limit: int | None = None,
    ) -> dict[str, Any]:
        """Attempt recovery based on error category and strategy."""
        recovery_action = self.recovery_actions.get(error_category.value.upper())

        if not recovery_action:
            # Use default recovery action
            recovery_action = RecoveryAction(
                strategy=RecoveryStrategy.RETRY, category=error_category, max_attempts=3
            )

        strategy = recovery_action.strategy
        max_attempts = recovery_action.max_attempts
        backoff_factor = recovery_action.backoff_factor
        if attempt_limit is not None:
            max_attempts = min(max_attempts, attempt_limit - 1)

        if strategy == RecoveryStrategy.RETRY:
            return await self._retry_operation(
                operation,
                args,
                kwargs,
                max_attempts,
                backoff_factor,
                workflow_id,
                repo_path,
            )
        if strategy == RecoveryStrategy.FALLBACK and recovery_action.fallback_function:
            return await self._execute_fallback(
                recovery_action.fallback_function, args, kwargs, workflow_id, repo_path
            )
        if strategy == RecoveryStrategy.SKIP:
            return await self._skip_and_continue(error, workflow_id, repo_path)
        if strategy == RecoveryStrategy.NOTIFY:
            await self._notify_error(error, workflow_id, repo_path)
            return {
                "success": False,
                "error": str(error),
                "attempts": 1,
                "recovered": False,
            }
        # Default to retry if no specific strategy
        return await self._retry_operation(
            operation,
            args,
            kwargs,
            max_attempts,
            backoff_factor,
            workflow_id,
            repo_path,
        )

    async def _retry_operation(
        self,
        operation: Callable[..., Awaitable[Any]],
        args: tuple,
        kwargs: dict,
        max_attempts: int,
        backoff_factor: float,
        workflow_id: str | None = None,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        """Retry an operation with exponential backoff."""
        last_exception = None

        for attempt in range(1, max_attempts + 1):
            try:
                if attempt > 1:
                    # Calculate backoff time with jitter
                    backoff_time = min(
                        backoff_factor ** (attempt - 1), 60
                    )  # Cap at 60 seconds
                    jitter = random.uniform(0.1, 0.3) * backoff_time
                    await asyncio.sleep(backoff_time + jitter)

                result = await operation(*args, **kwargs)

                # Log successful retry
                await self._log_recovery_action(
                    workflow_id=workflow_id,
                    repo_path=repo_path,
                    action="retry_success",
                    attempt=attempt,
                    result=result,
                )

                return {
                    "success": True,
                    "result": result,
                    "attempts": attempt,
                    "recovered": True,
                }
            except _HANDLED_ERRORS as e:  # keep the last failure for retry
                last_exception = e
                self.logger.warning(
                    f"Attempt {attempt}/{max_attempts} failed for workflow {workflow_id}: {e}"
                )

                # Log failed retry
                await self._log_recovery_action(
                    workflow_id=workflow_id,
                    repo_path=repo_path,
                    action="retry_failed",
                    attempt=attempt,
                    error=str(e),
                )

        # All retries exhausted
        await self._log_recovery_action(
            workflow_id=workflow_id,
            repo_path=repo_path,
            action="retry_exhausted",
            max_attempts=max_attempts,
            error=str(last_exception),
        )

        return {
            "success": False,
            "error": str(last_exception),
            "attempts": max_attempts,
            "recovered": False,
        }

    async def _execute_fallback(
        self,
        fallback_function: Callable[..., Awaitable[Any]],
        args: tuple,
        kwargs: dict,
        workflow_id: str | None = None,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        """Execute a fallback function."""
        try:
            result = await fallback_function(*args, **kwargs)

            # Log successful fallback
            await self._log_recovery_action(
                workflow_id=workflow_id,
                repo_path=repo_path,
                action="fallback_success",
                result=result,
            )

            return {"success": True, "result": result, "attempts": 1, "recovered": True}
        except _HANDLED_ERRORS as e:  # log fallback failure
            self.logger.error(
                f"Fallback function failed for workflow {workflow_id}: {e}"
            )

            # Log failed fallback
            await self._log_recovery_action(
                workflow_id=workflow_id,
                repo_path=repo_path,
                action="fallback_failed",
                error=str(e),
            )

            return {
                "success": False,
                "error": str(e),
                "attempts": 1,
                "recovered": False,
            }

    async def _skip_and_continue(
        self,
        error: Exception,
        workflow_id: str | None = None,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        """Skip the operation and continue."""
        self.logger.warning(
            f"Skipping operation for workflow {workflow_id} due to error: {error}"
        )

        # Log skip action
        await self._log_recovery_action(
            workflow_id=workflow_id,
            repo_path=repo_path,
            action="skip_operation",
            error=str(error),
        )

        return {
            "success": False,
            "error": str(error),
            "attempts": 1,
            "recovered": True,  # Considered "recovered" as we continued
            "skipped": True,
        }

    async def _notify_error(
        self,
        error: Exception,
        workflow_id: str | None = None,
        repo_path: str | None = None,
    ) -> dict[str, Any]:
        """Notify about the error (placeholder for notification system)."""
        self.logger.error(f"Notifying about error in workflow {workflow_id}: {error}")

        # In a real implementation, this would send notifications
        # via email, Slack, etc.

        return {
            "success": False,
            "error": str(error),
            "attempts": 1,
            "recovered": False,
        }

    async def _resource_fallback(self, *args, **kwargs) -> Any:
        """Fallback function for resource errors."""
        # This is a placeholder - in a real implementation, this would
        # try to use alternative resources or reduce resource usage
        self.logger.info("Executing resource fallback strategy")
        return {
            "status": "fallback_executed",
            "message": "Used alternative resource approach",
        }

    async def _log_operation_result(
        self,
        workflow_id: str | None = None,
        repo_path: str | None = None,
        success: bool = True,
        execution_time: float = 0.0,
        result: Any = None,
        error: str | None = None,
        error_category: str | None = None,
    ):
        """Log operation results for monitoring and analysis."""
        log_entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            "workflow_id": workflow_id,
            "repo_path": repo_path,
            "success": success,
            "execution_time": execution_time,
            "error": error,
            "error_category": error_category,
            "result_summary": str(result)[:200]
            if result
            else None,  # Truncate long results
        }

        # Log to application observability if available
        if self.app.observability:
            if success:
                self.app.observability.log_info(
                    f"Operation completed for workflow {workflow_id}",
                    attributes=log_entry,
                )
            else:
                self.app.observability.log_error(
                    f"Operation failed for workflow {workflow_id}: {error}",
                    attributes=log_entry,
                )

        # Also log to OpenSearch if available
        if self.app.opensearch_integration:
            if success:
                await self.app.opensearch_integration.log_workflow_update(
                    workflow_id=workflow_id,
                    status="operation_completed",
                    message=f"Operation succeeded for workflow {workflow_id}",
                    attributes=log_entry,
                )
            else:
                await self.app.opensearch_integration.log_error(
                    workflow_id=workflow_id,
                    error_msg=f"Operation failed for workflow {workflow_id}",
                    attributes=log_entry,
                )

    async def _log_recovery_action(
        self,
        workflow_id: str | None = None,
        repo_path: str | None = None,
        action: str = "",
        attempt: int | None = None,
        max_attempts: int | None = None,
        result: Any = None,
        error: str | None = None,
    ):
        """Log recovery actions for monitoring."""
        log_entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            "workflow_id": workflow_id,
            "repo_path": repo_path,
            "action": action,
            "attempt": attempt,
            "max_attempts": max_attempts,
            "result": str(result)[:200] if result else None,
            "error": error,
        }

        # Log to application observability if available
        observability = getattr(self.app, "observability", None)
        if observability is not None:
            try:
                observability.log_info(
                    f"Recovery action '{action}' for workflow {workflow_id}",
                    attributes=log_entry,
                )
            except _HANDLED_ERRORS:  # recovery logging is best effort
                self.logger.exception(
                    "Failed to log recovery action to observability: %s", action
                )

        # Also log to OpenSearch if available
        opensearch = getattr(self.app, "opensearch_integration", None)
        if opensearch is not None:
            try:
                await opensearch.log_workflow_update(
                    workflow_id=workflow_id,
                    status="recovery_action",
                    message=f"Recovery action '{action}' for workflow {workflow_id}",
                    attributes=log_entry,
                )
            except _HANDLED_ERRORS:  # recovery logging is best effort
                self.logger.exception(
                    "Failed to log recovery action to OpenSearch: %s", action
                )

    @staticmethod
    def _empty_heal_result() -> dict[str, Any]:
        """The result skeleton returned by one heal pass."""
        return {
            "status": "completed",
            "found": 0,
            "healed": 0,
            "truncated": False,
            "remaining": 0,
            "workflows": {
                "found": 0,
                "healed": 0,
                "pending": 0,
                "deferred_to_dlq": 0,
                "remaining": 0,
                "found_ids": [],
                "healed_ids": [],
            },
            "dlq_tasks": {
                "found": 0,
                "healed": 0,
                "pending": 0,
                "skipped": {},
                "remaining": 0,
                "found_ids": [],
                "healed_ids": [],
            },
            "errors": [],
        }

    async def _collect_blocking_dlq_ids(self, result: dict[str, Any]) -> set[str]:
        """Ids of DLQ tasks that block a direct workflow heal."""
        blocking_dlq_ids: set[str] = set()
        dlq = getattr(self.app, "dlq", None)
        if not isinstance(dlq, DeadLetterQueue):
            return blocking_dlq_ids
        try:
            for status in (
                DeadLetterStatus.PENDING,
                DeadLetterStatus.RETRYING,
                DeadLetterStatus.EXHAUSTED,
            ):
                blocking_dlq_ids.update(
                    task.task_id for task in await dlq.list_tasks(status=status)
                )
        except _HANDLED_ERRORS as e:  # fall through to the workflow path
            self.logger.exception("Error listing dead letter tasks")
            result["errors"].append({"source": "dlq", "error": str(e)})
        return blocking_dlq_ids

    def _select_eligible_workflows(
        self,
        failed_workflows: list[dict[str, Any]],
        workflow_ids: Iterable[str] | None,
        blocking_dlq_ids: set[str],
        wf_counts: dict[str, Any],
    ) -> list[tuple[str, dict[str, Any]]]:
        """Filter failed workflows to this pass's eligible set."""
        if workflow_ids is not None:
            targets = {str(workflow_id) for workflow_id in workflow_ids}
            failed_workflows = [
                workflow
                for workflow in failed_workflows
                if str(workflow.get("id") or workflow.get("workflow_id")) in targets
            ]
        wf_counts["pending"] = len(failed_workflows)
        eligible: list[tuple[str, dict[str, Any]]] = []
        for workflow in failed_workflows:
            workflow_id = workflow.get("id") or workflow.get("workflow_id")
            if not workflow_id:
                continue
            if str(workflow_id) in blocking_dlq_ids:
                self.logger.info(
                    "Deferring failed workflow %s to its queued DLQ task",
                    workflow_id,
                )
                wf_counts["deferred_to_dlq"] += 1
                continue
            eligible.append((str(workflow_id), workflow))
        return eligible

    async def _heal_eligible_workflows(
        self,
        eligible: list[tuple[str, dict[str, Any]]],
        *,
        max_workflows: int,
        deadline: float | None,
        self_heal_stats: dict[str, int],
        wf_counts: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        """Heal eligible failed workflows within the caps and time budget."""
        wf_remaining = 0
        for index, (workflow_id, workflow) in enumerate(eligible):
            if index >= max_workflows:
                wf_remaining = len(eligible) - index
                break
            remaining_seconds = (
                None if deadline is None else deadline - time.monotonic()
            )
            if remaining_seconds is not None and remaining_seconds <= 0:
                wf_remaining = len(eligible) - index
                break
            healed = await self._heal_workflow(
                workflow_id,
                workflow,
                stats=self_heal_stats,
                deadline=deadline,
                errors=result["errors"],
            )
            if healed:
                wf_counts["healed"] += 1
                wf_counts["healed_ids"].append(workflow_id)
                result["healed"] += 1
        wf_counts["remaining"] = wf_remaining

    # Implements: REQ-HEAL-001, REQ-HEAL-002
    async def monitor_and_heal_workflows(
        self,
        *,
        max_workflows: int = DEFAULT_HEAL_MAX_WORKFLOWS,
        max_dlq_tasks: int = DEFAULT_HEAL_MAX_DLQ_TASKS,
        max_seconds: float | None = DEFAULT_HEAL_TIME_BUDGET_SECONDS,
        workflow_ids: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Monitor workflows and attempt to heal failed ones and DLQ tasks.

        This is the single healing implementation reached by the MCP tool,
        the CLI and the background sweeper. It returns structured counts so
        each entry point can report what it found and what it healed. Each
        call processes at most ``max_workflows`` eligible failed workflows
        and ``max_dlq_tasks`` eligible dead-letter tasks. ``max_seconds`` is
        a pass start deadline: ``None`` means no deadline (the operator CLI
        default); once it elapses the pass stops starting new heals and
        reports the leftover work in ``remaining``/``truncated``. An attempt
        already in flight is allowed to finish, so a long adapter run is not
        cancelled without recording its outcome; an in-flight heal's L1
        retry loop also stops retrying when the next backoff would overrun
        the deadline, bounding the overrun to the current attempt.

        ``workflow_ids`` narrows the failed-workflow population to those ids
        (the alert handler uses it so the alerted workflow is healed even when
        it is not among the first ``max_workflows`` failed records); DLQ
        draining is unchanged.

        A failed workflow whose task is still on the dead-letter queue
        (pending, in flight, or exhausted) defers to that task, so the DLQ's
        ``max_retries`` cap is never bypassed by a direct workflow heal.
        Dead-letter tasks whose ``RETRYING`` claim lease has expired are
        reclaimed by the same pass, so a healer that died mid-retry does
        not leave its task blocking its workflow forever.

        Counts are aligned across populations: ``found`` is the number of
        eligible candidates this pass (``workflows.found`` +
        ``dlq_tasks.found``); pending, deferred and skipped work is reported
        separately; ``remaining`` and ``truncated`` report eligible work left
        unprocessed by the caps or the time budget.
        """
        self_heal_stats: dict[str, int] = {"attempts": 0, "rules_recorded": 0}
        result = self._empty_heal_result()
        deadline = (
            None if max_seconds is None else time.monotonic() + max(max_seconds, 0.0)
        )
        blocking_dlq_ids = await self._collect_blocking_dlq_ids(result)
        try:
            # Get every failed workflow: the pass applies its own caps and
            # reports leftover work, so a store-side slice must not silently
            # hide failures past it.
            failed_workflows = await self.app.workflow_state_manager.list_workflows(
                status=ExecutionLifecycle.FAILED, limit=None
            )
            wf_counts: dict[str, Any] = result["workflows"]
            eligible = self._select_eligible_workflows(
                failed_workflows, workflow_ids, blocking_dlq_ids, wf_counts
            )
            wf_counts["found"] = len(eligible)
            wf_counts["found_ids"] = [workflow_id for workflow_id, _ in eligible]
            result["found"] += len(eligible)
            await self._heal_eligible_workflows(
                eligible,
                max_workflows=max_workflows,
                deadline=deadline,
                self_heal_stats=self_heal_stats,
                wf_counts=wf_counts,
                result=result,
            )

            self.logger.info(
                f"Healed {wf_counts['healed']} workflows out of "
                f"{wf_counts['found']} eligible failed workflows "
                f"({wf_counts['pending']} pending, {wf_counts['deferred_to_dlq']} "
                f"deferred to DLQ)"
            )
        except _HANDLED_ERRORS as e:  # keep the sweeper alive
            self.logger.exception("Error in workflow monitoring")
            result["errors"].append({"source": "workflows", "error": str(e)})

        await self._heal_dlq_tasks(
            result,
            max_tasks=max_dlq_tasks,
            deadline=deadline,
            stats=self_heal_stats,
        )

        # Also check for workflows that have been stuck for too long
        await self._check_stuck_workflows()
        result["remaining"] = (
            result["workflows"]["remaining"] + result["dlq_tasks"]["remaining"]
        )
        result["truncated"] = result["remaining"] > 0
        result["self_heal"] = {
            **self_heal_stats,
            "l2_marker": L2Noop.MARKER,
        }
        result["heal_records"] = await self._heal_records_summary()
        return result

    def _partition_dlq_tasks(
        self, tasks: list[FailedTask], now: datetime
    ) -> tuple[dict[str, int], list[FailedTask], list[FailedTask]]:
        """Split tasks into eligible and skipped (recording exhausted ones)."""
        skipped: dict[str, int] = {}
        eligible_tasks: list[FailedTask] = []
        exhausted_tasks: list[FailedTask] = []
        for task in tasks:
            reason = self._dlq_skip_reason(task, now)
            if reason is None:
                eligible_tasks.append(task)
            else:
                skipped[reason] = skipped.get(reason, 0) + 1
                if reason == "exhausted":
                    exhausted_tasks.append(task)
        return skipped, eligible_tasks, exhausted_tasks

    async def _record_dlq_task_healed(
        self,
        task: FailedTask,
        dlq: DeadLetterQueue,
        result: dict[str, Any],
        healed_task_ids: list[str],
    ) -> None:
        """Record workflow completion for a healed task, or restore the task."""
        marked = await self._mark_dlq_task_healed(
            task.task_id, dlq_task_id=task.task_id
        )
        if marked:
            healed_task_ids.append(task.task_id)
            return
        self.logger.error(
            "Healed DLQ task %s but could not record the "
            "workflow completion; restoring the task",
            task.task_id,
        )
        result["errors"].append(
            {
                "task_id": task.task_id,
                "error": "failed to record healed workflow state; DLQ task restored",
            }
        )
        await dlq.restore_task(task, persist=False)
        await self._record_heal_record(
            task_id=task.task_id,
            task_kind="dlq_task",
            action="heal_dead_letter",
            outcome="failed",
            attempts=task.retry_count,
            dlq_task_id=task.task_id,
            error="failed to record healed workflow state; DLQ task restored",
            adapter=task.adapter,
            errors=result["errors"],
        )

    async def _apply_dlq_retry_outcome(
        self,
        task: FailedTask,
        outcome: dict[str, Any],
        *,
        dlq: DeadLetterQueue,
        result: dict[str, Any],
        skipped: dict[str, int],
        healed_task_ids: list[str],
    ) -> bool:
        """Apply one retried DLQ task's outcome; report whether state changed."""
        if outcome.get("success"):
            # Record the workflow completion before the DLQ removal is
            # persisted, so a failed write or crash between the two
            # stores cannot leave the workflow FAILED with its DLQ
            # task gone.
            await self._record_dlq_task_healed(task, dlq, result, healed_task_ids)
            return True
        if outcome.get("skipped"):
            reason = str(outcome.get("reason", "skipped"))
            skipped[reason] = skipped.get(reason, 0) + 1
            if reason != "exhausted":
                return False
            error = outcome.get("error", "Maximum retries exhausted")
            result["errors"].append({"task_id": task.task_id, "error": error})
            await self._log_recovery_action(
                workflow_id=task.task_id,
                action="dlq_task_exhausted",
                result="exhausted",
                error=str(error),
            )
            await self._record_heal_record(
                task_id=task.task_id,
                task_kind="dlq_task",
                action="heal_dead_letter",
                outcome="exhausted",
                attempts=task.retry_count,
                dlq_task_id=task.task_id,
                error=str(error),
                adapter=task.adapter,
                errors=result["errors"],
            )
            return True
        error = outcome.get("error", "retry failed")
        result["errors"].append({"task_id": task.task_id, "error": error})
        await self._record_heal_record(
            task_id=task.task_id,
            task_kind="dlq_task",
            action="heal_dead_letter",
            outcome=("exhausted" if outcome.get("exhausted") else "failed"),
            attempts=task.retry_count,
            dlq_task_id=task.task_id,
            error=str(error),
            adapter=task.adapter,
            errors=result["errors"],
        )
        return True

    async def _retry_one_dlq_task(
        self,
        task: FailedTask,
        *,
        dlq: DeadLetterQueue,
        result: dict[str, Any],
        skipped: dict[str, int],
        healed_task_ids: list[str],
        deadline: float | None,
        stats: dict[str, int] | None,
    ) -> bool:
        """Retry one eligible DLQ task; report whether queue state changed."""
        already_healed = await self._dlq_task_already_healed(task.task_id)
        callback = (
            self._already_healed_retry_callback
            if already_healed
            else partial(
                self._retry_dead_letter_task,
                deadline=deadline,
                stats=stats,
            )
        )
        try:
            outcome = await dlq.retry_task(
                task.task_id,
                callback=callback,
                persist=False,
            )
        except _HANDLED_ERRORS as e:
            self.logger.exception("Error retrying dead letter task %s", task.task_id)
            result["errors"].append({"task_id": task.task_id, "error": str(e)})
            return False
        return await self._apply_dlq_retry_outcome(
            task,
            outcome,
            dlq=dlq,
            result=result,
            skipped=skipped,
            healed_task_ids=healed_task_ids,
        )

    async def _drain_eligible_dlq_tasks(
        self,
        eligible_tasks: list[FailedTask],
        *,
        dlq: DeadLetterQueue,
        result: dict[str, Any],
        skipped: dict[str, int],
        healed_task_ids: list[str],
        max_tasks: int,
        deadline: float | None,
        stats: dict[str, int] | None,
        initial_changed: bool,
    ) -> tuple[bool, int]:
        """Retry eligible tasks within caps/deadline; report changed + remaining."""
        changed = initial_changed
        dlq_remaining = 0
        for index, task in enumerate(eligible_tasks):
            if index >= max_tasks:
                dlq_remaining = len(eligible_tasks) - index
                break
            remaining_seconds = (
                None if deadline is None else deadline - time.monotonic()
            )
            if remaining_seconds is not None and remaining_seconds <= 0:
                dlq_remaining = len(eligible_tasks) - index
                break
            if await self._retry_one_dlq_task(
                task,
                dlq=dlq,
                result=result,
                skipped=skipped,
                healed_task_ids=healed_task_ids,
                deadline=deadline,
                stats=stats,
            ):
                changed = True
        return changed, dlq_remaining

    async def _persist_dlq_state(
        self,
        dlq: DeadLetterQueue,
        result: dict[str, Any],
        healed_task_ids: list[str],
    ) -> bool:
        """Persist changed DLQ state, recording any write failure."""
        try:
            persisted = await dlq.persist_state()
        except _HANDLED_ERRORS as e:
            self.logger.exception("Error persisting dead letter state")
            result["errors"].append({"source": "dlq", "error": str(e)})
            persisted = False
        if not persisted:
            self.logger.error(
                "Dead letter state write failed; %d healed task(s) not committed: %s",
                len(healed_task_ids),
                healed_task_ids,
            )
            result["errors"].append(
                {
                    "source": "dlq",
                    "error": "failed to persist dead letter state",
                    "task_ids": list(healed_task_ids),
                }
            )
        return persisted

    async def _record_healed_dlq_tasks(
        self,
        healed_task_ids: list[str],
        *,
        persisted: bool,
        task_lookup: dict[str, FailedTask],
        dlq_counts: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        """Record heal records and counts for persisted DLQ heals."""
        if not (healed_task_ids and persisted):
            return
        for task_id in healed_task_ids:
            healed_task = task_lookup.get(task_id)
            await self._record_heal_record(
                task_id=task_id,
                task_kind="dlq_task",
                action="heal_dead_letter",
                outcome="healed",
                attempts=(
                    healed_task.retry_count + 1 if healed_task is not None else None
                ),
                dlq_task_id=task_id,
                adapter=healed_task.adapter if healed_task is not None else None,
                errors=result["errors"],
            )
            dlq_counts["healed"] += 1
            dlq_counts["healed_ids"].append(task_id)
            result["healed"] += 1

    async def _heal_dlq_tasks(
        self,
        result: dict[str, Any],
        *,
        max_tasks: int = DEFAULT_HEAL_MAX_DLQ_TASKS,
        deadline: float | None = None,
        stats: dict[str, int] | None = None,
    ) -> None:
        """Drain due pending dead-letter tasks through the workflow runner.

        Stale ``RETRYING`` claims (a healer died mid-retry) are reclaimed
        under the same lease window the retry processor uses; a fresh claim
        stays with the healer that holds it.
        """
        dlq = getattr(self.app, "dlq", None)
        if not isinstance(dlq, DeadLetterQueue):
            return
        now = datetime.now(UTC)
        try:
            pending_tasks = await dlq.list_tasks(status=DeadLetterStatus.PENDING)
            retrying_tasks = await dlq.list_tasks(status=DeadLetterStatus.RETRYING)
        except _HANDLED_ERRORS as e:
            self.logger.exception("Error listing dead letter tasks")
            result["errors"].append({"source": "dlq", "error": str(e)})
            return

        reclaimable_tasks = [
            task
            for task in retrying_tasks
            if dlq.is_retrying_claim_stale(task, now=now)
        ]
        all_tasks = [*pending_tasks, *reclaimable_tasks]
        dlq_counts: dict[str, Any] = result["dlq_tasks"]
        dlq_counts["pending"] = len(pending_tasks)
        skipped, eligible_tasks, exhausted_tasks = self._partition_dlq_tasks(
            all_tasks, now
        )

        dlq_counts["found"] = len(eligible_tasks)
        dlq_counts["found_ids"] = [task.task_id for task in eligible_tasks]
        result["found"] += len(eligible_tasks)
        task_lookup: dict[str, FailedTask] = {task.task_id: task for task in all_tasks}
        changed = False
        dlq_remaining = 0
        exhausted_changed: list[str] = []
        healed_task_ids: list[str] = []
        persisted = True
        try:
            changed = await self._mark_exhausted_dlq_tasks(
                result,
                dlq,
                exhausted_tasks,
                healed_task_ids,
                exhausted_changed,
                deadline=deadline,
                stats=stats,
            )
            changed, dlq_remaining = await self._drain_eligible_dlq_tasks(
                eligible_tasks,
                dlq=dlq,
                result=result,
                skipped=skipped,
                healed_task_ids=healed_task_ids,
                max_tasks=max_tasks,
                deadline=deadline,
                stats=stats,
                initial_changed=changed,
            )
        finally:
            if changed or exhausted_changed:
                persisted = await self._persist_dlq_state(dlq, result, healed_task_ids)

        await self._record_healed_dlq_tasks(
            healed_task_ids,
            persisted=persisted,
            task_lookup=task_lookup,
            dlq_counts=dlq_counts,
            result=result,
        )
        dlq_counts["remaining"] = dlq_remaining
        dlq_counts["skipped"] = skipped
        if skipped:
            self.logger.info("Skipped dead letter tasks: %s", skipped)
        self.logger.info(
            f"Healed {dlq_counts['healed']} dead letter tasks out of "
            f"{dlq_counts['found']} eligible ({dlq_counts['pending']} pending, "
            f"{dlq_counts['remaining']} remaining)"
        )

    async def _mark_exhausted_dlq_tasks(
        self,
        result: dict[str, Any],
        dlq: DeadLetterQueue,
        exhausted_tasks: list[FailedTask],
        healed_task_ids: list[str],
        exhausted_changed: list[str],
        *,
        deadline: float | None = None,
        stats: dict[str, int] | None = None,
    ) -> bool:
        """Move pending tasks at their retry cap to EXHAUSTED.

        ``retry_task`` owns that transition; without it a pending task whose
        ``retry_count`` already reached ``max_retries`` (enqueued with
        ``max_retries=0``, or with its cap lowered) would stay PENDING
        forever. Returns whether the queue state changed so the caller can
        persist once; healed task ids are appended to ``healed_task_ids`` so
        the caller can count them only after persistence succeeds. Each
        transitioned task id is also appended to ``exhausted_changed`` as it
        happens, so a cancellation mid-loop still persists earlier
        EXHAUSTED moves in the caller's ``finally``.
        """
        changed = False
        for task in exhausted_tasks:
            try:
                outcome = await dlq.retry_task(
                    task.task_id,
                    callback=partial(
                        self._retry_dead_letter_task,
                        deadline=deadline,
                        stats=stats,
                    ),
                    persist=False,
                )
            except ValueError:
                # Another healer finished or removed the task meanwhile.
                self.logger.info(
                    "Exhausted dead letter task %s is no longer queued",
                    task.task_id,
                )
                continue
            except asyncio.CancelledError:
                if task.status == DeadLetterStatus.EXHAUSTED:
                    exhausted_changed.append(task.task_id)
                raise
            except _HANDLED_ERRORS as e:
                self.logger.exception(
                    "Error marking exhausted dead letter task %s", task.task_id
                )
                result["errors"].append({"task_id": task.task_id, "error": str(e)})
                continue
            changed = True
            exhausted_changed.append(task.task_id)
            if outcome.get("success"):
                healed_task_ids.append(task.task_id)
            elif outcome.get("reason") == "exhausted":
                error = outcome.get("error", "Maximum retries exhausted")
                await self._log_recovery_action(
                    workflow_id=task.task_id,
                    action="dlq_task_exhausted",
                    result="exhausted",
                    error=str(error),
                )
                await self._record_heal_record(
                    task_id=task.task_id,
                    task_kind="dlq_task",
                    action="heal_dead_letter",
                    outcome="exhausted",
                    attempts=task.retry_count,
                    dlq_task_id=task.task_id,
                    error=str(error),
                    adapter=task.adapter,
                    errors=result["errors"],
                )
        return changed

    @staticmethod
    def _dlq_skip_reason(task: FailedTask, now: datetime) -> str | None:
        """Return why a pending DLQ task is not eligible yet, or None."""
        if task.retry_count >= task.max_retries:
            return "exhausted"
        if task.retry_policy == DLQRetryPolicy.NEVER:
            return "policy_never"
        if task.next_retry_at is None:
            return "not_scheduled"
        if task.next_retry_at > now:
            return "backoff"
        return None

    async def _read_workflow_state(
        self, manager: Any, workflow_id: str
    ) -> dict[str, Any] | None:
        """Read a workflow record from ``manager``, tolerating sync or async get."""
        getter = getattr(manager, "get", None)
        if not callable(getter):
            return None
        try:
            loaded = getter(workflow_id)
            state = await loaded if inspect.isawaitable(loaded) else loaded
        except _HANDLED_ERRORS:  # state lookup is best effort
            self.logger.exception("Failed to read workflow state for %s", workflow_id)
            return None
        return state if isinstance(state, dict) else None

    async def _dlq_task_already_healed(self, dlq_task_id: str) -> bool:
        """Return whether the workflow already carries this DLQ heal marker."""
        manager = getattr(self.app, "workflow_state_manager", None)
        if manager is None:
            return False
        state = await self._read_workflow_state(manager, dlq_task_id)
        return (
            state is not None
            and state.get("status") == ExecutionLifecycle.COMPLETED.value
            and state.get("healed_from_dlq_task_id") == dlq_task_id
        )

    async def _already_healed_retry_callback(
        self, _task: dict[str, Any], _repos: list[str]
    ) -> dict[str, Any]:
        """Marker callback: the workflow was already completed by this heal."""
        return {"status": "already_completed"}

    async def _complete_healed_workflow(
        self,
        workflow_id: str,
        *,
        retry_count: int,
        action: str,
        dlq_task_id: str | None = None,
        record_heal: bool = True,
        adapter: str | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> bool:
        """Write the single completion record for a healed workflow."""
        manager = getattr(self.app, "workflow_state_manager", None)
        if manager is None:
            return True
        updates: dict[str, Any] = {
            "status": ExecutionLifecycle.COMPLETED.value,
            "healed_from_failure": True,
            "retry_count": retry_count,
            "heal_claimed_at": None,
        }
        if dlq_task_id is not None:
            updates["healed_from_dlq_task_id"] = dlq_task_id
        try:
            updated = await manager.update(workflow_id=workflow_id, **updates)
        except _HANDLED_ERRORS:  # keep the heal pass alive
            self.logger.exception(
                "Failed to update healed workflow state for %s", workflow_id
            )
            return False
        if not updated:
            self.logger.error(
                "Workflow state write failed for healed workflow %s", workflow_id
            )
            return False
        await self._log_recovery_action(
            workflow_id=workflow_id,
            action=action,
            attempt=retry_count,
            max_attempts=5,
            result="completed",
        )
        if record_heal:
            if dlq_task_id is not None:
                await self._record_heal_record(
                    task_id=workflow_id,
                    task_kind="dlq_task",
                    action="heal_dead_letter",
                    outcome="healed",
                    attempts=retry_count,
                    dlq_task_id=dlq_task_id,
                    adapter=adapter,
                    errors=errors,
                )
            else:
                await self._record_heal_record(
                    task_id=workflow_id,
                    task_kind="workflow",
                    action="heal_workflow",
                    outcome="healed",
                    attempts=retry_count,
                    adapter=adapter,
                    errors=errors,
                )
        return True

    async def _mark_dlq_task_healed(
        self, workflow_id: str, *, dlq_task_id: str | None = None
    ) -> bool:
        """Mark a workflow completed after its DLQ retry succeeded.

        Idempotent: a workflow already marked completed for the same DLQ task
        is left untouched, so a retry after a crash between the two stores does
        not double-count the completion.
        """
        manager = getattr(self.app, "workflow_state_manager", None)
        if manager is None:
            return True
        marker = dlq_task_id or workflow_id
        state = await self._read_workflow_state(manager, workflow_id)
        if (
            state is not None
            and state.get("status") == ExecutionLifecycle.COMPLETED.value
            and state.get("healed_from_dlq_task_id") == marker
        ):
            persister = getattr(manager, "persist_state", None)
            if callable(persister):
                try:
                    persisted = persister()
                    if inspect.isawaitable(persisted):
                        persisted = await persisted
                except _HANDLED_ERRORS:  # keep the heal pass alive
                    self.logger.exception(
                        "Failed to persist healed workflow state for %s", workflow_id
                    )
                    return False
                if not persisted:
                    self.logger.error(
                        "Workflow state write failed for healed workflow %s",
                        workflow_id,
                    )
                    return False
            return True
        retry_count = state.get("retry_count", 0) if state is not None else 0
        if not isinstance(retry_count, int):
            retry_count = 0
        return await self._complete_healed_workflow(
            workflow_id,
            retry_count=retry_count + 1,
            action="dlq_task_healed",
            dlq_task_id=marker,
            record_heal=False,
        )

    async def _retry_dead_letter_task_once(
        self,
        task: dict[str, Any],
        adapter_name: str,
        repos: list[str],
        task_id: str,
        *,
        stats: dict[str, int] | None = None,
    ) -> Any:
        """Run one single-attempt DLQ retry; raise on a failed result."""
        self.heal_attempts += 1
        if stats is not None:
            stats["attempts"] += 1
        result: Any = await L2Noop.run(
            self.app.execute_workflow,
            task,
            adapter_name,
            repos,
            enqueue_on_failure=False,
        )
        if isinstance(result, dict) and result.get("success") is False:
            raise self._heal_failure_error(task_id, result)
        return result

    async def _retry_dead_letter_task(
        self,
        task: dict[str, Any],
        repos: list[str],
        *,
        deadline: float | None = None,
        stats: dict[str, int] | None = None,
    ) -> Any:
        """Retry callback for dead-letter tasks: re-run the workflow.

        The dead-letter queue owns the retry count and its backoff, so each
        ``retry_task`` call runs one execution through the L1/L2 wrapper (not
        a second retry loop that would multiply ``max_retries``). A failed
        call records an L3 rule under ``heal_dead_letter``; the raised typed
        error lets ``DeadLetterQueue.retry_task`` count one failed attempt
        and release the claim.
        """
        adapter_name = task.get("adapter")
        if not isinstance(adapter_name, str) or not adapter_name:
            raise AdapterError(
                message=("Dead-letter task has no adapter recorded; refusing to guess"),
                details={"task_id": task.get("id")},
            )
        task_id = str(task.get("id") or task.get("task_id") or "dlq_task")
        try:
            return await l1_retry(
                self._retry_dead_letter_task_once,
                task,
                adapter_name,
                repos,
                task_id,
                max_attempts=1,
                base_backoff=HEAL_L1_BASE_BACKOFF_SECONDS,
                deadline=deadline,
                stats=stats,
            )
        except L1RetryExhaustedError as exc:
            cause = exc.cause or exc
            self._record_heal_rule(
                task_id,
                cause,
                adapter_name=adapter_name,
                operation=HEAL_DLQ_RULE_OPERATION,
                stats=stats,
            )
            self.logger.exception(
                "Dead-letter heal for %s failed its single execution",
                task_id,
            )
            raise WorkflowExecutionError(
                workflow_id=task_id,
                message=f"dead-letter heal failed: {cause}",
                adapter_name=adapter_name,
                details={"task_id": task_id, "attempts": 1},
            ) from cause

    async def _heal_workflow(
        self,
        workflow_id: str,
        workflow_state: dict[str, Any],
        *,
        stats: dict[str, int] | None = None,
        deadline: float | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> bool:
        """Claim the workflow for this healer and attempt to heal it."""
        manager = getattr(self.app, "workflow_state_manager", None)
        claimer = getattr(manager, "claim_for_heal", None)
        claim_token: Any = None
        if callable(claimer):
            try:
                claim = claimer(workflow_id)
                claim_token = await claim if inspect.isawaitable(claim) else claim
            except _HANDLED_ERRORS:
                self.logger.exception(
                    "Failed to claim workflow %s for healing", workflow_id
                )
                return False
            if not claim_token:
                self.logger.info(
                    "Skipping workflow %s: heal already in progress or not failed",
                    workflow_id,
                )
                return False
        healed = False
        try:
            healed = await self._heal_claimed_workflow(
                workflow_id,
                workflow_state,
                stats=stats,
                deadline=deadline,
                errors=errors,
            )
        finally:
            if not healed:
                await self._release_workflow_claim(workflow_id, claim_token)
        return healed

    async def _release_workflow_claim(
        self, workflow_id: str, claim_token: Any = None
    ) -> None:
        """Release a heal claim after a failed or aborted attempt.

        The claim token is passed through so the state manager only clears
        the claim this healer still owns.
        """
        manager = getattr(self.app, "workflow_state_manager", None)
        release = getattr(manager, "release_heal_claim", None)
        if not callable(release):
            return
        try:
            outcome = release(workflow_id, claim_token)
            if inspect.isawaitable(outcome):
                await outcome
        except _HANDLED_ERRORS:  # best-effort claim cleanup
            self.logger.exception(
                "Failed to release heal claim for workflow %s", workflow_id
            )

    @staticmethod
    def _heal_failure_error(
        workflow_id: str, result: dict[str, Any]
    ) -> _HealAttemptError:
        """Convert a failed heal result dict into a typed raised error."""
        error_text = str(result.get("error") or "heal attempt failed")
        raw_category = result.get("error_category")
        category: ErrorCategory | None = None
        if isinstance(raw_category, ErrorCategory):
            category = raw_category
        elif isinstance(raw_category, str):
            try:
                category = ErrorCategory(raw_category)
            except ValueError:
                category = None
        raw_type = result.get("error_type")
        if category is None and isinstance(raw_type, str):
            if raw_type in _NETWORK_ERROR_TYPES:
                category = ErrorCategory.NETWORK
        if category is None:
            category = _classify_error_text(error_text)
        retryable = category in (
            ErrorCategory.TRANSIENT,
            ErrorCategory.NETWORK,
        )
        return _HealAttemptError(
            workflow_id=workflow_id,
            message=error_text,
            details={"attempts": result.get("attempts"), "error": error_text},
            retryable=retryable,
        )

    def _record_heal_rule(
        self,
        workflow_id: str,
        cause: BaseException,
        *,
        adapter_name: str | None = None,
        operation: str = HEAL_RULE_OPERATION,
        stats: dict[str, int] | None = None,
    ) -> None:
        """Record an L3 rule for a heal that exhausted L1."""
        context: dict[str, Any] = {
            "workflow_id": workflow_id,
            "l2_marker": L2Noop.MARKER,
        }
        if adapter_name:
            context["adapter_name"] = adapter_name
        before = len(self.self_heal_rules.records)
        rule = extract_rule(operation, cause, context=context)
        record_rule(self.self_heal_rules, rule)
        if stats is not None and len(self.self_heal_rules.records) > before:
            stats["rules_recorded"] += 1

    async def _attempt_heal_workflow(
        self,
        workflow_id: str,
        original_task: dict[str, Any],
        adapter_name: str,
        repos: list[str],
        *,
        stats: dict[str, int] | None = None,
    ) -> None:
        """Run one single-attempt heal and raise on a failed result."""
        self.heal_attempts += 1
        if stats is not None:
            stats["attempts"] += 1
        result: Any = await L2Noop.run(
            self.execute_with_resilience,
            self.app.execute_workflow,
            original_task,
            adapter_name,
            repos,
            workflow_id=workflow_id,
            enqueue_on_failure=False,
            max_attempts=1,
        )
        if not isinstance(result, dict):
            raise _HealAttemptError(
                workflow_id=workflow_id,
                message="heal attempt returned a non-dict result",
                details={},
                retryable=False,
            )
        if not result.get("success"):
            raise self._heal_failure_error(workflow_id, result)
        payload = result.get("result")
        if isinstance(payload, dict) and payload.get("success") is False:
            inner_result: dict[str, Any] = {
                "attempts": result.get("attempts"),
                "error": str(payload.get("error") or "heal attempt failed"),
            }
            for key in ("error_category", "error_type"):
                if key in payload:
                    inner_result[key] = payload[key]
            raise self._heal_failure_error(workflow_id, inner_result)

    # Implements: REQ-HEAL-003
    async def _heal_claimed_workflow(
        self,
        workflow_id: str,
        workflow_state: dict[str, Any],
        *,
        stats: dict[str, int] | None = None,
        deadline: float | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> bool:
        """Attempt to heal a failed workflow this pass has claimed.

        The attempt runs through the self-heal protocol: ``l1_retry`` is the
        sole retry loop around the single-attempt resilience call wrapped by
        ``L2Noop``; only transient/network failures consume its retries and
        the pass deadline stops retries that would overrun it. An exhausted
        attempt records an L3 rule and one heal failure, then returns False
        so the claim is released.
        """
        if stats is None:
            stats = {"attempts": 0, "rules_recorded": 0}
        error_count = len(workflow_state.get("errors", []))
        if error_count > 5:  # Don't endlessly retry
            self.logger.info(
                f"Skipping healing for workflow {workflow_id} - too many errors"
            )
            return False

        original_task = dict(workflow_state.get("task", {}))
        repos = workflow_state.get("repos", [])
        if not original_task or not repos:
            self.logger.warning(
                f"Cannot heal workflow {workflow_id} - missing task or repos"
            )
            return False

        # Update the task ID to indicate this is a retry
        original_task["id"] = (
            f"{original_task.get('id', workflow_id)}_retry_{int(time.time())}"
        )
        adapter_name = original_task.get("adapter") or workflow_state.get(
            "adapter", "llamaindex"
        )

        attempts_before = stats["attempts"]
        try:
            # Never re-enqueue a heal attempt: the original failure is
            # already recorded under ``workflow_id``.
            await l1_retry(
                self._attempt_heal_workflow,
                workflow_id,
                original_task,
                adapter_name,
                repos,
                max_attempts=HEAL_L1_MAX_ATTEMPTS,
                base_backoff=HEAL_L1_BASE_BACKOFF_SECONDS,
                retry_if=_heal_retryable,
                deadline=deadline,
                stats=stats,
            )
            self.logger.info(
                "Successfully healed workflow %s in %s attempt(s)",
                workflow_id,
                stats["attempts"] - attempts_before,
            )
            return await self._finish_healed_workflow_state(
                workflow_id,
                workflow_state,
                adapter=adapter_name,
                errors=errors,
            )
        except L1RetryExhaustedError as exc:
            cause = exc.cause or exc
            self._record_heal_rule(
                workflow_id, cause, adapter_name=adapter_name, stats=stats
            )
            self.logger.exception(
                "Failed to heal workflow %s after %s attempt(s)",
                workflow_id,
                stats["attempts"] - attempts_before,
            )
            await self._record_heal_failure(
                workflow_id,
                workflow_state,
                str(cause),
                outcome="exhausted",
                attempts=stats["attempts"] - attempts_before,
                adapter=adapter_name,
                errors=errors,
            )
            return False
        except _HANDLED_ERRORS as e:  # keep the batch loop alive
            self.logger.exception("Error healing workflow %s", workflow_id)
            await self._record_heal_failure(
                workflow_id,
                workflow_state,
                str(e),
                outcome="failed",
                attempts=stats["attempts"] - attempts_before,
                adapter=adapter_name,
                errors=errors,
            )
            return False

    async def _finish_healed_workflow_state(
        self,
        workflow_id: str,
        workflow_state: dict[str, Any],
        *,
        adapter: str | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> bool:
        """Mark a successfully healed workflow completed; record a failed write."""
        # The retry already finished; a "running" status would be flipped
        # back to failed by the stuck-workflow scan and re-queued forever.
        retry_count = workflow_state.get("retry_count", 0) + 1
        completed = await self._complete_healed_workflow(
            workflow_id,
            retry_count=retry_count,
            action="heal_workflow_completed",
            adapter=adapter,
            errors=errors,
        )
        if not completed:
            await self._record_heal_failure(
                workflow_id,
                workflow_state,
                "failed to persist healed workflow state",
                outcome="failed",
                attempts=retry_count,
                adapter=adapter,
                errors=errors,
            )
            return False
        return True

    # Implements: REQ-HEAL-004
    async def _record_heal_failure(
        self,
        workflow_id: str,
        workflow_state: dict[str, Any],
        error: str,
        *,
        outcome: Literal["failed", "exhausted"] = "failed",
        attempts: int | None = None,
        adapter: str | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        """Append a heal-attempt failure so the error cap can stop retries."""
        await self._record_heal_record(
            task_id=workflow_id,
            task_kind="workflow",
            action="heal_workflow",
            outcome=outcome,
            attempts=attempts,
            error=error,
            adapter=adapter,
            errors=errors,
        )
        manager = getattr(self.app, "workflow_state_manager", None)
        if manager is None:
            return
        entry = {
            "type": "heal",
            "error": error,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        add_error = getattr(manager, "add_error", None)
        try:
            if callable(add_error):
                await add_error(workflow_id, entry)
            else:
                errors = list(workflow_state.get("errors", []))
                errors.append(entry)
                await manager.update(workflow_id=workflow_id, errors=errors)
        except _HANDLED_ERRORS:  # keep the heal pass alive
            self.logger.exception("Failed to record heal failure for %s", workflow_id)
            return
        await self._log_recovery_action(
            workflow_id=workflow_id,
            action="heal_workflow_failed",
            result="failed",
            error=error,
        )

    async def _check_stuck_workflows(self):
        """Check for workflows that have been running for too long.

        Batched: each stuck record is updated with ``persist=False`` and one
        ``persist_state()`` commits the whole set, so reaping N workflows is
        one state write rather than N whole-file rewrites.
        """
        try:
            manager = self.app.workflow_state_manager
            running_workflows = await manager.list_workflows(
                status=ExecutionLifecycle.RUNNING, limit=None
            )

            current_time = datetime.now(UTC)
            timeout_threshold = timedelta(hours=1)
            stuck_ids: list[str] = []
            for workflow in running_workflows:
                updated_at_str = workflow.get("updated_at")
                if not updated_at_str:
                    continue
                try:
                    updated_at = datetime.fromisoformat(updated_at_str)
                except ValueError:
                    continue
                if current_time - updated_at <= timeout_threshold:
                    continue
                workflow_id = workflow.get("id") or workflow.get("workflow_id")
                if workflow_id:
                    stuck_ids.append(str(workflow_id))

            if not stuck_ids:
                return
            persist = getattr(manager, "persist_state", None)
            batched = callable(persist)
            for workflow_id in stuck_ids:
                await manager.update(
                    workflow_id=workflow_id,
                    status="failed",
                    error="Workflow timed out - appears to be stuck",
                    timed_out=True,
                    persist=not batched,
                )
                self.logger.warning(f"Marked stuck workflow {workflow_id} as failed")
            if batched:
                persisted = persist()
                if inspect.isawaitable(persisted):
                    persisted = await persisted
                if persisted is False:
                    self.logger.error(
                        "Stuck-workflow reaper failed to persist batched state"
                    )

        except _HANDLED_ERRORS as e:  # keep the stuck-workflow scan alive
            self.logger.error(f"Error checking for stuck workflows: {e}")

    async def get_recovery_metrics(self) -> dict[str, Any]:
        """Get metrics about recovery operations."""
        # This would aggregate metrics from logs in a real implementation
        return {
            "total_recovery_attempts": len(self.recovery_history),
            "successful_recoveries": len(
                [r for r in self.recovery_history if r.get("success")]
            ),
            "failed_recoveries": len(
                [r for r in self.recovery_history if not r.get("success")]
            ),
            "most_common_error_categories": {},  # Would be computed from logs
            "average_recovery_time": 0.0,  # Would be computed from logs
            "recovery_effectiveness_rate": 0.0,  # Would be computed from logs
        }


class ResiliencePatterns:
    """Higher-level resilience patterns for common scenarios."""

    def __init__(self, app):
        self.app = app
        self.recovery_manager = ErrorRecoveryManager(app)
        self._shutdown_event = asyncio.Event()

    async def resilient_workflow_execution(
        self,
        task: dict[str, Any],
        adapter_name: str,
        repos: list[str],
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute a workflow with built-in resilience patterns."""
        return await self.recovery_manager.execute_with_resilience(
            self.app.execute_workflow_parallel,
            task,
            adapter_name,
            repos,
            user_id=user_id,
            workflow_id=task.get("id", f"resilient_{int(time.time())}"),
        )

    async def resilient_repo_operation(
        self,
        operation: Callable,
        repo_path: str,
        *args,
        workflow_id: str | None = None,
        **kwargs,
    ) -> dict[str, Any]:
        """Execute a repository operation with resilience."""
        return await self.recovery_manager.execute_with_resilience(
            operation, *args, repo_path=repo_path, workflow_id=workflow_id, **kwargs
        )

    async def start_monitoring_service(self):
        """Start the background monitoring and healing service."""

        async def monitoring_loop():
            while not self._shutdown_event.is_set():
                try:
                    summary = await self.recovery_manager.monitor_and_heal_workflows()
                    log_heal_summary(self.app.logger, "Heal sweeper pass", summary)
                    # Check every 5 minutes (with shutdown check)
                    try:
                        await asyncio.wait_for(self._shutdown_event.wait(), timeout=300)
                        break  # Shutdown signaled
                    except TimeoutError:
                        pass  # Normal timeout, continue loop
                except Exception as e:  # resilience sweeper — broad catch keeps the long-running monitoring loop alive across transient errors  # background task — broad catch is the documented contract  # noqa: BLE001, RUF100
                    self.app.logger.error(f"Error in monitoring loop: {e}")
                    # Wait a bit before retrying (with shutdown check)
                    try:
                        await asyncio.wait_for(self._shutdown_event.wait(), timeout=60)
                        break  # Shutdown signaled
                    except TimeoutError:
                        pass  # Normal timeout, continue loop

        # Run the monitoring loop in the background
        asyncio.create_task(monitoring_loop())
        self.app.logger.info("Started resilience monitoring service")

    async def stop_monitoring_service(self):
        """Stop the background monitoring service gracefully."""
        self._shutdown_event.set()
        self.app.logger.info("Stopped resilience monitoring service")
