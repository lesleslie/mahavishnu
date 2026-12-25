"""Linear workflow sequences for composed engine and worker legs.

A sequence is a **linear list of stages**: no branching, no fan-out, no
cycles. Each stage names its adapter explicitly (``prefect``, ``worker`` …);
the router is never consulted across stages — it selects within a stage at
most, never between them. Compiling a sequence produces an
:class:`~mahavishnu.core.capabilities.ExecutionDAG` that the existing
conductor dispatches (``core/conductor.py``) — there is no second executor.

The first stage receives the caller's instruction. Every later stage
receives its own instruction plus the previous stage's output folded in as
delimited, size-capped, quoted data (``conductor.compose_derived_prompt``),
and runs with a reduced permission mode for its worker contract unless the
operator explicitly opts in.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from mahavishnu.core.capabilities import (
    CapabilityId,
    DAGEdge,
    DAGNode,
    EngineId,
    ExecutionDAG,
    TraceId,
    TypeSchema,
)
from mahavishnu.core.conductor import validate_linear_dag
from mahavishnu.core.task_envelope import DEFAULT_PERMISSION_MODES

_FROZEN_FORBID = ConfigDict(frozen=True, extra="forbid")

#: Default capability id for an explicit adapter when a stage omits one.
#: The conductor's dispatch is by ``engine_id``; ``capability_id`` is the
#: envelope's capability label, so the known engines get their real ids and
#: any other adapter gets a valid placeholder.
DEFAULT_STAGE_CAPABILITY_IDS: dict[str, str] = {
    "prefect": "engine:durable-flow",
    "llamaindex": "engine:rag-retrieve",
    "agno": "engine:multi-agent-team",
    "hatchet": "engine:durable-flow-alternative",
    "worker": "engine:terminal-execution",
}

#: The reduced permission mode per worker contract for a derived-input
#: stage. Pax's permission vocabulary is ``{full, auto, read-only}`` (no
#: ``--permission-mode`` flag; its profile enforces read-only); transitional
#: Claude Code uses ``plan``. Neither is ``acceptEdits``/``yolo``.
REDUCED_PERMISSION_MODES: dict[str, str] = {
    "terminal-pax": "read-only",
    "terminal-claude": "plan",
}

#: Default worker type when a stage names the ``worker`` adapter without a
#: worker type. Matches ``task_envelope.DEFAULT_WORKER_TYPE``.
DEFAULT_WORKER_TYPE = "terminal-claude"

_STAGE_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"


def _default_capability_id(adapter: str) -> str:
    return DEFAULT_STAGE_CAPABILITY_IDS.get(adapter, f"stage:{adapter}")


class SequenceStage(BaseModel):
    """One stage of a linear workflow sequence."""

    model_config = _FROZEN_FORBID

    name: str = Field(pattern=_STAGE_NAME_PATTERN, min_length=1, max_length=64)
    #: The adapter this stage dispatches to, named explicitly. The router is
    #: never consulted to choose it.
    adapter: EngineId
    capability_id: CapabilityId | None = None
    #: The stage's own instruction. Kept separate from the derived input
    #: region when a prior stage's output is folded in.
    prompt: str = Field(default="", max_length=100_000)
    #: Explicit worker type for the ``worker`` adapter (e.g. ``terminal-pax``).
    worker_type: str | None = None
    #: Optional explicit permission mode. On a derived stage it applies only
    #: when the operator opts in; otherwise the reduced mode is used.
    permission_mode: str | None = None
    timeout_seconds: int = Field(default=300, ge=1, le=3600)
    repos: tuple[str, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def _fill_capability_id(cls, data: Any) -> Any:
        if isinstance(data, Mapping) and data.get("capability_id") is None:
            adapter = data.get("adapter")
            if isinstance(adapter, str) and adapter:
                return {**data, "capability_id": _default_capability_id(adapter)}
        return data


class WorkflowSequence(BaseModel):
    """A linear list of stages executed under one workflow identity."""

    model_config = _FROZEN_FORBID

    name: str = Field(pattern=_STAGE_NAME_PATTERN, min_length=1, max_length=64)
    stages: tuple[SequenceStage, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def _unique_stage_names(self) -> WorkflowSequence:
        names = [stage.name for stage in self.stages]
        if len(set(names)) != len(names):
            raise ValueError(f"workflow sequence stage names must be unique: {names}")
        return self


def coerce_sequence(
    sequence: WorkflowSequence | Sequence[SequenceStage] | Sequence[Mapping[str, Any]],
    *,
    name: str = "sequence",
) -> WorkflowSequence:
    """Return a :class:`WorkflowSequence` from a model, stage list, or dicts."""
    if isinstance(sequence, WorkflowSequence):
        return sequence
    if isinstance(sequence, (str, bytes)) or not isinstance(sequence, Sequence):
        raise TypeError("sequence must be a WorkflowSequence or a sequence of stages")
    stages = tuple(
        stage
        if isinstance(stage, SequenceStage)
        else SequenceStage.model_validate(
            {
                **stage,
                "name": stage.get("name") or f"stage-{index}",
            }
            if isinstance(stage, Mapping)
            else stage
        )
        for index, stage in enumerate(sequence)
    )
    return WorkflowSequence(name=name, stages=stages)


def stage_node_id(index: int) -> str:
    """The conductor node id for the stage at ``index``."""
    return f"stage-{index}"


def compile_sequence_dag(sequence: WorkflowSequence, trace_id: TraceId) -> ExecutionDAG:
    """Compile a sequence into its linear ``ExecutionDAG`` and validate it.

    One node per stage with the stage's adapter as its ``engine_id``; one
    edge from each stage to the next. ``validate_linear_dag`` rejects any
    branch, fan-in, cycle, or disconnected node — the sequence invariant.
    """
    nodes = tuple(
        DAGNode(
            node_id=stage_node_id(index),
            engine_id=stage.adapter,
            capability_id=stage.capability_id or _default_capability_id(stage.adapter),
            inputs=TypeSchema(),
            outputs=TypeSchema(),
        )
        for index, stage in enumerate(sequence.stages)
    )
    edges = tuple(
        DAGEdge(
            from_node=stage_node_id(index),
            to_node=stage_node_id(index + 1),
            via_field="output",
        )
        for index in range(len(nodes) - 1)
    )
    dag = ExecutionDAG(nodes=nodes, edges=edges, trace_id=trace_id)
    validate_linear_dag(dag)
    return dag


def sequence_node_prompts(sequence: WorkflowSequence) -> dict[str, str]:
    """Base instruction per compiled node id (derived data is added later)."""
    return {
        stage_node_id(index): stage.prompt
        for index, stage in enumerate(sequence.stages)
    }


def effective_worker_type(stage: SequenceStage) -> str | None:
    """The worker contract a stage will run on, or ``None`` for an engine."""
    if stage.adapter in REDUCED_PERMISSION_MODES:
        return stage.adapter
    if stage.adapter == "worker":
        return stage.worker_type or DEFAULT_WORKER_TYPE
    return None


def resolve_stage_permission(
    stage: SequenceStage,
    *,
    derived: bool,
    opt_in: bool,
) -> tuple[str | None, bool]:
    """Return ``(permission_mode, permission_mode_opt_in)`` for a stage.

    A direct (non-derived) stage keeps whatever explicit mode the stage
    declared. A derived stage runs with the reduced mode for its worker
    contract unless the operator opts in, in which case the stage's explicit
    mode (or the worker default) is used and the opt-in is recorded.
    """
    explicit = stage.permission_mode
    if not derived:
        return explicit, False
    if opt_in:
        if explicit is not None:
            return explicit, True
        worker_type = effective_worker_type(stage)
        return DEFAULT_PERMISSION_MODES.get(worker_type or ""), True
    worker_type = effective_worker_type(stage)
    reduced = REDUCED_PERMISSION_MODES.get(worker_type or "")
    return reduced, False


class LocalEnvelopeSink:
    """In-process envelope sink backed by the substrate KV store.

    Used when no MCP client is wired (CLI demos, unit tests): the envelopes
    land in the same process-local store the ``mahavishnu_kv_*`` MCP tools
    expose, so the identity (``envelopes/<trace_id>/<envelope_id>``) is
    preserved without a live server.
    """

    async def put(self, key: str, value: Any, ttl: int | None = None) -> None:
        from mahavishnu.core.kv_store import kv_store

        encoded = value if isinstance(value, str) else json.dumps(value, default=str)
        kv_store.put(key, encoded, ttl=ttl)

    async def kv_get(self, key: str) -> str | None:
        from mahavishnu.core.kv_store import kv_store

        return kv_store.get(key)

    async def kv_list(self, prefix: str) -> list[tuple[str, str]]:
        from mahavishnu.core.kv_store import kv_store

        return kv_store.list_prefix(prefix)


__all__ = [
    "DEFAULT_STAGE_CAPABILITY_IDS",
    "DEFAULT_WORKER_TYPE",
    "REDUCED_PERMISSION_MODES",
    "LocalEnvelopeSink",
    "SequenceStage",
    "WorkflowSequence",
    "coerce_sequence",
    "compile_sequence_dag",
    "effective_worker_type",
    "resolve_stage_permission",
    "sequence_node_prompts",
    "stage_node_id",
]
