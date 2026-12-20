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

from dataclasses import dataclass, field
from enum import StrEnum
import json
import logging
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Any, ClassVar, cast
import uuid

from mahavishnu.core.adapters.base import (
    AdapterType,
    OrchestratorAdapter,
)
from mahavishnu.core.errors import MahavishnuError
from mahavishnu.core.resilience import RetryExhaustedError, RetryPolicy, retry_async
from mahavishnu.core.routing_metrics import RoutingMetrics, get_routing_metrics
from mahavishnu.core.status import WorkflowStatus
from mahavishnu.core.task_envelope import (
    TaskControlParams,
    TaskEnvelope,
    TaskParams,
    bounded_routing_type,
)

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


class TaskType(StrEnum):
    """Types of tasks that can be routed."""

    WORKFLOW = "workflow"
    AI_TASK = "ai_task"
    RAG_QUERY = "rag_query"
    BATCH_TASK = "batch_task"
    INTERACTIVE_TASK = "interactive_task"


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


class AdapterManager:
    """Minimal adapter registry used by TaskRouter and orchestration tests."""

    def __init__(self) -> None:
        self.adapters: dict[AdapterType, OrchestratorAdapter] = {}
        self._stats: dict[str, AdapterExecutionStats] = {}

    async def register_adapter(
        self, adapter_type: AdapterType, adapter: OrchestratorAdapter
    ) -> None:
        self.adapters[adapter_type] = adapter
        self._stats.setdefault(adapter_type.value, AdapterExecutionStats())

    def get_adapter(self, adapter: AdapterType | str) -> OrchestratorAdapter | None:
        adapter_type = self._coerce_adapter_type(adapter)
        if adapter_type is None:
            return None
        return self.adapters.get(adapter_type)

    def record_execution(
        self,
        adapter_type: AdapterType,
        success: bool,
    ) -> None:
        stats = self._stats.setdefault(adapter_type.value, AdapterExecutionStats())
        stats.total_attempts += 1
        if success:
            stats.successes += 1
        else:
            stats.failures += 1

    def get_statistics(self) -> dict[str, dict[str, Any]]:
        return {name: stats.to_dict() for name, stats in self._stats.items()}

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


@dataclass(slots=True)
class WorkflowState:
    workflow_id: str
    adapter_states: dict[str, dict[str, Any]] = field(default_factory=dict)


class StateManager:
    """Workflow state manager with file-based persistence.

    State is kept in-memory for fast access and persisted to a JSON file
    so that in-flight workflow state survives Mahavishnu restarts.

    Migration note (Bodai I0.5): File-based persistence is the Phase 0
    baseline. Migration to MCP via MCP is deferred to Phase 2 pending
    inter-service auth.
    """

    _DEFAULT_STATE_DIR = Path("data/workflow_state")

    def __init__(self, state_dir: Path | str | None = None) -> None:
        self._workflows: dict[str, dict[str, Any]] = {}
        self._state_dir = Path(state_dir) if state_dir else self._DEFAULT_STATE_DIR
        self._load()

    def _state_file(self) -> Path:
        return self._state_dir / "workflows.json"

    def _load(self) -> None:
        path = self._state_file()
        if not path.is_file():
            return
        try:
            data = json.loads(path.read_text())
            for wf_id, wf_data in data.items():
                record = self._default_record(wf_id)
                if isinstance(wf_data, dict):
                    record.update(wf_data)
                    adapter_states = wf_data.get("adapter_states", {})
                    if isinstance(adapter_states, dict):
                        record["adapter_states"] = adapter_states
                self._workflows[wf_id] = record
            logger.debug(
                "Loaded %d workflow states from %s", len(self._workflows), path
            )
        except Exception:  # task router — broad catch keeps state load non-fatal so an empty state survives a corrupt file
            logger.warning("Failed to load workflow state from %s", path, exc_info=True)

    def _persist(self) -> None:
        try:
            self._state_dir.mkdir(parents=True, exist_ok=True)
            data = dict(self._workflows)
            self._state_file().write_text(json.dumps(data, indent=2))
        except Exception:  # task router — broad catch keeps state persist non-fatal so transient fs errors don't crash routing
            logger.warning("Failed to persist workflow state", exc_info=True)

    @staticmethod
    def _normalize_status(value: Any | None) -> str | None:
        if value is None:
            return None
        if isinstance(value, WorkflowStatus):
            return value.value
        return str(value)

    @staticmethod
    def _now_iso() -> str:
        from datetime import UTC, datetime

        return datetime.now(UTC).isoformat()

    def _default_record(self, workflow_id: str) -> dict[str, Any]:
        now = self._now_iso()
        return {
            "workflow_id": workflow_id,
            "id": workflow_id,
            "status": WorkflowStatus.PENDING.value,
            "task": {},
            "repos": [],
            "created_at": now,
            "updated_at": now,
            "progress": 0,
            "results": [],
            "errors": [],
            "adapter_states": {},
        }

    def _ensure_record(self, workflow_id: str) -> dict[str, Any]:
        record = self._workflows.get(workflow_id)
        if record is None:
            record = self._default_record(workflow_id)
            self._workflows[workflow_id] = record
        return record

    def _copy_record(self, record: dict[str, Any]) -> dict[str, Any]:
        copied = dict(record)
        copied["task"] = dict(record.get("task", {}))
        copied["repos"] = list(record.get("repos", []))
        copied["results"] = list(record.get("results", []))
        copied["errors"] = list(record.get("errors", []))
        copied["adapter_states"] = {
            str(key): dict(value)
            for key, value in record.get("adapter_states", {}).items()
        }
        return copied

    async def create(
        self,
        workflow_id: str,
        task: dict[str, Any],
        repos: list[str],
    ) -> dict[str, Any]:
        record = self._default_record(workflow_id)
        record["task"] = dict(task)
        record["repos"] = list(repos)
        self._workflows[workflow_id] = record
        self._persist()
        return self._copy_record(record)

    async def update(self, workflow_id: str, **updates: Any) -> None:
        record = self._workflows.get(workflow_id)
        if record is None:
            return

        record["updated_at"] = self._now_iso()
        if "status" in updates:
            updates["status"] = self._normalize_status(updates["status"])
        if "task" in updates and isinstance(updates["task"], dict):
            updates["task"] = dict(updates["task"])
        if "repos" in updates and updates["repos"] is not None:
            updates["repos"] = list(updates["repos"])
        if "results" in updates and updates["results"] is not None:
            updates["results"] = list(updates["results"])
        if "errors" in updates and updates["errors"] is not None:
            updates["errors"] = list(updates["errors"])
        if "adapter_states" in updates and isinstance(updates["adapter_states"], dict):
            updates["adapter_states"] = {
                str(key): dict(value)
                for key, value in updates["adapter_states"].items()
            }
        record.update(updates)
        self._persist()

    async def get(self, workflow_id: str) -> dict[str, Any] | None:
        record = self._workflows.get(workflow_id)
        if record is None:
            return None
        return self._copy_record(record)

    async def list_workflows(
        self,
        status: WorkflowStatus | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        status_value = self._normalize_status(status)
        workflows = [
            self._copy_record(record)
            for record in self._workflows.values()
            if status_value is None or record.get("status") == status_value
        ]
        return workflows[:limit]

    async def delete(self, workflow_id: str) -> None:
        self._workflows.pop(workflow_id, None)
        self._persist()

    async def update_progress(
        self, workflow_id: str, completed: int, total: int
    ) -> None:
        progress = int((completed / total) * 100) if total > 0 else 0
        await self.update(workflow_id, progress=progress)

    async def get_completed_count(self, workflow_id: str) -> int:
        state = await self.get(workflow_id)
        if not state:
            return 0
        return len(state.get("results", [])) + len(state.get("errors", []))

    async def add_result(self, workflow_id: str, result: dict[str, Any]) -> None:
        state = await self.get(workflow_id)
        if not state:
            return
        results = list(state.get("results", []))
        results.append(dict(result))
        await self.update(workflow_id, results=results)

    async def add_error(self, workflow_id: str, error: dict[str, Any]) -> None:
        state = await self.get(workflow_id)
        if not state:
            return
        errors = list(state.get("errors", []))
        errors.append(dict(error))
        await self.update(workflow_id, errors=errors)

    async def create_workflow_state(
        self,
        workflow_id: str,
        adapter_type: str | AdapterType,
        initial_state: dict[str, Any],
    ) -> dict[str, Any]:
        record = self._ensure_record(workflow_id)
        record["adapter_states"][self._adapter_key(adapter_type)] = dict(initial_state)
        self._persist()
        return self._copy_record(record)

    async def update_adapter_state(
        self,
        workflow_id: str,
        adapter_type: str | AdapterType,
        state: dict[str, Any],
    ) -> dict[str, Any]:
        workflow_state = self._ensure_record(workflow_id)
        workflow_state["adapter_states"][self._adapter_key(adapter_type)] = dict(state)
        self._persist()
        return self._copy_record(workflow_state)

    async def get_workflow_state(self, workflow_id: str) -> dict[str, Any] | None:
        workflow_state = self._workflows.get(workflow_id)
        if workflow_state is None:
            return None
        return self._copy_record(workflow_state)

    @staticmethod
    def _adapter_key(adapter_type: str | AdapterType) -> str:
        return (
            adapter_type.value
            if isinstance(adapter_type, AdapterType)
            else str(adapter_type)
        )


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


class TaskRouter:
    """Intelligent task routing with graceful fallback."""

    TASK_PREFERENCE_ORDERS: ClassVar[dict] = {
        TaskType.WORKFLOW: [
            AdapterType.PREFECT,
            AdapterType.AGNO,
            AdapterType.LLAMAINDEX,
        ],
        TaskType.AI_TASK: [
            AdapterType.AGNO,
            AdapterType.LLAMAINDEX,
            AdapterType.PREFECT,
        ],
        TaskType.RAG_QUERY: [
            AdapterType.LLAMAINDEX,
            AdapterType.AGNO,
            AdapterType.PREFECT,
        ],
        TaskType.BATCH_TASK: [
            AdapterType.PREFECT,
            AdapterType.AGNO,
            AdapterType.LLAMAINDEX,
        ],
        TaskType.INTERACTIVE_TASK: [
            AdapterType.AGNO,
            AdapterType.PREFECT,
            AdapterType.LLAMAINDEX,
        ],
    }

    DEFAULT_PREFERENCE_ORDER: ClassVar[list] = [
        AdapterType.PREFECT,
        AdapterType.AGNO,
        AdapterType.LLAMAINDEX,
    ]

    def __init__(
        self,
        adapter_registry: AdapterManager | None = None,
        state_manager: StateManager | None = None,
        router_mode: RouterMode = RouterMode.STATISTICAL,
        metrics: RoutingMetrics | None = None,
    ) -> None:
        self.adapter_registry = adapter_registry or AdapterManager()
        self.adapter_manager = self.adapter_registry
        self.state_manager = state_manager or StateManager()
        self.router_mode = router_mode
        self.metrics = metrics if metrics is not None else get_routing_metrics()
        self._statistical_router: StatisticalRouter | None = None
        self._cost_optimizer: CostOptimizer | None = None

        logger.info(
            f"TaskRouter initialized: mode={router_mode.value}, "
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
        preference_order = self.TASK_PREFERENCE_ORDERS.get(task_type)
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
            adapter = self.adapter_registry.get_adapter(adapter_type)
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
        # The routing type comes from the six-member winner in
        # ``core.metrics_schema`` (this module's own five-member enum is
        # unified in Phase 2 task 0, which also removes the fallback in
        # ``bounded_routing_type``). The operation stays free-form.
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
            adapter = self.adapter_registry.get_adapter(adapter_type)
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
                self.adapter_registry.record_execution(adapter_type, success=True)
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

            self.adapter_registry.record_execution(adapter_type, success=False)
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
        return self.adapter_registry.get_statistics()

    async def get_health(self) -> dict[str, Any]:
        """Get health status of routing system."""
        adapter_health = await self._get_all_adapter_health()
        return {
            "status": "healthy",
            "routing_mode": self.router_mode.value,
            "metrics_enabled": self.metrics is not None,
            "adapters_configured": len(self.adapter_registry.adapters),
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

        adapter = self.adapter_registry.get_adapter(adapter_enum)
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
        for adapter_type in self.adapter_registry.adapters:
            health[adapter_type.value] = await self._get_adapter_health(adapter_type)
        return health
