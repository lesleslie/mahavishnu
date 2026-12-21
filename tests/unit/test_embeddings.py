"""Test embeddings functionality.

After the hybrid chain refactor (oneiric), these tests cover the
delegation contract: the EmbeddingService shim wires the fleet config
into oneiric and falls back to the deterministic fleet-width mock when
no OpenAI credential is configured. Provider-specific unit tests are
obsolete — they lived with the removed ``FastEmbedProvider`` /
``OpenAIProvider`` classes.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.core import embeddings_oneiric
from mahavishnu.core.embeddings_oneiric import (
    EmbeddingConfig,
    OneiricEmbeddingsAdapter,
    get_embeddings_with_oneiric,
)


@pytest.fixture(autouse=True)
def _reset_embedding_state():
    """Keep the config and service caches isolated between tests."""
    embeddings_oneiric._embedding_config = None
    embeddings_oneiric._embedding_services.clear()
    yield
    embeddings_oneiric._embedding_config = None
    embeddings_oneiric._embedding_services.clear()


class TestOneiricIntegration:
    """Test Oneiric configuration integration."""

    @pytest.mark.asyncio
    async def test_load_default_config(self) -> None:
        """Test loading default embedding configuration."""
        config = EmbeddingConfig()

        assert config.model == "text-embedding-3-large"
        assert config.dimensions == 1024
        assert config.batch_size == 32
        assert config.openai_api_key is None

    @pytest.mark.asyncio
    async def test_get_embeddings_with_oneiric(self) -> None:
        """The helper returns the deterministic fleet-width mock fallback.

        Passing an explicit config avoids reading local settings files;
        non-fleet probe legs are disabled so no network probe runs.
        """
        embeddings = await get_embeddings_with_oneiric(
            ["hello", "world"], EmbeddingConfig()
        )

        assert len(embeddings) == 2
        assert all(len(v) == 1024 for v in embeddings)

    @pytest.mark.asyncio
    async def test_oneiric_adapter(self) -> None:
        """Test Oneiric embeddings adapter."""
        adapter = OneiricEmbeddingsAdapter(EmbeddingConfig())

        # Generate embeddings
        embeddings = await adapter.embed(["hello", "world"])
        assert len(embeddings) == 2
        assert all(len(v) == 1024 for v in embeddings)

        # Single embedding
        embedding = await adapter.embed_single("hello world")
        assert len(embedding) == 1024

        # Provider info reports the resolved backend
        info = adapter.get_provider_info()
        assert info["provider"] == "mock"
        assert info["model"] == "text-embedding-3-large"
        assert info["dimensions"] == "1024"


class TestHybridChainEmbeddingService:
    """Test the EmbeddingService shim that delegates to oneiric's hybrid chain."""

    @pytest.mark.asyncio
    async def test_embed_returns_embedding_result(self) -> None:
        """``embed`` returns an EmbeddingResult envelope.

        The shim preserves the legacy dataclass shape so callers
        (ingestion_cli, content_ingester, resilient_embeddings) don't
        need to change.
        """
        from mahavishnu.core.embeddings import EmbeddingService

        service = EmbeddingService(config=EmbeddingConfig())
        result = await service.embed(["hello world"])

        assert len(result.embeddings) == 1
        assert len(result.embeddings[0]) == 1024
        assert result.dimension == 1024
        assert result.provider == "mock"
        assert result.model == "mock"

    @pytest.mark.asyncio
    async def test_embed_empty_list(self) -> None:
        """Empty input returns an empty list (graceful, not an error).

        ``dimension`` reports the active backend's expected vector size,
        not the length of the (empty) embeddings list — callers use it
        to pre-allocate vectors.
        """
        from mahavishnu.core.embeddings import EmbeddingService

        service = EmbeddingService(config=EmbeddingConfig())
        result = await service.embed([])

        assert result.embeddings == []
        assert result.dimension == service.dimension() == 1024

    @pytest.mark.asyncio
    async def test_legacy_provider_kwarg_is_ignored(self) -> None:
        """The legacy ``provider=`` kwarg is accepted but ignored.

        With no OpenAI credential, the non-fleet probe legs are disabled
        and the active backend is the deterministic mock fallback.
        """
        from mahavishnu.core.embeddings import EmbeddingProvider, EmbeddingService

        service = EmbeddingService(
            provider=EmbeddingProvider.FASTEMBED, config=EmbeddingConfig()
        )
        result = await service.embed(["hello"])

        # Result must come back regardless of the legacy kwarg.
        assert len(result.embeddings) == 1
        assert len(result.embeddings[0]) == 1024
        assert service.backend_name() == "mock"
        assert result.dimension == 1024

    @pytest.mark.asyncio
    async def test_encode_no_credential_lazy_initializes(self) -> None:
        """Direct ``encode``/``encode_batch`` initialize the no-key path."""
        from mahavishnu.core.embeddings import EmbeddingService

        service = EmbeddingService(config=EmbeddingConfig())
        vector = await service.encode("hello")
        batch = await service.encode_batch(["one", "two"])

        assert vector.shape == (1024,)
        assert [v.shape for v in batch] == [(1024,), (1024,)]
        assert service.backend_name() == "mock"

    @pytest.mark.asyncio
    async def test_non_fleet_probe_legs_disabled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Default oneiric settings do not probe non-fleet backends."""
        from mahavishnu.core.embeddings import EmbeddingService

        observed: list[bool] = []

        async def fake_probe(self):
            observed.append(self._settings.llama_cpp_enabled)
            return False

        monkeypatch.setattr(
            "oneiric.adapters.observability.embeddings.EmbeddingService._probe_llama_cpp",
            fake_probe,
        )
        service = EmbeddingService(config=EmbeddingConfig())
        result = await service.embed(["hello"])

        assert observed == [False]
        assert service.backend_name() == "mock"
        assert len(result.embeddings[0]) == 1024

    @pytest.mark.asyncio
    async def test_probe_width_mismatch_falls_back_to_mock(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A probe leg returning non-1024 vectors is rejected."""
        from oneiric.adapters.observability.embedding_settings import (
            EmbeddingSettings,
        )

        from mahavishnu.core.embeddings import EmbeddingService

        async def fake_probe(self):
            self._backend_dim = 768
            return True

        monkeypatch.setattr(
            "oneiric.adapters.observability.embeddings.EmbeddingService._probe_llama_cpp",
            fake_probe,
        )
        settings = EmbeddingSettings(mock_dimension=1024, llama_cpp_enabled=True)
        service = EmbeddingService(config=EmbeddingConfig(), settings=settings)
        result = await service.embed(["hello"])

        assert service.backend_name() == "mock"
        assert service.dimension() == 1024
        assert len(result.embeddings[0]) == 1024


class TestEmbeddingServiceFleetSettings:
    """The shim wires the fleet config into oneiric's settings."""

    def test_service_uses_configured_width(self) -> None:
        from mahavishnu.core.embeddings import EmbeddingService

        service = EmbeddingService(config=EmbeddingConfig(dimensions=768))
        assert service._settings.mock_dimension == 768

    async def test_openai_credential_uses_shared_adapter(self) -> None:
        from mahavishnu.core.embeddings import EmbeddingService

        batch = SimpleNamespace(
            results=[SimpleNamespace(embedding=[0.1] * 1024)],
            model="text-embedding-3-large",
        )
        adapter = MagicMock()
        adapter.init = AsyncMock()
        adapter.embed_texts = AsyncMock(return_value=batch)
        adapter.cleanup = AsyncMock()
        config = EmbeddingConfig(
            model="text-embedding-3-large",
            dimensions=1024,
            openai_api_key="sk-test",
        )

        with patch(
            "mahavishnu.core.embeddings.OpenAIEmbeddingAdapter",
            return_value=adapter,
        ) as adapter_cls:
            service = EmbeddingService(config=config)
            result = await service.embed(["hello"])

        # init() is skipped to avoid oneiric's paid warmup embedding call.
        adapter.init.assert_not_awaited()
        adapter.embed_texts.assert_awaited_once_with(["hello"])
        settings = adapter_cls.call_args.args[0]
        assert settings.model == "text-embedding-3-large"
        assert settings.dimensions == 1024
        assert settings.api_key is not None
        assert result.provider == "openai"
        assert result.model == "text-embedding-3-large"
        assert result.dimension == 1024
        assert service.backend_name() == "openai"

    async def test_openai_embed_failure_wraps_service_error(self) -> None:
        from mahavishnu.core.embeddings import (
            EmbeddingService,
            EmbeddingServiceError,
        )

        adapter = MagicMock()
        adapter.embed_texts = AsyncMock(side_effect=RuntimeError("no credentials"))
        adapter.cleanup = AsyncMock()
        config = EmbeddingConfig(openai_api_key="sk-test")

        with patch(
            "mahavishnu.core.embeddings.OpenAIEmbeddingAdapter",
            return_value=adapter,
        ):
            service = EmbeddingService(config=config)
            with pytest.raises(EmbeddingServiceError, match="no credentials"):
                await service.embed(["hello"])

    async def test_cleanup_closes_shared_openai_adapter(self) -> None:
        from mahavishnu.core.embeddings import EmbeddingService

        batch = SimpleNamespace(
            results=[SimpleNamespace(embedding=[0.1] * 1024)],
            model="text-embedding-3-large",
        )
        adapter = MagicMock()
        adapter.embed_texts = AsyncMock(return_value=batch)
        adapter.cleanup = AsyncMock()
        config = EmbeddingConfig(openai_api_key="sk-test")

        with patch(
            "mahavishnu.core.embeddings.OpenAIEmbeddingAdapter",
            return_value=adapter,
        ):
            service = EmbeddingService(config=config)
            await service.embed(["hello"])
            await service.cleanup()

        adapter.cleanup.assert_awaited_once()
        assert service.backend_name() == "uninitialized"

    async def test_reinitialize_cleans_up_previous_adapter(self) -> None:
        from mahavishnu.core.embeddings import EmbeddingService

        first = MagicMock()
        first.cleanup = AsyncMock()
        second = MagicMock()
        second.cleanup = AsyncMock()
        config = EmbeddingConfig(openai_api_key="sk-test")

        with patch(
            "mahavishnu.core.embeddings.OpenAIEmbeddingAdapter",
            side_effect=[first, second],
        ):
            service = EmbeddingService(config=config)
            await service.initialize()
            await service.initialize()

        first.cleanup.assert_awaited_once()
        assert service._openai_adapter is second

    async def test_dimension_reports_actual_vector_length(self) -> None:
        from mahavishnu.core.embeddings import EmbeddingService

        batch = SimpleNamespace(
            results=[SimpleNamespace(embedding=[0.1] * 1536)],
            model="text-embedding-ada-002",
        )
        adapter = MagicMock()
        adapter.embed_texts = AsyncMock(return_value=batch)
        adapter.cleanup = AsyncMock()
        config = EmbeddingConfig(
            model="text-embedding-ada-002",
            dimensions=1024,
            openai_api_key="sk-test",
        )

        with patch(
            "mahavishnu.core.embeddings.OpenAIEmbeddingAdapter",
            return_value=adapter,
        ):
            service = EmbeddingService(config=config)
            result = await service.embed(["hello"])

        assert result.dimension == 1536
        assert service.dimension() == 1536


class TestEmbeddingProviderEnum:
    """``EmbeddingProvider`` is retained as a StrEnum for backward compat.

    New code should configure backends via
    ``oneiric.adapters.observability.embedding_settings.EmbeddingSettings``
    and let the probe chain select the active backend.
    """

    def test_str_enum_values(self) -> None:
        from mahavishnu.core.embeddings import EmbeddingProvider

        assert EmbeddingProvider.FASTEMBED == "fastembed"
        assert EmbeddingProvider.OPENAI == "openai"
