"""WebSocket integration helper for Mahavishnu application.

This module provides helper functions for integrating WebSocket server
with main Mahavishnu application and MCP server.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

from mcp_common.exceptions import ServerConfigurationError
from websockets.exceptions import WebSocketException

from mahavishnu.core.events.transport import (
    CompositeEventEnvelopeHandler,
    DLQEventHandler,
    EventBusConsumer,
    NotificationEventHandler,
    RedisEventTransport,
    RetryingEventEnvelopeHandler,
)

from .server import MahavishnuWebSocketServer
from .tls_config import get_websocket_tls_config

if TYPE_CHECKING:
    from oneiric.runtime.notifications import NotificationRouter

    from ..core.config import MahavishnuSettings
    from ..core.dead_letter_queue import DeadLetterQueue

logger = logging.getLogger(__name__)

#: Failures that ``start_websocket_server`` degrades to ``None``:
#: ``ImportError`` when ``websockets`` (``WebSocketServer.__init__``) or PyJWT
#: (``get_authenticator``) is not installed; ``OSError`` for certificate files,
#: ``websockets.serve`` binding the host/port, or the event-transport adapter's
#: connection errors; ``RuntimeError`` when SSL-context setup fails in
#: ``WebSocketServer._initialize_ssl_context``; ``ServerConfigurationError``
#: when ``server.start()`` refuses ``require_auth`` without an authenticator;
#: and ``TypeError``/``ValueError`` for malformed host/port/TLS arguments or
#: event payloads replayed by ``_start_event_consumer``. Anything else
#: propagates.
_START_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    OSError,
    RuntimeError,
    ServerConfigurationError,
    TypeError,
    ValueError,
)

#: Failures of a workflow/pool broadcast: pydantic rejects a malformed event
#: payload (``ValidationError``/``PydanticSerializationError``, both
#: ``ValueError``), a wrong payload type raises ``TypeError``, and a peer
#: sending/closing error can surface as ``WebSocketException`` from
#: ``websockets.send`` inside ``broadcast_to_room``. Anything else propagates.
_BROADCAST_ERRORS: tuple[type[Exception], ...] = (
    TypeError,
    ValueError,
    WebSocketException,
)


def _tls_enabled_from_env(raw: object) -> bool | None:
    """Interpret the environment's ``tls_enabled`` value.

    ``None`` means the environment said nothing usable, so the caller
    keeps whatever it already had.
    """
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.lower() in ("true", "1", "yes", "on")
    return None


def _verify_client_from_env(raw: object, verify_client: bool) -> bool:
    """Interpret the environment's ``verify_client`` value.

    The caller's own choice always wins — the environment can only turn
    the check on, never off.
    """
    if isinstance(raw, bool):
        return bool(verify_client or raw)
    if isinstance(raw, str):
        return bool(verify_client or raw.lower() in ("true", "1", "yes", "on"))
    return bool(verify_client)


def _resolve_tls_settings(
    cert_file: str | None,
    key_file: str | None,
    ca_file: str | None,
    verify_client: bool,
) -> tuple[bool | None, str | None, str | None, str | None, bool]:
    """Resolve the TLS block from the environment.

    The environment only fills in what the caller left unset.

    Returns:
        ``(tls_enabled, cert_file, key_file, ca_file, verify_client)``.
    """
    env_tls = get_websocket_tls_config()
    tls_enabled = _tls_enabled_from_env(env_tls["tls_enabled"])
    cert_file = (
        env_tls["cert_file"] if isinstance(env_tls["cert_file"], str) else cert_file
    )
    key_file = env_tls["key_file"] if isinstance(env_tls["key_file"], str) else key_file
    ca_file = env_tls["ca_file"] if isinstance(env_tls["ca_file"], str) else ca_file
    verify_client = _verify_client_from_env(
        env_tls.get("verify_client", False), verify_client
    )
    return tls_enabled, cert_file, key_file, ca_file, verify_client


async def _start_event_consumer(
    server: MahavishnuWebSocketServer,
    event_transport: RedisEventTransport,
    notification_router: NotificationRouter | None,
    dead_letter_queue: DeadLetterQueue | None,
) -> None:
    """Wire the Redis event transport into the running server."""
    dlq_handler = (
        DLQEventHandler(dead_letter_queue) if dead_letter_queue is not None else None
    )
    websocket_handler = RetryingEventEnvelopeHandler(
        handler=server,
        handler_name="websocket",
        dead_letter_handler=dlq_handler,
    )
    handler = websocket_handler
    if notification_router is not None:
        notification_handler = RetryingEventEnvelopeHandler(
            handler=NotificationEventHandler(notification_router),
            handler_name="notification",
            dead_letter_handler=dlq_handler,
        )
        handler = CompositeEventEnvelopeHandler(
            (
                websocket_handler,
                notification_handler,
            )
        )
    event_consumer = EventBusConsumer(
        transport=event_transport,
        handler=handler,
    )
    await event_consumer.start()
    cast("Any", server).event_consumer = event_consumer


async def start_websocket_server(
    pool_manager,
    settings: MahavishnuSettings,
    host: str | None = None,
    port: int | None = None,
    tls_enabled: bool | None = None,
    cert_file: str | None = None,
    key_file: str | None = None,
    ca_file: str | None = None,
    verify_client: bool = False,
    auto_cert: bool = False,
    event_transport: RedisEventTransport | None = None,
    notification_router: NotificationRouter | None = None,
    dead_letter_queue: DeadLetterQueue | None = None,
) -> MahavishnuWebSocketServer | None:
    """Start WebSocket server for Mahavishnu.

    Args:
        pool_manager: PoolManager instance for orchestration state
        settings: MahavishnuSettings configuration
        host: Server host address (default: from settings or 127.0.0.1)
        port: Server port number (default: from settings or 8690)
        tls_enabled: Enable TLS (default: from environment)
        cert_file: Path to TLS certificate file
        key_file: Path to TLS private key file
        ca_file: Path to CA file for client verification
        verify_client: Verify client certificates
        auto_cert: Auto-generate self-signed certificate for development

    Returns:
        MahavishnuWebSocketServer instance if enabled, None otherwise
    """
    # Check if WebSocket is enabled in settings.
    # Default to OFF when the setting is missing — fail-closed posture is
    # safer for a system service (an unexpected WS server is more surprising
    # than a missing one). See
    # ``docs/followups/2026-09-05-websocket-integration-settings-default-broadcaster-positional.md``.
    websocket_enabled = getattr(settings, "websocket_enabled", False)

    if not websocket_enabled:
        logger.info("WebSocket server disabled in settings")
        return None

    # Use provided values or fall back to settings/environment
    host = host or getattr(settings, "websocket_host", "127.0.0.1")
    port = port or getattr(settings, "websocket_port", 8690)

    # Get TLS configuration from environment if not explicitly provided
    if tls_enabled is None:
        (
            tls_enabled,
            cert_file,
            key_file,
            ca_file,
            verify_client,
        ) = _resolve_tls_settings(cert_file, key_file, ca_file, verify_client)

    try:
        # Create WebSocket server
        server = MahavishnuWebSocketServer(
            pool_manager=pool_manager,
            host=host,
            port=port,
            max_connections=1000,
            message_rate_limit=100,
            cert_file=cert_file,
            key_file=key_file,
            ca_file=ca_file,
            tls_enabled=tls_enabled if tls_enabled is not None else False,
            verify_client=verify_client,
            auto_cert=auto_cert,
        )

        # Start server
        await server.start()

        if event_transport is not None:
            await _start_event_consumer(
                server,
                event_transport,
                notification_router,
                dead_letter_queue,
            )

        scheme = "wss" if server.ssl_context else "ws"
        logger.info(f"WebSocket server started on {scheme}://{host}:{port}")

        return server

    except _START_ERRORS as e:  # constructor, start or event-consumer setup failed
        logger.error(f"Failed to start WebSocket server: {e}")
        return None


async def stop_websocket_server(
    server: MahavishnuWebSocketServer | None,
) -> None:
    """Stop WebSocket server.

    Args:
        server: MahavishnuWebSocketServer instance (can be None)
    """
    if server is None:
        return

    await server.stop()
    logger.info("WebSocket server stopped")


def get_websocket_status(server: MahavishnuWebSocketServer | None) -> dict:
    """Get WebSocket server status.

    Args:
        server: MahavishnuWebSocketServer instance (can be None)

    Returns:
        Status dictionary
    """
    if server is None:
        return {
            "enabled": False,
            "status": "not_initialized",
            "host": "127.0.0.1",
            "port": 8690,
            "secure": False,
        }

    return {
        "enabled": True,
        "status": "running" if server.is_running else "stopped",
        "host": server.host,
        "port": server.port,
        "uri": server.uri,
        "secure": server.ssl_context is not None,
        "connections": len(server.connections) if server.is_running else 0,
        "rooms": len(server.connection_rooms) if server.is_running else 0,
    }


async def broadcast_workflow_event(
    server: MahavishnuWebSocketServer | None,
    event_type: str,
    workflow_id: str,
    data: dict,
) -> bool:
    """Broadcast a workflow event via WebSocket.

    Args:
        server: MahavishnuWebSocketServer instance (can be None)
        event_type: Type of event (started, completed, failed, etc.)
        workflow_id: Workflow identifier
        data: Event data

    Returns:
        True if broadcast successful, False otherwise
    """
    if server is None or not server.is_running:
        return False

    try:
        # Map event type to broadcast method
        if event_type == "started":
            await server.broadcast_workflow_started(workflow_id, data)
        elif event_type == "stage_completed":
            await server.broadcast_workflow_stage_completed(
                workflow_id,
                data.get("stage_name", "unknown"),
                data.get("result", {}),
            )
        elif event_type == "completed":
            await server.broadcast_workflow_completed(workflow_id, data)
        elif event_type == "failed":
            await server.broadcast_workflow_failed(
                workflow_id,
                data.get("error", "Unknown error"),
            )
        else:
            logger.warning(f"Unknown workflow event type: {event_type}")
            return False

        return True

    except _BROADCAST_ERRORS as e:  # broadcast or payload-encoding failure
        logger.error(f"Error broadcasting workflow event: {e}")
        return False


async def broadcast_pool_event(
    server: MahavishnuWebSocketServer | None,
    event_type: str,
    pool_id: str,
    data: dict,
) -> bool:
    """Broadcast a pool event via WebSocket.

    Args:
        server: MahavishnuWebSocketServer instance (can be None)
        event_type: Type of event (status_changed, etc.)
        pool_id: Pool identifier
        data: Event data

    Returns:
        True if broadcast successful, False otherwise
    """
    if server is None or not server.is_running:
        return False

    try:
        if event_type == "status_changed":
            await server.broadcast_pool_status_changed(pool_id, data)
        elif event_type == "worker_status_changed":
            await server.broadcast_worker_status_changed(
                data.get("worker_id", "unknown"),
                data.get("status", "unknown"),
                pool_id,
            )
        else:
            logger.warning(f"Unknown pool event type: {event_type}")
            return False

        return True

    except _BROADCAST_ERRORS as e:  # broadcast or payload-encoding failure
        logger.error(f"Error broadcasting pool event: {e}")
        return False


class WebSocketBroadcaster:
    """Helper class for broadcasting events via WebSocket.

    Provides a convenient interface for broadcasting events from
    within workflow execution and pool management code.

    Example:
        >>> broadcaster = WebSocketBroadcaster(websocket_server)
        >>> await broadcaster.workflow_started("wf_123", {"prompt": "Write code"})
        >>> await broadcaster.workflow_stage_completed("wf_123", "stage1", {})
    """

    def __init__(self, server: MahavishnuWebSocketServer | None = None):
        """Initialize broadcaster.

        Args:
            server: MahavishnuWebSocketServer instance (can be None)
        """
        self.server = server

    async def workflow_started(self, workflow_id: str, metadata: dict) -> bool:
        """Broadcast workflow started event."""
        return await broadcast_workflow_event(
            self.server, "started", workflow_id, metadata
        )

    async def workflow_stage_completed(
        self, workflow_id: str, stage_name: str, result: dict
    ) -> bool:
        """Broadcast workflow stage completed event."""
        return await broadcast_workflow_event(
            self.server,
            "stage_completed",
            workflow_id,
            {"stage_name": stage_name, "result": result},
        )

    async def workflow_completed(self, workflow_id: str, result: dict) -> bool:
        """Broadcast workflow completed event."""
        return await broadcast_workflow_event(
            self.server, "completed", workflow_id, result
        )

    async def workflow_failed(self, workflow_id: str, error: str) -> bool:
        """Broadcast workflow failed event."""
        return await broadcast_workflow_event(
            self.server, "failed", workflow_id, {"error": error}
        )

    async def pool_status_changed(self, pool_id: str, status: dict) -> bool:
        """Broadcast pool status changed event."""
        return await broadcast_pool_event(
            self.server, "status_changed", pool_id, status
        )

    async def worker_status_changed(
        self, worker_id: str, status: str, pool_id: str
    ) -> bool:
        """Broadcast worker status changed event."""
        return await broadcast_pool_event(
            self.server,
            "worker_status_changed",
            pool_id,
            {"worker_id": worker_id, "status": status},
        )
