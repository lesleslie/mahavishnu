"""Real-PostgreSQL integration test for the pgvector adapter's ef_search path.

The unit suite mocks asyncpg, so it can pin SQL text but cannot prove that
``SELECT set_config('hnsw.ef_search', $1, true)`` and the search query execute
successfully against real PostgreSQL in one transaction. This test does.

Run against a local pgvector container::

    docker run --rm -d --name pgvector-test \\
      -e POSTGRES_PASSWORD=postgres -p 5432:5432 pgvector/pgvector:pg16
    MAHAVISHNU_TEST_POSTGRES_DSN=postgresql://postgres:postgres@localhost:5432/postgres \\
      .venv/bin/python -m pytest \\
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

import pytest

from mahavishnu.adapters.pgvector_adapter import (
    HNSWConfig,
    IndexType,
    PgvectorAdapter,
    PgvectorSettings,
)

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


async def test_ef_search_path_against_real_postgres() -> None:
    """Exercise the real transaction-local set_config + query path."""
    dsn = os.environ["MAHAVISHNU_TEST_POSTGRES_DSN"].strip()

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

    collection = f"ef_search_{uuid4().hex[:8]}"
    settings = PgvectorSettings(
        dsn=dsn,
        db_schema="public",
        collection_prefix=f"pgtest_{uuid4().hex[:8]}_",
        index_type=IndexType.HNSW,
        hnsw_config=HNSWConfig(m=16, ef_construction=32, ef_search=40),
        ensure_extension=True,
        min_connections=1,
        max_connections=2,
    )
    adapter = PgvectorAdapter(settings)

    try:
        await adapter.init()
        await adapter.create_collection(
            collection, dimension=3, distance_metric="cosine"
        )

        ids = await adapter.upsert(
            collection,
            [
                {
                    "id": "near",
                    "vector": [1.0, 0.0, 0.0],
                    "metadata": {"tenant": "a"},
                },
                {
                    "id": "mid",
                    "vector": [0.7, 0.7, 0.0],
                    "metadata": {"tenant": "a"},
                },
                {
                    "id": "far",
                    "vector": [0.0, 1.0, 0.0],
                    "metadata": {"tenant": "b"},
                },
            ],
        )
        assert sorted(ids) == ["far", "mid", "near"]

        async with adapter._connection() as conn:
            baseline_ef_search = int(await conn.fetchval("SHOW hnsw.ef_search"))

        results = await adapter.search(
            collection,
            [1.0, 0.0, 0.0],
            limit=2,
            ef_search=80,
        )
        assert [r["id"] for r in results] == ["near", "mid"]
        assert isinstance(results[0]["metadata"], dict)
        assert results[0]["metadata"]["tenant"] == "a"
        assert results[0]["score"] == pytest.approx(0.0, abs=1e-5)

        # filter_expr + ef_search together exercise $1/$2/$3 parameter
        # numbering inside the same transaction-local set_config path.
        filtered = await adapter.search(
            collection,
            [1.0, 0.0, 0.0],
            limit=5,
            filter_expr={"tenant": "b"},
            ef_search=40,
            include_vectors=True,
        )
        assert [r["id"] for r in filtered] == ["far"]
        returned_vector = filtered[0]["vector"]
        assert returned_vector is not None
        # pgvector's asyncpg codec returns a ``Vector`` wrapper, not a list.
        values = (
            returned_vector.to_list()
            if hasattr(returned_vector, "to_list")
            else list(returned_vector)
        )
        assert len(values) == 3
        assert values[1] == pytest.approx(1.0, abs=1e-5)

        table_name = adapter._normalize_name(collection)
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

        # set_config(..., true) is transaction-local: the override must not
        # leak out of the search transaction on a pooled connection.
        assert ef_after_search == baseline_ef_search
    finally:
        with suppress(Exception):
            await adapter.delete_collection(collection)
        await adapter.cleanup()
