"""Event-bus activity MCP tool — cross-component Bodai visibility.

``mahavishnu_get_bodai_status`` reads the Oneiric EventBridge stream
(Redis Streams) and groups the envelopes by source, so a caller can see
what Mahavishnu, Akosha and Crackerjack have published recently.

This capability used to exist only as a ninety-line Python program embedded
in ``.claude/commands/bodai-status.md``. No MCP client could call it, and
the command file was the only place the read logic was written down. The
read now lives here, in the tool layer, and the command is retired.

Mirrors the sibling :mod:`mahavishnu.mcp.tools.ecosystem_state_tools` shape:
the tool is an inline ``async`` function so FastMCP's ``@mcp.tool()``
decorator can introspect the function name + signature for the tool schema.
The leaf logic lives in the module-level coroutine
:func:`collect_bodai_activity`, which is decoupled from the FastMCP layer
so it is testable in isolation.

Degradation contract: an empty bus and an unreachable bus are different
states and neither is an error. The retired command printed "no events yet"
and exited 0; this tool returns an empty result with ``bus_reachable``
telling the two apart. A caller must never see an exception because Redis
was down — the bus is an observability channel, not a dependency.

Auth: the tool is gated by :func:`require_mcp_auth` and requires
``Permission.READ_EVENT_BUS``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, NotRequired, TypedDict

from oneiric.core.logging import get_logger
from pydantic import Field

from mahavishnu.core.events.bodai_subscriber import (
    read_bodai_events_reverse as _read_bodai_events_reverse,
)
from mahavishnu.core.permissions import Permission
from mahavishnu.mcp.auth import require_mcp_auth

if TYPE_CHECKING:
    from mcp_common.fastmcp import FastMCP

logger = get_logger(__name__)

#: Per-source cap on returned events, matching the retired command's
#: "last 20 per source" rendering.
MAX_EVENTS_PER_SOURCE = 20

#: The envelope count the tool reads by default.
DEFAULT_ENVELOPE_COUNT = 100

#: Failures a bus read can raise before any Redis client is involved: a
#: missing ``redis.asyncio`` (``RuntimeError``), a malformed Redis URL
#: (``ValueError``), and socket I/O (``OSError``). Redis is an optional
#: dependency, so its ``RedisError`` hierarchy is added lazily by
#: :func:`_bus_read_errors`.
_BUS_READ_ERRORS: tuple[type[Exception], ...] = (RuntimeError, ValueError, OSError)


def _bus_read_errors() -> tuple[type[Exception], ...]:
    """Return the concrete errors a Bodai bus read can raise."""
    try:
        from redis.exceptions import RedisError
    except ImportError:  # pragma: no cover - redis absent, so no client errors
        return _BUS_READ_ERRORS
    return (RedisError, *_BUS_READ_ERRORS)


# ---------------------------------------------------------------------------
# TypedDicts (no Any in the tool's I/O shape)
# ---------------------------------------------------------------------------


class BodaiEventDict(TypedDict):
    """One envelope from the Bodai EventBridge stream."""

    message_id: str
    topic: str
    timestamp: str
    source: str
    payload: dict[str, object]


class SourceActivityDict(TypedDict):
    """The envelopes published by one source."""

    source: str
    events: list[BodaiEventDict]


class BodaiActivityDict(TypedDict):
    """The tool's return shape.

    ``status`` / ``error`` / ``error_code`` are optional because the
    ``@require_mcp_auth`` gate answers a denied call with exactly those
    three keys. FastMCP projects the returned mapping onto this declared
    schema, so a schema that does not admit them would strip the denial
    envelope and hand the client an empty successful-looking result.
    """

    sources: list[SourceActivityDict]
    envelope_count: int
    bus_reachable: bool
    status: NotRequired[str]
    error: NotRequired[str]
    error_code: NotRequired[str]
    scanned: NotRequired[int]
    truncated: NotRequired[bool]


# ---------------------------------------------------------------------------
# Leaf logic
# ---------------------------------------------------------------------------


def _extract_source(envelope: dict[str, object]) -> str:
    """Return the publishing source, or ``"unknown"`` when absent."""
    headers = envelope.get("headers")
    if isinstance(headers, dict):
        source = headers.get("source")
        if isinstance(source, str) and source:
            return source
    return "unknown"


def _extract_timestamp(envelope: dict[str, object]) -> str:
    """Return the envelope timestamp, or ``"unknown"`` when absent."""
    headers = envelope.get("headers")
    if isinstance(headers, dict):
        timestamp = headers.get("timestamp")
        if isinstance(timestamp, str) and timestamp:
            return timestamp
    return "unknown"


def _extract_payload(envelope: dict[str, object]) -> dict[str, object]:
    """Return the envelope payload as a plain mapping."""
    payload = envelope.get("payload")
    if isinstance(payload, dict):
        return payload
    return {}


def _project_envelope(message_id: str, envelope: dict[str, object]) -> BodaiEventDict:
    """Project one raw envelope onto the tool's event shape."""
    topic = envelope.get("topic")
    return {
        "message_id": message_id,
        "topic": topic if isinstance(topic, str) and topic else "unknown",
        "timestamp": _extract_timestamp(envelope),
        "source": _extract_source(envelope),
        "payload": _extract_payload(envelope),
    }


async def collect_bodai_activity(
    count: int = DEFAULT_ENVELOPE_COUNT,
    source: str | None = None,
    redis_url: str | None = None,
    exclude_topic_prefixes: list[str] | None = None,
) -> BodaiActivityDict:
    """Read the bus and group the envelopes by publishing source.

    Scans the **newest** envelopes backwards until ``count`` matching events
    are found. The stream is never trimmed, so the forward read returns the
    oldest entries (weeks of history) — recent activity is at the tail.

    ``exclude_topic_prefixes`` drops matching topics while scanning, before
    decoding, grouping and the per-source cap, so hook and heartbeat noise
    cannot occupy the ``count`` requested. ``count`` is the number of
    matching events asked for; ``scanned`` is how many raw envelopes were
    inspected and ``truncated`` is true only when a scan bound stopped the
    read before the stream was exhausted.

    Never raises because the bus is unreachable: a bus that cannot be
    read yields an empty result with ``bus_reachable`` set to
    ``False``. A ``count`` below 1 is a caller error, not a bus
    failure, and raises :class:`ValueError`.
    """
    if count < 1:
        raise ValueError(f"count must be at least 1, got {count}")

    try:
        read = await _read_bodai_events_reverse(
            count=count,
            exclude_topic_prefixes=tuple(exclude_topic_prefixes or ()),
            redis_url=redis_url,
        )
    except _bus_read_errors() as exc:  # bus read failure → no activity
        logger.warning("bodai_status: bus read failed", error=str(exc))
        return {
            "sources": [],
            "envelope_count": 0,
            "bus_reachable": False,
            "scanned": 0,
            "truncated": False,
        }

    grouped: dict[str, list[BodaiEventDict]] = {}
    envelope_count = 0
    for message_id, envelope in read.entries:
        if not isinstance(envelope, dict):
            continue
        projected = _project_envelope(str(message_id), envelope)
        if source is not None and projected["source"] != source:
            continue
        grouped.setdefault(projected["source"], []).append(projected)
        envelope_count += 1

    sources: list[SourceActivityDict] = [
        {
            "source": name,
            "events": events[-MAX_EVENTS_PER_SOURCE:],
        }
        for name, events in sorted(grouped.items())
    ]

    logger.info(
        "mahavishnu.bodai_status.read",
        envelope_count=envelope_count,
        bus_reachable=True,
        source_count=len(sources),
        scanned=read.scanned,
        truncated=read.truncated,
    )
    return {
        "sources": sources,
        "envelope_count": envelope_count,
        "bus_reachable": True,
        "scanned": read.scanned,
        "truncated": read.truncated,
    }


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register_bodai_activity_tools(
    mcp: FastMCP,
    rbac_manager: Any | None = None,
) -> None:
    """Register the event-bus activity tool with the FastMCP server.

    ``rbac_manager`` defaults to ``None``; production wiring at
    :func:`mahavishnu.mcp.bootstrap._register_bodai_activity_tools`
    injects the real :class:`~mahavishnu.core.permissions.RBACManager`.
    Tests may omit it; the decorator denies with
    ``error_code == "AUTH_NOT_CONFIGURED"`` (fail-closed).

    Structural C901 suppression: FastMCP's ``@mcp.tool()`` decorator
    requires the tool function to be inline so it can introspect the
    function name + signature for the MCP tool schema.
    """

    @mcp.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=Permission.READ_EVENT_BUS,
    )
    async def mahavishnu_get_bodai_status(
        count: Annotated[int, Field(ge=1)] = DEFAULT_ENVELOPE_COUNT,
        source: str | None = None,
        user_id: str | None = None,
        exclude_topic_prefixes: list[str] | None = None,
    ) -> BodaiActivityDict:
        """Show recent cross-component Bodai activity.

        Scans the **newest** envelopes on the Oneiric EventBridge stream
        backwards and groups the matching ones by the component that
        published them (Mahavishnu, Akosha, Crackerjack), so a caller can
        see what the ecosystem has been doing recently in one view.

        Args:
            count: How many matching events to read. Must be at least 1.
                Default 100.
            source: When given, keep only the envelopes published by this
                source.
            exclude_topic_prefixes: Topic prefixes to skip while scanning
                (before decoding, grouping and the per-source cap), such as
                ``["bodai.hooks.", "session_buddy.publisher.heartbeat"]``.
                ``count`` counts matching events, so excluded noise cannot
                fill the window.

        Returns:
            The activity grouped by source, in arrival order within each
            source (oldest first). The window itself is the *newest*
            ``count`` matching envelopes on the bus; within that window
            each source's events read in the order they were published, and
            the per-source cap keeps the newest of them. ``scanned`` is how
            many raw envelopes were inspected; ``truncated`` is true when a
            scan bound stopped the read before the stream was exhausted.
            ``bus_reachable`` is ``False`` when the bus could not be
            read — an empty result with that flag is not an error, it
            means "no activity to show right now".

        Auth: requires ``user_id`` with ``READ_EVENT_BUS`` permission.
        """
        # req: REQ-SLASHCMD-003
        return await collect_bodai_activity(
            count=count,
            source=source,
            exclude_topic_prefixes=exclude_topic_prefixes,
        )


__all__ = [
    "DEFAULT_ENVELOPE_COUNT",
    "MAX_EVENTS_PER_SOURCE",
    "BodaiActivityDict",
    "BodaiEventDict",
    "SourceActivityDict",
    "collect_bodai_activity",
    "register_bodai_activity_tools",
]
