"""Pool-owned dispatch records with settled-is-final enforcement.

Control-plane Phase 7 task 1a. A dispatch's lifecycle is recorded by the
pool that owns the worker, not by the worker process. The vocabulary is the
consolidated :class:`mahavishnu.core.status.ExecutionLifecycle` from Phase 3
(no second dispatch-state enum is introduced here): a dispatch is created
``pending``, moves to ``starting`` (the plan's ``DISPATCHED``: launched,
awaiting the launcher's READY marker), then ``running`` once READY arrives,
and settles into one of the absorbing terminal states in
:data:`mahavishnu.core.status.TERMINAL_EXECUTION_STATES`.

A settled dispatch is final. ``settle`` is a no-op once ``terminal_state``
is set, so a late callback, a subsequent poll or ``pool_monitor`` can never
move a settled dispatch back to a non-terminal state or replace its verdict.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from mahavishnu.core.status import (
    TERMINAL_EXECUTION_STATES,
    ExecutionLifecycle,
)
from mahavishnu.core.status import can_transition as _status_can_transition

from .dispatch_observability import (
    emit_dispatch_fidelity,
    emit_dispatch_ready,
    emit_dispatch_settled,
)

#: The plan's ``DISPATCHED`` interval, mapped onto the Phase 3 vocabulary:
#: the launch was accepted and the launcher has not emitted READY yet.
DISPATCHED_STATE = ExecutionLifecycle.STARTING


def _timestamp() -> str:
    return datetime.now(UTC).isoformat()


def coerce_terminal_state(state: ExecutionLifecycle | str) -> ExecutionLifecycle:
    """Normalize a terminal state and reject a non-terminal one."""
    target = (
        state if isinstance(state, ExecutionLifecycle) else ExecutionLifecycle(state)
    )
    if target not in TERMINAL_EXECUTION_STATES:
        raise ValueError(f"{target.value!r} is not a terminal execution state")
    return target


@dataclass
class DispatchRecord:
    """One pool-owned dispatch and its lifecycle state.

    Attributes:
        dispatch_id: Stable id for this dispatch, returned to the caller.
        pool_id: Pool that owns the record and is its single writer.
        worker_id: Worker/session that ran the dispatch, once known.
        workflow_id: Correlation id when the dispatch carries one (Phase 5).
        state: Current :class:`ExecutionLifecycle` state.
        terminal_state: Absorbing terminal state once settled, else ``None``.
        created_at: ISO timestamp when the pool accepted the dispatch.
        ready_at: ISO timestamp when the readiness handshake completed.
        settled_at: ISO timestamp when the dispatch reached its terminal.
        ready_latency_seconds: Launch-to-READY wall clock.
        duration_seconds: Dispatch wall clock recorded at settle.
        exit_code: CLI exit code when the worker reported one.
        prompt_bytes: Byte length of the prompt the worker wrote.
        prompt_sha256: SHA-256 digest of the prompt the worker wrote.
        launcher_prompt_bytes: Byte length the launcher reported reading.
        launcher_prompt_sha256: Digest the launcher reported reading.
        delivery_fidelity: ``verified``, ``unverified`` or ``mismatch``.
        error: Failure detail when the dispatch settled non-successfully.
        metadata: Additional redacted dispatch facts (task class, etc.).
    """

    dispatch_id: str
    pool_id: str
    worker_id: str | None = None
    workflow_id: str | None = None
    state: ExecutionLifecycle = ExecutionLifecycle.PENDING
    terminal_state: ExecutionLifecycle | None = None
    created_at: str = field(default_factory=_timestamp)
    ready_at: str | None = None
    settled_at: str | None = None
    ready_latency_seconds: float | None = None
    duration_seconds: float | None = None
    exit_code: int | None = None
    prompt_bytes: int | None = None
    prompt_sha256: str | None = None
    launcher_prompt_bytes: int | None = None
    launcher_prompt_sha256: str | None = None
    delivery_fidelity: str | None = None
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def settled(self) -> bool:
        """Whether this dispatch has reached its absorbing terminal state."""
        return self.terminal_state is not None

    @property
    def terminal(self) -> ExecutionLifecycle | None:
        """Alias for :attr:`terminal_state`."""
        return self.terminal_state

    def mark_dispatched(self) -> bool:
        """Move a pending record to the dispatched (``starting``) state."""
        if self.settled:
            return False
        if self.state is ExecutionLifecycle.PENDING:
            self.state = DISPATCHED_STATE
        return True

    def mark_ready(
        self,
        *,
        prompt_bytes: int | None = None,
        ready_latency_seconds: float | None = None,
        prompt_sha256: str | None = None,
        launcher_prompt_bytes: int | None = None,
        launcher_prompt_sha256: str | None = None,
        delivery_fidelity: str | None = None,
    ) -> bool:
        """Record the READY handshake and move the dispatch to ``running``.

        Returns ``False`` when the dispatch is already settled (settled is
        final) and does not mutate or emit for it.
        """
        if self.settled:
            return False
        if self.state is ExecutionLifecycle.RUNNING:
            return False
        if not _status_can_transition(self.state, ExecutionLifecycle.RUNNING):
            raise ValueError(
                f"illegal dispatch transition {self.state.value} -> running"
            )
        if prompt_sha256 is not None:
            self.prompt_sha256 = prompt_sha256
        if prompt_bytes is not None:
            self.prompt_bytes = prompt_bytes
        if launcher_prompt_bytes is not None:
            self.launcher_prompt_bytes = launcher_prompt_bytes
        if launcher_prompt_sha256 is not None:
            self.launcher_prompt_sha256 = launcher_prompt_sha256
        if delivery_fidelity is not None:
            self.delivery_fidelity = delivery_fidelity
        if ready_latency_seconds is not None:
            self.ready_latency_seconds = ready_latency_seconds
        self.state = ExecutionLifecycle.RUNNING
        self.ready_at = _timestamp()
        emit_dispatch_ready(
            pool_id=self.pool_id,
            dispatch_id=self.dispatch_id,
            worker_id=self.worker_id,
            prompt_bytes=(
                self.launcher_prompt_bytes
                if self.launcher_prompt_bytes is not None
                else (self.prompt_bytes or 0)
            ),
            ready_latency_seconds=float(self.ready_latency_seconds or 0.0),
        )
        emit_dispatch_fidelity(
            pool_id=self.pool_id,
            dispatch_id=self.dispatch_id,
            prompt_sha256=self.prompt_sha256,
            delivery_fidelity=self.delivery_fidelity or "unverified",
        )
        return True

    def record_fidelity(
        self,
        *,
        prompt_bytes: int | None = None,
        prompt_sha256: str | None = None,
        launcher_prompt_bytes: int | None = None,
        launcher_prompt_sha256: str | None = None,
        delivery_fidelity: str | None = None,
    ) -> None:
        """Attach prompt-delivery facts without touching the lifecycle state."""
        if prompt_bytes is not None:
            self.prompt_bytes = prompt_bytes
        if prompt_sha256 is not None:
            self.prompt_sha256 = prompt_sha256
        if launcher_prompt_bytes is not None:
            self.launcher_prompt_bytes = launcher_prompt_bytes
        if launcher_prompt_sha256 is not None:
            self.launcher_prompt_sha256 = launcher_prompt_sha256
        if delivery_fidelity is not None:
            self.delivery_fidelity = delivery_fidelity

    def settle(
        self,
        state: ExecutionLifecycle | str,
        *,
        exit_code: int | None = None,
        duration_seconds: float | None = None,
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        """Settle the dispatch into an absorbing terminal state.

        A record that is already settled is left untouched and ``False`` is
        returned: settled is final across later polls and ``pool_monitor``.
        """
        target = coerce_terminal_state(state)
        if self.settled:
            return False
        # Any absorbing terminal is legal from a non-terminal state (the
        # outcome-trail terminals SUCCESS/FAILURE/PARTIAL have no execution
        # transitions into them in core.status, but they are still terminal).
        self.state = target
        self.terminal_state = target
        self.settled_at = _timestamp()
        self.exit_code = exit_code
        self.duration_seconds = duration_seconds
        if error is not None:
            self.error = error
        if metadata:
            self.metadata.update(metadata)
        emit_dispatch_settled(
            pool_id=self.pool_id,
            dispatch_id=self.dispatch_id,
            worker_id=self.worker_id,
            state=target.value,
            exit_code=exit_code,
            duration_seconds=duration_seconds,
        )
        return True

    def summary(self) -> dict[str, Any]:
        """Return the public, JSON-serializable view of this dispatch."""
        return {
            "dispatch_id": self.dispatch_id,
            "pool_id": self.pool_id,
            "worker_id": self.worker_id,
            "workflow_id": self.workflow_id,
            "state": self.state.value,
            "terminal_state": (
                self.terminal_state.value if self.terminal_state is not None else None
            ),
            "settled": self.settled,
            "created_at": self.created_at,
            "ready_at": self.ready_at,
            "settled_at": self.settled_at,
            "ready_latency_seconds": self.ready_latency_seconds,
            "duration_seconds": self.duration_seconds,
            "exit_code": self.exit_code,
            "prompt_bytes": self.prompt_bytes,
            "prompt_sha256": self.prompt_sha256,
            "launcher_prompt_bytes": self.launcher_prompt_bytes,
            "launcher_prompt_sha256": self.launcher_prompt_sha256,
            "delivery_fidelity": self.delivery_fidelity,
            "error": self.error,
            "metadata": dict(self.metadata),
        }


def is_settled_summary(summary: dict[str, Any]) -> bool:
    """Whether a serialized dispatch summary has reached a terminal state."""
    if summary.get("terminal_state") is not None or summary.get("settled") is True:
        return True
    state = summary.get("state")
    return isinstance(state, str) and state in {
        member.value for member in TERMINAL_EXECUTION_STATES
    }


__all__ = [
    "DISPATCHED_STATE",
    "DispatchRecord",
    "coerce_terminal_state",
    "is_settled_summary",
]
