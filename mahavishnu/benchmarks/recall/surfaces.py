"""MCP surface adapters for the recall benchmark (REQ-FLEETMEM-001).

The harness queries the **live MCP surfaces** an agent actually calls,
not internal functions, so it measures what an agent gets. Each surface
is a :class:`Surface` naming the MCP server, the tool, and the parser
that pulls the ordered result ids out of the tool's response.

Notes on the surfaces as they exist today:

- ``akosha_search_all_systems`` lists results under ``results``; when
  Akosha has no indexed rows it answers ``mode: "fallback"`` with a
  placeholder row. Placeholder rows carry ``conversation_id: "none"``.
- ``session_buddy_quick_search`` answers a preview-only markdown string
  with no ids at all; ``session_buddy_search_conversations`` now returns
  structured ``conversations`` rows carrying ``id`` values, so its surface
  is scoreable.
- ``mahavishnu_hybrid_search`` needs the search database; a connection
  failure surfaces as a :class:`SurfaceCallError` for that question.
- ``akosha_search_code_patterns`` is deliberately **not** adapted: it is
  regex search over indexed code, not memory retrieval, and expected
  memory ids have no code-pattern analogue. Phase 1 scores the three
  surfaces above.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING, Any

from mahavishnu.core.mcp_result import unwrap_call_tool_result

# req: REQ-FLEETMEM-001

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

#: Precedence of id fields in a result row, per surface family.
_AKOSHA_ID_KEYS = ("id", "evidence_id", "memory_id", "conversation_id")
_SESSION_BUDDY_ID_KEYS = ("id", "conversation_id", "session_id")
_HYBRID_ID_KEYS = ("id", "memory_id", "evidence_id", "conversation_id")

#: Id values that are placeholders, not identities.
_PLACEHOLDER_IDS = frozenset({"", "none"})

#: Per-tool MCP deadline; embedding-backed surfaces can exceed 5 seconds.
_CALL_TIMEOUT_S = 60.0


class SurfaceCallError(RuntimeError):
    """A surface could not be called, answered with an error, or was unparsable."""


@dataclass(frozen=True)
class Surface:
    """One retrieval surface the benchmark scores.

    ``pending`` surfaces are not yet scoreable (their tool returns no
    structured ids); ``--surface all`` skips them, an explicit name runs
    them for probing.
    """

    name: str
    server: str
    tool: str
    parse_ids: Callable[[Any], list[str]]
    pending: bool = False


def _items(payload: Any, keys: tuple[str, ...], *, label: str) -> list[Any]:
    """Pull the result list out of a tool response payload.

    Raises:
        SurfaceCallError: If the payload has none of the expected
            result-list shapes. An unparsable response must fail loudly:
            silently returning ``[]`` would score a schema change as a
            genuine zero.
    """
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                nested = value.get("items")
                if isinstance(nested, list):
                    return nested
    shape = sorted(payload) if isinstance(payload, dict) else type(payload).__name__
    raise SurfaceCallError(
        f"{label}: response has no ranked result list (shape: {shape})"
    )


def _ids_from_items(items: list[Any], id_keys: tuple[str, ...]) -> list[str]:
    """Extract ordered ids from result rows, skipping placeholders."""
    ids: list[str] = []
    for item in items:
        if isinstance(item, dict):
            for key in id_keys:
                value = item.get(key)
                if isinstance(value, str) and value not in _PLACEHOLDER_IDS:
                    ids.append(value)
                    break
        elif isinstance(item, str) and item not in _PLACEHOLDER_IDS:
            ids.append(item)
    return ids


def parse_akosha_ids(payload: Any) -> list[str]:
    """Parse ordered ids from ``akosha_search_all_systems`` results."""
    return _ids_from_items(
        _items(
            payload, ("results", "items", "content"), label="akosha_search_all_systems"
        ),
        _AKOSHA_ID_KEYS,
    )


def parse_session_buddy_ids(payload: Any) -> list[str]:
    """Parse ordered ids from Session-Buddy conversation search results."""
    return _ids_from_items(
        _items(
            payload,
            ("conversations", "results", "items"),
            label="session_buddy_search_conversations",
        ),
        _SESSION_BUDDY_ID_KEYS,
    )


def parse_hybrid_search_ids(payload: Any) -> list[str]:
    """Parse ordered ids from ``mahavishnu_hybrid_search`` results.

    Hybrid-search documents have UUID primary keys; a benchmark corpus row
    keeps its canonical id in ``metadata.corpus_id``. Prefer that id when
    present and fall back to the normal row id keys otherwise.
    """
    items = _items(
        payload,
        ("result", "results", "items", "content"),
        label="mahavishnu_hybrid_search",
    )
    ids: list[str] = []
    for item in items:
        corpus_id: str | None = None
        if isinstance(item, dict):
            metadata = item.get("metadata")
            if isinstance(metadata, dict):
                value = metadata.get("corpus_id")
                if isinstance(value, str) and value not in _PLACEHOLDER_IDS:
                    corpus_id = value
        if corpus_id is not None:
            ids.append(corpus_id)
        else:
            ids.extend(_ids_from_items([item], _HYBRID_ID_KEYS))
    return ids


#: Every surface the benchmark scores today, in reporting order.
SURFACES: tuple[Surface, ...] = (
    Surface(
        name="akosha_search_all_systems",
        server="akosha",
        tool="akosha_search_all_systems",
        parse_ids=parse_akosha_ids,
    ),
    Surface(
        name="session_buddy_search_conversations",
        server="session_buddy",
        tool="session_buddy_search_conversations",
        parse_ids=parse_session_buddy_ids,
    ),
    Surface(
        name="mahavishnu_hybrid_search",
        server="mahavishnu",
        tool="mahavishnu_hybrid_search",
        parse_ids=parse_hybrid_search_ids,
    ),
)

SURFACES_BY_NAME: dict[str, Surface] = {surface.name: surface for surface in SURFACES}


def select_surfaces(names: list[str] | tuple[str, ...] | None) -> list[Surface]:
    """Resolve surface names (or ``all``/empty) to :class:`Surface` objects.

    ``all`` selects every scoreable surface (skipping ``pending`` ones); a
    pending surface can still be probed by naming it explicitly, alone or
    beside ``all``. An unknown name is always an error, even beside ``all``.
    """
    if not names:
        return [surface for surface in SURFACES if not surface.pending]
    selected: list[Surface] = []
    if "all" in names:
        selected = [surface for surface in SURFACES if not surface.pending]
    for name in names:
        if name == "all":
            continue
        surface = SURFACES_BY_NAME.get(name)
        if surface is None:
            known = ", ".join(sorted(SURFACES_BY_NAME))
            raise ValueError(f"unknown surface {name!r}; known: {known}")
        if surface not in selected:
            selected.append(surface)
    return selected


def surface_url(surface: Surface, settings: Any) -> str:
    """Return the configured MCP URL for a surface's server."""
    if surface.server == "akosha":
        return str(settings.pools.akosha_url)
    if surface.server == "session_buddy":
        return str(settings.pools.session_buddy_url)
    if surface.server == "mahavishnu":
        return str(settings.agno.tools.mcp_server_url)
    raise ValueError(f"no URL configured for server {surface.server!r}")


async def call_surface(
    surface: Surface,
    query: str,
    limit: int,
    *,
    settings: Any | None = None,
    client_factory: Callable[..., Any] | None = None,
) -> list[str]:
    """Query one live surface and return its ordered result ids.

    Args:
        surface: Which surface to call.
        query: The question text.
        limit: How many results to request.
        settings: Settings override (tests); defaults to ``get_settings()``.
        client_factory: Client factory override (tests).

    Raises:
        SurfaceCallError: If the MCP call fails, the tool reports an error,
            or the response cannot be parsed into ranked ids.
    """
    client: Any = None
    try:
        if settings is None:
            from mahavishnu.core.config import get_settings

            settings = get_settings()

        if client_factory is None:
            from mcp_common.clients.common_mcp_client import CommonMCPClient

            client_factory = CommonMCPClient

        url = surface_url(surface, settings)
        client = client_factory(base_url=url, timeout=30.0)
        raw = await client.call_tool(
            surface.tool,
            {"query": query, "limit": limit},
            timeout=_CALL_TIMEOUT_S,
        )
        payload = unwrap_call_tool_result(raw)
    except SurfaceCallError:
        raise
    except Exception as exc:  # any setup or MCP failure is a surface failure
        raise SurfaceCallError(f"{surface.name}: {exc}") from exc
    finally:
        if client is not None:
            aclose = getattr(client, "aclose", None)
            if aclose is not None:
                try:
                    await aclose()
                except Exception:  # cleanup must not mask the result
                    logger.debug("recall surface close failed", exc_info=True)
    try:
        return surface.parse_ids(payload)
    except SurfaceCallError:
        raise
    except Exception as exc:  # a parser bug is a surface error, not a crash
        raise SurfaceCallError(f"{surface.name}: parse failed: {exc}") from exc
