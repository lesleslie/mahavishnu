"""End-to-end tests for the on-demand workflow stage tool.

The audit in ``scripts/audit_mcp_tool_e2e.py`` requires this file for
``mahavishnu_workflow_run_stage``. The first test wires the registered
MCP tools onto a real :class:`~mahavishnu.pools.manager.PoolManager`
and real process-local KV store; only the pool's worker execution is a
documented fake (the same pattern as
``tests/integration/test_pool_route_progress_e2e.py``), so the pin,
single dispatch, payload, record write and read-back are exercised for
real.

The second test attempts a genuinely live local ``terminal-shepherd``
dispatch. The current Shepherd backend reports its shell command as
completed but publishes ``output=None`` (it exposes no stdout channel),
so the live test skips with that reason when output is empty rather
than passing an empty-output e2e. The plan progress note records this
limitation.
"""

from __future__ import annotations

import asyncio
import importlib.util
import shutil
import subprocess
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

from fastmcp import FastMCP
import pytest

from mahavishnu.core.kv_store import kv_store
from mahavishnu.core.models.persistence import WorkflowOutcome
from mahavishnu.core.workflow.stages import STAGE_TASK_TIMEOUT_SECONDS
from mahavishnu.mcp.protocols.message_bus import MessageBus
from mahavishnu.mcp.tools.workflow_tools import register_workflow_tools
from mahavishnu.pools import PoolConfig, PoolManager
from mahavishnu.pools.base import PoolStatus

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration


class _FakeRBAC:
    """Permissive RBAC stand-in for the e2e tools."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []

    async def check_permission(self, user_id: str, repo: str, permission: Any) -> bool:
        self.calls.append((user_id, repo, permission))
        return True


class _EchoPool:
    """A real-shape pool whose worker echoes the command it is handed."""

    def __init__(self, config: PoolConfig) -> None:
        self.pool_id = "pool-echo-local"
        self.config = config
        self._status = PoolStatus.RUNNING
        self._workers = {"worker-1": "worker-1"}
        self.tasks: list[dict[str, Any]] = []

    async def status(self) -> PoolStatus:
        return PoolStatus.RUNNING

    async def execute_task(self, task: dict[str, Any]) -> dict[str, Any]:
        self.tasks.append(task)
        command = task.get("command", "")
        output = command.removeprefix("echo ").strip("'")
        return {
            "pool_id": self.pool_id,
            "worker_id": "worker-1",
            "status": "completed",
            "output": f"{output}\n",
            "error": None,
            "exit_code": 0,
            "duration": 0.01,
        }


def _manager_with_echo_pool() -> tuple[PoolManager, _EchoPool]:
    manager = PoolManager(terminal_manager=MagicMock(), message_bus=MessageBus())
    config = PoolConfig(
        name="stage-pilot-local",
        pool_type="mahavishnu",
        worker_type="terminal-shepherd",
    )
    pool = _EchoPool(config)
    manager._pools[pool.pool_id] = pool
    manager._pools_by_name[config.name] = pool.pool_id
    manager._pool_worker_counts[pool.pool_id] = 1
    return manager, pool


def _init_workspace(workspace: Path) -> None:
    """Run ``sp init`` so the Shepherd workspace is usable."""
    subprocess.run(
        ["sp", "init", str(workspace)],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )


@pytest.mark.asyncio
async def test_local_stage_e2e_dispatches_and_reads_back_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stage run goes through PoolManager once and its record reads back."""
    monkeypatch.setenv("MAHAVISHNU_PEER_AFFINITY_ALLOWLIST", "stage-pilot-local")
    kv_store.clear()
    manager, pool = _manager_with_echo_pool()
    mcp = FastMCP(name="test-workflow-run-stage-e2e")
    register_workflow_tools(mcp, rbac_manager=_FakeRBAC(), pool_manager=manager)
    tools = {tool.name: tool for tool in await mcp.list_tools()}

    result = await tools["mahavishnu_workflow_run_stage"].fn(
        workflow="pax-then-local",
        stage="local",
        input="stage pilot",
        user_id="operator-1",
    )

    assert result["status"] == "succeeded"
    assert result["stage"] == "local"
    assert result["pool_id"] == pool.pool_id
    assert result["output"]
    assert "stage pilot" in result["output"]
    assert result["output_truncated"] is False
    assert pool.tasks == [
        {
            "command": "echo 'stage pilot'",
            "timeout": STAGE_TASK_TIMEOUT_SECONDS,
        }
    ]

    outcome = await tools["mahavishnu_workflow_get_outcome_tool"].fn(
        workflow_id=result["workflow_id"], user_id="operator-1"
    )
    assert isinstance(outcome, WorkflowOutcome)
    assert outcome.status == "succeeded"
    assert outcome.metadata["stage"] == "local"
    assert outcome.metadata["input_source"] == "explicit"
    assert outcome.metadata["trigger"] == "on_demand"
    assert outcome.metadata["worker_type"] == "terminal-shepherd"
    assert outcome.metadata["output_preview"]
    assert "stage pilot" in outcome.metadata["output_preview"]
    kv_store.clear()


@pytest.mark.asyncio
async def test_local_stage_live_shepherd_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Against a live Shepherd pool, dispatch local and read the record."""
    if importlib.util.find_spec("shepherd") is None:
        pytest.skip("shepherd-ai not installed; cannot run a live local pool")
    if shutil.which("sp") is None:
        pytest.skip("Shepherd CLI 'sp' not on PATH; cannot initialise a workspace")

    monkeypatch.setenv("MAHAVISHNU_PEER_AFFINITY_ALLOWLIST", "stage-pilot-live-local")
    kv_store.clear()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    await asyncio.to_thread(_init_workspace, workspace)

    manager = PoolManager(terminal_manager=MagicMock(), message_bus=MessageBus())
    config = PoolConfig(
        name="stage-pilot-live-local",
        pool_type="mahavishnu",
        min_workers=1,
        max_workers=1,
        worker_type="terminal-shepherd",
        writable_root=str(workspace),
    )
    mcp = FastMCP(name="test-workflow-run-stage-live-e2e")
    register_workflow_tools(mcp, rbac_manager=_FakeRBAC(), pool_manager=manager)
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    try:
        await manager.spawn_pool("mahavishnu", config)

        result = await tools["mahavishnu_workflow_run_stage"].fn(
            workflow="pax-then-local",
            stage="local",
            input="stage pilot",
            user_id="operator-1",
        )

        assert result["status"] == "succeeded"
        assert result["stage"] == "local"
        assert result["worker_type"] == "terminal-shepherd"

        outcome = await tools["mahavishnu_workflow_get_outcome_tool"].fn(
            workflow_id=result["workflow_id"], user_id="operator-1"
        )
        assert isinstance(outcome, WorkflowOutcome)
        assert outcome.status == "succeeded"
        assert outcome.metadata["stage"] == "local"
        assert outcome.metadata["input_source"] == "explicit"
        assert outcome.metadata["pool_status"] == "completed"

        if not result["output"]:
            pytest.skip(
                "terminal-shepherd reports the shell command completed but "
                "publishes output=None (no stdout channel), so a live local "
                "dispatch cannot satisfy the non-empty-output assertion; the "
                "documented-fake test above covers output and read-back."
            )
        assert "stage pilot" in result["output"]
    finally:
        await manager.close_all()
        kv_store.clear()
