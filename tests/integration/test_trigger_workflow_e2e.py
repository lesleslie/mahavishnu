"""End-to-end trigger_workflow checks for newly reachable adapters.

Exercises the MCP tool surface, the envelope projection, and the real
``workflow_execution`` path resolving the named adapter from ``app.adapters``
for ``worker`` and ``hatchet``. The external CLI/Hatchet services are stubbed
at the adapter boundary; no network or external process is needed.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from mahavishnu.core import workflow_execution
from mahavishnu.core.config import MahavishnuSettings
from mahavishnu.core.metrics_schema import AdapterType
from mahavishnu.mcp.server_core import FastMCPServer


class _StubAdapter:
    def __init__(self, adapter_type: AdapterType) -> None:
        self._adapter_type = adapter_type
        self.name = adapter_type.value
        self.calls: list[dict[str, Any]] = []

    @property
    def adapter_type(self) -> AdapterType:
        return self._adapter_type

    async def execute(self, task: dict[str, Any], repos: list[str]) -> dict[str, Any]:
        self.calls.append(task)
        return {
            "status": "completed",
            "adapter": self.name,
            "repos": list(repos),
            "prompt": task.get("prompt"),
        }


class _DirectCircuitBreaker:
    async def call(self, func: Any, *args: Any, **kwargs: Any) -> Any:
        return await func(*args, **kwargs)

    def record_failure(self) -> None:
        return None


class _RecordingStateManager:
    def __init__(self) -> None:
        self.results: list[dict[str, Any]] = []
        self.updates: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> dict[str, Any]:
        return {"workflow_id": kwargs["workflow_id"], "status": "pending"}

    async def update(self, **kwargs: Any) -> None:
        self.updates.append(kwargs)

    async def add_result(
        self,
        workflow_id: str,
        result: dict[str, Any],
        progress_total: int | None = None,
        persist: bool = True,
    ) -> int:
        self.results.append(result)
        return len(self.results)

    async def get_completed_count(self, workflow_id: str) -> int:
        return len(self.results)

    async def update_progress(
        self,
        workflow_id: str,
        completed: int,
        total: int,
        persist: bool = True,
    ) -> None:
        return None

    async def persist_state(self) -> None:
        return None


class _WorkflowApp:
    def __init__(self, repo: str, adapters: dict[str, _StubAdapter]) -> None:
        self._repo = repo
        self.config = MahavishnuSettings(
            server_name="Trigger E2E",
            observability_enabled=False,
            terminal_enabled=False,
            pools={"enabled": False},
            workers={"enabled": False},
            otel_storage={"enabled": False},
            qc={"enabled": False},
            session={"enabled": False},
            allowed_repo_paths=[repo],
        )
        self.adapters = adapters
        self.workflow_state_manager = _RecordingStateManager()
        self.active_workflows: set[str] = set()
        self.opensearch_integration = MagicMock()
        self.opensearch_integration.log_workflow_start = AsyncMock()
        self.opensearch_integration.log_workflow_completion = AsyncMock()
        self.opensearch_integration.log_error = AsyncMock()
        self.observability = None
        self.semaphore = asyncio.Semaphore(2)
        self.circuit_breaker = _DirectCircuitBreaker()
        self.rbac_manager = MagicMock()
        self._persist_workflow_start = MagicMock()
        self._persist_workflow_end = MagicMock()

    def get_repos(
        self, tag: str | None = None, user_id: str | None = None
    ) -> list[str]:
        return [self._repo]

    def _update_workflow_runtime_gauges(self) -> None:
        return None

    async def _prepare_execution(
        self,
        adapter_name: str,
        task: dict[str, Any],
        repos: list[str] | None,
        user_id: str | None,
    ) -> tuple[Any, list[str]]:
        return await workflow_execution.prepare_execution(
            self, adapter_name, task, repos, user_id
        )

    async def execute_workflow_parallel(
        self,
        task: dict[str, Any],
        adapter_name: str,
        repos: list[str] | None = None,
        progress_callback: Any = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        return await workflow_execution.execute_workflow_parallel(
            self, task, adapter_name, repos, progress_callback, user_id
        )


def _unwrap_tool_result(result: Any) -> dict[str, Any]:
    payload = getattr(result, "structured_content", None)
    if payload is None:
        content = getattr(result, "content", None)
        if content:
            text = getattr(content[0], "text", "")
            payload = json.loads(text)
    if isinstance(payload, dict) and set(payload) == {"result"}:
        payload = payload["result"]
    assert isinstance(payload, dict)
    return payload


@pytest.mark.req(["REQ-C01"])
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("adapter_name", "adapter_type"),
    [
        ("worker", AdapterType.WORKER),
        ("hatchet", AdapterType.HATCHET),
    ],
)
async def test_trigger_workflow_resolves_newly_reachable_adapter(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    adapter_name: str,
    adapter_type: AdapterType,
) -> None:
    monkeypatch.setattr(
        workflow_execution, "_workflow_outcome_v1_enabled", lambda: False
    )
    adapter = _StubAdapter(adapter_type)
    app = _WorkflowApp(str(tmp_path), {adapter_name: adapter})
    server = FastMCPServer(app=app)

    raw_result = await server.server.call_tool(
        "mahavishnu_trigger_workflow",
        {
            "adapter": adapter_name,
            "task_type": "code_sweep",
            "params": {"prompt": "inspect the repo"},
            "repos": [str(tmp_path)],
        },
    )
    result = _unwrap_tool_result(raw_result)

    assert result["status"] == "completed"
    assert result["terminal_state"] == "completed"
    assert result["workflow_id"].startswith("wf_")
    assert result["adapter"] == adapter_name
    assert result["execution_id"] == result["workflow_id"]
    assert result["session_id"]
    assert result["exit_code"] is None
    assert "result" not in result
    assert result["repos_processed"] == 1
    assert result["successful_repos"] == 1
    assert result["failed_repos"] == 0
    assert not result["errors"]
    assert result["payload"]["results"][0]["adapter"] == adapter_name
    assert len(adapter.calls) == 1
    assert adapter.calls[0]["type"] == "code_sweep"
    assert app.workflow_state_manager.results[0]["adapter"] == adapter_name
