from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.helpers import new_text_message
from a2a.types import a2a_pb2
import httpx
import pytest

from mahavishnu.a2a.server import _get_version, build_a2a_router
from mahavishnu.core.config import A2ASettings
from mahavishnu.core.status import WorkerStatus
from mahavishnu.workers.base import WorkerResult

BASE_URL = "http://testserver"


def _settings(**overrides: object) -> A2ASettings:
    settings = A2ASettings(require_auth=False, base_url=BASE_URL)
    return settings.model_copy(update=overrides)


def _app(
    worker_result: WorkerResult, settings: A2ASettings, auth_token: str | None = None
):  # type: ignore[no-untyped-def]
    """Build the A2A Starlette app with a mock execute_fn."""
    execute_fn = AsyncMock(return_value=worker_result)
    return build_a2a_router(settings, execute_fn, auth_token=auth_token), execute_fn


@asynccontextmanager
async def _client(app, *, token: str | None = None, streaming: bool = False):  # type: ignore[no-untyped-def]
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=BASE_URL,
        headers=headers,
    ) as http:
        card = await A2ACardResolver(http, BASE_URL).get_agent_card()
        factory = ClientFactory(ClientConfig(httpx_client=http, streaming=streaming))
        yield factory.create(card)


def _request(prompt: str, **configuration: object) -> a2a_pb2.SendMessageRequest:
    message = new_text_message(prompt, role=a2a_pb2.ROLE_USER)
    request = a2a_pb2.SendMessageRequest(message=message)
    if configuration:
        request.configuration.CopyFrom(
            a2a_pb2.SendMessageConfiguration(**configuration)
        )
    return request


def _artifact_text(task: a2a_pb2.Task) -> str:
    return "".join(part.text for artifact in task.artifacts for part in artifact.parts)


@pytest.mark.unit
async def test_agent_card_returns_valid_json() -> None:
    app, _ = _app(
        WorkerResult(worker_id="x", status=WorkerStatus.COMPLETED, output=""),
        _settings(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=BASE_URL
    ) as http:
        resp = await http.get("/.well-known/agent-card.json")
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Mahavishnu"
    assert data["capabilities"]["streaming"] is True
    assert data["supportedInterfaces"][0]["url"] == f"{BASE_URL}/"


@pytest.mark.unit
async def test_agent_card_uses_configured_base_url() -> None:
    settings = _settings(base_url="http://a2a.example:9000")
    app, _ = _app(
        WorkerResult(worker_id="x", status=WorkerStatus.COMPLETED, output=""),
        settings,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=BASE_URL
    ) as http:
        data = (await http.get("/.well-known/agent-card.json")).json()
    assert data["supportedInterfaces"][0]["url"] == "http://a2a.example:9000/"


@pytest.mark.unit
async def test_agent_card_advertises_push_notifications_when_enabled() -> None:
    settings = _settings()
    settings.card.capabilities.pushNotifications = True
    app, _ = _app(
        WorkerResult(worker_id="x", status=WorkerStatus.COMPLETED, output=""),
        settings,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=BASE_URL
    ) as http:
        data = (await http.get("/.well-known/agent-card.json")).json()
    assert data["capabilities"]["pushNotifications"] is True


@pytest.mark.unit
async def test_tasks_send_success() -> None:
    result = WorkerResult(
        worker_id="t1",
        status=WorkerStatus.COMPLETED,
        output="task done",
    )
    app, execute_fn = _app(result, _settings())
    async with _client(app) as client:
        events = [event async for event in client.send_message(_request("do work"))]
    task = events[-1].task
    assert task.status.state == a2a_pb2.TASK_STATE_COMPLETED
    assert _artifact_text(task) == "task done"
    execute_fn.assert_awaited_once_with({"prompt": "do work"})


@pytest.mark.unit
async def test_stream_returns_working_and_completed() -> None:
    result = WorkerResult(
        worker_id="t2",
        status=WorkerStatus.COMPLETED,
        output="streamed result",
    )
    app, _ = _app(result, _settings())
    async with _client(app, streaming=True) as client:
        events = [event async for event in client.send_message(_request("stream me"))]
    kinds = [event.WhichOneof("payload") for event in events]
    assert kinds[0] == "task"
    assert "status_update" in kinds
    assert "artifact_update" in kinds
    statuses = [
        event.status_update.status.state
        for event in events
        if event.WhichOneof("payload") == "status_update"
    ]
    assert a2a_pb2.TASK_STATE_WORKING in statuses
    assert a2a_pb2.TASK_STATE_COMPLETED in statuses
    updates = [
        event.artifact_update
        for event in events
        if event.WhichOneof("payload") == "artifact_update"
    ]
    assert updates[-1].last_chunk is True


@pytest.mark.unit
async def test_tasks_send_worker_failure() -> None:
    result = WorkerResult(
        worker_id="t3",
        status=WorkerStatus.FAILED,
        error="ran out of memory",
    )
    app, _ = _app(result, _settings())
    async with _client(app) as client:
        events = [event async for event in client.send_message(_request("risky task"))]
    task = events[-1].task
    assert task.status.state == a2a_pb2.TASK_STATE_FAILED
    assert task.status.message.parts[0].text == "ran out of memory"


@pytest.mark.unit
async def test_empty_prompt_is_rejected() -> None:
    app, execute_fn = _app(
        WorkerResult(worker_id="t4", status=WorkerStatus.COMPLETED, output=""),
        _settings(),
    )
    async with _client(app) as client:
        events = [event async for event in client.send_message(_request("   "))]
    assert events[-1].task.status.state == a2a_pb2.TASK_STATE_REJECTED
    execute_fn.assert_not_awaited()


@pytest.mark.unit
async def test_executor_exception_marks_task_failed() -> None:
    settings = _settings()

    async def boom(task: dict[str, object]) -> WorkerResult:
        raise RuntimeError("worker exploded")

    app = build_a2a_router(settings, boom)
    async with _client(app) as client:
        events = [event async for event in client.send_message(_request("boom"))]
    task = events[-1].task
    assert task.status.state == a2a_pb2.TASK_STATE_FAILED
    assert task.status.message.parts[0].text == "Task execution failed"


@pytest.mark.unit
async def test_timeout_marks_task_failed() -> None:
    settings = _settings(task_timeout_seconds=0.05)

    async def slow(task: dict[str, object]) -> WorkerResult:
        await asyncio.sleep(1.0)
        return WorkerResult(
            worker_id="slow", status=WorkerStatus.COMPLETED, output="late"
        )

    app = build_a2a_router(settings, slow)
    async with _client(app) as client:
        events = [event async for event in client.send_message(_request("slow"))]
    task = events[-1].task
    assert task.status.state == a2a_pb2.TASK_STATE_FAILED
    assert task.status.message.parts[0].text == "Task execution timed out"


@pytest.mark.unit
async def test_bearer_auth_protects_task_endpoints() -> None:
    result = WorkerResult(
        worker_id="t5", status=WorkerStatus.COMPLETED, output="authorized"
    )
    settings = _settings(require_auth=True)
    app, _ = _app(result, settings, auth_token="s3cret")
    # Card is public; JSON-RPC needs the token.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=BASE_URL
    ) as http:
        assert (await http.get("/.well-known/agent-card.json")).status_code == 200
        unauth = await http.post("/", json={})
        assert unauth.status_code == 401
    async with _client(app, token="s3cret") as client:
        events = [event async for event in client.send_message(_request("hi"))]
    assert _artifact_text(events[-1].task) == "authorized"


@pytest.mark.unit
def test_get_version_falls_back_when_metadata_missing() -> None:
    from importlib import metadata

    with patch.object(
        metadata,
        "version",
        side_effect=metadata.PackageNotFoundError("mahavishnu"),
    ):
        assert _get_version() == "0.0.0"


@pytest.mark.unit
def test_get_version_propagates_unexpected_error() -> None:
    from importlib import metadata

    with patch.object(metadata, "version", side_effect=ZeroDivisionError("bug")):
        with pytest.raises(ZeroDivisionError):
            _get_version()
