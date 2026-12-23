"""Shared OpenTelemetry test fixtures.

Phase 1 of ``docs/plans/2026-11-22-pytest-otel-integration.md`` (§6.3):
an in-memory span exporter/provider pair plus the process-global provider
reset. In-memory only — no export, no pytest plugin, no flags.

Every fixture is function-scoped, so each xdist worker process starts and
restores its own global provider independently. Two shapes are offered:

* ``span_exporter`` installs a provider + ``InMemorySpanExporter`` as the
  global ``opentelemetry.trace`` provider for the test's duration and
  restores the previous provider on teardown.
* ``in_memory_span_provider`` returns a private provider/exporter pair
  without touching the global provider, for tests that monkeypatch a
  module-level tracer.

Scope caveat: ``span_exporter`` swaps the process-global provider for the
duration of one test. That isolates tracers resolved *during* the test, but
OpenTelemetry's ``ProxyTracer`` caches the first real provider it resolves
to, so a tracer obtained before the fixture installs its provider stays
bound to whichever provider it saw first, even after teardown. Phase 2's
session-scoped provider installed before collection (§4.8) is the durable
fix for module-level tracers.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.util._once import Once
import pytest

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

__all__ = [
    "InMemorySpanProvider",
    "in_memory_span_provider",
    "reset_tracer_provider",
    "span_exporter",
    "tracer_provider_reset",
]


@dataclass(frozen=True)
class InMemorySpanProvider:
    """A private ``TracerProvider`` wired to a fresh in-memory exporter."""

    provider: TracerProvider
    exporter: InMemorySpanExporter

    def tracer(self, name: str) -> trace.Tracer:
        """Return a tracer bound to this private provider."""
        return self.provider.get_tracer(name)


def _build_in_memory_span_provider() -> InMemorySpanProvider:
    """Construct a private provider/exporter pair."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return InMemorySpanProvider(provider=provider, exporter=exporter)


@contextmanager
def tracer_provider_reset() -> Generator[None]:
    """Clear the global tracer provider and restore it on exit.

    Mirrors ``mcp-common/tests/unit/test_producer_telemetry.py:54-70``:
    the OTel SDK installs the global provider exactly once per process,
    so swapping both ``_TRACER_PROVIDER`` and its ``Once`` guard is what
    makes a later ``trace.set_tracer_provider`` take effect. This context
    swaps and restores the globals only; a provider installed inside it is
    owned by the caller and must be shut down by the caller.
    """
    original_provider = trace._TRACER_PROVIDER  # ty: ignore[missing-attribute]
    original_once = trace._TRACER_PROVIDER_SET_ONCE  # ty: ignore[missing-attribute]
    trace._TRACER_PROVIDER = None  # ty: ignore[missing-attribute]
    trace._TRACER_PROVIDER_SET_ONCE = Once()  # ty: ignore[missing-attribute]
    try:
        yield
    finally:
        trace._TRACER_PROVIDER = original_provider  # ty: ignore[missing-attribute]
        trace._TRACER_PROVIDER_SET_ONCE = original_once  # ty: ignore[missing-attribute]


@pytest.fixture
def reset_tracer_provider() -> Iterator[None]:
    """Yield with the global tracer provider cleared; restore it afterwards."""
    with tracer_provider_reset():
        yield


@pytest.fixture
def in_memory_span_provider() -> Iterator[InMemorySpanProvider]:
    """Return a private provider/exporter pair; the global is untouched.

    The provider is shut down on teardown so its ``SimpleSpanProcessor``
    releases the exporter instead of keeping it alive until process exit.
    """
    capture = _build_in_memory_span_provider()
    try:
        yield capture
    finally:
        capture.provider.shutdown()


@pytest.fixture
def span_exporter() -> Iterator[InMemorySpanExporter]:
    """Install an in-memory provider as the global tracer provider.

    The previous global provider is restored and this test's provider is
    shut down on teardown, so the provider and exporter are not retained
    past the test. Tracers resolved during the test are isolated too; a
    tracer resolved before the swap keeps its first provider (see the
    module docstring's scope caveat).
    """
    with tracer_provider_reset():
        capture = _build_in_memory_span_provider()
        trace.set_tracer_provider(capture.provider)
        try:
            yield capture.exporter
        finally:
            capture.provider.shutdown()
