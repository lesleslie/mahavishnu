# Native OTel Setup Guide

## Quick Start

Get OpenTelemetry trace ingestion and semantic search running without Docker. The default backend is DuckDB (via Akosha's HotStore); PostgreSQL + pgvector is available for durable, shared storage.

### Prerequisites

- Python 3.14+
- Mahavishnu installed
- Optional: Claude or Qwen session log files for testing
- Optional: PostgreSQL with the pgvector extension for durable/shared storage

### Step 1: Install Dependencies

```bash
cd ~/Projects/mahavishnu

# Runtime dependencies are managed by the project.
uv sync --group dev

# Optional: sentence-transformers for local embeddings when Akosha is unavailable.
# The default embedding backend is Akosha's MCP embedding service.
pip install duckdb sentence-transformers
```

### Step 2: Configure Mahavishnu

Add to `settings/mahavishnu.yaml` (or `settings/local.yaml`):

```yaml
otel_ingester:
  enabled: true
  hot_store_path: ":memory:"  # In-memory for speed; omit or use a file path for persistence
  storage_type: duckdb        # Default: duckdb. Use postgresql for pgvector
  embedding_model: "all-MiniLM-L6-v2"
  cache_size: 1000            # 100-10000 embeddings cached in memory
  similarity_threshold: 0.7   # Minimum similarity score for search (0.0-1.0)
  turboquant_bits: 4          # 3, 4, or null to disable TurboQuant cache compression
```

`OTelIngesterConfig` uses `extra="forbid"`, so keys not declared by the model are rejected. This page covers `otel_ingester`; `otel_storage` is a separate Oneiric PostgreSQL trace-store configuration.

### Step 3: Start the Mahavishnu MCP Server

```bash
mahavishnu mcp start

# Server listens on http://localhost:8680
# MCP endpoint: http://localhost:8680/mcp
# Health:      http://localhost:8680/health
```

The DuckDB HotStore initializes on first use (or the configured pgvector collection for `storage_type: postgresql`).

### Step 4: Ingest Session Logs

```python
# Via an MCP client: pass log file paths or a list of trace dictionaries.
result = await mcp.call_tool(
    "mahavishnu_ingest_otel_traces",
    {
        "log_files": [
            "/path/to/claude/session_1.json",
            "/path/to/qwen/session_1.json",
        ],
        "system_id": "unknown",
    },
)

# Response (success):
# {
#     "status": "success",
#     "traces_ingested": 127,
#     "files_processed": 2,
#     "errors": [],
#     "system_id": "unknown",
#     "storage_backend": "duckdb_hotstore",
# }
```

The response reports `status: "success"` when at least one trace was ingested, `"warning"` when none were ingested, and `"error"` for invalid input or a fatal failure. The `storage_backend` label is derived from `otel_ingester.storage_type`: `duckdb` reports `duckdb_hotstore`, and `postgresql` reports `postgresql_pgvector`.

### Step 5: Search Traces

```python
results = await mcp.call_tool(
    "mahavishnu_search_otel_traces",
    {
        "query": "Claude refused to answer about security",
        "limit": 5,
        "threshold": 0.75,
    },
)
# Each result contains:
# {
#     "conversation_id": "abc123",
#     "content": "...",
#     "timestamp": "...",
#     "metadata": {...},
#     "similarity": 0.892,
# }
```

## Architecture Overview

Mahavishnu's `OtelIngester` converts trace dictionaries into Akosha `HotRecord` objects and stores them with semantic embeddings.

```text
Log files / MCP trace_data
            |
            v
mahavishnu_ingest_otel_traces (MCP tool) or OtelIngester API
            |
            v
OtelIngester.ingest_trace() / ingest_batch()
  - extract system_id from span attributes (service.name)
  - build content from span names
  - embed content (Akosha MCP by default; sentence-transformers or text-only fallback)
  - extract timestamp from first span
            |
            v
Storage backend
  - DuckDB HotStore (default): conversations table
  - PostgreSQL + pgvector: otel_traces collection (default)
            |
            v
mahavishnu_search_otel_traces / search_traces()
```

### Storage Backends

| Backend | `storage_type` | Reported `storage_backend` | Persistence | Notes |
|---------|----------------|----------------------------|-------------|-------|
| DuckDB (Akosha/Oneiric HotStore) | `duckdb` (default) | `duckdb_hotstore` | `:memory:` or file path | Local, zero-setup default |
| PostgreSQL + pgvector | `postgresql` | `postgresql_pgvector` | PostgreSQL database | Requires `pg_url`; collection defaults to `otel_traces` |

### Embedding Backends

`OtelIngester` selects an embedding backend in this order:

1. `preferred_backend` argument, when supplied (`akosha`, `sentence_transformers`, or `text_only`)
2. `akosha` by default

If the selected backend cannot load during `initialize()`, the ingester tries `sentence_transformers` (when installed) and then `text_only`. The Akosha backend calls `akosha_generate_embedding` / `akosha_generate_batch_embeddings` over MCP at `akosha_url` (default `http://localhost:8682/mcp`). `text_only` returns zero vectors and lets the HotStore fall back to text-based matching.

## Configuration Reference

All fields live under `otel_ingester` in `settings/mahavishnu.yaml` or `settings/local.yaml`:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `enabled` | `bool` | `false` | Enable the OTel ingester configuration |
| `hot_store_path` | `str \| null` | `null` | DuckDB path. `null` uses the XDG data directory; `":memory:"` is in-memory; otherwise an explicit file path |
| `storage_type` | `str` | `duckdb` | `duckdb` or `postgresql` |
| `pg_url` | `str \| null` | `null` | PostgreSQL DSN, required when `storage_type` is `postgresql` |
| `embedding_model` | `str` | `all-MiniLM-L6-v2` | Model name passed to the embedding backend |
| `cache_size` | `int` | `1000` | Maximum embeddings cached in memory (100-10000) |
| `similarity_threshold` | `float` | `0.7` | Minimum similarity score for search (0.0-1.0) |
| `turboquant_bits` | `int \| null` | `4` | TurboQuant cache compression (`3` or `4`); `null` disables it. Requires `turboquant-pro` |

### Environment Variables

Mahavishnu settings use the `MAHAVISHNU_` prefix and `__` between the section and field:

```bash
export MAHAVISHNU_OTEL_INGESTER__ENABLED=true
export MAHAVISHNU_OTEL_INGESTER__HOT_STORE_PATH="/var/lib/mahavishnu/otel.duckdb"
export MAHAVISHNU_OTEL_INGESTER__STORAGE_TYPE=postgresql
export MAHAVISHNU_OTEL_INGESTER__PG_URL="postgresql://user:password@localhost:5432/mahavishnu"
export MAHAVISHNU_OTEL_INGESTER__EMBEDDING_MODEL="all-MiniLM-L6-v2"
export MAHAVISHNU_OTEL_INGESTER__CACHE_SIZE=1000
export MAHAVISHNU_OTEL_INGESTER__SIMILARITY_THRESHOLD=0.7
```

`create_otel_ingester()` also reads the legacy direct-call env vars `MAHAVISHNU__OTEL_INGESTER__STORAGE__TYPE` and `MAHAVISHNU__OTEL_INGESTER__STORAGE__PG_URL` as a fallback when no explicit argument or settings value is available. Through the settings loader (which the MCP tools use), use the `MAHAVISHNU_OTEL_INGESTER__*` names above.

## Usage Examples

### Example 1: Ingest a Trace Log File

```python
import asyncio
import json
from pathlib import Path

from mahavishnu.ingesters.otel_ingester import OtelIngester


async def ingest_trace_file(file_path: str) -> None:
    payload = json.loads(Path(file_path).read_text())
    if isinstance(payload, dict):
        traces = payload.get("traces", payload.get("data", []))
    else:
        traces = payload

    ingester = OtelIngester(duckdb_path=":memory:")
    await ingester.initialize()
    try:
        result = await ingester.ingest_batch(traces)
        print(
            f"Ingested {result['success_count']} traces "
            f"({result['error_count']} errors)"
        )
    finally:
        await ingester.close()


asyncio.run(ingest_trace_file("/path/to/session.json"))
```

A trace dictionary has a `trace_id` and a non-empty `spans` list:

```python
trace = {
    "trace_id": "abc123",
    "spans": [
        {
            "name": "http.request",
            "start_time": "2025-01-31T14:23:45Z",
            "attributes": {"service.name": "claude", "http.method": "GET"},
        }
    ],
}
```

`ingest_trace(trace)` accepts a single trace; `ingest_batch(traces)` returns `{"success_count": int, "error_count": int, "errors": list[str]}`.

### Example 2: Semantic Search

```python
from mahavishnu.ingesters.otel_ingester import OtelIngester


async def search_traces(query: str):
    ingester = OtelIngester(duckdb_path=":memory:")
    await ingester.initialize()
    try:
        results = await ingester.search_traces(
            query=query,
            limit=3,
            system_id="claude",
            threshold=0.75,
        )
        for result in results:
            print(result["conversation_id"], result["similarity"])
            print(result["content"][:100])
    finally:
        await ingester.close()
```

### Example 3: Retrieve a Trace by ID

```python
trace = await ingester.get_trace_by_id("abc123")
if trace is None:
    print("Trace not found")
else:
    # DuckDB records include system_id; both backends include these keys:
    print(trace["conversation_id"])
    print(trace["content"])
    print(trace["timestamp"])
    print(trace["metadata"])
```

### Example 4: Context Manager

```python
from mahavishnu.ingesters.otel_ingester import OtelIngester

async with OtelIngester(duckdb_path=":memory:") as ingester:
    await ingester.ingest_trace(trace)
    results = await ingester.search_traces("authentication error")
```

### Example 5: Factory Function

```python
from mahavishnu.ingesters.otel_ingester import create_otel_ingester

ingester = await create_otel_ingester(
    hot_store_path="/path/to/mahavishnu_otel.duckdb",
    embedding_model="all-MiniLM-L6-v2",
    cache_size=2000,
)
try:
    await ingester.ingest_trace(trace)
finally:
    await ingester.close()
```

### Example 6: MCP Tool Usage

```python
# Ingest direct trace dictionaries instead of file paths.
await mcp.call_tool(
    "mahavishnu_ingest_otel_traces",
    {"trace_data": [trace], "system_id": "claude"},
)

# Search and then retrieve one trace.
results = await mcp.call_tool(
    "mahavishnu_search_otel_traces",
    {"query": "authentication error", "limit": 5, "threshold": 0.7},
)
trace = await mcp.call_tool(
    "mahavishnu_get_otel_trace",
    {"trace_id": "abc123"},
)

# Inspect ingester configuration and probe status.
stats = await mcp.call_tool("mahavishnu_otel_ingester_stats", {})
```

## MCP Tool Reference

### `mahavishnu_ingest_otel_traces`

Ingest OTel traces from log files or direct trace dictionaries.

**Parameters:**

- `log_files` (`list[str] | None`): JSON files containing a list of traces, or an object with `traces` or `data` lists.
- `trace_data` (`list[dict] | None`): Trace dictionaries supplied directly.
- `system_id` (`str`, default `"unknown"`): Stamped onto each trace that does not already have one.

At least one of `log_files` or `trace_data` is required.

**Returns:**

```python
{
    "status": "success",  # "success" | "warning" | "error"
    "traces_ingested": 127,
    "files_processed": 2,
    "errors": [],
    "system_id": "unknown",
    "storage_backend": "duckdb_hotstore",
}
```

Error envelopes include `error` and report `storage_backend` from the configured `storage_type` (or `"none"` when the ingester import fails).

### `mahavishnu_search_otel_traces`

Semantic search over ingested traces.

**Parameters:**

- `query` (`str`, required): Natural language search query.
- `system_id` (`str | None`): Optional service/system filter.
- `limit` (`int`, default `10`): Maximum results.
- `threshold` (`float | None`): Minimum similarity score. When omitted, uses `otel_ingester.similarity_threshold` (default `0.7`).

**Returns:** a list of result dictionaries with `conversation_id`, `content`, `timestamp`, `metadata`, and `similarity`. Returns an empty list when the ingester import fails or the search errors.

### `mahavishnu_get_otel_trace`

Retrieve a specific trace by ID.

**Parameters:**

- `trace_id` (`str`, required): Trace identifier (stored as `conversation_id`).

**Returns:** a trace record or `None` if not found. Records contain `conversation_id`, `content`, `timestamp`, and `metadata`; DuckDB records also include `system_id`.

### `query_local_traces`

Query stored traces for a task class using the local DuckDB HotStore.

**Parameters:**

- `task_class` (`str`, required): Task classification tag, e.g. `"code_generation"`.
- `system_id` (`str | None`): Optional source system filter; omit, `""`, or `"*"` for all systems.
- `start_time` / `end_time` (`str | None`): Optional ISO8601 window bounds.
- `limit` (`int`, default `100`): Maximum records (1-1000).
- `dry_run` (`bool`, default `false`): Return raw stored metadata instead of the normalized projection, clamped to 20 records while keeping filters in force.

**Returns:** normalized records containing `outcome`, `duration_ms`, `selector`, `component_name`, `task_class`, and `timestamp`. Returns an empty list when nothing matches, the store is unreachable, or validation fails.

### `mahavishnu_otel_ingester_stats`

Return the configured ingester settings and, for DuckDB only, probe status.

**Parameters:** none.

**Returns (DuckDB):**

```python
{
    "storage_backend": "duckdb_hotstore",
    "hot_store_path": "/tmp/test.duckdb",
    "embedding_model": "all-MiniLM-L6-v2",
    "cache_size": 1000,
    "similarity_threshold": 0.7,
    "turboquant_bits": 4,
    "turboquant_compression": True,
    "status": "healthy",  # "error" if the HotStore probe fails
    "total_traces": "unknown",
    "traces_by_system": {},
}
```

**Returns (PostgreSQL):**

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

Only the DuckDB backend is probed. For `storage_type: postgresql`, no store is opened and `status` stays `"not_probed"`: the configuration is reported, health is not claimed. Probe or import failures return `{"status": "error", "storage_backend": ..., "error": ...}` (with `storage_backend: "none"` when the import fails).

## PostgreSQL + pgvector Setup

For serverless deployments or production environments that need trace data to survive cold starts, use PostgreSQL with the pgvector extension.

### Prerequisites

```sql
CREATE EXTENSION vector;
```

The pgvector adapter initializes the extension and creates the collection/table on first use. The default collection name is `otel_traces`, using cosine distance.

### PostgreSQL Setup

```bash
psql -U postgres -h localhost -d mahavishnu -c "CREATE EXTENSION vector;"

# Or via Docker
docker run -d -p 5432:5432 -e POSTGRES_DB=mahavishnu \
  -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=<password> \
  pgvector/pgvector:pg16
docker exec -it <container_id> psql -U postgres -d mahavishnu \
  -c "CREATE EXTENSION vector;"
```

### Configuration

In `settings/local.yaml` (or `settings/mahavishnu.yaml`):

```yaml
otel_ingester:
  enabled: true
  storage_type: postgresql
  pg_url: "postgresql://user:password@localhost:5432/mahavishnu"
  embedding_model: "all-MiniLM-L6-v2"
  cache_size: 1000
  similarity_threshold: 0.7
```

Or with environment variables:

```bash
export MAHAVISHNU_OTEL_INGESTER__STORAGE_TYPE=postgresql
export MAHAVISHNU_OTEL_INGESTER__PG_URL="postgresql://user:password@localhost:5432/mahavishnu"
```

`pg_url` is required when `storage_type` is `postgresql`; initialization fails without it.

### Switching Backends

| Scenario | `storage_type` | Required configuration |
|----------|----------------|------------------------|
| Local dev, in-memory | `duckdb` | `hot_store_path: ":memory:"` |
| Local dev, persistent file | `duckdb` | Explicit `hot_store_path` or `null` for XDG data path |
| Production / serverless | `postgresql` | `pg_url` |

### Verifying pgvector Installation

```bash
psql -U postgres -h localhost -d mahavishnu -c "SELECT * FROM pg_extension WHERE extname = 'vector';"
```

### Troubleshooting

**Issue: "extension 'vector' does not exist"**

```bash
psql -U postgres -h localhost -d mahavishnu -c "CREATE EXTENSION vector;"
```

**Issue: "connection refused"**

Check that PostgreSQL is running and the port is correct:

```bash
psql -U postgres -h localhost -p 5432 -c "SELECT 1;"
```

**Issue: "password authentication failed"**

Update `pg_url` or the `MAHAVISHNU_OTEL_INGESTER__PG_URL` environment variable with valid credentials.

## Troubleshooting

### Issue: "Module 'duckdb' not found"

Install DuckDB (or ensure the project's dependency group providing it is synced):

```bash
pip install duckdb
```

### Issue: "Module 'sentence_transformers' not found"

Install `sentence-transformers`, or rely on the default Akosha embedding backend (or the text-only fallback):

```bash
pip install sentence-transformers
```

### Issue: "Database file not found" or path errors

Use in-memory mode for testing, or point `hot_store_path` at a writable file:

```yaml
otel_ingester:
  hot_store_path: ":memory:"
  # Or:
  # hot_store_path: "/var/lib/mahavishnu/otel.duckdb"
```

### Issue: "Out of memory during ingestion"

Lower `cache_size` (minimum `100`), ingest smaller batches via `trace_data` / `ingest_batch`, or enable TurboQuant cache compression:

```yaml
otel_ingester:
  cache_size: 500
  turboquant_bits: 4
```

### Issue: "No search results"

Lower the search threshold (per call or via `otel_ingester.similarity_threshold`) or confirm embeddings are being generated by the configured backend. For direct API calls, pass `threshold` to `search_traces()`.

```python
results = await ingester.search_traces(
    query="your query",
    threshold=0.6,
)
```

### Issue: "Embedding generation is slow"

Use the default centralized Akosha embedding service, choose a faster sentence-transformers model, and tune `cache_size` / `turboquant_bits`:

```yaml
otel_ingester:
  embedding_model: "all-MiniLM-L6-v2"
  cache_size: 1000
  turboquant_bits: 4
```

### Issue: "DuckDB file locked"

Use in-memory mode, or give each process its own file:

```yaml
otel_ingester:
  hot_store_path: ":memory:"
  # Or:
  # hot_store_path: "/tmp/otel_${PROCESS_ID}.duckdb"
```

## Next Steps

1. **Read the API Reference:** `docs/integrations/observability/NATIVE_OTEL_API.md`
2. **Architecture Deep Dive:** `docs/integrations/observability/NATIVE_OTEL_ARCHITECTURE.md`
3. **Configure the OTel Collector (for collector-side telemetry):** `config/otel-collector-config.yaml`
4. **MCP Tools Spec:** `docs/mcp/MCP_TOOLS_SPECIFICATION.md`

## Additional Resources

- **DuckDB Documentation:** https://duckdb.org/docs/
- **sentence-transformers:** https://www.sbert.net/
