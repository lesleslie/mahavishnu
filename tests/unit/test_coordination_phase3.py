"""Tests for Phase 3 coordination additions.

Covers:
- CoordinationManager.get_ecosystem_status()
- CoordinationMemory Akosha push and search_semantic()
- _run_command_safe() pipe helper
- ecosystem-status and roadmap CLI commands
"""

from __future__ import annotations

import json
import os
import tempfile
from typing import Any
from unittest.mock import AsyncMock, patch

from mcp.types import CallToolResult, TextContent
import pytest
import yaml

from mahavishnu.core.coordination.manager import CoordinationManager, _run_command_safe
from mahavishnu.core.coordination.memory import CoordinationMemory


def _call_tool_result(payload: dict[str, Any]) -> CallToolResult:
    """Build a real MCP ``CallToolResult`` carrying ``payload``."""
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload))],
        structuredContent=payload,
    )


_AKOSHA_TARGET = "mahavishnu.core.coordination.memory"

# The Phase-3 ``TestAkoshaIntegration`` tests now patch the Akosha
# client via :func:`patch.object(memory._mcp, "call_tool", ...)`. The
# earlier ``patch_async_client(target_module)`` helper assumed the
# target module exposed an ``httpx`` attribute (so it could do
# ``patch(f"{module}.httpx.AsyncClient", ...)``), but ``memory.py``
# delegates to ``CommonMCPClient`` (which owns its own ``httpx2``
# import under ``mcp_common.clients.common_mcp_client``). Patching
# ``memory.httpx`` raised ``AttributeError`` because the module never
# imported ``httpx``. Patching ``_mcp.call_tool`` instead targets the
# exact seam the production code goes through, so the test's
# ``AsyncMock(return_value=...)`` matches the same calls
# ``make_recording_handler`` would observe via a real ``httpx``
# transport. This keeps the existing coverage tests
# (``test_coordination_memory_coverage.py``) that already patch
# ``_mcp.call_tool`` working unchanged.


def _patch_call_tool(memory: CoordinationMemory, side_effect_or_return: Any) -> Any:
    """Patch ``memory._mcp.call_tool`` and return the mock for assertions."""
    return patch.object(
        memory._mcp,
        "call_tool",
        new=AsyncMock(side_effect=side_effect_or_return)
        if isinstance(side_effect_or_return, BaseException)
        else AsyncMock(return_value=side_effect_or_return),
    )


# ---------------------------------------------------------------------------
# Helpers (mirrors test_coordination.py pattern)
# ---------------------------------------------------------------------------


def _write_ecosystem(data: dict) -> str:
    fd, path = tempfile.mkstemp(suffix=".yaml")
    with os.fdopen(fd, "w") as f:
        yaml.dump(data, f, default_flow_style=False)
    return path


def _issue_dict(**overrides: Any) -> dict:
    base = {
        "id": "ISSUE-001",
        "title": "Test issue",
        "description": "desc",
        "status": "in_progress",
        "priority": "critical",
        "severity": "bug",
        "repos": ["mahavishnu"],
        "created": "2026-01-01T00:00:00",
        "updated": "2026-01-01T00:00:00",
    }
    base.update(overrides)
    return base


def _plan_dict(**overrides: Any) -> dict:
    base = {
        "id": "PLAN-001",
        "title": "Test Plan",
        "description": "desc",
        "status": "active",
        "repos": ["mahavishnu"],
        "created": "2026-01-01T00:00:00",
        "updated": "2026-01-01T00:00:00",
        "target": "2026-06-01T00:00:00",
        "milestones": [
            {
                "id": "M-001",
                "name": "Alpha",
                "description": "First milestone",
                "due": "2026-03-01T00:00:00",
                "status": "completed",
            },
            {
                "id": "M-002",
                "name": "Beta",
                "description": "Second milestone",
                "due": "2026-05-01T00:00:00",
                "status": "pending",
            },
        ],
    }
    base.update(overrides)
    return base


def _dep_dict(**overrides: Any) -> dict:
    base = {
        "id": "DEP-001",
        "consumer": "mahavishnu",
        "provider": "session-buddy",
        "type": "mcp",
        "version_constraint": ">=0.1.0",
        "status": "unsatisfied",
        "created": "2026-01-01T00:00:00",
        "updated": "2026-01-01T00:00:00",
        "notes": "test dep",
    }
    base.update(overrides)
    return base


_AKOSHA_TOOLS_URL = "http://localhost:8682/mcp/tools/call"


# ---------------------------------------------------------------------------
# get_ecosystem_status tests
# ---------------------------------------------------------------------------


class TestGetEcosystemStatus:
    def test_empty_ecosystem_is_healthy(self):
        data = {"coordination": {}}
        path = _write_ecosystem(data)
        mgr = CoordinationManager(path)
        result = mgr.get_ecosystem_status()
        assert result["health"] == "healthy"
        assert result["active_plans"] == 0
        assert result["critical_blockers"] == 0
        assert result["degraded_dependencies"] == 0

    def test_critical_issue_marks_degraded(self):
        data = {"coordination": {"issues": [_issue_dict()]}}
        path = _write_ecosystem(data)
        mgr = CoordinationManager(path)
        result = mgr.get_ecosystem_status()
        assert result["health"] == "degraded"
        assert result["critical_blockers"] == 1
        assert result["blockers"][0]["id"] == "ISSUE-001"

    def test_resolved_issue_not_a_blocker(self):
        data = {"coordination": {"issues": [_issue_dict(status="resolved")]}}
        path = _write_ecosystem(data)
        mgr = CoordinationManager(path)
        result = mgr.get_ecosystem_status()
        assert result["critical_blockers"] == 0
        assert result["health"] == "healthy"

    def test_medium_priority_issue_not_a_blocker(self):
        data = {"coordination": {"issues": [_issue_dict(priority="medium")]}}
        path = _write_ecosystem(data)
        mgr = CoordinationManager(path)
        result = mgr.get_ecosystem_status()
        assert result["critical_blockers"] == 0
        assert result["health"] == "healthy"

    def test_unsatisfied_dep_marks_degraded(self):
        data = {"coordination": {"dependencies": [_dep_dict(status="unsatisfied")]}}
        path = _write_ecosystem(data)
        mgr = CoordinationManager(path)
        result = mgr.get_ecosystem_status()
        assert result["health"] == "degraded"
        assert result["degraded_dependencies"] == 1

    def test_satisfied_dep_not_degraded(self):
        data = {"coordination": {"dependencies": [_dep_dict(status="satisfied")]}}
        path = _write_ecosystem(data)
        mgr = CoordinationManager(path)
        result = mgr.get_ecosystem_status()
        assert result["degraded_dependencies"] == 0
        assert result["health"] == "healthy"

    def test_active_plan_included(self):
        data = {"coordination": {"plans": [_plan_dict()]}}
        path = _write_ecosystem(data)
        mgr = CoordinationManager(path)
        result = mgr.get_ecosystem_status()
        assert result["active_plans"] == 1
        plan = result["plans"][0]
        assert plan["id"] == "PLAN-001"
        assert plan["milestones_total"] == 2
        assert plan["milestones_done"] == 1

    def test_inactive_plan_not_in_active_count(self):
        data = {"coordination": {"plans": [_plan_dict(status="completed")]}}
        path = _write_ecosystem(data)
        mgr = CoordinationManager(path)
        result = mgr.get_ecosystem_status()
        assert result["active_plans"] == 0


# ---------------------------------------------------------------------------
# Akosha integration tests
# ---------------------------------------------------------------------------


class TestAkoshaIntegration:
    async def test_push_to_akosha_on_store(self):
        sb = AsyncMock()
        memory = CoordinationMemory(
            session_buddy_client=sb,
            akosha_url="http://localhost:8682/mcp",
        )
        mock_call = AsyncMock(
            side_effect=[
                _call_tool_result({"embedding": [0.1] * 384}),
                _call_tool_result({"status": "stored"}),
            ]
        )
        with patch.object(memory._mcp, "call_tool", new=mock_call):
            await memory._store_memory("test content", {"key": "val"})
        assert mock_call.await_count == 2
        first_args, first_kwargs = mock_call.await_args_list[0]
        # The production code calls ``call_tool(name, arguments)``
        # positionally; both ``args`` and ``kwargs`` carry the same data
        # depending on how the helper forwards them.
        first_name = first_args[0] if first_args else first_kwargs.get("name")
        first_arguments = (
            first_args[1] if len(first_args) > 1 else first_kwargs.get("arguments", {})
        )
        assert first_name == "akosha_generate_embedding"
        assert first_arguments == {"text": "test content"}
        second_args, second_kwargs = mock_call.await_args_list[1]
        name = second_args[0] if second_args else second_kwargs.get("name")
        arguments = (
            second_args[1]
            if len(second_args) > 1
            else second_kwargs.get("arguments", {})
        )
        assert name == "akosha_store_memory"
        assert str(arguments["memory_id"]).startswith("mahavishnu_coordination:")
        assert arguments["text"] == "test content"
        assert arguments["embedding"] == [0.1] * 384
        assert arguments["metadata"] == {"key": "val", "source": "mahavishnu"}
        assert "content" not in arguments
        assert "collection" not in arguments

    async def test_akosha_push_degrades_on_connect_error(self):
        sb = AsyncMock()
        memory = CoordinationMemory(
            session_buddy_client=sb,
            akosha_url="http://localhost:8682/mcp",
        )
        # ``MCPServerError`` is what ``CommonMCPClient.call_tool`` raises
        # on transport / 5xx failures — matches the production code's
        # ``except MCPServerError`` branch in ``_push_to_akosha``.
        from mcp_common.exceptions import MCPServerError

        mock_call = AsyncMock(side_effect=MCPServerError("refused"))
        with patch.object(memory._mcp, "call_tool", new=mock_call):
            # Should not raise — the method logs and returns.
            await memory._push_to_akosha("content", {})
        mock_call.assert_awaited_once()

    async def test_akosha_push_skipped_when_no_url(self):
        sb = AsyncMock()
        memory = CoordinationMemory(session_buddy_client=sb, akosha_url=None)
        # No ``_mcp`` is constructed when ``akosha_url`` is None, so no
        # patch is applied and no call is issued.
        await memory._push_to_akosha("content", {})

    async def test_search_semantic_returns_results(self):
        memory = CoordinationMemory(akosha_url="http://localhost:8682/mcp")
        mock_call = AsyncMock(
            return_value=_call_tool_result({"results": [{"id": "r1", "score": 0.9}]})
        )
        with patch.object(memory._mcp, "call_tool", new=mock_call):
            results = await memory.search_semantic("test query")
        assert len(results) == 1
        assert results[0]["id"] == "r1"
        # Confirm the right tool name + args flowed through.
        mock_call.assert_awaited_once()
        args, kwargs = mock_call.await_args
        name = args[0] if args else kwargs.get("name")
        arguments = args[1] if len(args) > 1 else kwargs.get("arguments", {})
        assert name == "akosha_search_all_systems"
        assert arguments["query"] == "test query"

    async def test_search_semantic_returns_empty_on_error(self):
        from mcp_common.exceptions import MCPServerError

        memory = CoordinationMemory(akosha_url="http://localhost:8682/mcp")
        mock_call = AsyncMock(side_effect=MCPServerError("refused"))
        with patch.object(memory._mcp, "call_tool", new=mock_call):
            results = await memory.search_semantic("test query")
        assert results == []

    async def test_search_semantic_returns_empty_when_no_url(self):
        memory = CoordinationMemory(akosha_url=None)
        results = await memory.search_semantic("test query")
        assert results == []

    async def test_close_releases_http_client(self):
        from mcp_common.clients.common_mcp_client import CommonMCPClient

        memory = CoordinationMemory(akosha_url="http://localhost:8682/mcp")
        # The attribute is named ``_mcp`` after the ``CommonMCPClient``
        # wrapper it holds (NOT ``_http`` — that name was used in an
        # earlier draft of this test). The ``CommonMCPClient`` instance
        # owns the underlying ``httpx.AsyncClient`` and ``aclose()`` is
        # the seam ``close()`` invokes.
        assert memory._mcp is not None
        assert isinstance(memory._mcp, CommonMCPClient)
        mock_aclose = AsyncMock()
        with patch.object(memory._mcp, "aclose", new=mock_aclose):
            await memory.close()
        mock_aclose.assert_awaited_once()

    async def test_close_no_op_when_no_url(self):
        memory = CoordinationMemory(akosha_url=None)
        await memory.close()  # should not raise


# ---------------------------------------------------------------------------
# _run_command_safe tests
# ---------------------------------------------------------------------------


class TestRunCommandSafe:
    def test_simple_command(self):
        output = _run_command_safe("echo hello")
        assert "hello" in output

    def test_piped_command(self):
        output = _run_command_safe("echo hello world | grep hello")
        assert "hello" in output

    def test_failing_command_raises(self):
        import subprocess

        with pytest.raises(subprocess.CalledProcessError):
            _run_command_safe("false")
