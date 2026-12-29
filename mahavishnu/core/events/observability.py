"""Observability instruments for the canonical event-wire boundary."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

try:
    from oneiric.core.logging import get_logger
except ImportError:
    # See `core/events/__init__.py` module docstring — the `mahavishnu`
    # CLI must start from any CWD so the post-commit git hook installed
    # by `mahavishnu index install-hooks` works in every Bodai repo.
    from logging import (
        getLogger as get_logger,  # noqa: N813 — oneiric exposes get_logger; fallback keeps snake_case binding
    )

from opentelemetry import metrics

if TYPE_CHECKING:
    from collections.abc import Generator

_logger = get_logger("mahavishnu.event_wire")
_meter = metrics.get_meter(__name__)
_wire_converted = _meter.create_counter("mahavishnu.event.wire.converted_total")
_wire_conversion_failed = _meter.create_counter(
    "mahavishnu.event.wire.conversion_failed_total"
)
_legacy_decoded = _meter.create_counter("mahavishnu.event.wire.legacy_decoded_total")
_wire_decode_failed = _meter.create_counter("mahavishnu.event.wire.decode_failed_total")


@dataclass
class ConversionLogSummary:
    """Wire-conversion events counted while per-envelope logging is aggregated."""

    converted: int = 0
    conversion_failed: int = 0
    legacy_decoded: int = 0
    decode_failed: int = 0

    @property
    def total(self) -> int:
        return (
            self.converted
            + self.conversion_failed
            + self.legacy_decoded
            + self.decode_failed
        )


_scan_summary: ContextVar[ConversionLogSummary | None] = ContextVar(
    "mahavishnu_event_wire_scan_summary", default=None
)


@contextmanager
def aggregate_conversion_logging() -> Generator[ConversionLogSummary]:
    """Count wire-conversion events instead of logging one line per envelope.

    A bounded reverse scan can decode thousands of envelopes on the event
    loop; one INFO line per envelope drowns the log. The counters still
    tick; only the per-envelope log line is replaced, and the scan logs
    one summary from the returned object.
    """
    summary = ConversionLogSummary()
    token = _scan_summary.set(summary)
    try:
        yield summary
    finally:
        _scan_summary.reset(token)


def record_wire_converted(*, direction: str, source: str) -> None:
    attributes = {"direction": direction, "source": source}
    _wire_converted.add(1, attributes=attributes)
    summary = _scan_summary.get()
    if summary is not None:
        summary.converted += 1
        return
    _logger.info("event.wire.converted", **attributes)  # ty: ignore[invalid-argument-type]


def record_wire_conversion_failed(*, direction: str, reason: str) -> None:
    attributes = {"direction": direction, "reason": reason}
    _wire_conversion_failed.add(1, attributes=attributes)
    summary = _scan_summary.get()
    if summary is not None:
        summary.conversion_failed += 1
        return
    _logger.warning("event.wire.conversion_failed", **attributes)  # ty: ignore[invalid-argument-type]


def record_legacy_decoded(*, consumer: str) -> None:
    attributes = {"consumer": consumer}
    _legacy_decoded.add(1, attributes=attributes)
    summary = _scan_summary.get()
    if summary is not None:
        summary.legacy_decoded += 1
        return
    _logger.info("event.wire.legacy_decoded", **attributes)  # ty: ignore[invalid-argument-type]


def record_wire_decode_failed(*, consumer: str, reason: str) -> None:
    attributes = {"consumer": consumer, "reason": reason}
    _wire_decode_failed.add(1, attributes=attributes)
    summary = _scan_summary.get()
    if summary is not None:
        summary.decode_failed += 1
        return
    _logger.warning("event.wire.decode_failed", **attributes)  # ty: ignore[invalid-argument-type]
