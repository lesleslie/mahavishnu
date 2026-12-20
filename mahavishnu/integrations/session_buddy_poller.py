"""Session-Buddy MCP polling integration for Mahavishnu.

This module provides an async polling service that collects session telemetry
from Session-Buddy via MCP protocol and converts it to OpenTelemetry metrics.

Example:
    >>> from mahavishnu.core import MahavishnuApp
    >>> app = MahavishnuApp()
    >>> poller = app.session_buddy_poller
    >>> # Poller runs automatically in background
    >>> status = await poller.get_status()
    >>> await poller.stop()
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime
import logging
from typing import TYPE_CHECKING, Any, ClassVar

import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.clients.common_mcp_client import CommonMCPClient
from mcp_common.exceptions import MCPServerError

from monitoring.metrics import (
    bodai_bridge_freshness_seconds,
    bodai_bridge_metric_ingest_total,
    bodai_bridge_poll_duration_seconds,
    bodai_bridge_poll_errors_total,
    bodai_bridge_polls_total,
)

from ..core.resilience import RetryExhaustedError, RetryPolicy, retry_async

if TYPE_CHECKING:
    from ..core.config import MahavishnuSettings

logger = logging.getLogger(__name__)

#: Failures of one Session-Buddy MCP round trip: the typed MCP errors
#: (``MCPServerError`` and the transport's ``MCPError``), the
#: ``RetryExhaustedError`` ``retry_async`` raises after retrying
#: ``MCPServerError``, HTTP/socket failures (``httpx.HTTPError``/``OSError``),
#: session-setup ``RuntimeError``, malformed response ``ValueError``, and the
#: ``ExceptionGroup`` anyio raises when streamable HTTP fails to connect.
_MCP_CALL_ERRORS: tuple[type[Exception], ...] = (
    MCPServerError,
    RetryExhaustedError,
    MCPError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
    ValueError,
    ExceptionGroup,
)

#: Failures of one poll step: the MCP round trip above, plus malformed
#: payload shapes (``KeyError``/``TypeError``/``AttributeError``) from
#: ``_convert_to_otel``; unexpected errors propagate.
_POLL_TOOL_ERRORS: tuple[type[Exception], ...] = (
    *_MCP_CALL_ERRORS,
    KeyError,
    TypeError,
    AttributeError,
)

#: Failures of recording one OTel metric: a malformed metric dict
#: (``KeyError``/``TypeError``/``AttributeError``), the fallback
#: ``MockMeter`` rejecting the ``description`` kwarg or a non-numeric
#: payload value reaching ``add``/``record`` (``TypeError``), and a missing
#: observability meter (``AttributeError``).
_OTEL_RECORD_ERRORS: tuple[type[Exception], ...] = (
    KeyError,
    TypeError,
    AttributeError,
)

#: Failures of recording the poll-error counter: the fallback ``MockMeter``
#: rejecting the ``description`` kwarg (``TypeError``) and a missing
#: observability meter or instrument (``AttributeError``).
_ERROR_COUNTER_ERRORS: tuple[type[Exception], ...] = (TypeError, AttributeError)


@dataclass
class PollerStatus:
    """Status of the Session-Buddy poller."""

    running: bool
    poll_cycles: int
    errors: int
    last_poll_time: datetime | None
    last_error: str | None
    circuit_breaker_open: bool


class SessionBuddyPoller:
    """Async MCP poller for Session-Buddy session telemetry.

    This poller periodically calls Session-Buddy MCP tools to collect
    session metrics, workflow statistics, and performance data, then
    converts them to OpenTelemetry metrics and pushes them to Mahavishnu's
    OTel collector.

    Features:
    - Async HTTP-based MCP client
    - Configurable polling interval
    - Graceful degradation on errors
    - Circuit breaker pattern for fault tolerance
    - OTel metric conversion and recording
    - Type-safe configuration

    Attributes:
        config: Mahavishnu configuration
        endpoint: Session-Buddy MCP server URL
        interval: Polling interval in seconds
        logger: Logger instance
    """

    # MCP tools to poll on Session-Buddy
    MCP_TOOLS: ClassVar[list[str]] = [
        "get_activity_summary",
        "get_workflow_metrics",
        "get_session_analytics",
        "get_performance_metrics",
    ]

    def __init__(
        self,
        config: MahavishnuSettings,
        observability_manager: Any | None = None,
    ):
        """Initialize the Session-Buddy poller.

        Args:
            config: Mahavishnu configuration object
            observability_manager: Optional observability manager for OTel metrics
        """
        self.config = config
        self.observability = observability_manager
        self.logger = logging.getLogger(__name__)
        poll_config = config.session_buddy_polling

        # Polling configuration
        self.enabled = poll_config.enabled
        self.endpoint = poll_config.endpoint.rstrip("/")
        self.interval = poll_config.interval_seconds
        self.timeout = poll_config.timeout_seconds
        self.max_retries = poll_config.max_retries
        self.retry_delay = poll_config.retry_delay_seconds
        self.circuit_breaker_threshold = poll_config.circuit_breaker_threshold
        self.metrics_to_collect = poll_config.metrics_to_collect or self.MCP_TOOLS

        # Polling state
        self._running = False
        self._poll_task: asyncio.Task | None = None
        self._mcp: CommonMCPClient | None = None
        self._poll_cycles = 0
        self._errors = 0
        self._consecutive_failures = 0
        self._last_poll_time: datetime | None = None
        self._last_error: str | None = None

        # Circuit breaker state
        self._circuit_breaker_open = False
        self._circuit_breaker_opened_at: datetime | None = None

        self.logger.info(
            f"SessionBuddyPoller initialized: "
            f"enabled={self.enabled}, endpoint={self.endpoint}, interval={self.interval}s"
        )

    async def start(self) -> None:
        """Start the polling loop.

        Creates an async task that polls Session-Buddy metrics
        at the configured interval. Only starts if polling is enabled
        in configuration.

        Raises:
            RuntimeError: If poller is already running
        """
        if not self.enabled:
            self.logger.info("Session-Buddy polling is disabled in configuration")
            return

        if self._running:
            self.logger.warning("Poller is already running")
            return

        self._running = True
        if self._mcp is None:
            self._mcp = CommonMCPClient(base_url=self.endpoint, timeout=self.timeout)

        # Start polling loop
        self._poll_task = asyncio.create_task(self._polling_loop())
        self.logger.info(f"SessionBuddyPoller started (interval={self.interval}s)")

    async def stop(self) -> None:
        """Stop the polling loop.

        Cancels the polling task and closes the HTTP client.
        Waits for the current poll cycle to complete if one is in progress.
        """
        if not self._running:
            return

        self.logger.info("Stopping SessionBuddyPoller...")
        self._running = False

        # Cancel polling task
        if self._poll_task:
            self._poll_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._poll_task
            self._poll_task = None

        # Close MCP client
        if self._mcp is not None:
            await self._mcp.aclose()
            self._mcp = None

        self.logger.info("SessionBuddyPoller stopped")

    async def get_status(self) -> PollerStatus:
        """Get the current status of the poller.

        Returns:
            PollerStatus with current state
        """
        return PollerStatus(
            running=self._running,
            poll_cycles=self._poll_cycles,
            errors=self._errors,
            last_poll_time=self._last_poll_time,
            last_error=self._last_error,
            circuit_breaker_open=self._circuit_breaker_open,
        )

    async def _polling_loop(self) -> None:
        """Main polling loop.

        Polls Session-Buddy metrics at the configured interval.
        Handles errors gracefully and implements circuit breaker pattern.
        """
        try:
            while self._running:
                try:
                    # Check circuit breaker
                    if self._circuit_breaker_open:
                        await self._check_circuit_breaker()

                    # Poll metrics
                    if not self._circuit_breaker_open:
                        await self.poll_once()

                    # Wait for next interval
                    await asyncio.sleep(self.interval)

                except asyncio.CancelledError:
                    self.logger.info("Polling loop cancelled")
                    break
                except (
                    Exception
                ) as e:  # background task — broad catch is the documented contract
                    self.logger.exception("Error in polling loop")
                    self._record_error(f"Polling loop error: {e}")
                    # Continue running despite errors
                    await asyncio.sleep(self.interval)

        finally:
            self.logger.info("Polling loop terminated")

    async def poll_once(self) -> dict[str, Any]:
        """Execute a single polling cycle.

        Calls all configured MCP tools on Session-Buddy and records
        the returned metrics to OpenTelemetry.

        Returns:
            Dictionary with poll results including metrics collected
            and any errors encountered
        """
        if self._mcp is None:
            raise RuntimeError("Poller is not started (MCP client not initialized)")

        poll_start = datetime.now(UTC)
        self._poll_cycles += 1
        self._last_poll_time = poll_start

        self.logger.debug(f"Starting poll cycle #{self._poll_cycles}")

        results = {
            "poll_cycle": self._poll_cycles,
            "timestamp": self._last_poll_time.isoformat(),
            "metrics_collected": [],
            "errors": [],
        }

        # Poll each configured metric
        for tool_name in self.metrics_to_collect:
            if tool_name not in self.MCP_TOOLS:
                self.logger.warning(f"Unknown MCP tool: {tool_name}")
                continue

            try:
                # Call MCP tool
                metric_data = await self._call_mcp_tool(tool_name)

                # Convert to OTel format
                otel_metrics = self._convert_to_otel(tool_name, metric_data)

                # Record metrics
                await self._record_metrics(tool_name, otel_metrics)
                bodai_bridge_metric_ingest_total.labels(
                    source_service="session_buddy",
                    source_tool=tool_name,
                ).inc(len(otel_metrics))

                results["metrics_collected"].append(tool_name)

                # Reset consecutive failures on success
                self._consecutive_failures = 0

            except _POLL_TOOL_ERRORS as e:
                error_msg = f"Failed to poll {tool_name}: {e}"
                self.logger.warning(error_msg)
                results["errors"].append(error_msg)
                self._record_error(error_msg)

        # Check circuit breaker threshold
        if self._consecutive_failures >= self.circuit_breaker_threshold:
            await self._open_circuit_breaker()

        duration_seconds = (datetime.now(UTC) - poll_start).total_seconds()
        poll_status = "error" if results["errors"] else "success"
        bodai_bridge_polls_total.labels(
            source_service="session_buddy",
            status=poll_status,
        ).inc()
        bodai_bridge_poll_duration_seconds.labels(
            source_service="session_buddy",
        ).observe(duration_seconds)
        bodai_bridge_freshness_seconds.labels(
            source_service="session_buddy",
        ).set(0.0 if results["metrics_collected"] else duration_seconds)

        self.logger.debug(
            f"Poll cycle #{self._poll_cycles} completed: "
            f"{len(results['metrics_collected'])} metrics, "
            f"{len(results['errors'])} errors"
        )

        return results

    async def _call_mcp_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Call a Session-Buddy MCP tool via CommonMCPClient.

        Args:
            tool_name: Name of the MCP tool to call
            arguments: Optional tool arguments

        Returns:
            Tool result dictionary

        Raises:
            MCPServerError: If MCP transport fails
            ValueError: If response is invalid
        """
        if self._mcp is None:
            self._mcp = CommonMCPClient(base_url=self.endpoint, timeout=self.timeout)

        payload = arguments or {}
        self.logger.debug(f"Calling MCP tool: {tool_name}")

        policy = RetryPolicy(
            max_attempts=self.max_retries,
            initial_delay_seconds=self.retry_delay,
            backoff_factor=2.0,
            max_delay_seconds=max(
                self.retry_delay * (2 ** max(self.max_retries - 1, 0)), self.retry_delay
            ),
            retryable_exceptions=(MCPServerError,),
        )

        async def _post_tool() -> dict[str, Any]:
            if self._mcp is None:
                raise RuntimeError("session_buddy_poller: MCP client not initialized")
            result = await self._mcp.call_tool(tool_name, payload)
            if not isinstance(result, dict):
                # ValueError is handled below as the invalid-response contract.
                raise ValueError(  # noqa: TRY004 — invalid-response contract is ValueError, not TypeError
                    f"Invalid response type: {type(result)}"
                )  # ValueError is the documented invalid-response contract
            return result

        try:
            result, _attempts = await retry_async(
                _post_tool,
                policy=policy,
                operation=f"session_buddy_poller.{tool_name}",
                dependency="session_buddy",
            )
            return result
        except ValueError as e:
            self.logger.error(f"Invalid response from {tool_name}: {e}")
            raise

    def _convert_to_otel(
        self, tool_name: str, metric_data: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Convert Session-Buddy metric data to OTel format.

        Args:
            tool_name: Name of the MCP tool that provided the data
            metric_data: Raw metric data from Session-Buddy

        Returns:
            List of OTel metric dictionaries with name, type, value, and attributes
        """
        otel_metrics = []

        # Extract result from MCP response
        data = metric_data.get("result", metric_data)
        if not isinstance(data, dict):
            self.logger.warning(f"Invalid metric data for {tool_name}: {type(data)}")
            return []

        # Convert based on tool type
        if tool_name == "get_activity_summary":
            otel_metrics.extend(self._convert_activity_summary(data))
        elif tool_name == "get_workflow_metrics":
            otel_metrics.extend(self._convert_workflow_metrics(data))
        elif tool_name == "get_session_analytics":
            otel_metrics.extend(self._convert_session_analytics(data))
        elif tool_name == "get_performance_metrics":
            otel_metrics.extend(self._convert_performance_metrics(data))
        else:
            self.logger.warning(f"Unknown tool type for OTel conversion: {tool_name}")

        return otel_metrics

    def _convert_activity_summary(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Convert activity summary to OTel metrics."""
        metrics = []

        # Active sessions gauge
        if "active_sessions" in data:
            metrics.append(
                {
                    "name": "session_buddy.sessions.active",
                    "type": "gauge",
                    "value": data["active_sessions"],
                    "attributes": {"source": "session_buddy"},
                }
            )

        # Total sessions counter
        if "total_sessions" in data:
            metrics.append(
                {
                    "name": "session_buddy.sessions.total",
                    "type": "counter",
                    "value": data["total_sessions"],
                    "attributes": {"source": "session_buddy"},
                }
            )

        return metrics

    def _convert_workflow_metrics(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Convert workflow metrics to OTel metrics."""
        metrics = []

        # Workflows completed counter
        if "workflows_completed" in data:
            metrics.append(
                {
                    "name": "session_buddy.workflows.completed",
                    "type": "counter",
                    "value": data["workflows_completed"],
                    "attributes": {"source": "session_buddy"},
                }
            )

        # Workflows failed counter
        if "workflows_failed" in data:
            metrics.append(
                {
                    "name": "session_buddy.workflows.failed",
                    "type": "counter",
                    "value": data["workflows_failed"],
                    "attributes": {"source": "session_buddy"},
                }
            )

        # Average duration histogram
        if "avg_duration" in data:
            metrics.append(
                {
                    "name": "session_buddy.workflow.duration",
                    "type": "histogram",
                    "value": data["avg_duration"],
                    "attributes": {"source": "session_buddy", "stat": "average"},
                }
            )

        return metrics

    def _convert_session_analytics(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Convert session analytics to OTel metrics."""
        metrics = []

        # Total checkpoints counter
        if "total_checkpoints" in data:
            metrics.append(
                {
                    "name": "session_buddy.checkpoints.total",
                    "type": "counter",
                    "value": data["total_checkpoints"],
                    "attributes": {"source": "session_buddy"},
                }
            )

        # Average checkpoint size histogram
        if "avg_checkpoint_size" in data:
            metrics.append(
                {
                    "name": "session_buddy.checkpoint.size",
                    "type": "histogram",
                    "value": data["avg_checkpoint_size"],
                    "attributes": {"source": "session_buddy", "stat": "average"},
                }
            )

        # Session duration histogram
        if "avg_session_duration" in data:
            metrics.append(
                {
                    "name": "session_buddy.session.duration",
                    "type": "histogram",
                    "value": data["avg_session_duration"],
                    "attributes": {"source": "session_buddy", "stat": "average"},
                }
            )

        return metrics

    def _convert_performance_metrics(
        self, data: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Convert performance metrics to OTel metrics."""
        metrics = []

        # CPU usage gauge
        if "cpu_usage" in data:
            metrics.append(
                {
                    "name": "session_buddy.performance.cpu_usage",
                    "type": "gauge",
                    "value": data["cpu_usage"],
                    "attributes": {"source": "session_buddy", "unit": "percent"},
                }
            )

        # Memory usage gauge
        if "memory_usage" in data:
            metrics.append(
                {
                    "name": "session_buddy.performance.memory_usage",
                    "type": "gauge",
                    "value": data["memory_usage"],
                    "attributes": {"source": "session_buddy", "unit": "mb"},
                }
            )

        # Response time histogram
        if "response_time" in data:
            metrics.append(
                {
                    "name": "session_buddy.performance.response_time",
                    "type": "histogram",
                    "value": data["response_time"],
                    "attributes": {"source": "session_buddy", "unit": "ms"},
                }
            )

        return metrics

    async def _record_metrics(
        self, tool_name: str, otel_metrics: list[dict[str, Any]]
    ) -> None:
        """Record metrics to OpenTelemetry.

        Args:
            tool_name: Name of the tool that provided the metrics
            otel_metrics: List of OTel metric dictionaries
        """
        if not self.observability:
            self.logger.debug("No observability manager, skipping metric recording")
            return

        for metric in otel_metrics:
            try:
                metric_name = metric["name"]
                metric_type = metric["type"]
                value = metric["value"]
                attributes = metric.get("attributes", {})

                # Record based on metric type
                if metric_type == "counter":
                    # Create or get counter instrument
                    counter = self.observability.meter.create_counter(
                        metric_name, description=f"Session-Buddy metric: {metric_name}"
                    )
                    counter.add(value, attributes)

                elif metric_type == "gauge":
                    # Create or get gauge instrument (using up-down counter)
                    gauge = self.observability.meter.create_up_down_counter(
                        metric_name, description=f"Session-Buddy metric: {metric_name}"
                    )
                    gauge.add(value, attributes)

                elif metric_type == "histogram":
                    # Create or get histogram instrument
                    histogram = self.observability.meter.create_histogram(
                        metric_name, description=f"Session-Buddy metric: {metric_name}"
                    )
                    histogram.record(value, attributes)

                self.logger.debug(f"Recorded OTel metric: {metric_name} = {value}")

            except _OTEL_RECORD_ERRORS as e:
                self.logger.warning(
                    f"Failed to record metric {metric.get('name')}: {e}"
                )

    def _record_error(self, error_message: str) -> None:
        """Record an error and update error counters.

        Args:
            error_message: Error message to record
        """
        self._errors += 1
        self._consecutive_failures += 1
        self._last_error = error_message
        bodai_bridge_poll_errors_total.labels(
            source_service="session_buddy",
            error_type="poll_error",
        ).inc()

        # Record error metric
        if self.observability:
            try:
                error_counter = self.observability.meter.create_counter(
                    "session_buddy_poller.poll_errors",
                    description="Total polling errors",
                )
                error_counter.add(1, {"source": "session_buddy_poller"})
            except _ERROR_COUNTER_ERRORS as e:
                logger.debug("Metric recording skipped: %s", e)

    async def _open_circuit_breaker(self) -> None:
        """Open the circuit breaker to stop polling.

        Opens the circuit breaker when consecutive failures exceed threshold.
        """
        self._circuit_breaker_open = True
        self._circuit_breaker_opened_at = datetime.now(UTC)

        self.logger.error(
            f"Circuit breaker opened after {self._consecutive_failures} consecutive failures"
        )

    async def _check_circuit_breaker(self) -> None:
        """Check if circuit breaker should be closed.

        Attempts to close the circuit breaker after a cooldown period.
        """
        if not self._circuit_breaker_open:
            return

        # Wait for cooldown period (5 * interval)
        if self._circuit_breaker_opened_at:
            cooldown_end = self._circuit_breaker_opened_at.timestamp() + (
                self.interval * 5
            )
            if datetime.now(UTC).timestamp() < cooldown_end:
                return  # Still in cooldown

        # Attempt to close circuit breaker
        self.logger.info("Attempting to close circuit breaker...")
        self._circuit_breaker_open = False
        self._consecutive_failures = 0
        self._circuit_breaker_opened_at = None
