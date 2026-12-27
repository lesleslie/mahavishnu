"""MCP tools for hybrid search operations.

This module provides MCP tools that expose the hybrid search functionality:
- mahavishnu_hybrid_search: Search across documents using semantic + lexical search
- mahavishnu_index_document: Index a new document for search
- mahavishnu_delete_document: Remove a document from the search index
- mahavishnu_cross_repo_search: Fan out to Akosha + Session-Buddy and aggregate results

These tools integrate with the HybridSearchEngine and follow the MCP tool
patterns established in the mahavishnu.mcp.tools module.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import hashlib
import json
import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.clients.common_mcp_client import CommonMCPClient
from mcp_common.exceptions import MCPServerError
from mcp_common.websocket import (  # exposed for tests via patch()
    MessageType,
    WebSocketMessage,
)
from websockets.exceptions import WebSocketException

from mahavishnu.core.config import get_settings as _get_settings
from mahavishnu.core.database import get_database
from mahavishnu.core.mcp_result import unwrap_call_tool_result
from mahavishnu.core.search import HybridSearchConfig, HybridSearchEngine
from mahavishnu.factories import (  # exposed for tests via patch()
    get_websocket_server as _get_websocket_server,
)

if TYPE_CHECKING:
    from mcp_common.fastmcp import FastMCP

logger = logging.getLogger(__name__)

#: Failures of one fan-out source: typed MCP errors (``MCPServerError``
#: subclasses and the transport's ``MCPError``), HTTP/socket failures
#: (``httpx.HTTPError``/``OSError``), session-setup ``RuntimeError``, malformed
#: payloads/coercion (``ValueError``/``TypeError``/``LookupError``/
#: ``AttributeError``), and the ``ExceptionGroup`` anyio raises when the
#: streamable-HTTP task group fails. ``asyncio.CancelledError`` is a
#: ``BaseException``, so it is named explicitly: the MCP client's anyio task
#: group raises it while unwinding a failed connection (an unreachable
#: source). Following ``merge_review_dispatcher._DISPATCH_ERRORS``, this
#: best-effort boundary treats it as a source outage; anything else
#: propagates.
_FANOUT_ERRORS: tuple[type[BaseException], ...] = (
    MCPServerError,
    MCPError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    ExceptionGroup,
    asyncio.CancelledError,
)

#: A close after a failed connect can raise ``AssertionError`` from the
#: half-entered MCP session in addition to the fan-out call errors.
_FANOUT_CLOSE_ERRORS: tuple[type[BaseException], ...] = (
    *_FANOUT_ERRORS,
    AssertionError,
)

#: Failures of the optional WebSocket broadcast: the server factory's
#: import/config/TLS errors (``ImportError``/``OSError``/``RuntimeError``/
#: ``TypeError``/``ValueError``), a malformed message or payload rejected by
#: pydantic (``ValueError``/``TypeError``), and a peer send/close error
#: (``WebSocketException``). Anything else propagates.
_BROADCAST_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
    WebSocketException,
)


def _raise_on_tool_error(payload: Any, source: str) -> None:
    """Raise when an unwrapped MCP payload reports a tool-level error."""
    if isinstance(payload, dict) and payload.get("is_error"):
        raise RuntimeError(f"{source} tool error: {payload.get('error', '')}")


def _is_akosha_fallback_row(item: Any) -> bool:
    """Whether an Akosha search row is its informational fallback entry."""
    if not isinstance(item, dict):
        return False
    return item.get("conversation_id") == "none" or (
        "similarity" in item and item.get("similarity") is None
    )


# =============================================================================
# mahavishnu_cross_repo_search decomposition.
# req: REQ-CX-004
#
# The fan-out to Akosha and Session-Buddy is independent per source: one
# unreachable service degrades the response instead of failing the tool.
# Each source owns its own request, unwrapping, and error entry.
# =============================================================================


def _extract_capability_results(payload: Any) -> list[Any]:
    """Unwrap an Akosha capability-search payload into a result list.

    Accepts either the ``CallToolResult`` envelope or an already unwrapped
    bare dict/list. Structured results live under ``results``; a legacy
    wrapper may nest them under ``result.results``.
    """
    payload = unwrap_call_tool_result(payload)
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    results = payload.get("results")
    if isinstance(results, list) and results:
        return results
    nested = payload.get("result")
    if isinstance(nested, dict):
        nested_results = nested.get("results")
        if isinstance(nested_results, list):
            return nested_results
    return results if isinstance(results, list) else []


def _extract_run_results(payload: Any) -> list[dict[str, Any]]:
    """Normalize an Akosha run-history payload into combined entries.

    Akosha returns ``{system_id, conversation_id, content, similarity,
    timestamp}`` rows. Mapping them onto ``repo``/``name``/``summary``/
    ``score`` keeps ``_dedupe_entries`` from collapsing every row to
    ``akosha||`` and lets them sort by similarity. The informational
    fallback row (``conversation_id == "none"`` / null similarity) is
    skipped.
    """
    payload = unwrap_call_tool_result(payload)
    if isinstance(payload, list):
        raw = payload
    elif isinstance(payload, dict):
        raw = payload.get("results") or []
    else:
        raw = []
    if not isinstance(raw, list):
        return []
    results: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or _is_akosha_fallback_row(item):
            continue
        score = item.get("score")
        if score is None:
            score = item.get("similarity")
        results.append(
            {
                **item,
                "repo": item.get("repo") or item.get("system_id", ""),
                "name": item.get("name") or item.get("conversation_id", ""),
                "summary": item.get("summary") or item.get("content", ""),
                "score": score,
            }
        )
    return results


def _extract_sb_components(payload: Any) -> list[Any]:
    """Unwrap a Session-Buddy run-history payload into components.

    The components live under ``result``, and ``result`` may itself be a
    JSON string rather than an already-decoded object.
    """
    payload = unwrap_call_tool_result(payload)
    if isinstance(payload, dict):
        sb_result = payload.get("result", {})
    else:
        sb_result = {}
    if isinstance(sb_result, str):
        try:
            sb_result = json.loads(sb_result)
        except json.JSONDecodeError:
            sb_result = {}
    if not isinstance(sb_result, dict):
        return []
    return sb_result.get("components", [])


async def _fan_out_akosha(
    akosha_url: str,
    scope: str,
    query: str,
    repo_filter: str | None,
    limit: int,
    sources: list[dict[str, Any]],
    combined: list[dict[str, Any]],
) -> None:
    """Query Akosha and record the outcome in ``sources``/``combined``.

    A failure is recorded as an error entry for the ``akosha`` source
    rather than propagating, so one unreachable service degrades the
    response instead of failing the tool.
    """
    try:
        akosha_client = CommonMCPClient(base_url=akosha_url, timeout=10.0)
        try:
            if scope == "capabilities":
                akosha_args: dict[str, Any] = {
                    "query": query,
                    "limit": limit,
                }
                if repo_filter:
                    akosha_args["repo_filter"] = repo_filter
                akosha_payload = unwrap_call_tool_result(
                    await akosha_client.call_tool(
                        "akosha_cross_repo_capability_search",
                        akosha_args,
                    )
                )
                _raise_on_tool_error(akosha_payload, "Akosha")
                akosha_results = _extract_capability_results(akosha_payload)
            else:  # scope == "runs"
                akosha_payload = unwrap_call_tool_result(
                    await akosha_client.call_tool(
                        "akosha_search_all_systems",
                        {"query": query, "limit": limit},
                    )
                )
                _raise_on_tool_error(akosha_payload, "Akosha")
                akosha_results = _extract_run_results(akosha_payload)
            sources.append(
                {
                    "name": "akosha",
                    "status": "ok",
                    "url": akosha_url,
                    "count": len(akosha_results),
                }
            )
            for r in akosha_results:
                r = dict(r)
                r["source"] = "akosha"
                combined.append(r)
        finally:
            # Cleanup must not mask the fan-out result; a failed session can
            # raise CancelledError or AssertionError from its aclose.
            with suppress(*_FANOUT_CLOSE_ERRORS):
                await akosha_client.aclose()
    except _FANOUT_ERRORS as exc:
        logger.warning("mahavishnu_cross_repo_search: akosha fan-out failed: %s", exc)
        sources.append(
            {
                "name": "akosha",
                "status": "error",
                "url": akosha_url,
                "error": str(exc),
                "count": 0,
            }
        )


async def _fan_out_session_buddy(
    session_buddy_url: str,
    scope: str,
    query: str,
    repo_filter: str | None,
    sources: list[dict[str, Any]],
    combined: list[dict[str, Any]],
) -> None:
    """Query Session-Buddy run history and record the outcome.

    A failure is recorded as an error entry for the ``session-buddy``
    source rather than propagating.
    """
    try:
        sb_client = CommonMCPClient(base_url=session_buddy_url, timeout=10.0)
        try:
            sb_args: dict[str, Any] = {
                "workflow_id": query,
                "scope": (repo_filter or "all") if scope == "runs" else "all",
            }
            sb_payload = unwrap_call_tool_result(
                await sb_client.call_tool("ecosystem_run_history", sb_args)
            )
            _raise_on_tool_error(sb_payload, "Session-Buddy")
            sb_components = _extract_sb_components(sb_payload)
            sources.append(
                {
                    "name": "session-buddy",
                    "status": "ok",
                    "url": session_buddy_url,
                    "count": len(sb_components),
                }
            )
            for c in sb_components:
                c = dict(c)
                c["source"] = "session-buddy"
                combined.append(c)
        finally:
            # Cleanup must not mask the fan-out result; see _fan_out_akosha.
            with suppress(*_FANOUT_CLOSE_ERRORS):
                await sb_client.aclose()
    except _FANOUT_ERRORS as exc:
        logger.warning(
            "mahavishnu_cross_repo_search: session-buddy fan-out failed: %s", exc
        )
        sources.append(
            {
                "name": "session-buddy",
                "status": "error",
                "url": session_buddy_url,
                "error": str(exc),
                "count": 0,
            }
        )


def _dedupe_entries(combined: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """De-duplicate combined results and rank them by descending score.

    Entries are keyed by ``source|repo|name`` so the same capability
    reported by two sources survives once.
    """
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for entry in combined:
        key = "|".join(
            [
                str(entry.get("source", "")),
                str(entry.get("repo", "")),
                str(entry.get("name", "")),
            ]
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(entry)

    deduped.sort(
        key=lambda e: float(e.get("score", 0.0) or 0.0),
        reverse=True,
    )
    return deduped


async def _broadcast_cross_repo_result(
    channel: str,
    result: dict[str, Any],
) -> None:
    """Publish the cross-repo search result to its WebSocket channel."""
    try:
        server = _get_websocket_server()
        if server is not None:
            msg = WebSocketMessage(
                type=MessageType.EVENT,
                data={
                    "event_type": "cross_repo_search_result",
                    "channel": channel,
                    "payload": result,
                },
            )
            await server.broadcast_to_room(channel, msg)
    except _BROADCAST_ERRORS as exc:
        logger.warning(
            "mahavishnu_cross_repo_search: websocket broadcast failed: %s", exc
        )


# =============================================================================
# Tool Registration
# =============================================================================


def register_search_tools(
    mcp: FastMCP,
    *,
    include_hybrid_search: bool = True,
    include_other_search_tools: bool = True,
) -> None:
    """Register search tools with MCP server.

    Args:
        mcp: FastMCP server instance
        include_hybrid_search: Register ``mahavishnu_hybrid_search``.
        include_other_search_tools: Register the remaining search tools.
    """
    # Global search engine instance (lazy initialization)
    _search_engine: HybridSearchEngine | None = None

    async def get_search_engine() -> HybridSearchEngine:
        """Get or create hybrid search engine instance."""
        nonlocal _search_engine
        if _search_engine is None:
            db = await get_database()
            config = HybridSearchConfig()  # Uses defaults
            _search_engine = HybridSearchEngine(database=db, config=config)
        return _search_engine

    if include_hybrid_search:

        @mcp.tool()
        async def mahavishnu_hybrid_search(
            query: str,
            repository: str | None = None,
            limit: int = 20,
            semantic_weight: float = 0.7,
            lexical_weight: float = 0.3,
            min_score: float = 0.5,
        ) -> list[dict[str, Any]]:
            """Search across documents using hybrid semantic + lexical search."""
            try:
                # Create config with custom weights
                config = HybridSearchConfig(
                    semantic_weight=semantic_weight,
                    lexical_weight=lexical_weight,
                    default_limit=limit,
                    min_score=min_score,
                )

                # Get search engine with custom config
                engine = await get_search_engine()
                engine.config = config  # Update config for this search

                # Execute search
                results = await engine.search(
                    query=query,
                    repository=repository,
                    limit=limit,
                )

                # Convert to dict for JSON serialization
                return [result.model_dump() for result in results]

            except (
                Exception
            ) as e:  # MCP tool error handler — broad catch is the documented contract
                logger.exception(
                    "mahavishnu_hybrid_search tool failed",
                    extra={
                        "query": query[:100],
                        "repository": repository,
                        "error": str(e),
                    },
                )
                raise

    if not include_other_search_tools:
        logger.info("Registered hybrid search MCP tools")
        return

    @mcp.tool()
    async def mahavishnu_index_document(
        doc_id: str,
        title: str,
        content: str,
        repository: str | None = None,
        source_type: str = "document",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Index a document for hybrid search."""
        try:
            # Parse UUID
            doc_uuid = UUID(doc_id)

            # Get search engine
            engine = await get_search_engine()

            # Index document
            await engine.index_document(
                doc_id=doc_uuid,
                title=title,
                content=content,
                metadata=metadata or {},
                repository=repository,
                source_type=source_type,
            )

            return {
                "success": True,
                "doc_id": doc_id,
                "message": "Document indexed successfully",
            }

        except ValueError as e:
            logger.error(
                "mahavishnu_index_document tool failed: invalid UUID",
                extra={"doc_id": doc_id, "error": str(e)},
            )
            raise ValueError(f"Invalid document UUID: {doc_id}") from e
        except (
            Exception
        ) as e:  # MCP tool error handler — broad catch is the documented contract
            logger.exception(
                "mahavishnu_index_document tool failed",
                extra={
                    "doc_id": doc_id,
                    "title": title[:50] if title else None,
                    "error": str(e),
                },
            )
            raise

    @mcp.tool()
    async def mahavishnu_delete_document(doc_id: str) -> dict[str, Any]:
        """Delete a document from the search index."""
        try:
            # Parse UUID
            doc_uuid = UUID(doc_id)

            # Get search engine
            engine = await get_search_engine()

            # Delete document
            deleted = await engine.delete_document(doc_uuid)

            return {
                "success": True,
                "doc_id": doc_id,
                "deleted": deleted,
                "message": "Document deleted successfully"
                if deleted
                else "Document not found",
            }

        except ValueError as e:
            logger.error(
                "mahavishnu_delete_document tool failed: invalid UUID",
                extra={"doc_id": doc_id, "error": str(e)},
            )
            raise ValueError(f"Invalid document UUID: {doc_id}") from e
        except (
            Exception
        ) as e:  # MCP tool error handler — broad catch is the documented contract
            logger.exception(
                "mahavishnu_delete_document tool failed",
                extra={"doc_id": doc_id, "error": str(e)},
            )
            raise

    @mcp.tool()
    async def mahavishnu_search_by_repository(
        repository: str,
        query: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Search documents within a specific repository."""
        try:
            engine = await get_search_engine()

            # If query is empty, do a broad search (effectively recent docs)
            search_query = (
                query if query.strip() else "a"
            )  # Minimal query to get results

            results = await engine.search(
                query=search_query,
                repository=repository,
                limit=limit,
            )

            return [result.model_dump() for result in results]

        except (
            Exception
        ) as e:  # MCP tool error handler — broad catch is the documented contract
            logger.exception(
                "mahavishnu_search_by_repository tool failed",
                extra={
                    "repository": repository,
                    "query": query[:100],
                    "error": str(e),
                },
            )
            raise

    @mcp.tool()
    async def mahavishnu_cross_repo_search(
        query: str,
        scope: str = "capabilities",
        repo_filter: str | None = None,
        limit: int = 20,
        stream_channel: bool = False,
    ) -> dict[str, Any]:
        """Fan-out search across Akosha + Session-Buddy and aggregate results.

        Phase 1 of the v2 plan: aggregates capability descriptors
        (``scope="capabilities"``) and run-history records
        (``scope="runs"``) across every Bodai component.

        Args:
            query: Natural-language search query.
            scope: ``capabilities`` (default) fans out to Akosha's
                ``akosha_cross_repo_capability_search``; ``runs`` fans out to
                Akosha's ``akosha_search_all_systems`` and Session-Buddy's
                ``ecosystem_run_history`` (treats ``query`` as ``workflow_id``).
            repo_filter: Optional repo key to narrow the search.
            limit: Maximum results to return per source (1-100). Default 20.
            stream_channel: When True, the tool publishes a
                ``cross-repo:{query_hash}`` event over WebSocket and
                returns the channel name in addition to the result.

        Returns:
            dict with keys:
                query: the original query
                scope: which scope was queried
                query_hash: sha1 hex of the query (used for channel naming)
                sources: list of {name, status, results, error}
                combined: aggregated results (deduped + ranked)
                channel: optional cross-repo:{query_hash} if stream_channel
                mode: ``fanout`` once both Akosha + Session-Buddy run;
                    ``stub`` when those services are unreachable.
        """
        if scope not in {"capabilities", "runs"}:
            raise ValueError(f"scope must be 'capabilities' or 'runs'; got {scope!r}")
        if not (1 <= limit <= 100):
            raise ValueError(f"limit must be 1-100; got {limit}")

        query_hash = hashlib.sha256(
            f"{scope}::{query}::{repo_filter or ''}".encode()
        ).hexdigest()[:16]

        settings = _get_settings()
        akosha_url = getattr(settings, "akosha_url", "http://localhost:8682/mcp")
        session_buddy_url = getattr(
            settings, "session_buddy_url", "http://localhost:8678/mcp"
        )

        sources: list[dict[str, Any]] = []
        combined: list[dict[str, Any]] = []

        # ---- Akosha capability search ----
        await _fan_out_akosha(
            akosha_url,
            scope,
            query,
            repo_filter,
            limit,
            sources,
            combined,
        )

        # ---- Session-Buddy run history ----
        await _fan_out_session_buddy(
            session_buddy_url,
            scope,
            query,
            repo_filter,
            sources,
            combined,
        )

        deduped = _dedupe_entries(combined)

        repos_seen = sorted({e.get("repo", "") for e in deduped if e.get("repo")})
        ok_count = sum(1 for s in sources if s["status"] == "ok")
        mode = "fanout" if ok_count == len(sources) and sources else "degraded"

        result: dict[str, Any] = {
            "query": query,
            "scope": scope,
            "query_hash": query_hash,
            "sources": sources,
            "combined": deduped[:limit],
            "total_combined": len(deduped),
            "repos_seen": repos_seen,
            "spans_3_components": len(repos_seen) >= 3,
            "mode": mode,
        }

        if stream_channel:
            channel = f"cross-repo:{query_hash}"
            result["channel"] = channel
            await _broadcast_cross_repo_result(channel, result)

        return result

    logger.info("Registered hybrid search MCP tools")


# =============================================================================
# Module-level registration for auto-discovery
# =============================================================================


def register_hybrid_search_tool(mcp: FastMCP) -> None:
    """Register only ``mahavishnu_hybrid_search`` (STANDARD profile)."""
    register_search_tools(
        mcp,
        include_hybrid_search=True,
        include_other_search_tools=False,
    )


__all__ = ["register_hybrid_search_tool", "register_search_tools"]
