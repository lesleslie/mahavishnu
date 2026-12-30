"""Bootstrap helpers for the MCP server."""

from __future__ import annotations

import asyncio
from dataclasses import field
import datetime as dt
import json
import shutil
from typing import TYPE_CHECKING, Any, cast

from oneiric.core.logging import get_logger
from starlette.responses import JSONResponse

from ..core.errors import ConfigurationError
from ..terminal.backends.mock import MockTerminalAdapter
from ..terminal.manager import TerminalManager

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fastmcp import FastMCP
    from fastmcp.server.http import StarletteWithLifespan
    from starlette.applications import Starlette

    from ..terminal.backends.base import TerminalBackend
    from .server_core import FastMCPServer

    # Bound-method signature for FastMCP.TransportMixin.http_app.
    _HttpAppCallable = Callable[..., StarletteWithLifespan]


def _mhv_server(fastmcp: FastMCP) -> FastMCPServer:
    """Resolve the FastMCPServer wrapper from the FastMCP back-reference.

    The W0 helper invocation pattern (see ``FastMCPServer.apply_tool_profile``)
    passes the FastMCP to per-group registration functions. The mahavishnu
    registrars need the wrapper for ``app``, ``terminal_manager``, etc. — those
    attributes live on the wrapper, not on the FastMCP. The wrapper is set
    as ``server._mhv_server`` in ``FastMCPServer.__init__``.
    """
    return fastmcp._mhv_server  # ty: ignore[missing-attribute]


logger = get_logger(__name__)

#: ``importlib.util.find_spec("akosha.storage")`` raises ``ModuleNotFoundError``
#: (an ``ImportError``) when ``akosha`` is absent and ``ValueError`` when the
#: module is in ``sys.modules`` with ``__spec__ = None``. Importing the parent
#: package can also surface an upstream Pydantic schema failure as
#: ``RuntimeError`` (``PydanticUserError``) or ``NameError``
#: (``PydanticUndefinedAnnotation``), which the OTel block's docstring promises
#: to tolerate so MCP boot survives a broken Akosha install.
_OTEL_SPEC_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    NameError,
    RuntimeError,
    ValueError,
)

#: FastMCP's ``FunctionTool`` rejects registration with ``TypeError`` (bad
#: signature/decorator), ``ValueError`` (schema validation, including Pydantic
#: ``ValidationError``), or ``RuntimeError`` (``PydanticUserError``). The block
#: also imports the OTel tool module lazily, which can raise ``ImportError``.
_OTEL_REGISTER_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    RuntimeError,
    TypeError,
    ValueError,
)

#: ``resolve_mcp_url`` only reads validated config attributes (a missing
#: attribute is a defect); ``MCPClient`` raises ``ValueError`` from
#: ``CommonMCPClient``'s scheme guard, and ``urlparse`` errors are already
#: caught inside ``is_loopback_url``.
_MCP_CLIENT_ERRORS: tuple[type[Exception], ...] = (ValueError,)

#: ``register_get_capability_result`` adds one FastMCP tool; the decorator
#: raises ``TypeError``/``ValueError`` on an invalid signature or schema and
#: ``RuntimeError`` for ``PydanticUserError``.
_CAPABILITY_REGISTER_ERRORS: tuple[type[Exception], ...] = (
    RuntimeError,
    TypeError,
    ValueError,
)

#: Errors ``init_terminal_manager`` can raise while resolving and constructing
#: the adapter and manager: ``ConfigurationError`` from the crow factory's
#: documented checks, ``ImportError`` from lazy adapter imports, ``OSError``
#: from worker-store/tmux directory creation, ``RuntimeError`` from
#: ``Path.home()``, and ``ValueError`` from ``TerminalSettings`` /
#: ``asyncio.Semaphore`` validation.
_TERMINAL_MANAGER_ERRORS: tuple[type[Exception], ...] = (
    ConfigurationError,
    ImportError,
    OSError,
    RuntimeError,
    ValueError,
)

#: Errors building the crow client/adapter: ``ImportError`` from the lazy
#: ``crow_server`` import, and ``ValueError`` from the configured port
#: (``int()``) or an invalid composed URL in ``BodaiComponentMCPClient``.
_CROW_ADAPTER_ERRORS: tuple[type[Exception], ...] = (ImportError, ValueError)

#: Errors constructing the durable worker manager: lazy imports
#: (``ImportError``), directory creation/chmod (``OSError``), and
#: ``Path.home()`` resolution (``RuntimeError``).
_DURABLE_MANAGER_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    OSError,
    RuntimeError,
)


def _build_tmux_adapter() -> TerminalBackend:
    """Construct the durable-worker tmux adapter.

    Mirrors the tmux branch of :meth:`TerminalManager.create`. Every step is a
    plain constructor, so this stays callable from the synchronous MCP
    bootstrap without an async refactor.
    """
    import pathlib

    from ..terminal.backends.tmux import TmuxTerminalAdapter
    from ..terminal.manager import _enqueue_to_eventbridge
    from ..workers.contract.manager import DurableWorkerManager
    from ..workers.contract.publisher import CanonicalEnvelopePublisher
    from ..workers.contract.store import WorkerRecordStore

    store = WorkerRecordStore(pathlib.Path.home() / ".mahavishnu" / "worker-sessions")
    publisher = CanonicalEnvelopePublisher(
        source="mahavishnu.terminal",
        sink=_enqueue_to_eventbridge,
    )
    manager = DurableWorkerManager(
        store=store,
        publisher=publisher,
        socket_dir=pathlib.Path.home() / ".mahavishnu" / "tmux",
    )
    return TmuxTerminalAdapter(manager)


def _build_crow_adapter(config: Any, mcp_client: Any) -> TerminalBackend:
    """Construct the crow adapter, falling back to mock when not usable.

    Crow needs ``crow_enabled=true`` and a live ``mcp_client``. The two
    call sites that reach this function have different shapes:

    * App boot (``MahavishnuApp.start``) builds a client via
      ``_main_cli._resolve_crow_mcp_client`` and passes it in.
    * MCP server boot (``mahavishnu mcp start``) passes ``None`` because
      no client has been built yet. We construct one here using the
      same ``MAHAVISHNU_CROW_HTTP_HOST`` / ``MAHAVISHNU_CROW_HTTP_PORT``
      / ``terminal.crow_http_host`` / ``terminal.crow_http_port`` knobs
      so both paths converge on the same code.

    Failure to construct the client (network unreachable, missing deps)
    degrades to the mock adapter with a loud warning rather than
    crashing MCP boot.
    """
    if not getattr(config, "crow_enabled", False):
        logger.warning(
            "backend_preference='crow' but crow_enabled=false; falling back to "
            "mock adapter. Pools will NOT execute real work. Set "
            "terminal.crow_enabled=true or switch backend_preference to 'tmux'."
        )
        return MockTerminalAdapter()

    if mcp_client is None:
        try:
            from .crow_server import create_crow_mcp_client

            mcp_client = create_crow_mcp_client(
                host=getattr(config, "crow_http_host", None),
                port=getattr(config, "crow_http_port", None),
            )
            logger.info(
                "Constructed crow MCP client targeting %s:%s",
                getattr(config, "crow_http_host", "127.0.0.1"),
                getattr(config, "crow_http_port", 8693),
            )
        except _CROW_ADAPTER_ERRORS as exc:
            logger.warning(
                "Failed to construct crow MCP client (%s); falling back to mock "
                "adapter. Pools will NOT execute real work. Verify the bodai-crow "
                "HTTP server is running on the configured host:port.",
                exc,
            )
            return MockTerminalAdapter()

    from ..terminal.backends.crow import CrowTerminalAdapter

    return CrowTerminalAdapter(mcp_client)


def _resolve_terminal_adapter(config: Any, mcp_client: Any) -> TerminalBackend:
    """Select the terminal adapter named by ``terminal.backend_preference``.

    Dispatches via the adapter registry (D0 refactor). All known adapters
    (mock, tmux, crow) are constructed by their factories in
    ``mahavishnu.terminal.backends.__init__``. Adding a new adapter is one
    ``register_adapter`` call, not a new branch here.

    The iTerm2 deprecation warning is preserved for backward compatibility.
    """
    from ..terminal.backends import get_adapter_factory, list_adapter_names

    preference = config.backend_preference.lower()

    if preference == "auto":
        preference = "mock"

    if preference == "iterm2":
        import warnings

        warnings.warn(
            "backend_preference='iterm2' is deprecated and has been removed. "
            "Use 'tmux' or 'crow' instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        preference = "mock"

    try:
        factory = get_adapter_factory(preference)
    except KeyError:
        logger.warning(
            "Unknown or unavailable backend_preference=%r; falling back to mock adapter. "
            "Pools will NOT execute real work. Valid values: %s",
            preference,
            ", ".join(list_adapter_names()),
        )
        return MockTerminalAdapter()

    return factory(
        config=config, mcp_client=mcp_client
    )  # ConfigurationError propagates naturally


def init_terminal_manager(server: FastMCPServer | Any) -> TerminalManager | None:
    """Initialize the terminal manager using the server's MCP client.

    Note: the historical type annotation says ``FastMCPServer``,
    but in practice the call sites (see ``core/bootstrap.py:780``)
    pass a ``MahavishnuApp`` here. ``server.config.terminal``
    works for both because ``MahavishnuApp`` exposes ``config``
    directly and ``FastMCPServer`` would expose it as the app's
    config attribute — but the previous ``server.app.config``
    access blew up with 'MahavishnuApp' object has no attribute
    'app' the moment the call was made with a MahavishnuApp
    instance.

    The two shapes differ in where the config hangs, so both are
    resolved here rather than at the call site:

    - ``MahavishnuApp`` exposes ``.config`` directly.
    - ``FastMCPServer`` exposes ``.app.config`` — it has no
      top-level ``.config`` attribute.

    Reading only ``server.config`` therefore returned None for every
    ``FastMCPServer`` caller, which silently skipped the whole
    ``terminal_*`` tool group (the group is gated on a non-None
    terminal manager).
    """
    try:
        # Defensive: server may be FastMCPServer (config under ``.app``)
        # or MahavishnuApp (config at the top level). The historical
        # annotation was wrong, so resolve both shapes.
        config = getattr(server, "config", None)
        if config is None:
            app = getattr(server, "app", None)
            config = getattr(app, "config", None)
        if config is None:
            logger.warning("init_terminal_manager: server has no .config attribute")
            return None
        terminal_config = config.terminal
        mcp_client = getattr(server, "mcp_client", None)
        if mcp_client is None:
            # FastMCPServer keeps the client on its app, not on itself.
            app = getattr(server, "app", None)
            mcp_client = getattr(app, "mcp_client", None)
        adapter = _resolve_terminal_adapter(terminal_config, mcp_client)

        manager = TerminalManager(adapter, terminal_config)
        logger.info(
            "Terminal manager initialized with %s adapter (max_concurrent=%s)",
            adapter.adapter_name,
            terminal_config.max_concurrent_sessions,
        )
        return manager
    except _TERMINAL_MANAGER_ERRORS as exc:
        logger.error("Failed to initialize terminal manager: %s", exc)
        return None


def _register_skills_signer_tools(server: FastMCPServer) -> None:
    """Phase 1.5 + Phase 1 — register the skills_signer tools group.

    Phase 1.5 wires the feed state singleton (the actual signer init
    runs in ``start()`` per §10.3.2 option c — mahavishnu has no async
    lifespan). Phase 1 adds ``list_skills`` / ``get_skill`` MCP tools
    here. Per plan §10.3.6 the new group goes through REGISTRATION_MAP
    rather than the inline _register_tools() block.

    Args:
        server: the FastMCPServer wrapper. The /health route is
            already registered at __init__ time (early-probe design);
            the singleton signer feed state lives in
            ``mahavishnu.mcp.signer_feed`` and is constructed by
            ``init_signer_feed_state()`` inside ``start()`` after the
            FastMCP app is built.
    """
    from ..mcp.tools.skill_tools import register_skill_tools

    register_skill_tools(server.server)
    logger.info(
        "Registered skill_tools (mahavishnu_list_skills + mahavishnu_get_skill)"
    )


def _register_agents_tools(server: FastMCPServer) -> None:
    """Phase 3 — register the agents tools group.

    Adds ``mahavishnu_list_agents`` / ``mahavishnu_get_agent`` MCP tools.
    Per plan §10.3.6 the new group goes through REGISTRATION_MAP rather
    than the inline _register_tools() block.

    Agents share the same signer feed state as Phase 1 skills_signer
    (per plan §11 B-6 — agents are an even larger RCE surface than
    skills because the body IS the system prompt; same ed25519
    verification chain applies).

    Args:
        server: the FastMCPServer wrapper. The /health route is
            already registered at __init__ time (early-probe design);
            the singleton signer feed state lives in
            ``mahavishnu.mcp.signer_feed`` and is constructed by
            ``init_signer_feed_state()`` inside ``start()`` after the
            FastMCP app is built.
    """
    from ..mcp.tools.agents_tools import register_agents_tools

    register_agents_tools(server.server)
    logger.info(
        "Registered agents_tools (mahavishnu_list_agents + mahavishnu_get_agent)"
    )


def _register_dispatch_specialist_tools(server: FastMCPServer) -> None:
    """Phase 3 task #5 (H-3) — register the dispatcher MCP tools.

    Adds ``mahavishnu_dispatch_specialist(server, task_type)`` and
    ``mahavishnu_list_specialists(server)`` so workflows can resolve
    a specialist agent by category without hard-coding the canonical
    name. Without this dispatcher the new Phase 3 specialists
    (mcp-specialist, crackerjack-specialist, session-buddy-specialist)
    are discoverable but never invoked from a workflow.

    Args:
        server: the FastMCPServer wrapper (see ``_register_agents_tools``
            for the lifespan design).
    """
    from ..mcp.tools.dispatch_specialist import register_dispatch_specialist

    register_dispatch_specialist(server.server)
    logger.info(
        "Registered dispatch_specialist "
        "(mahavishnu_dispatch_specialist + mahavishnu_list_specialists)"
    )


#: Producer behind each MCP-local feed. The /health body carries this as
#: the feed's ``source`` so an operator can name what populates it.
_COMPONENT_FEED_SOURCES: dict[str, str] = {
    "eval": "mahavishnu.mcp.eval_feed.record_eval_cycle",
    "skills_signer": "mahavishnu.mcp.signer_feed.init_signer_feed_state",
    "hook_bridge": "mahavishnu.bodai_hook_bridge._publish",
    "plan_index": "mahavishnu.plan_index.cron_core.run_rebuild_cycle",
    "task_orphan_sweeper": (
        "mahavishnu.mcp.sweepers.task_orphan_sweeper.TaskOrphanSweeper"
    ),
    "dlq": "mahavishnu.core.dead_letter_queue.DeadLetterQueue.persist_state",
    "recall_benchmark": "mahavishnu.benchmarks.recall.run.publish",
    "tool_annotations": (
        "mcp_common.health.tool_annotations.collect_tool_annotations_health"
    ),
}


def _emit_dlq_depth(counts: dict[str, int]) -> None:
    """Publish DLQ depth gauges for the Prometheus health surface."""
    try:
        from mahavishnu.core.dlq_metrics import get_dlq_metrics

        get_dlq_metrics().record_depth(counts)
    except Exception:  # health metric emit is best effort
        logger.exception("Failed to emit DLQ depth metric")


async def _read_dlq_counts() -> tuple[dict[str, int], bool]:
    """Read dead-letter queue pending/retrying/exhausted counts from state.

    Returns the counts and whether the state file was readable and parsable.
    A missing state file counts as an empty, healthy queue.
    """
    from mahavishnu.core.dlq_integration import DLQ_STATE_PATH

    counts = {"pending": 0, "retrying": 0, "exhausted": 0, "total": 0}
    try:
        text = await asyncio.to_thread(DLQ_STATE_PATH.read_text, encoding="utf-8")
    except FileNotFoundError:
        return counts, True
    except OSError:
        logger.exception("Failed to read dead letter queue state %s", DLQ_STATE_PATH)
        return counts, False
    try:
        payload = json.loads(text)
    except ValueError, TypeError:
        logger.exception("Failed to parse dead letter queue state %s", DLQ_STATE_PATH)
        return counts, False
    items = payload.get("tasks", []) if isinstance(payload, dict) else []
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            counts["total"] += 1
            status = item.get("status")
            if status in counts and status != "total":
                counts[status] += 1
    return counts, True


async def _refresh_dlq_depth_metric() -> None:
    """Publish current DLQ depth gauges for a Prometheus ``/metrics`` scrape."""
    counts, _readable = await _read_dlq_counts()
    _emit_dlq_depth(counts)


async def _dlq_depth_check() -> dict[str, Any]:
    """Report dead-letter queue pending/exhausted depth from the state file."""
    counts, readable = await _read_dlq_counts()
    _emit_dlq_depth(counts)
    base: dict[str, Any] = {
        "feed": "dlq",
        "source": _COMPONENT_FEED_SOURCES["dlq"],
        **counts,
    }
    if not readable:
        return {**base, "ok": False, "status": "degraded"}
    return {**base, "ok": True, "status": "healthy"}


async def _tool_annotations_check(server: object) -> dict[str, Any]:
    """Report the ``tool_annotations`` feed for the served ``tools/list``.

    Phase 4 of the fleet memory retrieval quality plan (REQ-FLEETMEM-004):
    every served tool should carry the four ``ToolAnnotations`` hints.
    The measurement runs against the underlying FastMCP server (not the
    wrapper) so its ``ToolAnnotationsTransform`` has applied, and the
    ``mcp_common.tool.annotation_missing`` counter lands on the private
    health registry the ``/metrics`` route already scrapes.

    A listing failure must not break ``/health``: it records a degraded
    entry with a reason code instead of raising.
    """
    from mcp_common.health.tool_annotations import collect_tool_annotations_health

    from mahavishnu.core.health_aggregator import get_health_metrics_registry

    source = _COMPONENT_FEED_SOURCES["tool_annotations"]
    target = getattr(server, "server", server)
    try:
        entry = await collect_tool_annotations_health(
            target,
            registry=get_health_metrics_registry(),
            repo="mahavishnu",
        )
    except Exception:  # health probe must never break /health
        logger.exception("tool_annotations health measurement failed")
        return {
            "ok": False,
            "status": "degraded",
            "healthy": False,
            "reason_codes": ["tool_listing_failed"],
            "feed": "tool_annotations",
            "source": source,
            "entities_count": 0,
            "last_updated_timestamp": None,
            "cycles_total": 0,
            "errors_total": 1,
            "annotated_count": 0,
            "total_count": 0,
            "missing_count": 0,
        }
    status = str(entry.get("status", ""))
    return {
        **entry,
        # warming_up (an empty, not-yet-populated listing) is operational
        # on /health, matching the other MCP-local feeds.
        "ok": bool(entry.get("healthy")) or status == "warming_up",
        "feed": "tool_annotations",
        "source": source,
    }


async def collect_component_checks(server: FastMCPServer) -> dict[str, dict[str, Any]]:
    """Collect the MCP-local feed checks the canonical aggregator does not own.

    The canonical aggregator covers the three subsystem feeds (storage,
    message_bus, adapters). The signer, plan-index and orphan-sweeper
    feeds are owned by this module, so they are collected here and
    merged into the shared body by
    :func:`mahavishnu.core.health_aggregator.build_mahavishnu_health_body`.

    Both the HTTP ``GET /health`` route and the MCP ``get_health`` tool
    call this, so the two surfaces report the same component checks.

    During the warm-up window before ``start()`` completes
    ``init_signer_feed_state()``, a feed that has not been constructed
    yet reports ``ok: True`` with a "warming up" status (not a degraded
    error) so the launchd healthcheck wrapper
    (``launch_with_healthcheck.sh``) does not kill the process during
    the slow Akosha round-trips that complete the warm-up.
    """
    from mahavishnu.benchmarks.recall.feed import get_recall_feed_state
    from mahavishnu.mcp.eval_feed import get_eval_feed_state
    from mahavishnu.mcp.hook_bridge_feed import get_hook_bridge_feed_state
    from mahavishnu.mcp.signer_feed import get_signer_feed_state
    from mahavishnu.plan_index.health import get_plan_index_feed_state

    checks: dict[str, dict[str, Any]] = {}

    # Model evaluation feed (mcp-backend-wiring-discipline 4-signal
    # contract). None means the lifespan has not installed the state
    # yet, so report "warming up" rather than degraded — the same
    # contract the signer feed uses.
    eval_state = get_eval_feed_state()
    if eval_state is None:
        checks["eval"] = {
            "ok": True,
            "status": "warming_up",
            "feed": "eval",
            "source": _COMPONENT_FEED_SOURCES["eval"],
        }
    else:
        checks["eval"] = {
            **eval_state.as_dict(),
            "source": _COMPONENT_FEED_SOURCES["eval"],
        }

    # Phase 1.5 — the skills_signer feed (per plan §10.3.3). Mirrors the
    # signer_feed.SignerFeedState ``warm``-flag contract: cold = always
    # ok, hot = feed invariant.
    state = get_signer_feed_state()
    if state is None:
        checks["skills_signer"] = {
            "ok": True,
            "status": "warming_up",
            "feed": "skills_signer",
            "source": _COMPONENT_FEED_SOURCES["skills_signer"],
        }
    else:
        checks["skills_signer"] = {
            **state.as_dict(),
            "source": _COMPONENT_FEED_SOURCES["skills_signer"],
        }

    # Hook-bridge feed (mcp-backend-wiring-discipline 4-signal contract).
    # Telemetry, not a gate: the bridge's bus publish is non-blocking, so
    # its failures show up in the counters and never in ``ok``. None means
    # the lifespan has not installed the state yet — "warming up".
    hook_bridge_state = get_hook_bridge_feed_state()
    if hook_bridge_state is None:
        checks["hook_bridge"] = {
            "ok": True,
            "status": "warming_up",
            "feed": "hook_bridge_feed",
            "source": _COMPONENT_FEED_SOURCES["hook_bridge"],
        }
    else:
        checks["hook_bridge"] = {
            **hook_bridge_state.as_dict(),
            "source": _COMPONENT_FEED_SOURCES["hook_bridge"],
        }

    # Task 13 — plan_index feed (mcp-backend-wiring-discipline 4-signal
    # contract). None means no rebuild cycle has run on this process
    # yet, so report "warming up" rather than degraded.
    plan_state = get_plan_index_feed_state()
    if plan_state is None:
        checks["plan_index"] = {
            "ok": True,
            "status": "warming_up",
            "feed": "plan_index",
            "source": _COMPONENT_FEED_SOURCES["plan_index"],
        }
    else:
        checks["plan_index"] = {
            **plan_state.as_dict(),
            "source": _COMPONENT_FEED_SOURCES["plan_index"],
        }

    # Task 10 — task_orphan_sweeper feed. The sweeper is wired in
    # ``mahavishnu.mcp.lifecycle.start_server``; ``server._task_orphan_sweeper``
    # is only present when start_server ran to the spawn point. When
    # absent, report "warming up" so a test that constructs the server
    # by hand does not flip /health to degraded before the sweeper gets
    # attached. When present, evaluate ``health()`` (a coroutine that
    # returns False after 3 consecutive read failures).
    sweeper = getattr(server, "_task_orphan_sweeper", None)
    if sweeper is None:
        checks["task_orphan_sweeper"] = {
            "ok": True,
            "status": "warming_up",
            "feed": "task_orphan_sweeper",
            "source": _COMPONENT_FEED_SOURCES["task_orphan_sweeper"],
        }
    else:
        sweeper_ok = await sweeper.health()
        checks["task_orphan_sweeper"] = {
            "ok": bool(sweeper_ok),
            "status": "healthy" if sweeper_ok else "degraded",
            "feed": "task_orphan_sweeper",
            "source": _COMPONENT_FEED_SOURCES["task_orphan_sweeper"],
            # The sweeper's own counters. Without them a healthy check
            # cannot distinguish a working sweeper from one whose group
            # holds 18,198 zombie pending entries and 437 leaked
            # consumers — which is exactly what the live system reported
            # as "healthy" for months.
            **sweeper.feed_state(),
        }

    checks["dlq"] = await _dlq_depth_check()
    checks["tool_annotations"] = await _tool_annotations_check(server)

    # Recall benchmark feed (mcp-backend-wiring-discipline 4-signal
    # contract). The runner publishes in its own process, so the state
    # is read from disk. None means no baseline has been published yet —
    # "warming up" rather than degraded.
    recall_state = get_recall_feed_state()
    if recall_state is None:
        checks["recall_benchmark"] = {
            "ok": True,
            "status": "warming_up",
            "feed": "recall_benchmark",
            "source": _COMPONENT_FEED_SOURCES["recall_benchmark"],
        }
    else:
        checks["recall_benchmark"] = {
            **recall_state.as_dict(),
            "source": _COMPONENT_FEED_SOURCES["recall_benchmark"],
        }

    return checks


async def build_server_health_body(
    server: FastMCPServer,
    *,
    version: str,
    repo: str = "mahavishnu",
    service_name: str = "mahavishnu",
) -> tuple[dict[str, Any], int]:
    """Build the canonical health body for a running server.

    Shared by the HTTP ``/health`` route and ``mahavishnu_pool_health``
    so both read the same component checks, uptime, and resolved
    settings (``app.config``).
    """
    from ..core.health_aggregator import build_mahavishnu_health_body

    component_checks = await collect_component_checks(server)
    startup_time = getattr(server, "_startup_time", None)
    uptime = (
        (dt.datetime.now(dt.UTC) - startup_time).total_seconds()
        if startup_time is not None
        else 0.0
    )
    app = getattr(server, "app", None)
    settings = getattr(app, "config", None)
    return build_mahavishnu_health_body(
        repo=repo,
        service_name=service_name,
        version=version,
        uptime_seconds=uptime,
        component_checks=component_checks,
        settings=settings,
    )


def register_health_endpoint(server: FastMCPServer, version: str) -> None:
    """Register HTTP health endpoints on the FastMCP server."""

    @server.server.custom_route("/health", methods=["GET"])
    async def health_check(request=None) -> JSONResponse:
        # The body comes from the shared builder so this route and the
        # MCP ``get_health`` tool cannot disagree. Before this, the
        # route hand-rolled its own check set and never called the
        # canonical aggregator — one process answered HTTP 200 "ok"
        # and MCP 503 "degraded" at the same instant.
        body, status_code = await build_server_health_body(server, version=version)
        return JSONResponse(body, status_code=status_code)

    @server.server.custom_route("/healthz", methods=["GET"])
    async def healthz_check(request=None) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @server.server.custom_route("/metrics", methods=["GET"])
    async def metrics_endpoint(request=None):
        from monitoring.metrics import metrics_endpoint as prometheus_metrics_endpoint

        await _refresh_dlq_depth_metric()
        return await prometheus_metrics_endpoint()


async def _register_core_integration_tools(
    server: FastMCPServer, methods_set: set[str]
) -> None:
    if (
        server.terminal_manager is not None
        and "_register_terminal_tools" in methods_set
    ):
        from ..mcp.tools.terminal_tools import register_terminal_tools

        register_terminal_tools(
            server.server, server.terminal_manager, getattr(server, "mcp_client", None)
        )
        logger.info("Registered 12 terminal management tools with MCP server")

    if "_register_session_buddy_tools" in methods_set:
        from ..mcp.tools.session_buddy_tools import register_session_buddy_tools

        register_session_buddy_tools(
            server.server,
            server.app,
            getattr(server, "mcp_client", None),
            rbac_manager=getattr(server.app, "rbac_manager", None),
        )
        logger.info("Registered Session Buddy integration tools with MCP server")

    if "_register_git_analytics_tools" in methods_set:
        from ..mcp.tools.git_analytics import register_git_analytics_tools

        register_git_analytics_tools(
            server.server,
            getattr(server, "mcp_client", None),
            rbac_manager=getattr(server.app, "rbac_manager", None),
        )
        logger.info("Registered 3 Git analytics tools with MCP server")

    if "_register_repository_messaging_tools" in methods_set:
        from ..mcp.tools.repository_messaging_tools import (
            register_repository_messaging_tools,
        )

        register_repository_messaging_tools(
            server.server, server.app, getattr(server, "mcp_client", None)
        )
        logger.info("Registered repository messaging tools with MCP server")


async def _register_worker_pool_tools(
    server: FastMCPServer, methods_set: set[str]
) -> None:
    """Coordinate registration of the worker/pool/OTel tool groups.

    Each sub-registration is its own function so this dispatcher stays
    flat (C901). Returning early on "name not in methods_set" is a
    precondition guard, not a domain branch.
    """
    if "_register_worker_tools" in methods_set:
        _register_worker_block(server)
    if "_register_worker_contract_tools" in methods_set:
        _register_worker_contract_block(server)
    if "_register_pool_tools" in methods_set:
        _register_pool_block(server)
    if "_register_otel_tools" in methods_set:
        _register_otel_block(server)


def _register_worker_block(server: FastMCPServer) -> None:
    """Register ``register_worker_tools`` if enabled and a manager is present."""
    if not getattr(server.app.config, "workers_enabled", True):
        logger.info("Worker orchestration disabled, skipping tool registration")
        return
    worker_manager = getattr(server.app, "_worker_manager", None)
    if worker_manager is None:
        logger.warning("Worker manager not initialized, skipping worker tools")
        return
    from ..mcp.tools.worker_tools import register_worker_tools

    register_worker_tools(server.server, worker_manager)
    logger.info("Registered 9 worker orchestration tools with MCP server")


def _register_pool_block(server: FastMCPServer) -> None:
    """Register ``register_pool_tools`` if enabled and a manager is present."""
    if not getattr(server.app.config, "pools_enabled", True):
        logger.info("Pool management disabled, skipping tool registration")
        return
    pool_manager = getattr(server.app, "pool_manager", None)
    if pool_manager is None:
        logger.warning("Pool manager not initialized, skipping pool tools")
        return
    from ..mcp.tools.pool_tools import register_pool_tools

    register_pool_tools(
        server.server,
        pool_manager,
        server=server,
        app=server.app,
        workflow_state_manager=getattr(server.app, "workflow_state_manager", None),
    )
    logger.info("Registered 10 pool management tools with MCP server")


def _register_worker_contract_block(server: FastMCPServer) -> None:
    """Register the durable-worker contract tool group.

    The block is intentionally defensive: if the contract package, the
    required persistence backends, or the eventbus producer is unavailable
    at boot, it falls back to a no-op manager so the MCP server can still
    start with the rest of the tool profile intact. Tools exposed by this
    group surface ``state="manager_unconfigured"`` in that mode.

    When tmux is on PATH, a real :class:`DurableWorkerManager` is built via
    :func:`_try_build_durable_worker_manager` and stashed on
    ``server.app._durable_worker_manager`` so worker-contract tools can
    actually exercise the 26-task contract (FIX-FIRST #1 of the
    durable-local-workers whole-branch review).
    """
    from ..mcp.tools.worker_contract_tools import register_worker_contract_tools

    durable_worker_manager = _try_build_durable_worker_manager()
    if durable_worker_manager is None:
        logger.warning(
            "durable worker manager unavailable (tmux missing); "
            "worker-contract tools will report manager_unconfigured"
        )
        durable_worker_manager = _build_noop_worker_manager()
    else:
        # ty: ignore[invalid-assignment] — _durable_worker_manager is set dynamically on the wrapper
        server.app._durable_worker_manager = durable_worker_manager
    register_worker_contract_tools(server.server, durable_worker_manager)
    logger.info("Registered 7 worker-contract tools with MCP server")


def _try_build_durable_worker_manager() -> Any:
    """Build a :class:`DurableWorkerManager` when tmux is available.

    Returns ``None`` when tmux is not on PATH or any constructor import
    fails. CI / dev containers without Homebrew stay green; production
    hosts with tmux on PATH get a real manager wired into the
    worker-contract tool surface.

    The publisher is the contract's canonical implementation
    (:class:`mahavishnu.workers.contract.publisher.CanonicalEnvelopePublisher`),
    which already speaks the ``EventPublisher.emit(payload, topic)``
    signature and builds the canonical ``EventEnvelope`` shape.
    """
    if shutil.which("tmux") is None:
        return None
    try:
        import pathlib

        from ..terminal.manager import _enqueue_to_eventbridge
        from ..workers.contract.manager import DurableWorkerManager
        from ..workers.contract.publisher import CanonicalEnvelopePublisher
        from ..workers.contract.store import WorkerRecordStore

        store = WorkerRecordStore(
            pathlib.Path.home() / ".mahavishnu" / "worker-sessions"
        )
        publisher = CanonicalEnvelopePublisher(
            source="mahavishnu.terminal",
            sink=_enqueue_to_eventbridge,
        )
        return DurableWorkerManager(
            store=store,
            publisher=publisher,
            socket_dir=pathlib.Path.home() / ".mahavishnu" / "tmux",
        )
    except _DURABLE_MANAGER_ERRORS as exc:
        logger.warning("Failed to build durable worker manager: %s", exc)
        return None


def _build_noop_worker_manager() -> Any:
    """Return a no-op stand-in when real durable-worker infra is unavailable.

    The shim satisfies the protocol surface that
    :func:`register_worker_contract_tools` touches (``spawn``, ``status``,
    ``capture_output``, ``send_input``, ``cancel``, ``reap``, optional
    ``pane_command``) without making tmux or the EventBus hard requirements
    at boot.
    """
    from ..workers.contract.state import WorkerLifecycleState

    class _NoopResult:
        text = ""
        next_offset = 0
        truncated = False
        pane_alive = False

    class _NoopRecord:
        """Stand-in record with the durable-record attribute surface."""

        worker_id = "noop"
        worker_type = "noop"
        backend = "noop"
        tmux = None
        state = WorkerLifecycleState.REAPED
        created_at = dt.datetime.now(dt.UTC)
        last_seen_at = dt.datetime.now(dt.UTC)
        last_output_offset = 0
        claude_session = None
        last_exit_code = None
        metadata: dict = field(default_factory=dict)

        def model_dump(self) -> dict:
            return {}

    class _NoopSpawnResult:
        worker_id = "noop"
        record = _NoopRecord()
        pane = ""

    class _NoopManager:
        def spawn(self, **_kwargs: Any) -> Any:
            return _NoopSpawnResult()

        def status(self, worker_id: str) -> Any:
            return None

        def capture_output(self, worker_id: str, **_kw: Any) -> Any:
            return _NoopResult()

        def send_input(self, worker_id: str, text: str, **_kw: Any) -> bool:
            return False

        def cancel(self, worker_id: str, **_kw: Any) -> bool:
            return False

        def reap(self, worker_id: str) -> None:
            return None

    return _NoopManager()


def _register_otel_block(server: FastMCPServer) -> None:
    """Register OTel tools when Akosha's storage layer is importable.

    Wrapped to remain robust against upstream Akosha import failures
    (e.g. broken Pydantic forward references) so the MCP server can still
    start with the rest of the tool profile intact.
    """
    import importlib.util

    try:
        akosha_spec = importlib.util.find_spec("akosha.storage")
    except _OTEL_SPEC_ERRORS as exc:
        logger.warning("Skipping OTel tool registration: akosha import failed: %s", exc)
        return

    if akosha_spec is None:
        logger.info("HotStore not available, skipping OTel tool registration")
        return

    try:
        from ..mcp.tools.otel_tools import register_otel_tools

        register_otel_tools(
            server.server, server.app, getattr(server, "mcp_client", None)
        )
        logger.info("Registered 4 OTel trace management tools with MCP server")
    except _OTEL_REGISTER_ERRORS as exc:
        logger.warning("Skipping OTel tool registration after spec found: %s", exc)


async def _register_optional_tools(
    server: FastMCPServer, methods_set: set[str]
) -> None:
    """Register optional tool groups gated by ``methods_set`` plus the HTTP mounts.

    Each gated registration is its own function so this dispatcher stays
    flat (C901). A2A is not gated by ``methods_set``; it's gated by
    ``a2a.enabled`` in app config.

    The two HTTP-app mounts are registered here, in this order, and the
    order is load-bearing: the durable webhook receiver first, the A2A
    catch-all second. See :func:`_patch_http_app_mounts`.
    """
    for tool_name, registrar in _OPTIONAL_TOOL_BLOCKS:
        if tool_name in methods_set:
            registrar(server)
    _register_durable_webhooks_block(server)
    _register_a2a_routes_block(server)


def _register_self_improvement_block(server: FastMCPServer) -> None:
    from ..mcp.tools.self_improvement_tools import register_self_improvement_tools

    register_self_improvement_tools(server.server, server.app)


def _register_clone_block(server: FastMCPServer) -> None:
    from ..mcp.tools.clone_tools import register_clone_tools

    register_clone_tools(server.server, server.app)
    logger.info("Registered 3 clone detection and refactoring tools with MCP server")


def _register_goal_team_block(server: FastMCPServer) -> None:
    from ..core.feature_flags import is_feature_enabled

    if not (is_feature_enabled("enabled") and is_feature_enabled("mcp_tools_enabled")):
        logger.info("Goal-Driven Teams tools disabled, skipping tool registration")
        return
    from ..mcp.tools.goal_team_tools import register_goal_team_tools

    register_goal_team_tools(server.server)
    logger.info("Registered 3 goal-driven team tools with MCP server")


def _register_treesitter_block(server: FastMCPServer) -> None:
    try:
        from ..mcp.tools.treesitter_tools import register_treesitter_tools

        register_treesitter_tools(server.server)
        logger.info("Registered 7 tree-sitter code analysis tools with MCP server")
    except ImportError as exc:
        logger.info("Tree-sitter tools not available: %s", exc)


def _register_pycharm_block(server: FastMCPServer) -> None:
    try:
        from ..mcp.tools.pycharm_tools import register_pycharm_tools

        register_pycharm_tools(server.server, server.app)
        logger.info("Registered 8 PyCharm IDE tools with MCP server")
    except ImportError as exc:
        logger.warning("PyCharm tools not available: %s", exc)


def _register_primitive_block(server: FastMCPServer) -> None:
    try:
        from ..mcp.tools.primitive_tools import register_primitive_tools

        register_primitive_tools(server.server)
        logger.info(
            "Registered 2 primitive introspection tools (list_primitives, show_primitive) with MCP server"
        )
    except ImportError as exc:
        logger.warning("Primitive tools not available: %s", exc)


def _register_eval_tools_block(server: FastMCPServer) -> None:
    """Register the model-evaluation tool group.

    The group is registered only when evaluation is enabled
    (``EvalSettings.enabled``); the registrar itself makes that call, so
    a disabled evaluation does not put three tools in ``tools/list`` that
    can only return "evaluation disabled".

    Args:
        server: The FastMCPServer wrapper.
    """
    try:
        from ..mcp.tools.eval_tools import register_eval_tools

        if register_eval_tools(server.server):
            logger.info(
                "Registered eval tools (eval_register_dataset + eval_run_suite + eval_get_run)"
            )
    except ImportError as exc:
        logger.warning("Eval tools not available: %s", exc)


def _register_capability_block(server: FastMCPServer) -> None:
    """Register capability tools + MCP-backed mahavishnu_get_capability_result reader.

    Also wires ``mahavishnu_get_capability_result(trace_id)`` when MCP is reachable.
    The MCP-wired tool is skipped (with a WARN log) if the substrate is
    not configured or the HTTP probe fails; the four core tools above
    still register successfully in that mode.
    """
    from ..core.bootstrap import resolve_mcp_url
    from ..core.mcp_bridge import MCPClient
    from ..mcp.tools.capability_tools import register_capability_tools
    from ..mcp.tools.get_capability_result_tool import register_get_capability_result

    def _capability_mcp_client() -> MCPClient | None:
        client = getattr(server, "mcp_client", None) or getattr(
            server.app, "_mcp_client", None
        )
        if client is not None:
            return cast("MCPClient", client)
        try:
            return MCPClient(
                base_url=resolve_mcp_url(server.app.config),
                timeout=10.0,
                internal=True,
            )
        except _MCP_CLIENT_ERRORS:
            return None

    register_capability_tools(
        server.server,
        server.app.config,
        rbac_manager=getattr(server.app, "rbac_manager", None),
        adapters_provider=lambda: getattr(server.app, "adapters", None),
        mcp_client_provider=_capability_mcp_client,
    )
    logger.info("Registered 4 capability tools with MCP server")

    # Wire mahavishnu_get_capability_result against the MCP substrate when reachable.
    # Skipped silently (with WARN) when MCP is offline so the other 4 tools
    # still register; the call site at ``register_get_capability_result``
    # raises TypeError on mcp=None, which is why we cannot default here.
    mcp = _capability_mcp_client()
    if mcp is None:
        logger.warning(
            "Skipping mahavishnu_get_capability_result registration: no MCP client available"
        )
        return

    try:
        register_get_capability_result(server.server, mcp=mcp)
        logger.info("Registered mahavishnu_get_capability_result tool with MCP server")
    except _CAPABILITY_REGISTER_ERRORS as exc:
        logger.warning(
            "Skipping mahavishnu_get_capability_result registration after MCP init: %s",
            exc,
        )


def _register_hybrid_search_block(server: FastMCPServer) -> None:
    """Register only ``mahavishnu_hybrid_search`` at the STANDARD tier."""
    from ..mcp.tools.search_tools import register_hybrid_search_tool

    register_hybrid_search_tool(server.server)
    logger.info("Registered mahavishnu_hybrid_search (standard profile)")


def _register_search_block(server: FastMCPServer) -> None:
    """Register the search-tools group (mahavishnu_hybrid_search + mahavishnu_cross_repo_search).

    v1 plan Phase 1 ships ``mahavishnu_cross_repo_search`` as a peer to the
    pre-existing ``mahavishnu_hybrid_search``. Both live in
    ``mahavishnu/mcp/tools/search_tools.py``. The registration function
    was wired into neither ``_OPTIONAL_TOOL_BLOCKS`` (CLI path) nor
    ``REGISTRATION_MAP`` (W0 path), so the search tool group was never
    registered on the running MCP server. This block restores it.
    """
    from ..mcp.tools.search_tools import register_search_tools

    register_search_tools(server.server, include_hybrid_search=False)
    logger.info("Registered remaining search-tools group")


def _register_ecosystem_publish_url_block(server: FastMCPServer) -> None:
    """Register the ecosystem publish-URL tool (sibling-tool for crackerjack).

    Like ``_register_search_block`` above, this wires the tool into the
    LEGACY ``register_profile_tools`` path (``_OPTIONAL_TOOL_BLOCKS``)
    used by ``mahavishnu mcp start``. The W0 path's ``REGISTRATION_MAP``
    in ``profiles.py`` is a parallel registration surface — both must
    list this block, otherwise the CLI path silently drops it.
    """
    _register_ecosystem_publish_url_tool(server)


def _patch_http_app_mounts(
    server: FastMCPServer,
    mount: Callable[[Starlette], None],
) -> None:
    """Wrap ``http_app`` so ``mount`` runs against every app it builds.

    FastMCP builds a fresh Starlette app per ``http_app()`` call, so a
    mount has to be applied inside the wrapper rather than once at
    registration time.

    Each wrapper wraps the one registered before it, so mounts are
    applied in registration order. That order is load-bearing: Starlette
    resolves mounts in declaration order, and the A2A app is a catch-all
    mounted at ``/``. Declared first, it would swallow
    ``/durable-webhooks/webhook``. The durable receiver block therefore
    registers first and the A2A block second.

    The wrapper forwards every argument to the original ``http_app``
    rather than restating its signature, so a FastMCP release that adds
    a parameter cannot silently drop it on the patched path.
    """
    _orig_http_app = server.server.http_app

    def _patched_http_app(*args: Any, **kwargs: Any) -> StarletteWithLifespan:
        app = _orig_http_app(*args, **kwargs)
        mount(app)
        return app

    # The bound method's ``self`` parameter is implicit; binding is
    # handled by Python's descriptor protocol when callers access
    # ``server.server.http_app`` after this assignment.
    # Monkey-patching a bound-method slot is intrinsically type-hostile:
    # the LHS is typed as the bound method's signature (with `self`),
    # the RHS is a standalone callable. Cast to Any to escape; runtime is
    # unchanged because Python does not enforce signature compatibility
    # on attribute assignment. See AGENTS.md "no Any in tool inputs"
    # — this is a framework seam, not a tool input.
    server.server.http_app = cast("Any", _patched_http_app)


def _register_durable_webhooks_block(server: FastMCPServer) -> None:
    """Mount the durable webhook receiver on the HTTP app.

    The durable receiver is a production ingress, so it is mounted
    whenever the HTTP app is built — independently of ``a2a.enabled``.
    It used to live inside the A2A block, where the shipped
    configuration (``a2a.enabled: false``) skipped it: the receiver
    existed, was tested, and was never reachable.

    This block registers BEFORE the A2A block so the durable mount is
    declared before the A2A catch-all. See :func:`_patch_http_app_mounts`.
    """
    # req: REQ-WEBHOOK-001
    from ..webhooks import mount_durable_webhooks

    _patch_http_app_mounts(server, mount_durable_webhooks)


def _register_a2a_routes_block(server: FastMCPServer) -> None:
    """Mount the A2A server routes on the Starlette app when enabled.

    A2A is gated by ``a2a.enabled`` in app config (not by ``methods_set``),
    since it's a route mount rather than a tool registration.
    """
    a2a_config = getattr(server.app.config, "a2a", None)
    if not (a2a_config and a2a_config.enabled):
        return
    try:
        from ..a2a.server import build_a2a_router

        worker_manager = getattr(server.app, "_worker_manager", None)
        a2a_app = build_a2a_router(
            a2a_config,
            _make_a2a_execute_fn(worker_manager),
            auth_token=_resolve_a2a_auth_token(server),
        )

        # The A2A app is a catch-all mounted at "/". Starlette resolves
        # mounts in declaration order, so it must be declared AFTER the
        # durable webhook receiver or it swallows
        # "/durable-webhooks/webhook". Wrapping the current ``http_app``
        # preserves that order, because the durable block registered
        # first and its wrapper is the one this wrapper calls.
        # req: REQ-WEBHOOK-002
        _patch_http_app_mounts(server, lambda app: app.mount("/", a2a_app))
        logger.info(
            "Mounted A2A server routes (/.well-known/agent.json, /tasks/send, /tasks/sendSubscribe)"
        )
    except ImportError as exc:  # optional a2a module unavailable
        logger.warning("A2A server routes not mounted: %s", exc)


def _resolve_a2a_auth_token(server: FastMCPServer) -> str | None:
    """Return the shared secret if auth is enabled and configured, else ``None``."""
    auth_config = getattr(server.app.config, "auth", None)
    if auth_config and auth_config.enabled and auth_config.secret:
        return auth_config.secret
    return None


def _make_a2a_execute_fn(
    worker_manager: Any,
) -> Callable[[dict[str, Any]], Any]:
    """Build the A2A execute callback that fans out to the first worker."""
    from ..core.status import WorkerStatus
    from ..workers.base import WorkerResult

    async def _a2a_execute_fn(task: dict[str, Any]) -> Any:
        """Route inbound A2A task to the first available worker."""
        if worker_manager is None:
            return WorkerResult(
                worker_id="none",
                status=WorkerStatus.FAILED,
                error="No worker manager available",
            )
        worker_ids = worker_manager.list_worker_ids()
        if not worker_ids:
            return WorkerResult(
                worker_id="none",
                status=WorkerStatus.FAILED,
                error="No workers registered",
            )
        return await worker_manager.execute_task(worker_ids[0], task)

    return _a2a_execute_fn


# Mapping of ``methods_set`` keys to their per-block registrars. Defined
# after the block functions so static analyzers (ruff) can see all names
# resolved. The dispatcher iterates this at call time; Python resolves the
# registrar names lazily when the module body finishes loading.
def _register_kv_block(server: FastMCPServer) -> None:
    """Register the self-hosted KV group (4 tools).

    The KV tools are the plan_index lock store's backend. The plan_index
    subsystem is started in the server lifespan at **every** profile, so
    the group has to be installed at every tier — which is why it sits
    in ``MINIMAL_REGISTRATIONS``.
    """
    _register_kv_tools(server)


def _register_merge_tools_block(server: FastMCPServer) -> None:
    """Dispatch the merge-pipeline group into the legacy path.

    FULL-tier (see ``_register_merge_tools``), so the ``methods_set`` gate
    keeps it off MINIMAL and STANDARD, matching the W0 path.
    """
    _register_merge_tools(server)


def _register_bodai_activity_tools_block(server: FastMCPServer) -> None:
    """Dispatch the event-bus activity group into the legacy path.

    STANDARD-tier (see ``_register_bodai_activity_tools``), so the
    ``methods_set`` gate keeps it off MINIMAL and admits it at STANDARD
    and FULL, matching the W0 path.
    """
    _register_bodai_activity_tools(server)


def _register_audit_health_tools_block(server: FastMCPServer) -> None:
    """Dispatch the fleet-wide audit_health group into the legacy path.

    Like ``_register_search_block`` above: this wires a group into the
    LEGACY ``register_profile_tools`` path (``_OPTIONAL_TOOL_BLOCKS``)
    used by ``mahavishnu mcp start``. The W0 path's ``REGISTRATION_MAP``
    in ``profiles.py`` is a parallel registration surface — both must
    list this group, otherwise the CLI path silently drops it.

    ``_register_audit_health_tools`` is in ``MAHAVISHNU_MANDATORY_GROUPS`` and in every
    ``PROFILE_REGISTRATIONS`` tier, so the ``methods_set`` gate in
    ``_register_optional_tools`` dispatches it at every tier.
    """
    _register_audit_health_tools(server)


def _register_budget_tools_block(server: FastMCPServer) -> None:
    """Dispatch the budget group into the legacy path.

    STANDARD-tier (see ``_register_budget_tools``), so the ``methods_set``
    gate keeps it off the MINIMAL profile, matching the W0 path.
    """
    _register_budget_tools(server)


def _register_plan_tools_block(server: FastMCPServer) -> None:
    """Dispatch the plan-index group into the legacy path.

    FULL-tier (see ``_register_plan_tools``), so the ``methods_set`` gate
    keeps it off MINIMAL and STANDARD, matching the W0 path.
    """
    _register_plan_tools(server)


_OPTIONAL_TOOL_BLOCKS: tuple[tuple[str, Callable[[FastMCPServer], None]], ...] = (
    ("_register_self_improvement_tools", _register_self_improvement_block),
    ("_register_clone_tools", _register_clone_block),
    ("_register_goal_team_tools", _register_goal_team_block),
    ("_register_treesitter_tools", _register_treesitter_block),
    ("_register_pycharm_tools", _register_pycharm_block),
    ("_register_primitive_tools", _register_primitive_block),
    ("_register_capability_tools", _register_capability_block),
    ("_register_hybrid_search_tool", _register_hybrid_search_block),
    ("_register_search_tools", _register_search_block),
    # Event-bus activity tool — reads the Oneiric EventBridge stream and
    # groups envelopes by publishing source. STANDARD-tier, so the
    # ``methods_set`` gate keeps it off MINIMAL and admits it at STANDARD
    # and FULL, matching the W0 path.
    ("_register_bodai_activity_tools", _register_bodai_activity_tools_block),
    # Merge-pipeline tool — runs the trunk-based merge cycle for one
    # worktree. FULL-tier, so the ``methods_set`` gate keeps it off
    # MINIMAL and STANDARD, matching the W0 path.
    ("_register_merge_tools", _register_merge_tools_block),
    # Ecosystem publish-URL tool — sibling surface for crackerjack's
    # layered publish-URL resolution. Read-only, no auth gate.
    ("_register_ecosystem_publish_url_tool", _register_ecosystem_publish_url_block),
    # Self-hosted KV — the plan_index lock store's backend. The group is
    # in MINIMAL_REGISTRATIONS, so it is dispatched at every tier.
    ("_register_kv_tools", _register_kv_block),
    # Model evaluation — the eval tool group. STANDARD-tier: the eval
    # subsystem is operator-facing, not infrastructure-critical, so it
    # is not part of the MINIMAL profile.
    ("_register_eval_tools", _register_eval_tools_block),
    # Fleet-wide mahavishnu_audit_health. Mandatory tier — dispatched at every
    # profile, matching MAHAVISHNU_MANDATORY_GROUPS.
    ("_register_audit_health_tools", _register_audit_health_tools_block),
    # Budget enforcement. STANDARD-tier, matching STANDARD_REGISTRATIONS.
    ("_register_budget_tools", _register_budget_tools_block),
    # Plan index (mahavishnu_plan_list/show/search/vitals/rebuild_status).
    # FULL-tier, matching FULL_REGISTRATIONS.
    ("_register_plan_tools", _register_plan_tools_block),
)


async def register_profile_tools(server: FastMCPServer, methods_set: set[str]) -> None:
    """Register the profile-gated MCP tool groups on the server.

    This legacy path now mirrors the canonical W0 helper surface
    (``REGISTRATION_MAP`` in ``mahavishnu/mcp/tools/profiles.py``): every
    group the W0 helper registers — including the Phase 1.5 skills_signer
    (mandatory at MINIMAL), Phase 3 agents + dispatch specialist, and the
    14 ``jot_*`` trampoline keys — is also registered here. If any runtime
    path falls back to this legacy path, those groups MUST still be wired;
    silently dropping them leaves skills_signer signing, the jot inbox,
    and the new Phase 3 specialists (mcp/crackerjack/session-buddy)
    unreachable.
    """
    await _register_core_integration_tools(server, methods_set)
    await _register_worker_pool_tools(server, methods_set)
    await server.register_worktree_tools()
    await _register_optional_tools(server, methods_set)

    from ..mcp.tools.ecosystem_state_tools import register_ecosystem_state_tools
    from ..mcp.tools.ecosystem_tools import register_ecosystem_tools
    from ..mcp.tools.health_tools import register_health_tools
    from ..mcp.tools.jot_tools import register as _register_jot_tools
    from ..mcp.tools.webhook_tools import register_webhook_tools
    from ..mcp.tools.workflow_tools import register_workflow_tools

    register_health_tools(server.server, server.app)
    logger.info("Registered health check tools with MCP server")
    register_ecosystem_tools(server.server)
    logger.info("Registered 3 canonical ecosystem status tools with MCP server")
    register_workflow_tools(
        server.server,
        rbac_manager=getattr(server.app, "rbac_manager", None),
        pool_manager_provider=lambda: getattr(server.app, "pool_manager", None),
    )
    logger.info("Registered workflow outcome tools with MCP server")
    register_webhook_tools(
        server.server, rbac_manager=getattr(server.app, "rbac_manager", None)
    )
    logger.info("Registered webhook replay tools with MCP server")
    register_ecosystem_state_tools(
        server.server, rbac_manager=getattr(server.app, "rbac_manager", None)
    )
    logger.info(
        "Registered 5 durable ecosystem-state tools "
        "(upsert/get/list_services + record/list_events) with MCP server"
    )

    # Phase 1.5 + Phase 3 + jot — mirror REGISTRATION_MAP so the legacy path
    # is no longer missing groups that the canonical W0 helper registers.
    _register_skills_signer_tools(server)
    _register_agents_tools(server)
    _register_dispatch_specialist_tools(server)
    # _register_jot_tools is idempotent per profiles.py:228-231 — repeated
    # calls re-bind the 14 wrappers harmlessly. Pass the inner FastMCP
    # server (``server.server``) since ``register(mcp)`` calls
    # ``mcp.tool()(plain)``; the canonical REGISTRATION_MAP lambda gets
    # away with passing the wrapper because the production FastMCPServer
    # instance exposes ``.tool()`` via its instrumented decorator, but
    # test stubs are SimpleNamespace and lack that surface.
    _register_jot_tools(server.server)


# ---------------------------------------------------------------------------
# Per-group registration functions for W0 apply_tool_profile() wiring.
# Each function takes (server: FastMCPServer) and registers exactly one
# `_register_*_tools` group. Keep these in sync with PROFILE_REGISTRATIONS
# in `mahavishnu/mcp/tools/profiles.py`.
# ---------------------------------------------------------------------------


def _register_health_tools(server: FastMCPServer) -> None:
    """Register health check tools (always-on)."""
    from ..mcp.tools.health_tools import register_health_tools

    register_health_tools(server.server, server.app)
    logger.info("Registered health check tools with MCP server")


def _register_audit_health_tools(server: FastMCPServer) -> None:
    """Register fleet-wide mahavishnu_audit_health tool (always-on).

    Phase 2 of the MCP /health enrichment plan. Sibling to
    :func:`_register_health_tools` but fleet-bounded: it iterates
    the 5 Bodai core repos and surfaces the silent-degraded case
    (HTTP 200 with a degraded body). Always-on (MINIMAL tier) so
    cron jobs and the monthly operator cadence can call it from
    any profile. See
    ``docs/plans/2026-10-09-mcp-health-check-enrichment.md`` §5
    Phase 2.
    """
    from ..mcp.tools.audit_health_tool import register_audit_health_tools

    register_audit_health_tools(server.server, server.app)
    logger.info("Registered mahavishnu_audit_health tool with MCP server")


def _register_ecosystem_tools(server: FastMCPServer) -> None:
    """Register canonical ecosystem status tools (always-on)."""
    from ..mcp.tools.ecosystem_tools import register_ecosystem_tools

    register_ecosystem_tools(server.server)
    logger.info("Registered 3 canonical ecosystem status tools with MCP server")


def _register_workflow_tools(server: FastMCPServer) -> None:
    """Register workflow outcome tools (always-on)."""
    from ..mcp.tools.workflow_tools import register_workflow_tools

    rbac_manager = getattr(server.app, "rbac_manager", None)
    register_workflow_tools(
        server.server,
        rbac_manager=rbac_manager,
        pool_manager_provider=lambda: getattr(server.app, "pool_manager", None),
    )
    logger.info("Registered workflow outcome tools with MCP server")


def _register_webhook_tools(server: FastMCPServer) -> None:
    """Register webhook replay tools (always-on)."""
    from ..mcp.tools.webhook_tools import register_webhook_tools

    rbac_manager = getattr(server.app, "rbac_manager", None)
    register_webhook_tools(server.server, rbac_manager=rbac_manager)
    logger.info("Registered webhook replay tools with MCP server")


def _register_ecosystem_state_tools(server: FastMCPServer) -> None:
    """Register 5 durable ecosystem-state tools (always-on).

    Phase 3 of the MCP MCP retirement
    (``docs/plans/2026-09-16-mcp-mcp-retirement-plan.md``). Mirrors
    the always-on treatment of workflow + webhook tools so sibling
    Bodai components can resolve services / events without depending
    on MCP's MCP at any tool profile.
    """
    from ..mcp.tools.ecosystem_state_tools import register_ecosystem_state_tools

    rbac_manager = getattr(server.app, "rbac_manager", None)
    register_ecosystem_state_tools(server.server, rbac_manager=rbac_manager)
    logger.info(
        "Registered 5 durable ecosystem-state tools "
        "(upsert/get/list_services + record/list_events) with MCP server"
    )


def _register_merge_tools(server: FastMCPServer) -> None:
    """Register the merge-pipeline tool (FULL profile).

    Runs the trunk-based merge cycle for one worktree. The capability used
    to be reachable only from a slash command whose body was documentation
    over ``mahavishnu.core.merge_to_main``. See
    ``docs/plans/2026-11-28-slash-command-consolidation.md``.
    """
    from ..mcp.tools.merge_tools import register_merge_tools

    rbac_manager = getattr(server.app, "rbac_manager", None)
    register_merge_tools(server.server, rbac_manager=rbac_manager)
    logger.info("Registered the merge-pipeline tool with MCP server")


def _register_bodai_activity_tools(server: FastMCPServer) -> None:
    """Register the event-bus activity tool (STANDARD profile).

    Reads the Oneiric EventBridge stream and groups the envelopes by
    publishing source. The capability used to live as a Python program
    embedded in a slash-command markdown file, which no MCP client could
    call. See ``docs/plans/2026-11-28-slash-command-consolidation.md``.
    """
    from ..mcp.tools.bodai_activity_tools import register_bodai_activity_tools

    rbac_manager = getattr(server.app, "rbac_manager", None)
    register_bodai_activity_tools(server.server, rbac_manager=rbac_manager)
    logger.info("Registered the event-bus activity tool with MCP server")


def _register_kv_tools(server: FastMCPServer) -> None:
    """Register 4 self-hosted KV tools (always-on).

    Backfill for the plan_index periodic-rebuild lock store
    (commit f6f2976f + follow-ups). The original KV lived on a
    separate MCP server (retired per
    ``docs/plans/2026-09-16-mcp-mcp-retirement-plan.md``); the lock
    keys are now self-served from a process-local thread-safe dict
    inside :mod:`mahavishnu.mcp.tools.kv_tools`. Always-on (not gated
    by tool profile) because the plan_index cron runs at every
    profile.
    """
    from ..mcp.tools.kv_tools import register_kv_tools

    rbac_manager = getattr(server.app, "rbac_manager", None)
    register_kv_tools(server.server, rbac_manager=rbac_manager)
    logger.info(
        "Registered 4 self-hosted KV tools (mahavishnu_kv_get/put/list/delete) with MCP server"
    )


def _register_ecosystem_publish_url_tool(server: FastMCPServer) -> None:
    """Register the ecosystem publish-URL tool (sibling-tool for crackerjack).

    Pattern: like ecosystem_state, this is a small read-only surface
    that sibling Bodai components call to learn ecosystem-wide config.
    Crackerjack's ``mahavishnu_discovery.probe_publish_url`` issues a
    JSON-RPC ``tools/call`` to ``mahavishnu_get_publish_url`` at its
    own startup; this tool is the server side. Soft fallback lives in
    the client — if this tool isn't registered (tool profile below
    STANDARD) or the probe times out, crackerjack falls through to its
    default publish target (public PyPI).

    No ``@require_mcp_auth`` gate — the tool returns only the publish
    URL, which is non-sensitive operational metadata that sibling
    components need at startup.
    """
    from ..mcp.tools.ecosystem_publish_url_tool import register

    register(server.server)
    logger.info(
        "Registered ecosystem publish-URL tool (mahavishnu_get_publish_url) with MCP server"
    )


def _register_terminal_tools(server: FastMCPServer) -> None:
    """Register terminal management tools (gated on terminal_manager)."""
    if server.terminal_manager is None:
        return
    from ..mcp.tools.terminal_tools import register_terminal_tools

    register_terminal_tools(
        server.server, server.terminal_manager, getattr(server, "mcp_client", None)
    )
    logger.info("Registered 12 terminal management tools with MCP server")


def _register_session_buddy_tools(server: FastMCPServer) -> None:
    """Register Session Buddy integration tools."""
    from ..mcp.tools.session_buddy_tools import register_session_buddy_tools

    rbac_manager = getattr(server.app, "rbac_manager", None)
    register_session_buddy_tools(
        server.server,
        server.app,
        getattr(server, "mcp_client", None),
        rbac_manager=rbac_manager,
    )
    logger.info("Registered 9 Session Buddy integration tools with MCP server")


def _register_git_analytics_tools(server: FastMCPServer) -> None:
    """Register Git analytics tools."""
    from ..mcp.tools.git_analytics import register_git_analytics_tools

    rbac_manager = getattr(server.app, "rbac_manager", None)
    register_git_analytics_tools(
        server.server, getattr(server, "mcp_client", None), rbac_manager=rbac_manager
    )
    logger.info("Registered 3 Git analytics tools with MCP server")


def _register_repository_messaging_tools(server: FastMCPServer) -> None:
    """Register repository messaging tools."""
    from ..mcp.tools.repository_messaging_tools import (
        register_repository_messaging_tools,
    )

    register_repository_messaging_tools(
        server.server, server.app, getattr(server, "mcp_client", None)
    )
    logger.info("Registered 7 repository messaging tools with MCP server")


def _register_worker_tools(server: FastMCPServer) -> None:
    """Register worker orchestration tools (gated on workers_enabled + manager)."""
    if not getattr(server.app.config, "workers_enabled", True):
        logger.info("Worker orchestration disabled, skipping tool registration")
        return
    worker_manager = getattr(server.app, "_worker_manager", None)
    if worker_manager is None:
        logger.warning("Worker manager not initialized, skipping worker tools")
        return
    from ..mcp.tools.worker_tools import register_worker_tools

    register_worker_tools(server.server, worker_manager)
    logger.info("Registered 9 worker orchestration tools with MCP server")


def _register_pool_tools(server: FastMCPServer) -> None:
    """Register pool management tools (gated on pools_enabled + manager)."""
    if not getattr(server.app.config, "pools_enabled", True):
        logger.info("Pool management disabled, skipping tool registration")
        return
    pool_manager = getattr(server.app, "pool_manager", None)
    if pool_manager is None:
        logger.warning("Pool manager not initialized, skipping pool tools")
        return
    from ..mcp.tools.pool_tools import register_pool_tools

    register_pool_tools(
        server.server,
        pool_manager,
        server=server,
        app=server.app,
        workflow_state_manager=getattr(server.app, "workflow_state_manager", None),
    )
    logger.info("Registered 10 pool management tools with MCP server")


def _register_budget_tools(server: FastMCPServer) -> None:
    """Register the ``mahavishnu_budget_enforce`` tool.

    The budget tool is intentionally independent of ``pools_enabled``:
    it can be invoked against any Mahavishnu workflow run, regardless
    of whether the pool subsystem is wired. When no ``BudgetStore`` is
    configured on the app (the default), the tool returns
    ``{"status": "unconfigured"}`` rather than raising — see
    ``mahavishnu.mcp.tools.budget_tools`` for the contract.

    Extracted from ``pool_tools.py`` as part of the Stage 3b
    unblocker — see ``docs/plans/2026-10-12-pool-tools-debt-and-shepherd-registry.md``.
    """
    from ..mcp.tools.budget_tools import register_budget_tools

    budget_store = getattr(server.app, "budget_store", None)
    register_budget_tools(server.server, budget_store=budget_store)
    logger.info("Registered mahavishnu_budget_enforce tool with MCP server")


def _register_worker_contract_tools(server: FastMCPServer) -> None:
    """Register the durable-worker contract tool group (defensive fallback)."""
    from ..mcp.tools.worker_contract_tools import register_worker_contract_tools

    durable_worker_manager = getattr(server.app, "_durable_worker_manager", None)
    if durable_worker_manager is None:
        durable_worker_manager = _build_noop_worker_manager()
    register_worker_contract_tools(server.server, durable_worker_manager)
    logger.info("Registered 7 worker-contract tools with MCP server")


def _register_otel_tools(server: FastMCPServer) -> None:
    """Register OTel trace management tools (gated on Akosha availability)."""
    import importlib.util

    try:
        akosha_spec = importlib.util.find_spec("akosha.storage")
    except _OTEL_SPEC_ERRORS as exc:
        logger.warning("Skipping OTel tool registration: akosha import failed: %s", exc)
        return
    if akosha_spec is None:
        logger.info("HotStore not available, skipping OTel tool registration")
        return
    try:
        from ..mcp.tools.otel_tools import register_otel_tools

        register_otel_tools(
            server.server, server.app, getattr(server, "mcp_client", None)
        )
        logger.info("Registered 4 OTel trace management tools with MCP server")
    except _OTEL_REGISTER_ERRORS as exc:
        logger.warning("Skipping OTel tool registration after spec found: %s", exc)


def _register_self_improvement_tools(server: FastMCPServer) -> None:
    """Register self-improvement tools."""
    from ..mcp.tools.self_improvement_tools import register_self_improvement_tools

    register_self_improvement_tools(server.server, server.app)


def _register_clone_tools(server: FastMCPServer) -> None:
    """Register clone detection + refactoring tools."""
    from ..mcp.tools.clone_tools import register_clone_tools

    register_clone_tools(server.server, server.app)
    logger.info("Registered 3 clone detection and refactoring tools with MCP server")


def _register_goal_team_tools(server: FastMCPServer) -> None:
    """Register goal-driven team tools (feature-flag gated)."""
    from ..core.feature_flags import is_feature_enabled

    if not (is_feature_enabled("enabled") and is_feature_enabled("mcp_tools_enabled")):
        logger.info("Goal-Driven Teams tools disabled, skipping tool registration")
        return
    from ..mcp.tools.goal_team_tools import register_goal_team_tools

    register_goal_team_tools(server.server)
    logger.info("Registered 3 goal-driven team tools with MCP server")


def _register_treesitter_tools(server: FastMCPServer) -> None:
    """Register tree-sitter code analysis tools (optional import)."""
    try:
        from ..mcp.tools.treesitter_tools import register_treesitter_tools

        register_treesitter_tools(server.server)
        logger.info("Registered 7 tree-sitter code analysis tools with MCP server")
    except ImportError as exc:
        logger.info("Tree-sitter tools not available: %s", exc)


def _register_pycharm_tools(server: FastMCPServer) -> None:
    """Register PyCharm IDE tools (optional import)."""
    try:
        from ..mcp.tools.pycharm_tools import register_pycharm_tools

        register_pycharm_tools(server.server, server.app)
        logger.info("Registered 8 PyCharm IDE tools with MCP server")
    except ImportError as exc:
        logger.warning("PyCharm tools not available: %s", exc)


def _register_primitive_tools(server: FastMCPServer) -> None:
    """Register primitive introspection tools (optional import)."""
    try:
        from ..mcp.tools.primitive_tools import register_primitive_tools

        register_primitive_tools(server.server)
        logger.info(
            "Registered 2 primitive introspection tools (list_primitives, show_primitive) with MCP server"
        )
    except ImportError as exc:
        logger.warning("Primitive tools not available: %s", exc)


def _register_eval_tools(server: FastMCPServer) -> None:
    """Per-group dispatch entry for the W0 ``REGISTRATION_MAP`` (eval tools).

    Delegates to ``_register_eval_tools_block`` which holds the actual
    registration logic.
    """
    _register_eval_tools_block(server)


def _register_capability_tools(server: FastMCPServer) -> None:
    """Per-group dispatch entry for the W0 ``REGISTRATION_MAP``.

    Delegates to ``_register_capability_block`` which holds the actual
    registration logic. Kept as a thin wrapper so the W0 helper can wire
    this group by name without knowing the implementation details.
    """
    _register_capability_block(server)


def _register_hybrid_search_tool(server: FastMCPServer) -> None:
    """Per-group dispatch entry for ``REGISTRATION_MAP`` (hybrid search tool)."""
    _register_hybrid_search_block(server)


def _register_search_tools(server: FastMCPServer) -> None:
    """Per-group dispatch entry for the W0 ``REGISTRATION_MAP`` (search tools).

    Delegates to ``_register_search_block`` which holds the actual
    registration logic for the search-tools group.
    """
    _register_search_block(server)


def _register_plan_tools(server: FastMCPServer) -> None:
    """Register plan_* tools with the FastMCP server.

    The store_provider is constructed at registration time from the
    real MCP client on MahavishnuApp. Tests inject a FakeMCP-
    backed provider at this same call site (see tests/integration/
    mcp/test_plan_tools_e2e.py).

    The :class:`~mahavishnu.core.permissions.RBACManager` is read from
    ``server.app.rbac_manager`` (the same attribute the rest of the
    MCP server uses; see :class:`~mahavishnu.core.app.MahavishnuApp`).
    It is forwarded to :func:`register_plan_tools` so each tool's
    :func:`~mahavishnu.mcp.auth.require_mcp_auth` gate can call
    ``check_permission(user_id, repo, Permission.READ_PLAN_INDEX)``.
    When the manager is missing (defensive; should not happen in
    production), the gate fails closed with
    ``error_code == "AUTH_NOT_CONFIGURED"``.

    The *corpus root* is injected the same way: the execution-index tool
    walks a checkout, and which checkout must not depend on the server's
    working directory.
    """
    from ..mcp.tools.plan_tools import register_plan_tools
    from ..plan_index.cron_core import resolve_project_root
    from ..plan_index.store import PlanIndexStore

    def _store_provider() -> PlanIndexStore:
        # Production wiring: real MCP-backed store.
        return PlanIndexStore(_resolve_mcp_client(server))  # ty: ignore[invalid-argument-type]

    def _corpus_root_provider() -> Path | None:
        # Production wiring: the checkout that owns the plan corpus.
        # resolve_project_root() answers MAHAVISHNU_PROJECT_ROOT first,
        # then the checkout this package was installed from, and only
        # then walks up from the working directory -- so the corpus is
        # the server's own checkout, and the working directory only
        # decides it when nothing better is known.
        return resolve_project_root()

    rbac_manager = getattr(server.app, "rbac_manager", None)
    register_plan_tools(
        server.server,
        store_provider=_store_provider,
        rbac_manager=rbac_manager,
        corpus_root_provider=_corpus_root_provider,
    )


def _resolve_mcp_client(server: FastMCPServer) -> object:
    """Return the configured MCP client from MahavishnuApp.

    Production: reads from ``server.app.state.mcp`` or equivalent.
    Tests: a FakeMCP stand-in is acceptable for the smoke test;
    the integration test for this lives in tests/integration/mcp/.
    """
    return server.app.state.mcp  # ty: ignore[missing-attribute, missing-union-attribute]
