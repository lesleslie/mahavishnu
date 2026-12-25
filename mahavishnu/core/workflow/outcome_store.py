"""Durable workflow-outcome storage backed by Oneiric's Postgres adapter.

Control-plane Phase 3 task 6 durable seam (see
``docs/decisions/2026-12-25-workflow-outcome-durable-seam.md``): the
outcome writer still talks to the substrate facade, which now writes
through Oneiric's :class:`PostgresDatabaseAdapter` when a DSN is
configured. Credentials come from ``~/.config/secrets.env`` (or the
process environment), never from settings files.

The adapter exposes only ``execute``/``fetch_one``/``fetch_all`` and no
transaction context or JSONB codec, so one row per outcome key is
written as a single-statement upsert with the JSON payload as text.
``statement_timeout_ms`` is set so Oneiric configures asyncpg with
``statement_cache_size=0``, which also keeps pgbouncer transaction
pooling compatible.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

logger = logging.getLogger(__name__)

#: DSN variables checked in order: process env first, then secrets.env.
DSN_ENV_NAMES: tuple[str, ...] = (
    "MAHAVISHNU_WORKFLOW_OUTCOME_DSN",
    "MAHAVISHNU_PERSISTENCE__POSTGRES_URL",
    "DATABASE_URL",
)

#: The canonical secret file (the repo's operator convention).
SECRETS_ENV_PATH = Path("~/.config/secrets.env").expanduser()

_CREATE_TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS workflow_outcomes ("
    "key TEXT PRIMARY KEY, "
    "payload TEXT NOT NULL, "
    "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"
    ")"
)
_UPSERT_SQL = (
    "INSERT INTO workflow_outcomes (key, payload, updated_at) "
    "VALUES ($1, $2, NOW()) "
    "ON CONFLICT (key) DO UPDATE SET "
    "payload = EXCLUDED.payload, updated_at = EXCLUDED.updated_at"
)
_SELECT_SQL = "SELECT payload FROM workflow_outcomes WHERE key = $1"

#: Bounds long queries and makes Oneiric disable asyncpg statement caching
#: (pgbouncer transaction mode safe).
STATEMENT_TIMEOUT_MS = 5000


def _parse_assignment(line: str) -> tuple[str, str] | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if stripped.startswith("export "):
        stripped = stripped[len("export ") :].strip()
    if "=" not in stripped:
        return None
    name, _, raw_value = stripped.partition("=")
    value = raw_value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        value = value[1:-1]
    return name.strip(), value


def resolve_outcome_dsn() -> str | None:
    """Return the configured Postgres DSN, or ``None`` when unset."""
    for name in DSN_ENV_NAMES:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    secrets_path = Path(SECRETS_ENV_PATH)
    if not secrets_path.is_file():
        return None
    try:
        text = secrets_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        logger.warning(
            "workflow_outcome_dsn_unreadable", extra={"path": str(secrets_path)}
        )
        return None
    for line in text.splitlines():
        parsed = _parse_assignment(line)
        if parsed is None:
            continue
        name, value = parsed
        if name in DSN_ENV_NAMES and value:
            return value
    return None


def _dsn_settings_kwargs(dsn: str) -> dict[str, Any]:
    """Extract connection fields from a PostgreSQL DSN.

    Oneiric's ``PostgresDatabaseSettings`` defaults ``database`` to
    ``"postgres"`` and passes every field to ``asyncpg.create_pool``
    alongside the DSN, so an unset field silently overrides the database
    named in the DSN. Populate the fields explicitly.
    """
    parsed = urlparse(dsn)
    query = parse_qs(parsed.query)
    ssl_mode = (query.get("sslmode") or [""])[0].lower()
    return {
        "dsn": dsn,
        "host": parsed.hostname or "localhost",
        "port": parsed.port or 5432,
        "user": unquote(parsed.username) if parsed.username else "postgres",
        "password": unquote(parsed.password) if parsed.password else None,
        "database": parsed.path.lstrip("/") or "postgres",
        "ssl": ssl_mode in {"require", "verify-ca", "verify-full"},
    }


def build_postgres_adapter(dsn: str) -> Any:
    """Build the Oneiric Postgres adapter for ``dsn``."""
    from oneiric.adapters.database.postgres import (
        PostgresDatabaseAdapter,
        PostgresDatabaseSettings,
    )

    settings = PostgresDatabaseSettings(
        **_dsn_settings_kwargs(dsn),
        statement_timeout_ms=STATEMENT_TIMEOUT_MS,
    )
    return PostgresDatabaseAdapter(settings)


class DurableWorkflowOutcomeStore:
    """Key/payload store over Oneiric's Postgres database adapter."""

    def __init__(self, adapter: Any) -> None:
        self._adapter = adapter
        self._initialized = False
        self._lock = asyncio.Lock()

    async def initialize(self) -> None:
        if self._initialized:
            return
        async with self._lock:
            if self._initialized:
                return
            await self._adapter.init()
            await self._adapter.execute(_CREATE_TABLE_SQL)
            self._initialized = True

    async def put(self, key: str, payload: str) -> bool:
        """Upsert one outcome payload; never raises."""
        try:
            await self.initialize()
            await self._adapter.execute(_UPSERT_SQL, key, payload)
        except Exception:  # durable write failure is logged and reported
            logger.warning(
                "workflow_outcome_durable_write_failed",
                extra={"key": key},
                exc_info=True,
            )
            return False
        return True

    async def get(self, key: str) -> str | None:
        """Read one payload string, or ``None`` on miss/failure."""
        try:
            await self.initialize()
            row = await self._adapter.fetch_one(_SELECT_SQL, key)
        except Exception:  # durable read failure is logged and treated as miss
            logger.warning(
                "workflow_outcome_durable_read_failed",
                extra={"key": key},
                exc_info=True,
            )
            return None
        if row is None:
            return None
        try:
            payload = row["payload"]
        except KeyError, TypeError, IndexError:
            try:
                payload = row[0]
            except KeyError, TypeError, IndexError:
                return None
        return payload if isinstance(payload, str) else None

    async def cleanup(self) -> None:
        await self._adapter.cleanup()
        self._initialized = False


_durable_store: DurableWorkflowOutcomeStore | None = None


def get_durable_store() -> DurableWorkflowOutcomeStore | None:
    """Return the process-wide durable store when a DSN is configured."""
    global _durable_store
    if _durable_store is not None:
        return _durable_store
    dsn = resolve_outcome_dsn()
    if not dsn:
        return None
    _durable_store = DurableWorkflowOutcomeStore(build_postgres_adapter(dsn))
    return _durable_store


def reset_durable_store() -> None:
    """Clear the cached store (tests and shutdown)."""
    global _durable_store
    _durable_store = None


__all__ = [
    "DSN_ENV_NAMES",
    "DurableWorkflowOutcomeStore",
    "build_postgres_adapter",
    "get_durable_store",
    "reset_durable_store",
    "resolve_outcome_dsn",
]
