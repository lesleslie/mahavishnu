"""Oneiric-integrated embeddings configuration and adapter.

This module provides Oneiric-compatible embeddings configuration,
following the Oneiric layered loading pattern:
1. Default values in Pydantic models
2. settings/mahavishnu.yaml (committed)
3. settings/embeddings.yaml (committed)
4. settings/local.yaml (gitignored, local dev)
5. Environment variables MAHAVISHNU_{FIELD}

The resolved :class:`EmbeddingConfig` is wired into the oneiric
embedding client settings: the fleet model, width and credential map
onto ``oneiric.adapters.embedding.openai.OpenAIEmbeddingSettings``, and
the width also sizes the deterministic mock fallback via
``oneiric.observability.embedding_settings.EmbeddingSettings``
(non-fleet probe legs are disabled by default so the fallback always
matches the fleet index width).

Usage:
    from mahavishnu.core.embeddings_oneiric import (
        EmbeddingConfig,
        get_embeddings_with_oneiric,
    )

    # Use with Oneiric auto-loading
    config = EmbeddingConfig.load()  # Loads from file/env/defaults
    embeddings = await get_embeddings_with_oneiric(["text1", "text2"], config)
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from oneiric.adapters.embedding.openai import OpenAIEmbeddingSettings
from oneiric.core.logging import get_logger
from oneiric.observability.embedding_contract import FLEET_EMBEDDING_MODEL
from oneiric.observability.embedding_settings import (
    EmbeddingSettings as _OneiricEmbeddingSettings,
)
from pydantic import BaseModel, Field, SecretStr
import yaml

from mahavishnu.core.embeddings import (
    EmbeddingProvider,
    EmbeddingService,
)

logger = get_logger(__name__)

_FLEET_MODEL = FLEET_EMBEDDING_MODEL
_FLEET_DIMENSIONS = 1024
_MAX_DIMENSIONS = 3072


def _default_settings_dir() -> Path:
    """Resolve the repository ``settings/`` directory from this package."""
    return Path(__file__).resolve().parents[2] / "settings"


class EmbeddingConfig(BaseModel):
    """Fleet embedding configuration following Oneiric patterns.

    Loaded in order:
    1. Default values (in this model)
    2. settings/mahavishnu.yaml (git-tracked)
    3. settings/embeddings.yaml (git-tracked)
    4. settings/local.yaml (git-ignored)
    5. Environment variables: MAHAVISHNU_EMBEDDINGS_*
    """

    # Fleet model configuration
    model: str = Field(
        default=_FLEET_MODEL,
        description="Fleet embedding model (text-embedding-3-large)",
    )
    dimensions: int = Field(
        default=_FLEET_DIMENSIONS,
        ge=1,
        le=_MAX_DIMENSIONS,
        description=(
            "Fleet index width; sent as `dimensions` on the OpenAI leg "
            "and used as the probe-chain fallback width"
        ),
    )

    # OpenAI credential for the fleet embedding leg
    openai_api_key: str | None = Field(
        default=None,
        description="OpenAI API key (from MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY)",
    )

    # Performance settings
    batch_size: int = Field(
        default=32,
        ge=1,
        le=256,
        description="Batch size for embedding generation",
    )

    # req: REQ-DEAD-003 -- settings/embeddings.yaml is wired into the loader
    @classmethod
    def _read_yaml_section(
        cls, path: Path, *, allow_flat: bool = True
    ) -> dict[str, Any]:
        """Read the declared embedding fields from a YAML file.

        The canonical files nest their settings under an ``embeddings:``
        key (``settings/embeddings.yaml`` and the old ``mahavishnu.yaml``
        block); a flat top-level file is still accepted for callers that
        pass a small standalone file (``allow_flat``). Layered settings
        loading sets ``allow_flat=False`` so unrelated top-level keys in
        multi-section files cannot leak into the embedding config. Keys
        the model does not declare are ignored so the loader stays
        fail-soft on YAML drift.
        """
        with path.open() as f:
            data = yaml.safe_load(f) or {}
        if not isinstance(data, dict):
            return {}
        section = data.get("embeddings")
        if section is None:
            if not allow_flat:
                return {}
            section = data
        if not isinstance(section, dict):
            return {}
        declared = cls.model_fields
        return {k: v for k, v in section.items() if k in declared}

    @classmethod
    def load_from_file(cls, config_path: str | Path | None = None) -> EmbeddingConfig:
        """Load configuration from YAML file (Oneiric pattern).

        Args:
            config_path: Path to YAML configuration file

        Returns:
            EmbeddingConfig instance
        """
        if config_path and Path(config_path).exists():
            data = cls._read_yaml_section(Path(config_path))
            return cls(**data)

        # Return defaults if file doesn't exist
        return cls()

    @classmethod
    def load_from_env(cls, config: EmbeddingConfig | None = None) -> EmbeddingConfig:
        """Load configuration from environment variables.

        Environment variables (MAHAVISHNU_EMBEDDINGS_ prefix):
        - MODEL: fleet embedding model name
        - DIMENSIONS: fleet index width
        - OPENAI_API_KEY: OpenAI API key
        - BATCH_SIZE: batch size

        Args:
            config: Existing config to overlay onto. Defaults to a fresh
                instance carrying the model defaults.

        Returns:
            EmbeddingConfig instance
        """
        if config is None:
            config = cls()

        # Model
        if model_env := os.getenv("MAHAVISHNU_EMBEDDINGS_MODEL"):
            config.model = model_env

        # Dimensions (ignore malformed or out-of-range values)
        if dimensions_env := os.getenv("MAHAVISHNU_EMBEDDINGS_DIMENSIONS"):
            try:
                dimensions = int(dimensions_env)
            except ValueError:
                pass  # Use default
            else:
                if 1 <= dimensions <= _MAX_DIMENSIONS:
                    config.dimensions = dimensions

        # OpenAI
        if api_key := os.getenv("MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY"):
            config.openai_api_key = api_key

        # Batch size (ignore malformed or out-of-range values)
        if batch_size_env := os.getenv("MAHAVISHNU_EMBEDDINGS_BATCH_SIZE"):
            try:
                batch_size = int(batch_size_env)
            except ValueError:
                pass  # Use default
            else:
                if 1 <= batch_size <= 256:
                    config.batch_size = batch_size

        return config

    @classmethod
    def load(cls, settings_dir: Path | str | None = None) -> EmbeddingConfig:
        """Load configuration using Oneiric layered pattern.

        Order:
        1. Default values (in this model)
        2. settings/mahavishnu.yaml
        3. settings/embeddings.yaml
        4. settings/local.yaml
        5. Environment variables

        Args:
            settings_dir: Directory holding the settings files. Defaults to
                the repository's ``settings/`` directory so loading does
                not depend on the process working directory.

        Returns:
            EmbeddingConfig instance
        """
        base = (
            Path(settings_dir) if settings_dir is not None else _default_settings_dir()
        )
        merged: dict[str, Any] = {}
        for filename in ("mahavishnu.yaml", "embeddings.yaml", "local.yaml"):
            path = base / filename
            if not path.exists():
                continue
            try:
                merged.update(cls._read_yaml_section(path, allow_flat=False))
            except (OSError, yaml.YAMLError, ValueError) as e:  # skip unreadable layer
                logger.debug("Config file skipped: %s", e)

        config = cls(**merged) if merged else cls()

        # Override with environment variables
        return cls.load_from_env(config)

    def to_oneiric_settings(self) -> _OneiricEmbeddingSettings:
        """Build the oneiric probe-chain settings from this configuration.

        The installed oneiric ``EmbeddingSettings`` configures the probe
        chain (``llama_cpp``, ``minimax``, ``model2vec``, ``mock``) and
        exposes no model or OpenAI fields. The fleet width is the one
        shared knob: wire it to ``mock_dimension`` so a fallback vector
        matches the configured index width instead of oneiric's 384
        default. The non-fleet probe legs are disabled by default --
        their models (local llama.cpp ``nomic-embed-text``, MiniMax
        ``embo-01``, model2vec potion) do not share the fleet width --
        so the no-credential fallback is the deterministic mock at the
        configured width.
        """
        return _OneiricEmbeddingSettings(
            mock_dimension=self.dimensions,
            llama_cpp_enabled=False,
            minimax_enabled=False,
            model2vec_enabled=False,
        )

    def to_openai_settings(self) -> OpenAIEmbeddingSettings:
        """Build oneiric's OpenAI embedding settings from this configuration.

        This is the shared client settings object the fleet model,
        width and credential belong on: ``dimensions`` asks the API for
        the fleet width (e.g. 1024 from ``text-embedding-3-large``'s
        native 3072).
        """
        return OpenAIEmbeddingSettings(
            model=self.model,
            dimensions=self.dimensions,
            batch_size=self.batch_size,
            api_key=SecretStr(self.openai_api_key) if self.openai_api_key else None,
        )


# Global configuration singleton (lazy-loaded)
_embedding_config: EmbeddingConfig | None = None


def get_embedding_config() -> EmbeddingConfig:
    """Get global embedding configuration (Oneiric pattern).

    Returns:
        EmbeddingConfig loaded from file/env/defaults
    """
    global _embedding_config

    if _embedding_config is None:
        _embedding_config = EmbeddingConfig.load()

    return _embedding_config


# Process-wide cache of embedding services keyed by resolved config fields.
# Reusing the service reuses the underlying OpenAI adapter/client, avoiding
# a fresh client (and paid warmup request) per helper or MCP call.
_embedding_services: dict[tuple[str, int, int, str | None], EmbeddingService] = {}


def _service_cache_key(config: EmbeddingConfig) -> tuple[str, int, int, str | None]:
    return (config.model, config.dimensions, config.batch_size, config.openai_api_key)


def _get_or_create_service(config: EmbeddingConfig) -> EmbeddingService:
    key = _service_cache_key(config)
    service = _embedding_services.get(key)
    if service is None:
        service = EmbeddingService(config=config)
        _embedding_services[key] = service
    return service


async def close_embedding_services() -> None:
    """Close and clear all cached embedding services."""
    services = list(_embedding_services.values())
    _embedding_services.clear()
    for service in services:
        await service.cleanup()


async def get_embeddings_with_oneiric(
    texts: list[str],
    config: EmbeddingConfig | None = None,
) -> list[list[float]]:
    """Generate embeddings using Oneiric configuration.

    This is the main entry point for embeddings in the Mahavishun ecosystem,
    following Oneiric patterns for configuration loading.

    Args:
        texts: List of text strings to embed
        config: Explicit config (or None to auto-load using Oneiric pattern)

    Returns:
        List of embedding vectors

    Raises:
        EmbeddingServiceError: If embedding generation fails

    Example:
        >>> from mahavishnu.core.embeddings_oneiric import get_embeddings_with_oneiric
        >>> embeddings = await get_embeddings_with_oneiric(["hello", "world"])
        >>> len(embeddings)
        2
        >>> len(embeddings[0])
        1024
    """
    if config is None:
        config = get_embedding_config()

    service = _get_or_create_service(config)

    # Generate embeddings
    result = await service.embed(texts)

    return result.embeddings


class OneiricEmbeddingsAdapter:
    """Oneiric-compatible embeddings adapter for MCP integration.

    This adapter provides a Oneiric-integrated interface for embeddings
    that can be exposed as an MCP tool or used in other components.
    """

    def __init__(self, config: EmbeddingConfig | None = None):
        """Initialize Oneiric embeddings adapter.

        Args:
            config: Embedding configuration (or None to auto-load)
        """
        self.config = config or get_embedding_config()
        self._service: EmbeddingService | None = None

    async def _get_service(self) -> EmbeddingService:
        """Lazy-load the embedding service."""
        if self._service is None:
            self._service = EmbeddingService(config=self.config)
        return self._service

    async def cleanup(self) -> None:
        """Release the underlying embedding service's resources."""
        if self._service is not None:
            await self._service.cleanup()
            self._service = None

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for texts.

        Args:
            texts: List of text strings to embed

        Returns:
            List of embedding vectors
        """
        service = await self._get_service()
        result = await service.embed(texts)
        return result.embeddings

    async def embed_single(self, text: str) -> list[float]:
        """Generate embedding for a single text.

        Args:
            text: Text string to embed

        Returns:
            Embedding vector
        """
        embeddings = await self.embed([text])
        return embeddings[0]

    def get_provider_info(self) -> dict[str, str]:
        """Get information about current embedding provider.

        Returns:
            Dictionary with provider info
        """
        active_backend = (
            self._service.backend_name() if self._service is not None else None
        )
        if isinstance(active_backend, str) and active_backend != "uninitialized":
            backend = active_backend
        else:
            backend = "openai" if self.config.openai_api_key else "oneiric"
        return {
            "provider": backend,
            "model": self.config.model,
            "dimensions": str(self.config.dimensions),
            "batch_size": str(self.config.batch_size),
        }

    def is_available(self) -> bool:
        """Check if embeddings are available.

        Returns:
            True if at least one embedding provider is registered.
        """
        # Delegate to the service's ``get_available_providers()`` probe
        # (truthy when ≥ 1 provider, falsy when the chain is empty).
        # This matches the contract exercised by
        # ``test_core_embeddings_oneiric.TestOneiricEmbeddingsAdapter``
        # which wires a MagicMock with ``get_available_providers`` as the
        # source of truth. The legacy ``service.is_available()`` shortcut
        # returned a MagicMock object (always truthy) and broke the
        # ``is True is False`` identity assertions.
        if self._service is None:
            self._service = EmbeddingService(config=self.config)
        providers = self._service.get_available_providers()
        return bool(providers)


# MCP tool integration (optional)
async def mcp_tool_get_embeddings(
    texts: list[str],
    provider: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """MCP tool for generating embeddings.

    Args:
        texts: List of text strings
        provider: Deprecated provider hint, validated against
            :class:`EmbeddingProvider` for compatibility; it does not
            change backend selection or the reported provider
        model: Model name override

    Returns:
        Dictionary with embeddings and metadata

    Example (MCP call):
        {
            "method": "tools/call",
            "params": {
                "name": "get_embeddings",
                "arguments": {
                    "texts": ["hello world"]
                }
            }
        }
    """
    config = get_embedding_config()

    if provider:
        try:
            _ = EmbeddingProvider(provider)
        except ValueError:
            raise ValueError(f"Invalid provider: {provider}") from None

    if model:
        config = config.model_copy(update={"model": model})

    # Generate embeddings through the cached service for this config.
    service = _get_or_create_service(config)
    result = await service.embed(texts)
    embeddings = result.embeddings
    active_backend = service.backend_name()
    resolved_provider = (
        active_backend
        if isinstance(active_backend, str) and active_backend != "uninitialized"
        else ("openai" if config.openai_api_key else "oneiric")
    )

    return {
        "embeddings": embeddings,
        "model": config.model,
        "provider": resolved_provider,
        "dimension": len(embeddings[0]) if embeddings else 0,
    }
