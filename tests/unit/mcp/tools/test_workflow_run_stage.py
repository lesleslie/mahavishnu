"""Unit tests for the on-demand stage tool and its outcome record.

The pool manager is a local fake that records every call, so the tests
can assert exactly one dispatch, the pool type and worker type the stage
declares, the payload shape, and that no fallback dispatch happens. The
KV store is the real process-local store; the suite-wide fixture in
``tests/conftest.py`` clears it around every test.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import MagicMock

from fastmcp import FastMCP
import pytest

from mahavishnu.core.kv_store import kv_store
from mahavishnu.core.models.persistence import WorkflowOutcome
from mahavishnu.core.permissions import Permission
from mahavishnu.core.workflow.outcome_writer import record_workflow_outcome
from mahavishnu.core.workflow.stages import STAGE_TASK_TIMEOUT_SECONDS
from mahavishnu.mcp.protocols.message_bus import MessageBus
from mahavishnu.mcp.tools.workflow_tools import (
    register_workflow_tools,
    workflow_get_outcome,
    workflow_run_stage,
)
from mahavishnu.pools import PoolConfig, PoolManager
from mahavishnu.pools.base import BasePool, PoolStatus
from mahavishnu.pools.manager import CallerKind, PoolSelector

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _isolated_kv_store() -> Iterator[None]:
    """Keep the shared KV store clean around each test."""
    kv_store.clear()
    yield
    kv_store.clear()


class _FakeRBAC:
    """Fake RBAC manager that records permission checks."""

    def __init__(self, *, allow: bool = True) -> None:
        self.allow = allow
        self.calls: list[tuple[str, str, Any]] = []

    async def check_permission(self, user_id: str, repo: str, permission: Any) -> bool:
        self.calls.append((user_id, repo, permission))
        return self.allow


class _FakePoolManager:
    """Records pool listing and dispatch calls; returns a configured result."""

    def __init__(
        self,
        *,
        pools: list[dict[str, Any]] | None = None,
        result: Any = None,
        list_error: Exception | None = None,
        dispatch_error: Exception | None = None,
        allowed_pools: set[str] | None = None,
    ) -> None:
        self.pools = (
            pools
            if pools is not None
            else [
                {
                    "pool_id": "pool-shepherd",
                    "pool_type": "mahavishnu",
                    "worker_type": "terminal-shepherd",
                    "status": "running",
                    "workers": 1,
                },
                {
                    "pool_id": "pool-pax",
                    "pool_type": "mahavishnu",
                    "worker_type": "terminal-pax",
                    "status": "running",
                    "workers": 1,
                },
                {
                    "pool_id": "pool-other",
                    "pool_type": "session-buddy",
                    "worker_type": "terminal-pax",
                    "status": "running",
                    "workers": 1,
                },
            ]
        )
        self.result = (
            result
            if result is not None
            else {
                "pool_id": "pool-shepherd",
                "status": "completed",
                "output": "stage pilot\n",
                "exit_code": 0,
            }
        )
        self.list_error = list_error
        self.dispatch_error = dispatch_error
        self.allowed_pools = allowed_pools
        self.list_calls = 0
        self.policy_calls: list[str] = []
        self.route_calls: list[dict[str, Any]] = []

    def list_pool_registrations(self) -> list[dict[str, Any]]:
        self.list_calls += 1
        if self.list_error is not None:
            raise self.list_error
        return self.pools

    def is_pool_pinnable(self, pool_id: str) -> bool:
        self.policy_calls.append(pool_id)
        if self.allowed_pools is None:
            return True
        return pool_id in self.allowed_pools

    async def route_task(self, task: dict[str, Any], **kwargs: Any) -> Any:
        self.route_calls.append({"task": task, **kwargs})
        if self.dispatch_error is not None:
            raise self.dispatch_error
        return self.result


def _recorded_keys() -> list[str]:
    """Keys currently present in the outcome namespace."""
    return sorted(key for key, _value in kv_store.list_prefix("workflow-results/"))


def _assert_fresh_key_only(workflow_id: str) -> None:
    assert _recorded_keys() == [f"workflow-results/{workflow_id}/"]


@pytest.mark.asyncio
async def test_local_stage_dispatches_once_and_reads_back_through_mcp_tool() -> None:
    """The registered tool dispatches one local command and records it."""
    manager = _FakePoolManager()
    rbac = _FakeRBAC()
    mcp = FastMCP(name="test-workflow-run-stage")
    register_workflow_tools(mcp, rbac_manager=rbac, pool_manager=manager)
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    run_tool = tools["mahavishnu_workflow_run_stage"]
    read_tool = tools["mahavishnu_workflow_get_outcome_tool"]

    result = await run_tool.fn(
        workflow="pax-then-local",
        stage="local",
        input="stage pilot",
        user_id="operator-1",
    )

    assert result["status"] == "succeeded"
    assert result["stage"] == "local"
    assert result["stage_index"] == 1
    assert result["stage_count"] == 2
    assert result["output"] == "stage pilot\n"
    assert result["output_truncated"] is False
    assert result["input_preview"] == "stage pilot"
    assert result["input_truncated"] is False
    workflow_id = result["workflow_id"]
    assert len(workflow_id) == 32

    assert len(manager.route_calls) == 1
    call = manager.route_calls[0]
    assert call["task"] == {
        "command": "echo 'stage pilot'",
        "timeout": STAGE_TASK_TIMEOUT_SECONDS,
    }
    assert call["pool_selector"] is PoolSelector.AFFINITY
    assert call["pool_affinity"] == "pool-shepherd"
    assert "caller_pool_allowlist" not in call
    assert call["caller_kind"] is CallerKind.WORKFLOW
    assert call["estimated_duration_seconds"] == STAGE_TASK_TIMEOUT_SECONDS

    _assert_fresh_key_only(workflow_id)
    outcome = await read_tool.fn(workflow_id=workflow_id, user_id="operator-1")
    assert isinstance(outcome, WorkflowOutcome)
    assert outcome.status == "succeeded"
    assert outcome.metadata["workflow"] == "pax-then-local"
    assert outcome.metadata["stage"] == "local"
    assert outcome.metadata["stage_index"] == 1
    assert outcome.metadata["stage_count"] == 2
    assert outcome.metadata["input_source"] == "explicit"
    assert outcome.metadata["input_preview"] == "stage pilot"
    assert outcome.metadata["trigger"] == "on_demand"
    assert outcome.metadata["parent_workflow_id"] is None
    assert outcome.metadata["pool"] == "pool-shepherd"
    assert outcome.metadata["pool_type"] == "mahavishnu"
    assert outcome.metadata["worker_type"] == "terminal-shepherd"
    assert outcome.metadata["pool_status"] == "completed"
    assert outcome.metadata["exit_code"] == 0
    assert outcome.metadata["output_preview"] == "stage pilot\n"


@pytest.mark.asyncio
async def test_pax_stage_dispatches_once_to_terminal_pax_with_prompt() -> None:
    """Selecting pax targets only the terminal-pax pool with a prompt task."""
    manager = _FakePoolManager(
        result={"status": "completed", "output": "pax answer", "exit_code": 0}
    )

    result = await workflow_run_stage(
        "pax-then-local", "pax", "hello pax", pool_manager=manager
    )

    assert result["status"] == "succeeded"
    assert result["stage"] == "pax"
    assert result["stage_index"] == 0
    assert result["output"] == "pax answer"
    assert len(manager.route_calls) == 1
    call = manager.route_calls[0]
    assert call["task"] == {
        "prompt": "hello pax",
        "timeout": STAGE_TASK_TIMEOUT_SECONDS,
    }
    assert call["pool_selector"] is PoolSelector.AFFINITY
    assert call["pool_affinity"] == "pool-pax"
    assert "caller_pool_allowlist" not in call

    outcome = await workflow_get_outcome(result["workflow_id"])
    assert isinstance(outcome, WorkflowOutcome)
    assert outcome.metadata["stage"] == "pax"
    assert outcome.metadata["worker_type"] == "terminal-pax"
    assert outcome.metadata["pool"] == "pool-pax"


@pytest.mark.asyncio
async def test_parent_workflow_id_is_metadata_only_and_existing_record_is_untouched() -> (
    None
):
    """A stage run never modifies a record written under parent_workflow_id."""
    parent_id = "parent-workflow-1"
    await record_workflow_outcome(
        workflow_id=parent_id,
        status="succeeded",
        started_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        finished_at=datetime(2026, 12, 1, 10, 5, tzinfo=UTC),
        metadata={"stage": "local", "marker": "original"},
    )
    before = kv_store.get(f"workflow-results/{parent_id}/")
    assert before is not None

    manager = _FakePoolManager()
    result = await workflow_run_stage(
        "pax-then-local",
        "local",
        "stage pilot",
        pool_manager=manager,
        parent_workflow_id=parent_id,
    )

    assert result["status"] == "succeeded"
    assert result["workflow_id"] != parent_id
    assert kv_store.get(f"workflow-results/{parent_id}/") == before
    assert _recorded_keys() == sorted(
        [
            f"workflow-results/{parent_id}/",
            f"workflow-results/{result['workflow_id']}/",
        ]
    )
    outcome = await workflow_get_outcome(result["workflow_id"])
    assert isinstance(outcome, WorkflowOutcome)
    assert outcome.metadata["parent_workflow_id"] == parent_id


@pytest.mark.asyncio
async def test_invalid_parent_workflow_id_is_rejected_without_dispatch() -> None:
    manager = _FakePoolManager()

    result = await workflow_run_stage(
        "pax-then-local",
        "local",
        "stage pilot",
        pool_manager=manager,
        parent_workflow_id="../../etc/passwd",
    )

    assert result["status"] == "error"
    assert result["error_code"] == "invalid_parent_workflow_id"
    assert manager.list_calls == 0
    assert manager.route_calls == []
    assert _recorded_keys() == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("workflow", "stage", "text", "error_code"),
    [
        ("not-a-workflow", "local", "text", "unknown_workflow"),
        ("pax-then-local", "not-a-stage", "text", "unknown_stage"),
        ("pax-then-local", "local", "   ", "blank_input"),
        ("pax-then-local", "pax", "", "blank_input"),
    ],
)
async def test_validation_errors_dispatch_nothing(
    workflow: str, stage: str, text: str, error_code: str
) -> None:
    manager = _FakePoolManager()

    result = await workflow_run_stage(workflow, stage, text, pool_manager=manager)

    assert result["status"] == "error"
    assert result["error_code"] == error_code
    assert "available_stages" in result
    assert manager.list_calls == 0
    assert manager.route_calls == []
    assert _recorded_keys() == []


@pytest.mark.asyncio
async def test_no_matching_pool_names_stage_pool_type_worker_type_and_dispatches_nothing() -> (
    None
):
    manager = _FakePoolManager(
        pools=[
            {
                "pool_id": "pool-shepherd",
                "pool_type": "mahavishnu",
                "worker_type": "terminal-shepherd",
                "status": "running",
                "workers": 1,
            },
            {
                "pool_type": "mahavishnu",
                "worker_type": "terminal-pax",
                "status": "running",
                "workers": 1,
            },
        ]
    )

    result = await workflow_run_stage(
        "pax-then-local", "pax", "hello pax", pool_manager=manager
    )

    assert result["status"] == "error"
    assert result["error_code"] == "no_matching_pool"
    assert result["stage"] == "pax"
    assert result["pool_type"] == "mahavishnu"
    assert result["worker_type"] == "terminal-pax"
    assert "pax" in result["error"]
    assert "mahavishnu" in result["error"]
    assert "terminal-pax" in result["error"]
    assert manager.route_calls == []
    assert _recorded_keys() == []


@pytest.mark.asyncio
async def test_missing_pool_manager_is_a_structured_error_without_dispatch() -> None:
    result = await workflow_run_stage(
        "pax-then-local", "local", "stage pilot", pool_manager=None
    )

    assert result["status"] == "error"
    assert result["error_code"] == "pool_manager_unavailable"
    assert "local" in result["error"]
    assert "mahavishnu" in result["error"]
    assert "terminal-shepherd" in result["error"]
    assert _recorded_keys() == []


@pytest.mark.asyncio
async def test_pool_listing_failure_is_a_structured_error_without_dispatch() -> None:
    manager = _FakePoolManager(list_error=RuntimeError("registry offline"))

    result = await workflow_run_stage(
        "pax-then-local", "local", "stage pilot", pool_manager=manager
    )

    assert result["status"] == "error"
    assert result["error_code"] == "pool_lookup_failed"
    assert "local" in result["error"]
    assert "mahavishnu" in result["error"]
    assert "terminal-shepherd" in result["error"]
    assert "registry offline" in result["error"]
    assert manager.route_calls == []
    assert _recorded_keys() == []


@pytest.mark.asyncio
async def test_pool_non_completed_status_records_failed_outcome() -> None:
    manager = _FakePoolManager(
        result={
            "status": "failed",
            "output": "partial output",
            "exit_code": 2,
            "error": "worker died",
        }
    )

    result = await workflow_run_stage(
        "pax-then-local", "local", "stage pilot", pool_manager=manager
    )

    assert result["status"] == "failed"
    assert result["output"] == "partial output"
    assert "failed" in result["error"]
    assert "local" in result["error"]
    assert "mahavishnu" in result["error"]
    assert "terminal-shepherd" in result["error"]
    assert len(manager.route_calls) == 1
    outcome = await workflow_get_outcome(result["workflow_id"])
    assert isinstance(outcome, WorkflowOutcome)
    assert outcome.status == "failed"
    assert outcome.metadata["pool_status"] == "failed"
    assert outcome.metadata["exit_code"] == 2
    assert outcome.metadata["pool_error"] == "worker died"
    assert outcome.metadata["output_preview"] == "partial output"


@pytest.mark.asyncio
async def test_dispatch_exception_records_failed_outcome_without_fallback() -> None:
    manager = _FakePoolManager(dispatch_error=RuntimeError("pool unreachable"))

    result = await workflow_run_stage(
        "pax-then-local", "pax", "hello pax", pool_manager=manager
    )

    assert result["status"] == "failed"
    assert result["output"] == ""
    assert "pool unreachable" in result["error"]
    assert "pax" in result["error"]
    assert "mahavishnu" in result["error"]
    assert "terminal-pax" in result["error"]
    assert len(manager.route_calls) == 1
    assert manager.route_calls[0]["pool_affinity"] == "pool-pax"
    outcome = await workflow_get_outcome(result["workflow_id"])
    assert isinstance(outcome, WorkflowOutcome)
    assert outcome.status == "failed"
    assert outcome.metadata["pool_error"] == "pool unreachable"
    assert "pool_status" not in outcome.metadata


@pytest.mark.asyncio
async def test_non_dict_dispatch_result_records_failed_outcome() -> None:
    manager = _FakePoolManager(result=["unexpected"])

    result = await workflow_run_stage(
        "pax-then-local", "local", "stage pilot", pool_manager=manager
    )

    assert result["status"] == "failed"
    assert result["output"] == ""
    assert "route_task returned list, expected dict" in result["error"]
    outcome = await workflow_get_outcome(result["workflow_id"])
    assert isinstance(outcome, WorkflowOutcome)
    assert outcome.status == "failed"
    assert outcome.metadata["pool_error"] == ("route_task returned list, expected dict")


@pytest.mark.asyncio
async def test_output_and_input_are_capped_in_response_and_metadata() -> None:
    long_output = "x" * 900
    long_input = "y" * 900
    manager = _FakePoolManager(
        result={"status": "completed", "output": long_output, "exit_code": 0}
    )

    result = await workflow_run_stage(
        "pax-then-local", "local", long_input, pool_manager=manager
    )

    assert result["output"] == "x" * 500
    assert result["output_truncated"] is True
    assert result["input_preview"] == "y" * 500
    assert result["input_truncated"] is True
    assert manager.route_calls[0]["task"]["command"] == f"echo {long_input}"
    outcome = await workflow_get_outcome(result["workflow_id"])
    assert isinstance(outcome, WorkflowOutcome)
    assert outcome.metadata["output_preview"] == "x" * 500
    assert outcome.metadata["input_preview"] == "y" * 500


@pytest.mark.asyncio
async def test_healthy_pool_is_preferred_over_degraded_and_zero_worker_siblings() -> (
    None
):
    manager = _FakePoolManager(
        pools=[
            {
                "pool_id": "pool-degraded",
                "pool_type": "mahavishnu",
                "worker_type": "terminal-shepherd",
                "status": "degraded",
                "workers": 2,
            },
            {
                "pool_id": "pool-empty",
                "pool_type": "mahavishnu",
                "worker_type": "terminal-shepherd",
                "status": "running",
                "workers": 0,
            },
            {
                "pool_id": "pool-live",
                "pool_type": "mahavishnu",
                "worker_type": "terminal-shepherd",
                "status": "running",
                "workers": 1,
            },
        ]
    )

    result = await workflow_run_stage(
        "pax-then-local", "local", "stage pilot", pool_manager=manager
    )

    assert result["status"] == "succeeded"
    assert result["pool_id"] == "pool-live"
    assert manager.route_calls[0]["pool_affinity"] == "pool-live"


@pytest.mark.asyncio
async def test_only_unhealthy_matching_pools_return_structured_error() -> None:
    manager = _FakePoolManager(
        pools=[
            {
                "pool_id": "pool-degraded",
                "pool_type": "mahavishnu",
                "worker_type": "terminal-shepherd",
                "status": "degraded",
                "workers": 2,
            },
            {
                "pool_id": "pool-empty",
                "pool_type": "mahavishnu",
                "worker_type": "terminal-shepherd",
                "status": "running",
                "workers": 0,
            },
        ]
    )

    result = await workflow_run_stage(
        "pax-then-local", "local", "stage pilot", pool_manager=manager
    )

    assert result["status"] == "error"
    assert result["error_code"] == "no_healthy_pool"
    assert "pool-degraded" in result["error"]
    assert "pool-empty" in result["error"]
    assert manager.route_calls == []
    assert _recorded_keys() == []


@pytest.mark.asyncio
async def test_policy_allows_only_named_pools_and_filters_candidates() -> None:
    manager = _FakePoolManager(
        pools=[
            {
                "pool_id": "pool-disallowed",
                "pool_type": "mahavishnu",
                "worker_type": "terminal-shepherd",
                "status": "running",
                "workers": 1,
            },
            {
                "pool_id": "pool-allowed",
                "pool_type": "mahavishnu",
                "worker_type": "terminal-shepherd",
                "status": "running",
                "workers": 1,
            },
        ],
        allowed_pools={"pool-allowed"},
        result={"status": "completed", "output": "ok", "exit_code": 0},
    )

    result = await workflow_run_stage(
        "pax-then-local", "local", "stage pilot", pool_manager=manager
    )

    assert result["status"] == "succeeded"
    assert result["pool_id"] == "pool-allowed"
    assert manager.route_calls[0]["pool_affinity"] == "pool-allowed"
    assert manager.policy_calls == ["pool-disallowed", "pool-allowed"]


@pytest.mark.asyncio
async def test_disallowed_pool_returns_structured_error_without_dispatch() -> None:
    manager = _FakePoolManager(allowed_pools=set())

    result = await workflow_run_stage(
        "pax-then-local", "local", "stage pilot", pool_manager=manager
    )

    assert result["status"] == "error"
    assert result["error_code"] == "pool_not_allowed"
    assert "local" in result["error"]
    assert "pools.caller_pool_allowlist" in result["error"]
    assert "MAHAVISHNU_PEER_AFFINITY_ALLOWLIST" in result["error"]
    assert manager.route_calls == []
    assert _recorded_keys() == []


@pytest.mark.asyncio
async def test_pool_info_with_error_code_key_is_not_mistaken_for_error() -> None:
    manager = _FakePoolManager(
        pools=[
            {
                "pool_id": "pool-shepherd",
                "pool_type": "mahavishnu",
                "worker_type": "terminal-shepherd",
                "status": "running",
                "workers": 1,
                "error_code": "stale-status-field",
            }
        ]
    )

    result = await workflow_run_stage(
        "pax-then-local", "local", "stage pilot", pool_manager=manager
    )

    assert result["status"] == "succeeded"
    assert len(manager.route_calls) == 1


@pytest.mark.asyncio
async def test_run_stage_requires_execute_workflow_permission() -> None:
    manager = _FakePoolManager()
    rbac = _FakeRBAC(allow=False)
    mcp = FastMCP(name="test-workflow-run-stage-rbac")
    register_workflow_tools(mcp, rbac_manager=rbac, pool_manager=manager)
    run_tool = next(
        tool
        for tool in await mcp.list_tools()
        if tool.name == "mahavishnu_workflow_run_stage"
    )

    denied = await run_tool.fn(
        workflow="pax-then-local",
        stage="local",
        input="stage pilot",
        user_id="intruder",
    )

    assert denied["status"] == "error"
    assert denied["error_code"] == "PERMISSION_DENIED"
    assert rbac.calls
    assert rbac.calls[0][2] == Permission.EXECUTE_WORKFLOW
    assert manager.route_calls == []
    assert _recorded_keys() == []


@pytest.mark.asyncio
async def test_run_stage_denies_without_configured_rbac() -> None:
    manager = _FakePoolManager()
    mcp = FastMCP(name="test-workflow-run-stage-no-rbac")
    register_workflow_tools(mcp, pool_manager=manager)
    run_tool = next(
        tool
        for tool in await mcp.list_tools()
        if tool.name == "mahavishnu_workflow_run_stage"
    )

    denied = await run_tool.fn(
        workflow="pax-then-local",
        stage="local",
        input="stage pilot",
        user_id="operator-1",
    )

    assert denied["status"] == "error"
    assert denied["error_code"] == "AUTH_NOT_CONFIGURED"
    assert manager.route_calls == []
    assert _recorded_keys() == []


@pytest.mark.asyncio
async def test_run_stage_requires_user_id() -> None:
    manager = _FakePoolManager()
    rbac = _FakeRBAC()
    mcp = FastMCP(name="test-workflow-run-stage-no-user")
    register_workflow_tools(mcp, rbac_manager=rbac, pool_manager=manager)
    run_tool = next(
        tool
        for tool in await mcp.list_tools()
        if tool.name == "mahavishnu_workflow_run_stage"
    )

    denied = await run_tool.fn(
        workflow="pax-then-local", stage="local", input="stage pilot"
    )

    assert denied["status"] == "error"
    assert denied["error_code"] == "AUTH_REQUIRED"
    assert manager.route_calls == []
    assert _recorded_keys() == []


@pytest.mark.asyncio
async def test_pool_manager_provider_resolves_late_initialized_manager() -> None:
    holder: dict[str, Any] = {"manager": None}
    manager = _FakePoolManager()
    rbac = _FakeRBAC()
    mcp = FastMCP(name="test-workflow-run-stage-provider")
    register_workflow_tools(
        mcp,
        rbac_manager=rbac,
        pool_manager_provider=lambda: holder["manager"],
    )
    run_tool = next(
        tool
        for tool in await mcp.list_tools()
        if tool.name == "mahavishnu_workflow_run_stage"
    )

    unavailable = await run_tool.fn(
        workflow="pax-then-local",
        stage="local",
        input="stage pilot",
        user_id="operator-1",
    )
    assert unavailable["status"] == "error"
    assert unavailable["error_code"] == "pool_manager_unavailable"

    holder["manager"] = manager
    result = await run_tool.fn(
        workflow="pax-then-local",
        stage="local",
        input="stage pilot",
        user_id="operator-1",
    )
    assert result["status"] == "succeeded"
    assert len(manager.route_calls) == 1


class _StaticPool:
    """A registered pool whose live status probe must not be called."""

    def __init__(self, config: PoolConfig, *, status: PoolStatus) -> None:
        self.config = config
        self._status = status
        self._workers = {"worker-1": object()}
        self.status_calls = 0

    @property
    def supports_working_directory(self) -> bool:
        return False

    async def status(self) -> PoolStatus:
        self.status_calls += 1
        raise AssertionError("live status probe should not run")


def _manager_with_static_pool() -> tuple[PoolManager, _StaticPool]:
    manager = PoolManager(terminal_manager=MagicMock(), message_bus=MessageBus())
    config = PoolConfig(
        name="stage-pilot-local",
        pool_type="mahavishnu",
        worker_type="terminal-shepherd",
    )
    pool = _StaticPool(config, status=PoolStatus.RUNNING)
    manager._pools["pool-real"] = cast("BasePool", pool)
    manager._pools_by_name[config.name] = "pool-real"
    manager._pool_worker_counts["pool-real"] = 1
    return manager, pool


def test_pool_manager_static_registration_listing_skips_live_probe() -> None:
    manager, pool = _manager_with_static_pool()

    rows = manager.list_pool_registrations()

    assert pool.status_calls == 0
    assert rows == [
        {
            "pool_id": "pool-real",
            "pool_type": "mahavishnu",
            "name": "stage-pilot-local",
            "status": "running",
            "workers": 1,
            "min_workers": 1,
            "max_workers": 10,
            "supports_working_directory": False,
            "one_shot": False,
            "worker_type": "terminal-shepherd",
        }
    ]


def test_pool_manager_pin_policy_follows_operator_allowlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, _pool = _manager_with_static_pool()
    monkeypatch.setenv("MAHAVISHNU_PEER_AFFINITY_ALLOWLIST", "")
    assert manager.is_pool_pinnable("pool-real") is False

    monkeypatch.setenv("MAHAVISHNU_PEER_AFFINITY_ALLOWLIST", "stage-pilot-local")
    assert manager.is_pool_pinnable("pool-real") is True
    assert manager.is_pool_pinnable("pool-other") is False

    monkeypatch.setenv("MAHAVISHNU_PEER_AFFINITY_ALLOWLIST", "*")
    assert manager.is_pool_pinnable("pool-real") is True
    assert manager.is_pool_pinnable("pool-unregistered") is False
