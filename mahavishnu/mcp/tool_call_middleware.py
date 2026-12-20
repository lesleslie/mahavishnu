"""Local FastMCP middleware subclass that enriches tool-call spans.

REQ-TSQ-002 from ``docs/plans/2026-09-26-tool-surface-quality.md``:
the enrichment layer lives in a local subclass of
:class:`mcp_common.server.telemetry.FastMCPOpenTelemetryMiddleware`.
``mcp_common`` is NOT modified.

The subclass:
- Overrides ``on_message`` (the FastMCP middleware hook — NOT
  ``on_call_tool`` which doesn't exist; verified against
  ``mcp-common/mcp_common/server/telemetry.py:61``).
- Gates enrichment on ``context.method == "tools/call"`` so the
  overhead is paid only for tool calls, not for resources/read,
  prompts/get, notifications.
- Resolves the tool name against the server's registered tools with a
  local resolver mirroring the upstream middleware's canonical-name
  contract, so ``selector`` carries the canonical served name instead
  of the raw client-supplied ``context.message.name``.
- Times the ``call_next`` invocation to produce ``duration_ms`` and
  classifies the result/exception into the two-value outcome vocabulary
  ``success|error`` that the receiver's scored summary counts and that
  mcp-common emits. Cancellation and timeout fold into ``error`` so they
  remain in the failure rate's denominator.
- Sets attributes on the upstream's active span via
  ``opentelemetry.trace.get_current_span()``. We do NOT start a new
  span (that would create a child span and double the cardinality of
  the Akosha trace feed).

The subclass is registered AFTER the upstream in
:meth:`FastMCPServer._register_telemetry_middleware`, so it runs
INSIDE the upstream's span context. The ``task_class`` attribute set
here is what Akosha's ``query_local_traces(task_class="mcp_tool_call")``
filters on, and what the ``HealthFeedState("mcp_tool_call")`` feed wires
to.
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any

from mcp_common.server.telemetry import FastMCPOpenTelemetryMiddleware
from oneiric.core.logging import get_logger
from opentelemetry import trace

from .tool_call_enricher import enrich_tool_call_span

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastmcp.server.middleware import MiddlewareContext

    type CallNext = Callable[[MiddlewareContext[Any]], Awaitable[Any]]

log = get_logger(__name__)

#: MCP tool-name grammar (SEP-986); mirrors the upstream middleware's
#: canonical-name contract without importing its private symbols.
_CANONICAL_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

#: The fixed placeholder for a call naming no tool the server serves.
_UNRESOLVED_TOOL_NAME = "unknown"


def _tool_outcome(result: Any) -> str:
    """Whether a returned tool result succeeded or failed.

    Mirrors the upstream middleware's two-value vocabulary: only the
    MCP error flag counts (``error`` on a dict, ``isError`` on the wire
    form, ``is_error`` on FastMCP's result), never a payload ``status``
    string.
    """
    if isinstance(result, dict):
        if result.get("error") is not None or result.get("isError"):
            return "error"
        return "success"
    return "error" if getattr(result, "is_error", False) else "success"


def _classify(exc: BaseException | None, result: Any = None) -> str:
    """Map a call's exception or result to the two-value outcome.

    The receiver's scored summary counts only ``success`` and ``error``
    (``akosha/storage/span_query.py``), and mcp-common emits the same
    two-value vocabulary. A cancellation or timeout is a failure for
    that accounting: folding it into ``error`` keeps the call inside the
    denominator, whereas a separate word would drop the row from it.

    A returned result's failure signal is the MCP error flag, using the
    same rules as the upstream middleware so the two producers cannot
    disagree about whether a call failed. A ``status`` string is not a
    failure signal -- it is the server's payload vocabulary.
    """
    if exc is not None:
        return "error"
    return _tool_outcome(result)


class ToolCallEnrichmentMiddleware(FastMCPOpenTelemetryMiddleware):
    """Enrich tool-call spans with task_class, selector, outcome, duration_ms.

    Subclasses the upstream telemetry middleware. The override lives
    here rather than in a separate ``add_middleware`` call so the
    enrichment lifecycle is tied to the upstream's tracing lifecycle
    (same tracer, same OTel context).
    """

    async def _resolve_tool_name(self, context: MiddlewareContext[Any]) -> str:
        """Resolve a tool-call name to the served tool, or ``unknown``.

        A client-supplied name is emitted only after the server confirms
        it serves that tool; bad grammar, no server, a failing lookup or
        an unserved name all collapse to one fixed placeholder.
        """
        raw = getattr(context.message, "name", None)
        if not isinstance(raw, str) or not _CANONICAL_TOOL_NAME_RE.fullmatch(raw):
            return _UNRESOLVED_TOOL_NAME

        fastmcp_context = getattr(context, "fastmcp_context", None)
        if fastmcp_context is None:
            return _UNRESOLVED_TOOL_NAME
        try:
            server = fastmcp_context.fastmcp
        except Exception:
            log.exception("mcp tool-name server lookup failed for name=%r", raw)
            return _UNRESOLVED_TOOL_NAME
        if server is None:
            return _UNRESOLVED_TOOL_NAME

        try:
            tool = await server.get_tool(raw)
        except Exception:
            log.exception("mcp tool-name lookup failed for name=%r", raw)
            return _UNRESOLVED_TOOL_NAME
        if tool is None:
            return _UNRESOLVED_TOOL_NAME
        name = getattr(tool, "name", None)
        if not isinstance(name, str) or not _CANONICAL_TOOL_NAME_RE.fullmatch(name):
            return _UNRESOLVED_TOOL_NAME
        return name

    async def on_message(
        self, context: MiddlewareContext[Any], call_next: CallNext
    ) -> Any:
        """Gate on ``tools/call`` and enrich the upstream's span."""
        if context.method != "tools/call":
            # Pass through unchanged. The upstream middleware still emits
            # its own span attributes for resources/read, prompts/get,
            # notifications — we only add ours for tool calls.
            return await call_next(context)

        # Resolve against the server's registered tools with the same
        # canonical-name contract as the upstream middleware. A
        # client-supplied name is emitted only after it resolves to a
        # served tool; every other path collapses to the fixed "unknown"
        # placeholder.
        tool_name = await self._resolve_tool_name(context)
        span = trace.get_current_span()
        start = time.perf_counter()
        exc: BaseException | None = None
        result: Any = None
        try:
            result = await call_next(context)
            return result
        except BaseException as e:
            exc = e
            raise
        finally:
            duration_ms = (time.perf_counter() - start) * 1000.0
            status = _classify(exc, result)
            try:
                enrich_tool_call_span(
                    span,
                    tool_name=tool_name,
                    status=status,
                    duration_ms=duration_ms,
                )
            except Exception:  # middleware MUST NOT raise
                # Span enrichment is best-effort. A failure here must
                # never propagate to the caller; the only consequence is
                # that Akosha won't see the per-tool signal for this call.
                # The upstream middleware's own exception recording will
                # still mark the span.
                log.exception(
                    "mcp tool-call span enrichment failed for tool=%r",
                    tool_name,
                )
