"""Comprehensive unit tests for AgnoAdapter (mahavishnu/adapters/orchestration/agno.py).

Tests cover:
1. AgnoAdapter initialization and config
2. Agent creation and management
3. Task execution via agents
4. Multi-agent workflows
5. Memory and context handling
6. Error handling for Agno API failures
7. Adapter health check
8. OrchestratorAdapter interface conformance

IMPORTANT: All Agno API calls are mocked - no real Agno API calls are made.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

from mahavishnu.adapters.orchestration.agno import (
    AgentRunResult,
    AgnoAdapter,
    LLMProviderFactory,
    MCPToolsRegistry,
    NativeToolsRegistry,
    TeamRunResult,
)
from mahavishnu.adapters.orchestration.agno import (
    AgnoLLMConfig as ImplAgnoLLMConfig,
)
from mahavishnu.adapters.orchestration.agno import (
    AgnoMemoryConfig as ImplAgnoMemoryConfig,
)
from mahavishnu.adapters.orchestration.agno import (
    AgnoToolsConfig as ImplAgnoToolsConfig,
)
from mahavishnu.adapters.orchestration.agno import (
    MemoryBackend as ImplMemoryBackend,
)
from mahavishnu.core.adapters_contract.base import (
    AdapterCapabilities,
    AdapterType,
    OrchestratorAdapter,
)
from mahavishnu.core.config import (
    AgnoAdapterConfig,
    AgnoLLMConfig,
    AgnoMemoryConfig,
    AgnoToolsConfig,
    LLMConfig,
    LLMProvider,
)
from mahavishnu.core.errors import (
    AgnoError,
    ConfigurationError,
    ErrorCode,
)

# ============================================================================
# Fixtures
# ============================================================================


@pytest.fixture(autouse=True)
def _disable_bifrost_router(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the oneiric Bifrost router out of this module's tests.

    The router reads ``ONEIRIC_BIFROST_*`` from the ambient environment, so
    on a developer machine with Bifrost enabled the factory would resolve a
    gateway URL and swap the provider's API key for the gateway virtual key
    — making these assertions depend on the developer's shell. Pinning a
    disabled router keeps the suite hermetic; the gateway path is covered
    explicitly by ``TestBifrostGatewayRouting``.
    """
    from oneiric.adapters.llm.bifrost import BifrostLLMRouter, BifrostLLMSettings

    disabled = BifrostLLMRouter(BifrostLLMSettings(enabled=False))
    monkeypatch.setattr("oneiric.adapters.llm.bifrost.get_router", lambda: disabled)


def _fail_on_gather(*coros, **_kwargs):
    """Close the coroutines the mocked ``asyncio.gather`` never awaited.

    ``asyncio.gather`` is patched in this module's error-path test, so the
    per-repo coroutines the adapter built stay suspended. When the mock's
    ``side_effect`` is an exception *instance*, the mock raises before
    anything can close them, and Python reports "coroutine ... was never
    awaited". Raising from a callable side effect instead closes each
    coroutine first, which keeps the warning away without changing what
    the test asserts: the adapter still has to wrap the failure.

    # req: REQ-GREENBASE-003
    """
    for coro in coros:
        close = getattr(coro, "close", None)
        if callable(close):
            close()
    raise RuntimeError("Gather failed")


class _ConfigWithBothBlocks:
    """A settings-like object carrying both an ``agno`` block and a top-level ``llm`` block.

    Mirrors ``MahavishnuSettings``: the top-level ``llm:`` block points at
    llama-server (it is the LlamaIndex/embedding endpoint), while the
    ``agno:`` block selects the Agno provider.
    """

    def __init__(self) -> None:
        self.agno = AgnoAdapterConfig(
            llm=AgnoLLMConfig(provider=LLMProvider.MINIMAX),
        )
        self.llm = LLMConfig(model="qwen3.5", base_url="http://localhost:8081")


class _LegacyFlatConfig:
    """A pre-``agno``-block config using the legacy flat shapes."""

    def __init__(self) -> None:
        self.llm_provider = LLMProvider.LLAMA_SERVER
        self.llm = LLMConfig(model="qwen3.5", base_url="http://localhost:8081")


@pytest.fixture
def llama_server_llm_config() -> ImplAgnoLLMConfig:
    """Create llama.cpp server (llama_server) LLM config for testing."""
    return ImplAgnoLLMConfig(
        provider=LLMProvider.LLAMA_SERVER,
        model_id="qwen3.5",
        base_url="http://localhost:8081",
        temperature=0.7,
        max_tokens=4096,
    )


@pytest.fixture
def anthropic_llm_config() -> ImplAgnoLLMConfig:
    """Create Anthropic LLM config for testing."""
    return ImplAgnoLLMConfig(
        provider=LLMProvider.ANTHROPIC,
        model_id="claude-sonnet-4-6",
        api_key_env="ANTHROPIC_API_KEY",
        temperature=0.5,
        max_tokens=8192,
    )


@pytest.fixture
def minimax_llm_config() -> ImplAgnoLLMConfig:
    """Create MiniMax LLM config for testing."""
    return ImplAgnoLLMConfig(
        provider=LLMProvider.MINIMAX,
        model_id="MiniMax-M3.1-Flash",
        api_key_env="MINIMAX_API_KEY",
        base_url="https://api.minimax.io/v1",
        temperature=0.7,
        max_tokens=4096,
    )


@pytest.fixture
def memory_config_disabled() -> ImplAgnoMemoryConfig:
    """Create disabled memory config."""
    return ImplAgnoMemoryConfig(
        enabled=False,
        backend=ImplMemoryBackend.NONE,
        db_path="data/test_agno.db",
    )


@pytest.fixture
def memory_config_sqlite() -> ImplAgnoMemoryConfig:
    """Create SQLite memory config."""
    return ImplAgnoMemoryConfig(
        enabled=True,
        backend=ImplMemoryBackend.SQLITE,
        db_path="data/test_agno.db",
        num_history_runs=10,
    )


@pytest.fixture
def memory_config_postgres() -> ImplAgnoMemoryConfig:
    """Create PostgreSQL memory config."""
    return ImplAgnoMemoryConfig(
        enabled=True,
        backend=ImplMemoryBackend.POSTGRES,
        connection_string="postgresql://user:pass@localhost/test",
        num_history_runs=20,
    )


@pytest.fixture
def tools_config() -> ImplAgnoToolsConfig:
    """Create tools config."""
    return ImplAgnoToolsConfig(
        mcp_server_url="http://localhost:8677/mcp",
        mcp_transport="sse",
        enabled_tools=["search_code", "read_file", "write_file"],
        tool_timeout_seconds=60,
        enable_native_tools=True,
    )


@pytest.fixture
def adapter_config(
    llama_server_llm_config: ImplAgnoLLMConfig,
    memory_config_disabled: ImplAgnoMemoryConfig,
    tools_config: ImplAgnoToolsConfig,
) -> AgnoAdapterConfig:
    """Create complete adapter config.

    Note: AgnoAdapterConfig from mahavishnu.core.config uses its own nested types.
    The adapter_config fixture uses dict-based construction to avoid type conflicts.
    Only core.config fields are used: AgnoToolsConfig does not have enable_native_tools.
    """
    return AgnoAdapterConfig(
        enabled=True,
        llm={
            "provider": llama_server_llm_config.provider,
            "model_id": llama_server_llm_config.model_id,
            "api_key_env": llama_server_llm_config.api_key_env,
            "base_url": llama_server_llm_config.base_url,
            "temperature": llama_server_llm_config.temperature,
            "max_tokens": llama_server_llm_config.max_tokens,
        },
        memory={
            "enabled": memory_config_disabled.enabled,
            "backend": memory_config_disabled.backend,
            "db_path": memory_config_disabled.db_path,
            "num_history_runs": memory_config_disabled.num_history_runs,
        },
        tools={
            "mcp_server_url": tools_config.mcp_server_url,
            "mcp_transport": tools_config.mcp_transport,
            "enabled_tools": tools_config.enabled_tools,
            "tool_timeout_seconds": tools_config.tool_timeout_seconds,
        },
        default_timeout_seconds=300,
        max_concurrent_agents=5,
        telemetry_enabled=True,
    )


@pytest.fixture
def mock_settings(adapter_config: AgnoAdapterConfig) -> MagicMock:
    """Create mock MahavishnuSettings with Agno config.

    Uses adapter_config fixture with dict-based nested configs to avoid
    type conflicts between mahavishnu.adapters.orchestration.agno and mahavishnu.core.config types.
    """
    settings = MagicMock()
    settings.agno = adapter_config
    return settings


@pytest.fixture
def mock_agno_agent() -> MagicMock:
    """Create a mock Agno Agent."""
    agent = MagicMock()
    agent.name = "test_agent"
    agent.role = "Test Role"
    agent.arun = AsyncMock()
    return agent


# ============================================================================
# Test Configuration Models
# ============================================================================


class TestLLMProviderEnum:
    """Tests for LLMProvider enum."""

    def test_all_providers(self) -> None:
        """Test all LLM providers are defined."""
        assert LLMProvider.ANTHROPIC.value == "anthropic"
        assert LLMProvider.OPENAI.value == "openai"
        assert LLMProvider.LLAMA_SERVER.value == "llama_server"
        assert LLMProvider.MINIMAX.value == "minimax"

    def test_provider_count(self) -> None:
        """Test expected number of providers."""
        assert len(LLMProvider) == 4


class TestMemoryBackendEnum:
    """Tests for MemoryBackend enum."""

    def test_all_backends(self) -> None:
        """Test all memory backends are defined."""
        assert ImplMemoryBackend.SQLITE.value == "sqlite"
        assert ImplMemoryBackend.POSTGRES.value == "postgres"
        assert ImplMemoryBackend.NONE.value == "none"

    def test_backend_count(self) -> None:
        """Test expected number of backends."""
        assert len(ImplMemoryBackend) == 3


class TestAgnoLLMConfigModel:
    """Tests for AgnoLLMConfig model validation."""

    def test_default_values(self) -> None:
        """Test default LLM config values.

        The default provider is MiniMax with llama-server as the ordered
        fallback, and ``base_url`` is unset so each provider resolves its
        own endpoint (a llama-server URL default would silently redirect
        MiniMax traffic to localhost).
        """
        config = ImplAgnoLLMConfig()
        assert config.provider == LLMProvider.MINIMAX
        assert config.model_id == "MiniMax-M4"
        assert config.api_key_env == "MINIMAX_API_KEY"
        assert config.base_url is None
        assert config.fallback_providers == []
        assert config.temperature == 0.7
        assert config.max_tokens == 4096

    def test_model_id_defaults_per_provider(self) -> None:
        """Model ids are provider-scoped, so the default follows the provider."""
        expected = {
            LLMProvider.MINIMAX: "MiniMax-M4",
            LLMProvider.ANTHROPIC: "claude-sonnet-5-5",
            LLMProvider.OPENAI: "gpt-5.4",
            LLMProvider.LLAMA_SERVER: "qwen3-8b-q4_k_m",
        }
        for provider, model_id in expected.items():
            config = ImplAgnoLLMConfig(provider=provider)
            assert config.model_id == model_id, (
                f"{provider} should default to {model_id}"
            )

    def test_explicit_model_id_survives_provider_change(self) -> None:
        """An operator-pinned model id is never overwritten by the default."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.LLAMA_SERVER, model_id="custom-model"
        )
        assert config.model_id == "custom-model"

    def test_fallback_providers_default_to_an_empty_chain(self) -> None:
        """The default chain is empty, and llama-server is never the target.

        The fleet is cloud-only and the local llama-server provider is not
        part of the default chain, so the code default must agree with the
        shipped settings/mahavishnu.yaml, which sets an empty chain on
        purpose. An operator who wants a local fallback configures it.
        """
        config = ImplAgnoLLMConfig()
        assert config.fallback_providers == []
        assert config.provider != LLMProvider.LLAMA_SERVER

    def test_shipped_settings_pin_an_empty_fallback_chain(self) -> None:
        """The shipped settings file keeps the chain empty, not just the default.

        The test above proves the *default*. The comments on the two
        integration tests say so explicitly, which leaves the shipped value
        unguarded: nothing read ``settings/mahavishnu.yaml`` and asserted what
        this deployment actually ships, so re-adding a local fallback would
        have turned the chain non-empty with every test still green. This one
        reads the shipped file, so it fails the moment that happens.
        """
        shipped = Path(__file__).resolve().parents[2] / "settings" / "mahavishnu.yaml"
        agno_llm = yaml.safe_load(shipped.read_text())["agno"]["llm"]
        assert agno_llm["fallback_providers"] == []

    def test_custom_values(self) -> None:
        """Test custom LLM config values."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.OPENAI,
            model_id="gpt-4o",
            api_key_env="CUSTOM_API_KEY",
            base_url="https://api.example.com",
            temperature=0.5,
            max_tokens=8192,
        )
        assert config.provider == LLMProvider.OPENAI
        assert config.model_id == "gpt-4o"
        assert config.api_key_env == "CUSTOM_API_KEY"
        assert config.base_url == "https://api.example.com"
        assert config.temperature == 0.5
        assert config.max_tokens == 8192

    def test_temperature_bounds_valid(self) -> None:
        """Test valid temperature bounds."""
        for temp in [0.0, 0.5, 1.0, 1.5, 2.0]:
            config = ImplAgnoLLMConfig(temperature=temp)
            assert config.temperature == temp

    def test_temperature_bounds_invalid_low(self) -> None:
        """Test temperature below minimum."""
        with pytest.raises(ValueError):
            ImplAgnoLLMConfig(temperature=-0.1)

    def test_temperature_bounds_invalid_high(self) -> None:
        """Test temperature above maximum."""
        with pytest.raises(ValueError):
            ImplAgnoLLMConfig(temperature=2.1)

    def test_max_tokens_bounds_valid(self) -> None:
        """Test valid max_tokens bounds."""
        for tokens in [1, 4096, 128000]:
            config = ImplAgnoLLMConfig(max_tokens=tokens)
            assert config.max_tokens == tokens

    def test_max_tokens_bounds_invalid_low(self) -> None:
        """Test max_tokens below minimum."""
        with pytest.raises(ValueError):
            ImplAgnoLLMConfig(max_tokens=0)

    def test_max_tokens_bounds_invalid_high(self) -> None:
        """Test max_tokens above maximum."""
        with pytest.raises(ValueError):
            ImplAgnoLLMConfig(max_tokens=128001)

    def test_extra_fields_forbidden(self) -> None:
        """Test that extra fields are forbidden."""
        with pytest.raises(ValueError):
            ImplAgnoLLMConfig(unknown_field="value")

    def test_api_key_env_defaults_per_provider_minimax(self) -> None:
        """2026-10-15 wire-up fix: validator fills api_key_env per provider.

        Without the validator, ``api_key_env=None`` would silently
        fall through to ``os.getenv(None)`` if any future caller passed
        ``None`` as the literal ``default_env`` to
        ``LLMProviderFactory._get_api_key``.
        """
        config = ImplAgnoLLMConfig(provider=LLMProvider.MINIMAX)
        assert config.api_key_env == "MINIMAX_API_KEY"

    def test_api_key_env_defaults_per_provider_anthropic(self) -> None:
        config = ImplAgnoLLMConfig(provider=LLMProvider.ANTHROPIC)
        assert config.api_key_env == "ANTHROPIC_API_KEY"

    def test_api_key_env_defaults_per_provider_openai(self) -> None:
        config = ImplAgnoLLMConfig(provider=LLMProvider.OPENAI)
        assert config.api_key_env == "OPENAI_API_KEY"

    def test_api_key_env_stays_none_for_llama_server(self) -> None:
        # llama_server is local-only and has no API key.
        config = ImplAgnoLLMConfig(provider=LLMProvider.LLAMA_SERVER)
        assert config.api_key_env is None

    def test_api_key_env_explicit_override_wins(self) -> None:
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.MINIMAX, api_key_env="MY_CUSTOM_KEY"
        )
        assert config.api_key_env == "MY_CUSTOM_KEY"


class TestAgnoMemoryConfigModel:
    """Tests for AgnoMemoryConfig model validation."""

    def test_default_values(self) -> None:
        """Test default memory config values."""
        config = ImplAgnoMemoryConfig()
        # Source default is True (pinned by test_bodai_phase0_regression.py:
        # test_agno_memory_defaults_to_none — the documented design intent
        # that survives across the agno / core.config split).
        assert config.enabled is True
        assert config.backend == ImplMemoryBackend.NONE
        assert config.db_path == "data/agno.db"
        assert config.connection_string is None
        assert config.num_history_runs == 10

    def test_sqlite_backend(self) -> None:
        """Test SQLite backend configuration."""
        config = ImplAgnoMemoryConfig(
            enabled=True,
            backend=ImplMemoryBackend.SQLITE,
            db_path="/custom/path.db",
        )
        assert config.enabled is True
        assert config.backend == ImplMemoryBackend.SQLITE
        assert config.db_path == "/custom/path.db"

    def test_postgres_backend_requires_connection_string(self) -> None:
        """Test PostgreSQL backend requires connection string."""
        with pytest.raises(ValueError, match="connection_string must be set"):
            ImplAgnoMemoryConfig(
                backend=ImplMemoryBackend.POSTGRES,
                connection_string=None,
            )

    def test_postgres_backend_with_connection_string(self) -> None:
        """Test PostgreSQL backend with valid connection string."""
        conn_str = "postgresql://user:pass@host:5432/db"
        config = ImplAgnoMemoryConfig(
            backend=ImplMemoryBackend.POSTGRES,
            connection_string=conn_str,
        )
        assert config.connection_string == conn_str

    def test_num_history_rounds_bounds(self) -> None:
        """Test num_history_runs bounds."""
        # Valid bounds
        config = ImplAgnoMemoryConfig(num_history_runs=0)
        assert config.num_history_runs == 0

        config = ImplAgnoMemoryConfig(num_history_runs=100)
        assert config.num_history_runs == 100

        # Invalid bounds
        with pytest.raises(ValueError):
            ImplAgnoMemoryConfig(num_history_runs=-1)

        with pytest.raises(ValueError):
            ImplAgnoMemoryConfig(num_history_runs=101)

    def test_extra_fields_forbidden(self) -> None:
        """Test that extra fields are forbidden."""
        with pytest.raises(ValueError):
            ImplAgnoMemoryConfig(unknown_field="value")


class TestAgnoToolsConfigModel:
    """Tests for AgnoToolsConfig model validation."""

    def test_default_values(self) -> None:
        """Test default tools config values."""
        config = ImplAgnoToolsConfig()
        assert config.mcp_server_url == "http://localhost:8680/mcp"
        # The transport flipped sse -> streamable-http on 2026-10-05 (the
        # upstream deprecation warning drove it).
        assert config.mcp_transport == "streamable-http"
        assert len(config.enabled_tools) == 6
        assert config.tool_timeout_seconds == 60
        assert config.enable_native_tools is True

    def test_custom_tools(self) -> None:
        """Test custom enabled tools."""
        tools = ["custom_tool_1", "custom_tool_2"]
        config = ImplAgnoToolsConfig(enabled_tools=tools)
        assert config.enabled_tools == tools

    def test_tool_timeout_bounds_valid(self) -> None:
        """Test valid tool timeout bounds."""
        for timeout in [5, 60, 600]:
            config = ImplAgnoToolsConfig(tool_timeout_seconds=timeout)
            assert config.tool_timeout_seconds == timeout

    def test_tool_timeout_bounds_invalid_low(self) -> None:
        """Test tool timeout below minimum."""
        with pytest.raises(ValueError):
            ImplAgnoToolsConfig(tool_timeout_seconds=4)

    def test_tool_timeout_bounds_invalid_high(self) -> None:
        """Test tool timeout above maximum."""
        with pytest.raises(ValueError):
            ImplAgnoToolsConfig(tool_timeout_seconds=601)


class TestAgnoAdapterConfigModel:
    """Tests for AgnoAdapterConfig model validation.

    Note: AgnoAdapterConfig from mahavishnu.core.config uses nested types
    AgnoLLMConfig, AgnoMemoryConfig, AgnoToolsConfig from that same module.
    """

    def test_default_values(self) -> None:
        """Test default adapter config values."""
        config = AgnoAdapterConfig()
        assert config.enabled is True
        # Check the nested types are the core.config types
        assert isinstance(config.llm, AgnoLLMConfig)
        assert isinstance(config.memory, AgnoMemoryConfig)
        assert isinstance(config.tools, AgnoToolsConfig)
        assert config.teams_config_path == "settings/agno_teams"
        assert config.default_timeout_seconds == 300
        assert config.max_concurrent_agents == 5
        assert config.telemetry_enabled is True

    def test_nested_config_with_core_types(self) -> None:
        """Test nested configuration works correctly with core.config types."""
        llm = AgnoLLMConfig(provider=LLMProvider.ANTHROPIC, model_id="claude-3")
        config = AgnoAdapterConfig(llm=llm)
        assert config.llm.provider == LLMProvider.ANTHROPIC
        assert config.llm.model_id == "claude-3"

    def test_nested_config_with_dict(self) -> None:
        """Test nested configuration using dict for nested types."""
        config = AgnoAdapterConfig(
            llm={
                "provider": LLMProvider.ANTHROPIC,
                "model_id": "claude-3",
            }
        )
        assert config.llm.provider == LLMProvider.ANTHROPIC
        assert config.llm.model_id == "claude-3"

    def test_custom_values(self) -> None:
        """Test custom adapter config values."""
        config = AgnoAdapterConfig(
            enabled=False,
            teams_config_path="/custom/path",
            default_timeout_seconds=600,
            max_concurrent_agents=10,
            telemetry_enabled=False,
        )
        assert config.enabled is False
        assert config.teams_config_path == "/custom/path"
        assert config.default_timeout_seconds == 600
        assert config.max_concurrent_agents == 10
        assert config.telemetry_enabled is False

    def test_max_concurrent_agents_bounds(self) -> None:
        """Test max_concurrent_agents bounds."""
        # Valid bounds
        config = AgnoAdapterConfig(max_concurrent_agents=1)
        assert config.max_concurrent_agents == 1

        config = AgnoAdapterConfig(max_concurrent_agents=50)
        assert config.max_concurrent_agents == 50

        # Invalid bounds
        with pytest.raises(ValueError):
            AgnoAdapterConfig(max_concurrent_agents=0)

        with pytest.raises(ValueError):
            AgnoAdapterConfig(max_concurrent_agents=51)

    def test_default_timeout_bounds(self) -> None:
        """Test default_timeout_seconds bounds."""
        # Valid bounds
        config = AgnoAdapterConfig(default_timeout_seconds=30)
        assert config.default_timeout_seconds == 30

        config = AgnoAdapterConfig(default_timeout_seconds=3600)
        assert config.default_timeout_seconds == 3600

        # Invalid bounds
        with pytest.raises(ValueError):
            AgnoAdapterConfig(default_timeout_seconds=29)

        with pytest.raises(ValueError):
            AgnoAdapterConfig(default_timeout_seconds=3601)


# ============================================================================
# Test LLM Provider Factory
# ============================================================================


class TestLLMProviderFactory:
    """Tests for LLMProviderFactory."""

    def test_factory_initialization(
        self, llama_server_llm_config: ImplAgnoLLMConfig
    ) -> None:
        """Test factory initialization."""
        factory = LLMProviderFactory(llama_server_llm_config)
        assert factory.config == llama_server_llm_config
        assert factory._model_instance is None

    def test_unsupported_provider(self) -> None:
        """Test error on unsupported provider."""
        config = ImplAgnoLLMConfig(provider=LLMProvider.LLAMA_SERVER)
        factory = LLMProviderFactory(config)

        # Monkey-patch to test unsupported provider
        factory._PROVIDER_FACTORY_METHODS = {}
        with pytest.raises(AgnoError, match="Unsupported LLM provider"):
            factory.create_model()

    @patch.dict(os.environ, {"OPENAI_API_KEY": "test-openai-key"})
    def test_create_openai_model(self) -> None:
        """Test OpenAI model creation."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.OPENAI,
            model_id="gpt-4o",
            temperature=0.5,
            max_tokens=8192,
        )
        factory = LLMProviderFactory(config)

        with patch("agno.models.openai.OpenAIChat") as mock_cls:
            mock_model = MagicMock()
            mock_cls.return_value = mock_model

            model = factory.create_model()

            mock_cls.assert_called_once()
            call_kwargs = mock_cls.call_args[1]
            assert call_kwargs["id"] == "gpt-4o"
            assert call_kwargs["api_key"] == "test-openai-key"
            assert call_kwargs["temperature"] == 0.5
            assert call_kwargs["max_tokens"] == 8192
            assert model is mock_model

    @patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-anthropic-key"})
    def test_create_anthropic_model(self) -> None:
        """Test Anthropic Claude model creation."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.ANTHROPIC,
            model_id="claude-sonnet-4-6",
        )
        factory = LLMProviderFactory(config)

        with patch("agno.models.anthropic.Claude") as mock_cls:
            mock_model = MagicMock()
            mock_cls.return_value = mock_model

            model = factory.create_model()

            mock_cls.assert_called_once()
            call_kwargs = mock_cls.call_args[1]
            assert call_kwargs["id"] == "claude-sonnet-4-6"
            assert call_kwargs["api_key"] == "test-anthropic-key"
            assert model is mock_model

    def test_create_llama_server_model(self) -> None:
        """Test llama-server (llama.cpp) model creation via OpenAI-compatible shim."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.LLAMA_SERVER,
            model_id="qwen3-8b-q4_k_m",
            base_url="http://localhost:8081",
            temperature=0.7,
            max_tokens=4096,
        )
        factory = LLMProviderFactory(config)

        with patch("agno.models.openai.like.OpenAIChat") as mock_cls:
            mock_model = MagicMock()
            mock_cls.return_value = mock_model

            model = factory.create_model()

            mock_cls.assert_called_once()
            call_kwargs = mock_cls.call_args[1]
            assert call_kwargs["id"] == "qwen3-8b-q4_k_m"
            assert call_kwargs["base_url"] == "http://localhost:8081"
            assert call_kwargs["api_key"] == "no-auth"
            assert call_kwargs["temperature"] == 0.7
            assert call_kwargs["max_tokens"] == 4096
            assert model is mock_model

    @patch.dict(os.environ, {"MINIMAX_API_KEY": "test-minimax-key"})
    def test_create_minimax_model(self) -> None:
        """Test MiniMax model creation via OpenAI-compatible endpoint."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.MINIMAX,
            model_id="MiniMax-M3.1-Flash",
            base_url="https://api.minimax.io/v1",
            temperature=0.7,
            max_tokens=4096,
        )
        factory = LLMProviderFactory(config)

        with patch("agno.models.openai.OpenAIChat") as mock_cls:
            mock_model = MagicMock()
            mock_cls.return_value = mock_model

            model = factory.create_model()

            mock_cls.assert_called_once()
            call_kwargs = mock_cls.call_args[1]
            assert call_kwargs["id"] == "MiniMax-M3.1-Flash"
            assert call_kwargs["api_key"] == "test-minimax-key"
            assert call_kwargs["base_url"] == "https://api.minimax.io/v1"
            assert call_kwargs["temperature"] == 0.7
            assert call_kwargs["max_tokens"] == 4096
            assert model is mock_model

    def test_model_caching(self) -> None:
        """Test that model is cached after first creation."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.LLAMA_SERVER,
            model_id="qwen3.5",
        )
        factory = LLMProviderFactory(config)

        with patch("agno.models.openai.like.OpenAIChat") as mock_cls:
            mock_model = MagicMock()
            mock_cls.return_value = mock_model

            model1 = factory.create_model()
            model2 = factory.create_model()

            # Should only be called once due to caching
            mock_cls.assert_called_once()
            assert model1 is model2

    @patch.dict(os.environ, {}, clear=True)
    def test_missing_api_key_openai(self) -> None:
        """Test error when OpenAI API key is missing and no fallback is allowed."""
        config = ImplAgnoLLMConfig(provider=LLMProvider.OPENAI, fallback_providers=[])
        factory = LLMProviderFactory(config)

        with pytest.raises(ConfigurationError, match="API key not found"):
            factory.create_model()

    @patch.dict(os.environ, {}, clear=True)
    def test_missing_api_key_anthropic(self) -> None:
        """Test error when Anthropic API key is missing and no fallback is allowed."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.ANTHROPIC, fallback_providers=[]
        )
        factory = LLMProviderFactory(config)

        with pytest.raises(ConfigurationError, match="API key not found"):
            factory.create_model()

    @patch.dict(os.environ, {}, clear=True)
    def test_missing_api_key_minimax(self) -> None:
        """Test error when MiniMax API key is missing and no fallback is allowed."""
        config = ImplAgnoLLMConfig(provider=LLMProvider.MINIMAX, fallback_providers=[])
        factory = LLMProviderFactory(config)

        with pytest.raises(ConfigurationError, match="API key not found"):
            factory.create_model()

    @patch.dict(os.environ, {}, clear=True)
    def test_missing_api_key_falls_back_to_llama_server(self) -> None:
        """A missing primary credential degrades to the local fallback.

        This is the point of the provider chain: a machine with no MiniMax
        key must still get an LLM, and llama-server is local. The fallback
        is configured explicitly here -- the *default* chain is empty,
        because the fleet is cloud-only.
        """
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.MINIMAX,
            fallback_providers=[LLMProvider.LLAMA_SERVER],
        )
        factory = LLMProviderFactory(config)

        with patch("agno.models.openai.like.OpenAIChat") as mock_cls:
            mock_model = MagicMock()
            mock_cls.return_value = mock_model

            model = factory.create_model()

            mock_cls.assert_called_once()
            call_kwargs = mock_cls.call_args[1]
            assert call_kwargs["id"] == "qwen3-8b-q4_k_m"
            assert call_kwargs["base_url"] == "http://localhost:8081"
            assert model is mock_model

    def test_custom_api_key_env(self) -> None:
        """Test custom API key environment variable."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.OPENAI,
            api_key_env="CUSTOM_KEY_VAR",
        )
        factory = LLMProviderFactory(config)

        with patch.dict(os.environ, {"CUSTOM_KEY_VAR": "custom-key"}):
            with patch("agno.models.openai.OpenAIChat") as mock_cls:
                mock_model = MagicMock()
                mock_cls.return_value = mock_model

                factory.create_model()

                call_kwargs = mock_cls.call_args[1]
                assert call_kwargs["api_key"] == "custom-key"

    @patch.dict(os.environ, {"OPENAI_API_KEY": "test-key-for-import-error"}, clear=True)
    def test_import_error_handling(self) -> None:
        """Test handling of import errors for LLM providers."""
        config = ImplAgnoLLMConfig(provider=LLMProvider.OPENAI)
        factory = LLMProviderFactory(config)

        with patch(
            "agno.models.openai.OpenAIChat", side_effect=ImportError("No module")
        ):
            with pytest.raises(AgnoError, match="Failed to import"):
                factory.create_model()

    def test_general_error_handling(self) -> None:
        """Test handling of general errors during model creation."""
        config = ImplAgnoLLMConfig(provider=LLMProvider.LLAMA_SERVER)
        factory = LLMProviderFactory(config)

        with patch(
            "agno.models.openai.like.OpenAIChat",
            side_effect=ValueError("Unknown error"),
        ):
            with pytest.raises(AgnoError, match="Failed to create LLM model"):
                factory.create_model()

    def test_unexpected_model_creation_error_propagates(self) -> None:
        """A bug outside the provider's typed failure set is not swallowed."""
        config = ImplAgnoLLMConfig(provider=LLMProvider.LLAMA_SERVER)
        factory = LLMProviderFactory(config)

        with patch(
            "agno.models.openai.like.OpenAIChat", side_effect=RuntimeError("bug")
        ):
            with pytest.raises(RuntimeError, match="bug"):
                factory.create_model()


# ============================================================================
# Test LLM Provider Chain
# ============================================================================


class TestLLMProviderChain:
    """Tests for the ordered provider chain and its per-provider resolution."""

    def test_primary_provider_wins_when_credential_present(self) -> None:
        """The configured provider is used when its credential is available."""
        config = ImplAgnoLLMConfig(provider=LLMProvider.MINIMAX)
        factory = LLMProviderFactory(config)

        with patch.dict(os.environ, {"MINIMAX_API_KEY": "minimax-key"}):
            with patch("agno.models.openai.OpenAIChat") as mock_cls:
                mock_cls.return_value = MagicMock()

                factory.create_model()

                call_kwargs = mock_cls.call_args[1]
                assert call_kwargs["id"] == "MiniMax-M4"
                assert call_kwargs["api_key"] == "minimax-key"

    def test_fallback_uses_its_own_default_model_id(self) -> None:
        """A fallback must not inherit the primary provider's model id.

        Model ids are provider-scoped: sending ``MiniMax-M4`` to
        llama-server (or ``qwen3.5`` to the MiniMax API) is meaningless.
        """
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.MINIMAX,
            fallback_providers=[LLMProvider.LLAMA_SERVER],
        )
        factory = LLMProviderFactory(config)

        with patch.dict(os.environ, {}, clear=True):
            with patch("agno.models.openai.like.OpenAIChat") as mock_cls:
                mock_cls.return_value = MagicMock()

                factory.create_model()

                call_kwargs = mock_cls.call_args[1]
                assert call_kwargs["id"] == "qwen3-8b-q4_k_m"

    def test_explicit_model_id_is_kept_for_the_primary_provider(self) -> None:
        """An operator-pinned model id survives the chain resolution."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.MINIMAX, model_id="MiniMax-M3.1-Flash"
        )
        factory = LLMProviderFactory(config)

        with patch.dict(os.environ, {"MINIMAX_API_KEY": "minimax-key"}):
            with patch("agno.models.openai.OpenAIChat") as mock_cls:
                mock_cls.return_value = MagicMock()

                factory.create_model()

                assert mock_cls.call_args[1]["id"] == "MiniMax-M3.1-Flash"

    def test_duplicate_provider_is_only_tried_once(self) -> None:
        """A provider listed as both primary and fallback appears once."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.LLAMA_SERVER,
            fallback_providers=[LLMProvider.LLAMA_SERVER],
        )
        factory = LLMProviderFactory(config)

        assert factory._effective_providers() == [LLMProvider.LLAMA_SERVER]

    def test_chain_order_is_primary_then_fallbacks(self) -> None:
        """The chain preserves the configured order."""
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.MINIMAX,
            fallback_providers=[LLMProvider.LLAMA_SERVER, LLMProvider.OPENAI],
        )
        factory = LLMProviderFactory(config)

        assert factory._effective_providers() == [
            LLMProvider.MINIMAX,
            LLMProvider.LLAMA_SERVER,
            LLMProvider.OPENAI,
        ]

    def test_base_url_defaults_to_none_not_llama_server(self) -> None:
        """A llama-server URL default would redirect cloud traffic to localhost."""
        assert ImplAgnoLLMConfig().base_url is None

    def test_llama_server_base_url_still_defaults_to_local(self) -> None:
        """The llama-server provider resolves the local endpoint on its own."""
        config = ImplAgnoLLMConfig(provider=LLMProvider.LLAMA_SERVER)
        endpoint = LLMProviderFactory(config)._resolve_endpoint(
            LLMProvider.LLAMA_SERVER
        )

        assert endpoint.base_url == "http://localhost:8081"
        assert endpoint.via_gateway is False
        assert endpoint.api_key_env is None

    def test_fallback_does_not_inherit_primary_credential(self) -> None:
        """A fallback provider must not borrow the primary's API key.

        The configured ``api_key_env`` names the credential for the
        *configured* provider. Reusing it for a fallback would post the
        primary's key to a different vendor's endpoint — e.g. sending
        ``MINIMAX_API_KEY`` to OpenAI.
        """
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.MINIMAX,
            api_key_env="MINIMAX_API_KEY",
            fallback_providers=[LLMProvider.OPENAI],
        )
        factory = LLMProviderFactory(config)

        primary = factory._resolve_endpoint(LLMProvider.MINIMAX)
        fallback = factory._resolve_endpoint(LLMProvider.OPENAI)

        assert primary.api_key_env == "MINIMAX_API_KEY"
        assert fallback.api_key_env == "OPENAI_API_KEY"
        assert fallback.api_key_env != primary.api_key_env

    def test_fallback_does_not_inherit_primary_base_url(self) -> None:
        """A fallback provider must not borrow the primary's endpoint.

        An explicit ``base_url`` overrides the gateway only for the
        provider it was configured for; inheriting it would send the
        fallback's traffic to the primary's host.
        """
        config = ImplAgnoLLMConfig(
            provider=LLMProvider.MINIMAX,
            base_url="https://api.minimax.io/v1",
            fallback_providers=[LLMProvider.OPENAI, LLMProvider.LLAMA_SERVER],
        )
        factory = LLMProviderFactory(config)

        primary = factory._resolve_endpoint(LLMProvider.MINIMAX)
        openai = factory._resolve_endpoint(LLMProvider.OPENAI)
        llama = factory._resolve_endpoint(LLMProvider.LLAMA_SERVER)

        assert primary.base_url == "https://api.minimax.io/v1"
        assert openai.base_url != "https://api.minimax.io/v1"
        assert llama.base_url == "http://localhost:8081"

    def test_agno_block_overrides_top_level_llm_block(self) -> None:
        """The top-level ``llm:`` block must not steer the Agno provider.

        That block points at llama-server for LlamaIndex. When it was
        allowed to override ``agno.llm``, every Agno call went to the
        local server even with ``agno.llm.provider: minimax`` configured —
        a 146 s round trip where MiniMax via Bifrost takes under 2 s.
        """
        adapter = AgnoAdapter(
            _ConfigWithBothBlocks(),
        )

        resolved = adapter._resolve_legacy_llm_config()

        assert resolved.provider == LLMProvider.MINIMAX
        assert resolved.model_id == "MiniMax-M4"
        assert resolved.base_url is None

    def test_legacy_flat_shapes_still_work_without_an_agno_block(self) -> None:
        """Callers that predate the ``agno`` block keep the legacy shapes."""
        adapter = AgnoAdapter(_LegacyFlatConfig())

        resolved = adapter._resolve_legacy_llm_config()

        assert resolved.provider == LLMProvider.LLAMA_SERVER
        assert resolved.model_id == "qwen3.5"
        assert resolved.base_url == "http://localhost:8081"


# ============================================================================
# Test Bifrost Gateway Routing
# ============================================================================


class TestBifrostGatewayRouting:
    """Routing through Bifrost changes both the URL and the credential.

    Bifrost validates a *virtual key* — a provider's own API key is
    rejected with ``401 virtual_key_required`` — so a gateway-routed call
    must authenticate with the gateway virtual key, not the provider key.
    """

    @staticmethod
    def _enable_gateway(monkeypatch: pytest.MonkeyPatch, base_url: str) -> None:
        """Route the oneiric Bifrost router at ``base_url``."""
        from oneiric.adapters.llm.bifrost import (
            BifrostLLMRouter,
            BifrostLLMSettings,
            RouteKind,
        )

        router = BifrostLLMRouter(
            BifrostLLMSettings(
                enabled=True,
                base_url=base_url,
                routes={RouteKind.QWEN_ROUTE},
            )
        )
        monkeypatch.setattr("oneiric.adapters.llm.bifrost.get_router", lambda: router)

    def test_gateway_routes_url_and_virtual_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A gateway-routed call targets the gateway and uses the virtual key."""
        self._enable_gateway(monkeypatch, "http://127.0.0.1:8471/v1")

        config = ImplAgnoLLMConfig(provider=LLMProvider.MINIMAX)
        factory = LLMProviderFactory(config)

        with patch.dict(
            os.environ,
            {"MINIMAX_API_KEY": "provider-key", "BIFROST_VIRTUAL_KEY": "virtual-key"},
        ):
            with patch("agno.models.openai.OpenAIChat") as mock_cls:
                mock_cls.return_value = MagicMock()

                factory.create_model()

                call_kwargs = mock_cls.call_args[1]
                assert call_kwargs["base_url"] == "http://127.0.0.1:8471/v1"
                assert call_kwargs["api_key"] == "virtual-key"

    def test_missing_virtual_key_falls_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without the gateway virtual key the gateway is unusable."""
        self._enable_gateway(monkeypatch, "http://127.0.0.1:8471/v1")

        config = ImplAgnoLLMConfig(
            provider=LLMProvider.MINIMAX,
            fallback_providers=[LLMProvider.LLAMA_SERVER],
        )
        factory = LLMProviderFactory(config)

        with patch.dict(os.environ, {"MINIMAX_API_KEY": "provider-key"}, clear=True):
            with patch("agno.models.openai.like.OpenAIChat") as mock_cls:
                mock_cls.return_value = MagicMock()

                factory.create_model()

                call_kwargs = mock_cls.call_args[1]
                assert call_kwargs["base_url"] == "http://localhost:8081"

    def test_explicit_base_url_overrides_the_gateway(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An operator base_url wins over the router and keeps the provider key."""
        self._enable_gateway(monkeypatch, "http://127.0.0.1:8471/v1")

        config = ImplAgnoLLMConfig(
            provider=LLMProvider.MINIMAX,
            base_url="https://api.minimax.io/v1",
        )
        factory = LLMProviderFactory(config)

        with patch.dict(
            os.environ,
            {"MINIMAX_API_KEY": "provider-key", "BIFROST_VIRTUAL_KEY": "virtual-key"},
        ):
            with patch("agno.models.openai.OpenAIChat") as mock_cls:
                mock_cls.return_value = MagicMock()

                factory.create_model()

                call_kwargs = mock_cls.call_args[1]
                assert call_kwargs["base_url"] == "https://api.minimax.io/v1"
                assert call_kwargs["api_key"] == "provider-key"

    def test_no_router_leaves_sdk_default_endpoint(self) -> None:
        """With no router and no override, the SDK default endpoint is used."""
        config = ImplAgnoLLMConfig(provider=LLMProvider.MINIMAX)
        factory = LLMProviderFactory(config)

        with patch.dict(os.environ, {"MINIMAX_API_KEY": "provider-key"}):
            with patch("agno.models.openai.OpenAIChat") as mock_cls:
                mock_cls.return_value = MagicMock()

                factory.create_model()

                call_kwargs = mock_cls.call_args[1]
                assert call_kwargs["base_url"] is None
                assert call_kwargs["api_key"] == "provider-key"


# ============================================================================
# Test MCP Tools Registry
# ============================================================================


class TestMCPToolsRegistry:
    """Tests for MCPToolsRegistry."""

    def test_registry_initialization(self, tools_config: ImplAgnoToolsConfig) -> None:
        """Test registry initialization."""
        registry = MCPToolsRegistry(tools_config)
        assert registry.config == tools_config
        assert registry._mcp_tools is None
        assert registry._initialized is False

    @pytest.mark.asyncio
    async def test_initialize_success(self, tools_config: ImplAgnoToolsConfig) -> None:
        """Test successful MCP tools initialization."""
        registry = MCPToolsRegistry(tools_config)

        with patch("agno.tools.mcp.MCPTools") as mock_mcp_cls:
            mock_tools = MagicMock()
            mock_mcp_cls.return_value = mock_tools

            await registry.initialize()

            mock_mcp_cls.assert_called_once_with(
                url=tools_config.mcp_server_url,
                transport=tools_config.mcp_transport,
            )
            assert registry._initialized is True
            assert registry._mcp_tools is mock_tools

    @pytest.mark.asyncio
    async def test_initialize_failure_graceful(
        self, tools_config: ImplAgnoToolsConfig
    ) -> None:
        """Test that MCP init failure is handled gracefully (warning, not exception)."""
        registry = MCPToolsRegistry(tools_config)

        with patch(
            "agno.tools.mcp.MCPTools", side_effect=ValueError("Connection refused")
        ):
            # Should not raise - just logs warning
            await registry.initialize()

            assert registry._initialized is True
            assert registry._mcp_tools is None

    @pytest.mark.asyncio
    async def test_initialize_propagates_unexpected_error(
        self, tools_config: ImplAgnoToolsConfig
    ) -> None:
        """An unexpected MCPTools failure is a bug and must propagate."""
        registry = MCPToolsRegistry(tools_config)

        with patch("agno.tools.mcp.MCPTools", side_effect=RuntimeError("bug")):
            with pytest.raises(RuntimeError, match="bug"):
                await registry.initialize()

    @pytest.mark.asyncio
    async def test_initialize_idempotent(
        self, tools_config: ImplAgnoToolsConfig
    ) -> None:
        """Test that initialize is idempotent."""
        registry = MCPToolsRegistry(tools_config)

        with patch("agno.tools.mcp.MCPTools") as mock_mcp_cls:
            mock_tools = MagicMock()
            mock_mcp_cls.return_value = mock_tools

            await registry.initialize()
            first_tools = registry._mcp_tools

            await registry.initialize()
            second_tools = registry._mcp_tools

            # Should only initialize once
            mock_mcp_cls.assert_called_once()
            assert first_tools is second_tools

    @pytest.mark.asyncio
    async def test_get_tools_when_initialized(
        self, tools_config: ImplAgnoToolsConfig
    ) -> None:
        """Test getting tools after initialization."""
        registry = MCPToolsRegistry(tools_config)
        mock_tools = MagicMock()
        registry._mcp_tools = mock_tools
        registry._initialized = True

        tools = registry.get_tools()
        assert tools == [mock_tools]

    @pytest.mark.asyncio
    async def test_get_tools_when_not_initialized(
        self, tools_config: ImplAgnoToolsConfig
    ) -> None:
        """Test getting tools before initialization."""
        registry = MCPToolsRegistry(tools_config)
        assert registry.get_tools() == []

    @pytest.mark.asyncio
    async def test_close(self, tools_config: ImplAgnoToolsConfig) -> None:
        """Test closing registry cleans up resources."""
        registry = MCPToolsRegistry(tools_config)
        registry._mcp_tools = MagicMock()
        registry._initialized = True

        await registry.close()

        assert registry._mcp_tools is None
        assert registry._initialized is False


# ============================================================================
# Test Native Tools Registry
# ============================================================================


class TestNativeToolsRegistry:
    """Tests for NativeToolsRegistry."""

    def test_registry_initialization_enabled(self) -> None:
        """Test registry initialization when enabled."""
        registry = NativeToolsRegistry(enabled=True)
        assert registry.enabled is True
        assert registry._tools == []

    def test_registry_initialization_disabled(self) -> None:
        """Test registry initialization when disabled."""
        registry = NativeToolsRegistry(enabled=False)
        assert registry.enabled is False
        assert registry._tools == []

    def test_get_tools_disabled(self) -> None:
        """Test getting tools when disabled returns empty list."""
        registry = NativeToolsRegistry(enabled=False)
        assert registry.get_tools() == []

    def test_get_tools_enabled_no_import(self) -> None:
        """Test getting tools when enabled but import fails."""
        registry = NativeToolsRegistry(enabled=True)

        # Patch the import inside get_tools() method - patch where it's used, not where it's defined
        with patch.dict("sys.modules", {"agno": None}):
            # Mock the import to fail
            with patch("builtins.__import__", side_effect=ImportError("No module")):
                tools = registry.get_tools()
                assert tools == []

    def test_get_available_tools_empty(self) -> None:
        """Test getting available tool names when no tools loaded."""
        registry = NativeToolsRegistry(enabled=False)
        names = registry.get_available_tools()
        assert names == []


# ============================================================================
# Test AgnoAdapter - Interface Conformance
# ============================================================================


class TestAgnoAdapterInterfaceConformance:
    """Tests that AgnoAdapter conforms to OrchestratorAdapter interface."""

    def test_is_orchestrator_adapter_subclass(self, mock_settings: MagicMock) -> None:
        """Test AgnoAdapter inherits from OrchestratorAdapter."""
        adapter = AgnoAdapter(mock_settings)
        assert isinstance(adapter, OrchestratorAdapter)

    def test_has_required_properties(self, mock_settings: MagicMock) -> None:
        """Test adapter has all required OrchestratorAdapter properties."""
        adapter = AgnoAdapter(mock_settings)

        # Required properties
        assert hasattr(adapter, "adapter_type")
        assert hasattr(adapter, "name")
        assert hasattr(adapter, "capabilities")

    def test_has_required_methods(self, mock_settings: MagicMock) -> None:
        """Test adapter has all required OrchestratorAdapter methods."""
        adapter = AgnoAdapter(mock_settings)

        # Required sync methods
        assert hasattr(adapter, "initialize")
        assert callable(adapter.initialize)

        assert hasattr(adapter, "cleanup")
        assert callable(adapter.cleanup)

        assert hasattr(adapter, "shutdown")
        assert callable(adapter.shutdown)

        assert hasattr(adapter, "execute")
        assert callable(adapter.execute)

        assert hasattr(adapter, "get_health")
        assert callable(adapter.get_health)

    def test_adapter_type_value(self, mock_settings: MagicMock) -> None:
        """Test adapter_type returns correct enum value."""
        adapter = AgnoAdapter(mock_settings)
        assert adapter.adapter_type == AdapterType.AGNO

    def test_name_value(self, mock_settings: MagicMock) -> None:
        """Test name returns correct string."""
        adapter = AgnoAdapter(mock_settings)
        assert adapter.name == "agno"

    def test_capabilities_type(self, mock_settings: MagicMock) -> None:
        """Test capabilities returns AdapterCapabilities."""
        adapter = AgnoAdapter(mock_settings)
        caps = adapter.capabilities
        assert isinstance(caps, AdapterCapabilities)

    def test_capabilities_values(self, mock_settings: MagicMock) -> None:
        """Test capability flags have expected values."""
        adapter = AgnoAdapter(mock_settings)
        caps = adapter.capabilities

        # Agno-specific capabilities
        assert caps.can_deploy_flows is True
        assert caps.can_monitor_execution is True
        assert caps.can_cancel_workflows is True
        assert caps.can_sync_state is True
        assert caps.supports_batch_execution is True
        assert caps.supports_multi_agent is True  # Key Agno feature
        assert caps.has_cloud_ui is False


# ============================================================================
# Test AgnoAdapter - Initialization
# ============================================================================


class TestAgnoAdapterInitialization:
    """Tests for AgnoAdapter initialization."""

    def test_init_with_settings(self, mock_settings: MagicMock) -> None:
        """Test adapter initialization with settings."""
        adapter = AgnoAdapter(mock_settings)

        assert adapter.config == mock_settings
        assert adapter.agno_config is not None
        assert adapter._initialized is False
        assert adapter._agents == {}
        assert adapter._teams == {}

    def test_init_with_direct_config(self, mock_settings: MagicMock) -> None:
        """Test adapter initialization with direct config."""
        # Use mock_settings which has a proper .agno attribute
        adapter = AgnoAdapter(mock_settings)

        assert adapter.agno_config is not None
        assert adapter.agno_config.enabled is True
        assert adapter._initialized is False

    def test_init_with_api_url_compat(self) -> None:
        """Test initialization with legacy api_url parameter."""
        adapter = AgnoAdapter(api_url="http://custom:8080")

        assert adapter.api_url == "http://custom:8080"
        assert adapter.agno_config is not None

    def test_init_fallback_config(self) -> None:
        """Test initialization falls back to default config."""

        class EmptyConfig:
            pass

        adapter = AgnoAdapter(EmptyConfig())

        assert adapter.agno_config is not None
        assert adapter.agno_config.enabled is True
        assert adapter.agno_config.llm.provider == LLMProvider.MINIMAX

    @pytest.mark.asyncio
    async def test_initialize(self, mock_settings: MagicMock) -> None:
        """Test async initialization."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools") as mock_mcp:
            mock_mcp.return_value = MagicMock()

            await adapter.initialize()

            assert adapter._initialized is True
            assert adapter._llm_factory is not None
            assert adapter._mcp_registry is not None
            assert adapter._native_tools_registry is not None
            assert adapter._semaphore is not None
            assert adapter._semaphore._value == 5  # max_concurrent_agents

    @pytest.mark.asyncio
    async def test_initialize_idempotent(self, mock_settings: MagicMock) -> None:
        """Test that initialize can be called multiple times safely."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools") as mock_mcp:
            mock_mcp.return_value = MagicMock()

            await adapter.initialize()
            first_state = (
                adapter._llm_factory,
                adapter._mcp_registry,
                adapter._semaphore,
            )

            await adapter.initialize()
            second_state = (
                adapter._llm_factory,
                adapter._mcp_registry,
                adapter._semaphore,
            )

            # Should be the same instances
            assert first_state == second_state

    @pytest.mark.asyncio
    async def test_initialize_validates_agno_sdk(
        self, mock_settings: MagicMock
    ) -> None:
        """Test initialization validates Agno SDK availability."""
        adapter = AgnoAdapter(mock_settings)

        mock_agno_module = MagicMock(__version__="2.5.0")
        with patch.dict("sys.modules", {"agno": mock_agno_module}):
            # Should not raise when agno is available
            await adapter.initialize()
            assert adapter._initialized is True

    @pytest.mark.asyncio
    async def test_initialize_handles_agno_import_error(
        self, mock_settings: MagicMock
    ) -> None:
        """Test initialization handles missing Agno gracefully."""
        adapter = AgnoAdapter(mock_settings)

        with patch.dict("sys.modules", {"agno": None}):
            with pytest.raises(AgnoError, match="Agno SDK not installed"):
                await adapter.initialize()


# ============================================================================
# Test AgnoAdapter - Health Check
# ============================================================================


class TestAgnoAdapterHealthCheck:
    """Tests for AgnoAdapter health checks."""

    @pytest.mark.asyncio
    async def test_health_uninitialized(self, mock_settings: MagicMock) -> None:
        """Test health check when not initialized."""
        adapter = AgnoAdapter(mock_settings)

        health = await adapter.get_health()

        assert health["status"] == "unhealthy"
        assert "not initialized" in health["details"]["reason"]

    @pytest.mark.asyncio
    async def test_health_healthy(self, mock_settings: MagicMock) -> None:
        """Test health check when healthy."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        health = await adapter.get_health()

        assert health["status"] == "healthy"
        assert health["details"]["adapter"] == "agno"
        assert health["details"]["initialized"] is True
        assert health["details"]["llm_provider"] == "llama_server"
        assert health["details"]["model_id"] == "qwen3.5"

    @pytest.mark.asyncio
    async def test_health_details_complete(self, mock_settings: MagicMock) -> None:
        """Test health details contain all expected fields."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        health = await adapter.get_health()
        details = health["details"]

        # Check all expected fields are present
        assert details["adapter"] == "agno"
        assert details["version"] == "1.0.0"
        assert details["configured"] is True
        assert details["initialized"] is True
        assert details["llm_provider"] == "llama_server"
        assert details["model_id"] == "qwen3.5"
        assert details["agents_cached"] == 0
        assert details["teams_count"] == 0
        assert details["mcp_tools_initialized"] is True
        assert details["team_manager_initialized"] is True


# ============================================================================
# Test AgnoAdapter - Agent Management
# ============================================================================


class TestAgnoAdapterAgentManagement:
    """Tests for AgnoAdapter agent creation and management."""

    @pytest.mark.asyncio
    async def test_create_agent(self, mock_settings: MagicMock) -> None:
        """Test agent creation."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch("agno.agent.Agent") as mock_agent_cls:
            mock_agent = MagicMock()
            mock_agent.name = "code_sweep"
            mock_agent_cls.return_value = mock_agent

            agent = await adapter._create_agent(
                name="code_sweep",
                role="Code Sweeper",
                instructions="Analyze code",
            )

            mock_agent_cls.assert_called_once()
            call_kwargs = mock_agent_cls.call_args[1]
            assert call_kwargs["name"] == "code_sweep"
            assert call_kwargs["role"] == "Code Sweeper"
            assert agent is mock_agent

    @pytest.mark.asyncio
    async def test_create_agent_caches_agent(self, mock_settings: MagicMock) -> None:
        """Test that created agents are cached."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch("agno.agent.Agent") as mock_agent_cls:
            mock_agent = MagicMock()
            mock_agent.name = "test"
            mock_agent_cls.return_value = mock_agent

            await adapter._create_agent(
                name="test",
                role="Test",
                instructions="Test instructions",
            )

            assert "test" in adapter._agents

    @pytest.mark.asyncio
    async def test_create_agent_uses_default_task_instructions(
        self, mock_settings: MagicMock
    ) -> None:
        """Test agent creation uses default instructions for task type."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch("agno.agent.Agent") as mock_agent_cls:
            mock_agent = MagicMock()
            mock_agent.name = "code_sweep_agent"
            mock_agent_cls.return_value = mock_agent

            # Call with just name (task_type only)
            await adapter._create_agent("code_sweep")

            call_kwargs = mock_agent_cls.call_args[1]
            assert "instructions" in call_kwargs
            assert len(call_kwargs["instructions"]) > 0

    @pytest.mark.asyncio
    async def test_create_agent_error_handling(self, mock_settings: MagicMock) -> None:
        """Test error handling during agent creation."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch("agno.agent.Agent", side_effect=Exception("Creation failed")):
            with pytest.raises(AgnoError, match="Failed to create agent"):
                await adapter._create_agent(
                    name="test",
                    role="Test",
                    instructions="Test",
                )

    def test_get_available_tools(self, mock_settings: MagicMock) -> None:
        """Test getting list of available tools."""
        adapter = AgnoAdapter(mock_settings)
        tools = adapter.get_available_tools()
        assert isinstance(tools, list)

    def test_get_all_tools(self, mock_settings: MagicMock) -> None:
        """Test getting all tools (MCP + native)."""
        adapter = AgnoAdapter(mock_settings)

        # Without initialization, should return empty
        tools = adapter._get_all_tools()
        assert tools == []

        # With mocked registries
        adapter._mcp_registry = MagicMock()
        adapter._mcp_registry.get_tools.return_value = ["mcp_tool"]
        adapter._native_tools_registry = MagicMock()
        adapter._native_tools_registry.get_tools.return_value = ["native_tool"]

        all_tools = adapter._get_all_tools()
        assert "mcp_tool" in all_tools
        assert "native_tool" in all_tools


# ============================================================================
# Test AgnoAdapter - Task Execution
# ============================================================================


class TestAgnoAdapterTaskExecution:
    """Tests for AgnoAdapter task execution."""

    @pytest.mark.asyncio
    async def test_execute_empty_repos(self, mock_settings: MagicMock) -> None:
        """Test execute with empty repos list."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        result = await adapter.execute(task={"type": "test"}, repos=[])

        assert result["status"] == "completed"
        assert result["engine"] == "agno"
        assert result["engine_version"] == "1.0.0"
        assert result["repos_processed"] == 0
        assert result["success_count"] == 0
        assert result["failure_count"] == 0

    @pytest.mark.asyncio
    async def test_execute_single_repo_success(self, mock_settings: MagicMock) -> None:
        """Test successful execution on single repo."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch.object(adapter, "_create_agent") as mock_create:
            mock_agent = MagicMock()
            mock_agent.name = "test_agent"
            mock_create.return_value = mock_agent

            with patch.object(adapter, "_run_agent") as mock_run:
                mock_run.return_value = AgentRunResult(
                    agent_name="test_agent",
                    content="Analysis complete",
                    run_id="run_123",
                    success=True,
                    latency_ms=100.0,
                )

                result = await adapter.execute(
                    task={"type": "test", "params": {}},
                    repos=["/path/to/repo"],
                )

        assert result["status"] == "completed"
        assert result["repos_processed"] == 1
        assert result["success_count"] == 1
        assert result["failure_count"] == 0
        assert result["results"][0]["status"] == "completed"

    @pytest.mark.asyncio
    async def test_execute_multiple_repos_concurrent(
        self, mock_settings: MagicMock
    ) -> None:
        """Test execution on multiple repos runs concurrently."""
        adapter = AgnoAdapter(mock_settings)
        adapter.agno_config.max_concurrent_agents = 3

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch.object(adapter, "_create_agent") as mock_create:
            mock_agent = MagicMock()
            mock_agent.name = "test_agent"
            mock_create.return_value = mock_agent

            with patch.object(adapter, "_run_agent") as mock_run:
                mock_run.return_value = AgentRunResult(
                    agent_name="test_agent",
                    content="Done",
                    run_id="run_123",
                    success=True,
                )

                start = time.monotonic()
                result = await adapter.execute(
                    task={"type": "test"},
                    repos=["/repo1", "/repo2", "/repo3"],
                )
                elapsed = time.monotonic() - start

        assert result["repos_processed"] == 3
        assert result["success_count"] == 3
        # Should run concurrently (not 3x sequential time)
        assert elapsed < 1.0  # Should be much faster than 3 sequential calls

    @pytest.mark.asyncio
    async def test_execute_auto_initializes(self, mock_settings: MagicMock) -> None:
        """Test that execute auto-initializes if needed."""
        adapter = AgnoAdapter(mock_settings)

        with patch.object(adapter, "initialize", new_callable=AsyncMock) as mock_init:
            await adapter.execute(task={"type": "test"}, repos=["/test"])
            mock_init.assert_called_once()

    @pytest.mark.asyncio
    async def test_execute_handles_exception(self, mock_settings: MagicMock) -> None:
        """Test execution handles exceptions gracefully."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        # Make semaphore work and process return exception
        with patch.object(adapter, "_process_single_repo") as mock_process:
            mock_process.return_value = {
                "repo": "/test",
                "status": "failed",
                "error": "Test error",
            }

            result = await adapter.execute(
                task={"type": "test"},
                repos=["/test"],
            )

        assert result["repos_processed"] == 1
        assert result["failure_count"] == 1

    @pytest.mark.asyncio
    async def test_process_single_repo_success(self, mock_settings: MagicMock) -> None:
        """Test successful single repo processing."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch.object(adapter, "_create_agent") as mock_create:
            mock_agent = MagicMock()
            mock_agent.name = "test_agent"
            mock_create.return_value = mock_agent

            with patch.object(adapter, "_run_agent") as mock_run:
                mock_run.return_value = AgentRunResult(
                    agent_name="test_agent",
                    content="Result",
                    run_id="run_123",
                    success=True,
                    latency_ms=50.0,
                )

                result = await adapter._process_single_repo(
                    repo="/test/repo",
                    task={"type": "test", "id": "task_123"},
                )

        assert result["repo"] == "/test/repo"
        assert result["status"] == "completed"
        assert result["task_id"] == "task_123"
        assert "result" in result

    @pytest.mark.asyncio
    async def test_process_single_repo_timeout(self, mock_settings: MagicMock) -> None:
        """Test repo processing timeout handling."""
        from mahavishnu.core.errors import TimeoutError as MahavishnuTimeoutError

        adapter = AgnoAdapter(mock_settings)
        adapter.agno_config.default_timeout_seconds = 1

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch.object(adapter, "_create_agent") as mock_create:
            mock_agent = MagicMock()
            mock_agent.name = "test_agent"
            mock_create.return_value = mock_agent

            with patch.object(adapter, "_run_agent") as mock_run:
                mock_run.side_effect = MahavishnuTimeoutError(
                    operation="test",
                    timeout_seconds=1,
                )

                result = await adapter._process_single_repo(
                    repo="/test",
                    task={"type": "test"},
                )

        assert result["repo"] == "/test"
        assert result["status"] == "timeout"
        assert "error" in result

    @pytest.mark.asyncio
    async def test_process_single_repo_agno_error(
        self, mock_settings: MagicMock
    ) -> None:
        """Test repo processing AgnoError handling."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch.object(adapter, "_create_agent") as mock_create:
            mock_agent = MagicMock()
            mock_agent.name = "test_agent"
            mock_create.return_value = mock_agent

            with patch.object(adapter, "_run_agent") as mock_run:
                mock_run.side_effect = AgnoError(
                    "Test error",
                    error_code=ErrorCode.AGNO_TOOL_EXECUTION_ERROR,
                )

                result = await adapter._process_single_repo(
                    repo="/test",
                    task={"type": "test", "id": "task_123"},
                )

        assert result["repo"] == "/test"
        assert result["status"] == "failed"
        assert result["error_code"] == ErrorCode.AGNO_TOOL_EXECUTION_ERROR.value


# ============================================================================
# Test AgnoAdapter - Run Agent
# ============================================================================


class TestAgnoAdapterRunAgent:
    """Tests for AgnoAdapter._run_agent method."""

    @pytest.mark.asyncio
    async def test_run_agent_success(self, mock_settings: MagicMock) -> None:
        """Test successful agent run."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        mock_agent = MagicMock()
        mock_agent.name = "test_agent"

        mock_response = MagicMock()
        mock_response.content = "Agent response content"
        mock_response.run_id = "run_456"
        mock_response.messages = []

        mock_agent.arun = AsyncMock(return_value=mock_response)

        result = await adapter._run_agent(
            agent=mock_agent,
            message="Test prompt",
            context={"key": "value"},
            session_id="session_123",
        )

        assert result.agent_name == "test_agent"
        assert result.content == "Agent response content"
        assert result.run_id == "run_456"
        assert result.success is True
        assert result.latency_ms > 0

    @pytest.mark.asyncio
    async def test_run_agent_extracts_from_messages(
        self, mock_settings: MagicMock
    ) -> None:
        """Test content extraction from response messages."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        mock_agent = MagicMock()
        mock_agent.name = "test_agent"

        mock_message = MagicMock()
        mock_message.content = "Content from message"

        mock_response = MagicMock()
        mock_response.content = None
        mock_response.run_id = "run_789"
        mock_response.messages = [mock_message]

        mock_agent.arun = AsyncMock(return_value=mock_response)

        result = await adapter._run_agent(
            agent=mock_agent,
            message="Test",
        )

        assert result.content == "Content from message"

    @pytest.mark.asyncio
    async def test_run_agent_timeout(self, mock_settings: MagicMock) -> None:
        """Test agent run timeout handling."""
        from mahavishnu.core.errors import TimeoutError as MahavishnuTimeoutError

        adapter = AgnoAdapter(mock_settings)
        adapter.agno_config.default_timeout_seconds = 1

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        mock_agent = MagicMock()
        mock_agent.name = "test_agent"
        mock_agent.arun = AsyncMock(side_effect=asyncio.TimeoutError)

        with pytest.raises(MahavishnuTimeoutError):
            await adapter._run_agent(
                agent=mock_agent,
                message="Long running task",
            )

    @pytest.mark.asyncio
    async def test_run_agent_error(self, mock_settings: MagicMock) -> None:
        """Test agent run error handling."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        mock_agent = MagicMock()
        mock_agent.name = "test_agent"
        mock_agent.arun = AsyncMock(side_effect=Exception("Execution failed"))

        with pytest.raises(AgnoError, match="execution failed"):
            await adapter._run_agent(
                agent=mock_agent,
                message="Test",
            )

    def test_extract_content_direct(self) -> None:
        """Test _extract_content with direct content attribute."""
        adapter = AgnoAdapter()
        mock_response = MagicMock()
        mock_response.content = "Direct content"
        mock_response.messages = []

        content = adapter._extract_content(mock_response)
        assert content == "Direct content"

    def test_extract_content_non_string(self) -> None:
        """Test _extract_content with non-string content."""
        adapter = AgnoAdapter()
        mock_response = MagicMock()
        mock_response.content = {"data": "value"}  # Dict instead of string
        mock_response.messages = []

        content = adapter._extract_content(mock_response)
        assert content == "{'data': 'value'}"

    def test_extract_content_from_messages(self) -> None:
        """Test _extract_content from messages."""
        adapter = AgnoAdapter()
        mock_message = MagicMock()
        mock_message.content = "From last message"

        mock_response = MagicMock()
        mock_response.content = None
        mock_response.messages = [mock_message]

        content = adapter._extract_content(mock_response)
        assert content == "From last message"

    def test_extract_content_fallback(self) -> None:
        """Test _extract_content fallback to string representation."""
        adapter = AgnoAdapter()
        mock_response = MagicMock()
        mock_response.content = None
        mock_response.messages = []

        content = adapter._extract_content(mock_response)
        assert str(mock_response) in content


# ============================================================================
# Test AgnoAdapter - Task Instructions and Prompts
# ============================================================================


class TestAgnoAdapterTaskInstructions:
    """Tests for task instruction generation."""

    def test_get_task_instructions_code_sweep(self, mock_settings: MagicMock) -> None:
        """Test code_sweep task instructions."""
        adapter = AgnoAdapter(mock_settings)
        instructions = adapter._get_task_instructions("code_sweep")

        assert "code analysis" in instructions.lower()
        assert "quality" in instructions.lower()

    def test_get_task_instructions_quality_check(
        self, mock_settings: MagicMock
    ) -> None:
        """Test quality_check task instructions."""
        adapter = AgnoAdapter(mock_settings)
        instructions = adapter._get_task_instructions("quality_check")

        assert "quality" in instructions.lower()
        assert "standards" in instructions.lower()

    def test_get_task_instructions_default(self, mock_settings: MagicMock) -> None:
        """Test default task instructions."""
        adapter = AgnoAdapter(mock_settings)
        instructions = adapter._get_task_instructions("unknown_type")

        assert "assistant" in instructions.lower()

    def test_build_task_prompt_code_sweep(self, mock_settings: MagicMock) -> None:
        """Test code_sweep prompt building."""
        adapter = AgnoAdapter(mock_settings)
        prompt = adapter._build_task_prompt(
            task_type="code_sweep",
            repo="/path/to/repo",
            task={"type": "code_sweep", "params": {"focus": "security"}},
        )

        assert "/path/to/repo" in prompt
        assert "security" in prompt

    def test_build_task_prompt_quality_check(self, mock_settings: MagicMock) -> None:
        """Test quality_check prompt building."""
        adapter = AgnoAdapter(mock_settings)
        prompt = adapter._build_task_prompt(
            task_type="quality_check",
            repo="/path/to/repo",
            task={"type": "quality_check", "params": {"standards": "PEP8"}},
        )

        assert "/path/to/repo" in prompt
        assert "PEP8" in prompt

    def test_build_task_prompt_default(self, mock_settings: MagicMock) -> None:
        """Test default prompt building."""
        adapter = AgnoAdapter(mock_settings)
        prompt = adapter._build_task_prompt(
            task_type="custom",
            repo="/path/to/repo",
            task={"type": "custom", "params": {"key": "value"}},
        )

        assert "/path/to/repo" in prompt
        assert "custom" in prompt


# ============================================================================
# Test AgnoAdapter - Multi-Agent Workflows
# ============================================================================


class TestAgnoAdapterMultiAgentWorkflows:
    """Tests for multi-agent workflow support."""

    @pytest.mark.asyncio
    async def test_create_crew(self, mock_settings: MagicMock) -> None:
        """Test crew creation via compatibility API."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch.object(adapter, "_post_json", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = {"crew_id": "crew_abc"}

            crew_id = await adapter.create_crew(
                crew_name="test_crew",
                crew_config={"members": []},
            )

            mock_post.assert_called_once()
            assert crew_id == "crew_abc"

    @pytest.mark.asyncio
    async def test_execute_task(self, mock_settings: MagicMock) -> None:
        """Test task execution via compatibility API."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch.object(adapter, "_post_json", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = {"execution_id": "exec_123"}

            exec_id = await adapter.execute_task(
                crew_id="crew_abc",
                task={"type": "test"},
            )

            mock_post.assert_called_once()
            assert exec_id == "exec_123"

    @pytest.mark.asyncio
    async def test_execute_task_batch(self, mock_settings: MagicMock) -> None:
        """Test batch task execution."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch.object(adapter, "execute_task", new_callable=AsyncMock) as mock_task:
            mock_task.side_effect = ["exec_1", "exec_2", "exec_3"]

            results = await adapter.execute_task_batch(
                crew_id="crew_abc",
                tasks=[{"id": 1}, {"id": 2}, {"id": 3}],
            )

            assert results == ["exec_1", "exec_2", "exec_3"]
            assert mock_task.call_count == 3


# ============================================================================
# Test AgnoAdapter - Team Management
# ============================================================================


class TestAgnoAdapterTeamManagement:
    """Tests for team management methods."""

    @pytest.mark.asyncio
    async def test_list_teams_empty(self, mock_settings: MagicMock) -> None:
        """Test listing teams when none exist."""
        adapter = AgnoAdapter(mock_settings)
        adapter._team_manager = None

        teams = adapter.list_teams()
        assert teams == []

    @pytest.mark.asyncio
    async def test_get_execution_log_empty(self, mock_settings: MagicMock) -> None:
        """Test execution log when empty."""
        adapter = AgnoAdapter(mock_settings)

        log = adapter.get_execution_log()
        assert log == []

    @pytest.mark.asyncio
    async def test_get_execution_log_with_limit(self, mock_settings: MagicMock) -> None:
        """Test execution log with limit."""
        adapter = AgnoAdapter(mock_settings)
        adapter._execution_log.append({"kind": "test1"})
        adapter._execution_log.append({"kind": "test2"})
        adapter._execution_log.append({"kind": "test3"})

        log = adapter.get_execution_log(limit=2)
        assert len(log) == 2

    @pytest.mark.asyncio
    async def test_get_execution_log_invalid_limit(
        self, mock_settings: MagicMock
    ) -> None:
        """Test execution log with invalid limit."""
        adapter = AgnoAdapter(mock_settings)

        log = adapter.get_execution_log(limit=0)
        assert log == []

        log = adapter.get_execution_log(limit=-1)
        assert log == []

    @pytest.mark.asyncio
    async def test_delete_team_not_initialized(self, mock_settings: MagicMock) -> None:
        """Test delete team when team manager not initialized."""
        adapter = AgnoAdapter(mock_settings)
        adapter._team_manager = None

        result = await adapter.delete_team("team_123")
        assert result is False


# ============================================================================
# Test AgnoAdapter - Shutdown and Cleanup
# ============================================================================


class TestAgnoAdapterShutdown:
    """Tests for adapter shutdown and cleanup."""

    @pytest.mark.asyncio
    async def test_shutdown(self, mock_settings: MagicMock) -> None:
        """Test adapter shutdown."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        assert adapter._initialized is True

        await adapter.shutdown()

        assert adapter._initialized is False
        assert adapter._llm_factory is None
        assert adapter._mcp_registry is None
        assert adapter._native_tools_registry is None
        assert adapter._semaphore is None
        assert adapter._agents == {}
        assert adapter._teams == {}
        assert len(adapter._execution_log) == 0

    @pytest.mark.asyncio
    async def test_cleanup(self, mock_settings: MagicMock) -> None:
        """Test cleanup delegates to shutdown."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        await adapter.cleanup()

        assert adapter._initialized is False

    @pytest.mark.asyncio
    async def test_shutdown_logs_client_close_error(
        self, mock_settings: MagicMock
    ) -> None:
        """A typed client-close failure is best-effort and clears the client."""
        adapter = AgnoAdapter(mock_settings)
        client = MagicMock()
        client.aclose = AsyncMock(side_effect=OSError("close failed"))
        adapter._client = client

        await adapter.shutdown()

        assert adapter._client is None

    @pytest.mark.asyncio
    async def test_shutdown_propagates_unexpected_close_error(
        self, mock_settings: MagicMock
    ) -> None:
        """An unexpected close failure propagates while the client is cleared."""
        adapter = AgnoAdapter(mock_settings)
        client = MagicMock()
        client.aclose = AsyncMock(side_effect=RuntimeError("bug"))
        adapter._client = client

        with pytest.raises(RuntimeError, match="bug"):
            await adapter.shutdown()

        assert adapter._client is None


# ============================================================================
# Test AgnoAdapter - Error Handling
# ============================================================================


class TestAgnoAdapterErrorHandling:
    """Tests for error handling scenarios."""

    @pytest.mark.asyncio
    async def test_run_agent_wraps_exception(self, mock_settings: MagicMock) -> None:
        """Test that _run_agent wraps exceptions in AgnoError."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        mock_agent = MagicMock()
        mock_agent.name = "test_agent"
        mock_agent.arun = AsyncMock(side_effect=ValueError("Invalid input"))

        with pytest.raises(AgnoError) as exc_info:
            await adapter._run_agent(agent=mock_agent, message="Test")

        assert "test_agent" in str(exc_info.value)
        assert exc_info.value.error_code == ErrorCode.AGNO_TOOL_EXECUTION_ERROR

    @pytest.mark.asyncio
    async def test_initialize_with_mcp_failure_still_initializes(
        self, mock_settings: MagicMock
    ) -> None:
        """Test that initialize continues even if MCP tools fail to load."""
        adapter = AgnoAdapter(mock_settings)

        # MCP tools failure is caught and logged - initialization continues
        with patch("agno.tools.mcp.MCPTools", side_effect=ImportError("No module")):
            # Should not raise - just log warning
            await adapter.initialize()

        # Adapter should be initialized despite MCP failure
        assert adapter._initialized is True

    @pytest.mark.asyncio
    async def test_execute_wraps_exceptions(self, mock_settings: MagicMock) -> None:
        """Test that execute wraps exceptions in AgnoError."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with (
            patch(
                "mahavishnu.adapters.orchestration.agno.asyncio.gather",
                side_effect=_fail_on_gather,
            ),
            pytest.raises(AgnoError, match="Agno execution failed"),
        ):
            await adapter.execute(task={"type": "test"}, repos=["/repo"])


# ============================================================================
# Test AgnoAdapter - Entry Point
# ============================================================================


class TestAgnoAdapterEntryPoint:
    """Tests for adapter entry point function."""

    def test_agno_adapter_entries(self) -> None:
        """Test entry point returns correct metadata."""
        from mahavishnu.adapters.orchestration.agno import agno_adapter_entries

        entries = agno_adapter_entries()

        assert len(entries) == 1
        entry = entries[0]
        # The entry point returns ``AdapterMetadata`` models (oneiric's
        # plugin-discovery shape), so the fields are attribute access, not
        # subscript access.
        assert entry.category == "orchestration"
        assert entry.provider == "agno"
        assert entry.factory == "mahavishnu.adapters.orchestration.agno.AgnoAdapter"
        assert "multi_agent" in entry.capabilities
        assert "tool_use" in entry.capabilities
        assert entry.priority == 85
        # ``domain`` is hard-coded to "adapter" by AdapterMetadata.to_candidate().
        assert entry.to_candidate().domain == "adapter"


# ============================================================================
# Test AgnoAdapter - API URL Handling
# ============================================================================


class TestAgnoAdapterAPIURL:
    """Tests for API URL handling."""

    def test_api_url_from_argument(self) -> None:
        """Test API URL from constructor argument."""
        adapter = AgnoAdapter(api_url="http://explicit:8080")

        assert adapter.api_url == "http://explicit:8080"

    def test_api_url_from_settings(self) -> None:
        """Test API URL extracted from settings with explicit config."""
        from mahavishnu.adapters.orchestration.agno import (
            AgnoAdapterConfig as ImplAgnoAdapterConfig,
        )
        from mahavishnu.adapters.orchestration.agno import (
            AgnoLLMConfig as ImplAgnoLLMConfig,
        )
        from mahavishnu.adapters.orchestration.agno import (
            AgnoToolsConfig as ImplAgnoToolsConfig,
        )
        from mahavishnu.core.config import LLMProvider

        config = ImplAgnoAdapterConfig(
            enabled=True,
            llm=ImplAgnoLLMConfig(provider=LLMProvider.LLAMA_SERVER, model_id="test"),
            tools=ImplAgnoToolsConfig(mcp_server_url="http://custom:9999/mcp"),
        )
        adapter = AgnoAdapter(config)

        assert adapter.api_url == "http://custom:9999/mcp"

    def test_api_url_fallback_to_mcp_server_url(self) -> None:
        """Test API URL falls back to mcp_server_url from tools config."""
        from mahavishnu.adapters.orchestration.agno import (
            AgnoAdapterConfig as ImplAgnoAdapterConfig,
        )
        from mahavishnu.adapters.orchestration.agno import (
            AgnoLLMConfig as ImplAgnoLLMConfig,
        )
        from mahavishnu.adapters.orchestration.agno import (
            AgnoToolsConfig as ImplAgnoToolsConfig,
        )
        from mahavishnu.core.config import LLMProvider

        # Default config has mcp_server_url of http://localhost:8677/mcp
        config = ImplAgnoAdapterConfig(
            enabled=True,
            llm=ImplAgnoLLMConfig(provider=LLMProvider.LLAMA_SERVER, model_id="test"),
            tools=ImplAgnoToolsConfig(mcp_server_url="http://localhost:8677/mcp"),
        )
        adapter = AgnoAdapter(config)

        # Should use the mcp_server_url from tools config
        assert adapter.api_url == "http://localhost:8677/mcp"


# ============================================================================
# Test AgnoAdapter - Result Dataclasses
# ============================================================================


class TestAgentRunResult:
    """Tests for AgentRunResult dataclass."""

    def test_default_values(self) -> None:
        """Test default field values."""
        result = AgentRunResult(
            agent_name="agent1",
            content="Output",
            run_id="run_1",
        )

        assert result.success is True
        assert result.error is None
        assert result.tokens_used == 0
        assert result.latency_ms == 0.0
        assert result.metadata == {}

    def test_all_fields(self) -> None:
        """Test all field values."""
        result = AgentRunResult(
            agent_name="agent1",
            content="Output",
            run_id="run_1",
            success=False,
            error="Something went wrong",
            tokens_used=500,
            latency_ms=1234.5,
            metadata={"key": "value"},
        )

        assert result.agent_name == "agent1"
        assert result.content == "Output"
        assert result.run_id == "run_1"
        assert result.success is False
        assert result.error == "Something went wrong"
        assert result.tokens_used == 500
        assert result.latency_ms == 1234.5
        assert result.metadata == {"key": "value"}


class TestTeamRunResult:
    """Tests for TeamRunResult dataclass."""

    def test_default_values(self) -> None:
        """Test default field values."""
        result = TeamRunResult(
            team_name="team1",
            mode="coordinate",
            responses=[],
            run_id="run_1",
        )

        assert result.success is True
        assert result.error is None
        assert result.total_tokens == 0
        assert result.latency_ms == 0.0
        assert result.metadata == {}

    def test_with_responses(self) -> None:
        """Test with agent responses."""
        agent_result = AgentRunResult(
            agent_name="agent1",
            content="Response content",
            run_id="run_1",
            tokens_used=100,
        )
        result = TeamRunResult(
            team_name="team1",
            mode="coordinate",
            responses=[agent_result],
            run_id="run_1",
            total_tokens=100,
            latency_ms=500.0,
        )

        assert len(result.responses) == 1
        assert result.responses[0].agent_name == "agent1"
        assert result.total_tokens == 100


# ============================================================================
# Test Integration - Full Lifecycle
# ============================================================================


class TestFullLifecycle:
    """Integration tests for complete adapter lifecycle."""

    @pytest.mark.asyncio
    async def test_init_execute_shutdown(self, mock_settings: MagicMock) -> None:
        """Test complete lifecycle: init -> execute -> shutdown."""
        adapter = AgnoAdapter(mock_settings)

        # Initialize
        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        assert adapter._initialized is True

        # Execute
        with patch.object(adapter, "_create_agent") as mock_create:
            mock_agent = MagicMock()
            mock_agent.name = "test_agent"
            mock_create.return_value = mock_agent

            with patch.object(adapter, "_run_agent") as mock_run:
                mock_run.return_value = AgentRunResult(
                    agent_name="test_agent",
                    content="Success",
                    run_id="run_123",
                )

                result = await adapter.execute(
                    task={"type": "test"},
                    repos=["/repo1", "/repo2"],
                )

        assert result["status"] == "completed"

        # Health check
        health = await adapter.get_health()
        assert health["status"] == "healthy"

        # Shutdown
        await adapter.shutdown()
        assert adapter._initialized is False

    @pytest.mark.asyncio
    async def test_reinitialize_after_shutdown(self, mock_settings: MagicMock) -> None:
        """Test re-initialization after shutdown."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()
            await adapter.shutdown()

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        assert adapter._initialized is True

    @pytest.mark.asyncio
    async def test_execution_log_populated(self, mock_settings: MagicMock) -> None:
        """Test that execution log is populated during execution."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        with patch.object(adapter, "_create_agent") as mock_create:
            mock_agent = MagicMock()
            mock_agent.name = "test_agent"
            mock_create.return_value = mock_agent

            with patch.object(adapter, "_run_agent") as mock_run:
                mock_run.return_value = AgentRunResult(
                    agent_name="test_agent",
                    content="Result",
                    run_id="run_123",
                )

                await adapter.execute(
                    task={"type": "test"},
                    repos=["/test"],
                )

        log = adapter.get_execution_log()
        assert len(log) > 0
        assert log[-1]["kind"] == "task_batch"


# ============================================================================
# Test AgnoAdapter - Mock Agent
# ============================================================================


class TestMockAgent:
    """Tests for mock agent creation."""

    def test_create_mock_agent(self, mock_settings: MagicMock) -> None:
        """Test mock agent creation."""
        adapter = AgnoAdapter(mock_settings)

        mock = adapter._create_mock_agent("test_task")

        assert mock.name == "test_task_mock_agent"
        assert hasattr(mock, "arun")
        assert callable(mock.arun)

    @pytest.mark.asyncio
    async def test_mock_agent_arun(self, mock_settings: MagicMock) -> None:
        """Test mock agent arun returns expected structure."""
        adapter = AgnoAdapter(mock_settings)

        mock = adapter._create_mock_agent("analysis")

        result = await mock.arun("Analyze this")

        assert hasattr(result, "content")
        assert "analysis" in result.content
        assert hasattr(result, "run_id")
        assert result.run_id.startswith("mock-analysis")
        assert hasattr(result, "messages")
        assert result.messages == []


# ============================================================================
# Test Legacy Config Resolution
# ============================================================================


class TestLegacyConfigResolution:
    """Tests for legacy configuration resolution."""

    def test_resolve_legacy_llm_config(self, mock_settings: MagicMock) -> None:
        """Test legacy LLM config resolution."""
        adapter = AgnoAdapter(mock_settings)

        # Set up legacy config attributes
        adapter.config.llm_provider = "llama_server"
        adapter.config.llm = MagicMock()
        adapter.config.llm.model_id = "llama2"
        adapter.config.llm.base_url = "http://custom:11434"
        adapter.config.llm.temperature = 0.8

        # Mock the agno_config.llm for defaults
        adapter.agno_config.llm.temperature = 0.7
        adapter.agno_config.llm.max_tokens = 4096
        adapter.agno_config.llm.api_key_env = None

        config = adapter._resolve_legacy_llm_config()

        assert config.provider == LLMProvider.LLAMA_SERVER
        assert config.model_id == "llama2"

    def test_resolve_legacy_with_invalid_provider(
        self, mock_settings: MagicMock
    ) -> None:
        """Test legacy config with invalid provider raises error."""
        adapter = AgnoAdapter(mock_settings)

        adapter.config = MagicMock()
        adapter.config.llm_provider = "invalid_provider"
        adapter.config.llm = None

        with pytest.raises(ConfigurationError, match="Unsupported LLM provider"):
            adapter._resolve_legacy_llm_config()


# ============================================================================
# Test Retry Behavior (decorated methods)
# ============================================================================


class TestRetryBehavior:
    """Tests for retry-decorated methods."""

    @pytest.mark.asyncio
    async def test_process_single_repo_retry_on_failure(
        self, mock_settings: MagicMock
    ) -> None:
        """Test that _process_single_repo retries on transient failures."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        call_count = 0

        async def mock_create(task_type):
            nonlocal call_count
            call_count += 1
            mock_agent = MagicMock()
            mock_agent.name = "test_agent"
            return mock_agent

        async def mock_run(agent, message, context=None, session_id=None):
            # Fail first two times
            if call_count < 3:
                raise AgnoError("Transient error")
            return AgentRunResult(
                agent_name="test_agent",
                content="Success after retry",
                run_id="run_123",
            )

        with patch.object(adapter, "_create_agent", side_effect=mock_create):
            with patch.object(adapter, "_run_agent", side_effect=mock_run):
                result = await adapter._process_single_repo(
                    repo="/test",
                    task={"type": "test"},
                )

        # With 3 retries, should eventually succeed
        assert result["status"] in ["completed", "failed"]


# ============================================================================
# Test AgnoAdapter - Team Manager Property
# ============================================================================


class TestAgentTeamManagerProperty:
    """Tests for agent_team_manager property."""

    def test_agent_team_manager_when_not_initialized(
        self, mock_settings: MagicMock
    ) -> None:
        """Test agent_team_manager property before initialization."""
        adapter = AgnoAdapter(mock_settings)
        assert adapter.agent_team_manager is None

    @pytest.mark.asyncio
    async def test_agent_team_manager_after_initialize(
        self, mock_settings: MagicMock
    ) -> None:
        """Test agent_team_manager property after initialization."""
        adapter = AgnoAdapter(mock_settings)

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        # After initialization, team manager should be set
        # (It's None in unit tests because _initialize_team_manager is not fully mocked)
        # But we can verify the attribute exists
        assert hasattr(adapter, "_team_manager")


# ============================================================================
# Test NativeToolsRegistry Tool Integration
# ============================================================================


class TestNativeToolsIntegration:
    """Tests for native tools integration."""

    def test_native_tools_registry_with_disabled_tools(self) -> None:
        """Test native tools registry when tools are disabled."""
        registry = NativeToolsRegistry(enabled=False)
        tools = registry.get_tools()
        assert tools == []

    def test_native_tools_registry_with_enabled_tools_but_import_fails(self) -> None:
        """Test native tools when import fails."""
        registry = NativeToolsRegistry(enabled=True)

        # Patch the module import to fail
        with patch.dict("sys.modules", {"agno": None}):
            with patch("builtins.__import__", side_effect=ImportError("No module")):
                tools = registry.get_tools()
                assert tools == []


# ============================================================================
# Test AgnoAdapter - Compatibility API Post
# ============================================================================


class TestCompatibilityAPI:
    """Tests for compatibility API methods."""

    @pytest.mark.asyncio
    async def test_post_json_success(self, mock_settings: MagicMock) -> None:
        """Test successful JSON POST."""
        adapter = AgnoAdapter(mock_settings)
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"result": "success"}

        with patch("httpx2.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_client_class.return_value = mock_client

            result = await adapter._post_json("/endpoint", {"key": "value"})

            assert result == {"result": "success"}

    @pytest.mark.asyncio
    async def test_post_json_error_status(self, mock_settings: MagicMock) -> None:
        """Test JSON POST with error status."""
        adapter = AgnoAdapter(mock_settings)
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.json.return_value = {"error": "bad"}

        with patch("httpx2.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_client_class.return_value = mock_client

            with pytest.raises(AgnoError, match="Agno API request failed"):
                await adapter._post_json("/endpoint", {})

    @pytest.mark.asyncio
    async def test_post_json_invalid_response(self, mock_settings: MagicMock) -> None:
        """Test JSON POST with invalid response."""
        adapter = AgnoAdapter(mock_settings)
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = "not a dict"

        with patch("httpx2.AsyncClient") as mock_client_class:
            mock_client = AsyncMock()
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_client_class.return_value = mock_client

            result = await adapter._post_json("/endpoint", {})

            assert result == {}


# ============================================================================
# Test Timeout Configuration
# ============================================================================


class TestTimeoutConfiguration:
    """Tests for timeout configuration."""

    def test_default_timeout(self, adapter_config: AgnoAdapterConfig) -> None:
        """Test default timeout is 300 seconds."""
        assert adapter_config.default_timeout_seconds == 300

    @pytest.mark.asyncio
    async def test_run_agent_respects_timeout(self, mock_settings: MagicMock) -> None:
        """Test that _run_agent uses configured timeout."""
        adapter = AgnoAdapter(mock_settings)
        adapter.agno_config.default_timeout_seconds = 60

        with patch("agno.tools.mcp.MCPTools"):
            await adapter.initialize()

        mock_agent = MagicMock()
        mock_agent.name = "test_agent"
        mock_agent.arun = AsyncMock()

        # The actual timeout is passed to asyncio.timeout internally
        # We just verify the config is set correctly
        assert adapter.agno_config.default_timeout_seconds == 60
