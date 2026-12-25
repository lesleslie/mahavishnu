"""Tests for the execution-envelope vocabulary in adapters/base.py."""

from __future__ import annotations

from pydantic import ValidationError
import pytest

from mahavishnu.core.adapters.base import (
    EXECUTION_ENVELOPE_FIELDS,
    EXIT_CODE_ADAPTERS,
    AdapterType,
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


def test_converter_maps_engine_statuses_and_leaves_exit_code_none() -> None:
    prefect = ExecutionEnvelope.from_adapter_result(
        AdapterType.PREFECT,
        {
            "status": "completed",
            "flow_run_id": "flow-1",
            "results": [{"repo": "/r", "status": "completed"}],
        },
    )
    hatchet = ExecutionEnvelope.from_adapter_result(
        "hatchet",
        {"status": "timeout", "error": "ran out of time", "output": ""},
    )
    hatchet_error = ExecutionEnvelope.from_adapter_result(
        "hatchet", {"status": "error", "error": "boom", "output": ""}
    )

    assert prefect.terminal_state is ExecutionLifecycle.COMPLETED
    assert prefect.execution_id == "flow-1"
    assert prefect.exit_code is None
    assert prefect.payload == {"results": [{"repo": "/r", "status": "completed"}]}
    assert hatchet.terminal_state is ExecutionLifecycle.TIMEOUT
    assert hatchet.error == {"message": "ran out of time"}
    assert hatchet_error.terminal_state is ExecutionLifecycle.FAILED
    assert hatchet_error.exit_code is None


def test_converter_keeps_structured_output_and_maps_pydantic_agent_status() -> None:
    envelope = ExecutionEnvelope.from_adapter_result(
        AdapterType.PYDANTIC_AI,
        {
            "execution_id": "exec-7",
            "status": "completed",
            "structured_output": {"answer": 42},
            "model_used": "MiniMax-M4",
        },
    )

    assert envelope.terminal_state is ExecutionLifecycle.COMPLETED
    assert envelope.execution_id == "exec-7"
    assert envelope.session_id == "exec-7"
    assert envelope.payload == {"answer": 42}
    assert envelope.exit_code is None


def test_converter_marks_success_without_payload_as_failed() -> None:
    envelope = ExecutionEnvelope.from_adapter_result(
        AdapterType.AGNO,
        {"status": "completed", "engine": "agno"},
    )

    assert envelope.terminal_state is ExecutionLifecycle.FAILED
    assert envelope.payload is None
    assert envelope.error == {"message": "successful result has no structured payload"}


def test_converter_worker_carries_unambiguous_exit_code() -> None:
    envelope = ExecutionEnvelope.from_adapter_result(
        AdapterType.WORKER,
        {
            "status": "completed",
            "worker_count": 1,
            "permission_mode": "plan",
            "results": {
                "w1": {
                    "status": "completed",
                    "output": "done",
                    "exit_code": 0,
                }
            },
        },
    )

    assert envelope.terminal_state is ExecutionLifecycle.COMPLETED
    assert envelope.exit_code == 0
    assert envelope.permission_mode == "plan"
    assert envelope.payload is not None and "results" in envelope.payload


def test_converter_worker_with_mixed_exit_codes_is_none() -> None:
    envelope = ExecutionEnvelope.from_adapter_result(
        AdapterType.WORKER,
        {
            "status": "partial",
            "results": {
                "w1": {"status": "failed", "exit_code": 1},
                "w2": {"status": "completed", "exit_code": 0},
            },
        },
    )

    assert envelope.terminal_state is ExecutionLifecycle.PARTIAL
    assert envelope.exit_code is None


def test_only_worker_is_an_exit_code_adapter() -> None:
    assert frozenset({AdapterType.WORKER}) == EXIT_CODE_ADAPTERS


def test_converter_rejects_unknown_adapter_and_status() -> None:
    with pytest.raises(ValueError):
        ExecutionEnvelope.from_adapter_result(
            "mystery", {"status": "completed", "output": "x"}
        )
    with pytest.raises(ValueError):
        ExecutionEnvelope.from_adapter_result(
            AdapterType.PREFECT, {"status": "not-a-status", "results": [1]}
        )
