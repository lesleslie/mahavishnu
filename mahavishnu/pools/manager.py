"""Multi-pool orchestration and management."""

from __future__ import annotations

import asyncio
import copy
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum, StrEnum
import logging
import math
import os
import random
import time
from typing import TYPE_CHECKING, Any, cast

import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.exceptions import MCPServerError

from monitoring.metrics import pool_workers_active

from ..core._producer_metrics import WORKTREE_ISOLATION_REFUSALS_TOTAL
from ..core.errors import QueueingModelError, RateLimitError
from ..core.workflow.pool_dispatch import list_pool_dispatch_records
from ..mcp.protocols.message_bus import MessageBus
from ._registry import get_pool_factory, list_pool_types

# These imports trigger the pool-type registration side effect in each module
# (register_pool_type at module load). The dispatch itself uses the registry
# (get_pool_factory) rather than these classes directly — see spawn_pool.
from .dispatch_record import is_settled_summary
from .peer_routing import DEFAULT_ACL_PROVIDER, PeerRouteResolver
from .routing_fitness import RoutingFitnessReader

if TYPE_CHECKING:
    from collections.abc import Callable

    from .base import BasePool
from .base import PoolConfig

logger = logging.getLogger(__name__)

#: Whether the effective caller-pool allowlist has been logged. The
#: policy is a process-level fact, so it is recorded once.
_effective_allowlist_logged = False

#: Routing reasons that mean the caller's pinned pool was ADMITTED by the
#: pin gate. Every other reason means the pin was refused and the inner
#: pick is the server's own choice — a fallback, which the pin gate does
#: not speak for.
_HONORED_PIN_REASONS = frozenset({"affinity", "peer_affinity"})

#: Failures a settings read in the best-effort helpers below can raise:
#: ``get_settings`` imports Oneiric (``ImportError``) and builds pydantic
#: settings (``OSError``, ``RuntimeError`` on an unresolvable path,
#: ``ValueError`` covering pydantic ``ValidationError`` and
#: ``SettingsError``); a partially wired settings object surfaces missing
#: attributes (``AttributeError``) or wrong types (``TypeError``).
_SETTINGS_READ_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    ImportError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)

#: Failures reading the optional queueing config block: missing attributes
#: and malformed values fall back to queueing disabled.
_CONFIG_READ_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    TypeError,
    ValueError,
)

#: Failures persisting best-effort observability state: MCPStateBackend
#: and substituted backends can raise typed MCP errors (``MCPServerError``/
#: ``MCPError``), HTTP/socket failures (``httpx.HTTPError``/``OSError``),
#: session-setup ``RuntimeError``, malformed payload ``ValueError``, anyio
#: ``ExceptionGroup``, and malformed pool/task/selector objects
#: (``AttributeError``/``TypeError``).
_PERSIST_STATE_ERRORS: tuple[type[Exception], ...] = (
    MCPServerError,
    MCPError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
    ValueError,
    ExceptionGroup,
    AttributeError,
    TypeError,
)

#: Failures computing the advisory queueing prediction: a corrupt fitted
#: model can raise ``QueueingModelError`` (a ``MahavishnuError``), invalid
#: math raises ``ValueError``/``TypeError``, and malformed model objects
#: raise ``AttributeError``/``RuntimeError``.
_PREDICTION_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    QueueingModelError,
    RuntimeError,
    TypeError,
    ValueError,
)

#: Failures reading advisory fitness signals: the reader's internal
#: comparison failures (``AttributeError``/``KeyError``/``TypeError``) and
#: a substituted reader's ``OSError``/``RuntimeError``/``ValueError``.
_FITNESS_READ_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    KeyError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)


async def _await_if_needed(value: Any) -> Any:
    if hasattr(value, "__await__"):
        return await value
    return value


class PoolSelector(Enum):
    """Pool selection strategies.

    Attributes:
        ROUND_ROBIN: Distribute tasks evenly across pools
        LEAST_LOADED: Route to the pool carrying the fewest tasks in
            flight. Load is the work a pool is running right now, not
            the number of workers it has: a pool with eight idle
            workers is less loaded than a pool with two workers both
            running a task. Ties rotate among the equally-least-loaded
            pools, so an idle fleet spreads its work rather than
            sending every task to the same pool.
        RANDOM: Random pool selection
        AFFINITY: Route to same pool for related tasks
        SIZE_AWARE: Route to the pool carrying the least expected work.
            Where LEAST_LOADED counts the tasks in flight, this weighs
            them by the duration the caller expects, so a long task does
            not pile onto a pool that is already carrying long work. The
            expectation comes from the route request's
            ``estimated_duration_seconds``; a task without one
            contributes the default estimate.
        PEER_AFFINITY: Route to the pool the peer's model recommends
            (Session-Buddy ``user_models`` ``pool: <id>`` hint). Falls
            back to LEAST_LOADED when the peer has no model row, no
            pool hint, or no ``peer_models:read`` ACL grant (A3:
            peer model is a hint, ACL is authoritative).
    """

    ROUND_ROBIN = "round_robin"
    LEAST_LOADED = "least_loaded"
    RANDOM = "random"
    AFFINITY = "affinity"
    SIZE_AWARE = "size_aware"
    PEER_AFFINITY = "peer_affinity"


#: The duration assumed for a task whose caller gave no estimate. It
#: only has to be a consistent unit: the size-aware selector compares
#: pools against each other, so the absolute value does not matter.
DEFAULT_TASK_ESTIMATE_SECONDS = 60.0


def _task_estimate_seconds(estimated_duration_seconds: float | None) -> float:
    """The duration a task contributes to a pool's committed work."""
    if estimated_duration_seconds is None:
        return DEFAULT_TASK_ESTIMATE_SECONDS
    return max(0.0, float(estimated_duration_seconds))


class CallerKind(StrEnum):
    ULTRA_CODE = "ultracode"
    CLAUDE_CODE = "claude_code"
    WORKFLOW = "workflow"
    CLI = "cli"
    UNKNOWN = (
        "unknown"  # Coerced target for any unrecognized value at the MCP wire boundary
    )


def coerce_caller_kind(value: Any) -> CallerKind:
    """Coerce an arbitrary stringy caller-kind value to a canonical ``CallerKind``.

    Quota-bypass fix: any unrecognized string maps to
    ``CallerKind.UNKNOWN`` (not a fresh bucket) so callers cannot
    inflate quota by sending novel strings at the MCP wire
    boundary. ``None`` and ``CallerKind`` instances pass through
    unchanged (None -> UNKNOWN, CallerKind -> identity).
    """
    if isinstance(value, CallerKind):
        return value
    if value is None:
        return CallerKind.UNKNOWN
    try:
        return CallerKind(value)
    except ValueError:
        return CallerKind.UNKNOWN


@dataclass(slots=True)
class _QuotaState:
    """Per-caller_kind fixed-window quota state.

    Fixed window: counter resets at the boundary of each window_start +
    window_size_seconds period, not based on the time of the most recent
    request. Simpler and more predictable than a sliding window at the
    cost of burst-allowed-at-boundary behavior.

    Mutable counter state - do NOT make this Pydantic.

    Attributes:
        window_start: UTC datetime marking the start of the current
            fixed-window measurement period.
        request_count: Number of requests admitted in the current
            window (mutated in place by ``PoolManager._enforce_caller_quota``).
        window_size_seconds: Length of the fixed window in seconds.
        max_per_window: Maximum requests admitted per window.
    """

    window_start: datetime
    request_count: int = 0
    window_size_seconds: int = 60
    max_per_window: int = 60


def _pool_feed_state(pool: dict[str, Any]) -> str:
    """Resolve one pool's feed state from the pool's own row.

    The vocabulary is the canonical feed vocabulary -- ``healthy``,
    ``warming_up``, ``degraded``, ``failed`` -- so a pool's state is
    comparable with a subsystem feed's state and with the state the
    canonical health body reports.

    **The pool's own status is the signal, and the manager's worker
    count is not.** The count is the number of worker *objects* the
    manager holds, and several pool kinds do not hold any: a one-shot
    CLI pool launches one worker per task and keeps none resident by
    design, and the RunPod pools hold a remote endpoint rather than
    local workers. Both run and both serve, and both report zero
    workers while they do. Reading "no workers" as "cannot serve"
    reported a running merge-review pool as ``failed`` and the fleet
    as ``unhealthy``.

    A pool that has not finished starting is ``warming_up``, which is a
    different thing from a pool that is serving badly, so the
    lifecycle check comes before the verdict.
    """
    status = str(pool.get("status") or "").strip().lower()

    if status in ("failed", "stopped"):
        return "failed"
    if status in ("pending", "initializing", "warming"):
        return "warming_up"
    if status in ("degraded", "scaling"):
        return "degraded"
    return "healthy"


def _overall_status_from_states(states: list[str]) -> str:
    """The fleet verdict, derived from the per-pool states.

    An empty fleet is ``healthy``: there is nothing there to be
    unhealthy, and an empty fleet is a state the operator renders, not
    an error.

    ``unhealthy`` means **every** pool is failed -- there is nothing
    left serving. One healthy pool among failed ones is ``degraded``,
    and so is a fleet that is still warming up: a fleet that has not
    finished booting is not a broken fleet.
    """
    if not states:
        return "healthy"
    if all(state == "healthy" for state in states):
        return "healthy"
    if all(state == "failed" for state in states):
        return "unhealthy"
    return "degraded"


class PoolManager:
    """Manage multiple pools of different types.

    Features:
    - Spawn pools by type and configuration
    - Route tasks to appropriate pools (O(log n) least-loaded routing)
    - Handle inter-pool communication
    - Aggregate results across pools (concurrent collection)
    - Monitor pool health (concurrent status checks)

    Example:
        ```python
        # Create pool manager
        pool_mgr = PoolManager(terminal_manager=tm)

        # Spawn pools
        config = PoolConfig(name="local", pool_type="mahavishnu")
        pool_id = await pool_mgr.spawn_pool("mahavishnu", config)

        # Execute task
        result = await pool_mgr.execute_on_pool(pool_id, {"prompt": "Hello"})

        # Route task automatically
        result = await pool_mgr.route_task(
            {"prompt": "Hello"},
            pool_selector=PoolSelector.LEAST_LOADED
        )
        ```
    """

    def __init__(
        self,
        terminal_manager,
        session_buddy_client: Any = None,
        message_bus: MessageBus | None = None,
        event_publisher: Any = None,
        mcp_state: Any = None,
        caller_quota: Any = None,
        workflow_state_manager: Any = None,
    ):
        """Initialize pool manager.

        Args:
            terminal_manager: TerminalManager for terminal control
            session_buddy_client: Optional Session-Buddy MCP client
            message_bus: Optional MessageBus for inter-pool communication
            caller_quota: Optional CallerQuotaConfig controlling the
                per-caller_kind fixed-window quota.
            workflow_state_manager: The server's workflow-identity store
                seam (app.workflow_state_manager, or a future Phase 3
                WorkflowStore). Pool dispatch records are written per-key
                through the substrate under ``pool-dispatch/v1/``; this
                seam is threaded so the workflow lane has one handle on
                the store it will resolve against.
        """
        self.terminal_manager = terminal_manager
        self.session_buddy_client = session_buddy_client
        self.message_bus = message_bus or MessageBus(event_publisher=event_publisher)
        self._mcp_state = mcp_state
        self.workflow_state_manager = workflow_state_manager
        # Tier 1 Phase 2: per-pool queueing observation buffer
        # (REQ-MATH-008). Keyed by pool_id. Populated lazily by
        # _record_arrival once queueing is enabled in config.
        self._queueing_buffers: dict[str, Any] = {}

        self._pools: dict[str, BasePool] = {}
        self._pools_by_name: dict[str, str] = {}
        self._pool_selector = PoolSelector.LEAST_LOADED
        self._round_robin_index = 0

        # req: REQ-ORC-001, REQ-ORC-004
        # Phase 4: Routing fitness reader — reads signals from MCP
        self._routing_fitness_reader = RoutingFitnessReader(mcp_state=mcp_state)

        # Phase 1.5 Item 2: PEER_AFFINITY resolver. Lazily constructed
        # on first use so existing call sites that never use peer
        # affinity pay no Session-Buddy import cost. The resolver
        # is duck-typed on session_buddy_client; an explicit
        # ``_peer_resolver`` attribute (set by tests or by a future
        # initializer) wins over the lazy default.
        #
        # Security: when the manager is constructed with a
        # session_buddy_client and the resolver is auto-built with
        # the default (deny) ACL provider, that's a smell — the
        # operator probably forgot to pass an explicit ACL. The
        # runtime check below logs a warning so the misconfiguration
        # is visible in production. The deny default still applies
        # (secure-by-default); the warning is a nudge, not a fail.
        self._peer_resolver: PeerRouteResolver | None = None
        if session_buddy_client is not None:
            self._peer_resolver = PeerRouteResolver(
                session_buddy_client=session_buddy_client,
            )
            if self._peer_resolver._acl_provider is DEFAULT_ACL_PROVIDER:
                logger.warning(
                    "PoolManager constructed with session_buddy_client but no "
                    "explicit acl_provider — PEER_AFFINITY routing will be denied "
                    "for all peers. Pass an acl_provider to PeerRouteResolver "
                    "or to PoolManager (see ADR-014 / Item 2 in bodai-adoption-phase-1.5.md)."
                )

        # Track current worker counts for validation (lazy deletion)
        self._pool_worker_counts: dict[str, int] = {}
        # Per-pool recent pool-dispatch workflow ids. Bounded so a
        # long-running server's monitor surface does not grow without
        # limit; the durable record lives in the substrate under
        # ``pool-dispatch/v1/{workflow_id}/``.
        self._recent_dispatches: dict[str, list[dict[str, Any]]] = {}
        # Rotation cursor for the LEAST_LOADED selector. It advances
        # past whichever pool it chose, so that a set of equally-loaded
        # pools is worked through in turn instead of every task going
        # to the one that happens to sort first.
        self._least_loaded_cursor = 0
        # Tasks currently executing in each pool. This is the load a
        # size-aware selector measures. ``_pool_worker_counts`` tracks
        # pool SIZE — it changes only when a pool is scaled — so it
        # says nothing about what a pool is carrying right now.
        self._pool_inflight: dict[str, int] = {}
        # Expected work in flight per pool, in seconds. A task with a
        # known duration contributes that; one without contributes the
        # default estimate, so the measure stays comparable across
        # pools.
        self._pool_committed_seconds: dict[str, float] = {}

        # Thread-safe access to the recorded worker counts
        self._pool_counts_lock = asyncio.Lock()

        # Phase 3 Task 3.2: per-caller_kind fixed-window quota state.
        # Populated lazily on first request for each ``CallerKind`` to
        # avoid paying for buckets callers never touch. Defaults (60
        # requests per 60-second window) match the plan's recommended
        # baseline; operators override via settings.caller_quota.
        # req: REQ-DEAD-002 -- settings.caller_quota and these defaults agree
        self._caller_quota_enabled = True
        self._caller_quota_limit = 60
        self._caller_quota_window_seconds = 60
        if caller_quota is not None:
            self._caller_quota_enabled = bool(getattr(caller_quota, "enabled", True))
            self._caller_quota_limit = int(getattr(caller_quota, "default", 60))
            self._caller_quota_window_seconds = int(
                getattr(caller_quota, "window_seconds", 60)
            )
        self._caller_quota: dict[CallerKind, _QuotaState] = {}
        # Settled dispatch snapshots observed through aggregate_results.
        # A dispatch that has settled stays settled across later polls and
        # across pool_monitor: a stale non-terminal view never replaces it.
        self._settled_dispatches: dict[str, dict[str, Any]] = {}

        logger.info(
            "PoolManager initialized with O(log n) heap routing and concurrent collection"
        )

    async def _persist_pool_state(
        self, pool_id: str, pool: BasePool, status: str
    ) -> None:
        if self._mcp_state is None:
            return
        try:
            await self._mcp_state.persist_pool(
                pool_id,
                {
                    "pool_id": pool_id,
                    "pool_type": pool.config.pool_type,
                    "name": pool.config.name,
                    "status": status,
                    "workers": len(pool._workers),
                    "min_workers": pool.config.min_workers,
                    "max_workers": pool.config.max_workers,
                    "updated_at": datetime.now(UTC).isoformat(),
                },
            )
        except _PERSIST_STATE_ERRORS as exc:  # persistence is advisory
            logger.debug("Failed to persist pool state for %s: %s", pool_id, exc)

    async def _persist_routing_decision(
        self,
        task: dict[str, Any],
        pool_id: str,
        selector: PoolSelector,
        pool_affinity: str | None,
        reason: str,
        caller_kind: CallerKind = CallerKind.UNKNOWN,
        parent_session_id: str | None = None,
        predicted_wait_s: float | None = None,
        observed_wait_s: float | None = None,
        effective_selector: str | None = None,
    ) -> None:  # req: REQ-MATH-003
        if self._mcp_state is None:
            return
        try:
            task_class = str(task.get("category") or task.get("type") or "unknown")
            # REQ-MATH-003: extend the routing-decision record with
            # predicted_wait_s, observed_wait_s, effective_selector
            # so dashboards can compare the model to reality.
            record = {
                "task_class": task_class,
                "task_type": task.get("type", "unknown"),
                "pool_id": pool_id,
                "selector": selector.value,
                "pool_affinity": pool_affinity,
                "reason": reason,
                "task_category": task.get("category"),
                "caller_kind": caller_kind.value,
                "parent_session_id": parent_session_id,
                "updated_at": datetime.now(UTC).isoformat(),
            }
            if predicted_wait_s is not None:
                record["predicted_wait_s"] = predicted_wait_s
            if observed_wait_s is not None:
                record["observed_wait_s"] = observed_wait_s
            if effective_selector is not None:
                record["effective_selector"] = effective_selector
            await self._mcp_state.persist_routing_decision(
                task_class,
                record,
                timestamp=datetime.now(UTC),
            )
        except _PERSIST_STATE_ERRORS as exc:  # persistence is advisory
            logger.debug("Failed to persist routing decision for %s: %s", pool_id, exc)

    def _refresh_pool_worker_metrics(self) -> None:
        """Recompute live worker counts per pool type for shared Prometheus metrics."""
        worker_counts: dict[str, int] = {}
        for pool in self._pools.values():
            pool_type = pool.config.pool_type
            worker_counts[pool_type] = worker_counts.get(pool_type, 0) + len(
                pool._workers
            )

        active_pool_types = set(self._pool_worker_counts.keys())
        for pool_id in active_pool_types:
            pool = self._pools.get(pool_id)
            if pool is not None:
                worker_counts.setdefault(pool.config.pool_type, 0)

        known_types = set(list_pool_types()) | set(worker_counts.keys())
        for pool_type in known_types:
            pool_workers_active.labels(pool_type=pool_type).set(
                worker_counts.get(pool_type, 0)
            )

    @staticmethod
    def _resolve_auto_spawn_defaults() -> dict[str, Any]:
        """Resolve the auto-spawn sizing and worker-type defaults from settings.

        Single source of truth for the auto-spawn semantics used by
        both ``route_task`` (defensive auto-spawn path) and the MCP tools
        (``mahavishnu_pool_spawn``, ``mahavishnu_pool_bootstrap``). Type-specific sizing is
        consistent with ``mahavishnu_pool_spawn``/``mahavishnu_pool_bootstrap``:
          - ``mahavishnu``: honors ``min_workers``/``max_workers`` from config
          - ``session-buddy``: substrate fixed at 3 workers
          - ``runpod``: substrate fixed at ~10 workers

        Returns a dict with keys ``spawn_type``, ``min_workers``,
        ``max_workers`` and ``worker_type``. ``worker_type`` is the
        validated ``pools.auto_spawn_worker_type`` setting; it applies to
        the local ``mahavishnu`` substrate only — the nonlocal substrates
        (``session-buddy``, ``runpod``) carry no worker-type field, so
        callers must not hand it to them.

        On settings failure — or when the configured worker type is not one
        the pool layer can route — the safe defaults are used
        (``terminal-shepherd`` for the worker substrate) AND a warning is
        logged so operators can detect config drift.
        """
        from mahavishnu.core.config import get_settings
        from mahavishnu.pools._registry import list_pool_types

        result: dict[str, Any] = {
            "spawn_type": "mahavishnu",
            "min_workers": 1,
            "max_workers": 3,
            # Safe fallback worker substrate: the post-2026-09-24 default,
            # and the one WorkerManager can execute without an operator
            # opt-in. Surfaced here so SessionStart bootstrap and any caller
            # that builds a PoolConfig from these defaults lands on a
            # substrate the runtime can actually execute. Operators choose
            # another pool-capable worker through the validated
            # ``pools.auto_spawn_worker_type`` setting, or pass
            # ``worker_type=`` explicitly to ``mahavishnu_pool_spawn``.
            "worker_type": "terminal-shepherd",
        }
        try:
            pools_cfg = get_settings().pools
            requested = pools_cfg.auto_spawn_type
            requested_worker_type = pools_cfg.auto_spawn_worker_type
            valid_types = list_pool_types()
        except _SETTINGS_READ_ERRORS as exc:  # settings unavailable -> defaults
            logger.warning(
                "auto_spawn defaults: settings unavailable, using safe fallback",
                extra={"error": str(exc)},
            )
            return result

        if requested not in valid_types:
            logger.warning(
                "auto_spawn defaults: configured type not registered, falling back",
                extra={"configured": requested, "valid": sorted(valid_types)},
            )
            return result

        result["spawn_type"] = requested
        if requested == "mahavishnu":
            result["min_workers"] = pools_cfg.auto_spawn_min_workers
            result["max_workers"] = pools_cfg.auto_spawn_max_workers
        elif requested == "session-buddy":
            result["min_workers"] = 1
            result["max_workers"] = 3
        else:  # runpod and any other substrate-fixed type
            result["min_workers"] = 1
            result["max_workers"] = 10

        # ``pools.auto_spawn_worker_type`` is validated against the worker
        # registry at config-load time, so an unusable value here means a
        # settings object that bypassed validation (or a worker row the pool
        # layer cannot route). Either way: warn and keep the safe substrate
        # rather than spawn a pool nothing can execute.
        try:
            from mahavishnu.workers.registry import pool_capable_worker_types
        except ImportError as exc:  # registry unavailable -> cannot validate
            logger.warning(
                "auto_spawn defaults: worker registry unavailable, "
                "using safe fallback worker type",
                extra={"error": str(exc)},
            )
            return result

        valid_worker_types = pool_capable_worker_types()
        if requested_worker_type not in valid_worker_types:
            logger.warning(
                "auto_spawn defaults: configured worker type not pool-capable, "
                "falling back",
                extra={
                    "configured": requested_worker_type,
                    "valid": sorted(valid_worker_types),
                },
            )
            return result

        result["worker_type"] = requested_worker_type
        return result

    # req: REQ-ORC-001, REQ-ORC-002, REQ-ORC-003, REQ-ORC-005
    async def spawn_pool(
        self,
        pool_type: str,
        config: PoolConfig,
    ) -> str:
        """Spawn a new pool of specified type.

        Args:
            pool_type: Type of pool ("mahavishnu", "session-buddy", "runpod")
            config: Pool configuration

        Returns:
            pool_id: Unique pool identifier

        Raises:
            ValueError: If pool_type is unknown
            Exception: If pool fails to start

        Example:
            ```python
            config = PoolConfig(
                name="local-pool",
                pool_type="mahavishnu",
                min_workers=2,
                max_workers=5,
            )
            pool_id = await pool_mgr.spawn_pool("mahavishnu", config)
            ```
        """
        logger.info(f"Spawning {pool_type} pool: {config.name}")

        try:
            # Dispatch via the registry (D0 refactor). Each pool module registers
            # itself on import — adding a new pool type is now one
            # ``register_pool_type`` call, not a three-place edit. Canonical keys
            # are hyphen-separated ("session-buddy"); the CLI normalizes
            # underscore input to hyphen form before reaching this code path.
            try:
                factory = get_pool_factory(pool_type)
            except KeyError as exc:
                # Convert registry KeyError to ValueError for the manager's
                # public API (caller contract: ValueError on unknown type).
                raise ValueError(str(exc)) from None
            pool = factory(
                config=config,
                terminal_manager=self.terminal_manager,
                session_buddy_client=self.session_buddy_client,
            )

            # Start the pool
            pool_id = await pool.start()
            self._pools[pool_id] = pool
            self._pools_by_name[config.name] = pool_id

            # Record the pool's size. The LEAST_LOADED selector does not
            # read this — it counts the tasks a pool is running.
            initial_count = config.min_workers
            self._pool_worker_counts[pool_id] = initial_count
            await self._persist_pool_state(pool_id, pool, "running")

            # Announce pool creation via message bus
            await self.message_bus.publish(
                {
                    "type": "pool_created",
                    "source_pool_id": pool_id,
                    "payload": {
                        "pool_id": pool_id,
                        "pool_type": pool_type,
                        "config": {
                            "name": config.name,
                            "min_workers": config.min_workers,
                            "max_workers": config.max_workers,
                        },
                    },
                }
            )

            logger.info(
                f"Pool {pool_id} spawned successfully (type: {pool_type}, "
                f"initial workers: {initial_count})"
            )
            self._refresh_pool_worker_metrics()

            return pool_id

        except (
            Exception
        ) as e:  # CLI/MCP entry point — broad catch is the documented contract
            logger.error(f"Failed to spawn pool: {e}")
            raise

    async def _update_pool_worker_count(self, pool_id: str, new_count: int) -> None:
        """Update a pool's recorded worker count.

        The count is the pool's SIZE — how many workers it has spawned —
        and it is what the shared Prometheus worker gauge reports. It is
        not a load measure: the LEAST_LOADED selector counts the tasks a
        pool is running, which changes with every dispatch.

        Thread-safe via asyncio.Lock for concurrent access.

        Args:
            pool_id: Pool identifier
            new_count: New worker count
        """
        if pool_id not in self._pool_worker_counts:
            return

        async with self._pool_counts_lock:
            self._pool_worker_counts[pool_id] = new_count

    def _least_loaded_pick(self, candidates: list[str]) -> str | None:
        """The candidate carrying the fewest tasks in flight.

        Load is the number of tasks a pool is running right now, not
        the number of workers it has: a pool with eight idle workers is
        less loaded than a pool with two workers both running a task.

        Ties rotate. The cursor advances past whichever pool it chose,
        so a fleet of equally-loaded pools is worked through in turn
        rather than every task going to the pool that happens to sort
        first — a static tie-break would make "least loaded" mean
        "always this one". The rotation only reaches the pools tied
        for the fewest tasks, so a busy pool is never reached by it.

        Args:
            candidates: The pools the caller may choose between.

        Returns:
            The chosen pool id, or None when there are no candidates.
        """
        if not candidates:
            return None

        ordered = sorted(candidates)
        fewest = min(self._pool_inflight.get(pid, 0) for pid in ordered)
        tied = {pid for pid in ordered if self._pool_inflight.get(pid, 0) == fewest}

        start = self._least_loaded_cursor % len(ordered)
        for offset in range(len(ordered)):
            index = (start + offset) % len(ordered)
            pool_id = ordered[index]
            if pool_id in tied:
                self._least_loaded_cursor = (index + 1) % len(ordered)
                return pool_id
        return None

    async def _get_least_loaded_pool(self) -> str | None:
        """The pool carrying the fewest tasks in flight.

        Implements: REQ-LEASTLOADED-001, REQ-LEASTLOADED-002

        Returns:
            Pool ID with the fewest tasks running in it, or None if no
            pools are available.
        """
        return self._least_loaded_pick(list(self._pools.keys()))

    def _mark_pool_busy(
        self,
        pool_id: str,
        estimated_duration_seconds: float | None = None,
    ) -> None:
        """Record that a task has started in ``pool_id``.

        The in-flight count and the committed-seconds total are both
        incremented here and decremented in :meth:`_mark_pool_idle`, so
        the two cannot drift apart.
        """
        self._pool_inflight[pool_id] = self._pool_inflight.get(pool_id, 0) + 1
        self._pool_committed_seconds[pool_id] = self._pool_committed_seconds.get(
            pool_id, 0.0
        ) + _task_estimate_seconds(estimated_duration_seconds)

    def _mark_pool_idle(
        self,
        pool_id: str,
        estimated_duration_seconds: float | None = None,
    ) -> None:
        """Record that a task in ``pool_id`` has finished.

        The counters are floored at zero and the entry is dropped when
        it reaches it, so a pool that has drained leaves no residue.
        """
        remaining = self._pool_inflight.get(pool_id, 0) - 1
        if remaining > 0:
            self._pool_inflight[pool_id] = remaining
        else:
            self._pool_inflight.pop(pool_id, None)

        committed = self._pool_committed_seconds.get(pool_id, 0.0) - (
            _task_estimate_seconds(estimated_duration_seconds)
        )
        if committed > 0.0:
            self._pool_committed_seconds[pool_id] = committed
        else:
            self._pool_committed_seconds.pop(pool_id, None)

    async def _get_size_aware_pool(self) -> str | None:
        """Pool carrying the least expected work.

        Where LEAST_LOADED counts the tasks in a pool, this weighs
        them: a pool running one ten-minute task is carrying more work
        than a pool running three ten-second ones, and a long task
        should not be handed to it. Ties break on the in-flight count
        and then on pool size, so the choice is deterministic.

        Returns:
            The pool id, or None when no pools are registered.
        """
        if not self._pools:
            return None
        return min(
            self._pools.items(),
            key=lambda item: (
                self._pool_committed_seconds.get(item[0], 0.0),
                self._pool_inflight.get(item[0], 0),
                self._pool_worker_counts.get(item[0], 0),
            ),
        )[0]

    async def _get_pool_for_working_directory(
        self,
        pool_affinity: str | None,
        pin_allowlist: set[str] | None,
        dispatch_allowlist: set[str] | None,
        selector: PoolSelector,
    ) -> str | None:
        """Pick a pool that can honour a named directory.

        Only pools that report ``supports_working_directory`` qualify.
        Among those, the least-loaded wins — the same rule the
        ordinary selector applies, restricted to the pools that can
        actually honour the task.

        ADR-014: the pin gate is the authorization boundary for a pool
        the CALLER chose, so an explicitly selected pool is honoured
        only when it is both allowed and capable. When the selector
        named a pool that is not capable, the selection falls back to
        the capable set rather than quietly running the task somewhere
        else.

        The dispatch restriction applies to the server-chosen
        candidates: a caller that declared its own allowlist said
        where its tasks may go, so they must not escape that set.

        Returns ``None`` when no registered pool qualifies, which the
        caller turns into an actionable error rather than a dispatch
        that quietly runs in the wrong directory.
        """
        if selector == PoolSelector.AFFINITY and pool_affinity:
            # An allowlist of None means the caller declared no
            # restriction, and ADR-014 gives affinity nothing to
            # check -- the same reason ``_route_by_affinity`` refuses
            # to honour affinity in that case.
            if pin_allowlist is not None:
                requested = self._canonical_pool_ref(pool_affinity)
                if self._is_pool_in_allowlist(
                    requested, pin_allowlist
                ) and self._pool_supports_working_directory(requested):
                    return requested

        if dispatch_allowlist is not None:
            # ``_is_pool_in_allowlist`` honours the "*" wildcard; a raw
            # membership test would read it as "no pool matches" and
            # refuse every directory-bearing task.
            candidates = [
                pool_id
                for pool_id in self._pools
                if self._is_pool_in_allowlist(pool_id, dispatch_allowlist)
            ]
        else:
            candidates = list(self._pools.keys())

        capable = [
            (pool_id, self._pools[pool_id])
            for pool_id in candidates
            if self._pool_supports_working_directory(pool_id)
        ]
        if not capable:
            return None
        return min(capable, key=lambda item: len(item[1]._workers))[0]

    def _pool_supports_working_directory(self, pool_id: str) -> bool:
        """Whether a registered pool can honour a named directory."""
        pool = self._pools.get(pool_id)
        if pool is None:
            return False
        return bool(getattr(pool, "supports_working_directory", False))

    async def _select_least_loaded_in_allowlist(
        self,
        allowlist: set[str],
    ) -> str | None:
        """Pick the least-loaded pool whose id is in ``allowlist``.

        Implements: REQ-LEASTLOADED-003

        Used when PEER_AFFINITY (or AFFINITY) falls back due to
        ADR-014 caller-side authorization: the allowlist is the
        security boundary, so the fallback candidate must come
        from inside the allowlist. Returns ``None`` when no
        registered pool is in the allowlist.

        The measure is the same one the main path uses — the tasks a
        pool is running — so a fallback cannot land on a different
        pool than the router would have chosen on its own.

        The ``"*"`` wildcard in the allowlist is treated as
        "every currently-registered pool" — the result is the
        intersection of the allowlist with the live pool
        registry. The wildcard is a documented escape hatch for
        deployments that want to opt into PEER_AFFINITY for
        every pool.
        """
        if "*" in allowlist:
            candidates = list(self._pools.keys())
        else:
            candidates = [pid for pid in self._pools if pid in allowlist]
        return self._least_loaded_pick(candidates)

    def _canonical_pool_ref(self, pool_ref: str) -> str:
        """Resolve a pool reference to its canonical id.

        A pool is addressable two ways: by its NAME — stable across
        restarts, and the only form a config file can hold, because a
        pool id is generated per spawn — and by its id. The registry
        maps name to id, so a name resolves and an id is already
        canonical. An unknown reference comes back unchanged, so the
        caller's mistake surfaces as "no such pool" rather than as a
        silent substitution.

        Both sides of the authorization test need this. The policy's
        tokens are names (a config file cannot hold an id), so they
        resolve to ids; if the caller's reference did not resolve too,
        the two sides would speak different namespaces and a
        name-based request would be refused by the very policy that
        names it.
        """
        # Implements: REQ-POLICY-002
        return self._pools_by_name.get(pool_ref, pool_ref)

    def _is_pool_in_allowlist(
        self,
        pool_ref: str,
        allowlist: set[str],
    ) -> bool:
        """Test whether ``pool_ref`` is authorized by ``allowlist``.

        Honors the ``"*"`` wildcard as "every currently-registered
        pool". A pool not in the live registry is NEVER
        authorized by the wildcard — the wildcard is a per-call
        gate against the current registry, not a blanket bypass.

        The reference is resolved to its canonical id first, so a
        caller that names a pool by name is judged against the same
        namespace the allowlist is written in.
        """
        canonical = self._canonical_pool_ref(pool_ref)
        if "*" in allowlist:
            return canonical in self._pools
        return canonical in allowlist

    def _server_pool_allowlist(self) -> set[str] | None:
        """The pools a caller is authorized to pin, per the server-side policy.

        ADR-014 keeps this server-side. The policy is read from
        ``MAHAVISHNU_PEER_AFFINITY_ALLOWLIST`` (comma-separated) when that
        env var is set, otherwise from ``pools.caller_pool_allowlist`` in
        the settings — both are operator-controlled, and neither is
        reachable from the wire.

        It is deliberately NOT keyed on ``caller_kind``. That parameter is
        quota attribution (which ClientKind bucket a dispatch counts
        against), so keying an authorization policy on it would let a
        caller pick its own permissions by picking a string.

        Names are resolved to ids here because a pool id is generated per
        spawn and a config file can only name a pool stably by its name.
        A token that is not a known name is kept verbatim, so an operator
        can also pin a specific id.

        Returns ``None`` when no policy is declared — and ``None`` means
        the router refuses to honour a pinned pool and falls back to its
        own LEAST_LOADED choice (ADR-014's contract). It is also what a
        settings read failure yields, so a failure cannot widen the set.

        Audit of the ``None`` branches: the specific-pool paths
        (AFFINITY, PEER_AFFINITY) refuse the caller's choice under
        ``None``; the working-directory path and the queueing re-rank
        fall back to the server's own routing decision, which is the
        behaviour that predates the allowlist and is not widened by it.
        """
        # Implements: REQ-AFFINITY-001, REQ-AFFINITY-002
        tokens = self._allowlist_tokens()
        if tokens is None:
            self._log_effective_allowlist(None)
            return None
        if "*" in tokens:
            if len(tokens) > 1:
                logger.warning(
                    "caller_pool_allowlist mixes the '*' wildcard with "
                    "specific pools %s — the wildcard already covers them; "
                    "treating the policy as '*'",
                    sorted(t for t in tokens if t != "*"),
                )
            self._log_effective_allowlist({"*"})
            return {"*"}
        resolved = {self._pools_by_name.get(token, token) for token in tokens}
        self._log_effective_allowlist(resolved)
        return resolved

    @staticmethod
    def _log_effective_allowlist(allowlist: set[str] | None) -> None:
        """Record the effective policy once, so an operator can see it.

        The policy is a process-level fact, so it is logged once rather
        than on every dispatch. Without it there is no way to tell, from
        the outside, whether a pinned pool was refused because the policy
        excludes it or because no policy was ever declared.
        """
        global _effective_allowlist_logged
        if _effective_allowlist_logged:
            return
        _effective_allowlist_logged = True
        if allowlist is None:
            logger.info(
                "caller_pool_allowlist: no policy declared — a pinned pool "
                "is refused and the router falls back to LEAST_LOADED"
            )
        else:
            logger.info(
                "caller_pool_allowlist: effective policy %s",
                sorted(allowlist),
            )

    @staticmethod
    def _allowlist_tokens() -> list[str] | None:
        """The raw allowlist policy: the env var first, then the settings.

        Returns ``None`` when no policy is declared, and an empty list
        only when the policy was declared but empty — which is treated as
        no policy, because an empty set would fail every pool-selection
        path with a runtime error rather than expressing "nothing is
        authorized".
        """
        env_value = os.environ.get("MAHAVISHNU_PEER_AFFINITY_ALLOWLIST")
        if env_value is not None:
            tokens = [t.strip() for t in env_value.split(",") if t.strip()]
            if not tokens:
                logger.warning(
                    "MAHAVISHNU_PEER_AFFINITY_ALLOWLIST is set but empty — "
                    "treating it as no policy declared"
                )
                return None
            return tokens
        try:
            from mahavishnu.core.config import get_settings

            configured = get_settings().pools.caller_pool_allowlist
        except _SETTINGS_READ_ERRORS:  # settings unavailable -> fail closed
            return None
        if not configured:
            return None
        return [
            str(token).strip() for token in configured if str(token).strip()
        ] or None

    def is_pool_pinnable(self, pool_ref: str) -> bool:
        """Whether the server's ADR-014 pin policy allows choosing ``pool_ref``.

        A wire caller names a pool but never supplies the allowlist; the
        deployment's ``pools.caller_pool_allowlist`` (or
        ``MAHAVISHNU_PEER_AFFINITY_ALLOWLIST``) is the pin gate. Returns
        ``False`` when no policy is declared, the fail-closed default.
        """
        allowlist = self._server_pool_allowlist()
        if allowlist is None:
            return False
        return self._is_pool_in_allowlist(pool_ref, allowlist)

    async def execute_on_pool(
        self,
        pool_id: str,
        task: dict[str, Any],
        *,
        caller_kind: CallerKind | str = CallerKind.UNKNOWN,
        parent_session_id: str | None = None,
        estimated_duration_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Execute task on specific pool.

        Args:
            pool_id: Target pool ID
            task: Task specification
            caller_kind: Caller identity for quota attribution. Coerced via
                :func:`coerce_caller_kind` so any unrecognized string maps
                to ``CallerKind.UNKNOWN`` (quota-bypass fix).
            parent_session_id: Optional session ID for cross-system correlation.
            estimated_duration_seconds: The caller's expectation of how
                long this task will take, recorded against the pool
                while the task runs so a size-aware selector can see
                the work in flight.

        Returns:
            Execution result

        Raises:
            ValueError: If pool not found

        Example:
            ```python
            result = await pool_mgr.execute_on_pool(
                "pool_abc",
                {"prompt": "Write code", "timeout": 300}
            )
            ```
        """
        # Quota enforcement happens at the MCP tool boundary (see
        # ``_authorize_durable_fast_path`` in pool_tools.py for the
        # mahavishnu_pool_route_execute path, and the ``pool_execute`` tool for the
        # direct path). Calling
        # ``_enforce_caller_quota`` here would double-count quota because
        # ``route_task`` already delegates through ``execute_on_pool``.
        # Coercion still happens here so callers using ``execute_on_pool``
        # directly with a wire-string ``caller_kind`` land in the
        # canonical bucket for the routing-decision audit trail.
        caller_kind = coerce_caller_kind(caller_kind)

        pool = self._pools.get(pool_id)
        if not pool:
            raise ValueError(f"Pool not found: {pool_id}")

        # Fail closed on a directory this pool cannot honour.
        # ``route_task`` already refuses this, but ``execute_on_pool``
        # is a public entry in its own right: a caller that names a
        # pool directly would otherwise have its directory silently
        # ignored, and the worker would start in the shared checkout
        # while the caller believed it was isolated. The pools that
        # cannot honour a directory are not misconfigured -- their
        # workers are already running somewhere else, and there is
        # nowhere for them to start.
        if task.get("cwd") and not self._pool_supports_working_directory(pool_id):
            WORKTREE_ISOLATION_REFUSALS_TOTAL.labels(
                reason="pool_cannot_honour_cwd"
            ).inc()
            raise RuntimeError(
                f"Pool {pool_id!r} cannot honour task['cwd'], so the task was "
                f"not run: its worker would have started in a directory the "
                f"task did not name. Choose a pool that reports "
                f"supports_working_directory, or drop the directory from the "
                f"task."
            )

        logger.info(f"Executing task on pool {pool_id}")

        # C7: measure real service time so the M/M/c fit is meaningful.
        # Before C7 the per-pool buffer was populated with a hardcoded
        # service=1.0 placeholder; without real measurements the
        # service_rate was always 1.0 and wait-time predictions were
        # wrong by a constant factor. Now: start_mono is captured at
        # the moment execute_task is invoked, service_duration is the
        # wall-clock delta on completion, and the buffer is paired
        # with the arrival timestamp queued in _record_arrival.
        start_mono = time.monotonic()
        self._mark_pool_busy(pool_id, estimated_duration_seconds)
        try:
            result = await pool.execute_task(task)
        finally:
            self._mark_pool_idle(pool_id, estimated_duration_seconds)
        service_duration = time.monotonic() - start_mono

        # Pair the arrival (queued in _record_arrival) with the
        # observed service duration. Triggers a refit when warmup
        # is complete and the cadence timer has elapsed.
        buffer = self._queueing_buffers.get(pool_id)
        if buffer is not None and service_duration > 0.0:
            appended = buffer.complete_observation(service=service_duration)
            if (
                appended
                and buffer.ready_to_fit()
                and (buffer.fitted_model is None or buffer.due_for_refit())
            ):
                num_workers = max(1, len(pool._workers))
                buffer.fit(num_workers=num_workers)

        # Update worker count in heap if task changed it
        new_count = len(pool._workers)
        if pool_id in self._pool_worker_counts:
            old_count = self._pool_worker_counts[pool_id]
            if new_count != old_count:
                await self._update_pool_worker_count(pool_id, new_count)
        self._refresh_pool_worker_metrics()
        await self._persist_pool_state(pool_id, pool, "running")

        # Announce task completion
        await self.message_bus.publish(
            {
                "type": "task_completed",
                "source_pool_id": pool_id,
                "payload": {
                    "pool_id": pool_id,
                    "result": result,
                },
            }
        )

        return result

    async def route_task(
        self,
        task: dict[str, Any],
        pool_selector: PoolSelector | None = None,
        pool_affinity: str | None = None,
        caller_pool_allowlist: set[str] | None = None,
        caller_kind: CallerKind | str = CallerKind.UNKNOWN,
        parent_session_id: str | None = None,
        estimated_duration_seconds: float | None = None,
        auto_spawn: bool | None = False,
        workflow_id: str | None = None,
    ) -> dict[str, Any]:  # req: REQ-MATH-008
        """Route task to best pool based on selector strategy.

        Args:
            task: Task specification
            pool_selector: Selection strategy (default: PoolManager default)
            pool_affinity: Specific pool ID if using AFFINITY strategy.
                May also be the pool's stable NAME — both resolve to
                the pool's canonical id before the authorization test.
            caller_pool_allowlist: Caller-side authorization contract
                (ADR-014). The set of pools the CALLER may dispatch
                into. When ``None``, the router takes the server-side
                policy — ``MAHAVISHNU_PEER_AFFINITY_ALLOWLIST`` or
                ``pools.caller_pool_allowlist`` — which a wire
                caller cannot influence. When that policy declares
                nothing, ``None`` stands and the router refuses to
                honour a pinned pool, falling back to LEAST_LOADED.
                When a non-empty set is supplied, only pools in
                the intersection of the allowlist and the registered
                pools are valid candidates. When the intersection
                is empty, the router falls back to LEAST_LOADED
                within the allowlist (or raises if no allowlist
                pools are registered).

                The operator's policy is a PIN gate: it names the
                pools a caller may CHOOSE (the AFFINITY and
                PEER_AFFINITY selectors). It does not restrict where
                the server routes — a pool the server chose is not
                the caller's choice. A caller that supplies its own
                set is bound by it everywhere, because it said where
                its tasks may go.
            caller_kind: Who is calling (used for quota + audit).
                Accepts a ``CallerKind`` enum or the underlying
                string value. Any unrecognized string is coerced to
                ``CallerKind.UNKNOWN`` so callers cannot inflate
                quota buckets by sending novel strings.
            estimated_duration_seconds: The caller's expectation of how
                long this task will take. The SIZE_AWARE selector uses
                it to weigh a pool's committed work; a task without an
                estimate contributes the default estimate. It is a
                scheduling hint, not a timeout — the task's own
                ``timeout`` still bounds the execution.
            parent_session_id: Optional Session-Buddy session ID
                that originated this routing request. Forwarded to
                ``_persist_routing_decision`` for audit trails.
            auto_spawn: When True and the pool registry is empty,
                spawn a default pool from the ``pools.auto_spawn_*``
                settings before routing — sizing from
                ``auto_spawn_type``/``auto_spawn_min_workers``/
                ``auto_spawn_max_workers`` and, for the local
                ``mahavishnu`` substrate, the worker type from
                ``auto_spawn_worker_type`` (see
                ``_resolve_auto_spawn_defaults``). Defaults to False to
                preserve the existing "no pools available" failure mode
                for callers that have not opted in.
            workflow_id: Optional opaque workflow correlation id minted by
                the orchestration layer. It is echoed at the top level of
                the returned result and remembered per pool so
                ``aggregate_results`` (``pool_monitor``) can surface it.

        Returns:
            Execution result

        Raises:
            RuntimeError: If no pools available
            ValueError: If a required selector-specific argument is
                missing (e.g. ``pool_affinity`` for AFFINITY, or
                ``peer_id``/``project_id`` for PEER_AFFINITY)

        Example:
            ```python
            # ultracode call (declared kind, parent session for audit)
            result = await pool_mgr.route_task(
                {"prompt": "Refactor module"},
                caller_kind=CallerKind.ULTRA_CODE,
                parent_session_id="sb_session_xyz",
            )
            ```
        """
        if not self._pools:
            if auto_spawn:
                # Single source of truth for auto-spawn sizing and worker
                # substrate (shared with mahavishnu_pool_spawn /
                # mahavishnu_pool_bootstrap MCP tools). Logs a warning on
                # settings drift so operators can detect when the resolved
                # defaults diverge from their config.
                defaults = self._resolve_auto_spawn_defaults()
                spawn_type = defaults["spawn_type"]
                min_workers = defaults["min_workers"]
                max_workers = defaults["max_workers"]
                worker_type = defaults["worker_type"]

                # The mahavishnu substrate honors min/max and the configured
                # worker type. session-buddy and runpod have their own
                # sizing models, ignore these, and carry no worker-type
                # field — so they keep the runtime PoolConfig defaults.
                if spawn_type == "mahavishnu":
                    pool_config = PoolConfig(
                        name="auto-spawned",
                        pool_type=spawn_type,
                        min_workers=min_workers,
                        max_workers=max_workers,
                        worker_type=worker_type,
                    )
                else:
                    pool_config = PoolConfig(
                        name="auto-spawned",
                        pool_type=spawn_type,
                        min_workers=min_workers,
                        max_workers=max_workers,
                    )
                await self.spawn_pool(spawn_type, pool_config)
            else:
                raise RuntimeError("No pools available for routing")

        caller_kind = coerce_caller_kind(caller_kind)

        # ADR-014: the allowlist is server-side. A wire caller names a
        # pool (``pool_affinity``); it never supplies the set of pools it
        # may use, and the policy is not keyed on any wire value. When no
        # caller supplied one, take the operator's policy — otherwise the
        # router could never honour a pinned pool, because it refuses a
        # specific-pool path whose caller has declared no allowlist.
        #
        # The operator's policy is a PIN gate, not a dispatch
        # restriction: it names the pools a caller may choose. A pool
        # the SERVER chose is not the caller's choice, and the caller
        # gained no control over it — so the policy does not restrict
        # it. If it also restricted server-chosen pools it would have to
        # name every pool this deployment will ever use, and pools here
        # are spawned on demand by name (``auto-spawned``, the review
        # pool, the agent pool). No fixed list satisfies that, and an
        # ordinary dispatch would fail with an authorization error about
        # a pool the caller never asked for.
        #
        # A caller that DID supply its own allowlist is bound by it
        # everywhere: it said where its tasks may go.
        #
        # Implements: REQ-POLICY-001
        if caller_pool_allowlist is None:
            pin_allowlist = self._server_pool_allowlist()
            dispatch_allowlist = None
        else:
            pin_allowlist = caller_pool_allowlist
            dispatch_allowlist = caller_pool_allowlist

        # Phase 3 Task 3.2: per-caller_kind fixed-window quota. This
        # is the FIRST gate inside route_task — it must run before any
        # routing work so a saturated bucket short-circuits cheaply
        # rather than spending cycles on pool selection only to
        # reject the call later. ``RateLimitError`` propagates
        # through the MCP boundary as
        # ``{"status": "rate_limited", "retry_after_seconds": ...}``.
        # Quota is enforced here (NOT in ``execute_on_pool`` because
        # the latter is a sub-routine of ``route_task`` and double
        # enforcement would consume quota twice per call) and the
        # MCP-tool boundary helper
        # (``_authorize_durable_fast_path``) does NOT also enforce
        # quota — only the durable fast-path spawn site does, so
        # legacy-path callers are gated exactly once.
        self._enforce_caller_quota(caller_kind)

        logger.debug(
            "route_task: caller_kind=%s parent_session_id=%s",
            caller_kind,
            parent_session_id,
        )

        selector = pool_selector or self._pool_selector
        task_class = task.get("task_class") or task.get("category", "")
        selector = await self._apply_fitness_aware_routing(selector, task_class)

        # A task that names a working directory must only be routed to
        # a pool that can honour it. Worktree isolation depends on the
        # worker actually running inside the worktree; a pool whose
        # workers are already running elsewhere cannot start there, and
        # handing it the task anyway means the isolation protected
        # nothing — silently, because the caller has no way to tell
        # from the result.
        requires_working_directory = bool(task.get("cwd"))
        pool_id, reason = await self._select_pool_for_task(
            selector,
            task,
            pool_affinity,
            pin_allowlist,
            dispatch_allowlist,
            requires_working_directory,
        )

        # S-5 (round-2 review): the queueing re-rank must run BEFORE
        # the GPU category override per spec §6 Phase 2 line 430.
        # Otherwise a GPU-overridden decision gets re-ranked to a
        # CPU pool with lower predicted wait, defeating the GPU
        # contract. Composition order is now:
        #   inner_selector -> queueing_re_rank -> GPU_override -> execute
        # For single-candidate selectors (AFFINITY / PEER_AFFINITY)
        # the queueing signal only advises; pool_id is unchanged.
        #
        # A task that names a working directory must land in a pool
        # that can honour one, and the re-ranks are pool *choices*:
        # the queueing re-rank picks the pool with the lowest predicted
        # wait across the candidate set, and the GPU override prefers a
        # runpod pool. Either can move the decision to a pool that
        # ignores the directory (SessionBuddyPool and RunPodPool both do),
        # which puts the worker in the shared checkout
        # -- the 2026-11-06 failure -- while the isolation check still
        # passes, because the worktree key says a worktree was
        # *created*, not where the worker ran. So the capability
        # constraint travels with the re-rank: it narrows the
        # candidate set rather than being checked once and forgotten.
        capability_filter: Callable[[str], bool] | None = None
        if requires_working_directory:
            capability_filter = self._pool_supports_working_directory

        (
            pool_id,
            predicted_wait_s,
            effective_selector_str,
            _queueing_affected,
        ) = self._apply_queueing_penalty(
            pool_id,
            selector,
            dispatch_allowlist,
            pin_allowlist,
            capability_filter,
            reason,
        )

        pool_id, reason = self._apply_gpu_category_override(
            pool_id,
            reason,
            task,
            dispatch_allowlist,
            capability_filter,
        )

        # Fail closed: whatever the re-ranks decided, a task that named
        # a directory must still land in a pool that can honour it.
        # A pool type that silently ignores the directory would run the
        # worker somewhere the caller did not ask for, with no sign
        # that it did -- so this refuses instead.
        if requires_working_directory and not self._pool_supports_working_directory(
            pool_id
        ):
            WORKTREE_ISOLATION_REFUSALS_TOTAL.labels(
                reason="rerank_moved_the_task"
            ).inc()
            raise RuntimeError(
                f"Routing a task that names a working directory selected "
                f"pool {pool_id!r}, which cannot honour task['cwd']. The "
                f"re-ranking step must not move a directory-bearing task "
                f"off a pool that can honour one."
            )

        # REQ-MATH-008: record the inter-arrival time for this routing
        # call so the per-pool observation buffer can fit an
        # MmcQueue. Pair with the observed service time on the
        # task_completed event downstream (see execute_on_pool
        # hook in C7). Recorded ONCE per route_task invocation
        # (CR-2 round-2 review: prior implementation recorded twice,
        # inflating arrival_rate by 2x).
        if pool_id in self._pools:
            self._record_arrival(pool_id)

        # C1: measure observed wait = wall-clock between routing and
        # task completion. Predicted wait is from the queueing model;
        # observed wait is the ground truth for the §1 success gate.
        # Execute ONCE per route_task invocation (CR-1 round-2 review:
        # prior implementation called execute_on_pool twice, running
        # every routed task twice and emitting duplicate task_completed
        # events). The result is returned to the caller.
        route_start_mono = time.monotonic()
        result = await self.execute_on_pool(
            pool_id, task, estimated_duration_seconds=estimated_duration_seconds
        )
        observed_wait_s = time.monotonic() - route_start_mono

        if workflow_id and isinstance(result, dict):
            result = {**result, "workflow_id": workflow_id}
            self._remember_dispatch(pool_id, workflow_id, result)

        await self._persist_routing_decision(
            task,
            pool_id,
            selector,
            pool_affinity,
            reason,
            caller_kind=caller_kind,
            parent_session_id=parent_session_id,
            predicted_wait_s=predicted_wait_s,
            observed_wait_s=observed_wait_s,
            effective_selector=effective_selector_str,
        )

        return result

    async def _select_pool_for_task(
        self,
        selector: PoolSelector,
        task: dict[str, Any],
        pool_affinity: str | None,
        pin_allowlist: set[str] | None,
        dispatch_allowlist: set[str] | None,
        requires_working_directory: bool,
    ) -> tuple[str, str]:
        """Select a pool for the resolved selector, returning ``(pool_id, reason)``.

        Extracted from :meth:`route_task` to keep its cyclomatic complexity
        within budget; the selection semantics are unchanged.
        """
        if requires_working_directory:
            pool_id = await self._get_pool_for_working_directory(
                pool_affinity,
                pin_allowlist,
                dispatch_allowlist,
                selector,
            )
            if pool_id is None:
                # A task that names a working directory cannot be
                # routed anywhere safe, so the dispatch fails here.
                # The refusal is counted: "every merge stopped at
                # stage 2" is otherwise a silence, and the runbook
                # that says how to detect it had no signal to cite.
                WORKTREE_ISOLATION_REFUSALS_TOTAL.labels(reason="no_capable_pool").inc()
                raise RuntimeError(
                    "No pool available that can honour task['cwd']. A task "
                    "naming a working directory needs a pool whose worker "
                    "sessions start in that directory -- a one-shot SHELL "
                    "worker pool -- and that the caller is authorized to "
                    "use. Spawn one (for example "
                    "mahavishnu pool spawn --type mahavishnu --name "
                    "merge-review --worker-type terminal-claude) and retry. "
                    "The spawn is idempotent by name: if a pool of that "
                    "name already exists in a form that cannot honour a "
                    "directory, the spawn reports 'exists' and changes "
                    "nothing, so close that pool first "
                    "(mahavishnu pool close <pool-id>)."
                )
            return pool_id, "working_directory_capable"
        if selector == PoolSelector.AFFINITY:
            return await self._route_by_affinity(
                pool_affinity, pin_allowlist, dispatch_allowlist
            )
        if selector == PoolSelector.PEER_AFFINITY:
            return await self._route_by_peer_affinity(
                task, pin_allowlist, dispatch_allowlist
            )
        if selector == PoolSelector.LEAST_LOADED:
            pool_id = await self._get_least_loaded_pool()
            if pool_id is None:
                raise RuntimeError("No pools available for routing")
            logger.debug(f"Least loaded pool: {pool_id}")
            return pool_id, "least_loaded"
        if selector == PoolSelector.SIZE_AWARE:
            pool_id = await self._get_size_aware_pool()
            if pool_id is None:
                raise RuntimeError("No pools available for routing")
            logger.debug(f"Size-aware pool: {pool_id}")
            return pool_id, "size_aware"
        if selector == PoolSelector.ROUND_ROBIN:
            pool_ids = list(self._pools.keys())
            pool_id = pool_ids[self._round_robin_index % len(pool_ids)]
            self._round_robin_index += 1
            logger.debug(f"Round-robin pool: {pool_id}")
            return pool_id, "round_robin"
        pool_id = random.choice(list(self._pools.keys()))  # RANDOM
        logger.debug(f"Random pool: {pool_id}")
        return pool_id, "random"

    def _record_arrival(self, pool_id: str) -> None:
        """Record one arrival timestamp on the per-pool observation buffer.

        REQ-MATH-008: arrival-timestamp recording at the route boundary.

        C7: does NOT append a placeholder (inter_arrival, 1.0) pair
        anymore. The real service time is observed and paired with
        this arrival in :func:`execute_on_pool`'s task_completed
        branch via :meth:`QueueingObservationBuffer.complete_observation`.
        Without C7 the M/M/c fit always saw service_rate=1.0, which
        produced meaningless wait-time predictions on real traffic.

        S2: arrival timestamps are stored in the buffer's pending
        deque (per pool) so concurrent arrivals are paired with
        completions in FIFO order.
        """
        from mahavishnu.pools.queueing.scorer import QueueingObservationBuffer

        buffer = self._queueing_buffers.get(pool_id)
        if buffer is None:
            settings = self._get_queueing_settings()
            if not settings.get("queueing_enabled", False):
                return  # feature off; no buffer needed
            buffer = QueueingObservationBuffer(
                pool_id=pool_id,
                min_observations=int(
                    settings.get("queueing_warmup_min_observations", 100)
                ),
                min_seconds=float(settings.get("queueing_warmup_min_seconds", 600.0)),
            )
            self._queueing_buffers[pool_id] = buffer

        # Record arrival timestamp; the (inter_arrival, service) pair
        # is appended in execute_on_pool when the task completes.
        buffer.record_arrival()

    def _compute_predicted_wait(self, buffer) -> float | None:
        """Return the buffer's predicted wait time, or None if unavailable.

        Returns None when:
          - buffer is None (pool hasn't been seen yet)
          - buffer.fitted_model is None (warmup not complete)
          - the model returns inf or a negative number (degenerate)
          - any exception (boundary handler — failing the routing
            path on a model error is worse than missing one prediction)
        """
        if buffer is None or buffer.fitted_model is None:
            return None
        try:
            wait = buffer.fitted_model.safe_expected_wait_time()
        except _PREDICTION_ERRORS:  # missing prediction beats routing failure
            return None
        if wait == float("inf") or wait < 0.0 or not math.isfinite(wait):
            return None
        return wait

    def _apply_queueing_penalty(
        self,
        inner_pool_id: str,
        selector: PoolSelector,
        dispatch_allowlist: set[str] | None = None,
        pin_allowlist: set[str] | None = None,
        pool_filter: Callable[[str], bool] | None = None,
        reason: str = "",
    ) -> tuple[str, float | None, str, bool]:
        """Re-rank candidates by M/M/c predicted wait time.

        C1: the previous Tier 1 implementation computed
        ``predicted_wait_s`` for the inner-selected pool and used it
        only as a label suffix (``effective_selector = "+queueing"``).
        Per spec §6 Phase 2 the queueing signal must actually
        influence pool selection. This method re-ranks:

          - AFFINITY / PEER_AFFINITY: single-candidate selectors
            cannot re-rank; queueing can only advise (we still
            report predicted_wait for the audit trail).
          - LEAST_LOADED / ROUND_ROBIN / RANDOM: pick the
            candidate with the lowest predicted wait across all
            registered pools that have a fitted model AND that the
            caller is authorized to use.

        S-4 (round-2 review): the queueing re-rank must respect a
        caller's declared pool set. When the caller declared one, the
        re-rank cannot route outside that set, even if a pool outside
        the set has a lower predicted wait. The candidate iteration is
        restricted to ``self._pools.keys() & allowlist`` when a
        dispatch allowlist is set; when it is None, the original
        behavior (all pools) is preserved.

        The two allowlists differ in what they gate. The pin gate
        admits a pool the CALLER chose, so the re-rank must not move
        that task off it. The dispatch restriction admits where a
        caller-supplied set allows the task to land at all. The
        operator's policy is only a pin gate — a pool the server
        chose is not the caller's choice — so it never restricts the
        re-rank's candidates.

        Returns:
            (pool_id, predicted_wait_s, effective_selector_str,
             queueing_affected)
        """
        # Single-candidate selectors: no re-rank. Report the inner
        # pick's predicted wait (if any) so the audit trail is honest.
        # Defensive allowlist check (round-2 security review):
        # even though the inner selectors (_route_by_affinity,
        # _route_by_peer_affinity) are allowlist-gated, the queueing
        # code must independently verify this invariant — otherwise a
        # future refactor of those inner selectors could silently
        # bypass the allowlist.
        #
        # The check applies to a HONORED pin. When the pin was refused
        # the inner pick is the server's own choice — a fallback — and
        # the server's choice is not a caller's choice, so the pin gate
        # does not speak for it. The dispatch restriction does.
        if selector in (PoolSelector.AFFINITY, PoolSelector.PEER_AFFINITY):
            if (
                reason in _HONORED_PIN_REASONS
                and pin_allowlist is not None
                and not self._is_pool_in_allowlist(inner_pool_id, pin_allowlist)
            ):
                raise RuntimeError(
                    f"Queueing fallback would route to pool "
                    f"{inner_pool_id!r} which is not in caller_pool_allowlist "
                    f"{sorted(pin_allowlist)}"
                )
            buffer = self._queueing_buffers.get(inner_pool_id)
            wait = self._compute_predicted_wait(buffer)
            return inner_pool_id, wait, selector.value, False

        # S-4: restrict the candidate set to the caller's declared pool
        # set before computing predicted waits. We snapshot pool_ids
        # before iteration to avoid RuntimeError on concurrent
        # spawn/close (M-7 round-2 finding).
        pool_ids = list(self._pools.keys())
        if dispatch_allowlist is not None:
            # Wildcard-aware: a raw membership test would read "*" as
            # "no pool matches" and empty the candidate set.
            pool_ids = [
                pid
                for pid in pool_ids
                if self._is_pool_in_allowlist(pid, dispatch_allowlist)
            ]
        # The caller's own constraints narrow the candidate set; a
        # re-rank may only choose among the pools the inner selector
        # was allowed to choose. A task that names a working directory
        # passes a capability filter here: re-ranking must not move it
        # to a pool that ignores the directory.
        if pool_filter is not None:
            pool_ids = [pid for pid in pool_ids if pool_filter(pid)]

        # Multi-candidate selectors: rank by predicted_wait across
        # the candidate set that has a fitted model.
        predicted_waits: dict[str, float] = {}
        for pid in pool_ids:
            buffer = self._queueing_buffers.get(pid)
            wait = self._compute_predicted_wait(buffer)
            if wait is not None:
                predicted_waits[pid] = wait

        # No predictions available: fall back to the inner pick with
        # no predicted-wait label. Defensive check (round-2 security
        # review): if the caller declared a restricted pool set and the
        # inner pick isn't in it, raise rather than silently bypass the
        # allowlist.
        if not predicted_waits:
            if dispatch_allowlist is not None and not self._is_pool_in_allowlist(
                inner_pool_id, dispatch_allowlist
            ):
                raise RuntimeError(
                    f"Queueing fallback would route to pool "
                    f"{inner_pool_id!r} which is not in caller_pool_allowlist "
                    f"{sorted(dispatch_allowlist)}"
                )
            return inner_pool_id, None, selector.value, False

        best_pool = min(predicted_waits, key=predicted_waits.get)  # ty: ignore[no-matching-overload]
        best_wait = predicted_waits[best_pool]

        if best_pool == inner_pool_id:
            return best_pool, best_wait, selector.value, False

        # Queueing produced a different pick. The effective_selector
        # string captures the composition (audit-trail signal).
        return best_pool, best_wait, f"{selector.value}+queueing", True

    def _get_queueing_settings(self) -> dict[str, Any]:
        """Return the queueing settings from the active config.

        Reads the runtime :class:`PoolConfig` in
        :class:`MahavishnuSettings` when available; falls back to
        ``False`` / defaults when config is not yet wired.
        """
        settings = getattr(self, "_settings", None)
        if settings is None:
            return {"queueing_enabled": False}
        try:
            pools_cfg = getattr(settings, "pools", None)
            if pools_cfg is None:
                return {"queueing_enabled": False}
            return {
                "queueing_enabled": getattr(pools_cfg, "queueing_enabled", False),
                "queueing_warmup_min_observations": getattr(
                    pools_cfg, "queueing_warmup_min_observations", 100
                ),
                "queueing_warmup_min_seconds": getattr(
                    pools_cfg, "queueing_warmup_min_seconds", 600.0
                ),
            }
        except _CONFIG_READ_ERRORS:  # missing/malformed config -> queueing off
            return {"queueing_enabled": False}

    def get_pool_queue_depths(self) -> dict[str, float]:
        """Return current pool queue depths for the change-point detector.

        R3-C2 (round-3 review): CAL-2's tick loop default
        ``metric_source`` was ``None`` which fed the detector a
        constant 0.0 — the detector could never fire on baseline
        traffic. This method provides a real data source so the
        detector can react to actual pool workload.

        Currently returns the active worker count per pool as a
        proxy for queue depth (deeper queues = more workers
        engaged). When a true task-queue depth signal lands, this
        method is the swap point.
        """
        snapshot: dict[str, float] = {}
        for pid, count in self._pool_worker_counts.items():
            snapshot[pid] = float(count)
        return snapshot

    def pool_queueing_observations(
        self, pool_id: str, window_seconds: int = 600
    ) -> dict[str, Any]:
        """Return the per-pool queueing observation buffer for ops/debugging.

        Implements the underlying method for the
        ``mcp__mahavishnu__pool_queueing_observations`` MCP tool
        (REQ-MATH-008). The MCP tool registration is in
        ``mahavishnu/mcp/tools/``; this method is the in-process
        accessor.

        Args:
            pool_id: the pool whose buffer to inspect.
            window_seconds: unused today (the buffer is a deque
                with bounded length, not a time-windowed ring);
                accepted for forward compatibility with a
                time-windowed API.

        Returns:
            A dict with keys: ``pool_id``, ``buffer_size``,
            ``warmup_complete`` (bool), ``fitted_model`` (None
            or serialized form), ``arrivals`` (last N), and
            ``services`` (last N). When the buffer is empty
            (queueing disabled or pool never routed) the dict
            is empty.
        """
        del window_seconds  # currently unused; see docstring
        buffer = self._queueing_buffers.get(pool_id)
        if buffer is None:
            return {"pool_id": pool_id, "buffer_size": 0, "warmup_complete": False}
        return {
            "pool_id": pool_id,
            "buffer_size": len(buffer.arrivals),
            "warmup_complete": buffer.fitted_model is not None,
            "fitted_model": (
                None
                if buffer.fitted_model is None
                else {
                    "arrival_rate": buffer.fitted_model.arrival_rate,
                    "service_rate": buffer.fitted_model.service_rate,
                    "num_workers": buffer.fitted_model.num_workers,
                }
            ),
            "arrivals": list(buffer.arrivals)[-20:],
            "services": list(buffer.services)[-20:],
        }

    async def _apply_fitness_aware_routing(
        self,
        selector: PoolSelector,
        task_class: str,
    ) -> PoolSelector:
        """Phase 4: override selector from MCP fitness signals when available."""
        if not task_class:
            return selector
        try:
            signals = await self._routing_fitness_reader.get_fitness_signals(task_class)
            if signals:
                best = await self._routing_fitness_reader.get_best_selector(task_class)
                if best:
                    try:
                        override = PoolSelector(best)
                        logger.debug(
                            "Fitness-aware routing for task_class=%r: selector=%s (score=%.3f)",
                            task_class,
                            best,
                            signals[best].score,
                        )
                        return override
                    except ValueError:
                        pass  # Unknown selector string — keep current selector
        except _FITNESS_READ_ERRORS as e:  # advisory probe; keep selector
            logger.debug("MCP selector override skipped: %s", e)
        return selector

    async def _fallback_pool_id(
        self,
        dispatch_allowlist: set[str] | None,
    ) -> str | None:
        """The pool that replaces a refused pin.

        A refusal discards the CALLER's choice; what replaces it is
        the server's choice, so the server's own routing rules apply.
        A caller that declared its own pool set still bounds it — it
        said where its tasks may go.

        The operator's pin policy does NOT bound it. That policy names
        the pools a caller may pin; it says nothing about where the
        server may route, so bounding the fallback by it would make a
        refused pin land on a different class of pool than the same
        task would have reached without a pin at all.
        """
        if dispatch_allowlist is None:
            return await self._get_least_loaded_pool()
        return await self._select_least_loaded_in_allowlist(dispatch_allowlist)

    async def _route_by_affinity(
        self,
        pool_affinity: str | None,
        pin_allowlist: set[str] | None,
        dispatch_allowlist: set[str] | None,
    ) -> tuple[str, str]:
        """ADR-014 caller-side authorization for AFFINITY selector.

        The caller may name the pool by its stable name or by its id.
        The reference is resolved to the pool's id here, so the
        authorization test and the dispatch both speak the registry's
        namespace — the id is what the dispatch needs, and the name is
        what a policy can hold.
        """
        if not pool_affinity:
            raise ValueError("pool_affinity required for AFFINITY strategy")
        requested = self._canonical_pool_ref(pool_affinity)
        if pin_allowlist is None:
            # The refusal names the operator's remedy: a wire caller can
            # never supply its own allowlist, so the only way to make
            # this pin land is the server-side policy. Without the hint
            # an operator reading the log cannot tell a missing policy
            # from a bug in the selector.
            logger.warning(
                "affinity_no_caller_allowlist: pool_affinity=%r — "
                "refusing to honor affinity, falling back to LEAST_LOADED "
                "(no pin policy declared; to make this pool pinnable add it "
                "to pools.caller_pool_allowlist or "
                "MAHAVISHNU_PEER_AFFINITY_ALLOWLIST)",
                pool_affinity,
            )
            pool_id = await self._fallback_pool_id(dispatch_allowlist)
            if pool_id is None:
                raise RuntimeError("No pools available for routing")
            return pool_id, "affinity_no_caller_allowlist_fallback"
        if not self._is_pool_in_allowlist(requested, pin_allowlist):
            logger.warning(
                "affinity_not_in_allowlist: pool_affinity=%r allowlist=%r — "
                "refusing to honor affinity, falling back to LEAST_LOADED",
                pool_affinity,
                sorted(pin_allowlist),
            )
            pool_id = await self._fallback_pool_id(dispatch_allowlist)
            if pool_id is None:
                raise RuntimeError(
                    "No pools available for routing within caller_pool_allowlist"
                )
            return pool_id, "affinity_allowlist_filtered_fallback"
        # Logged so a granted pin is as visible as a refused one: an
        # operator auditing why a task landed on a pool should not have
        # to infer authorization from the absence of a warning.
        logger.info(
            "affinity_honored: pool_affinity=%r pool_id=%r — pool is in the "
            "pin allowlist",
            pool_affinity,
            requested,
        )
        return requested, "affinity"

    async def _route_by_peer_affinity(
        self,
        task: dict[str, Any],
        pin_allowlist: set[str] | None,
        dispatch_allowlist: set[str] | None,
    ) -> tuple[str, str]:
        """ADR-014 caller-side authorization for PEER_AFFINITY selector.

        The peer model is a routing hint; the pin gate is the gate.
        Falls back to the server's own LEAST_LOADED whenever the hint is
        absent, stale, or unauthorized.
        """
        peer_id = task.get("peer_id")
        project_id = task.get("project_id")
        if not peer_id or not project_id:
            raise ValueError(
                "PEER_AFFINITY selector requires task['peer_id'] and task['project_id'] to be set"
            )
        if self._peer_resolver is None:
            raise RuntimeError(
                "PEER_AFFINITY selector requires PoolManager to be "
                "constructed with session_buddy_client or a manually set _peer_resolver"
            )
        if pin_allowlist is None:
            logger.debug(
                "peer_affinity_no_caller_allowlist: peer_id=%r project_id=%r — "
                "refusing to route via peer hint, falling back to LEAST_LOADED",
                peer_id,
                project_id,
            )
            pool_id = await self._fallback_pool_id(dispatch_allowlist)
            if pool_id is None:
                raise RuntimeError("No pools available for routing")
            return pool_id, "peer_affinity_no_caller_allowlist_fallback"

        resolved_pool_id = await self._peer_resolver.resolve_pool(
            peer_id=peer_id,
            project_id=project_id,
        )
        if resolved_pool_id is not None:
            resolved_pool_id = self._canonical_pool_ref(resolved_pool_id)
        return await self._resolve_peer_affinity_pool(
            peer_id, resolved_pool_id, pin_allowlist, dispatch_allowlist, project_id
        )

    async def _resolve_peer_affinity_pool(
        self,
        peer_id: str,
        resolved_pool_id: str | None,
        pin_allowlist: set[str],
        dispatch_allowlist: set[str] | None,
        project_id: str,
    ) -> tuple[str, str]:
        """Select final pool_id from a peer resolver result, applying allowlist + staleness checks."""
        if resolved_pool_id is None:
            logger.debug(
                "peer_affinity_no_hint: peer_id=%r project_id=%r — "
                "falling back to LEAST_LOADED",
                peer_id,
                project_id,
            )
            pool_id = await self._fallback_pool_id(dispatch_allowlist)
            if pool_id is None:
                raise RuntimeError(
                    "No pools available for routing within caller_pool_allowlist"
                )
            return pool_id, "peer_affinity_fallback_least_loaded"
        if resolved_pool_id not in self._pools:
            # Normal during pool respawns — log and fall back rather than crash.
            logger.debug(
                "peer_affinity_pool_unknown: peer_id=%r recommended=%r "
                "— falling back to LEAST_LOADED",
                peer_id,
                resolved_pool_id,
            )
            pool_id = await self._fallback_pool_id(dispatch_allowlist)
            if pool_id is None:
                raise RuntimeError(
                    "No pools available for routing within caller_pool_allowlist"
                )
            return pool_id, "peer_affinity_pool_unknown_fallback"
        if not self._is_pool_in_allowlist(resolved_pool_id, pin_allowlist):
            # The pin gate is authoritative — discard the hint and let the
            # server choose.
            logger.debug(
                "peer_affinity_hint_not_in_allowlist: peer_id=%r "
                "recommended=%r allowlist=%r — falling back to LEAST_LOADED",
                peer_id,
                resolved_pool_id,
                sorted(pin_allowlist),
            )
            pool_id = await self._fallback_pool_id(dispatch_allowlist)
            if pool_id is None:
                raise RuntimeError(
                    "No pools available for routing within caller_pool_allowlist"
                )
            return pool_id, "peer_affinity_allowlist_filtered_fallback"
        return resolved_pool_id, "peer_affinity"

    def _apply_gpu_category_override(
        self,
        pool_id: str,
        reason: str,
        task: dict[str, Any],
        dispatch_allowlist: set[str] | None = None,
        pool_filter: Callable[[str], bool] | None = None,
    ) -> tuple[str, str]:
        """Prefer a RunPod pool for GPU-bound task categories; no-op otherwise.

        Security (round-2 fix): honor a caller's declared pool set.
        If a RunPod pool exists but is NOT in the caller's dispatch
        allowlist, the GPU override is skipped — the caller has not
        declared authorization to dispatch into the RunPod pool.
        Symmetric to the S-4 fix in ``_apply_queueing_penalty``.

        The override is a SERVER choice, so the operator's pin policy
        does not gate it — only a caller's own declared set does.

        ``pool_filter`` narrows the override the same way: the
        override is a *preference*, so a runpod pool that fails the
        filter is simply not preferred. A task that names a working
        directory passes a capability filter, and ``RunPodPool`` has
        no working-directory concept — so the override yields to the
        isolation guarantee rather than routing the task to a pool
        that would run the worker somewhere else.
        """
        task_category = task.get("category", "")
        if task_category not in {"vision", "ml_inference", "embedding"}:
            return pool_id, reason
        runpod_pool_id = next(
            (
                pid
                for pid, p in self._pools.items()
                if p.config.pool_type == "runpod"
                and (pool_filter is None or pool_filter(pid))
            ),
            None,
        )
        if runpod_pool_id and (
            dispatch_allowlist is None
            or self._is_pool_in_allowlist(runpod_pool_id, dispatch_allowlist)
        ):
            logger.debug(
                "GPU task category=%r — routing to runpod pool %s",
                task_category,
                runpod_pool_id,
            )
            return runpod_pool_id, "gpu_override"
        return pool_id, reason

    def _enforce_caller_quota(
        self,
        caller_kind: CallerKind,
        *,
        now: datetime | None = None,
    ) -> None:
        """Enforce the per-``CallerKind`` fixed-window quota.

        Fixed window: counter resets at the boundary of each
        ``window_start + window_size_seconds`` period, not based on the
        time of the most recent request. This is simpler and more
        predictable than a sliding window, at the cost of allowing bursts
        at window boundaries.

        Behavior:
            - Lazy-allocates a ``_QuotaState`` for unknown ``caller_kind``
              buckets on first request, anchored at ``now``.
            - Resets ``window_start`` and ``request_count`` when the
              current window has elapsed.
            - Raises the existing ``RateLimitError`` (MHV-006) from
              ``mahavishnu/core/errors.py`` when the bucket is saturated.
              The wait time is surfaced via
              ``exc.details["retry_after_seconds"]`` (computed as
              ``max(0, window_size_seconds - elapsed)``); MCP callers
              consume that value to back off. ``RateLimitError`` is the
              one canonical quota error per project convention — do not
              introduce a parallel exception class.

        Args:
            caller_kind: Bucket identifier (already coerced through
                ``coerce_caller_kind`` so unrecognized strings land in
                ``CallerKind.UNKNOWN`` rather than spawning novel buckets).
            now: Override for the current time. Defaults to
                ``datetime.now(UTC)``. Useful for tests that need to
                simulate window expiry deterministically.

        Raises:
            RateLimitError: When ``request_count >= max_per_window`` for
                ``caller_kind``. ``exc.details["limit"]`` carries
                ``"caller_kind=<kind>"`` and ``exc.details["retry_after_seconds"]``
                carries the seconds until the next window opens.
        """
        if not getattr(self, "_caller_quota_enabled", True):
            return
        quota_limit = getattr(self, "_caller_quota_limit", 60)
        quota_window = getattr(self, "_caller_quota_window_seconds", 60)
        if now is None:
            now = datetime.now(UTC)
        state = self._caller_quota.get(caller_kind)
        if state is None:
            state = _QuotaState(
                window_start=now,
                window_size_seconds=quota_window,
                max_per_window=quota_limit,
            )
            self._caller_quota[caller_kind] = state

        elapsed = (now - state.window_start).total_seconds()
        if elapsed >= state.window_size_seconds:
            state.window_start = now
            state.request_count = 0

        if state.request_count >= state.max_per_window:
            retry_after = max(0, int(state.window_size_seconds - elapsed))
            logger.debug(
                "caller_quota_exceeded: caller_kind=%s request_count=%s "
                "max_per_window=%s retry_after_seconds=%s",
                caller_kind,
                state.request_count,
                state.max_per_window,
                retry_after,
            )
            raise RateLimitError(
                limit=f"caller_kind={caller_kind.value}",
                retry_after_seconds=retry_after,
            )

        state.request_count += 1

    #: How many recent dispatch ids one pool's monitor row remembers.
    _RECENT_DISPATCH_LIMIT = 50

    def _remember_dispatch(
        self, pool_id: str, workflow_id: str, result: dict[str, Any]
    ) -> None:
        """Remember one pool-dispatch workflow id for the monitor surface."""
        history = self._recent_dispatches.setdefault(pool_id, [])
        history.append(
            {
                "workflow_id": workflow_id,
                "status": str(result.get("status") or "unknown"),
            }
        )
        if len(history) > self._RECENT_DISPATCH_LIMIT:
            del history[: -self._RECENT_DISPATCH_LIMIT]

    def _dispatch_surface(
        self, pool_id: str, records: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """The workflow-id fields ``aggregate_results`` adds for one pool.

        Reads the durable ``pool-dispatch/v1/`` records written by the
        pool lane first, then merges this manager's in-memory recent
        history so a dispatch is visible even before or without a
        substrate record. Deduped by ``workflow_id``.
        """
        entries: list[dict[str, Any]] = []
        seen: set[str] = set()
        for record in records:
            if record.get("pool_id") != pool_id:
                continue
            workflow_id = record.get("workflow_id")
            if not isinstance(workflow_id, str) or workflow_id in seen:
                continue
            seen.add(workflow_id)
            entries.append(
                {
                    "workflow_id": workflow_id,
                    "status": str(record.get("status") or "unknown"),
                }
            )
        for entry in self._recent_dispatches.get(pool_id, []):
            workflow_id = entry.get("workflow_id")
            if not isinstance(workflow_id, str) or workflow_id in seen:
                continue
            seen.add(workflow_id)
            entries.append(dict(entry))
        surface: dict[str, Any] = {
            "dispatches": entries,
            "workflow_ids": [entry["workflow_id"] for entry in entries],
        }
        if entries:
            surface["workflow_id"] = entries[-1]["workflow_id"]
        return surface

    @staticmethod
    def _is_settled_dispatch_snapshot(snapshot: dict[str, Any]) -> bool:
        """Whether a dispatch snapshot is in an absorbing terminal state."""
        return is_settled_summary(snapshot)

    def _stabilize_dispatches(
        self, pool_id: str, raw: Any
    ) -> dict[str, dict[str, Any]]:
        """Enforce settled-is-final on one pool's per-dispatch snapshots.

        A snapshot that has been observed settled is remembered by the
        aggregate layer. A later poll returning a non-terminal view for
        the same dispatch id cannot replace it, and a settled dispatch the
        pool no longer reports is still surfaced for its pool (so a
        ``pool_monitor`` poll cannot make a settled dispatch disappear or
        regress).
        """
        if not isinstance(raw, dict):
            return {}
        snapshots: dict[str, dict[str, Any]] = {
            dispatch_id: copy.deepcopy(snapshot)
            for dispatch_id, snapshot in raw.items()
            if isinstance(dispatch_id, str) and isinstance(snapshot, dict)
        }
        for dispatch_id, snapshot in list(snapshots.items()):
            stored = self._settled_dispatches.get(dispatch_id)
            if stored is not None:
                snapshots[dispatch_id] = copy.deepcopy(stored)
            elif self._is_settled_dispatch_snapshot(snapshot):
                self._settled_dispatches[dispatch_id] = copy.deepcopy(snapshot)
        for dispatch_id, stored in self._settled_dispatches.items():
            if dispatch_id in snapshots:
                continue
            if stored.get("pool_id") == pool_id:
                snapshots[dispatch_id] = copy.deepcopy(stored)
        return snapshots

    async def aggregate_results(
        self,
        pool_ids: list[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        # Implements: REQ-C08 -- settled-is-final is enforced here, at the
        # aggregate layer pool_monitor reads, not only at the dispatch record.
        """Aggregate results from multiple pools concurrently.

        Uses asyncio.gather to collect from all pools in parallel (10x performance improvement).

        Each pool's row also surfaces the workflow ids of its pool
        dispatches (``workflow_id``, ``workflow_ids``, ``dispatches``) so
        ``mahavishnu_pool_monitor`` resolves a pool dispatch's workflow
        identity at the aggregate layer, not only in the dispatch record.

        Args:
            pool_ids: List of pool IDs (None = all pools)

        Returns:
            Dictionary mapping pool_id -> aggregated results

        Example:
            ```python
            # Aggregate results from all pools
            results = await pool_mgr.aggregate_results()

            # Aggregate from specific pools
            results = await pool_mgr.aggregate_results(
                pool_ids=["pool_abc", "pool_def"]
            )
            ```
        """
        if pool_ids is None:
            pool_ids = list(self._pools.keys())

        # Collect from all pools concurrently using asyncio.gather
        async def collect_from_pool(pool_id: str) -> tuple[str, dict[str, Any]]:
            """Collect memory, status and per-dispatch states from a pool."""
            pool = self._pools.get(pool_id)
            if pool:
                memory = await _await_if_needed(pool.collect_memory())
                status = await _await_if_needed(pool.status())
                payload: dict[str, Any] = {
                    "memory_count": len(memory),
                    "status": status.value,
                    **_dispatch_surface(pool_id),
                }
                dispatch_reader = getattr(pool, "dispatch_states", None)
                if callable(dispatch_reader):
                    try:
                        raw_dispatches = await _await_if_needed(dispatch_reader())
                    except Exception as exc:  # noqa: BLE001, RUF100  # advisory read; pool rows still surface
                        logger.warning(
                            "Pool dispatch-state read failed for %s: %s",
                            pool_id,
                            exc,
                        )
                        raw_dispatches = None
                    if isinstance(raw_dispatches, dict):
                        payload["dispatches"] = self._stabilize_dispatches(
                            pool_id, raw_dispatches
                        )
                return pool_id, payload
            return pool_id, {"memory_count": 0, "status": "not_found"}

        dispatch_records: list[dict[str, Any]] = []
        try:
            dispatch_records = list_pool_dispatch_records()
        except OSError, RuntimeError, TypeError, ValueError:
            logger.debug(
                "aggregate_results: pool dispatch record scan failed", exc_info=True
            )

        def _dispatch_surface(pool_id: str) -> dict[str, Any]:
            return self._dispatch_surface(pool_id, dispatch_records)

        # Execute all collection tasks concurrently (10x faster!)
        tasks = [collect_from_pool(pid) for pid in pool_ids]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Reconstruct dictionary, handling errors
        aggregated = {}
        for result in results:
            if isinstance(result, Exception):
                # Log error but don't fail entire aggregation
                logger.warning(f"Pool aggregation failed: {result}")
                continue

            pool_id, data = cast("tuple[str, dict[str, Any]]", result)
            aggregated[pool_id] = data

        return aggregated

    async def close_pool(self, pool_id: str) -> None:
        """Close a specific pool.

        Args:
            pool_id: Pool ID to close

        Example:
            ```python
            await pool_mgr.close_pool("pool_abc")
            ```
        """
        pool = self._pools.get(pool_id)
        if pool:
            await pool.stop()
            await self._persist_pool_state(pool_id, pool, "closed")
            # Clear the name→id index entry before dropping the pool.
            # BasePool.config is required (set in BasePool.__init__ at
            # pools/base.py:114); the .pop default=None guards against
            # any future pool type that bypasses BasePool.
            self._pools_by_name.pop(pool.config.name, None)
            del self._pools[pool_id]

            # Remove from tracking structures
            if pool_id in self._pool_worker_counts:
                del self._pool_worker_counts[pool_id]
            # Note: Heap entry will be cleaned up lazily by _get_least_loaded_pool()

            # Announce pool closure
            await self.message_bus.publish(
                {
                    "type": "pool_closed",
                    "source_pool_id": pool_id,
                    "payload": {"pool_id": pool_id},
                }
            )

            logger.info(f"Pool {pool_id} closed")
            self._refresh_pool_worker_metrics()

    async def close_all(self) -> None:
        """Close all pools.

        Example:
            ```python
            await pool_mgr.close_all()
            ```
        """
        pool_ids = list(self._pools.keys())
        logger.info(f"Closing {len(pool_ids)} pools...")

        for pool_id in pool_ids:
            await self.close_pool(pool_id)

        # Clear the recorded worker counts
        self._pool_worker_counts.clear()
        self._refresh_pool_worker_metrics()

        logger.info("All pools closed")

    def list_pool_registrations(self) -> list[dict[str, Any]]:
        """List registered pools from cached state, without probing them.

        Returns the same keys as :meth:`list_pools`, but reads each
        pool's cached ``_status`` and worker map synchronously instead
        of awaiting ``pool.status()`` for every pool. Selection that
        only needs static identity (``pool_type``, ``worker_type``) and
        the last known status avoids a live gather on every request.
        """
        pools_info: list[dict[str, Any]] = []
        for pool_id, pool in list(self._pools.items()):
            raw_status = getattr(pool, "_status", None)
            status = getattr(raw_status, "value", raw_status)
            pools_info.append(
                {
                    "pool_id": pool_id,
                    "pool_type": pool.config.pool_type,
                    "name": pool.config.name,
                    "status": str(status) if status is not None else "",
                    "workers": len(getattr(pool, "_workers", {})),
                    "min_workers": pool.config.min_workers,
                    "max_workers": pool.config.max_workers,
                    "supports_working_directory": bool(
                        getattr(pool, "supports_working_directory", False)
                    ),
                    "one_shot": bool(getattr(pool, "_is_one_shot", False)),
                    "worker_type": str(getattr(pool.config, "worker_type", "") or ""),
                }
            )
        return pools_info

    async def list_pools(self) -> list[dict[str, Any]]:
        """List all active pools with concurrent status collection.

        Uses asyncio.gather to check all pool statuses in parallel (10x performance improvement).

        Returns:
            List of pool information dictionaries

        Example:
            ```python
            pools = await pool_mgr.list_pools()
            for pool in pools:
                logger.info(f"{pool['pool_id']}: {pool['pool_type']} - {pool['status']}")
            ```
        """

        # Collect pool information concurrently (10x performance improvement!)
        async def get_pool_info(pool_id: str, pool: BasePool) -> dict[str, Any]:
            """Get information for a single pool."""
            status = await pool.status()
            return {
                "pool_id": pool_id,
                "pool_type": pool.config.pool_type,
                "name": pool.config.name,
                "status": status.value,
                "workers": len(pool._workers),
                "min_workers": pool.config.min_workers,
                "max_workers": pool.config.max_workers,
                # Whether this pool can start a session in a named
                # directory. A caller that needs worktree isolation
                # cannot tell from the rest of this dict: a pool that
                # reports True is the only kind that can honour
                # ``task["cwd"]``, and picking the wrong one puts the
                # worker in the shared checkout.
                "supports_working_directory": bool(
                    getattr(pool, "supports_working_directory", False)
                ),
                # The worker substrate this pool runs. A caller cannot
                # tell from the rest of this dict whether the pool
                # accepts a PROMPT or only a COMMAND: a SHELL-runtime
                # worker (e.g. ``terminal-claude``) reads a prompt,
                # while an isolated one (``terminal-shepherd``) has no prompt
                # channel at all and the pool turns the prompt into a
                # shell command, which the exec guard then rejects
                # with "Command '...' is not in the allowed list".
                "worker_type": str(getattr(pool.config, "worker_type", "") or ""),
            }

        # Execute all status checks concurrently
        tasks = [get_pool_info(pool_id, pool) for pool_id, pool in self._pools.items()]
        pools_info = await asyncio.gather(*tasks, return_exceptions=True)

        # Filter out exceptions and return valid results
        return [
            cast("dict[str, Any]", p)
            for p in pools_info
            if not isinstance(p, Exception)
        ]

    async def health_check(self) -> dict[str, Any]:
        """Get health status of all pools.

        Every pool carries its own ``state``, and the overall verdict is
        derived from those states rather than from the pool's own status
        string. **Two vocabularies, on purpose.** A pool's ``state`` is
        the canonical feed vocabulary
        (``mcp_common.health.feed.StatusValue``) -- ``healthy``,
        ``warming_up``, ``degraded``, ``failed`` -- so a pool's state is
        comparable with a subsystem feed's, and a pool that cannot serve
        is ``failed`` rather than one healthy pool in a count. The
        document's own ``status`` is the **fleet** verdict vocabulary
        (``healthy``, ``degraded``, ``unhealthy``), which is what
        ``build_mahavishnu_health_body`` speaks. ``unhealthy`` therefore
        means every pool is failed; a fleet that is still warming up is
        ``degraded``.

        The state comes from the pool's own status, not from the
        manager's worker count: a one-shot CLI pool keeps no resident
        workers by design and a RunPod pool holds a remote endpoint, so
        both report zero workers while they run and serve.

        Returns:
            Health status dictionary

        Example:
            ```python
            health = await pool_mgr.health_check()
            logger.info(f"Status: {health['status']}")
            logger.info(f"Active pools: {health['pools_active']}")
            ```
        """
        pools_info = await self.list_pools()

        for pool in pools_info:
            pool["state"] = _pool_feed_state(pool)

        overall_status = _overall_status_from_states(
            [pool["state"] for pool in pools_info]
        )

        return {
            "status": overall_status,
            "pools_active": len(self._pools),
            "pools": pools_info,
        }

    def set_pool_selector(self, selector: PoolSelector) -> None:
        """Set default pool selection strategy.

        Args:
            selector: Selection strategy

        Example:
            ```python
            pool_mgr.set_pool_selector(PoolSelector.LEAST_LOADED)
            ```
        """
        self._pool_selector = selector
        logger.info(f"Pool selector set to: {selector.value}")

    def get_message_bus_stats(self) -> dict[str, Any]:
        """Get message bus statistics.

        Returns:
            Message bus statistics
        """
        return self.message_bus.get_stats()
