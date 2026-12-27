# Native OTel Architecture (No Docker Required)

## Executive Summary

Mahavishnu's `OtelIngester` (`mahavishnu/ingesters/otel_ingester.py`) stores OpenTelemetry traces with semantic embeddings. It has two storage backends:

- **DuckDB** via Akosha/Oneiric HotStore (`storage_type: duckdb`, the default) — zero-setup local storage, in-memory or file-backed.
- **PostgreSQL + pgvector** (`storage_type: postgresql`) — durable, shared storage with HNSW indexing.

Embeddings come from Akosha's MCP embedding service by default, with optional `sentence-transformers` and a `text_only` zero-vector fallback.

## Architecture

```text
Claude/Qwen session logs or direct trace dictionaries
                         |
                         v
        MCP tool mahavishnu_ingest_otel_traces
                    (or OtelIngester API)
                         |
                         v
             OtelIngester.ingest_trace()
             / ingest_batch()
       - validate trace_id and spans
       - system_id from attributes["service.name"]
       - content from span names
       - embed via Akosha MCP (default) or fallback
       - timestamp from first span
                         |
          +--------------+--------------+
          |                             |
          v                             v
DuckDB HotStore                 PostgreSQL + pgvector
(conversations table)           (collection: otel_traces)
          |                             |
          +--------------+--------------+
                         |
                         v
     search_traces() [semantic search]
     get_trace_by_id() [direct lookup]
                         |
                         v
   MCP tools: mahavishnu_search_otel_traces,
              mahavishnu_get_otel_trace,
              query_local_traces,
              mahavishnu_otel_ingester_stats
```

Mahavishnu does not expose an OTLP HTTP receiver route for trace ingestion: the MCP server exposes `/mcp`, `/health`, `/healthz`, and `/metrics`. Trace ingestion arrives through `mahavishnu_ingest_otel_traces` (log files or trace data) or directly through `OtelIngester`. The repository's `config/otel-collector-config.yaml` is the OTel Collector configuration for the broader observability pipeline.

## Storage Backends

| Config `storage_type` | Reported `storage_backend` | Backend | Notes |
|-----------------------|----------------------------|---------|-------|
| `duckdb` (default) | `duckdb_hotstore` | Oneiric `DuckdbHotStore` | `hot_store_path`: `":memory:"`, explicit file, or `null` for XDG data path |
| `postgresql` | `postgresql_pgvector` | Oneiric `PgvectorAdapter` (`oneiric.adapters.vector.pgvector`) | Requires `pg_url`; collection defaults to `otel_traces`, cosine distance, HNSW (`m=16`, `ef_construction=64`, `ef_search=40`) |

`mahavishnu_otel_ingester_stats` probes only the DuckDB backend:

- DuckDB: opens and closes the configured HotStore; `status` is `"healthy"` after a successful probe (or `"error"` with an `error` field if the probe fails), and `hot_store_path` reports the configured path.
- PostgreSQL: opens nothing; `status` is `"not_probed"`, `hot_store_path` is `None`, and `storage_backend` is `"postgresql_pgvector"`. Configuration is reported, health is not claimed.

## Embedding Backends

`EmbeddingBackend` values:

- `akosha` (default) — calls `akosha_generate_embedding` / `akosha_generate_batch_embeddings` on Akosha's MCP server at `akosha_url` (default `http://localhost:8682/mcp`). Returns a zero vector on request failure.
- `sentence_transformers` — optional local model via `sentence-transformers` (default model `all-MiniLM-L6-v2`).
- `text_only` — always-available fallback returning zero vectors; semantic search falls back to text-based matching in the HotStore.

If the preferred backend fails to import during `initialize()`, `OtelIngester` tries the remaining backends in preference order and falls back to `text_only`.

## Configuration

`OTelIngesterConfig` (`mahavishnu/core/config.py`) is configured under `otel_ingester:` in `settings/mahavishnu.yaml` / `settings/local.yaml` and rejects unknown keys (`extra="forbid"`).

```yaml
otel_ingester:
  enabled: true
  hot_store_path: ":memory:"   # or a file path, or null for XDG default
  storage_type: duckdb         # default; or postgresql
  # pg_url: "postgresql://user:password@host:5432/mahavishnu"
  embedding_model: "all-MiniLM-L6-v2"
  cache_size: 1000             # 100-10000
  similarity_threshold: 0.7    # 0.0-1.0
  turboquant_bits: 4           # 3, 4, or null to disable
```

Settings environment variables use `MAHAVISHNU_` as the prefix and `__` as the section delimiter, for example:

```bash
export MAHAVISHNU_OTEL_INGESTER__STORAGE_TYPE=postgresql
export MAHAVISHNU_OTEL_INGESTER__PG_URL="postgresql://user:password@host:5432/mahavishnu"
```

`create_otel_ingester()` also accepts the legacy `MAHAVISHNU__OTEL_INGESTER__STORAGE__TYPE` and `MAHAVISHNU__OTEL_INGESTER__STORAGE__PG_URL` fallback environment variables.

## Ingestion Flow

`OtelIngester.ingest_trace(trace_data)` expects:

- `trace_id` (required)
- `spans`: non-empty list of span dictionaries with `name`, optional `start_time`, and `attributes`

Each span's `attributes["service.name"]` determines `system_id`; span names form the embedded `content`; the first span's `start_time` becomes the record timestamp; span attributes are stored as metadata. An empty `spans` list is skipped. A missing `trace_id` raises `ValidationError`.

`ingest_batch(traces)` ingests sequentially and returns `{"success_count", "error_count", "errors"}`. Per-trace backend failures are logged and do not abort the batch.

## MCP Tools

The OTel tools registered in `mahavishnu/mcp/tools/otel_tools.py` are:

| Tool | Purpose |
|------|---------|
| `mahavishnu_ingest_otel_traces` | Ingest from JSON log files or direct `trace_data` |
| `mahavishnu_search_otel_traces` | Semantic search by query, optional `system_id`, `limit`, `threshold` |
| `mahavishnu_get_otel_trace` | Retrieve one trace by `trace_id` |
| `query_local_traces` | Query local HotStore traces for a `task_class` and time window |
| `mahavishnu_otel_ingester_stats` | Report configured settings and DuckDB probe status |

Ingestion and search responses derive `storage_backend` from the configured `storage_type`: `duckdb_hotstore` or `postgresql_pgvector` (an ingestion import failure reports `"none"`). Search returns records with `conversation_id`, `content`, `timestamp`, `metadata`, and `similarity`; `get` returns a trace record or `None`.

## Operational Notes

- DuckDB in-memory mode (`hot_store_path: ":memory:"`) is fast for development/tests; use an explicit file path or PostgreSQL for durability.
- PostgreSQL requires the `vector` extension. Oneiric's registered `PgvectorAdapter` (`oneiric.adapters.vector.pgvector`) creates the extension/collection on initialization and uses cosine distance; the default collection is `otel_traces`. Mahavishnu's own fork of that adapter was deleted in the Plan #4 Phase 5.3 promotion.
- The in-memory embedding cache is bounded by `cache_size` and uses FIFO eviction. `turboquant_bits` enables TurboQuant compression when `turboquant-pro` is installed.
- The public Python API is documented in [`NATIVE_OTEL_API.md`](NATIVE_OTEL_API.md); setup steps are in [`NATIVE_OTEL_SETUP_GUIDE.md`](NATIVE_OTEL_SETUP_GUIDE.md).
