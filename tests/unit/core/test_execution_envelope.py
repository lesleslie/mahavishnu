"""Tests for the execution-envelope vocabulary in adapters/base.py."""

from __future__ import annotations

from pydantic import ValidationError
import pytest

from mahavishnu.core.adapters.base import (
    EXECUTION_ENVELOPE_FIELDS,
    ExecutionCost,
    ExecutionCostBasis,
    ExecutionEnvelope,
)
from mahavishnu.core.status import ExecutionLifecycle


def test_envelope_field_list_pins_the_vocabulary() -> None:
    assert set(EXECUTION_ENVELOPE_FIELDS) == {
        "execution_id",
        "session_id",
        "adapter",
        "terminal_state",
        "exit_code",
        "payload",
        "error",
        "cost",
        "permission_mode",
        "permission_mode_opt_in",
        "input_derived",
    }
    assert set(EXECUTION_ENVELOPE_FIELDS) == set(ExecutionEnvelope.model_fields)


def test_terminal_state_uses_the_consolidated_lifecycle_vocabulary() -> None:
    annotation = ExecutionEnvelope.model_fields["terminal_state"].annotation
    assert annotation is ExecutionLifecycle


def test_cost_is_nested_with_an_explicit_basis() -> None:
    assert set(ExecutionCost.model_fields) == {
        "basis",
        "usd",
        "duration_seconds",
        "tokens",
    }
    assert {basis.value for basis in ExecutionCostBasis} == {
        "wall_clock",
        "usd",
        "tokens",
    }


def test_envelope_distinguishes_zero_exit_from_no_exit_code() -> None:
    no_code = ExecutionEnvelope(
        execution_id="wl-1",
        session_id="session-1",
        adapter="prefect",
        terminal_state=ExecutionLifecycle.COMPLETED,
    )
    zero_code = ExecutionEnvelope(
        execution_id="wl-1",
        session_id="session-1",
        adapter="worker",
        terminal_state=ExecutionLifecycle.COMPLETED,
        exit_code=0,
    )

    assert no_code.exit_code is None
    assert zero_code.exit_code == 0


def test_envelope_defaults_permission_and_derived_fields() -> None:
    envelope = ExecutionEnvelope(
        execution_id="wl-1",
        session_id="session-1",
        adapter="prefect",
        terminal_state=ExecutionLifecycle.COMPLETED,
    )

    assert envelope.permission_mode is None
    assert envelope.permission_mode_opt_in is False
    assert envelope.input_derived is False
    assert envelope.cost is None


def test_envelope_validates_nested_cost_and_forbids_extra_fields() -> None:
    envelope = ExecutionEnvelope(
        execution_id="wl-1",
        session_id="session-1",
        adapter="worker",
        terminal_state=ExecutionLifecycle.COMPLETED,
        cost={"basis": "wall_clock", "duration_seconds": 2.5},
    )
    assert isinstance(envelope.cost, ExecutionCost)
    assert envelope.cost.basis is ExecutionCostBasis.WALL_CLOCK

    with pytest.raises(ValidationError):
        ExecutionEnvelope(
            execution_id="wl-1",
            session_id="session-1",
            adapter="worker",
            terminal_state="not-a-lifecycle-state",
        )
    with pytest.raises(ValidationError):
        ExecutionEnvelope(
            execution_id="wl-1",
            session_id="session-1",
            adapter="worker",
            terminal_state=ExecutionLifecycle.COMPLETED,
            unexpected="field",
        )
