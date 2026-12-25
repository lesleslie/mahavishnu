"""Tests for the WorkflowStore protocol and its file-backed implementation."""

from __future__ import annotations

import pytest

from mahavishnu.core.status import ExecutionLifecycle
from mahavishnu.core.workflow.state import StateManager
from mahavishnu.core.workflow.store import WorkflowStore


def test_state_manager_satisfies_workflow_store_protocol(tmp_path) -> None:
    manager = StateManager(state_dir=tmp_path / "workflow_state")

    assert isinstance(manager, WorkflowStore)
    for name in (
        "create",
        "update",
        "get",
        "list_workflows",
        "delete",
        "update_progress",
        "get_completed_count",
        "add_result",
        "add_error",
        "persist_state",
    ):
        assert hasattr(manager, name)


def test_max_records_must_be_positive(tmp_path) -> None:
    with pytest.raises(ValueError, match="max_records"):
        StateManager(state_dir=tmp_path / "workflow_state", max_records=0)


@pytest.mark.asyncio
async def test_add_result_folds_progress_into_one_mutation(tmp_path) -> None:
    manager = StateManager(state_dir=tmp_path / "workflow_state")
    await manager.create("wf1", {"type": "check"}, ["r1", "r2"])

    first = await manager.add_result(
        "wf1", {"repo": "r1"}, progress_total=2, persist=False
    )
    assert first == 1
    record = await manager.get("wf1")
    assert record is not None
    assert record["progress"] == 50
    assert len(record["results"]) == 1

    second = await manager.add_result("wf1", {"repo": "r2"}, progress_total=2)
    assert second == 2
    record = await manager.get("wf1")
    assert record is not None
    assert record["progress"] == 100
    assert [entry["repo"] for entry in record["results"]] == ["r1", "r2"]


@pytest.mark.asyncio
async def test_retention_evicts_oldest_terminal_first(tmp_path) -> None:
    state_dir = tmp_path / "workflow_state"
    manager = StateManager(state_dir=state_dir, max_records=2)
    await manager.create("w-active", {"type": "check"}, [])
    await manager.update("w-active", status=ExecutionLifecycle.RUNNING)
    await manager.create("w-old", {"type": "check"}, [])
    await manager.update("w-old", status=ExecutionLifecycle.COMPLETED)
    await manager.create("w-new", {"type": "check"}, [])
    await manager.update("w-new", status=ExecutionLifecycle.COMPLETED)

    ids = {record["workflow_id"] for record in await manager.list_workflows()}
    assert ids == {"w-active", "w-new"}

    reloaded = StateManager(state_dir=state_dir, max_records=2)
    persisted_ids = {
        record["workflow_id"] for record in await reloaded.list_workflows()
    }
    assert persisted_ids == {"w-active", "w-new"}


@pytest.mark.asyncio
async def test_retention_evicts_terminal_records_past_ttl(tmp_path) -> None:
    manager = StateManager(state_dir=tmp_path / "workflow_state", max_records=100)
    await manager.create("old-done", {}, [])
    await manager.update(
        "old-done",
        status=ExecutionLifecycle.COMPLETED,
        updated_at="2020-01-01T00:00:00+00:00",
    )
    assert await manager.get("old-done") is None

    await manager.create("old-running", {}, [])
    await manager.update(
        "old-running",
        status=ExecutionLifecycle.RUNNING,
        updated_at="2020-01-01T00:00:00+00:00",
    )
    assert await manager.get("old-running") is not None


@pytest.mark.asyncio
async def test_retention_bound_holds_when_all_records_are_active(tmp_path) -> None:
    manager = StateManager(state_dir=tmp_path / "workflow_state", max_records=2)
    for workflow_id in ("a", "b", "c"):
        await manager.create(workflow_id, {}, [])

    records = await manager.list_workflows()
    assert len(records) == 2
