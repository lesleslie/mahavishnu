"""Tests for the shared OpenTelemetry test fixtures.

Plan: ``docs/plans/2026-11-22-pytest-otel-integration.md`` (Phase 1, §6.3).
Pins the three shapes the repointed sites rely on: the global
``span_exporter`` captures spans, ``tracer_provider_reset`` /
``reset_tracer_provider`` restore the process-global provider, and
``in_memory_span_provider`` captures spans without touching the global.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
import pytest

from tests.fixtures.otel_fixtures import (
    InMemorySpanProvider,
    tracer_provider_reset,
)

if TYPE_CHECKING:
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

pytestmark = pytest.mark.unit


def test_span_exporter_captures_spans_from_global_tracer(
    span_exporter: InMemorySpanExporter,
) -> None:
    """The global fixture installs a real provider and records spans."""
    assert isinstance(trace.get_tracer_provider(), TracerProvider)
    tracer = trace.get_tracer("tests.otel.global")
    with tracer.start_as_current_span("global-span"):
        pass
    names = [span.name for span in span_exporter.get_finished_spans()]
    assert names == ["global-span"]


def test_span_exporter_clear_empties_captured_spans(
    span_exporter: InMemorySpanExporter,
) -> None:
    """The exporter keeps the SDK's clear() semantics for reuse."""
    with trace.get_tracer("tests.otel.global").start_as_current_span("first"):
        pass
    assert len(span_exporter.get_finished_spans()) == 1
    span_exporter.clear()
    assert not span_exporter.get_finished_spans()


def test_tracer_provider_reset_restores_provider_and_once() -> None:
    """The reset context manager clears, allows a swap, and restores both."""
    original_provider = trace._TRACER_PROVIDER
    original_once = trace._TRACER_PROVIDER_SET_ONCE
    provider = TracerProvider()
    try:
        with tracer_provider_reset():
            assert trace._TRACER_PROVIDER is None
            assert trace._TRACER_PROVIDER_SET_ONCE._done is False
            trace.set_tracer_provider(provider)
            assert trace.get_tracer_provider() is provider
        assert trace._TRACER_PROVIDER is original_provider
        assert trace._TRACER_PROVIDER_SET_ONCE is original_once
    finally:
        provider.shutdown()


def test_reset_tracer_provider_fixture_clears_global(
    reset_tracer_provider: None,
) -> None:
    """The fixture leaves the global slot free for the test to install one."""
    assert trace._TRACER_PROVIDER is None
    provider = TracerProvider()
    try:
        trace.set_tracer_provider(provider)
        assert trace.get_tracer_provider() is provider
    finally:
        provider.shutdown()


def test_in_memory_span_provider_does_not_touch_global(
    in_memory_span_provider: InMemorySpanProvider,
) -> None:
    """The private factory captures spans and leaves the global untouched."""
    before = trace.get_tracer_provider()
    tracer = in_memory_span_provider.tracer("tests.otel.private")
    with tracer.start_as_current_span("private-span"):
        pass
    spans = in_memory_span_provider.exporter.get_finished_spans()
    assert [span.name for span in spans] == ["private-span"]
    assert trace.get_tracer_provider() is before
