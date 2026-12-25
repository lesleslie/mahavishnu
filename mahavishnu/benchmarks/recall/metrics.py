"""Prometheus gauge for recall at k (REQ-FLEETMEM-001).

Mirrors the lazy-import / no-op fallback pattern in
``mahavishnu.core.dlq_metrics``: ``prometheus_client`` is optional and a
missing install degrades to no-ops rather than failing a benchmark run.

Metric exposed:
    mahavishnu_recall_at_k{surface,dataset,k}

The plan text spells the metric ``mahavishnu.recall.at_k``; dots are not
legal Prometheus metric-name characters, so the underscores form is used.
Labels are bounded (surface and dataset names are from the harness's own
registry, ``k`` is an integer).
"""

from __future__ import annotations

import logging
import threading
from typing import Any, cast

# req: REQ-FLEETMEM-001

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_recall_metrics: RecallMetrics | None = None


def _prometheus_available() -> bool:
    """Return whether ``prometheus_client`` can be imported."""
    try:
        import prometheus_client  # noqa: F401  # optional dependency for metrics
    except ImportError:
        return False
    return True


class RecallMetrics:
    """Prometheus gauge for the recall benchmark."""

    def __init__(self) -> None:
        """Initialize the real gauge, or no-ops when Prometheus is absent."""
        self._prometheus_available = _prometheus_available()
        if self._prometheus_available:
            from prometheus_client import Gauge

            self.recall_at_k = Gauge(
                "mahavishnu_recall_at_k",
                "Recall at k from the last recall benchmark run",
                ["surface", "dataset", "k"],
            )
        else:
            logger.warning(
                "prometheus_client not available. Recall benchmark metrics "
                "will be no-ops."
            )
            self.recall_at_k = _NoOpMetric()

    def set_recall(self, surface: str, dataset: str, k: int, value: float) -> None:
        """Record the recall-at-k value for one surface and dataset."""
        self.recall_at_k.labels(surface=surface, dataset=dataset, k=str(k)).set(value)


class _NoOpMetric:
    """Stand-in gauge that accepts any label set and discards writes."""

    def labels(self, *args: Any, **kwargs: Any) -> _NoOpMetric:
        """Return self so ``.set()`` is callable."""
        return self

    def set(self, value: float) -> None:
        """Discard the value."""


def get_recall_metrics() -> RecallMetrics:
    """Return the process-wide recall metrics singleton."""
    global _recall_metrics  # process-wide lazy singleton
    with _lock:
        if _recall_metrics is None:
            _recall_metrics = RecallMetrics()
        return _recall_metrics


def reset_recall_metrics() -> None:
    """Drop the singleton, unregistering its gauge so a new one can register."""
    global _recall_metrics  # process-wide lazy singleton
    with _lock:
        metrics = _recall_metrics
        _recall_metrics = None
    if metrics is not None and metrics._prometheus_available:
        try:
            from prometheus_client import REGISTRY

            REGISTRY.unregister(cast("Any", metrics.recall_at_k))
        except Exception:  # best-effort unregister in tests
            logger.debug("recall metric unregister failed", exc_info=True)
