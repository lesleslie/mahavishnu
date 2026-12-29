"""Canonical status types and normalization for the Bodai ecosystem control plane."""

from __future__ import annotations

import asyncio
import collections
from datetime import UTC, datetime
from enum import StrEnum
import logging
import socket
import time
from typing import TYPE_CHECKING, Any, Protocol, cast, runtime_checkable
import uuid

from pydantic import BaseModel, Field

from mahavishnu.core.errors import MahavishnuError

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from mahavishnu.core.config import MahavishnuSettings

logger = logging.getLogger(__name__)

#: Failures a pluggable status provider can raise: the adapter, workflow,
#: recovery and alert providers and the payloads they return. Covers core
#: ``MahavishnuError`` subclasses, I/O and network failures (``OSError``
#: covers ``TimeoutError``), provider runtime errors (the worker adapter
#: raises ``RuntimeError`` when its manager is unavailable), malformed
#: payloads (``ValueError`` covers pydantic ``ValidationError``) and
#: missing attributes or keys. Anything else is a bug in the report path
#: and propagates.
_PROVIDER_ERRORS: tuple[type[Exception], ...] = (
    MahavishnuError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
)

#: Failures one service probe can raise outside its own HTTP handling: an
#: unparsable timeout or malformed service config
#: (``ValueError``/``TypeError``/``AttributeError``), or a response whose
#: status or body cannot be read as a health document (``ValueError``,
#: which covers pydantic ``ValidationError``).
_PROBE_ERRORS: tuple[type[Exception], ...] = (
    ValueError,
    TypeError,
    AttributeError,
)


class CanonicalStatus(StrEnum):
    """Single canonical status vocabulary for all operator-facing surfaces."""

    OK = "ok"
    WARMING_UP = "warming_up"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"
    DISABLED = "disabled"


class DegradationTrend(StrEnum):
    """Trend direction for a degrading component."""

    IMPROVING = "improving"
    STABLE = "stable"
    WORSENING = "worsening"


class RejectionReason(StrEnum):
    """Reason an adapter was not selected during routing."""

    HEALTH_FAILED = "health_failed"
    CAPABILITY_MISSING = "capability_missing"
    COST_EXCEEDED = "cost_exceeded"
    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    DISABLED = "disabled"


# ---------------------------------------------------------------------------
# Phase 5: Canonical routing observability models
# ---------------------------------------------------------------------------


class FallbackCandidate(BaseModel):
    """An adapter that could serve as a fallback if the primary is unavailable."""

    adapter_name: str
    status: CanonicalStatus
    estimated_latency_ms: float | None = None
    match_score: float | None = None


class CandidateEvaluation(BaseModel):
    """Score and metadata for an adapter considered during a routing decision."""

    adapter_name: str
    score: float
    match_rate: float
    estimated_latency_ms: float | None = None
    cost_estimate_usd: float | None = None


class RejectedAdapter(BaseModel):
    """An adapter that was considered but not selected."""

    adapter_name: str
    reason: RejectionReason
    detail: str | None = None


class RoutingDecision(BaseModel):
    """Canonical operator-facing record of a single routing decision.

    This is the observability model. For the internal adapter resolution
    result see ``mahavishnu.core.task_requirements.AdapterResolutionResult``.

    Ring-buffer note: instances are stored in a bounded per-task-class
    ring buffer (see :class:`RoutingDecisionBuffer`) — never as raw Prometheus
    labels. Only ``task_class`` and ``routing_strategy`` are used as Prometheus
    labels; ``task_id`` / ``decision_id`` are structural metadata only.
    """

    decision_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    task_id: str
    task_class: str
    required_capabilities: list[str] = Field(default_factory=list)
    selected_adapter: str
    candidate_adapters: list[CandidateEvaluation] = Field(default_factory=list)
    rejected_adapters: list[RejectedAdapter] = Field(default_factory=list)
    fallback_used: bool = False
    fallback_chain: list[str] = Field(default_factory=list)
    health_at_decision: dict[str, CanonicalStatus] = Field(default_factory=dict)
    cache_hit: bool = False
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    decision_latency_ms: float = 0.0
    routing_strategy: str = ""
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RoutingReadiness(BaseModel):
    """Routing readiness summary for a given task class."""

    task_class: str
    primary_adapter: str | None = None
    primary_status: CanonicalStatus = CanonicalStatus.UNKNOWN
    fallback_chain: list[FallbackCandidate] = Field(default_factory=list)
    circuit_breakers_open: list[str] = Field(default_factory=list)
    routing_strategy: str = ""
    last_decision: RoutingDecision | None = None


class RoutingDecisionBuffer:
    """Bounded ring buffer for recent routing decisions per task class.

    Stores at most ``maxlen`` decisions per task class. Older entries are
    automatically evicted when the buffer is full.

    Data classification: stores only structural routing metadata — never
    task prompts, user inputs, or response content.
    """

    def __init__(self, maxlen: int = 1000) -> None:
        self._maxlen = maxlen
        self._buffers: dict[str, collections.deque[RoutingDecision]] = {}

    def record(self, decision: RoutingDecision) -> None:
        """Add a routing decision to the ring buffer."""
        key = decision.task_class
        if key not in self._buffers:
            self._buffers[key] = collections.deque(maxlen=self._maxlen)
        self._buffers[key].append(decision)

    def recent(self, task_class: str, limit: int = 10) -> list[RoutingDecision]:
        """Return the most recent decisions for the given task class."""
        buf = self._buffers.get(task_class)
        if not buf:
            return []
        items = list(buf)
        return items[-limit:]

    def all_task_classes(self) -> list[str]:
        return list(self._buffers.keys())

    def clear(self) -> None:
        self._buffers.clear()


# Module-level singleton ring buffer.
_routing_buffer: RoutingDecisionBuffer = RoutingDecisionBuffer()


def get_routing_buffer() -> RoutingDecisionBuffer:
    """Return the module-level routing decision ring buffer."""
    return _routing_buffer


# Mapping from adapter-native statuses to canonical.
# This is the single source of truth for status normalization.
ADAPTER_STATUS_MAP: dict[str, CanonicalStatus] = {
    "healthy": CanonicalStatus.OK,
    "ok": CanonicalStatus.OK,
    "warming_up": CanonicalStatus.WARMING_UP,
    "degraded": CanonicalStatus.DEGRADED,
    "unhealthy": CanonicalStatus.UNHEALTHY,
    "error": CanonicalStatus.UNHEALTHY,
    "not_configured": CanonicalStatus.DISABLED,
}

# Severity ordering for aggregation.
# Higher number = worse status. Used to compute overall status from components.
STATUS_SEVERITY: dict[CanonicalStatus, int] = {
    CanonicalStatus.DISABLED: 0,
    CanonicalStatus.UNKNOWN: 1,
    CanonicalStatus.OK: 2,
    CanonicalStatus.WARMING_UP: 3,
    CanonicalStatus.DEGRADED: 4,
    CanonicalStatus.UNHEALTHY: 5,
}

# Valid status transitions. Any transition not in this set is logged as suspicious.
VALID_TRANSITIONS: dict[CanonicalStatus, set[CanonicalStatus]] = {
    CanonicalStatus.OK: {
        CanonicalStatus.WARMING_UP,
        CanonicalStatus.DEGRADED,
        CanonicalStatus.UNKNOWN,
        CanonicalStatus.DISABLED,
    },
    CanonicalStatus.WARMING_UP: {
        CanonicalStatus.OK,
        CanonicalStatus.DEGRADED,
        CanonicalStatus.UNHEALTHY,
        CanonicalStatus.UNKNOWN,
        CanonicalStatus.DISABLED,
    },
    CanonicalStatus.DEGRADED: {
        CanonicalStatus.OK,
        CanonicalStatus.WARMING_UP,
        CanonicalStatus.UNHEALTHY,
        CanonicalStatus.UNKNOWN,
        CanonicalStatus.DISABLED,
    },
    CanonicalStatus.UNHEALTHY: {
        CanonicalStatus.WARMING_UP,
        CanonicalStatus.DEGRADED,
        CanonicalStatus.UNKNOWN,
        CanonicalStatus.DISABLED,
    },
    CanonicalStatus.UNKNOWN: {
        CanonicalStatus.OK,
        CanonicalStatus.WARMING_UP,
        CanonicalStatus.DEGRADED,
        CanonicalStatus.UNHEALTHY,
        CanonicalStatus.DISABLED,
    },
    CanonicalStatus.DISABLED: {
        CanonicalStatus.OK,
        CanonicalStatus.WARMING_UP,
        CanonicalStatus.UNKNOWN,
    },
}


def normalize_status(raw: str) -> CanonicalStatus:
    """Map an adapter-native status string to the canonical vocabulary.

    Unknown raw values map to UNKNOWN.
    """
    return ADAPTER_STATUS_MAP.get(raw.lower(), CanonicalStatus.UNKNOWN)


def aggregate_statuses(statuses: list[CanonicalStatus]) -> CanonicalStatus:
    """Compute the overall status from a list of component statuses.

    Returns the worst status by severity. Empty list returns UNKNOWN.
    """
    if not statuses:
        return CanonicalStatus.UNKNOWN
    return max(statuses, key=lambda s: STATUS_SEVERITY.get(s, 1))


def is_valid_transition(
    from_status: CanonicalStatus, to_status: CanonicalStatus
) -> bool:
    """Check whether a status transition is valid."""
    return to_status in VALID_TRANSITIONS.get(from_status, set())


def aggregate_with_optional(
    required: list[CanonicalStatus],
    optional: list[CanonicalStatus],
) -> CanonicalStatus:
    """Aggregate statuses with required vs optional semantics.

    Required unhealthy -> overall unhealthy.
    Required degraded -> overall degraded.
    Required warming up -> overall warming up.
    Optional unhealthy -> overall degraded (not unhealthy).
    """
    required_overall = aggregate_statuses(required) if required else CanonicalStatus.OK
    optional_overall = aggregate_statuses(optional) if optional else CanonicalStatus.OK

    if required_overall == CanonicalStatus.UNHEALTHY:
        return CanonicalStatus.UNHEALTHY
    if required_overall == CanonicalStatus.DEGRADED:
        return CanonicalStatus.DEGRADED
    if required_overall == CanonicalStatus.WARMING_UP:
        return CanonicalStatus.WARMING_UP

    # Required is OK or UNKNOWN -- check optional
    if optional_overall == CanonicalStatus.UNHEALTHY:
        return CanonicalStatus.DEGRADED  # Optional downgrades don't fail readiness
    if optional_overall == CanonicalStatus.DEGRADED:
        return CanonicalStatus.DEGRADED

    # If optional is UNKNOWN and required is OK, stay OK
    if optional_overall == CanonicalStatus.UNKNOWN:
        return CanonicalStatus.OK

    return CanonicalStatus.OK


# ---------------------------------------------------------------------------
# Data source protocols (for dependency injection)
# ---------------------------------------------------------------------------


@runtime_checkable
class AdapterProvider(Protocol):
    """Provides adapter instances and health information."""

    def get_adapter(self, name: str) -> Any: ...

    async def get_health(self) -> dict[str, Any]: ...


@runtime_checkable
class AlertProvider(Protocol):
    """Provides active alert data."""

    def get_active_alerts_sync(self) -> list[Any]: ...


@runtime_checkable
class WorkflowProvider(Protocol):
    """Provides workflow state data."""

    async def list_workflows(self, limit: int = 100) -> list[dict[str, Any]]: ...


@runtime_checkable
class RecoveryProvider(Protocol):
    """Provides durable recovery summary data."""

    async def get_recovery_summary(self) -> dict[str, Any] | RecoverySummary: ...


# ---------------------------------------------------------------------------
# Control Plane Phase 2: Report models and EcosystemStatusService
# ---------------------------------------------------------------------------


class SectionError(BaseModel):
    """Error encountered while collecting a report section."""

    section: str
    message: str
    original_exception: str | None = None


class SectionCutOffError(Exception):
    """A section was cut off by its deadline, with what it had found.

    The partial result travels with the exception: a section that ran
    out of time still has the components that did report, and losing
    them would be worse than reporting them late.
    """

    def __init__(self, message: str, partial: Any = None) -> None:
        super().__init__(message)
        self.partial = partial


class ServiceStatus(BaseModel):
    """Health status for a single ecosystem dependency."""

    status: CanonicalStatus
    liveness: CanonicalStatus = CanonicalStatus.UNKNOWN
    readiness: CanonicalStatus = CanonicalStatus.UNKNOWN
    last_check: datetime | None = None
    last_updated_at: datetime | None = None
    capacity_pct: float | None = None
    required: bool = False
    degradation_mode: str | None = None
    latency_ms: float | None = None
    version: str | None = None
    reachable: bool = True
    error: str | None = None


class AdapterStatus(BaseModel):
    """Health status for a single orchestration adapter."""

    status: CanonicalStatus
    last_check: datetime | None = None
    last_updated_at: datetime | None = None
    capabilities: dict[str, CanonicalStatus] = Field(default_factory=dict)
    task_classes: list[str] = Field(default_factory=list)
    degradation_trend: DegradationTrend | None = None
    preference_score: float | None = None


class CapabilityStatus(BaseModel):
    """Health status for a named ecosystem capability."""

    status: CanonicalStatus
    provided_by: list[str] = Field(default_factory=list)
    category: str = ""
    last_verified: datetime | None = None


class WorkflowSummary(BaseModel):
    """High-level workflow execution statistics."""

    active_count: int = 0
    failed_count: int = 0
    recent_count: int = 0
    last_completed_at: datetime | None = None


class RecoverySummary(BaseModel):
    """High-level durable recovery state summary."""

    recovered_workflows: int = 0
    recovered_approvals: int = 0
    recovered_pools: int = 0
    recovered_routing_decisions: int = 0
    mcp_available: bool = False
    last_recovered_at: datetime | None = None


class AlertRef(BaseModel):
    """Reference to a single active alert."""

    severity: str
    source: str
    message: str
    created_at: datetime


class AlertSummary(BaseModel):
    """Aggregated alert counts and top alerts."""

    total_active: int = 0
    by_severity: dict[str, int] = Field(default_factory=dict)
    top_alerts: list[AlertRef] = Field(default_factory=list)


class OperationalRecommendation(BaseModel):
    """Operator guidance derived from the current ecosystem state."""

    severity: CanonicalStatus
    component: str
    message: str
    suggested_command: str | None = None
    runbook_url: str | None = None


class EcosystemStatusReport(BaseModel):
    """Full ecosystem status report with per-section detail."""

    schema_version: str = "1.0"
    status: CanonicalStatus
    generated_at: datetime
    duration_ms: float
    request_id: str | None = None
    services: dict[str, ServiceStatus] = Field(default_factory=dict)
    configured_services: list[str] = Field(default_factory=list)
    adapters: dict[str, AdapterStatus] = Field(default_factory=dict)
    capabilities: dict[str, CapabilityStatus] = Field(default_factory=dict)
    workflows: WorkflowSummary = Field(default_factory=WorkflowSummary)
    recovery: RecoverySummary = Field(default_factory=RecoverySummary)
    alerts: AlertSummary = Field(default_factory=AlertSummary)
    recommendations: list[OperationalRecommendation] = Field(default_factory=list)
    errors: list[SectionError] = Field(default_factory=list)


def build_service_configs(
    settings: MahavishnuSettings | None = None,
) -> dict[str, dict[str, Any]]:
    """Build the ``service_configs`` mapping from the configured fleet.

    One source of truth for every :class:`EcosystemStatusService` call
    site: the ``services:`` block in ``settings/mahavishnu.yaml`` holds
    the fleet's BASE urls, and the status report appends ``/health`` to
    each of them. An endpoint that carries no url is left out — a
    component that was never configured must not appear in the report.

    # req: REQ-FLEETHOOK-003
    """
    from mahavishnu.core.config import get_settings

    resolved = settings if settings is not None else get_settings()
    configs: dict[str, dict[str, Any]] = {}
    for name, endpoint in resolved.fleet_services.endpoints.items():
        if not endpoint.url:
            continue
        configs[name] = {
            "url": endpoint.url,
            "required": endpoint.required,
            "timeout_s": endpoint.timeout_s,
        }
    return configs


#: The default budget for one report section, in milliseconds.
#: It must exceed the slowest configured probe -- the fleet's endpoints
#: allow 5 s each -- or the section is cut off before it can report
#: what it found.
DEFAULT_SECTION_TIMEOUT_MS = 15000


class EcosystemStatusService:
    """Read-only aggregator for ecosystem status.

    Collects health, adapter, monitoring, workflow, and alert signals
    concurrently using asyncio.gather with per-section timeouts.
    No state mutation happens during report generation.

    Data sources can be injected via constructor parameters. When not
    provided, collection methods return empty defaults (graceful degradation).
    """

    def __init__(
        self,
        section_timeout_ms: int = DEFAULT_SECTION_TIMEOUT_MS,
        staleness_threshold_seconds: float = 300.0,
        adapters: dict[str, Any] | None = None,
        alert_provider: AlertProvider | None = None,
        workflow_provider: WorkflowProvider | None = None,
        recovery_provider: RecoveryProvider | None = None,
        service_configs: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.section_timeout_ms = section_timeout_ms
        self.staleness_threshold_seconds = staleness_threshold_seconds
        self._adapters = adapters or {}
        self._alert_provider = alert_provider
        self._workflow_provider = workflow_provider
        self._recovery_provider = recovery_provider
        self._service_configs = service_configs or {}

    async def generate_report(
        self, request_id: str | None = None
    ) -> EcosystemStatusReport:
        """Generate a full ecosystem status report.

        Each section is collected concurrently with independent timeouts.
        A failed section produces an error entry, not an exception.
        """
        start = time.monotonic()
        generated_at = datetime.now(UTC)

        # Collect sections concurrently, each within its own budget. The
        # services section bounds itself: it publishes each probe's
        # result as it completes, so its deadline can cut the wait
        # without cutting the map.
        section_results = await asyncio.gather(
            self._collect_services(),
            self._within_budget(self._collect_adapters()),
            self._within_budget(self._collect_workflows()),
            self._within_budget(self._collect_recovery()),
            self._within_budget(self._collect_alerts()),
            self._within_budget(self._collect_capabilities()),
            return_exceptions=True,
        )

        services: dict[str, ServiceStatus] = {}
        adapters: dict[str, AdapterStatus] = {}
        workflows = WorkflowSummary()
        recovery = RecoverySummary()
        alerts = AlertSummary()
        capabilities: dict[str, CapabilityStatus] = {}
        errors: list[SectionError] = []

        section_names = [
            "services",
            "adapters",
            "workflows",
            "recovery",
            "alerts",
            "capabilities",
        ]
        for name, result in zip(section_names, section_results, strict=False):
            if isinstance(result, BaseException):
                errors.append(
                    SectionError(
                        section=name,
                        message=str(result),
                        original_exception=type(result).__name__,
                    )
                )
                partial = getattr(result, "partial", None)
                if name == "services" and isinstance(partial, dict):
                    # The section was cut off, but it had already
                    # published the components that did report.
                    services = cast("dict[str, ServiceStatus]", partial)
            elif name == "services":
                services = cast("dict[str, ServiceStatus]", result)
            elif name == "adapters":
                adapters = cast("dict[str, AdapterStatus]", result)
            elif name == "workflows":
                workflows = cast("WorkflowSummary", result)
            elif name == "recovery":
                recovery = cast("RecoverySummary", result)
            elif name == "alerts":
                alerts = cast("AlertSummary", result)
            elif name == "capabilities":
                capabilities = cast("dict[str, CapabilityStatus]", result)

        # Compute overall status
        overall = self._overall_service_status(services)

        # Apply staleness detection
        services = cast("dict[str, ServiceStatus]", self._detect_staleness(services))
        adapters = cast("dict[str, AdapterStatus]", self._detect_staleness(adapters))

        # Generate deterministic recommendations (Phase 7)
        recommendations = self._generate_recommendations(services, adapters, alerts)

        duration_ms = (time.monotonic() - start) * 1000

        return EcosystemStatusReport(
            status=overall,
            generated_at=generated_at,
            duration_ms=round(duration_ms, 2),
            request_id=request_id,
            services=services,
            configured_services=list(self._service_configs),
            adapters=adapters,
            capabilities=capabilities,
            workflows=workflows,
            recovery=recovery,
            alerts=alerts,
            recommendations=recommendations,
            errors=errors,
        )

    async def generate_services_report(
        self, request_id: str | None = None
    ) -> EcosystemStatusReport:
        """Focused report for a services/errors request: probes the fleet and nothing else.

        :meth:`generate_report` collects every section, so a caller that
        asks only for ``services`` and ``errors`` (Penny's fleet read) would
        wait on unrelated sections. The envelope keeps its meaning here:
        ``status`` is the overall verdict of the probed services, the
        recommendations are the service-derived ones, and a section cut off
        by its deadline still reports its partial map with deterministic
        configured order plus an ``errors`` entry.
        """
        start = time.monotonic()
        generated_at = datetime.now(UTC)
        services: dict[str, ServiceStatus] = {}
        errors: list[SectionError] = []
        try:
            services = await self._collect_services()
        except SectionCutOffError as exc:
            errors.append(
                SectionError(
                    section="services",
                    message=str(exc),
                    original_exception=type(exc).__name__,
                )
            )
            if isinstance(exc.partial, dict):
                services = cast("dict[str, ServiceStatus]", exc.partial)
        # Mirror generate_report's return_exceptions: an unexpected section
        # failure becomes an error entry, not a raise.
        except Exception as exc:  # noqa: BLE001 - mcp_tool_handler: an unexpected section failure becomes an error entry
            errors.append(
                SectionError(
                    section="services",
                    message=str(exc),
                    original_exception=type(exc).__name__,
                )
            )

        overall = self._overall_service_status(services)
        services = cast("dict[str, ServiceStatus]", self._detect_staleness(services))
        recommendations = self._generate_recommendations(
            services,
            {},
            AlertSummary(),
            include_adapters=False,
            include_alerts=False,
        )
        duration_ms = (time.monotonic() - start) * 1000
        return EcosystemStatusReport(
            status=overall,
            generated_at=generated_at,
            duration_ms=round(duration_ms, 2),
            request_id=request_id,
            services=services,
            configured_services=list(self._service_configs),
            recommendations=recommendations,
            errors=errors,
        )

    async def _within_budget(self, section: Awaitable[Any]) -> Any:
        """Bound one section by the section budget.

        A section that overruns becomes an error entry, not a hang: the
        report says which section did not answer instead of waiting for
        it forever.
        """
        try:
            return await asyncio.wait_for(section, self.section_timeout_ms / 1000)
        except TimeoutError:
            raise TimeoutError(
                f"section exceeded its {self.section_timeout_ms}ms budget"
            ) from None

    def _probe_limits(self, configured_s: float) -> tuple[float, bool]:
        """The effective probe timeout, and whether the budget clamped it.

        The configured timeout is honoured whenever the budget allows
        it: only a margin is reserved, so a component that answers
        inside its own timeout is never reported as unreachable because
        the budget was smaller.

        The margin has to dominate the transport's warm-up: the first
        request in a process overshoots its own timeout by a couple of
        hundred milliseconds, and that overshoot happens outside the
        per-operation timeout. A margin smaller than it would let the
        section's own deadline fire before the probe reported, and the
        section would lose its map. The margin is capped at half the
        budget so a small budget still fits a probe.
        """
        budget_s = self.section_timeout_ms / 1000
        margin_s = min(max(1.0, budget_s * 0.05), budget_s * 0.5)
        effective_s = max(0.001, min(configured_s, budget_s - margin_s))
        return effective_s, effective_s < configured_s

    async def _collect_services(self) -> dict[str, ServiceStatus]:
        """Collect service health from configured dependencies.

        The probes run concurrently and publish their result as it
        completes, so a section that is cut off by its deadline still
        returns the components that did report -- and an entry for every
        component that did not, naming the budget that cut it off. The
        map is never empty because one probe overran, and no component
        is ever missing from it without a reason.
        """
        if not self._service_configs:
            return {}
        names = list(self._service_configs)
        results: dict[str, ServiceStatus] = {}

        async def _probe_and_publish(name: str) -> None:
            try:
                results[name] = await self._probe_service(
                    name, self._service_configs[name]
                )
            except asyncio.CancelledError:
                raise
            except _PROBE_ERRORS as exc:  # one component's failure is its verdict
                results[name] = self._probe_failed(name, exc)

        probes = [asyncio.create_task(_probe_and_publish(name)) for name in names]
        try:
            await asyncio.wait_for(
                asyncio.gather(*probes), self.section_timeout_ms / 1000
            )
        except TimeoutError:
            for name in names:
                if name not in results:
                    results[name] = self._cut_off(name)
            raise SectionCutOffError(
                f"section exceeded its {self.section_timeout_ms}ms budget",
                self._in_configured_order(names, results),
            ) from None
        return self._in_configured_order(names, results)

    @staticmethod
    def _in_configured_order(
        names: list[str], results: dict[str, ServiceStatus]
    ) -> dict[str, ServiceStatus]:
        """The entries that reported, in the configured ``names`` order.

        Probes publish as they finish, so the raw map is completion order;
        the report's order must be the configured order, full or partial.
        """
        return {name: results[name] for name in names if name in results}

    def _cut_off(self, name: str) -> ServiceStatus:
        """A component that did not report before the section's deadline."""
        cfg = self._service_configs.get(name, {})
        return ServiceStatus(
            status=CanonicalStatus.UNKNOWN,
            required=bool(cfg.get("required", False)),
            reachable=False,
            error=f"cut off by the section budget of {self.section_timeout_ms}ms",
            last_check=datetime.now(UTC),
        )

    def _probe_failed(self, name: str, exc: BaseException) -> ServiceStatus:
        """One probe that raised: that component is down, the rest are not."""
        cfg = self._service_configs.get(name, {})
        required = bool(cfg.get("required", False))
        logger.warning("fleet service %r probe raised", name, exc_info=exc)
        return ServiceStatus(
            status=CanonicalStatus.UNKNOWN,
            required=required,
            reachable=False,
            error=f"probe failed: {exc}",
            last_check=datetime.now(UTC),
        )

    async def _probe_service(self, name: str, cfg: dict[str, Any]) -> ServiceStatus:
        """Probe one service's ``/health`` endpoint.

        ``reachable`` is a transport fact: the endpoint answered. Only
        a transport failure -- a timeout, a refused connection, a name
        that does not resolve -- leaves it False.
        """
        import httpx2 as httpx

        url = str(cfg.get("url", ""))
        required = bool(cfg.get("required", False))
        if not url:
            # The shared builder never produces an endpoint without a
            # url; a directly-constructed config may, and then the
            # component is configured but not probeable.
            return ServiceStatus(
                status=CanonicalStatus.DISABLED,
                required=required,
                reachable=False,
            )
        timeout_s, budget_clamped = self._probe_limits(float(cfg.get("timeout_s", 5)))
        try:
            # ``follow_redirects=False`` is httpx's default, but it is
            # stated here on purpose: the probe fetches ONE configured url,
            # and a redirect would turn that into a fetch of an address
            # nobody configured. The url itself is the operator's own
            # configuration -- the committed ``services:`` block, the
            # gitignored local one, or the process's environment -- and
            # nothing that arrives at request time reaches it.
            async with httpx.AsyncClient(
                timeout=timeout_s, follow_redirects=False
            ) as client:
                resp = await client.get(f"{url.rstrip('/')}/health")
        except httpx.TimeoutException:
            if budget_clamped:
                # The budget ran out before the component's own timeout
                # did: that is the caller's budget, not a slow
                # component, and the text has to say which it was.
                return self._unreachable(
                    name,
                    required,
                    f"timeout: section budget of {self.section_timeout_ms}ms reached",
                )
            return self._unreachable(name, required, f"timeout after {timeout_s:g}s")
        except httpx.ConnectError as exc:
            return self._unreachable(name, required, self._connection_reason(exc))
        except Exception:  # health probe over HTTP may fail any library error; report the failure  # background task — broad catch is the documented contract  # noqa: BLE001, RUF100
            logger.warning("fleet service %r probe failed", name, exc_info=True)
            return self._unreachable(name, required, "probe failed")
        return self._service_status(name, required, resp)

    @staticmethod
    def _connection_reason(exc: BaseException) -> str:
        """Say whether the connection was refused or the name did not resolve.

        httpx raises ``ConnectError`` for both, and the distinction is
        only in the chain underneath it: a name that does not resolve
        ends in ``socket.gaierror``, a refused connection in
        ``ConnectionRefusedError``.
        """
        stack: list[BaseException] = [exc]
        visited: set[int] = set()
        while stack:
            current = stack.pop()
            if id(current) in visited:
                continue
            visited.add(id(current))
            if isinstance(current, socket.gaierror):
                return "host not found"
            for linked in (current.__cause__, current.__context__):
                if linked is not None:
                    stack.append(linked)
        return "connection refused"

    @staticmethod
    def _http_status(resp: Any) -> int | None:
        """The HTTP status code of a response, or None if it has none.

        A response that carries no usable status code is not an error:
        the body's status is used instead. A cast that raised here
        would cost every other component its health.
        """
        code = getattr(resp, "status_code", None)
        return code if isinstance(code, int) and not isinstance(code, bool) else None

    def _service_status(self, name: str, required: bool, resp: Any) -> ServiceStatus:
        """Turn a health response into a service status.

        The HTTP status code is a floor, never a ceiling: a 5xx answer
        can never read ``ok``, whatever the body claims, and a 2xx
        answer keeps the status the body reports.
        """
        http_status = self._http_status(resp)
        code_text = "unknown" if http_status is None else str(http_status)
        try:
            body = resp.json()
        except ValueError:  # JSONDecodeError/UnicodeDecodeError are ValueError
            return self._unreadable(
                name, required, f"unrecognised response: HTTP {code_text}, not JSON"
            )
        if not isinstance(body, dict) or "status" not in body:
            return self._unreadable(
                name, required, f"unrecognised response: HTTP {code_text}, no status"
            )
        raw_status = body.get("status")
        status = normalize_status(str(raw_status))
        error = None
        if http_status is None:
            # The HTTP layer exists to be able to overrule the body.
            # When it is silent there is no evidence of health either,
            # so the component cannot read ok -- but the endpoint did
            # answer, so it is reachable.
            if status in (CanonicalStatus.OK, CanonicalStatus.UNKNOWN):
                status = CanonicalStatus.DEGRADED
            error = "no HTTP status code; the body's status was used"
        elif http_status >= 400:
            # The status code is a floor: a server error cannot read as
            # ok, and it is more precise than "unknown" — the component
            # answered, it answered badly.
            if status in (CanonicalStatus.OK, CanonicalStatus.UNKNOWN):
                status = CanonicalStatus.DEGRADED
            error = f"HTTP {http_status}"
        elif status == CanonicalStatus.UNKNOWN:
            error = f"unrecognised status: {raw_status!r}"
        version = body.get("version")
        latency_ms = body.get("latency_ms")
        if not isinstance(latency_ms, (int, float)):
            latency_ms = None
        if error:
            logger.debug("fleet service %r reports %s", name, error)
        return ServiceStatus(
            status=status,
            required=required,
            reachable=True,
            version=str(version) if version is not None else None,
            latency_ms=latency_ms,
            error=error,
            last_check=datetime.now(UTC),
        )

    def _unreadable(self, name: str, required: bool, reason: str) -> ServiceStatus:
        """The endpoint answered, but the answer was not a health document.

        The component is up — it answered. It is not reporting health,
        so its status is degraded rather than ok, and the reason says
        why the answer could not be read.
        """
        logger.debug("fleet service %r answered with %s", name, reason)
        return ServiceStatus(
            status=CanonicalStatus.DEGRADED,
            required=required,
            reachable=True,
            error=reason,
            last_check=datetime.now(UTC),
        )

    def _unreachable(self, name: str, required: bool, reason: str) -> ServiceStatus:
        """A service that did not answer, with the reason it did not."""
        logger.debug("fleet service %r unreachable: %s", name, reason)
        return ServiceStatus(
            status=CanonicalStatus.UNKNOWN,
            required=required,
            reachable=False,
            error=reason,
            last_check=datetime.now(UTC),
        )

    @staticmethod
    def _overall_service_status(services: dict[str, ServiceStatus]) -> CanonicalStatus:
        """Overall status across the probed services.

        A service that did not answer counts as a failure, not as a
        footnote: a required component that is unreachable makes the
        fleet unhealthy, an optional one degrades it. Neither may read
        as "ok". A disabled service is not counted, and an optional
        service that is still warming up does not drag the fleet down.
        """
        active = [
            service
            for service in services.values()
            if service.status != CanonicalStatus.DISABLED
        ]
        if not active:
            return CanonicalStatus.UNKNOWN
        required = [
            CanonicalStatus.UNHEALTHY if not service.reachable else service.status
            for service in active
            if service.required
        ]
        optional = [
            CanonicalStatus.DEGRADED if not service.reachable else service.status
            for service in active
            if not service.required
        ]
        return aggregate_with_optional(required, optional)

    async def _collect_adapters(self) -> dict[str, AdapterStatus]:
        """Collect adapter inventory and health from registered adapters."""
        if not self._adapters:
            return {}
        adapters: dict[str, AdapterStatus] = {}
        for name, adapter in self._adapters.items():
            try:
                health = (
                    await adapter.get_health() if hasattr(adapter, "get_health") else {}
                )
                raw_status = health.get("status", "unknown")
                adapters[name] = AdapterStatus(
                    status=normalize_status(raw_status),
                    last_check=datetime.now(UTC),
                    preference_score=health.get("preference_score"),
                )
            except _PROVIDER_ERRORS:  # adapter.get_health failed; report UNKNOWN
                adapters[name] = AdapterStatus(
                    status=CanonicalStatus.UNKNOWN,
                    last_check=datetime.now(UTC),
                )
        return adapters

    async def _collect_workflows(self) -> WorkflowSummary:
        """Collect workflow summary from StateManager."""
        if not self._workflow_provider:
            return WorkflowSummary()
        try:
            workflows = await self._workflow_provider.list_workflows(limit=100)
            active = sum(1 for w in workflows if w.get("status") == "running")
            failed = sum(1 for w in workflows if w.get("status") == "failed")
            return WorkflowSummary(
                active_count=active,
                failed_count=failed,
                recent_count=len(workflows),
            )
        except _PROVIDER_ERRORS:  # provider unavailable or malformed; empty summary
            return WorkflowSummary()

    async def _collect_recovery(self) -> RecoverySummary:
        """Collect durable recovery summary from the configured provider."""
        if not self._recovery_provider:
            return RecoverySummary()
        try:
            summary = await self._recovery_provider.get_recovery_summary()
            if isinstance(summary, RecoverySummary):
                return summary
            return RecoverySummary.model_validate(summary)
        except _PROVIDER_ERRORS:  # provider or summary validation failed
            return RecoverySummary()

    async def _collect_alerts(self) -> AlertSummary:
        """Collect active alerts from AlertManager."""
        if not self._alert_provider:
            return AlertSummary()
        try:
            alerts = self._alert_provider.get_active_alerts_sync()
            by_severity: dict[str, int] = {}
            top: list[AlertRef] = []
            for a in alerts[:20]:
                sev = (
                    a.severity.value
                    if hasattr(a.severity, "value")
                    else str(a.severity)
                )
                by_severity[sev] = by_severity.get(sev, 0) + 1
                top.append(
                    AlertRef(
                        severity=sev,
                        source=getattr(a, "type", "unknown"),
                        message=getattr(a, "description", "")
                        or getattr(a, "title", ""),
                        created_at=getattr(a, "timestamp", datetime.now(UTC)),
                    )
                )
            return AlertSummary(
                total_active=len(alerts),
                by_severity=by_severity,
                top_alerts=top,
            )
        except _PROVIDER_ERRORS:  # provider unavailable or malformed; empty summary
            return AlertSummary()

    async def _collect_capabilities(self) -> dict[str, CapabilityStatus]:
        """Build the capability inventory from registered adapters (Phase 6).

        Aggregates local adapter capabilities into named ecosystem capabilities
        grouped by category. Remote service capability probes are out of scope
        for this phase — only local adapter metadata is used.

        Categories: orchestration, retrieval, session, storage, quality,
        monitoring, messaging, worker_pool.
        """
        capability_categories: dict[str, str] = {
            "deploy_flows": "orchestration",
            "schedule": "orchestration",
            "monitor_execution": "orchestration",
            "multi_agent": "orchestration",
            "tool_use": "orchestration",
            "rag": "retrieval",
            "vector_search": "retrieval",
            "session": "session",
            "memory": "session",
            "storage": "storage",
            "persist": "storage",
            "quality": "quality",
            "lint": "quality",
            "test": "quality",
            "monitor": "monitoring",
            "alerts": "monitoring",
            "metrics": "monitoring",
            "message": "messaging",
            "broadcast": "messaging",
            "worker": "worker_pool",
            "pool": "worker_pool",
        }

        cap_providers: dict[str, list[str]] = {}
        cap_statuses: dict[str, CanonicalStatus] = {}

        for name, adapter in self._adapters.items():
            try:
                health = (
                    await adapter.get_health() if hasattr(adapter, "get_health") else {}
                )
                adapter_status = normalize_status(health.get("status", "unknown"))
                caps: list[str] = []
                if hasattr(adapter, "capabilities"):
                    caps = list(adapter.capabilities) if adapter.capabilities else []
                elif isinstance(health.get("capabilities"), list):
                    caps = health["capabilities"]
                for cap in caps:
                    if cap not in cap_providers:
                        cap_providers[cap] = []
                        cap_statuses[cap] = adapter_status
                    cap_providers[cap].append(name)
                    if STATUS_SEVERITY.get(adapter_status, 0) > STATUS_SEVERITY.get(
                        cap_statuses[cap], 0
                    ):
                        cap_statuses[cap] = adapter_status
            except _PROVIDER_ERRORS as e:  # one adapter probe must not end the walk
                logger.debug("Adapter capability status skipped: %s", e)

        result: dict[str, CapabilityStatus] = {}
        for cap, providers in cap_providers.items():
            category = next(
                (v for k, v in capability_categories.items() if k in cap.lower()),
                "other",
            )
            result[cap] = CapabilityStatus(
                status=cap_statuses.get(cap, CanonicalStatus.UNKNOWN),
                provided_by=providers,
                category=category,
                last_verified=datetime.now(UTC),
            )
        return result

    def _generate_recommendations(
        self,
        services: dict[str, ServiceStatus],
        adapters: dict[str, AdapterStatus],
        alerts: AlertSummary,
        *,
        include_adapters: bool = True,
        include_alerts: bool = True,
    ) -> list[OperationalRecommendation]:
        """Generate deterministic operator recommendations (Phase 7).

        Rules are evaluated in order. Each unhealthy required component
        produces at least one recommendation. A focused report that did not
        collect adapters or alerts skips those rules rather than reporting
        an uncollected section as empty.
        """
        recs: list[OperationalRecommendation] = []

        for name, svc in services.items():
            if svc.required and svc.status == CanonicalStatus.UNHEALTHY:
                recs.append(
                    OperationalRecommendation(
                        severity=CanonicalStatus.UNHEALTHY,
                        component=name,
                        message=f"Required service '{name}' is unhealthy. Check that it is running.",
                        suggested_command=f"mahavishnu health --service {name}",
                    )
                )
            elif svc.required and svc.status == CanonicalStatus.UNKNOWN:
                recs.append(
                    OperationalRecommendation(
                        severity=CanonicalStatus.DEGRADED,
                        component=name,
                        message=f"Required service '{name}' is unreachable or health check timed out.",
                        suggested_command=f"mahavishnu health --service {name}",
                    )
                )
            elif not svc.required and svc.status in (
                CanonicalStatus.UNHEALTHY,
                CanonicalStatus.DEGRADED,
            ):
                recs.append(
                    OperationalRecommendation(
                        severity=CanonicalStatus.DEGRADED,
                        component=name,
                        message=(
                            f"Optional service '{name}' is {svc.status.value}. "
                            "Some features may be degraded."
                        ),
                        suggested_command=f"mahavishnu health --service {name}",
                    )
                )

        if include_adapters and not adapters:
            recs.append(
                OperationalRecommendation(
                    severity=CanonicalStatus.DEGRADED,
                    component="adapters",
                    message="No adapters registered. Run adapter discovery.",
                    suggested_command="mahavishnu adapter list",
                )
            )
        elif include_adapters:
            for name, adp in adapters.items():
                if adp.status == CanonicalStatus.UNHEALTHY:
                    recs.append(
                        OperationalRecommendation(
                            severity=CanonicalStatus.UNHEALTHY,
                            component=name,
                            message=f"Adapter '{name}' is unhealthy. Inspect recent failures.",
                            suggested_command=f"mahavishnu adapter health --name {name}",
                        )
                    )

        if include_alerts and alerts.total_active > 10:
            recs.append(
                OperationalRecommendation(
                    severity=CanonicalStatus.DEGRADED,
                    component="alerts",
                    message=f"High alert count ({alerts.total_active} active). Check monitoring dashboard.",
                    suggested_command="mahavishnu ecosystem status --sections alerts",
                )
            )

        return recs

    def _detect_staleness(
        self,
        items: dict[str, ServiceStatus] | dict[str, AdapterStatus],
    ) -> dict[str, ServiceStatus] | dict[str, AdapterStatus]:
        """Flag items whose last_check exceeds the staleness threshold as UNKNOWN."""
        now = datetime.now(UTC)
        threshold = self.staleness_threshold_seconds
        updated: dict[str, ServiceStatus | AdapterStatus] = {}

        for key, item in items.items():
            if item.last_check and (now - item.last_check).total_seconds() > threshold:
                item = item.model_copy(update={"status": CanonicalStatus.UNKNOWN})
            updated[key] = item
        return cast("dict[str, ServiceStatus] | dict[str, AdapterStatus]", updated)


__all__ = [
    "ADAPTER_STATUS_MAP",
    "STATUS_SEVERITY",
    "VALID_TRANSITIONS",
    "AdapterStatus",
    "AlertRef",
    "AlertSummary",
    "CandidateEvaluation",
    # Enums
    "CanonicalStatus",
    "CapabilityStatus",
    "DegradationTrend",
    "EcosystemStatusReport",
    # Service
    "EcosystemStatusService",
    # Routing observability models (Phase 5)
    "FallbackCandidate",
    "OperationalRecommendation",
    "RecoverySummary",
    "RejectedAdapter",
    "RejectionReason",
    "RoutingDecision",
    "RoutingDecisionBuffer",
    "RoutingReadiness",
    # Report models
    "SectionError",
    "ServiceStatus",
    "WorkflowSummary",
    "aggregate_statuses",
    "aggregate_with_optional",
    "get_routing_buffer",
    "is_valid_transition",
    # Status helpers
    "normalize_status",
]
