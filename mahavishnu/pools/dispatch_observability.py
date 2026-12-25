"""Observability events for pool dispatches (Control-plane Phase 7).

Each event is a structured log record whose name is the event identifier
the integration contract names:

- ``pool.dispatch.ready`` carries ``pool_id``, ``dispatch_id``,
  ``worker_id``, ``prompt_bytes`` and ``ready_latency_seconds``.
- ``pool.dispatch.fidelity`` carries ``prompt_sha256`` and
  ``delivery_fidelity``.
- ``pool.dispatch.settled`` carries ``state``, ``exit_code`` and
  ``duration_seconds``.

No high-cardinality identifier is attached to a Prometheus metric here:
dispatch ids are unique per execution, so they belong on the log/span
channel only (the same rule ``core/observability.py`` applies to
``workflow.id``).
"""

from __future__ import annotations

from typing import Any

try:
    from oneiric.core.logging import get_logger
except ImportError:  # pragma: no cover - fallback for minimal installs
    from logging import getLogger

    def get_logger(name: str) -> Any:
        return getLogger(name)


_logger = get_logger("mahavishnu.pool_dispatch")


def _emit(event: str, fields: dict[str, Any]) -> None:
    """Log one structured dispatch event on whichever logger is installed."""
    try:
        _logger.info(event, **fields)
    except TypeError:  # pragma: no cover - stdlib fallback does not take kwargs
        _logger.info("%s %s", event, fields)


def emit_dispatch_ready(
    *,
    pool_id: str,
    dispatch_id: str,
    worker_id: str | None,
    prompt_bytes: int,
    ready_latency_seconds: float,
) -> None:
    """Emit ``pool.dispatch.ready`` when the launcher's READY marker arrives."""
    _emit(
        "pool.dispatch.ready",
        {
            "pool_id": pool_id,
            "dispatch_id": dispatch_id,
            "worker_id": worker_id,
            "prompt_bytes": prompt_bytes,
            "ready_latency_seconds": ready_latency_seconds,
        },
    )


def emit_dispatch_fidelity(
    *,
    pool_id: str,
    dispatch_id: str,
    prompt_sha256: str | None,
    delivery_fidelity: str,
) -> None:
    """Emit ``pool.dispatch.fidelity`` with the prompt delivery verdict."""
    _emit(
        "pool.dispatch.fidelity",
        {
            "pool_id": pool_id,
            "dispatch_id": dispatch_id,
            "prompt_sha256": prompt_sha256,
            "delivery_fidelity": delivery_fidelity,
        },
    )


def emit_dispatch_settled(
    *,
    pool_id: str,
    dispatch_id: str,
    worker_id: str | None,
    state: str,
    exit_code: int | None,
    duration_seconds: float | None,
) -> None:
    """Emit ``pool.dispatch.settled`` once, when a dispatch reaches a terminal."""
    _emit(
        "pool.dispatch.settled",
        {
            "pool_id": pool_id,
            "dispatch_id": dispatch_id,
            "worker_id": worker_id,
            "state": state,
            "exit_code": exit_code,
            "duration_seconds": duration_seconds,
        },
    )


__all__ = [
    "emit_dispatch_fidelity",
    "emit_dispatch_ready",
    "emit_dispatch_settled",
]
