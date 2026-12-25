"""Base adapter interface for orchestrator engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from enum import StrEnum
from typing import Any, Final
from uuid import uuid4

from oneiric.adapters.metadata import AdapterMetadata
from pydantic import BaseModel, ConfigDict

from mahavishnu.core.status import ExecutionLifecycle


class AdapterType(StrEnum):
    """Enumeration of adapter types."""

    PREFECT = "prefect"
    AGNO = "agno"
    LLAMAINDEX = "llamaindex"
    PYDANTIC_AI = "pydantic_ai"
    WORKER = "worker"
    HATCHET = "hatchet"


class AdapterCapabilities:
    """Adapter capabilities flags."""

    def __init__(
        self,
        can_deploy_flows: bool = False,
        can_monitor_execution: bool = False,
        can_cancel_workflows: bool = False,
        can_sync_state: bool = False,
        supports_batch_execution: bool = False,
        has_cloud_ui: bool = False,
        supports_multi_agent: bool = False,
    ):
        self.can_deploy_flows = can_deploy_flows
        self.can_monitor_execution = can_monitor_execution
        self.can_cancel_workflows = can_cancel_workflows
        self.can_sync_state = can_sync_state
        self.supports_batch_execution = supports_batch_execution
        self.has_cloud_ui = has_cloud_ui
        self.supports_multi_agent = supports_multi_agent


class ExecutionCostBasis(StrEnum):
    """What an execution cost figure is measured in."""

    WALL_CLOCK = "wall_clock"
    USD = "usd"
    TOKENS = "tokens"


class ExecutionCost(BaseModel):
    """Cost for one execution leg, nested with an explicit basis.

    A worker leg's real cost is wall-clock time; a flat ``usd`` field would
    force it into a fictitious dollar figure. A rollup sums only legs with
    the same basis and reports ``usd`` as ``None`` for mixed bases.
    """

    model_config = ConfigDict(extra="forbid")

    basis: ExecutionCostBasis
    usd: float | None = None
    duration_seconds: float | None = None
    tokens: dict[str, int] | None = None


#: Adapter status vocabularies mapped to the one execution lifecycle.
_ADAPTER_STATUS_MAP: Final[dict[str, ExecutionLifecycle]] = {
    "completed": ExecutionLifecycle.COMPLETED,
    "succeeded": ExecutionLifecycle.COMPLETED,
    "success": ExecutionLifecycle.COMPLETED,
    "partial": ExecutionLifecycle.PARTIAL,
    "failed": ExecutionLifecycle.FAILED,
    "failure": ExecutionLifecycle.FAILED,
    "error": ExecutionLifecycle.FAILED,
    "timeout": ExecutionLifecycle.TIMEOUT,
    "timed_out": ExecutionLifecycle.TIMEOUT,
    "cancelled": ExecutionLifecycle.CANCELLED,
    "canceled": ExecutionLifecycle.CANCELLED,
    "idle": ExecutionLifecycle.PENDING,
    "running": ExecutionLifecycle.RUNNING,
}

#: Only the worker adapter has a real exit code; the five engines
#: (prefect, agno, llamaindex, pydantic_ai, hatchet) cannot report one,
#: so the converter maps their exit code to ``None`` rather than guessing.
EXIT_CODE_ADAPTERS: Final[frozenset[AdapterType]] = frozenset({AdapterType.WORKER})


def _first_str(raw: Mapping[str, Any], *names: str) -> str | None:
    for name in names:
        value = raw.get(name)
        if isinstance(value, str) and value:
            return value
    return None


def _extract_payload(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    structured = raw.get("structured_output")
    if isinstance(structured, dict) and structured:
        return dict(structured)
    result = raw.get("result")
    if isinstance(result, dict) and result:
        return dict(result)
    results = raw.get("results")
    if isinstance(results, dict) and results:
        return {"results": dict(results)}
    if isinstance(results, list) and results:
        return {"results": list(results)}
    output = raw.get("output")
    if output is not None and output != "":
        return {"output": output}
    return None


def _extract_error(raw: Mapping[str, Any]) -> dict[str, Any] | None:
    error = raw.get("error")
    if isinstance(error, dict):
        return dict(error)
    if isinstance(error, str) and error:
        return {"message": error}
    return None


def _worker_exit_code(raw: Mapping[str, Any]) -> int | None:
    """Return a worker exit code only when it is unambiguous."""
    direct = raw.get("exit_code")
    if isinstance(direct, int) and not isinstance(direct, bool):
        return direct
    results = raw.get("results")
    if not isinstance(results, Mapping) or not results:
        return None
    codes = [
        entry.get("exit_code")
        for entry in results.values()
        if isinstance(entry, Mapping)
    ]
    present = [
        code for code in codes if isinstance(code, int) and not isinstance(code, bool)
    ]
    if not present or len(present) != len(codes):
        return None
    return present[0] if len(set(present)) == 1 else None


class ExecutionEnvelope(BaseModel):
    """One execution envelope — the substrate-independent result shape.

    Carries the fields every worker-side protocol converges on: two ids
    (the short handle and the durable session UUID), an explicit terminal
    state, an exit code, and a structured payload. The envelope composes
    the MCP error envelope at the MCP layer and ``WorkflowOutcome`` at the
    substrate layer; it replaces neither.

    ``exit_code`` is ``None`` when an engine cannot report one; a zero exit
    code is distinct from no exit code. ``terminal_state`` uses the
    consolidated :class:`ExecutionLifecycle` vocabulary.
    """

    model_config = ConfigDict(extra="forbid")

    execution_id: str
    session_id: str
    adapter: str
    terminal_state: ExecutionLifecycle
    exit_code: int | None = None
    payload: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    cost: ExecutionCost | None = None
    permission_mode: str | None = None
    permission_mode_opt_in: bool = False
    input_derived: bool = False

    @classmethod
    def from_adapter_result(
        cls, adapter_type: AdapterType | str, raw: Mapping[str, Any]
    ) -> ExecutionEnvelope:
        """Convert a raw adapter result at the boundary.

        Unknown adapter types and unknown status strings raise ``ValueError``
        rather than guessing. Five adapters report no exit code; only the
        worker adapter carries one (``EXIT_CODE_ADAPTERS``). A success
        (``completed``) or ``partial`` result with no structured payload is
        recorded as ``failed`` — §4.8's rule that a success subtype with a
        missing structured payload is a failure.
        """
        if not isinstance(raw, Mapping):
            raise TypeError("adapter result must be a mapping")
        resolved = (
            adapter_type
            if isinstance(adapter_type, AdapterType)
            else AdapterType(str(adapter_type))
        )
        status_value = raw.get("status")
        if not isinstance(status_value, str):
            raise TypeError(f"Cannot convert {resolved.value} result: missing status")
        terminal_state = _ADAPTER_STATUS_MAP.get(status_value.lower())
        if terminal_state is None:
            raise ValueError(
                f"Cannot convert {resolved.value} status {status_value!r}: "
                "no lifecycle mapping"
            )
        payload = _extract_payload(raw)
        error = _extract_error(raw)
        if (
            terminal_state
            in {
                ExecutionLifecycle.COMPLETED,
                ExecutionLifecycle.PARTIAL,
            }
            and not payload
        ):
            terminal_state = ExecutionLifecycle.FAILED
            error = error or {"message": "successful result has no structured payload"}
        execution_id = (
            _first_str(raw, "execution_id", "flow_run_id", "run_id", "task_id")
            or uuid4().hex
        )
        session_id = (
            _first_str(raw, "session_id", "run_id", "flow_run_id", "worker_id")
            or execution_id
        )
        exit_code = _worker_exit_code(raw) if resolved in EXIT_CODE_ADAPTERS else None
        return cls(
            execution_id=execution_id,
            session_id=session_id,
            adapter=str(raw.get("adapter") or raw.get("engine") or resolved.value),
            terminal_state=terminal_state,
            exit_code=exit_code,
            payload=payload,
            error=error,
            cost=None,
            permission_mode=raw.get("permission_mode")
            if isinstance(raw.get("permission_mode"), str)
            else None,
            permission_mode_opt_in=bool(raw.get("permission_mode_opt_in", False)),
            input_derived=bool(raw.get("input_derived", False)),
        )


#: The frozen field list of :class:`ExecutionEnvelope`.
EXECUTION_ENVELOPE_FIELDS: Final[frozenset[str]] = frozenset(
    ExecutionEnvelope.model_fields
)


class OrchestratorAdapter(ABC):
    """Base class for orchestrator adapters."""

    @abstractmethod
    async def initialize(self) -> None:
        """Initialize adapter resources before execution."""

    async def cleanup(self) -> None:  # noqa: B027 — empty body is intentional; not abstract so subclasses are not forced to override
        """Release adapter resources after execution.

        Concrete adapters may override this. The default implementation is a no-op
        so lightweight test doubles and legacy adapters remain compatible.
        """

    async def shutdown(self) -> None:
        """Backward-compatible shutdown alias for cleanup."""
        await self.cleanup()

    @property
    @abstractmethod
    def adapter_type(self) -> AdapterType:
        """Return adapter type enum."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Return adapter name."""

    @property
    @abstractmethod
    def capabilities(self) -> AdapterCapabilities:
        """Return adapter capabilities."""

    @abstractmethod
    async def execute(self, task: dict[str, Any], repos: list[str]) -> dict[str, Any]:
        """
        Execute a task using the orchestrator engine asynchronously.

        Args:
            task: Task specification
            repos: List of repository paths to operate on

        Returns:
            Execution result
        """

    @abstractmethod
    async def get_health(self) -> dict[str, Any]:
        """
        Get adapter health status asynchronously.

        Returns:
            Dict with 'status' key ('healthy', 'degraded', 'unhealthy') and optional
            adapter-specific health details.
        """


__all__ = [
    "EXECUTION_ENVELOPE_FIELDS",
    "EXIT_CODE_ADAPTERS",
    "AdapterCapabilities",
    "AdapterMetadata",
    "AdapterType",
    "ExecutionCost",
    "ExecutionCostBasis",
    "ExecutionEnvelope",
    "OrchestratorAdapter",
]
