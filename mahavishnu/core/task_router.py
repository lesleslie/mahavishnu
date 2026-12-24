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

import asyncio
import copy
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
from mahavishnu.core.atomic import atomic_write_text
from mahavishnu.core.errors import MahavishnuError
from mahavishnu.core.locked_state_store import (
    merge_records_locked,
    mutate_records_locked,
    state_file_signature,
)
from mahavishnu.core.paths import get_state_path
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

    Persistence is a locked read-modify-write: a sidecar
    ``<workflows.json>.lock`` holds ``fcntl.flock(LOCK_EX)`` while merging
    only this process's unpersisted upserts and removals into the on-disk
    records, so a CLI heal and the server cannot erase each other's
    workflow records. Reads reload the file when another process changed
    it, so a CLI heal sees server-created workflows and the server sees a
    workflow the CLI completed.

    Migration note (Bodai I0.5): File-based persistence is the Phase 0
    baseline. Migration to MCP via MCP is deferred to Phase 2 pending
    inter-service auth.
    """

    _DEFAULT_STATE_DIR = get_state_path("workflow_state")
    _LEGACY_STATE_DIR = Path("data/workflow_state")

    def __init__(self, state_dir: Path | str | None = None) -> None:
        self._workflows: dict[str, dict[str, Any]] = {}
        self._explicit_state_dir = state_dir is not None
        self._state_dir = Path(state_dir) if state_dir else self._DEFAULT_STATE_DIR
        self._mutation_counter = 0
        self._dirty: dict[str, int] = {}
        self._removed: dict[str, int] = {}
        self._state_signature: tuple[int, int, int] | None = None
        self._lock = asyncio.Lock()
        self._persist_lock = asyncio.Lock()
        self._load()

    def _state_file(self) -> Path:
        return self._state_dir / "workflows.json"

    def _file_signature(self) -> tuple[int, int, int] | None:
        """Return the state file's identity, or None when it does not exist."""
        return state_file_signature(
            self._state_file(), logger=logger, label="workflow state"
        )

    @staticmethod
    def _extract_workflow_records(payload: Any) -> dict[str, Any]:
        """Extract workflow-id-keyed records from a persisted state document."""
        if not isinstance(payload, dict):
            return {}
        return payload

    @staticmethod
    def _build_workflow_payload(records: dict[str, Any]) -> dict[str, Any]:
        """Rebuild the persisted workflow-state document from records."""
        return records

    def _parse_state_text(self, text: str) -> dict[str, dict[str, Any]]:
        """Parse persisted JSON state into normalized workflow records."""
        data = json.loads(text)
        records: dict[str, dict[str, Any]] = {}
        if not isinstance(data, dict):
            return records
        for wf_id, wf_data in data.items():
            record = self._default_record(str(wf_id))
            if isinstance(wf_data, dict):
                record.update(wf_data)
                adapter_states = wf_data.get("adapter_states", {})
                if isinstance(adapter_states, dict):
                    record["adapter_states"] = adapter_states
            records[str(wf_id)] = record
        return records

    def _load(self) -> None:
        path = self._state_file()
        migrated_from: Path | None = None
        if not path.is_file() and not self._explicit_state_dir:
            legacy = self._LEGACY_STATE_DIR / "workflows.json"
            if legacy.is_file():
                path = legacy
                migrated_from = legacy
        if not path.is_file():
            return
        try:
            self._workflows = self._parse_state_text(path.read_text())
            logger.debug(
                "Loaded %d workflow states from %s", len(self._workflows), path
            )
        except Exception:  # task router — broad catch keeps state load non-fatal so an empty state survives a corrupt file
            logger.exception("Failed to load workflow state from %s", path)
            return
        if migrated_from is not None:
            logger.warning(
                "Migrating legacy workflow state %s to %s",
                migrated_from,
                self._state_file(),
            )
            for workflow_id in self._workflows:
                self._mark_dirty_locked(workflow_id)
            self._persist()
        else:
            self._state_signature = self._file_signature()

    def _mark_dirty_locked(self, workflow_id: str) -> None:
        """Record an upsert that still needs to reach the state file."""
        self._mutation_counter += 1
        self._dirty[workflow_id] = self._mutation_counter
        self._removed.pop(workflow_id, None)

    def _mark_removed_locked(self, workflow_id: str) -> None:
        """Record a removal that still needs to reach the state file."""
        self._mutation_counter += 1
        self._removed[workflow_id] = self._mutation_counter
        self._dirty.pop(workflow_id, None)

    def _apply_local_pending_locked(
        self, loaded: dict[str, dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """Overlay unpersisted local changes on records loaded from disk."""
        merged = dict(loaded)
        for workflow_id in self._removed:
            merged.pop(workflow_id, None)
        for workflow_id in self._dirty:
            record = self._workflows.get(workflow_id)
            if record is not None:
                merged[workflow_id] = record
        return merged

    async def _refresh_state_locked(self) -> None:
        """Reload the state file when another process has changed it.

        The caller must hold ``self._lock``. A stat check keeps the common
        unchanged case cheap; when the file changed, the in-memory records
        are replaced with the persisted state so the next mutation applies
        on top of the other process's writes instead of overwriting them.
        Local mutations that have not been persisted yet are re-applied on
        top.
        """
        path = self._state_file()
        try:
            stat = await asyncio.to_thread(path.stat)
        except FileNotFoundError:
            if self._state_signature is not None:
                self._workflows = self._apply_local_pending_locked({})
                self._state_signature = None
            return
        except OSError:
            logger.exception("Failed to stat workflow state %s", path)
            return
        signature = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        if signature == self._state_signature:
            return
        try:
            text = await asyncio.to_thread(path.read_text)
            self._workflows = self._apply_local_pending_locked(
                self._parse_state_text(text)
            )
        except Exception:  # task router — broad catch keeps state reload non-fatal so a corrupt file does not crash routing
            logger.exception("Failed to reload workflow state from %s", path)
        self._state_signature = signature

    def _persist_merged_sync(
        self,
        dirty_payloads: dict[str, dict[str, Any]],
        removed_ids: set[str],
    ) -> None:
        """Merge local changes into the on-disk state under a file lock."""
        merge_records_locked(
            self._state_file(),
            dirty_payloads,
            removed_ids,
            parse_records=self._extract_workflow_records,
            build_payload=self._build_workflow_payload,
            writer=atomic_write_text,
            logger=logger,
            parse_error_message="Failed to parse workflow state for merge: %s",
        )

    def _clear_persisted(
        self,
        dirty_versions: dict[str, int],
        removed_versions: dict[str, int],
        persisted: set[str],
    ) -> None:
        """Forget pending markers whose versions reached the state file."""
        for workflow_id, version in dirty_versions.items():
            if workflow_id in persisted and self._dirty.get(workflow_id) == version:
                del self._dirty[workflow_id]
        for workflow_id, version in removed_versions.items():
            if self._removed.get(workflow_id) == version:
                del self._removed[workflow_id]

    def _persist(self) -> None:
        """Synchronously merge pending local changes into the state file."""
        try:
            dirty_versions = dict(self._dirty)
            removed_versions = dict(self._removed)
            dirty_payloads = {
                workflow_id: copy.deepcopy(self._workflows[workflow_id])
                for workflow_id in dirty_versions
                if workflow_id in self._workflows
            }
            self._persist_merged_sync(dirty_payloads, set(removed_versions))
        except Exception:  # task router — broad catch keeps state persist non-fatal so transient fs errors don't crash routing
            logger.exception("Failed to persist workflow state")
            return
        self._clear_persisted(dirty_versions, removed_versions, set(dirty_payloads))
        # A merged write may contain records from another process that this
        # instance has not loaded; reload on the next read.
        self._state_signature = None

    async def _persist_state(self) -> bool:
        """Merge pending local changes into the state file atomically.

        Read-modify-write runs under a cross-process ``flock`` sidecar lock
        and merges only this process's unpersisted upserts and removals, so
        a CLI heal cannot erase workflow records the server created or
        updated concurrently (and vice versa).

        Returns whether the state reached the file. A write or lock failure
        is logged and reported as ``False`` so callers that must not report
        a change as committed (the heal commit) can check it; the pending
        mutations stay dirty for a later retry.
        """
        async with self._persist_lock:
            try:
                async with self._lock:
                    dirty_versions = dict(self._dirty)
                    removed_versions = dict(self._removed)
                    dirty_payloads = {
                        workflow_id: copy.deepcopy(self._workflows[workflow_id])
                        for workflow_id in dirty_versions
                        if workflow_id in self._workflows
                    }
                    removed_ids = set(removed_versions)
            except (
                Exception
            ):  # task router — broad catch keeps state snapshot non-fatal
                logger.exception("Failed to snapshot workflow state for persist")
                return False
            if not dirty_payloads and not removed_ids:
                return True
            try:
                await asyncio.to_thread(
                    self._persist_merged_sync, dirty_payloads, removed_ids
                )
            except Exception:  # task router — broad catch keeps state persist non-fatal so transient fs errors don't crash routing
                logger.exception("Failed to persist workflow state")
                return False
            async with self._lock:
                self._clear_persisted(
                    dirty_versions, removed_versions, set(dirty_payloads)
                )
                # The merged file may hold another process's records that
                # this instance has not loaded; force a reload on next read.
                self._state_signature = None
            return True

    async def persist_state(self) -> bool:
        """Persist pending workflow-state changes now.

        Batch callers (the per-repo result flow) mutate with
        ``persist=False`` and commit the whole wave with one call. Returns
        whether the write succeeded.
        """
        return await self._persist_state()

    def _claim_heal_sync(
        self, workflow_id: str, claimed_at: str, stale_after_seconds: float
    ) -> str | None:
        """Set the heal-claim marker on a failed workflow under the file lock.

        Returns the claim token (the stored timestamp) when this caller now
        holds the claim, else ``None``. A stored claim timestamp in the
        future is treated as live, not stale, so a healer whose clock is
        behind cannot steal an active claim.
        """
        from datetime import datetime

        def _claim(
            records: dict[str, Any], file_exists: bool
        ) -> tuple[dict[str, Any] | None, str | None]:
            if not file_exists:
                return None, None
            record = records.get(workflow_id)
            if not isinstance(record, dict):
                return None, None
            if record.get("status") != WorkflowStatus.FAILED.value:
                return None, None
            existing = record.get("heal_claimed_at")
            if isinstance(existing, str):
                try:
                    age = (
                        datetime.fromisoformat(claimed_at)
                        - datetime.fromisoformat(existing)
                    ).total_seconds()
                except TypeError, ValueError:
                    age = stale_after_seconds
                if age < stale_after_seconds:
                    return None, None
            record["heal_claimed_at"] = claimed_at
            return records, claimed_at

        claimed, _wrote = mutate_records_locked(
            self._state_file(),
            _claim,
            parse_records=self._extract_workflow_records,
            build_payload=self._build_workflow_payload,
            writer=atomic_write_text,
            logger=logger,
            parse_error_message=("Failed to parse workflow state for heal claim: %s"),
        )
        return claimed

    async def claim_for_heal(
        self, workflow_id: str, *, stale_after_seconds: float = 3600.0
    ) -> str | None:
        """Durably claim a FAILED workflow for healing across processes.

        The check-and-set runs under the same cross-process ``flock`` as
        persistence, so only one healer (CLI, MCP tool or sweeper) can run a
        given workflow. A claim older than ``stale_after_seconds`` is treated
        as abandoned. Returns the claim token (its timestamp) when this
        caller now holds the claim, else ``None``; pass the token to
        :meth:`release_heal_claim` so only the holder can clear it.
        """
        if self._dirty or self._removed:
            await self._persist_state()
        claimed = await asyncio.to_thread(
            self._claim_heal_sync, workflow_id, self._now_iso(), stale_after_seconds
        )
        if claimed is not None:
            async with self._lock:
                self._state_signature = None
        return claimed

    def _release_heal_claim_sync(
        self, workflow_id: str, claim_token: str | None
    ) -> bool:
        """Clear the heal-claim marker only if this caller still holds it."""

        def _release(
            records: dict[str, Any], file_exists: bool
        ) -> tuple[dict[str, Any] | None, bool]:
            if not file_exists:
                return None, False
            record = records.get(workflow_id)
            if not isinstance(record, dict):
                return None, False
            existing = record.get("heal_claimed_at")
            if existing is None or existing != claim_token:
                return None, False
            record["heal_claimed_at"] = None
            return records, True

        released, _wrote = mutate_records_locked(
            self._state_file(),
            _release,
            parse_records=self._extract_workflow_records,
            build_payload=self._build_workflow_payload,
            writer=atomic_write_text,
            logger=logger,
            parse_error_message=("Failed to parse workflow state for heal release: %s"),
        )
        return released

    async def release_heal_claim(
        self, workflow_id: str, claim_token: str | None = None
    ) -> bool:
        """Clear a heal claim only when ``claim_token`` still owns it.

        Compare-and-clear runs under the same cross-process ``flock`` as the
        claim, so a heal that outlives its lease cannot wipe the claim held
        by the healer that took it over. Returns whether the claim was
        cleared.
        """
        if self._dirty or self._removed:
            await self._persist_state()
        released = await asyncio.to_thread(
            self._release_heal_claim_sync, workflow_id, claim_token
        )
        if released:
            async with self._lock:
                self._state_signature = None
        return released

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
        async with self._lock:
            await self._refresh_state_locked()
            record = self._default_record(workflow_id)
            record["task"] = dict(task)
            record["repos"] = list(repos)
            self._workflows[workflow_id] = record
            self._mark_dirty_locked(workflow_id)
            copied = self._copy_record(record)
        await self._persist_state()
        return copied

    async def update(
        self, workflow_id: str, *, persist: bool = True, **updates: Any
    ) -> bool:
        """Update a workflow record and report whether it was committed.

        Returns ``False`` when the record does not exist or, with
        ``persist=True``, when the state write failed; the dirty marker is
        kept so a later persist can retry it.
        """
        async with self._lock:
            await self._refresh_state_locked()
            record = self._workflows.get(workflow_id)
            if record is None:
                return False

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
            if "adapter_states" in updates and isinstance(
                updates["adapter_states"], dict
            ):
                updates["adapter_states"] = {
                    str(key): dict(value)
                    for key, value in updates["adapter_states"].items()
                }
            record.update(updates)
            self._mark_dirty_locked(workflow_id)
        if persist:
            return await self._persist_state()
        return True

    async def get(self, workflow_id: str) -> dict[str, Any] | None:
        async with self._lock:
            await self._refresh_state_locked()
            record = self._workflows.get(workflow_id)
            if record is None:
                return None
            return self._copy_record(record)

    async def list_workflows(
        self,
        status: WorkflowStatus | None = None,
        limit: int | None = 100,
    ) -> list[dict[str, Any]]:
        """List workflow records, optionally filtered by status.

        ``limit=None`` returns every matching record so callers that report
        their own remaining/truncated counts do not inherit a silent cap.
        """
        async with self._lock:
            await self._refresh_state_locked()
            status_value = self._normalize_status(status)
            workflows = [
                self._copy_record(record)
                for record in self._workflows.values()
                if status_value is None or record.get("status") == status_value
            ]
            if limit is None:
                return workflows
            return workflows[:limit]

    async def delete(self, workflow_id: str) -> None:
        async with self._lock:
            await self._refresh_state_locked()
            if workflow_id not in self._workflows:
                return
            self._workflows.pop(workflow_id, None)
            self._mark_removed_locked(workflow_id)
        await self._persist_state()

    async def update_progress(
        self,
        workflow_id: str,
        completed: int,
        total: int,
        *,
        persist: bool = True,
    ) -> None:
        progress = int((completed / total) * 100) if total > 0 else 0
        await self.update(workflow_id, progress=progress, persist=persist)

    async def get_completed_count(self, workflow_id: str) -> int:
        state = await self.get(workflow_id)
        if not state:
            return 0
        return len(state.get("results", [])) + len(state.get("errors", []))

    async def add_result(
        self, workflow_id: str, result: dict[str, Any], *, persist: bool = True
    ) -> None:
        await self._append_record_entry(
            workflow_id, "results", dict(result), persist=persist
        )

    async def add_error(
        self, workflow_id: str, error: dict[str, Any], *, persist: bool = True
    ) -> None:
        await self._append_record_entry(
            workflow_id, "errors", dict(error), persist=persist
        )

    async def _append_record_entry(
        self,
        workflow_id: str,
        field_name: str,
        entry: dict[str, Any],
        *,
        persist: bool,
    ) -> None:
        """Append one result or error entry under a single lock/refresh."""
        async with self._lock:
            await self._refresh_state_locked()
            record = self._workflows.get(workflow_id)
            if record is None:
                return
            record["updated_at"] = self._now_iso()
            entries = list(record.get(field_name, []))
            entries.append(entry)
            record[field_name] = entries
            self._mark_dirty_locked(workflow_id)
        if persist:
            await self._persist_state()

    async def create_workflow_state(
        self,
        workflow_id: str,
        adapter_type: str | AdapterType,
        initial_state: dict[str, Any],
    ) -> dict[str, Any]:
        async with self._lock:
            await self._refresh_state_locked()
            record = self._ensure_record(workflow_id)
            record["adapter_states"][self._adapter_key(adapter_type)] = dict(
                initial_state
            )
            self._mark_dirty_locked(workflow_id)
            copied = self._copy_record(record)
        await self._persist_state()
        return copied

    async def update_adapter_state(
        self,
        workflow_id: str,
        adapter_type: str | AdapterType,
        state: dict[str, Any],
    ) -> dict[str, Any]:
        async with self._lock:
            await self._refresh_state_locked()
            workflow_state = self._ensure_record(workflow_id)
            workflow_state["adapter_states"][self._adapter_key(adapter_type)] = dict(
                state
            )
            self._mark_dirty_locked(workflow_id)
            copied = self._copy_record(workflow_state)
        await self._persist_state()
        return copied

    async def get_workflow_state(self, workflow_id: str) -> dict[str, Any] | None:
        async with self._lock:
            await self._refresh_state_locked()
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


class TaskRouter:
    """Intelligent task routing with graceful fallback."""

    # Mirrors ``core.routing.TaskRouter.DEFAULT_FALLBACK_CHAINS`` so Phase 3's
    # fold carries one chain composition instead of two. HATCHET joins the
    # workflow-shaped chains; WORKER is the CLI_TASK primary and follows the
    # model engines in AI_TASK.
    #
    # req: REQ-C01
    TASK_PREFERENCE_ORDERS: ClassVar[dict] = {
        TaskType.WORKFLOW: [
            AdapterType.PREFECT,
            AdapterType.HATCHET,
            AdapterType.AGNO,
            AdapterType.LLAMAINDEX,
        ],
        TaskType.AI_TASK: [
            AdapterType.AGNO,
            AdapterType.LLAMAINDEX,
            AdapterType.PREFECT,
            AdapterType.WORKER,
        ],
        TaskType.RAG_QUERY: [
            AdapterType.LLAMAINDEX,
            AdapterType.AGNO,
            AdapterType.PREFECT,
        ],
        TaskType.BATCH_TASK: [
            AdapterType.PREFECT,
            AdapterType.HATCHET,
            AdapterType.AGNO,
            AdapterType.LLAMAINDEX,
        ],
        TaskType.CRITICAL_TASK: [
            AdapterType.PREFECT,
            AdapterType.HATCHET,
            AdapterType.AGNO,
            AdapterType.LLAMAINDEX,
        ],
        TaskType.INTERACTIVE_TASK: [
            AdapterType.AGNO,
            AdapterType.LLAMAINDEX,
            AdapterType.PREFECT,
        ],
        TaskType.CLI_TASK: [
            AdapterType.WORKER,
            AdapterType.PREFECT,
            AdapterType.AGNO,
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
