"""Unit tests for resilient embedding client."""

from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

import httpx2 as httpx
from mcp.types import CallToolResult, TextContent
import pytest

from mahavishnu.core.embedding_cache import EmbeddingCache
from mahavishnu.core.embeddings import (
    EmbeddingProvider,
    EmbeddingResult,
    EmbeddingService,
)
from mahavishnu.core.mcp_result import unwrap_call_tool_result
from mahavishnu.core.resilient_embeddings import (
    STANDARD_EMBEDDING_DIMENSION,
    CircuitBreaker,
    EmbeddingDimensionError,
    EmbeddingSource,
    EmbeddingSourceError,
    EmbeddingUnavailableError,
    ResilientEmbeddingClient,
    ResilientEmbeddingResult,
    create_resilient_client,
)


class TestCircuitBreaker:
    """Tests for CircuitBreaker."""

    def test_initial_state_closed(self) -> None:
        """Test circuit breaker starts closed."""
        cb = CircuitBreaker()
        assert cb.can_execute() is True
        assert cb.is_open is False

    def test_opens_after_threshold(self) -> None:
        """Test circuit breaker opens after threshold failures."""
        cb = CircuitBreaker(failure_threshold=3)

        cb.record_failure()
        assert cb.is_open is False

        cb.record_failure()
        assert cb.is_open is False

        cb.record_failure()
        assert cb.is_open is True
        assert cb.can_execute() is False

    def test_success_resets_failures(self) -> None:
        """Test that success resets failure count."""
        cb = CircuitBreaker(failure_threshold=3)

        cb.record_failure()
        cb.record_failure()
        cb.record_success()

        assert cb.failure_count == 0
        assert cb.is_open is False


class TestResilientEmbeddingResult:
    """Tests for ResilientEmbeddingResult."""

    def test_to_dict(self) -> None:
        """Test dictionary conversion."""
        result = ResilientEmbeddingResult(
            embedding=[0.1, 0.2, 0.3],
            source=EmbeddingSource.AKOSHA_MCP,
            dimension=3,
            latency_ms=1.5,
            cached=False,
        )
        d = result.to_dict()

        assert d["embedding_dim"] == 3
        assert d["source"] == "akosha_mcp"
        assert d["latency_ms"] == 1.5
        assert d["cached"] is False


class TestResilientEmbeddingClient:
    """Tests for ResilientEmbeddingClient."""

    def test_initialization(self) -> None:
        """Test client initialization."""
        client = ResilientEmbeddingClient()
        assert client._standard_dimension == STANDARD_EMBEDDING_DIMENSION
        assert client._akosha_url == "http://localhost:8682/mcp"

    def test_standard_dimension_is_fleet_width(self) -> None:
        """Default dimension is the 1024-wide fleet index width."""
        client = ResilientEmbeddingClient()
        assert STANDARD_EMBEDDING_DIMENSION == 1024
        assert client._standard_dimension == 1024
        assert create_resilient_client()._standard_dimension == 1024

    def test_mock_source_and_generator_removed(self) -> None:
        """There is no mock tier left to fall back to."""
        assert not hasattr(EmbeddingSource, "MOCK")
        assert not hasattr(ResilientEmbeddingClient, "_generate_mock_embedding")
        assert issubclass(EmbeddingUnavailableError, EmbeddingSourceError)
        assert issubclass(EmbeddingDimensionError, EmbeddingSourceError)

    def test_dimension_validation(self) -> None:
        """Test dimension validation accepts the standard width."""
        client = ResilientEmbeddingClient(standard_dimension=384)

        # Valid dimension
        valid = [0.1] * 384
        assert client._validate_dimension(valid, "test") is None

        # Invalid dimension
        invalid = [0.1] * 768
        with pytest.raises(EmbeddingDimensionError):
            client._validate_dimension(invalid, "test")

    def test_default_dimension_mismatch_rejected(self) -> None:
        """A 384-wide vector is rejected at the 1024 default."""
        client = ResilientEmbeddingClient()

        with pytest.raises(EmbeddingDimensionError, match="expected=1024, actual=384"):
            client._validate_dimension([0.1] * 384, "test")

    def test_dimension_mismatch_tracking(self) -> None:
        """Test that dimension mismatches are tracked."""
        client = ResilientEmbeddingClient(standard_dimension=384)

        # Trigger mismatches
        with pytest.raises(EmbeddingDimensionError):
            client._validate_dimension([0.1] * 100, "test")
        with pytest.raises(EmbeddingDimensionError):
            client._validate_dimension([0.1] * 200, "test")

        assert client._dimension_mismatches == 2

    @pytest.mark.asyncio
    async def test_generate_embedding_raises_when_no_sources(self) -> None:
        """All real sources failing raises instead of returning mock."""
        client = ResilientEmbeddingClient()

        # With no Akosha, no local service, and no cache, fail explicitly.
        # Stub Akosha so the test does not depend on a live local server.
        with patch.object(
            client,
            "_get_client",
            MagicMock(side_effect=httpx.HTTPError("down")),
        ):
            with pytest.raises(EmbeddingUnavailableError):
                await client.generate_embedding("test query", use_cache=False)

    @pytest.mark.asyncio
    async def test_get_stats(self) -> None:
        """Test statistics retrieval."""
        client = ResilientEmbeddingClient()

        stats = client.get_stats()
        assert "source_counts" in stats
        assert "total_requests" in stats
        assert "circuit_breaker_open" in stats
        assert stats["standard_dimension"] == STANDARD_EMBEDDING_DIMENSION

    @pytest.mark.asyncio
    async def test_close_client(self) -> None:
        """Test client cleanup."""
        client = ResilientEmbeddingClient()
        await client.close()  # Should not raise

    @pytest.mark.asyncio
    async def test_batch_embeddings(self) -> None:
        """Test batch embedding generation via the local service."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        client._circuit_breaker._is_open = True
        client._circuit_breaker.last_failure_time = time.monotonic()
        vector = [0.1] * STANDARD_EMBEDDING_DIMENSION
        service = MagicMock(spec=EmbeddingService)
        service.embed = AsyncMock(
            return_value=EmbeddingResult(
                embeddings=[vector, vector, vector],
                model="m",
                provider=EmbeddingProvider.FASTEMBED,
            )
        )
        client._embedding_service = service

        texts = ["hello", "world", "test"]
        results = await client.generate_batch_embeddings(texts, use_cache=False)

        assert len(results) == 3
        for result in results:
            assert result.source == EmbeddingSource.LOCAL_SERVICE
            assert len(result.embedding) == STANDARD_EMBEDDING_DIMENSION


class TestCreateResilientClient:
    """Tests for factory function."""

    def test_creates_client(self) -> None:
        """Test that factory creates a client."""
        client = create_resilient_client()
        assert isinstance(client, ResilientEmbeddingClient)

    def test_custom_dimension(self) -> None:
        """Test that custom dimension is accepted."""
        client = create_resilient_client(standard_dimension=768)
        assert client._standard_dimension == 768

    def test_custom_akosha_url(self) -> None:
        """Test that custom Akosha URL is accepted."""
        client = create_resilient_client(akosha_url="http://custom:8080/mcp")
        assert client._akosha_url == "http://custom:8080/mcp"


class TestCircuitBreakerRecovery:
    """Tests for circuit breaker recovery and half-open transitions."""

    def test_recovery_allows_one_trial_after_timeout(self) -> None:
        """Circuit should allow one trial after recovery timeout elapses."""
        # A 10 ms recovery window races the wall clock -- the elapsed time
        # between the second failure and the assertion can exceed it under
        # load. Use a window that cannot expire, then open it explicitly.
        cb = CircuitBreaker(failure_threshold=2, recovery_timeout=60.0)
        cb.record_failure()
        cb.record_failure()
        assert cb.is_open is True
        assert cb.can_execute() is False

        # Recovery window elapsed
        cb.recovery_timeout = 0.0
        # Recovery attempt: one call allowed
        assert cb.can_execute() is True

    def test_success_in_half_open_closes_circuit(self) -> None:
        """A successful call after recovery should close the circuit."""
        cb = CircuitBreaker(failure_threshold=1, recovery_timeout=0.01)
        cb.record_failure()
        assert cb.is_open is True

        time.sleep(0.02)
        assert cb.can_execute() is True  # half-open
        cb.record_success()
        assert cb.is_open is False
        assert cb.failure_count == 0

    def test_is_open_property_reflects_state(self) -> None:
        """is_open should reflect the underlying state."""
        cb = CircuitBreaker(failure_threshold=1)
        assert cb.is_open is False
        cb.record_failure()
        assert cb.is_open is True


def _text_result(payload: dict[str, object]) -> CallToolResult:
    """Build the live Akosha shape: JSON in the first TextContent block."""
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload))],
        is_error=False,
    )


class TestUnwrapCallToolResult:
    """Tests for the shared CallToolResult unwrap helper."""

    def test_bare_dict_and_list_pass_through(self) -> None:
        payload: dict[str, object] = {"embedding": [1.0]}
        assert unwrap_call_tool_result(payload) is payload
        items = [[1.0]]
        assert unwrap_call_tool_result(items) is items

    def test_json_text_content_is_parsed(self) -> None:
        result = _text_result({"embedding": [1.0], "embedding_dim": 1})
        assert unwrap_call_tool_result(result) == {
            "embedding": [1.0],
            "embedding_dim": 1,
        }

    def test_structured_content_wins_when_present(self) -> None:
        structured = {"embedding": [2.0]}
        result = CallToolResult(
            content=[TextContent(type="text", text="ignored")],
            structured_content=structured,
        )
        assert unwrap_call_tool_result(result) is structured

    def test_non_json_text_falls_back_to_raw_text(self) -> None:
        result = CallToolResult(
            content=[TextContent(type="text", text="not-json")],
            is_error=False,
        )
        assert unwrap_call_tool_result(result) == "not-json"

    def test_empty_content_returns_none(self) -> None:
        result = CallToolResult(content=[], is_error=False)
        assert unwrap_call_tool_result(result) is None

    def test_non_envelope_value_passes_through(self) -> None:
        assert unwrap_call_tool_result("scalar") == "scalar"

    def test_is_error_raises_runtime_error_with_message(self) -> None:
        result = CallToolResult(
            content=[TextContent(type="text", text="boom")],
            is_error=True,
        )
        with pytest.raises(RuntimeError, match="boom"):
            unwrap_call_tool_result(result)


class TestResilientEmbeddingClientAkosha:
    """Tests for ResilientEmbeddingClient Akosha fallback paths."""

    @pytest.mark.asyncio
    async def test_akosha_success_caches_and_records_source(self) -> None:
        """Successful Akosha response should populate cache and count."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=2)
        cache = EmbeddingCache()
        client._embedding_cache = cache

        embedding = [0.1] * STANDARD_EMBEDDING_DIMENSION
        # A bare dict remains accepted for callers/mocks that unwrap early.
        payload = {"embedding": embedding}
        call_tool = AsyncMock(return_value=payload)

        with patch.object(
            client,
            "_get_client",
            MagicMock(return_value=MagicMock(call_tool=call_tool)),
        ):
            result = await client.generate_embedding("hello", use_cache=True)

        assert result.source == EmbeddingSource.AKOSHA_MCP
        assert result.embedding == embedding
        call_tool.assert_awaited_once_with(
            "akosha_generate_embedding", {"text": "hello"}
        )
        # Should be cached
        cached = await cache.get("hello")
        assert cached == embedding

    @pytest.mark.asyncio
    async def test_akosha_unwraps_text_call_tool_result(self) -> None:
        """Live Akosha shape: JSON in content[0].text parses successfully."""
        vector = [0.25] * STANDARD_EMBEDDING_DIMENSION
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        call_tool = AsyncMock(return_value=_text_result({"embedding": vector}))

        with patch.object(
            client,
            "_get_client",
            MagicMock(return_value=MagicMock(call_tool=call_tool)),
        ):
            assert await client._try_akosha("hi") == vector

        assert client._circuit_breaker.failure_count == 0

    @pytest.mark.asyncio
    async def test_akosha_accepts_structured_content_result(self) -> None:
        """A CallToolResult with structured_content uses it directly."""
        vector = [0.3] * STANDARD_EMBEDDING_DIMENSION
        result = CallToolResult(
            content=[],
            structured_content={"embedding": vector},
        )
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)

        with patch.object(
            client,
            "_get_client",
            MagicMock(return_value=MagicMock(call_tool=AsyncMock(return_value=result))),
        ):
            assert await client._try_akosha("hi") == vector

    @pytest.mark.asyncio
    async def test_akosha_is_error_result_records_failure(self) -> None:
        """An is_error CallToolResult falls through and trips the breaker."""
        result = CallToolResult(
            content=[TextContent(type="text", text="dimension mismatch")],
            is_error=True,
        )
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        client._embedding_service = None

        with patch.object(
            client,
            "_get_client",
            MagicMock(return_value=MagicMock(call_tool=AsyncMock(return_value=result))),
        ):
            with pytest.raises(EmbeddingUnavailableError):
                await client.generate_embedding("hi", use_cache=False)

        assert client._circuit_breaker.failure_count == 1

    @pytest.mark.asyncio
    async def test_akosha_non_json_text_result_falls_through(self) -> None:
        """Non-JSON text falls back to raw text and then unexpected shape."""
        result = CallToolResult(
            content=[TextContent(type="text", text="not json")],
            is_error=False,
        )
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)

        with patch.object(
            client,
            "_get_client",
            MagicMock(return_value=MagicMock(call_tool=AsyncMock(return_value=result))),
        ):
            assert await client._try_akosha("hi") is None

        assert client._circuit_breaker.failure_count == 1

    @pytest.mark.asyncio
    async def test_akosha_empty_content_result_falls_through(self) -> None:
        """An envelope with no content blocks yields no embedding."""
        result = CallToolResult(content=[], is_error=False)
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)

        with patch.object(
            client,
            "_get_client",
            MagicMock(return_value=MagicMock(call_tool=AsyncMock(return_value=result))),
        ):
            assert await client._try_akosha("hi") is None

        assert client._circuit_breaker.failure_count == 1

    @pytest.mark.asyncio
    async def test_batch_akosha_unwraps_text_call_tool_result(self) -> None:
        """Batch Akosha JSON text envelope parses into embeddings."""
        vector = [0.4] * STANDARD_EMBEDDING_DIMENSION
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        result = _text_result({"embeddings": [vector]})

        with patch.object(
            client,
            "_get_client",
            MagicMock(return_value=MagicMock(call_tool=AsyncMock(return_value=result))),
        ):
            assert await client._try_batch_akosha(["hi"]) == [vector]

        assert client._circuit_breaker.failure_count == 0

    @pytest.mark.asyncio
    async def test_batch_akosha_is_error_result_records_failure(self) -> None:
        """An is_error batch envelope records a breaker failure and returns None."""
        result = CallToolResult(
            content=[TextContent(type="text", text="batch error")],
            is_error=True,
        )
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)

        with patch.object(
            client,
            "_get_client",
            MagicMock(return_value=MagicMock(call_tool=AsyncMock(return_value=result))),
        ):
            assert await client._try_batch_akosha(["hi"]) is None

        assert client._circuit_breaker.failure_count == 1

    @pytest.mark.asyncio
    async def test_akosha_http_failure_raises_when_no_fallback(self) -> None:
        """If Akosha raises and nothing else exists, fail explicitly."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        client._embedding_service = None

        with patch.object(
            client,
            "_get_client",
            MagicMock(side_effect=httpx.HTTPError("connection failed")),
        ):
            with pytest.raises(EmbeddingUnavailableError):
                await client.generate_embedding("hi", use_cache=False)

    @pytest.mark.asyncio
    async def test_akosha_invalid_response_falls_through(self) -> None:
        """If Akosha returns unexpected JSON shape, fall through."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        client._embedding_service = None

        payload = {"unexpected": "shape"}
        call_tool = AsyncMock(return_value=payload)

        with patch.object(
            client,
            "_get_client",
            MagicMock(return_value=MagicMock(call_tool=call_tool)),
        ):
            with pytest.raises(EmbeddingUnavailableError):
                await client.generate_embedding("hi", use_cache=False)

        call_tool.assert_awaited_once_with("akosha_generate_embedding", {"text": "hi"})

    @pytest.mark.asyncio
    async def test_akosha_dimension_mismatch_raises(self) -> None:
        """Akosha returning a wrong-width vector raises explicitly."""
        client = ResilientEmbeddingClient(
            circuit_breaker_threshold=10,
            standard_dimension=STANDARD_EMBEDDING_DIMENSION,
        )
        client._embedding_service = None

        bad_embedding = [0.5] * 10  # Wrong dim
        payload = {"embedding": bad_embedding}

        with patch.object(
            client,
            "_get_client",
            MagicMock(
                return_value=MagicMock(call_tool=AsyncMock(return_value=payload))
            ),
        ):
            with pytest.raises(EmbeddingDimensionError):
                await client.generate_embedding("hi", use_cache=False)

        assert client._dimension_mismatches >= 1

    @pytest.mark.asyncio
    async def test_akosha_dimension_mismatch_records_breaker_failure(self) -> None:
        """A wrong-width Akosha response feeds the circuit breaker."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        payload = {"embedding": [0.5] * 10}

        with patch.object(
            client,
            "_get_client",
            MagicMock(
                return_value=MagicMock(call_tool=AsyncMock(return_value=payload))
            ),
        ):
            with pytest.raises(EmbeddingDimensionError):
                await client._try_akosha("hi")

        assert client._circuit_breaker.failure_count == 1

    @pytest.mark.asyncio
    async def test_circuit_open_short_circuits_akosha(self) -> None:
        """When circuit is open, Akosha call should be skipped."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=1)
        client._circuit_breaker._is_open = True
        client._circuit_breaker.last_failure_time = time.monotonic()

        with patch.object(
            client,
            "_get_client",
            MagicMock(),
        ) as client_mock:
            call_tool_mock = AsyncMock()
            client_mock.return_value.call_tool = call_tool_mock
            await client._try_akosha("anything")

        # No HTTP call should have been made
        call_tool_mock.assert_not_called()

    @pytest.mark.asyncio
    async def test_try_local_service_none_when_service_unset(self) -> None:
        """Local service path returns None when service is not configured."""
        client = ResilientEmbeddingClient()
        result = await client._try_local_service("test")
        assert result is None

    @pytest.mark.asyncio
    async def test_try_local_service_wrong_dim_raises(self) -> None:
        """Local service returning a wrong-width vector raises."""
        client = ResilientEmbeddingClient(
            standard_dimension=STANDARD_EMBEDDING_DIMENSION
        )
        service = MagicMock(spec=EmbeddingService)
        service.embed = AsyncMock(
            return_value=EmbeddingResult(
                embeddings=[[0.0] * 5],  # wrong dim
                model="m",
                provider=EmbeddingProvider.FASTEMBED,
            )
        )
        client._embedding_service = service

        with pytest.raises(EmbeddingDimensionError):
            await client._try_local_service("test")
        assert client._dimension_mismatches >= 1

    @pytest.mark.asyncio
    async def test_try_local_service_exception_returns_none(self) -> None:
        """Exception in local service should be swallowed (return None)."""
        client = ResilientEmbeddingClient()
        service = MagicMock(spec=EmbeddingService)
        service.embed = AsyncMock(side_effect=RuntimeError("boom"))
        client._embedding_service = service

        result = await client._try_local_service("test")
        assert result is None

    @pytest.mark.asyncio
    async def test_try_cache_none_when_cache_unset(self) -> None:
        """Cache path returns None when cache is not configured."""
        client = ResilientEmbeddingClient()
        result = await client._try_cache("text")
        assert result is None

    @pytest.mark.asyncio
    async def test_try_cache_returns_embedding_on_hit(self) -> None:
        """Cache hit should return the stored embedding."""
        client = ResilientEmbeddingClient(
            standard_dimension=STANDARD_EMBEDDING_DIMENSION
        )
        cache = EmbeddingCache()
        emb = [0.1] * STANDARD_EMBEDDING_DIMENSION
        await cache.set("text", emb)
        client._embedding_cache = cache

        result = await client._try_cache("text")
        assert result == emb

    @pytest.mark.asyncio
    async def test_try_cache_wrong_dim_raises(self) -> None:
        """Cached value with the wrong width raises."""
        client = ResilientEmbeddingClient(
            standard_dimension=STANDARD_EMBEDDING_DIMENSION
        )
        cache = EmbeddingCache()
        # Set with correct dim but client expects different dim
        client._standard_dimension = 999
        await cache.set("text", [0.1] * STANDARD_EMBEDDING_DIMENSION)
        client._embedding_cache = cache

        with pytest.raises(EmbeddingDimensionError):
            await client._try_cache("text")

    @pytest.mark.asyncio
    async def test_try_cache_exception_returns_none(self) -> None:
        """Cache exception should be swallowed (return None)."""
        client = ResilientEmbeddingClient()
        cache = MagicMock()
        cache.get = AsyncMock(side_effect=RuntimeError("boom"))
        client._embedding_cache = cache

        result = await client._try_cache("text")
        assert result is None

    @pytest.mark.asyncio
    async def test_local_service_used_when_akosha_fails(self) -> None:
        """When Akosha fails, local service should be tried."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        service = MagicMock(spec=EmbeddingService)
        emb = [0.2] * STANDARD_EMBEDDING_DIMENSION
        service.embed = AsyncMock(
            return_value=EmbeddingResult(
                embeddings=[emb],
                model="m",
                provider=EmbeddingProvider.FASTEMBED,
            )
        )
        client._embedding_service = service

        with patch.object(
            client,
            "_get_client",
            MagicMock(side_effect=httpx.HTTPError("nope")),
        ):
            result = await client.generate_embedding("hello", use_cache=False)

        assert result.source == EmbeddingSource.LOCAL_SERVICE
        assert result.embedding == emb
        service.embed.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_cache_hit_skips_akosha_and_local(self) -> None:
        """Cache hit should return cached result without calling providers."""
        client = ResilientEmbeddingClient()
        cache = EmbeddingCache()
        emb = [0.3] * STANDARD_EMBEDDING_DIMENSION
        await cache.set("text", emb)
        client._embedding_cache = cache

        # No _akosha or _local_service should be hit
        with (
            patch.object(
                client,
                "_try_akosha",
                AsyncMock(side_effect=AssertionError("should not call")),
            ) as akosha_mock,
            patch.object(
                client,
                "_try_local_service",
                AsyncMock(side_effect=AssertionError("should not call")),
            ) as local_mock,
        ):
            result = await client.generate_embedding("text", use_cache=True)

        assert result.source == EmbeddingSource.CACHE
        assert result.cached is True
        assert result.embedding == emb
        akosha_mock.assert_not_called()
        local_mock.assert_not_called()

    @pytest.mark.asyncio
    async def test_cache_skipped_when_use_cache_false(self) -> None:
        """use_cache=False should bypass cache reads."""
        client = ResilientEmbeddingClient()
        cache = EmbeddingCache()
        emb = [0.4] * STANDARD_EMBEDDING_DIMENSION
        await cache.set("text", emb)
        client._embedding_cache = cache

        # With use_cache=False, should not consult cache and no source
        # succeeds, so the call fails explicitly.
        with (
            patch.object(
                client,
                "_get_client",
                MagicMock(side_effect=httpx.HTTPError("down")),
            ),
            patch.object(
                client,
                "_try_cache",
                AsyncMock(side_effect=AssertionError("should not call")),
            ) as cache_mock,
        ):
            with pytest.raises(EmbeddingUnavailableError):
                await client.generate_embedding("text", use_cache=False)

        cache_mock.assert_not_called()

    @pytest.mark.asyncio
    async def test_get_client_creates_client_once(self) -> None:
        """_get_client should reuse the same client across calls."""
        client = ResilientEmbeddingClient()
        try:
            c1 = client._get_client()
            c2 = client._get_client()
            assert c1 is c2
        finally:
            await client.close()

    @pytest.mark.asyncio
    async def test_close_idempotent(self) -> None:
        """close() called twice should not error."""
        client = ResilientEmbeddingClient()
        await client.close()
        await client.close()  # Should not raise


class TestBatchEmbeddingsEdgeCases:
    """Tests for batch embedding edge cases."""

    @pytest.mark.asyncio
    async def test_batch_empty_input(self) -> None:
        """Empty input list returns empty list."""
        client = ResilientEmbeddingClient()
        result = await client.generate_batch_embeddings([], use_cache=False)
        assert result == []

    @pytest.mark.asyncio
    async def test_batch_with_cache_hits(self) -> None:
        """All texts cached -> all from cache."""
        client = ResilientEmbeddingClient()
        cache = EmbeddingCache()
        e1 = [0.1] * STANDARD_EMBEDDING_DIMENSION
        e2 = [0.2] * STANDARD_EMBEDDING_DIMENSION
        await cache.set("a", e1)
        await cache.set("b", e2)
        client._embedding_cache = cache

        results = await client.generate_batch_embeddings(["a", "b"], use_cache=True)
        assert len(results) == 2
        assert results[0].source == EmbeddingSource.CACHE
        assert results[0].embedding == e1
        assert results[1].source == EmbeddingSource.CACHE
        assert results[1].embedding == e2

    @pytest.mark.asyncio
    async def test_batch_cached_wrong_dim_raises(self) -> None:
        """A stale wrong-width cache entry is rejected in batch mode."""
        client = ResilientEmbeddingClient()
        cache = EmbeddingCache()
        await cache.set("a", [0.1] * 384)
        client._embedding_cache = cache

        with pytest.raises(EmbeddingDimensionError, match="source=cache"):
            await client.generate_batch_embeddings(["a"], use_cache=True)

    @pytest.mark.asyncio
    async def test_batch_cache_lookup_error_treated_as_uncached(self) -> None:
        """A failing cache lookup falls through to the real sources."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        cache = MagicMock()
        cache.get = AsyncMock(side_effect=RuntimeError("boom"))
        cache.set = AsyncMock()
        client._embedding_cache = cache
        vector = [0.1] * STANDARD_EMBEDDING_DIMENSION

        with patch.object(
            client,
            "_get_client",
            MagicMock(
                return_value=MagicMock(
                    call_tool=AsyncMock(return_value={"embedding": vector})
                )
            ),
        ):
            results = await client.generate_batch_embeddings(["a"], use_cache=True)

        assert len(results) == 1
        assert results[0].embedding == vector
        assert results[0].source == EmbeddingSource.AKOSHA_MCP

    @pytest.mark.asyncio
    async def test_batch_uses_cache_when_enabled(self) -> None:
        """With use_cache=False, the cache should not be consulted."""
        client = ResilientEmbeddingClient()
        cache = EmbeddingCache()
        client._embedding_cache = cache

        with (
            patch.object(
                client,
                "_get_client",
                MagicMock(side_effect=httpx.HTTPError("down")),
            ),
            patch.object(
                cache, "get", AsyncMock(side_effect=AssertionError("should not call"))
            ) as get_mock,
        ):
            with pytest.raises(EmbeddingUnavailableError):
                await client.generate_batch_embeddings(["a"], use_cache=False)
        get_mock.assert_not_called()

    @pytest.mark.asyncio
    async def test_batch_akosha_failure_without_sources_raises(self) -> None:
        """When batch Akosha fails and no other source exists, raise."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=1)
        # Pre-open circuit to short-circuit Akosha batch
        client._circuit_breaker._is_open = True
        client._circuit_breaker.last_failure_time = time.monotonic()

        with pytest.raises(EmbeddingUnavailableError):
            await client.generate_batch_embeddings(["a", "b"], use_cache=False)

    @pytest.mark.asyncio
    async def test_batch_local_service_wrong_dim_raises(self) -> None:
        """A wrong-width local batch is rejected instead of used."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        client._circuit_breaker._is_open = True
        client._circuit_breaker.last_failure_time = time.monotonic()
        service = MagicMock(spec=EmbeddingService)
        service.embed = AsyncMock(
            return_value=EmbeddingResult(
                embeddings=[[0.0] * 5],
                model="m",
                provider=EmbeddingProvider.FASTEMBED,
            )
        )
        client._embedding_service = service

        with pytest.raises(EmbeddingDimensionError):
            await client.generate_batch_embeddings(["a"], use_cache=False)

    @pytest.mark.asyncio
    async def test_batch_local_service_length_mismatch_falls_back(self) -> None:
        """A short local batch is discarded and recomputed per item."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        client._circuit_breaker._is_open = True
        client._circuit_breaker.last_failure_time = time.monotonic()
        vector = [0.1] * STANDARD_EMBEDDING_DIMENSION
        service = MagicMock(spec=EmbeddingService)
        service.embed = AsyncMock(
            return_value=EmbeddingResult(
                embeddings=[vector],
                model="m",
                provider=EmbeddingProvider.FASTEMBED,
            )
        )
        client._embedding_service = service

        results = await client.generate_batch_embeddings(["a", "b"], use_cache=False)

        assert len(results) == 2
        assert [r.embedding for r in results] == [vector, vector]
        assert all(r.source == EmbeddingSource.LOCAL_SERVICE for r in results)
        # One mismatched batch call plus one per-item recompute each.
        assert service.embed.await_count == 3

    @pytest.mark.asyncio
    async def test_batch_akosha_dimension_mismatch_records_breaker_failure(
        self,
    ) -> None:
        """A wrong-width Akosha batch response feeds the circuit breaker."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        payload = {"embeddings": [[0.5] * 10]}
        call_tool = AsyncMock(return_value=payload)

        with patch.object(
            client,
            "_get_client",
            MagicMock(return_value=MagicMock(call_tool=call_tool)),
        ):
            with pytest.raises(EmbeddingDimensionError):
                await client._try_batch_akosha(["hi"])

        call_tool.assert_awaited_once_with(
            "akosha_generate_batch_embeddings", {"texts": ["hi"]}
        )
        assert client._circuit_breaker.failure_count == 1


class TestGetStatsAdvanced:
    """Tests for get_stats() with non-trivial state."""

    @pytest.mark.asyncio
    async def test_stats_records_sources_after_calls(self) -> None:
        """Stats should reflect source counts after generation calls."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        client._circuit_breaker._is_open = True
        client._circuit_breaker.last_failure_time = time.monotonic()
        service = MagicMock(spec=EmbeddingService)
        service.embed = AsyncMock(
            return_value=EmbeddingResult(
                embeddings=[[0.1] * STANDARD_EMBEDDING_DIMENSION],
                model="m",
                provider=EmbeddingProvider.FASTEMBED,
            )
        )
        client._embedding_service = service
        await client.generate_embedding("text1", use_cache=False)
        await client.generate_embedding("text2", use_cache=False)

        stats = client.get_stats()
        assert stats["source_counts"]["local_service"] >= 2
        assert "mock" not in stats["source_counts"]
        assert stats["total_requests"] >= 2

    @pytest.mark.asyncio
    async def test_stats_records_circuit_open(self) -> None:
        """Stats should report circuit_breaker_open=True when opened."""
        client = ResilientEmbeddingClient(circuit_breaker_threshold=1)
        client._circuit_breaker._is_open = True

        stats = client.get_stats()
        assert stats["circuit_breaker_open"] is True


class TestNarrowedExceptionBoundaries:
    """Typed failures fall through; unexpected errors propagate."""

    @pytest.mark.asyncio
    async def test_try_akosha_propagates_unexpected(self) -> None:
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        with patch.object(
            client,
            "_get_client",
            MagicMock(side_effect=ZeroDivisionError("bug")),
        ):
            with pytest.raises(ZeroDivisionError):
                await client._try_akosha("hello")

    @pytest.mark.asyncio
    async def test_akosha_calls_use_prefixed_tool_names(self) -> None:
        """Single and batch calls use Akosha's registered prefixed tool names."""
        vector = [0.1] * STANDARD_EMBEDDING_DIMENSION
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        single_call = AsyncMock(return_value={"embedding": vector})
        with patch.object(
            client,
            "_get_client",
            MagicMock(
                return_value=MagicMock(call_tool=single_call),
            ),
        ):
            assert await client._try_akosha("hi") == vector

        batch_call = AsyncMock(return_value={"embeddings": [vector]})
        with patch.object(
            client,
            "_get_client",
            MagicMock(
                return_value=MagicMock(call_tool=batch_call),
            ),
        ):
            assert await client._try_batch_akosha(["hi"]) == [vector]

        single_call.assert_awaited_once_with(
            "akosha_generate_embedding", {"text": "hi"}
        )
        batch_call.assert_awaited_once_with(
            "akosha_generate_batch_embeddings", {"texts": ["hi"]}
        )
        called_names = {
            single_call.await_args.args[0],
            batch_call.await_args.args[0],
        }
        assert "generate_embedding" not in called_names
        assert "generate_batch_embeddings" not in called_names

    @pytest.mark.asyncio
    async def test_try_batch_akosha_propagates_unexpected(self) -> None:
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        with patch.object(
            client,
            "_get_client",
            MagicMock(side_effect=ZeroDivisionError("bug")),
        ):
            with pytest.raises(ZeroDivisionError):
                await client._try_batch_akosha(["hello"])

    @pytest.mark.asyncio
    async def test_try_local_service_propagates_unexpected(self) -> None:
        client = ResilientEmbeddingClient()
        service = MagicMock(spec=EmbeddingService)
        service.embed = AsyncMock(side_effect=ZeroDivisionError("bug"))
        client._embedding_service = service
        with pytest.raises(ZeroDivisionError):
            await client._try_local_service("text")

    @pytest.mark.asyncio
    async def test_try_cache_propagates_unexpected(self) -> None:
        client = ResilientEmbeddingClient()
        cache = MagicMock()
        cache.get = AsyncMock(side_effect=ZeroDivisionError("bug"))
        client._embedding_cache = cache
        with pytest.raises(ZeroDivisionError):
            await client._try_cache("text")

    @pytest.mark.asyncio
    async def test_generate_uncached_local_batch_propagates_unexpected(self) -> None:
        client = ResilientEmbeddingClient(circuit_breaker_threshold=1)
        client._circuit_breaker._is_open = True
        client._circuit_breaker.last_failure_time = time.monotonic()
        service = MagicMock(spec=EmbeddingService)
        service.embed = AsyncMock(side_effect=ZeroDivisionError("bug"))
        client._embedding_service = service
        with pytest.raises(ZeroDivisionError):
            await client._generate_uncached(["a"], [0], use_cache=False)

    @pytest.mark.asyncio
    async def test_try_local_service_falls_through_on_provider_http_error(
        self,
    ) -> None:
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        service = EmbeddingService()
        service._initialized = True
        request = httpx.Request("POST", "http://localhost:8080/embed")
        service.encode_batch = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "503 Service Unavailable",
                request=request,
                response=httpx.Response(503, request=request),
            )
        )
        client._embedding_service = service

        assert await client._try_local_service("text") is None

        # Tier 1 is short-circuited, so the provider HTTP failure leaves no
        # usable source and the call raises instead of returning mock.
        client._circuit_breaker._is_open = True
        client._circuit_breaker.last_failure_time = time.monotonic()
        with pytest.raises(EmbeddingUnavailableError):
            await client.generate_embedding("text", use_cache=False)

    @pytest.mark.asyncio
    async def test_try_local_service_falls_through_on_provider_read_error(
        self,
    ) -> None:
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        service = EmbeddingService()
        service._initialized = True
        request = httpx.Request("POST", "http://localhost:8080/embed")
        service.encode_batch = AsyncMock(
            side_effect=httpx.ReadError("connection reset", request=request)
        )
        client._embedding_service = service

        assert await client._try_local_service("text") is None

        client._circuit_breaker._is_open = True
        client._circuit_breaker.last_failure_time = time.monotonic()
        with pytest.raises(EmbeddingUnavailableError):
            await client.generate_embedding("text", use_cache=False)

    @pytest.mark.asyncio
    async def test_generate_uncached_local_batch_falls_through_on_provider_http_error(
        self,
    ) -> None:
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        service = EmbeddingService()
        service._initialized = True
        service.encode_batch = AsyncMock(
            side_effect=httpx.ReadError("connection reset")
        )
        client._embedding_service = service
        client._circuit_breaker._is_open = True
        client._circuit_breaker.last_failure_time = time.monotonic()

        with pytest.raises(EmbeddingUnavailableError):
            await client.generate_batch_embeddings(["a", "b"], use_cache=False)

    @pytest.mark.asyncio
    async def test_try_akosha_falls_through_on_invalid_url(self) -> None:
        client = ResilientEmbeddingClient(circuit_breaker_threshold=10)
        with patch.object(
            client,
            "_get_client",
            MagicMock(side_effect=httpx.InvalidURL("Invalid port: 'abc'")),
        ):
            result = await client._try_akosha("hello")
        assert result is None
        assert client._circuit_breaker.failure_count == 1
