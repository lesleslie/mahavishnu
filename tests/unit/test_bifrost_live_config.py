"""Unit tests for the Bifrost live-config reader.

Why this file exists
--------------------
Bifrost v2 keeps its runtime configuration in SQLite
(``~/.config/bifrost/config.db``). The ``config.json`` file beside it is
only a first-run seed, and the two drift: this host's seed file still
declared ``text-embedding-3-small`` while the running gateway had been
reconfigured to ``text-embedding-3-large``.

These tests pin the reader's contract:

- it reads the **store**, and only the store;
- it is read-only -- a missing store is a clean ``None``, never an
  empty database written into the operator's config directory;
- it is best-effort -- a malformed column, an absent table or a locked
  database yields ``None`` (or an empty set) instead of raising, because
  every caller has a safe fallback.

The stores here are built in a temporary directory with the same
schema Bifrost uses, so the tests never touch the operator's real
config.

req: REQ-GREENBASE-006
"""

from __future__ import annotations

import json
import sqlite3
from typing import TYPE_CHECKING, Any

import pytest

from mahavishnu.bifrost.live_config import (
    live_store_path,
    read_plugin_config,
    read_provider_key_models,
    read_semantic_cache_namespace,
    read_vector_store_addr,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit

#: The subset of Bifrost's schema the reader touches.
_SCHEMA = """
CREATE TABLE config_plugins (
    id INTEGER PRIMARY KEY,
    name TEXT,
    enabled INTEGER,
    config_json TEXT
);
CREATE TABLE config_keys (
    id INTEGER PRIMARY KEY,
    name TEXT,
    provider TEXT,
    models_json TEXT,
    enabled INTEGER
);
CREATE TABLE config_vector_store (
    id INTEGER PRIMARY KEY,
    enabled INTEGER,
    type TEXT,
    config TEXT
);
"""


def _make_store(path: Path) -> sqlite3.Connection:
    """Create a Bifrost-shaped config store at ``path``."""
    connection = sqlite3.connect(path)
    connection.executescript(_SCHEMA)
    return connection


@pytest.fixture
def store(tmp_path: Path) -> Path:
    """A Bifrost-shaped config store holding one plugin and two keys."""
    path = tmp_path / "config.db"
    connection = _make_store(path)
    connection.execute(
        "INSERT INTO config_plugins (name, enabled, config_json) VALUES (?, ?, ?)",
        (
            "semantic_cache",
            1,
            json.dumps(
                {
                    "embedding_model": "text-embedding-3-large",
                    "dimension": 3072,
                    "provider": "openai",
                    "threshold": 0.95,
                    "vector_store_namespace": "BifrostSemanticCacheLarge",
                }
            ),
        ),
    )
    connection.execute(
        "INSERT INTO config_keys (name, provider, models_json, enabled) "
        "VALUES (?, ?, ?, ?)",
        ("openai-primary", "openai", json.dumps(["gpt-5.4"]), 1),
    )
    connection.execute(
        "INSERT INTO config_keys (name, provider, models_json, enabled) "
        "VALUES (?, ?, ?, ?)",
        (
            "openai-embeddings",
            "openai",
            json.dumps(["text-embedding-3-large"]),
            1,
        ),
    )
    connection.execute(
        "INSERT INTO config_keys (name, provider, models_json, enabled) "
        "VALUES (?, ?, ?, ?)",
        ("openai-disabled", "openai", json.dumps(["text-embedding-3-small"]), 0),
    )
    connection.execute(
        "INSERT INTO config_vector_store (enabled, type, config) VALUES (?, ?, ?)",
        (
            1,
            "redis",
            json.dumps(
                {"addr": {"value": "cache.internal:6380", "type": "plain_text"}}
            ),
        ),
    )
    connection.commit()
    connection.close()
    return path


class TestReadPluginConfig:
    """The plugin block the gateway actually loaded."""

    def test_reads_the_registered_plugin(self, store: Path) -> None:
        config = read_plugin_config("semantic_cache", store_path=store)
        assert config is not None
        assert config["embedding_model"] == "text-embedding-3-large"
        assert config["dimension"] == 3072

    def test_unknown_plugin_is_none(self, store: Path) -> None:
        assert read_plugin_config("no_such_plugin", store_path=store) is None

    def test_malformed_json_is_none(self, store: Path) -> None:
        connection = sqlite3.connect(store)
        connection.execute(
            "UPDATE config_plugins SET config_json = ? WHERE name = ?",
            ("{not json", "semantic_cache"),
        )
        connection.commit()
        connection.close()
        assert read_plugin_config("semantic_cache", store_path=store) is None

    def test_a_store_without_the_table_is_none(self, tmp_path: Path) -> None:
        path = tmp_path / "config.db"
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE unrelated (id INTEGER)")
        connection.commit()
        connection.close()
        assert read_plugin_config("semantic_cache", store_path=path) is None

    def test_a_missing_store_is_none(self, tmp_path: Path) -> None:
        assert (
            read_plugin_config("semantic_cache", store_path=tmp_path / "absent.db")
            is None
        )

    def test_a_missing_store_creates_no_file(self, tmp_path: Path) -> None:
        """Read-only access must not leave an empty database behind."""
        absent = tmp_path / "absent.db"
        read_plugin_config("semantic_cache", store_path=absent)
        assert not absent.exists()


class TestReadProviderKeyModels:
    """The allowlist that decides whether a model can be served at all."""

    def test_unions_the_enabled_keys(self, store: Path) -> None:
        allowed = read_provider_key_models("openai", store_path=store)
        assert allowed == {"gpt-5.4", "text-embedding-3-large"}

    def test_a_disabled_key_does_not_contribute(self, store: Path) -> None:
        """A disabled key cannot serve a request, so it cannot allow a model."""
        allowed = read_provider_key_models("openai", store_path=store)
        assert "text-embedding-3-small" not in allowed

    def test_an_unknown_provider_is_empty(self, store: Path) -> None:
        assert read_provider_key_models("no_such_provider", store_path=store) == set()

    def test_a_missing_store_is_empty(self, tmp_path: Path) -> None:
        assert (
            read_provider_key_models("openai", store_path=tmp_path / "absent.db")
            == set()
        )


class TestReadVectorStoreAddr:
    """The Redis address the gateway's vector store points at."""

    def test_reads_the_wrapped_address(self, store: Path) -> None:
        assert read_vector_store_addr(store_path=store) == ("cache.internal", 6380)

    def test_reads_a_bare_address(self, store: Path) -> None:
        connection = sqlite3.connect(store)
        connection.execute(
            "UPDATE config_vector_store SET config = ?",
            (json.dumps({"addr": "redis.local:6379"}),),
        )
        connection.commit()
        connection.close()
        assert read_vector_store_addr(store_path=store) == ("redis.local", 6379)

    def test_an_absent_row_is_none(self, store: Path) -> None:
        connection = sqlite3.connect(store)
        connection.execute("DELETE FROM config_vector_store")
        connection.commit()
        connection.close()
        assert read_vector_store_addr(store_path=store) is None

    def test_an_unusable_address_is_none(self, store: Path) -> None:
        connection = sqlite3.connect(store)
        connection.execute(
            "UPDATE config_vector_store SET config = ?",
            (json.dumps({"addr": "no-port-here"}),),
        )
        connection.commit()
        connection.close()
        assert read_vector_store_addr(store_path=store) is None

    def test_a_non_numeric_port_is_none(self, store: Path) -> None:
        connection = sqlite3.connect(store)
        connection.execute(
            "UPDATE config_vector_store SET config = ?",
            (json.dumps({"addr": "host:not-a-port"}),),
        )
        connection.commit()
        connection.close()
        assert read_vector_store_addr(store_path=store) is None

    def test_a_missing_store_is_none(self, tmp_path: Path) -> None:
        assert read_vector_store_addr(store_path=tmp_path / "absent.db") is None


class TestReadSemanticCacheNamespace:
    """The namespace the running cache writes to."""

    def test_reads_the_namespace(self, store: Path) -> None:
        assert (
            read_semantic_cache_namespace(store_path=store)
            == "BifrostSemanticCacheLarge"
        )

    def test_a_plugin_without_a_namespace_is_none(self, store: Path) -> None:
        connection = sqlite3.connect(store)
        connection.execute(
            "UPDATE config_plugins SET config_json = ? WHERE name = ?",
            (json.dumps({"dimension": 3072}), "semantic_cache"),
        )
        connection.commit()
        connection.close()
        assert read_semantic_cache_namespace(store_path=store) is None

    def test_a_blank_namespace_is_none(self, store: Path) -> None:
        connection = sqlite3.connect(store)
        connection.execute(
            "UPDATE config_plugins SET config_json = ? WHERE name = ?",
            (json.dumps({"vector_store_namespace": "   "}), "semantic_cache"),
        )
        connection.commit()
        connection.close()
        assert read_semantic_cache_namespace(store_path=store) is None

    def test_a_missing_store_is_none(self, tmp_path: Path) -> None:
        assert read_semantic_cache_namespace(store_path=tmp_path / "absent.db") is None


def test_live_store_path_points_at_the_config_database() -> None:
    """The default store is the gateway's own config database."""
    path = live_store_path()
    assert path.name == "config.db"
    assert path.parent.name == "bifrost"


def test_the_readers_never_mutate_the_store(store: Path) -> None:
    """Reading the live configuration must not write to it."""
    before = store.read_bytes()
    read_plugin_config("semantic_cache", store_path=store)
    read_provider_key_models("openai", store_path=store)
    read_vector_store_addr(store_path=store)
    read_semantic_cache_namespace(store_path=store)
    assert store.read_bytes() == before


def test_a_store_whose_config_columns_are_absent_degrades_quietly(
    tmp_path: Path,
) -> None:
    """Every reader must survive a store it does not understand."""
    path = tmp_path / "config.db"
    connection = _make_store(path)
    connection.execute("DROP TABLE config_plugins")
    connection.execute("DROP TABLE config_keys")
    connection.execute("DROP TABLE config_vector_store")
    connection.commit()
    connection.close()

    assert read_plugin_config("semantic_cache", store_path=path) is None
    assert read_provider_key_models("openai", store_path=path) == set()
    assert read_vector_store_addr(store_path=path) is None
    assert read_semantic_cache_namespace(store_path=path) is None


def test_a_non_dict_config_column_is_none(store: Path) -> None:
    """A JSON array is not a config object."""
    connection = sqlite3.connect(store)
    connection.execute(
        "UPDATE config_plugins SET config_json = ? WHERE name = ?",
        (json.dumps(["not", "an", "object"]), "semantic_cache"),
    )
    connection.commit()
    connection.close()
    assert read_plugin_config("semantic_cache", store_path=store) is None


def test_a_non_list_models_column_is_empty(store: Path) -> None:
    """A JSON object is not a model list."""
    connection = sqlite3.connect(store)
    connection.execute(
        "UPDATE config_keys SET models_json = ? WHERE provider = ?",
        (json.dumps({"not": "a list"}), "openai"),
    )
    connection.commit()
    connection.close()
    assert read_provider_key_models("openai", store_path=store) == set()


def test_the_reader_returns_plain_json_types(store: Path) -> None:
    """The values are JSON scalars, not SQLite types."""
    config: dict[str, Any] | None = read_plugin_config(
        "semantic_cache", store_path=store
    )
    assert config is not None
    assert isinstance(config["dimension"], int)
    assert isinstance(config["embedding_model"], str)
