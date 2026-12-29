"""End-to-end test for the ``mahavishnu_track_channel_presence`` MCP tool.

``docs/decisions/mcp-backend-wiring-discipline.md`` §4 requires a
``tests/integration/test_<tool>_e2e.py`` per registered MCP tool that
asserts non-empty results. The tool records multi-channel messaging
presence (start / end / heartbeat events) by delegating to
Session-Buddy's wire tool; it was renamed from ``track_channel_session``
so the name cannot be mistaken for an agent-session tool
(REQ-PYAI-020). Behaviour is unchanged.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from mcp_common.fastmcp import FastMCP
import pytest

from mahavishnu.mcp.tools.session_buddy_tools import register_session_buddy_tools

# req: REQ-PYAI-020
pytestmark = [pytest.mark.integration, pytest.mark.req(["REQ-PYAI-020"])]

_TOOL_NAME = "mahavishnu_track_channel_presence"
_WIRE_TOOL = "mcp__session-buddy__track_channel_session"
_RETIRED_NAME = "track_channel_session"


class _RecordingClient:
    """Stub Session-Buddy MCP client that records the wire call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, payload))
        return {"recorded": True, "event_id": payload.get("event_id")}


def _server(client: _RecordingClient) -> FastMCP:
    """Build an in-process server carrying the Session-Buddy tool group."""
    mcp = FastMCP(name="track-channel-presence-e2e")
    rbac = SimpleNamespace(check_permission=AsyncMock(return_value=True))
    register_session_buddy_tools(
        mcp, session_manager=None, mcp_client=client, rbac_manager=rbac
    )
    return mcp


@pytest.mark.asyncio
async def test_track_channel_presence_returns_non_empty_result() -> None:
    """The renamed tool records a heartbeat and echoes the event id."""
    client = _RecordingClient()
    mcp = _server(client)

    result = await mcp.call_tool(
        _TOOL_NAME,
        {
            "event_type": "channel_heartbeat",
            "channel_type": "slack",
            "channel_id": "C01234ABCD",
            "sender_id": "U01234ABCD",
            "user_id": "test-user",
        },
    )

    payload = result.structured_content
    assert payload is not None
    assert payload["status"] == "success"
    assert payload["event_id"]
    assert payload["result"] == {
        "recorded": True,
        "event_id": payload["event_id"],
    }
    assert client.calls
    wire_name, sent = client.calls[0]
    assert wire_name == _WIRE_TOOL
    assert sent["event_type"] == "channel_heartbeat"
    assert sent["channel_id"] == "C01234ABCD"


@pytest.mark.asyncio
async def test_track_channel_presence_is_served_under_its_new_name() -> None:
    """Only the new presence name is served; the session name is retired."""
    mcp = _server(_RecordingClient())
    names = {tool.name for tool in await mcp.list_tools()}
    assert _TOOL_NAME in names
    assert _RETIRED_NAME not in names


@pytest.mark.asyncio
async def test_invalid_scope_returns_error_envelope() -> None:
    """An out-of-vocabulary scope fails before any Session-Buddy call."""
    client = _RecordingClient()
    mcp = _server(client)

    result = await mcp.call_tool(
        _TOOL_NAME,
        {
            "event_type": "channel_session_start",
            "channel_type": "slack",
            "channel_id": "C01234ABCD",
            "sender_id": "U01234ABCD",
            "session_scope": "week",
            "user_id": "test-user",
        },
    )

    payload = result.structured_content
    assert payload is not None
    assert payload["status"] == "error"
    assert "session_scope" in payload["error"]
    assert client.calls == []
