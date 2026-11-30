"""A narrow session-buddy MCP client for the task system's back-link.

Two components need to talk to session-buddy over MCP for the task
system, and neither needs the rest of its 200+ tools:

* ``mahavishnu_tasks_handoff_to_workflow`` reads the task
  (``session_buddy_tasks_get``) and binds the workflow to it
  (``session_buddy_tasks_link_workflow``).
* ``task_orphan_sweeper`` reads the task and re-links it after a failed
  binding.

``BodaiComponentMCPClient`` already speaks streamable HTTP MCP against
any Bodai component. This module adapts it to the duck-type the task
tools expect, and unwraps FastMCP's ``CallToolResult`` envelope into
the plain dict the callers want.

The envelope matters: FastMCP returns a ``CallToolResult`` whose
payload lives under ``structured_content["result"]`` (and, for older
clients, in ``content[0].text`` as a JSON string). The task tools
index the payload directly (``task.get("content", "")``), so an
unwrapped dict is required — handing them the raw envelope would make
every task look empty.

The WIRE NAME matters just as much. session-buddy serves every tool
under a ``session_buddy_`` prefix: the live server serves 226 tools and
NEITHER ``tasks_get`` NOR ``tasks_link_workflow`` is among them. A name
the server does not serve comes back as a transport-level ERROR result
whose text is not JSON, so it unwraps to ``{}`` — indistinguishable
from "the task does not exist", and from "this task has no content".
Two guards close that: the name is checked against
:data:`_SESSION_BUDDY_TASK_TOOLS` BEFORE the call (offline, no
round-trip), and the server's error flag is checked AFTER the call (the
result is already in hand, so that costs no extra round-trip).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from mahavishnu.mcp.bodai_component_client import BodaiComponentMCPClient

logger = logging.getLogger(__name__)


#: The session-buddy task tools this adapter may call, by their WIRE
#: names.
#:
#: session-buddy prefixes every tool with ``session_buddy_``: the live
#: server serves ``session_buddy_tasks_get``,
#: ``session_buddy_tasks_link_workflow``, ``session_buddy_tasks_complete``
#: and ``session_buddy_tasks_update``, and no bare spelling of any of
#: them.
#:
#: This is the adapter's whole surface, so it doubles as its allowlist.
#: A name outside it is refused BEFORE any network call, which is what
#: makes the "bare name" defect impossible to reintroduce silently.
_SESSION_BUDDY_TASK_TOOLS: frozenset[str] = frozenset(
    {
        "session_buddy_tasks_get",
        "session_buddy_tasks_link_workflow",
        "session_buddy_tasks_complete",
        "session_buddy_tasks_update",
    }
)


class SessionBuddyToolError(RuntimeError):
    """A session-buddy task tool call failed BELOW the payload level.

    Raised instead of returning an empty dict, so a caller can never
    mistake a failed call for "the task does not exist" — or for "the
    task has no content", which is how the empty dict used to read.
    """


class UnknownSessionBuddyToolError(SessionBuddyToolError):
    """The requested tool name is not one this adapter may call.

    Raised offline, before the request is sent: the name is not in
    :data:`_SESSION_BUDDY_TASK_TOOLS`, so the server would refuse it
    anyway.
    """


#: Sentinel for "this attribute is not present", so a present-but-None
#: attribute is not confused with an absent one when reading the
#: MCP SDK's two spellings of the same field.
_MISSING = object()


def _result_is_error(raw: Any) -> bool:
    """Whether a tool result carries a transport-level error.

    MCP SDK v2 renamed ``isError`` to ``is_error``. Both spellings are
    read, the current one first, so the deprecated alias is never
    touched on a current SDK (and never warns).
    """
    for attr in ("is_error", "isError"):
        flag = getattr(raw, attr, None)
        if flag is not None:
            return bool(flag)
    return False


def _result_error_text(raw: Any) -> str:
    """The server's error text for a failed tool result.

    session-buddy reports an unknown tool as the plain text
    ``Unknown tool: 'tasks_get'`` — not JSON, which is why the unwrap
    used to swallow it.
    """
    content = getattr(raw, "content", None)
    if isinstance(content, list) and content:
        text = getattr(content[0], "text", None)
        if isinstance(text, str) and text:
            return text
    return "no error text"


def _unwrap_tool_result(raw: Any) -> dict[str, Any]:
    """Return the payload dict from a FastMCP tool result.

    Handles the three shapes seen in the fleet: a plain dict, a
    ``CallToolResult`` with structured content, and a ``CallToolResult``
    with only ``content`` (JSON in the first text block). MCP SDK v2
    renamed ``structuredContent`` to ``structured_content``; both are
    read, the current one first.

    Anything unrecognised is returned as ``{}`` rather than raised. A
    FAILED call is caught earlier, by :func:`_result_is_error`, so the
    ``{}`` here means "the server answered successfully with something
    this adapter cannot read" — not "the tool does not exist".
    """
    if isinstance(raw, dict):
        return raw

    structured = getattr(raw, "structured_content", _MISSING)
    if structured is _MISSING:
        structured = getattr(raw, "structuredContent", None)
    if isinstance(structured, dict):
        inner = structured.get("result")
        if isinstance(inner, dict):
            return inner
        return structured

    content = getattr(raw, "content", None)
    if isinstance(content, list) and content:
        text = getattr(content[0], "text", None)
        if isinstance(text, str):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                logger.warning("session-buddy tool result was not JSON")
                return {}
            if isinstance(parsed, dict):
                return parsed

    return {}


class SessionBuddyTaskClient:
    """The task system's narrow view of session-buddy over MCP.

    Args:
        base_url: The session-buddy MCP endpoint (e.g.
            ``http://localhost:8678/mcp``).
        timeout: Per-call timeout in seconds.
        token: Optional bearer token, forwarded when session-buddy's
            auth gate is on.
    """

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 30.0,
        token: str | None = None,
    ) -> None:
        self._client = BodaiComponentMCPClient(
            base_url, timeout=timeout, token=token
        )  # req: REQ-TASKLINK-008

    @property
    def base_url(self) -> str:
        """The session-buddy MCP endpoint this client talks to."""
        return self._client.base_url

    async def tasks_get(self, task_id: str) -> dict[str, Any]:
        """Fetch a task by id. Returns the task envelope as a dict.

        A missing or invisible task comes back as the server's
        ``not_found`` error envelope — the caller decides what that
        means. This method does not raise for that case: the server
        answered, and the answer says the task is not there.

        A FAILED call — a tool the server does not serve, a rejected
        argument — raises :class:`SessionBuddyToolError` instead.
        """
        return await self._call("session_buddy_tasks_get", {"task_id": task_id})

    async def tasks_link_workflow(
        self, task_id: str, workflow_id: str
    ) -> dict[str, Any]:
        """Bind a workflow to a task through the typed link channel.

        This is the only channel that writes ``Task.workflow_id``. The
        generic ``tasks_update`` metadata bag cannot reach the field.

        Implements: REQ-008, REQ-001
        """
        return await self._call(
            "session_buddy_tasks_link_workflow",
            {"task_id": task_id, "workflow_id": workflow_id},
        )

    async def tasks_complete(
        self, task_id: str, result_notes: str | None = None
    ) -> dict[str, Any]:
        """Close a task with its outcome. Server-sets completed_by.

        The outcome goes in ``result_notes`` and nowhere else: the
        ``metadata`` bag is not a write-back channel.
        """
        return await self._call(
            "session_buddy_tasks_complete",
            {"task_id": task_id, "result_notes": result_notes},
        )

    async def tasks_update(
        self, task_id: str, request: dict[str, Any]
    ) -> dict[str, Any]:
        """Apply a bounded update. The metadata bag REPLACES, so omit it.

        ``request`` is the update envelope (``status``, ``result_notes``
        and friends). It must NOT carry ``metadata``: session-buddy
        replaces the task's whole metadata bag with whatever arrives
        here, so writing an outcome through it would erase the task's
        own metadata.
        """
        return await self._call(
            "session_buddy_tasks_update",
            {"task_id": task_id, "request": request},
        )

    async def _call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call one session-buddy task tool and return its payload.

        Two guards, and neither costs a round-trip beyond the call
        itself:

        * the tool name is checked against
          :data:`_SESSION_BUDDY_TASK_TOOLS` BEFORE the request is sent,
          so a bare name is refused offline;
        * the server's error flag is checked AFTER the response arrives
          (the result is already in hand), so a name the server has
          since renamed fails loudly instead of unwrapping to an empty
          dict that reads as "no task".
        """
        if tool not in _SESSION_BUDDY_TASK_TOOLS:
            raise UnknownSessionBuddyToolError(
                f"session-buddy does not serve the tool {tool!r} — its "
                f"task tools carry the 'session_buddy_' prefix; allowed "
                f"names: {sorted(_SESSION_BUDDY_TASK_TOOLS)}"
            )
        raw = await self._client.call_tool(tool, arguments)
        if _result_is_error(raw):
            raise SessionBuddyToolError(
                f"session-buddy refused the call to {tool!r}: {_result_error_text(raw)}"
            )
        return _unwrap_tool_result(raw)

    async def aclose(self) -> None:
        """Close the underlying MCP session.

        The client holds a persistent session; without this the
        connection outlives the server that opened it.
        """
        await self._client.aclose()


__all__ = [
    "SessionBuddyTaskClient",
    "SessionBuddyToolError",
    "UnknownSessionBuddyToolError",
    "_unwrap_tool_result",
    "get_session_buddy_task_client",
]


#: The process-wide client. ``SessionBuddyTaskClient`` holds a persistent
#: MCP session, so one per process is the right cardinality — creating
#: one per call would open a connection per call.
_TASK_CLIENT: SessionBuddyTaskClient | None = None


def get_session_buddy_task_client() -> SessionBuddyTaskClient:
    """Return the process-wide session-buddy task client.

    The endpoint comes from ``pools.session_buddy_url`` in
    ``MahavishnuSettings`` — the same setting the delegated pools use, so
    the task system and the pool router cannot drift onto different
    session-buddy instances.
    """
    global _TASK_CLIENT
    if _TASK_CLIENT is None:
        from mahavishnu.core.config import MahavishnuSettings

        settings = MahavishnuSettings()
        _TASK_CLIENT = SessionBuddyTaskClient(settings.pools.session_buddy_url)
    return _TASK_CLIENT
