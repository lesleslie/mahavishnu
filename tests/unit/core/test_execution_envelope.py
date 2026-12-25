"""Tests for the execution-envelope vocabulary in adapters/base.py."""

from __future__ import annotations

from mahavishnu.core.adapters.base import (
    EXECUTION_ENVELOPE_FIELDS,
    ExecutionCost,
    ExecutionCostBasis,
    ExecutionEnvelope,
)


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
    assert set(EXECUTION_ENVELOPE_FIELDS) == set(ExecutionEnvelope.__annotations__)


def test_terminal_state_uses_the_consolidated_lifecycle_vocabulary() -> None:
    annotation = ExecutionEnvelope.__annotations__["terminal_state"]
    assert "ExecutionLifecycle" in str(annotation)


def test_cost_is_nested_with_an_explicit_basis() -> None:
    assert set(ExecutionCost.__annotations__) == {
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
