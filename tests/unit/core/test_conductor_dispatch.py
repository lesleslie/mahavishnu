"""Unit tests for per-engine ``emit_node`` dispatch and level-by-level DAG dispatch.

Covers the six supported engines (Prefect, LlamaIndex, Agno, Hatchet,
pydantic_ai, worker) plus the unsupported-engine fallback, the pydantic_ai
missing-dependency-group branch, and the level-by-level wave algorithm
in ``mahavishnu.core.conductor._dispatch_dag_waves``.

Most tests mock the underlying ``OrchestratorAdapter.execute()`` so we
don't need a live Prefect/LlamaIndex/Agno/Hatchet/pydantic_ai backend. The
worker tests also exercise the real ``WorkerOrchestratorAdapter``
validation against a stub worker manager, so the shared projection is
proven to pass the adapter's own count and prompt checks. The only real I/O
is the MCP-backed envelope persistence, which a ``_FakeMCPClient`` stub
absorbs in memory.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from mahavishnu.adapters.orchestration.worker import WorkerOrchestratorAdapter
from mahavishnu.core.adapters_contract.base import AdapterType, OrchestratorAdapter
from mahavishnu.core.capabilities import (
    DAGEdge,
    DAGNode,
    TraceId,
    TypeSchema,
)
from mahavishnu.core.conductor import (
    _EMIT_NODE_DISPATCH,
    _dispatch_dag_waves,
    emit_node,
)
from mahavishnu.core.conductor_types import NodeSpec
from mahavishnu.core.errors import AgnoError
from mahavishnu.core.status import WorkerStatus
from mahavishnu.engines import emit_node_dispatch
from mahavishnu.workers.base import WorkerResult

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _FakeMCPClient:
    """In-memory implementation of the slice of MCPClient that envelopes need.

    Records every ``put`` so tests can assert envelope persistence without a
    live MCP server. Returns ``None`` from ``call_tool('get', ...)`` so a
    missing key behaves like an empty store.
    """

    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}

    async def put(self, key: str, value: Any, ttl: int | None = None) -> Any:
        if isinstance(value, str):
            self.store[key] = value.encode()
        else:
            self.store[key] = bytes(value)
        return None

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        if name == "get":
            return self.store.get(arguments["key"])
        if name == "list_keys":
            prefix = arguments.get("prefix", "")
            return [k for k in self.store if k.startswith(prefix)]
        return None


@pytest.fixture
def fake_mcp() -> _FakeMCPClient:
    return _FakeMCPClient()


@pytest.fixture(autouse=True)
def _restore_dispatch_registry() -> Iterator[None]:
    """Restore the module-global adapter registry after each test."""
    saved_registry = dict(emit_node_dispatch._REGISTRY)
    saved_dispatch = dict(_EMIT_NODE_DISPATCH)
    saved_failures = dict(emit_node_dispatch._PYDANTICAI_INIT_FAILURES)
    yield
    emit_node_dispatch._REGISTRY.clear()
    emit_node_dispatch._REGISTRY.update(saved_registry)
    emit_node_dispatch._PYDANTICAI_INIT_FAILURES.clear()
    emit_node_dispatch._PYDANTICAI_INIT_FAILURES.update(saved_failures)
    _EMIT_NODE_DISPATCH.clear()
    _EMIT_NODE_DISPATCH.update(saved_dispatch)


def _make_adapter_mock() -> MagicMock:
    """Return a fresh AsyncMock-spec'd OrchestratorAdapter per test."""
    adapter = MagicMock(spec=OrchestratorAdapter)
    adapter.execute = AsyncMock(
        return_value={
            "status": "completed",
            "results": [{"repo": "/tmp/r", "status": "completed", "output": "ok"}],
            "flow_run_id": "test-123",
            "run_id": "hatchet-123",
        }
    )
    return adapter


@pytest.fixture
def adapters() -> dict[str, MagicMock]:
    """Fresh per-test registry of mocked adapter instances.

    The plan calls out (per ``feedback-workflow-parallel-same-repo-no-isolation``
    and the test-coverage-review rule on shared mutable state) that the
    registry must not be module-level singleton — each test gets its own
    mocks via ``register(adapters)``.
    """
    return {
        "prefect": _make_adapter_mock(),
        "llamaindex": _make_adapter_mock(),
        "agno": _make_adapter_mock(),
        "hatchet": _make_adapter_mock(),
        "pydantic_ai": _make_adapter_mock(),
        "worker": _make_adapter_mock(),
    }


def _register(adapters: dict[str, MagicMock]) -> None:
    """Install mocks into the dispatch table for one test.

    The dispatch registry is module-level (intentional — the conductor's
    ``emit_node`` is one global lookup), but the *adapter instances* are
    per-test, so two parallel test classes can each refresh the registry
    without rewriting dispatcher code.
    """
    emit_node_dispatch.register(adapters)


def _make_node(engine_id: str) -> DAGNode:
    return DAGNode(
        node_id=f"n-{engine_id}",
        engine_id=engine_id,
        capability_id="engine:durable-flow",
        inputs=TypeSchema(),
        outputs=TypeSchema(),
    )


# ---------------------------------------------------------------------------
# Per-engine dispatcher tests (Phase 4 Steps 4.4 - 4.6)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("engine_id", "dispatcher_name"),
    [
        ("prefect", "emit_prefect_node"),
        ("llamaindex", "emit_llamaindex_node"),
        ("agno", "emit_agno_node"),
        ("hatchet", "emit_hatchet_node"),
        ("pydantic_ai", "emit_pydanticai_node"),
        ("worker", "emit_worker_node"),
    ],
)
async def test_emit_node_returns_handle_for_each_engine(
    engine_id: str,
    dispatcher_name: str,
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """Every supported engine dispatcher persists an envelope and returns a NodeHandle."""
    _register(adapters)
    node = _make_node(engine_id)
    eid = await emit_node(
        node=node,
        trace_id=TraceId("0" * 32),
        mcp=fake_mcp,
        prompt="hello",
    )
    # Envelope persisted
    assert isinstance(eid, str)
    matching_keys = [
        k for k in fake_mcp.store if k.startswith(f"envelopes/{'0' * 32}/")
    ]
    assert len(matching_keys) == 1
    persisted = json.loads(fake_mcp.store[matching_keys[0]].decode())
    assert persisted["engine_id"] == engine_id
    assert persisted["io_out"]  # results persisted as stringified io_out

    # Mock was awaited once
    adapters[engine_id].execute.assert_awaited_once()


def test_every_adapter_type_has_an_emit_dispatcher() -> None:
    """Every ``AdapterType`` member is registered in the dispatch table.

    Looping over the enum makes a seventh adapter type fail here instead of
    reaching ``emit_node`` in production.
    """
    for adapter_type in AdapterType:
        assert adapter_type.value in emit_node_dispatch._EMIT_TABLE


@pytest.mark.req(["REQ-CAPSTATE-002"])
async def test_emit_worker_node_uses_shared_worker_projection(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """Worker dispatcher sends the shared projection: count=1 and a permission mode."""
    _register(adapters)
    spec = NodeSpec(
        node_id="n-worker",
        engine_id="worker",
        capability_id="engine:terminal-execution",
        trace_id=TraceId("0" * 32),
        prompt="fix the tests",
        timeout_seconds=42.0,
    )
    handle = await emit_node_dispatch.emit_worker_node(spec, fake_mcp)
    assert handle.engine_id == "worker"
    assert handle.status == "completed"
    adapters["worker"].execute.assert_awaited_once_with(
        task={
            "prompt": "fix the tests",
            "count": 1,
            "timeout": 42.0,
            "worker_type": "terminal-claude",
            "task_type": "general",
            "permission_mode": "acceptEdits",
        },
        repos=[],
    )


@pytest.mark.req(["REQ-CAPSTATE-002"])
async def test_emit_worker_node_with_repos_forwards_repos_and_omits_count(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """With repos, count is omitted so the adapter's len(repos) default applies."""
    _register(adapters)
    spec = NodeSpec(
        node_id="n-worker",
        engine_id="worker",
        capability_id="engine:terminal-execution",
        trace_id=TraceId("0" * 32),
        prompt="fix the tests",
        repos=("/repos/a", "/repos/b"),
    )
    await emit_node_dispatch.emit_worker_node(spec, fake_mcp)
    call = adapters["worker"].execute.await_args
    assert call is not None
    assert call.kwargs["repos"] == ["/repos/a", "/repos/b"]
    assert "count" not in call.kwargs["task"]
    assert call.kwargs["task"]["prompt"] == "fix the tests"


def _worker_manager_with_result() -> MagicMock:
    """A stub worker manager whose one completed worker returns a result."""
    manager = MagicMock()
    manager.submit_workers = AsyncMock(return_value=["w0"])
    manager.execute_batch = AsyncMock(
        return_value={
            "w0": WorkerResult(
                worker_id="w0",
                status=WorkerStatus.COMPLETED,
                output="fixed",
                duration_seconds=1.5,
            )
        }
    )
    return manager


@pytest.mark.req(["REQ-CAPSTATE-002"])
async def test_emit_worker_node_real_adapter_accepts_empty_repos(
    fake_mcp: _FakeMCPClient,
) -> None:
    """Real worker validation accepts empty repos and maps dict results to io_out."""
    manager = _worker_manager_with_result()
    adapter = WorkerOrchestratorAdapter(worker_manager=manager)
    adapters: dict[str, OrchestratorAdapter] = {"worker": adapter}
    emit_node_dispatch.register(adapters)
    spec = NodeSpec(
        node_id="n-worker",
        engine_id="worker",
        capability_id="engine:terminal-execution",
        trace_id=TraceId("0" * 32),
        prompt="fix the tests",
    )
    handle = await emit_node_dispatch.emit_worker_node(spec, fake_mcp)
    assert handle.status == "completed"
    assert handle.error is None
    submit_args = manager.submit_workers.await_args
    assert submit_args is not None
    assert submit_args.args[1] == ["fix the tests"]
    assert submit_args.kwargs["permission_mode"] == "acceptEdits"
    persisted = json.loads(
        fake_mcp.store[f"envelopes/{'0' * 32}/{handle.envelope_id}"].decode()
    )
    assert persisted["io_out"]["result_w0"].startswith("status='completed'")


@pytest.mark.req(["REQ-CAPSTATE-002"])
async def test_emit_worker_node_validation_error_persists_failed_envelope(
    fake_mcp: _FakeMCPClient,
) -> None:
    """The adapter's ValueError contract failure becomes a failed envelope."""
    manager = _worker_manager_with_result()
    adapter = WorkerOrchestratorAdapter(worker_manager=manager)
    adapters: dict[str, OrchestratorAdapter] = {"worker": adapter}
    emit_node_dispatch.register(adapters)
    spec = NodeSpec(
        node_id="n-worker",
        engine_id="worker",
        capability_id="engine:terminal-execution",
        trace_id=TraceId("0" * 32),
        prompt="",
    )
    handle = await emit_node_dispatch.emit_worker_node(spec, fake_mcp)
    assert handle.status == "failed"
    assert handle.error is not None
    assert "prompt" in handle.error
    persisted = json.loads(
        fake_mcp.store[f"envelopes/{'0' * 32}/{handle.envelope_id}"].decode()
    )
    assert "prompt" in persisted["io_out"]["error"]


async def test_emit_prefect_node_surfaces_flow_run_id(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """Prefect dispatcher reads ``flow_run_id`` from the response into NodeHandle."""
    adapters["prefect"].execute.return_value = {
        "status": "completed",
        "results": [{"status": "completed"}],
        "flow_run_id": "flow-abc",
    }
    _register(adapters)
    spec = NodeSpec(
        node_id="n-prefect",
        engine_id="prefect",
        capability_id="engine:durable-flow",
        trace_id=TraceId("0" * 32),
        prompt="hi",
    )
    handle = await emit_node_dispatch.emit_prefect_node(spec, fake_mcp)
    assert handle.engine_id == "prefect"
    assert handle.status == "completed"
    assert handle.flow_run_id == "flow-abc"
    assert handle.error is None


async def test_emit_hatchet_node_surfaces_run_id(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """Hatchet dispatcher reads ``run_id`` from the response into NodeHandle."""
    adapters["hatchet"].execute.return_value = {
        "status": "completed",
        "results": [{"status": "completed"}],
        "run_id": "run-xyz",
    }
    _register(adapters)
    spec = NodeSpec(
        node_id="n-hatchet",
        engine_id="hatchet",
        capability_id="engine:durable-flow",
        trace_id=TraceId("0" * 32),
        prompt="hi",
    )
    handle = await emit_node_dispatch.emit_hatchet_node(spec, fake_mcp)
    assert handle.engine_id == "hatchet"
    assert handle.flow_run_id == "run-xyz"


async def test_emit_pydantic_ai_node_handles_missing_dep_group(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the ``ai`` PEP 735 group is not installed the dispatcher returns a ``failed`` handle and persists the error in ``io_out``."""
    # Force the lazy import to fail by hiding the module.
    monkeypatch.setitem(
        __import__("sys").modules, "mahavishnu.agents.pydantic_ai", None
    )
    adapters.pop("pydantic_ai", None)
    _register(adapters)
    spec = NodeSpec(
        node_id="n-pai",
        engine_id="pydantic_ai",
        capability_id="engine:durable-flow",
        trace_id=TraceId("0" * 32),
        prompt="hi",
    )
    handle = await emit_node_dispatch.emit_pydanticai_node(spec, fake_mcp)
    assert handle.status == "failed"
    assert handle.error is not None
    assert "uv sync --group ai" in handle.error
    # Failure envelope was still persisted (so observability is preserved).
    keys = [k for k in fake_mcp.store if k.startswith(f"envelopes/{'0' * 32}/")]
    assert len(keys) == 1
    persisted = json.loads(fake_mcp.store[keys[0]].decode())
    assert "dependency group not installed" in persisted["io_out"]["error"]


async def test_dispatch_persists_envelope_io_out(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """The persisted envelope carries the stringified per-repo results under ``io_out.result_<i>``."""
    adapters["prefect"].execute.return_value = {
        "status": "completed",
        "results": [{"status": "completed", "output": "out-1"}],
        "flow_run_id": "fr-1",
    }
    _register(adapters)
    eid = await emit_node(
        node=_make_node("prefect"),
        trace_id=TraceId("0" * 32),
        mcp=fake_mcp,
        prompt="x",
    )
    persisted = json.loads(fake_mcp.store[f"envelopes/{'0' * 32}/{eid}"].decode())
    assert persisted["engine_id"] == "prefect"
    assert persisted["io_out"]["result_0"].startswith("status=")


async def test_emit_node_unsupported_engine_raises(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """An unknown engine_id raises ``NotImplementedError`` with a grep-friendly message."""
    _register(adapters)
    with pytest.raises(
        NotImplementedError, match="per-engine emit_node dispatch not registered"
    ):
        await emit_node(
            node=_make_node("unknown-engine"),
            trace_id=TraceId("0" * 32),
            mcp=fake_mcp,
            prompt="x",
        )


async def test_emit_node_persists_failed_envelope_on_adapter_exception(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """An adapter ``execute()`` exception still persists the error in ``io_out``."""
    adapters["prefect"].execute.side_effect = AgnoError("kaboom")
    _register(adapters)
    eid = await emit_node(
        node=_make_node("prefect"),
        trace_id=TraceId("0" * 32),
        mcp=fake_mcp,
        prompt="x",
    )
    persisted = json.loads(fake_mcp.store[f"envelopes/{'0' * 32}/{eid}"].decode())
    assert "kaboom" in persisted["io_out"]["error"]


async def test_emit_node_propagates_unexpected_adapter_exception(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """A non-typed adapter bug propagates instead of becoming an envelope."""
    adapters["prefect"].execute.side_effect = RuntimeError("bug")
    _register(adapters)

    with pytest.raises(RuntimeError, match="bug"):
        await emit_node(
            node=_make_node("prefect"),
            trace_id=TraceId("0" * 32),
            mcp=fake_mcp,
            prompt="x",
        )
    assert fake_mcp.store == {}


async def test_emit_node_propagates_valueerror_from_non_worker_engine(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """``ValueError`` tolerance is worker-only; other engines let it propagate."""
    adapters["prefect"].execute.side_effect = ValueError("bad prefect task")
    _register(adapters)

    with pytest.raises(ValueError, match="bad prefect task"):
        await emit_node(
            node=_make_node("prefect"),
            trace_id=TraceId("0" * 32),
            mcp=fake_mcp,
            prompt="x",
        )
    assert fake_mcp.store == {}


# ---------------------------------------------------------------------------
# Level-by-level DAG dispatch (Phase 5 Step 5.6)
# ---------------------------------------------------------------------------


async def test_dispatch_dag_waves_level_by_level(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DAG with one root A and two children B, C dispatches as two waves via asyncio.gather."""
    _register(adapters)
    a = DAGNode(
        node_id="A",
        engine_id="prefect",
        capability_id="engine:durable-flow",
        inputs=TypeSchema(),
        outputs=TypeSchema(),
    )
    b = DAGNode(
        node_id="B",
        engine_id="hatchet",
        capability_id="engine:durable-flow",
        inputs=TypeSchema(),
        outputs=TypeSchema(),
    )
    c = DAGNode(
        node_id="C",
        engine_id="agno",
        capability_id="engine:durable-flow",
        inputs=TypeSchema(),
        outputs=TypeSchema(),
    )
    edges = (
        # B and C both depend on A → level-by-level: wave 1 = {A}, wave 2 = {B,C}
        # The DAGEdge type's from_node/to_node are positional here for brevity.
        # We'll build them via the Pydantic constructor.
        __import__("mahavishnu.core.capabilities", fromlist=["DAGEdge"]).DAGEdge(
            from_node="A", to_node="B", via_field="x"
        ),
        __import__("mahavishnu.core.capabilities", fromlist=["DAGEdge"]).DAGEdge(
            from_node="A", to_node="C", via_field="y"
        ),
    )
    dag = __import__(
        "mahavishnu.core.capabilities", fromlist=["ExecutionDAG"]
    ).ExecutionDAG(
        nodes=(a, b, c),
        edges=edges,
        trace_id=TraceId("0" * 32),
    )

    # Capture gather call sizes to assert the second wave is one gather.
    gather_sizes: list[int] = []
    real_gather = asyncio.gather

    def _gathering(*coros: Any, **kwargs: Any) -> Any:
        gather_sizes.append(len(coros))
        return real_gather(*coros, **kwargs)

    monkeypatch.setattr("mahavishnu.core.conductor.asyncio.gather", _gathering)
    envelope_ids = await _dispatch_dag_waves(
        dag,
        trace_id=TraceId("0" * 32),
        mcp=fake_mcp,
        prompt_for_root="root-prompt",
    )
    assert set(envelope_ids.keys()) == {"A", "B", "C"}
    # Two waves: {A} then {B, C}
    assert gather_sizes == [1, 2]
    # Three envelopes persisted
    keys = [k for k in fake_mcp.store if k.startswith(f"envelopes/{'0' * 32}/")]
    assert len(keys) == 3


async def test_emit_worker_node_forwards_worker_type_and_permission_mode(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """A node's worker type and permission mode reach the worker projection."""
    _register(adapters)
    spec = NodeSpec(
        node_id="n-worker",
        engine_id="worker",
        capability_id="engine:terminal-execution",
        trace_id=TraceId("0" * 32),
        prompt="fix the tests",
        worker_type="terminal-claude",
        permission_mode="plan",
        stage_index=1,
        stage_count=2,
        derived_input=True,
        workflow_id="wf_test_workflow",
    )
    handle = await emit_node_dispatch.emit_worker_node(spec, fake_mcp)
    task = adapters["worker"].execute.await_args.kwargs["task"]
    assert task["worker_type"] == "terminal-claude"
    assert task["permission_mode"] == "plan"
    assert handle.stage_index == 1
    assert handle.stage_count == 2
    assert handle.derived_input is True
    assert handle.workflow_id == "wf_test_workflow"
    persisted = json.loads(
        fake_mcp.store[f"envelopes/{'0' * 32}/{handle.envelope_id}"].decode()
    )
    assert persisted["stage_index"] == 1
    assert persisted["stage_count"] == 2
    assert persisted["derived_input"] is True
    assert persisted["permission_mode"] == "plan"
    assert persisted["workflow_id"] == "wf_test_workflow"


async def test_emit_worker_node_resolves_a_worker_type_engine_id(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """A capability node named by worker type dispatches through the worker leg."""
    _register(adapters)
    spec = NodeSpec(
        node_id="n-pax",
        engine_id="terminal-pax",
        capability_id="worker:bash",
        trace_id=TraceId("0" * 32),
        prompt="say pong",
    )
    handle = await emit_node_dispatch.emit_worker_node(spec, fake_mcp)
    assert handle.engine_id == "terminal-pax"
    task = adapters["worker"].execute.await_args.kwargs["task"]
    assert task["worker_type"] == "terminal-pax"
    assert task["permission_mode"] == "read-only"


async def test_dispatch_dag_waves_threads_upstream_output_into_prompt(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """A downstream node receives its upstream output as delimited quoted data."""
    from mahavishnu.core.capabilities import ExecutionDAG
    from mahavishnu.core.conductor import _dispatch_dag_waves
    from mahavishnu.core.conductor_types import NodeControl

    adapters["prefect"].execute.return_value = {
        "status": "completed",
        "results": [{"status": "completed", "output": "UPSTREAM_OUTPUT"}],
    }
    _register(adapters)
    a = DAGNode(
        node_id="A",
        engine_id="prefect",
        capability_id="engine:durable-flow",
        inputs=TypeSchema(),
        outputs=TypeSchema(),
    )
    b = DAGNode(
        node_id="B",
        engine_id="worker",
        capability_id="engine:terminal-execution",
        inputs=TypeSchema(),
        outputs=TypeSchema(),
    )
    dag = ExecutionDAG(
        nodes=(a, b),
        edges=(DAGEdge(from_node="A", to_node="B", via_field="output"),),
        trace_id=TraceId("0" * 32),
    )
    controls = {
        "A": NodeControl(stage_index=0, stage_count=2, stage_name="engine"),
        "B": NodeControl(
            stage_index=1,
            stage_count=2,
            stage_name="worker",
            worker_type="terminal-claude",
            permission_mode="plan",
        ),
    }
    await _dispatch_dag_waves(
        dag,
        trace_id=TraceId("0" * 32),
        mcp=fake_mcp,
        prompt_for_root="root",
        node_prompts={"A": "make a task", "B": "carry it out"},
        node_controls=controls,
    )
    worker_task = adapters["worker"].execute.await_args.kwargs["task"]
    assert "UPSTREAM_OUTPUT" in worker_task["prompt"]
    assert "carry it out" in worker_task["prompt"]
    assert worker_task["permission_mode"] == "plan"


async def test_dispatch_dag_waves_fails_stage_without_output(
    adapters: dict[str, MagicMock],
    fake_mcp: _FakeMCPClient,
) -> None:
    """A completed stage with no output fails and its downstream never runs."""
    from mahavishnu.core.capabilities import ExecutionDAG
    from mahavishnu.core.conductor import StageExecutionError, _dispatch_dag_waves
    from mahavishnu.core.conductor_types import NodeControl

    adapters["prefect"].execute.return_value = {
        "status": "completed",
        "results": [{"status": "completed"}],
    }
    _register(adapters)
    a = DAGNode(
        node_id="A",
        engine_id="prefect",
        capability_id="engine:durable-flow",
        inputs=TypeSchema(),
        outputs=TypeSchema(),
    )
    b = DAGNode(
        node_id="B",
        engine_id="worker",
        capability_id="engine:terminal-execution",
        inputs=TypeSchema(),
        outputs=TypeSchema(),
    )
    dag = ExecutionDAG(
        nodes=(a, b),
        edges=(DAGEdge(from_node="A", to_node="B", via_field="output"),),
        trace_id=TraceId("0" * 32),
    )
    with pytest.raises(StageExecutionError) as excinfo:
        await _dispatch_dag_waves(
            dag,
            trace_id=TraceId("0" * 32),
            mcp=fake_mcp,
            prompt_for_root="root",
            node_controls={
                "A": NodeControl(stage_index=0, stage_count=2, stage_name="engine"),
                "B": NodeControl(stage_index=1, stage_count=2, stage_name="worker"),
            },
        )
    assert excinfo.value.stage_index == 0
    assert excinfo.value.stage_count == 2
    assert adapters["worker"].execute.await_count == 0


async def test_emit_pydantic_ai_node_fails_closed_when_disabled(
    fake_mcp: _FakeMCPClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The adapters.pydantic_ai_enabled gate keeps the emit-node path unreachable."""
    import types

    monkeypatch.delitem(emit_node_dispatch._REGISTRY, "pydantic_ai", raising=False)
    monkeypatch.setattr(
        "mahavishnu.core.config.get_settings",
        lambda *a, **k: types.SimpleNamespace(
            adapters=types.SimpleNamespace(pydantic_ai_enabled=False)
        ),
    )
    spec = NodeSpec(
        node_id="n-pai-disabled",
        engine_id="pydantic_ai",
        capability_id="engine:durable-flow",
        trace_id=TraceId("0" * 32),
        prompt="hi",
    )

    handle = await emit_node_dispatch.emit_pydanticai_node(spec, fake_mcp)

    assert handle.status == "failed"
    assert "disabled" in (handle.error or "")
    assert "pydantic_ai" not in emit_node_dispatch._REGISTRY


async def test_emit_pydantic_ai_node_wires_dlq_and_broadcaster(
    fake_mcp: _FakeMCPClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    """The production construction site injects the DLQ and pool broadcaster."""
    import types

    from mahavishnu.core.dead_letter_queue import DeadLetterQueue
    from mahavishnu.pools.websocket import WebSocketBroadcaster

    captured: dict[str, Any] = {}

    class _FakePydanticAIAdapter:
        def __init__(
            self,
            settings: Any,
            *,
            dead_letter_queue: Any = None,
            event_broadcaster: Any = None,
        ) -> None:
            self.settings = settings
            captured["dead_letter_queue"] = dead_letter_queue
            captured["event_broadcaster"] = event_broadcaster

        async def initialize(self) -> None:
            self._initialized = True

        async def execute(
            self, task: dict[str, Any], repos: list[str]
        ) -> dict[str, Any]:
            captured["task"] = task
            return {"status": "completed", "results": []}

    monkeypatch.delitem(emit_node_dispatch._REGISTRY, "pydantic_ai", raising=False)
    monkeypatch.setattr(
        "mahavishnu.agents.pydantic_ai.PydanticAIAdapter",
        _FakePydanticAIAdapter,
    )
    monkeypatch.setattr(
        "mahavishnu.core.dlq_integration.DLQ_STATE_PATH",
        tmp_path / "dlq.json",
    )
    monkeypatch.setattr(
        "mahavishnu.core.config.get_settings",
        lambda *a, **k: types.SimpleNamespace(
            adapters=types.SimpleNamespace(pydantic_ai_enabled=True),
            dlq=types.SimpleNamespace(
                max_size=100,
                fail_on_opensearch_unavailable=False,
            ),
        ),
    )
    spec = NodeSpec(
        node_id="n-pai-wired",
        engine_id="pydantic_ai",
        capability_id="engine:durable-flow",
        trace_id=cast("Any", "0" * 32),
        prompt="hi",
        timeout_seconds=45,
    )
    handle = await emit_node_dispatch.emit_pydanticai_node(spec, cast("Any", fake_mcp))

    assert handle.status == "completed"
    assert isinstance(captured["dead_letter_queue"], DeadLetterQueue)
    assert isinstance(captured["event_broadcaster"], WebSocketBroadcaster)
    assert captured["task"]["timeout_seconds"] == 45


async def test_emit_pydantic_ai_node_reuses_app_dlq(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    """Runtime wiring reuses the app-owned DLQ instead of opening a second one."""
    import types

    from mahavishnu.core.dead_letter_queue import DeadLetterQueue

    app_dlq = DeadLetterQueue(state_path=tmp_path / "dlq.json")
    monkeypatch.setattr(
        "mahavishnu.core.context.get_app_from_context",
        lambda: types.SimpleNamespace(dlq=app_dlq),
    )
    monkeypatch.setattr(
        "mahavishnu.core.context.get_websocket_server",
        lambda: None,
    )

    dlq, _broadcaster = emit_node_dispatch._pydanticai_runtime()

    assert dlq is app_dlq


async def test_emit_pydantic_ai_node_shares_fallback_dlq(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Outside an app, runtime wiring reuses one in-memory DLQ (no state file)."""
    from mahavishnu.core.dead_letter_queue import DeadLetterQueue

    monkeypatch.setattr(
        "mahavishnu.core.context.get_app_from_context",
        lambda: None,
    )
    monkeypatch.setattr(
        "mahavishnu.core.context.get_websocket_server",
        lambda: None,
    )

    first, _ = emit_node_dispatch._pydanticai_runtime()
    second, _ = emit_node_dispatch._pydanticai_runtime()

    assert isinstance(first, DeadLetterQueue)
    assert first is second
    assert first._state_path is None


async def test_emit_pydantic_ai_node_initializes_bootstrapped_adapter(
    fake_mcp: _FakeMCPClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    """A registered bootstrap adapter is runtime-bound and initialized on dispatch."""
    import types

    calls: dict[str, Any] = {}

    class _FakePydanticAIAdapter:
        def __init__(self) -> None:
            self._initialized = False

        def bind_runtime(
            self,
            *,
            dead_letter_queue: Any = None,
            event_broadcaster: Any = None,
        ) -> None:
            calls["dead_letter_queue"] = dead_letter_queue
            calls["event_broadcaster"] = event_broadcaster

        async def initialize(self) -> None:
            calls["initialized"] = True
            self._initialized = True

        async def execute(
            self, task: dict[str, Any], repos: list[str]
        ) -> dict[str, Any]:
            return {"status": "completed", "results": []}

    instance = _FakePydanticAIAdapter()
    monkeypatch.setattr(
        "mahavishnu.agents.pydantic_ai.PydanticAIAdapter", _FakePydanticAIAdapter
    )
    monkeypatch.setitem(emit_node_dispatch._REGISTRY, "pydantic_ai", instance)
    monkeypatch.setattr(
        "mahavishnu.core.dlq_integration.DLQ_STATE_PATH", tmp_path / "dlq.json"
    )
    monkeypatch.setattr(
        "mahavishnu.core.config.get_settings",
        lambda *a, **k: types.SimpleNamespace(
            adapters=types.SimpleNamespace(pydantic_ai_enabled=True),
            dlq=types.SimpleNamespace(
                max_size=100,
                fail_on_opensearch_unavailable=False,
            ),
        ),
    )
    spec = NodeSpec(
        node_id="n-pai-bootstrap",
        engine_id="pydantic_ai",
        capability_id="engine:durable-flow",
        trace_id=cast("Any", "0" * 32),
        prompt="hi",
    )

    handle = await emit_node_dispatch.emit_pydanticai_node(spec, cast("Any", fake_mcp))

    assert handle.status == "completed"
    assert calls["initialized"] is True
    assert calls["dead_letter_queue"] is not None
    assert calls["event_broadcaster"] is not None


async def test_emit_pydantic_ai_node_persists_initialization_failure(
    fake_mcp: _FakeMCPClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    """Initialization failure persists a failed envelope like sibling paths."""
    import types

    constructed = 0
    init_calls = 0

    class _FailingPydanticAIAdapter:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            nonlocal constructed
            constructed += 1
            self._initialized = False

        async def initialize(self) -> None:
            nonlocal init_calls
            init_calls += 1
            raise RuntimeError("mcp server failed to start")

    monkeypatch.delitem(emit_node_dispatch._REGISTRY, "pydantic_ai", raising=False)
    monkeypatch.setattr(
        "mahavishnu.agents.pydantic_ai.PydanticAIAdapter",
        _FailingPydanticAIAdapter,
    )
    monkeypatch.setattr(
        "mahavishnu.core.dlq_integration.DLQ_STATE_PATH", tmp_path / "dlq.json"
    )
    monkeypatch.setattr(
        "mahavishnu.core.config.get_settings",
        lambda *a, **k: types.SimpleNamespace(
            adapters=types.SimpleNamespace(pydantic_ai_enabled=True),
            dlq=types.SimpleNamespace(
                max_size=100,
                fail_on_opensearch_unavailable=False,
            ),
        ),
    )
    spec = NodeSpec(
        node_id="n-pai-init-fail",
        engine_id="pydantic_ai",
        capability_id="engine:durable-flow",
        trace_id=cast("Any", "0" * 32),
        prompt="hi",
    )

    handle = await emit_node_dispatch.emit_pydanticai_node(spec, cast("Any", fake_mcp))

    assert handle.status == "failed"
    assert "initialization failed" in (handle.error or "")
    keys = [k for k in fake_mcp.store if k.startswith(f"envelopes/{'0' * 32}/")]
    assert len(keys) == 1
    persisted = json.loads(fake_mcp.store[keys[0]].decode())
    assert "initialization failed" in persisted["io_out"]["error"]
    assert "pydantic_ai" not in emit_node_dispatch._REGISTRY

    second = await emit_node_dispatch.emit_pydanticai_node(spec, cast("Any", fake_mcp))

    assert second.status == "failed"
    assert init_calls == 1
    assert constructed == 1


async def test_emit_pydantic_ai_node_serialises_concurrent_construction(
    fake_mcp: _FakeMCPClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
) -> None:
    """Concurrent pydantic_ai nodes construct and initialize the adapter once."""
    import types

    constructed = 0

    class _SlowPydanticAIAdapter:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            nonlocal constructed
            constructed += 1
            self._initialized = False

        async def initialize(self) -> None:
            await asyncio.sleep(0.02)
            self._initialized = True

        async def execute(
            self, task: dict[str, Any], repos: list[str]
        ) -> dict[str, Any]:
            return {"status": "completed", "results": []}

    monkeypatch.delitem(emit_node_dispatch._REGISTRY, "pydantic_ai", raising=False)
    monkeypatch.setattr(
        "mahavishnu.agents.pydantic_ai.PydanticAIAdapter",
        _SlowPydanticAIAdapter,
    )
    monkeypatch.setattr(
        "mahavishnu.core.dlq_integration.DLQ_STATE_PATH", tmp_path / "dlq.json"
    )
    monkeypatch.setattr(
        "mahavishnu.core.config.get_settings",
        lambda *a, **k: types.SimpleNamespace(
            adapters=types.SimpleNamespace(pydantic_ai_enabled=True),
            dlq=types.SimpleNamespace(
                max_size=100,
                fail_on_opensearch_unavailable=False,
            ),
        ),
    )
    specs = [
        NodeSpec(
            node_id=f"n-pai-{index}",
            engine_id="pydantic_ai",
            capability_id="engine:durable-flow",
            trace_id=cast("Any", "0" * 32),
            prompt="hi",
        )
        for index in range(2)
    ]

    handles = await asyncio.gather(
        *(
            emit_node_dispatch.emit_pydanticai_node(spec, cast("Any", fake_mcp))
            for spec in specs
        )
    )

    assert constructed == 1
    assert [handle.status for handle in handles] == ["completed", "completed"]


async def test_dispatch_persists_error_from_failed_result_dict(
    adapters: dict[str, MagicMock], fake_mcp: _FakeMCPClient
) -> None:
    """A returned failed status still records its error in the envelope."""
    adapters["prefect"].execute.return_value = {
        "status": "failed",
        "error": "401 Unauthorized",
        "output": None,
    }
    _register(adapters)

    eid = await emit_node(
        node=_make_node("prefect"),
        trace_id=TraceId("0" * 32),
        mcp=fake_mcp,
        prompt="x",
    )

    persisted = json.loads(fake_mcp.store[f"envelopes/{'0' * 32}/{eid}"].decode())
    assert persisted["io_out"]["error"] == "401 Unauthorized"


def test_pydanticai_lock_is_per_event_loop() -> None:
    """Each event loop gets its own pydantic_ai dispatch lock."""

    async def _get_lock() -> asyncio.Lock:
        return emit_node_dispatch._pydanticai_lock()

    first = asyncio.run(_get_lock())
    second = asyncio.run(_get_lock())

    assert first is not second
