"""Tests for mcp/tools/otel_tools.py — covers early returns, ImportError, and exception paths."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.mcp.tools.otel_tools import register_otel_tools

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_mock_server() -> MagicMock:
    captured: dict[str, object] = {}
    server = MagicMock()

    def tool():
        def decorator(fn):
            captured[fn.__name__] = fn
            return fn

        return decorator

    server.tool = tool
    server._captured = captured
    return server


def _make_mock_app(
    storage_type: str = "duckdb", pg_url: str | None = None
) -> MagicMock:
    otel_cfg = SimpleNamespace(
        hot_store_path="/tmp/test.duckdb",
        embedding_model="nomic-embed-text",
        cache_size=100,
        similarity_threshold=0.7,
        turboquant_bits=8,
        storage_type=storage_type,
        pg_url=pg_url,
    )
    app = MagicMock()
    app.config.otel_ingester = otel_cfg
    return app


def _register(server=None, app=None, mcp_client=None) -> dict:
    if server is None:
        server = _make_mock_server()
    if app is None:
        app = _make_mock_app()
    if mcp_client is None:
        mcp_client = MagicMock()
    register_otel_tools(server, app, mcp_client)
    return server._captured


# ---------------------------------------------------------------------------
# ingest_otel_traces: early return when no input
# ---------------------------------------------------------------------------


class TestIngestOtelTracesEarlyReturn:
    @pytest.mark.asyncio
    async def test_no_input_returns_error(self) -> None:
        tools = _register()
        result = await tools["mahavishnu_ingest_otel_traces"]()
        assert result["status"] == "error"
        assert "Either log_files or trace_data" in result["error"]
        assert result["traces_ingested"] == 0


# ---------------------------------------------------------------------------
# ingest_otel_traces: ImportError path
# ---------------------------------------------------------------------------


class TestIngestOtelTracesImportError:
    @pytest.mark.asyncio
    async def test_import_error_returns_error_dict(self) -> None:
        tools = _register()
        with (
            patch.dict("sys.modules", {"mahavishnu.ingesters.otel_ingester": None}),
            patch(
                "builtins.__import__",
                side_effect=ImportError("OtelIngester missing"),
            ),
        ):
            result = await tools["mahavishnu_ingest_otel_traces"](
                trace_data=[{"span": "x"}]
            )
        assert result["status"] == "error"

    @pytest.mark.asyncio
    async def test_unexpected_exception_returns_error(self) -> None:
        tools = _register()
        with patch(
            "mahavishnu.mcp.tools.otel_tools.register_otel_tools",
            side_effect=RuntimeError("boom"),
        ):
            pass  # just ensure the import works
        # Test via direct exception mock on OtelIngester
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock(side_effect=RuntimeError("db unavailable"))
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_ingest_otel_traces"](
                trace_data=[{"span": "x"}]
            )
        assert result["status"] == "error"
        assert "db unavailable" in result["error"]


# ---------------------------------------------------------------------------
# ingest_otel_traces: trace_data success path
# ---------------------------------------------------------------------------


class TestIngestOtelTracesTraceData:
    @pytest.mark.asyncio
    async def test_trace_data_ingested_successfully(self) -> None:
        tools = _register()
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock()
        mock_ingester.ingest_batch = AsyncMock()
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_ingest_otel_traces"](
                trace_data=[{"span": "x", "system_id": "svc"}, {"span": "y"}]
            )
        assert result["traces_ingested"] == 2
        assert result["status"] in ("success", "warning")

    @pytest.mark.asyncio
    async def test_trace_data_default_system_id_set(self) -> None:
        tools = _register()
        ingested: list[list] = []
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock()
        mock_ingester.close = AsyncMock()

        async def capture_batch(batch):
            ingested.extend(batch)

        mock_ingester.ingest_batch = capture_batch
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            await tools["mahavishnu_ingest_otel_traces"](
                trace_data=[{"span": "z"}], system_id="my-svc"
            )
        assert ingested[0]["system_id"] == "my-svc"


# ---------------------------------------------------------------------------
# ingest_otel_traces: log_files path
# ---------------------------------------------------------------------------


class TestIngestOtelTracesLogFiles:
    @pytest.mark.asyncio
    async def test_log_file_not_found_adds_error(self) -> None:
        tools = _register()
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock()
        mock_ingester.ingest_batch = AsyncMock()
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_ingest_otel_traces"](
                log_files=["/no/such/file.json"]
            )
        assert any("File not found" in e for e in result["errors"])

    @pytest.mark.asyncio
    async def test_log_file_list_format(self, tmp_path) -> None:
        log_file = tmp_path / "traces.json"
        log_file.write_text('[{"span": "a"}, {"span": "b"}]')
        tools = _register()
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock()
        mock_ingester.ingest_batch = AsyncMock()
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_ingest_otel_traces"](
                log_files=[str(log_file)]
            )
        assert result["files_processed"] == 1
        assert result["traces_ingested"] == 2

    @pytest.mark.asyncio
    async def test_log_file_dict_format(self, tmp_path) -> None:
        import json

        log_file = tmp_path / "traces.json"
        log_file.write_text(json.dumps({"traces": [{"span": "c"}]}))
        tools = _register()
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock()
        mock_ingester.ingest_batch = AsyncMock()
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_ingest_otel_traces"](
                log_files=[str(log_file)]
            )
        assert result["traces_ingested"] == 1

    @pytest.mark.asyncio
    async def test_log_file_invalid_format_adds_error(self, tmp_path) -> None:
        log_file = tmp_path / "traces.json"
        log_file.write_text('"just a string"')  # valid JSON but wrong type
        tools = _register()
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock()
        mock_ingester.ingest_batch = AsyncMock()
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_ingest_otel_traces"](
                log_files=[str(log_file)]
            )
        assert any("Invalid format" in e for e in result["errors"])


# ---------------------------------------------------------------------------
# search_otel_traces: exception and ImportError paths
# ---------------------------------------------------------------------------


class TestSearchOtelTraces:
    @pytest.mark.asyncio
    async def test_import_error_returns_empty_list(self) -> None:
        tools = _register()
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock(side_effect=ImportError("no ingester"))
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_search_otel_traces"]("my query")
        assert result == [] or isinstance(result, list)

    @pytest.mark.asyncio
    async def test_exception_returns_empty_list(self) -> None:
        tools = _register()
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock(side_effect=RuntimeError("search fail"))
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_search_otel_traces"]("my query")
        assert result == []

    @pytest.mark.asyncio
    async def test_success_returns_results(self) -> None:
        tools = _register()
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock()
        mock_ingester.search_traces = AsyncMock(return_value=[{"trace_id": "abc"}])
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_search_otel_traces"](
                "error traces", limit=5
            )
        assert result == [{"trace_id": "abc"}]


# ---------------------------------------------------------------------------
# get_otel_trace: paths
# ---------------------------------------------------------------------------


class TestGetOtelTrace:
    @pytest.mark.asyncio
    async def test_exception_returns_none(self) -> None:
        tools = _register()
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock(side_effect=RuntimeError("db down"))
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_get_otel_trace"]("trace-xyz")
        assert result is None

    @pytest.mark.asyncio
    async def test_not_found_returns_none(self) -> None:
        tools = _register()
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock()
        mock_ingester.get_trace_by_id = AsyncMock(return_value=None)
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_get_otel_trace"]("nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_found_returns_trace(self) -> None:
        tools = _register()
        trace = {"trace_id": "abc", "spans": []}
        mock_ingester = MagicMock()
        mock_ingester.initialize = AsyncMock()
        mock_ingester.get_trace_by_id = AsyncMock(return_value=trace)
        mock_ingester.close = AsyncMock()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=mock_ingester,
        ):
            result = await tools["mahavishnu_get_otel_trace"]("abc")
        assert result == trace


# ---------------------------------------------------------------------------
# otel_ingester_stats: paths
# ---------------------------------------------------------------------------


class TestOtelIngesterStats:
    @pytest.mark.asyncio
    async def test_import_error_returns_error_dict(self) -> None:
        tools = _register()
        with patch.dict("sys.modules", {"oneiric.adapters.vector.hot_store": None}):
            with patch("builtins.__import__", side_effect=ImportError("no oneiric")):
                result = await tools["mahavishnu_otel_ingester_stats"]()
        assert result["status"] == "error"

    @pytest.mark.asyncio
    async def test_exception_returns_error_dict(self) -> None:
        tools = _register()
        mock_store = MagicMock()
        mock_store.initialize = AsyncMock(side_effect=RuntimeError("store fail"))
        mock_store.close = AsyncMock()
        with patch(
            "oneiric.adapters.vector.hot_store.HotStore", return_value=mock_store
        ):
            result = await tools["mahavishnu_otel_ingester_stats"]()
        assert result["status"] == "error"
        assert "store fail" in result["error"]

    @pytest.mark.asyncio
    async def test_success_returns_stats(self) -> None:
        tools = _register()
        mock_store = MagicMock()
        mock_store.initialize = AsyncMock()
        mock_store.close = AsyncMock()
        with patch(
            "oneiric.adapters.vector.hot_store.HotStore", return_value=mock_store
        ):
            result = await tools["mahavishnu_otel_ingester_stats"]()
        assert result["status"] == "healthy"
        assert result["storage_backend"] == "duckdb_hotstore"

    @pytest.mark.asyncio
    async def test_duckdb_config_probes_store_and_closes_it(self) -> None:
        tools = _register()
        mock_store = MagicMock()
        mock_store.initialize = AsyncMock()
        mock_store.close = AsyncMock()
        with patch(
            "oneiric.adapters.vector.hot_store.HotStore", return_value=mock_store
        ) as factory:
            result = await tools["mahavishnu_otel_ingester_stats"]()
        factory.assert_called_once_with(database_path="/tmp/test.duckdb")
        mock_store.initialize.assert_awaited_once()
        mock_store.close.assert_awaited_once()
        assert result["status"] == "healthy"
        assert result["hot_store_path"] == "/tmp/test.duckdb"

    @pytest.mark.asyncio
    async def test_duckdb_probe_failure_still_closes_store(self) -> None:
        tools = _register()
        mock_store = MagicMock()
        mock_store.initialize = AsyncMock(side_effect=RuntimeError("store fail"))
        mock_store.close = AsyncMock()
        with patch(
            "oneiric.adapters.vector.hot_store.HotStore", return_value=mock_store
        ):
            result = await tools["mahavishnu_otel_ingester_stats"]()
        mock_store.close.assert_awaited_once()
        assert result["status"] == "error"
        assert result["storage_backend"] == "duckdb_hotstore"

    @pytest.mark.asyncio
    async def test_postgresql_config_does_not_probe_duckdb(self) -> None:
        tools = _register(app=_make_mock_app("postgresql", "postgresql://h/db"))
        with patch("oneiric.adapters.vector.hot_store.HotStore") as factory:
            result = await tools["mahavishnu_otel_ingester_stats"]()
        factory.assert_not_called()
        assert result["storage_backend"] == "postgresql_pgvector"
        assert result["status"] == "not_probed"
        assert result["hot_store_path"] is None
        assert result["embedding_model"] == "nomic-embed-text"
        assert result["cache_size"] == 100
        assert result["similarity_threshold"] == 0.7
        assert result["turboquant_bits"] == 8
        assert result["turboquant_compression"] is True
        assert result["total_traces"] == "unknown"
        assert result["traces_by_system"] == {}

    @pytest.mark.asyncio
    async def test_postgresql_config_does_not_import_hot_store(self) -> None:
        tools = _register(app=_make_mock_app("postgresql", "postgresql://h/db"))
        # A broken substrate import must not matter when DuckDB is not in use.
        with patch.dict("sys.modules", {"oneiric.adapters.vector.hot_store": None}):
            result = await tools["mahavishnu_otel_ingester_stats"]()
        assert result["status"] == "not_probed"
        assert result["storage_backend"] == "postgresql_pgvector"

    @pytest.mark.asyncio
    async def test_error_envelope_reports_configured_backend(self) -> None:
        app = _make_mock_app("postgresql", "postgresql://h/db")

        def _boom(self) -> int:
            raise RuntimeError("config fail")

        # A config whose attribute access fails exercises the broad handler.
        app.config.otel_ingester = type(
            "BrokenOtelConfig",
            (),
            {"storage_type": "postgresql", "turboquant_bits": property(_boom)},
        )()
        tools = _register(app=app)
        result = await tools["mahavishnu_otel_ingester_stats"]()
        assert result["status"] == "error"
        assert result["storage_backend"] == "postgresql_pgvector"
        assert "config fail" in result["error"]


# ---------------------------------------------------------------------------
# storage_type / pg_url forwarding and the reported backend
# ---------------------------------------------------------------------------

_PG_URL = "postgresql://user:pw@localhost:5432/mahavishnu"


def _ready_ingester() -> MagicMock:
    ingester = MagicMock()
    ingester.initialize = AsyncMock()
    ingester.ingest_batch = AsyncMock()
    ingester.search_traces = AsyncMock(return_value=[])
    ingester.get_trace_by_id = AsyncMock(return_value=None)
    ingester.close = AsyncMock()
    return ingester


class TestStorageConfigForwarding:
    @pytest.mark.asyncio
    async def test_ingest_forwards_storage_config_and_reports_backend(self) -> None:
        tools = _register(app=_make_mock_app("postgresql", _PG_URL))
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=_ready_ingester(),
        ) as cls:
            result = await tools["mahavishnu_ingest_otel_traces"](
                trace_data=[{"span": "x"}]
            )
        assert cls.call_args.kwargs["storage_type"] == "postgresql"
        assert cls.call_args.kwargs["pgvector_dsn"] == _PG_URL
        assert result["storage_backend"] == "postgresql_pgvector"

    @pytest.mark.asyncio
    async def test_ingest_default_config_reports_duckdb(self) -> None:
        tools = _register()
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=_ready_ingester(),
        ) as cls:
            result = await tools["mahavishnu_ingest_otel_traces"](
                trace_data=[{"span": "x"}]
            )
        assert cls.call_args.kwargs["storage_type"] == "duckdb"
        assert cls.call_args.kwargs["pgvector_dsn"] is None
        assert result["storage_backend"] == "duckdb_hotstore"

    @pytest.mark.asyncio
    async def test_ingest_error_envelopes_report_configured_backend(self) -> None:
        tools = _register(app=_make_mock_app("postgresql", _PG_URL))
        no_input = await tools["mahavishnu_ingest_otel_traces"]()
        assert no_input["storage_backend"] == "postgresql_pgvector"

        ingester = _ready_ingester()
        ingester.initialize = AsyncMock(side_effect=RuntimeError("db down"))
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=ingester,
        ):
            failed = await tools["mahavishnu_ingest_otel_traces"](
                trace_data=[{"span": "x"}]
            )
        assert failed["status"] == "error"
        assert failed["storage_backend"] == "postgresql_pgvector"

    @pytest.mark.asyncio
    async def test_search_forwards_storage_config(self) -> None:
        tools = _register(app=_make_mock_app("postgresql", _PG_URL))
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=_ready_ingester(),
        ) as cls:
            await tools["mahavishnu_search_otel_traces"]("q")
        assert cls.call_args.kwargs["storage_type"] == "postgresql"
        assert cls.call_args.kwargs["pgvector_dsn"] == _PG_URL

    @pytest.mark.asyncio
    async def test_get_trace_forwards_storage_config(self) -> None:
        tools = _register(app=_make_mock_app("postgresql", _PG_URL))
        with patch(
            "mahavishnu.ingesters.otel_ingester.OtelIngester",
            return_value=_ready_ingester(),
        ) as cls:
            await tools["mahavishnu_get_otel_trace"]("abc")
        assert cls.call_args.kwargs["storage_type"] == "postgresql"
        assert cls.call_args.kwargs["pgvector_dsn"] == _PG_URL
