"""OpenTelemetry trace ingester with dual storage support.

This module provides an OTel trace ingestion system with two storage backends:
1. DuckDB (via Akosha HotStore): Fast local development, in-memory
2. PostgreSQL + pgvector: Production persistence with HNSW indexing

Storage selection:
- Use DuckDB for: Development, testing, small datasets
- Use PostgreSQL for: Production, persistence, large datasets (>100K vectors)
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from functools import lru_cache
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, Self, runtime_checkable

from asyncpg.exceptions import InterfaceError, PostgresError
import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.clients.common_mcp_client import CommonMCPClient
from mcp_common.exceptions import MCPServerError

# Feature detection for embedding backends
# Try sentence-transformers first (best quality), then fastembed (cross-platform)
try:
    from sentence_transformers import (  # ty: ignore[import-not-found]
        SentenceTransformer,
    )

    SENTENCE_TRANSFORMERS_AVAILABLE = True
except ImportError:
    SENTENCE_TRANSFORMERS_AVAILABLE = False
    SentenceTransformer: type[Any] | None = None

try:
    from fastembed import TextEmbedding  # ty: ignore[import-not-found]

    FASTEMBED_AVAILABLE = True
except ImportError:
    FASTEMBED_AVAILABLE = False
    TextEmbedding: type[Any] | None = None

if TYPE_CHECKING:
    from oneiric.adapters.vector.hot_store import (
        HotStore,
    )  # substrate Protocol (ADR 017)

from mahavishnu.core.errors import ValidationError
from mahavishnu.ingesters.turboquant_compressor import (
    TQPackedVector,
    TurboQuantCompressor,
)

logger = logging.getLogger(__name__)

# Failures a ``CommonMCPClient.call_tool`` round trip can raise: typed MCP
# client errors (``MCPServerError`` subclasses and the transport's
# ``MCPError``), HTTP/socket failures, session-setup ``RuntimeError``,
# malformed payloads, and the ``ExceptionGroup`` anyio raises when the
# streamable-HTTP task group fails to connect.
_MCP_CALL_ERRORS: tuple[type[Exception], ...] = (
    MCPServerError,
    MCPError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
    ValueError,
    ExceptionGroup,
)

# TurboQuant is an optional third-party codec: it raises ``ImportError`` when
# absent, ``RuntimeError`` from ``compress_batch``, and value/shape errors on
# edge-case or stale (format-drifted) vectors.
_TURBOQUANT_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
)


@lru_cache(maxsize=1)
def _duckdb_errors() -> tuple[type[Exception], ...]:
    """Return DuckDB's error base, or nothing when DuckDB is not installed.

    DuckDB reaches this module only through the HotStore substrate, where it
    is an optional extra, so its exception type is resolved lazily.
    """
    try:
        import duckdb  # ty: ignore[import-not-found]
    except ImportError:
        return ()
    return (duckdb.Error,)


def _backend_errors(*extra: type[Exception]) -> tuple[type[Exception], ...]:
    """Exception types a storage backend call can raise, plus ``extra``.

    Covers the pgvector path (asyncpg ``PostgresError``/``InterfaceError``,
    adapter ``RuntimeError``/``ValueError``, connection ``OSError``) and the
    DuckDB HotStore path (``duckdb.Error``, ``RuntimeError``, ``ValueError``).
    ``extra`` adds the malformed-payload types a given call site can hit.
    """
    return (
        RuntimeError,
        OSError,
        ValueError,
        TypeError,
        PostgresError,
        InterfaceError,
        *_duckdb_errors(),
        *extra,
    )


class EmbeddingBackend(StrEnum):
    """Available embedding backends for OTel trace search."""

    AKOSHA = "akosha"  # Central embedding service via MCP
    SENTENCE_TRANSFORMERS = "sentence_transformers"
    FASTEMBED = "fastembed"
    TEXT_ONLY = "text_only"


class StorageType(StrEnum):
    """Available storage backends for OTel traces."""

    DUCKDB = "duckdb"  # Akosha HotStore (development, in-memory)
    POSTGRESQL = "postgresql"  # pgvector with HNSW (production)


@runtime_checkable
class EmbeddingModel(Protocol):
    """Protocol for embedding model backends."""

    def encode(self, text: str) -> list[float]:
        """Generate embedding for text.

        Args:
            text: Text to embed

        Returns:
            Embedding vector
        """
        ...

    @property
    def dimension(self) -> int:
        """Return embedding dimension."""
        ...


class SentenceTransformersWrapper:
    """Wrapper for sentence-transformers model."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        """Initialize sentence-transformers wrapper.

        Args:
            model_name: Model name to load
        """
        if not SENTENCE_TRANSFORMERS_AVAILABLE or SentenceTransformer is None:
            raise ImportError("sentence-transformers not available")
        self._model = SentenceTransformer(model_name)
        self._model_name = model_name
        # all-MiniLM-L6-v2 has 384 dimensions
        self._dimension = 384

    def encode(self, text: str) -> list[float]:
        """Generate embedding for text.

        Args:
            text: Text to embed

        Returns:
            Embedding vector
        """
        return self._model.encode(text, convert_to_numpy=True).tolist()

    @property
    def dimension(self) -> int:
        """Return embedding dimension."""
        return self._dimension


class FastEmbedWrapper:
    """Wrapper for fastembed model."""

    def __init__(self, model_name: str = "BAAI/bge-small-en-v1.5") -> None:
        """Initialize fastembed wrapper.

        Args:
            model_name: Model name to load
        """
        if not FASTEMBED_AVAILABLE or TextEmbedding is None:
            raise ImportError("fastembed not available")
        self._model = TextEmbedding(model_name=model_name)
        self._model_name = model_name
        # BAAI/bge-small-en-v1.5 has 384 dimensions
        self._dimension = 384

    def encode(self, text: str) -> list[float]:
        """Generate embedding for text.

        Args:
            text: Text to embed

        Returns:
            Embedding vector
        """
        # fastembed returns a generator, get first result
        embeddings = list(self._model.embed([text]))
        return embeddings[0].tolist()

    @property
    def dimension(self) -> int:
        """Return embedding dimension."""
        return self._dimension


class TextOnlyEmbedder:
    """Fallback embedder that returns zero vectors.

    Used when no embedding library is available. Semantic search will
    fall back to text-based matching in the HotStore.
    """

    def __init__(self, dimension: int = 384) -> None:
        """Initialize text-only embedder.

        Args:
            dimension: Embedding dimension (for compatibility)
        """
        self._dimension = dimension

    def encode(self, text: str) -> list[float]:
        """Return zero embedding.

        Args:
            text: Text (ignored)

        Returns:
            Zero vector of specified dimension
        """
        return [0.0] * self._dimension

    @property
    def dimension(self) -> int:
        """Return embedding dimension."""
        return self._dimension


class AkoshaEmbedder:
    """Embedder that uses Akosha MCP for centralized embedding generation.

    Routes all embedding requests through the Akosha MCP server, providing:
    - Centralized embedding service for the entire ecosystem
    - Consistent embeddings across all components
    - Multi-provider fallback (ONNX -> mock) handled by Akosha
    """

    def __init__(
        self,
        akosha_url: str = "http://localhost:8682/mcp",
        timeout: float = 30.0,
        dimension: int = 384,
    ) -> None:
        """Initialize Akosha embedder.

        Args:
            akosha_url: Akosha MCP server URL
            timeout: Request timeout in seconds
            dimension: Expected embedding dimension (default 384 for all-MiniLM-L6-v2)
        """
        self._akosha_url = akosha_url
        self._timeout = timeout
        self._dimension = dimension
        self._client: CommonMCPClient | None = None  # lazy loaded
        self._available: bool | None = None

    def _get_client(self) -> CommonMCPClient:
        """Get or create the CommonMCPClient."""
        if self._client is None:
            self._client = CommonMCPClient(
                base_url=self._akosha_url,
                timeout=self._timeout,
            )
        return self._client

    async def check_available(self) -> bool:
        """Check if Akosha MCP is available.

        Returns:
            True if Akosha embedding service is accessible
        """
        if self._available is not None:
            return self._available

        try:
            client = self._get_client()
            await client.call_tool(
                "generate_embedding",
                {"text": "test"},
            )
            self._available = True
            logger.info("akosha_embedding_service_available")
            return True
        except _MCP_CALL_ERRORS as e:  # soft-fail: mark embedder unavailable
            logger.warning(f"akosha_embedding_service_unavailable: {e}")
            self._available = False
            return False

    def encode(self, text: str) -> list[float]:
        """Generate embedding for text (synchronous wrapper).

        Note: This is a synchronous wrapper for the async implementation.
        For batch operations, use encode_batch_async directly.

        Args:
            text: Text to embed

        Returns:
            Embedding vector, or zero vector on error
        """
        import asyncio

        try:
            asyncio.get_running_loop()
            # We're in an async context, create a task
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor() as executor:
                future = executor.submit(asyncio.run, self._encode_async(text))
                return future.result()
        except RuntimeError:
            # No running loop, we can use asyncio.run
            return asyncio.run(self._encode_async(text))

    async def _encode_async(self, text: str) -> list[float]:
        """Generate embedding for text asynchronously.

        Args:
            text: Text to embed

        Returns:
            Embedding vector
        """
        try:
            client = self._get_client()
            result = await client.call_tool(
                "generate_embedding",
                {"text": text},
            )
            # CommonMCPClient surfaces the tool result payload directly.
            if isinstance(result, dict) and "embedding" in result:
                return result["embedding"]
            if isinstance(result, list):
                return result
            logger.warning(f"unexpected_akosha_response: {result}")
            return [0.0] * self._dimension

        except _MCP_CALL_ERRORS as e:  # fall back to zero-vector placeholder
            logger.error(f"akosha_embedding_failed: {e}")
            return [0.0] * self._dimension

    async def encode_batch_async(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for multiple texts.

        Args:
            texts: List of texts to embed

        Returns:
            List of embedding vectors
        """
        try:
            client = self._get_client()
            result = await client.call_tool(
                "generate_batch_embeddings",
                {"texts": texts},
            )
            if isinstance(result, dict) and isinstance(result.get("embeddings"), list):
                return result["embeddings"]
            if isinstance(result, list):
                return result
            return [[0.0] * self._dimension] * len(texts)

        except _MCP_CALL_ERRORS as e:  # fall back to zero-vector placeholders
            logger.error(f"akosha_batch_embedding_failed: {e}")
            return [[0.0] * self._dimension] * len(texts)

    @property
    def dimension(self) -> int:
        """Return embedding dimension."""
        return self._dimension

    async def close(self) -> None:
        """Close MCP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def get_available_backends() -> list[EmbeddingBackend]:
    """Get list of available embedding backends.

    Returns:
        List of available backends in preference order
    """
    backends: list[EmbeddingBackend] = []
    # Akosha is preferred as centralized embedding service
    backends.append(EmbeddingBackend.AKOSHA)
    if SENTENCE_TRANSFORMERS_AVAILABLE:
        backends.append(EmbeddingBackend.SENTENCE_TRANSFORMERS)
    if FASTEMBED_AVAILABLE:
        backends.append(EmbeddingBackend.FASTEMBED)
    backends.append(EmbeddingBackend.TEXT_ONLY)  # Always available
    return backends


def get_default_backend() -> EmbeddingBackend:
    """Get the default embedding backend based on availability.

    Akosha is preferred as the centralized embedding service for the ecosystem.

    Returns:
        Best available backend
    """
    # Prefer Akosha as centralized embedding service
    return EmbeddingBackend.AKOSHA


class OtelIngester:
    """OpenTelemetry trace ingester with dual storage support.

    Converts OTel trace data into vector format with semantic embeddings
    for efficient similarity search.

    Storage Backends:
    - DuckDB (HotStore): Fast local development, in-memory
    - PostgreSQL + pgvector: Production persistence with HNSW indexing

    Embedding Backends:
    - akosha (default, centralized service via MCP)
    - sentence-transformers (best quality, requires PyTorch)
    - fastembed (cross-platform, uses ONNX Runtime)
    - text-only (fallback, no embeddings)

    Example:
        >>> # DuckDB (development) with Akosha embeddings
        >>> ingester = OtelIngester(storage_type="duckdb")
        >>> await ingester.initialize()
        >>> await ingester.ingest_trace(trace_data)
        >>> results = await ingester.search_traces("error handling")
        >>> await ingester.close()

        >>> # PostgreSQL (production)
        >>> ingester = OtelIngester(
        ...     storage_type="postgresql",
        ...     pgvector_dsn="postgresql://user:pass@localhost/mahavishnu"
        ... )
        >>> await ingester.initialize()
    """

    def __init__(
        self,
        hot_store: HotStore | None = None,
        embedding_model: str = "all-MiniLM-L6-v2",
        cache_size: int = 1000,
        preferred_backend: EmbeddingBackend | str | None = None,
        storage_type: StorageType | str = StorageType.DUCKDB,
        pgvector_dsn: str | None = None,
        pgvector_collection: str = "otel_traces",
        akosha_url: str = "http://localhost:8682/mcp",
        turboquant_bits: int | None = None,
        duckdb_path: str = ":memory:",
        similarity_threshold: float = 0.7,
    ) -> None:
        """Initialize OTel ingester.

        Args:
            hot_store: Optional HotStore instance (creates own if None, DuckDB only)
            embedding_model: Embedding model name (backend-specific)
            cache_size: Maximum embeddings to cache in memory
            preferred_backend: Preferred embedding backend. If None, uses Akosha
                by default. Options: "akosha", "sentence_transformers", "fastembed", "text_only"
            storage_type: Storage backend type ("duckdb" or "postgresql")
            pgvector_dsn: PostgreSQL DSN for pgvector storage (required if storage_type="postgresql")
            pgvector_collection: Collection/table name for pgvector (default: "otel_traces")
            akosha_url: Akosha MCP server URL for centralized embeddings
            turboquant_bits: Enable TurboQuant in-memory cache compression (3 or 4 bits).
                Reduces the 1000-entry embedding cache from ~1.5MB to ~188KB at 4-bit.
            similarity_threshold: Default minimum similarity score for
                ``search_traces()`` when no explicit ``threshold`` is supplied.
                Callers may still override per-call.

        Raises:
            ImportError: If preferred_backend is unavailable
        """
        # Convert string to enum if needed
        if isinstance(storage_type, str):
            storage_type = StorageType(storage_type)

        self._storage_type = storage_type
        self._pgvector_dsn = pgvector_dsn
        self._pgvector_collection = pgvector_collection
        self._akosha_url = akosha_url  # Akosha MCP URL for centralized embeddings
        self._duckdb_path = (
            duckdb_path  # Path for DuckDB storage (":memory:" or file path)
        )
        self._hot_store = hot_store  # Only used for DuckDB
        self._pgvector_adapter: Any = None  # PgvectorAdapter, lazy loaded

        self._embedding_model_name = embedding_model
        self._cache_size = cache_size
        # Cache stores float32 vectors normally, or TurboQuant packed format when
        # turboquant_bits is set. _get_embedding() handles the compress/decompress
        # boundary transparently so callers always receive list[float].
        self._embedding_cache: dict[str, list[float] | TQPackedVector] = {}
        self._turboquant_bits = turboquant_bits
        self._compressor: TurboQuantCompressor | None = None
        self._default_similarity_threshold = similarity_threshold

        # Determine embedding backend
        if preferred_backend is not None:
            # Convert string to enum if needed
            if isinstance(preferred_backend, str):  # pyright: ignore[reportUnnecessaryIsInstance]
                preferred_backend = EmbeddingBackend(preferred_backend)
            self._backend = preferred_backend
        else:
            self._backend = get_default_backend()

        # Initialize embedding model lazily
        self._embedder: EmbeddingModel | None = None
        self._embedding_dimension = 384

        # Log configuration
        available = get_available_backends()
        logger.info(f"Available embedding backends: {[b.value for b in available]}")
        logger.info(f"Selected backend: {self._backend.value}")
        logger.info(f"Storage type: {self._storage_type.value}")

    @property
    def backend(self) -> EmbeddingBackend:
        """Get current embedding backend."""
        return self._backend

    @property
    def storage_type(self) -> StorageType:
        """Get current storage type."""
        return self._storage_type

    @property
    def embedding_dimension(self) -> int:
        """Get embedding dimension."""
        return self._embedding_dimension

    def _create_embedder(self) -> EmbeddingModel:
        """Create embedding model based on selected backend.

        Returns:
            Embedding model instance

        Raises:
            ImportError: If selected backend is unavailable
        """
        if self._backend == EmbeddingBackend.AKOSHA:
            logger.info(
                f"Using Akosha centralized embedding service: {self._akosha_url}"
            )
            return AkoshaEmbedder(akosha_url=self._akosha_url)

        elif self._backend == EmbeddingBackend.SENTENCE_TRANSFORMERS:
            if not SENTENCE_TRANSFORMERS_AVAILABLE:
                raise ImportError(
                    "sentence-transformers is not available. "
                    "Install with: pip install sentence-transformers"
                )
            logger.info(
                f"Loading sentence-transformers model: {self._embedding_model_name}"
            )
            return SentenceTransformersWrapper(self._embedding_model_name)

        elif self._backend == EmbeddingBackend.FASTEMBED:
            if not FASTEMBED_AVAILABLE:
                raise ImportError(
                    "fastembed is not available. Install with: pip install fastembed"
                )
            # Map sentence-transformers model names to fastembed equivalents
            fastembed_model = self._map_to_fastembed_model(self._embedding_model_name)
            logger.info(f"Loading fastembed model: {fastembed_model}")
            return FastEmbedWrapper(fastembed_model)

        else:  # TEXT_ONLY
            logger.warning(
                "Using text-only mode. Semantic search will be degraded. "
                "Install sentence-transformers or fastembed for full functionality."
            )
            return TextOnlyEmbedder()

    def _map_to_fastembed_model(self, model_name: str) -> str:
        """Map sentence-transformers model names to fastembed equivalents.

        Args:
            model_name: Sentence-transformers model name

        Returns:
            Fastembed-compatible model name
        """
        # Common mappings
        model_map = {
            "all-MiniLM-L6-v2": "BAAI/bge-small-en-v1.5",
            "all-mpnet-base-v2": "BAAI/bge-base-en-v1.5",
            "paraphrase-MiniLM-L6-v2": "BAAI/bge-small-en-v1.5",
        }
        return model_map.get(model_name, "BAAI/bge-small-en-v1.5")

    async def initialize(self) -> None:
        """Initialize ingester and storage backend.

        Creates storage backend (HotStore or pgvector) if not provided,
        loads embedding model, and initializes database schema.

        Raises:
            RuntimeError: If initialization fails
            ValueError: If PostgreSQL storage is selected but no DSN provided
        """
        try:
            # Initialize storage backend
            if self._storage_type == StorageType.POSTGRESQL:
                await self._initialize_pgvector()
            else:
                await self._initialize_duckdb()

            # Initialize embedding model
            if self._embedder is None:
                try:
                    self._embedder = self._create_embedder()
                    self._embedding_dimension = self._embedder.dimension
                    logger.info(
                        f"Embedding model loaded successfully "
                        f"(backend={self._backend.value}, dim={self._embedding_dimension})"
                    )
                except ImportError as e:
                    # Try fallback backends
                    logger.warning(f"Failed to load {self._backend.value}: {e}")
                    self._embedder = self._try_fallback_backends()
                    if self._embedder is not None:
                        self._embedding_dimension = self._embedder.dimension
                        logger.info(
                            f"Using fallback embedding backend: {self._backend.value}"
                        )

            # Initialize TurboQuant cache compressor if requested
            if self._turboquant_bits is not None and self._compressor is None:
                self._compressor = TurboQuantCompressor(
                    dimension=self._embedding_dimension,
                    bits=self._turboquant_bits,
                )
                if self._compressor.available:
                    savings = self._compressor.estimate_savings(self._cache_size)
                    logger.info(
                        f"TurboQuant cache compression enabled "
                        f"(bits={self._turboquant_bits}, "
                        f"cache RAM: {savings['uncompressed_kb']:.0f}KB → "
                        f"{savings['compressed_kb']:.0f}KB)"
                    )
                else:
                    logger.warning(
                        "TurboQuant requested but turboquant-pro not installed. "
                        "Install with: uv pip install turboquant-pro"
                    )

            logger.info(
                f"OTel ingester initialized (storage={self._storage_type.value})"
            )

        except Exception as e:  # init wraps backend/storage setup; reraise as RuntimeError to surface real cause
            logger.error(f"Failed to initialize OTel ingester: {e}")
            raise RuntimeError(f"OTel ingester initialization failed: {e}") from e

    async def _initialize_duckdb(self) -> None:
        """Initialize DuckDB (HotStore) storage backend."""
        if self._hot_store is None:
            from oneiric.adapters.vector.duckdb_hot_store import DuckdbHotStore

            self._hot_store = DuckdbHotStore(database_path=self._duckdb_path)
            await self._hot_store.initialize()
        logger.info(f"DuckDB (HotStore) storage initialized (path={self._duckdb_path})")

    async def _initialize_pgvector(self) -> None:
        """Initialize PostgreSQL + pgvector storage backend."""
        if not self._pgvector_dsn:
            raise ValueError(
                "pgvector_dsn is required when storage_type='postgresql'. "
                "Set the MAHAVISHNU_OTEL_STORAGE__CONNECTION_STRING environment variable."
            )

        from mahavishnu.adapters.pgvector_adapter import (
            PgvectorAdapter,
            PgvectorSettings,
        )

        settings = PgvectorSettings(
            dsn=self._pgvector_dsn,
            ensure_extension=True,
        )
        self._pgvector_adapter = PgvectorAdapter(settings)
        await self._pgvector_adapter.init()

        # Ensure collection exists with correct dimension
        await self._pgvector_adapter.create_collection(
            name=self._pgvector_collection,
            dimension=self._embedding_dimension,
            distance_metric="cosine",
        )
        logger.info(
            f"PostgreSQL + pgvector storage initialized (collection={self._pgvector_collection})"
        )

    def _try_fallback_backends(self) -> EmbeddingModel | None:
        """Try fallback embedding backends.

        Returns:
            Embedding model or None if all backends fail
        """
        # Try backends in order of preference (Akosha first for centralized service)
        for backend in [
            EmbeddingBackend.AKOSHA,
            EmbeddingBackend.SENTENCE_TRANSFORMERS,
            EmbeddingBackend.FASTEMBED,
            EmbeddingBackend.TEXT_ONLY,
        ]:
            if backend == self._backend:
                continue  # Skip already tried backend

            try:
                self._backend = backend
                embedder = self._create_embedder()
                logger.info(
                    f"Successfully initialized fallback backend: {backend.value}"
                )
                return embedder
            except (ImportError, OSError, RuntimeError, ValueError) as e:
                # Missing library or model load failure; try the next fallback.
                logger.debug(f"Fallback backend {backend.value} unavailable: {e}")
                continue

        # This should never happen since TEXT_ONLY always works
        logger.error("All embedding backends failed, using text-only")
        self._backend = EmbeddingBackend.TEXT_ONLY
        return TextOnlyEmbedder()

    async def ingest_trace(self, trace_data: dict[str, Any]) -> None:
        """Ingest a single OTel trace into storage backend.

        Args:
            trace_data: OpenTelemetry trace data dictionary

        Raises:
            ValidationError: If trace data is invalid
            RuntimeError: If storage backend is not initialized

        Trace Data Format:
            {
                "trace_id": "1234...",
                "spans": [
                    {
                        "name": "span_name",
                        "start_time": "2024-01-01T00:00:00Z",
                        "attributes": {"service.name": "claude", ...}
                    },
                    ...
                ]
            }
        """
        # Route to appropriate storage backend
        if self._storage_type == StorageType.POSTGRESQL:
            await self._ingest_trace_pgvector(trace_data)
        else:
            await self._ingest_trace_duckdb(trace_data)

    async def _ingest_trace_duckdb(self, trace_data: dict[str, Any]) -> None:
        """Ingest trace into DuckDB (HotStore)."""
        if not self._hot_store:
            raise RuntimeError("HotStore not initialized. Call initialize() first.")

        try:
            # Validate required fields
            trace_id = trace_data.get("trace_id")
            if not trace_id:
                raise ValidationError("trace_data missing required field: trace_id")

            spans = trace_data.get("spans", [])
            if not spans:
                logger.warning(f"Trace {trace_id} has no spans, skipping")
                return

            # Extract system_id from service.name attribute
            system_id = self._extract_system_id(spans)

            # Build content from span names
            content = self._build_content(spans)

            # Generate embedding (cached)
            embedding = await self._get_embedding(content)

            # Extract timestamp from first span
            timestamp = self._extract_timestamp(spans)

            # Store all attributes as metadata
            metadata = {
                "trace_id": trace_id,
                "span_count": len(spans),
                "attributes": self._extract_attributes(spans),
            }

            # Create HotRecord
            from akosha.models import HotRecord  # ty: ignore[import-not-found]

            record = HotRecord(
                system_id=system_id,
                conversation_id=trace_id,
                content=content,
                embedding=embedding,
                timestamp=timestamp,
                metadata=metadata,
            )

            # Insert into HotStore
            await self._hot_store.insert(record)
            logger.debug(f"Ingested trace {trace_id} with {len(spans)} spans")

        except ValidationError:
            raise
        except _backend_errors(AttributeError, KeyError, ImportError) as e:
            # Per-trace soft-fail: malformed spans or a backend failure on one
            # trace must not abort the batch.
            logger.error(
                f"Failed to ingest trace {trace_data.get('trace_id', 'unknown')}: {e}"
            )
            # Don't fail - log and continue for other traces

    async def _ingest_trace_pgvector(self, trace_data: dict[str, Any]) -> None:
        """Ingest trace into PostgreSQL + pgvector."""
        if not self._pgvector_adapter:
            raise RuntimeError(
                "pgvector adapter not initialized. Call initialize() first."
            )

        try:
            # Validate required fields
            trace_id = trace_data.get("trace_id")
            if not trace_id:
                raise ValidationError("trace_data missing required field: trace_id")

            spans = trace_data.get("spans", [])
            if not spans:
                logger.warning(f"Trace {trace_id} has no spans, skipping")
                return

            # Extract system_id from service.name attribute
            system_id = self._extract_system_id(spans)

            # Build content from span names
            content = self._build_content(spans)

            # Generate embedding (cached)
            embedding = await self._get_embedding(content)

            # Extract timestamp from first span
            timestamp = self._extract_timestamp(spans)

            # Store all attributes as metadata
            metadata = {
                "trace_id": trace_id,
                "system_id": system_id,
                "span_count": len(spans),
                "attributes": self._extract_attributes(spans),
                "content": content,
                "timestamp": timestamp.isoformat(),
            }

            # Insert into pgvector
            await self._pgvector_adapter.upsert(
                collection=self._pgvector_collection,
                documents=[
                    {
                        "id": trace_id,
                        "vector": embedding,
                        "metadata": metadata,
                    }
                ],
            )
            logger.debug(
                f"Ingested trace {trace_id} with {len(spans)} spans into pgvector"
            )

        except ValidationError:
            raise
        except _backend_errors(AttributeError, KeyError, ImportError) as e:
            # Per-trace soft-fail: malformed spans or a backend failure on one
            # trace must not abort the batch.
            logger.error(
                f"Failed to ingest trace {trace_data.get('trace_id', 'unknown')}: {e}"
            )

    async def ingest_batch(self, traces: list[dict[str, Any]]) -> dict[str, Any]:
        """Ingest multiple OTel traces in batch.

        Args:
            traces: List of OTel trace data dictionaries

        Returns:
            Dictionary with ingestion statistics:
                {
                    "success_count": int,
                    "error_count": int,
                    "errors": list[str]
                }
        """
        success_count = 0
        error_count = 0
        errors: list[str] = []

        for trace in traces:
            try:
                await self.ingest_trace(trace)
                success_count += 1
            except (ValidationError, RuntimeError) as e:
                # Invalid trace or uninitialised backend; the caller inspects
                # the returned errors list.
                error_count += 1
                error_msg = f"Trace {trace.get('trace_id', 'unknown')}: {e}"
                errors.append(error_msg)
                logger.warning(error_msg)

        logger.info(
            f"Batch ingestion complete: {success_count} success, {error_count} errors"
        )

        return {
            "success_count": success_count,
            "error_count": error_count,
            "errors": errors,
        }

    async def search_traces(
        self,
        query: str,
        limit: int = 10,
        system_id: str | None = None,
        threshold: float = 0.7,
    ) -> list[dict[str, Any]]:
        """Search traces by semantic similarity.

        Args:
            query: Search query text
            limit: Maximum results to return
            system_id: Optional system filter (e.g., "claude", "qwen")
            threshold: Minimum similarity score (0.0-1.0)

        Returns:
            List of matching traces with similarity scores:
                [
                    {
                        "conversation_id": "...",
                        "content": "...",
                        "timestamp": "...",
                        "metadata": {...},
                        "similarity": 0.92
                    },
                    ...
                ]
        """
        if not self._embedder:
            raise RuntimeError("Embedding model not loaded. Call initialize() first.")

        try:
            # Generate query embedding
            query_embedding = self._embedder.encode(query)

            # Route to appropriate storage backend
            if self._storage_type == StorageType.POSTGRESQL:
                results = await self._search_pgvector(
                    query_embedding, limit, system_id, threshold
                )
            else:
                results = await self._search_duckdb(
                    query_embedding, limit, system_id, threshold
                )

            logger.info(f"Search for '{query}' returned {len(results)} results")
            return results

        except _backend_errors(AttributeError, KeyError) as e:
            # Search soft-fails; downstream callers handle empty results.
            logger.error(f"Search failed for query '{query}': {e}")
            return []

    async def _search_duckdb(
        self,
        query_embedding: list[float],
        limit: int,
        system_id: str | None,
        threshold: float,
    ) -> list[dict[str, Any]]:
        """Search DuckDB (HotStore) backend."""
        if not self._hot_store:
            raise RuntimeError("HotStore not initialized. Call initialize() first.")

        return await self._hot_store.search_similar(
            query_embedding=query_embedding,
            system_id=system_id,
            limit=limit,
            threshold=threshold,
        )

    async def _search_pgvector(
        self,
        query_embedding: list[float],
        limit: int,
        system_id: str | None,
        threshold: float,
    ) -> list[dict[str, Any]]:
        """Search PostgreSQL + pgvector backend."""
        if not self._pgvector_adapter:
            raise RuntimeError(
                "pgvector adapter not initialized. Call initialize() first."
            )

        # Build filter expression
        filter_expr = None
        if system_id:
            filter_expr = {"system_id": system_id}

        # Search with HNSW index
        results = await self._pgvector_adapter.search(
            collection=self._pgvector_collection,
            query_vector=query_embedding,
            limit=limit,
            filter_expr=filter_expr,
            include_vectors=False,
        )

        # Filter by threshold and format results
        formatted = []
        for result in results:
            # Convert distance to similarity (cosine distance = 1 - similarity)
            similarity = 1 - result["score"]
            if similarity >= threshold:
                metadata = result["metadata"]
                # The adapter decodes JSONB; stay defensive for other adapters
                if isinstance(metadata, str):
                    import json

                    metadata = json.loads(metadata) if metadata else {}

                formatted.append(
                    {
                        "conversation_id": result["id"],
                        "content": metadata.get("content", ""),
                        "timestamp": metadata.get("timestamp", ""),
                        "metadata": metadata,
                        "similarity": similarity,
                    }
                )

        return formatted

    async def get_trace_by_id(self, trace_id: str) -> dict[str, Any] | None:
        """Retrieve specific trace by ID.

        Args:
            trace_id: OpenTelemetry trace ID

        Returns:
            Trace data dictionary or None if not found
        """
        if self._storage_type == StorageType.POSTGRESQL:
            return await self._get_trace_pgvector(trace_id)
        else:
            return await self._get_trace_duckdb(trace_id)

    async def _get_trace_duckdb(self, trace_id: str) -> dict[str, Any] | None:
        """Get trace from DuckDB backend.

        Uses direct SQL by conversation_id to avoid zero-vector search issues.
        """
        if not self._hot_store:
            raise RuntimeError("HotStore not initialized. Call initialize() first.")

        conn = self._hot_store.conn
        if conn is None:
            raise RuntimeError("HotStore connection not initialized")

        try:
            # Direct SQL query by conversation_id (avoids zero-vector similarity issues)
            rows = conn.execute(
                """
                SELECT system_id, conversation_id, content, timestamp, metadata
                FROM conversations
                WHERE conversation_id = ?
                LIMIT 1
                """,
                [trace_id],
            ).fetchall()

            if not rows:
                logger.debug(f"Trace {trace_id} not found")
                return None

            r = rows[0]
            metadata = r[4]
            # Parse JSON string if metadata is stored as string
            if isinstance(metadata, str):
                import json

                metadata = json.loads(metadata)

            return {
                "system_id": r[0],
                "conversation_id": r[1],
                "content": r[2],
                "timestamp": r[3],
                "metadata": metadata,
            }

        except _backend_errors(IndexError) as e:
            # Read path returns None on a backend failure; the caller handles it.
            logger.error(f"Failed to get trace {trace_id}: {e}")
            return None

    async def _get_trace_pgvector(self, trace_id: str) -> dict[str, Any] | None:
        """Get trace from PostgreSQL + pgvector backend."""
        if not self._pgvector_adapter:
            raise RuntimeError(
                "pgvector adapter not initialized. Call initialize() first."
            )

        try:
            results = await self._pgvector_adapter.get(
                collection=self._pgvector_collection,
                ids=[trace_id],
                include_vectors=False,
            )

            if results:
                result = results[0]
                metadata = result["metadata"]
                # Parse JSON string if metadata is stored as string
                if isinstance(metadata, str):
                    import json

                    metadata = json.loads(metadata)

                return {
                    "conversation_id": result["id"],
                    "content": metadata.get("content", ""),
                    "timestamp": metadata.get("timestamp", ""),
                    "metadata": metadata,
                }

            logger.debug(f"Trace {trace_id} not found")
            return None

        except _backend_errors(AttributeError, KeyError) as e:
            # Read path returns None on a backend failure; the caller handles it.
            logger.error(f"Failed to get trace {trace_id}: {e}")
            return None

    async def close(self) -> None:
        """Close ingester and cleanup resources.

        Closes storage backend connections and clears embedding cache.
        """
        try:
            if self._storage_type == StorageType.POSTGRESQL:
                if self._pgvector_adapter:
                    await self._pgvector_adapter.cleanup()
            else:
                if self._hot_store:
                    await self._hot_store.close()

            self._embedding_cache.clear()
            logger.info(f"OTel ingester closed (storage={self._storage_type.value})")

        except _backend_errors() as e:  # cleanup must not raise; log and continue
            logger.error(f"Error closing OTel ingester: {e}")

    async def _get_embedding(self, content: str) -> list[float]:
        """Generate embedding for content with caching.

        When TurboQuant is enabled, cache entries are stored in compressed
        packed format to reduce RAM, and decompressed transparently on retrieval.

        Args:
            content: Text content to embed

        Returns:
            Float32 embedding vector (always decompressed before returning)

        Raises:
            RuntimeError: If embedding model is not loaded or embedding fails.
                Callers (_ingest_trace_duckdb/_ingest_trace_pgvector) absorb
                per-trace failures — do not return zero vectors here.
        """
        # Check cache — decompress if TurboQuant is active
        if content in self._embedding_cache:
            cached = self._embedding_cache[content]
            if self._compressor and self._compressor.available:
                try:
                    return self._compressor.decompress_batch([cached])[0]
                except _TURBOQUANT_ERRORS as e:  # format drift: evict, re-embed
                    # Cache entry is corrupt (e.g. bit-width changed after restart).
                    # Evict it and fall through to re-generate a fresh embedding.
                    logger.warning(
                        f"turboquant_decompress_failed, evicting corrupt cache entry: {e}"
                    )
                    del self._embedding_cache[content]
            else:
                return cached

        if not self._embedder:
            raise RuntimeError("Embedding model not loaded")

        # Generate embedding — let exceptions propagate to the per-trace handler.
        embedding = self._embedder.encode(content)

        # Evict oldest entry when cache is full (FIFO)
        if len(self._embedding_cache) >= self._cache_size:
            oldest_key = next(iter(self._embedding_cache))
            del self._embedding_cache[oldest_key]

        # Store compressed when TurboQuant is active, raw otherwise
        if self._compressor and self._compressor.available:
            try:
                self._embedding_cache[content] = self._compressor.compress_batch(
                    [embedding]
                )[0]
            except _TURBOQUANT_ERRORS as e:  # edge vector: cache raw instead
                logger.warning(f"turboquant_compress_failed, caching raw: {e}")
                self._embedding_cache[content] = embedding
        else:
            self._embedding_cache[content] = embedding

        return embedding

    def _extract_system_id(self, spans: list[dict[str, Any]]) -> str:
        """Extract system_id from span attributes.

        Args:
            spans: List of span dictionaries

        Returns:
            System ID (e.g., "claude", "qwen", "unknown")
        """
        for span in spans:
            attributes = span.get("attributes", {})
            service_name = attributes.get("service.name")
            if service_name:
                # Map common service names to system IDs
                if "claude" in service_name.lower():
                    return "claude"
                elif "qwen" in service_name.lower():
                    return "qwen"
                else:
                    return service_name

        return "unknown"

    def _build_content(self, spans: list[dict[str, Any]]) -> str:
        """Build searchable content from span names.

        Args:
            spans: List of span dictionaries

        Returns:
            Concatenated span names as searchable text
        """
        parts = []
        for span in spans:
            name = span.get("name", "")
            if name:
                parts.append(name)

        return " | ".join(parts) if parts else "Empty trace"

    def _extract_timestamp(self, spans: list[dict[str, Any]]) -> datetime:
        """Extract timestamp from first span.

        Normalises the result to naive UTC so the downstream
        ``HotStore.insert`` sees the same value regardless of whether
        the upstream OTel span carried a tz-aware ISO string or no tz
        at all. DuckDB ``TIMESTAMP`` stores naive wall-clock values;
        passing tz-aware datetimes through this path would otherwise
        let the session-tz bind shift the value on insert.

        Args:
            spans: List of span dictionaries

        Returns:
            Naive UTC datetime (tzinfo is None).
        """
        if not spans:
            return datetime.now(UTC).replace(tzinfo=None)

        first_span = spans[0]
        start_time = first_span.get("start_time")

        parsed: datetime | None = None
        if start_time:
            try:
                # Parse ISO 8601 timestamp
                if isinstance(start_time, str):
                    parsed = datetime.fromisoformat(start_time)
                elif isinstance(start_time, int):
                    # Unix timestamp (nanoseconds)
                    parsed = datetime.fromtimestamp(start_time / 1_000_000_000, tz=UTC)
            except (ValueError, TypeError, OverflowError, OSError) as e:
                logger.warning(f"Failed to parse timestamp {start_time}: {e}")

        if parsed is None:
            return datetime.now(UTC).replace(tzinfo=None)

        # Normalise to naive UTC. If the parsed value is tz-aware,
        # convert to UTC first; otherwise it's already naive and we
        # trust it as UTC (matching what HotStore columns expect).
        if parsed.tzinfo is not None:
            return parsed.astimezone(UTC).replace(tzinfo=None)
        return parsed

    def _extract_attributes(self, spans: list[dict[str, Any]]) -> dict[str, Any]:
        """Extract all attributes from spans.

        Args:
            spans: List of span dictionaries

        Returns:
            Dictionary of all attributes
        """
        all_attributes: dict[str, Any] = {}

        for span in spans:
            attributes = span.get("attributes", {})
            all_attributes.update(attributes)

        return all_attributes

    async def __aenter__(self) -> Self:
        """Async context manager entry.

        Returns:
            Initialized OtelIngester instance
        """
        await self.initialize()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """Async context manager exit.

        Args:
            exc_type: Exception type if an exception was raised
            exc_val: Exception value if an exception was raised
            exc_tb: Exception traceback if an exception was raised
        """
        await self.close()


# Factory function for convenient instantiation
async def create_otel_ingester(
    hot_store_path: str = ":memory:",
    embedding_model: str = "all-MiniLM-L6-v2",
    cache_size: int = 1000,
    preferred_backend: EmbeddingBackend | str | None = None,
    storage_type: StorageType | str | None = None,
    pgvector_dsn: str | None = None,
    pgvector_collection: str = "otel_traces",
    akosha_url: str = "http://localhost:8682/mcp",
    turboquant_bits: int | None = None,
) -> OtelIngester:
    """Create and initialize OTel ingester.

    Args:
        hot_store_path: DuckDB database path (":memory:" for in-memory)
        embedding_model: Embedding model name
        cache_size: Maximum embeddings to cache in memory
        preferred_backend: Preferred embedding backend (uses Akosha by default)
        storage_type: Storage backend ("duckdb" or "postgresql")
        pgvector_dsn: PostgreSQL DSN (required if storage_type="postgresql")
        pgvector_collection: pgvector collection name (default: "otel_traces")
        akosha_url: Akosha MCP server URL for centralized embeddings
        turboquant_bits: Enable TurboQuant in-memory cache compression (3 or 4 bits).
            Defaults to None (disabled) so the factory stays config-agnostic.
            When called via MCP tools, ``app.config.otel_ingester.turboquant_bits``
            (YAML default: 4) is threaded in automatically.

    Returns:
        Initialized OtelIngester instance

    Example:
        >>> # DuckDB (development) with TurboQuant cache compression
        >>> ingester = await create_otel_ingester(turboquant_bits=4)
        >>> await ingester.ingest_trace(trace_data)
        >>> await ingester.close()

        >>> # PostgreSQL (production) with compressed embedding cache
        >>> ingester = await create_otel_ingester(
        ...     storage_type="postgresql",
        ...     pgvector_dsn="postgresql://user:pass@localhost/mahavishnu",
        ...     turboquant_bits=4,
        ... )
    """
    import os

    # Phase 1.1b + 2026-09-29: layered resolution for backend selection.
    # Precedence (highest wins):
    #   1. Explicit factory arg (pgvector_dsn / storage_type parameter)
    #   2. MahavishnuSettings.otel_ingester via Oneiric XDG loader
    #      (~/.config/mahavishnu/local.yaml under otel_ingester.{pg_url,storage_type})
    #   3. MAHAVISHNU__OTEL_INGESTER__STORAGE__{TYPE,PG_URL} env vars
    #      (legacy Oneiric convention; preserved for callers not yet migrated)
    #
    # NOTE: the legacy env-var names use a 3-segment path that doesn't
    # match the flat field layout (``otel_ingester.storage_type`` is a
    # leaf on ``OTelIngesterConfig``, not ``otel_ingester.storage.type``).
    # pydantic-settings' ``env_nested_delimiter="__"`` maps
    # ``MAHAVISHNU__OTEL_INGESTER__STORAGE__TYPE`` to
    # ``otel_ingester.storage.type`` — wrong shape. We bridge by reading
    # the legacy env var directly via os.getenv here and treating it as
    # a leaf-level value, then checking get_settings() first (the
    # XDG/Oneiric path produces correctly-shaped data).
    _env_storage_type = os.getenv("MAHAVISHNU__OTEL_INGESTER__STORAGE__TYPE", "")
    _env_pg_url = os.getenv("MAHAVISHNU__OTEL_INGESTER__STORAGE__PG_URL", "")

    # Oneiric XDG-aware settings path. Lazy import keeps module-load time
    # clean and avoids cycles when the OTel ingester is loaded before
    # mahavishnu.core.bootstrap has finished wiring the config cache.
    _settings_pg_url: str | None = None
    _settings_storage_type: str | None = None
    try:
        from mahavishnu.core.config import get_settings

        _settings = get_settings()
        _settings_pg_url = _settings.otel_ingester.pg_url
        _settings_storage_type = _settings.otel_ingester.storage_type
    except (
        Exception
    ):  # settings load may fail at import/test time; fall back to env-var path
        # Settings unavailable (early import, test setup without fixtures, etc.)
        # — fall through to env-var path; factory still works.
        logger.exception("settings_unavailable_falling_back_to_env")

    # Apply layered overrides. Explicit args > env vars > XDG > defaults.
    # We use ``None`` as the "unset" sentinel so an explicit
    # ``storage_type="duckdb"`` factory call isn't silently overridden
    # by an XDG-local.yaml that also says postgresql (the user's
    # explicit factory arg should win over XDG defaults). Layered
    # resolution only applies when the caller left storage_type unset.
    if storage_type is None:
        for candidate in (_env_storage_type, _settings_storage_type):
            if not candidate:
                continue
            try:
                storage_type = StorageType(candidate)
                break
            except ValueError:
                continue
        if storage_type is None:
            storage_type = StorageType.DUCKDB

    if pgvector_dsn is None:
        if _env_pg_url:
            pgvector_dsn = _env_pg_url
        elif _settings_pg_url:
            pgvector_dsn = _settings_pg_url

    # Convert string to enum if needed
    if isinstance(storage_type, str):
        storage_type = StorageType(storage_type)

    # Resolve hot_store_path: None means use XDG user data dir
    _resolved_path: str
    if hot_store_path is None:
        import platformdirs

        _resolved_path = str(
            platformdirs.user_data_path("mahavishnu") / "mahavishnu_otel.duckdb"
        )
    elif hot_store_path == ":memory:":
        _resolved_path = ":memory:"
    else:
        _resolved_path = str(Path(hot_store_path).expanduser())

    ingester = OtelIngester(
        embedding_model=embedding_model,
        cache_size=cache_size,
        preferred_backend=preferred_backend,
        storage_type=storage_type,
        pgvector_dsn=pgvector_dsn,
        pgvector_collection=pgvector_collection,
        akosha_url=akosha_url,
        turboquant_bits=turboquant_bits,
        duckdb_path=_resolved_path,
    )

    # For DuckDB, create HotStore if path provided
    if storage_type == StorageType.DUCKDB and hot_store_path != ":memory:":
        from oneiric.adapters.vector.duckdb_hot_store import DuckdbHotStore

        hot_store = DuckdbHotStore(database_path=hot_store_path)
        await hot_store.initialize()
        ingester._hot_store = hot_store

    await ingester.initialize()

    return ingester
