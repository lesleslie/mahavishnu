"""Exception boundaries of the startup helpers in ``mahavishnu/core/bootstrap.py``.

Each helper degrades (logs and carries on) on the failure types its callees can
actually raise, and lets any other exception propagate so a defect is not hidden.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from mahavishnu.core import bootstrap
from mahavishnu.core.errors import ConfigurationError


def _raiser(exc: BaseException):
    def _raise(*args: Any, **kwargs: Any) -> Any:
        raise exc

    return _raise


class TestConfigureLogging:
    def test_bad_level_degrades(self, monkeypatch, caplog):
        import structlog

        monkeypatch.setattr(structlog, "configure", _raiser(ValueError("bad level")))
        with caplog.at_level(logging.WARNING):
            bootstrap.configure_logging(None)
        assert "Failed to configure logging" in caplog.text

    def test_unexpected_error_propagates(self, monkeypatch):
        import structlog

        monkeypatch.setattr(structlog, "configure", _raiser(RuntimeError("defect")))
        with pytest.raises(RuntimeError, match="defect"):
            bootstrap.configure_logging(None)


class TestRegisterComponentEndpointSyncFallback:
    @staticmethod
    def _client(exc: BaseException):
        class _Client:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def put(self, *args: Any, **kwargs: Any) -> None:
                raise exc

        return _Client

    @staticmethod
    def _state() -> SimpleNamespace:
        return SimpleNamespace(_client=SimpleNamespace(_base_url="http://127.0.0.1:1"))

    def test_transport_failure_is_non_fatal(self, monkeypatch, caplog):
        monkeypatch.setattr(
            "mahavishnu.core.mcp_adapter.MCPClient",
            self._client(ConnectionRefusedError("down")),
        )
        with caplog.at_level(logging.WARNING):
            bootstrap._register_component_endpoint(
                self._state(), "mahavishnu", "http://mcp"
            )
        assert "failed to register mahavishnu endpoint" in caplog.text

    def test_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.core.mcp_adapter.MCPClient", self._client(KeyError("defect"))
        )
        with pytest.raises(KeyError):
            bootstrap._register_component_endpoint(
                self._state(), "mahavishnu", "http://mcp"
            )


class TestInitCoordinationMemory:
    def test_invalid_url_returns_none(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.core.coordination.memory.CoordinationMemory",
            _raiser(ValueError("bad url")),
        )
        app = SimpleNamespace(
            config=SimpleNamespace(
                pools=SimpleNamespace(session_buddy_url="http://sb", akosha_url=None)
            )
        )
        assert bootstrap._init_coordination_memory(app) is None

    def test_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.core.coordination.memory.CoordinationMemory",
            _raiser(RuntimeError("defect")),
        )
        app = SimpleNamespace(
            config=SimpleNamespace(
                pools=SimpleNamespace(session_buddy_url="http://sb", akosha_url=None)
            )
        )
        with pytest.raises(RuntimeError):
            bootstrap._init_coordination_memory(app)


class TestInitRepositoryMessenger:
    def test_missing_module_returns_none(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.messaging.repository_messenger.RepositoryMessenger",
            _raiser(ImportError("gone")),
        )
        assert bootstrap._init_repository_messenger(SimpleNamespace()) is None

    def test_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.messaging.repository_messenger.RepositoryMessenger",
            _raiser(RuntimeError("defect")),
        )
        with pytest.raises(RuntimeError):
            bootstrap._init_repository_messenger(SimpleNamespace())


class TestInitRoutingMetrics:
    @staticmethod
    def _app() -> SimpleNamespace:
        return SimpleNamespace(
            config=SimpleNamespace(
                monitoring=SimpleNamespace(routing_metrics_enabled=True)
            )
        )

    def test_registry_conflict_degrades(self, monkeypatch, caplog):
        monkeypatch.setattr(
            "mahavishnu.core.routing_metrics.get_routing_metrics",
            _raiser(ValueError("Duplicated timeseries")),
        )
        with caplog.at_level(logging.ERROR):
            assert bootstrap._init_routing_metrics(self._app()) is None
        assert "Failed to initialize routing metrics" in caplog.text

    def test_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.core.routing_metrics.get_routing_metrics",
            _raiser(KeyError("defect")),
        )
        with pytest.raises(KeyError):
            bootstrap._init_routing_metrics(self._app())


class TestInitWorktreeCoordinator:
    @staticmethod
    def _app() -> SimpleNamespace:
        return SimpleNamespace(config=SimpleNamespace(repos_path="repos"))

    def test_configuration_error_degrades(self, monkeypatch, caplog):
        monkeypatch.setattr(
            bootstrap, "_validate_path", _raiser(ConfigurationError("traversal"))
        )
        app = self._app()
        with caplog.at_level(logging.WARNING):
            bootstrap._init_worktree_coordinator(app)
        assert app.worktree_coordinator is None
        assert "Failed to initialize WorktreeCoordinator" in caplog.text

    def test_missing_ecosystem_file_degrades(self, monkeypatch, tmp_path):
        monkeypatch.setattr(bootstrap, "_validate_path", lambda path: tmp_path)
        monkeypatch.setattr(
            "mahavishnu.core.coordination.manager.CoordinationManager",
            _raiser(FileNotFoundError("ecosystem.yaml")),
        )
        app = self._app()
        bootstrap._init_worktree_coordinator(app)
        assert app.worktree_coordinator is None

    def test_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(bootstrap, "_validate_path", _raiser(KeyError("defect")))
        with pytest.raises(KeyError):
            bootstrap._init_worktree_coordinator(self._app())


class TestInitTerminalManager:
    def test_missing_mcp_bootstrap_returns_none(self, monkeypatch, caplog):
        monkeypatch.setattr(
            "mahavishnu.mcp.bootstrap.init_terminal_manager",
            _raiser(ImportError("gone")),
        )
        with caplog.at_level(logging.WARNING):
            assert bootstrap.init_terminal_manager(SimpleNamespace()) is None
        assert "Failed to initialize terminal manager" in caplog.text

    def test_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.mcp.bootstrap.init_terminal_manager",
            _raiser(RuntimeError("defect")),
        )
        with pytest.raises(RuntimeError):
            bootstrap.init_terminal_manager(SimpleNamespace())


class TestInitMemoryAndLearning:
    @staticmethod
    def _app() -> SimpleNamespace:
        return SimpleNamespace(
            config=SimpleNamespace(
                pools=SimpleNamespace(
                    session_buddy_url="http://sb",
                    akosha_url="http://ak",
                    memory_sync_interval=1,
                ),
                learning=SimpleNamespace(),
            )
        )

    def test_unexpected_aggregator_error_propagates(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.pools.memory_aggregator.MemoryAggregator",
            _raiser(RuntimeError("defect")),
        )
        with pytest.raises(RuntimeError):
            bootstrap.init_memory_aggregator(self._app())

    def test_unexpected_pipeline_error_propagates(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.core.learning_pipeline.LearningPipelineService",
            _raiser(RuntimeError("defect")),
        )
        with pytest.raises(RuntimeError):
            bootstrap.init_learning_pipeline(self._app())


class TestRegisterPrincipals:
    class _Manager:
        users: dict[str, Any] = {}  # noqa: RUF012
        roles: dict[str, Any] = {"reader": object()}  # noqa: RUF012

        def __init__(self, exc: BaseException) -> None:
            self._exc = exc

        def create_user_sync(self, *args: Any, **kwargs: Any) -> Any:
            raise self._exc

    def test_internal_service_user_invalid_principal_degrades(self, caplog):
        with caplog.at_level(logging.WARNING):
            bootstrap._register_internal_service_user(self._Manager(ValueError("bad")))
        assert "internal service principal" in caplog.text

    def test_internal_service_user_unexpected_error_propagates(self):
        with pytest.raises(RuntimeError):
            bootstrap._register_internal_service_user(
                self._Manager(RuntimeError("defect"))
            )

    @pytest.mark.parametrize("exc", [ConfigurationError("bad file"), OSError("denied")])
    def test_unreadable_principals_file_degrades(self, monkeypatch, caplog, exc):
        monkeypatch.setattr("mahavishnu.core.principals.read_principals", _raiser(exc))
        with caplog.at_level(logging.WARNING):
            bootstrap._register_declared_principals(self._Manager(ValueError("x")))
        assert "declared principals" in caplog.text

    def test_non_utf8_principals_file_degrades(self, monkeypatch, tmp_path, caplog):
        """``read_text`` leaks ``UnicodeDecodeError`` (a ``ValueError``) past
        ``read_principals``; startup must still warn and carry on."""
        tmp_path.chmod(0o700)
        principals_file = tmp_path / "principals.yaml"
        principals_file.write_bytes(b"\xff\xfe\x00 not utf-8")
        principals_file.chmod(0o600)
        monkeypatch.setattr(
            "mahavishnu.core.principals.default_principals_path",
            lambda: principals_file,
        )
        with caplog.at_level(logging.WARNING):
            bootstrap._register_declared_principals(self._Manager(ValueError("x")))
        assert "Could not read the declared principals" in caplog.text

    def test_principals_reader_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.core.principals.read_principals",
            _raiser(KeyError("defect")),
        )
        with pytest.raises(KeyError):
            bootstrap._register_declared_principals(self._Manager(ValueError("x")))

    def _declared(self, monkeypatch) -> None:
        spec = SimpleNamespace(user_id="ops", roles=["reader"], allowed_repos=None)
        monkeypatch.setattr(
            "mahavishnu.core.principals.read_principals", lambda: [spec]
        )

    def test_declared_principal_invalid_degrades(self, monkeypatch, caplog):
        self._declared(monkeypatch)
        with caplog.at_level(logging.WARNING):
            bootstrap._register_declared_principals(self._Manager(ValueError("bad")))
        assert "declared principal ops" in caplog.text

    def test_declared_principal_unexpected_error_propagates(self, monkeypatch):
        self._declared(monkeypatch)
        with pytest.raises(RuntimeError):
            bootstrap._register_declared_principals(
                self._Manager(RuntimeError("defect"))
            )


class TestRecoveryBoundaries:
    @staticmethod
    def _app(exc: BaseException) -> SimpleNamespace:
        return SimpleNamespace(
            _mcp_state=SimpleNamespace(
                recover_workflows=AsyncMock(side_effect=exc),
                list_prefix=AsyncMock(side_effect=exc),
            ),
            active_workflows=set(),
            approval_manager=SimpleNamespace(restore_from_mcp_entries=len),
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("exc", [OSError("down"), ValueError("bad payload")])
    async def test_transport_failure_is_silent(self, exc):
        app = self._app(exc)
        await bootstrap.recover_workflow_state_from_mcp(app)
        await bootstrap.recover_approvals_from_mcp(app)
        assert app.active_workflows == set()

    @pytest.mark.asyncio
    async def test_unexpected_error_propagates(self):
        app = self._app(KeyError("defect"))
        with pytest.raises(KeyError):
            await bootstrap.recover_workflow_state_from_mcp(app)
        with pytest.raises(KeyError):
            await bootstrap.recover_approvals_from_mcp(app)


class TestInitSessionBuddyPoller:
    @staticmethod
    def _app() -> SimpleNamespace:
        return SimpleNamespace(
            config=SimpleNamespace(
                session_buddy_polling=SimpleNamespace(
                    endpoint="http://sb", interval_seconds=30
                )
            ),
            observability=None,
        )

    def test_malformed_config_degrades(self, monkeypatch, caplog):
        monkeypatch.setattr(
            "mahavishnu.integrations.session_buddy_poller.SessionBuddyPoller",
            _raiser(AttributeError("no endpoint")),
        )
        with caplog.at_level(logging.WARNING):
            assert bootstrap._init_session_buddy_poller(self._app()) is None
        assert "Session-Buddy poller" in caplog.text

    def test_unexpected_error_propagates(self, monkeypatch):
        monkeypatch.setattr(
            "mahavishnu.integrations.session_buddy_poller.SessionBuddyPoller",
            _raiser(RuntimeError("defect")),
        )
        with pytest.raises(RuntimeError):
            bootstrap._init_session_buddy_poller(self._app())
