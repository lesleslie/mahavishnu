# tests/unit/test_conductor_resolver.py
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import logging
from typing import TYPE_CHECKING

from mahavishnu.core.capabilities import (
    Capability,
    CapabilityId,
    CapabilityKind,
    CapabilitySpec,
    CapabilityState,
    EngineId,
    EngineRegistration,
    TypeSchema,
)
from mahavishnu.core.conductor import resolve, resolve_with_report

if TYPE_CHECKING:
    import pytest


def _cap(
    cap_id: str,
    *,
    expires_at: datetime | None = None,
    deprecated_after: datetime | None = None,
) -> Capability:
    return Capability(
        id=CapabilityId(cap_id),
        kind=CapabilityKind.ENGINE,
        description="",
        io_in=TypeSchema(),
        io_out=TypeSchema(),
        state=CapabilityState.DURABLE,
        expires_at=expires_at,
        deprecated_after=deprecated_after,
    )


def test_resolver_picks_engine_that_provides_required_capability() -> None:
    reg = EngineRegistration(
        engine_id=EngineId("prefect"),
        provides=[_cap("engine:durable-flow")],
        consumes=[],
    )
    spec = CapabilitySpec(requires=[CapabilityId("engine:durable-flow")], prompt="x")
    candidates = resolve(spec, [reg])
    assert len(candidates) == 1
    assert candidates[0].engine_id == EngineId("prefect")


def test_resolver_skips_disabled_engines() -> None:
    reg = EngineRegistration(
        engine_id=EngineId("prefect"),
        provides=[_cap("engine:durable-flow")],
        enabled=False,
    )
    spec = CapabilitySpec(requires=[CapabilityId("engine:durable-flow")], prompt="x")
    assert resolve(spec, [reg]) == []


def test_resolver_returns_empty_when_no_match() -> None:
    spec = CapabilitySpec(requires=[CapabilityId("engine:nonexistent")], prompt="x")
    assert resolve(spec, []) == []


def test_resolver_drops_expired_capability_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    expired = datetime.now(UTC) - timedelta(seconds=1)
    reg = EngineRegistration(
        engine_id=EngineId("prefect"),
        provides=[_cap("engine:durable-flow", expires_at=expired)],
    )
    spec = CapabilitySpec(requires=[CapabilityId("engine:durable-flow")], prompt="x")
    with caplog.at_level(logging.WARNING):
        assert resolve(spec, [reg]) == []
    assert "engine:durable-flow" in caplog.text
    assert "expired" in caplog.text


def test_resolver_drops_deprecated_capability_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    passed = datetime.now(UTC) - timedelta(seconds=1)
    reg = EngineRegistration(
        engine_id=EngineId("prefect"),
        provides=[_cap("engine:durable-flow", deprecated_after=passed)],
    )
    spec = CapabilitySpec(requires=[CapabilityId("engine:durable-flow")], prompt="x")
    with caplog.at_level(logging.WARNING):
        assert resolve(spec, [reg]) == []
    assert "engine:durable-flow" in caplog.text
    assert "deprecated after" in caplog.text


def test_resolver_keeps_live_capability_with_future_dates() -> None:
    future = datetime.now(UTC) + timedelta(days=1)
    reg = EngineRegistration(
        engine_id=EngineId("prefect"),
        provides=[
            _cap(
                "engine:durable-flow",
                expires_at=future,
                deprecated_after=future,
            )
        ],
    )
    spec = CapabilitySpec(requires=[CapabilityId("engine:durable-flow")], prompt="x")
    candidates = resolve(spec, [reg])
    assert len(candidates) == 1
    assert candidates[0].capability.expires_at == future


def test_resolve_with_report_returns_retire_reason() -> None:
    expired = datetime.now(UTC) - timedelta(seconds=1)
    reg = EngineRegistration(
        engine_id=EngineId("prefect"),
        provides=[_cap("engine:durable-flow", expires_at=expired)],
    )
    spec = CapabilitySpec(requires=[CapabilityId("engine:durable-flow")], prompt="x")
    candidates, unavailable = resolve_with_report(spec, [reg])
    assert candidates == []
    assert len(unavailable["engine:durable-flow"]) == 1
    assert "expired" in unavailable["engine:durable-flow"][0]
