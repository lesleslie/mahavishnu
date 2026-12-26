from __future__ import annotations

import httpx
import pytest

from mahavishnu.a2a.client import A2AClient, A2AResult
from mahavishnu.a2a.server import build_a2a_router
from mahavishnu.core.config import A2AAgentEntry, A2ASettings
from mahavishnu.core.errors import ErrorCode, MahavishnuError
from mahavishnu.core.status import WorkerStatus
from mahavishnu.workers.base import WorkerResult

REMOTE_URL = "http://remote.test"


def _remote_app(
    result: WorkerResult | None = None,
    *,
    require_auth: bool = False,
    auth_token: str | None = None,
    recorder: list[dict[str, object]] | None = None,
):  # type: ignore[no-untyped-def]
    """Build an A2A app standing in for a remote agent."""
    seen = recorder if recorder is not None else []

    async def execute_fn(task: dict[str, object]) -> WorkerResult:
        seen.append(task)
        return result or WorkerResult(
            worker_id="r1", status=WorkerStatus.COMPLETED, output="remote answer"
        )

    settings = A2ASettings(require_auth=require_auth, base_url=REMOTE_URL)
    app = build_a2a_router(settings, execute_fn, auth_token=auth_token)
    return app, seen


def _entry(**overrides: object) -> A2AAgentEntry:
    data: dict[str, object] = {
        "name": "remote",
        "url": REMOTE_URL,
        "description": "Remote test agent",
    }
    data.update(overrides)
    return A2AAgentEntry(**data)


def _transport(app: object) -> httpx.ASGITransport:
    return httpx.ASGITransport(app=app)


@pytest.mark.unit
async def test_send_task_returns_remote_answer() -> None:
    app, seen = _remote_app()
    client = A2AClient([_entry()], transport=_transport(app))
    result = await client.send_task("remote", "do work")
    assert isinstance(result, A2AResult)
    assert result.agent == "remote"
    assert result.state == "completed"
    assert result.text == "remote answer"
    assert result.task_id
    assert seen == [{"prompt": "do work"}]


@pytest.mark.unit
async def test_send_task_forwards_context_id() -> None:
    app, _ = _remote_app()
    client = A2AClient([_entry()], transport=_transport(app))
    result = await client.send_task("remote", "hi", context_id="ctx-abc")
    assert result.context_id == "ctx-abc"


@pytest.mark.unit
async def test_unknown_agent_raises_agent_not_found() -> None:
    client = A2AClient([_entry()], transport=_transport(_remote_app()[0]))
    with pytest.raises(MahavishnuError) as excinfo:
        await client.send_task("ghost", "hi")
    assert excinfo.value.error_code == ErrorCode.A2A_AGENT_NOT_FOUND
    assert excinfo.value.details["known_agents"] == ["remote"]


@pytest.mark.unit
async def test_failed_remote_task_raises_agent_error() -> None:
    failed = WorkerResult(
        worker_id="r1", status=WorkerStatus.FAILED, error="ran out of memory"
    )
    app, _ = _remote_app(failed)
    client = A2AClient([_entry()], transport=_transport(app))
    with pytest.raises(MahavishnuError) as excinfo:
        await client.send_task("remote", "hi")
    assert excinfo.value.error_code == ErrorCode.A2A_AGENT_ERROR
    assert "ran out of memory" in excinfo.value.message
    assert excinfo.value.details["state"] == "failed"


@pytest.mark.unit
async def test_unreachable_agent_raises_agent_error() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = A2AClient([_entry()], transport=httpx.MockTransport(refuse))
    with pytest.raises(MahavishnuError) as excinfo:
        await client.send_task("remote", "hi")
    assert excinfo.value.error_code == ErrorCode.A2A_AGENT_ERROR
    assert excinfo.value.details["url"] == REMOTE_URL


@pytest.mark.unit
async def test_bearer_token_read_from_configured_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, _ = _remote_app(require_auth=True, auth_token="s3cret")
    entry = _entry(api_key_env="TEST_A2A_TOKEN")
    monkeypatch.setenv("TEST_A2A_TOKEN", "s3cret")
    client = A2AClient([entry], transport=_transport(app))
    result = await client.send_task("remote", "hi")
    assert result.text == "remote answer"


@pytest.mark.unit
async def test_wrong_token_raises_agent_error(monkeypatch: pytest.MonkeyPatch) -> None:
    app, _ = _remote_app(require_auth=True, auth_token="s3cret")
    entry = _entry(api_key_env="TEST_A2A_TOKEN")
    monkeypatch.setenv("TEST_A2A_TOKEN", "wrong")
    client = A2AClient([entry], transport=_transport(app))
    with pytest.raises(MahavishnuError) as excinfo:
        await client.send_task("remote", "hi")
    assert excinfo.value.error_code == ErrorCode.A2A_AGENT_ERROR


@pytest.mark.unit
def test_agent_names_are_sorted() -> None:
    client = A2AClient([_entry(name="zeta"), _entry(name="alpha")])
    assert client.agent_names == ["alpha", "zeta"]
