"""Additional unit tests for core.task_router non-fallback paths."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import importlib
import json
import sys
import types
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mahavishnu.core.adapters.base import (
    AdapterCapabilities,
    AdapterType,
    OrchestratorAdapter,
)
from mahavishnu.core.errors import ConfigurationError
from mahavishnu.core.paths import get_state_path
from mahavishnu.core.status import WorkflowStatus
import mahavishnu.core.task_router as tr
from mahavishnu.core.workflow import state as workflow_state


class _AvailableAdapter(OrchestratorAdapter):
    def __init__(self, adapter_type: AdapterType, available: bool = True) -> None:
        self._adapter_type = adapter_type
        self._available = available
        self._caps = AdapterCapabilities(
            can_deploy_flows=True,
            can_monitor_execution=True,
            supports_batch_execution=True,
            supports_multi_agent=True,
        )

    async def initialize(self) -> None:
        return None

    @property
    def adapter_type(self) -> AdapterType:
        return self._adapter_type

    @property
    def name(self) -> str:
        return self._adapter_type.value

    @property
    def capabilities(self) -> AdapterCapabilities:
        return self._caps

    async def execute(
        self, task: dict[str, object], repos: list[str]
    ) -> dict[str, object]:
        return {"execution_id": "01" + "B" * 24}

    async def get_health(self) -> dict[str, object]:
        return {"status": "healthy"}

    async def is_available(self) -> bool:
        return self._available


class _NoHealthAdapter(_AvailableAdapter):
    async def get_health(
        self,
    ) -> dict[str, object]:  # pragma: no cover - intentionally shadowed
        raise RuntimeError("should not be called")


@pytest.mark.asyncio
async def test_adapter_manager_and_state_manager_basics(tmp_path) -> None:
    manager = tr.AdapterManager()
    adapter = _AvailableAdapter(AdapterType.PREFECT)
    await manager.register_adapter(AdapterType.PREFECT, adapter)

    assert manager.get_adapter(AdapterType.PREFECT) is adapter
    assert manager.get_adapter("prefect") is adapter
    assert manager.get_adapter("missing") is None

    manager.record_execution(AdapterType.PREFECT, success=True)
    manager.record_execution(AdapterType.PREFECT, success=False)
    stats = manager.get_statistics()["prefect"]
    assert stats["successes"] == 1
    assert stats["failures"] == 1
    assert stats["total_attempts"] == 2
    assert stats["success_rate"] == 0.5

    state_mgr = workflow_state.StateManager(state_dir=tmp_path / "workflow_state")
    created = await state_mgr.create("w1", {"task_type": "workflow"}, ["repo-a"])
    assert created["workflow_id"] == "w1"
    assert created["status"] == WorkflowStatus.PENDING.value

    await state_mgr.update("w1", status=WorkflowStatus.RUNNING.value, progress=10)
    current = await state_mgr.get("w1")
    assert current is not None
    assert current["status"] == WorkflowStatus.RUNNING.value
    assert current["progress"] == 10

    await state_mgr.create_workflow_state("w1", AdapterType.PREFECT, {"step": 1})
    await state_mgr.update_adapter_state("w1", AdapterType.AGNO, {"step": 2})
    state = await state_mgr.get_workflow_state("w1")
    assert state is not None
    assert state["workflow_id"] == "w1"
    assert "prefect" in state["adapter_states"]
    assert "agno" in state["adapter_states"]

    await state_mgr.add_result("w1", {"repo": "repo-a", "success": True})
    await state_mgr.add_error("w1", {"repo": "repo-b", "error": "boom"})
    assert await state_mgr.get_completed_count("w1") == 2

    listed = await state_mgr.list_workflows(limit=1)
    assert len(listed) == 1
    assert await state_mgr.get_workflow_state("missing") is None
    await state_mgr.delete("w1")
    assert await state_mgr.get("w1") is None


def test_state_manager_default_state_dir_is_absolute_state_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = get_state_path("workflow_state")
    monkeypatch.setattr(workflow_state.StateManager, "_load", lambda self: None)

    assert expected.is_absolute()
    assert expected == workflow_state.StateManager._DEFAULT_STATE_DIR
    assert workflow_state.StateManager()._state_dir == expected


def test_state_manager_migrates_legacy_cwd_state(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy_dir = tmp_path / "data" / "workflow_state"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "workflows.json").write_text(
        json.dumps({"legacy-wf": {"status": "failed", "task": {"id": "t1"}}}),
        encoding="utf-8",
    )
    new_dir = tmp_path / "state" / "workflow_state"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(workflow_state.StateManager, "_DEFAULT_STATE_DIR", new_dir)

    manager = workflow_state.StateManager()

    record = manager._workflows.get("legacy-wf")
    assert record is not None
    assert record["status"] == "failed"
    assert (new_dir / "workflows.json").is_file()
    migrated = workflow_state.StateManager()
    assert migrated._workflows["legacy-wf"]["status"] == "failed"


@pytest.mark.asyncio
async def test_state_manager_concurrent_writers_keep_all_records(tmp_path) -> None:
    state_dir = tmp_path / "workflow_state"
    first = workflow_state.StateManager(state_dir=state_dir)
    second = workflow_state.StateManager(state_dir=state_dir)

    await asyncio.gather(
        first.create("wf_first", {"task_type": "workflow"}, ["repo-a"]),
        second.create("wf_second", {"task_type": "workflow"}, ["repo-b"]),
    )

    reader = workflow_state.StateManager(state_dir=state_dir)
    ids = {record["id"] for record in await reader.list_workflows()}
    assert ids == {"wf_first", "wf_second"}


@pytest.mark.asyncio
async def test_state_manager_reloads_and_merges_external_updates(tmp_path) -> None:
    state_dir = tmp_path / "workflow_state"
    server = workflow_state.StateManager(state_dir=state_dir)
    cli = workflow_state.StateManager(state_dir=state_dir)

    await server.create("wf_a", {"adapter": "prefect"}, ["repo-a"])
    assert [record["id"] for record in await cli.list_workflows()] == ["wf_a"]

    await cli.update(
        "wf_a",
        status=WorkflowStatus.COMPLETED,
        healed_from_failure=True,
    )

    # The server reloads the CLI's completed status instead of re-healing it.
    loaded = await server.get("wf_a")
    assert loaded is not None
    assert loaded["status"] == WorkflowStatus.COMPLETED.value

    await server.create("wf_b", {"adapter": "agno"}, ["repo-b"])
    reader = workflow_state.StateManager(state_dir=state_dir)
    records = {record["id"]: record for record in await reader.list_workflows()}
    assert set(records) == {"wf_a", "wf_b"}
    assert records["wf_a"]["status"] == WorkflowStatus.COMPLETED.value


@pytest.mark.asyncio
async def test_state_manager_stale_update_keeps_concurrent_record(tmp_path) -> None:
    state_dir = tmp_path / "workflow_state"
    stale = workflow_state.StateManager(state_dir=state_dir)
    fresh = workflow_state.StateManager(state_dir=state_dir)

    await stale.create("wf_stale", {"id": "t1"}, ["repo-a"])
    await fresh.create("wf_fresh", {"id": "t2"}, ["repo-b"])
    await stale.update("wf_stale", status=WorkflowStatus.FAILED)

    reader = workflow_state.StateManager(state_dir=state_dir)
    ids = {record["id"] for record in await reader.list_workflows()}
    assert ids == {"wf_stale", "wf_fresh"}


@pytest.mark.asyncio
async def test_state_manager_persist_then_list_sees_external_record(tmp_path) -> None:
    state_dir = tmp_path / "workflow_state"
    stale = workflow_state.StateManager(state_dir=state_dir)
    writer = workflow_state.StateManager(state_dir=state_dir)
    await writer.create("wf_other", {"adapter": "prefect"}, ["repo-b"])

    await stale._persist_state()

    assert [record["id"] for record in await stale.list_workflows()] == ["wf_other"]


@pytest.mark.asyncio
async def test_state_manager_claim_for_heal_blocks_second_healer(tmp_path) -> None:
    state_dir = tmp_path / "workflow_state"
    first = workflow_state.StateManager(state_dir=state_dir)
    second = workflow_state.StateManager(state_dir=state_dir)
    await first.create("wf_claim", {"adapter": "prefect"}, ["repo-a"])
    assert await first.claim_for_heal("wf_claim") is None

    await first.update("wf_claim", status=WorkflowStatus.FAILED)
    token = await first.claim_for_heal("wf_claim")
    assert token is not None
    assert await second.claim_for_heal("wf_claim") is None

    assert await first.release_heal_claim("wf_claim", token) is True
    assert await second.claim_for_heal("wf_claim") is not None


@pytest.mark.asyncio
async def test_task_router_analyze_route_and_health_paths() -> None:
    manager = tr.AdapterManager()
    await manager.register_adapter(
        AdapterType.PREFECT, _AvailableAdapter(AdapterType.PREFECT, True)
    )
    await manager.register_adapter(
        AdapterType.AGNO, _AvailableAdapter(AdapterType.AGNO, True)
    )
    await manager.register_adapter(
        AdapterType.LLAMAINDEX, _AvailableAdapter(AdapterType.LLAMAINDEX, True)
    )
    router = tr.TaskRouter(
        adapter_registry=manager, state_manager=workflow_state.StateManager()
    )

    analysis = await router.analyze_task(
        {"task_type": "workflow", "needs_monitoring": True}
    )
    assert analysis["task_type"] == "workflow"
    assert analysis["recommended_adapter"] == AdapterType.PREFECT
    assert analysis["routing_mode"] == router.router_mode.value

    routed = await router.route({"task_type": "workflow"})
    assert routed["success"] is True
    assert routed["adapter"] == AdapterType.PREFECT

    ai_routed = await router.route({"task_type": "ai_task"})
    assert ai_routed["success"] is True
    assert ai_routed["adapter"] == AdapterType.AGNO

    rag_routed = await router.route({"task_type": "rag_query"})
    assert rag_routed["success"] is True
    assert rag_routed["adapter"] == AdapterType.LLAMAINDEX

    custom_router = tr.TaskRouter(
        adapter_registry=tr.AdapterManager(),
        state_manager=workflow_state.StateManager(),
    )
    failed = await custom_router.route(
        {"task_type": "workflow"}, preference_order=["agno"]
    )
    assert failed["success"] is False
    assert "No adapter available" in failed["error"]

    health = await router.get_health()
    assert health["status"] == "healthy"
    assert health["adapters_configured"] == 3


@pytest.mark.asyncio
async def test_task_router_adapter_health_branches() -> None:
    manager = tr.AdapterManager()
    router = tr.TaskRouter(
        adapter_registry=manager, state_manager=workflow_state.StateManager()
    )

    # not configured: invalid adapter
    invalid = await router._get_adapter_health("nope")
    assert invalid["status"] == "not_configured"

    # configured but returns health
    good = _AvailableAdapter(AdapterType.PREFECT)
    await manager.register_adapter(AdapterType.PREFECT, good)
    ok = await router._get_adapter_health(AdapterType.PREFECT)
    assert ok["status"] == "healthy"

    # configured but health check raises
    class _BadAdapter(_AvailableAdapter):
        async def get_health(self) -> dict[str, object]:
            raise RuntimeError("boom")

    await manager.register_adapter(AdapterType.AGNO, _BadAdapter(AdapterType.AGNO))
    bad = await router._get_adapter_health(AdapterType.AGNO)
    assert bad["status"] == "error"
    assert "boom" in bad["error"]

    all_health = await router._get_all_adapter_health()
    assert "prefect" in all_health and "agno" in all_health


@pytest.mark.asyncio
async def test_capability_router_no_registry_and_exception_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tr, "CAPABILITY_ROUTING_AVAILABLE", False)
    router = tr.CapabilityRouter(registry=None)

    no_registry = await router.route(tr.TaskType.AI_TASK, additional_capabilities=["x"])
    assert no_registry["success"] is False
    assert "No adapter registry" in no_registry["error"]
    assert "multi_agent" in no_registry["required_capabilities"]
    assert "x" in no_registry["required_capabilities"]

    class _BadRegistry:
        async def find_by_capabilities(self, caps: list[str]):
            raise RuntimeError("registry failed")

    router.set_registry(_BadRegistry())
    failed = await router.route(tr.TaskType.WORKFLOW)
    assert failed["success"] is False
    assert "registry failed" in failed["error"]
    assert router.get_cache_stats() == {"enabled": False}


@pytest.mark.asyncio
async def test_capability_router_success_without_capability_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tr, "CAPABILITY_ROUTING_AVAILABLE", False)

    class _Match(SimpleNamespace):
        pass

    class _Registry:
        async def find_by_capabilities(self, caps: list[str]):
            return [
                _Match(adapter_id="low", capabilities=caps, priority=1),
                _Match(adapter_id="high", capabilities=caps, priority=9),
            ]

    router = tr.CapabilityRouter(registry=_Registry())
    result = await router.route(
        tr.TaskType.RAG_QUERY, additional_capabilities=["custom"]
    )
    assert result["success"] is True
    assert result["adapter"] == "high"
    assert "custom" in result["matched_capabilities"]


@pytest.mark.asyncio
async def test_capability_router_with_cache_and_routing_decision_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeCache:
        def __init__(self, ttl_seconds: int = 300) -> None:
            self.ttl_seconds = ttl_seconds
            self.store: dict[str, object] = {}
            self.invalidated = False

        def get(self, key: str):
            return self.store.get(key)

        def set(self, key: str, value: object) -> None:
            self.store[key] = value

        def invalidate(self) -> None:
            self.invalidated = True
            self.store.clear()

        def get_stats(self) -> dict[str, object]:
            return {"enabled": True, "size": len(self.store)}

    class _RoutingDecision:
        def __init__(self, **kwargs) -> None:
            self.__dict__.update(kwargs)

    class _Match(SimpleNamespace):
        pass

    class _Registry:
        async def find_by_capabilities(self, caps: list[str]):
            return [_Match(adapter_id="agno", capabilities=caps, priority=10)]

    monkeypatch.setattr(tr, "CAPABILITY_ROUTING_AVAILABLE", True)
    monkeypatch.setattr(tr, "ResolutionCache", _FakeCache)
    monkeypatch.setattr(tr, "RoutingDecision", _RoutingDecision)

    router = tr.CapabilityRouter(registry=_Registry())
    decision = await router.route(tr.TaskType.AI_TASK, additional_capabilities=["x"])
    assert isinstance(decision, _RoutingDecision)
    assert decision.adapter_name == "agno"
    assert "x" in decision.matched_capabilities

    # cache hit path
    decision2 = await router.route(tr.TaskType.AI_TASK, additional_capabilities=["x"])
    assert decision2 is decision

    # cache stats + invalidate branch
    stats = router.get_cache_stats()
    assert stats["enabled"] is True
    router.invalidate_cache()
    assert router._cache is not None and router._cache.invalidated is True


@pytest.mark.asyncio
async def test_capability_router_no_matching_adapter_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tr, "CAPABILITY_ROUTING_AVAILABLE", False)

    class _Registry:
        async def find_by_capabilities(self, caps: list[str]):
            return []

    router = tr.CapabilityRouter(registry=_Registry())
    result = await router.route(tr.TaskType.WORKFLOW)
    assert result["success"] is False
    assert "No adapter found" in result["error"]


@pytest.mark.asyncio
async def test_task_router_normalization_and_analysis_branches() -> None:
    manager = tr.AdapterManager()
    await manager.register_adapter(
        AdapterType.PREFECT, _AvailableAdapter(AdapterType.PREFECT)
    )
    await manager.register_adapter(
        AdapterType.AGNO, _AvailableAdapter(AdapterType.AGNO)
    )
    await manager.register_adapter(
        AdapterType.LLAMAINDEX, _AvailableAdapter(AdapterType.LLAMAINDEX)
    )
    router = tr.TaskRouter(
        adapter_registry=manager, state_manager=workflow_state.StateManager()
    )

    assert router._normalize_task_type(tr.TaskType.AI_TASK) == tr.TaskType.AI_TASK
    assert router._normalize_task_type("rag_query") == tr.TaskType.RAG_QUERY
    assert router._normalize_task_type("unknown") == tr.TaskType.WORKFLOW
    assert router._coerce_adapter_type(None) is None
    assert router._coerce_adapter_type("prefect") == AdapterType.PREFECT
    assert router._coerce_adapter_type("does-not-exist") is None
    assert router._normalize_preference_order(
        [AdapterType.AGNO, "agno", "llamaindex", "missing"]
    ) == [AdapterType.AGNO, AdapterType.LLAMAINDEX]

    ai_analysis = await router.analyze_task({"task_type": "ai_task"})
    assert ai_analysis["recommended_adapter"] == AdapterType.AGNO
    rag_analysis = await router.analyze_task({"task_type": "rag_query"})
    assert rag_analysis["recommended_adapter"] == AdapterType.LLAMAINDEX


@pytest.mark.asyncio
async def test_execute_with_fallback_edge_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = tr.AdapterManager()
    router = tr.TaskRouter(
        adapter_registry=manager, state_manager=workflow_state.StateManager()
    )

    # branch: adapter missing in registry -> continue
    result = await router.execute_with_fallback(
        {"task_type": "workflow"},
        preference_order=[AdapterType.PREFECT],
        max_retries=1,
    )
    assert result["success"] is False
    assert result["fallback_chain"] == []

    # branch: adapter returns unsuccessful dict -> RuntimeError path
    class _BadResultAdapter(_AvailableAdapter):
        async def execute(
            self, task: dict[str, object], repos: list[str]
        ) -> dict[str, object]:
            return {"success": False, "error": "adapter failed"}

    await manager.register_adapter(
        AdapterType.PREFECT, _BadResultAdapter(AdapterType.PREFECT)
    )
    result2 = await router.execute_with_fallback(
        {"task_type": "workflow"},
        preference_order=[AdapterType.PREFECT],
        max_retries=1,
    )
    assert result2["success"] is False
    assert "adapter failed" in result2["error"]

    # branch: generic exception from retry_async call
    async def _raise_generic(*args, **kwargs):
        raise RuntimeError("retry blew up")

    monkeypatch.setattr(tr, "retry_async", _raise_generic)
    result3 = await router.execute_with_fallback(
        {"task_type": "workflow"},
        preference_order=[AdapterType.PREFECT],
        max_retries=1,
    )
    assert result3["success"] is False
    assert "retry blew up" in result3["error"]


@pytest.mark.asyncio
async def test_adapter_coercion_and_unknown_analysis_and_health_branches() -> None:
    class _ToggleEquality:
        def __init__(self, target: str) -> None:
            self.target = target
            self.calls = 0

        def __eq__(self, other: object) -> bool:
            self.calls += 1
            return self.calls > 1 and other == self.target

        __hash__ = None

    class _UnknownTask:
        value = "custom"

    manager = tr.AdapterManager()
    router = tr.TaskRouter(
        adapter_registry=manager, state_manager=workflow_state.StateManager()
    )

    assert manager._coerce_adapter_type(None) is None
    assert manager._coerce_adapter_type("prefect") == AdapterType.PREFECT
    assert router._coerce_adapter_type("prefect") == AdapterType.PREFECT

    manager_fallback = _ToggleEquality("prefect")
    router_fallback = _ToggleEquality("prefect")
    assert manager._coerce_adapter_type(manager_fallback) == AdapterType.PREFECT
    assert router._coerce_adapter_type(router_fallback) == AdapterType.PREFECT

    monkey_task = _UnknownTask()
    router._normalize_task_type = lambda _task: monkey_task
    analysis = await router.analyze_task({"task_type": "ignored"})
    assert analysis["task_type"] == "custom"
    assert analysis["recommended_adapter"] == AdapterType.PREFECT

    missing = await router._get_adapter_health(AdapterType.PREFECT)
    assert missing["status"] == "not_configured"

    manager.adapters[AdapterType.PREFECT] = SimpleNamespace()
    no_check = await router._get_adapter_health(AdapterType.PREFECT)
    assert no_check["status"] == "available_but_no_health_check"


@pytest.mark.asyncio
async def test_state_manager_persistence_and_router_default_branches(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_dir = tmp_path / "state"
    state_mgr = workflow_state.StateManager(state_dir=state_dir)

    assert state_mgr._workflows == {}
    assert (
        state_mgr._normalize_status(WorkflowStatus.RUNNING)
        == WorkflowStatus.RUNNING.value
    )

    record = state_mgr._ensure_record("wf-1")
    assert record["workflow_id"] == "wf-1"

    assert (
        await state_mgr.update("missing", status=WorkflowStatus.COMPLETED.value)
        is False
    )

    created = await state_mgr.create("wf-1", {"task_type": "workflow"}, ["repo-a"])
    assert created["repos"] == ["repo-a"]

    await state_mgr.update(
        "wf-1",
        task={"name": "demo"},
        repos=("repo-b",),
        results=(1, 2),
        errors=("err",),
        adapter_states={"prefect": {"status": "running"}},
    )
    current = await state_mgr.get("wf-1")
    assert current is not None
    assert current["task"] == {"name": "demo"}
    assert current["repos"] == ["repo-b"]
    assert current["results"] == [1, 2]
    assert current["errors"] == ["err"]
    assert current["adapter_states"]["prefect"] == {"status": "running"}

    await state_mgr.update_progress("wf-1", completed=0, total=0)
    current = await state_mgr.get("wf-1")
    assert current is not None
    assert current["progress"] == 0

    assert await state_mgr.get_completed_count("missing") == 0
    await state_mgr.add_result("missing", {"ignored": True})
    await state_mgr.add_error("missing", {"ignored": True})

    listed = await state_mgr.list_workflows(status=WorkflowStatus.PENDING, limit=1)
    assert len(listed) == 1

    class _UnknownTaskKey:
        def __hash__(self) -> int:
            return 1

        def __eq__(self, other: object) -> bool:
            return False

    unknown = _UnknownTaskKey()
    router = tr.TaskRouter(
        adapter_registry=tr.AdapterManager(), state_manager=state_mgr
    )
    assert router is not None
    assert router._default_preference_order(unknown) == list(
        tr.TaskRouter.DEFAULT_PREFERENCE_ORDER
    )
    assert router._normalize_task_type("anything-else") == tr.TaskType.WORKFLOW
    assert router._coerce_adapter_type("prefect") == AdapterType.PREFECT
    assert router._coerce_adapter_type(None) is None

    batch = await router.analyze_task({"task_type": "batch_task"})
    assert batch["recommended_adapter"] == AdapterType.PREFECT
    assert ", batch" in batch["analysis"]

    interactive = await router.analyze_task({"task_type": "interactive_task"})
    assert interactive["recommended_adapter"] == AdapterType.AGNO
    assert "AI agents" in interactive["analysis"]


def test_state_manager_load_and_persist_error_branches(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad_state_dir = tmp_path / "bad"
    bad_state_dir.mkdir()
    (bad_state_dir / "workflows.json").write_text("{not-json")

    state_mgr = workflow_state.StateManager(state_dir=bad_state_dir)
    assert state_mgr._workflows == {}

    monkeypatch.setattr(
        workflow_state.Path,
        "mkdir",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("boom")),
    )
    state_mgr._persist()

    loaded = workflow_state.StateManager(state_dir=tmp_path / "missing")
    assert loaded._workflows == {}


def test_capability_routing_import_success_branch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = types.ModuleType("mahavishnu.core.task_requirements")

    class _ResolutionCache:
        def __init__(self, ttl_seconds: int = 300) -> None:
            self.ttl_seconds = ttl_seconds

        def get(self, key: str):
            return None

        def set(self, key: str, value: object) -> None:
            return None

        def invalidate(self) -> None:
            return None

        def get_stats(self) -> dict[str, object]:
            return {"enabled": True}

    class _RoutingDecision:
        def __init__(self, **kwargs) -> None:
            self.__dict__.update(kwargs)

    fake.TaskRequirements = object
    fake.RoutingDecision = _RoutingDecision
    fake.ResolutionCache = _ResolutionCache
    fake.TASK_CAPABILITY_REQUIREMENTS = {}

    monkeypatch.setitem(sys.modules, "mahavishnu.core.task_requirements", fake)
    reloaded = importlib.reload(tr)
    assert reloaded.CAPABILITY_ROUTING_AVAILABLE is True


@pytest.mark.asyncio
async def test_execute_with_fallback_success_retry_exhausted_and_stats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ExecAdapter(_AvailableAdapter):
        async def execute(
            self, task: dict[str, object], repos: list[str]
        ) -> dict[str, object]:
            return {"execution_id": "exec-1", "latency_ms": 12, "success": True}

    manager = tr.AdapterManager()
    await manager.register_adapter(
        AdapterType.PREFECT, _ExecAdapter(AdapterType.PREFECT)
    )
    router = tr.TaskRouter(
        adapter_registry=manager, state_manager=workflow_state.StateManager()
    )

    async def _retry_success(fn, policy, operation, dependency):
        return await fn(), 2

    monkeypatch.setattr(tr, "retry_async", _retry_success)
    success = await router.execute_with_fallback({"task_type": "workflow"})
    assert success["success"] is True
    assert success["result"] == "exec-1"
    assert success["fallback_chain"] == [AdapterType.PREFECT]
    assert success["total_attempts"] == 2

    async def _retry_exhausted(fn, policy, operation, dependency):
        raise tr.RetryExhaustedError(RuntimeError("retry failed"), 3)

    monkeypatch.setattr(tr, "retry_async", _retry_exhausted)
    failed = await router.execute_with_fallback(
        {"task_type": "workflow"},
        preference_order=[AdapterType.PREFECT],
        max_retries=2,
    )
    assert failed["success"] is False
    assert "retry failed" in failed["error"]

    stats = await router.get_adapter_statistics()
    assert stats["prefect"]["successes"] == 1
    assert stats["prefect"]["failures"] == 1


def test_coerce_adapter_type_unexpected_error_propagates() -> None:
    class _ExplodingEquality:
        __hash__ = None

        def __eq__(self, other: object) -> bool:
            raise RuntimeError("equality exploded")

    probe = _ExplodingEquality()
    with pytest.raises(RuntimeError, match="equality exploded"):
        tr.AdapterManager._coerce_adapter_type(probe)
    with pytest.raises(RuntimeError, match="equality exploded"):
        tr.TaskRouter._coerce_adapter_type(probe)


@pytest.mark.asyncio
async def test_capability_router_malformed_candidate_returns_error() -> None:
    class _MalformedRegistry:
        def list_active(self, domain: str) -> list[SimpleNamespace]:
            return [SimpleNamespace(adapter_id="bad", capabilities=123, priority=1)]

    router = tr.CapabilityRouter(registry=_MalformedRegistry())
    result = await router.route(tr.TaskType.WORKFLOW)
    assert result["success"] is False
    assert "iterable" in result["error"]


@pytest.mark.asyncio
async def test_capability_router_unexpected_registry_error_propagates() -> None:
    class _ExplodingRegistry:
        def list_active(self, domain: str) -> list[object]:
            raise ValueError("registry exploded")

    router = tr.CapabilityRouter(registry=_ExplodingRegistry())
    with pytest.raises(ValueError, match="registry exploded"):
        await router.route(tr.TaskType.WORKFLOW)


@pytest.mark.asyncio
async def test_get_adapter_health_typed_errors_and_unexpected_error() -> None:
    manager = tr.AdapterManager()
    router = tr.TaskRouter(
        adapter_registry=manager, state_manager=workflow_state.StateManager()
    )

    class _ConfigErrorAdapter(_AvailableAdapter):
        async def get_health(self) -> dict[str, object]:
            raise ConfigurationError("no terminal adapter")

    class _ValueErrorAdapter(_AvailableAdapter):
        async def get_health(self) -> dict[str, object]:
            raise ValueError("unexpected probe bug")

    await manager.register_adapter(
        AdapterType.PREFECT, _ConfigErrorAdapter(AdapterType.PREFECT)
    )
    configured = await router._get_adapter_health(AdapterType.PREFECT)
    assert configured["status"] == "error"
    assert "no terminal adapter" in configured["error"]

    await manager.register_adapter(
        AdapterType.AGNO, _ValueErrorAdapter(AdapterType.AGNO)
    )
    with pytest.raises(ValueError, match="unexpected probe bug"):
        await router._get_adapter_health(AdapterType.AGNO)


@pytest.mark.asyncio
async def test_execute_with_fallback_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = tr.AdapterManager()
    await manager.register_adapter(
        AdapterType.PREFECT, _AvailableAdapter(AdapterType.PREFECT)
    )
    router = tr.TaskRouter(
        adapter_registry=manager, state_manager=workflow_state.StateManager()
    )

    async def _raise_value_error(*args, **kwargs):
        raise ValueError("unexpected retry bug")

    monkeypatch.setattr(tr, "retry_async", _raise_value_error)
    with pytest.raises(ValueError, match="unexpected retry bug"):
        await router.execute_with_fallback(
            {"task_type": "workflow"},
            preference_order=[AdapterType.PREFECT],
            max_retries=1,
        )


@pytest.mark.asyncio
async def test_state_manager_stale_heal_claim_is_taken_over(tmp_path) -> None:
    state_dir = tmp_path / "workflow_state"
    first = workflow_state.StateManager(state_dir=state_dir)
    second = workflow_state.StateManager(state_dir=state_dir)
    await first.create("wf_stale_claim", {"adapter": "prefect"}, ["repo-a"])
    await first.update("wf_stale_claim", status=WorkflowStatus.FAILED)
    state_path = state_dir / "workflows.json"
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    payload["wf_stale_claim"]["heal_claimed_at"] = "2000-01-01T00:00:00+00:00"
    state_path.write_text(json.dumps(payload), encoding="utf-8")

    assert await second.claim_for_heal("wf_stale_claim") is not None


@pytest.mark.asyncio
async def test_state_manager_future_heal_claim_blocks_clock_behind_healer(
    tmp_path,
) -> None:
    state_dir = tmp_path / "workflow_state"
    first = workflow_state.StateManager(state_dir=state_dir)
    second = workflow_state.StateManager(state_dir=state_dir)
    await first.create("wf_future_claim", {"adapter": "prefect"}, ["repo-a"])
    await first.update("wf_future_claim", status=WorkflowStatus.FAILED)
    state_path = state_dir / "workflows.json"
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    future = datetime.now(UTC) + timedelta(hours=1)
    payload["wf_future_claim"]["heal_claimed_at"] = future.isoformat()
    state_path.write_text(json.dumps(payload), encoding="utf-8")

    assert await second.claim_for_heal("wf_future_claim") is None


@pytest.mark.asyncio
async def test_state_manager_stale_holder_cannot_release_new_claim(tmp_path) -> None:
    state_dir = tmp_path / "workflow_state"
    first = workflow_state.StateManager(state_dir=state_dir)
    second = workflow_state.StateManager(state_dir=state_dir)
    third = workflow_state.StateManager(state_dir=state_dir)
    await first.create("wf_lease", {"adapter": "prefect"}, ["repo-a"])
    await first.update("wf_lease", status=WorkflowStatus.FAILED)
    old_token = await first.claim_for_heal("wf_lease")
    assert old_token is not None

    state_path = state_dir / "workflows.json"
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    payload["wf_lease"]["heal_claimed_at"] = "2000-01-01T00:00:00+00:00"
    state_path.write_text(json.dumps(payload), encoding="utf-8")

    new_token = await second.claim_for_heal("wf_lease")
    assert new_token is not None

    assert await first.release_heal_claim("wf_lease", old_token) is False
    assert await third.claim_for_heal("wf_lease") is None

    assert await second.release_heal_claim("wf_lease", new_token) is True
    assert await third.claim_for_heal("wf_lease") is not None


@pytest.mark.asyncio
async def test_state_manager_quarantines_corrupt_file_before_write(tmp_path) -> None:
    state_dir = tmp_path / "workflow_state"
    state_dir.mkdir(parents=True)
    state_path = state_dir / "workflows.json"
    state_path.write_text("{not-json", encoding="utf-8")

    manager = workflow_state.StateManager(state_dir=state_dir)
    await manager.create("wf_after_corrupt", {"adapter": "prefect"}, ["repo-a"])

    quarantined = list(state_dir.glob("workflows.json.corrupt-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == "{not-json"
    reader = workflow_state.StateManager(state_dir=state_dir)
    assert await reader.get("wf_after_corrupt") is not None


@pytest.mark.asyncio
async def test_state_manager_batches_result_persists(tmp_path, monkeypatch) -> None:
    state_dir = tmp_path / "workflow_state"
    manager = workflow_state.StateManager(state_dir=state_dir)
    await manager.create("wf_batch", {"adapter": "prefect"}, ["repo-a"])
    write_mock = Mock(wraps=workflow_state.atomic_write_text)
    monkeypatch.setattr(workflow_state, "atomic_write_text", write_mock)

    await manager.add_result("wf_batch", {"repo": "repo-a"}, persist=False)
    await manager.update_progress("wf_batch", completed=1, total=2, persist=False)
    assert write_mock.call_count == 0
    await manager.persist_state()

    assert write_mock.call_count == 1
    reader = workflow_state.StateManager(state_dir=state_dir)
    state = await reader.get("wf_batch")
    assert state is not None
    assert state["results"] == [{"repo": "repo-a"}]
    assert state["progress"] == 50


@pytest.mark.asyncio
async def test_state_manager_update_reports_persist_failure(
    tmp_path, monkeypatch
) -> None:
    state_dir = tmp_path / "workflow_state"
    manager = workflow_state.StateManager(state_dir=state_dir)
    await manager.create("wf_write_fail", {"adapter": "prefect"}, ["repo-a"])
    original_persist = manager._persist_merged_sync

    def _fail_persist(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(manager, "_persist_merged_sync", _fail_persist)

    assert await manager.update("wf_write_fail", status="completed") is False
    assert await manager.persist_state() is False

    # The pending mutation stayed dirty and commits once the writer works.
    monkeypatch.setattr(manager, "_persist_merged_sync", original_persist)
    assert await manager.persist_state() is True
    reader = workflow_state.StateManager(state_dir=state_dir)
    state = await reader.get("wf_write_fail")
    assert state is not None
    assert state["status"] == "completed"
