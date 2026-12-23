"""Application lifecycle helpers for MahavishnuApp."""

from __future__ import annotations

import inspect
import logging
from typing import Any

logger = logging.getLogger(__name__)


async def start_poller(app: Any) -> None:
    """Start the Session-Buddy poller if configured."""
    if app.session_buddy_poller and not app.session_buddy_poller._running:
        await app.session_buddy_poller.start()
        logger.info("Session-Buddy poller started")


async def stop_poller(app: Any) -> None:
    """Stop the Session-Buddy poller and clear transitional metrics state."""
    if app.routing_metrics_server:
        logger.info("Routing metrics server reference cleared")
        app.routing_metrics_server = None

    if app.session_buddy_poller and app.session_buddy_poller._running:
        await app.session_buddy_poller.stop()
        logger.info("Session-Buddy poller stopped")


async def start_learning_pipeline(app: Any) -> None:
    """Start the learning pipeline if configured."""
    if app._learning_pipeline is not None and not app._learning_pipeline.is_running:
        await app._learning_pipeline.start()
        logger.info("Learning pipeline started")


async def stop_learning_pipeline(app: Any) -> None:
    """Stop the learning pipeline gracefully."""
    if app._learning_pipeline is not None:
        await app._learning_pipeline.stop()
        logger.info("Learning pipeline stopped")


async def shutdown(app: Any) -> None:
    """Release resources held by the app on a best-effort basis."""
    for method_name in (
        "stop_poller",
        "stop_learning_pipeline",
        "stop_budget_watchdog",
        "stop_change_point_tick_loop",
    ):
        method = getattr(app, method_name, None)
        if not callable(method):
            continue
        try:
            result = method()
            if inspect.isawaitable(result):
                await result
        except Exception:  # noqa: BLE001, RUF100  # teardown best-effort
            logger.exception("Shutdown step %s failed", method_name)

    for attr_name in ("monitoring_service", "dlq", "opensearch_integration"):
        resource = getattr(app, attr_name, None)
        if resource is None:
            continue
        closer = (
            getattr(resource, "shutdown", None)
            or getattr(resource, "close", None)
            or getattr(resource, "stop", None)
        )
        if not callable(closer):
            continue
        try:
            result = closer()
            if inspect.isawaitable(result):
                await result
        except Exception:  # noqa: BLE001, RUF100  # teardown best-effort
            logger.exception("Shutdown step %s failed", attr_name)

    adapters = getattr(app, "adapters", None)
    if isinstance(adapters, dict):
        for adapter_name, adapter in adapters.items():
            closer = getattr(adapter, "shutdown", None)
            if not callable(closer):
                continue
            try:
                result = closer()
                if inspect.isawaitable(result):
                    await result
            except Exception:  # noqa: BLE001, RUF100  # teardown best-effort
                logger.exception("Adapter %s shutdown failed", adapter_name)

    observability = getattr(app, "observability", None)
    obs_shutdown = getattr(observability, "shutdown", None)
    if callable(obs_shutdown):
        try:
            obs_shutdown()
        except Exception:  # noqa: BLE001, RUF100  # teardown best-effort
            logger.exception("Observability shutdown failed")


async def initialize_worktree_coordinator(app: Any) -> None:
    """Initialize WorktreeCoordinator after the event loop is running."""
    if app.worktree_coordinator is None and hasattr(app, "repository_manager"):
        try:
            await app.repository_manager.load()

            from .worktree_coordination import WorktreeCoordinator

            app.worktree_coordinator = WorktreeCoordinator(
                repo_manager=app.repository_manager,
                coordination_manager=app.coordination_manager,
            )

            logger.info("WorktreeCoordinator initialized")
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
            logger.warning("Failed to initialize WorktreeCoordinator: %s", exc)
