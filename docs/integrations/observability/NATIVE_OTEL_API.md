# Native OTel API Reference

Complete API reference for the native OpenTelemetry ingester in `mahavishnu.ingesters.otel_ingester`. It supports DuckDB (via Akosha/Oneiric HotStore) as the default storage backend and PostgreSQL + pgvector for durable storage.

______________________________________________________________________

## Table of Contents

- [Backends](#backends)
- [OtelIngester](#otelingester)
  - [__init__](#init)
  - [initialize](#initialize)
  - [ingest_trace](#ingest_trace)
  - [ingest_batch](#ingest_batch)
  - [search_traces](#search_traces)
  - [get_trace_by_id](#get_trace_by_id)
  - [close](#close)
  - [Context manager](#context-manager)
- [create_otel_ingester](#create_otel_ingester)
- [Trace data format](#trace-data-format)
- [Result shapes](#result-shapes)
- [MCP tool response shapes](#mcp-tool-response-shapes)
- [Error handling](#error-handling)
- [Best practices](#best-practices)
- [Performance considerations](#performance-considerations)

______________________________________________________________________

## Backends

### Storage backends

| Enum | Value | Implementation | Notes |
|------|-------|----------------|-------|
| `StorageType.DUCKDB` | `"duckdb"` (default) | `oneiric.adapters.vector.duckdb_hot_store.DuckdbHotStore` | Local in-memory (`":memory:"`) or file-backed |
| `StorageType.POSTGRESQL` | `"postgresql"` | `oneiric.adapters.vector.pgvector.PgvectorAdapter` | Requires `pgvector_dsn`; collection defaults to `otel_traces` with cosine distance; HNSW (`m=16`, `ef_construction=64`, `ef_search=40`) |

### Embedding backends

| Enum | Value | Behavior |
|------|-------|----------|
| `EmbeddingBackend.AKOSHA` | `"akosha"` (default) | Calls Akosha MCP `akosha_generate_embedding` / `akosha_generate_batch_embeddings` at `akosha_url` (default `http://localhost:8682/mcp`) |
| `EmbeddingBackend.SENTENCE_TRANSFORMERS` | `"sentence_transformers"` | Optional local `SentenceTransformer` model; requires `sentence-transformers` |
| `EmbeddingBackend.TEXT_ONLY` | `"text_only"` | Fallback returning zero vectors; semantic search falls back to text-based matching in the HotStore |

During `initialize()`, if the selected backend raises `ImportError`, the ingester tries the remaining backends in preference order and falls back to `text_only`.

______________________________________________________________________

## OtelIngester

Main class for ingesting and searching OpenTelemetry traces.

### Class Definition

```python
from mahavishnu.ingesters.otel_ingester import OtelIngester
```

Unlike the earlier `mahavishnu.otel` alias, the current module path is `mahavishnu.ingesters.otel_ingester`.

### __init__

Initialize the OTel ingester configuration. Storage and embedding resources are created by `initialize()`.

**Signature:**

```python
def __init__(
    hot_store: HotStore | None = None,
    embedding_model: str = "all-MiniLM-L6-v2",
    cache_size: int = 1000,
    preferred_backend: EmbeddingBackend | str | None = None,
    storage_type: StorageType | str = StorageType.DUCKDB,
    pgvector_dsn: str | None = None,
    pgvector_collection: str = "otel_traces",
    akosha_url: str = "http://localhost:8682/mcp",
    turboquant_bits: int | None = None,
    duckdb_path: str = ":memory:",
    similarity_threshold: float = 0.7,
) -> None
```

**Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `hot_store` | `HotStore \| None` | `None` | Existing DuckDB HotStore instance; creates its own when `None` |
| `embedding_model` | `str` | `"all-MiniLM-L6-v2"` | Model name passed to the embedding backend |
| `cache_size` | `int` | `1000` | Maximum number of embeddings retained in the in-memory cache |
| `preferred_backend` | `EmbeddingBackend \| str \| None` | `None` | Embedding backend; `None` selects Akosha |
| `storage_type` | `StorageType \| str` | `StorageType.DUCKDB` | `"duckdb"` or `"postgresql"` |
| `pgvector_dsn` | `str \| None` | `None` | PostgreSQL DSN, required for `storage_type="postgresql"` |
| `pgvector_collection` | `str` | `"otel_traces"` | Collection/table name for pgvector |
| `akosha_url` | `str` | `"http://localhost:8682/mcp"` | Akosha MCP endpoint for centralized embeddings |
| `turboquant_bits` | `int \| None` | `None` | Enable TurboQuant embedding-cache compression (`3` or `4` bits); `None` disables |
| `duckdb_path` | `str` | `":memory:"` | DuckDB database path; `":memory:"` or a file path |
| `similarity_threshold` | `float` | `0.7` | Stored as the default threshold; `search_traces()` uses its own `threshold` parameter (default `0.7`) |

**Raises:**

- `ValueError`: If `storage_type` is not `"duckdb"` or `"postgresql"`, or `preferred_backend` is not a valid backend value.

**Properties:**

- `backend -> EmbeddingBackend`
- `storage_type -> StorageType`
- `embedding_dimension -> int`

### initialize

Initialize the storage backend, embedding backend, and optional TurboQuant compressor.

**Signature:**

```python
async def initialize() -> None
```

**Behavior:**

- DuckDB: creates `DuckdbHotStore(database_path=duckdb_path)` when no `hot_store` was supplied and initializes it.
- PostgreSQL: requires `pgvector_dsn`; creates Oneiric's registered `PgvectorAdapter` (`oneiric.adapters.vector.pgvector`) with `index_type="hnsw"`, `hnsw_m=16`, `hnsw_ef_construction=64`, `hnsw_ef_search=40`, runs `init()`, and creates the collection (`otel_traces` by default) with cosine distance.
- Loads the embedding model; falls back through available embedding backends if the preferred one is unavailable.
- Initializes `TurboQuantCompressor(dimension=..., bits=...)` when `turboquant_bits` is set. If `turboquant-pro` is not installed, logs a warning and continues uncompressed.

**Raises:**

- `RuntimeError`: Wraps any storage or embedding initialization failure. In particular, missing `pgvector_dsn` with `storage_type="postgresql"` is reported as a `RuntimeError` with the underlying message.

### ingest_trace

Ingest a single trace dictionary.

**Signature:**

```python
async def ingest_trace(trace_data: dict[str, Any]) -> None
```

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `trace_data` | `dict[str, Any]` | Yes | Trace dictionary containing `trace_id` and a non-empty `spans` list |

**Returns:** `None`.

**Raises:**

- `ValidationError`: If `trace_data` has no `trace_id`.
- `RuntimeError`: If the storage backend has not been initialized.

Per-trace backend failures (for example malformed spans or a backend `AttributeError`/`KeyError`/`ImportError`) are logged and swallowed so batch ingestion can continue. A trace with an empty `spans` list is logged and skipped.

### ingest_batch

Ingest multiple trace dictionaries sequentially and collect per-trace errors.

**Signature:**

```python
async def ingest_batch(
    traces: list[dict[str, Any]],
) -> dict[str, Any]
```

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `traces` | `list[dict[str, Any]]` | Yes | List of trace dictionaries in the same format as `ingest_trace()` |

**Returns:**

```python
{
    "success_count": 100,
    "error_count": 0,
    "errors": [],
}
```

`success_count` and `error_count` count calls to `ingest_trace()` that returned normally or raised `ValidationError` / `RuntimeError`, respectively. Error strings are prefixed with the trace ID when available.

### search_traces

Perform semantic search over ingested traces.

**Signature:**

```python
async def search_traces(
    query: str,
    limit: int = 10,
    system_id: str | None = None,
    threshold: float = 0.7,
) -> list[dict[str, Any]]
```

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `query` | `str` | Yes | Natural language search query |
| `limit` | `int` | No | Maximum results to return. Default: `10` |
| `system_id` | `str \| None` | No | Optional service/system filter |
| `threshold` | `float` | No | Minimum similarity score (0.0-1.0). Default: `0.7` |

**Returns:** a list of result dictionaries:

```python
[
    {
        "conversation_id": "abc123",
        "content": "HTTP request /api/users",
        "timestamp": "2025-01-31T14:23:45Z",
        "metadata": {...},
        "similarity": 0.892,
    },
]
```

For PostgreSQL, cosine distance is converted to similarity (`1 - score`), results below `threshold` are dropped, and `system_id` is applied as a metadata filter. For DuckDB, both filters are passed to `HotStore.search_similar()`.

**Raises:**

- `RuntimeError`: If the embedding backend has not been loaded (`initialize()` was not called).
- Backend `AttributeError` / `KeyError` failures are logged and return an empty list.

### get_trace_by_id

Retrieve a stored trace by its trace ID (stored as `conversation_id`).

**Signature:**

```python
async def get_trace_by_id(
    trace_id: str,
) -> dict[str, Any] | None
```

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `trace_id` | `str` | Yes | Trace identifier |

**Returns:**

- DuckDB backend:

```python
{
    "system_id": "claude",
    "conversation_id": "abc123",
    "content": "...",
    "timestamp": "...",
    "metadata": {...},
}
```

- PostgreSQL backend:

```python
{
    "conversation_id": "abc123",
    "content": "...",
    "timestamp": "...",
    "metadata": {...},
}
```

Returns `None` when the trace is not found. Backend failures are logged and return `None`.

**Raises:**

- `RuntimeError`: If the storage backend has not been initialized.

### close

Close the storage backend and clear the in-memory embedding cache.

**Signature:**

```python
async def close() -> None
```

**Returns:** `None`. Cleanup failures are logged and suppressed.

### Context manager

`OtelIngester` implements `__aenter__` (calls `initialize()` and returns `self`) and `__aexit__` (calls `close()`):

```python
async with OtelIngester(duckdb_path=":memory:") as ingester:
    await ingester.ingest_trace(trace_data)
    results = await ingester.search_traces("authentication error")
```

______________________________________________________________________

## create_otel_ingester

Factory that resolves layered storage configuration, constructs an `OtelIngester`, and calls `initialize()`.

**Signature:**

```python
async def create_otel_ingester(
    hot_store_path: str = ":memory:",
    embedding_model: str = "all-MiniLM-L6-v2",
    cache_size: int = 1000,
    preferred_backend: EmbeddingBackend | str | None = None,
    storage_type: StorageType | str | None = None,
    pgvector_dsn: str | None = None,
    pgvector_collection: str = "otel_traces",
    akosha_url: str = "http://localhost:8682/mcp",
    turboquant_bits: int | None = None,
) -> OtelIngester
```

**Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `hot_store_path` | `str` | `":memory:"` | DuckDB path. `None` resolves to the XDG user data path `mahavishnu/mahavishnu_otel.duckdb`; `~` is expanded |
| `embedding_model` | `str` | `"all-MiniLM-L6-v2"` | Embedding model name |
| `cache_size` | `int` | `1000` | Embedding cache size |
| `preferred_backend` | `EmbeddingBackend \| str \| None` | `None` | Embedding backend; `None` selects Akosha |
| `storage_type` | `StorageType \| str \| None` | `None` | Storage backend; resolved when `None` |
| `pgvector_dsn` | `str \| None` | `None` | PostgreSQL DSN; resolved when `None` |
| `pgvector_collection` | `str` | `"otel_traces"` | pgvector collection/table name |
| `akosha_url` | `str` | `"http://localhost:8682/mcp"` | Akosha MCP endpoint |
| `turboquant_bits` | `int \| None` | `None` | TurboQuant cache compression bits (`3` or `4`), `None` disables |

**Storage resolution order (highest precedence first):**

1. Explicit `storage_type` / `pgvector_dsn` arguments
2. Legacy environment variables `MAHAVISHNU__OTEL_INGESTER__STORAGE__TYPE` and `MAHAVISHNU__OTEL_INGESTER__STORAGE__PG_URL`
3. Settings from `get_settings().otel_ingester.storage_type` / `.pg_url` (loaded from YAML/XDG/settings env vars such as `MAHAVISHNU_OTEL_INGESTER__STORAGE_TYPE`)
4. Default `duckdb`

**Returns:** an initialized `OtelIngester` instance.

**Raises:** `RuntimeError` from `initialize()` on storage or embedding setup failure.

______________________________________________________________________

## Trace data format

`ingest_trace()` and `ingest_batch()` accept dictionaries shaped like this:

```python
{
    "trace_id": "abc123",
    "spans": [
        {
            "name": "HTTP GET /api/users",
            "start_time": "2025-01-31T14:23:45Z",
            "attributes": {
                "service.name": "claude",
                "http.method": "GET",
            },
        }
    ],
}
```

Mapping into the stored record:

| Source | Stored field |
|--------|--------------|
| `trace_id` (required) | `conversation_id` |
| `attributes["service.name"]` from spans | `system_id` |
| Span names concatenated | `content` (embedded) |
| First span's `start_time` | `timestamp` |
| Span attributes | `metadata["attributes"]` (plus `trace_id`, `span_count`; pgvector also stores `system_id`, `content`, `timestamp`) |

MCP tool `mahavishnu_ingest_otel_traces` can also read JSON files: either a list of these trace dictionaries, or an object containing `traces` or `data` lists.

______________________________________________________________________

## Result shapes

### SearchResult

```python
{
    "conversation_id": str,
    "content": str,
    "timestamp": str,
    "metadata": dict[str, Any],
    "similarity": float,  # 0.0 to 1.0
}
```

### TraceRecord

DuckDB:

```python
{
    "system_id": str,
    "conversation_id": str,
    "content": str,
    "timestamp": str,
    "metadata": dict[str, Any],
}
```

PostgreSQL:

```python
{
    "conversation_id": str,
    "content": str,
    "timestamp": str,
    "metadata": dict[str, Any],
}
```

### BatchResult

```python
{
    "success_count": int,
    "error_count": int,
    "errors": list[str],
}
```

______________________________________________________________________

## MCP tool response shapes

### mahavishnu_ingest_otel_traces

```python
{
    "status": "success",  # "success" | "warning" | "error"
    "traces_ingested": int,
    "files_processed": int,
    "errors": list[str],
    "system_id": str,
    "storage_backend": "duckdb_hotstore",  # or "postgresql_pgvector"; "none" on import failure
}
```

On error, adds `"error": str`. `status` is `"warning"` when no traces were ingested and `"error"` for validation/import/unexpected failures.

### mahavishnu_search_otel_traces

Returns `list[SearchResult]` (see above); returns `[]` on import or search errors.

### mahavishnu_get_otel_trace

Returns a `TraceRecord` (above) or `None`.

### mahavishnu_otel_ingester_stats

Returns the configured values plus a storage probe result. `storage_backend` is `duckdb_hotstore` for `storage_type: duckdb` and `postgresql_pgvector` for `storage_type: postgresql`.

DuckDB (probed):

```python
{
    "storage_backend": "duckdb_hotstore",
    "hot_store_path": "/tmp/test.duckdb",
    "embedding_model": "all-MiniLM-L6-v2",
    "cache_size": 1000,
    "similarity_threshold": 0.7,
    "turboquant_bits": 4,
    "turboquant_compression": True,
    "status": "healthy",
    "total_traces": "unknown",
    "traces_by_system": {},
}
```

PostgreSQL (not probed, no HotStore opened):

```python
{
    "storage_backend": "postgresql_pgvector",
    "hot_store_path": None,
    "embedding_model": "all-MiniLM-L6-v2",
    "cache_size": 1000,
    "similarity_threshold": 0.7,
    "turboquant_bits": 4,
    "turboquant_compression": True,
    "status": "not_probed",
    "total_traces": "unknown",
    "traces_by_system": {},
}
```

For DuckDB, `status` becomes `"healthy"` after the HotStore probe succeeds; a probe failure returns `{"storage_backend": "duckdb_hotstore", "status": "error", "error": ...}`. For PostgreSQL, `status` is always `"not_probed"` and `hot_store_path` is `None`. An import failure returns `{"storage_backend": "none", "status": "error", "error": "OtelIngester or HotStore not available"}`.

### query_local_traces

Returns normalized trace records (`outcome`, `duration_ms`, `selector`, `component_name`, `task_class`, `timestamp`), or raw metadata when `dry_run=True` (clamped to 20 rows). Returns `[]` on validation failure, no matches, or a store error.

______________________________________________________________________

## Error handling

| Exception / condition | Cause | Handling |
|-----------------------|-------|----------|
| `ValidationError` | `trace_data` missing `trace_id` | Raised by `ingest_trace()`; counted by `ingest_batch()` |
| `RuntimeError` | Initialization failure, or storage/embedder not initialized | Raised by `initialize()`, `ingest_trace()`, `search_traces()`, `get_trace_by_id()` |
| `ValueError` | Invalid `storage_type` / `preferred_backend` string | Raised by `__init__` |
| `ImportError` | Optional embedding backend unavailable | Falls back during `initialize()` to the next available backend / `text_only` |
| Backend `AttributeError` / `KeyError` / database errors | Malformed data or backend failure | Logged; ingest is per-trace soft-fail, search returns `[]`, `get_trace_by_id()` returns `None` |
| MCP file I/O / JSON errors | Missing file, invalid JSON, bad payload shape | Collected in the `errors` list returned by `mahavishnu_ingest_otel_traces` |

## Best practices

### 1. Resource management

Use `async with` or `try/finally` so `close()` runs:

```python
ingester = OtelIngester()
try:
    await ingester.initialize()
    await ingester.ingest_trace(trace_data)
finally:
    await ingester.close()
```

### 2. Batch ingestion

Use `ingest_batch()` for multiple traces:

```python
result = await ingester.ingest_batch(traces)
if result["error_count"]:
    for error in result["errors"]:
        print(error)
```

### 3. Search tuning

Use `system_id` to narrow the search space, set `threshold` per call, and keep `limit` small:

```python
results = await ingester.search_traces(
    query="database error",
    system_id="claude",
    limit=10,
    threshold=0.8,
)
```

### 4. Memory management

For in-memory development use `duckdb_path=":memory:"`; for production durability use a file path or `storage_type="postgresql"` with `pgvector_dsn`. The embedding cache is bounded by `cache_size`; TurboQuant compression is opt-in with `turboquant_bits`.

## Performance considerations

- Embedding generation is the dominant cost during ingestion. The Akosha backend is the default centralized embedder; sentence-transformers is optional and can be selected with `preferred_backend="sentence_transformers"`.
- Embeddings are cached by content string up to `cache_size` entries (FIFO eviction). `turboquant_bits=4` reduces cache RAM when `turboquant-pro` is installed.
- PostgreSQL queries use the pgvector adapter's HNSW index; DuckDB runs in-process through the HotStore.
- Ingestion is sequential per trace in `ingest_batch()`; the MCP tool processes files one at a time.

______________________________________________________________________

## References

- **Setup Guide:** `docs/integrations/observability/NATIVE_OTEL_SETUP_GUIDE.md`
- **Architecture:** `docs/integrations/observability/NATIVE_OTEL_ARCHITECTURE.md`
- **MCP Tools:** `docs/mcp/MCP_TOOLS_SPECIFICATION.md`
- **DuckDB:** https://duckdb.org/docs/
- **sentence-transformers:** https://www.sbert.net/
