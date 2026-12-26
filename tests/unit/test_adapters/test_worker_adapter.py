"""Unit tests for mahavishnu.adapters.orchestration.worker."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import mahavishnu.adapters.orchestration.worker as wa
from mahavishnu.core.adapters_contract.base import (
    AdapterCapabilities,
    AdapterType,
    OrchestratorAdapter,
)
from mahavishnu.core.task_envelope import MAX_COUNT


class _Result:
    def __init__(
        self, status: str, output: str | None, duration: float, ok: bool
    ) -> None:
        self.status = SimpleNamespace(value=status)
        self.output = output
        self.duration_seconds = duration
        self._ok = ok

    def is_success(self) -> bool:
        return self._ok

    def has_output(self) -> bool:
        return bool(self.output)


class _Manager:
    def __init__(self) -> None:
        self.spawn_calls: list[tuple[str, int]] = []
        self.submit_calls: list[tuple[str, list[str]]] = []
        self.exec_calls: list[tuple[list[str], list[dict]]] = []
        self.collect_calls: list[list[str]] = []
        self.raise_spawn = False
        self.raise_exec = False

    async def spawn_workers(
        self,
        worker_type: str,
        count: int,
        permission_mode: str | None = None,
    ) -> list[str]:
        self.spawn_calls.append((worker_type, count))
        if self.raise_spawn:
            raise RuntimeError("spawn failed")
        return [f"w{i}" for i in range(count)]

    async def submit_workers(
        self,
        worker_type: str,
        prompts: list[str],
        permission_mode: str | None = None,
    ) -> list[str]:
        """One-shot spawn: the prompt is delivered with the launch."""
        self.submit_calls.append((worker_type, list(prompts)))
        if self.raise_spawn:
            raise RuntimeError("spawn failed")
        return [f"w{i}" for i in range(len(prompts))]

    async def execute_batch(
        self, worker_ids: list[str], tasks: list[dict]
    ) -> dict[str, _Result]:
        self.exec_calls.append((worker_ids, tasks))
        if self.raise_exec:
            raise ValueError("exec failed")
        return {
            worker_ids[0]: _Result("completed", "ok", 1.0, True),
            worker_ids[1]: _Result("failed", "x" * 250, 2.0, False),
        }

    async def collect_results(self, worker_ids: list[str]) -> dict[str, _Result]:
        self.collect_calls.append(worker_ids)
        return {worker_ids[0]: _Result("completed", "fallback", 1.1, True)}

    async def health_check(self) -> dict:
        return {"workers_active": 1, "max_concurrent": 10, "debug_mode": False}


class _AdapterStub(OrchestratorAdapter):
    async def initialize(self) -> None:
        return None

    @property
    def adapter_type(self) -> AdapterType:
        return AdapterType.WORKER

    @property
    def name(self) -> str:
        return "stub"

    @property
    def capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities()

    async def execute(
        self, task: dict[str, object], repos: list[str]
    ) -> dict[str, object]:
        return {"task": task, "repos": repos}

    async def get_health(self) -> dict[str, object]:
        return {"status": "healthy"}


def test_adapter_properties_and_init_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    mgr = _Manager()
    a = wa.WorkerOrchestratorAdapter(worker_manager=mgr)
    assert a.adapter_type.value == "worker"
    assert a.name == "worker"
    assert a.capabilities.can_monitor_execution is True
    assert a.capabilities.supports_batch_execution is True

    # config-as-manager path
    monkeypatch.setattr(wa, "WorkerManager", _Manager)
    mgr2 = _Manager()
    a2 = wa.WorkerOrchestratorAdapter(config=mgr2)
    assert a2.worker_manager is mgr2

    with pytest.raises(ValueError):
        wa.WorkerOrchestratorAdapter(config=None, worker_manager=None)


@pytest.mark.asyncio
async def test_execute_validation_and_success_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mgr = _Manager()
    adapter = wa.WorkerOrchestratorAdapter(worker_manager=mgr)
    requested_worker_types: list[str] = []
    monkeypatch.setattr(
        wa,
        "resolve_worker_type",
        lambda req, task_type, prompt: (
            requested_worker_types.append(req) or "terminal-claude"
        ),
    )

    with pytest.raises(ValueError):
        await adapter.execute({"prompt": ""}, ["/repo"])
    with pytest.raises(ValueError):
        await adapter.execute({"prompt": "x", "count": 0}, ["/repo"])

    out = await adapter.execute(
        {
            "worker_type": "terminal-claude",
            "prompt": "do thing",
            "count": 2,
            "task_type": "general",
        },
        ["/repo1", "/repo2"],
    )
    assert out["worker_count"] == 2
    assert out["resolved_worker_type"] == "terminal-claude"
    assert out["successful"] == 1
    assert out["failed"] == 1
    assert out["status"] == "partial"
    assert out["results"]["w1"]["output"].endswith("...")

    # execute_batch failure -> collect_results fallback
    mgr.raise_exec = True
    out2 = await adapter.execute({"prompt": "x", "count": 1}, ["/repo"])
    assert out2["successful"] == 1
    assert mgr.collect_calls
    assert requested_worker_types[-1] == "terminal-claude"

    # spawn failure surfaces
    mgr.raise_spawn = True
    with pytest.raises(RuntimeError):
        await adapter.execute({"prompt": "x", "count": 1}, ["/repo"])


@pytest.mark.asyncio
async def test_execute_batch_unexpected_error_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An error outside execute_batch's ValueError contract is not swallowed."""

    class _BrokenBatch(_Manager):
        async def execute_batch(
            self, worker_ids: list[str], tasks: list[dict]
        ) -> dict[str, _Result]:
            raise KeyError("unexpected")

    mgr = _BrokenBatch()
    adapter = wa.WorkerOrchestratorAdapter(worker_manager=mgr)
    monkeypatch.setattr(
        wa, "resolve_worker_type", lambda req, task_type, prompt: "terminal-claude"
    )

    with pytest.raises(KeyError, match="unexpected"):
        await adapter.execute({"prompt": "x", "count": 1}, ["/repo"])


@pytest.mark.asyncio
async def test_the_worker_fan_out_is_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    """A long repo list must not mint one worker per repo.

    The count the adapter uses when the caller names none is
    ``len(repos)`` -- and the repo list is caller-controlled, so an
    unbounded scope would spawn an unbounded fleet of one-shot agents.
    The cap lives here, at the point where the workers are actually
    minted, because this is the only place that sees how many workers a
    single dispatch is about to create.
    """
    mgr = _Manager()
    adapter = wa.WorkerOrchestratorAdapter(worker_manager=mgr)
    monkeypatch.setattr(
        wa, "resolve_worker_type", lambda req, task_type, prompt: "terminal-claude"
    )

    repos = [f"/repo{i}" for i in range(MAX_COUNT + 25)]
    out = await adapter.execute({"prompt": "x"}, repos)

    assert out["worker_count"] == MAX_COUNT
    assert len(mgr.submit_calls[0][1]) == MAX_COUNT


@pytest.mark.asyncio
async def test_an_explicit_count_above_the_cap_is_clamped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit count is capped too.

    The envelope bounds the count it projects, but the adapter is
    reachable directly -- ``app.execute_workflow(task, "worker", repos)``
    passes a raw task -- so the cap cannot live only at the projection.
    """
    mgr = _Manager()
    adapter = wa.WorkerOrchestratorAdapter(worker_manager=mgr)
    monkeypatch.setattr(
        wa, "resolve_worker_type", lambda req, task_type, prompt: "terminal-claude"
    )

    out = await adapter.execute({"prompt": "x", "count": MAX_COUNT + 10}, ["/repo"])

    assert out["worker_count"] == MAX_COUNT


@pytest.mark.asyncio
async def test_health_and_lifecycle_methods() -> None:
    mgr = _Manager()
    adapter = wa.WorkerOrchestratorAdapter(worker_manager=mgr)
    assert await adapter.initialize() is None
    assert await adapter.cleanup() is None
    health = await adapter.get_health()
    assert health["status"] == "healthy"

    # degraded branch
    async def hc():
        return {"workers_active": 10, "max_concurrent": 10}

    mgr.health_check = hc
    health2 = await adapter.get_health()
    assert health2["status"] == "degraded"


def test_worker_adapter_entries_shape() -> None:
    entries = wa.worker_adapter_entries()
    assert len(entries) == 1
    # The entry point returns ``AdapterMetadata`` models (oneiric's
    # plugin-discovery shape), so the fields are attribute access, not
    # subscript access.
    e = entries[0]
    assert e.provider == "worker"
    assert e.category == "orchestration"
    assert "parallel_execution" in e.capabilities
    # ``domain`` is hard-coded to "adapter" by AdapterMetadata.to_candidate().
    assert e.to_candidate().domain == "adapter"


def test_init_with_config_branch_uses_terminal_and_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict = {}

    class _WM:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(wa, "WorkerManager", _WM)
    monkeypatch.setattr(
        "mahavishnu.terminal.manager.TerminalManager.create",
        AsyncMock(return_value="tmgr"),
    )

    cfg = SimpleNamespace(workers=SimpleNamespace(max_concurrent=7))
    adapter = wa.WorkerOrchestratorAdapter(config=cfg)
    assert captured["terminal_manager"] == "tmgr"
    assert captured["max_concurrent"] == 7
    assert adapter is not None


def test_the_manager_is_given_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """The manager needs the settings to evaluate ``workers.enabled``.

    The capability evaluator reads ``workers.enabled`` off the settings
    object. Without them it resolves to None, every worker evaluates as
    "workers disabled by config", and the one-shot spawn path refuses
    to start.
    """
    captured: dict = {}

    class _WM:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(wa, "WorkerManager", _WM)
    monkeypatch.setattr(
        "mahavishnu.terminal.manager.TerminalManager.create",
        AsyncMock(return_value="tmgr"),
    )

    cfg = SimpleNamespace(workers=SimpleNamespace(max_concurrent=7, enabled=True))
    wa.WorkerOrchestratorAdapter(config=cfg)

    assert captured["settings"] is cfg


@pytest.mark.asyncio
async def test_init_lazy_path_and_ensure_builds_manager(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Loop:
        def is_running(self) -> bool:
            return True

    build_calls: list[object] = []

    async def _build(self: wa.WorkerOrchestratorAdapter, config: object) -> _Manager:
        build_calls.append(config)
        return _Manager()

    monkeypatch.setattr(wa.asyncio, "get_running_loop", lambda: _Loop())
    monkeypatch.setattr(wa.WorkerOrchestratorAdapter, "_build_worker_manager", _build)

    cfg = SimpleNamespace(workers=SimpleNamespace(max_concurrent=3))
    adapter = wa.WorkerOrchestratorAdapter(config=cfg)
    assert adapter.worker_manager is None
    assert adapter._needs_lazy_init is True

    assert await adapter.initialize() is None
    assert adapter.worker_manager is not None
    manager = await adapter._ensure_worker_manager()
    assert isinstance(manager, _Manager)
    assert build_calls == [cfg]
    assert adapter._needs_lazy_init is False


@pytest.mark.asyncio
async def test_base_adapter_cleanup_and_shutdown_alias() -> None:
    adapter = _AdapterStub()
    assert await adapter.cleanup() is None
    assert await adapter.shutdown() is None


@pytest.mark.asyncio
async def test_ensure_worker_manager_raises_when_no_config() -> None:
    """_ensure_worker_manager raises RuntimeError when _config is None (line 92)."""
    mgr = _Manager()
    adapter = wa.WorkerOrchestratorAdapter(worker_manager=mgr)
    adapter.worker_manager = None
    adapter._config = None

    with pytest.raises(RuntimeError, match="unavailable"):
        await adapter._ensure_worker_manager()


@pytest.mark.asyncio
async def test_cleanup_returns_none() -> None:
    """cleanup() default returns None without error (line 124)."""
    mgr = _Manager()
    adapter = wa.WorkerOrchestratorAdapter(worker_manager=mgr)
    result = await adapter.cleanup()
    assert result is None
