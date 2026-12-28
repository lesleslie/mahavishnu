"""Enhanced observability module for Mahavishnu."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
import json
import logging
import math
import os
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

    from mahavishnu.observability.sampler import MetricSampler

    from ..core.config import MahavishnuSettings

# Try to import OpenTelemetry components
#
# The OTLP *exporter* imports are deliberately NOT at module scope.
# ``opentelemetry.exporter.otlp.proto.grpc`` pulls in grpcio, and grpcio's
# background threads make every ``fork()`` in this process unsafe on macOS:
# the child inherits a libdispatch ``dispatch_once`` that the vanished thread
# owned, and dies with SIGILL ("BUG IN CLIENT OF LIBDISPATCH: trying to lock
# recursively"). Mahavishnu forks constantly -- git, tmux, workers, the
# plan-index rebuild -- so a grpc-loaded process kills its own children.
# See ``docs/decisions/2026-11-16-no-grpc-in-forking-processes.md``.
#
# The exporters are therefore imported lazily, inside the builders below, and
# the transport is chosen per signal.
try:
    from opentelemetry import metrics, trace
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    OTEL_AVAILABLE = True
except ImportError:
    OTEL_AVAILABLE = False

# OTLP transport selection. Mirrors ``mcp_common.server.producer_telemetry``
# so the launcher-installed provider and this module never disagree about
# which transport they speak.
_OTLP_PROTOCOL_ENV = "OTEL_EXPORTER_OTLP_PROTOCOL"
_DEFAULT_OTLP_PROTOCOL = "http/protobuf"
_TRACES_PATH = "/v1/traces"
_METRICS_PATH = "/v1/metrics"

# Logfire span export. The Logfire CLI writes a project write token to
# ``.logfire/logfire_credentials.json`` and the SDK reads it alongside
# ``LOGFIRE_TOKEN`` / ``LOGFIRE_BASE_URL``; Mahavishnu reads the same places so
# a local ``logfire init`` works without another config knob. The exporter is
# added beside the existing Akosha exporter on the active tracer provider --
# never as a second provider.
_LOGFIRE_TOKEN_ENV = "LOGFIRE_TOKEN"
_LOGFIRE_BASE_URL_ENV = "LOGFIRE_BASE_URL"
_LOGFIRE_CREDENTIALS_DIR_ENV = "LOGFIRE_CREDENTIALS_DIR"
_LOGFIRE_DEFAULT_CREDENTIALS_DIR = ".logfire"
_LOGFIRE_CREDENTIALS_FILENAME = "logfire_credentials.json"
_LOGFIRE_DEFAULT_BASE_URL = "https://logfire-us.pydantic.dev"
_LOGFIRE_TOKEN_REGION = re.compile(r"^pylf_v[0-9]+_(?P<region>[a-z]+)_")
_LOGFIRE_REGION_BASE_URLS: dict[str, str] = {
    "us": "https://logfire-us.pydantic.dev",
    "eu": "https://logfire-eu.pydantic.dev",
    "stagingus": "https://logfire-us.pydantic.info",
    "stagingeu": "https://logfire-eu.pydantic.info",
}
_LOGFIRE_PROCESSOR_MARKER = "_mahavishnu_logfire_exporter"
"""Attribute marking a span processor this module attached, so a repeated init cannot duplicate it."""

#: Failures from reading an optional settings block: the settings object is
#: missing the attribute (``AttributeError``), or the value cannot be coerced
#: to ``float``/``int``/``str``/``bool`` (``TypeError``/``ValueError``).
#: Pydantic ``ValidationError`` is a ``ValueError`` subclass.
_CONFIG_ERRORS: tuple[type[Exception], ...] = (AttributeError, TypeError, ValueError)

#: Failures in context propagation helpers (OTel propagation / context attach).
_OTEL_CONTEXT_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    AttributeError,
    RuntimeError,
    TypeError,
    ValueError,
)

#: Failures initializing OpenTelemetry or flushing/shutting down its providers:
#: a partial or broken install (``ImportError`` from the lazy exporter import),
#: malformed endpoints or provider arguments (``ValueError``/``TypeError``),
#: missing SDK attributes (``AttributeError``), and provider setup/export
#: failures (``RuntimeError``/``OSError``). The callees are
#: ``Resource.create``, ``TracerProvider``, ``MeterProvider``,
#: ``PeriodicExportingMetricReader``, ``SystemMetricsInstrumentor().instrument``,
#: and ``get_meter_provider()`` / ``get_tracer_provider()`` on
#: ``force_flush`` and ``shutdown``.
_OTEL_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    AttributeError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)

#: Failures in a best-effort OTel metric instrument write (``Counter.add`` /
#: ``UpDownCounter.add``): amount/attribute validation raises
#: ``TypeError``/``ValueError``, a partially initialized instrument may lack
#: the method (``AttributeError``), and a stub or reader can raise
#: ``RuntimeError``.
_OTEL_METRIC_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    RuntimeError,
    TypeError,
    ValueError,
)

#: Failures in best-effort OTel span emission (``Tracer.start_as_current_span``
#: and the span attribute builders): SDK span lifecycle errors raise
#: ``RuntimeError``/``TypeError``/``ValueError``, missing attributes raise
#: ``AttributeError``, and ``socket.gethostname()`` can raise ``OSError``.
_OTEL_SPAN_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)

#: Failures in a best-effort detector ``reset()``: a custom detector may lack
#: the method (``AttributeError``) or fail while clearing state
#: (``RuntimeError``/``TypeError``/``ValueError``).
_DETECTOR_RESET_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    RuntimeError,
    TypeError,
    ValueError,
)


def _resolve_otlp_protocol() -> str:
    """Resolve the OTLP transport: ``http/protobuf`` or ``grpc``.

    ``http/protobuf`` is the default, and it is the default for a reason:
    the substrate speaks OTLP/HTTP on :4318, and HTTP keeps grpcio out of a
    process that forks. An operator who explicitly asks for gRPC gets it --
    but must then live with the fork hazard documented in the decision above.
    """
    return (os.getenv(_OTLP_PROTOCOL_ENV) or _DEFAULT_OTLP_PROTOCOL).strip().lower()


def _http_signal_endpoint(endpoint: str, signal_path: str) -> str:
    """Give an explicit OTLP/HTTP endpoint its signal path.

    The HTTP exporter treats an explicit endpoint as the complete URL, so a
    base URL like ``http://127.0.0.1:4318`` would be posted to as-is and the
    receiver would answer 404. Appending the path when it is missing makes
    an explicit endpoint mean the same thing as the environment variable it
    mirrors.
    """
    trimmed = endpoint.rstrip("/")
    if trimmed.endswith(signal_path):
        return trimmed
    return f"{trimmed}{signal_path}"


def _build_span_exporter(endpoint: str, protocol: str) -> Any:
    """Build the OTLP span exporter for ``protocol``.

    The gRPC branch is the only thing in the codebase that imports grpcio,
    and it is imported lazily so that a process which never exports over
    gRPC never maps ``cygrpc`` at all.
    """
    if protocol.startswith("grpc"):
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
            OTLPSpanExporter,
        )

        return OTLPSpanExporter(endpoint=endpoint)

    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    return OTLPSpanExporter(endpoint=_http_signal_endpoint(endpoint, _TRACES_PATH))


def _build_metric_exporter(endpoint: str, protocol: str) -> Any:
    """Build the OTLP metric exporter for ``protocol``."""
    if protocol.startswith("grpc"):
        from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import (
            OTLPMetricExporter,
        )

        return OTLPMetricExporter(endpoint=endpoint)

    from opentelemetry.exporter.otlp.proto.http.metric_exporter import (
        OTLPMetricExporter,
    )

    return OTLPMetricExporter(endpoint=_http_signal_endpoint(endpoint, _METRICS_PATH))


def _read_logfire_credentials() -> dict[str, Any]:
    """Read the project credentials file the Logfire CLI writes.

    The file lives in ``.logfire`` under the working directory (or
    ``LOGFIRE_CREDENTIALS_DIR``). Missing, unreadable, or malformed files are
    treated as unconfigured: a local Logfire file must never stop boot.
    """
    directory = (
        os.getenv(_LOGFIRE_CREDENTIALS_DIR_ENV) or _LOGFIRE_DEFAULT_CREDENTIALS_DIR
    )
    path = Path(directory) / _LOGFIRE_CREDENTIALS_FILENAME
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(key): value for key, value in raw.items()}


def _logfire_base_url_for_token(token: str) -> str:
    """The Logfire region named by the write token, defaulting to US like the SDK."""
    match = _LOGFIRE_TOKEN_REGION.match(token)
    region = match.group("region") if match is not None else "us"
    return _LOGFIRE_REGION_BASE_URLS.get(region, _LOGFIRE_DEFAULT_BASE_URL)


def _logfire_export_config() -> tuple[str, str] | None:
    """Resolve ``(base_url, token)`` for Logfire span export, or ``None``.

    ``LOGFIRE_TOKEN`` and ``LOGFIRE_BASE_URL`` win over the CLI's credential file;
    the token is the project write token and is never logged. With no token
    configured, export stays on the existing OTLP destination only.
    """
    env_token = (os.getenv(_LOGFIRE_TOKEN_ENV) or "").strip()
    env_base_url = (os.getenv(_LOGFIRE_BASE_URL_ENV) or "").strip()
    if env_token:
        # An environment token need not name the project in the credential file:
        # use its own region, or LOGFIRE_BASE_URL, rather than the file's server.
        return env_base_url or _logfire_base_url_for_token(env_token), env_token
    credentials = _read_logfire_credentials()
    file_token = credentials.get("token")
    if not isinstance(file_token, str) or not (token := file_token.strip()):
        return None
    file_base_url = credentials.get("logfire_api_url")
    file_base = file_base_url.strip() if isinstance(file_base_url, str) else ""
    return env_base_url or file_base or _logfire_base_url_for_token(token), token


def _build_logfire_span_exporter(base_url: str, token: str) -> Any:
    """Build the OTLP/HTTP exporter for Logfire's traces endpoint.

    Logfire authenticates OTLP with the project write token in a plain
    ``Authorization`` header (not ``Bearer``), matching the Logfire SDK.
    """
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    return OTLPSpanExporter(
        endpoint=_http_signal_endpoint(base_url, _TRACES_PATH),
        headers={"Authorization": token},
    )


def _build_logfire_span_processor() -> SpanProcessor | None:
    """Build a Logfire span processor, or ``None`` when no write token is configured."""
    config = _logfire_export_config()
    if config is None:
        return None
    base_url, token = config
    return BatchSpanProcessor(_build_logfire_span_exporter(base_url, token))


def _has_logfire_processor(trace_provider: Any) -> bool:
    """Whether ``trace_provider`` already carries a Logfire processor this module added."""
    active = getattr(trace_provider, "_active_span_processor", None)
    processors = getattr(active, "_span_processors", None)
    if processors is None:
        processors = getattr(trace_provider, "processors", ())
    return any(
        getattr(processor, _LOGFIRE_PROCESSOR_MARKER, False)
        for processor in processors or ()
    )


def _add_logfire_span_processor(trace_provider: Any) -> bool:
    """Add the Logfire exporter to an existing SDK tracer provider.

    Returns whether it was added. Attaching beside the provider's existing
    processors preserves the Akosha export instead of replacing it with a second
    provider; a non-SDK provider (such as the proxy) takes none, and a provider
    that already carries the exporter is left alone.
    """
    add_processor = getattr(trace_provider, "add_span_processor", None)
    if not callable(add_processor) or _has_logfire_processor(trace_provider):
        return False
    processor = _build_logfire_span_processor()
    if processor is None:
        return False
    try:
        setattr(processor, _LOGFIRE_PROCESSOR_MARKER, True)
    except AttributeError:
        pass
    add_processor(processor)
    return True


# ``SystemMetricsInstrumentor`` is an *optional* dependency — only required
# when the operator wants auto-instrumented host CPU/RAM metrics. The
# 2026-09-28 trace-pipeline Phase 1.5 fix: isolate its import from the
# core OTel block so a missing ``opentelemetry-instrumentation-system-
# metrics`` doesn't poison OTEL_AVAILABLE (which would silently fall
# back to MockTracer and break the mcp_tool_call feed end-to-end).
try:
    from opentelemetry.instrumentation.system_metrics import (  # ty: ignore[import-not-found]
        SystemMetricsInstrumentor,
    )

    SYSTEM_METRICS_AVAILABLE = True
except ImportError:
    SystemMetricsInstrumentor = None
    SYSTEM_METRICS_AVAILABLE = False


# The mock fallbacks are what ``_init_fallback_components()`` uses when the
# real OpenTelemetry is unavailable.
#
# They are defined UNCONDITIONALLY, and that matters: they used to live in
# the ``except ImportError`` block of the OPTIONAL system-metrics import, so
# they existed exactly when they were least needed -- system-metrics
# installed (the normal case) meant the block did not run, and the fallback
# path raised ``NameError: name 'MockTracer' is not defined`` instead of
# falling back. It also tied the core OTel availability to an unrelated
# optional package.
def inject_trace_context(carrier: dict[str, str] | None = None) -> dict[str, str]:
    """Inject the current span context as W3C ``traceparent``/``tracestate``.

    Returns the carrier dictionary (lower-case W3C keys), or the untouched
    empty carrier when OTel is unavailable or no span is recording.
    """
    target: dict[str, str] = {} if carrier is None else carrier
    if not OTEL_AVAILABLE:
        return target
    try:
        from opentelemetry.propagate import inject as _inject

        _inject(target)
    except _OTEL_CONTEXT_ERRORS:  # propagation is best-effort
        pass
    return target


def current_trace_env() -> dict[str, str]:
    """Return ``TRACEPARENT``/``TRACESTATE`` for a child process environment.

    Used by the worker launch environment (``workers/shell_backend.py``) so
    the worker's own spans join the control plane's span tree.
    """
    carrier = inject_trace_context()
    env: dict[str, str] = {}
    traceparent = carrier.get("traceparent")
    if traceparent:
        env["TRACEPARENT"] = traceparent
    tracestate = carrier.get("tracestate")
    if tracestate:
        env["TRACESTATE"] = tracestate
    return env


@contextmanager
def trace_context_scope(carrier: Mapping[str, str] | None) -> Generator[None]:
    """Run a block with the span context in ``carrier`` as current.

    An engine submission path that carries a W3C carrier (Prefect flow
    parameters, Hatchet input, an Agno call) enters this scope so its own
    tracer parents under the control plane's workflow span. Empty or
    unavailable context is a no-op.
    """
    if not carrier or not OTEL_AVAILABLE:
        yield
        return
    normalized = {str(key).lower(): value for key, value in carrier.items()}
    try:
        from opentelemetry import context as otel_context
        from opentelemetry.propagate import extract as _extract

        token = otel_context.attach(_extract(normalized))
    except _OTEL_CONTEXT_ERRORS:  # propagation is best-effort
        yield
        return
    try:
        yield
    finally:
        try:
            otel_context.detach(token)
        except _OTEL_CONTEXT_ERRORS:  # detach best-effort after a failed scope
            pass


class MockCounter:
    def add(self, amount: int, attributes: dict[str, str] | None = None):
        pass


class MockHistogram:
    def record(self, amount: float, attributes: dict[str, str] | None = None):
        pass


class MockUpDownCounter:
    def add(self, amount: int, attributes: dict[str, str] | None = None):
        pass


class MockTracer:
    def start_as_current_span(
        self,
        name: str,
        attributes: dict[str, str] | None = None,
        context: Any = None,
    ):
        del context  # mock tracer ignores an explicit parent context

        class MockSpan:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def set_attribute(self, key: str, value: Any):
                pass

        return MockSpan()


class MockMeter:
    def create_counter(self, name: str) -> MockCounter:
        return MockCounter()

    def create_histogram(self, name: str) -> MockHistogram:
        return MockHistogram()

    def create_up_down_counter(self, name: str) -> MockUpDownCounter:
        return MockUpDownCounter()


class MockTraceProvider:
    def get_tracer(self, name: str) -> MockTracer:
        return MockTracer()


class MockMeterProvider:
    def get_meter(self, name: str) -> MockMeter:
        return MockMeter()


class LogLevel(Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


@dataclass
class LogEntry:
    timestamp: datetime
    level: LogLevel
    message: str
    attributes: dict[str, Any]
    trace_id: str | None = None


class ObservabilityManager:
    """Centralized observability manager for metrics, tracing, and logging."""

    def __init__(self, config: MahavishnuSettings):
        self.config = config
        self.logger = logging.getLogger(__name__)

        # Initialize components based on availability.
        #
        # Either flag is enough to warrant the real OTel path. They gate two
        # independent signals and are declared as independent fields, but this
        # check used metrics_enabled alone -- so turning metrics off also
        # silently turned tracing off and dropped the process to mocks, even
        # though traces were still wanted (akosha's receiver consumes them).
        # Both off is the only case that legitimately wants the fallback.
        obs = config.observability
        if OTEL_AVAILABLE and (
            obs.metrics_enabled or getattr(obs, "tracing_enabled", True)
        ):
            self._init_otel_components()
        else:
            self._init_fallback_components()

        # Internal tracking
        self.logs: list[LogEntry] = []
        self.log_level = getattr(logging, config.log_level.upper(), logging.INFO)

        # Performance tracking
        self.workflow_performance: dict[str, dict[str, Any]] = {}

    def _metrics_export_enabled(self) -> bool:
        """Is OTLP metric export on?

        Two sources, and they are an OR -- turning EITHER one on exports
        metrics. That matters to an operator: with the top-level flag on,
        setting ``observability.metrics_enabled: false`` does NOT turn
        export off.

        - ``otel_metrics_enabled`` -- the TOP-LEVEL setting. Preferred,
          because it does not depend on oneiric's nested schema: the
          ``observability`` key belongs to oneiric's OTelStorageSettings,
          and oneiric's project settings share the ``MAHAVISHNU_`` env
          prefix, so ``MAHAVISHNU_OBSERVABILITY__*`` lands in oneiric's
          own model rather than in this one.
        - ``observability.metrics_enabled`` -- the nested setting. It
          works through BOTH a YAML layer and
          ``MAHAVISHNU_OBSERVABILITY__METRICS_ENABLED``: oneiric's
          OTelStorageSettings is extra="allow", so the key survives
          oneiric's construction and is carried through to this model.
        """
        if getattr(self.config, "otel_metrics_enabled", False):
            return True
        return bool(getattr(self.config.observability, "metrics_enabled", False))

    def _build_span_processor(self) -> SpanProcessor:
        """Build the span processor the tracer provider will use.

        Split out of ``_init_otel_components`` so the export path can be
        exercised without touching the process-global OTel provider --
        that global can only be set once per process, so a test that
        installs it is order-dependent under ``pytest -n auto``.

        BatchSpanProcessor, NOT SimpleSpanProcessor: the simple one
        exports synchronously on the calling thread, so a receiver that
        accepts the connection but never answers (akosha's :4317 when its
        trace service stops draining) blocks the caller for the
        exporter's whole deadline. On 2026-11-06 that cost the
        mahavishnu MCP server ~100s of startup across five exports.

        Two caveats, so the next reader does not over-credit this:

        * The OpenTelemetry tracer provider is global and set-once.
          ``mcp_common.server.launcher`` installs its own provider
          (also a BatchSpanProcessor) BEFORE the mahavishnu server is
          built, so on the launchd path this processor is not the one
          carrying mahavishnu's spans -- there
          ``trace.set_tracer_provider`` is a no-op.
        * The launchd failure that actually stopped the server from
          binding port 8680 was the background QoS class, not the
          export path (see the ProcessType key in
          ``scripts/mcp-launchd/mcp-ctl.sh``).

        The change still earns its place: it removes a
        synchronous-export hazard from THIS module's code path, where a
        wedged collector would block whoever calls
        ``_init_otel_components``.
        """
        return BatchSpanProcessor(
            _build_span_exporter(
                self.config.observability.otlp_endpoint,
                _resolve_otlp_protocol(),
            )
        )

    def _init_otel_components(self):
        """Initialize OpenTelemetry components."""
        try:
            # Create resource with service information.
            # service.namespace is load-bearing, not decoration: akosha's OTLP
            # receiver lists it in REQUIRED_FIELDS and quarantines any span
            # that omits it. mahavishnu is the only producer with a confirmed
            # live gRPC export to :4317, so without this every span it sends
            # lands in _dlq_rows instead of spans_substrate. Must match the
            # mcp-common middleware default (PR-A7).
            resource = Resource.create(
                {
                    "service.name": "mahavishnu",
                    "service.namespace": "bodai",
                    "service.version": "1.0.0",
                }
            )

            # Initialize tracer
            trace_provider = TracerProvider(resource=resource)
            trace_provider.add_span_processor(self._build_span_processor())
            trace.set_tracer_provider(trace_provider)
            get_provider = getattr(trace, "get_tracer_provider", None)
            active_provider = (
                get_provider() if callable(get_provider) else trace_provider
            )
            if _add_logfire_span_processor(active_provider):
                self.logger.info("Logfire span export enabled")
            self.tracer = trace.get_tracer(__name__)

            # Initialize meter.
            #
            # ``metrics_enabled`` was declared on ObservabilityConfig but never
            # read here, so OTLP metrics went out unconditionally. The flag
            # exists so a deployment can turn export off without touching the
            # instruments.
            #
            # Disabling builds a MeterProvider with NO reader rather than
            # skipping meter setup: self.meter and every instrument built from
            # it below must stay valid, or the recording call sites raise
            # AttributeError at runtime. Nothing is exported either way.
            metric_readers: list[Any] = []
            if self._metrics_export_enabled():
                # Metrics and traces go to DIFFERENT receivers, over the
                # same transport.
                #
                # Traces -> the substrate receiver on :4318, which persists
                # spans into ``spans_substrate``. Metrics -> Alloy on
                # :14318, which exports them to prometheus on :12345 for
                # Grafana. The substrate's OTLP/HTTP listener serves
                # /v1/traces only, so metrics cannot ride the trace endpoint
                # over HTTP; they used to share the gRPC :4317 port, which
                # is exactly the transport that made this process fork-unsafe.
                #
                # Both paths are HTTP so that grpcio never loads into a
                # process that forks -- see the module docstring.
                metrics_endpoint = self.config.observability.otlp_metrics_endpoint
                metric_readers.append(
                    PeriodicExportingMetricReader(
                        _build_metric_exporter(
                            metrics_endpoint,
                            _resolve_otlp_protocol(),
                        )
                    )
                )
                self.logger.info(
                    "OTLP metric export enabled",
                    extra={"endpoint": metrics_endpoint},
                )
            else:
                self.logger.info(
                    "OTLP metric export disabled (neither observability."
                    "metrics_enabled nor otel_metrics_enabled is set); "
                    "instruments stay live and record in-process, nothing "
                    "is exported."
                )
            meter_provider = MeterProvider(
                metric_readers=metric_readers, resource=resource
            )
            metrics.set_meter_provider(meter_provider)
            self.meter = metrics.get_meter(__name__)

            # Instrument system metrics (optional — see SYSTEM_METRICS_AVAILABLE guard)
            if SYSTEM_METRICS_AVAILABLE and SystemMetricsInstrumentor is not None:
                SystemMetricsInstrumentor().instrument()

            # Create common instruments
            self.workflow_counter = self.meter.create_counter(
                "mahavishnu.workflows.executed",
                description="Number of workflows executed",
            )

            self.repo_counter = self.meter.create_counter(
                "mahavishnu.repositories.processed",
                description="Number of repositories processed",
            )

            self.error_counter = self.meter.create_counter(
                "mahavishnu.errors.count", description="Number of errors occurred"
            )

            self.workflow_duration_histogram = self.meter.create_histogram(
                "mahavishnu.workflow.duration",
                description="Duration of workflow execution in seconds",
                unit="s",
            )

            self.repo_processing_duration_histogram = self.meter.create_histogram(
                "mahavishnu.repo.processing.duration",
                description="Duration of repository processing in seconds",
                unit="s",
            )

            # Tier 1 Phase 8: drift detection counter + detector-age gauge.
            # REQ-MATH-005. Without these the §7 stage-1 gate has no
            # source-of-truth metric to query. See audit CRITICAL #1 /
            # observability CRITICAL #1.
            self.drift_detected_counter = self.meter.create_counter(
                "mahavishnu.observability.drift_detected_total",
                description="CUSUM/Page-Hinkley drift detection events (per metric, detector, severity)",
            )
            self.detector_age_gauge = self.meter.create_counter(
                "mahavishnu.observability.detector_age_samples_total",
                description="Cumulative sample-age-at-fire across all fires, per metric and detector. R4 fix: UpDownCounter -> Counter so a future caller cannot subtract and silently break dashboards; cumulative monotonic matches the documented semantic (R3-H2: renamed from detector_age_samples for cumulative semantic clarity).",
            )

            # Tier 1 Phase 6+ (two-stage extension): drift warning counter
            # (only emitted when changepoint.detector == "two_stage").
            # R4-M5: routed through _validate_labels at emit time.
            self.drift_warning_counter = self.meter.create_counter(
                "mahavishnu.observability.drift_warning_total",
                description="Drift warning events from the warn detector (only emitted when changepoint.detector == 'two_stage'). Confirmed alerts emit drift_detected_total separately.",
            )

            # Detector liveness, for the §7 stage-1 gate.
            #
            # The drift counters carry {metric_name, detector, severity}
            # attributes, so their series only exist AFTER a drift fires.
            # "drift_detected_total is absent" is therefore ambiguous: it
            # means either "the detector ran and found nothing" or "the
            # detector was never wired" -- and the gate has to tell those
            # apart to read a zero as a real zero.
            #
            # These two instruments make the distinction possible:
            #   changepoint_evaluations_total -- a rising count proves the
            #       detector is evaluating, so an absent drift counter
            #       alongside it means "no drift", not "never wired".
            #   changepoint_detector_active -- 1 while ticking. It goes
            #       stale on its own if the process dies, because Prometheus
            #       stops seeing the series.
            #
            # Deliberately NOT an add(0) on drift_detected_total: that
            # counter is attributed, so a zero-valued registration would
            # have to invent a metric_name/detector/severity combination
            # that never occurred, and the fabricated series would then be
            # indistinguishable from a real one in a query.
            self.changepoint_evaluations_counter = self.meter.create_counter(
                "mahavishnu.observability.changepoint_evaluations_total",
                description="Change-point detector evaluations performed (one per sampler tick). A rising value proves the detector is wired and running.",
            )
            self.changepoint_active_counter = self.meter.create_up_down_counter(
                "mahavishnu.observability.changepoint_detector_active",
                description="1 while the change-point detector tick loop is running, 0 when it is not.",
            )

        except _OTEL_ERRORS as e:  # partial/broken install or bad config; fall back
            self.logger.warning(f"Failed to initialize OpenTelemetry: {e}")
            self._init_fallback_components()

    def _init_fallback_components(self):
        """Initialize fallback components when OpenTelemetry is not available."""
        self.tracer = MockTracer()
        self.meter = MockMeter()

        # Create fallback instruments
        self.workflow_counter = self.meter.create_counter(
            "mahavishnu.workflows.executed"
        )
        self.repo_counter = self.meter.create_counter(
            "mahavishnu.repositories.processed"
        )
        self.error_counter = self.meter.create_counter("mahavishnu.errors.count")
        self.workflow_duration_histogram = self.meter.create_histogram(
            "mahavishnu.workflow.duration"
        )
        self.repo_processing_duration_histogram = self.meter.create_histogram(
            "mahavishnu.repo.processing.duration"
        )
        # Tier 1 Phase 8: drift detection counter + detector-age gauge.
        # REQ-MATH-005. Without these the §7 stage-1 gate has no source-of-truth
        # metric to query. See audit CRITICAL #1 / observability CRITICAL #1.
        self.drift_detected_counter = self.meter.create_counter(
            "mahavishnu.observability.drift_detected_total"
        )
        self.detector_age_gauge = self.meter.create_counter(
            "mahavishnu.observability.detector_age_samples_total"
        )
        # Tier 1 Phase 6+ (two-stage extension): drift warning counter
        # (only emitted when changepoint.detector == "two_stage").
        # R4-M5: routed through _validate_labels at emit time.
        self.drift_warning_counter = self.meter.create_counter(
            "mahavishnu.observability.drift_warning_total"
        )
        # Liveness instruments -- see the OTel-path comment above for why
        # the drift counters alone cannot answer "no drift vs never wired".
        self.changepoint_evaluations_counter = self.meter.create_counter(
            "mahavishnu.observability.changepoint_evaluations_total"
        )
        self.changepoint_active_counter = self.meter.create_up_down_counter(
            "mahavishnu.observability.changepoint_detector_active"
        )

    def create_workflow_counter(self):
        """Get the workflow counter instrument."""
        return self.workflow_counter

    def create_repo_counter(self):
        """Get the repository counter instrument."""
        return self.repo_counter

    def create_error_counter(self):
        """Get the error counter instrument."""
        return self.error_counter

    def log(
        self,
        level: LogLevel,
        message: str,
        attributes: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ):
        """Log a message with attributes."""
        log_entry = LogEntry(
            timestamp=datetime.now(tz=UTC),
            level=level,
            message=message,
            attributes=attributes or {},
            trace_id=trace_id,
        )

        self.logs.append(log_entry)

        # Also log to standard logger
        getattr(self.logger, level.value.lower())(
            f"[{trace_id}] {message}" if trace_id else message
        )

    def log_debug(
        self,
        message: str,
        attributes: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ):
        """Log a debug message."""
        self.log(LogLevel.DEBUG, message, attributes, trace_id)

    def log_info(
        self,
        message: str,
        attributes: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ):
        """Log an info message."""
        self.log(LogLevel.INFO, message, attributes, trace_id)

    def log_warning(
        self,
        message: str,
        attributes: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ):
        """Log a warning message."""
        self.log(LogLevel.WARNING, message, attributes, trace_id)

    def log_error(
        self,
        message: str,
        attributes: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ):
        """Log an error message."""
        self.log(LogLevel.ERROR, message, attributes, trace_id)

    def log_critical(
        self,
        message: str,
        attributes: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ):
        """Log a critical message."""
        self.log(LogLevel.CRITICAL, message, attributes, trace_id)

    # req: REQ-C05
    def start_workflow_trace(
        self,
        workflow_id: str,
        adapter: str,
        task_type: str,
        *,
        context: Any = None,
    ):
        """Start a trace for a workflow execution.

        ``context`` is an optional parent OTel context extracted from a
        carrier, so an incoming ``traceparent`` parents the workflow span.

        Implements: REQ-C05
        """
        span_attributes = {
            "workflow.id": workflow_id,
            "workflow.adapter": adapter,
            "workflow.task_type": task_type,
            "workflow.start_time": datetime.now(tz=UTC).isoformat(),
        }

        span = self.tracer.start_as_current_span(
            f"workflow.{workflow_id}", attributes=span_attributes, context=context
        )

        # Track performance
        self.workflow_performance[workflow_id] = {
            "start_time": time.time(),
            "adapter": adapter,
            "task_type": task_type,
        }

        return span

    def start_stage_trace(
        self,
        workflow_id: str,
        *,
        stage_index: int | None,
        stage_count: int | None,
        stage_name: str,
        adapter: str,
        input_bytes: int = 0,
        derived_input: bool = False,
        permission_mode: str | None = None,
        permission_mode_opt_in: bool = False,
    ):
        """Start one stage span under the workflow span.

        The stage span carries the bounded labels a composition is judged on:
        adapter, index, input/output byte counts, the ``derived_input``
        marker, the effective permission mode (and its opt-in), and the
        cost basis (wall-clock; cost accounting itself is deferred).
        """
        span_attributes = {
            "workflow.id": workflow_id,
            "stage.index": stage_index,
            "stage.count": stage_count,
            "stage.name": stage_name,
            "stage.adapter": adapter,
            "stage.input_bytes": input_bytes,
            "derived_input": bool(derived_input),
            "permission_mode": permission_mode or "none",
            "permission_mode_opt_in": bool(permission_mode_opt_in),
            "cost.basis": "wall_clock",
        }
        return self.tracer.start_as_current_span(
            f"workflow.{workflow_id}.stage.{stage_index}.{stage_name}",
            attributes=cast("Any", span_attributes),
        )

    def end_workflow_trace(self, workflow_id: str, status: str = "completed"):
        """End a trace for a workflow execution."""
        if workflow_id in self.workflow_performance:
            duration = (
                time.time() - self.workflow_performance[workflow_id]["start_time"]
            )

            # Record metrics
            #
            # ``workflow.id`` is deliberately NOT an attribute here: the id
            # is unique per execution, so carrying it on a histogram
            # mints one metric series per workflow, forever, multiplied by
            # the bucket count in the backend. The id stays on the span
            # (``start_workflow_trace``) and on the log channel; an
            # id-bearing metric belongs there, not in a time series.
            self.workflow_duration_histogram.record(
                duration,
                attributes={
                    "workflow.status": status,
                    "workflow.adapter": self.workflow_performance[workflow_id][
                        "adapter"
                    ],
                },
            )

            # Clean up
            del self.workflow_performance[workflow_id]

    def start_leg_trace(
        self,
        repo_path: str,
        workflow_id: str,
        adapter: str,
        *,
        permission_mode: str | None = None,
        input_derived: bool = False,
    ):
        """Start the child span for one execution leg.

        Opened around the leg's ``adapter.execute`` call -- inside the
        workflow span -- so the fan-out has real child coverage. The caller
        sets ``terminal_state`` and ``exit_code`` once the leg settles.
        """
        span_attributes = {
            "repo.path": repo_path,
            "workflow.id": workflow_id,
            "workflow.adapter": adapter,
            "adapter": adapter,
            "input_derived": input_derived,
        }
        if permission_mode is not None:
            span_attributes["permission_mode"] = permission_mode
        span = self.tracer.start_as_current_span(
            f"repo.process.{repo_path.split('/')[-1]}",
            attributes=cast("Any", span_attributes),
        )
        return span

    def record_repo_processing_time(
        self, repo_path: str, workflow_id: str, duration: float
    ):
        """Record the time taken to process a repository.

        ``workflow.id`` is not an attribute here, for the same reason it
        is not one on the workflow duration histogram: the id is unique per
        execution, so it would mint a time series per workflow.
        """
        del workflow_id  # kept in the signature; the id belongs on the log channel
        self.repo_processing_duration_histogram.record(
            duration, attributes={"repo.path": repo_path}
        )

    def get_logs(
        self,
        limit: int = 100,
        level: LogLevel | None = None,
        since: datetime | None = None,
    ) -> list[LogEntry]:
        """Get logs with optional filtering."""
        filtered_logs = self.logs[-limit:]  # Get last N logs

        if level:
            filtered_logs = [log for log in filtered_logs if log.level == level]

        if since:
            filtered_logs = [log for log in filtered_logs if log.timestamp >= since]

        return filtered_logs

    def get_performance_metrics(self) -> dict[str, Any]:
        """Get performance metrics for active workflows."""
        active_durations = {}
        for wf_id, perf_data in self.workflow_performance.items():
            active_durations[wf_id] = time.time() - perf_data["start_time"]

        return {
            "active_workflows": len(active_durations),
            "active_workflow_durations": active_durations,
            "total_logs": len(self.logs),
            "recent_errors": len(
                [
                    log
                    for log in self.logs[-50:]
                    if log.level in (LogLevel.ERROR, LogLevel.CRITICAL)
                ]
            ),
        }

    # ------------------------------------------------------------------
    # Tier 1 Phase 6: change-point detection wiring
    # ------------------------------------------------------------------
    # The change-point detector and the 3-sigma reference detector are
    # both fed by a per-metric :class:`MetricSampler` (REQ-009). The
    # sampler is created lazily on the first call to
    # ``_evaluate_change_point`` and cached on the instance. Each
    # evaluation updates the detector state and, when the detector
    # fires, emits an OTel span ``mahavishnu.observability.drift_detected``
    # (or a structured log line when OTel is unavailable).

    def _get_metric_sampler(self) -> MetricSampler:
        """Return the per-instance MetricSampler, creating it on first use."""
        from mahavishnu.observability.sampler import MetricSampler

        sampler = getattr(self, "_metric_sampler", None)
        if sampler is None:
            cadence = 60.0
            try:
                changepoint_cfg = getattr(self.config, "changepoint", None)
                if changepoint_cfg is not None:
                    cadence = float(
                        getattr(changepoint_cfg, "sampler_cadence_seconds", 60.0)
                    )
            except _CONFIG_ERRORS:  # config block missing or malformed; default cadence
                self.logger.debug(
                    "config has no changepoint block; using default cadence"
                )
            sampler = MetricSampler(cadence_seconds=cadence)
            self._metric_sampler = sampler
        return sampler

    def _evaluate_change_point(
        self, metric_name: str, value: float
    ):  # req: REQ-MATH-005
        """Feed one observation to the change-point detector.

        Updates the detector's internal state and returns the
        :class:`~mahavishnu.observability.changepoint.ChangePointResult`.
        When ``changepoint.enabled`` is False (default in Phase 6
        until Phase 8 promotes the flag), the method is a no-op and
        returns a synthetic ``detected=False`` result with score 0.

        The detector instance is cached on the manager and lazily
        created on the first non-disabled call.

        Req: REQ-MATH-005
        """

        if not self._changepoint_enabled():
            from mahavishnu.observability.changepoint.cusum import ChangePointResult

            return ChangePointResult(
                detected=False,
                score_high=0.0,
                score_low=0.0,
                score=0.0,
                threshold=0.0,
                samples_since_reset=0,
                direction="unknown",
            )

        # Always feed the sampler so the 3-sigma reference detector
        # sees the same input stream (and the buffer is ready when
        # a future enable flips changepoint_enabled from False to
        # True without a warmup gap).
        sampler = self._get_metric_sampler()
        sampler.observe(metric_name, value)

        detector = self._get_or_create_changepoint_detector()
        if detector is None:
            # R3-M2: target_mean_auto=True with insufficient warmup.
            # Return a synthetic "no-op" result so the call path
            # works without firing.
            from mahavishnu.observability.changepoint.cusum import ChangePointResult

            return ChangePointResult(
                detected=False,
                score_high=0.0,
                score_low=0.0,
                score=0.0,
                threshold=0.0,
                samples_since_reset=0,
                direction="unknown",
            )
        result = detector.update(value)

        # Two-stage (warn/confirm) dispatch. The single-detector path is
        # unchanged for backward compat with detector="cusum" / "page_hinkley".
        from mahavishnu.observability.changepoint.two_stage import TwoStageResult

        if isinstance(result, TwoStageResult):
            # state is Literal["idle", "warning_pending", "confirmed"] —
            # the two emission branches are mutually exclusive, so elif
            # is correct (LOW-10 polish).
            if result.state == "warning_pending" and result.warning_result is not None:
                # Soft event: operator-visible but not page-worthy.
                self._on_drift_warning(metric_name, value, result)
            elif result.state == "confirmed" and result.confirm_result is not None:
                # Hard event: page-worthy. Emit the existing drift_detected
                # OTel span + counter so dashboards/alerts keep working.
                self._on_drift_detected_two_stage(metric_name, value, result)
            return result

        # Single-detector path (unchanged from R4).
        if result.detected:
            # C4: pass current_value so the OTel span can carry it.
            self._on_drift_detected(metric_name, value, result)
        return result

    def _evaluate_3sigma(self, metric_name: str, value: float):  # req: REQ-MATH-006
        """Feed one observation to the 3-sigma reference detector.

        Uses a sliding-window mean/std over the
        :class:`MetricSampler`-fed queue. When the window is empty
        or has zero standard deviation, the result is
        ``detected=False`` (degenerate regime). When
        ``changepoint.reference_detector == "none"``, this method
        is a no-op (the reference is intentionally disabled).

        Req: REQ-MATH-006
        """
        import math

        from mahavishnu.observability.changepoint import AnomalyResult

        if self._changepoint_reference_mode() == "none":
            return AnomalyResult(
                detected=False,
                z_score=0.0,
                current_value=value,
                window_mean=0.0,
                window_std=0.0,
            )

        sampler = self._get_metric_sampler()
        # Observe first so the buffer always includes the current
        # value. Without this, calls to _evaluate_3sigma in
        # isolation (e.g. unit tests) see an empty buffer.
        sampler.observe(metric_name, value)
        values = sampler.values(metric_name)
        if len(values) < 5:
            # Not enough samples for a meaningful z-score.
            return AnomalyResult(
                detected=False,
                z_score=0.0,
                current_value=value,
                window_mean=float("nan"),
                window_std=float("nan"),
            )

        # Use the most-recent 60 samples (1 hour at 60s cadence)
        # as the sliding window, EXCLUDING the current value.
        # Including the current value in the baseline inflates the
        # std in proportion to the spike size and masks true 3-σ
        # events. R3-M-1 (round-3 review): this was flagged in
        # round-1 and not addressed in round-2. Fixed by slicing
        # values[-61:-1] so the current observation is compared
        # against the in-control regime, not part of it.
        window = values[-61:-1]
        window_mean = sum(window) / len(window)
        if len(window) < 2:
            return AnomalyResult(
                detected=False,
                z_score=0.0,
                current_value=value,
                window_mean=window_mean,
                window_std=0.0,
            )
        window_std = math.sqrt(
            sum((v - window_mean) ** 2 for v in window) / (len(window) - 1)
        )
        if window_std == 0.0 or not math.isfinite(window_std):
            return AnomalyResult(
                detected=False,
                z_score=0.0,
                current_value=value,
                window_mean=window_mean,
                window_std=window_std,
            )
        z_score = (value - window_mean) / window_std
        detected = abs(z_score) >= 3.0
        result = AnomalyResult(
            detected=detected,
            z_score=z_score,
            current_value=value,
            window_mean=window_mean,
            window_std=window_std,
        )
        if detected:
            self._on_anomaly_detected(metric_name, result)
        return result

    def _changepoint_enabled(self) -> bool:
        try:
            changepoint_cfg = getattr(self.config, "changepoint", None)
            if changepoint_cfg is None:
                return False
            return bool(getattr(changepoint_cfg, "enabled", False))
        except _CONFIG_ERRORS:  # config gating; missing/malformed config => disabled
            return False

    def _changepoint_reference_mode(self) -> str:
        try:
            changepoint_cfg = getattr(self.config, "changepoint", None)
            if changepoint_cfg is None:
                return "none"
            return str(getattr(changepoint_cfg, "reference_detector", "three_sigma"))
        except _CONFIG_ERRORS:  # config gating; missing/malformed config => disabled
            return "none"

    def _get_or_create_changepoint_detector(self):
        from mahavishnu.observability.changepoint import (
            CUSUMDetector,
            PageHinkleyDetector,
        )

        detector = getattr(self, "_changepoint_detector", None)
        if detector is not None:
            return detector
        try:
            changepoint_cfg = getattr(self.config, "changepoint", None)
            # R3-M1: import the production defaults from the Pydantic
            # model rather than duplicating literals. A trimmed config
            # object (e.g. a test stub with only a few attributes) used
            # to silently fall back to the LEGACY threshold=8.0 — the
            # 30x-too-sensitive value the round-2 sweep explicitly
            # replaced. ChangepointConfig() defaults are the same as
            # the documented production values.
            from mahavishnu.core.config import ChangepointConfig

            defaults = ChangepointConfig()
            slack = float(getattr(changepoint_cfg, "slack", defaults.slack))
            threshold = float(getattr(changepoint_cfg, "threshold", defaults.threshold))
            algo = str(getattr(changepoint_cfg, "detector", defaults.detector))
            explicit_target = float(
                getattr(changepoint_cfg, "target_mean", defaults.target_mean)
            )
            use_auto = bool(
                getattr(changepoint_cfg, "target_mean_auto", defaults.target_mean_auto)
            )
            auto_window = int(
                getattr(
                    changepoint_cfg,
                    "target_mean_auto_window",
                    defaults.target_mean_auto_window,
                )
            )
        except _CONFIG_ERRORS:  # config block malformed; fall back to model defaults
            from mahavishnu.core.config import ChangepointConfig

            defaults = ChangepointConfig()
            slack, threshold, algo = (
                defaults.slack,
                defaults.threshold,
                defaults.detector,
            )
            explicit_target, use_auto, auto_window = 0.0, False, 60

        # CUSUM's ``target_mean`` is the in-control process mean, not
        # a running estimate. If ``target_mean_auto=True`` and the
        # sampler has accumulated enough samples, prefer the rolling
        # baseline (slowly-drifting in-control mean). Otherwise honour
        # the operator's explicit value (default 0.0 — only valid for
        # normalized metrics; raw counts like pool_queue_depth need an
        # explicit per-deployment value). See the changepoint config
        # docstring and docs/runbooks/MAHAVISHNU_DRIFT_DETECTION.md.
        target_mean = explicit_target
        if use_auto:
            try:
                sampler = self._get_metric_sampler()
                metric_name = self._get_changepoint_target_metric()
                recent = sampler.values(metric_name)[-auto_window:]
                if len(recent) >= max(10, auto_window // 2):
                    target_mean = sum(recent) / len(recent)
                else:
                    # R3-M2: when target_mean_auto=True and the
                    # sampler hasn't accumulated enough samples, defer
                    # detector construction entirely. Without this
                    # guard the detector was created on the first
                    # sample with target_mean=0.0 (the auto-bootstrap
                    # guard at len(recent) >= max(10, auto_window//2)
                    # fails with only 1 sample), then cached forever.
                    # Operators who set target_mean_auto=True got a
                    # permanently-broken detector with no warning.
                    self._log_warning(
                        "target_mean_auto=True but sampler has only %d "
                        "samples (need %d). Deferring detector creation; "
                        "the §7 gate is silent until the warmup window fills.",
                        len(recent),
                        max(10, auto_window // 2),
                    )
                    return None
            except _CONFIG_ERRORS:  # warmup failed; defer detector creation
                return None

        if algo == "page_hinkley":
            detector = PageHinkleyDetector(
                target_mean=target_mean, slack=slack, threshold=threshold, delta=0.0
            )
        elif algo == "two_stage":
            warn_threshold = float(
                getattr(changepoint_cfg, "warn_threshold", defaults.warn_threshold)
            )
            confirm_threshold = float(
                getattr(
                    changepoint_cfg, "confirm_threshold", defaults.confirm_threshold
                )
            )
            confirm_window = int(
                getattr(
                    changepoint_cfg,
                    "confirm_window_samples",
                    defaults.confirm_window_samples,
                )
            )
            # The warn and confirm detectors both use the production slack
            # but different thresholds. Phase 8 may promote the warn detector
            # to PageHinkleyDetector for directional diversity; for now both
            # are CUSUM (consistent with the §7 calibration sweep).
            warn = CUSUMDetector(
                target_mean=target_mean,
                slack=slack,
                threshold=warn_threshold,
                two_sided=True,
            )
            confirm = CUSUMDetector(
                target_mean=target_mean,
                slack=slack,
                threshold=confirm_threshold,
                two_sided=True,
            )
            from mahavishnu.observability.changepoint.two_stage import TwoStageDetector

            detector = TwoStageDetector(
                warn_detector=warn,
                confirm_detector=confirm,
                confirm_window_samples=confirm_window,
            )
        else:
            detector = CUSUMDetector(
                target_mean=target_mean,
                slack=slack,
                threshold=threshold,
                two_sided=True,
            )
        self._changepoint_detector = detector
        return detector

    def _get_changepoint_target_metric(self) -> str:
        try:
            changepoint_cfg = getattr(self.config, "changepoint", None)
            if changepoint_cfg is None:
                return "pool_queue_depth"
            return str(getattr(changepoint_cfg, "target_metric", "pool_queue_depth"))
        except _CONFIG_ERRORS:  # config read fallback; default target is documented
            return "pool_queue_depth"

    @staticmethod
    def _canonical_detector_name(detector_or_name) -> str:
        """Return the canonical lowercase detector token used in logs/labels.

        Accepts either a detector instance (uses class name) or a string
        (e.g., ``result.detector_warn``). Maps CUSUMDetector→cusum,
        PageHinkleyDetector→page_hinkley, TwoStageDetector→two_stage;
        unknown inputs are lowercased.

        Centralized so new detector classes only need to be added in one
        place (LOW-9 polish — R6 changepoint two-stage review).
        """
        if isinstance(detector_or_name, str):
            raw = detector_or_name
        else:
            raw = type(detector_or_name).__name__
        raw_lower = raw.lower()
        if raw_lower == "cusumdetector":
            return "cusum"
        if raw_lower == "pagehinkleydetector":
            return "page_hinkley"
        if raw_lower == "twostagedetector":
            return "two_stage"
        return raw_lower

    def _on_drift_detected(self, metric_name: str, value: float, result) -> None:
        """OTel span + Prometheus counter emission for a drift detection.

        Thin orchestrator — actual work is in the 8 ``_drift_*`` helpers
        below. Keeping the orchestrator small keeps cyclomatic complexity
        low (the heavy lifting is per-helper).

        C6: increment ``mahavishnu.observability.drift_detected_total``
        with labels ``{metric_name, detector, severity}``. Add
        ``result.samples_since_reset`` to
        ``mahavishnu.observability.detector_age_samples_total``
        (cumulative across fires — the metric name was renamed in
        R3-H2 to make the cumulative semantic explicit).

        C4: OTel span carries the spec §6 Phase 6 attributes:
        metric_name, detector, score_high, score_low, score,
        threshold, samples_since_reset, direction, severity,
        current_value, baseline_mean, baseline_std, host,
        instance_id, trace_id, runbook_url.

        When OTel is unavailable, fall back to a structured log line
        so observability survives without OTel.
        """
        # R3-M5: lowercase detector name so dashboards written against
        # the documented "cusum" / "page_hinkley" tokens work.
        detector_name = self._canonical_detector_name(
            getattr(self, "_changepoint_detector", None)
        )
        severity = self._classify_drift_severity(result.score, result.threshold)
        baseline_mean, baseline_std = self._compute_drift_baseline_stats(metric_name)
        trace_id_str = self._get_otel_trace_id()
        span_attributes = self._build_drift_span_attributes(
            metric_name,
            value,
            result,
            detector_name,
            severity,
            baseline_mean,
            baseline_std,
            trace_id_str,
        )
        self._attach_two_stage_drift_attrs(span_attributes)
        self._emit_drift_prometheus_counters(
            metric_name, detector_name, severity, result
        )
        self._reset_changepoint_detector_after_fire()
        self._emit_drift_otel_span(span_attributes)
        self._log_drift_event(
            metric_name,
            value,
            result,
            detector_name,
            severity,
            baseline_mean,
            baseline_std,
            trace_id_str,
            span_attributes,
        )

    def _compute_drift_baseline_stats(self, metric_name: str) -> tuple[float, float]:
        """Mean + stddev over the recent 60-sample window.

        Lets the on-call compare the fire's value against the
        in-control mean + std without leaving the trace viewer.
        """
        baseline_mean = 0.0
        baseline_std = 0.0
        try:
            recent = self._get_metric_sampler().values(metric_name)[-60:]
            if recent:
                baseline_mean = sum(recent) / len(recent)
                if len(recent) >= 2:
                    variance = sum((v - baseline_mean) ** 2 for v in recent) / (
                        len(recent) - 1
                    )
                    baseline_std = math.sqrt(variance) if variance > 0 else 0.0
        except Exception:  # baseline stats are advisory; emit zero on failure rather than dropping the event
            self.logger.debug(
                "baseline stddev calculation failed; using 0.0", exc_info=True
            )
        return baseline_mean, baseline_std

    def _get_otel_trace_id(self) -> str:
        """Extract ``trace_id`` from the current OTel span context."""
        trace_id_str = ""
        if OTEL_AVAILABLE:
            try:
                from opentelemetry import trace as _otel_trace

                ctx_span = _otel_trace.get_current_span()
                ctx = ctx_span.get_span_context() if ctx_span else None
                if ctx and ctx.trace_id:
                    trace_id_str = _otel_trace.format_trace_id(ctx.trace_id)
            except Exception:  # trace context may be missing; emit empty trace_id
                self.logger.debug("OTel trace context unavailable", exc_info=True)
        return trace_id_str

    def _resolve_drift_runbook_url(self) -> str:
        """Resolve the runbook URL for OTel span emission.

        R3-L2 (round-3 review): a repo-relative path is not a
        URL — operators following it from a trace viewer at 3 a.m.
        hit a 404 because the path is not absolute. Operators can
        override via ``settings/mahavishnu.yaml`` under
        ``observability.drift_runbook_url`` or via the
        ``MAHAVISHNU_OBSERVABILITY__DRIFT_RUNBOOK_URL`` env var.
        Defaults to the repo-relative path (kept for offline /
        local-only deployments).
        """
        default = "docs/runbooks/MAHAVISHNU_DRIFT_DETECTION.md"
        try:
            cfg = getattr(self.config, "observability", None)
            override = getattr(cfg, "drift_runbook_url", None)
        except AttributeError:  # config missing; fall back to default runbook URL
            override = None
        return override or default

    def _build_drift_span_attributes(
        self,
        metric_name: str,
        value: float,
        result,
        detector_name: str,
        severity: str,
        baseline_mean: float,
        baseline_std: float,
        trace_id_str: str,
    ) -> dict[str, object]:
        """Build the §6 Phase 6 OTel span attribute set (C4 spec)."""
        import os
        import socket

        return {
            "metric_name": metric_name,
            "detector": detector_name,
            "changepoint.detector": detector_name,
            "score_high": float(result.score_high),
            "score_low": float(result.score_low),
            "score": float(result.score),
            "threshold": float(result.threshold),
            "samples_since_reset": int(result.samples_since_reset),
            "direction": str(result.direction),
            "severity": severity,
            "current_value": float(value),
            "baseline_mean": float(baseline_mean),
            "baseline_std": float(baseline_std),
            "host": socket.gethostname(),
            "instance_id": os.environ.get("MAHAVISHNU_INSTANCE_ID", "default"),
            "trace_id": trace_id_str,
            "runbook_url": self._resolve_drift_runbook_url(),
        }

    def _attach_two_stage_drift_attrs(self, span_attributes: dict[str, object]) -> None:
        """Include the two-stage correlation window info when applicable.

        The single-detector path leaves these attributes unset.
        """
        two_stage_result = getattr(self, "_last_two_stage_result", None)
        if two_stage_result is not None:
            span_attributes["samples_since_warning"] = int(
                two_stage_result.samples_since_warning
            )
            span_attributes["confirm_detector"] = two_stage_result.detector_confirm

    def _emit_drift_prometheus_counters(
        self,
        metric_name: str,
        detector_name: str,
        severity: str,
        result,
    ) -> None:
        """C6 Prometheus counter emission with label allowlist validation.

        R3-H2 (rename): the gauge is now detector_age_samples_total
        (cumulative semantic). The original R3-H2 commit left a
        duplicate except handler that the round-4 observability
        review caught as a CRITICAL UnboundLocalError hazard; cleaned
        up here.

        R4-M5: route through ``_validate_labels`` BEFORE calling
        ``add()`` so unknown label keys raise at emit time rather
        than spawning unbounded series. The previous implementation
        called ``counter.add()`` directly, bypassing the allowlist
        guard.

        Two-stage extension: clear the cache after the Prometheus
        counter has consumed it. Keeping the cache around after the
        OTel span / counter emission would risk leaking it into the
        next single-detector emission on the next call.
        """
        from mahavishnu.observability.metrics import _validate_labels

        _validate_labels(
            {
                "metric_name": metric_name,
                "detector": detector_name,
                "severity": severity,
            }
        )
        try:
            counter = getattr(self, "drift_detected_counter", None)
            if counter is not None:
                counter.add(
                    1,
                    attributes={
                        "metric_name": metric_name,
                        "detector": detector_name,
                        "severity": severity,
                    },
                )
            gauge = getattr(self, "detector_age_gauge", None)
            if gauge is not None:
                gauge.add(
                    int(result.samples_since_reset),
                    attributes={
                        "metric_name": metric_name,
                        "detector": detector_name,
                    },
                )
        except _OTEL_METRIC_ERRORS as exc:  # best-effort counter write
            self._log_debug("drift counter increment failed: %s", exc)
        self._last_two_stage_result = None

    def _record_changepoint_evaluation(self) -> None:
        """Record one change-point detector evaluation (liveness).

        Called from the tick loop on every successful evaluation, whether
        or not a drift fired. This is what lets the §7 stage-1 gate
        distinguish "the detector ran and found nothing" from "the
        detector was never wired": the drift counters are attributed, so
        they only exist after a fire, but this counter exists from the
        first tick onwards.
        """
        try:
            counter = getattr(self, "changepoint_evaluations_counter", None)
            if counter is not None:
                counter.add(1)
            active = getattr(self, "changepoint_active_counter", None)
            if active is not None:
                # UpDownCounter semantics: 0 -> 1 on the first tick, then
                # UNCHANGED. The series goes stale on its own if the
                # process dies, because Prometheus stops seeing it.
                #
                # 2026-11-07: this used to ``add(1)`` on EVERY tick, so
                # the gauge grew with the tick count (44 after 44 ticks)
                # while its HELP text promised "1 while the tick loop is
                # running". An operator querying
                # ``changepoint_detector_active == 1`` matched nothing.
                # ``add(0)`` keeps the series present -- so it still goes
                # stale when the process dies -- without moving the value.
                if not getattr(self, "_changepoint_active_raised", False):
                    active.add(1)
                    self._changepoint_active_raised = True
                else:
                    active.add(0)
        except _OTEL_METRIC_ERRORS as exc:  # best-effort liveness record
            self._log_debug("changepoint liveness record failed: %s", exc)

    def _reset_changepoint_detector_after_fire(self) -> None:
        """S-1 (round-2 review): reset the detector after fire.

        Without this, the first drift produces one alert per sampler
        tick forever (the CUSUM score stays above threshold). The
        reset mirrors the production §6 Phase 6 "reset_after_fire"
        semantic.
        """
        try:
            detector_obj = getattr(self, "_changepoint_detector", None)
            if detector_obj is not None and hasattr(detector_obj, "reset"):
                detector_obj.reset()
        except _DETECTOR_RESET_ERRORS as exc:  # best-effort detector reset
            self._log_debug("detector reset failed: %s", exc)

    def _emit_drift_otel_span(self, span_attributes: dict[str, object]) -> None:
        """OTel span emission (best-effort)."""
        try:
            if OTEL_AVAILABLE and getattr(self, "tracer", None) is not None:
                # Cast to Any: real OTel Tracer accepts Mapping[str, primitive];
                # MockTracer (in-test fallback) takes the narrower
                # dict[str, str]. The union call needs the loosest type.
                with self.tracer.start_as_current_span(
                    "mahavishnu.observability.drift_detected",
                    attributes=cast("Any", span_attributes),
                ):
                    pass
        except _OTEL_SPAN_ERRORS as exc:  # best-effort span emission
            self._log_debug("OTel span emission failed: %s", exc)

    def _log_drift_event(
        self,
        metric_name: str,
        value: float,
        result,
        detector_name: str,
        severity: str,
        baseline_mean: float,
        baseline_std: float,
        trace_id_str: str,
        span_attributes: dict[str, object],
    ) -> None:
        """Always log a structured event so observability survives OTel-off."""
        self._log_warning(
            "drift_detected metric=%s detector=%s value=%.3f baseline_mean=%.3f baseline_std=%.3f score=%.3f threshold=%.3f severity=%s direction=%s samples=%d trace_id=%s host=%s",
            metric_name,
            detector_name,
            value,
            baseline_mean,
            baseline_std,
            result.score,
            result.threshold,
            severity,
            result.direction,
            result.samples_since_reset,
            trace_id_str or "-",
            span_attributes["host"],
        )

    def _increment_drift_warning_counter(
        self,
        metric_name: str,
        detector_name: str,
    ) -> None:
        """Increment the drift-warning Prometheus counter (best-effort)."""
        try:
            counter = getattr(self, "drift_warning_counter", None)
            if counter is not None:
                counter.add(
                    1,
                    attributes={
                        "metric_name": metric_name,
                        "detector": detector_name,
                    },
                )
        except _OTEL_METRIC_ERRORS as exc:  # best-effort warning counter
            self._log_debug("drift warning counter increment failed: %s", exc)

    def _build_drift_warning_span_attributes(
        self,
        metric_name: str,
        detector_name: str,
        warn_result,
        value: float,
        baseline_mean: float,
        baseline_std: float,
        trace_id_str: str,
    ) -> dict[str, object]:
        """Build the drift-warning OTel span attribute set."""
        import os
        import socket

        return {
            "metric_name": metric_name,
            "detector": detector_name,
            "changepoint.detector": detector_name,
            "score_high": float(warn_result.score_high),
            "score_low": float(warn_result.score_low),
            "score": float(warn_result.score),
            "threshold": float(warn_result.threshold),
            "samples_since_reset": int(warn_result.samples_since_reset),
            "direction": str(warn_result.direction),
            "current_value": float(value),
            "baseline_mean": float(baseline_mean),
            "baseline_std": float(baseline_std),
            "host": socket.gethostname(),
            "instance_id": os.environ.get("MAHAVISHNU_INSTANCE_ID", "default"),
            "trace_id": trace_id_str,
            "runbook_url": self._resolve_drift_runbook_url(),
        }

    def _emit_drift_warning_span(
        self,
        metric_name: str,
        detector_name: str,
        warn_result,
        value: float,
        baseline_mean: float,
        baseline_std: float,
        trace_id_str: str,
    ) -> None:
        """Build and emit the drift-warning OTel span (best-effort)."""
        try:
            span_attributes = self._build_drift_warning_span_attributes(
                metric_name,
                detector_name,
                warn_result,
                value,
                baseline_mean,
                baseline_std,
                trace_id_str,
            )
            if OTEL_AVAILABLE and getattr(self, "tracer", None) is not None:
                # Cast to Any: real OTel accepts Mapping[str, primitive];
                # MockTracer takes narrower dict[str, str].
                with self.tracer.start_as_current_span(
                    "mahavishnu.observability.drift_warning",
                    attributes=cast("Any", span_attributes),
                ):
                    pass
        except _OTEL_SPAN_ERRORS as exc:  # best-effort warning span emission
            self._log_debug("drift warning span emission failed: %s", exc)

    def _on_drift_warning(self, metric_name: str, value: float, result) -> None:
        """OTel span + counter emission for a drift WARNING (warn detector fired).

        Two-stage extension of REQ-MATH-005: when changepoint.detector ==
        "two_stage", the warn detector emits a soft "warning" event.
        The operator-visible OTel span is ``mahavishnu.observability.drift_warning``
        (distinct from the page-worthy ``drift_detected`` span). The Prometheus
        counter ``mahavishnu.observability.drift_warning_total`` tracks the
        rate; if this rate spikes on stationary traffic, the operator should
        re-tune the warn threshold (lower = more sensitive, more warnings).
        """
        import socket

        from mahavishnu.observability.changepoint.two_stage import TwoStageResult
        from mahavishnu.observability.metrics import _validate_labels

        # Defensive guard (LOW-11): the only known call site (the two-stage
        # dispatch in update_metric) already enforces this precondition, but
        # preserving the check here keeps the property intact if the method
        # is ever invoked from elsewhere.
        if not isinstance(result, TwoStageResult):
            return

        detector_name = self._canonical_detector_name(result.detector_warn)
        warn_result = result.warning_result
        if warn_result is None:
            return

        _validate_labels(
            {
                "metric_name": metric_name,
                "detector": detector_name,
            }
        )

        self._increment_drift_warning_counter(metric_name, detector_name)

        # Compute baseline statistics from the recent sampler window so the
        # operator can compare the warning's current value against the
        # in-control mean + std without leaving the trace viewer. Mirrors
        # the drift_detected emission so both signals carry the same context.
        baseline_mean, baseline_std = self._compute_drift_baseline_stats(metric_name)

        trace_id_str = self._get_otel_trace_id()

        # OTel span + structured log (best-effort)
        self._emit_drift_warning_span(
            metric_name,
            detector_name,
            warn_result,
            value,
            baseline_mean,
            baseline_std,
            trace_id_str,
        )

        self._log_warning(
            "drift_warning metric=%s detector=%s value=%.3f baseline_mean=%.3f baseline_std=%.3f score=%.3f threshold=%.3f severity=%s direction=%s samples=%d trace_id=%s host=%s",
            metric_name,
            detector_name,
            value,
            baseline_mean,
            baseline_std,
            warn_result.score,
            warn_result.threshold,
            "warning",  # sentinel — warn detector has no severity classification
            warn_result.direction,
            0,  # warn detector's samples_since_reset is 0 post-reset
            trace_id_str or "-",
            socket.gethostname(),
        )

    def _on_drift_detected_two_stage(
        self, metric_name: str, value: float, result
    ) -> None:
        """OTel span + counter emission for a CONFIRMED drift alert.

        Two-stage extension of REQ-MATH-005: when the confirm detector fires
        within the correlation window of a warn, we emit the page-worthy
        ``mahavishnu.observability.drift_detected`` span (same name as the
        single-detector path so existing dashboards/alerts keep working).
        The span carries an extra attribute ``samples_since_warning`` so
        operators can see how long the warn was pending before confirm.
        """
        from mahavishnu.observability.changepoint.cusum import ChangePointResult
        from mahavishnu.observability.changepoint.two_stage import TwoStageResult

        if not isinstance(result, TwoStageResult):
            return
        confirm_result = result.confirm_result
        if confirm_result is None or result.severity is None:
            return

        # Reuse the single-detector emission path with the confirm
        # detector's score/threshold + the warning's correlation info.
        # Construct a synthetic ChangePointResult view for the existing
        # _on_drift_detected helper.
        synthetic = ChangePointResult(
            detected=True,
            score_high=confirm_result.score_high,
            score_low=confirm_result.score_low,
            score=confirm_result.score,
            threshold=confirm_result.threshold,
            samples_since_reset=confirm_result.samples_since_reset,
            direction=confirm_result.direction,
        )
        # Cache the TwoStageResult for _on_drift_detected to read if needed
        # (e.g., for the samples_since_warning span attribute).
        self._last_two_stage_result = result
        self._on_drift_detected(metric_name, value, synthetic)

    def _on_anomaly_detected(self, metric_name: str, result) -> None:
        """OTel span + log for a 3-sigma reference detector fire."""
        self._log_warning(
            "three_sigma_anomaly metric=%s z=%.3f value=%.3f window_mean=%.3f window_std=%.3f",
            metric_name,
            result.z_score,
            result.current_value,
            result.window_mean,
            result.window_std,
        )

    def _log_debug(self, msg: str, *args: Any) -> None:
        if getattr(self, "logger", None) is not None:
            self.logger.debug(msg, *args)

    def _log_warning(self, msg: str, *args: Any) -> None:
        if getattr(self, "logger", None) is not None:
            self.logger.warning(msg, *args)

    @staticmethod
    def _classify_drift_severity(score: float, threshold: float) -> str:
        """Classify drift severity per the spec §6 Phase 6 contract.

        minor: score < 2*threshold (typical 0.5-σ shift detection)
        moderate: 2*threshold <= score < 4*threshold
        critical: score >= 4*threshold (>1-σ shift territory)

        Delegates to :func:`mahavishnu.observability.changepoint.severity.classify_severity`
        so the changepoint package and the orchestrator share one source
        of truth.
        """
        from mahavishnu.observability.changepoint.severity import classify_severity

        return classify_severity(score, threshold)

    async def flush_metrics(self):
        """Flush any pending metrics to exporters."""
        if OTEL_AVAILABLE:
            try:
                # Force flush metrics
                from opentelemetry.metrics import get_meter_provider

                get_meter_provider().force_flush()  # ty: ignore[missing-attribute]

                # Force flush traces
                #
                # This half is a BLOCKING export on the calling thread,
                # bounded by the exporter's deadline (10s by default).
                # It became blocking when the span processor moved from
                # SimpleSpanProcessor -- whose force_flush was a no-op --
                # to BatchSpanProcessor, whose force_flush exports
                # synchronously. The metric half above was already
                # blocking, so the flush path was never a fast path; this
                # only runs on an operator-initiated flush (the
                # flush_metrics tool), never on the request path.
                from opentelemetry.trace import get_tracer_provider

                get_tracer_provider().force_flush()  # ty: ignore[missing-attribute]
            except _OTEL_ERRORS as e:  # force_flush failed; never raise from cleanup
                self.logger.warning(f"Failed to flush metrics: {e}")

    def start_change_point_tick_loop(
        self,
        metric_source: Any | None = None,
    ) -> asyncio.Task:
        """Drive the change-point detector on a fixed cadence.

        CAL-2 (round-2 review): the Phase 6 pipeline
        (``MetricSampler.tick()`` → ``_evaluate_change_point``) had
        zero production callers — the wiring path between the
        sampler and the detector ran only in tests. This method
        starts an asyncio task that calls ``_evaluate_change_point``
        on the configured cadence (default 60s) for the configured
        ``changepoint.target_metric``.

        R3-C1+C2 (round-3 review): must be called with a *running*
        asyncio loop. The synchronous ``__init__`` path cannot start
        the task because ``asyncio.get_running_loop()`` raises
        ``RuntimeError`` when no loop is active.

        2026-10-24 — this method is SYNCHRONOUS and returns the
        ``asyncio.Task`` it created. It used to be ``async def``, and
        both of its call sites invoked it WITHOUT ``await``::

            task = manager.start_change_point_tick_loop(...)   # a coroutine!

        That assigned a *coroutine object* to the task slot, so:

        - the body never ran, so ``asyncio.create_task`` was never
          reached and the tick loop never started — the change-point
          and 3-sigma detectors were silently dead in production;
        - the coroutine was garbage-collected unawaited, emitting
          ``RuntimeWarning: coroutine '...' was never awaited`` on
          every CLI invocation;
        - ``stop_change_point_tick_loop(task=coroutine)`` called
          ``coroutine.cancel()``, which does not exist, so the
          AttributeError was swallowed by the broad handler and the
          task was never actually cancelled.

        Making the method synchronous removes the whole failure mode:
        there is nothing to forget to ``await``, and the returned
        object is always a real ``asyncio.Task`` that can be
        cancelled. A running loop is still required — ``create_task``
        needs one — and the error message says so.

        Args:
            metric_source: optional callable returning
                ``{metric_name: value}`` for the current tick.
                Defaults to a stub that returns ``0.0`` (the wiring
                path is exercised; operators wanting real data should
                inject a source that reads pool queue depths from
                ``PoolManager.get_pool_queue_depths()``).

        Returns:
            The asyncio.Task (callers can cancel it on shutdown).
        """
        try:
            asyncio.get_running_loop()
        except RuntimeError as exc:
            raise RuntimeError(
                "start_change_point_tick_loop requires a running asyncio loop. "
                "Call it from an async startup path (e.g. "
                "MahavishnuApp.start_change_point_tick_loop), not from sync __init__."
            ) from exc

        cadence = float(
            getattr(
                getattr(self.config, "changepoint", None),
                "sampler_cadence_seconds",
                60.0,
            )
        )
        target_metric = str(
            getattr(
                getattr(self.config, "changepoint", None),
                "target_metric",
                "pool_queue_depth",
            )
        )
        reference_mode = self._changepoint_reference_mode()
        enabled = self._changepoint_enabled()

        async def _loop() -> None:
            while True:
                # Round-3 H3: drive both the change-point detector AND
                # the 3-sigma reference detector from the same tick so
                # the runbook's "if the reference suddenly starts firing"
                # gate is falsifiable.
                try:
                    snapshot: dict[str, float] = {}
                    if metric_source is not None:
                        snapshot = metric_source()
                    value = float(snapshot.get(target_metric, 0.0))
                    if enabled:
                        self._evaluate_change_point(target_metric, value)
                    if reference_mode != "none":
                        self._evaluate_3sigma(target_metric, value)
                    self._record_changepoint_evaluation()
                except Exception as exc:  # background tick loop must keep running; swallow per-tick failures and retry next cadence  # background task — broad catch is the documented contract  # noqa: BLE001, RUF100
                    self._log_debug("change-point tick failed: %s", exc)
                await asyncio.sleep(cadence)

        task = asyncio.create_task(_loop())
        return task

    async def stop_change_point_tick_loop(self, task: Any | None = None) -> None:
        """Cancel the change-point tick loop task if one was started.

        R3-C1 (round-3 review): the bootstrap originally leaked the
        tick task on shutdown. Callers should retain the task and
        cancel it here from ``MahavishnuApp.shutdown()``.

        2026-10-24 — two corrections:

        - ``asyncio.CancelledError`` is a ``BaseException``, so the
          old ``except Exception`` did NOT catch it. Awaiting a
          cancelled task therefore raised straight through this
          method and into the caller's shutdown path. It is now
          caught explicitly.
        - A *coroutine* is not a task and has no ``.cancel()``. If
          one is passed (a caller holding a pre-fix handle), it is
          closed rather than awaited, so it does not emit "never
          awaited" on garbage collection.
        """
        target = (
            task if task is not None else getattr(self, "_change_point_tick_task", None)
        )
        if target is None:
            return
        if asyncio.iscoroutine(target):
            target.close()
            return
        try:
            target.cancel()
        except (
            Exception
        ):  # cancel may race with a missing/finished task; shutdown is best-effort
            self.logger.debug(
                "change-point tick cancel raised; ignoring", exc_info=True
            )
        try:
            await target
        except asyncio.CancelledError:
            # Expected: this is the cancellation we just requested.
            pass
        except Exception:  # awaited cancel may surface other shutdown quirks
            self.logger.debug("change-point tick await raised; ignoring", exc_info=True)

    def shutdown(self):
        """Shutdown observability components."""
        if OTEL_AVAILABLE:
            try:
                # Shutdown providers
                from opentelemetry.metrics import get_meter_provider
                from opentelemetry.trace import get_tracer_provider

                get_meter_provider().shutdown()  # ty: ignore[missing-attribute]
                get_tracer_provider().shutdown()  # ty: ignore[missing-attribute]
            except _OTEL_ERRORS as e:  # shutdown failed; never raise from cleanup
                self.logger.warning(f"Error during observability shutdown: {e}")


def init_observability(config: MahavishnuSettings) -> ObservabilityManager:
    """Initialize the observability system."""
    return ObservabilityManager(config)


def get_observability_manager() -> ObservabilityManager | None:
    """Get the global observability manager instance."""
    # This would typically return a singleton instance
    # For now, returning None as we don't have a global registry
    return None


# Observability decorators (temporary fix - need proper implementation)
def observe(span_name: str | None = None):
    """Decorator for observing function execution with tracing."""

    def decorator(func):
        def wrapper(*args, **kwargs):
            return func(*args, **kwargs)

        return wrapper

    return decorator


# Alias for compatibility
span = observe
