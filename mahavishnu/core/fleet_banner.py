"""Fleet session-start banner text for the Mahavishnu SessionStart hook.

The banner is a narrow projection of two measured facts: the health of
each fleet component, and the pools this process is running. It is not a
dashboard. It never carries a raw error, a hostname, an absolute path or
a stack trace -- only the words below.

Two vocabularies meet here, and the meeting is the whole point of this
module:

- The **canonical** vocabulary
  (:class:`mahavishnu.core.ecosystem_status.CanonicalStatus`) is
  ``ok`` / ``warming_up`` / ``degraded`` / ``unhealthy`` / ``unknown`` /
  ``disabled``. It is what the ecosystem status report speaks, and it
  is shared by every operator-facing surface.
- The **banner** vocabulary is what a person reads at session start:
  ``alive``, ``warming up``, ``DEGRADED``, ``partially up``,
  ``UNREACHABLE``.

The mapping between them is explicit -- in :data:`STATE_BY_CANONICAL`
and :func:`state_for` -- because a banner that guesses is a banner that
lies. The one thing the canonical vocabulary cannot express on its own
is *reachability*: ``unknown`` means "this component answered but did
not give a recognised status" for a component that is still warming
up, and "this component did not answer at all" for one that is down.
The banner tells those two apart, and it is the only place they differ.

The banner is ONE line. Claude Code labels every line of a multi-line
payload separately, so a line per component would render as five
separate announcements rather than one. The line carries the fleet's
aggregate state, this process's version, the pool counts, and one
fragment per component -- so a component that is degraded or unreachable
is named rather than summarised away.

The text is composed here, away from the hook script, so it can be
tested without a subprocess and a socket.

# req: REQ-FLEETHOOK-002 -- the banner names the active pools and their
# worker counts, from the pool health tool's own summary.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
import logging
from typing import TYPE_CHECKING, Any

from mahavishnu.core.ecosystem_status import (
    CanonicalStatus,
    ServiceStatus,
    normalize_status,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

logger = logging.getLogger(__name__)

#: The banner's prefix: three white circles and a space. It is the shape
#: the fleet's other announcing hook already uses, so the two banners
#: read as one family.
BANNER_PREFIX = "○○○"

#: The gateway the fleet is reached through.
GATEWAY = "wedgwoodwebworks"

#: The component whose line also carries the pool summary.
MAHAVISHNU_COMPONENT = "mahavishnu"

#: Display names for the components the banner knows by name. A
#: component that is not listed here still gets a line -- its name is
#: title-cased from its config key, so a newly configured component is
#: never invisible.
DISPLAY_NAMES: dict[str, str] = {
    "mahavishnu": "Mahavishnu",
    "session-buddy": "Session-Buddy",
    "akosha": "Akosha",
    "crackerjack": "Crackerjack",
    "oneiric": "Oneiric",
    "bodai-kit": "Bodai-Kit",
}

#: The order the banner renders the fleet's components in.
#:
#: It is the committed ``services:`` block's order, so the line reads
#: the way the configuration is written. It is fixed here rather than
#: read from the configuration because the banner has two sources --
#: the server's report and the direct probe -- and they arrive in the
#: order their probes finished. An order that moved between two
#: sessions, or between the two sources, would be a line nobody can
#: read.
COMPONENT_ORDER: tuple[str, ...] = (
    "mahavishnu",
    "session-buddy",
    "akosha",
    "crackerjack",
    "oneiric",
    "bodai-kit",
)


class BannerState(StrEnum):
    """The words the banner may use for a component's state."""

    ALIVE = "alive"
    WARMING_UP = "warming up"
    DEGRADED = "DEGRADED"
    PARTIALLY_UP = "partially up"
    UNREACHABLE = "UNREACHABLE"


#: The canonical status to banner state mapping.
#:
#: ``WARMING_UP`` is the explicit warming state Oneiric's ``/health``
#: reports before its feeds are populated; it maps straight to the
#: banner's ``warming up`` word.
#:
#: ``UNKNOWN`` is the catch-all for a component whose health document
#: says something outside the canonical vocabulary, and it is also the
#: status a component that did not answer carries. The two are told
#: apart by reachability, not by the status alone, so this table maps
#: ``UNKNOWN`` to :attr:`BannerState.WARMING_UP` and
#: :func:`state_for` overrides it for a component that never answered.
#:
#: ``UNHEALTHY`` maps to ``DEGRADED`` because the banner vocabulary has
#: no second word for "up, and reporting a problem": the component
#: answered, so it is not unreachable.
STATE_BY_CANONICAL: dict[CanonicalStatus, BannerState] = {
    CanonicalStatus.OK: BannerState.ALIVE,
    CanonicalStatus.WARMING_UP: BannerState.WARMING_UP,
    CanonicalStatus.DEGRADED: BannerState.DEGRADED,
    CanonicalStatus.UNHEALTHY: BannerState.DEGRADED,
    CanonicalStatus.UNKNOWN: BannerState.WARMING_UP,
    CanonicalStatus.DISABLED: BannerState.PARTIALLY_UP,
}


def _canonical_status(status: CanonicalStatus | str) -> CanonicalStatus:
    """The canonical status of a status that may be a plain string.

    The report speaks the enum; a caller reading the report back over
    the wire has a string. Both have to land on the same status, or the
    same component reads two different ways.
    """
    if isinstance(status, CanonicalStatus):
        return status
    text = str(status).strip().lower()
    try:
        return CanonicalStatus(text)
    except ValueError:
        return normalize_status(text)


def state_for(status: CanonicalStatus | str, *, reachable: bool) -> BannerState:
    """The banner word for one component's canonical status.

    Args:
        status: The component's canonical status, as the enum or as the
            string the report carries on the wire.
        reachable: Whether the component's endpoint answered at all.
            A component that did not answer is ``UNREACHABLE``, whatever
            its status says -- ``unknown`` from a component that never
            replied is not "warming up", it is down.

    Returns:
        The banner word for the component.
    """
    resolved = _canonical_status(status)
    if not reachable and resolved in (
        CanonicalStatus.UNKNOWN,
        CanonicalStatus.WARMING_UP,
    ):
        return BannerState.UNREACHABLE
    return STATE_BY_CANONICAL.get(resolved, BannerState.WARMING_UP)


def display_name(component: str) -> str:
    """The human name of a fleet component."""
    known = DISPLAY_NAMES.get(component)
    if known:
        return known
    return component.replace("-", " ").replace("_", " ").strip().title()


def render_version(version: str | None) -> str:
    """The version fragment of a component's detail, or nothing at all.

    A component that does not report a version has no version in the
    banner. The fragment is omitted entirely -- there is no placeholder
    and no ``vNone`` -- because a banner that prints a version it does
    not have is asserting something it did not measure.
    """
    if not version:
        return ""
    text = version.strip()
    if not text:
        return ""
    if text.startswith("v"):
        return text
    return f"v{text}"


def _render_pool(row: Mapping[str, Any]) -> str:
    """One pool's fragment: its name and its worker counts."""
    name = row.get("name") or row.get("pool_id") or "unnamed"
    workers = row.get("workers")
    max_workers = row.get("max_workers")
    if isinstance(workers, int) and isinstance(max_workers, int):
        return f"{name} {workers}/{max_workers} workers"
    return str(name)


def render_pool_detail(pool_summary: Mapping[str, Any] | None) -> str:
    """The pool fragment of the banner's detail.

    The pool summary is the banner-ready projection the pool health
    tool returns: the count, and per pool the name and the worker
    counts. An empty fleet is a state the banner renders -- ``0 pools
    active`` -- not an error, and no pool is ever invented to fill the
    gap.

    Args:
        pool_summary: The ``pool_summary`` mapping, or None when the
            pool health could not be read.

    Returns:
        The pool fragment, or an empty string when there is nothing to
        report.
    """
    if not pool_summary:
        return ""
    rows = pool_summary.get("pools")
    pool_rows = (
        [row for row in rows if isinstance(row, Mapping)]
        if isinstance(rows, list)
        else []
    )
    count = pool_summary.get("pools_active")
    if not isinstance(count, int) or isinstance(count, bool):
        count = len(pool_rows)
    parts = [f"{count} pool{'s' if count != 1 else ''} active"]
    parts.extend(_render_pool(row) for row in pool_rows)
    return ", ".join(parts)


def render_component_fragment(
    component: str,
    status: ServiceStatus,
    *,
    with_version: bool = True,
) -> str:
    """One component's fragment of the banner's detail.

    The fragment names the component and says its state, so a component
    that is degraded or unreachable is named rather than summarised
    away. The version rides with it when the component reports one.
    """
    state = state_for(status.status, reachable=status.reachable)
    fragment = f"{component} {state.value}"
    version = render_version(status.version)
    if with_version and version:
        fragment = f"{fragment} {version}"
    return fragment


def aggregate_state(services: Mapping[str, ServiceStatus]) -> BannerState:
    """The fleet's state, which is the banner's state word.

    It is the WHOLE fleet's state, not one component's: the banner
    reports the fleet, and a backing service that is down has to show
    in the word as much as in the fragments.

    Args:
        services: The probed components.

    Returns:
        The fleet's banner word.
    """
    if not services:
        return BannerState.UNREACHABLE
    states = [
        state_for(status.status, reachable=status.reachable)
        for status in services.values()
    ]
    if all(state is BannerState.UNREACHABLE for state in states):
        return BannerState.UNREACHABLE
    if any(state is BannerState.UNREACHABLE for state in states):
        return BannerState.PARTIALLY_UP
    if any(state is BannerState.DEGRADED for state in states):
        return BannerState.DEGRADED
    if any(state is BannerState.WARMING_UP for state in states):
        return BannerState.WARMING_UP
    if all(state is BannerState.ALIVE for state in states):
        return BannerState.ALIVE
    return BannerState.PARTIALLY_UP


def ordered_components(services: Mapping[str, ServiceStatus]) -> list[str]:
    """The component names, in the order the banner renders them.

    The probed services arrive in the order their probes finished, so
    the order has to be imposed: a banner whose fragments move around
    between two sessions is a banner nobody can read.

    Args:
        services: The probed components.

    Returns:
        The known components in the canonical order, then any others
        alphabetically.
    """
    names = [name for name in COMPONENT_ORDER if name in services]
    names.extend(sorted(name for name in services if name not in names))
    return names


def _ordered_components(
    services: Mapping[str, ServiceStatus],
    order: Iterable[str] | None,
) -> list[str]:
    """The component names, in the order the banner renders them.

    An explicit order wins -- a caller that has one (the configuration
    block's own order) knows better than this module. Without one, the
    canonical order applies.
    """
    if order is None:
        return ordered_components(services)
    names = [name for name in order if name in services]
    names.extend(sorted(name for name in services if name not in names))
    return names


def render_banner(
    services: Mapping[str, ServiceStatus],
    pool_summary: Mapping[str, Any] | None = None,
    *,
    gateway: str = GATEWAY,
    order: Iterable[str] | None = None,
) -> str:
    """The whole banner text: ONE line.

    The banner is a single line, because Claude Code labels every line
    of a multi-line payload separately and a five-line payload would
    render as five separate announcements rather than one. The line
    carries:

    - the fleet's **aggregate** state -- the state word that changes
      when a backing service is degraded or unreachable;
    - this process's version, when it reports one;
    - the pool counts, when the pool health could be read;
    - one fragment per component, naming it and its state, so no
      component is summarised away.

    Args:
        services: The probed components, by name.
        pool_summary: The ``pool_summary`` from the pool health tool,
            or None when it could not be read.
        gateway: The gateway name shown in the line.
        order: The order to render the components in.

    Returns:
        The banner text -- one line, never two.
    """
    details: list[str] = []
    own = services.get(MAHAVISHNU_COMPONENT)
    if own is not None:
        version = render_version(own.version)
        if version:
            details.append(version)
    pool_detail = render_pool_detail(pool_summary)
    if pool_detail:
        details.append(pool_detail)
    if not services:
        # Nothing was measured. The state says the fleet could not be
        # read; the detail says why there are no fragments, so the word
        # is not read as a verdict about the components.
        details.append("no fleet component reported")
    for component in _ordered_components(services, order):
        # This component's version already rides as the line's own
        # version fragment, so its fragment does not repeat it.
        details.append(
            render_component_fragment(
                component,
                services[component],
                with_version=component != MAHAVISHNU_COMPONENT,
            )
        )
    line = (
        f"{BANNER_PREFIX} {display_name(MAHAVISHNU_COMPONENT)} "
        f"({gateway}): {aggregate_state(services).value}"
    )
    if details:
        line = f"{line}, {', '.join(details)}"
    logger.debug(
        "fleet banner rendered %d component(s), pools reported: %s",
        len(services),
        pool_summary is not None,
    )
    return line


def coerce_service_status(raw: ServiceStatus | Mapping[str, Any]) -> ServiceStatus:
    """Normalise one service entry into a :class:`ServiceStatus`.

    The direct probe already produces model instances. The enrichment
    read back over the MCP wire produces the same fields as plain
    JSON. Both are read through here, so the renderer has one shape to
    reason about and the two sources cannot drift apart silently.

    The ``error`` field is carried through on purpose: the caller
    classifies it into a failure CLASS and discards the text before
    anything is written. Dropping it here would leave the server's
    report unable to say anything more precise than "ok" or "refused".

    Args:
        raw: A model instance or the JSON mapping of one.

    Returns:
        The normalised service status.
    """
    if isinstance(raw, ServiceStatus):
        return raw
    status = normalize_status(str(raw.get("status", "unknown")))
    reachable = raw.get("reachable")
    version = raw.get("version")
    error = raw.get("error")
    return ServiceStatus(
        status=status,
        reachable=reachable if isinstance(reachable, bool) else True,
        version=str(version) if version is not None else None,
        error=str(error) if error is not None else None,
    )


__all__ = [
    "BANNER_PREFIX",
    "COMPONENT_ORDER",
    "DISPLAY_NAMES",
    "GATEWAY",
    "MAHAVISHNU_COMPONENT",
    "STATE_BY_CANONICAL",
    "BannerState",
    "aggregate_state",
    "coerce_service_status",
    "display_name",
    "ordered_components",
    "render_banner",
    "render_component_fragment",
    "render_pool_detail",
    "render_version",
    "state_for",
]
