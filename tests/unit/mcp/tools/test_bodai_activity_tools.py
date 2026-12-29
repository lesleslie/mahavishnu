"""Verify the ``mahavishnu_get_bodai_status`` MCP tool.

The capability this tool exposes used to exist only as a ninety-line Python
program embedded in ``.claude/commands/bodai-status.md`` — unreachable by any
MCP client. The bus read now lives in Python and the command is retired.

The contract these tests pin:

* The bus read groups envelopes by source and returns structured data.
* An **empty** bus and an **unreachable** bus are different states, and
  neither is an error — the old command's contract was "no events yet",
  not a failure.
* The tool is fail-closed on the ``@require_mcp_auth`` gate.
"""

from __future__ import annotations

import inspect
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from fastmcp import FastMCP
import pytest

from mahavishnu.core.events.bodai_subscriber import ReverseReadResult
from mahavishnu.core.permissions import Permission
from mahavishnu.mcp.tools import bodai_activity_tools
from mahavishnu.mcp.tools.bodai_activity_tools import register_bodai_activity_tools

pytestmark = pytest.mark.unit

_EXPECTED_TOOLS = {"mahavishnu_get_bodai_status"}


def _fake_rbac_manager(*, allow: bool = True) -> Any:
    """Return a fake RBAC manager that allows (or denies) all checks."""
    rbac = MagicMock()
    rbac.check_permission = AsyncMock(return_value=allow)
    return rbac


def _envelope(
    *,
    source: str = "mahavishnu",
    topic: str = "workflow.completed",
    payload: dict[str, object] | None = None,
    timestamp: str = "2026-11-28T00:00:00Z",
) -> dict[str, Any]:
    """Build one canonical Oneiric envelope as the bus reader returns it."""
    return {
        "topic": topic,
        "payload": payload if payload is not None else {"workflow_id": "wf-1"},
        "headers": {"source": source, "timestamp": timestamp},
    }


def _patch_reader(
    monkeypatch: pytest.MonkeyPatch,
    result: Any,
    *,
    scanned: int | None = None,
    truncated: bool = False,
) -> AsyncMock:
    """Point the module's reverse reader at ``result``.

    ``result`` is either the list of entries the reader returns or an
    exception to raise. ``scanned`` defaults to the entry count.
    """
    if isinstance(result, Exception):
        reader = AsyncMock(side_effect=result)
    else:
        reverse_result = ReverseReadResult(
            entries=list(result),
            scanned=len(result) if scanned is None else scanned,
            truncated=truncated,
        )
        reader = AsyncMock(return_value=reverse_result)
    monkeypatch.setattr(
        bodai_activity_tools,
        "_read_bodai_events_reverse",
        reader,
    )
    return reader


# ---------------------------------------------------------------------------
# Leaf-logic tests (no FastMCP layer)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_groups_envelopes_by_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Envelopes from two sources land in two groups."""
    _patch_reader(
        monkeypatch,
        [
            ("1-0", _envelope(source="mahavishnu", topic="workflow.started")),
            ("2-0", _envelope(source="akosha", topic="pattern.detected")),
            ("3-0", _envelope(source="mahavishnu", topic="workflow.completed")),
        ],
    )

    result = await bodai_activity_tools.collect_bodai_activity()

    assert result["bus_reachable"] is True
    assert result["envelope_count"] == 3
    by_source = {entry["source"]: entry for entry in result["sources"]}
    assert set(by_source) == {"mahavishnu", "akosha"}
    assert len(by_source["mahavishnu"]["events"]) == 2
    assert by_source["mahavishnu"]["events"][0]["topic"] == "workflow.started"
    assert by_source["mahavishnu"]["events"][0]["message_id"] == "1-0"


@pytest.mark.asyncio
async def test_the_bus_reader_scans_backwards_for_the_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tool asks the reverse reader for ``count`` matching events.

    The bus is never trimmed, so a forward read from the start of the
    stream returns the OLDEST envelopes — weeks of history — while the
    tool advertises recent activity. The bounded reverse reader is what
    makes the window the right end of the stream.
    """
    reader = _patch_reader(monkeypatch, [])

    await bodai_activity_tools.collect_bodai_activity(count=25)

    _args, kwargs = reader.call_args
    assert kwargs["count"] == 25
    assert kwargs["exclude_topic_prefixes"] == ()


@pytest.mark.asyncio
async def test_a_count_below_one_is_a_caller_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``count=0`` is a caller error, not "the bus is unreachable".

    Redis rejects ``XREAD COUNT 0``; the broad catch would swallow that
    and report the bus as down, which is exactly the distinction
    ``bus_reachable`` exists to make.
    """
    reader = _patch_reader(monkeypatch, [])

    with pytest.raises(ValueError, match="count"):
        await bodai_activity_tools.collect_bodai_activity(count=0)

    reader.assert_not_awaited()


@pytest.mark.asyncio
async def test_events_are_capped_per_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No more than ``MAX_EVENTS_PER_SOURCE`` events per source are returned.

    The cap keeps the newest ones: the list is in arrival order, so the
    tail is the most recent.
    """
    _patch_reader(
        monkeypatch,
        [
            (f"{index}-0", _envelope(source="mahavishnu"))
            for index in range(bodai_activity_tools.MAX_EVENTS_PER_SOURCE + 5)
        ],
    )

    result = await bodai_activity_tools.collect_bodai_activity()

    events = result["sources"][0]["events"]
    assert len(events) == bodai_activity_tools.MAX_EVENTS_PER_SOURCE
    assert events[-1]["message_id"] == (
        f"{bodai_activity_tools.MAX_EVENTS_PER_SOURCE + 4}-0"
    )


@pytest.mark.asyncio
async def test_an_envelope_without_a_timestamp_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing timestamp is reported, not dropped."""
    _patch_reader(
        monkeypatch,
        [("1-0", {"topic": "t", "payload": {}, "headers": {"source": "akosha"}})],
    )

    result = await bodai_activity_tools.collect_bodai_activity()

    assert result["sources"][0]["events"][0]["timestamp"] == "unknown"


@pytest.mark.asyncio
async def test_a_non_dict_payload_falls_back_to_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A payload that is not a mapping becomes an empty mapping."""
    _patch_reader(
        monkeypatch,
        [("1-0", {"topic": "t", "payload": "not-a-mapping", "headers": {}})],
    )

    result = await bodai_activity_tools.collect_bodai_activity()

    assert result["sources"][0]["events"][0]["payload"] == {}


@pytest.mark.asyncio
async def test_empty_bus_returns_empty_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty bus is reachable — that is different from unreachable."""
    _patch_reader(monkeypatch, [])

    result = await bodai_activity_tools.collect_bodai_activity()

    assert result["sources"] == []
    assert result["envelope_count"] == 0
    assert result["bus_reachable"] is True


@pytest.mark.asyncio
async def test_unreachable_bus_returns_empty_not_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bus that cannot be reached yields an empty result, not a raise."""
    _patch_reader(monkeypatch, RuntimeError("redis.asyncio is unavailable"))

    result = await bodai_activity_tools.collect_bodai_activity()

    assert result["sources"] == []
    assert result["envelope_count"] == 0
    assert result["bus_reachable"] is False


@pytest.mark.asyncio
async def test_redis_error_returns_empty_not_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Redis client failure is a bus failure, not a tool error."""
    redis_exceptions = pytest.importorskip("redis.exceptions")
    _patch_reader(monkeypatch, redis_exceptions.RedisError("connection lost"))

    result = await bodai_activity_tools.collect_bodai_activity()

    assert result["sources"] == []
    assert result["envelope_count"] == 0
    assert result["bus_reachable"] is False


@pytest.mark.asyncio
async def test_unexpected_reader_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A programming error is not reported as an unreachable bus."""
    _patch_reader(monkeypatch, TypeError("bug"))

    with pytest.raises(TypeError, match="bug"):
        await bodai_activity_tools.collect_bodai_activity()


@pytest.mark.asyncio
async def test_source_filter_narrows_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ``source`` argument keeps only that source's envelopes."""
    _patch_reader(
        monkeypatch,
        [
            ("1-0", _envelope(source="mahavishnu")),
            ("2-0", _envelope(source="akosha")),
        ],
    )

    result = await bodai_activity_tools.collect_bodai_activity(source="akosha")

    assert [entry["source"] for entry in result["sources"]] == ["akosha"]
    assert result["envelope_count"] == 1


@pytest.mark.asyncio
async def test_envelope_without_source_is_grouped_under_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A headerless envelope must not be dropped."""
    _patch_reader(monkeypatch, [("1-0", {"topic": "t", "payload": {}})])

    result = await bodai_activity_tools.collect_bodai_activity()

    assert [entry["source"] for entry in result["sources"]] == ["unknown"]


# ---------------------------------------------------------------------------
# Registration + auth gate
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_registers_the_tool_as_async() -> None:
    """The tool registers on the FastMCP server and is async."""
    mcp = FastMCP(name="test-bodai-activity-tools")
    register_bodai_activity_tools(mcp)

    tool_names = {t.name for t in await mcp.list_tools()}
    missing = _EXPECTED_TOOLS - tool_names
    assert not missing, f"missing tools: {missing}"

    for name in _EXPECTED_TOOLS:
        tool = next(t for t in await mcp.list_tools() if t.name == name)
        assert inspect.iscoroutinefunction(tool.fn), f"{name} must be async"


@pytest.mark.asyncio
async def test_registered_tool_returns_grouped_activity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end: the registered tool returns the grouped activity."""
    _patch_reader(monkeypatch, [("1-0", _envelope(source="mahavishnu"))])

    mcp = FastMCP(name="test-bodai-activity-tools-e2e")
    register_bodai_activity_tools(mcp, rbac_manager=_fake_rbac_manager())
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_get_bodai_status"
    )

    result = await tool.fn(user_id="alice")

    assert result["bus_reachable"] is True
    assert result["envelope_count"] == 1
    assert result["sources"][0]["source"] == "mahavishnu"


@pytest.mark.asyncio
async def test_missing_rbac_manager_is_fail_closed() -> None:
    """No RBAC manager configured is a denial, not an allow."""
    mcp = FastMCP(name="test-bodai-activity-tools-auth")
    register_bodai_activity_tools(mcp)
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_get_bodai_status"
    )

    result = await tool.fn(user_id="alice")

    assert result["status"] == "error"
    assert result["error_code"] == "AUTH_NOT_CONFIGURED"


@pytest.mark.asyncio
async def test_missing_user_id_is_denied() -> None:
    """A call with no identity is denied."""
    mcp = FastMCP(name="test-bodai-activity-tools-auth")
    register_bodai_activity_tools(mcp, rbac_manager=_fake_rbac_manager())
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_get_bodai_status"
    )

    result = await tool.fn()

    assert result["status"] == "error"
    assert result["error_code"] == "AUTH_REQUIRED"


@pytest.mark.asyncio
async def test_refused_permission_is_denied() -> None:
    """A refused permission check denies the call."""
    mcp = FastMCP(name="test-bodai-activity-tools-auth")
    register_bodai_activity_tools(mcp, rbac_manager=_fake_rbac_manager(allow=False))
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_get_bodai_status"
    )

    result = await tool.fn(user_id="mallory")

    assert result["status"] == "error"
    assert result["error_code"] == "PERMISSION_DENIED"


@pytest.mark.asyncio
async def test_the_denial_envelope_survives_the_output_schema() -> None:
    """The denial envelope must reach the client through the MCP surface.

    FastMCP projects a tool's return value onto its declared output
    schema. The auth gate answers a denial with ``status`` / ``error`` /
    ``error_code``, so a schema that does not admit those keys would
    strip the envelope and hand the client an empty successful-looking
    result. This exercises the projection, not ``tool.fn``.
    """
    mcp = FastMCP(name="test-bodai-activity-tools-schema")
    register_bodai_activity_tools(mcp, rbac_manager=_fake_rbac_manager(allow=False))
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_get_bodai_status"
    )

    result = await tool.run({"user_id": "mallory"})

    structured = result.structured_content
    assert structured is not None
    assert structured.get("error_code") == "PERMISSION_DENIED"
    assert structured.get("status") == "error"


@pytest.mark.asyncio
async def test_permission_check_asks_for_the_event_bus_permission() -> None:
    """The gate asks for the event-bus permission, not the ecosystem one."""
    rbac = _fake_rbac_manager()
    mcp = FastMCP(name="test-bodai-activity-tools-perm")
    register_bodai_activity_tools(mcp, rbac_manager=rbac)
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_get_bodai_status"
    )

    await tool.fn(user_id="alice")

    _args, _kwargs = rbac.check_permission.call_args
    assert Permission.READ_EVENT_BUS in _args


@pytest.mark.asyncio
async def test_excluded_topics_are_passed_to_the_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exclusions are applied while reading, before grouping and the cap."""
    reader = _patch_reader(monkeypatch, [("1-0", _envelope(source="akosha"))])
    prefixes = ["bodai.hooks.", "session_buddy.publisher.heartbeat"]

    result = await bodai_activity_tools.collect_bodai_activity(
        count=10, exclude_topic_prefixes=prefixes
    )

    _args, kwargs = reader.call_args
    assert kwargs["exclude_topic_prefixes"] == tuple(prefixes)
    assert kwargs["count"] == 10
    assert result["envelope_count"] == 1


@pytest.mark.asyncio
async def test_scanned_and_truncated_are_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The window says how much was scanned and whether a bound cut it off."""
    _patch_reader(
        monkeypatch,
        [("2-0", _envelope(source="akosha"))],
        scanned=701,
        truncated=True,
    )

    result = await bodai_activity_tools.collect_bodai_activity()

    assert result["scanned"] == 701
    assert result["truncated"] is True


@pytest.mark.asyncio
async def test_an_exhausted_read_is_not_truncated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_reader(monkeypatch, [("2-0", _envelope(source="akosha"))], scanned=3)

    result = await bodai_activity_tools.collect_bodai_activity()

    assert result["scanned"] == 3
    assert result["truncated"] is False


@pytest.mark.asyncio
async def test_unreachable_bus_reports_zero_scanned_not_truncated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_reader(monkeypatch, RuntimeError("redis.asyncio is unavailable"))

    result = await bodai_activity_tools.collect_bodai_activity()

    assert result["scanned"] == 0
    assert result["truncated"] is False


@pytest.mark.asyncio
async def test_registered_tool_forwards_exclude_topic_prefixes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The MCP tool accepts and forwards the topic-prefix exclusion list."""
    reader = _patch_reader(monkeypatch, [("1-0", _envelope(source="mahavishnu"))])
    mcp = FastMCP(name="test-bodai-activity-tools-exclude")
    register_bodai_activity_tools(mcp, rbac_manager=_fake_rbac_manager())
    tool = next(
        t for t in await mcp.list_tools() if t.name == "mahavishnu_get_bodai_status"
    )

    result = await tool.fn(
        user_id="alice",
        exclude_topic_prefixes=["bodai.hooks."],
    )

    _args, kwargs = reader.call_args
    assert kwargs["exclude_topic_prefixes"] == ("bodai.hooks.",)
    assert result["bus_reachable"] is True
