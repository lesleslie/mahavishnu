"""Base adapter interface for orchestrator engines.

Also the home of the **execution envelope** (Phase 3 task 9 owns the field
list and vocabulary; Phase 4 task 1 implements it here, next to
:class:`OrchestratorAdapter`).

The envelope is the one shape every execution reaches the caller in.  It
carries the minimal worker contract from the control-plane plan §4.8:

* **two ids** -- a short handle (``execution_id``) plus a durable session UUID
  (``session_id``), minted by the dispatcher and echoed in every reply;
* an **explicit terminal state** (``terminal_state``, an
  :class:`~mahavishnu.core.status.ExecutionLifecycle` terminal member);
* an **exit code** that distinguishes ``0`` from *no exit code* (``None``);
* a **structured result payload** (plus Pydantic AI's ``stdout``/``stderr``
  and AutoGen's ``output``), because *a non-zero exit is a result, not an
  exception*.

It also carries:

* ``permission_mode`` / ``permission_mode_opt_in`` / ``input_derived`` — the
  effective CLI permission mode, whether a human opted into a reduced mode,
  and whether this leg's input came from an upstream leg rather than a human.
  Phase 6's span and metric labels key on these, so they live on the record
  itself;
* ``cost`` — nested as :class:`ExecutionCost` with an explicit ``basis``
  (``usd`` / ``wall_clock`` / ``tokens``).  Nothing populates it in Phase 4;
  a flat ``cost_usd`` would force a wall-clock worker leg into a fictitious
  dollar figure.  :func:`rollup_execution_costs` sums only legs sharing a
  basis and reports ``usd=None`` explicitly for mixed legs;
* ``error`` — an :class:`~mahavishnu.mcp.error_envelope.McpErrorEnvelope`
  composed into the result when the terminal state is a failure.  The
  execution envelope **composes** the MCP error envelope; it does not replace
  it, and it does not replace :class:`~mahavishnu.core.models.persistence.WorkflowOutcome`
  at the substrate layer.

**The boundary converter.** ``OrchestratorAdapter.execute`` keeps its
existing ``dict[str, Any]`` ABI (five of six adapters return plain dicts and
the state store relies on ``dict(result)``).  Callers convert at the boundary
with :meth:`ExecutionEnvelope.from_adapter_result`.  The six adapters report
six different status vocabularies, and the converter is honest rather than
uniform:

* ``prefect`` — ``completed`` / ``failed``; no exit code;
* ``agno`` — ``completed`` only (per-repo counts distinguish partial/failed);
  no exit code;
* ``llamaindex`` — ``completed`` only (per-repo counts distinguish
  partial/failed); no exit code;
* ``hatchet`` — ``completed`` / ``timeout`` / ``error``; no exit code;
* ``pydantic_ai`` — ``AgentStatus`` (``idle``/``running``/``completed``/
  ``failed``/``cancelled``); no exit code;
* ``worker`` — ``completed`` / ``partial``, and it *does* report
  ``WorkerResult.exit_code`` (carried through by the worker adapter).

The five engine adapters cannot honestly report an exit code, so their
envelope has ``exit_code=None``.  The worker adapter reports an integer exit
code (``0`` on success, non-zero on failure); the converter preserves the
difference between ``0`` and ``None``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any
from uuid import uuid4

from oneiric.adapters.metadata import AdapterMetadata
from pydantic import BaseModel, ConfigDict, Field, model_validator

from mahavishnu.core.status import (
    TERMINAL_STATE_ALIASES,
    ExecutionLifecycle,
    is_terminal,
)
from mahavishnu.mcp.error_envelope import McpErrorEnvelope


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
    """What an execution leg's cost is measured in."""

    USD = "usd"
    WALL_CLOCK = "wall_clock"
    TOKENS = "tokens"


class ExecutionCost(BaseModel):
    """Nested cost with an explicit basis.

    A worker leg's real cost is wall-clock time; a model engine's is tokens or
    dollars.  Flattening them into one ``cost_usd`` would invent a dollar
    figure for a wall-clock leg, so the basis is mandatory and the rollup
    refuses to mix bases.
    """

    model_config = ConfigDict(extra="forbid")

    basis: ExecutionCostBasis
    usd: float | None = None
    duration_seconds: float | None = None
    tokens: int | None = None

    @model_validator(mode="after")
    def _check_has_measurement(self) -> ExecutionCost:
        if self.usd is None and self.duration_seconds is None and self.tokens is None:
            raise ValueError(
                "an ExecutionCost must carry at least one of usd, "
                "duration_seconds or tokens"
            )
        return self


class ExecutionCostRollup(BaseModel):
    """The sum of homogeneous-cost legs.

    ``mixed=True`` means the legs carried different bases, so no sum is
    meaningful: ``usd`` is explicitly ``None`` (``cost_usd=None``), along with
    the other measures.
    """

    model_config = ConfigDict(extra="forbid")

    basis: ExecutionCostBasis | None = None
    usd: float | None = None
    duration_seconds: float | None = None
    tokens: int | None = None
    mixed: bool = False


def rollup_execution_costs(costs: Sequence[ExecutionCost]) -> ExecutionCostRollup:
    """Roll up costs that share a basis; mixed bases report ``usd=None``."""
    if not costs:
        return ExecutionCostRollup()
    bases = {cost.basis for cost in costs}
    if len(bases) != 1:
        return ExecutionCostRollup(mixed=True)
    basis = next(iter(bases))
    usd_values = [cost.usd for cost in costs if cost.usd is not None]
    duration_values = [
        cost.duration_seconds for cost in costs if cost.duration_seconds is not None
    ]
    token_values = [cost.tokens for cost in costs if cost.tokens is not None]
    return ExecutionCostRollup(
        basis=basis,
        usd=sum(usd_values) if usd_values else None,
        duration_seconds=sum(duration_values) if duration_values else None,
        tokens=sum(token_values) if token_values else None,
    )


#: Raw adapter status strings -> the canonical terminal vocabulary.  The
#: dictionary lives in :mod:`mahavishnu.core.status`; importing the alias
#: table keeps one vocabulary owner.
_STATUS_STATES: dict[str, ExecutionLifecycle] = TERMINAL_STATE_ALIASES

#: Non-terminal AgentStatus members a pydantic_ai adapter must never return as
#: a final result.  If it does, the leg is a failure, not a success.
_NON_TERMINAL_AGENT_STATUSES = frozenset({"idle", "running"})

#: Raw keys that describe the envelope itself rather than a structured result.
_BOOKKEEPING_KEYS = frozenset(
    {"status", "terminal_state", "exit_code", "error", "error_code"}
)

#: The fields every envelope always carries.  Named so contract tests can
#: assert the same required shape for all six adapters.
ENVELOPE_REQUIRED_FIELDS: tuple[str, ...] = (
    "execution_id",
    "session_id",
    "adapter",
    "terminal_state",
    "exit_code",
    "payload",
    "permission_mode",
    "permission_mode_opt_in",
    "input_derived",
)


def _mint_execution_id() -> str:
    return uuid4().hex[:12]


def _resolve_adapter_type(adapter_type: AdapterType | str) -> AdapterType:
    if isinstance(adapter_type, AdapterType):
        return adapter_type
    try:
        return AdapterType(str(adapter_type))
    except ValueError as exc:
        raise ValueError(f"unknown adapter type: {adapter_type!r}") from exc


def _resolve_raw_state(adapter: AdapterType, raw_status: Any) -> ExecutionLifecycle:
    if isinstance(raw_status, ExecutionLifecycle):
        return raw_status
    text = str(raw_status).strip().lower() if raw_status is not None else ""
    if adapter is AdapterType.PYDANTIC_AI and text in _NON_TERMINAL_AGENT_STATUSES:
        return ExecutionLifecycle.FAILED
    state = _STATUS_STATES.get(text)
    if state is None:
        return ExecutionLifecycle.FAILED
    return state


def _apply_leg_counts(
    state: ExecutionLifecycle, payload: Mapping[str, Any]
) -> ExecutionLifecycle:
    """Refine a batch ``completed`` state with its own per-leg counts.

    agno and llamaindex always return ``status: completed`` while recording
    per-repo failures in ``failure_count``/``success_count``.  prefect and
    worker report the same counts.  The converter reads them rather than
    flattening a partially-failed batch into success.
    """
    if state is not ExecutionLifecycle.COMPLETED:
        return state
    failure_count = payload.get("failure_count")
    success_count = payload.get("success_count")
    if isinstance(failure_count, int) and failure_count > 0:
        if isinstance(success_count, int) and success_count > 0:
            return ExecutionLifecycle.PARTIAL
        return ExecutionLifecycle.FAILED
    failed = payload.get("failed")
    successful = payload.get("successful")
    if isinstance(failed, int) and failed > 0:
        if isinstance(successful, int) and successful > 0:
            return ExecutionLifecycle.PARTIAL
        return ExecutionLifecycle.FAILED
    return state


def _extract_exit_code(payload: Mapping[str, Any]) -> int | None:
    raw_exit = payload.get("exit_code")
    if isinstance(raw_exit, int) and not isinstance(raw_exit, bool):
        return raw_exit
    return None


def _has_structured_payload(payload: Mapping[str, Any], exit_code: int | None) -> bool:
    if exit_code is not None:
        return True
    return any(
        key not in _BOOKKEEPING_KEYS and value is not None
        for key, value in payload.items()
    )


def _failure_error(
    state: ExecutionLifecycle,
    payload: Mapping[str, Any],
    adapter: AdapterType,
    message: str | None = None,
) -> McpErrorEnvelope:
    raw_code = payload.get("error_code")
    if isinstance(raw_code, str) and raw_code:
        error_code = raw_code
    else:
        error_code = {
            ExecutionLifecycle.TIMEOUT: "ADAPTER_TIMEOUT",
            ExecutionLifecycle.CANCELLED: "ADAPTER_CANCELLED",
        }.get(state, "ADAPTER_FAILURE")
    raw_error = payload.get("error")
    failure_message = (
        message
        or (str(raw_error) if raw_error else None)
        or f"{adapter.value} execution ended as {state.value}"
    )
    details: dict[str, object] = {}
    raw_status = payload.get("status")
    if raw_status is not None:
        details["status"] = str(raw_status)
    if "repo" in payload:
        details["repo"] = str(payload["repo"])
    return McpErrorEnvelope(
        error_code=error_code,
        message=failure_message,
        retryable=state is ExecutionLifecycle.TIMEOUT,
        details=details,
    )


# req: REQ-C04
class ExecutionEnvelope(BaseModel):
    """The one result envelope every execution reaches the caller in.

    Implements: REQ-C04
    """

    model_config = ConfigDict(extra="forbid")

    #: Short handle minted by the dispatcher.
    execution_id: str = Field(min_length=1)
    #: Durable session UUID minted by the dispatcher.
    session_id: str = Field(min_length=1)
    #: Which adapter (substrate) ran the execution. ``None`` for a composite
    #: sequence that spans more than one substrate.
    adapter: AdapterType | None = None
    #: Explicit terminal state from the canonical lifecycle vocabulary.
    terminal_state: ExecutionLifecycle
    #: Process exit code; ``0`` and ``None`` mean different things.
    exit_code: int | None = None
    #: Process stdout, modelled on Pydantic AI's ``CommandResult``.
    stdout: str | None = None
    #: Process stderr, modelled on Pydantic AI's ``CommandResult``.
    stderr: str | None = None
    #: Structured result payload (AutoGen's ``CodeResult.output`` carries the
    #: engine's output; the full structured result lives here).
    output: str | None = None
    #: Structured machine-readable result payload.
    payload: dict[str, Any] = Field(default_factory=dict)
    #: Composed MCP error envelope when the terminal state is a failure.
    error: McpErrorEnvelope | None = None
    #: Nested cost with explicit basis; unpopulated in Phase 4.
    cost: ExecutionCost | None = None
    #: Effective permission mode resolved against the per-CLI allowlist.
    permission_mode: str | None = None
    #: Whether a human opted into the reduced permission mode.
    permission_mode_opt_in: bool = False
    #: Whether this leg's input came from an upstream leg rather than a human.
    input_derived: bool = False

    @model_validator(mode="after")
    def _check_terminal_and_payload(self) -> ExecutionEnvelope:
        if not is_terminal(self.terminal_state):
            raise ValueError(
                "terminal_state must be a terminal execution state, got "
                f"{self.terminal_state.value!r}"
            )
        if (
            self.terminal_state
            in (ExecutionLifecycle.COMPLETED, ExecutionLifecycle.SUCCESS)
            and self.exit_code is None
            and not _has_structured_payload(self.payload, self.exit_code)
        ):
            raise ValueError(
                "a success envelope requires a structured payload or an "
                "explicit exit code"
            )
        return self

    @classmethod
    def from_adapter_result(
        cls,
        adapter_type: AdapterType | str,
        raw: Any,
        *,
        execution_id: str | None = None,
        session_id: str | None = None,
        permission_mode: str | None = None,
        permission_mode_opt_in: bool = False,
        input_derived: bool = False,
        cost: ExecutionCost | Mapping[str, Any] | None = None,
    ) -> ExecutionEnvelope:
        """Convert a raw adapter ``dict`` at the boundary, honestly.

        A malformed raw result (not a mapping) and a success carrying neither
        a structured payload nor an exit code both become a ``failed``
        envelope with a composed error, never an exception.
        """
        adapter = _resolve_adapter_type(adapter_type)
        resolved_execution_id = execution_id
        resolved_session_id = session_id
        resolved_cost = ExecutionCost.model_validate(cost) if cost is not None else None

        if not isinstance(raw, Mapping):
            return cls(
                execution_id=resolved_execution_id or _mint_execution_id(),
                session_id=resolved_session_id or str(uuid4()),
                adapter=adapter,
                terminal_state=ExecutionLifecycle.FAILED,
                payload={"raw": repr(raw)},
                error=McpErrorEnvelope(
                    error_code="INVALID_ADAPTER_RESULT",
                    message=(
                        f"{adapter.value} adapter returned "
                        f"{type(raw).__name__}, not a mapping"
                    ),
                ),
                cost=resolved_cost,
                permission_mode=permission_mode,
                permission_mode_opt_in=permission_mode_opt_in,
                input_derived=input_derived,
            )

        payload = dict(raw)
        for key in ("execution_id", "run_id", "flow_run_id"):
            value = payload.get(key)
            if resolved_execution_id is None and isinstance(value, str) and value:
                resolved_execution_id = value
        raw_session_id = payload.get("session_id")
        if (
            resolved_session_id is None
            and isinstance(raw_session_id, str)
            and raw_session_id
        ):
            resolved_session_id = raw_session_id

        state = _resolve_raw_state(adapter, payload.get("status"))
        state = _apply_leg_counts(state, payload)
        exit_code = _extract_exit_code(payload)

        forced_error: McpErrorEnvelope | None = None
        if state is ExecutionLifecycle.COMPLETED and not _has_structured_payload(
            payload, exit_code
        ):
            # §4.8: a success subtype with a missing structured payload is a
            # failure.
            state = ExecutionLifecycle.FAILED
            forced_error = McpErrorEnvelope(
                error_code="MISSING_PAYLOAD",
                message=(
                    f"{adapter.value} adapter reported success without a "
                    "structured payload or an exit code"
                ),
            )

        if state is ExecutionLifecycle.COMPLETED or state is ExecutionLifecycle.PARTIAL:
            error = None
        else:
            error = forced_error or _failure_error(state, payload, adapter)

        stdout = payload.get("stdout")
        stderr = payload.get("stderr")
        output = payload.get("output")
        return cls(
            execution_id=resolved_execution_id or _mint_execution_id(),
            session_id=resolved_session_id or str(uuid4()),
            adapter=adapter,
            terminal_state=state,
            exit_code=exit_code,
            stdout=stdout if isinstance(stdout, str) else None,
            stderr=stderr if isinstance(stderr, str) else None,
            output=output if isinstance(output, str) else None,
            payload=payload,
            error=error,
            cost=resolved_cost,
            permission_mode=permission_mode,
            permission_mode_opt_in=permission_mode_opt_in,
            input_derived=input_derived,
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

        Returns the adapter's raw ``dict`` result (ABI preserved). Convert it
        at the boundary with :meth:`ExecutionEnvelope.from_adapter_result`.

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


EXECUTION_ENVELOPE_FIELDS: frozenset[str] = frozenset(ExecutionEnvelope.model_fields)


__all__ = [
    "ENVELOPE_REQUIRED_FIELDS",
    "EXECUTION_ENVELOPE_FIELDS",
    "AdapterCapabilities",
    "AdapterMetadata",
    "AdapterType",
    "ExecutionCost",
    "ExecutionCostBasis",
    "ExecutionCostRollup",
    "ExecutionEnvelope",
    "OrchestratorAdapter",
    "rollup_execution_costs",
]
