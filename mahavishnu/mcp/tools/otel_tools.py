"""MCP tools for OpenTelemetry trace ingestion and search using Akosha HotStore."""

from __future__ import annotations

import asyncio
import json
from logging import getLogger
from pathlib import Path
from typing import Any

import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.exceptions import MCPServerError


def _read_json_file(path: Path) -> Any:
    """Read and JSON-parse a file synchronously; for ``asyncio.to_thread`` use only.

    Helper for ASYNC230 remediation: file I/O inside an async path
    must be offloaded to a worker thread.
    """
    with path.open("r") as f:
        return json.load(f)


logger = getLogger(__name__)

# Sentinel returned by :func:`_extract_traces_from_file` when a log-file
# payload is neither a list nor a dict. A dedicated object (rather than
# ``None``) keeps the "invalid format" path distinguishable from a
# payload whose ``traces`` key legitimately holds ``None`` — the latter
# is a per-file failure, not a format error.
_INVALID_TRACES = object()


# Envelope labels for the backends ``otel_ingester.storage_type`` can select.
_STORAGE_BACKEND_LABELS = {
    "duckdb": "duckdb_hotstore",
    "postgresql": "postgresql_pgvector",
}

#: Failures processing one ingestion input: filesystem I/O (``OSError``),
#: malformed JSON or decoding (``ValueError``), a payload shape the trace
#: walker cannot iterate (``TypeError``/``AttributeError``), ingester or
#: backend setup (``RuntimeError``/``ImportError``), and the MCP/HTTP
#: transport errors the Akosha embedder's client can surface
#: (``MCPServerError``/``MCPError``/``httpx.HTTPError``/``ExceptionGroup``).
_INGEST_ERRORS: tuple[type[Exception], ...] = (
    MCPServerError,
    MCPError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    AttributeError,
    ImportError,
    ExceptionGroup,
)


def _configured_storage_type(app: Any) -> str:
    """Return the app config's ``otel_ingester.storage_type`` as a plain string."""
    return str(app.config.otel_ingester.storage_type)


def _storage_backend_label(app: Any) -> str:
    """Name the storage backend the configured ``storage_type`` selects."""
    storage_type = _configured_storage_type(app)
    return _STORAGE_BACKEND_LABELS.get(storage_type, storage_type)


def _storage_kwargs(app: Any) -> dict[str, Any]:
    """OtelIngester kwargs that select the configured storage backend."""
    return {
        "storage_type": _configured_storage_type(app),
        "pgvector_dsn": app.config.otel_ingester.pg_url,
    }


def _ingest_error_result(
    system_id: str,
    error: str,
    errors: list[str],
    storage_backend: str,
) -> dict[str, Any]:
    """Build the error envelope the ingestion tool returns on failure."""
    return {
        "status": "error",
        "error": error,
        "traces_ingested": 0,
        "files_processed": 0,
        "errors": errors,
        "system_id": system_id,
        "storage_backend": storage_backend,
    }


def _extract_traces_from_file(
    file_data: Any,
    log_file: str,
    errors: list[str],
) -> Any:
    """Pull the trace list out of a parsed log-file payload.

    Returns :data:`_INVALID_TRACES` when the payload is neither a list
    nor a dict; the caller skips the file in that case.
    """
    if isinstance(file_data, list):
        return file_data
    if isinstance(file_data, dict):
        # Extract traces from dict format
        return file_data.get("traces", file_data.get("data", []))
    errors.append(f"Invalid format in {log_file}")
    return _INVALID_TRACES


def _stamp_system_id(traces: Any, system_id: str) -> None:
    """Add ``system_id`` to every trace that does not already carry one."""
    for trace in traces:
        if isinstance(trace, dict):
            trace.setdefault("system_id", system_id)


async def _ingest_log_files(
    ingester: Any,
    log_files: list[str],
    system_id: str,
) -> tuple[int, int, list[str]]:
    """Ingest traces from the given log files.

    Returns ``(traces_ingested, files_processed, errors)``.
    """
    traces_ingested = 0
    files_processed = 0
    errors: list[str] = []

    for log_file in log_files:
        try:
            file_path = Path(log_file)
            if not file_path.exists():
                errors.append(f"File not found: {log_file}")
                continue

            # Read and parse JSON log file
            file_data = await asyncio.to_thread(_read_json_file, file_path)

            # Handle different file formats
            traces = _extract_traces_from_file(file_data, log_file, errors)
            if traces is _INVALID_TRACES:
                continue

            # Add system_id to each trace if not present
            _stamp_system_id(traces, system_id)

            # Batch ingest traces from file
            await ingester.ingest_batch(traces)
            traces_ingested += len(traces)
            files_processed += 1
            logger.info(f"Ingested {len(traces)} traces from {log_file}")

        except _INGEST_ERRORS as e:  # per-file failure collected, not raised
            error_msg = f"Failed to process {log_file}: {e!s}"
            logger.error(error_msg)
            errors.append(error_msg)

    return traces_ingested, files_processed, errors


async def _ingest_direct_traces(
    ingester: Any,
    trace_data: list[dict],
    system_id: str,
) -> tuple[int, list[str]]:
    """Ingest directly supplied trace records.

    Returns ``(traces_ingested, errors)``.
    """
    errors: list[str] = []
    try:
        # Add system_id to each trace if not present
        _stamp_system_id(trace_data, system_id)

        await ingester.ingest_batch(trace_data)
        logger.info(f"Ingested {len(trace_data)} direct traces")
        return len(trace_data), errors
    except _INGEST_ERRORS as e:  # direct-trace failure collected, not raised
        error_msg = f"Failed to process direct traces: {e!s}"
        logger.error(error_msg)
        errors.append(error_msg)
        return 0, errors


async def _ingest_otel_traces(
    app: Any,
    log_files: list[str] | None,
    trace_data: list[dict] | None,
    system_id: str,
) -> dict[str, Any]:
    """Ingest OpenTelemetry traces from log files or direct trace data."""
    try:
        # Import native OTel ingester (uses Akosha HotStore)
        from mahavishnu.ingesters.otel_ingester import OtelIngester

        # Validate inputs - either log_files or trace_data must be provided
        if not log_files and not trace_data:
            return _ingest_error_result(
                system_id,
                "Either log_files or trace_data must be provided",
                ["No input data provided"],
                storage_backend=_storage_backend_label(app),
            )

        # Initialize ingester — OtelIngester creates HotStore internally
        # using storage_type from config (duckdb or postgresql)
        ingester = OtelIngester(
            embedding_model=app.config.otel_ingester.embedding_model,
            cache_size=app.config.otel_ingester.cache_size,
            turboquant_bits=app.config.otel_ingester.turboquant_bits,
            duckdb_path=app.config.otel_ingester.hot_store_path,
            **_storage_kwargs(app),
        )
        await ingester.initialize()

        traces_ingested = 0
        errors: list[str] = []
        files_processed = 0

        # Process log files if provided
        if log_files:
            file_traces, file_count, file_errors = await _ingest_log_files(
                ingester, log_files, system_id
            )
            traces_ingested += file_traces
            files_processed += file_count
            errors.extend(file_errors)

        # Process direct trace data if provided
        if trace_data:
            direct_traces, direct_errors = await _ingest_direct_traces(
                ingester, trace_data, system_id
            )
            traces_ingested += direct_traces
            errors.extend(direct_errors)

        await ingester.close()

        return {
            "status": "success" if traces_ingested > 0 else "warning",
            "traces_ingested": traces_ingested,
            "files_processed": files_processed,
            "errors": errors,
            "system_id": system_id,
            "storage_backend": _storage_backend_label(app),
        }

    except ImportError as e:
        return _ingest_error_result(
            system_id,
            f"OtelIngester not available: {e!s}",
            [str(e)],
            storage_backend="none",
        )
    except Exception as e:
        logger.exception("Unexpected error during trace ingestion")
        if "ingester" in dir() and ingester is not None:
            await ingester.close()
        return _ingest_error_result(
            system_id,
            f"Unexpected error: {e!s}",
            [str(e)],
            storage_backend=_storage_backend_label(app),
        )


def _validate_query_local_traces(task_class: str, limit: int) -> bool:
    """Validate the ``query_local_traces`` parameters.

    Returns ``False`` — after logging the reason — when a parameter
    cannot be used.
    """
    if not task_class or not isinstance(task_class, str):
        logger.error("query_local_traces: task_class must be a non-empty string")
        return False
    if not isinstance(limit, int) or limit <= 0 or limit > 1000:
        logger.error("query_local_traces: limit must be 1-1000")
        return False
    return True


def _parse_time_window(
    start_time: str | None,
    end_time: str | None,
) -> tuple[str | None, str | None] | None:
    """Normalise the query window to UTC.

    The trace table holds naive-UTC timestamps, so an offset-bearing
    bound would otherwise be compared as if the offset were UTC.

    Returns ``(window_start, window_end)``, or ``None`` when a bound is
    not a valid ISO8601 timestamp.
    """
    from datetime import UTC, datetime

    window_start: str | None = None
    window_end: str | None = None
    for _label, _value in (("start_time", start_time), ("end_time", end_time)):
        if _value is None:
            continue
        try:
            _parsed = datetime.fromisoformat(_value)
        except TypeError, ValueError:
            logger.error(
                "query_local_traces: %s must be an ISO8601 timestamp, got %r",
                _label,
                _value,
            )
            return None
        if _parsed.tzinfo is None:
            _parsed = _parsed.replace(tzinfo=UTC)
        else:
            _parsed = _parsed.astimezone(UTC)
        if _label == "start_time":
            window_start = _parsed.isoformat()
        else:
            window_end = _parsed.isoformat()
    return window_start, window_end


def _extract_trace_attributes(metadata_raw: Any) -> Any:
    """Pull the ``attributes`` mapping out of a stored metadata payload.

    The metadata column may hold a JSON string or an already-decoded
    dict, depending on the HotStore schema.
    """
    if isinstance(metadata_raw, str):
        try:
            return json.loads(metadata_raw).get("attributes", {})
        except json.JSONDecodeError:
            return {}
    if isinstance(metadata_raw, dict):
        return metadata_raw.get("attributes", {})
    return {}


def _normalize_trace_records(
    results: list[dict[str, Any]],
    task_class: str,
    system_id: str | None,
    dry_run: bool,
) -> list[dict[str, Any]]:
    """Normalize result format for fitness analyzer consumption.

    FitnessAnalyzer expects: outcome, duration_ms, selector, component_name
    """
    normalized: list[dict[str, Any]] = []
    for r in results:
        # Parse metadata JSON (may be str or dict per HotStore schema)
        metadata_raw = r.get("metadata", "{}")
        attrs = _extract_trace_attributes(metadata_raw)

        if dry_run:
            # Diagnostic mode: return the raw stored metadata so an
            # operator can inspect the actual JSON shape rather than
            # the fitness-analyzer projection.
            normalized.append(
                {
                    "system_id": r.get("system_id"),
                    "timestamp": str(r.get("timestamp", "")),
                    "metadata": metadata_raw,
                }
            )
            continue

        normalized.append(
            {
                "outcome": attrs.get("outcome", "unknown"),
                "duration_ms": attrs.get("duration_ms", 0),
                "selector": attrs.get("selector", "unknown"),
                "component_name": system_id or r.get("system_id", "unknown"),
                "task_class": task_class,
                "timestamp": str(r.get("timestamp", "")),
            }
        )
    return normalized


def register_otel_tools(server, app, mcp_client):
    """Register OTel trace management tools with the MCP server.

    Uses Akosha HotStore (DuckDB) for zero-dependency storage with semantic search.
    No Docker, PostgreSQL, or pgvector required.

    Structural note: FastMCP's ``@server.tool()`` decorator requires each
    tool function to be defined inline so it can introspect the function
    name and signature for the MCP tool schema. The tools registered here
    are intentionally kept inline; their decision logic lives in the
    module-level ``_``-prefixed helpers so every tool function stays
    within the cyclomatic-complexity ceiling.

    Args:
        server: FastMCP server instance
        app: MahavishnuApp instance
        mcp_client: MCP client wrapper
    """

    @server.tool()
    async def mahavishnu_ingest_otel_traces(
        log_files: list[str] | None = None,
        trace_data: list[dict] | None = None,
        system_id: str = "unknown",
    ) -> dict[str, Any]:
        """Ingest OpenTelemetry traces from log files or direct trace data."""
        return await _ingest_otel_traces(app, log_files, trace_data, system_id)

    @server.tool()
    async def mahavishnu_search_otel_traces(
        query: str,
        system_id: str | None = None,
        limit: int = 10,
        threshold: float | None = None,
    ) -> list[dict[str, Any]]:
        """Semantic search over OTel traces using vector embeddings."""
        try:
            from mahavishnu.ingesters.otel_ingester import OtelIngester

            # Initialize ingester
            resolved_threshold = (
                threshold
                if threshold is not None
                else app.config.otel_ingester.similarity_threshold
            )
            ingester = OtelIngester(
                embedding_model=app.config.otel_ingester.embedding_model,
                turboquant_bits=app.config.otel_ingester.turboquant_bits,
                similarity_threshold=resolved_threshold,
                **_storage_kwargs(app),
            )
            await ingester.initialize()

            # Perform semantic search
            results = await ingester.search_traces(
                query=query,
                system_id=system_id,
                limit=limit,
                threshold=resolved_threshold,
            )

            await ingester.close()

            logger.info(f"Found {len(results)} traces for query: {query}")
            return results

        except ImportError:
            logger.error("OtelIngester not available for search")
            return []
        except (
            Exception
        ):  # MCP tool error handler — broad catch is the documented contract
            logger.exception("Error during trace search")
            if "ingester" in dir() and ingester is not None:
                await ingester.close()
            return []

    @server.tool()
    async def mahavishnu_get_otel_trace(
        trace_id: str,
    ) -> dict[str, Any] | None:
        """Retrieve a specific OTel trace by ID."""
        try:
            from mahavishnu.ingesters.otel_ingester import OtelIngester

            # Initialize ingester
            ingester = OtelIngester(
                turboquant_bits=app.config.otel_ingester.turboquant_bits,
                **_storage_kwargs(app),
            )
            await ingester.initialize()

            # Retrieve trace by ID
            trace = await ingester.get_trace_by_id(trace_id)

            await ingester.close()

            if trace:
                logger.info(f"Retrieved trace: {trace_id}")
            else:
                logger.warning(f"Trace not found: {trace_id}")

            return trace

        except ImportError:
            logger.error("OtelIngester not available for trace retrieval")
            return None
        except (
            Exception
        ):  # MCP tool error handler — broad catch is the documented contract
            logger.exception("Error retrieving trace %s", trace_id)
            if "ingester" in dir() and ingester is not None:
                await ingester.close()
            return None

    @server.tool()
    async def query_local_traces(
        task_class: str,
        system_id: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        limit: int = 100,
        dry_run: bool = False,
    ) -> list[dict[str, Any]]:
        """Query OTel traces for a task class from this component's trace store.

        Filter by an absolute ISO8601 window: pass `start_time` and `end_time`
        for a specific range, and omit both to search all history. Do NOT use
        to fetch one trace by id — use `mahavishnu_get_otel_trace` for that. Returns a list
        of records normalized for the fitness analyzer: `outcome`,
        `duration_ms`, `selector`, `component_name`, `task_class`, `timestamp`.
        Returns an empty list when no trace matches, when the trace store is
        unreachable, or when a parameter fails validation, so an empty result
        does not distinguish "no matches" from "query failed" — read the
        server log for the validation message. Set `dry_run` to get the raw
        stored metadata instead of the normalized projection; that mode
        clamps `limit` to 20 and keeps your `system_id` and `task_class`
        filters in force. Side effect: none; reads the trace store only.

        Args:
            task_class: Task classification tag to filter on (e.g. "code_generation")
            system_id: Optional source system identifier; omit (or pass "" or
                "*") to search every system
            start_time: Optional ISO8601 start of the query window
            end_time: Optional ISO8601 end of the query window
            limit: Maximum number of traces to return (default 100)
            dry_run: When True, return the raw stored metadata instead of the
                normalized projection, clamped to 20 records. The filters stay
                in force -- this flag changes the output shape, not the scope.

        Returns:
            List of trace records with outcome, duration_ms, selector, component_name
        """
        # Implements: REQ-MCPTD-003
        # Input validation (C3)
        if not _validate_query_local_traces(task_class, limit):
            return []

        try:
            # Normalise the window to UTC before it reaches the store: the
            # trace table holds naive-UTC timestamps, so an offset-bearing
            # bound would otherwise be compared as if the offset were UTC.
            window = _parse_time_window(start_time, end_time)
            if window is None:
                return []
            window_start, window_end = window

            # ``dry_run`` is a *shape* switch, not a scope switch: it returns
            # the raw stored metadata instead of the normalized projection and
            # clamps the limit so a wide probe stays readable. It deliberately
            # does NOT disable the caller's filters -- a caller-supplied flag
            # that switches off scoping is an escape hatch on a public tool.
            #
            # ``""`` and ``"*`` mean "every system", the same sentinel the
            # Akosha and Session-Buddy tools accept.
            effective_system_id = None if system_id in (None, "", "*") else system_id
            effective_task_class = task_class
            effective_limit = min(limit, 20) if dry_run else limit

            # ``oneiric.adapters.vector.hot_store.HotStore`` is the substrate
            # *Protocol* (ADR 017) — a typing contract with no ``query_traces``
            # member, so instantiating it yields a handle that can never run
            # the SQL trace query (the call below raised ``AttributeError`` and
            # the tool silently returned ``[]`` for every request).
            #
            # ``akosha.storage.HotStore`` is the concrete DuckDB-backed
            # implementation of that protocol and owns the ``query_traces``
            # JSON-path CTE used here. It subclasses the substrate
            # ``DuckdbHotStore``, so it reads the same ``conversations`` table
            # that ``OtelIngester`` writes into.
            from akosha.storage import HotStore

            # Initialize HotStore
            hot_store = HotStore(database_path=app.config.otel_ingester.hot_store_path)
            await hot_store.initialize()

            try:
                # Use SQL WHERE filtering (query_traces) instead of zero-vector
                # semantic search — pushes task_class, the time window, and
                # system_id into the SQL WHERE clause for efficient attribute
                # filtering (C2/H7)
                results = await hot_store.query_traces(
                    system_id=effective_system_id,
                    start_time=window_start,
                    end_time=window_end,
                    task_class=effective_task_class,
                    limit=effective_limit,
                )
            finally:
                # Always close hot_store, whether query succeeded or not (C1)
                await hot_store.close()

            # Normalize result format for fitness analyzer consumption
            # FitnessAnalyzer expects: outcome, duration_ms, selector, component_name
            normalized = _normalize_trace_records(
                results, task_class, system_id, dry_run
            )

            logger.info(
                f"query_local_traces returned {len(normalized)} records for task_class={task_class}"
            )
            return normalized

        except ImportError:
            logger.error("HotStore not available for query_local_traces")
            return []
        except (
            Exception
        ):  # MCP tool error handler — broad catch is the documented contract
            logger.exception("Error querying traces")
            return []

    @server.tool()
    async def mahavishnu_otel_ingester_stats() -> dict[str, Any]:
        """Get statistics about the OTel trace ingester.

        Only the DuckDB backend is probed. For any other configured
        ``storage_type`` (PostgreSQL) no store is opened and ``status`` is
        ``"not_probed"``: the configuration is reported, health is not claimed.
        """
        try:
            otel_config = app.config.otel_ingester
            probe_duckdb = _configured_storage_type(app) == "duckdb"

            # Query total traces (basic implementation)
            # Note: DuckDB doesn't expose count directly without SQL query
            tq_bits = otel_config.turboquant_bits
            stats = {
                "storage_backend": _storage_backend_label(app),
                # The DuckDB file path is meaningless for other backends.
                "hot_store_path": otel_config.hot_store_path if probe_duckdb else None,
                "embedding_model": otel_config.embedding_model,
                "cache_size": otel_config.cache_size,
                "similarity_threshold": otel_config.similarity_threshold,
                "turboquant_bits": tq_bits,
                "turboquant_compression": tq_bits is not None,
                "status": "not_probed",
                # Would need to add SQL query to HotStore for exact counts
                "total_traces": "unknown",
                "traces_by_system": {},
            }

            if probe_duckdb:
                from oneiric.adapters.vector.hot_store import HotStore

                # ``HotStore`` is the substrate *Protocol* (ADR 017), i.e. a
                # typing contract rather than a concrete backend. This probe
                # only opens and closes a store handle to confirm the
                # configured DuckDB path is reachable; the reported statistics
                # themselves come from configuration. The class is therefore
                # resolved through an ``Any``-typed alias: the module
                # attribute is looked up at call time (so an installed
                # concrete implementation or a test double is honoured) while
                # the protocol instantiation itself is not statically checked.
                store_factory: Any = HotStore

                hot_store = store_factory(database_path=otel_config.hot_store_path)
                try:
                    await hot_store.initialize()
                    stats["status"] = "healthy"
                finally:
                    await hot_store.close()

            logger.info("Retrieved OTel ingester statistics")
            return stats

        except ImportError:
            return {
                "storage_backend": "none",
                "status": "error",
                "error": "OtelIngester or HotStore not available",
            }
        except (
            Exception
        ) as e:  # MCP tool error handler — broad catch is the documented contract
            logger.exception("Error getting ingester stats")
            return {
                "storage_backend": _storage_backend_label(app),
                "status": "error",
                "error": str(e),
            }

    logger.info("Registered 5 OTel trace tools (Akosha HotStore backend)")
