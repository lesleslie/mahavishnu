"""Unit tests for tool-call enrichment canonical names and outcome mapping."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from mahavishnu.mcp.tool_call_enricher import _OUTCOME_VALUES, enrich_tool_call_span
from mahavishnu.mcp.tool_call_middleware import (
    ToolCallEnrichmentMiddleware,
    _classify,
)


class _FakeSpan:
    def __init__(self) -> None:
        self.attributes: dict[str, Any] = {}

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value


class _FakeServer:
    """Serve registered tools through FastMCP's ``get_tool`` API."""

    def __init__(self, tools: dict[str, str] | None = None) -> None:
        self._tools = tools or {}
        self.calls: list[str] = []

    async def get_tool(self, name: str) -> SimpleNamespace | None:
        self.calls.append(name)
        canonical = self._tools.get(name)
        if canonical is None:
            return None
        return SimpleNamespace(name=canonical)


class _FailingServer:
    async def get_tool(self, _name: str) -> Any:
        raise RuntimeError("registry unavailable")


def _context(name: object, server: object | None = None) -> SimpleNamespace:
    fastmcp_context = None if server is None else SimpleNamespace(fastmcp=server)
    return SimpleNamespace(
        method="tools/call",
        type="request",
        message=SimpleNamespace(name=name),
        fastmcp_context=fastmcp_context,
    )


def _middleware_with_span(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[ToolCallEnrichmentMiddleware, _FakeSpan]:
    span = _FakeSpan()
    monkeypatch.setattr(
        "mahavishnu.mcp.tool_call_middleware.trace.get_current_span",
        lambda: span,
    )
    return ToolCallEnrichmentMiddleware(service_name="unit-test"), span


async def _returns(result: Any) -> Any:
    return result


async def _raises(exc: BaseException) -> Any:
    raise exc


@pytest.mark.asyncio
async def test_registered_tool_name_is_emitted_canonically(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The selector is the server's registered tool name."""
    middleware, span = _middleware_with_span(monkeypatch)
    server = _FakeServer({"registered_tool": "registered_tool"})

    result = await middleware.on_message(_context("registered_tool", server), _returns)

    assert result is not None
    assert server.calls == ["registered_tool"]
    assert span.attributes["selector"] == "registered_tool"
    assert span.attributes["outcome"] == "success"


@pytest.mark.asyncio
async def test_tool_name_resolves_to_the_canonical_registered_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The name from the resolved tool object wins over the client string."""
    middleware, span = _middleware_with_span(monkeypatch)
    server = _FakeServer({"client_alias": "registered_tool"})

    await middleware.on_message(_context("client_alias", server), _returns)

    assert span.attributes["selector"] == "registered_tool"


@pytest.mark.asyncio
async def test_unregistered_tool_name_collapses_to_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A plausible but unserved name collapses to the fixed placeholder."""
    middleware, span = _middleware_with_span(monkeypatch)
    server = _FakeServer({"served_tool": "served_tool"})

    await middleware.on_message(_context("not_served", server), _returns)

    assert span.attributes["selector"] == "unknown"


@pytest.mark.asyncio
async def test_missing_name_collapses_to_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A tools/call with no usable name emits the placeholder."""
    middleware, span = _middleware_with_span(monkeypatch)
    server = _FakeServer()

    for missing in (None, ""):
        await middleware.on_message(_context(missing, server), _returns)
        assert span.attributes["selector"] == "unknown"


@pytest.mark.asyncio
async def test_no_server_collapses_to_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a server to ask, the client string is not emitted."""
    middleware, span = _middleware_with_span(monkeypatch)

    await middleware.on_message(_context("claimed_tool"), _returns)

    assert span.attributes["selector"] == "unknown"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "hostile",
    [
        "a\nb",
        "../../etc/passwd",
        'a"; DROP TABLE spans_substrate; --',
        "x" * 1000,
    ],
)
async def test_hostile_tool_name_never_reaches_the_span(
    monkeypatch: pytest.MonkeyPatch, hostile: str
) -> None:
    """Names outside the MCP tool-name grammar collapse before lookup."""
    middleware, span = _middleware_with_span(monkeypatch)
    server = _FakeServer()

    await middleware.on_message(_context(hostile, server), _returns)

    assert span.attributes["selector"] == "unknown"
    assert all(hostile not in str(value) for value in span.attributes.values())


@pytest.mark.asyncio
async def test_server_lookup_failure_falls_back_to_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing registry lookup does not break the call or leak the name."""
    middleware, span = _middleware_with_span(monkeypatch)

    result = await middleware.on_message(
        _context("some_tool", _FailingServer()), _returns
    )

    assert result is not None
    assert span.attributes["selector"] == "unknown"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (SimpleNamespace(is_error=True), "error"),
        ({"error": "failed"}, "error"),
        ({"isError": True}, "error"),
        ({"status": "healthy"}, "success"),
        ({"hello": "world"}, "success"),
        ("ok", "success"),
    ],
)
async def test_outcome_is_two_value_from_result_error_flag(
    monkeypatch: pytest.MonkeyPatch, result: Any, expected: str
) -> None:
    """Result outcomes come from the MCP error flag, not payload status."""
    middleware, span = _middleware_with_span(monkeypatch)
    server = _FakeServer({"tool": "tool"})

    await middleware.on_message(_context("tool", server), lambda _ctx: _returns(result))

    assert span.attributes["outcome"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [asyncio.CancelledError(), TimeoutError(), ValueError("boom")],
)
async def test_exceptions_fold_into_error_outcome(
    monkeypatch: pytest.MonkeyPatch, exc: BaseException
) -> None:
    """Cancellation, timeout and errors all map to the error outcome."""
    middleware, span = _middleware_with_span(monkeypatch)
    server = _FakeServer({"tool": "tool"})

    with pytest.raises(type(exc)):
        await middleware.on_message(_context("tool", server), lambda _ctx: _raises(exc))

    assert span.attributes["outcome"] == "error"
    assert span.attributes["selector"] == "tool"


def test_classify_uses_two_value_outcome_vocabulary() -> None:
    """_classify returns only success or error."""
    assert _classify(None) == "success"
    assert _classify(asyncio.CancelledError()) == "error"
    assert _classify(TimeoutError()) == "error"
    assert _classify(ValueError("x")) == "error"
    assert _classify(None, {"isError": True}) == "error"
    assert _classify(None, SimpleNamespace(is_error=True)) == "error"
    assert _classify(None, {"status": "healthy"}) == "success"


def test_enricher_vocabulary_is_success_and_error_only() -> None:
    """The closed enumeration matches the receiver's scored summary."""
    assert sorted(_OUTCOME_VALUES) == ["error", "success"]
    span = _FakeSpan()
    for status in ("success", "error"):
        enrich_tool_call_span(span, tool_name="tool", status=status, duration_ms=1.0)
    for retired in ("cancelled", "timeout"):
        with pytest.raises(ValueError, match="status must be one of"):
            enrich_tool_call_span(
                span, tool_name="tool", status=retired, duration_ms=1.0
            )
