"""End-to-end test for the ``mahavishnu_get_bodai_status`` MCP tool.

``docs/decisions/mcp-backend-wiring-discipline.md`` §4 requires a
``tests/integration/test_<tool>_e2e.py`` per registered MCP tool that
asserts non-empty results. The tool reads the Oneiric EventBridge stream
through the reverse reader; the test drives the real FastMCP registration
and call surface with the reader stubbed.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from fastmcp import FastMCP
import pytest

from mahavishnu.core.events.bodai_subscriber import ReverseReadResult
from mahavishnu.mcp.tools import bodai_activity_tools
from mahavishnu.mcp.tools.bodai_activity_tools import register_bodai_activity_tools

# req: REQ-SLASHCMD-003
pytestmark = [pytest.mark.integration, pytest.mark.req(["REQ-SLASHCMD-003"])]

_TOOL_NAME = "mahavishnu_get_bodai_status"


def _rbac_manager() -> MagicMock:
    """Return a fake RBAC manager that allows every permission check."""
    rbac = MagicMock()
    rbac.check_permission = AsyncMock(return_value=True)
    return rbac


@pytest.mark.asyncio
async def test_get_bodai_status_returns_non_empty_activity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The registered tool returns grouped, non-empty activity."""
    entries = [
        (
            "1-0",
            {
                "topic": "workflow.completed",
                "payload": {"workflow_id": "wf-1"},
                "headers": {
                    "source": "mahavishnu",
                    "timestamp": "2026-11-28T00:00:00Z",
                },
            },
        ),
        (
            "2-0",
            {
                "topic": "pattern.detected",
                "payload": {"pattern": "regression"},
                "headers": {
                    "source": "akosha",
                    "timestamp": "2026-11-28T00:00:01Z",
                },
            },
        ),
    ]
    monkeypatch.setattr(
        bodai_activity_tools,
        "_read_bodai_events_reverse",
        AsyncMock(return_value=ReverseReadResult(entries=entries, scanned=2)),
    )

    mcp = FastMCP(name="get-bodai-status-e2e")
    register_bodai_activity_tools(mcp, rbac_manager=_rbac_manager())

    result = await mcp.call_tool(
        _TOOL_NAME,
        {"count": 10, "user_id": "test-user"},
    )
    payload = result.structured_content
    assert payload is not None
    assert payload["bus_reachable"] is True
    assert payload["envelope_count"] == 2
    assert payload["sources"]
    assert {entry["source"] for entry in payload["sources"]} == {
        "mahavishnu",
        "akosha",
    }
