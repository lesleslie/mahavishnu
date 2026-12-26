"""Tests for session/checkpoint.py — SessionBuddy write-forward sink."""

from unittest.mock import AsyncMock, MagicMock, patch

import httpx2 as httpx
from mcp_common.exceptions import MCPServerError

from mahavishnu.session.checkpoint import SessionBuddy
from tests.unit._httpx_test_helpers import (
    make_response_handler,
    patch_async_client,
)


def _mock_config(enabled=True, session_buddy_url="http://localhost:8678/mcp"):
    config = MagicMock()
    config.session.enabled = enabled
    config.session.checkpoint_interval = 60
    config.pools.session_buddy_url = session_buddy_url
    return config


_TOOLS_URL = "http://localhost:8678/mcp/tools/call"
_HEALTH_URL = "http://localhost:8678/health"

_SUCCESS_RESPONSE = {
    "result": "✅ Conversation checkpoint stored successfully!\n📝 Conversation ID: abc-123"
}

# Patch target for raw-httpx paths (is_healthy uses module-level httpx after
# the import was promoted to module scope — see mahavishnu/session/checkpoint.py).
_TARGET = "mahavishnu.session.checkpoint"


class TestSessionBuddyInit:
    def test_enabled_init(self):
        sb = SessionBuddy(_mock_config(enabled=True))
        assert sb.enabled is True
        assert sb.checkpoint_interval == 60

    def test_disabled_init(self):
        sb = SessionBuddy(_mock_config(enabled=False))
        assert sb.enabled is False


class TestCreateCheckpoint:
    async def test_disabled_returns_prefixed_id(self):
        sb = SessionBuddy(_mock_config(enabled=False))
        result = await sb.create_checkpoint("sess-1", {})
        assert result.startswith("checkpoint_disabled_sess-1")

    async def test_enabled_returns_uuid(self):
        sb = SessionBuddy(_mock_config())
        with patch.object(
            sb._mcp, "call_tool", AsyncMock(return_value=_SUCCESS_RESPONSE)
        ):
            checkpoint_id = await sb.create_checkpoint("sess-1", {})
        # UUID format: 8-4-4-4-12
        assert len(checkpoint_id) == 36
        assert checkpoint_id.count("-") == 4

    async def test_calls_store_conversation_checkpoint(self):
        captured: dict = {}

        async def capture(name, arguments, **_kwargs):
            captured["name"] = name
            captured["arguments"] = arguments
            return _SUCCESS_RESPONSE

        sb = SessionBuddy(_mock_config())
        with patch.object(sb._mcp, "call_tool", side_effect=capture):
            await sb.create_checkpoint("sess-1", {})
        assert captured["name"] == "store_conversation_checkpoint"
        assert captured["arguments"]["checkpoint_type"] == "workflow"

    async def test_degraded_on_http_error_still_returns_uuid(self):
        sb = SessionBuddy(_mock_config())
        with patch.object(
            sb._mcp,
            "call_tool",
            AsyncMock(side_effect=MCPServerError("500 server error")),
        ):
            checkpoint_id = await sb.create_checkpoint("sess-1", {})
        assert len(checkpoint_id) == 36

    async def test_degraded_on_connect_error_still_returns_uuid(self):
        # CommonMCPClient surfaces connection failures as MCPServerError — exercise
        # that degraded path; create_checkpoint must still return a local UUID.
        sb = SessionBuddy(_mock_config())
        with patch.object(
            sb._mcp,
            "call_tool",
            AsyncMock(side_effect=MCPServerError("connect refused")),
        ):
            checkpoint_id = await sb.create_checkpoint("sess-1", {})
        assert len(checkpoint_id) == 36

    async def test_forwards_workflow_identity(self):
        captured: dict = {}

        async def capture(name, arguments, **_kwargs):
            captured["arguments"] = arguments
            return _SUCCESS_RESPONSE

        state = {
            "task": {"id": "task-1"},
            "adapter": "prefect",
            "repos": ["/repo/a"],
            "status": "started",
        }
        sb = SessionBuddy(_mock_config())
        with patch.object(sb._mcp, "call_tool", side_effect=capture):
            await sb.create_checkpoint(
                "sess-1", state, workflow_id="wf_12345678_pool_dispatch"
            )
        assert captured["arguments"]["workflow_id"] == "wf_12345678_pool_dispatch"
        assert captured["arguments"]["workflow_state"] == state

    async def test_passes_quality_score_when_present(self):
        captured: dict = {}

        async def capture(name, arguments, **_kwargs):
            captured["arguments"] = arguments
            return _SUCCESS_RESPONSE

        sb = SessionBuddy(_mock_config())
        with patch.object(sb._mcp, "call_tool", side_effect=capture):
            await sb.create_checkpoint("sess-1", {"quality_score": 85})
        assert captured["arguments"]["quality_score"] == 85


class TestUpdateCheckpoint:
    async def test_disabled_returns_true(self):
        sb = SessionBuddy(_mock_config(enabled=False))
        assert await sb.update_checkpoint("ckpt-1", "running") is True

    async def test_non_terminal_does_not_call_service(self):
        sb = SessionBuddy(_mock_config())
        mock_call = AsyncMock(return_value=_SUCCESS_RESPONSE)
        with patch.object(sb._mcp, "call_tool", mock_call):
            result = await sb.update_checkpoint("ckpt-1", "running")
        assert result is True
        assert mock_call.call_count == 0

    async def test_terminal_completed_calls_service(self):
        sb = SessionBuddy(_mock_config())
        mock_call = AsyncMock(return_value=_SUCCESS_RESPONSE)
        with patch.object(sb._mcp, "call_tool", mock_call):
            result = await sb.update_checkpoint("ckpt-1", "completed")
        assert result is True
        assert mock_call.call_count == 1

    async def test_terminal_failed_calls_service(self):
        sb = SessionBuddy(_mock_config())
        mock_call = AsyncMock(return_value=_SUCCESS_RESPONSE)
        with patch.object(sb._mcp, "call_tool", mock_call):
            result = await sb.update_checkpoint("ckpt-1", "failed")
        assert result is True
        assert mock_call.call_count == 1

    async def test_terminal_forwards_workflow_identity(self):
        captured: dict = {}

        async def capture(name, arguments, **_kwargs):
            captured["arguments"] = arguments
            return _SUCCESS_RESPONSE

        state = {"status": "completed", "adapter": "prefect"}
        sb = SessionBuddy(_mock_config())
        with patch.object(sb._mcp, "call_tool", side_effect=capture):
            result = await sb.update_checkpoint(
                "ckpt-1",
                "completed",
                result={"quality_score": 90},
                workflow_id="wf_12345678_pool_dispatch",
                workflow_state=state,
            )
        assert result is True
        assert captured["arguments"]["checkpoint_type"] == "workflow_completed"
        assert captured["arguments"]["quality_score"] == 90
        assert captured["arguments"]["workflow_id"] == "wf_12345678_pool_dispatch"
        assert captured["arguments"]["workflow_state"] == state

    async def test_degraded_returns_false(self):
        sb = SessionBuddy(_mock_config())
        with patch.object(
            sb._mcp,
            "call_tool",
            AsyncMock(side_effect=MCPServerError("connect refused")),
        ):
            result = await sb.update_checkpoint("ckpt-1", "completed")
        assert result is False


class TestGetCheckpoint:
    async def test_always_returns_none(self):
        sb = SessionBuddy(_mock_config())
        assert await sb.get_checkpoint("any-id") is None

    async def test_disabled_also_returns_none(self):
        sb = SessionBuddy(_mock_config(enabled=False))
        assert await sb.get_checkpoint("any-id") is None


class TestRestoreFromCheckpoint:
    async def test_always_returns_none(self):
        sb = SessionBuddy(_mock_config())
        assert await sb.restore_from_checkpoint("any-id") is None


class TestCleanupCheckpoint:
    async def test_always_returns_true(self):
        sb = SessionBuddy(_mock_config())
        assert await sb.cleanup_checkpoint("any-id") is True

    async def test_disabled_also_returns_true(self):
        sb = SessionBuddy(_mock_config(enabled=False))
        assert await sb.cleanup_checkpoint("any-id") is True


class TestIsHealthy:
    async def test_healthy_when_200(self):
        handler = make_response_handler(httpx.Response(200))
        with patch_async_client(handler, _TARGET):
            sb = SessionBuddy(_mock_config())
            assert await sb.is_healthy() is True

    async def test_unhealthy_when_500(self):
        handler = make_response_handler(httpx.Response(500))
        with patch_async_client(handler, _TARGET):
            sb = SessionBuddy(_mock_config())
            assert await sb.is_healthy() is False

    async def test_unhealthy_on_connect_error(self):
        def fail_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        with patch_async_client(fail_handler, _TARGET):
            sb = SessionBuddy(_mock_config())
            assert await sb.is_healthy() is False
