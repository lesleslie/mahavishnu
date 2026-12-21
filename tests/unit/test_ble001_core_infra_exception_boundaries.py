"""Focused exception-boundary tests for the BLE001 core-infra cluster.

Each narrowed catch should absorb the concrete error families its callees
can raise and let an unexpected programming error propagate.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import asyncpg
import httpx
import httpx2
from pydantic import ValidationError as PydanticValidationError
import pytest
from redis.exceptions import RedisError

from mahavishnu.core import substrate
from mahavishnu.core.config_validator import ConfigValidationReport
from mahavishnu.core.database import Database, DatabaseConfig, DatabaseStatus
from mahavishnu.core.db_migrations import Migration, MigrationManager
from mahavishnu.core.dependency_manager import (
    DependencyEvent,
    DependencyEventData,
    DependencyEventEmitter,
)
from mahavishnu.core.deployment_manager import (
    DeploymentConfig,
    DeploymentManager,
    DeploymentVersion,
)
from mahavishnu.core.errors import DatabaseError
from mahavishnu.core.events.bodai_subscriber import (
    _close_redis_client,
    _ensure_consumer_group,
)
from mahavishnu.core.events.contract import create_event_envelope
from mahavishnu.core.events.transport import (
    CompositeEventEnvelopeHandler,
    RetryingEventEnvelopeHandler,
)
from mahavishnu.core.health import HealthChecker
from mahavishnu.core.oneiric_client import (
    MCPAdapterRegistryClient,
    MCPAdapterRegistryConfig,
)
from mahavishnu.core.search.hybrid_search import HybridSearchEngine
from mahavishnu.core.status import DeploymentStatus, MigrationStatus
from mahavishnu.core.unified_config import UnifiedConfig

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.unit


def _pool_mock() -> MagicMock:
    pool = MagicMock()
    pool.get_size.return_value = 2
    pool.get_min_size.return_value = 2
    pool.get_max_size.return_value = 10
    pool.get_idle_size.return_value = 1
    return pool


class TestDatabaseBoundaries:
    async def test_disconnect_swallows_driver_error(self) -> None:
        db = Database(DatabaseConfig())
        pool = _pool_mock()
        pool.close = AsyncMock(side_effect=asyncpg.InterfaceError("pool is closed"))
        db._pool = pool

        await db.disconnect()

        assert db.status == DatabaseStatus.DISCONNECTED
        assert db._pool is None

    async def test_disconnect_propagates_unexpected_error(self) -> None:
        db = Database(DatabaseConfig())
        pool = _pool_mock()
        pool.close = AsyncMock(side_effect=ZeroDivisionError("bug"))
        db._pool = pool

        with pytest.raises(ZeroDivisionError):
            await db.disconnect()

    async def test_health_check_records_probe_error(self) -> None:
        db = Database(DatabaseConfig())
        pool = _pool_mock()
        pool.fetchval = AsyncMock(side_effect=TimeoutError("probe timed out"))
        db._pool = pool

        health = await db.health_check()

        assert health["query_test"] is False
        assert "probe timed out" in health["error"]

    async def test_health_check_propagates_unexpected_error(self) -> None:
        db = Database(DatabaseConfig())
        pool = _pool_mock()
        pool.fetchval = AsyncMock(side_effect=ZeroDivisionError("bug"))
        db._pool = pool

        with pytest.raises(ZeroDivisionError):
            await db.health_check()

    async def test_disconnect_swallows_loop_runtime_error(self) -> None:
        db = Database(DatabaseConfig())
        pool = _pool_mock()
        pool.close = AsyncMock(side_effect=RuntimeError("Event loop is closed"))
        db._pool = pool

        await db.disconnect()

        assert db.status == DatabaseStatus.DISCONNECTED
        assert db._pool is None

    async def test_health_check_records_loop_runtime_error(self) -> None:
        db = Database(DatabaseConfig())
        pool = _pool_mock()
        pool.fetchval = AsyncMock(side_effect=RuntimeError("Event loop is closed"))
        db._pool = pool

        health = await db.health_check()

        assert health["query_test"] is False
        assert "Event loop is closed" in health["error"]


class TestMigrationBoundaries:
    async def test_run_migration_wraps_database_error(self) -> None:
        manager = MigrationManager()
        manager.register(
            Migration(
                id="001",
                name="first",
                version="1.0.0",
                up_sql="SELECT 1;",
                down_sql="SELECT 1;",
            )
        )
        with patch.object(
            manager, "_execute_sql", new_callable=AsyncMock
        ) as mock_execute:
            mock_execute.side_effect = DatabaseError("boom")

            result = await manager.run_migration("001")

        assert result.status == MigrationStatus.FAILED
        assert "boom" in result.error

    async def test_rollback_migration_wraps_database_error(self) -> None:
        manager = MigrationManager()
        migration = Migration(
            id="001",
            name="first",
            version="1.0.0",
            up_sql="SELECT 1;",
            down_sql="SELECT 1;",
            status=MigrationStatus.COMPLETED,
        )
        manager.register(migration)
        with patch.object(
            manager, "_execute_sql", new_callable=AsyncMock
        ) as mock_execute:
            mock_execute.side_effect = asyncpg.PostgresError("rollback boom")

            result = await manager.rollback_migration("001")

        assert result.status == MigrationStatus.FAILED
        assert "rollback boom" in result.error

    async def test_run_migration_propagates_unexpected_error(self) -> None:
        manager = MigrationManager()
        manager.register(
            Migration(
                id="001",
                name="first",
                version="1.0.0",
                up_sql="SELECT 1;",
                down_sql="SELECT 1;",
            )
        )
        with patch.object(
            manager, "_execute_sql", new_callable=AsyncMock
        ) as mock_execute:
            mock_execute.side_effect = ZeroDivisionError("bug")

            with pytest.raises(ZeroDivisionError):
                await manager.run_migration("001")


class TestDeploymentBoundaries:
    async def test_deploy_wraps_step_os_error(self) -> None:
        manager = DeploymentManager(DeploymentConfig(name="api", image="app:v1"))
        manager._deploy_to_inactive = AsyncMock(side_effect=OSError("slot failed"))

        result = await manager.deploy("1.0.0", "app:v1.0.0")

        assert result.status == DeploymentStatus.FAILED
        assert "slot failed" in result.error

    async def test_rollback_wraps_step_os_error(self) -> None:
        manager = DeploymentManager(DeploymentConfig(name="api", image="app:v1"))
        manager.versions.append(
            DeploymentVersion(
                version="0.9.0",
                image="app:v0.9.0",
                deployed_at=datetime.now(UTC),
                status=DeploymentStatus.INACTIVE,
            )
        )
        manager._switch_traffic = AsyncMock(side_effect=OSError("switch failed"))

        result = await manager.rollback()

        assert result.status == DeploymentStatus.FAILED
        assert "switch failed" in result.error

    async def test_deploy_propagates_unexpected_error(self) -> None:
        manager = DeploymentManager(DeploymentConfig(name="api", image="app:v1"))
        manager._deploy_to_inactive = AsyncMock(side_effect=ZeroDivisionError("bug"))

        with pytest.raises(ZeroDivisionError):
            await manager.deploy("1.0.0", "app:v1.0.0")

    @pytest.mark.parametrize(
        "error_factory",
        [
            lambda: httpx2.ConnectError("endpoint down"),
            lambda: httpx.ConnectError("endpoint down"),
            lambda: ImportError("driver missing"),
        ],
    )
    async def test_deploy_wraps_http_and_import_errors(
        self, error_factory: Callable[[], Exception]
    ) -> None:
        manager = DeploymentManager(DeploymentConfig(name="api", image="app:v1"))
        manager._deploy_to_inactive = AsyncMock(side_effect=error_factory())

        result = await manager.deploy("1.0.0", "app:v1.0.0")

        assert result.status == DeploymentStatus.FAILED


class TestSubstrateBoundaries:
    def test_put_returns_false_on_store_io_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _fail(key: str, value: str, ttl: int | None = None) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(substrate.kv_store, "put", _fail)

        assert substrate.put("k1", {"a": 1}) is False

    def test_put_propagates_unexpected_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _fail(key: str, value: str, ttl: int | None = None) -> None:
            raise ZeroDivisionError("bug")

        monkeypatch.setattr(substrate.kv_store, "put", _fail)

        with pytest.raises(ZeroDivisionError):
            substrate.put("k1", {"a": 1})


class TestUnifiedConfigBoundaries:
    def test_pydantic_validation_error_is_reported(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        error = PydanticValidationError.from_exception_data(
            "MahavishnuSettings",
            [{"type": "missing", "loc": ("goal_teams",), "input": {}}],
        )

        def _raise() -> None:
            raise error

        monkeypatch.setattr("mahavishnu.core.config.MahavishnuSettings", _raise)
        report = ConfigValidationReport(valid=True)

        UnifiedConfig._validate_pydantic_settings(report)

        errors = report.get_errors()
        assert not report.valid
        assert any("Field required" in e.message for e in errors)
        assert any(e.path == "settings/mahavishnu.yaml#goal_teams" for e in errors)

    def test_generic_load_error_is_reported(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise() -> None:
            raise OSError("cannot read settings file")

        monkeypatch.setattr("mahavishnu.core.config.MahavishnuSettings", _raise)
        report = ConfigValidationReport(valid=True)

        UnifiedConfig._validate_pydantic_settings(report)

        assert not report.valid
        assert any(
            "Settings load failed: cannot read settings file" in e.message
            for e in report.get_errors()
        )


class TestBodaiSubscriberBoundaries:
    async def test_close_falls_back_when_aclose_fails(self) -> None:
        client = MagicMock()
        client.aclose = AsyncMock(side_effect=RedisError("aclose failed"))
        client.close = AsyncMock(return_value=None)

        await _close_redis_client(client)

        client.close.assert_awaited_once()

    async def test_close_swallows_close_error(self) -> None:
        client = MagicMock()
        client.aclose = AsyncMock(side_effect=RedisError("aclose failed"))
        client.close = AsyncMock(side_effect=RedisError("close failed"))

        await _close_redis_client(client)

        client.close.assert_awaited_once()

    async def test_close_propagates_unexpected_error(self) -> None:
        client = MagicMock()
        client.aclose = AsyncMock(side_effect=ZeroDivisionError("bug"))
        client.close = AsyncMock(return_value=None)

        with pytest.raises(ZeroDivisionError):
            await _close_redis_client(client)

        client.close.assert_not_awaited()

    async def test_close_falls_back_for_legacy_client_without_aclose(self) -> None:
        class _LegacyClient:
            def __init__(self) -> None:
                self.closed = False

            async def close(self) -> None:
                self.closed = True

        client = _LegacyClient()

        await _close_redis_client(client)

        assert client.closed is True

    async def test_close_falls_back_when_aclose_is_not_awaitable(self) -> None:
        class _SyncAcloseClient:
            def __init__(self) -> None:
                self.closed = False

            def aclose(self) -> None:
                return None

            async def close(self) -> None:
                self.closed = True

        client = _SyncAcloseClient()

        await _close_redis_client(client)

        assert client.closed is True

    async def test_xgroup_create_swallows_redis_error(self) -> None:
        client = MagicMock()
        client.xgroup_create = AsyncMock(side_effect=RedisError("NOAUTH"))

        await _ensure_consumer_group(
            client, stream_name="events", consumer_group="group"
        )

    async def test_xgroup_create_propagates_unexpected_error(self) -> None:
        client = MagicMock()
        client.xgroup_create = AsyncMock(side_effect=ZeroDivisionError("bug"))

        with pytest.raises(ZeroDivisionError):
            await _ensure_consumer_group(
                client, stream_name="events", consumer_group="group"
            )


class TestEventTransportBoundaries:
    async def test_composite_handler_swallows_telemetry_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _BrokenApp:
            def record_event_activity(self, envelope: object) -> None:
                raise OSError("telemetry store down")

        monkeypatch.setattr(
            "mahavishnu.core.context.get_app_from_context", lambda: _BrokenApp()
        )
        composite = CompositeEventEnvelopeHandler(())
        envelope = create_event_envelope("workflow.started", "test_service")

        assert await composite.handle(envelope) == []

    async def test_composite_handler_propagates_unexpected_telemetry_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _BuggyApp:
            def record_event_activity(self, envelope: object) -> None:
                raise ZeroDivisionError("bug")

        monkeypatch.setattr(
            "mahavishnu.core.context.get_app_from_context", lambda: _BuggyApp()
        )
        composite = CompositeEventEnvelopeHandler(())
        envelope = create_event_envelope("workflow.started", "test_service")

        with pytest.raises(ZeroDivisionError):
            await composite.handle(envelope)

    async def test_retrying_handler_propagates_unexpected_error(self) -> None:
        class _BugHandler:
            async def handle(self, envelope: object) -> None:
                raise ZeroDivisionError("bug")

        handler = RetryingEventEnvelopeHandler(
            handler=_BugHandler(),
            handler_name="bug",
            max_attempts=2,
            retry_delay_seconds=0.0,
        )
        envelope = create_event_envelope("workflow.started", "test_service")

        with pytest.raises(ZeroDivisionError):
            await handler.handle(envelope)

    @pytest.mark.parametrize(
        "error_factory",
        [
            lambda: httpx2.ConnectError("notification endpoint down"),
            lambda: httpx.ConnectError("notification endpoint down"),
            lambda: ImportError("notification SDK missing"),
        ],
    )
    async def test_retrying_handler_retries_http_and_import_errors(
        self, error_factory: Callable[[], Exception]
    ) -> None:
        calls: list[int] = []

        class _FailingHandler:
            async def handle(self, envelope: object) -> None:
                calls.append(1)
                raise error_factory()

        handler = RetryingEventEnvelopeHandler(
            handler=_FailingHandler(),
            handler_name="failing",
            max_attempts=2,
            retry_delay_seconds=0.0,
        )
        envelope = create_event_envelope("workflow.started", "test_service")

        with pytest.raises((httpx2.HTTPError, httpx.HTTPError, ImportError)):
            await handler.handle(envelope)

        assert len(calls) == 2


class TestDependencyHandlerBoundaries:
    @pytest.mark.parametrize(
        "error_factory",
        [
            lambda: httpx2.ConnectError("handler endpoint down"),
            lambda: httpx.ConnectError("handler endpoint down"),
            lambda: ImportError("handler dependency missing"),
        ],
    )
    def test_emit_isolates_http_and_import_errors(
        self, error_factory: Callable[[], Exception]
    ) -> None:
        emitter = DependencyEventEmitter()
        good = MagicMock()

        def _bad(data: DependencyEventData) -> None:
            raise error_factory()

        emitter.on(DependencyEvent.TASK_BLOCKED, _bad)
        emitter.on(DependencyEvent.TASK_BLOCKED, good)
        data = DependencyEventData(
            event_type=DependencyEvent.TASK_BLOCKED, task_id="task-1"
        )

        emitter.emit(data)

        good.assert_called_once()


class TestHybridEmbeddingBoundaries:
    @pytest.mark.parametrize(
        "error_factory",
        [
            lambda: httpx2.ConnectError("backend down"),
            lambda: httpx.ConnectError("backend down"),
            lambda: KeyError("vectors"),
        ],
    )
    async def test_embedding_http_or_malformed_error_falls_back(
        self, error_factory: Callable[[], Exception]
    ) -> None:
        class _FailingEmbeddingService:
            async def embed(self, texts: list[str]) -> object:
                raise error_factory()

        engine = HybridSearchEngine(embedding_service=_FailingEmbeddingService())

        result = await engine._get_query_embedding("query")

        assert result is None


class TestOneiricClientBoundaries:
    async def test_get_adapter_returns_none_on_malformed_payload(self) -> None:
        client = MCPAdapterRegistryClient(MCPAdapterRegistryConfig(enabled=True))
        client._call_tool = AsyncMock(
            return_value={"success": True, "adapter": "not-a-dict"}
        )

        result = await client.get_adapter("adapter:workflow:prefect")

        assert result is None

    async def test_get_adapter_returns_none_on_overflowing_timestamp(self) -> None:
        client = MCPAdapterRegistryClient(MCPAdapterRegistryConfig(enabled=True))
        client._call_tool = AsyncMock(
            return_value={
                "success": True,
                "adapter": {
                    "adapter_id": "adapter:workflow:prefect",
                    "domain": "adapter",
                    "key": "workflow",
                    "provider": "prefect",
                    "metadata": {"category": "workflow"},
                    "created_at": 1e20,
                },
            }
        )

        result = await client.get_adapter("adapter:workflow:prefect")

        assert result is None

    async def test_health_check_returns_unhealthy_on_overflowing_timestamp(
        self,
    ) -> None:
        client = MCPAdapterRegistryClient(MCPAdapterRegistryConfig(enabled=True))
        adapter = {
            "adapter_id": "adapter:workflow:prefect",
            "domain": "adapter",
            "key": "workflow",
            "provider": "prefect",
            "metadata": {"category": "workflow"},
            "created_at": 1e20,
        }

        async def _call(name: str, arguments: dict[str, object]) -> dict[str, object]:
            if name == "oneiric_get_contract_info":
                return {"ok": True}
            return {"success": True, "adapters": [adapter]}

        client._call_tool = AsyncMock(side_effect=_call)

        health = await client.health_check()

        assert health["status"] == "unhealthy"
        assert health["connected"] is False


class TestHealthExtractServiceNameBoundary:
    def test_invalid_port_falls_back_to_raw_url(self) -> None:
        checker = HealthChecker()

        assert (
            checker._extract_service_name("http://localhost:notaport")
            == "http://localhost:notaport"
        )
