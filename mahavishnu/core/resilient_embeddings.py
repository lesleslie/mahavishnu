"""Resilient embedding client with multi-tier fallback support.

This module provides a fault-tolerant embedding client that addresses:
- F1: Fallback strategy when Akosha MCP is unavailable
- F4: Dimension mismatch risk when fallback providers differ

Architecture:
    ┌─────────────────────────────────────────────────────────────┐
    │                 ResilientEmbeddingClient                    │
    ├─────────────────────────────────────────────────────────────┤
    │  Tier 1: Akosha MCP (primary)                              │
    │  - Circuit breaker protection                              │
    │  - Timeout: 5s                                             │
    ├─────────────────────────────────────────────────────────────┤
    │  Tier 2: Local EmbeddingService (fallback)                 │
    │  - FastEmbed/OpenAI                                         │
    │  - Dimension validated against standard                    │
    ├─────────────────────────────────────────────────────────────┤
    │  Tier 3: EmbeddingCache (LRU lookup)                       │
    │  - Versioned cache keys                                    │
    │  - May return stale results                                │
    ├─────────────────────────────────────────────────────────────┤
    │  Failure: typed error (no mock tier)                       │
    │  - EmbeddingUnavailableError when every source fails       │
    │  - EmbeddingDimensionError on a width mismatch             │
    └─────────────────────────────────────────────────────────────┘

Usage:
    from mahavishnu.core.resilient_embeddings import ResilientEmbeddingClient

    client = ResilientEmbeddingClient()
    embedding = await client.generate_embedding("hello world")
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import logging
import time
from typing import TYPE_CHECKING, Any

import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.clients.common_mcp_client import CommonMCPClient
from mcp_common.exceptions import MCPServerError

from mahavishnu.core.mcp_result import unwrap_call_tool_result

if TYPE_CHECKING:
    from mahavishnu.core.embedding_cache import EmbeddingCache
    from mahavishnu.core.embeddings import EmbeddingService

logger = logging.getLogger(__name__)

# Ecosystem standard embedding dimension: the fleet index width
# (``text-embedding-3-large`` requested with ``dimensions: 1024``).
STANDARD_EMBEDDING_DIMENSION = 1024

# HTTP failures shared by every httpx-backed boundary: transport errors and
# malformed URLs (``InvalidURL`` is not an ``HTTPError`` subclass).
_HTTPX_ERRORS: tuple[type[Exception], ...] = (httpx.HTTPError, httpx.InvalidURL)

# Failures a ``CommonMCPClient.call_tool`` round trip can raise: typed MCP
# client errors (``MCPServerError`` subclasses and the transport's
# ``MCPError``), HTTP/URL/socket failures, session-setup ``RuntimeError``,
# malformed payloads, and the ``ExceptionGroup`` anyio raises when the
# streamable-HTTP task group fails to connect.
_MCP_CALL_ERRORS: tuple[type[Exception], ...] = (
    MCPServerError,
    MCPError,
    *_HTTPX_ERRORS,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    ExceptionGroup,
)

# Failures of a pure cache lookup outside the L2 errors ``EmbeddingCache``
# already handles internally.
_CACHE_LOOKUP_ERRORS: tuple[type[Exception], ...] = (
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
)


def _local_embedding_errors() -> tuple[type[Exception], ...]:
    """Concrete errors a local ``EmbeddingService.embed`` call can raise.

    ``EmbeddingService.embed`` wraps the provider chain's
    ``RuntimeError``/``OSError``/``ValueError`` in ``EmbeddingServiceError``
    but lets the underlying oneiric ``httpx2`` failures through unwrapped
    (``HTTPStatusError``/``ConnectError``/``ReadError`` and malformed-URL
    ``InvalidURL``); a malformed result shape surfaces as ``TypeError``/
    ``LookupError``/``AttributeError``, and the lazy ``model2vec`` import
    raises ``ImportError``. The import is deferred so the heavy
    numpy/oneiric stack is only touched on the error path.
    """
    try:
        from mahavishnu.core.embeddings import EmbeddingServiceError
    except ImportError:  # pragma: no cover - embeddings stack absent
        return (
            *_HTTPX_ERRORS,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            LookupError,
            AttributeError,
            ImportError,
        )
    return (
        EmbeddingServiceError,
        *_HTTPX_ERRORS,
        OSError,
        RuntimeError,
        ValueError,
        TypeError,
        LookupError,
        AttributeError,
        ImportError,
    )


class EmbeddingSourceError(RuntimeError):
    """Base error for failures that leave no usable embedding.

    There is no mock fallback: callers must handle the failure explicitly
    rather than silently accepting a non-semantic vector.

    Derives from ``RuntimeError`` for compatibility with the module's existing
    error contract; subclasses are raised outside the broad tuple ``except``
    clauses and must remain outside them.
    """


class EmbeddingUnavailableError(EmbeddingSourceError):
    """Raised when every real embedding source fails to produce a vector."""


class EmbeddingDimensionError(EmbeddingSourceError):
    """Raised when a source returns a vector of the wrong width."""


class EmbeddingSource(Enum):
    """Source of generated embedding."""

    AKOSHA_MCP = "akosha_mcp"
    LOCAL_SERVICE = "local_service"
    CACHE = "cache"


@dataclass
class ResilientEmbeddingResult:
    """Result from resilient embedding generation.

    Attributes:
        embedding: The embedding vector
        source: Where the embedding came from
        dimension: Embedding dimension
        latency_ms: Generation latency in milliseconds
        cached: Whether result was from cache
    """

    embedding: list[float]
    source: EmbeddingSource
    dimension: int
    latency_ms: float
    cached: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary."""
        return {
            "embedding_dim": self.dimension,
            "source": self.source.value,
            "latency_ms": round(self.latency_ms, 2),
            "cached": self.cached,
        }


class CircuitBreaker:
    """Circuit breaker for protecting external services."""

    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout: float = 60.0,
    ) -> None:
        """Initialize circuit breaker.

        Args:
            failure_threshold: Failures before opening circuit
            recovery_timeout: Seconds before attempting recovery
        """
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.failure_count = 0
        self.last_failure_time = 0.0
        self._is_open = False

    def can_execute(self) -> bool:
        """Check if requests should be allowed."""
        if not self._is_open:
            return True

        # Check if recovery timeout has elapsed
        elapsed = time.monotonic() - self.last_failure_time
        if elapsed >= self.recovery_timeout:
            logger.info("circuit_breaker_recovery_attempt")
            return True  # Allow one request to test recovery

        return False

    def record_success(self) -> None:
        """Record successful operation."""
        self.failure_count = 0
        self._is_open = False

    def record_failure(self) -> None:
        """Record failed operation."""
        self.failure_count += 1
        self.last_failure_time = time.monotonic()

        if self.failure_count >= self.failure_threshold:
            self._is_open = True
            logger.warning(f"circuit_breaker_opened: {self.failure_count} failures")

    @property
    def is_open(self) -> bool:
        """Check if circuit is open."""
        return self._is_open


class ResilientEmbeddingClient:
    """Fault-tolerant embedding client with multi-tier fallback.

    Provides resilient embedding generation with:
    1. Primary: Akosha MCP (with circuit breaker)
    2. Fallback: Local EmbeddingService
    3. Cache: LRU cache lookup

    All tiers validate dimension compatibility with the ecosystem standard
    and raise ``EmbeddingDimensionError`` on a mismatch. There is no mock
    tier: when every real source fails, ``EmbeddingUnavailableError`` is
    raised instead of returning a non-semantic vector.
    """

    def __init__(
        self,
        akosha_url: str = "http://localhost:8682/mcp",
        embedding_service: EmbeddingService | None = None,
        embedding_cache: EmbeddingCache | None = None,
        timeout: float = 5.0,
        standard_dimension: int = STANDARD_EMBEDDING_DIMENSION,
        circuit_breaker_threshold: int = 3,
        circuit_breaker_recovery: float = 60.0,
    ) -> None:
        """Initialize resilient embedding client.

        Args:
            akosha_url: Akosha MCP server URL
            embedding_service: Local embedding service for fallback
            embedding_cache: Cache for tier 3 fallback
            timeout: Request timeout for Akosha MCP
            standard_dimension: Required dimension for compatibility
            circuit_breaker_threshold: Failures before opening circuit
            circuit_breaker_recovery: Seconds before recovery attempt
        """
        self._akosha_url = akosha_url
        self._timeout = timeout
        self._standard_dimension = standard_dimension
        self._embedding_service = embedding_service
        self._embedding_cache = embedding_cache

        self._client: CommonMCPClient | None = None
        self._circuit_breaker = CircuitBreaker(
            failure_threshold=circuit_breaker_threshold,
            recovery_timeout=circuit_breaker_recovery,
        )

        # Statistics
        self._source_counts: dict[EmbeddingSource, int] = dict.fromkeys(
            EmbeddingSource, 0
        )
        self._dimension_mismatches = 0

    def _get_client(self) -> CommonMCPClient:
        """Get or create the CommonMCPClient."""
        if self._client is None:
            self._client = CommonMCPClient(
                base_url=self._akosha_url,
                timeout=self._timeout,
            )
        return self._client

    def _validate_dimension(self, embedding: list[float], source: str) -> None:
        """Validate embedding dimension matches standard.

        Args:
            embedding: Embedding vector to validate
            source: Source name for the error message

        Raises:
            EmbeddingDimensionError: If the vector width differs from the
                client's ``standard_dimension``.
        """
        actual_dim = len(embedding)
        if actual_dim != self._standard_dimension:
            self._dimension_mismatches += 1
            raise EmbeddingDimensionError(
                f"dimension_mismatch: source={source}, "
                f"expected={self._standard_dimension}, actual={actual_dim}"
            )

    async def _try_akosha(self, text: str) -> list[float] | None:
        """Try to get embedding from Akosha MCP.

        Args:
            text: Text to embed

        Returns:
            Embedding vector or None if failed
        """
        if not self._circuit_breaker.can_execute():
            logger.debug("circuit_breaker_open_skipping_akosha")
            return None

        try:
            client = self._get_client()
            result = await client.call_tool(
                "akosha_generate_embedding",
                {"text": text},
            )
            payload = unwrap_call_tool_result(result)
        except _MCP_CALL_ERRORS as e:  # record the failure and fall through
            logger.debug(f"akosha_embedding_failed: {e}")
            self._circuit_breaker.record_failure()
            return None

        embedding: list[float] | None = None
        if isinstance(payload, dict) and isinstance(payload.get("embedding"), list):
            embedding = payload["embedding"]
        elif isinstance(payload, list):
            embedding = payload

        if embedding:
            try:
                self._validate_dimension(embedding, "akosha")
            except EmbeddingDimensionError:
                self._circuit_breaker.record_failure()
                raise
            self._circuit_breaker.record_success()
            return embedding

        self._circuit_breaker.record_failure()
        return None

    async def _try_local_service(self, text: str) -> list[float] | None:
        """Try to get embedding from local service.

        Args:
            text: Text to embed

        Returns:
            Embedding vector or None if failed/unavailable
        """
        if self._embedding_service is None:
            return None

        try:
            result = await self._embedding_service.embed([text])
        except _local_embedding_errors() as e:  # log and fall through
            logger.debug(f"local_embedding_failed: {e}")
            return None

        if result.embeddings:
            embedding = result.embeddings[0]
            self._validate_dimension(embedding, "local_service")
            return embedding
        return None

    async def _try_cache(self, text: str) -> list[float] | None:
        """Try to get embedding from cache.

        Args:
            text: Text to embed

        Returns:
            Cached embedding or None if not found
        """
        if self._embedding_cache is None:
            return None

        try:
            cached = await self._embedding_cache.get(text)
        except _CACHE_LOOKUP_ERRORS as e:  # log and fall through
            logger.debug(f"cache_lookup_failed: {e}")
            return None

        if cached:
            self._validate_dimension(cached, "cache")
            return cached
        return None

    async def generate_embedding(
        self,
        text: str,
        use_cache: bool = True,
    ) -> ResilientEmbeddingResult:
        """Generate embedding with multi-tier fallback.

        Tries in order:
        1. Akosha MCP (primary, with circuit breaker)
        2. Local EmbeddingService (fallback)
        3. EmbeddingCache (LRU lookup, tried first when ``use_cache``)

        Args:
            text: Text to embed
            use_cache: Whether to check/use cache

        Returns:
            ResilientEmbeddingResult with embedding and metadata

        Raises:
            EmbeddingUnavailableError: If every real source fails.
            EmbeddingDimensionError: If a source returns a vector whose
                width differs from ``standard_dimension``.
        """
        start_time = time.perf_counter()

        # Try cache first if enabled
        if use_cache:
            cached = await self._try_cache(text)
            if cached is not None:
                latency_ms = (time.perf_counter() - start_time) * 1000
                self._source_counts[EmbeddingSource.CACHE] += 1
                return ResilientEmbeddingResult(
                    embedding=cached,
                    source=EmbeddingSource.CACHE,
                    dimension=len(cached),
                    latency_ms=latency_ms,
                    cached=True,
                )

        # Tier 1: Try Akosha MCP
        embedding = await self._try_akosha(text)
        if embedding is not None:
            latency_ms = (time.perf_counter() - start_time) * 1000
            self._source_counts[EmbeddingSource.AKOSHA_MCP] += 1

            # Cache the result
            if use_cache and self._embedding_cache:
                await self._embedding_cache.set(text, embedding)

            return ResilientEmbeddingResult(
                embedding=embedding,
                source=EmbeddingSource.AKOSHA_MCP,
                dimension=len(embedding),
                latency_ms=latency_ms,
            )

        # Tier 2: Try local service
        embedding = await self._try_local_service(text)
        if embedding is not None:
            latency_ms = (time.perf_counter() - start_time) * 1000
            self._source_counts[EmbeddingSource.LOCAL_SERVICE] += 1

            # Cache the result
            if use_cache and self._embedding_cache:
                await self._embedding_cache.set(text, embedding)

            return ResilientEmbeddingResult(
                embedding=embedding,
                source=EmbeddingSource.LOCAL_SERVICE,
                dimension=len(embedding),
                latency_ms=latency_ms,
            )

        # No tier produced a usable vector. Fail explicitly instead of
        # inventing a non-semantic one.
        raise EmbeddingUnavailableError(
            "no embedding source succeeded "
            "(akosha MCP, local service, and cache all failed)"
        )

    async def _partition_by_cache(
        self, texts: list[str], use_cache: bool
    ) -> tuple[dict[int, list[float]], list[int]]:
        cached_results: dict[int, list[float]] = {}
        uncached_indices: list[int] = []
        if use_cache and self._embedding_cache:
            for i, text in enumerate(texts):
                try:
                    cached = await self._embedding_cache.get(text)
                except _CACHE_LOOKUP_ERRORS as e:  # log and treat as uncached
                    logger.debug(f"cache_lookup_failed: {e}")
                    cached = None
                if cached:
                    self._validate_dimension(cached, "cache")
                    cached_results[i] = cached
                else:
                    uncached_indices.append(i)
        else:
            uncached_indices = list(range(len(texts)))
        return cached_results, uncached_indices

    async def _generate_uncached(
        self, texts: list[str], uncached_indices: list[int], use_cache: bool
    ) -> list[ResilientEmbeddingResult]:
        uncached_texts = [texts[i] for i in uncached_indices]
        batch_embeddings = await self._try_batch_akosha(uncached_texts)
        batch_source = EmbeddingSource.AKOSHA_MCP
        if batch_embeddings is None and self._embedding_service:
            try:
                result = await self._embedding_service.embed(uncached_texts)
            except _local_embedding_errors() as e:  # log and fall back per item
                logger.debug(f"local_batch_failed: {e}")
            else:
                if len(result.embeddings) != len(uncached_texts):
                    logger.debug(
                        "local_batch_length_mismatch: "
                        f"expected={len(uncached_texts)}, "
                        f"actual={len(result.embeddings)}"
                    )
                else:
                    for embedding in result.embeddings:
                        self._validate_dimension(embedding, "local_service_batch")
                    batch_embeddings = result.embeddings
                    batch_source = EmbeddingSource.LOCAL_SERVICE

        results: list[ResilientEmbeddingResult] = []
        for i, idx in enumerate(uncached_indices):
            if batch_embeddings and i < len(batch_embeddings):
                emb, source = batch_embeddings[i], batch_source
            else:
                r = await self.generate_embedding(texts[idx], use_cache=False)
                emb, source = r.embedding, r.source
            results.append(
                ResilientEmbeddingResult(
                    embedding=emb,
                    source=source,
                    dimension=len(emb),
                    latency_ms=0.0,
                    cached=False,
                )
            )
            if use_cache and self._embedding_cache:
                await self._embedding_cache.set(texts[idx], emb)
        return results

    def _assemble_batch_results(
        self,
        texts: list[str],
        cached_results: dict[int, list[float]],
        new_results: list[ResilientEmbeddingResult],
    ) -> list[ResilientEmbeddingResult]:
        final: list[ResilientEmbeddingResult] = []
        new_idx = 0
        for i in range(len(texts)):
            if i in cached_results:
                emb = cached_results[i]
                final.append(
                    ResilientEmbeddingResult(
                        embedding=emb,
                        source=EmbeddingSource.CACHE,
                        dimension=len(emb),
                        latency_ms=0.0,
                        cached=True,
                    )
                )
            elif new_idx < len(new_results):
                final.append(new_results[new_idx])
                new_idx += 1
            else:
                raise EmbeddingUnavailableError(
                    f"no embedding generated for text at index {i}"
                )
        return final

    async def generate_batch_embeddings(
        self,
        texts: list[str],
        use_cache: bool = True,
    ) -> list[ResilientEmbeddingResult]:
        """Generate embeddings for multiple texts.

        For efficiency, tries to use batch operations when available.

        Args:
            texts: List of texts to embed
            use_cache: Whether to check/use cache

        Returns:
            List of ResilientEmbeddingResult objects

        Raises:
            EmbeddingUnavailableError: If any text has no successful source.
            EmbeddingDimensionError: If a source returns a vector whose
                width differs from ``standard_dimension``.
        """
        cached_results, uncached_indices = await self._partition_by_cache(
            texts, use_cache
        )
        new_results: list[ResilientEmbeddingResult] = []
        if uncached_indices:
            new_results = await self._generate_uncached(
                texts, uncached_indices, use_cache
            )
        return self._assemble_batch_results(texts, cached_results, new_results)

    async def _try_batch_akosha(self, texts: list[str]) -> list[list[float]] | None:
        """Try batch embedding from Akosha MCP.

        Args:
            texts: Texts to embed

        Returns:
            List of embeddings or None if failed
        """
        if not self._circuit_breaker.can_execute():
            return None

        try:
            client = self._get_client()
            result = await client.call_tool(
                "akosha_generate_batch_embeddings",
                {"texts": texts},
            )
            payload = unwrap_call_tool_result(result)
        except _MCP_CALL_ERRORS as e:  # record the failure and fall through
            logger.debug(f"akosha_batch_failed: {e}")
            self._circuit_breaker.record_failure()
            return None

        embeddings: list[list[float]] = []
        if isinstance(payload, dict) and isinstance(payload.get("embeddings"), list):
            embeddings = payload["embeddings"]
        elif isinstance(payload, list):
            embeddings = payload

        if len(embeddings) != len(texts):
            self._circuit_breaker.record_failure()
            return None
        try:
            for embedding in embeddings:
                self._validate_dimension(embedding, "akosha_batch")
        except EmbeddingDimensionError:
            self._circuit_breaker.record_failure()
            raise
        self._circuit_breaker.record_success()
        return embeddings

    def get_stats(self) -> dict[str, Any]:
        """Get client statistics.

        Returns:
            Dictionary with source usage counts and health metrics
        """
        total = sum(self._source_counts.values())
        return {
            "source_counts": {s.value: c for s, c in self._source_counts.items()},
            "total_requests": total,
            "dimension_mismatches": self._dimension_mismatches,
            "circuit_breaker_open": self._circuit_breaker.is_open,
            "standard_dimension": self._standard_dimension,
        }

    async def close(self) -> None:
        """Close HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def create_resilient_client(
    akosha_url: str = "http://localhost:8682/mcp",
    embedding_service: EmbeddingService | None = None,
    embedding_cache: EmbeddingCache | None = None,
    standard_dimension: int = STANDARD_EMBEDDING_DIMENSION,
) -> ResilientEmbeddingClient:
    """Create a resilient embedding client.

    Args:
        akosha_url: Akosha MCP server URL
        embedding_service: Local embedding service for fallback
        embedding_cache: Cache for tier 3 fallback
        standard_dimension: Required dimension for compatibility

    Returns:
        Configured ResilientEmbeddingClient instance
    """
    return ResilientEmbeddingClient(
        akosha_url=akosha_url,
        embedding_service=embedding_service,
        embedding_cache=embedding_cache,
        standard_dimension=standard_dimension,
    )


__all__ = [
    "STANDARD_EMBEDDING_DIMENSION",
    "CircuitBreaker",
    "EmbeddingDimensionError",
    "EmbeddingSource",
    "EmbeddingSourceError",
    "EmbeddingUnavailableError",
    "ResilientEmbeddingClient",
    "ResilientEmbeddingResult",
    "create_resilient_client",
]
