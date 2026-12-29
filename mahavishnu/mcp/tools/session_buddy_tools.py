"""MCP tools for Session Buddy integration with authorization."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
import uuid

from mcp_common.auth.permissions import Permission as MCPPermission

from ...mcp.auth import require_mcp_auth
from ...messaging import MessagePriority

if TYPE_CHECKING:
    from ...core.permissions import RBACManager

_CHANNEL_SESSION_TOOL = "mcp__session-buddy__track_channel_session"
_CHANNEL_QUERY_TOOL = "mcp__session-buddy__get_channel_sessions"

_VALID_EVENT_TYPES = frozenset(
    {"channel_session_start", "channel_session_end", "channel_heartbeat"}
)
_VALID_SCOPES = frozenset({"conversation", "thread", "day"})


def _coerce_priority(value: str) -> MessagePriority:
    return MessagePriority(value.lower())


def register_session_buddy_tools(
    server, session_manager, mcp_client, rbac_manager: RBACManager | None = None
):
    """Register Session Buddy integration tools with the MCP server.

    Structural C901 suppression: FastMCP's ``@server.tool()`` decorator
    requires each tool function to be defined inline so it can introspect
    the function name and signature for the MCP tool schema. The 9 tools
    registered here are intentionally kept inline; the complexity is the
    cost of the FastMCP API contract, not bad code.
    """

    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=MCPPermission.READ,
        require_repo_param="project_path",
    )
    async def mahavishnu_index_code_graph(
        project_path: str, user_id: str | None = None
    ) -> dict[str, Any]:
        """Index codebase structure for better context in Session Buddy.

        Delegates to ``mahavishnu.core.code_index.indexer.index_repo``,
        which is the real cross-repo push path — it parses the repo,
        upserts the code graph to Session-Buddy via
        ``store_code_graph_from_mahavishnu``, and falls back to a local
        filesystem queue if Session-Buddy is unavailable.

        req: REQ-GREENBASE-005 — the deprecation WARNING is gone (this
        fleet keeps no deprecation policy), but the tool itself stays: it
        is the only MCP-exposed path to ``index_repo``, and ``code_index``
        is a Python package, not an MCP tool group. Deleting the tool
        would silently remove the capability from the MCP surface.
        """
        try:
            from ...core.code_index.indexer import index_repo as _index_repo

            # ``index_repo`` is sync (it acquires a RepoIndexLock, reads git,
            # parses files, pushes to Session-Buddy via httpx). Run it in a
            # worker thread so the MCP event loop is not blocked.
            work_item = await asyncio.to_thread(_index_repo, project_path, "manual")
            return {
                "status": "success",
                "result": work_item.model_dump(mode="json"),
            }
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {"status": "error", "error": f"Failed to index code graph: {e}"}

    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=MCPPermission.READ,
        require_repo_param="project_path",
    )
    async def mahavishnu_get_function_context(
        project_path: str, function_name: str, user_id: str | None = None
    ) -> dict[str, Any]:
        """Get caller/callee context for a function for Session Buddy."""
        try:
            from ...session_buddy.integration import SessionBuddyIntegration

            app = getattr(server, "app", None)
            if not app:
                return {
                    "status": "error",
                    "error": "App instance not available in server context",
                }

            integration = SessionBuddyIntegration(app)
            result = await integration.get_function_context(project_path, function_name)

            return {"status": "success", "result": result}
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {"status": "error", "error": f"Failed to get function context: {e}"}

    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=MCPPermission.READ,
        require_repo_param="project_path",
    )
    async def mahavishnu_find_related_code(
        project_path: str, file_path: str, user_id: str | None = None
    ) -> dict[str, Any]:
        """Find code related by imports/calls for Session Buddy."""
        try:
            from ...session_buddy.integration import SessionBuddyIntegration

            app = getattr(server, "app", None)
            if not app:
                return {
                    "status": "error",
                    "error": "App instance not available in server context",
                }

            integration = SessionBuddyIntegration(app)
            result = await integration.get_related_code(project_path, file_path)

            return {"status": "success", "result": result}
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {"status": "error", "error": f"Failed to find related code: {e}"}

    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=MCPPermission.READ,
        require_repo_param="project_path",
    )
    async def mahavishnu_index_documentation(
        project_path: str, user_id: str | None = None
    ) -> dict[str, Any]:
        """Extract docstrings and index for semantic search in Session Buddy."""
        try:
            from ...session_buddy.integration import SessionBuddyIntegration

            app = getattr(server, "app", None)
            if not app:
                return {
                    "status": "error",
                    "error": "App instance not available in server context",
                }

            integration = SessionBuddyIntegration(app)
            result = await integration.index_documentation(project_path)

            return {"status": "success", "result": result}
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {"status": "error", "error": f"Failed to index documentation: {e}"}

    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=MCPPermission.READ,
    )  # No repo permission needed for search
    async def mahavishnu_search_documentation(
        query: str, user_id: str | None = None
    ) -> dict[str, Any]:
        """Search through indexed documentation in Session Buddy."""
        try:
            from ...session_buddy.integration import SessionBuddyIntegration

            app = getattr(server, "app", None)
            if not app:
                return {
                    "status": "error",
                    "error": "App instance not available in server context",
                }

            integration = SessionBuddyIntegration(app)
            result = await integration.search_documentation(query)

            return {"status": "success", "result": result}
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {"status": "error", "error": f"Failed to search documentation: {e}"}

    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=MCPPermission.WRITE,
    )
    async def mahavishnu_send_project_message(
        from_project: str,
        to_project: str,
        subject: str,
        message: str,
        priority: str = "NORMAL",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Send message between projects for Session Buddy."""
        try:
            from ...session_buddy.integration import SessionBuddyIntegration

            app = getattr(server, "app", None)
            if not app:
                return {
                    "status": "error",
                    "error": "App instance not available in server context",
                }

            # Convert priority string to enum
            try:
                priority_enum = _coerce_priority(priority)
            except ValueError:
                return {
                    "status": "error",
                    "error": f"Invalid priority: {priority}. Valid values: {list(MessagePriority)}",
                }

            integration = SessionBuddyIntegration(app)
            result = await integration.send_project_message(
                from_project, to_project, subject, message, priority_enum
            )

            return {"status": "success", "result": result}
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {"status": "error", "error": f"Failed to send project message: {e}"}

    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=MCPPermission.READ,
    )
    async def mahavishnu_list_project_messages(
        project: str, user_id: str | None = None
    ) -> dict[str, Any]:
        """List messages for a project in Session Buddy."""
        try:
            from ...session_buddy.integration import SessionBuddyIntegration

            app = getattr(server, "app", None)
            if not app:
                return {
                    "status": "error",
                    "error": "App instance not available in server context",
                }

            integration = SessionBuddyIntegration(app)
            result = await integration.list_project_messages(project)

            return {"status": "success", "result": result}
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {"status": "error", "error": f"Failed to list project messages: {e}"}

    # req: REQ-PYAI-020 — renamed off the agent-session vocabulary: this
    # tracks messaging-channel presence (start / end / heartbeat), not an
    # agent session.
    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=MCPPermission.WRITE,
    )
    async def mahavishnu_track_channel_presence(
        event_type: str,
        channel_type: str,
        channel_id: str,
        sender_id: str,
        session_scope: str = "conversation",
        thread_id: str | None = None,
        component_name: str = "mahavishnu",
        workspace: str | None = None,
        platform: str | None = None,
        message_preview: str | None = None,
        message_count: int = 1,
        metadata: dict[str, Any] | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Track a messaging-channel presence event (start / end / heartbeat) in
        Session-Buddy.

        This is the IRC/Slack/Discord-style who-is-talking-in-which-channel
        tracker — not an agent session. Delegates to Session-Buddy's
        track_channel_session MCP tool. See
        docs/plans/session-buddy-multi-channel-spec.md for the full event schema.
        `user_id` is the principal the RBAC gate authorizes against (it is
        caller-supplied; the auth middleware may override it from session
        context). `sender_id` identifies the end user within the channel.
        """
        # Implements: REQ-MCPTD-002
        if event_type not in _VALID_EVENT_TYPES:
            return {
                "status": "error",
                "error": f"Invalid event_type {event_type!r}. Must be one of {sorted(_VALID_EVENT_TYPES)}",
            }
        if session_scope not in _VALID_SCOPES:
            return {
                "status": "error",
                "error": f"Invalid session_scope {session_scope!r}. Must be one of {sorted(_VALID_SCOPES)}",
            }

        payload: dict[str, Any] = {
            "event_version": "2.0",
            "event_id": str(uuid.uuid4()),
            "event_type": event_type,
            "channel_type": channel_type,
            "channel_id": channel_id,
            "sender_id": sender_id,
            "session_scope": session_scope,
            "component_name": component_name,
            "timestamp": datetime.now(UTC).isoformat(),
            "message_count": message_count,
            "metadata": metadata or {},
        }
        if thread_id is not None:
            payload["thread_id"] = thread_id
        if workspace is not None:
            payload["workspace"] = workspace
        if platform is not None:
            payload["platform"] = platform
        if message_preview is not None:
            payload["message_preview"] = message_preview[:200]

        try:
            result = await mcp_client.call_tool(_CHANNEL_SESSION_TOOL, payload)
            return {
                "status": "success",
                "event_id": payload["event_id"],
                "result": result,
            }
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {
                "status": "error",
                "error": f"Session-Buddy call failed: {e}",
                "event_id": payload["event_id"],
            }

    # req: REQ-PYAI-020 — renamed off the agent-session vocabulary; see the
    # track tool above.
    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=MCPPermission.READ,
    )
    async def mahavishnu_get_channel_presence(
        channel_type: str | None = None,
        channel_id: str | None = None,
        sender_id: str | None = None,
        session_scope: str | None = None,
        limit: int = 20,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Query recent messaging-channel presence tracked in Session-Buddy.

        Returns the multi-channel messaging tracker's records (start / end /
        heartbeat events, scoped to conversation, thread or day) — not agent
        sessions. All filter parameters are optional — omit to retrieve all
        records. `user_id` is the principal the RBAC gate authorizes against
        (it is caller-supplied; the auth middleware may override it from session
        context). `sender_id` identifies the end user within the channel.
        """
        # Implements: REQ-MCPTD-002
        if limit < 1 or limit > 200:
            return {"status": "error", "error": "limit must be between 1 and 200"}

        query: dict[str, Any] = {"limit": limit}
        if channel_type is not None:
            query["channel_type"] = channel_type
        if channel_id is not None:
            query["channel_id"] = channel_id
        if sender_id is not None:
            query["sender_id"] = sender_id
        if session_scope is not None:
            if session_scope not in _VALID_SCOPES:
                return {
                    "status": "error",
                    "error": f"Invalid session_scope {session_scope!r}. Must be one of {sorted(_VALID_SCOPES)}",
                }
            query["session_scope"] = session_scope

        try:
            result = await mcp_client.call_tool(_CHANNEL_QUERY_TOOL, query)
            return {"status": "success", "result": result}
        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {"status": "error", "error": f"Session-Buddy query failed: {e}"}

    print(
        "✅ Registered 9 Session Buddy integration tools with MCP server (with authorization)"
    )
