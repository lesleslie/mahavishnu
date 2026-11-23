"""Read the Bifrost gateway's live configuration store.

Why this module exists
----------------------
Bifrost v2 keeps its runtime configuration in **SQLite**
(``~/.config/bifrost/config.db``): providers, keys, plugins, routing
rules and governance all live in tables there. The ``config.json`` file
beside it is only a **first-run seed** --
:meth:`mahavishnu.bifrost.lifecycle.sync_config` copies the repo
template over it and deliberately leaves the database alone, because the
database is what the gateway actually loads.

Reading ``config.json`` therefore answers *"what did the template say
when it was last copied?"*, not *"how is the running gateway
configured?"*. The two drift apart: this host's seed file still declared
``text-embedding-3-small`` at 1536 dimensions while the running gateway
had been reconfigured to ``text-embedding-3-large`` at 3072, and a test
that asserted against the seed file reported a healthy cache as broken.

Anything that needs the gateway's live configuration -- the semantic
cache's embedding model, the Redis namespace it writes to, the models a
provider key allows -- must read the store.

Every accessor here is read-only and best-effort: a missing store, an
older Bifrost layout, or a locked database yields ``None`` (or an empty
set) rather than raising, because every caller has a safe fallback and
a cache sweep must not die because the config store is unreadable.

Implements: REQ-GREENBASE-006
"""

from __future__ import annotations

import json
import sqlite3
import typing as t
from typing import TYPE_CHECKING

from oneiric.core.logging import get_logger

from .paths import BIFROST_CONFIG_DIR

if TYPE_CHECKING:
    from pathlib import Path

logger = get_logger(__name__)

#: Name of the Bifrost configuration database inside the config dir.
CONFIG_STORE_NAME = "config.db"

#: Plugin whose configuration this module reads most often.
SEMANTIC_CACHE_PLUGIN = "semantic_cache"


def live_store_path() -> Path:
    """Return the path of the Bifrost configuration database."""
    return BIFROST_CONFIG_DIR / CONFIG_STORE_NAME


def _connect(store_path: Path) -> sqlite3.Connection | None:
    """Open the config store read-only, or return ``None`` when unusable.

    The ``mode=ro`` URI makes SQLite refuse to create the file, so a
    missing store stays missing rather than becoming an empty database
    written into the operator's config directory.
    """
    if not store_path.exists():
        # A missing store is not a debug detail: every caller that asks
        # for live configuration gets ``None`` back, and a caller cannot
        # tell "there is no live config" from "the live config is
        # broken". That difference is worth a line in the log.
        logger.warning(f"No Bifrost config store at {store_path}")
        return None
    try:
        return sqlite3.connect(f"file:{store_path}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error:
        logger.exception(f"Could not open the Bifrost config store at {store_path}")
        return None


def _load_json_object(raw: t.Any) -> dict[str, t.Any] | None:
    """Parse a JSON column into an object, or ``None`` when it is not one."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        logger.exception("Bifrost config store holds a malformed JSON column")
        return None
    return parsed if isinstance(parsed, dict) else None


def _load_json_list(raw: t.Any) -> list[t.Any]:
    """Parse a JSON column into a list, or an empty list when it is not one."""
    if not isinstance(raw, str) or not raw.strip():
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        logger.exception("Bifrost config store holds a malformed JSON column")
        return []
    return parsed if isinstance(parsed, list) else []


def read_plugin_config(
    plugin_name: str,
    *,
    store_path: Path | None = None,
) -> dict[str, t.Any] | None:
    """Read one plugin's live configuration block.

    Args:
        plugin_name: The plugin's name, for example ``semantic_cache``.
        store_path: The config store to read. Defaults to the live one.

    Returns:
        The plugin's ``config`` object, or ``None`` when the plugin is
        not registered or the store cannot be read.
    """
    path = store_path or live_store_path()
    connection = _connect(path)
    if connection is None:
        return None
    try:
        row = connection.execute(
            "SELECT config_json FROM config_plugins WHERE name = ?",
            (plugin_name,),
        ).fetchone()
    except sqlite3.Error:
        logger.exception(
            f"Could not read plugin {plugin_name!r} from the Bifrost config store"
        )
        return None
    finally:
        connection.close()
    if row is None:
        return None
    return _load_json_object(row[0])


def read_provider_key_models(
    provider: str,
    *,
    store_path: Path | None = None,
) -> set[str]:
    """Read the models a provider's enabled keys allow.

    Bifrost resolves a key *before* dispatching upstream, and a key only
    serves the models named in its allowlist. A model missing from every
    key's list fails locally with ``no_key_supports_model`` and never
    reaches the provider, so the allowlist -- not the upstream account --
    decides whether a model is usable.

    Args:
        provider: The provider's name, for example ``openai``.
        store_path: The config store to read. Defaults to the live one.

    Returns:
        The union of the allowlists of the provider's enabled keys.
    """
    path = store_path or live_store_path()
    connection = _connect(path)
    if connection is None:
        return set()
    allowed: set[str] = set()
    try:
        rows = connection.execute(
            "SELECT models_json FROM config_keys WHERE provider = ? AND enabled = 1",
            (provider,),
        ).fetchall()
    except sqlite3.Error:
        logger.exception(
            f"Could not read the {provider!r} key allowlist from the "
            "Bifrost config store"
        )
        return set()
    finally:
        connection.close()
    for row in rows:
        allowed.update(str(model) for model in _load_json_list(row[0]))
    return allowed


def read_vector_store_addr(
    *,
    store_path: Path | None = None,
) -> tuple[str, int] | None:
    """Read the Redis address the gateway's vector store points at.

    Args:
        store_path: The config store to read. Defaults to the live one.

    Returns:
        The ``(host, port)`` pair, or ``None`` when the store declares
        no usable address.
    """
    path = store_path or live_store_path()
    connection = _connect(path)
    if connection is None:
        return None
    try:
        row = connection.execute(
            "SELECT config FROM config_vector_store LIMIT 1"
        ).fetchone()
    except sqlite3.Error:
        logger.exception(
            "Could not read the vector store address from the Bifrost config store"
        )
        return None
    finally:
        connection.close()
    if row is None:
        return None
    config = _load_json_object(row[0])
    if config is None:
        return None
    addr = config.get("addr")
    # The store wraps the value: {"addr": {"value": "host:port",
    # "type": "plain_text"}}. The seed file carries the bare string.
    if isinstance(addr, dict):
        addr = addr.get("value")
    if not isinstance(addr, str) or ":" not in addr:
        return None
    host, _, port = addr.rpartition(":")
    try:
        return (host or "localhost", int(port))
    except ValueError:
        return None


def read_semantic_cache_namespace(
    *,
    store_path: Path | None = None,
) -> str | None:
    """Read the Redis namespace the semantic cache writes to.

    The namespace is not a constant: moving the cache to a wider
    embedding model means a wider vector, and RediSearch cannot resize a
    ``VECTOR`` attribute in place. The gateway therefore gets a *new*
    namespace for the new model, and anything that sweeps or inspects
    the cache has to read that name rather than assume it.

    Args:
        store_path: The config store to read. Defaults to the live one.

    Returns:
        The namespace, or ``None`` when the plugin does not declare one
        (Bifrost then uses its own default).
    """
    config = read_plugin_config(SEMANTIC_CACHE_PLUGIN, store_path=store_path)
    if config is None:
        return None
    namespace = config.get("vector_store_namespace")
    if not isinstance(namespace, str) or not namespace.strip():
        return None
    return namespace.strip()


__all__ = [
    "CONFIG_STORE_NAME",
    "SEMANTIC_CACHE_PLUGIN",
    "live_store_path",
    "read_plugin_config",
    "read_provider_key_models",
    "read_semantic_cache_namespace",
    "read_vector_store_addr",
]
