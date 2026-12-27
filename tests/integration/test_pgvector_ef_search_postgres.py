"""Real-PostgreSQL integration test for Oneiric's pgvector adapter.

Mahavishnu's own fork of the adapter was deleted in the Plan #4 Phase 5.3
promotion; the OTel ingester now drives Oneiric's registered
``oneiric.adapters.vector.pgvector.PgvectorAdapter``. The unit suite mocks
asyncpg, so it can pin SQL text but cannot prove that
``SELECT set_config('hnsw.ef_search', $1, true)`` and the search query execute
successfully against real PostgreSQL in one transaction, nor that an existing
HNSW index survives ``create_collection()``. This test does both.

Oneiric applies ``hnsw.ef_search`` transaction-locally: both the
settings-level value and the per-query ``ef_search`` override stay on the
query's connection.

Run against a local pgvector container::

    docker run --rm -d --name pgvector-test \
      -e POSTGRES_PASSWORD=postgres -p 5432:5432 pgvector/pgvector:pg16
    MAHAVISHNU_TEST_POSTGRES_DSN=postgresql://postgres:postgres@localhost:5432/postgres \
      .venv/bin/python -m pytest \
      tests/integration/test_pgvector_ef_search_postgres.py -v

Without ``MAHAVISHNU_TEST_POSTGRES_DSN`` the test skips. When the DSN is set
but Postgres is unreachable or pgvector is unavailable, it also skips:
those are environment prerequisites, not code failures. SQL errors inside
the adapter's ``ef_search`` path are not caught here and fail the test.
"""

from __future__ import annotations

from contextlib import suppress
import os
from uuid import uuid4

from oneiric.adapters.vector.pgvector import PgvectorAdapter, PgvectorSettings
from oneiric.adapters.vector.vector_types import VectorDocument
import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("MAHAVISHNU_TEST_POSTGRES_DSN", "").strip(),
        reason=(
            "set MAHAVISHNU_TEST_POSTGRES_DSN to a Postgres/pgvector DSN "
            "to run real-Postgres pgvector tests"
        ),
    ),
]


async def _require_pgvector(dsn: str) -> None:
    """Skip unless the DSN reaches a Postgres with the ``vector`` extension."""
    try:
        import asyncpg
    except ImportError as exc:  # pragma: no cover - env prerequisite
        pytest.skip(f"asyncpg not installed: {exc}")

    try:
        probe = await asyncpg.connect(dsn=dsn, timeout=5)
    except Exception as exc:  # noqa: BLE001 - environment prerequisite
        pytest.skip(f"Postgres not reachable: {exc}")

    try:
        try:
            await probe.execute("CREATE EXTENSION IF NOT EXISTS vector")
        except asyncpg.PostgresError as exc:
            pytest.skip(f"pgvector extension unavailable: {exc}")
    finally:
        await probe.close()


def _settings(dsn: str, *, ef_construction: int) -> PgvectorSettings:
    """Build settings matching how the ingester configures Oneiric's adapter."""
    return PgvectorSettings(
        dsn=dsn,
        db_schema="public",
        collection_prefix=f"pgtest_{uuid4().hex[:8]}_",
        index_type="hnsw",
        hnsw_m=16,
        hnsw_ef_construction=ef_construction,
        hnsw_ef_search=40,
        ensure_extension=True,
        max_connections=2,
    )


async def test_ef_search_path_against_real_postgres() -> None:
    """Exercise the real transaction-local set_config + query path."""
    dsn = os.environ["MAHAVISHNU_TEST_POSTGRES_DSN"].strip()
    await _require_pgvector(dsn)

    collection = f"ef_search_{uuid4().hex[:8]}"
    adapter = PgvectorAdapter(_settings(dsn, ef_construction=32))

    try:
        await adapter.init()
        await adapter.create_collection(
            collection, dimension=3, distance_metric="cosine"
        )

        ids = await adapter.upsert(
            collection,
            [
                VectorDocument(
                    id="near", vector=[1.0, 0.0, 0.0], metadata={"tenant": "a"}
                ),
                VectorDocument(
                    id="mid", vector=[0.7, 0.7, 0.0], metadata={"tenant": "a"}
                ),
                VectorDocument(
                    id="far", vector=[0.0, 1.0, 0.0], metadata={"tenant": "b"}
                ),
            ],
        )
        assert sorted(ids) == ["far", "mid", "near"]

        async with adapter._connection() as conn:
            baseline_ef_search = int(await conn.fetchval("SHOW hnsw.ef_search"))

        results = await adapter.search(
            collection, [1.0, 0.0, 0.0], limit=2, ef_search=80
        )
        assert [result.id for result in results] == ["near", "mid"]
        assert isinstance(results[0].metadata, dict)
        assert results[0].metadata["tenant"] == "a"
        assert results[0].score == pytest.approx(0.0, abs=1e-5)
        # include_vectors=False leaves the vector off the result
        assert results[0].vector is None

        # filter_expr + a per-query ef_search together exercise
        # $1/$2/$3 parameter numbering inside the same transaction.
        filtered = await adapter.search(
            collection,
            [1.0, 0.0, 0.0],
            limit=5,
            filter_expr={"tenant": "b"},
            ef_search=40,
            include_vectors=True,
        )
        assert [result.id for result in filtered] == ["far"]
        returned_vector = filtered[0].vector
        assert returned_vector is not None
        # Oneiric normalizes the pgvector codec value to a list of floats.
        assert len(returned_vector) == 3
        assert returned_vector[1] == pytest.approx(1.0, abs=1e-5)

        documents = await adapter.get(collection, ["near"], include_vectors=False)
        assert [document.id for document in documents] == ["near"]
        assert documents[0].metadata["tenant"] == "a"
        assert documents[0].vector == []

        table_name = adapter._normalize_collection_name(collection)
        async with adapter._connection() as conn:
            index_rows = await conn.fetch(
                "SELECT indexname FROM pg_indexes "
                "WHERE schemaname = $1 AND tablename = $2",
                "public",
                table_name,
            )
            column_rows = await conn.fetch(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = $1 AND table_name = $2",
                "public",
                table_name,
            )
            ef_after_search = int(await conn.fetchval("SHOW hnsw.ef_search"))

        index_names = {row["indexname"] for row in index_rows}
        assert any("hnsw" in name for name in index_names)
        assert any("metadata" in name for name in index_names)
        column_names = {row["column_name"] for row in column_rows}
        assert {"created_at", "updated_at"} <= column_names

        # set_config(..., true) is transaction-local: the ef_search override
        # must not leak out of the search transaction on a pooled connection.
        assert ef_after_search == baseline_ef_search
    finally:
        with suppress(Exception):
            await adapter.delete_collection(collection)
        await adapter.cleanup()


async def test_existing_matching_hnsw_index_is_preserved() -> None:
    """A fork-created HNSW index survives ``create_collection()``.

    Oneiric drops every ANN index whose method, operator class or build
    parameters differ from its settings. The ingester pins the live shape
    (m=16, ef_construction=64) precisely so a collection created by the
    deleted fork keeps its index instead of being rebuilt.
    """
    dsn = os.environ["MAHAVISHNU_TEST_POSTGRES_DSN"].strip()
    await _require_pgvector(dsn)

    collection = f"preserve_{uuid4().hex[:8]}"
    adapter = PgvectorAdapter(_settings(dsn, ef_construction=64))

    try:
        await adapter.init()
        await adapter.create_collection(
            collection, dimension=3, distance_metric="cosine"
        )
        table_name = adapter._normalize_collection_name(collection)
        fork_index = f"{table_name}_embedding_hnsw_idx"

        # Stand in for the index the deleted fork created: same method,
        # operator class and build parameters, different name. Drop the
        # hashed index Oneiric just built so the fork-shaped one is sole ANN.
        async with adapter._connection() as conn:
            index_rows = await conn.fetch(
                "SELECT indexname FROM pg_indexes "
                "WHERE schemaname = $1 AND tablename = $2",
                "public",
                table_name,
            )
            for row in index_rows:
                index_name = row["indexname"]
                if index_name != f"{table_name}_pkey":
                    await conn.execute(f'DROP INDEX IF EXISTS "public"."{index_name}"')
            await conn.execute(
                f'CREATE INDEX "{fork_index}" ON "public"."{table_name}" '
                "USING hnsw (embedding vector_cosine_ops) "
                "WITH (m = 16, ef_construction = 64)"
            )

        await adapter.create_collection(
            collection, dimension=3, distance_metric="cosine"
        )

        async with adapter._connection() as conn:
            index_rows = await conn.fetch(
                "SELECT indexname FROM pg_indexes "
                "WHERE schemaname = $1 AND tablename = $2",
                "public",
                table_name,
            )
        index_names = {row["indexname"] for row in index_rows}
        assert fork_index in index_names
        # Kept, not replaced: exactly one ANN index on the table.
        assert len([name for name in index_names if "hnsw" in name]) == 1
    finally:
        with suppress(Exception):
            await adapter.delete_collection(collection)
        await adapter.cleanup()
