"""Factory functions for singleton management.

Provides singleton access to expensive resources:
- PoolManager (multi-pool orchestration)
- MahavishnuWebSocketServer (real-time updates)
- TerminalManager (terminal sessions)

This module prevents the expensive re-initialization of these resources in every
 function call, the which is critical for integration implementations where
 new PoolManager() instances are created
 frequently.

Design Reference:
- docs/plans/PRE_IMPLEMENTATION_CHECKLIST.md (P0-2)

Usage:
    from mahavishnu.factories import (
        get_pool_manager,
        get_websocket_server,
        get_terminal_manager
        initialize_websocket_server
        reset_all_factories
    )

    # Singleton pattern for easy testing
    pool_mgr = get_pool_manager()
    pool_mgr2 = get_pool_manager()  # Same instance
    assert pool_mgr is pool_mgr_2
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from oneiric.core.logging import get_logger

from mahavishnu.core.errors import MahavishnuError
from mahavishnu.pools import PoolManager
from mahavishnu.websocket import MahavishnuWebSocketServer

if TYPE_CHECKING:
    from mahavishnu.terminal import TerminalManager

logger = get_logger(__name__)

#: Failures while wiring the optional EventBridge publisher or resolving its
#: operator-supplied factory: missing dependencies, settings validation,
#: invalid env syntax, a broken server hook, or a factory that raises one of
#: these types. Unexpected programming errors propagate.
_EVENTBRIDGE_WIRING_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    MahavishnuError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
)

# Singleton instances
_pool_manager: PoolManager | None = None
_websocket_server: MahavishnuWebSocketServer | None = None
_terminal_manager: TerminalManager | None = None

_pool_lock = threading.Lock()
_ws_lock = threading.Lock()
_tm_lock = threading.Lock()


def get_pool_manager(
    terminal_manager: TerminalManager | None = None,
    session_buddy_client: Any = None,
    message_bus: Any = None,
    event_publisher: Any = None,
    mcp_state: Any = None,
) -> PoolManager:
    """Get or create singleton PoolManager instance.

    Returns singleton PoolManager, reusing existing instance if available.

    Args:
        terminal_manager: Optional TerminalManager (will use get_terminal_manager() if not provided)
        session_buddy_client: Optional Session-Buddy client
        message_bus: Optional MessageBus instance
    """
    global _pool_manager

    if _pool_manager is not None:
        return _pool_manager

    with _pool_lock:
        if _pool_manager is None:
            # Get terminal manager singleton first
            tm = get_terminal_manager()
            from mahavishnu.core.config import get_settings

            _pool_manager = PoolManager(
                terminal_manager=tm,
                session_buddy_client=session_buddy_client,
                message_bus=message_bus,
                event_publisher=event_publisher,
                mcp_state=mcp_state,
                caller_quota=get_settings().caller_quota,
            )

    return _pool_manager


def get_websocket_server(
    pool_manager: PoolManager | None = None,
    host: str = "127.0.0.1",
    port: int = 8690,
    max_connections: int = 1000,
    message_rate_limit: int = 100,
    require_auth: bool = False,
    tls_enabled: bool = False,
    cert_file: str | None = None,
    key_file: str | None = None,
) -> MahavishnuWebSocketServer:
    """Get or create singleton WebSocketServer instance.

    Returns singleton MahavishnuWebSocketServer, reusing existing instance if available.

    Args:
        pool_manager: PoolManager instance for orchestration state
        host: Server host address
        port: Server port number
        max_connections: Maximum concurrent connections
        message_rate_limit: Messages per second per connection
        require_auth: Require JWT authentication
        tls_enabled: Enable TLS
        cert_file: Path to TLS certificate file
        key_file: Path to TLS private key file
    """
    global _websocket_server

    if _websocket_server is not None:
        return _websocket_server

    with _ws_lock:
        if _websocket_server is None:
            # Ensure pool_manager is available
            if pool_manager is None:
                pool_manager = get_pool_manager()

            _websocket_server = MahavishnuWebSocketServer(
                pool_manager=pool_manager,
                host=host,
                port=port,
                max_connections=max_connections,
                message_rate_limit=message_rate_limit,
                require_auth=require_auth,
                tls_enabled=tls_enabled,
                cert_file=cert_file,
                key_file=key_file,
            )
            _wire_eventbridge_publisher(_websocket_server)

    return _websocket_server


def _wire_eventbridge_publisher(server: MahavishnuWebSocketServer) -> None:
    """Construct an EventBridgePublisher (when opted in) and inject it.

    Called by ``get_websocket_server`` after the singleton is created.
    Production callers can supply a bridge via the
    ``MAHAVISHNU_EVENTBRIDGE_BRIDGE`` env var or by setting the
    ``eventbridge.endpoint`` field. When neither is provided the
    resolver returns None and the existing publisher (if any) is
    cleared so a previously-wired bridge stops emitting.

    Known wiring failures (missing imports, settings validation, and the
    optional bridge factory's caught errors) are logged at WARNING so
    EventBridge wiring degrades without a publisher; unexpected errors
    propagate to the caller.
    """
    try:
        from mahavishnu.core.config import MahavishnuSettings
        from mahavishnu.core.events.eventbridge_publisher import EventBridgePublisher
        from mahavishnu.core.events.publisher import set_publisher

        settings = MahavishnuSettings()
        bridge = _resolve_bridge_from_env(settings)
        eb = settings.eventbridge
        if eb.enabled and not eb.dry_run and bridge is not None:
            publisher = EventBridgePublisher(bridge)
            server.set_eventbridge_publisher(publisher)
            set_publisher(publisher)
            logger.info(
                "EventBridge publisher wired (endpoint=%s)",
                eb.endpoint or "default",
            )
        else:
            set_publisher(None)
            server.set_eventbridge_publisher(None)
            logger.debug(
                "EventBridge publisher not wired (opt-out or runtime unavailable)"
            )
    except (
        _EVENTBRIDGE_WIRING_ERRORS
    ) as exc:  # optional wiring; continue without publisher
        logger.warning(
            "EventBridge wiring failed (%s); continuing without publisher",
            exc,
        )


def _resolve_bridge_from_env(settings: Any) -> Any | None:
    """Optional bridge resolver hook.

    Operators can wire a Oneiric EventBridge by setting
    ``MAHAVISHNU_EVENTBRIDGE_BRIDGE`` to a fully-qualified factory
    callable. This function reads that env var (if any) and invokes
    the factory. Returns None when no factory is configured or a caught
    resolution/factory failure occurs; unexpected errors propagate.

    The actual Oneiric runtime initialization is deferred -- this is
    the seam where production code will pass a real ``EventBridge``.
    """
    import os

    factory_path = os.getenv("MAHAVISHNU_EVENTBRIDGE_BRIDGE")
    if not factory_path:
        return None
    try:
        module_name, attr = factory_path.rsplit(".", 1)
        import importlib

        factory = getattr(importlib.import_module(module_name), attr)
        return factory(settings)
    except _EVENTBRIDGE_WIRING_ERRORS:  # invalid env / caught factory error: no bridge
        return None


def get_terminal_manager(
    adapter: Any = None,
    config: Any = None,
) -> TerminalManager:
    """Get or create singleton TerminalManager instance.

    This is a fallback for when terminal_manager is needed but not provided.
    Most code should use get_pool_manager() instead.

    Args:
        adapter: Optional terminal adapter
        config: Optional terminal settings
    """
    global _terminal_manager

    if _terminal_manager is not None:
        return _terminal_manager

    with _tm_lock:
        if _terminal_manager is None:
            # Import here to avoid circular imports
            from mahavishnu.terminal import TerminalManager as TerminalManagerCls

            _terminal_manager = TerminalManagerCls(adapter=adapter, config=config)

    return _terminal_manager


def initialize_websocket_server(
    pool_manager: PoolManager | None = None,
    host: str = "127.0.0.1",
    port: int = 8690,
    max_connections: int = 1000,
    message_rate_limit: int = 100,
    require_auth: bool = False,
    tls_enabled: bool = False,
    cert_file: str | None = None,
    key_file: str | None = None,
) -> None:
    """Initialize WebSocket server with optional auto-start.

    This is a convenience function for application startup.

    Args:
        pool_manager: PoolManager instance for orchestration state
        host: Server host address
        port: Server port number
        max_connections: Maximum concurrent connections
        message_rate_limit: Messages per second per connection
        require_auth: Require JWT authentication
        tls_enabled: Enable TLS
        cert_file: Path to TLS certificate file
        key_file: Path to TLS private key file
    """
    get_websocket_server(
        pool_manager=pool_manager,
        host=host,
        port=port,
        max_connections=max_connections,
        message_rate_limit=message_rate_limit,
        require_auth=require_auth,
        tls_enabled=tls_enabled,
        cert_file=cert_file,
        key_file=key_file,
    )

    # Note: Caller should await server.start() if needed
    logger.info(f"WebSocket server initialized on {host}:{port}")


def reset_all_factories() -> None:
    """Reset all singleton instances.

    This is primarily intended for testing purposes.
    """
    global _pool_manager, _websocket_server, _terminal_manager

    with _pool_lock:
        _pool_manager = None

    with _ws_lock:
        _websocket_server = None

    with _tm_lock:
        _terminal_manager = None

    logger.info("All factory singletons reset")


__all__ = [
    "get_pool_manager",
    "get_terminal_manager",
    "get_websocket_server",
    "initialize_websocket_server",
    "reset_all_factories",
]
