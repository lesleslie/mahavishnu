"""Unit tests for the pool-dispatch workflow record and monitor surfacing."""

from __future__ import annotations

import hashlib
import re
from typing import Any
from unittest.mock import MagicMock

import pytest

from mahavishnu.core import substrate
from mahavishnu.core.kv_store import kv_store
from mahavishnu.core.status import PoolStatus
from mahavishnu.core.workflow import pool_dispatch
from mahavishnu.core.workflow.id_guard import validate_workflow_id
from mahavishnu.core.workflow.pool_dispatch import (
    POOL_DISPATCH_NAMESPACE,
    POOL_DISPATCH_RECORD_TTL_SECONDS,
    list_pool_dispatch_records,
    mint_pool_workflow_id,
    pool_dispatch_key,
    prompt_summary,
    record_pool_dispatch_rejected,
    record_pool_dispatch_result,
    write_pool_dispatch_record,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clean_store():
    kv_store.clear()
    yield
    kv_store.clear()


class TestMintedWorkflowId:
    def test_shape_is_pattern_safe_for_both_repos(self) -> None:
        workflow_id = mint_pool_workflow_id()

        assert re.fullmatch(r"wf_[0-9a-f]{8}_pool_dispatch", workflow_id)
        assert validate_workflow_id(workflow_id)
        assert workflow_id not in {".", ".."}

    def test_each_mint_is_unique(self) -> None:
        assert mint_pool_workflow_id() != mint_pool_workflow_id()


class TestPromptSummary:
    def test_summary_never_contains_the_prompt(self) -> None:
        prompt = "SECRET-PROMPT-BODY"

        summary = prompt_summary(
            prompt, task_class="code_generation", caller_kind="claude_code"
        )

        assert summary == {
            "prompt_length": len(prompt),
            "prompt_digest": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            "task_class": "code_generation",
            "caller_kind": "claude_code",
        }
        assert prompt not in str(summary)


class TestWriteValidation:
    def test_invalid_workflow_id_is_refused_before_the_substrate_write(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[tuple[Any, ...]] = []
        monkeypatch.setattr(
            pool_dispatch.substrate,
            "put",
            lambda *args, **kwargs: calls.append((args, kwargs)) or True,
        )

        written = write_pool_dispatch_record("../../etc/passwd", {"status": "x"})

        assert written is False
        assert calls == []

    def test_valid_record_is_written_with_a_ttl_under_the_namespace(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[tuple[Any, ...]] = []

        def _put(key: str, value: Any, ttl: int | None = None) -> bool:
            calls.append((key, value, ttl))
            return True

        monkeypatch.setattr(pool_dispatch.substrate, "put", _put)

        written = write_pool_dispatch_record(
            "wf_abcdef12_pool_dispatch", {"status": "x"}
        )

        assert written is True
        assert len(calls) == 1
        key, value, ttl = calls[0]
        assert key == pool_dispatch_key("wf_abcdef12_pool_dispatch")
        assert key.startswith(POOL_DISPATCH_NAMESPACE)
        assert value["workflow_id"] == "wf_abcdef12_pool_dispatch"
        assert ttl == POOL_DISPATCH_RECORD_TTL_SECONDS


class TestRecordShapes:
    @pytest.mark.asyncio
    async def test_rejected_status_is_terminal_and_writes_no_record(self) -> None:
        workflow_id = mint_pool_workflow_id()
        summary = prompt_summary(
            "p", task_class="pool_dispatch", caller_kind="claude_code"
        )

        assert record_pool_dispatch_rejected(
            workflow_id, reason="rate_limited", summary=summary
        )

        # Rejections write no substrate/state record.
        assert kv_store.get(pool_dispatch_key(workflow_id)) is None
        record = await pool_dispatch.read_pool_dispatch_record(workflow_id)
        assert record is not None
        assert record["status"] == "rejected"
        assert record["reason"] == "rate_limited"

    def test_completed_result_populates_results_and_terminal_status(self) -> None:
        workflow_id = mint_pool_workflow_id()
        summary = prompt_summary(
            "p", task_class="pool_dispatch", caller_kind="claude_code"
        )

        assert record_pool_dispatch_result(
            workflow_id,
            {
                "status": "completed",
                "pool_id": "pool_a",
                "output": "SECRET-OUTPUT",
                "exit_code": 0,
            },
            summary=summary,
            repos=["/repo/a"],
            created_at="2026-12-25T00:00:00+00:00",
            execution_time_seconds=1.25,
        )

        record = list_pool_dispatch_records()[0]
        assert record["status"] == "completed"
        assert record["task"]["type"] == "pool_dispatch"
        assert record["repos"] == ["/repo/a"]
        assert record["results"] == [
            {
                "pool_id": "pool_a",
                "status": "completed",
                "exit_code": 0,
            }
        ]
        assert record["pool_id"] == "pool_a"
        assert "SECRET-OUTPUT" not in str(record)

    def test_failed_result_records_an_error(self) -> None:
        workflow_id = mint_pool_workflow_id()
        summary = prompt_summary(
            "p", task_class="pool_dispatch", caller_kind="claude_code"
        )

        record_pool_dispatch_result(
            workflow_id,
            {"status": "failed", "pool_id": "pool_a", "error": "boom"},
            summary=summary,
            repos=["/repo/a"],
            created_at="2026-12-25T00:00:00+00:00",
            execution_time_seconds=0.5,
        )

        record = list_pool_dispatch_records()[0]
        assert record["status"] == "failed"
        assert record["errors"] == [{"error": "boom"}]


class TestSubstrateTtl:
    def test_substrate_put_forwards_ttl(self) -> None:
        assert substrate.put("k", {"x": 1}, ttl=60)
        assert kv_store.get("k") is not None
        # The entry is present now; its deadline is recorded on the store.
        assert kv_store._expiry.get("k") is not None


class TestPoolMonitorSurfacesWorkflowId:
    @pytest.mark.asyncio
    async def test_aggregate_results_includes_recent_and_recorded_ids(self) -> None:
        from mahavishnu.pools.manager import PoolManager

        class _Pool:
            async def collect_memory(self) -> list[Any]:
                return []

            async def status(self) -> PoolStatus:
                return PoolStatus.RUNNING

        manager = PoolManager(terminal_manager=MagicMock())
        manager._pools["pool_a"] = _Pool()  # ty: ignore[invalid-assignment]
        manager._remember_dispatch(
            "pool_a",
            "wf_recent1_pool_dispatch",
            {"status": "completed"},
        )
        write_pool_dispatch_record(
            "wf_record1_pool_dispatch",
            {"status": "completed", "pool_id": "pool_a"},
        )

        aggregated = await manager.aggregate_results()

        row = aggregated["pool_a"]
        assert "wf_recent1_pool_dispatch" in row["workflow_ids"]
        assert "wf_record1_pool_dispatch" in row["workflow_ids"]
        assert row["workflow_id"] in row["workflow_ids"]
        assert any(
            entry["workflow_id"] == "wf_recent1_pool_dispatch"
            for entry in row["dispatches"]
        )

    @pytest.mark.asyncio
    async def test_aggregate_results_without_dispatches_has_empty_lists(self) -> None:
        from mahavishnu.pools.manager import PoolManager

        class _Pool:
            async def collect_memory(self) -> list[Any]:
                return []

            async def status(self) -> PoolStatus:
                return PoolStatus.RUNNING

        manager = PoolManager(terminal_manager=MagicMock())
        manager._pools["pool_a"] = _Pool()  # ty: ignore[invalid-assignment]

        aggregated = await manager.aggregate_results()

        assert aggregated["pool_a"]["workflow_ids"] == []
        assert aggregated["pool_a"]["dispatches"] == []
        assert "workflow_id" not in aggregated["pool_a"]


def test_pool_dispatch_namespace_is_registered_against_view_permission() -> None:
    from mahavishnu.core.permissions import Permission
    from mahavishnu.mcp.tools.kv_tools import _owning_permission

    assert (
        _owning_permission("pool-dispatch/v1/wf_abc_pool_dispatch/")
        is Permission.VIEW_WORKFLOW_STATUS
    )
    assert _owning_permission("workflow/v1/exec-1") is Permission.VIEW_WORKFLOW_STATUS
