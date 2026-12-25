"""Unit tests for core.observability (fallback mode)."""

from __future__ import annotations

import builtins
from datetime import UTC, datetime, timedelta
import importlib
import sys
import types
from types import SimpleNamespace

# The OTLP exporters are imported LAZILY, inside the builders in
# core/observability.py -- the gRPC one must never be imported at module
# scope, because grpcio's threads make every fork() in this process kill its
# own child on macOS. So the stubbing seam is the exporter MODULE, not a
# name in the observability module.
from opentelemetry.exporter.otlp.proto.http import metric_exporter as _http_metric
from opentelemetry.exporter.otlp.proto.http import trace_exporter as _http_trace
import pytest

import mahavishnu.core.observability as obs


class _Counter:
    def __init__(self) -> None:
        self.calls: list[tuple[int, dict | None]] = []

    def add(self, amount: int, attributes: dict[str, str] | None = None):
        self.calls.append((amount, attributes))


class _Histogram:
    def __init__(self) -> None:
        self.calls: list[tuple[float, dict | None]] = []

    def record(self, amount: float, attributes: dict[str, str] | None = None):
        self.calls.append((amount, attributes))


class _ExplodingCounter:
    def __init__(self, exc: type[Exception]) -> None:
        self._exc = exc

    def add(self, amount: int, attributes: dict[str, str] | None = None) -> None:
        raise self._exc("instrument failed")


class _RaisingAttr:
    """Settings stub exposing an attribute that raises ``exc``."""

    def __init__(self, name: str, exc: type[Exception]) -> None:
        self._name = name
        self._exc = exc

    def __getattr__(self, name: str) -> object:
        if name == self._name:
            raise self._exc(f"unexpected failure reading {name}")
        raise AttributeError(name)


class _Tracer:
    def start_as_current_span(
        self,
        name: str,
        attributes: dict[str, str] | None = None,
        context: object = None,
    ):
        del context
        class _Span:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

        self.last_name = name
        self.last_attributes = attributes
        return _Span()


class _Meter:
    def create_counter(self, name: str, **kwargs):
        return _Counter()

    def create_histogram(self, name: str, **kwargs):
        return _Histogram()

    def create_up_down_counter(self, name: str, **kwargs):
        return _Counter()


class _TraceProvider:
    def __init__(self, resource=None) -> None:
        self.resource = resource
        self.processors: list[object] = []

    def add_span_processor(self, processor: object) -> None:
        self.processors.append(processor)


class _MetricReader:
    def __init__(self, exporter: object) -> None:
        self.exporter = exporter


class _BatchSpanProcessor:
    def __init__(self, exporter: object) -> None:
        self.exporter = exporter


class _Exporter:
    def __init__(self, endpoint: str) -> None:
        self.endpoint = endpoint


class _Resource:
    @staticmethod
    def create(attrs: dict[str, str]) -> dict[str, str]:
        return attrs


class _SystemMetricsInstrumentor:
    called = 0

    def instrument(self) -> None:
        _SystemMetricsInstrumentor.called += 1


class _MetricsAPI:
    def __init__(self) -> None:
        self.provider = None
        self.meter = _Meter()

    def set_meter_provider(self, provider: object) -> None:
        self.provider = provider

    def get_meter(self, _name: str) -> _Meter:
        return self.meter


class _TraceAPI:
    def __init__(self) -> None:
        self.provider = None
        self.tracer = _Tracer()

    def set_tracer_provider(self, provider: object) -> None:
        self.provider = provider

    def get_tracer(self, _name: str) -> _Tracer:
        return self.tracer


@pytest.fixture(autouse=True)
def _force_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(obs, "OTEL_AVAILABLE", False)
    # Ensure fallback classes exist even if OTEL imports succeeded in environment.
    monkeypatch.setattr(obs, "MockTracer", _Tracer, raising=False)
    monkeypatch.setattr(obs, "MockMeter", _Meter, raising=False)
    monkeypatch.setattr(obs, "MockCounter", _Counter, raising=False)
    monkeypatch.setattr(obs, "MockHistogram", _Histogram, raising=False)
    monkeypatch.setattr(obs, "MockUpDownCounter", _Counter, raising=False)


def _config(metrics_enabled: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        observability=SimpleNamespace(
            metrics_enabled=metrics_enabled,
            otlp_endpoint="http://otel",
            otlp_metrics_endpoint="http://otel",
        ),
        log_level="INFO",
    )


def _stub_otel_globals(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[_MetricsAPI, _TraceAPI]:
    """Replace every real OTel global with a stub.

    Without this, ``ObservabilityManager.__init__`` builds a REAL
    ``TracerProvider`` around a REAL ``OTLPSpanExporter`` pointed at the
    placeholder endpoint ``http://otel``. The exporter's worker thread
    then makes genuine DNS/gRPC export attempts and prints "Failed to
    export traces to otel" into the test log. That noise also means the
    test exercised the network rather than the code path it names.
    """
    metrics_api = _MetricsAPI()
    trace_api = _TraceAPI()
    monkeypatch.setattr(obs, "OTEL_AVAILABLE", True)
    monkeypatch.setattr(obs, "Resource", _Resource, raising=False)
    monkeypatch.setattr(obs, "TracerProvider", _TraceProvider, raising=False)
    monkeypatch.setattr(obs, "BatchSpanProcessor", _BatchSpanProcessor, raising=False)
    monkeypatch.setattr(_http_trace, "OTLPSpanExporter", _Exporter, raising=False)
    monkeypatch.setattr(
        obs, "PeriodicExportingMetricReader", _MetricReader, raising=False
    )
    monkeypatch.setattr(_http_metric, "OTLPMetricExporter", _Exporter, raising=False)
    monkeypatch.setattr(
        obs, "MeterProvider", lambda **kwargs: SimpleNamespace(**kwargs), raising=False
    )
    monkeypatch.setattr(
        obs, "SystemMetricsInstrumentor", _SystemMetricsInstrumentor, raising=False
    )
    monkeypatch.setattr(obs, "metrics", metrics_api, raising=False)
    monkeypatch.setattr(obs, "trace", trace_api, raising=False)
    return metrics_api, trace_api


def test_fallback_mock_classes_methods_are_executable() -> None:
    counter = obs.MockCounter()
    counter.add(1, {"k": "v"})
    histogram = obs.MockHistogram()
    histogram.record(1.5, {"k": "v"})
    up_down = obs.MockUpDownCounter()
    up_down.add(-1, {"k": "v"})

    tracer = obs.MockTracer()
    with tracer.start_as_current_span("span", attributes={"a": "b"}):
        pass

    meter = obs.MockMeter()
    assert meter.create_counter("c") is not None
    assert meter.create_histogram("h") is not None
    assert meter.create_up_down_counter("u") is not None

    assert obs.MockTraceProvider().get_tracer("x") is not None
    assert obs.MockMeterProvider().get_meter("x") is not None


def test_module_import_success_branch_sets_otel_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opentelemetry_mod = types.ModuleType("opentelemetry")
    metrics_mod = types.ModuleType("opentelemetry.metrics")
    trace_mod = types.ModuleType("opentelemetry.trace")
    metric_exporter_mod = types.ModuleType(
        "opentelemetry.exporter.otlp.proto.grpc.metric_exporter"
    )
    trace_exporter_mod = types.ModuleType(
        "opentelemetry.exporter.otlp.proto.grpc.trace_exporter"
    )
    system_metrics_mod = types.ModuleType(
        "opentelemetry.instrumentation.system_metrics"
    )
    sdk_metrics_mod = types.ModuleType("opentelemetry.sdk.metrics")
    sdk_metrics_export_mod = types.ModuleType("opentelemetry.sdk.metrics.export")
    sdk_resources_mod = types.ModuleType("opentelemetry.sdk.resources")
    sdk_trace_mod = types.ModuleType("opentelemetry.sdk.trace")
    sdk_trace_export_mod = types.ModuleType("opentelemetry.sdk.trace.export")

    metric_exporter_mod.OTLPMetricExporter = object
    trace_exporter_mod.OTLPSpanExporter = object
    system_metrics_mod.SystemMetricsInstrumentor = object
    sdk_metrics_mod.MeterProvider = object
    sdk_metrics_export_mod.PeriodicExportingMetricReader = object
    sdk_resources_mod.Resource = object
    sdk_trace_mod.TracerProvider = object
    sdk_trace_mod.SpanProcessor = object
    sdk_trace_export_mod.BatchSpanProcessor = object

    monkeypatch.setitem(sys.modules, "opentelemetry", opentelemetry_mod)
    monkeypatch.setitem(sys.modules, "opentelemetry.metrics", metrics_mod)
    monkeypatch.setitem(sys.modules, "opentelemetry.trace", trace_mod)
    monkeypatch.setitem(
        sys.modules,
        "opentelemetry.exporter.otlp.proto.grpc.metric_exporter",
        metric_exporter_mod,
    )
    monkeypatch.setitem(
        sys.modules,
        "opentelemetry.exporter.otlp.proto.grpc.trace_exporter",
        trace_exporter_mod,
    )
    monkeypatch.setitem(
        sys.modules, "opentelemetry.instrumentation.system_metrics", system_metrics_mod
    )
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.metrics", sdk_metrics_mod)
    monkeypatch.setitem(
        sys.modules, "opentelemetry.sdk.metrics.export", sdk_metrics_export_mod
    )
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.resources", sdk_resources_mod)
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.trace", sdk_trace_mod)
    monkeypatch.setitem(
        sys.modules, "opentelemetry.sdk.trace.export", sdk_trace_export_mod
    )

    try:
        reloaded = importlib.reload(obs)
        assert reloaded.OTEL_AVAILABLE is True
    finally:
        # Restore the real OTel bindings. The reload above rebound obs's module
        # globals to the FAKES (BatchSpanProcessor became ``object``), and
        # monkeypatch's teardown only puts the real modules back in sys.modules
        # -- it does NOT undo the rebinding of obs. Under ``pytest -n auto``
        # the next test to land on this worker would then call the fake and
        # blow up with "object() takes no arguments".
        #
        # ``monkeypatch.undo()`` puts the REAL modules back in sys.modules
        # (rather than deleting the fakes and letting Python re-import fresh
        # copies), and the reload then rebinds obs to those same real classes.
        #
        # In a ``finally``: if the assertion above fails, obs must still be
        # restored, or every later test on this xdist worker inherits the
        # fakes and fails with a confusing error instead of the real one.
        monkeypatch.undo()
        importlib.reload(obs)


def test_init_uses_fallback_components() -> None:
    manager = obs.ObservabilityManager(_config(metrics_enabled=False))
    assert manager.create_workflow_counter() is not None
    assert manager.create_repo_counter() is not None
    assert manager.create_error_counter() is not None


def test_logging_helpers_and_get_logs_filters() -> None:
    manager = obs.ObservabilityManager(_config())
    manager.log_debug("d")
    manager.log_info("i", {"x": 1}, trace_id="t1")
    manager.log_warning("w")
    manager.log_error("e")
    manager.log_critical("c")

    assert len(manager.logs) == 5
    assert manager.get_logs(limit=2)[0].message in {"e", "c"}
    only_error = manager.get_logs(level=obs.LogLevel.ERROR)
    assert len(only_error) == 1
    assert only_error[0].message == "e"

    future = datetime.now(tz=UTC) + timedelta(days=1)
    assert manager.get_logs(since=future) == []


def test_start_and_end_workflow_trace_records_duration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = obs.ObservabilityManager(_config())
    histogram = _Histogram()
    manager.workflow_duration_histogram = histogram

    times = iter([100.0, 130.0, 140.0])
    monkeypatch.setattr(obs.time, "time", lambda: next(times))

    span = manager.start_workflow_trace("wf-1", "agno", "workflow")
    assert span is not None
    assert "wf-1" in manager.workflow_performance

    manager.end_workflow_trace("wf-1", status="completed")
    assert "wf-1" not in manager.workflow_performance
    assert histogram.calls
    amount, attrs = histogram.calls[0]
    assert amount == 30.0
    # ``workflow.id`` is deliberately NOT a histogram attribute: the id is
    # unique per execution, so carrying it on a metric mints one time
    # series per workflow, forever. It stays on the span.
    assert "workflow.id" not in attrs
    assert attrs["workflow.status"] == "completed"

    # no-op for missing workflow id
    manager.end_workflow_trace("missing")


def test_repo_trace_and_processing_metric_record() -> None:
    manager = obs.ObservabilityManager(_config())
    histogram = _Histogram()
    manager.repo_processing_duration_histogram = histogram

    span = manager.start_leg_trace("/tmp/myrepo", "wf-2", "agno")
    assert span is not None

    manager.record_repo_processing_time("/tmp/myrepo", "wf-2", 4.5)
    # The same rule as the workflow duration histogram: no id on a metric.
    assert histogram.calls == [(4.5, {"repo.path": "/tmp/myrepo"})]


def test_get_performance_metrics_counts_recent_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = obs.ObservabilityManager(_config())
    manager.workflow_performance["wf-a"] = {
        "start_time": 90.0,
        "adapter": "prefect",
        "task_type": "workflow",
    }
    manager.workflow_performance["wf-b"] = {
        "start_time": 95.0,
        "adapter": "agno",
        "task_type": "ai_task",
    }
    monkeypatch.setattr(obs.time, "time", lambda: 100.0)

    manager.log_info("ok")
    manager.log_error("err")
    manager.log_critical("crit")

    metrics = manager.get_performance_metrics()
    assert metrics["active_workflows"] == 2
    assert metrics["active_workflow_durations"]["wf-a"] == 10.0
    assert metrics["active_workflow_durations"]["wf-b"] == 5.0
    assert metrics["total_logs"] == 3
    assert metrics["recent_errors"] == 2


@pytest.mark.asyncio
async def test_flush_metrics_and_shutdown_noop_when_otel_unavailable() -> None:
    manager = obs.ObservabilityManager(_config())
    await manager.flush_metrics()
    manager.shutdown()


def test_init_helper_and_global_getter() -> None:
    manager = obs.init_observability(_config())
    assert isinstance(manager, obs.ObservabilityManager)
    assert obs.get_observability_manager() is None


def test_observe_decorator_and_span_alias() -> None:
    @obs.observe("custom-span")
    def add(a: int, b: int) -> int:
        return a + b

    @obs.span("another-span")
    def mul(a: int, b: int) -> int:
        return a * b

    assert add(2, 3) == 5
    assert mul(2, 3) == 6


def test_init_otel_components_success_path(monkeypatch: pytest.MonkeyPatch) -> None:
    metrics_api, trace_api = _stub_otel_globals(monkeypatch)

    manager = obs.ObservabilityManager(_config(metrics_enabled=True))
    assert manager.tracer is trace_api.tracer
    assert manager.meter is metrics_api.meter
    assert _SystemMetricsInstrumentor.called >= 1
    assert manager.create_workflow_counter() is not None


def test_init_otel_components_failure_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(obs, "OTEL_AVAILABLE", True)

    class _BadResource:
        @staticmethod
        def create(_attrs: dict[str, str]):
            raise RuntimeError("otel init failed")

    monkeypatch.setattr(obs, "Resource", _BadResource, raising=False)
    monkeypatch.setattr(obs, "MockTracer", _Tracer, raising=False)
    monkeypatch.setattr(obs, "MockMeter", _Meter, raising=False)

    manager = obs.ObservabilityManager(_config(metrics_enabled=True))
    assert manager.create_workflow_counter() is not None
    assert isinstance(manager.meter, _Meter)


@pytest.mark.asyncio
async def test_flush_and_shutdown_otel_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_otel_globals(monkeypatch)
    manager = obs.ObservabilityManager(_config(metrics_enabled=False))

    class _Provider:
        def __init__(self) -> None:
            self.flush_called = 0
            self.shutdown_called = 0

        def force_flush(self) -> None:
            self.flush_called += 1

        def shutdown(self) -> None:
            self.shutdown_called += 1

    meter_provider = _Provider()
    trace_provider = _Provider()

    metrics_mod = types.ModuleType("opentelemetry.metrics")
    metrics_mod.get_meter_provider = lambda: meter_provider
    trace_mod = types.ModuleType("opentelemetry.trace")
    trace_mod.get_tracer_provider = lambda: trace_provider

    monkeypatch.setitem(sys.modules, "opentelemetry.metrics", metrics_mod)
    monkeypatch.setitem(sys.modules, "opentelemetry.trace", trace_mod)

    await manager.flush_metrics()
    manager.shutdown()
    assert meter_provider.flush_called == 1
    assert trace_provider.flush_called == 1
    assert meter_provider.shutdown_called == 1
    assert trace_provider.shutdown_called == 1


@pytest.mark.asyncio
async def test_flush_and_shutdown_otel_exception_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_otel_globals(monkeypatch)
    manager = obs.ObservabilityManager(_config(metrics_enabled=False))

    class _BadProvider:
        def force_flush(self) -> None:
            raise RuntimeError("flush failed")

        def shutdown(self) -> None:
            raise RuntimeError("shutdown failed")

    bad_provider = _BadProvider()
    metrics_mod = types.ModuleType("opentelemetry.metrics")
    metrics_mod.get_meter_provider = lambda: bad_provider
    trace_mod = types.ModuleType("opentelemetry.trace")
    trace_mod.get_tracer_provider = lambda: bad_provider
    monkeypatch.setitem(sys.modules, "opentelemetry.metrics", metrics_mod)
    monkeypatch.setitem(sys.modules, "opentelemetry.trace", trace_mod)

    await manager.flush_metrics()
    manager.shutdown()


def test_import_error_branch_defines_fallback_classes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_import = builtins.__import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "opentelemetry" or name.startswith("opentelemetry."):
            raise ImportError("otel unavailable")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    for module_name in [
        name
        for name in sys.modules
        if name == "opentelemetry" or name.startswith("opentelemetry.")
    ]:
        monkeypatch.delitem(sys.modules, module_name, raising=False)
    # Reload via importlib so the module is registered in ``sys.modules``
    # under its real name. ``runpy.run_module`` only registers under
    # ``run_name``, which would cause dataclass's PEP 563 annotation
    # resolver (``sys.modules[cls.__module__].__dict__``) to miss the entry
    # and raise ``AttributeError: 'NoneType' object has no attribute '__dict__'``.
    namespace = vars(importlib.reload(obs))

    assert namespace["OTEL_AVAILABLE"] is False
    counter = namespace["MockCounter"]()
    counter.add(1, {"k": "v"})
    histogram = namespace["MockHistogram"]()
    histogram.record(1.5, {"k": "v"})
    up_down = namespace["MockUpDownCounter"]()
    up_down.add(-1, {"k": "v"})

    tracer = namespace["MockTraceProvider"]().get_tracer("x")
    with tracer.start_as_current_span("span", attributes={"a": "b"}) as span:
        span.set_attribute("key", "value")

    meter = namespace["MockMeterProvider"]().get_meter("x")
    assert meter.create_counter("c").__class__.__name__ == "MockCounter"
    assert meter.create_histogram("h").__class__.__name__ == "MockHistogram"
    assert meter.create_up_down_counter("u").__class__.__name__ == "MockUpDownCounter"


@pytest.mark.unit
def test_span_export_does_not_block_the_calling_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The span export must not run on the calling thread.

    A ``SimpleSpanProcessor`` exports synchronously on the calling
    thread, so a receiver that accepts the connection but never answers
    blocks the caller for the exporter's whole deadline. During startup
    that turns every span into seconds of dead time: on 2026-11-06 the
    mahavishnu MCP server burned ~100s on five such exports and could
    not bind port 8680 before the launchd healthcheck budget ran out.

    The assertion is on WHICH THREAD the export ran, not on how long
    the span took to close. A wall-clock bound is not reproducible here:
    under ``pytest -n auto`` a GIL-starved worker can spend seconds in
    ``span.end()`` even when nothing is blocking it. Thread identity is
    the mechanism that actually matters -- if the export is not on the
    caller's thread, a wedged receiver cannot stall the caller.

    The test drives ``_build_span_processor`` against a LOCAL tracer
    provider rather than going through ``_init_otel_components``. The
    OTel provider is process-global and can only be installed once, so
    a test that installs it is order-dependent under ``pytest -n auto``
    -- it passed in isolation and failed in the full suite.
    """
    import threading
    import time

    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor as _RealBatchSpanProcessor,
    )

    class _RecordingExporter:
        """Stands in for the OTLP exporter and records its caller."""

        def __init__(self, endpoint: str) -> None:
            self.endpoint = endpoint
            self.export_threads: list[int] = []

        def export(self, spans: object) -> None:
            self.export_threads.append(threading.get_ident())

        def force_flush(self, timeout_millis: int = 30000) -> bool:
            return True

        def shutdown(self) -> None:
            return None

    exporter = _RecordingExporter("http://otel")
    monkeypatch.setattr(
        _http_trace, "OTLPSpanExporter", lambda endpoint: exporter, raising=False
    )
    # Pin the REAL processor class. ``importlib.reload`` reuses the module
    # namespace, so a sibling test that reloads obs with faked opentelemetry
    # modules leaves ``obs.BatchSpanProcessor`` bound to the fake
    # (``object``), and calling it raises "object() takes no arguments".
    monkeypatch.setattr(
        obs, "BatchSpanProcessor", _RealBatchSpanProcessor, raising=False
    )
    # Keep the manager's own __init__ on the cheap mock path: the
    # behaviour under test is the processor, not the global install.
    monkeypatch.setattr(obs, "OTEL_AVAILABLE", False)
    # The batch processor's default schedule delay is 5s, which would make
    # this the slowest test in the file by 250x. The SDK reads this env var
    # when the processor is constructed.
    monkeypatch.setenv("OTEL_BSP_SCHEDULE_DELAY", "100")

    config = SimpleNamespace(
        observability=SimpleNamespace(
            metrics_enabled=False,
            otlp_endpoint="http://otel",
            otlp_metrics_endpoint="http://otel",
        ),
        log_level="INFO",
    )
    manager = obs.ObservabilityManager(config)

    processor = manager._build_span_processor()
    provider = TracerProvider()
    try:
        provider.add_span_processor(processor)
        tracer = provider.get_tracer(__name__)

        caller = threading.get_ident()
        with tracer.start_as_current_span("export-probe"):
            pass

        # Wait for the batch processor's worker thread to do the export.
        #
        # NOT processor.force_flush(): BatchProcessor.force_flush is a
        # *blocking* export on the CALLING thread, so it would reproduce the
        # very behaviour this test is asserting against.
        deadline = time.monotonic() + 20
        while not exporter.export_threads and time.monotonic() < deadline:
            time.sleep(0.02)

        assert exporter.export_threads, "the span was never exported"
        assert exporter.export_threads[0] != caller, (
            "the export ran on the calling thread — a wedged OTLP receiver "
            "would block the caller for its whole deadline"
        )
    finally:
        # Shut the provider down so the batch processor's worker thread (and
        # its schedule timer) does not outlive the test for the rest of the
        # pytest session. ``TracerProvider`` has no context-manager protocol
        # in the installed OTel SDK, so this cannot be a ``with`` block.
        provider.shutdown()


# ---------------------------------------------------------------------------
# BLE001 narrowing: expected errors degrade; unexpected errors propagate
# ---------------------------------------------------------------------------


def _fallback_manager() -> obs.ObservabilityManager:
    return obs.ObservabilityManager(_config(metrics_enabled=False))


def test_init_otel_components_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(obs, "OTEL_AVAILABLE", True)

    class _BadResource:
        @staticmethod
        def create(_attrs: dict[str, str]) -> None:
            raise KeyError("unexpected init failure")

    monkeypatch.setattr(obs, "Resource", _BadResource, raising=False)
    with pytest.raises(KeyError):
        obs.ObservabilityManager(_config(metrics_enabled=True))


def test_init_otel_components_import_error_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_otel_globals(monkeypatch)

    def _broken_processor(_self: object) -> object:
        raise ImportError("missing otlp exporter")

    monkeypatch.setattr(
        obs.ObservabilityManager, "_build_span_processor", _broken_processor
    )
    manager = obs.ObservabilityManager(_config(metrics_enabled=True))
    assert isinstance(manager.meter, _Meter)


@pytest.mark.asyncio
async def test_flush_and_shutdown_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_otel_globals(monkeypatch)
    manager = obs.ObservabilityManager(_config(metrics_enabled=False))

    class _BadProvider:
        def force_flush(self) -> None:
            raise KeyError("unexpected flush failure")

        def shutdown(self) -> None:
            raise KeyError("unexpected shutdown failure")

    bad_provider = _BadProvider()
    metrics_mod = types.ModuleType("opentelemetry.metrics")
    metrics_mod.get_meter_provider = lambda: bad_provider
    trace_mod = types.ModuleType("opentelemetry.trace")
    trace_mod.get_tracer_provider = lambda: bad_provider
    monkeypatch.setitem(sys.modules, "opentelemetry.metrics", metrics_mod)
    monkeypatch.setitem(sys.modules, "opentelemetry.trace", trace_mod)

    with pytest.raises(KeyError):
        await manager.flush_metrics()
    with pytest.raises(KeyError):
        manager.shutdown()


@pytest.mark.parametrize(
    ("method_name", "default"),
    [
        ("_changepoint_enabled", False),
        ("_changepoint_reference_mode", "none"),
        ("_get_changepoint_target_metric", "pool_queue_depth"),
    ],
)
def test_config_readers_fall_back_when_config_is_missing(
    method_name: str, default: object
) -> None:
    manager = obs.ObservabilityManager.__new__(obs.ObservabilityManager)
    assert getattr(manager, method_name)() == default


@pytest.mark.parametrize(
    "method_name",
    [
        "_get_metric_sampler",
        "_changepoint_enabled",
        "_changepoint_reference_mode",
        "_get_changepoint_target_metric",
    ],
)
def test_config_readers_propagate_unexpected_errors(method_name: str) -> None:
    manager = _fallback_manager()
    manager.config = _RaisingAttr("changepoint", KeyError)  # ty: ignore[invalid-assignment]
    with pytest.raises(KeyError):
        getattr(manager, method_name)()


def test_metric_sampler_falls_back_on_malformed_cadence() -> None:
    manager = _fallback_manager()
    manager.config = SimpleNamespace(
        changepoint=SimpleNamespace(sampler_cadence_seconds="not-a-number")
    )
    assert manager._get_metric_sampler().cadence_seconds == 60.0


def test_config_gating_falls_back_on_malformed_values() -> None:
    class _BadBool:
        def __bool__(self) -> bool:
            raise TypeError("not a bool")

    class _BadStr:
        def __str__(self) -> str:
            raise ValueError("not a string")

    manager = _fallback_manager()
    manager.config = SimpleNamespace(
        changepoint=SimpleNamespace(enabled=_BadBool(), reference_detector=_BadStr())
    )
    assert manager._changepoint_enabled() is False
    assert manager._changepoint_reference_mode() == "none"


def test_detector_creation_falls_back_on_malformed_config() -> None:
    from mahavishnu.core.config import ChangepointConfig

    manager = _fallback_manager()
    manager.config = SimpleNamespace(
        changepoint=SimpleNamespace(
            slack="not-a-number",
            threshold=4.0,
            detector="cusum",
            target_mean=0.0,
            target_mean_auto=False,
            target_mean_auto_window=60,
        )
    )
    detector = manager._get_or_create_changepoint_detector()
    defaults = ChangepointConfig()
    assert detector.slack == defaults.slack
    assert detector.threshold == defaults.threshold


def test_detector_creation_propagates_unexpected_config_error() -> None:
    manager = obs.ObservabilityManager.__new__(obs.ObservabilityManager)
    manager.config = _RaisingAttr("changepoint", KeyError)
    with pytest.raises(KeyError):
        manager._get_or_create_changepoint_detector()


def test_auto_target_warmup_defers_on_expected_error() -> None:
    manager = _fallback_manager()
    manager.config = SimpleNamespace(
        changepoint=SimpleNamespace(
            slack=0.25,
            threshold=14.0,
            detector="cusum",
            target_mean=0.0,
            target_mean_auto=True,
            target_mean_auto_window=60,
            target_metric="pool_queue_depth",
            sampler_cadence_seconds=-1.0,
        )
    )
    assert manager._get_or_create_changepoint_detector() is None


def test_auto_target_warmup_propagates_unexpected_error() -> None:
    class _BadSampler:
        def values(self, metric: str) -> list[float]:
            raise KeyError("unexpected sampler failure")

    manager = obs.ObservabilityManager.__new__(obs.ObservabilityManager)
    manager.logger = None
    manager.config = SimpleNamespace(
        changepoint=SimpleNamespace(
            slack=0.25,
            threshold=14.0,
            detector="cusum",
            target_mean=0.0,
            target_mean_auto=True,
            target_mean_auto_window=60,
            target_metric="pool_queue_depth",
        )
    )
    manager._metric_sampler = _BadSampler()
    with pytest.raises(KeyError):
        manager._get_or_create_changepoint_detector()


def test_resolve_drift_runbook_url_falls_back_and_propagates() -> None:
    default = "docs/runbooks/MAHAVISHNU_DRIFT_DETECTION.md"
    manager = obs.ObservabilityManager.__new__(obs.ObservabilityManager)
    assert manager._resolve_drift_runbook_url() == default

    manager.config = SimpleNamespace(
        observability=SimpleNamespace(drift_runbook_url="https://example.test/rb")
    )
    assert manager._resolve_drift_runbook_url() == "https://example.test/rb"

    manager.config = _RaisingAttr("observability", KeyError)
    with pytest.raises(KeyError):
        manager._resolve_drift_runbook_url()


def test_drift_counter_expected_error_degrades_and_unexpected_propagates() -> None:
    manager = obs.ObservabilityManager.__new__(obs.ObservabilityManager)
    manager.logger = None
    result = SimpleNamespace(samples_since_reset=3)

    manager.drift_detected_counter = _ExplodingCounter(RuntimeError)
    manager._emit_drift_prometheus_counters("m", "cusum", "minor", result)

    manager.drift_detected_counter = _ExplodingCounter(KeyError)
    with pytest.raises(KeyError):
        manager._emit_drift_prometheus_counters("m", "cusum", "minor", result)


def test_liveness_record_expected_error_degrades_and_unexpected_propagates() -> None:
    manager = obs.ObservabilityManager.__new__(obs.ObservabilityManager)
    manager.logger = None
    manager.changepoint_active_counter = None

    manager.changepoint_evaluations_counter = _ExplodingCounter(RuntimeError)
    manager._record_changepoint_evaluation()

    manager.changepoint_evaluations_counter = _ExplodingCounter(KeyError)
    with pytest.raises(KeyError):
        manager._record_changepoint_evaluation()


def test_detector_reset_expected_error_degrades_and_unexpected_propagates() -> None:
    class _Detector:
        def __init__(self, exc: type[Exception]) -> None:
            self._exc = exc

        def reset(self) -> None:
            raise self._exc("reset failed")

    manager = obs.ObservabilityManager.__new__(obs.ObservabilityManager)
    manager.logger = None
    manager._changepoint_detector = _Detector(RuntimeError)
    manager._reset_changepoint_detector_after_fire()

    manager._changepoint_detector = _Detector(KeyError)
    with pytest.raises(KeyError):
        manager._reset_changepoint_detector_after_fire()


def test_span_emission_expected_error_degrades_and_unexpected_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(obs, "OTEL_AVAILABLE", True)

    class _SpanTracer:
        def __init__(self, exc: type[Exception]) -> None:
            self._exc = exc

        def start_as_current_span(
            self, name: str, attributes: dict[str, object] | None = None
        ) -> object:
            raise self._exc("span failed")

    manager = obs.ObservabilityManager.__new__(obs.ObservabilityManager)
    manager.logger = None
    manager.tracer = _SpanTracer(RuntimeError)
    manager._emit_drift_otel_span({"k": "v"})

    manager.tracer = _SpanTracer(KeyError)
    with pytest.raises(KeyError):
        manager._emit_drift_otel_span({"k": "v"})


def test_warning_counter_expected_error_degrades_and_unexpected_propagates() -> None:
    manager = obs.ObservabilityManager.__new__(obs.ObservabilityManager)
    manager.logger = None

    manager.drift_warning_counter = _ExplodingCounter(RuntimeError)
    manager._increment_drift_warning_counter("m", "cusum")

    manager.drift_warning_counter = _ExplodingCounter(KeyError)
    with pytest.raises(KeyError):
        manager._increment_drift_warning_counter("m", "cusum")


def test_warning_span_expected_error_degrades_and_unexpected_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(obs, "OTEL_AVAILABLE", True)

    class _SpanTracer:
        def start_as_current_span(
            self, name: str, attributes: dict[str, object] | None = None
        ) -> object:
            raise KeyError("unexpected span failure")

    manager = obs.ObservabilityManager.__new__(obs.ObservabilityManager)
    manager.logger = None
    manager.config = SimpleNamespace(observability=SimpleNamespace())

    # Builder reads missing warn_result fields: AttributeError degrades.
    manager._emit_drift_warning_span("m", "cusum", SimpleNamespace(), 1.0, 0.0, 0.0, "")

    warn_result = SimpleNamespace(
        score_high=0.0,
        score_low=0.0,
        score=1.0,
        threshold=1.0,
        samples_since_reset=1,
        direction="up",
    )
    manager.tracer = _SpanTracer()
    with pytest.raises(KeyError):
        manager._emit_drift_warning_span("m", "cusum", warn_result, 1.0, 0.0, 0.0, "")
