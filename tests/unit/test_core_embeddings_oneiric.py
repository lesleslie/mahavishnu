"""Unit tests for mahavishnu/core/embeddings_oneiric.py.

The underlying EmbeddingService is mocked so these tests don't require
fastembed / OpenAI to be installed.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.core import embeddings_oneiric
from mahavishnu.core.embeddings import EmbeddingProvider
from mahavishnu.core.embeddings_oneiric import (
    EmbeddingConfig,
    OneiricEmbeddingsAdapter,
    get_embedding_config,
    get_embeddings_with_oneiric,
    mcp_tool_get_embeddings,
)

pytestmark = pytest.mark.unit


# ============================== Fixtures ==============================


@pytest.fixture(autouse=True)
def reset_embedding_services():
    """Reset the cached embedding services before & after each test."""
    embeddings_oneiric._embedding_services.clear()
    yield
    embeddings_oneiric._embedding_services.clear()


@pytest.fixture
def reset_global_config():
    """Reset the lazily-cached global config before & after each test."""
    embeddings_oneiric._embedding_config = None
    yield
    embeddings_oneiric._embedding_config = None


@pytest.fixture
def isolated_default_settings(tmp_path, monkeypatch):
    """Point default settings resolution at a temp copy of committed files.

    This keeps tests that call ``EmbeddingConfig.load()`` without an
    explicit ``settings_dir`` hermetic against an untracked developer
    ``settings/local.yaml``.
    """
    repo_settings = Path(__file__).resolve().parents[2] / "settings"
    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()
    for name in ("mahavishnu.yaml", "embeddings.yaml"):
        source = repo_settings / name
        if source.exists():
            shutil.copyfile(source, settings_dir / name)
    monkeypatch.setattr(
        embeddings_oneiric, "_default_settings_dir", lambda: settings_dir
    )
    return settings_dir


@pytest.fixture
def clean_env(monkeypatch):
    """Wipe MAHAVISHNU_EMBEDDINGS_* env vars."""
    for key in list(os.environ):
        if key.startswith("MAHAVISHNU_EMBEDDINGS_"):
            monkeypatch.delenv(key, raising=False)
    yield monkeypatch


@pytest.fixture
def mock_embedding_service():
    """Mock the EmbeddingService class used by embeddings_oneiric."""
    service_instance = MagicMock()
    result = MagicMock()
    result.embeddings = [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
    service_instance.embed = AsyncMock(return_value=result)
    service_instance.backend_name = MagicMock(return_value="mock")
    service_instance.get_available_providers = MagicMock(
        return_value=[EmbeddingProvider.FASTEMBED]
    )

    with patch(
        "mahavishnu.core.embeddings_oneiric.EmbeddingService",
        return_value=service_instance,
    ) as mock_cls:
        yield mock_cls, service_instance


# ============================== EmbeddingConfig ==============================


class TestEmbeddingConfigDefaults:
    """Default values for EmbeddingConfig."""

    def test_defaults(self):
        cfg = EmbeddingConfig()
        assert cfg.model == "text-embedding-3-large"
        assert cfg.dimensions == 1024
        assert cfg.openai_api_key is None
        assert cfg.batch_size == 32

    def test_custom_values(self):
        cfg = EmbeddingConfig(
            model="custom-model",
            dimensions=768,
            batch_size=64,
            openai_api_key="sk-test",
        )
        assert cfg.batch_size == 64
        assert cfg.model == "custom-model"
        assert cfg.dimensions == 768
        assert cfg.openai_api_key == "sk-test"

    def test_batch_size_range_validated(self):
        with pytest.raises(Exception):  # Pydantic ValidationError
            EmbeddingConfig(batch_size=0)
        with pytest.raises(Exception):
            EmbeddingConfig(batch_size=999)

    def test_dimensions_range_validated(self):
        with pytest.raises(Exception):
            EmbeddingConfig(dimensions=0)
        with pytest.raises(Exception):
            EmbeddingConfig(dimensions=3073)


class TestOneiricSettingsWiring:
    """The fleet config maps onto oneiric's client settings."""

    def test_to_oneiric_settings_uses_fleet_width(self):
        settings = EmbeddingConfig(dimensions=1024).to_oneiric_settings()
        assert settings.mock_dimension == 1024

    def test_to_oneiric_settings_disables_non_fleet_probe_legs(self):
        settings = EmbeddingConfig(dimensions=1024).to_oneiric_settings()
        assert settings.llama_cpp_enabled is False
        assert settings.minimax_enabled is False
        assert settings.model2vec_enabled is False

    def test_to_openai_settings_maps_fleet_fields(self):
        cfg = EmbeddingConfig(
            model="text-embedding-3-large",
            dimensions=1024,
            batch_size=64,
            openai_api_key="sk-test",
        )
        settings = cfg.to_openai_settings()
        assert settings.model == "text-embedding-3-large"
        assert settings.dimensions == 1024
        assert settings.batch_size == 64
        assert settings.api_key is not None
        assert settings.api_key.get_secret_value() == "sk-test"

    def test_to_openai_settings_without_credential(self):
        settings = EmbeddingConfig().to_openai_settings()
        assert settings.api_key is None

    @pytest.mark.req(["REQ-DEAD-003"])
    def test_committed_embeddings_yaml_declares_fleet_settings(self):
        from pathlib import Path

        path = Path(__file__).resolve().parents[2] / "settings" / "embeddings.yaml"
        section = EmbeddingConfig._read_yaml_section(path)
        assert section["model"] == "text-embedding-3-large"
        assert section["dimensions"] == 1024
        assert section["batch_size"] == 32


# ============================== load_from_file ==============================


class TestLoadFromFile:
    """Coverage for EmbeddingConfig.load_from_file."""

    def test_returns_defaults_when_no_path(self):
        cfg = EmbeddingConfig.load_from_file(None)
        assert cfg.model == "text-embedding-3-large"

    def test_returns_defaults_when_path_missing(self, tmp_path):
        nonexistent = tmp_path / "missing.yaml"
        cfg = EmbeddingConfig.load_from_file(str(nonexistent))
        assert cfg.batch_size == 32

    def test_loads_yaml_file(self, tmp_path):
        yaml_file = tmp_path / "embeddings.yaml"
        yaml_file.write_text("model: bge-large\nbatch_size: 64\ndimensions: 768\n")
        cfg = EmbeddingConfig.load_from_file(str(yaml_file))
        assert cfg.model == "bge-large"
        assert cfg.batch_size == 64
        assert cfg.dimensions == 768

    def test_loads_empty_yaml(self, tmp_path):
        yaml_file = tmp_path / "empty.yaml"
        yaml_file.write_text("")
        cfg = EmbeddingConfig.load_from_file(str(yaml_file))
        # Defaults
        assert cfg.batch_size == 32

    @pytest.mark.req(["REQ-DEAD-003"])
    def test_loads_nested_embeddings_section(self, tmp_path):
        """The canonical files nest settings under an ``embeddings:`` key."""
        yaml_file = tmp_path / "embeddings.yaml"
        yaml_file.write_text(
            "server_name: ignored\n"
            "embeddings:\n"
            "  model: nested-model\n"
            "  dimensions: 768\n"
            "  batch_size: 16\n"
        )
        cfg = EmbeddingConfig.load_from_file(str(yaml_file))
        assert cfg.model == "nested-model"
        assert cfg.dimensions == 768
        assert cfg.batch_size == 16

    def test_load_from_file_accepts_path_object(self, tmp_path):
        yaml_file = tmp_path / "embeddings.yaml"
        yaml_file.write_text("embeddings:\n  model: from-path\n")
        cfg = EmbeddingConfig.load_from_file(yaml_file)
        assert cfg.model == "from-path"


# ============================== load_from_env ==============================


class TestLoadFromEnv:
    """Coverage for EmbeddingConfig.load_from_env."""

    def test_no_env_returns_defaults(self, clean_env):
        cfg = EmbeddingConfig.load_from_env()
        assert cfg.batch_size == 32

    def test_model_env_override(self, clean_env):
        clean_env.setenv("MAHAVISHNU_EMBEDDINGS_MODEL", "custom-model")
        cfg = EmbeddingConfig.load_from_env()
        assert cfg.model == "custom-model"

    def test_dimensions_env_override(self, clean_env):
        clean_env.setenv("MAHAVISHNU_EMBEDDINGS_DIMENSIONS", "768")
        cfg = EmbeddingConfig.load_from_env()
        assert cfg.dimensions == 768

    def test_dimensions_env_invalid_keeps_default(self, clean_env):
        clean_env.setenv("MAHAVISHNU_EMBEDDINGS_DIMENSIONS", "notanumber")
        cfg = EmbeddingConfig.load_from_env()
        assert cfg.dimensions == 1024

    def test_dimensions_env_out_of_range_keeps_default(self, clean_env):
        clean_env.setenv("MAHAVISHNU_EMBEDDINGS_DIMENSIONS", "99999")
        cfg = EmbeddingConfig.load_from_env()
        assert cfg.dimensions == 1024

    def test_openai_api_key_env(self, clean_env):
        clean_env.setenv("MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY", "sk-xyz")
        cfg = EmbeddingConfig.load_from_env()
        assert cfg.openai_api_key == "sk-xyz"

    def test_batch_size_env(self, clean_env):
        clean_env.setenv("MAHAVISHNU_EMBEDDINGS_BATCH_SIZE", "64")
        cfg = EmbeddingConfig.load_from_env()
        assert cfg.batch_size == 64

    def test_batch_size_env_invalid_keeps_default(self, clean_env):
        clean_env.setenv("MAHAVISHNU_EMBEDDINGS_BATCH_SIZE", "notanumber")
        cfg = EmbeddingConfig.load_from_env()
        assert cfg.batch_size == 32

    def test_batch_size_env_out_of_range_keeps_default(self, clean_env):
        clean_env.setenv("MAHAVISHNU_EMBEDDINGS_BATCH_SIZE", "999")
        cfg = EmbeddingConfig.load_from_env()
        assert cfg.batch_size == 32


# ============================== load (layered) ==============================


class TestLayeredLoad:
    """The composite `load` method should not crash even with missing files."""

    def test_load_is_cwd_independent(
        self, clean_env, isolated_default_settings, tmp_path, monkeypatch
    ):
        """Loading resolves settings/ from the package, not the CWD."""
        other_cwd = tmp_path / "elsewhere"
        other_cwd.mkdir()
        monkeypatch.chdir(other_cwd)
        cfg = EmbeddingConfig.load()
        assert isinstance(cfg, EmbeddingConfig)
        assert cfg.model == "text-embedding-3-large"
        assert cfg.dimensions == 1024

    def test_default_settings_dir_is_package_relative(self):
        expected = Path(embeddings_oneiric.__file__).resolve().parents[2] / "settings"
        assert embeddings_oneiric._default_settings_dir() == expected

    def test_load_env_overrides_yaml(
        self, clean_env, isolated_default_settings, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        clean_env.setenv("MAHAVISHNU_EMBEDDINGS_MODEL", "from-env")
        cfg = EmbeddingConfig.load()
        assert cfg.model == "from-env"

    def test_load_merges_layers_in_precedence_order(self, clean_env, tmp_path):
        (tmp_path / "mahavishnu.yaml").write_text(
            "embeddings:\n  model: from-main\n  batch_size: 8\n"
        )
        (tmp_path / "embeddings.yaml").write_text(
            "embeddings:\n  model: from-embeddings\n  dimensions: 768\n"
        )
        (tmp_path / "local.yaml").write_text("embeddings:\n  batch_size: 12\n")
        cfg = EmbeddingConfig.load(tmp_path)
        assert cfg.model == "from-embeddings"
        assert cfg.dimensions == 768
        assert cfg.batch_size == 12

    def test_load_missing_dir_returns_defaults(self, clean_env, tmp_path):
        cfg = EmbeddingConfig.load(tmp_path / "missing")
        assert cfg.batch_size == 32

    def test_top_level_keys_ignored_in_layered_files(self, clean_env, tmp_path):
        (tmp_path / "mahavishnu.yaml").write_text(
            "model: unrelated\ndimensions: 768\nbatch_size: 4\n"
        )
        (tmp_path / "embeddings.yaml").write_text(
            "embeddings:\n  model: fleet-model\n  dimensions: 1024\n"
        )
        cfg = EmbeddingConfig.load(tmp_path)
        assert cfg.model == "fleet-model"
        assert cfg.dimensions == 1024
        assert cfg.batch_size == 32


class TestLayeredLoadErrorBoundaries:
    """Narrowed YAML layer errors: unreadable skipped, bugs propagate."""

    def test_malformed_yaml_layer_is_skipped(self, clean_env, tmp_path):
        (tmp_path / "mahavishnu.yaml").write_text("embeddings: [unclosed\n")
        (tmp_path / "embeddings.yaml").write_text(
            "embeddings:\n  model: from-embeddings\n"
        )
        cfg = EmbeddingConfig.load(tmp_path)
        assert cfg.model == "from-embeddings"

    def test_unreadable_yaml_layer_is_skipped(self, clean_env, tmp_path):
        (tmp_path / "mahavishnu.yaml").mkdir()
        cfg = EmbeddingConfig.load(tmp_path)
        assert isinstance(cfg, EmbeddingConfig)

    def test_unexpected_error_propagates(self, clean_env, tmp_path, monkeypatch):
        (tmp_path / "mahavishnu.yaml").write_text("embeddings:\n  model: x\n")

        def _boom(cls, path, **_kwargs):
            raise ZeroDivisionError("bug")

        monkeypatch.setattr(EmbeddingConfig, "_read_yaml_section", classmethod(_boom))
        with pytest.raises(ZeroDivisionError):
            EmbeddingConfig.load(tmp_path)


# ============================== get_embedding_config (singleton) ==============================


class TestGetEmbeddingConfig:
    """Lazy singleton caching."""

    def test_first_call_creates_config(
        self,
        reset_global_config,
        clean_env,
        isolated_default_settings,
        tmp_path,
        monkeypatch,
    ):
        monkeypatch.chdir(tmp_path)
        cfg = get_embedding_config()
        assert isinstance(cfg, EmbeddingConfig)

    def test_second_call_returns_same_instance(
        self,
        reset_global_config,
        clean_env,
        isolated_default_settings,
        tmp_path,
        monkeypatch,
    ):
        monkeypatch.chdir(tmp_path)
        a = get_embedding_config()
        b = get_embedding_config()
        assert a is b


# ============================== get_embeddings_with_oneiric ==============================


class TestGetEmbeddingsWithOneiric:
    """The high-level helper that delegates to EmbeddingService."""

    async def test_uses_provided_config(self, mock_embedding_service):
        mock_cls, service = mock_embedding_service
        cfg = EmbeddingConfig()
        result = await get_embeddings_with_oneiric(["hello", "world"], cfg)
        assert result == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
        assert mock_cls.call_args.kwargs["config"] is cfg
        service.embed.assert_awaited_once_with(["hello", "world"])

    async def test_falls_back_to_default_config(
        self,
        mock_embedding_service,
        reset_global_config,
        clean_env,
        isolated_default_settings,
        tmp_path,
        monkeypatch,
    ):
        monkeypatch.chdir(tmp_path)
        await get_embeddings_with_oneiric(["x"])
        _mock_cls, service = mock_embedding_service
        service.embed.assert_awaited_once()

    async def test_reuses_service_for_same_config(self, mock_embedding_service):
        mock_cls, service = mock_embedding_service
        cfg = EmbeddingConfig()
        await get_embeddings_with_oneiric(["a"], cfg)
        await get_embeddings_with_oneiric(["b"], cfg)
        assert mock_cls.call_count == 1
        assert service.embed.await_count == 2

    async def test_close_embedding_services_cleans_up_cache(
        self, mock_embedding_service
    ):
        _mock_cls, service = mock_embedding_service
        service.cleanup = AsyncMock()
        await get_embeddings_with_oneiric(["a"], EmbeddingConfig())

        await embeddings_oneiric.close_embedding_services()

        service.cleanup.assert_awaited_once()
        assert embeddings_oneiric._embedding_services == {}


# ============================== OneiricEmbeddingsAdapter ==============================


class TestOneiricEmbeddingsAdapter:
    """The Oneiric-compatible adapter wrapper."""

    async def test_embed(self, mock_embedding_service):
        cfg = EmbeddingConfig()
        adapter = OneiricEmbeddingsAdapter(cfg)
        result = await adapter.embed(["foo", "bar"])
        assert result == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]

    async def test_embed_single(self, mock_embedding_service):
        cfg = EmbeddingConfig()
        adapter = OneiricEmbeddingsAdapter(cfg)
        out = await adapter.embed_single("only")
        # First vector of mocked result
        assert out == [0.1, 0.2, 0.3]

    async def test_cleanup_releases_service(self, mock_embedding_service):
        _mock_cls, service = mock_embedding_service
        service.cleanup = AsyncMock()
        adapter = OneiricEmbeddingsAdapter(EmbeddingConfig())
        await adapter._get_service()

        await adapter.cleanup()

        service.cleanup.assert_awaited_once()
        assert adapter._service is None

    async def test_get_service_caches_instance(self, mock_embedding_service):
        cfg = EmbeddingConfig()
        adapter = OneiricEmbeddingsAdapter(cfg)
        s1 = await adapter._get_service()
        s2 = await adapter._get_service()
        assert s1 is s2

    def test_get_provider_info_keys(self, mock_embedding_service):
        cfg = EmbeddingConfig()
        adapter = OneiricEmbeddingsAdapter(cfg)
        info = adapter.get_provider_info()
        assert info["provider"] == "oneiric"
        assert info["model"] == "text-embedding-3-large"
        assert info["dimensions"] == "1024"
        assert info["batch_size"] == "32"

    def test_is_available_true(self, mock_embedding_service):
        cfg = EmbeddingConfig()
        adapter = OneiricEmbeddingsAdapter(cfg)
        assert adapter.is_available() is True

    def test_is_available_false_when_no_providers(self):
        service_instance = MagicMock()
        service_instance.get_available_providers = MagicMock(return_value=[])
        with patch(
            "mahavishnu.core.embeddings_oneiric.EmbeddingService",
            return_value=service_instance,
        ):
            cfg = EmbeddingConfig()
            adapter = OneiricEmbeddingsAdapter(cfg)
            assert adapter.is_available() is False

    def test_default_config_loaded_when_none_provided(
        self,
        mock_embedding_service,
        reset_global_config,
        clean_env,
        isolated_default_settings,
        tmp_path,
        monkeypatch,
    ):
        monkeypatch.chdir(tmp_path)
        adapter = OneiricEmbeddingsAdapter()
        assert isinstance(adapter.config, EmbeddingConfig)


# ============================== mcp_tool_get_embeddings ==============================


class TestMCPToolGetEmbeddings:
    """The MCP-facing wrapper."""

    async def test_basic_call(
        self,
        mock_embedding_service,
        reset_global_config,
        clean_env,
        isolated_default_settings,
        tmp_path,
        monkeypatch,
    ):
        monkeypatch.chdir(tmp_path)
        result = await mcp_tool_get_embeddings(["hello"])
        assert result["embeddings"] == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
        assert result["model"] == "text-embedding-3-large"
        assert result["provider"] == "mock"
        assert result["dimension"] == 3

    async def test_provider_hint_is_validated_not_reported(
        self,
        mock_embedding_service,
        reset_global_config,
        clean_env,
        isolated_default_settings,
        tmp_path,
        monkeypatch,
    ):
        monkeypatch.chdir(tmp_path)
        result = await mcp_tool_get_embeddings(["hello"], provider="openai")
        # The hint is validated for compatibility but does not change or
        # misreport the resolved backend.
        assert result["provider"] == "mock"

    async def test_reports_resolved_openai_backend(
        self,
        mock_embedding_service,
        reset_global_config,
        clean_env,
        isolated_default_settings,
        tmp_path,
        monkeypatch,
    ):
        _mock_cls, service = mock_embedding_service
        service.backend_name = MagicMock(return_value="openai")
        clean_env.setenv("MAHAVISHNU_EMBEDDINGS_OPENAI_API_KEY", "sk-test")
        monkeypatch.chdir(tmp_path)
        result = await mcp_tool_get_embeddings(["hello"])
        assert result["provider"] == "openai"

    async def test_invalid_provider_raises(
        self,
        mock_embedding_service,
        reset_global_config,
        clean_env,
        isolated_default_settings,
        tmp_path,
        monkeypatch,
    ):
        monkeypatch.chdir(tmp_path)
        with pytest.raises(ValueError, match="Invalid provider"):
            await mcp_tool_get_embeddings(["hello"], provider="bogus")

    async def test_model_override(
        self,
        mock_embedding_service,
        reset_global_config,
        clean_env,
        isolated_default_settings,
        tmp_path,
        monkeypatch,
    ):
        monkeypatch.chdir(tmp_path)
        result = await mcp_tool_get_embeddings(["hello"], model="my-model")
        assert result["model"] == "my-model"

    async def test_empty_texts_returns_zero_dimension(
        self,
        reset_global_config,
        clean_env,
        isolated_default_settings,
        tmp_path,
        monkeypatch,
    ):
        # Override the global service to return zero embeddings
        service_instance = MagicMock()
        result = MagicMock()
        result.embeddings = []
        service_instance.embed = AsyncMock(return_value=result)
        service_instance.backend_name = MagicMock(return_value="mock")

        monkeypatch.chdir(tmp_path)
        with patch(
            "mahavishnu.core.embeddings_oneiric.EmbeddingService",
            return_value=service_instance,
        ):
            out = await mcp_tool_get_embeddings([])
            assert out["dimension"] == 0
            assert out["embeddings"] == []
