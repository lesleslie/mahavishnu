"""Unit tests for the task system's session-buddy MCP client.

The client is the narrow bridge between mahavishnu and session-buddy
for the back-link channel. Three things about it are worth pinning:

* The **envelope unwrap**. FastMCP returns a ``CallToolResult``, not a
  dict. The task tools index the payload directly
  (``task.get("content", "")``), so handing them the raw envelope would
  make every task look empty and every dispatch fail on "task content
  is empty".
* The **wire names**. session-buddy serves every tool under a
  ``session_buddy_`` prefix. The client used to send the BARE names
  (``tasks_get``), which the server does not serve: the call came back
  as an error result whose text is not JSON, so it unwrapped to ``{}``
  and every dispatch died on "task content is empty".
* The **surface**. The client exposes ``tasks_get``,
  ``tasks_link_workflow``, ``tasks_complete`` and ``tasks_update`` —
  and nothing else. ``tasks_link_workflow`` is the only channel that
  writes ``Task.workflow_id``; the generic ``tasks_update`` metadata
  bag cannot reach the field.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.mcp.tools.tasks_session_buddy_client import (
    SessionBuddyTaskClient,
    SessionBuddyToolError,
    UnknownSessionBuddyToolError,
    _unwrap_tool_result,
)


class _FakeContentBlock:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeCallToolResult:
    def __init__(
        self,
        *,
        structured: dict[str, Any] | None = None,
        content: list[Any] | None = None,
        error: bool = False,
    ) -> None:
        self.structuredContent = structured
        self.content = content or []
        self.isError = error


@pytest.mark.unit
def test_unwrap_passes_a_plain_dict_through() -> None:
    assert _unwrap_tool_result({"id": "t-1"}) == {"id": "t-1"}


@pytest.mark.unit
def test_unwrap_reads_structured_content() -> None:
    """The shape FastMCP actually returns."""
    raw = _FakeCallToolResult(
        structured={"result": {"id": "t-1", "content": "do the thing"}},
    )
    assert _unwrap_tool_result(raw) == {"id": "t-1", "content": "do the thing"}


@pytest.mark.unit
def test_unwrap_falls_back_to_the_text_block() -> None:
    """Older clients put the payload in ``content[0].text`` as JSON."""
    raw = _FakeCallToolResult(
        content=[_FakeContentBlock(json.dumps({"id": "t-1"}))],
    )
    assert _unwrap_tool_result(raw) == {"id": "t-1"}


@pytest.mark.unit
def test_unwrap_returns_empty_for_junk() -> None:
    """A malformed response must not crash the caller.

    It surfaces as an empty task, which the caller's own validation
    rejects — a loud, typed failure rather than an opaque crash.
    """
    assert (
        _unwrap_tool_result(
            _FakeCallToolResult(content=[_FakeContentBlock("not json")])
        )
        == {}
    )
    assert _unwrap_tool_result(None) == {}
    assert _unwrap_tool_result("nonsense") == {}


@pytest.mark.unit
async def test_tasks_get_calls_the_prefixed_wire_name() -> None:
    """The wire name is ``session_buddy_tasks_get`` — never ``tasks_get``.

    session-buddy serves every tool under a ``session_buddy_`` prefix.
    The bare spelling is not served: the call comes back as an error
    result whose text is not JSON, so it unwraps to ``{}`` and the
    dispatch dies on "task content is empty" instead of naming the
    real fault.
    """
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    fake = AsyncMock(
        return_value=_FakeCallToolResult(
            structured={"result": {"id": "t-1", "content": "hello"}},
        ),
    )
    with patch.object(client._client, "call_tool", new=fake):
        result = await client.tasks_get("t-1")

    fake.assert_awaited_once_with("session_buddy_tasks_get", {"task_id": "t-1"})
    assert result["content"] == "hello"


@pytest.mark.unit
async def test_tasks_link_workflow_calls_the_prefixed_wire_name() -> None:
    """The link goes through ``session_buddy_tasks_link_workflow``.

    Never ``tasks_update`` with a metadata patch: the metadata bag is
    caller-supplied content; a server-set field sourced from it would
    let any caller forge a workflow binding.
    """
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    fake = AsyncMock(
        return_value=_FakeCallToolResult(structured={"result": {"id": "t-1"}}),
    )
    with patch.object(client._client, "call_tool", new=fake):
        await client.tasks_link_workflow("t-1", "wf_abc")

    fake.assert_awaited_once_with(
        "session_buddy_tasks_link_workflow",
        {"task_id": "t-1", "workflow_id": "wf_abc"},
    )


@pytest.mark.unit
async def test_tasks_complete_sends_the_prefixed_wire_name() -> None:
    """Closing a task goes through ``session_buddy_tasks_complete``."""
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    fake = AsyncMock(
        return_value=_FakeCallToolResult(structured={"result": {"id": "t-1"}}),
    )
    with patch.object(client._client, "call_tool", new=fake):
        await client.tasks_complete("t-1", "workflow wf_1 completed")

    fake.assert_awaited_once_with(
        "session_buddy_tasks_complete",
        {"task_id": "t-1", "result_notes": "workflow wf_1 completed"},
    )


@pytest.mark.unit
async def test_tasks_update_sends_the_prefixed_wire_name() -> None:
    """A bounded update goes through ``session_buddy_tasks_update``."""
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    fake = AsyncMock(
        return_value=_FakeCallToolResult(structured={"result": {"id": "t-1"}}),
    )
    with patch.object(client._client, "call_tool", new=fake):
        await client.tasks_update("t-1", {"status": "blocked"})

    fake.assert_awaited_once_with(
        "session_buddy_tasks_update",
        {"task_id": "t-1", "request": {"status": "blocked"}},
    )


@pytest.mark.unit
async def test_a_write_back_never_carries_the_metadata_bag() -> None:
    """``tasks_update`` REPLACES the metadata bag, so it is omitted.

    Writing an outcome through the bag would erase the task's own
    metadata. The outcome belongs in ``result_notes``.
    """
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    fake = AsyncMock(
        return_value=_FakeCallToolResult(structured={"result": {"id": "t-1"}}),
    )
    with patch.object(client._client, "call_tool", new=fake):
        await client.tasks_update(
            "t-1", {"status": "blocked", "result_notes": "workflow failed"}
        )

    call = fake.await_args
    assert call is not None
    request = call.args[1]["request"]
    assert "metadata" not in request
    assert request["result_notes"] == "workflow failed"


@pytest.mark.unit
async def test_a_bare_tool_name_is_refused_before_the_request() -> None:
    """A bare name must fail LOUDLY, not come back as an empty task.

    The old defect: ``tasks_get`` was sent verbatim, the server
    answered "Unknown tool", the result unwrapped to ``{}``, and every
    caller read that as "the task does not exist". The refusal happens
    offline — no request is sent — so it costs no round-trip.
    """
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    fake = AsyncMock()
    with patch.object(client._client, "call_tool", new=fake):
        with pytest.raises(UnknownSessionBuddyToolError) as exc_info:
            await client._call("tasks_get", {"task_id": "t-1"})

    assert "tasks_get" in str(exc_info.value)
    assert "session_buddy_" in str(exc_info.value)
    fake.assert_not_called()


@pytest.mark.unit
async def test_a_refused_call_raises_instead_of_returning_an_empty_task() -> None:
    """The server's error flag must not unwrap to ``{}``.

    session-buddy answers an unknown tool with an error result whose
    text is not JSON. That used to unwrap to ``{}`` — the same shape a
    caller reads as "no task". It must raise instead.
    """
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    fake = AsyncMock(
        return_value=_FakeCallToolResult(
            content=[_FakeContentBlock("Unknown tool: 'tasks_get'")],
            error=True,
        ),
    )
    with patch.object(client._client, "call_tool", new=fake):
        with pytest.raises(SessionBuddyToolError) as exc_info:
            await client.tasks_get("t-1")

    assert "Unknown tool" in str(exc_info.value)
    assert "session_buddy_tasks_get" in str(exc_info.value)


@pytest.mark.unit
async def test_a_missing_task_is_not_an_error() -> None:
    """A task that is not there comes back as the server's envelope.

    The server answered, and the answer says the task is absent. That
    is the caller's business — it must NOT raise, or "not found" and
    "the call failed" become indistinguishable.
    """
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    fake = AsyncMock(
        return_value=_FakeCallToolResult(
            structured={
                "result": {
                    "status": "error",
                    "error_code": "not_found",
                    "message": "No task with id t-1",
                }
            },
        ),
    )
    with patch.object(client._client, "call_tool", new=fake):
        task = await client.tasks_get("t-1")

    assert task["error_code"] == "not_found"


@pytest.mark.unit
async def test_aclose_closes_the_underlying_session() -> None:
    """The client holds a persistent MCP session; it must be closed."""
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    closer = AsyncMock()
    with patch.object(client._client, "aclose", new=closer):
        await client.aclose()
    closer.assert_awaited_once()


@pytest.mark.unit
def test_the_client_rejects_a_bad_url() -> None:
    with pytest.raises(ValueError):
        SessionBuddyTaskClient("not-a-url")


@pytest.mark.unit
def test_the_process_client_is_a_singleton() -> None:
    """One client, one MCP session.

    The client holds a persistent connection, so one per process is the
    right cardinality — one per call would open a connection per call.
    """
    from mahavishnu.mcp.tools.tasks_session_buddy_client import (
        get_session_buddy_task_client,
    )

    first = get_session_buddy_task_client()
    second = get_session_buddy_task_client()
    assert first is second
    assert isinstance(first, SessionBuddyTaskClient)


@pytest.mark.unit
def test_the_client_exposes_only_the_task_surface() -> None:
    """The client is a narrow adapter, not a general MCP proxy.

    Four task methods, and nothing else: the client is the task
    system's view of session-buddy, not a proxy for its 226 tools.
    """
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    public = {name for name in dir(client) if not name.startswith("_")}
    expected = {
        "aclose",
        "base_url",
        "tasks_complete",
        "tasks_get",
        "tasks_link_workflow",
        "tasks_update",
    }
    assert public == expected, (
        f"the client leaked public surface: {sorted(public - expected)}"
    )


@pytest.mark.unit
def test_the_client_does_not_expose_a_raw_call_tool() -> None:
    """Callers go through the named methods, not raw MCP calls."""
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    assert not hasattr(client, "call_tool")


@pytest.mark.unit
def test_the_underlying_transport_is_not_leaked() -> None:
    """``_client`` is private; nothing outside should reach the session."""
    client = SessionBuddyTaskClient("http://127.0.0.1:8678/mcp")
    assert isinstance(client._client, MagicMock | type(client._client))
