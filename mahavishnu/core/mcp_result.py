"""Unwrap MCP ``CallToolResult`` envelopes for direct tool callers.

``CommonMCPClient.call_tool`` returns an ``mcp.types.CallToolResult`` rather
than the tool's actual return value. FastMCP tools typed ``-> dict`` populate
``structured_content``; string-returning tools put their JSON payload in the
first ``TextContent.text`` block. Callers that also accept a bare dict or list
(unit-test compatibility) can run every response through this helper.
"""

from __future__ import annotations

import json
from typing import Any


def _first_text(result: Any) -> str | None:
    """Return the first ``TextContent`` block's text, if there is one."""
    content = getattr(result, "content", None)
    if not content:
        return None
    first = content[0]
    text = getattr(first, "text", None)
    if not isinstance(text, str) and isinstance(first, dict):
        text = first.get("text")
    return text if isinstance(text, str) else None


def unwrap_call_tool_result(result: Any) -> Any:
    """Return the payload from a ``CallToolResult`` or pass bare values through.

    Raises:
        RuntimeError: If the tool result carries ``is_error``; this sits in
            the callers' ``_MCP_CALL_ERRORS`` tuple so their fallback paths
            record the failure.
    """
    if isinstance(result, (dict, list)):
        return result
    if not (
        hasattr(result, "is_error")
        or hasattr(result, "structured_content")
        or hasattr(result, "content")
    ):
        return result
    if getattr(result, "is_error", False):
        message = _first_text(result)
        raise RuntimeError(
            f"MCP tool returned an error: {message}"
            if message
            else "MCP tool returned an error"
        )
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured
    text = _first_text(result)
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError, TypeError:
        return text


__all__ = ["unwrap_call_tool_result"]
