"""Unified task routing and state synchronization.

Intelligent dispatcher that routes tasks to appropriate orchestration adapters
based on task type, capabilities, and system state. Enables Prefect, Agno,
and LlamaIndex to work together in coordinated workflows.

Architecture:
    ┌─────────────────┐
    │  Mahavishnu Core          │
    │  • Task Analyzer            │
    │  • Adapter Registry            │
    │  • State Manager             │
    └─────────────────┘
                   ↓
        [Intelligent Routing]
                   ↓
    ┌─────────────────┐
    │ Statistical Router          │
    │  • Success rates            │
    │  • Latency scores          │
    │  • Pareto frontier           │
    │  • Confidence intervals      │
    └─────────────────┘
                   ↓
        [Multi-Objective Optimization]
                   ↓
    ┌─────────────────┐
    │  Cost Optimizer            │
    │  • Budget tracking           │
    │  • Constraint solving       │
    │  • Strategy selection       │
    └─────────────────┘
                   ↓
        [Adapter Execution]
                   ↓
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
import logging
import re
import sys
from typing import TYPE_CHECKING, Any, ClassVar, cast
import uuid

from mahavishnu.core.adapters_contract.base import (
    AdapterType,
    OrchestratorAdapter,
)
from mahavishnu.core.context import get_app_from_context
from mahavishnu.core.errors import MahavishnuError
from mahavishnu.core.resilience import RetryExhaustedError, RetryPolicy, retry_async
from mahavishnu.core.routing_metrics import RoutingMetrics, get_routing_metrics
from mahavishnu.core.task_envelope import (
    TaskControlParams,
    TaskEnvelope,
    TaskParams,
    bounded_routing_type,
)
from mahavishnu.core.workflow.state import StateManager

if TYPE_CHECKING:
    from mahavishnu.core.cost_optimizer import CostOptimizer
    from mahavishnu.core.statistical_router import StatisticalRouter

# Import capability routing types (optional - for hybrid registry)
try:
    from mahavishnu.core.task_requirements import (
        TASK_CAPABILITY_REQUIREMENTS,
        ResolutionCache,
        RoutingDecision,
        TaskRequirements,
    )

    AdapterResolutionResult = RoutingDecision  # internal alias preserved
    CAPABILITY_ROUTING_AVAILABLE = True
except ImportError:
    CAPABILITY_ROUTING_AVAILABLE = False
    TaskRequirements: type[Any] | None = None
    RoutingDecision: type[Any] | None = None
    AdapterResolutionResult: type[Any] | None = None
    ResolutionCache: type[Any] | None = None
    TASK_CAPABILITY_REQUIREMENTS: dict[Any, Any] = {}

# Re-exported after the optional capability-routing import: task_requirements
# imports TaskType from this module, and binding it earlier would turn that
# circular import into a success and change runtime behaviour outside this
# enum unification.
from mahavishnu.core.metrics_schema import TaskType

logger = logging.getLogger(__name__)

#: ``AdapterType(value)`` raises ``ValueError`` for a value that matches no
#: member (including unhashable values, which Python 3.14's enum lookup
#: falls back to linear comparison for). The fallback below also tries
#: member-value equality for probes whose equality only matches on a later
#: call. Any other error is a bug and propagates.
_ADAPTER_TYPE_ERRORS: tuple[type[Exception], ...] = (ValueError,)

#: Failures of ``CapabilityRouter.route`` resolution: the injected registry
#: raises ``RuntimeError`` when discovery fails, and malformed candidates
#: (non-iterable capabilities, missing priority/adapter_id fields) raise
#: ``TypeError``/``AttributeError``. Anything else propagates.
_CAPABILITY_ROUTE_ERRORS: tuple[type[Exception], ...] = (
    RuntimeError,
    TypeError,
    AttributeError,
)

#: Failures of ``adapter.get_health()``: shipped adapters turn their own
#: probe failures into a status dict, but the worker adapter raises
#: ``ConfigurationError`` (a ``MahavishnuError``) when no terminal adapter
#: is available and ``RuntimeError`` when its manager config is missing.
#: Any other exception is a bug in the adapter and propagates.
_ADAPTER_HEALTH_ERRORS: tuple[type[Exception], ...] = (
    MahavishnuError,
    RuntimeError,
)

#: Failures in the ``execute_with_fallback`` attempt body: ``retry_async``
#: wraps adapter failures in ``RetryExhaustedError`` (caught just above), an
#: unsuccessful adapter result is raised as ``RuntimeError``, and the
#: metrics recorder raises ``RuntimeError`` when its counter is missing.
_EXECUTE_FALLBACK_ERRORS: tuple[type[Exception], ...] = (RuntimeError,)


class RouterMode(StrEnum):
    """Routing modes for adapter selection."""

    STATISTICAL = "statistical"  # Use success rates and latency scores
    COST_OPTIMIZED = "cost_optimized"  # Use cost optimization and budgets
    ADAPTIVE = "adaptive"  # Switch strategies based on performance
    CAPABILITY = "capability"  # Use capability-based routing (hybrid registry)


@dataclass(slots=True)
class AdapterExecutionStats:
    """Per-adapter execution statistics."""

    successes: int = 0
    failures: int = 0
    total_attempts: int = 0

    @property
    def success_rate(self) -> float:
        total = self.successes + self.failures
        return self.successes / total if total else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "successes": self.successes,
            "failures": self.failures,
            "total_attempts": self.total_attempts,
            "success_rate": self.success_rate,
        }


@dataclass(slots=True)
class WorkflowState:
    workflow_id: str
    adapter_states: dict[str, dict[str, Any]] = field(default_factory=dict)


def _candidate_capabilities(candidate: Any) -> list[str]:
    """Extract the capability names advertised by an adapter candidate.

    Prefers the direct attribute (test mocks), falling back to the metadata
    dict.
    """
    direct = getattr(candidate, "capabilities", None)
    if direct is not None:
        return list(direct)
    meta = getattr(candidate, "metadata", None) or {}
    return list(meta.get("capabilities", []))


def _matching_adapters(candidates: list, required_caps: list[str]) -> list:
    """Filter adapter candidates down to those covering every required cap."""
    required_caps_set = set(required_caps)
    return [
        c
        for c in candidates
        if required_caps_set.issubset(set(_candidate_capabilities(c)))
    ]


class CapabilityRouter:
    """Route tasks based on adapter capabilities, not hardcoded mappings.

    This router uses the HybridAdapterRegistry to find adapters that match
    task requirements based on capabilities. It replaces the hardcoded
    TASK_TYPE_ROUTING dictionary with dynamic capability-based resolution.

    Features:
    - Task type → required capabilities mapping
    - Dynamic adapter discovery based on capabilities
    - Resolution caching for performance
    - Fallback chains for graceful degradation
    - Integration with HybridAdapterRegistry

    Example:
        >>> router = CapabilityRouter(registry)
        >>> decision = await router.route(TaskType.AI_TASK)
        >>> print(decision.adapter_name)  # "agno" or "worker"
    """

    # Task type → required capabilities mapping
    TASK_CAPABILITY_REQUIREMENTS: ClassVar[dict[TaskType, list[str]]] = {
        TaskType.RAG_QUERY: ["rag", "vector_search"],
        TaskType.BATCH_TASK: ["batch", "workflow", "deploy_flows"],
        TaskType.INTERACTIVE_TASK: ["multi_agent", "tool_use", "conversational"],
        TaskType.AI_TASK: ["multi_agent", "tool_use"],
        TaskType.WORKFLOW: ["deploy_flows", "monitor_execution"],
        TaskType.CLI_TASK: ["tool_use", "monitor_execution"],
    }

    def __init__(
        self,
        registry: Any | None = None,
        cache_ttl_seconds: int = 300,
    ):
        """Initialize CapabilityRouter.

        Args:
            registry: Oneiric ``Resolver`` (or any object with a
                ``list_active(domain)`` method) for adapter discovery.
                The legacy ``HybridAdapterRegistry.find_by_capabilities``
                interface is no longer supported — migration to Oneiric
                substrate (Phase 2).
            cache_ttl_seconds: TTL for resolution cache
        """
        self.registry = registry
        self._cache: Any = None

        if CAPABILITY_ROUTING_AVAILABLE and ResolutionCache is not None:
            self._cache = ResolutionCache(ttl_seconds=cache_ttl_seconds)

        logger.info(
            f"CapabilityRouter initialized: "
            f"registry={'provided' if registry else 'none'}, "
            f"cache_enabled={self._cache is not None}"
        )

    def _cached_decision(self, cache_key: str) -> Any:
        """Return a cached routing decision, or None on a cache miss."""
        if self._cache:
            cached = self._cache.get(cache_key)
            if cached:
                logger.debug(f"Cache hit for {cache_key}")
                return cached
        return None

    async def _resolve_candidates(self, required_caps: list[str]) -> list:
        """Resolve the adapter candidates exposed by the registry.

        Two supported interfaces:
        1. Oneiric ``Resolver.list_active("adapter")`` — returns Candidates.
        2. Legacy ``HybridAdapterRegistry.find_by_capabilities(caps)`` —
           returns AdapterMetadata-shaped objects.

        The legacy interface is preserved during the migration so
        existing test mocks continue to work; once Phase 2 ships the
        mocks are updated to use the new shape (see the test file
        comments).
        """
        if hasattr(self.registry, "list_active"):
            # Oneiric ``Resolver`` path — exception propagates so
            # callers see the substrate error in the route result.
            return list(self.registry.list_active("adapter"))
        if hasattr(self.registry, "find_by_capabilities"):
            # Legacy path: ``find_by_capabilities`` may be sync or async.
            result = self.registry.find_by_capabilities(required_caps)
            if hasattr(result, "__await__"):
                return list(await result)
            return list(result)
        return []

    def _build_resolution(
        self,
        best_adapter: Any,
        task_type: TaskType,
        required_caps: list[str],
        resolution_time_ms: float,
        cache_key: str,
    ) -> Any:
        """Build the routing decision (or its dict fallback) for one adapter."""
        if CAPABILITY_ROUTING_AVAILABLE and RoutingDecision is not None:
            decision = RoutingDecision(
                adapter_name=best_adapter.adapter_id,
                adapter=None,  # Lazy-loaded by registry
                matched_capabilities=[
                    cap
                    for cap in required_caps
                    if cap in _candidate_capabilities(best_adapter)
                ],
                resolution_time_ms=resolution_time_ms,
                fallback_used=False,
                explanation=f"Selected {best_adapter.adapter_id} based on capabilities: {required_caps}",
            )

            # Cache the decision
            if self._cache:
                self._cache.set(cache_key, decision)

            return decision

        return {
            "success": True,
            "adapter": best_adapter.adapter_id,
            "task_type": task_type.value,
            "matched_capabilities": [
                cap for cap in required_caps if cap in best_adapter.capabilities
            ],
            "resolution_time_ms": resolution_time_ms,
        }

    async def route(
        self,
        task_type: TaskType,
        additional_capabilities: list[str] | None = None,
        domain: str = "orchestration",
    ) -> Any:
        """Find best adapter based on task requirements.

        Args:
            task_type: Type of task to route
            additional_capabilities: Extra capabilities beyond task defaults
            domain: Domain for adapter resolution

        Returns:
            AdapterResolutionResult with selected adapter, or dict with error
        """
        # Check cache first
        cache_key = f"{domain}:{task_type.value}:{additional_capabilities or []}"
        cached = self._cached_decision(cache_key)
        if cached:
            return cached

        # Get required capabilities for task type
        required_caps = list(self.TASK_CAPABILITY_REQUIREMENTS.get(task_type, []))
        if additional_capabilities:
            required_caps.extend(additional_capabilities)

        # If no registry available, return fallback
        if not self.registry:
            return {
                "success": False,
                "error": "No adapter registry configured",
                "task_type": task_type.value,
                "required_capabilities": required_caps,
            }

        # Find adapters matching capabilities
        import time

        start_time = time.time()

        try:
            candidates_iter = await self._resolve_candidates(required_caps)
            matching_adapters = _matching_adapters(candidates_iter, required_caps)

            if not matching_adapters:
                return {
                    "success": False,
                    "error": f"No adapter found with capabilities: {required_caps}",
                    "task_type": task_type.value,
                    "required_capabilities": required_caps,
                }

            # Select best adapter (highest priority)
            best_adapter = max(matching_adapters, key=lambda m: m.priority or 0)
            resolution_time_ms = (time.time() - start_time) * 1000

            # Create routing decision
            return self._build_resolution(
                best_adapter,
                task_type,
                required_caps,
                resolution_time_ms,
                cache_key,
            )

        except _CAPABILITY_ROUTE_ERRORS as e:  # registry/candidate failure
            logger.error(f"Capability routing failed: {e}")
            return {
                "success": False,
                "error": str(e),
                "task_type": task_type.value,
                "required_capabilities": required_caps,
            }

    def invalidate_cache(self) -> None:
        """Clear the resolution cache."""
        if self._cache:
            self._cache.invalidate()
            logger.info("CapabilityRouter cache invalidated")

    def get_cache_stats(self) -> dict[str, Any]:
        """Get cache statistics."""
        if self._cache:
            return self._cache.get_stats()
        return {"enabled": False}

    def set_registry(self, registry: Any) -> None:
        """Set or update the adapter registry.

        Args:
            registry: HybridAdapterRegistry instance
        """
        self.registry = registry
        self.invalidate_cache()
        logger.info("CapabilityRouter registry updated")


# Snapshot of the TaskType enum captured at module-import time. This
# reference is used by ``_normalize_task_type`` so its ``isinstance``
# and iteration stay anchored to the real enum even when sibling
# tests monkeypatch ``mahavishnu.core.task_router.TaskType`` with a
# ``side_effect=ValueError`` MagicMock.
_TASK_TYPE = TaskType


class RoutingStrategy(StrEnum):
    """Routing strategies for adapter selection.

    Each strategy optimizes for a different objective:
    - COST: Minimize execution cost (use cheapest adapter)
    - LATENCY: Minimize response time (use fastest adapter)
    - SUCCESS_RATE: Maximize reliability (use most reliable adapter)
    - BALANCED: Multi-objective optimization (Pareto frontier)
    """

    COST = "cost"
    LATENCY = "latency"
    SUCCESS_RATE = "success_rate"
    BALANCED = "balanced"


# Intent classification patterns for natural language task descriptions
INTENT_PATTERNS: dict[TaskType, list[str]] = {
    TaskType.AI_TASK: [
        r"\bai\s*(?:task|agent|assistant|model)",
        r"\bmulti[- ]?agent",
        r"\bllm\b",
        r"\bclaude\b",
        r"\bgpt\b",
        r"\bgenerate\b.*\bcode\b",
        r"\banalyze\b.*\bcode\b",
        r"\bwrite\b.*\bfunction\b",
        r"\bsweep\b.*\brepo",
        r"\bsecurity\s*scan\b",
        r"\bcode\s*review\b",
        r"\bimplement\b.*\bfeature\b",
    ],
    TaskType.RAG_QUERY: [
        r"\brag\b",
        r"\bretrieval\b",
        r"\bvector\s*search\b",
        r"\bembed\b",
        r"\bsemantic\s*search\b",
        r"\bquery\b.*\bdocument",
        r"\bsearch\b.*\bknowledge",
        r"\bcontext\b.*\bretrieval",
        r"\bchunk\b.*\bembed",
        r"\bindex\b.*\bdocument",
    ],
    TaskType.WORKFLOW: [
        r"\bworkflow\b",
        r"\bflow\b",
        r"\bpipeline\b",
        r"\bdeploy\b",
        r"\bschedule\b",
        r"\bautomation\b",
        r"\btask\s*chain\b",
        r"\bstep\b.*\bstep\b",
        r"\bmulti[- ]?stage\b",
        r"\borchestrate\b",
        r"\bcoordinate\b.*\brepo",
    ],
    TaskType.BATCH_TASK: [
        r"\bbatch\b",
        r"\bbulk\b",
        r"\bparallel\b",
        r"\bscale\b",
        r"\bmultiple\s*repo",
        r"\bsweep\b.*\bbackend\b",
        r"\bsweep\b.*\bfrontend\b",
        r"\ball\s*repo",
        r"\bmass\s*update\b",
    ],
    TaskType.CRITICAL_TASK: [
        r"\bcritical\b",
        r"\bproduction\b",
        r"\bdeploy\b.*\bprod\b",
        r"\bhotfix\b",
        r"\bemergency\b",
        r"\burgent\b",
        r"\bsecurity\s*patch\b",
    ],
    TaskType.INTERACTIVE_TASK: [
        r"\binteractive\b",
        r"\breal[- ]?time\b",
        r"\bchat\b",
        r"\bstreaming\b",
        r"\bwebsocket\b",
        r"\blive\b",
    ],
    TaskType.CLI_TASK: [
        r"\bcli\b",
        r"\bcommand\s*line\b",
        r"\bshell\s*command\b",
        r"\bterminal\b",
        r"\bsubprocess\b",
    ],
}


def _normalize_registered_adapters(
    registered: Collection[AdapterType | str],
) -> set[AdapterType]:
    """Resolve a registered-adapter collection to ``AdapterType`` members."""
    allowed: set[AdapterType] = set()
    for item in registered:
        if isinstance(item, AdapterType):
            allowed.add(item)
            continue
        if isinstance(item, str):
            try:
                allowed.add(AdapterType(item))
            except ValueError:
                continue
    return allowed


class TaskRouter:
    """Intelligent task routing with graceful fallback."""

    # Default fallback chains for each task type.
    #
    # HATCHET joins the workflow-shaped chains; the model-driven engines
    # stay ahead of it only where the task is model-shaped. WORKER is
    # reachable as the CLI_TASK primary and only ever follows the model
    # engines in AI_TASK (its contract is command plus prompt, not a
    # model-shaped call).
    #
    # req: REQ-C01
    DEFAULT_FALLBACK_CHAINS: ClassVar[dict[TaskType, list[AdapterType]]] = {
        TaskType.AI_TASK: [
            AdapterType.AGNO,  # Best for multi-agent AI tasks
            AdapterType.LLAMAINDEX,  # Good for RAG + AI
            AdapterType.PREFECT,  # General orchestration fallback
            AdapterType.WORKER,  # Last-resort CLI agent dispatch
        ],
        TaskType.RAG_QUERY: [
            AdapterType.LLAMAINDEX,  # Primary RAG engine
            AdapterType.AGNO,  # Can use tools for RAG
            AdapterType.PREFECT,  # Orchestration fallback
        ],
        TaskType.WORKFLOW: [
            AdapterType.PREFECT,  # Primary workflow engine
            AdapterType.HATCHET,  # Durable event-driven engine
            AdapterType.AGNO,  # Can orchestrate via agents
            AdapterType.LLAMAINDEX,  # Pipeline fallback
        ],
        TaskType.BATCH_TASK: [
            AdapterType.PREFECT,  # Best for batch orchestration
            AdapterType.HATCHET,  # Durable batch engine
            AdapterType.AGNO,  # Parallel agent execution
            AdapterType.LLAMAINDEX,  # Batch indexing
        ],
        TaskType.CRITICAL_TASK: [
            AdapterType.PREFECT,  # Most reliable for critical tasks
            AdapterType.HATCHET,  # Durable event-driven fallback
            AdapterType.AGNO,  # Agent-based monitoring
            AdapterType.LLAMAINDEX,  # Documented fallback
        ],
        TaskType.INTERACTIVE_TASK: [
            AdapterType.AGNO,  # Best for interactive chat
            AdapterType.LLAMAINDEX,  # Streaming queries
            AdapterType.PREFECT,  # Real-time workflows
        ],
        TaskType.CLI_TASK: [
            AdapterType.WORKER,  # Primary command + prompt dispatcher
            AdapterType.PREFECT,  # Orchestration fallback
            AdapterType.AGNO,  # Agent fallback
            AdapterType.LLAMAINDEX,  # Pipeline fallback
        ],
    }

    DEFAULT_PREFERENCE_ORDER: ClassVar[list] = [
        AdapterType.PREFECT,
        AdapterType.AGNO,
        AdapterType.LLAMAINDEX,
    ]

    def __init__(
        self,
        adapter_registry: Mapping[AdapterType | str, OrchestratorAdapter] | None = None,
        state_manager: StateManager | None = None,
        router_mode: RouterMode = RouterMode.STATISTICAL,
        metrics: RoutingMetrics | None = None,
        fallback_chains: dict[TaskType, list[AdapterType]] | None = None,
        default_strategy: RoutingStrategy = RoutingStrategy.BALANCED,
    ) -> None:
        self._adapter_registry = adapter_registry
        self._adapter_stats: dict[str, AdapterExecutionStats] = {}
        self.state_manager = state_manager or StateManager()
        self.router_mode = router_mode
        self.metrics = metrics if metrics is not None else get_routing_metrics()
        self.fallback_chains = fallback_chains or self.DEFAULT_FALLBACK_CHAINS.copy()
        self.default_strategy = default_strategy
        self._statistical_router: StatisticalRouter | None = None
        self._cost_optimizer: CostOptimizer | None = None

        logger.info(
            f"TaskRouter initialized: mode={router_mode.value}, "
            f"strategy={default_strategy.value}, "
            f"metrics_enabled={self.metrics is not None}"
        )

    @staticmethod
    def _normalize_task_type(task_type: Any) -> TaskType:
        # ``TaskType`` is resolved at call time (via ``_TASK_TYPE`` snapshot +
        # live-module re-lookup) so ``isinstance`` and iteration stay anchored
        # to the real enum even when sibling tests:
        # 1. Monkeypatch ``mahavishnu.core.task_router.TaskType`` with a
        #    ``side_effect=ValueError`` MagicMock
        #    (``test_main_cli.py::TestAdapterResolve::test_adapter_resolve_invalid_task_type``).
        # 2. Call ``importlib.reload(mahavishnu.core.task_router)``
        #    (``test_task_router_core.py``) — the reload rebuilds the
        #    ``TaskType`` class, and any reference captured at module-import
        #    time becomes a stale *different class object* whose members no
        #    longer ``is``-compare equal to the live module's members.
        # Without the live lookup, ``is TaskType.AI_TASK`` assertions in
        # ``test_task_router_coverage.py`` fail because the test holds the
        # pre-reload class while the function returns the post-reload class.
        # Also: when the caller passes an *enum member* of the pre-reload
        # class, we still need to return the *post-reload* member (whose
        # ``is`` identity matches the test's current module attribute), so we
        # always look up by value rather than short-circuiting on isinstance.
        _live_task_type = _TASK_TYPE
        if (
            sys.modules[__name__].TaskType is not _live_task_type
        ):  # pragma: no cover - reload branch
            _live_task_type = sys.modules[__name__].TaskType
        if isinstance(task_type, _live_task_type):
            # Re-look-up by value to guarantee we return the *current* class's
            # member, not a stale reference captured by an earlier import.
            task_type_str = task_type.value
            for candidate in _live_task_type:
                if candidate.value == task_type_str:
                    return candidate
            return _live_task_type.WORKFLOW
        task_type_str = str(task_type or _live_task_type.WORKFLOW.value)
        for candidate in _live_task_type:
            if candidate.value == task_type_str:
                return candidate
        return _live_task_type.WORKFLOW

    @staticmethod
    def _coerce_adapter_type(adapter: AdapterType | str | None) -> AdapterType | None:
        if adapter is None:
            return None
        if isinstance(adapter, AdapterType):
            return adapter
        try:
            return AdapterType(adapter)
        except _ADAPTER_TYPE_ERRORS:
            for adapter_type in AdapterType:
                if adapter_type.value == adapter:
                    return adapter_type
        return None

    def get_adapters(self) -> Mapping[AdapterType | str, OrchestratorAdapter]:
        """Return the dispatch adapter registry this router consults.

        An explicit mapping wins; otherwise the active ``MahavishnuApp.adapters``
        from the context is read lazily, so a router built without an app still
        sees the app's adapters once it exists.
        """
        if self._adapter_registry is not None:
            return self._adapter_registry
        app = get_app_from_context()
        adapters = getattr(app, "adapters", None) if app is not None else None
        return adapters if isinstance(adapters, Mapping) else {}

    def get_adapter(
        self, adapter_type: AdapterType | str | None
    ) -> OrchestratorAdapter | None:
        """Look up an adapter in the dispatch registry by type or value."""
        adapter_enum = self._coerce_adapter_type(adapter_type)
        if adapter_enum is None:
            return None
        return self.get_adapters().get(adapter_enum)

    def _record_execution(self, adapter_type: AdapterType, success: bool) -> None:
        stats = self._adapter_stats.setdefault(
            adapter_type.value, AdapterExecutionStats()
        )
        stats.total_attempts += 1
        if success:
            stats.successes += 1
        else:
            stats.failures += 1

    def _get_adapter_statistics(self) -> dict[str, dict[str, Any]]:
        return {name: stats.to_dict() for name, stats in self._adapter_stats.items()}

    def _normalize_preference_order(
        self,
        preference_order: list[AdapterType | str] | None,
    ) -> list[AdapterType]:
        if not preference_order:
            return []
        normalized: list[AdapterType] = []
        for adapter in preference_order:
            adapter_type = self._coerce_adapter_type(adapter)
            if adapter_type is not None and adapter_type not in normalized:
                normalized.append(adapter_type)
        return normalized

    def _default_preference_order(self, task_type: TaskType) -> list[AdapterType]:
        preference_order = self.fallback_chains.get(task_type)
        if preference_order is None:
            return list(self.DEFAULT_PREFERENCE_ORDER)
        return list(preference_order)

    async def analyze_task(self, task: dict[str, Any]) -> dict[str, Any]:
        """Analyze task requirements and determine optimal routing strategy."""
        task_type = self._normalize_task_type(task.get("task_type"))

        needs_deployment = task.get("needs_deployment", False)
        needs_monitoring = task.get("needs_monitoring", False)
        needs_ai_agents = task_type in (TaskType.AI_TASK, TaskType.INTERACTIVE_TASK)
        needs_rag = task_type == TaskType.RAG_QUERY
        needs_batch = task_type == TaskType.BATCH_TASK
        needs_cli = task_type == TaskType.CLI_TASK

        if task_type == TaskType.WORKFLOW:
            recommended_adapter = AdapterType.PREFECT
        elif task_type == TaskType.AI_TASK:
            recommended_adapter = AdapterType.AGNO
        elif task_type == TaskType.RAG_QUERY:
            recommended_adapter = AdapterType.LLAMAINDEX
        elif task_type == TaskType.BATCH_TASK:
            recommended_adapter = AdapterType.PREFECT
        elif task_type == TaskType.INTERACTIVE_TASK:
            recommended_adapter = AdapterType.AGNO
        elif task_type == TaskType.CLI_TASK:
            recommended_adapter = AdapterType.WORKER
        else:
            recommended_adapter = AdapterType.PREFECT

        adapter_health = await self._get_adapter_health(recommended_adapter)

        return {
            "task_type": task_type.value,
            "recommended_adapter": recommended_adapter,
            "adapter_health": adapter_health,
            "routing_mode": self.router_mode.value,
            "analysis": (
                f"Task requires {'deployment' if needs_deployment else 'standard'} processing"
                f"{' with monitoring' if needs_monitoring else ''}"
                f"{' and AI agents' if needs_ai_agents else ''}"
                f"{', RAG' if needs_rag else ''}"
                f"{', batch' if needs_batch else ''}"
                f"{', CLI' if needs_cli else ''}"
            ),
        }

    async def route(
        self,
        task: dict[str, Any],
        preference_order: list[AdapterType | str] | None = None,
    ) -> dict[str, Any]:
        """Route task to optimal adapter with metrics tracking."""
        task_type = self._normalize_task_type(task.get("task_type"))
        candidates = self._normalize_preference_order(
            preference_order or task.get("preference_order")
        )
        if not candidates:
            analysis = await self.analyze_task(task)
            candidates = [analysis["recommended_adapter"]]
            for adapter_type in self._default_preference_order(task_type):
                if adapter_type not in candidates:
                    candidates.append(adapter_type)

        selected_adapter: AdapterType | None = None
        for adapter_type in candidates:
            adapter = self.get_adapter(adapter_type)
            # REQ-CLEAN-001: skip the is_available() gate. The base
            # OrchestratorAdapter protocol doesn't require it, and no
            # production adapter implements it; the previous getattr
            # guard silently filtered every adapter out, so route()
            # always returned "No adapter available". Trust that the
            # adapter is registered (= available for routing) and let
            # execute_with_fallback / adapter.execute() surface real
            # failures.
            if adapter is not None:
                selected_adapter = adapter_type
                break

        if selected_adapter is None:
            return {
                "success": False,
                "error": f"No adapter available for task type {task_type.value}",
                "task_type": task_type.value,
            }

        self.metrics.record_routing_decision(
            adapter=cast("Any", selected_adapter),
            task_type=cast("Any", task_type),
            preference_order=1,
        )

        logger.info(
            f"Routed {task_type.value} to {selected_adapter.value} (mode: {self.router_mode.value})"
        )

        return {
            "success": True,
            "adapter": selected_adapter,
            "task_type": task_type.value,
            "routing_mode": self.router_mode.value,
            "preference_order": [adapter.value for adapter in candidates],
        }

    async def execute_with_fallback(
        self,
        task: dict[str, Any],
        preference_order: list[AdapterType | str] | None = None,
        max_retries: int = 3,
        retry_delay_base: float = 1.0,
    ) -> dict[str, Any]:
        """Execute task with graceful fallback across adapters."""
        task_type = self._normalize_task_type(task.get("task_type"))
        prompt = task.get("prompt", "")
        repos = task.get("repos", [])

        # Build the same envelope every other builder builds. The old
        # execution context was ``{"task_type", "prompt", "repos"}`` — it
        # dropped the caller's ``params`` on the floor, so an adapter
        # never saw them.
        #
        # The routing type comes from the shared enum in
        # ``core.metrics_schema`` (this module's enum was unified with it in
        # Phase 2 task 0). The operation vocabulary has no overlap with the
        # routing one, so ``bounded_routing_type`` keeps its AI_TASK fallback.
        # The operation stays free-form.
        #
        # req: REQ-C02
        routing_type = bounded_routing_type({"type": task.get("task_type")})
        caller_params = task.get("params")
        if not isinstance(caller_params, dict):
            caller_params = {}
        envelope = TaskEnvelope(
            routing_type=routing_type,
            id=f"wf_{uuid.uuid4().hex[:8]}_{routing_type.value}",
            params=TaskParams.model_validate(
                {
                    **caller_params,
                    "prompt": prompt,
                    "operation": str(task.get("task_type") or "general"),
                }
            ),
            # The router's scope is the scope it dispatches over.
            control=TaskControlParams(repos=list(repos)),
        )

        candidates = self._normalize_preference_order(
            preference_order or task.get("preference_order")
        )
        if not candidates:
            candidates = self._default_preference_order(task_type)

        fallback_chain: list[AdapterType] = []
        total_attempts = 0
        last_error: Exception | None = None

        for adapter_type in candidates:
            adapter = self.get_adapter(adapter_type)
            if adapter is None:
                continue

            fallback_chain.append(adapter_type)
            retry_policy = RetryPolicy(
                max_attempts=max_retries,
                initial_delay_seconds=retry_delay_base,
                backoff_factor=2.0,
                max_delay_seconds=60.0,
            )

            async def _execute_adapter(
                adapter: Any = adapter,
                adapter_type: AdapterType = adapter_type,
            ) -> dict[str, Any]:
                # The projection is per-adapter: the worker adapter reads
                # its substrate, count and timeout from the top level, and
                # hatchet reads its dispatch target.
                projected = envelope.for_adapter(adapter_type.value)
                return await adapter.execute(task=projected, repos=repos)

            try:
                result, attempts = await retry_async(
                    _execute_adapter,
                    policy=retry_policy,
                    operation=f"task_router.{adapter_type.value}",
                    dependency=adapter_type.value,
                )
                total_attempts += attempts

                if isinstance(result, dict) and result.get("success") is False:
                    raise RuntimeError(
                        result.get("error") or "Adapter returned unsuccessful result"
                    )

                normalized_result = (
                    result.get("execution_id")
                    if isinstance(result, dict) and "execution_id" in result
                    else result
                )
                latency_ms = (
                    result.get("latency_ms", 0) if isinstance(result, dict) else 0
                )
                self._record_execution(adapter_type, success=True)
                self.metrics.record_adapter_execution(
                    adapter=cast("Any", adapter_type),
                    success=True,
                    latency_ms=latency_ms,
                )
                logger.info(
                    f"Task succeeded on {adapter_type.value} "
                    f"(attempts={attempts}, total_attempts={total_attempts})"
                )
                return {
                    "success": True,
                    "adapter": adapter_type,
                    "result": normalized_result,
                    "fallback_chain": fallback_chain,
                    "total_attempts": total_attempts,
                }

            except RetryExhaustedError as exc:
                total_attempts += exc.attempts
                last_error = (
                    exc.last_exception if exc.last_exception is not None else exc
                )
            except _EXECUTE_FALLBACK_ERRORS as exc:  # unsuccessful result
                last_error = exc

            self._record_execution(adapter_type, success=False)
            self.metrics.record_adapter_execution(
                adapter=cast("Any", adapter_type),
                success=False,
                latency_ms=0,
            )
            logger.warning(
                f"Adapter {adapter_type.value} failed after retries for task {task_type.value}: {last_error}"
            )

        return {
            "success": False,
            "error": str(last_error)
            if last_error is not None
            else "All adapters failed",
            "adapter": None,
            "result": None,
            "task_type": task_type.value,
            "fallback_chain": fallback_chain,
            "total_attempts": total_attempts,
        }

    async def get_adapter_statistics(self) -> dict[str, dict[str, Any]]:
        """Get execution statistics for all adapters."""
        return self._get_adapter_statistics()

    async def get_health(self) -> dict[str, Any]:
        """Get health status of routing system."""
        adapter_health = await self._get_all_adapter_health()
        return {
            "status": "healthy",
            "routing_mode": self.router_mode.value,
            "metrics_enabled": self.metrics is not None,
            "adapters_configured": len(self.get_adapters()),
            "adapters_healthy": sum(
                1 for h in adapter_health.values() if h.get("status") == "healthy"
            ),
        }

    async def _get_adapter_health(
        self, adapter_type: AdapterType | str
    ) -> dict[str, Any]:
        adapter_enum = self._coerce_adapter_type(adapter_type)
        if adapter_enum is None:
            return {
                "status": "not_configured",
                "error": f"Adapter {adapter_type} not registered",
            }

        adapter = self.get_adapter(adapter_enum)
        if not adapter:
            return {
                "status": "not_configured",
                "error": f"Adapter {adapter_enum.value} not registered",
            }

        try:
            if hasattr(adapter, "get_health"):
                health = await adapter.get_health()
                return {"adapter_type": adapter_enum.value, **health}
            return {
                "adapter_type": adapter_enum.value,
                "status": "available_but_no_health_check",
            }
        except _ADAPTER_HEALTH_ERRORS as e:  # adapter probe failure
            return {
                "adapter_type": adapter_enum.value,
                "status": "error",
                "error": str(e),
            }

    async def _get_all_adapter_health(self) -> dict[str, dict[str, Any]]:
        health = {}
        for key in self.get_adapters():
            adapter_enum = self._coerce_adapter_type(key)
            if adapter_enum is not None:
                health[adapter_enum.value] = await self._get_adapter_health(
                    adapter_enum
                )
        return health

    def classify_intent(self, intent: str) -> TaskType:
        """Classify natural language intent into TaskType.

        Uses pattern matching to determine the most likely task type
        from a natural language description.

        Args:
            intent: Natural language task description

        Returns:
            TaskType enum value

        Example:
            >>> router = TaskRouter()
            >>> router.classify_intent("sweep backend repos for security")
            TaskType.AI_TASK
            >>> router.classify_intent("search documents about APIs")
            TaskType.RAG_QUERY
            >>> router.classify_intent("deploy to production")
            TaskType.WORKFLOW
        """
        if not intent:
            logger.warning("Empty intent provided, defaulting to WORKFLOW")
            return TaskType.WORKFLOW

        intent_lower = intent.lower()

        # Score each task type based on pattern matches
        scores: dict[TaskType, int] = {}

        for task_type, patterns in INTENT_PATTERNS.items():
            score = 0
            for pattern in patterns:
                matches = len(re.findall(pattern, intent_lower, re.IGNORECASE))
                score += matches

            if score > 0:
                scores[task_type] = score

        # Return highest scoring task type
        if scores:
            best_type = max(scores, key=lambda t: scores[t], default=TaskType.WORKFLOW)
            logger.debug(
                f"Intent classified: '{intent[:50]}...' -> {best_type.value} (scores: {scores})"
            )
            return best_type

        # Default to WORKFLOW for unrecognized intents
        logger.debug(f"Intent defaulted to WORKFLOW: '{intent[:50]}...'")
        return TaskType.WORKFLOW

    def generate_fallback_chain(
        self,
        task_type: TaskType,
        preferred_adapter: AdapterType | None = None,
        registered: Collection[AdapterType | str] | None = None,
    ) -> list[AdapterType]:
        """Generate ordered fallback chain for a task type.

        Returns an ordered list of adapters to try, starting with
        the preferred adapter (if specified) or the default for the
        task type. When ``registered`` is provided, only adapters in that
        set are returned, so an unregistered or routing-disabled adapter
        is never attempted.

        Args:
            task_type: Type of task to route
            preferred_adapter: Optional preferred adapter to prioritize
            registered: Optional set of currently registered, routable
                adapter types or names

        Returns:
            Ordered list of AdapterType values

        Example:
            >>> router = TaskRouter()
            >>> router.generate_fallback_chain(TaskType.AI_TASK)
            [AdapterType.AGNO, AdapterType.LLAMAINDEX, AdapterType.PREFECT, AdapterType.WORKER]
            >>> router.generate_fallback_chain(TaskType.AI_TASK, AdapterType.LLAMAINDEX)
            [AdapterType.LLAMAINDEX, AdapterType.AGNO, AdapterType.PREFECT, AdapterType.WORKER]
        """
        # Get default chain for task type
        default_chain = self._default_preference_order(task_type)

        if preferred_adapter is None:
            chain = default_chain.copy()
        else:
            # Reorder chain to put preferred adapter first
            chain = [preferred_adapter]
            for adapter in default_chain:
                if adapter != preferred_adapter:
                    chain.append(adapter)

        if registered is not None:
            allowed = _normalize_registered_adapters(registered)
            chain = [adapter for adapter in chain if adapter in allowed]

        logger.debug(
            f"Fallback chain for {task_type.value}"
            f"{f' (preferred={preferred_adapter.value})' if preferred_adapter else ''}: "
            f"{[a.value for a in chain]}"
        )
        return chain

    async def get_adapter_scores(
        self,
        task_type: TaskType,
        context: dict[str, Any] | None = None,
    ) -> dict[AdapterType, float]:
        """Calculate scores for each adapter given a task type.

        Scores are normalized to 0.0-1.0 range, with higher being better.
        This is a simplified implementation - production use would integrate
        with StatisticalRouter for data-driven scoring.

        Args:
            task_type: Type of task to score for
            context: Optional context (budget, latency requirements, etc.)

        Returns:
            Dictionary mapping AdapterType to score (0.0-1.0)

        Example:
            >>> router = TaskRouter()
            >>> scores = await router.get_adapter_scores(TaskType.AI_TASK)
            >>> print(scores)
            {AdapterType.AGNO: 0.9, AdapterType.LLAMAINDEX: 0.7, AdapterType.PREFECT: 0.5}
        """
        # Default scores based on task type specialization
        default_scores: dict[TaskType, dict[AdapterType, float]] = {
            TaskType.AI_TASK: {
                AdapterType.AGNO: 0.9,  # Best for multi-agent
                AdapterType.LLAMAINDEX: 0.7,  # Good for RAG+AI
                AdapterType.PREFECT: 0.5,  # General purpose
                AdapterType.HATCHET: 0.45,  # Durable workflow fallback
                AdapterType.WORKER: 0.4,  # Last-resort CLI agent dispatch
            },
            TaskType.RAG_QUERY: {
                AdapterType.LLAMAINDEX: 0.95,  # Primary RAG engine
                AdapterType.AGNO: 0.7,  # Can use tools
                AdapterType.PREFECT: 0.4,  # Orchestration only
                AdapterType.HATCHET: 0.35,  # Durable workflow fallback
                AdapterType.WORKER: 0.3,  # Last-resort CLI agent dispatch
            },
            TaskType.WORKFLOW: {
                AdapterType.PREFECT: 0.95,  # Primary workflow
                AdapterType.HATCHET: 0.85,  # Durable event-driven engine
                AdapterType.AGNO: 0.7,  # Agent orchestration
                AdapterType.LLAMAINDEX: 0.5,  # Pipeline
                AdapterType.WORKER: 0.4,  # Command + prompt fallback
            },
            TaskType.BATCH_TASK: {
                AdapterType.PREFECT: 0.9,  # Best for batch
                AdapterType.HATCHET: 0.85,  # Durable batch engine
                AdapterType.AGNO: 0.8,  # Parallel agents
                AdapterType.LLAMAINDEX: 0.6,  # Batch indexing
                AdapterType.WORKER: 0.5,  # Command + prompt fallback
            },
            TaskType.CRITICAL_TASK: {
                AdapterType.PREFECT: 0.95,  # Most reliable
                AdapterType.HATCHET: 0.8,  # Durable event-driven fallback
                AdapterType.AGNO: 0.8,  # Monitored agents
                AdapterType.LLAMAINDEX: 0.7,  # Documented
                AdapterType.WORKER: 0.5,  # Command + prompt fallback
            },
            TaskType.INTERACTIVE_TASK: {
                AdapterType.AGNO: 0.9,  # Best for chat
                AdapterType.LLAMAINDEX: 0.8,  # Streaming
                AdapterType.PREFECT: 0.6,  # Real-time workflows
                AdapterType.HATCHET: 0.4,  # Durable workflow fallback
                AdapterType.WORKER: 0.3,  # Last-resort CLI agent dispatch
            },
            TaskType.CLI_TASK: {
                AdapterType.WORKER: 0.95,  # Primary command + prompt executor
                AdapterType.PREFECT: 0.6,  # Orchestration fallback
                AdapterType.AGNO: 0.5,  # Agent fallback
                AdapterType.LLAMAINDEX: 0.4,  # Pipeline fallback
                AdapterType.HATCHET: 0.35,  # Durable fallback
            },
        }

        scores = default_scores.get(
            task_type,
            {
                AdapterType.PREFECT: 0.7,
                AdapterType.AGNO: 0.6,
                AdapterType.LLAMAINDEX: 0.5,
                AdapterType.HATCHET: 0.4,
                AdapterType.WORKER: 0.3,
            },
        )

        # Apply context-based adjustments
        if context:
            scores = self._apply_context_adjustments(scores, context)

        logger.debug(f"Adapter scores for {task_type.value}: {scores}")
        return scores

    def _apply_context_adjustments(
        self,
        scores: dict[AdapterType, float],
        context: dict[str, Any],
    ) -> dict[AdapterType, float]:
        """Apply context-based score adjustments.

        Args:
            scores: Base scores for each adapter
            context: Context with budget, latency, reliability requirements

        Returns:
            Adjusted scores
        """
        adjusted = scores.copy()

        # Budget constraint: penalize expensive adapters
        max_cost = context.get("max_cost_usd")
        if max_cost is not None and max_cost < 0.10:
            # Tight budget: prefer LlamaIndex (local models)
            adjusted[AdapterType.LLAMAINDEX] *= 1.2
            adjusted[AdapterType.AGNO] *= 0.9  # Often uses paid APIs

        # Latency constraint: penalize slow adapters
        max_latency_ms = context.get("max_latency_ms")
        if max_latency_ms is not None and max_latency_ms < 5000:
            # Need fast response: prefer Prefect (orchestration overhead)
            adjusted[AdapterType.PREFECT] *= 1.1
            adjusted[AdapterType.AGNO] *= 0.95  # Agent reasoning time

        # Reliability constraint: prefer most reliable
        min_success_rate = context.get("min_success_rate")
        if min_success_rate is not None and min_success_rate > 0.95:
            # Critical: prefer Prefect (most tested)
            adjusted[AdapterType.PREFECT] *= 1.15

        # Normalize scores back to 0-1 range
        max_score = max(adjusted.values())
        if max_score > 1.0:
            adjusted = {k: v / max_score for k, v in adjusted.items()}

        return adjusted

    async def select_adapter(
        self,
        task_type: TaskType,
        strategy: RoutingStrategy | None = None,
        context: dict[str, Any] | None = None,
        registered: Collection[AdapterType | str] | None = None,
    ) -> AdapterType:
        """Select optimal adapter based on routing strategy.

        Args:
            task_type: Type of task to route
            strategy: Routing strategy (defaults to self.default_strategy)
            context: Optional context for scoring adjustments
            registered: Optional set of currently registered, routable
                adapter types or names

        Returns:
            Selected AdapterType

        Raises:
            ValueError: When ``registered`` is empty or names no scored
                adapter for this task type

        Example:
            >>> router = TaskRouter()
            >>> adapter = await router.select_adapter(
            ...     TaskType.AI_TASK,
            ...     RoutingStrategy.BALANCED,
            ...     {"max_cost_usd": 1.0}
            ... )
            >>> print(adapter)
            AdapterType.AGNO
        """
        strategy = strategy or self.default_strategy
        scores = await self.get_adapter_scores(task_type, context)

        # Apply strategy-specific adjustments
        if strategy == RoutingStrategy.COST:
            # Already handled in context adjustments
            pass
        elif strategy == RoutingStrategy.LATENCY:
            # Prefer faster adapters
            latency_bonus = {
                AdapterType.PREFECT: 1.15,
                AdapterType.LLAMAINDEX: 1.1,
                AdapterType.HATCHET: 1.05,
                AdapterType.AGNO: 1.0,
                AdapterType.WORKER: 0.95,
            }
            scores = {k: v * latency_bonus.get(k, 1.0) for k, v in scores.items()}
        elif strategy == RoutingStrategy.SUCCESS_RATE:
            # Prefer most reliable
            reliability_bonus = {
                AdapterType.PREFECT: 1.2,
                AdapterType.AGNO: 1.1,
                AdapterType.HATCHET: 1.05,
                AdapterType.LLAMAINDEX: 1.0,
                AdapterType.WORKER: 1.0,
            }
            scores = {k: v * reliability_bonus.get(k, 1.0) for k, v in scores.items()}
        # BALANCED: use scores as-is

        if registered is not None:
            allowed = _normalize_registered_adapters(registered)
            scores = {a: s for a, s in scores.items() if a in allowed}

        # Select highest scoring adapter
        if not scores:
            if registered is not None:
                raise ValueError(f"No routable adapter available for {task_type.value}")
            return AdapterType.PREFECT  # safe fallback when no scores available
        selected = max(scores, key=lambda a: scores[a], default=AdapterType.PREFECT)

        logger.info(
            f"Adapter selected: {selected.value} for {task_type.value} "
            f"(strategy={strategy.value}, score={scores[selected]:.2f})"
        )

        return selected

    def get_routing_info(
        self,
        task_type: TaskType,
        strategy: RoutingStrategy | None = None,
    ) -> dict[str, Any]:
        """Get complete routing information for a task type.

        Useful for debugging and logging routing decisions.

        Args:
            task_type: Type of task
            strategy: Routing strategy

        Returns:
            Dictionary with fallback chain, default adapter, and strategy
        """
        strategy = strategy or self.default_strategy
        fallback_chain = self.generate_fallback_chain(task_type)

        return {
            "task_type": task_type.value,
            "strategy": strategy.value,
            "fallback_chain": [a.value for a in fallback_chain],
            "primary_adapter": fallback_chain[0].value if fallback_chain else None,
            "total_adapters": len(fallback_chain),
        }


# Singleton instance for global access
_router: TaskRouter | None = None


def get_task_router() -> TaskRouter:
    """Get or create global TaskRouter singleton.

    Returns:
        Global TaskRouter instance
    """
    global _router
    if _router is None:
        _router = TaskRouter()
    return _router


def reset_task_router() -> None:
    """Reset the global TaskRouter singleton.

    Useful for testing and configuration reloads.
    """
    global _router
    _router = None
    logger.info("TaskRouter singleton reset")
