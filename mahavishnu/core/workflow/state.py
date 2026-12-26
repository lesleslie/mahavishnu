"""Workflow state persistence.

The file-backed ``StateManager`` was extracted from ``core/task_router.py``
(control-plane Phase 3 task 0) so the router can be reshaped without cutting
the MCP workflow surface, which depends on this class.
"""

from __future__ import annotations

import asyncio
import copy
from datetime import UTC, datetime
import json
import logging
from pathlib import Path
from typing import Any

from mahavishnu.core.adapters_contract.base import AdapterType
from mahavishnu.core.atomic import atomic_write_text
from mahavishnu.core.locked_state_store import (
    merge_records_locked,
    mutate_records_locked,
    state_file_signature,
)
from mahavishnu.core.paths import get_state_path
from mahavishnu.core.status import (
    TERMINAL_EXECUTION_STATES,
    ExecutionLifecycle,
    WorkflowStatus,
)

logger = logging.getLogger(__name__)

#: Steady-state bound on records held by the workflow store. Oldest terminal
#: records are evicted first after this many records.
MAX_WORKFLOW_RECORDS = 500
#: Terminal records older than this age are evicted regardless of count, so
#: a few large historical records cannot keep the whole-file rewrite costly.
MAX_WORKFLOW_RECORD_AGE_DAYS = 30
_TERMINAL_STATUS_VALUES = frozenset(
    status.value for status in TERMINAL_EXECUTION_STATES
)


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

    def __init__(
        self,
        state_dir: Path | str | None = None,
        *,
        max_records: int | None = None,
    ) -> None:
        if max_records is not None and max_records < 1:
            msg = f"max_records must be >= 1, got {max_records}"
            raise ValueError(msg)
        self._workflows: dict[str, dict[str, Any]] = {}
        self._explicit_state_dir = state_dir is not None
        self._state_dir = Path(state_dir) if state_dir else self._DEFAULT_STATE_DIR
        self._max_records = MAX_WORKFLOW_RECORDS if max_records is None else max_records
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

    def _apply_retention_locked(self) -> None:
        """Evict expired terminal records, then the oldest records over cap.

        Terminal records older than ``MAX_WORKFLOW_RECORD_AGE_DAYS`` are
        evicted first; then if the store still exceeds ``max_records`` the
        oldest terminal records go before non-terminal ones (ties break by
        ``updated_at`` then workflow id). Evicted ids are marked removed so
        the next merged write deletes them from disk too.
        """
        now = datetime.now(UTC)
        expired: list[str] = []
        for workflow_id, record in self._workflows.items():
            status = str(record.get("status") or "")
            if status not in _TERMINAL_STATUS_VALUES:
                continue
            stamp = record.get("updated_at") or record.get("created_at")
            if not isinstance(stamp, str):
                continue
            try:
                updated = datetime.fromisoformat(stamp)
            except ValueError:
                continue
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=UTC)
            if (now - updated).days >= MAX_WORKFLOW_RECORD_AGE_DAYS:
                expired.append(workflow_id)
        for workflow_id in expired:
            self._workflows.pop(workflow_id, None)
            self._mark_removed_locked(workflow_id)

        excess = len(self._workflows) - self._max_records
        if excess <= 0:
            return

        def _key(item: tuple[str, dict[str, Any]]) -> tuple[int, str, str]:
            workflow_id, record = item
            status = str(record.get("status") or "")
            updated = str(record.get("updated_at") or record.get("created_at") or "")
            return (
                0 if status in _TERMINAL_STATUS_VALUES else 1,
                updated,
                workflow_id,
            )

        victims = sorted(self._workflows.items(), key=_key)[:excess]
        for workflow_id, _record in victims:
            self._workflows.pop(workflow_id, None)
            self._mark_removed_locked(workflow_id)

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
                    self._apply_retention_locked()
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
        if isinstance(value, (ExecutionLifecycle, WorkflowStatus)):
            return value.value
        return str(value)

    @staticmethod
    def _now_iso() -> str:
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
        if isinstance(record.get("envelope"), dict):
            copied["envelope"] = dict(record["envelope"])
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
        """Merge ``updates`` into an existing workflow record.

        Merge semantics: only the supplied fields change, the record is
        never replaced wholesale, and a missing record returns ``False``.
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
            if "envelope" in updates and isinstance(updates["envelope"], dict):
                updates["envelope"] = dict(updates["envelope"])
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
        status: ExecutionLifecycle | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """List workflow records, optionally filtered by status.

        ``status`` is the consolidated :class:`ExecutionLifecycle`; the
        filter matches the stored string exactly (see ``STORE_STATUSES``
        in :mod:`mahavishnu.core.status` for the store's vocabulary).

        ``limit=None`` (the default) returns every matching record so
        callers that report their own remaining/truncated counts do not
        inherit a silent cap.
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
        self,
        workflow_id: str,
        result: dict[str, Any],
        *,
        progress_total: int | None = None,
        persist: bool = True,
    ) -> int:
        """Append a result, optionally updating progress in the same write.

        When ``progress_total`` is given, the record's progress percentage is
        derived from the post-append completed count under the same lock, so
        concurrent per-repo results cannot overwrite each other. Returns the
        completed count (results plus errors).
        """
        return await self._append_record_entry(
            workflow_id,
            "results",
            dict(result),
            persist=persist,
            progress_total=progress_total,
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
        progress_total: int | None = None,
    ) -> int:
        """Append one result or error entry under a single lock/refresh."""
        async with self._lock:
            await self._refresh_state_locked()
            record = self._workflows.get(workflow_id)
            if record is None:
                return 0
            record["updated_at"] = self._now_iso()
            entries = list(record.get(field_name, []))
            entries.append(entry)
            record[field_name] = entries
            completed = len(record.get("results", [])) + len(record.get("errors", []))
            if progress_total is not None:
                record["progress"] = (
                    int((completed / progress_total) * 100) if progress_total > 0 else 0
                )
            self._mark_dirty_locked(workflow_id)
        if persist:
            await self._persist_state()
        return completed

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
