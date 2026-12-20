"""Exception boundaries of the startup helpers in ``mahavishnu/mcp/bootstrap.py``.

Each helper degrades (logs and carries on) on the failure types its callees can
actually raise, and lets any other exception propagate so a defect is not hidden.
"""

from __future__ import annotations

import importlib.util
import pathlib
import shutil
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from mahavishnu.core.errors import ConfigurationError
from mahavishnu.mcp import bootstrap
from mahavishnu.terminal.adapters.mock import MockTerminalAdapter
from mahavishnu.terminal.config import TerminalSettings

pytestmark = pytest.mark.unit


def _raiser(exc: BaseException) -> Any:
    def _raise(*args: Any, **kwargs: Any) -> Any:
        raise exc

    return _raise


class _StubServer:
    """Minimal ``FastMCPServer`` surface the bootstrap helpers read."""

    def __init__(self, config: Any) -> None:
        self.server = MagicMock()
        self.app = SimpleNamespace(config=config)
        self.mcp_client = None


class TestBuildCrowAdapter:
    def test_invalid_endpoint_degrades_to_mock(self, monkeypatch) -> None:
        from mahavishnu.mcp import crow_server

        monkeypatch.setattr(
            crow_server,
            "create_crow_mcp_client",
            _raiser(ValueError("invalid crow port")),
        )
        config = SimpleNamespace(
            crow_enabled=True, crow_http_host=None, crow_http_port=None
        )

        adapter = bootstrap._build_crow_adapter(config, mcp_client=None)

        assert isinstance(adapter, MockTerminalAdapter)

    def test_unexpected_error_propagates(self, monkeypatch) -> None:
        from mahavishnu.mcp import crow_server

        monkeypatch.setattr(
            crow_server,
            "create_crow_mcp_client",
            _raiser(KeyError("defect")),
        )
        config = SimpleNamespace(
            crow_enabled=True, crow_http_host=None, crow_http_port=None
        )

        with pytest.raises(KeyError, match="defect"):
            bootstrap._build_crow_adapter(config, mcp_client=None)


class TestInitTerminalManager:
    @staticmethod
    def _server() -> SimpleNamespace:
        return SimpleNamespace(
            config=SimpleNamespace(terminal=TerminalSettings(enabled=True)),
            mcp_client=None,
        )

    @pytest.mark.parametrize(
        "exc",
        [
            ConfigurationError("crow misconfigured"),
            ImportError("adapter module missing"),
            OSError("cannot create socket dir"),
            ValueError("invalid terminal settings"),
        ],
    )
    def test_expected_errors_return_none(self, monkeypatch, exc: Exception) -> None:
        monkeypatch.setattr(bootstrap, "_resolve_terminal_adapter", _raiser(exc))

        assert bootstrap.init_terminal_manager(self._server()) is None

    def test_unexpected_error_propagates(self, monkeypatch) -> None:
        monkeypatch.setattr(
            bootstrap, "_resolve_terminal_adapter", _raiser(KeyError("defect"))
        )

        with pytest.raises(KeyError, match="defect"):
            bootstrap.init_terminal_manager(self._server())


class TestTryBuildDurableWorkerManager:
    @staticmethod
    def _enable_tmux(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
        monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/tmux")
        monkeypatch.setattr(pathlib.Path, "home", staticmethod(lambda: tmp_path))

    def test_os_error_returns_none(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        from mahavishnu.workers.contract import store as store_module

        self._enable_tmux(monkeypatch, tmp_path)
        monkeypatch.setattr(
            store_module,
            "WorkerRecordStore",
            _raiser(OSError("cannot create store dir")),
        )

        assert bootstrap._try_build_durable_worker_manager() is None

    def test_unexpected_error_propagates(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
    ) -> None:
        from mahavishnu.workers.contract import store as store_module

        self._enable_tmux(monkeypatch, tmp_path)
        monkeypatch.setattr(
            store_module,
            "WorkerRecordStore",
            _raiser(KeyError("defect")),
        )

        with pytest.raises(KeyError, match="defect"):
            bootstrap._try_build_durable_worker_manager()


@pytest.mark.parametrize(
    "register_fn_name", ["_register_otel_block", "_register_otel_tools"]
)
class TestOtelRegistrationBoundaries:
    @pytest.mark.parametrize(
        "exc",
        [
            ImportError("akosha missing"),
            NameError("broken forward reference"),
            RuntimeError("PydanticUserError"),
            ValueError("module has __spec__ = None"),
        ],
    )
    def test_find_spec_expected_errors_skip_registration(
        self,
        monkeypatch: pytest.MonkeyPatch,
        register_fn_name: str,
        exc: Exception,
    ) -> None:
        from mahavishnu.mcp.tools import otel_tools

        register = MagicMock()
        monkeypatch.setattr(otel_tools, "register_otel_tools", register)
        monkeypatch.setattr(importlib.util, "find_spec", _raiser(exc))

        getattr(bootstrap, register_fn_name)(_StubServer(SimpleNamespace()))

        register.assert_not_called()

    def test_find_spec_unexpected_error_propagates(
        self, monkeypatch: pytest.MonkeyPatch, register_fn_name: str
    ) -> None:
        monkeypatch.setattr(importlib.util, "find_spec", _raiser(KeyError("defect")))

        with pytest.raises(KeyError, match="defect"):
            getattr(bootstrap, register_fn_name)(_StubServer(SimpleNamespace()))

    @pytest.mark.parametrize(
        "exc",
        [
            ImportError("otel_tools missing"),
            RuntimeError("PydanticUserError"),
            TypeError("invalid tool signature"),
            ValueError("invalid tool schema"),
        ],
    )
    def test_register_expected_errors_are_swallowed(
        self,
        monkeypatch: pytest.MonkeyPatch,
        register_fn_name: str,
        exc: Exception,
    ) -> None:
        from mahavishnu.mcp.tools import otel_tools

        monkeypatch.setattr(importlib.util, "find_spec", lambda _name: object())
        monkeypatch.setattr(otel_tools, "register_otel_tools", _raiser(exc))

        getattr(bootstrap, register_fn_name)(_StubServer(SimpleNamespace()))

    def test_register_unexpected_error_propagates(
        self, monkeypatch: pytest.MonkeyPatch, register_fn_name: str
    ) -> None:
        from mahavishnu.mcp.tools import otel_tools

        monkeypatch.setattr(importlib.util, "find_spec", lambda _name: object())
        monkeypatch.setattr(
            otel_tools, "register_otel_tools", _raiser(KeyError("defect"))
        )

        with pytest.raises(KeyError, match="defect"):
            getattr(bootstrap, register_fn_name)(_StubServer(SimpleNamespace()))


class TestCapabilityRegistrationBoundaries:
    @staticmethod
    def _config() -> SimpleNamespace:
        return SimpleNamespace(
            health=SimpleNamespace(dependencies={}),
            tools=SimpleNamespace(mcp_server_url=None),
        )

    @staticmethod
    def _patch_core_registrations(
        monkeypatch: pytest.MonkeyPatch,
    ) -> tuple[MagicMock, MagicMock]:
        from mahavishnu.mcp.tools import capability_tools, get_capability_result_tool

        core_register = MagicMock()
        reader_register = MagicMock()
        monkeypatch.setattr(
            capability_tools, "register_capability_tools", core_register
        )
        monkeypatch.setattr(
            get_capability_result_tool,
            "register_get_capability_result",
            reader_register,
        )
        return core_register, reader_register

    def test_invalid_mcp_url_skips_reader_but_keeps_core_tools(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core import mcp_adapter

        core_register, reader_register = self._patch_core_registrations(monkeypatch)
        monkeypatch.setattr(
            mcp_adapter, "MCPClient", _raiser(ValueError("invalid mcp url"))
        )

        server = _StubServer(self._config())
        bootstrap._register_capability_block(server)  # ty: ignore[invalid-argument-type]

        core_register.assert_called_once()
        reader_register.assert_not_called()

    def test_mcp_init_unexpected_error_propagates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core import mcp_adapter

        self._patch_core_registrations(monkeypatch)
        monkeypatch.setattr(mcp_adapter, "MCPClient", _raiser(KeyError("defect")))

        server = _StubServer(self._config())
        with pytest.raises(KeyError, match="defect"):
            bootstrap._register_capability_block(
                server  # ty: ignore[invalid-argument-type]
            )

    @pytest.mark.parametrize(
        "exc",
        [
            RuntimeError("PydanticUserError"),
            TypeError("invalid tool signature"),
            ValueError("invalid tool schema"),
        ],
    )
    def test_reader_registration_expected_errors_are_swallowed(
        self, monkeypatch: pytest.MonkeyPatch, exc: Exception
    ) -> None:
        from mahavishnu.core import bootstrap as core_bootstrap_module

        self._patch_core_registrations(monkeypatch)
        monkeypatch.setattr(core_bootstrap_module, "resolve_mcp_url", lambda _c: "u")
        monkeypatch.setattr(
            "mahavishnu.core.mcp_adapter.MCPClient", lambda **kwargs: object()
        )
        monkeypatch.setattr(
            "mahavishnu.mcp.tools.get_capability_result_tool.register_get_capability_result",
            _raiser(exc),
        )

        server = _StubServer(self._config())
        bootstrap._register_capability_block(server)  # ty: ignore[invalid-argument-type]

    def test_reader_registration_unexpected_error_propagates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core import bootstrap as core_bootstrap_module

        self._patch_core_registrations(monkeypatch)
        monkeypatch.setattr(core_bootstrap_module, "resolve_mcp_url", lambda _c: "u")
        monkeypatch.setattr(
            "mahavishnu.core.mcp_adapter.MCPClient", lambda **kwargs: object()
        )
        monkeypatch.setattr(
            "mahavishnu.mcp.tools.get_capability_result_tool.register_get_capability_result",
            _raiser(KeyError("defect")),
        )

        server = _StubServer(self._config())
        with pytest.raises(KeyError, match="defect"):
            bootstrap._register_capability_block(server)  # ty: ignore[invalid-argument-type]


class TestA2ARouteMountBoundaries:
    @staticmethod
    def _server() -> _StubServer:
        server = _StubServer(
            SimpleNamespace(a2a=SimpleNamespace(enabled=True), auth=None)
        )
        server.app._worker_manager = None
        return server

    def test_missing_a2a_dependency_leaves_http_app_untouched(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        server = self._server()
        original = server.server.http_app
        monkeypatch.setattr(
            bootstrap,
            "_make_a2a_execute_fn",
            _raiser(ImportError("a2a deps unavailable")),
        )

        bootstrap._register_a2a_routes_block(server)  # ty: ignore[invalid-argument-type]

        assert server.server.http_app is original

    def test_unexpected_build_error_propagates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.a2a import server as a2a_server

        server = self._server()
        monkeypatch.setattr(
            a2a_server, "build_a2a_router", _raiser(RuntimeError("defect"))
        )

        with pytest.raises(RuntimeError, match="defect"):
            bootstrap._register_a2a_routes_block(
                server  # ty: ignore[invalid-argument-type]
            )
