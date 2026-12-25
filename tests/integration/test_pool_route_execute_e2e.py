"""End-to-end wiring for the pool lane's workflow identity (Phase 5).

Pins the observable contract of ``mahavishnu_pool_route_execute``:

* **every** return path carries a top-level ``workflow_id`` — including the
  ``invalid_selector``, ``duplicate``, gate-rejection, ``worktree_conflict``,
  timeout and failure paths;
* a dispatch rejected before it started resolves through
  ``mahavishnu_get_workflow_status`` to a terminal non-``not_found`` status;
* an accepted dispatch writes one ``pool-dispatch/v1/{workflow_id}/`` record
  whose fields ``get_workflow_status`` reports (``task_type=pool_dispatch``,
  results, repo count) and whose summary never contains the prompt verbatim;
* an idempotent duplicate returns the original workflow id at the top level.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mahavishnu.core.kv_store import kv_store
from mahavishnu.core.workflow.pool_dispatch import (
    POOL_DISPATCH_NAMESPACE,
    pool_dispatch_key,
)
from mahavishnu.core.worktree_options import WorktreeOptions
from mahavishnu.mcp.tools import pool_tools

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clean_store():
    kv_store.clear()
    yield
    kv_store.clear()


def _capture_pool_route_execute(pool_manager: Any, *, app: Any = None):
    """Capture the real registered ``mahavishnu_pool_route_execute`` callable."""
    captured: dict[str, Any] = {}

    def registering_decorator(func=None):
        if func is None:
            return lambda wrapped: registering_decorator(wrapped)
        captured[func.__name__] = func
        return func

    mcp = MagicMock()
    mcp.tool = registering_decorator
    pool_tools.register_pool_tools(mcp, pool_manager, app=app)
    return captured["mahavishnu_pool_route_execute"]


def _status_server():
    """A FastMCPServer whose state store never has the record (substrate path)."""
    from mahavishnu.core.config import MahavishnuSettings
    from mahavishnu.mcp.server_core import FastMCPServer

    app = MagicMock()
    app.config = MahavishnuSettings(
        server_name="pool-route-e2e",
        observability_enabled=False,
        terminal_enabled=False,
        pools={"enabled": False},
        workers={"enabled": False},
        otel_storage={"enabled": False},
    )
    app.workflow_state_manager = MagicMock()
    app.workflow_state_manager.get = AsyncMock(return_value=None)
    app.rbac_manager = MagicMock()
    app.rbac_manager.check_permission = AsyncMock(return_value=True)
    with patch("mahavishnu.mcp.server_core.get_auth_from_config"):
        return FastMCPServer(app=app)


async def _get_workflow_status(server: Any, workflow_id: str) -> dict[str, Any]:
    tool = await server.server.get_tool("mahavishnu_get_workflow_status")
    result = await tool.fn(workflow_id=workflow_id)
    if hasattr(result, "structured_content") and result.structured_content:
        return result.structured_content
    if hasattr(result, "content") and result.content:
        return json.loads(result.content[0].text)
    return result


class _Manager:
    def __init__(
        self, *, result: dict[str, Any] | None = None, error: Exception | None = None
    ):
        self.result = result or {"status": "completed", "pool_id": "pool_test_id"}
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def route_task(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return dict(self.result)


class TestEveryReturnPathCarriesWorkflowId:
    @pytest.mark.asyncio
    async def test_success(self) -> None:
        manager = _Manager()
        execute = _capture_pool_route_execute(manager)

        result = await execute(prompt="write a haiku")

        assert result["status"] == "completed"
        assert result["workflow_id"].startswith("wf_")
        assert result["workflow_id"].endswith("_pool_dispatch")
        assert manager.calls[0]["workflow_id"] == result["workflow_id"]

    @pytest.mark.asyncio
    async def test_invalid_selector(self) -> None:
        execute = _capture_pool_route_execute(_Manager())

        result = await execute(prompt="hi", pool_selector="not-a-selector")

        assert result["status"] == "invalid_selector"
        assert result["workflow_id"].startswith("wf_")

    @pytest.mark.asyncio
    async def test_rate_limited_gate_rejection(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        manager = _Manager()
        execute = _capture_pool_route_execute(manager)
        monkeypatch.setattr(
            pool_tools,
            "_acquire_concurrency_slot",
            AsyncMock(
                return_value=(
                    None,
                    {
                        "status": "rate_limited",
                        "retry_after_seconds": 1,
                        "limit": "task_category=code_generation",
                    },
                )
            ),
        )

        result = await execute(prompt="hi")

        assert result["status"] == "rate_limited"
        assert result["workflow_id"].startswith("wf_")
        assert manager.calls == []

    @pytest.mark.asyncio
    async def test_rate_limit_error_before_dispatch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core.errors import RateLimitError

        manager = _Manager()
        execute = _capture_pool_route_execute(manager)
        monkeypatch.setattr(
            pool_tools,
            "_acquire_concurrency_slot",
            AsyncMock(
                side_effect=RateLimitError(limit="caller_kind=x", retry_after_seconds=5)
            ),
        )

        result = await execute(prompt="hi")

        assert result["status"] == "rate_limited"
        assert result["workflow_id"].startswith("wf_")
        assert manager.calls == []

    @pytest.mark.asyncio
    async def test_worktree_conflict(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mahavishnu.core.errors import WorktreeLockedError

        manager = _Manager()
        execute = _capture_pool_route_execute(manager)
        wt_manager = MagicMock()
        wt_manager.create_worktree = AsyncMock(
            side_effect=WorktreeLockedError("locked")
        )
        monkeypatch.setattr(pool_tools, "_get_worktree_manager", lambda: wt_manager)
        monkeypatch.setattr(
            pool_tools,
            "_resolve_worktree_repo",
            AsyncMock(return_value=(Path("/tmp/test-repo"), pool_tools.REPO_ALLOWED)),
        )

        result = await execute(
            prompt="edit repo",
            worktree=WorktreeOptions(isolation="worktree"),
        )

        assert result["status"] == "worktree_conflict"
        assert result["workflow_id"].startswith("wf_")
        assert manager.calls == []

    @pytest.mark.asyncio
    async def test_dispatch_failure(self) -> None:
        execute = _capture_pool_route_execute(
            _Manager(error=RuntimeError("No pools available for routing"))
        )

        result = await execute(prompt="hi")

        assert result["status"] == "failed"
        assert result["workflow_id"].startswith("wf_")

    @pytest.mark.asyncio
    async def test_timeout(self) -> None:
        execute = _capture_pool_route_execute(_Manager(error=TimeoutError()))

        result = await execute(prompt="hi")

        assert result["status"] == "timeout"
        assert result["workflow_id"].startswith("wf_")

    @pytest.mark.asyncio
    async def test_idempotency_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        execute = _capture_pool_route_execute(_Manager())
        monkeypatch.setattr(
            pool_tools,
            "_lookup_idempotency",
            AsyncMock(
                return_value=(
                    None,
                    None,
                    None,
                    {"status": "error", "error": "idempotency store unavailable"},
                )
            ),
        )

        result = await execute(prompt="hi")

        assert result["status"] == "error"
        assert result["workflow_id"].startswith("wf_")

    @pytest.mark.asyncio
    async def test_duplicate_returns_original_id_at_top_level(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        original_id = "wf_original1_pool_dispatch"
        manager = _Manager()
        execute = _capture_pool_route_execute(manager)
        monkeypatch.setattr(
            pool_tools,
            "_lookup_idempotency",
            AsyncMock(
                return_value=(
                    None,
                    None,
                    None,
                    {
                        "status": "duplicate",
                        "result": {
                            "workflow_id": original_id,
                            "status": "completed",
                        },
                    },
                )
            ),
        )

        result = await execute(prompt="hi")

        assert result["status"] == "duplicate"
        assert result["workflow_id"] == original_id
        assert manager.calls == []
        from mahavishnu.core import substrate

        assert substrate.list_prefix(POOL_DISPATCH_NAMESPACE) == []


class TestRecordReadBackAndRedaction:
    @pytest.mark.asyncio
    async def test_accepted_dispatch_writes_record_get_workflow_status_reads(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompt = "SECRET-PROMPT-BODY repo contents and diff"
        manager = _Manager(
            result={
                "status": "completed",
                "pool_id": "pool_test_id",
                "worker_id": "worker_1",
                "exit_code": 0,
                "output": "worker output",
            }
        )
        execute = _capture_pool_route_execute(manager)
        result = await execute(prompt=prompt, caller_kind="claude_code")
        workflow_id = result["workflow_id"]

        stored = await _read_record(workflow_id)
        assert stored is not None
        assert stored["status"] == "completed"
        assert stored["task"]["type"] == "pool_dispatch"
        assert stored["task"]["prompt_length"] == len(prompt)
        assert (
            stored["task"]["prompt_digest"]
            == hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        )
        assert stored["task"]["task_class"]
        assert stored["task"]["caller_kind"] == "claude_code"
        assert stored["results"]
        assert prompt not in json.dumps(stored)
        assert "output" not in stored["results"][0]

        server = _status_server()
        status = await _get_workflow_status(server, workflow_id)
        assert status["status"] == "completed"
        assert status["task_type"] == "pool_dispatch"
        assert status["results_count"] == 1
        assert status["repos_processed"] == 1
        assert status["pool_id"] == "pool_test_id"

    @pytest.mark.asyncio
    async def test_rejected_dispatch_reads_as_rejected_not_not_found(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        execute = _capture_pool_route_execute(_Manager())
        result = await execute(prompt="hi", pool_selector="not-a-selector")

        server = _status_server()
        status = await _get_workflow_status(server, result["workflow_id"])

        assert status["status"] == "rejected"
        assert status["reason"] == "invalid_selector"
        assert status["task_type"] == "pool_dispatch"

    @pytest.mark.asyncio
    async def test_worktree_conflict_reads_as_rejected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core.errors import WorktreeLockedError

        execute = _capture_pool_route_execute(_Manager())
        wt_manager = MagicMock()
        wt_manager.create_worktree = AsyncMock(
            side_effect=WorktreeLockedError("locked")
        )
        monkeypatch.setattr(pool_tools, "_get_worktree_manager", lambda: wt_manager)
        monkeypatch.setattr(
            pool_tools,
            "_resolve_worktree_repo",
            AsyncMock(return_value=(Path("/tmp/test-repo"), pool_tools.REPO_ALLOWED)),
        )

        result = await execute(
            prompt="edit repo", worktree=WorktreeOptions(isolation="worktree")
        )

        server = _status_server()
        status = await _get_workflow_status(server, result["workflow_id"])

        assert status["status"] == "rejected"
        assert status["reason"] == "worktree_conflict"

    @pytest.mark.asyncio
    async def test_timeout_failure_reads_as_terminal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        execute = _capture_pool_route_execute(_Manager(error=TimeoutError()))
        result = await execute(prompt="hi")

        server = _status_server()
        status = await _get_workflow_status(server, result["workflow_id"])

        assert status["status"] == "timeout"
        assert status["task_type"] == "pool_dispatch"

    @pytest.mark.asyncio
    async def test_unknown_id_is_still_not_found(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        server = _status_server()

        status = await _get_workflow_status(server, "wf_missing_pool_dispatch")

        assert status["status"] == "not_found"


async def _read_record(workflow_id: str) -> dict[str, Any] | None:
    from mahavishnu.core import substrate

    payload = await substrate.get(pool_dispatch_key(workflow_id))
    return payload if isinstance(payload, dict) else None


class TestPoolRepositoryBoundary:
    @pytest.mark.asyncio
    async def test_named_repository_outside_allowed_roots_is_refused(
        self, tmp_path: Path
    ) -> None:
        from types import SimpleNamespace

        allowed = tmp_path / "projects"
        allowed.mkdir()
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        app = SimpleNamespace(
            config=SimpleNamespace(allowed_repo_paths=[str(allowed)]),
            rbac_manager=MagicMock(),
        )
        manager = _Manager()
        execute = _capture_pool_route_execute(manager, app=app)

        result = await execute(prompt=f"work\nRepository: {outside}/.git")

        assert result["status"] == "failed"
        assert "allowed_repo_paths" in result["error"]
        assert result["workflow_id"].startswith("wf_")
        assert manager.calls == []

    @pytest.mark.asyncio
    async def test_missing_execute_workflow_permission_is_refused(
        self, tmp_path: Path
    ) -> None:
        from types import SimpleNamespace

        from mahavishnu.core.permissions import Permission

        app = SimpleNamespace(
            config=SimpleNamespace(allowed_repo_paths=[str(tmp_path)]),
            rbac_manager=MagicMock(),
        )
        app.rbac_manager.check_permission = AsyncMock(return_value=False)
        manager = _Manager()
        execute = _capture_pool_route_execute(manager, app=app)

        result = await execute(
            prompt=f"work\nRepository: {tmp_path}/.git",
            user_id="alice",
        )

        assert result["status"] == "failed"
        assert "EXECUTE_WORKFLOW" in result["error"]
        assert manager.calls == []
        app.rbac_manager.check_permission.assert_awaited_once_with(
            "alice", str(tmp_path.resolve()), Permission.EXECUTE_WORKFLOW
        )

    @pytest.mark.asyncio
    async def test_repository_with_permission_is_dispatched(
        self, tmp_path: Path
    ) -> None:
        from types import SimpleNamespace

        app = SimpleNamespace(
            config=SimpleNamespace(allowed_repo_paths=[str(tmp_path)]),
            rbac_manager=MagicMock(),
        )
        app.rbac_manager.check_permission = AsyncMock(return_value=True)
        manager = _Manager()
        execute = _capture_pool_route_execute(manager, app=app)

        result = await execute(
            prompt=f"work\nRepository: {tmp_path}/.git",
            user_id="alice",
        )

        assert result["status"] == "completed"
        assert len(manager.calls) == 1
        assert manager.calls[0]["workflow_id"] == result["workflow_id"]
