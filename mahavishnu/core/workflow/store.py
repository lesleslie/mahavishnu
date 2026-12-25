"""The ``WorkflowStore`` protocol — one interface for workflow records.

The file-backed implementation is :class:`mahavishnu.core.workflow.state.StateManager`.
This module names the contract so callers and tests do not depend on the
private file layout.

Semantics settled here (control-plane Phase 3 task 6):

* :meth:`WorkflowStore.update` is a **merge** over the existing record: only
  the supplied fields change, the record is never replaced wholesale, and a
  missing record returns ``False``. Restoring a whole backed-up record is
  the caller's job: create the record, then update it with the remaining
  fields.
* :meth:`WorkflowStore.list_workflows` returns every matching record by
  default (``limit=None``). A caller that counts records must not pass a
  limit: the health feed previously called it with ``limit=1`` and then
  took ``len()``, so every count was 0 or 1.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from mahavishnu.core.status import ExecutionLifecycle


@runtime_checkable
class WorkflowStore(Protocol):
    """Persistence interface for workflow state records."""

    async def create(
        self,
        workflow_id: str,
        task: dict[str, Any],
        repos: list[str],
    ) -> dict[str, Any]:
        """Create (or replace) a workflow record and return a copy."""
        ...

    async def update(
        self, workflow_id: str, *, persist: bool = True, **updates: Any
    ) -> bool:
        """Merge ``updates`` into an existing record.

        Returns ``False`` when the record is absent or, with
        ``persist=True``, when the write failed.
        """
        ...

    async def get(self, workflow_id: str) -> dict[str, Any] | None:
        """Return a copy of the record, or ``None`` when absent."""
        ...

    async def list_workflows(
        self,
        status: ExecutionLifecycle | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return matching records; ``limit=None`` (default) returns all."""
        ...

    async def delete(self, workflow_id: str) -> None:
        """Remove a record."""
        ...

    async def update_progress(
        self,
        workflow_id: str,
        completed: int,
        total: int,
        *,
        persist: bool = True,
    ) -> None:
        """Set the record's progress percentage."""
        ...

    async def get_completed_count(self, workflow_id: str) -> int:
        """Return the number of recorded results plus errors."""
        ...

    async def add_result(
        self,
        workflow_id: str,
        result: dict[str, Any],
        *,
        progress_total: int | None = None,
        persist: bool = True,
    ) -> int:
        """Append a result; when ``progress_total`` is given, set progress.

        Returns the completed count after the append.
        """
        ...

    async def add_error(
        self, workflow_id: str, error: dict[str, Any], *, persist: bool = True
    ) -> None:
        """Append an error entry."""
        ...

    async def persist_state(self) -> bool:
        """Commit mutations made with ``persist=False`` in one write.

        Batched writers (the fan-out result wave and the reaper) call
        ``update``/``add_result`` with ``persist=False`` and commit once.
        """
        ...


__all__ = ["WorkflowStore"]
