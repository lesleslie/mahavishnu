"""Coverage tests for mahavishnu.ingesters.otel_ingester.

Covers all major paths in OTelIngester and friends, including:
* Enums and Protocol
* AkoshaEmbedder (sync encode wrapper, async _encode_async, batch async, check_available, close)
* SentenceTransformersWrapper (unavailable path)
* TextOnlyEmbedder
* OtelIngester constructor paths and properties
* _create_embedder across all backends
* initialize (DuckDB + pgvector paths, fallback backends, turboquant init)
* _initialize_pgvector (no DSN)
* ingest_trace / ingest_batch (DuckDB + pgvector, validation, errors)
* search_traces / _search_duckdb / _search_pgvector
* get_trace_by_id / _get_trace_duckdb / _get_trace_pgvector
* close
* _get_embedding (no embedder, errors, caching)
* _extract_system_id, _build_content, _extract_timestamp, _extract_attributes
* async context manager
* create_otel_ingester factory
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
import sys
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from mcp.types import CallToolResult, TextContent
from oneiric.adapters.vector.vector_types import VectorDocument, VectorSearchResult
import pytest

from mahavishnu.core.errors import ValidationError
from mahavishnu.ingesters.otel_ingester import (
    AkoshaEmbedder,
    EmbeddingBackend,
    EmbeddingModel,
    OtelIngester,
    SentenceTransformersWrapper,
    StorageType,
    TextOnlyEmbedder,
    create_otel_ingester,
    get_available_backends,
    get_default_backend,
)

pytestmark = pytest.mark.unit


# ============== Akosha stubs for module-level safety ==============
def _install_akosha_stub() -> None:
    """Stub akosha.models and akosha.storage.models to bypass Pydantic rebuild bug."""
    model_attrs = (
        "CodeGraphMetadata",
        "ColdRecord",
        "ConversationMetadata",
        "HotRecord",
        "IngestionStats",
        "SystemMemoryUpload",
        "WarmRecord",
    )
    for module_name in ("akosha.models", "akosha.storage.models"):
        stub = ModuleType(module_name)
        for attr in model_attrs:
            setattr(stub, attr, MagicMock(name=f"{module_name}.{attr}"))
        sys.modules.setdefault(module_name, stub)


_install_akosha_stub()


# ============== Helpers ==============


def _fake_embedding(dim: int = 384) -> list[float]:
    return [float(i) / dim for i in range(dim)]


def _text_call_result(payload: dict[str, Any]) -> CallToolResult:
    """Build the live Akosha shape: JSON in the first TextContent block."""
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload))],
        is_error=False,
    )


def _make_ingester(**kwargs: Any) -> OtelIngester:
    """Construct an OtelIngester with text_only backend by default."""
    kwargs.setdefault("preferred_backend", "text_only")
    return OtelIngester(**kwargs)


def _attach_embedder(
    ingester: OtelIngester, embedding: list[float] | None = None
) -> MagicMock:
    """Attach a mock embedder to an ingester."""
    mock_embedder = MagicMock(spec=EmbeddingModel)
    mock_embedder.encode.return_value = (
        embedding if embedding is not None else _fake_embedding()
    )
    mock_embedder.dimension = 384
    ingester._embedder = mock_embedder
    ingester._embedding_dimension = mock_embedder.dimension
    return mock_embedder


def _sample_trace(trace_id: str = "trace-1", **overrides: Any) -> dict[str, Any]:
    """Build a sample OTel trace dict."""
    trace: dict[str, Any] = {
        "trace_id": trace_id,
        "spans": [
            {
                "name": "GET /api/users",
                "start_time": "2024-01-01T00:00:00Z",
                "attributes": {
                    "service.name": "claude",
                    "http.method": "GET",
                },
            },
        ],
    }
    trace.update(overrides)
    return trace


# ============== Enums / Protocol ==============


class TestEnumsProtocol:
    def test_embedding_backend_values(self) -> None:
        assert {b.value for b in EmbeddingBackend} == {
            "akosha",
            "sentence_transformers",
            "text_only",
        }

    def test_storage_type_values(self) -> None:
        assert {s.value for s in StorageType} == {"duckdb", "postgresql"}

    def test_text_only_embedder_satisfies_protocol(self) -> None:
        """TextOnlyEmbedder implements the EmbeddingModel Protocol structurally."""
        embedder = TextOnlyEmbedder(dimension=8)
        # isinstance check on a runtime_checkable Protocol
        assert isinstance(embedder, EmbeddingModel)
        assert embedder.encode("foo") == [0.0] * 8
        assert embedder.dimension == 8


# ============== get_available_backends / get_default_backend ==============


class TestBackendDiscovery:
    def test_includes_text_only(self) -> None:
        assert EmbeddingBackend.TEXT_ONLY in get_available_backends()

    def test_default_is_akosha(self) -> None:
        assert get_default_backend() is EmbeddingBackend.AKOSHA

    def test_akosha_is_first(self) -> None:
        backends = get_available_backends()
        assert backends[0] is EmbeddingBackend.AKOSHA
        assert backends[-1] is EmbeddingBackend.TEXT_ONLY


# ============== TextOnlyEmbedder ==============


class TestTextOnlyEmbedder:
    def test_encode_returns_zeros(self) -> None:
        embedder = TextOnlyEmbedder(dimension=4)
        assert embedder.encode("anything") == [0.0] * 4
        assert embedder.encode("other") == [0.0] * 4

    def test_default_dimension_384(self) -> None:
        assert TextOnlyEmbedder().dimension == 384

    def test_custom_dimension(self) -> None:
        assert TextOnlyEmbedder(dimension=128).dimension == 128


# ============== SentenceTransformersWrapper ==============


class TestSentenceTransformersWrapper:
    def test_raises_when_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "mahavishnu.ingesters.otel_ingester.SENTENCE_TRANSFORMERS_AVAILABLE", False
        )
        with pytest.raises(ImportError, match="sentence-transformers not available"):
            SentenceTransformersWrapper()

    def test_encode_and_dimension(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """When sentence-transformers is available, encode returns the model output."""
        fake_model = MagicMock()
        fake_array = MagicMock()
        fake_array.tolist.return_value = _fake_embedding()
        fake_model.encode.return_value = fake_array

        monkeypatch.setattr(
            "mahavishnu.ingesters.otel_ingester.SENTENCE_TRANSFORMERS_AVAILABLE", True
        )
        monkeypatch.setattr(
            "mahavishnu.ingesters.otel_ingester.SentenceTransformer",
            MagicMock(return_value=fake_model),
        )

        wrapper = SentenceTransformersWrapper()
        result = wrapper.encode("hello")
        assert result == _fake_embedding()
        assert wrapper.dimension == 384


# ============== AkoshaEmbedder ==============


class TestAkoshaEmbedder:
    def test_init_defaults(self) -> None:
        embedder = AkoshaEmbedder()
        assert embedder._akosha_url == "http://localhost:8682/mcp"
        assert embedder._timeout == 30.0
        assert embedder._dimension == 384
        assert embedder._client is None
        assert embedder._available is None

    def test_init_custom_values(self) -> None:
        embedder = AkoshaEmbedder(
            akosha_url="http://custom:9999/mcp",
            timeout=10.0,
            dimension=768,
        )
        assert embedder._akosha_url == "http://custom:9999/mcp"
        assert embedder._timeout == 10.0
        assert embedder._dimension == 768

    def test_dimension_property(self) -> None:
        embedder = AkoshaEmbedder(dimension=512)
        assert embedder.dimension == 512

    def test_encode_no_running_loop(self) -> None:
        """encode() with no running event loop calls asyncio.run()."""
        embedder = AkoshaEmbedder()

        async def _fake(text: str) -> list[float]:
            return [0.1] * embedder._dimension

        with patch.object(embedder, "_encode_async", _fake):
            result = embedder.encode("hello")
        assert result == [0.1] * embedder._dimension

    def test_encode_in_running_loop(self) -> None:
        """encode() with a running event loop uses ThreadPoolExecutor."""
        embedder = AkoshaEmbedder()

        async def _fake(text: str) -> list[float]:
            return [0.2] * embedder._dimension

        with patch.object(embedder, "_encode_async", _fake):
            # When there is a running loop, the function dispatches to a thread
            async def _runner() -> list[float]:
                return embedder.encode("hi")

            result = asyncio.run(_runner())
        assert result == [0.2] * embedder._dimension

    async def test_encode_async_success(self) -> None:
        """_encode_async uses CommonMCPClient.call_tool and parses the embedding payload."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(return_value={"embedding": [0.5] * 384})

        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder._encode_async("test")
        assert result == [0.5] * 384
        mock_client.call_tool.assert_awaited_once_with(
            "akosha_generate_embedding", {"text": "test"}
        )

    async def test_encode_async_unwraps_text_call_tool_result(self) -> None:
        """Live Akosha shape: JSON in content[0].text parses the embedding."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            return_value=_text_call_result({"embedding": [0.5] * 384})
        )

        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder._encode_async("test")
        assert result == [0.5] * 384

    async def test_encode_async_unwraps_structured_content_result(self) -> None:
        """A CallToolResult with structured_content returns its embedding."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[],
                structured_content={"embedding": [0.75] * 384},
            )
        )

        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder._encode_async("test")
        assert result == [0.75] * 384

    async def test_encode_async_is_error_result_returns_zeros(self) -> None:
        """An is_error CallToolResult falls back to a zero vector."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[TextContent(type="text", text="dimension mismatch")],
                is_error=True,
            )
        )

        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder._encode_async("test")
        assert result == [0.0] * 384

    async def test_encode_async_non_json_text_returns_zeros(self) -> None:
        """Non-JSON text falls back to raw text and then a zero vector."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[TextContent(type="text", text="not json")],
                is_error=False,
            )
        )

        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder._encode_async("test")
        assert result == [0.0] * 384

    async def test_encode_async_unexpected_response(self) -> None:
        """Unexpected content shape returns a zero vector."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(return_value={"no_embedding_key": True})

        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder._encode_async("test")
        assert result == [0.0] * 384

    async def test_encode_async_exception_returns_zeros(self) -> None:
        embedder = AkoshaEmbedder()
        with patch.object(embedder, "_get_client", side_effect=RuntimeError("boom")):
            result = await embedder._encode_async("test")
        assert result == [0.0] * 384

    async def test_check_available_success(self) -> None:
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(return_value={"embedding": [0.1] * 384})

        with patch.object(embedder, "_get_client", return_value=mock_client):
            available = await embedder.check_available()
        assert available is True
        assert embedder._available is True
        mock_client.call_tool.assert_awaited_once_with(
            "akosha_generate_embedding", {"text": "test"}
        )
        # Second call should not re-check (cache hit)
        with patch.object(
            embedder, "_get_client", side_effect=AssertionError("should not be called")
        ):
            available2 = await embedder.check_available()
        assert available2 is True

    async def test_check_available_unwraps_text_call_tool_result(self) -> None:
        """A successful CallToolResult envelope marks Akosha available."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            return_value=_text_call_result({"embedding": [0.1] * 384})
        )

        with patch.object(embedder, "_get_client", return_value=mock_client):
            available = await embedder.check_available()
        assert available is True
        assert embedder._available is True

    async def test_check_available_is_error_result_marks_unavailable(self) -> None:
        """An is_error CallToolResult fails the availability probe."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[TextContent(type="text", text="unavailable")],
                is_error=True,
            )
        )

        with patch.object(embedder, "_get_client", return_value=mock_client):
            available = await embedder.check_available()
        assert available is False
        assert embedder._available is False

    async def test_check_available_failure(self) -> None:
        embedder = AkoshaEmbedder()
        with patch.object(embedder, "_get_client", side_effect=RuntimeError("nope")):
            available = await embedder.check_available()
        assert available is False
        assert embedder._available is False

    async def test_check_available_non_200(self) -> None:
        """Server returning 5xx raises MCPClientHTTPError; we treat as unavailable."""
        from mcp_common.clients.common_mcp_client import MCPClientHTTPError

        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            side_effect=MCPClientHTTPError("HTTP 500", status_code=500)
        )
        with patch.object(embedder, "_get_client", return_value=mock_client):
            available = await embedder.check_available()
        assert available is False

    async def test_encode_batch_async_success(self) -> None:
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            return_value={"embeddings": [[0.1] * 384, [0.2] * 384]}
        )
        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder.encode_batch_async(["a", "b"])
        assert result == [[0.1] * 384, [0.2] * 384]
        mock_client.call_tool.assert_awaited_once_with(
            "akosha_generate_batch_embeddings", {"texts": ["a", "b"]}
        )

    async def test_encode_batch_async_unwraps_text_call_tool_result(self) -> None:
        """Batch Akosha JSON text envelope parses into embeddings."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            return_value=_text_call_result({"embeddings": [[0.1] * 384, [0.2] * 384]})
        )

        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder.encode_batch_async(["a", "b"])
        assert result == [[0.1] * 384, [0.2] * 384]

    async def test_encode_batch_async_unwraps_structured_content_result(self) -> None:
        """A batch CallToolResult with structured_content uses it directly."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[],
                structured_content={"embeddings": [[0.3] * 384]},
            )
        )

        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder.encode_batch_async(["a"])
        assert result == [[0.3] * 384]

    async def test_encode_batch_async_is_error_result_returns_zeros(self) -> None:
        """An is_error batch CallToolResult falls back to zero vectors."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[TextContent(type="text", text="batch error")],
                is_error=True,
            )
        )

        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder.encode_batch_async(["a", "b"])
        assert result == [[0.0] * 384, [0.0] * 384]

    async def test_encode_batch_async_unexpected(self) -> None:
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(return_value={"nothing_useful": True})
        with patch.object(embedder, "_get_client", return_value=mock_client):
            result = await embedder.encode_batch_async(["a", "b"])
        assert result == [[0.0] * 384, [0.0] * 384]

    async def test_encode_batch_async_exception(self) -> None:
        embedder = AkoshaEmbedder()
        with patch.object(embedder, "_get_client", side_effect=RuntimeError("boom")):
            result = await embedder.encode_batch_async(["a"])
        assert result == [[0.0] * 384]

    async def test_embedder_never_uses_unprefixed_akosha_names(self) -> None:
        """All Akosha embedder calls use the registered prefixed tool names."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            side_effect=[
                {"embedding": [0.1] * 384},
                {"embedding": [0.1] * 384},
                {"embeddings": [[0.1] * 384]},
            ]
        )
        with patch.object(embedder, "_get_client", return_value=mock_client):
            await embedder.check_available()
            await embedder.encode_batch_async(["a"])
            await embedder._encode_async("a")

        called_names = [c.args[0] for c in mock_client.call_tool.await_args_list]
        assert called_names == [
            "akosha_generate_embedding",
            "akosha_generate_batch_embeddings",
            "akosha_generate_embedding",
        ]
        assert "generate_embedding" not in called_names
        assert "generate_batch_embeddings" not in called_names

    async def test_get_client_lazy(self) -> None:
        embedder = AkoshaEmbedder()
        # _get_client is sync — lazy-creates the CommonMCPClient on first call.
        client = embedder._get_client()
        # Second call returns the same client instance
        client2 = embedder._get_client()
        assert client is client2

    async def test_close_releases_client(self) -> None:
        embedder = AkoshaEmbedder()
        # Force client creation (sync)
        embedder._get_client()
        assert embedder._client is not None
        await embedder.close()
        assert embedder._client is None

    async def test_close_when_no_client(self) -> None:
        embedder = AkoshaEmbedder()
        # No client ever created
        await embedder.close()
        assert embedder._client is None


# ============== OtelIngester constructor / properties ==============


class TestOtelIngesterConstructor:
    def test_string_storage_type_coerced(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        assert ingester.storage_type is StorageType.POSTGRESQL

    def test_invalid_storage_type_raises(self) -> None:
        with pytest.raises(ValueError):
            _make_ingester(storage_type="bogus")

    def test_string_preferred_backend_coerced(self) -> None:
        ingester = _make_ingester(preferred_backend="text_only")
        assert ingester.backend is EmbeddingBackend.TEXT_ONLY

    def test_default_backend_is_akosha(self) -> None:
        ingester = _make_ingester(preferred_backend=None)
        assert ingester.backend is EmbeddingBackend.AKOSHA

    def test_default_embedding_dimension(self) -> None:
        ingester = _make_ingester()
        assert ingester.embedding_dimension == 384

    def test_cache_size_default(self) -> None:
        ingester = _make_ingester()
        assert ingester._cache_size == 1000

    def test_pgvector_collection_default(self) -> None:
        ingester = _make_ingester()
        assert ingester._pgvector_collection == "otel_traces"

    def test_duckdb_path_default(self) -> None:
        ingester = _make_ingester()
        assert ingester._duckdb_path == ":memory:"

    def test_akosha_url_default(self) -> None:
        ingester = _make_ingester()
        assert ingester._akosha_url == "http://localhost:8682/mcp"

    def test_hot_store_kept(self) -> None:
        hot = MagicMock(name="hot_store")
        ingester = _make_ingester(hot_store=hot)
        assert ingester._hot_store is hot

    def test_embedding_cache_empty(self) -> None:
        ingester = _make_ingester()
        assert ingester._embedding_cache == {}


# ============== _create_embedder ==============


class TestCreateEmbedder:
    def test_akosha(self) -> None:
        ingester = _make_ingester(preferred_backend="akosha")
        embedder = ingester._create_embedder()
        assert isinstance(embedder, AkoshaEmbedder)
        assert embedder.dimension == 384

    def test_text_only(self) -> None:
        ingester = _make_ingester(preferred_backend="text_only")
        embedder = ingester._create_embedder()
        assert isinstance(embedder, TextOnlyEmbedder)

    def test_sentence_transformers_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "mahavishnu.ingesters.otel_ingester.SENTENCE_TRANSFORMERS_AVAILABLE", False
        )
        ingester = _make_ingester(preferred_backend="sentence_transformers")
        with pytest.raises(ImportError, match="sentence-transformers is not available"):
            ingester._create_embedder()

    def test_fastembed_backend_is_rejected(self) -> None:
        """The removed fastembed backend is no longer a valid selection."""
        with pytest.raises(ValueError):
            _make_ingester(preferred_backend="fastembed")

    def test_sentence_transformers_available(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_model = MagicMock()
        fake_array = MagicMock()
        fake_array.tolist.return_value = _fake_embedding()
        fake_model.encode.return_value = fake_array

        monkeypatch.setattr(
            "mahavishnu.ingesters.otel_ingester.SENTENCE_TRANSFORMERS_AVAILABLE", True
        )
        monkeypatch.setattr(
            "mahavishnu.ingesters.otel_ingester.SentenceTransformer",
            MagicMock(return_value=fake_model),
        )

        ingester = _make_ingester(preferred_backend="sentence_transformers")
        embedder = ingester._create_embedder()
        assert isinstance(embedder, SentenceTransformersWrapper)


# ============== initialize / _initialize_duckdb / _initialize_pgvector ==============


class TestInitialize:
    async def test_initialize_duckdb(self) -> None:
        ingester = _make_ingester()
        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        with patch(
            "oneiric.adapters.vector.duckdb_hot_store.DuckdbHotStore",
            return_value=mock_hot,
        ):
            await ingester.initialize()
        assert ingester._hot_store is mock_hot
        mock_hot.initialize.assert_awaited_once()

    async def test_initialize_duckdb_with_existing_hot_store(self) -> None:
        existing = AsyncMock()
        existing.initialize = AsyncMock()
        ingester = _make_ingester(hot_store=existing)
        with patch("oneiric.adapters.vector.duckdb_hot_store.DuckdbHotStore") as cls:
            await ingester.initialize()
        cls.assert_not_called()
        existing.initialize.assert_not_called()

    async def test_initialize_pgvector_no_dsn(self) -> None:
        ingester = _make_ingester(storage_type="postgresql", pgvector_dsn=None)
        with pytest.raises(RuntimeError, match="OTel ingester initialization failed"):
            await ingester.initialize()

    async def test_initialize_pgvector_with_dsn(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://localhost/db"
        )
        fake_adapter = AsyncMock()
        fake_adapter.init = AsyncMock()
        fake_adapter.create_collection = AsyncMock()
        with (
            patch(
                "oneiric.adapters.vector.pgvector.PgvectorAdapter",
                return_value=fake_adapter,
            ),
            patch(
                "oneiric.adapters.vector.pgvector.PgvectorSettings",
                return_value=MagicMock(),
            ) as SettingsCls,
        ):
            await ingester.initialize()
        assert ingester._pgvector_adapter is fake_adapter
        fake_adapter.init.assert_awaited_once()
        fake_adapter.create_collection.assert_awaited_once()
        # Oneiric's registered adapter, pinned to the live HNSW shape
        settings_kwargs = SettingsCls.call_args.kwargs
        assert settings_kwargs["index_type"] == "hnsw"
        assert settings_kwargs["hnsw_m"] == 16
        assert settings_kwargs["hnsw_ef_construction"] == 64

    async def test_initialize_runtime_error(self) -> None:
        ingester = _make_ingester()
        with (
            patch.object(
                ingester,
                "_initialize_duckdb",
                AsyncMock(side_effect=ValueError("boom")),
            ),
            pytest.raises(RuntimeError, match="OTel ingester initialization failed"),
        ):
            await ingester.initialize()

    async def test_initialize_uses_turboquant_when_available(self) -> None:
        ingester = _make_ingester(turboquant_bits=4)
        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        mock_compressor = MagicMock()
        mock_compressor.available = True
        mock_compressor.estimate_savings.return_value = {
            "uncompressed_kb": 1500.0,
            "compressed_kb": 188.0,
        }
        with (
            patch("akosha.storage.HotStore", return_value=mock_hot),
            patch(
                "mahavishnu.ingesters.otel_ingester.TurboQuantCompressor",
                return_value=mock_compressor,
            ),
        ):
            await ingester.initialize()
        assert ingester._compressor is mock_compressor

    async def test_initialize_turboquant_unavailable(self) -> None:
        ingester = _make_ingester(turboquant_bits=4)
        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        mock_compressor = MagicMock()
        mock_compressor.available = False
        with (
            patch("akosha.storage.HotStore", return_value=mock_hot),
            patch(
                "mahavishnu.ingesters.otel_ingester.TurboQuantCompressor",
                return_value=mock_compressor,
            ),
        ):
            await ingester.initialize()
        assert ingester._compressor is mock_compressor

    async def test_initialize_import_error_falls_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ingester = _make_ingester(preferred_backend="sentence_transformers")
        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        monkeypatch.setattr(
            "mahavishnu.ingesters.otel_ingester.SENTENCE_TRANSFORMERS_AVAILABLE", False
        )
        with patch("akosha.storage.HotStore", return_value=mock_hot):
            await ingester.initialize()
        # After fallback, embedder should be set
        assert ingester._embedder is not None
        # And backend should have moved to a working one (TEXT_ONLY eventually)
        assert ingester.backend in (EmbeddingBackend.TEXT_ONLY, EmbeddingBackend.AKOSHA)

    async def test_initialize_embedder_already_loaded(self) -> None:
        ingester = _make_ingester()
        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        embedder = MagicMock()
        embedder.dimension = 768
        ingester._embedder = embedder
        with (
            patch("akosha.storage.HotStore", return_value=mock_hot),
            patch.object(ingester, "_create_embedder") as create,
        ):
            await ingester.initialize()
        create.assert_not_called()


# ============== _try_fallback_backends ==============


class TestTryFallbackBackends:
    def test_falls_back_to_text_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        ingester = _make_ingester(preferred_backend="akosha")
        # Make every embedder creation fail
        with patch.object(
            ingester, "_create_embedder", side_effect=ImportError("nope")
        ):
            result = ingester._try_fallback_backends()
        assert isinstance(result, TextOnlyEmbedder)
        assert ingester.backend is EmbeddingBackend.TEXT_ONLY

    def test_finds_working_fallback(self) -> None:
        ingester = _make_ingester(preferred_backend="akosha")
        # First two calls fail, third succeeds
        success = MagicMock()
        success.dimension = 256
        with patch.object(
            ingester,
            "_create_embedder",
            side_effect=[ImportError("a"), ImportError("b"), success],
        ):
            result = ingester._try_fallback_backends()
        assert result is success


# ============== ingest_trace / ingest_batch ==============


class TestIngestTraceDuckdb:
    async def test_ingest_valid_trace(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        hot.insert = AsyncMock()
        ingester._hot_store = hot
        _attach_embedder(ingester)

        await ingester.ingest_trace(_sample_trace())
        hot.insert.assert_awaited_once()

    async def test_ingest_missing_trace_id_raises(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        ingester._hot_store = hot
        with pytest.raises(ValidationError, match="trace_id"):
            await ingester.ingest_trace({"spans": []})

    async def test_ingest_no_spans_skipped(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        hot.insert = AsyncMock()
        ingester._hot_store = hot
        _attach_embedder(ingester)
        await ingester.ingest_trace({"trace_id": "abc", "spans": []})
        hot.insert.assert_not_called()

    async def test_ingest_uninitialized_raises(self) -> None:
        ingester = _make_ingester()
        # No hot_store set
        with pytest.raises(RuntimeError, match="HotStore not initialized"):
            await ingester._ingest_trace_duckdb(_sample_trace())

    async def test_ingest_general_error_logged(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        hot.insert = AsyncMock(side_effect=RuntimeError("db down"))
        ingester._hot_store = hot
        _attach_embedder(ingester)
        # Should not raise; errors are absorbed
        await ingester._ingest_trace_duckdb(_sample_trace())


class TestIngestTracePgvector:
    async def test_ingest_valid_trace(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.upsert = AsyncMock()
        ingester._pgvector_adapter = adapter
        _attach_embedder(ingester)

        await ingester.ingest_trace(_sample_trace())
        adapter.upsert.assert_awaited_once()
        call = adapter.upsert.await_args
        assert call.kwargs["collection"] == "otel_traces"
        document = call.kwargs["documents"][0]
        assert isinstance(document, VectorDocument)
        assert document.id == "trace-1"

    async def test_ingest_uninitialized_raises(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        with pytest.raises(RuntimeError, match="pgvector adapter not initialized"):
            await ingester._ingest_trace_pgvector(_sample_trace())

    async def test_ingest_missing_trace_id_raises(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        ingester._pgvector_adapter = adapter
        with pytest.raises(ValidationError, match="trace_id"):
            await ingester._ingest_trace_pgvector({"spans": []})

    async def test_ingest_no_spans_skipped(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.upsert = AsyncMock()
        ingester._pgvector_adapter = adapter
        await ingester.ingest_trace({"trace_id": "abc", "spans": []})
        adapter.upsert.assert_not_called()

    async def test_ingest_error_logged(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.upsert = AsyncMock(side_effect=RuntimeError("pg down"))
        ingester._pgvector_adapter = adapter
        _attach_embedder(ingester)
        # Should not raise
        await ingester._ingest_trace_pgvector(_sample_trace())


class TestIngestBatch:
    async def test_batch_with_success_and_error(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        hot.insert = AsyncMock()
        ingester._hot_store = hot
        _attach_embedder(ingester)

        valid = _sample_trace("t1")
        broken = {"spans": []}  # no trace_id
        # Make broken hit the validation path so it raises
        with patch.object(
            ingester,
            "_ingest_trace_duckdb",
            new=AsyncMock(side_effect=ValidationError("trace_id")),
        ):
            stats = await ingester.ingest_batch([valid, broken])
        assert stats["error_count"] >= 1
        assert isinstance(stats["errors"], list)

    async def test_batch_all_success(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        hot.insert = AsyncMock()
        ingester._hot_store = hot
        _attach_embedder(ingester)
        stats = await ingester.ingest_batch([_sample_trace("a"), _sample_trace("b")])
        assert stats["success_count"] == 2
        assert stats["error_count"] == 0


# ============== search_traces / _search_duckdb / _search_pgvector ==============


class TestSearchTracesDuckdb:
    async def test_search_returns_results(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        hot.search_similar = AsyncMock(return_value=[{"a": 1}])
        ingester._hot_store = hot
        _attach_embedder(ingester)
        results = await ingester.search_traces("query", limit=5)
        assert results == [{"a": 1}]

    async def test_search_no_embedder_raises(self) -> None:
        ingester = _make_ingester()
        ingester._embedder = None
        with pytest.raises(RuntimeError, match="Embedding model not loaded"):
            await ingester.search_traces("query")

    async def test_search_exception_returns_empty(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        hot.search_similar = AsyncMock(side_effect=RuntimeError("boom"))
        ingester._hot_store = hot
        _attach_embedder(ingester)
        results = await ingester.search_traces("query")
        assert results == []

    async def test_search_duckdb_uninitialized(self) -> None:
        ingester = _make_ingester()
        with pytest.raises(RuntimeError, match="HotStore not initialized"):
            await ingester._search_duckdb([0.1] * 4, 5, None, 0.5)


class TestSearchTracesPgvector:
    async def test_search_with_system_filter(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.search = AsyncMock(
            return_value=[
                {
                    "id": "t1",
                    "score": 0.1,
                    "metadata": {"content": "c", "timestamp": "ts"},
                }
            ]
        )
        ingester._pgvector_adapter = adapter
        _attach_embedder(ingester)
        results = await ingester.search_traces("q", system_id="claude", threshold=0.5)
        assert len(results) == 1
        assert results[0]["conversation_id"] == "t1"
        assert results[0]["similarity"] == 0.9
        # system_id passed as filter
        call = adapter.search.await_args
        assert call.kwargs["filter_expr"] == {"system_id": "claude"}

    async def test_search_reads_oneiric_result_models(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.search = AsyncMock(
            return_value=[
                VectorSearchResult(
                    id="t1",
                    score=0.1,
                    metadata={"content": "c", "timestamp": "ts"},
                )
            ]
        )
        ingester._pgvector_adapter = adapter
        _attach_embedder(ingester)
        results = await ingester.search_traces("q", threshold=0.5)
        assert len(results) == 1
        assert results[0]["conversation_id"] == "t1"
        assert results[0]["content"] == "c"
        assert results[0]["similarity"] == 0.9

    async def test_search_below_threshold_filtered(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.search = AsyncMock(
            return_value=[
                {
                    "id": "t1",
                    "score": 0.9,  # similarity = 0.1, below default threshold 0.7
                    "metadata": {},
                }
            ]
        )
        ingester._pgvector_adapter = adapter
        _attach_embedder(ingester)
        results = await ingester.search_traces("q")
        assert results == []

    async def test_search_pgvector_uninitialized(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        with pytest.raises(RuntimeError, match="pgvector adapter not initialized"):
            await ingester._search_pgvector([0.1] * 4, 5, None, 0.5)

    async def test_search_pgvector_exception(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.search = AsyncMock(side_effect=RuntimeError("pg down"))
        ingester._pgvector_adapter = adapter
        _attach_embedder(ingester)
        results = await ingester.search_traces("q")
        assert results == []


# ============== get_trace_by_id ==============


class TestGetTraceById:
    async def test_get_duckdb_found(self) -> None:
        ingester = _make_ingester()
        hot = MagicMock()
        hot.conn = MagicMock()
        hot.conn.execute.return_value.fetchall.return_value = [
            ("claude", "t1", "content", datetime.now(UTC), {"k": "v"})
        ]
        ingester._hot_store = hot
        result = await ingester.get_trace_by_id("t1")
        assert result is not None
        assert result["conversation_id"] == "t1"
        assert result["metadata"] == {"k": "v"}

    async def test_get_duckdb_json_metadata_string(self) -> None:
        ingester = _make_ingester()
        hot = MagicMock()
        hot.conn = MagicMock()
        hot.conn.execute.return_value.fetchall.return_value = [
            ("claude", "t1", "content", datetime.now(UTC), json.dumps({"k": "v"}))
        ]
        ingester._hot_store = hot
        result = await ingester.get_trace_by_id("t1")
        assert result["metadata"] == {"k": "v"}

    async def test_get_duckdb_not_found(self) -> None:
        ingester = _make_ingester()
        hot = MagicMock()
        hot.conn = MagicMock()
        hot.conn.execute.return_value.fetchall.return_value = []
        ingester._hot_store = hot
        result = await ingester.get_trace_by_id("missing")
        assert result is None

    async def test_get_duckdb_uninitialized(self) -> None:
        ingester = _make_ingester()
        with pytest.raises(RuntimeError, match="HotStore not initialized"):
            await ingester._get_trace_duckdb("t1")

    async def test_get_duckdb_error(self) -> None:
        ingester = _make_ingester()
        hot = MagicMock()
        hot.conn = MagicMock()
        hot.conn.execute.side_effect = RuntimeError("db down")
        ingester._hot_store = hot
        result = await ingester.get_trace_by_id("t1")
        assert result is None

    async def test_get_pgvector_found(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.get = AsyncMock(
            return_value=[
                {
                    "id": "t1",
                    "metadata": {"content": "c", "timestamp": "ts"},
                }
            ]
        )
        ingester._pgvector_adapter = adapter
        result = await ingester.get_trace_by_id("t1")
        assert result is not None
        assert result["conversation_id"] == "t1"
        assert result["content"] == "c"

    async def test_get_pgvector_reads_oneiric_document_models(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.get = AsyncMock(
            return_value=[
                VectorDocument(
                    id="t1",
                    vector=[],
                    metadata={"content": "c", "timestamp": "ts"},
                )
            ]
        )
        ingester._pgvector_adapter = adapter
        result = await ingester.get_trace_by_id("t1")
        assert result is not None
        assert result["conversation_id"] == "t1"
        assert result["content"] == "c"
        assert result["timestamp"] == "ts"

    async def test_get_pgvector_json_metadata_string(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.get = AsyncMock(
            return_value=[
                {
                    "id": "t1",
                    "metadata": json.dumps({"content": "c", "timestamp": "ts"}),
                }
            ]
        )
        ingester._pgvector_adapter = adapter
        result = await ingester.get_trace_by_id("t1")
        assert result["metadata"] == {"content": "c", "timestamp": "ts"}

    async def test_get_pgvector_not_found(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.get = AsyncMock(return_value=[])
        ingester._pgvector_adapter = adapter
        result = await ingester.get_trace_by_id("missing")
        assert result is None

    async def test_get_pgvector_uninitialized(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        with pytest.raises(RuntimeError, match="pgvector adapter not initialized"):
            await ingester._get_trace_pgvector("t1")

    async def test_get_pgvector_error(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.get = AsyncMock(side_effect=RuntimeError("pg down"))
        ingester._pgvector_adapter = adapter
        result = await ingester.get_trace_by_id("t1")
        assert result is None


# ============== close ==============


class TestClose:
    async def test_close_duckdb(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        hot.close = AsyncMock()
        ingester._hot_store = hot
        ingester._embedding_cache["x"] = [0.1, 0.2]
        await ingester.close()
        hot.close.assert_awaited_once()
        assert ingester._embedding_cache == {}

    async def test_close_pgvector(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.cleanup = AsyncMock()
        ingester._pgvector_adapter = adapter
        await ingester.close()
        adapter.cleanup.assert_awaited_once()

    async def test_close_no_storage(self) -> None:
        ingester = _make_ingester()
        # Should not raise
        await ingester.close()
        assert ingester._embedding_cache == {}

    async def test_close_duckdb_error_swallowed(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        hot.close = AsyncMock(side_effect=RuntimeError("close failed"))
        ingester._hot_store = hot
        # Should not raise
        await ingester.close()

    async def test_close_pgvector_error_swallowed(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.cleanup = AsyncMock(side_effect=RuntimeError("cleanup failed"))
        ingester._pgvector_adapter = adapter
        # Should not raise
        await ingester.close()


# ============== _get_embedding ==============


class TestGetEmbedding:
    async def test_no_embedder_raises(self) -> None:
        ingester = _make_ingester()
        ingester._embedder = None
        with pytest.raises(RuntimeError, match="Embedding model not loaded"):
            await ingester._get_embedding("text")

    async def test_encode_propagates_exception(self) -> None:
        ingester = _make_ingester()
        embedder = MagicMock()
        embedder.encode.side_effect = RuntimeError("embed failed")
        ingester._embedder = embedder
        with pytest.raises(RuntimeError, match="embed failed"):
            await ingester._get_embedding("text")

    async def test_cache_hit_returns_cached(self) -> None:
        ingester = _make_ingester()
        emb = _fake_embedding()
        ingester._embedding_cache["text"] = emb
        embedder = MagicMock()
        ingester._embedder = embedder
        result = await ingester._get_embedding("text")
        assert result is emb
        embedder.encode.assert_not_called()


# ============== Span helpers ==============


class TestSpanHelpers:
    def test_extract_system_id_claude(self) -> None:
        ingester = _make_ingester()
        spans = [{"attributes": {"service.name": "claude-service"}}]
        assert ingester._extract_system_id(spans) == "claude"

    def test_extract_system_id_qwen(self) -> None:
        ingester = _make_ingester()
        spans = [{"attributes": {"service.name": "qwen-runtime"}}]
        assert ingester._extract_system_id(spans) == "qwen"

    def test_extract_system_id_unknown_service(self) -> None:
        ingester = _make_ingester()
        spans = [{"attributes": {"service.name": "custom-svc"}}]
        assert ingester._extract_system_id(spans) == "custom-svc"

    def test_extract_system_id_missing(self) -> None:
        ingester = _make_ingester()
        assert ingester._extract_system_id([]) == "unknown"
        spans = [{"attributes": {}}]
        assert ingester._extract_system_id(spans) == "unknown"

    def test_build_content(self) -> None:
        ingester = _make_ingester()
        spans = [{"name": "span1"}, {"name": "span2"}, {"name": ""}]
        assert ingester._build_content(spans) == "span1 | span2"

    def test_build_content_empty(self) -> None:
        ingester = _make_ingester()
        assert ingester._build_content([]) == "Empty trace"
        assert ingester._build_content([{"name": ""}]) == "Empty trace"

    def test_extract_timestamp_string(self) -> None:
        ingester = _make_ingester()
        spans = [{"start_time": "2024-01-01T00:00:00Z"}]
        ts = ingester._extract_timestamp(spans)
        # Naive UTC by contract — DuckDB TIMESTAMP is tz-naive.
        # The expected value is tz-aware UTC reduced to naive; the
        # ``.replace(tzinfo=None)`` form avoids the DTZ lint family
        # while still pinning the contract.
        expected = datetime(2024, 1, 1, 0, 0, 0, tzinfo=UTC).replace(tzinfo=None)
        assert ts == expected
        assert ts.tzinfo is None

    def test_extract_timestamp_int_unix_ns(self) -> None:
        ingester = _make_ingester()
        # 2024-01-01T00:00:00Z in nanoseconds
        ns = 1704067200 * 1_000_000_000
        spans = [{"start_time": ns}]
        ts = ingester._extract_timestamp(spans)
        # Naive UTC by contract — strip tz before returning.
        assert ts == datetime.fromtimestamp(1704067200, tz=UTC).replace(tzinfo=None)
        assert ts.tzinfo is None

    def test_extract_timestamp_empty_spans(self) -> None:
        ingester = _make_ingester()
        ts = ingester._extract_timestamp([])
        # Just verify it's a datetime, not exact value
        assert isinstance(ts, datetime)
        assert ts.tzinfo is None

    def test_extract_timestamp_no_start_time(self) -> None:
        ingester = _make_ingester()
        spans = [{}]
        ts = ingester._extract_timestamp(spans)
        assert isinstance(ts, datetime)
        assert ts.tzinfo is None

    def test_extract_timestamp_invalid_falls_back(self) -> None:
        ingester = _make_ingester()
        spans = [{"start_time": "not-a-date"}]
        ts = ingester._extract_timestamp(spans)
        assert isinstance(ts, datetime)
        assert ts.tzinfo is None

    def test_extract_attributes(self) -> None:
        ingester = _make_ingester()
        spans = [
            {"attributes": {"a": 1, "b": 2}},
            {"attributes": {"b": 3, "c": 4}},
        ]
        attrs = ingester._extract_attributes(spans)
        assert attrs == {"a": 1, "b": 3, "c": 4}

    def test_extract_attributes_empty(self) -> None:
        ingester = _make_ingester()
        assert ingester._extract_attributes([]) == {}


# ============== async context manager ==============


class TestAsyncContextManager:
    async def test_aenter_aexit(self) -> None:
        ingester = _make_ingester()
        with (
            patch.object(ingester, "initialize", AsyncMock()) as init,
            patch.object(ingester, "close", AsyncMock()) as close,
        ):
            async with ingester as ctx:
                assert ctx is ingester
            init.assert_awaited_once()
            close.assert_awaited_once()


# ============== create_otel_ingester factory ==============


class TestCreateOtelIngester:
    async def test_creates_duckdb_ingester(self) -> None:
        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        mock_hot.close = AsyncMock()
        with patch(
            "oneiric.adapters.vector.duckdb_hot_store.DuckdbHotStore",
            return_value=mock_hot,
        ):
            ingester = await create_otel_ingester(
                preferred_backend="text_only",
                storage_type="duckdb",
                hot_store_path=":memory:",
            )
        try:
            assert ingester.storage_type is StorageType.DUCKDB
            assert ingester.backend is EmbeddingBackend.TEXT_ONLY
        finally:
            await ingester.close()

    async def test_string_storage_type_coerced(self) -> None:
        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        mock_hot.close = AsyncMock()
        with patch(
            "oneiric.adapters.vector.duckdb_hot_store.DuckdbHotStore",
            return_value=mock_hot,
        ):
            ingester = await create_otel_ingester(
                storage_type="duckdb",
                preferred_backend="text_only",
                hot_store_path=":memory:",
            )
        try:
            assert ingester.storage_type is StorageType.DUCKDB
        finally:
            await ingester.close()

    async def test_env_var_storage_override(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Env var MAHAVISHNU__OTEL_INGESTER__STORAGE__TYPE overrides default."""
        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        mock_hot.close = AsyncMock()
        monkeypatch.setenv("MAHAVISHNU__OTEL_INGESTER__STORAGE__TYPE", "duckdb")
        with patch(
            "oneiric.adapters.vector.duckdb_hot_store.DuckdbHotStore",
            return_value=mock_hot,
        ):
            ingester = await create_otel_ingester(
                storage_type="duckdb",
                preferred_backend="text_only",
                hot_store_path=":memory:",
            )
        try:
            assert ingester.storage_type is StorageType.DUCKDB
        finally:
            await ingester.close()

    async def test_env_var_pg_dsn(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Env var MAHAVISHNU__OTEL_INGESTER__STORAGE__PG_URL provides pg DSN when arg is None."""
        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        mock_hot.close = AsyncMock()
        monkeypatch.setenv(
            "MAHAVISHNU__OTEL_INGESTER__STORAGE__PG_URL", "postgres://env-host/db"
        )
        with patch(
            "oneiric.adapters.vector.duckdb_hot_store.DuckdbHotStore",
            return_value=mock_hot,
        ):
            ingester = await create_otel_ingester(
                storage_type="duckdb",
                preferred_backend="text_only",
                hot_store_path=":memory:",
                pgvector_dsn=None,
            )
        try:
            # Env var supplies DSN when parameter is None
            assert ingester._pgvector_dsn == "postgres://env-host/db"
        finally:
            await ingester.close()

    async def test_hot_store_path_file(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Non-':memory:' path passes a file path to HotStore."""
        # 2026-09-29: hermetic XDG so the factory doesn't pick up
        # ``~/.config/mahavishnu/local.yaml``'s postgresql override.
        empty_xdg = tmp_path / "_empty_xdg"
        empty_xdg.mkdir()
        monkeypatch.setenv("XDG_CONFIG_HOME", str(empty_xdg))
        monkeypatch.delenv("MAHAVISHNU__OTEL_INGESTER__STORAGE__TYPE", raising=False)
        monkeypatch.delenv("MAHAVISHNU__OTEL_INGESTER__STORAGE__PG_URL", raising=False)
        from mahavishnu.core.config import reset_settings as _rs

        _rs()

        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        mock_hot.close = AsyncMock()
        with patch(
            "oneiric.adapters.vector.duckdb_hot_store.DuckdbHotStore",
            return_value=mock_hot,
        ) as cls:
            ingester = await create_otel_ingester(
                preferred_backend="text_only",
                hot_store_path="/tmp/test_otel.duckdb",
            )
        try:
            # The factory creates its own HotStore with the file path
            cls.assert_called_once_with(database_path="/tmp/test_otel.duckdb")
        finally:
            await ingester.close()

    async def test_tilde_path_expansion(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Tilde in hot_store_path is expanded in _duckdb_path."""
        mock_hot = AsyncMock()
        mock_hot.initialize = AsyncMock()
        mock_hot.close = AsyncMock()
        with patch(
            "oneiric.adapters.vector.duckdb_hot_store.DuckdbHotStore",
            return_value=mock_hot,
        ):
            ingester = await create_otel_ingester(
                preferred_backend="text_only",
                hot_store_path="~/test_otel.duckdb",
            )
        try:
            # The factory stores the expanded path in _duckdb_path
            assert "~" not in ingester._duckdb_path
            assert ingester._duckdb_path.startswith("/")
        finally:
            await ingester.close()


# ============== Narrowed exception boundaries ==============


class TestNarrowedExceptionBoundaries:
    """Best-effort handlers swallow their documented failures and nothing else."""

    async def test_check_available_swallows_exception_group(self) -> None:
        """anyio raises an ExceptionGroup when the streamable-HTTP connect fails."""
        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(
            side_effect=ExceptionGroup("connect", [OSError("refused")])
        )
        with patch.object(embedder, "_get_client", return_value=mock_client):
            assert await embedder.check_available() is False

    async def test_check_available_swallows_httpx_error(self) -> None:
        import httpx2 as httpx

        embedder = AkoshaEmbedder()
        mock_client = MagicMock()
        mock_client.call_tool = AsyncMock(side_effect=httpx.ConnectError("refused"))
        with patch.object(embedder, "_get_client", return_value=mock_client):
            assert await embedder.check_available() is False

    async def test_check_available_unexpected_error_propagates(self) -> None:
        embedder = AkoshaEmbedder()
        with (
            patch.object(embedder, "_get_client", side_effect=NameError("bug")),
            pytest.raises(NameError),
        ):
            await embedder.check_available()
        assert embedder._available is None

    async def test_encode_async_unexpected_error_propagates(self) -> None:
        embedder = AkoshaEmbedder()
        with (
            patch.object(embedder, "_get_client", side_effect=NameError("bug")),
            pytest.raises(NameError),
        ):
            await embedder._encode_async("text")

    async def test_encode_batch_async_unexpected_error_propagates(self) -> None:
        embedder = AkoshaEmbedder()
        with (
            patch.object(embedder, "_get_client", side_effect=NameError("bug")),
            pytest.raises(NameError),
        ):
            await embedder.encode_batch_async(["a"])

    def test_fallback_backend_unexpected_error_propagates(self) -> None:
        ingester = _make_ingester(preferred_backend="sentence_transformers")
        with (
            patch.object(ingester, "_create_embedder", side_effect=NameError("bug")),
            pytest.raises(NameError),
        ):
            ingester._try_fallback_backends()

    def test_fallback_backend_os_error_tries_next(self) -> None:
        ingester = _make_ingester(preferred_backend="sentence_transformers")
        success = MagicMock()
        with patch.object(
            ingester,
            "_create_embedder",
            side_effect=[OSError("model download failed"), success],
        ):
            assert ingester._try_fallback_backends() is success

    async def test_ingest_trace_malformed_span_is_absorbed(self) -> None:
        ingester = _make_ingester()
        ingester._hot_store = AsyncMock()
        _attach_embedder(ingester)
        # A span that is not a mapping raises AttributeError in the helpers.
        await ingester._ingest_trace_duckdb({"trace_id": "bad", "spans": ["oops"]})
        ingester._hot_store.insert.assert_not_called()

    async def test_ingest_trace_pgvector_postgres_error_is_absorbed(self) -> None:
        from asyncpg.exceptions import PostgresError

        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.upsert = AsyncMock(side_effect=PostgresError("pg down"))
        ingester._pgvector_adapter = adapter
        _attach_embedder(ingester)
        await ingester._ingest_trace_pgvector(_sample_trace())

    async def test_ingest_trace_unexpected_error_propagates(self) -> None:
        ingester = _make_ingester()
        ingester._hot_store = AsyncMock()
        ingester._hot_store.insert = AsyncMock(side_effect=NameError("bug"))
        _attach_embedder(ingester)
        with pytest.raises(NameError):
            await ingester._ingest_trace_duckdb(_sample_trace())

    async def test_batch_unexpected_error_propagates(self) -> None:
        ingester = _make_ingester()
        with (
            patch.object(
                ingester, "ingest_trace", AsyncMock(side_effect=NameError("x"))
            ),
            pytest.raises(NameError),
        ):
            await ingester.ingest_batch([_sample_trace()])

    async def test_batch_runtime_error_is_collected(self) -> None:
        ingester = _make_ingester()
        with patch.object(
            ingester, "ingest_trace", AsyncMock(side_effect=RuntimeError("no store"))
        ):
            stats = await ingester.ingest_batch([_sample_trace("t9")])
        assert stats["error_count"] == 1
        assert "t9" in stats["errors"][0]

    async def test_search_unexpected_error_propagates(self) -> None:
        ingester = _make_ingester()
        embedder = _attach_embedder(ingester)
        embedder.encode.side_effect = NameError("bug")
        with pytest.raises(NameError):
            await ingester.search_traces("query")

    async def test_get_trace_duckdb_short_row_returns_none(self) -> None:
        ingester = _make_ingester()
        hot = MagicMock()
        hot.conn.execute.return_value.fetchall.return_value = [("only-one-column",)]
        ingester._hot_store = hot
        assert await ingester._get_trace_duckdb("t") is None

    async def test_get_trace_pgvector_bad_metadata_returns_none(self) -> None:
        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        # Metadata that decodes to a list has no ``.get``.
        adapter.get = AsyncMock(return_value=[{"id": "t", "metadata": "[1, 2]"}])
        ingester._pgvector_adapter = adapter
        assert await ingester._get_trace_pgvector("t") is None

    async def test_close_swallows_postgres_interface_error(self) -> None:
        from asyncpg.exceptions import InterfaceError

        ingester = _make_ingester(
            storage_type="postgresql", pgvector_dsn="postgres://x"
        )
        adapter = AsyncMock()
        adapter.cleanup = AsyncMock(side_effect=InterfaceError("pool closed"))
        ingester._pgvector_adapter = adapter
        await ingester.close()

    async def test_close_unexpected_error_propagates(self) -> None:
        ingester = _make_ingester()
        hot = AsyncMock()
        hot.close = AsyncMock(side_effect=NameError("bug"))
        ingester._hot_store = hot
        with pytest.raises(NameError):
            await ingester.close()

    async def test_turboquant_decompress_unexpected_error_propagates(self) -> None:
        ingester = _make_ingester()
        compressor = MagicMock()
        compressor.available = True
        compressor.decompress_batch.side_effect = NameError("bug")
        ingester._compressor = compressor
        ingester._embedding_cache["text"] = b"packed"
        _attach_embedder(ingester)
        with pytest.raises(NameError):
            await ingester._get_embedding("text")

    async def test_turboquant_compress_value_error_caches_raw(self) -> None:
        ingester = _make_ingester()
        compressor = MagicMock()
        compressor.available = True
        compressor.compress_batch.side_effect = ValueError("edge vector")
        ingester._compressor = compressor
        embedder = _attach_embedder(ingester)
        result = await ingester._get_embedding("text")
        assert result is embedder.encode.return_value
        assert ingester._embedding_cache["text"] is result
