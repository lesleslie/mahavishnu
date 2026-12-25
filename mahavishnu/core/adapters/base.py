"""Base adapter interface for orchestrator engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Any, Final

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
    "AdapterCapabilities",
    "AdapterMetadata",
    "AdapterType",
    "ExecutionCost",
    "ExecutionCostBasis",
    "ExecutionEnvelope",
    "OrchestratorAdapter",
]
