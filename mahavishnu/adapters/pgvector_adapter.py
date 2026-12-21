"""Extended pgvector adapter with HNSW support for Mahavishnu.

Subclasses Oneiric's :class:`oneiric.adapters.vector.pgvector.PgvectorAdapter`
so this module inherits Oneiric's safety controls:

- namespace ACL via ``assert_caller_namespace_allowed`` (REQ-OSUB-B-004)
- JSONB ``metadata`` decoding chokepoint (``_decode_metadata``)
- injectable ``pool_factory`` and ``register_vector`` hooks

while keeping the extensions Oneiric's adapter lacks:

- HNSW (Hierarchical Navigable Small World) indexing plus IVFFlat fallback
- per-query ``hnsw.ef_search`` override
- metadata GIN index for JSONB containment filters
- ``created_at`` / ``updated_at`` columns

HNSW vs IVFFlat:
- HNSW: Better recall, higher memory, slower builds, faster queries (10K+ QPS)
- IVFFlat: Faster builds, lower memory, good for exact search (< 100K vectors)
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import json
import logging
import re
from typing import Any, cast
from uuid import UUID, uuid4

from oneiric.adapters.vector.pgvector import (
    PgvectorAdapter as OneiricPgvectorAdapter,
)
from oneiric.adapters.vector.pgvector import (
    PgvectorSettings as OneiricPgvectorSettings,
)
from pydantic import Field

logger = logging.getLogger(__name__)

# Safe identifier pattern for SQL
SAFE_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _decode_metadata(value: Any) -> dict[str, Any]:
    """Return JSONB ``metadata`` as a dict.

    asyncpg hands JSONB back as ``str`` unless a codec is registered, so decode it
    here. NULL, empty, malformed, or non-object values become ``{}``.
    """
    if isinstance(value, str):
        try:
            value = json.loads(value) if value else None
        except json.JSONDecodeError:
            logger.warning("pgvector-metadata-decode-failed")
            return {}
    return value if isinstance(value, dict) else {}


class IndexType(StrEnum):
    """Vector index types for pgvector."""

    HNSW = "hnsw"  # Better recall, higher memory, faster queries
    IVFFLAT = "ivfflat"  # Faster builds, lower memory


@dataclass
class HNSWConfig:
    """HNSW index configuration.

    Attributes:
        m: Number of bi-directional links (4-48, higher = better recall, more memory)
        ef_construction: Search depth during build (16-256, higher = better index, slower build)
        ef_search: Query-time search depth (10-200, higher = better recall, slower query)
    """

    m: int = 16
    ef_construction: int = 64
    ef_search: int = 40

    def __post_init__(self) -> None:
        """Validate configuration."""
        if not 4 <= self.m <= 48:
            raise ValueError(f"HNSW m must be between 4 and 48, got {self.m}")
        if not 16 <= self.ef_construction <= 256:
            raise ValueError(
                f"HNSW ef_construction must be between 16 and 256, got {self.ef_construction}"
            )
        if not 10 <= self.ef_search <= 200:
            raise ValueError(
                f"HNSW ef_search must be between 10 and 200, got {self.ef_search}"
            )


@dataclass
class IVFFlatConfig:
    """IVFFlat index configuration.

    Attributes:
        lists: Number of clusters (typically sqrt(rows) for best performance)
    """

    lists: int = 100

    def __post_init__(self) -> None:
        """Validate configuration."""
        if self.lists < 1:
            raise ValueError(f"IVFFlat lists must be >= 1, got {self.lists}")


class PgvectorSettings(OneiricPgvectorSettings):
    """Settings for Mahavishnu's pgvector adapter.

    Inherits Oneiric's connection fields, namespace ACL settings
    (``caller_namespace`` / ``cross_namespace_grant``) and pool sizing, and
    adds HNSW/IVFFlat index configuration.
    """

    database: str = Field(default="mahavishnu", description="PostgreSQL database name")

    # Connection settings
    min_connections: int = Field(
        default=1, ge=1, description="Minimum pool connections"
    )

    # Index configuration
    index_type: IndexType = Field(
        default=IndexType.HNSW, description="Vector index type"
    )
    hnsw_config: HNSWConfig = Field(
        default_factory=HNSWConfig, description="HNSW settings"
    )
    ivfflat_config: IVFFlatConfig = Field(
        default_factory=IVFFlatConfig, description="IVFFlat settings"
    )


class PgvectorAdapter(OneiricPgvectorAdapter):
    """Production pgvector adapter with HNSW support.

    Subclasses Oneiric's ``PgvectorAdapter``, inheriting the namespace ACL
    (``assert_caller_namespace_allowed``), the JSONB decode chokepoint
    (hardened here for malformed values) and the injectable pool factory /
    ``register_vector`` constructor hooks. Overrides the query and DDL paths
    to add HNSW/IVFFlat selection, per-query ``ef_search``, the metadata GIN
    index and ``created_at`` / ``updated_at`` columns.

    Example:
        >>> settings = PgvectorSettings(
        ...     host="localhost",
        ...     database="mahavishnu",
        ...     index_type=IndexType.HNSW,
        ...     hnsw_config=HNSWConfig(m=16, ef_construction=64)
        ... )
        >>> adapter = PgvectorAdapter(settings)
        >>> await adapter.init()
        >>> await adapter.create_collection("traces", dimension=384)
        >>> await adapter.insert("traces", [{"id": "1", "vector": [0.1]}])
        >>> results = await adapter.search("traces", [0.1], limit=10)
    """

    @property
    def _pg_settings(self) -> PgvectorSettings:
        return cast("PgvectorSettings", self._settings)

    async def init(self) -> None:
        """Initialize connection pool and ensure extension."""
        await self._ensure_pool()
        if self._pg_settings.ensure_extension:
            await self._ensure_extension()
        self._logger.info(
            "pgvector-adapter-init",
            index_type=self._pg_settings.index_type.value,
        )

    async def health(self) -> bool:
        """Check connection health.

        Returns:
            True if healthy, False otherwise
        """
        try:
            async with self._connection() as conn:
                await conn.execute("SELECT 1")
            return True
        except Exception as exc:  # pgvector health probe soft-fails to False on any DB connect/auth error  # background task — broad catch is the documented contract  # noqa: BLE001, RUF100
            self._logger.warning("pgvector-health-failed", error=str(exc))
            return False

    async def search(
        self,
        collection: str,
        query_vector: list[float],
        limit: int = 10,
        filter_expr: dict[str, Any] | None = None,
        include_vectors: bool = False,
        ef_search: int | None = None,
        *,
        namespace: str | None = None,
        **_: Any,
    ) -> list[Any]:
        """Search for similar vectors.

        Args:
            collection: Collection/table name
            query_vector: Query embedding vector
            limit: Maximum results to return
            filter_expr: Optional metadata filter (JSONB containment)
            include_vectors: Include vectors in results
            ef_search: Override HNSW ef_search for this query
            namespace: Target namespace; enforced by Oneiric's namespace ACL

        Returns:
            List of search results with id, score, metadata, and optionally vector
        """
        target_namespace = self.assert_caller_namespace_allowed(namespace)
        table = self._qualified_collection_for_namespace(collection, target_namespace)
        operator = self._distance_operator()
        params: list[Any] = []

        # Build query
        select_fields = (
            f"id, metadata, {'embedding' if include_vectors else 'NULL'} AS embedding, "
        )
        select_fields += f"embedding {operator} $1::vector AS distance"

        sql_parts = [f"SELECT {select_fields} FROM {table}"]
        params.append(query_vector)

        if filter_expr:
            sql_parts.append("WHERE metadata @> $2::jsonb")
            params.append(json.dumps(filter_expr))
            limit_param = "$3"
        else:
            limit_param = "$2"

        params.append(limit)
        sql_parts.append(f"ORDER BY distance ASC LIMIT {limit_param}")

        sql = "\n".join(sql_parts)
        async with self._connection() as conn:
            if ef_search is not None and self._pg_settings.index_type == IndexType.HNSW:
                # SET is a utility statement and cannot take bind parameters, and
                # the setting is per-connection: set it transaction-locally on the
                # same connection that runs the search.
                async with conn.transaction():
                    await conn.fetchval(
                        "SELECT set_config('hnsw.ef_search', $1, true)",
                        str(ef_search),
                    )
                    records = await conn.fetch(sql, *params)
            else:
                records = await conn.fetch(sql, *params)

        return [
            {
                "id": record["id"],
                "score": float(record["distance"]),
                "metadata": self._decode_metadata(record["metadata"]),
                "vector": record["embedding"] if include_vectors else None,
            }
            for record in records
        ]

    async def insert(
        self,
        collection: str,
        documents: list[Any],
        **_: Any,
    ) -> list[str]:
        """Insert documents into collection.

        Args:
            collection: Collection/table name
            documents: List of documents (dicts or ``VectorDocument`` models)
                with id, vector, metadata

        Returns:
            List of inserted document IDs
        """
        return await self._write_documents(collection, documents, upsert=False)

    async def upsert(
        self,
        collection: str,
        documents: list[Any],
        **_: Any,
    ) -> list[str]:
        """Upsert documents into collection.

        Args:
            collection: Collection/table name
            documents: List of documents (dicts or ``VectorDocument`` models)
                with id, vector, metadata

        Returns:
            List of upserted document IDs
        """
        return await self._write_documents(collection, documents, upsert=True)

    async def delete(
        self,
        collection: str,
        ids: list[str | int | UUID],
        **_: Any,
    ) -> bool:
        """Delete documents by ID.

        Args:
            collection: Collection/table name
            ids: List of document IDs to delete

        Returns:
            True if successful
        """
        if not ids:
            return True

        table = self._qualified_table(collection)
        async with self._connection() as conn:
            # SQL built by helper; ids flow as $1.
            await conn.execute(self._sql_delete_by_ids(table), ids)
        return True

    async def get(
        self,
        collection: str,
        ids: list[str],
        include_vectors: bool = False,
        **_: Any,
    ) -> list[Any]:
        """Get documents by ID.

        Args:
            collection: Collection/table name
            ids: List of document IDs
            include_vectors: Include vectors in results

        Returns:
            List of documents
        """
        if not ids:
            return []

        table = self._qualified_table(collection)
        fields = "id, metadata" + (", embedding" if include_vectors else "")

        async with self._connection() as conn:
            records = await conn.fetch(
                f"SELECT {fields} FROM {table} WHERE id = ANY($1::text[])", ids
            )

        return [
            {
                "id": record["id"],
                "metadata": self._decode_metadata(record["metadata"]),
                "vector": record["embedding"] if include_vectors else [],
            }
            for record in records
        ]

    async def count(
        self,
        collection: str,
        filter_expr: dict[str, Any] | None = None,
        **_: Any,
    ) -> int:
        """Count documents in collection.

        Args:
            collection: Collection/table name
            filter_expr: Optional metadata filter

        Returns:
            Document count
        """
        table = self._qualified_table(collection)

        if filter_expr:
            sql = f"SELECT COUNT(*) FROM {table} WHERE metadata @> $1::jsonb"
            params: tuple[Any, ...] = (json.dumps(filter_expr),)
        else:
            sql = f"SELECT COUNT(*) FROM {table}"
            params = ()

        async with self._connection() as conn:
            value = await conn.fetchval(sql, *params)
        return int(value or 0)

    async def create_collection(
        self,
        name: str,
        dimension: int,
        distance_metric: str = "cosine",
        **_: Any,
    ) -> bool:
        """Create a new collection with vector index.

        Args:
            name: Collection name
            dimension: Vector dimension
            distance_metric: Distance metric (cosine, euclidean, dot_product)

        Returns:
            True if successful
        """
        table_name = self._normalize_name(name)
        schema = self._sanitize_identifier(self._settings.db_schema)
        qualified = f'"{schema}"."{table_name}"'
        operator_class = self._index_operator_class(distance_metric)

        async with self._connection() as conn:
            # Ensure extension
            if self._settings.ensure_extension:
                await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")

            # Create table (SQL built by helper with validated identifiers/values).
            await conn.execute(self._sql_create_table(qualified, dimension))

            # Create appropriate index
            if self._pg_settings.index_type == IndexType.HNSW:
                config = self._pg_settings.hnsw_config
                await conn.execute(
                    self._sql_create_hnsw_index(
                        table_name,
                        qualified,
                        operator_class,
                        config.m,
                        config.ef_construction,
                    )
                )
            else:  # IVFFlat
                config = self._pg_settings.ivfflat_config
                await conn.execute(
                    self._sql_create_ivfflat_index(
                        table_name,
                        qualified,
                        operator_class,
                        config.lists,
                    )
                )

            # Create metadata GIN index
            await conn.execute(self._sql_create_metadata_index(table_name, qualified))

        self._logger.info(
            "pgvector-collection-created",
            collection_name=name,
            dimension=dimension,
            index_type=self._pg_settings.index_type.value,
        )
        return True

    async def delete_collection(self, name: str, **_: Any) -> bool:
        """Delete a collection.

        Args:
            name: Collection name

        Returns:
            True if successful
        """
        table_name = self._normalize_name(name)
        schema = self._sanitize_identifier(self._settings.db_schema)
        qualified = f'"{schema}"."{table_name}"'

        async with self._connection() as conn:
            # SQL built by helper with validated identifier.
            await conn.execute(self._sql_drop_table(qualified))

        self._logger.info("pgvector-collection-deleted", collection_name=name)
        return True

    async def list_collections(self, **_: Any) -> list[str]:
        """List all collections.

        Returns:
            List of collection names
        """
        prefix = self._normalize_name("")

        async with self._connection() as conn:
            records = await conn.fetch(
                """
                SELECT table_name FROM information_schema.tables
                WHERE table_schema = $1 AND table_name LIKE $2
                """,
                self._sanitize_identifier(self._settings.db_schema),
                f"{prefix}%",
            )

        return [record["table_name"] for record in records or []]

    # Private methods

    @staticmethod
    def _decode_metadata(value: Any) -> dict[str, Any]:
        """Return JSONB ``metadata`` as a dict (hardened decode).

        Overrides Oneiric's chokepoint so malformed JSON and non-object JSON
        degrade to ``{}`` instead of raising.
        """
        return _decode_metadata(value)

    def _normalize_collection_name(self, name: str) -> str:
        """Oneiric hook delegating to this adapter's name normalization."""
        return self._normalize_name(name)

    async def _create_client(self) -> Any:
        """Create the connection pool via injected factory or asyncpg."""
        factory = self._pool_factory
        if factory is None:
            try:
                import asyncpg
            except ImportError as exc:
                raise RuntimeError(
                    "asyncpg and pgvector required: pip install asyncpg pgvector"
                ) from exc
            factory = asyncpg.create_pool

        register = self._register_vector
        if register is None:
            try:
                from pgvector.asyncpg import register_vector as _register_vector
            except ImportError as exc:
                raise RuntimeError(
                    "asyncpg and pgvector required: pip install asyncpg pgvector"
                ) from exc

            async def register_vector(conn: Any) -> None:
                await _register_vector(conn)

            register = register_vector

        async def init_conn(conn: Any) -> None:
            await register(conn)

        return await factory(init=init_conn, **self._connection_kwargs())

    async def _ensure_pool(self) -> Any:
        """Ensure connection pool exists (alias for Oneiric's hook)."""
        return await self._ensure_client()

    async def _ensure_extension(self) -> None:
        """Ensure pgvector extension is installed."""
        async with self._connection() as conn:
            await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")

    def _connection_kwargs(self) -> dict[str, Any]:
        """Build connection kwargs."""
        if self._settings.dsn:
            return {"dsn": self._settings.dsn}

        kwargs: dict[str, Any] = {
            "host": self._settings.host,
            "port": self._settings.port,
            "user": self._settings.user,
            "database": self._settings.database,
            "min_size": self._pg_settings.min_connections,
            "max_size": self._settings.max_connections,
        }

        if self._settings.password:
            kwargs["password"] = self._settings.password.get_secret_value()

        if self._settings.ssl:
            kwargs["ssl"] = True

        if self._settings.statement_timeout_ms:
            kwargs["command_timeout"] = self._settings.statement_timeout_ms / 1000

        return kwargs

    def _index_operator_class(self, distance_metric: str) -> str:
        """Get index operator class."""
        metric = distance_metric.lower()
        if metric in {"euclidean", "l2"}:
            return "vector_l2_ops"
        if metric in {"dot_product", "inner_product"}:
            return "vector_ip_ops"
        return "vector_cosine_ops"

    def _qualified_table(self, collection: str) -> str:
        """Get qualified table name."""
        schema = self._sanitize_identifier(self._settings.db_schema)
        name = self._normalize_name(collection)
        return f'"{schema}"."{name}"'

    def _normalize_name(self, name: str) -> str:
        """Normalize collection name to valid table name."""
        base = f"{self._settings.collection_prefix}{name}"
        sanitized = re.sub(r"[^A-Za-z0-9_]", "_", base)
        if not sanitized:
            raise ValueError("Invalid collection name")
        if sanitized[0].isdigit():
            sanitized = f"v_{sanitized}"
        return sanitized

    def _sanitize_identifier(self, identifier: str) -> str:
        """Sanitize SQL identifier."""
        normalized = re.sub(r"[^A-Za-z0-9_]", "_", identifier)
        if not normalized:
            raise ValueError("Invalid identifier")
        if normalized[0].isdigit():
            normalized = f"v_{normalized}"
        if not SAFE_IDENTIFIER_PATTERN.fullmatch(normalized):
            raise ValueError(f"Unsafe identifier: {identifier}")
        return normalized

    # ------------------------------------------------------------------------
    # DDL helpers — build SQL via validated identifier/value interpolation.
    #
    # asyncpg cannot parameterize DDL identifiers or DDL integer literals in
    # PostgreSQL, so the validation-before-interpolation pattern is the safe
    # equivalent. The nosemgrep directives suppress false-positive warnings
    # from semgrep pattern-based rules; the values being interpolated are
    # strictly typed and pre-validated:
    # - identifiers: passed through `_sanitize_identifier` / `_normalize_name`
    #   which enforce a strict alphanumeric+underscore pattern
    # - integers: typed as `int` and bounded by Pydantic Field constraints
    # ------------------------------------------------------------------------
    # nosemgrep: python.lang.security.audit.formatted-sql-query, python.lang.security.audit.sql-string-concatenation
    def _sql_create_table(self, qualified: str, dimension: int) -> str:
        return f"""
            CREATE TABLE IF NOT EXISTS {qualified} (
                id TEXT PRIMARY KEY,
                embedding vector({dimension}),
                metadata JSONB DEFAULT '{{}}'::jsonb,
                created_at TIMESTAMPTZ DEFAULT NOW(),
                updated_at TIMESTAMPTZ DEFAULT NOW()
            )
            """

    # nosemgrep: python.lang.security.audit.formatted-sql-query, python.lang.security.audit.sql-string-concatenation
    def _sql_create_hnsw_index(
        self,
        table_name: str,
        qualified: str,
        operator_class: str,
        m: int,
        ef_construction: int,
    ) -> str:
        return f"""
            CREATE INDEX IF NOT EXISTS {table_name}_embedding_hnsw_idx
            ON {qualified}
            USING hnsw (embedding {operator_class})
            WITH (m = {m}, ef_construction = {ef_construction})
            """

    # nosemgrep: python.lang.security.audit.formatted-sql-query, python.lang.security.audit.sql-string-concatenation
    def _sql_create_ivfflat_index(
        self, table_name: str, qualified: str, operator_class: str, lists: int
    ) -> str:
        return f"""
            CREATE INDEX IF NOT EXISTS {table_name}_embedding_ivf_idx
            ON {qualified}
            USING ivfflat (embedding {operator_class})
            WITH (lists = {lists})
            """

    # nosemgrep: python.lang.security.audit.formatted-sql-query, python.lang.security.audit.sql-string-concatenation
    def _sql_create_metadata_index(self, table_name: str, qualified: str) -> str:
        return f"""
            CREATE INDEX IF NOT EXISTS {table_name}_metadata_idx
            ON {qualified} USING GIN (metadata)
            """

    # nosemgrep: python.lang.security.audit.formatted-sql-query, python.lang.security.audit.sql-string-concatenation
    def _sql_delete_by_ids(self, table: str) -> str:
        # {table} is a validated identifier. User-supplied ids flow via $1.
        return f"DELETE FROM {table} WHERE id = ANY($1::text[])"

    # nosemgrep: python.lang.security.audit.formatted-sql-query, python.lang.security.audit.sql-string-concatenation
    def _sql_drop_table(self, qualified: str) -> str:
        return f"DROP TABLE IF EXISTS {qualified}"

    async def _write_documents(
        self,
        collection: str,
        documents: list[Any],
        *,
        upsert: bool,
    ) -> list[str]:
        """Write documents to collection."""
        table = self._qualified_table(collection)

        statement = f"""
            INSERT INTO {table} (id, embedding, metadata)
            VALUES ($1, $2::vector, $3::jsonb)
            """
        if upsert:
            statement += """
                ON CONFLICT (id) DO UPDATE SET
                    embedding = EXCLUDED.embedding,
                    metadata = EXCLUDED.metadata,
                    updated_at = NOW()
                """
        else:
            statement += "ON CONFLICT (id) DO NOTHING "
        statement += "RETURNING id"

        inserted: list[str] = []
        async with self._connection() as conn:
            for doc in documents:
                if isinstance(doc, dict):
                    doc_id = doc.get("id") or str(uuid4())
                    vector = doc.get("vector", doc.get("embedding"))
                    metadata = doc.get("metadata", {})
                else:
                    doc_id = doc.id or str(uuid4())
                    vector = doc.vector
                    metadata = doc.metadata
                record = await conn.fetchrow(
                    statement,
                    doc_id,
                    vector,
                    json.dumps(metadata),
                )
                if record and record.get("id"):
                    inserted.append(record["id"])

        return inserted


__all__ = [
    "HNSWConfig",
    "IVFFlatConfig",
    "IndexType",
    "PgvectorAdapter",
    "PgvectorSettings",
]
