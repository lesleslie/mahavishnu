"""Embedding shim — delegates to oneiric.

The original implementation in this file owned its own mock-only
``EmbeddingService`` with explicit provider selection
(``EmbeddingProvider.FASTEMBED | OPENAI``). After the hybrid
chain refactor in oneiric
(``oneiric/docs/plans/2026-08-22-hybrid-embeddings-design.md``), the
canonical embedding service lives in
``oneiric.observability.embeddings.EmbeddingService``.

This shim:

- Keeps the public import path for any caller that imports
  ``mahavishnu.core.embeddings``
- Re-exports ``EmbeddingProvider`` (kept as a deprecated enum so old
  ``--provider fastembed|openai`` CLI flags don't break)
- Re-exports ``cosine_similarity``, ``euclidean_distance``, the error
  classes, and the Pydantic models unchanged
- Replaces ``EmbeddingService.embed`` with a oneiric-backed
  implementation wired to Mahavishnu's layered ``EmbeddingConfig``:
  when an OpenAI credential is configured it drives oneiric's shared
  ``OpenAIEmbeddingAdapter`` with the fleet model and width
  (``text-embedding-3-large`` at 1024 dimensions); otherwise it runs
  oneiric's probe chain with non-fleet legs disabled and the configured
  width as the mock fallback dimension (a probed leg whose width differs
  from the fleet width is rejected in favour of the mock fallback)

Future work: remove the provider enum, drop the explicit ``--provider``
CLI flag, and prune the now-unreachable provider classes
(``FastEmbedProvider``, ``OpenAIProvider``). For
now they remain importable but the public ``EmbeddingService.embed``
path is the oneiric chain.
"""

from __future__ import annotations

from enum import StrEnum
import hashlib
import logging
from typing import TYPE_CHECKING, Any

import numpy as np
from oneiric.adapters.embedding.openai import OpenAIEmbeddingAdapter
from oneiric.core.lifecycle import LifecycleError
from oneiric.observability.embeddings import (
    EmbeddingService as _OneiricEmbeddingService,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from oneiric.observability.embedding_settings import (
        EmbeddingSettings as _OneiricEmbeddingSettings,
    )

    from mahavishnu.core.embeddings_oneiric import EmbeddingConfig

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Re-export legacy types for backward compatibility
# ---------------------------------------------------------------------------


class EmbeddingProvider(StrEnum):
    """Legacy provider sentinel. Retained for backward-compatible imports.

    The actual backend selection now happens inside oneiric's
    probe chain (llama_cpp → minimax → model2vec → mock).
    See ``oneiric/docs/plans/2026-08-22-hybrid-embeddings-design.md``.

    Use ``EmbeddingSettings`` from
    ``oneiric.observability.embedding_settings`` to configure
    which legs participate in the probe chain.
    """

    FASTEMBED = "fastembed"
    OPENAI = "openai"


# Error types — kept so callers that ``except EmbeddingServiceError``
# continue to work.
class EmbeddingServiceError(Exception):
    """Base exception for embedding errors."""


class EmbeddingProviderError(EmbeddingServiceError):
    """Raised when a specific provider fails."""


# ---------------------------------------------------------------------------
# Lightweight data containers (preserved for backward compatibility)
# ---------------------------------------------------------------------------


class EmbeddingResult:
    """Result envelope returned by ``EmbeddingService.embed``.

    Retained for backward compatibility. New code should use
    ``oneiric.observability.embeddings.EmbeddingService``
    directly and read ``backend_name()`` / ``dimension()`` /
    ``is_available()`` from the service.
    """

    def __init__(
        self,
        embeddings: list[list[float]],
        provider: EmbeddingProvider | str | None = None,
        model: str | None = None,
        dimension: int | None = None,
    ) -> None:
        self.embeddings = embeddings
        self.provider = provider
        self.model = model
        self.dimension = dimension or (len(embeddings[0]) if embeddings else 0)

    def __repr__(self) -> str:
        return (
            f"EmbeddingResult(embeddings={len(self.embeddings)} vectors, "
            f"dimension={self.dimension}, provider={self.provider!r}, "
            f"model={self.model!r})"
        )


# ---------------------------------------------------------------------------
# Helpers (unchanged — pure-Python / numpy, no external deps)
# ---------------------------------------------------------------------------


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Cosine similarity between two equal-length vectors."""
    arr_a = np.asarray(a, dtype=np.float32)
    arr_b = np.asarray(b, dtype=np.float32)
    return float(np.dot(arr_a, arr_b))


def euclidean_distance(a: list[float], b: list[float]) -> float:
    """Euclidean (L2) distance between two equal-length vectors."""
    arr_a = np.asarray(a, dtype=np.float32)
    arr_b = np.asarray(b, dtype=np.float32)
    return float(np.linalg.norm(arr_a - arr_b))


# ---------------------------------------------------------------------------
# EmbeddingService — delegates to oneiric's hybrid chain
# ---------------------------------------------------------------------------


class EmbeddingService(_OneiricEmbeddingService):
    """Backwards-compatible ``EmbeddingService`` that delegates to oneiric.

    The original constructor accepted ``provider=``, ``model_name=``,
    ``auto_fallback=``, and ``circuit_breaker_config=`` for explicit
    provider selection. Those kwargs are now retained for API
    compatibility but ignored — the active backend is resolved from
    Mahavishnu's layered ``EmbeddingConfig`` (or oneiric's probe chain
    when no OpenAI credential is configured) at ``initialize()`` time.

    The ``embed()`` method continues to return an ``EmbeddingResult``
    envelope so legacy callers don't need to change.
    """

    def __init__(
        self,
        provider: EmbeddingProvider | str | None = None,
        model_name: str | None = None,
        auto_fallback: bool = True,
        circuit_breaker_config: dict[str, Any] | None = None,
        config: EmbeddingConfig | None = None,
        settings: _OneiricEmbeddingSettings | None = None,
    ) -> None:
        # Resolve the fleet configuration lazily to keep the
        # embeddings <-> embeddings_oneiric import acyclic.
        if config is None:
            from mahavishnu.core.embeddings_oneiric import get_embedding_config

            config = get_embedding_config()
        self._config = config
        if settings is None:
            settings = config.to_oneiric_settings()
        super().__init__(settings=settings, model_name=model_name)
        # Auto-initialize lazily on first call.
        self._initialized: bool = False
        self._openai_adapter: OpenAIEmbeddingAdapter | None = None
        # Stash ignored kwargs for callers reading the instance after
        # construction (debugging aid).
        self._legacy_provider = provider
        self._legacy_circuit_breaker_config = circuit_breaker_config
        self._legacy_auto_fallback = auto_fallback

    async def initialize(self) -> None:
        """Initialize the backend from the resolved fleet configuration.

        With an OpenAI credential configured, the shared oneiric
        ``OpenAIEmbeddingAdapter`` is configured with the fleet model,
        width and batch size. Its ``init()`` is deliberately not called:
        oneiric's implementation issues a paid ``"initialization test"``
        embedding request, while ``embed_texts`` creates the client
        lazily via ``_ensure_client``. Otherwise oneiric's probe chain
        runs with the configured width as its fallback dimension; a
        probed leg whose width differs from the fleet width is rejected
        in favour of the mock fallback at the configured width.
        """
        if self._initialized or self._openai_adapter is not None:
            await self.cleanup()
        if self._config.openai_api_key:
            self._openai_adapter = OpenAIEmbeddingAdapter(
                self._config.to_openai_settings()
            )
            self._backend = "openai"
            self._backend_dim = self._config.dimensions
        else:
            try:
                await super().initialize()
            except LifecycleError:
                self._backend = "mock"
                self._backend_dim = self._config.dimensions
            else:
                if self.dimension() != self._config.dimensions:
                    logger.warning(
                        "Probed embedding backend %s returned width %s, expected %s; "
                        "falling back to mock",
                        self.backend_name(),
                        self.dimension(),
                        self._config.dimensions,
                    )
                    self._backend = "mock"
                    self._backend_dim = self._config.dimensions
        self._initialized = True
        logger.info(
            "Embedding backend resolved: %s (dimension=%s)",
            self.backend_name(),
            self.dimension(),
        )

    async def cleanup(self) -> None:
        """Release the shared OpenAI client and reset initialization state."""
        adapter = self._openai_adapter
        if adapter is not None:
            await adapter.cleanup()
        self._openai_adapter = None
        self._model2vec_model = None
        self._initialized = False
        self._backend = "uninitialized"
        self._backend_dim = None

    async def _ensure_initialized(self) -> None:
        if not self._initialized:
            await self.initialize()

    async def encode(self, text: str) -> np.ndarray:
        """Encode one text via the active backend."""
        vectors = await self.encode_batch([text])
        return vectors[0]

    async def encode_batch(self, texts: Sequence[str]) -> list[np.ndarray]:
        """Encode a batch via the shared OpenAI client or probe chain."""
        await self._ensure_initialized()
        adapter = self._openai_adapter
        if adapter is not None:
            batch = await adapter.embed_texts(list(texts))
            return [
                np.asarray(item.embedding, dtype=np.float32) for item in batch.results
            ]
        if self._backend == "mock":
            return [self._mock_vector(text) for text in texts]
        return await super().encode_batch(texts)

    def _mock_vector(self, text: str) -> np.ndarray:
        """Return a deterministic unit-width vector for ``text``."""
        dimensions = self._config.dimensions
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        repeats = (dimensions * 4 + len(digest) - 1) // len(digest)
        raw = np.frombuffer((digest * repeats)[: dimensions * 4], dtype=np.uint32)
        vector = raw.astype(np.float32) / np.iinfo(np.uint32).max
        vector = vector * 2.0 - 1.0
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector

    async def embed(
        self,
        texts: list[str],
        **_kwargs: Any,
    ) -> EmbeddingResult:
        """Embed a batch of texts via the configured oneiric client.

        Returns an ``EmbeddingResult`` for backward compatibility. The
        ``provider`` and ``model`` fields are filled from the active
        backend (``self.backend_name()``) since the chain no longer
        has a single configured provider; with the shared OpenAI client
        active they report ``openai`` and the configured fleet model.
        """
        try:
            await self._ensure_initialized()
            vectors = await self.encode_batch(list(texts))
        except (RuntimeError, OSError, ValueError) as exc:
            raise EmbeddingServiceError(str(exc)) from exc
        embeddings = [v.tolist() for v in vectors]
        dimension = len(embeddings[0]) if embeddings else self.dimension()
        if embeddings and dimension != self._config.dimensions:
            logger.warning(
                "Embedding width mismatch: expected %s, got %s",
                self._config.dimensions,
                dimension,
            )
            self._backend_dim = dimension
        if self._openai_adapter is not None:
            provider: str = "openai"
            model = self._config.model
        else:
            provider = self.backend_name()
            model = self.backend_name()
        return EmbeddingResult(
            embeddings=embeddings,
            provider=provider,
            model=model,
            dimension=dimension,
        )

    def get_available_providers(self) -> list[EmbeddingProvider]:
        """Return a list of currently available embedding providers.

        Used by adapters (``OneiricEmbeddingsAdapter.is_available``)
        to decide whether the chain has at least one working provider.
        Returns an empty list when only the deterministic mock fallback
        is active; otherwise maps the active oneiric backend to its
        legacy ``EmbeddingProvider`` enum value so callers that
        ``isinstance(...)`` the result still work.

        The mapping is best-effort: every real backend
        (``llama_cpp``, ``minimax``, ``model2vec``) surfaces as
        ``EmbeddingProvider.FASTEMBED`` (legacy alias for the local
        provider class). Tests that need a specific provider can
        ``MagicMock`` this method to return whatever they want.
        """
        if not self.is_available():
            return []
        backend = self.backend_name()
        if backend in ("minimax", "llama_cpp", "model2vec"):
            return [EmbeddingProvider.FASTEMBED]
        if backend == "openai":
            return [EmbeddingProvider.OPENAI]
        return []


# ---------------------------------------------------------------------------
# Singleton factory (legacy API)
# ---------------------------------------------------------------------------


_embedding_service: EmbeddingService | None = None


def get_embedding_service() -> EmbeddingService:
    """Return the process-wide singleton embedding service.

    Backwards-compatible factory retained for callers that
    imported ``mahavishnu.core.embeddings.get_embedding_service``.
    """
    global _embedding_service
    if _embedding_service is None:
        _embedding_service = EmbeddingService()
    return _embedding_service


__all__ = [
    "EmbeddingProvider",
    "EmbeddingProviderError",
    "EmbeddingResult",
    "EmbeddingService",
    "EmbeddingServiceError",
    "cosine_similarity",
    "euclidean_distance",
    "get_embedding_service",
]
