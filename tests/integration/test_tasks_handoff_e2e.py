"""End-to-end integration test for the task->workflow handoff and its
outcome write-back.

Two things are asserted here, and both are about RESULTS rather than
about names:

* a real dispatch produces a real ``workflow_id`` and binds it to the
  task through session-buddy's typed link channel;
* when that workflow finishes, its OUTCOME is written back to the task
  — the task is closed with a non-empty outcome summary, and a repeat
  observation of the same workflow writes once.

``docs/decisions/mcp-backend-wiring-discipline.md`` §4 requires an
integration test per registered tool that asserts NON-EMPTY results.
Counting tool names is not that: it passes when the tool is merely
registered, and stays green if the dispatch returns nothing, links
nothing, and writes nothing back.

The live session-buddy server is exercised READ-ONLY, to pin the wire
names the write-back uses. No live task is created, updated or closed.

Implements: REQ-TASKLINK-010
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from mcp_common.fastmcp import FastMCP
import pytest

from mahavishnu.core.workflow_execution import (
    finalize_workflow_execution,
    notify_workflow_completion,
)
from mahavishnu.mcp.tools import tasks_handoff
from mahavishnu.mcp.tools.tasks_handoff import (
    _HANDOFF_RATE_LIMITER,
    register_tasks_handoff_tools,
)
from mahavishnu.mcp.tools.tasks_handoff_gate import (
    tasks_handoff_to_workflow_available,
)

#: A task id in the shape session-buddy mints.
_TASK_ID = "t-" + "b" * 32

#: A workflow id in the shape mahavishnu mints for an AI_TASK dispatch.
_WORKFLOW_ID = "wf_0123abcd_ai_task"

#: The repository the dispatch is scoped to. Derived from this file's
#: own location so the path is correct on every machine.
_REPO = str(Path(__file__).resolve().parents[2])


# =============================================================================
# Stubs
# =============================================================================


class _RecordingSessionBuddy:
    """A stand-in for the session-buddy task client.

    Records every call, so a test can assert what actually reached
    session-buddy. The tool's own return value does not prove the
    back-link happened, and the write-back is invisible from the tool's
    side entirely — it happens later, when the workflow finishes.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.linked: list[tuple[str, str]] = []
        self.completed: list[dict[str, Any]] = []
        self.updated: list[dict[str, Any]] = []

    async def tasks_get(self, task_id: str) -> dict[str, Any]:
        self.calls.append(("tasks_get", {"task_id": task_id}))
        return {
            "id": task_id,
            "content": "verify the outcome write-back",
            "owner": "user:les",
            "visibility": "private",
            "status": "open",
            "workflow_id": None,
            "metadata": {"repo": _REPO},
        }

    async def tasks_link_workflow(
        self, task_id: str, workflow_id: str
    ) -> dict[str, Any]:
        self.calls.append(
            ("tasks_link_workflow", {"task_id": task_id, "workflow_id": workflow_id})
        )
        self.linked.append((task_id, workflow_id))
        return {"id": task_id, "workflow_id": workflow_id}

    async def tasks_complete(
        self, task_id: str, result_notes: str | None = None
    ) -> dict[str, Any]:
        self.calls.append(
            ("tasks_complete", {"task_id": task_id, "result_notes": result_notes})
        )
        self.completed.append({"task_id": task_id, "result_notes": result_notes})
        return {"id": task_id, "status": "done"}

    async def tasks_update(
        self, task_id: str, request: dict[str, Any]
    ) -> dict[str, Any]:
        self.calls.append(("tasks_update", {"task_id": task_id, "request": request}))
        self.updated.append({"task_id": task_id, "request": request})
        return {"id": task_id, "status": request.get("status")}


class _GenericPathSessionBuddy:
    """The narrow adapter's shape as it exists today.

    ``tasks_session_buddy_client.py`` exposes ``tasks_get`` and
    ``tasks_link_workflow`` — and NOT ``tasks_complete`` /
    ``tasks_update`` — so the write-back has to reach them through the
    adapter's generic call path. This stub pins the WIRE names that
    path uses; the live server check below pins them against the
    running server.
    """

    def __init__(self) -> None:
        self.generic_calls: list[tuple[str, dict[str, Any]]] = []

    async def tasks_get(self, task_id: str) -> dict[str, Any]:
        return {
            "id": task_id,
            "content": "verify the outcome write-back",
            "owner": "user:les",
            "status": "open",
            "metadata": {"repo": _REPO},
        }

    async def tasks_link_workflow(
        self, task_id: str, workflow_id: str
    ) -> dict[str, Any]:
        return {"id": task_id, "workflow_id": workflow_id}

    async def _call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.generic_calls.append((tool, arguments))
        return {"ok": True}


async def _fake_dispatch(
    *,
    prompt: str,
    adapter: str = "prefect",
    repo: str | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Stand in for the durable dispatch; returns a real-shaped envelope."""
    return {
        "workflow_id": _WORKFLOW_ID,
        "status": "running",
        "adapter": adapter,
        "repos_processed": 1,
        "successful_repos": 0,
        "failed_repos": 0,
    }


class _StubWorkflowStateManager:
    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []

    async def update(self, **kwargs: Any) -> None:
        self.updates.append(kwargs)


class _StubOpenSearch:
    async def log_workflow_completion(self, **kwargs: Any) -> None:
        return None


class _StubApp:
    """The slice of ``MahavishnuApp`` that ``finalize_workflow_execution`` touches."""

    def __init__(self) -> None:
        self.workflow_state_manager = _StubWorkflowStateManager()
        self.opensearch_integration = _StubOpenSearch()
        self.config = SimpleNamespace(
            session=SimpleNamespace(enabled=False),
            qc=SimpleNamespace(enabled=False),
            max_concurrent_workflows=4,
        )
        self.active_workflows: set[str] = set()
        self.session_buddy = None
        self.qc = None

    def _update_workflow_runtime_gauges(self) -> None:
        return None


# =============================================================================
# Fixtures / helpers
# =============================================================================


@pytest.fixture(autouse=True)
def _isolated_handoff_state(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Isolate the module-global state the handoff edge keeps.

    The rate limiter is per-caller and per-process, and the dispatch map
    records workflow->task. Neither may leak between tests.
    """
    _HANDOFF_RATE_LIMITER._requests.clear()
    tasks_handoff._TASK_DISPATCHES.clear()
    monkeypatch.setattr(
        tasks_handoff, "tasks_handoff_to_workflow_available", lambda: True
    )
    yield
    _HANDOFF_RATE_LIMITER._requests.clear()
    tasks_handoff._TASK_DISPATCHES.clear()


async def _call_handoff(mcp: FastMCP, task_id: str = _TASK_ID) -> dict[str, Any]:
    """Invoke the registered tool and return its structured result."""
    result = await mcp.call_tool(
        "mahavishnu_tasks_handoff_to_workflow",
        {"task_id": task_id, "params": {"repo": _REPO}},
    )
    structured = getattr(result, "structured_content", None)
    assert isinstance(structured, dict), (
        f"the handoff tool returned no structured result: {result!r}"
    )
    return structured


def _registered_server(client: Any) -> FastMCP:
    """Register the handoff tool on a fresh FastMCP server."""
    mcp = FastMCP(name="test-handoff-server")
    register_tasks_handoff_tools(
        mcp,
        session_buddy_client=client,
        workflow_dispatch_fn=_fake_dispatch,
    )
    return mcp


async def _finalize(app: _StubApp, workflow_id: str) -> dict[str, Any]:
    """Run the production finalisation path for ``workflow_id``.

    The outcome-persistence writer below it talks to the substrate; the
    notification under test is the next step, so the writer is switched
    off to keep the test hermetic.
    """
    from mahavishnu.core import workflow_execution as we

    original = we._workflow_outcome_v1_enabled
    we._workflow_outcome_v1_enabled = lambda: False
    try:
        return await finalize_workflow_execution(
            app=app,
            workflow_id=workflow_id,
            adapter_name="prefect",
            task={"type": "ai_task"},
            validated_repos=[_REPO],
            execution_time=3.5,
            successful_results=[{"ok": True}],
            errors=[],
            checkpoint_id=None,
        )
    finally:
        we._workflow_outcome_v1_enabled = original


# =============================================================================
# Registration
# =============================================================================


@pytest.mark.integration
async def test_tasks_handoff_to_workflow_registration_idempotent() -> None:
    """Registering twice does not duplicate the tool.

    The T17 factory's @mcp.tool() decorator must dedupe re-registrations
    so the tool list stays stable across FastMCP server reuses.

    This is the ONE test that exercises the real registration path, so
    it runs against the real contract gate: when the installed
    session-buddy does not carry the task-system contract the edge
    needs (``session-buddy>=0.38.1``), the tool is deliberately NOT
    registered and this test says so.
    """
    if not tasks_handoff_to_workflow_available():
        pytest.skip(
            "the installed session-buddy does not expose the task-system "
            "contract the handoff edge needs (session-buddy>=0.38.1) — the "
            "handoff tool is deliberately not registered in this environment"
        )

    mcp = FastMCP(name="test-handoff-server")
    register_tasks_handoff_tools(mcp)
    register_tasks_handoff_tools(mcp)  # second call should be idempotent

    # FastMCP 4.x exposes the registered tool set via list_tools(); the
    # v1 ``_tool_manager._tools`` private dict was removed in 3.x.
    tool_names = [t.name for t in await mcp.list_tools()]
    assert tool_names.count("mahavishnu_tasks_handoff_to_workflow") == 1


# =============================================================================
# The dispatch edge produces a real workflow id
# =============================================================================


@pytest.mark.integration
async def test_handoff_produces_a_workflow_id_and_links_it_to_the_task() -> None:
    """A real dispatch returns a real workflow id and binds it.

    The wiring-discipline §4 rule is "assert non-empty results": the
    envelope must carry the workflow id the dispatch produced, and the
    task must be bound to that id through the typed link channel.
    """
    client = _RecordingSessionBuddy()
    mcp = _registered_server(client)

    result = await _call_handoff(mcp)

    assert result["task_id"] == _TASK_ID
    assert result["workflow_id"] == _WORKFLOW_ID
    assert result["adapter"] == "prefect"
    assert result["status"] == "running"

    # The back-link went through the typed channel, with the id the
    # dispatch produced.
    assert client.linked == [(_TASK_ID, _WORKFLOW_ID)]


# =============================================================================
# The outcome write-back
# =============================================================================


@pytest.mark.integration
async def test_a_finished_workflow_writes_its_outcome_back_to_the_task() -> None:
    """The workflow's outcome reaches the task that dispatched it.

    The back-link records WHICH workflow a task runs under; the
    write-back records HOW IT WENT. Without this the task stays
    ``open`` with a workflow id and no result, forever.
    """
    client = _RecordingSessionBuddy()
    mcp = _registered_server(client)

    await _call_handoff(mcp)
    await notify_workflow_completion(
        workflow_id=_WORKFLOW_ID,
        status="completed",
        outcome={
            "status": "completed",
            "adapter": "prefect",
            "repos_processed": 2,
            "successful_repos": 2,
            "failed_repos": 0,
            "execution_time_seconds": 12.5,
            "errors": [],
        },
    )

    assert len(client.completed) == 1
    note = client.completed[0]["result_notes"]
    assert client.completed[0]["task_id"] == _TASK_ID
    # Non-empty, and it names the workflow and the outcome.
    assert note
    assert _WORKFLOW_ID in note
    assert "completed" in note
    assert "2 repo(s) processed" in note

    # The write-back never carries a workflow id and never writes the
    # metadata bag: `tasks_update` REPLACES that bag, and the
    # workflow_id field is server-set by `tasks_link_workflow` alone
    # (REQ-TASKLINK-005).
    assert "workflow_id" not in client.completed[0]
    for call in client.calls:
        assert "workflow_id" not in call[1] or call[0] == "tasks_link_workflow"


@pytest.mark.integration
async def test_repeated_completion_writes_the_outcome_back_once() -> None:
    """A workflow observed complete twice writes the outcome once.

    The sweeper re-links tasks and a workflow can be observed complete
    more than once. A repeated write must not corrupt the task.
    """
    client = _RecordingSessionBuddy()
    mcp = _registered_server(client)

    await _call_handoff(mcp)
    outcome = {
        "status": "completed",
        "adapter": "prefect",
        "repos_processed": 1,
        "successful_repos": 1,
        "failed_repos": 0,
        "execution_time_seconds": 1.0,
        "errors": [],
    }
    await notify_workflow_completion(_WORKFLOW_ID, "completed", outcome)
    await notify_workflow_completion(_WORKFLOW_ID, "completed", outcome)

    assert len(client.completed) == 1
    assert client.updated == []


@pytest.mark.integration
async def test_a_failed_workflow_blocks_the_task_rather_than_closing_it() -> None:
    """A failed workflow leaves the task actionable.

    Marking a task ``done`` when its workflow failed would report work
    as finished that did not happen.
    """
    client = _RecordingSessionBuddy()
    mcp = _registered_server(client)

    await _call_handoff(mcp)
    await notify_workflow_completion(
        workflow_id=_WORKFLOW_ID,
        status="failed",
        outcome={
            "status": "failed",
            "adapter": "prefect",
            "error": "AdapterError: adapter execution failed",
            "error_type": "AdapterError",
        },
    )

    assert client.completed == []
    assert len(client.updated) == 1
    request = client.updated[0]["request"]
    assert request["status"] == "blocked"
    assert request["result_notes"]
    assert "AdapterError" in request["result_notes"]
    # The metadata bag is never written: `tasks_update` replaces it.
    assert "metadata" not in request


@pytest.mark.integration
async def test_the_write_back_reaches_session_buddy_through_the_generic_path() -> None:
    """The narrow adapter's generic call path carries the write-back.

    ``tasks_session_buddy_client.py`` exposes ``tasks_get`` and
    ``tasks_link_workflow`` — not ``tasks_complete`` /
    ``tasks_update`` — so the write-back reaches them through the
    adapter's generic path. This pins the WIRE names it uses; the live
    check below pins them against the running server.
    """
    client = _GenericPathSessionBuddy()
    mcp = _registered_server(client)

    await _call_handoff(mcp)
    await notify_workflow_completion(
        workflow_id=_WORKFLOW_ID,
        status="completed",
        outcome={"status": "completed", "repos_processed": 1},
    )

    tool_names = [name for name, _ in client.generic_calls]
    assert "session_buddy_tasks_complete" in tool_names
    complete_args = next(
        args for name, args in client.generic_calls if name.endswith("_complete")
    )
    assert complete_args["task_id"] == _TASK_ID
    assert complete_args["result_notes"]


@pytest.mark.integration
async def test_finalization_ignores_a_workflow_no_task_dispatched() -> None:
    """A workflow no task dispatched writes nothing back.

    The finalisation path is shared by every workflow in the fleet, so
    the write-back must be scoped to the workflows the task edge
    actually dispatched.
    """
    client = _RecordingSessionBuddy()
    _registered_server(client)

    app = _StubApp()
    result = await _finalize(app, _WORKFLOW_ID)

    assert result["status"] == "completed"
    assert result["workflow_id"] == _WORKFLOW_ID
    # No task was dispatched for this workflow id, so there is nothing
    # to write back to.
    assert client.completed == []
    assert client.updated == []


@pytest.mark.integration
async def test_the_production_completion_path_writes_back_after_a_dispatch() -> None:
    """A dispatched workflow's outcome reaches the task through the
    production finalisation path."""
    client = _RecordingSessionBuddy()
    mcp = _registered_server(client)

    await _call_handoff(mcp)

    app = _StubApp()
    await _finalize(app, _WORKFLOW_ID)

    assert len(client.completed) == 1
    assert _WORKFLOW_ID in client.completed[0]["result_notes"]


# =============================================================================
# The live server (read-only)
# =============================================================================


@pytest.mark.integration
async def test_the_live_session_buddy_serves_the_write_back_tools() -> None:
    """Pin the wire names the write-back uses against the live server.

    READ-ONLY: the server's tool list is read. No task is created,
    updated or closed.
    """
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    from mahavishnu.core.config import MahavishnuSettings

    url = MahavishnuSettings().pools.session_buddy_url

    # The live server is optional in CI: an unreachable session-buddy
    # skips this test rather than failing it.
    try:
        async with streamable_http_client(url) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
    except Exception as exc:  # noqa: BLE001, RUF100
        pytest.skip(f"session-buddy is not reachable at {url}: {exc}")

    names = {tool.name for tool in listed.tools}
    assert "session_buddy_tasks_complete" in names, (
        f"the write-back calls {tasks_handoff._TASK_TOOL_COMPLETE!r}, which the "
        f"live session-buddy does not serve"
    )
    assert "session_buddy_tasks_update" in names, (
        f"the write-back calls {tasks_handoff._TASK_TOOL_UPDATE!r}, which the "
        f"live session-buddy does not serve"
    )


@pytest.mark.integration
async def test_the_live_session_buddy_serves_the_lookup_wire_names() -> None:
    """Pin the wire names the LOOKUP uses against the live server.

    The client sends ``session_buddy_tasks_get`` and
    ``session_buddy_tasks_link_workflow``; the bare spellings are not
    served. A client that sends a bare name gets an error result whose
    text is not JSON, which unwraps to ``{}`` — the same shape a caller
    reads as "the task does not exist". That is what broke the handoff.

    READ-ONLY: the server's tool list is read. No task is created,
    updated or closed.
    """
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    from mahavishnu.core.config import MahavishnuSettings
    from mahavishnu.mcp.tools.tasks_session_buddy_client import (
        _SESSION_BUDDY_TASK_TOOLS,
    )

    url = MahavishnuSettings().pools.session_buddy_url

    try:
        async with streamable_http_client(url) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
    except Exception as exc:  # noqa: BLE001, RUF100
        pytest.skip(f"session-buddy is not reachable at {url}: {exc}")

    names = {tool.name for tool in listed.tools}

    # Every tool the client may call is served, under its prefixed name.
    missing = sorted(_SESSION_BUDDY_TASK_TOOLS - names)
    assert not missing, (
        f"the task client calls {missing}, which the live session-buddy does not serve"
    )

    # And the bare spellings are NOT the served names — the drift this
    # pins is the wire name itself, not the payload.
    for bare in (
        "tasks_get",
        "tasks_link_workflow",
        "tasks_complete",
        "tasks_update",
    ):
        assert bare not in names, (
            f"the live session-buddy now serves {bare!r} as well — the "
            f"client's wire-name contract has drifted and needs a look"
        )
