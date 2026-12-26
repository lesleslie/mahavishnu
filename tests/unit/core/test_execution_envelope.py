"""Contract tests for the execution envelope and owned spans (Phase 4).

Demonstrates ``REQ-C04`` (one execution envelope with explicit terminal state
and exit code) and ``REQ-C05`` (the control plane creates the span).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from mcp_common.fastmcp import FastMCP
from pydantic import ValidationError
import pytest

from mahavishnu.adapters.orchestration.worker import WorkerOrchestratorAdapter
from mahavishnu.core.adapters_contract.base import (
    ENVELOPE_REQUIRED_FIELDS,
    EXECUTION_ENVELOPE_FIELDS,
    AdapterType,
    ExecutionCost,
    ExecutionCostBasis,
    ExecutionEnvelope,
    rollup_execution_costs,
)
from mahavishnu.core.app import MahavishnuApp
from mahavishnu.core.config import MahavishnuSettings
from mahavishnu.core.status import ExecutionLifecycle, WorkerStatus
from mahavishnu.core.workflow.state import StateManager
from mahavishnu.core.workflow_execution import finalize_workflow_execution
from mahavishnu.mcp.server_core import FastMCPServer
from mahavishnu.mcp.tools.workflow_tools import (
    register_workflow_tools,
    workflow_get_outcome,
)
from mahavishnu.workers.base import WorkerResult

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


# Representative raw results, one per adapter, using each adapter's own status
# vocabulary (plan Phase 4 task 2).
_ADAPTER_FIXTURES: dict[AdapterType, dict[str, Any]] = {
    AdapterType.PREFECT: {
        "status": "completed",
        "engine": "prefect",
        "task": {"type": "code_sweep"},
        "repos_processed": 1,
        "results": [{"repo": "/repo/a", "status": "completed"}],
        "success_count": 1,
        "failure_count": 0,
        "flow_run_id": "flow-run-1",
    },
    AdapterType.AGNO: {
        "status": "completed",
        "engine": "agno",
        "task": {"type": "code_sweep"},
        "repos_processed": 1,
        "results": [{"repo": "/repo/a", "status": "completed"}],
        "success_count": 1,
        "failure_count": 0,
    },
    AdapterType.LLAMAINDEX: {
        "status": "completed",
        "engine": "llamaindex",
        "execution_id": "exec-llama-1",
        "task": {"type": "query"},
        "repos_processed": 1,
        "results": [{"repo": "/repo/a", "status": "completed"}],
        "success_count": 1,
        "failure_count": 0,
    },
    AdapterType.HATCHET: {
        "status": "completed",
        "output": "done",
        "run_id": "hatchet-run-1",
        "adapter": "hatchet",
        "workflow": "agent-loop",
    },
    AdapterType.PYDANTIC_AI: {
        "execution_id": "pai-exec-1",
        "status": "completed",
        "output": "answer",
        "structured_output": {"answer": "ok"},
        "model_used": "openai:gpt",
        "latency_ms": 12,
    },
    AdapterType.WORKER: {
        "status": "completed",
        "worker_count": 1,
        "successful": 1,
        "failed": 0,
        "exit_code": 0,
        "total_duration": 0.5,
        "results": {
            "w1": {
                "status": "completed",
                "exit_code": 0,
                "output": "ok",
                "duration": 0.5,
                "has_output": True,
            }
        },
    },
}


class TestAllAdaptersProduceOneEnvelope:
    @pytest.mark.req(["REQ-C04"])
    @pytest.mark.parametrize("adapter_type", list(AdapterType))
    def test_every_adapter_produces_the_same_required_fields(
        self, adapter_type: AdapterType
    ) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            adapter_type,
            _ADAPTER_FIXTURES[adapter_type],
            permission_mode="acceptEdits",
            input_derived=False,
        )
        dumped = envelope.model_dump()
        for field in ENVELOPE_REQUIRED_FIELDS:
            assert field in dumped
        assert envelope.adapter is adapter_type
        assert envelope.terminal_state is ExecutionLifecycle.COMPLETED
        assert envelope.error is None
        assert envelope.cost is None
        assert envelope.execution_id
        assert envelope.session_id
        assert "status" in envelope.payload

    @pytest.mark.parametrize("adapter_type", list(AdapterType))
    def test_exit_code_is_zero_only_when_reported(
        self, adapter_type: AdapterType
    ) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            adapter_type, _ADAPTER_FIXTURES[adapter_type]
        )
        if adapter_type is AdapterType.WORKER:
            assert envelope.exit_code == 0
        else:
            assert envelope.exit_code is None


class TestBoundaryConverter:
    def test_worker_nonzero_exit_is_a_result_not_an_exception(self) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            AdapterType.WORKER,
            {"status": "failed", "failed": 1, "successful": 0, "exit_code": 2},
        )
        assert envelope.terminal_state is ExecutionLifecycle.FAILED
        assert envelope.exit_code == 2
        assert envelope.error is not None
        assert envelope.error.error_code == "ADAPTER_FAILURE"

    def test_hatchet_timeout_maps_to_timeout(self) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            AdapterType.HATCHET,
            {"status": "timeout", "error": "timed out", "output": ""},
        )
        assert envelope.terminal_state is ExecutionLifecycle.TIMEOUT
        assert envelope.error is not None
        assert envelope.error.error_code == "ADAPTER_TIMEOUT"

    def test_hatchet_error_maps_to_failed(self) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            AdapterType.HATCHET,
            {"status": "error", "error": "sdk down", "output": ""},
        )
        assert envelope.terminal_state is ExecutionLifecycle.FAILED
        assert envelope.error is not None
        assert envelope.error.message == "sdk down"

    def test_agno_batch_counts_refine_completed_to_partial(self) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            AdapterType.AGNO,
            {
                "status": "completed",
                "results": [{"status": "completed"}, {"status": "failed"}],
                "success_count": 1,
                "failure_count": 1,
            },
        )
        assert envelope.terminal_state is ExecutionLifecycle.PARTIAL
        assert envelope.error is None

    def test_agno_all_failed_counts_become_failed(self) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            AdapterType.AGNO,
            {
                "status": "completed",
                "results": [{"status": "failed"}],
                "success_count": 0,
                "failure_count": 1,
            },
        )
        assert envelope.terminal_state is ExecutionLifecycle.FAILED
        assert envelope.error is not None

    def test_pydantic_non_terminal_status_is_failed(self) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            AdapterType.PYDANTIC_AI,
            {"status": "running", "execution_id": "pai-1", "output": None},
        )
        assert envelope.terminal_state is ExecutionLifecycle.FAILED

    def test_success_without_structured_payload_is_failure(self) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            AdapterType.PREFECT, {"status": "completed"}
        )
        assert envelope.terminal_state is ExecutionLifecycle.FAILED
        assert envelope.error is not None
        assert envelope.error.error_code == "MISSING_PAYLOAD"

    def test_non_mapping_raw_result_is_a_failed_envelope(self) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            AdapterType.LLAMAINDEX, "not-a-dict"
        )
        assert envelope.terminal_state is ExecutionLifecycle.FAILED
        assert envelope.error is not None
        assert envelope.error.error_code == "INVALID_ADAPTER_RESULT"

    def test_unknown_adapter_type_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="unknown adapter type"):
            ExecutionEnvelope.from_adapter_result("not-an-adapter", {})

    def test_permission_labels_are_carried_on_the_envelope(self) -> None:
        envelope = ExecutionEnvelope.from_adapter_result(
            AdapterType.WORKER,
            _ADAPTER_FIXTURES[AdapterType.WORKER],
            permission_mode="acceptEdits",
            permission_mode_opt_in=True,
            input_derived=True,
        )
        assert envelope.permission_mode == "acceptEdits"
        assert envelope.permission_mode_opt_in is True
        assert envelope.input_derived is True

    def test_envelope_rejects_non_terminal_state(self) -> None:
        with pytest.raises(ValueError, match="terminal"):
            ExecutionEnvelope(
                execution_id="e1",
                session_id="s1",
                adapter=AdapterType.PREFECT,
                terminal_state=ExecutionLifecycle.RUNNING,
                payload={"ok": True},
            )


class TestExecutionCost:
    def test_cost_carries_basis_and_measures(self) -> None:
        cost = ExecutionCost(
            basis=ExecutionCostBasis.WALL_CLOCK,
            duration_seconds=12.5,
        )
        assert cost.basis is ExecutionCostBasis.WALL_CLOCK
        assert cost.usd is None
        assert cost.duration_seconds == 12.5

    def test_cost_requires_a_measurement(self) -> None:
        with pytest.raises(ValueError, match="at least one"):
            ExecutionCost(basis=ExecutionCostBasis.USD)

    def test_rollup_sums_same_basis_legs(self) -> None:
        rollup = rollup_execution_costs(
            [
                ExecutionCost(
                    basis=ExecutionCostBasis.WALL_CLOCK, duration_seconds=2.0
                ),
                ExecutionCost(
                    basis=ExecutionCostBasis.WALL_CLOCK, duration_seconds=3.0
                ),
            ]
        )
        assert rollup.basis is ExecutionCostBasis.WALL_CLOCK
        assert rollup.duration_seconds == 5.0
        assert rollup.usd is None
        assert rollup.mixed is False

    def test_rollup_mixed_bases_reports_usd_none_explicitly(self) -> None:
        rollup = rollup_execution_costs(
            [
                ExecutionCost(basis=ExecutionCostBasis.USD, usd=1.25),
                ExecutionCost(
                    basis=ExecutionCostBasis.WALL_CLOCK, duration_seconds=3.0
                ),
            ]
        )
        dumped = rollup.model_dump()
        assert dumped["mixed"] is True
        assert dumped["usd"] is None
        assert dumped["basis"] is None
        assert dumped["duration_seconds"] is None


class _FakeWorkerManager:
    def __init__(self, results: dict[str, WorkerResult]) -> None:
        self._results = results

    async def submit_workers(
        self,
        worker_type: str,
        prompts: list[str],
        permission_mode: str | None = None,
    ) -> list[str]:
        del worker_type, prompts, permission_mode
        return list(self._results)

    async def spawn_workers(
        self,
        *,
        worker_type: str,
        count: int,
        permission_mode: str | None = None,
    ) -> list[str]:
        del worker_type, count, permission_mode
        return list(self._results)

    async def execute_batch(
        self, worker_ids: list[str], tasks: list[dict[str, Any]]
    ) -> dict[str, WorkerResult]:
        del worker_ids, tasks
        return self._results

    async def collect_results(self, worker_ids: list[str]) -> dict[str, WorkerResult]:
        del worker_ids
        return self._results


class TestWorkerAdapterCarriesExitCode:
    @pytest.mark.asyncio
    async def test_worker_adapter_returns_exit_code_on_its_result(self) -> None:
        manager = _FakeWorkerManager(
            {
                "w1": WorkerResult(
                    worker_id="w1",
                    status=WorkerStatus.COMPLETED,
                    output="ok",
                    exit_code=0,
                )
            }
        )
        adapter = WorkerOrchestratorAdapter(worker_manager=manager)  # ty: ignore[invalid-argument-type]
        raw = await adapter.execute(
            {
                "worker_type": "terminal-claude",
                "prompt": "do work",
                "count": 1,
            },
            ["/repo/a"],
        )
        assert raw["exit_code"] == 0
        assert raw["results"]["w1"]["exit_code"] == 0
        envelope = ExecutionEnvelope.from_adapter_result(AdapterType.WORKER, raw)
        assert envelope.exit_code == 0
        assert envelope.terminal_state is ExecutionLifecycle.COMPLETED

    @pytest.mark.asyncio
    async def test_worker_adapter_aggregates_nonzero_exit_code(self) -> None:
        manager = _FakeWorkerManager(
            {
                "w1": WorkerResult(
                    worker_id="w1",
                    status=WorkerStatus.FAILED,
                    output="",
                    exit_code=3,
                    error="failed",
                )
            }
        )
        adapter = WorkerOrchestratorAdapter(worker_manager=manager)  # ty: ignore[invalid-argument-type]
        raw = await adapter.execute(
            {
                "worker_type": "terminal-claude",
                "prompt": "do work",
                "count": 1,
            },
            ["/repo/a"],
        )
        assert raw["exit_code"] == 3
        envelope = ExecutionEnvelope.from_adapter_result(AdapterType.WORKER, raw)
        assert envelope.exit_code == 3
        assert envelope.terminal_state is ExecutionLifecycle.PARTIAL


class _AllowRBAC:
    async def check_permission(self, *_args: Any, **_kwargs: Any) -> bool:
        return True


def _settings() -> MahavishnuSettings:
    return MahavishnuSettings(
        server_name="Envelope Test Server",
        observability_enabled=False,
        terminal_enabled=False,
        pools={"enabled": False},
        workers={"enabled": False},
        otel_storage={"enabled": False},
        qc={"enabled": False},
        session={"enabled": False},
    )


class TestTerminalStateAgreement:
    @pytest.mark.asyncio
    async def test_get_workflow_status_and_outcome_tool_agree(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One workflow id yields one canonical terminal state on both surfaces."""
        monkeypatch.setenv("WORKFLOW_OUTCOME_V1_ENABLED", "true")
        workflow_id = f"wf_env_{uuid.uuid4().hex[:8]}_ai_task"
        manager = StateManager(state_dir=tmp_path / "state")
        await manager.create(
            workflow_id=workflow_id,
            task={"type": "code_sweep"},
            repos=["/repo/a", "/repo/b"],
        )

        app = MagicMock(spec=MahavishnuApp)
        app.config = _settings()
        app.workflow_state_manager = manager
        app.active_workflows = set()
        app._update_workflow_runtime_gauges = MagicMock()
        app.opensearch_integration = MagicMock()
        app.opensearch_integration.log_workflow_completion = AsyncMock()
        app.opensearch_integration.log_error = AsyncMock()
        app.dlq = MagicMock()
        app.rbac_manager = MagicMock()
        app.observability = None
        app.adapters = {}
        app.pool_manager = None
        app.worktree_coordinator = None
        app.error_recovery_manager = MagicMock()
        app.monitoring_service = MagicMock()

        leg = ExecutionEnvelope.from_adapter_result(
            AdapterType.PREFECT,
            _ADAPTER_FIXTURES[AdapterType.PREFECT],
            execution_id=workflow_id,
        ).model_dump(mode="json")
        await finalize_workflow_execution(
            app=app,
            workflow_id=workflow_id,
            adapter_name="prefect",
            task={"type": "code_sweep"},
            validated_repos=["/repo/a", "/repo/b"],
            execution_time=1.0,
            successful_results=[leg],
            errors=[{"repo": "/repo/b", "error": "boom"}],
            checkpoint_id=None,
        )

        record = await manager.get(workflow_id)
        assert record is not None
        assert record["status"] == "partial"
        assert record["envelope"]["terminal_state"] == "partial"

        with patch("mahavishnu.mcp.server_core.get_auth_from_config"):
            server = FastMCPServer(app=app)
        status_tool = await server.server.get_tool("mahavishnu_get_workflow_status")
        status_payload = await status_tool.fn(workflow_id=workflow_id)

        outcome_tool_mcp = FastMCP(name="envelope-outcome-test")
        register_workflow_tools(outcome_tool_mcp, rbac_manager=_AllowRBAC())
        outcome_tool = await outcome_tool_mcp.get_tool(
            "mahavishnu_workflow_get_outcome_tool"
        )
        outcome = await outcome_tool.fn(
            workflow_id=workflow_id, user_id="envelope-tester"
        )

        assert status_payload["status"] == "partial"
        assert status_payload["terminal_state"] == "partial"
        assert outcome.status == "partial"
        assert status_payload["status"] == outcome.status
        # partial is no longer persisted as cancelled.
        assert outcome.status != "cancelled"
        assert outcome.status == (await workflow_get_outcome(workflow_id)).status


class TestOwnedSpans:
    @pytest.mark.req(["REQ-C05"])
    @pytest.mark.asyncio
    async def test_span_and_context_propagation_helpers(self) -> None:
        from mahavishnu.core.observability import (
            current_trace_env,
            inject_trace_context,
            trace_context_scope,
        )

        carrier = inject_trace_context()
        assert isinstance(carrier, dict)
        with trace_context_scope(carrier):
            pass
        env = current_trace_env()
        assert isinstance(env, dict)
        for key in env:
            assert key in {"TRACEPARENT", "TRACESTATE"}


def test_envelope_field_list_pins_the_vocabulary() -> None:
    assert set(EXECUTION_ENVELOPE_FIELDS) == {
        "execution_id",
        "session_id",
        "adapter",
        "terminal_state",
        "exit_code",
        "stdout",
        "stderr",
        "output",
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
        payload={"output": "ok"},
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
        payload={"output": "ok"},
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
        payload={"output": "ok"},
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
