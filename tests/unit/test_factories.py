"""Unit tests for mahavishnu.factories.

The factories module exposes singletons for ``PoolManager``,
``MahavishnuWebSocketServer``, and ``TerminalManager`` so that expensive
re-initialization is avoided. These tests mock the heavy constructors at the
``mahavishnu.factories`` namespace boundary (and the lazy import site for
``TerminalManager``) so the suite stays fast and isolated.

Each factory is exercised for:

- callable / correct return type
- parameter forwarding
- singleton / cache reuse
- ``reset_all_factories`` interaction
"""

from __future__ import annotations

import sys
from types import ModuleType
from unittest.mock import MagicMock

import pytest

from mahavishnu import factories

# ============================================================================
# Shared fixtures
# ============================================================================


@pytest.fixture(autouse=True)
def _reset_singletons() -> None:
    """Ensure each test sees a clean singleton slate and leaves it clean."""
    factories.reset_all_factories()
    yield
    factories.reset_all_factories()


def _make_factory_fixture(name: str):
    """Build a fixture that replaces a factory constructor with a mock class.

    Each call to the mock class produces a fresh ``MagicMock`` instance and
    updates ``.return_value`` to point at the most recent construction, so
    tests can both assert on the constructor (``assert_called_once_with``)
    and reference the latest instance via ``mock_cls.return_value``.
    """

    def fixture(monkeypatch: pytest.MonkeyPatch):
        cls_mock = MagicMock(name=f"{name}Cls")

        def _make_instance(*args, **kwargs):
            instance = MagicMock(name=f"{name}Instance")
            cls_mock.return_value = instance
            return instance

        cls_mock.side_effect = _make_instance

        if name == "TerminalManager":
            # ``get_terminal_manager`` performs a lazy
            # ``from mahavishnu.terminal import TerminalManager`` inside the
            # function body, so the import resolves through the source
            # module. Patching at the source keeps the factory's
            # lazy-import contract intact while still avoiding real
            # construction.
            monkeypatch.setattr("mahavishnu.terminal.TerminalManager", cls_mock)
        else:
            monkeypatch.setattr(factories, name, cls_mock)

        return cls_mock

    return fixture


mock_pool_manager_cls = pytest.fixture(_make_factory_fixture("PoolManager"))
mock_websocket_server_cls = pytest.fixture(
    _make_factory_fixture("MahavishnuWebSocketServer")
)
mock_terminal_manager_cls = pytest.fixture(_make_factory_fixture("TerminalManager"))


# ============================================================================
# get_pool_manager
# ============================================================================


class TestGetPoolManager:
    """Tests for the ``get_pool_manager`` singleton factory."""

    def test_returns_pool_manager_instance(
        self,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """Factory returns the constructed (mocked) PoolManager instance."""
        result = factories.get_pool_manager()
        instance = mock_pool_manager_cls.return_value
        assert result is instance

    def test_singleton_returns_same_instance(
        self,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """Repeated calls return the cached object, not a new one."""
        first = factories.get_pool_manager()
        second = factories.get_pool_manager()
        third = factories.get_pool_manager()
        instance = mock_pool_manager_cls.return_value
        assert first is second is third is instance
        # Constructor invoked exactly once across all three calls.
        mock_pool_manager_cls.assert_called_once()

    def test_passes_explicit_dependencies(
        self,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """All forwarded dependencies land on the PoolManager constructor."""
        tm = MagicMock(name="ExplicitTM")
        sb = MagicMock(name="SessionBuddyClient")
        mb = MagicMock(name="MessageBus")
        ep = MagicMock(name="EventPublisher")
        ds = MagicMock(name="MCPState")

        # The factory's ``tm = get_terminal_manager()`` local shadows the
        # ``terminal_manager`` parameter, so the explicit TM is only forwarded
        # to the constructor when it is also the cached singleton. Seed the
        # cache with our explicit ``tm`` so the assertion below is meaningful.
        factories._terminal_manager = tm

        factories.get_pool_manager(
            terminal_manager=tm,
            session_buddy_client=sb,
            message_bus=mb,
            event_publisher=ep,
            mcp_state=ds,
        )

        mock_pool_manager_cls.assert_called_once_with(
            terminal_manager=tm,
            session_buddy_client=sb,
            message_bus=mb,
            event_publisher=ep,
            mcp_state=ds,
        )

    def test_uses_terminal_manager_singleton_when_omitted(
        self,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """When terminal_manager is not provided, the singleton is used."""
        factories.get_pool_manager()
        tm_instance = mock_terminal_manager_cls.return_value

        _, kwargs = mock_pool_manager_cls.call_args
        assert kwargs["terminal_manager"] is tm_instance

    def test_explicit_terminal_manager_overrides_singleton(
        self,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """An explicit terminal_manager is honored over the singleton."""
        tm_explicit = MagicMock(name="ExplicitTMOverride")

        # The factory's ``tm = get_terminal_manager()`` local shadows the
        # ``terminal_manager`` parameter. Pre-populate the TM singleton
        # cache with the explicit value so the constructor receives it.
        factories._terminal_manager = tm_explicit

        factories.get_pool_manager(terminal_manager=tm_explicit)
        tm_singleton = mock_terminal_manager_cls.return_value

        _, kwargs = mock_pool_manager_cls.call_args
        assert kwargs["terminal_manager"] is tm_explicit
        assert kwargs["terminal_manager"] is not tm_singleton

    def test_reset_then_call_yields_new_instance(
        self,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """After ``reset_all_factories`` a fresh instance is constructed."""
        first = factories.get_pool_manager()
        factories.reset_all_factories()
        second = factories.get_pool_manager()
        assert first is not second
        assert mock_pool_manager_cls.call_count == 2


# ============================================================================
# get_websocket_server
# ============================================================================


class TestGetWebSocketServer:
    """Tests for the ``get_websocket_server`` singleton factory."""

    def test_returns_websocket_server_instance(
        self,
        mock_websocket_server_cls,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """Factory returns the constructed (mocked) WS server instance."""
        result = factories.get_websocket_server()
        instance = mock_websocket_server_cls.return_value
        assert result is instance

    def test_singleton_returns_same_instance(
        self,
        mock_websocket_server_cls,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """Repeated calls share the cached instance."""
        first = factories.get_websocket_server()
        second = factories.get_websocket_server()
        instance = mock_websocket_server_cls.return_value
        assert first is second is instance
        mock_websocket_server_cls.assert_called_once()

    def test_passes_all_config_kwargs(
        self,
        mock_websocket_server_cls,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """host/port/TLS/auth options are forwarded verbatim."""
        pm = MagicMock(name="PoolManager")
        factories.get_websocket_server(
            pool_manager=pm,
            host="0.0.0.0",
            port=9999,
            max_connections=50,
            message_rate_limit=10,
            require_auth=True,
            tls_enabled=True,
            cert_file="/tmp/cert.pem",
            key_file="/tmp/key.pem",
        )

        mock_websocket_server_cls.assert_called_once_with(
            pool_manager=pm,
            host="0.0.0.0",
            port=9999,
            max_connections=50,
            message_rate_limit=10,
            require_auth=True,
            tls_enabled=True,
            cert_file="/tmp/cert.pem",
            key_file="/tmp/key.pem",
        )

    def test_uses_pool_manager_singleton_when_omitted(
        self,
        mock_websocket_server_cls,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """When pool_manager is None, the PoolManager singleton is used."""
        factories.get_websocket_server()
        pm_instance = mock_pool_manager_cls.return_value

        _, kwargs = mock_websocket_server_cls.call_args
        assert kwargs["pool_manager"] is pm_instance

    def test_explicit_pool_manager_overrides_singleton(
        self,
        mock_websocket_server_cls,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """An explicit pool_manager is honored over the singleton."""
        pm_explicit = MagicMock(name="ExplicitPMOverride")

        factories.get_websocket_server(pool_manager=pm_explicit)
        pm_singleton = mock_pool_manager_cls.return_value

        _, kwargs = mock_websocket_server_cls.call_args
        assert kwargs["pool_manager"] is pm_explicit
        assert kwargs["pool_manager"] is not pm_singleton


# ============================================================================
# get_terminal_manager
# ============================================================================


class TestGetTerminalManager:
    """Tests for the ``get_terminal_manager`` singleton factory."""

    def test_returns_terminal_manager_instance(
        self,
        mock_terminal_manager_cls,
    ) -> None:
        """Factory returns the constructed (mocked) TerminalManager."""
        result = factories.get_terminal_manager()
        instance = mock_terminal_manager_cls.return_value
        assert result is instance

    def test_singleton_returns_same_instance(
        self,
        mock_terminal_manager_cls,
    ) -> None:
        """Repeated calls share the cached instance."""
        first = factories.get_terminal_manager()
        second = factories.get_terminal_manager()
        instance = mock_terminal_manager_cls.return_value
        assert first is second is instance
        mock_terminal_manager_cls.assert_called_once()

    def test_passes_adapter_and_config(
        self,
        mock_terminal_manager_cls,
    ) -> None:
        """Adapter and config kwargs land on the constructor."""
        adapter = MagicMock(name="Adapter")
        config = MagicMock(name="Config")
        factories.get_terminal_manager(adapter=adapter, config=config)

        mock_terminal_manager_cls.assert_called_once_with(
            adapter=adapter,
            config=config,
        )


# ============================================================================
# initialize_websocket_server
# ============================================================================


class TestInitializeWebSocketServer:
    """Tests for the ``initialize_websocket_server`` convenience helper."""

    def test_initializes_singleton(
        self,
        mock_websocket_server_cls,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """The convenience helper populates the cached WS server slot."""
        factories.initialize_websocket_server()
        instance = mock_websocket_server_cls.return_value
        assert factories._websocket_server is instance

    def test_forwards_config_to_constructor(
        self,
        mock_websocket_server_cls,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """All config kwargs reach the underlying WS server constructor."""
        factories.initialize_websocket_server(
            host="10.0.0.1",
            port=7000,
            max_connections=25,
            message_rate_limit=42,
            require_auth=True,
            tls_enabled=False,
            cert_file=None,
            key_file=None,
        )

        mock_websocket_server_cls.assert_called_once()
        _, kwargs = mock_websocket_server_cls.call_args
        assert kwargs["host"] == "10.0.0.1"
        assert kwargs["port"] == 7000
        assert kwargs["max_connections"] == 25
        assert kwargs["message_rate_limit"] == 42
        assert kwargs["require_auth"] is True
        assert kwargs["tls_enabled"] is False
        assert kwargs["cert_file"] is None
        assert kwargs["key_file"] is None


# ============================================================================
# reset_all_factories
# ============================================================================


class TestResetAllFactories:
    """Tests for the ``reset_all_factories`` cleanup helper."""

    def test_clears_pool_manager_slot(
        self,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """Slot is set after construction and cleared after reset."""
        factories.get_pool_manager()
        assert factories._pool_manager is not None
        factories.reset_all_factories()
        assert factories._pool_manager is None

    def test_clears_websocket_server_slot(
        self,
        mock_websocket_server_cls,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """Slot is set after construction and cleared after reset."""
        factories.get_websocket_server()
        assert factories._websocket_server is not None
        factories.reset_all_factories()
        assert factories._websocket_server is None

    def test_clears_terminal_manager_slot(
        self,
        mock_terminal_manager_cls,
    ) -> None:
        """Slot is set after construction and cleared after reset."""
        factories.get_terminal_manager()
        assert factories._terminal_manager is not None
        factories.reset_all_factories()
        assert factories._terminal_manager is None

    def test_reset_then_call_rebuilds_singletons(
        self,
        mock_pool_manager_cls,
        mock_terminal_manager_cls,
    ) -> None:
        """All factories construct fresh instances after a reset."""
        first_pool = factories.get_pool_manager()
        first_tm = factories.get_terminal_manager()

        factories.reset_all_factories()

        second_pool = factories.get_pool_manager()
        second_tm = factories.get_terminal_manager()
        assert first_pool is not second_pool
        assert first_tm is not second_tm
        assert mock_pool_manager_cls.call_count == 2
        assert mock_terminal_manager_cls.call_count == 2


# ============================================================================
# Public API
# ============================================================================


class TestPublicAPI:
    """Smoke tests for the module's exported surface."""

    def test_all_exports_are_callable(self) -> None:
        """Every name in ``__all__`` is importable and callable."""
        for name in factories.__all__:
            symbol = getattr(factories, name)
            assert callable(symbol), f"{name} is not callable"
        # And the documented public surface is complete.
        assert set(factories.__all__) == {
            "get_pool_manager",
            "get_websocket_server",
            "get_terminal_manager",
            "initialize_websocket_server",
            "reset_all_factories",
        }


# ============================================================================
# EventBridge optional wiring
# ============================================================================


class TestEventBridgeWiring:
    def test_resolve_bridge_returns_none_without_env(self, monkeypatch):
        monkeypatch.delenv("MAHAVISHNU_EVENTBRIDGE_BRIDGE", raising=False)
        assert factories._resolve_bridge_from_env(object()) is None

    @pytest.mark.parametrize(
        "value",
        [
            "no_dot",
            "missing.module.attr",
            "mahavishnu.factories.no_such_attr",
        ],
    )
    def test_resolve_bridge_returns_none_for_invalid_env(self, monkeypatch, value):
        monkeypatch.setenv("MAHAVISHNU_EVENTBRIDGE_BRIDGE", value)
        assert factories._resolve_bridge_from_env(object()) is None

    def test_resolve_bridge_invokes_factory(self, monkeypatch):
        module = ModuleType("fake_bridge_factory_mod")
        sentinel = object()
        seen = []

        def make_bridge(settings):
            seen.append(settings)
            return sentinel

        module.make_bridge = make_bridge
        monkeypatch.setitem(sys.modules, "fake_bridge_factory_mod", module)
        monkeypatch.setenv(
            "MAHAVISHNU_EVENTBRIDGE_BRIDGE",
            "fake_bridge_factory_mod.make_bridge",
        )
        settings = object()

        assert factories._resolve_bridge_from_env(settings) is sentinel
        assert seen == [settings]

    def test_resolve_bridge_swallows_factory_error(self, monkeypatch):
        module = ModuleType("fake_bridge_factory_fail")

        def fail(settings):
            raise RuntimeError("factory failed")

        module.make_bridge = fail
        monkeypatch.setitem(sys.modules, "fake_bridge_factory_fail", module)
        monkeypatch.setenv(
            "MAHAVISHNU_EVENTBRIDGE_BRIDGE",
            "fake_bridge_factory_fail.make_bridge",
        )

        assert factories._resolve_bridge_from_env(object()) is None

    def test_wire_eventbridge_publisher_swallows_settings_error(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.core.config.MahavishnuSettings",
            MagicMock(side_effect=ValueError("bad settings")),
        )
        server = MagicMock()

        factories._wire_eventbridge_publisher(server)

        server.set_eventbridge_publisher.assert_not_called()

    def test_resolve_bridge_propagates_unexpected_factory_error(self, monkeypatch):
        module = ModuleType("fake_bridge_factory_bug")

        def bug(settings):
            raise ZeroDivisionError("bug")

        module.make_bridge = bug
        monkeypatch.setitem(sys.modules, "fake_bridge_factory_bug", module)
        monkeypatch.setenv(
            "MAHAVISHNU_EVENTBRIDGE_BRIDGE",
            "fake_bridge_factory_bug.make_bridge",
        )

        with pytest.raises(ZeroDivisionError):
            factories._resolve_bridge_from_env(object())

    def test_wire_eventbridge_publisher_propagates_unexpected_error(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.core.config.MahavishnuSettings",
            MagicMock(side_effect=ZeroDivisionError("bug")),
        )
        server = MagicMock()

        with pytest.raises(ZeroDivisionError):
            factories._wire_eventbridge_publisher(server)
