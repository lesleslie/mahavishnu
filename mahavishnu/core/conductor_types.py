"""Strict-typed input/output models for the per-engine ``emit_node`` dispatch.

These are the wire-shape models that flow between ``mahavishnu/core/conductor.py``
and ``mahavishnu/engines/emit_node_dispatch.py``. They are Pydantic v2
``BaseModel`` with ``model_config = ConfigDict(frozen=True, extra="forbid")``
so the existing ``EngineId`` / ``TraceId`` / ``EnvelopeId`` / ``CapabilityId``
regex constraints in :mod:`mahavishnu.core.capabilities` are honored at
construction time.

The original plan draft proposed ``msgspec.Struct``; we deliberately use
Pydantic instead because ``EngineId`` is an ``Annotated[str, StringConstraints(...)]``
newtype and ``msgspec.Struct`` does not honor Pydantic ``Annotated`` metadata.
The Pydantic choice preserves the regex validation that the conductor depends
on.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from mahavishnu.core.capabilities import (
    # Runtime import (not TYPE_CHECKING): Pydantic resolves field annotations
    # at class-creation time, so these `Annotated[str, StringConstraints(...)]`
    # newtypes must be importable or the models fail to build.
    CapabilityId,
    EngineId,
    EnvelopeId,
    TraceId,
)

_FROZEN_FORBID = ConfigDict(frozen=True, extra="forbid")


class NodeSpec(BaseModel):
    """The input contract for one ``emit_node`` dispatch.

    Frozen + extra='forbid' (Pydantic v2 fields are kw-only by default).
    Each field's runtime regex validation is inherited from the newtype
    ``Annotated[str, StringConstraints(...)]`` in
    :mod:`mahavishnu.core.capabilities`.
    """

    model_config = _FROZEN_FORBID

    node_id: str
    engine_id: EngineId
    capability_id: CapabilityId
    trace_id: TraceId
    prompt: str
    parent_envelope_ids: tuple[EnvelopeId, ...] = ()
    repos: tuple[str, ...] = ()
    timeout_seconds: int = 300
    #: Explicit worker type for a worker leg (e.g. ``terminal-pax``). When
    #: unset, the engine id names the worker type, or the adapter default
    #: applies.
    worker_type: str | None = None
    #: Per-dispatch approval/sandbox mode, already resolved by the control
    #: plane. Mapped to the selected worker's own CLI vocabulary and
    #: validated at launch.
    permission_mode: str | None = None
    #: Whether a human opted into the mode this derived leg runs with.
    permission_mode_opt_in: bool = False
    #: Stage identity within a composed workflow. ``None`` for a standalone
    #: DAG node.
    stage_index: int | None = None
    stage_count: int | None = None
    #: The stage's name within its composed sequence; gives a pool-lane
    #: stage a deterministic pool name (and so a deterministic workspace).
    stage_name: str | None = None
    #: The control-plane workflow id this stage belongs to (one identity
    #: across both legs).
    workflow_id: str | None = None
    #: Whether the prompt was derived from a prior stage's output.
    derived_input: bool = False


class NodeHandle(BaseModel):
    """The output contract for one ``emit_node`` dispatch.

    Carries the id of the persisted :class:`CapabilityEnvelope` and the
    engine-specific status. ``flow_run_id`` is populated only when the
    engine surfaces one (Prefect ``flow_run.id``, Hatchet ``run_id``).
    """

    model_config = _FROZEN_FORBID

    envelope_id: EnvelopeId
    engine_id: EngineId
    status: str  # "completed" | "failed" | "timeout"
    flow_run_id: str | None = None
    error: str | None = None
    #: The stage's plain-text output, extracted from the adapter response.
    #: ``None`` or blank means the stage produced no output (a failure for a
    #: downstream stage and for the sequence).
    output: str | None = None
    stage_index: int | None = None
    stage_count: int | None = None
    derived_input: bool = False
    permission_mode: str | None = None
    permission_mode_opt_in: bool = False
    workflow_id: str | None = None


class NodeControl(BaseModel):
    """Per-node controls the conductor's wave dispatcher applies.

    A composition (``core/workflow_sequence.py``) supplies one of these per
    stage. A standalone DAG node gets the model defaults.
    """

    model_config = _FROZEN_FORBID

    stage_index: int | None = None
    stage_count: int | None = None
    stage_name: str | None = None
    workflow_id: str | None = None
    derived_input: bool = False
    permission_mode: str | None = None
    permission_mode_opt_in: bool = False
    worker_type: str | None = None
    timeout_seconds: int = 300
    repos: tuple[str, ...] = ()


__all__ = ["NodeControl", "NodeHandle", "NodeSpec"]
