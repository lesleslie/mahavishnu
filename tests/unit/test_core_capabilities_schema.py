"""Schema validation tests for mahavishnu.core.capabilities.

Verifies ID newtype patterns, model frozen/forbid semantics, and required
field constraints.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from pydantic import TypeAdapter, ValidationError
import pytest

from mahavishnu.core.capabilities import (
    Capability,
    CapabilityId,
    CapabilityKind,
    CapabilitySpec,
    CapabilityState,
    EngineId,
    TraceId,
    TypeSchema,
)

# `CapabilityId`, `EngineId`, `TraceId` are `Annotated[str, StringConstraints]`
# aliases. Calling the alias directly delegates to str() and never validates;
# use TypeAdapter to actually exercise the constraint.
_capability_id_t = TypeAdapter(CapabilityId)
_engine_id_t = TypeAdapter(EngineId)
_trace_id_t = TypeAdapter(TraceId)


def test_capability_id_rejects_bad_format() -> None:
    with pytest.raises(ValidationError):
        _capability_id_t.validate_python("BAD")  # missing colon


def test_capability_id_accepts_kind_colon_name() -> None:
    assert _capability_id_t.validate_python("worker:bash") == "worker:bash"


def test_trace_id_must_be_32_hex() -> None:
    _trace_id_t.validate_python("0" * 32)  # ok
    with pytest.raises(ValidationError):
        _trace_id_t.validate_python("not-hex")


def test_capability_model_is_frozen_and_forbids_extras() -> None:
    cap = Capability(
        id="worker:bash",
        kind=CapabilityKind.WORKER,
        description="",
        io_in=TypeSchema(),
        io_out=TypeSchema(),
    )
    with pytest.raises(ValidationError):
        cap.description = "new"  # frozen
    with pytest.raises(ValidationError):
        Capability.model_validate(
            {
                "id": "worker:bash",
                "kind": "worker",
                "description": "",
                "io_in": {},
                "io_out": {},
                "unknown_field": "x",
            }
        )


def test_capability_spec_requires_nonempty_prompt() -> None:
    with pytest.raises(ValidationError):
        CapabilitySpec(requires=[], prompt="")


def test_engine_id_pattern() -> None:
    _engine_id_t.validate_python("prefect")  # ok
    with pytest.raises(ValidationError):
        _engine_id_t.validate_python("BAD ENGINE")  # space + uppercase


def _capability(**kwargs: Any) -> Capability:
    return Capability(
        id="worker:bash",
        kind=CapabilityKind.WORKER,
        description="",
        io_in=TypeSchema(),
        io_out=TypeSchema(),
        **kwargs,
    )


def test_capability_state_includes_stateless() -> None:
    assert CapabilityState.STATELESS.value == "stateless"
    assert {member.value for member in CapabilityState} == {
        "ephemeral",
        "durable",
        "interactive",
        "stateless",
    }


def test_capability_expiry_fields_default_to_none() -> None:
    cap = _capability()
    assert cap.expires_at is None
    assert cap.deprecated_after is None


def test_capability_expiry_fields_require_timezone_and_normalise_to_utc() -> None:
    aware = datetime(2027, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    cap = _capability(expires_at=aware, deprecated_after=aware)
    assert cap.expires_at == datetime(2027, 1, 1, 10, 0, tzinfo=UTC)
    assert cap.deprecated_after == datetime(2027, 1, 1, 10, 0, tzinfo=UTC)
    with pytest.raises(ValidationError, match="timezone-aware"):
        _capability(expires_at=datetime.fromisoformat("2027-01-01T12:00:00"))


def test_every_capability_state_is_produced() -> None:
    """Each CapabilityState member is emitted by a real producer path."""
    from mahavishnu.adapters.orchestration.worker import WorkerOrchestratorAdapter
    from mahavishnu.core.capabilities_loader import load_capabilities_from_settings
    from mahavishnu.core.config import MahavishnuSettings
    from mahavishnu.engines.hatchet_adapter_impl import HatchetAdapterImpl
    from mahavishnu.mcp.tools.capability_tools import _worker_engine_registrations

    settings = MahavishnuSettings.model_validate(
        {
            "worker_registry": {
                "entries": [
                    {
                        "worker_type": "oneshot-a",
                        "provides": ["worker:one"],
                        "one_shot": True,
                    },
                    {
                        "worker_type": "ephemeral-b",
                        "provides": ["worker:two"],
                    },
                ]
            },
        }
    )
    states = {
        cap.state
        for caps in load_capabilities_from_settings(settings).values()
        for cap in caps
    }
    states |= {
        cap.state
        for reg in _worker_engine_registrations(settings)
        for cap in reg.provides
    }
    states |= {cap.state for cap in HatchetAdapterImpl().provides}
    manager: Any = object()
    worker_adapter = WorkerOrchestratorAdapter(worker_manager=manager)
    states |= {cap.state for cap in worker_adapter.provides}
    assert set(CapabilityState) <= states
