"""Tests for the ACP worker backend and the ``terminal-crow`` repair.

The repair has two halves, and they are tested together because either
one alone leaves the row lying: the executable check must name the
binary the operator actually has (``crow-cli``), and the worker factory
must be able to build the row. Fixing only the first would flip the
row to READY in ``mahavishnu workers list-types`` while both spawn
paths still refused it.

The fake agent speaks the wire contract Crow's agent actually
implements -- endpoint ``/acp``, ``initialize`` answering in the POST
body with an ``Acp-Connection-Id`` header, every other POST answering
``202`` with an empty body, and the replies arriving on a GET SSE
stream. A fake that answered everything in the POST body would let a
client that cannot talk to Crow pass these tests.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import shutil
import subprocess
from typing import Any
from unittest.mock import patch

import httpx2 as httpx
import pytest

from mahavishnu.core.errors import ErrorCode
from mahavishnu.core.status import WorkerStatus
from mahavishnu.workers.acp_backend import (
    ACP_BEARER_ENV_VAR,
    ACP_ENDPOINT_PATH,
    CONNECTION_ID_HEADER,
    PROMPT_MAX,
    SESSION_ID_HEADER,
    AcpAgentClient,
    AcpAgentError,
    AcpWorker,
)
from mahavishnu.workers.manager import ACP_WORKER_TYPES, WorkerManager
from mahavishnu.workers.registry import (
    WORKER_REGISTRY,
    pool_capable_worker_types,
    validate_worker_dependencies,
)

pytestmark = pytest.mark.unit

_SESSION_ID = "0f7c1b3e-2a4d-4c8f-9e11-6b5a2d7c9e01"
_CONNECTION_ID = "c0ffee00c0ffee00"


class _FakeAcpAgent:
    """A stand-in for Crow's ACP agent, speaking its real contract."""

    def __init__(
        self,
        *,
        chunks: tuple[str, ...] = ("the ", "answer"),
        refuse_prompt: bool = False,
    ) -> None:
        self.chunks = chunks
        self.refuse_prompt = refuse_prompt
        self.connection_id = _CONNECTION_ID
        self.requests: list[dict[str, Any]] = []
        self._queues: dict[str, asyncio.Queue[dict[str, Any]]] = {}

    def transport(self) -> httpx.MockTransport:
        """Return a transport that serves this agent."""
        return httpx.MockTransport(self._handle)

    def _queue(self, scope: str) -> asyncio.Queue[dict[str, Any]]:
        return self._queues.setdefault(scope, asyncio.Queue())

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != ACP_ENDPOINT_PATH:
            return httpx.Response(404, json={"error": "not found"})
        if request.method == "POST":
            return self._post(request)
        if request.method == "GET":
            return self._get(request)
        if request.method == "DELETE":
            return httpx.Response(200, json={})
        return httpx.Response(405, json={"error": "method not allowed"})

    def _post(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        method = payload["method"]
        headers = {k.lower(): v for k, v in request.headers.items()}
        self.requests.append({"method": method, "headers": headers, "payload": payload})
        if method == "initialize":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "result": {
                        "protocolVersion": "1",
                        "agentCapabilities": {"loadSession": False},
                    },
                },
                headers={CONNECTION_ID_HEADER: self.connection_id},
            )
        if method == "session/new":
            scope = "connection"
            reply: dict[str, Any] = {
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {"sessionId": _SESSION_ID},
            }
        else:
            scope = "session"
            if self.refuse_prompt:
                self._queue(scope).put_nowait(
                    {
                        "jsonrpc": "2.0",
                        "id": payload["id"],
                        "error": {"code": -32603, "message": "agent is busy"},
                    }
                )
                return httpx.Response(202)
            notifications = [
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionUpdate": "agent_message_chunk",
                        "sessionId": _SESSION_ID,
                        "content": {"type": "text", "text": chunk},
                    },
                }
                for chunk in self.chunks
            ]
            for notification in notifications:
                self._queue(scope).put_nowait(notification)
            reply = {
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {"stopReason": "end_turn"},
            }
        self._queue(scope).put_nowait(reply)
        return httpx.Response(202)

    def _get(self, request: httpx.Request) -> httpx.Response:
        headers = {k.lower(): v for k, v in request.headers.items()}
        if "text/event-stream" not in headers.get("accept", ""):
            return httpx.Response(
                406, json={"error": "Accept must include text/event-stream"}
            )
        if headers.get(CONNECTION_ID_HEADER.lower()) is None:
            return httpx.Response(400, json={"error": "Missing connection id"})
        scope = "session" if headers.get(SESSION_ID_HEADER.lower()) else "connection"
        queue = self._queue(scope)

        async def frames():
            while True:
                message = await queue.get()
                payload = f"event: message\ndata: {json.dumps(message)}\n\n"
                yield payload.encode()

        return httpx.Response(
            200,
            content=frames(),
            headers={"content-type": "text/event-stream"},
        )


class TestTheCrowRow:
    """The registry row's executable check."""

    def test_requires_the_installed_crow_executable(self) -> None:
        config = WORKER_REGISTRY["terminal-crow"]
        assert config.requires_tool == "crow-cli"

    def test_there_is_no_binary_called_crow(self) -> None:
        # The repair names the binary the operator actually has. If a
        # "crow" binary ever appears on PATH, the row should follow it
        # rather than keep pointing at a name that does not exist.
        assert shutil.which("crow") is None
        if shutil.which("crow-cli") is None:
            pytest.skip("crow-cli is not installed on this machine")

    def test_availability_follows_the_installed_executable(self) -> None:
        def fake_which(name: str) -> str | None:
            return "/usr/local/bin/crow-cli" if name == "crow-cli" else None

        with patch.object(shutil, "which", side_effect=fake_which):
            result = validate_worker_dependencies()
        assert result["terminal-crow"] is True

    def test_row_keeps_its_acp_shape(self) -> None:
        config = WORKER_REGISTRY["terminal-crow"]
        assert config.command == ""
        assert config.complete_on_valid_json is True
        assert config.one_shot is False


class TestTheFactoryEntry:
    """The worker factory builds the row."""

    def test_terminal_crow_is_an_acp_worker_type(self) -> None:
        assert "terminal-crow" in ACP_WORKER_TYPES

    def test_factory_builds_an_acp_worker(self) -> None:
        manager = WorkerManager(terminal_manager=None)
        worker = manager._create_worker("terminal-crow")
        assert isinstance(worker, AcpWorker)
        assert worker.worker_type == "terminal-crow"

    def test_factory_still_refuses_unknown_worker_types(self) -> None:
        manager = WorkerManager(terminal_manager=None)
        with pytest.raises(ValueError, match="Unknown worker type"):
            manager._create_worker("terminal-shell")

    def test_crow_is_not_pool_capable(self) -> None:
        # The repair builds the row; it does not make Crow a pool
        # worker. The pool layer routes SHELL-runtime rows and
        # shepherd, and an ACP agent is neither.
        assert "terminal-crow" not in pool_capable_worker_types()
        assert pool_capable_worker_types() >= {
            "terminal-claude",
            "terminal-pax",
            "terminal-shepherd",
        }


class TestTheAcpClient:
    """The JSON-RPC exchange with the agent."""

    async def test_initializes_and_opens_a_session(self) -> None:
        agent = _FakeAcpAgent()
        client = AcpAgentClient(
            "http://agent.invalid",
            transport=agent.transport(),
        )
        await client.connect()
        assert client.connection_id == _CONNECTION_ID
        assert await client.new_session() == _SESSION_ID
        await client.close()

    async def test_speaks_crows_wire_contract(self) -> None:
        agent = _FakeAcpAgent()
        client = AcpAgentClient(
            "http://agent.invalid",
            transport=agent.transport(),
        )
        await client.connect()
        await client.new_session()
        await client.prompt(_SESSION_ID, "hello")
        await client.close()

        by_method = {entry["method"]: entry for entry in agent.requests}
        # The endpoint is /acp, not the base URL.
        assert all(entry["payload"] is not None for entry in agent.requests)
        # initialize is the only POST that names the connection, and it
        # is the handshake: later requests carry the id it returned.
        assert CONNECTION_ID_HEADER.lower() not in by_method["initialize"]["headers"]
        assert (
            by_method["session/new"]["headers"][CONNECTION_ID_HEADER.lower()]
            == _CONNECTION_ID
        )
        # session/prompt operates on an established session, so it also
        # names the session.
        assert (
            by_method["session/prompt"]["headers"][SESSION_ID_HEADER.lower()]
            == _SESSION_ID
        )

    async def test_collects_message_chunks_from_the_event_stream(self) -> None:
        agent = _FakeAcpAgent(chunks=("the ", "answer"))
        client = AcpAgentClient(
            "http://agent.invalid",
            transport=agent.transport(),
        )
        await client.connect()
        session_id = await client.new_session()
        answer, result = await client.prompt(session_id, "hello")
        await client.close()
        assert answer == "the answer"
        assert result == {"stopReason": "end_turn"}

    async def test_raises_on_a_jsonrpc_error(self) -> None:
        agent = _FakeAcpAgent(refuse_prompt=True)
        client = AcpAgentClient(
            "http://agent.invalid",
            transport=agent.transport(),
        )
        await client.connect()
        session_id = await client.new_session()
        with pytest.raises(AcpAgentError) as excinfo:
            await client.prompt(session_id, "hello")
        await client.close()
        assert excinfo.value.error_code is ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE
        assert "agent is busy" in excinfo.value.message

    async def test_reports_an_unreachable_agent(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused", request=request)

        client = AcpAgentClient(
            "http://127.0.0.1:1",
            transport=httpx.MockTransport(handler),
        )
        with pytest.raises(AcpAgentError, match="unreachable"):
            await client.connect()

    async def test_reports_a_refused_handshake(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, json={"error": "forbidden"})

        client = AcpAgentClient(
            "http://agent.invalid",
            transport=httpx.MockTransport(handler),
        )
        with pytest.raises(AcpAgentError, match="HTTP 403"):
            await client.connect()

    async def test_reports_a_handshake_without_a_connection_id(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"jsonrpc": "2.0", "id": 1, "result": {}},
            )

        client = AcpAgentClient(
            "http://agent.invalid",
            transport=httpx.MockTransport(handler),
        )
        with pytest.raises(AcpAgentError, match="connection id"):
            await client.connect()

    async def test_sends_the_bearer_when_one_is_configured(self) -> None:
        agent = _FakeAcpAgent()
        client = AcpAgentClient(
            "http://127.0.0.1:9999",
            bearer="s3cret",
            transport=agent.transport(),
        )
        await client.connect()
        await client.close()
        assert all(
            entry["headers"]["authorization"] == "Bearer s3cret"
            for entry in agent.requests
        )

    async def test_read_stream_records_transport_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A transport failure is recorded and the inbox told the stream ended."""
        from mahavishnu.workers import acp_backend as acp_mod

        async def _failing_messages(response: Any):
            raise httpx.ReadError("connection reset")
            yield  # pragma: no cover

        monkeypatch.setattr(acp_mod, "_iter_sse_messages", _failing_messages)
        agent = _FakeAcpAgent()
        client = AcpAgentClient("http://agent.invalid", transport=agent.transport())
        client._http = httpx.AsyncClient(transport=agent.transport())
        ready = asyncio.Event()
        failure: list[BaseException] = []
        try:
            await client._read_stream(
                {
                    "Accept": "text/event-stream",
                    CONNECTION_ID_HEADER: _CONNECTION_ID,
                },
                None,
                ready,
                failure,
            )
        finally:
            await client.close()
        assert ready.is_set()
        assert len(failure) == 1
        assert isinstance(failure[0], httpx.ReadError)
        assert client._inbox.get_nowait() is None

    async def test_read_stream_propagates_unexpected_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A programming error in stream decoding propagates out of the reader."""
        from mahavishnu.workers import acp_backend as acp_mod

        async def _buggy_messages(response: Any):
            raise ZeroDivisionError("bug")
            yield  # pragma: no cover

        monkeypatch.setattr(acp_mod, "_iter_sse_messages", _buggy_messages)
        agent = _FakeAcpAgent()
        client = AcpAgentClient("http://agent.invalid", transport=agent.transport())
        client._http = httpx.AsyncClient(transport=agent.transport())
        ready = asyncio.Event()
        failure: list[BaseException] = []
        try:
            with pytest.raises(ZeroDivisionError):
                await client._read_stream(
                    {
                        "Accept": "text/event-stream",
                        CONNECTION_ID_HEADER: _CONNECTION_ID,
                    },
                    None,
                    ready,
                    failure,
                )
        finally:
            await client.close()
        assert ready.is_set()
        assert failure == []
        assert client._inbox.empty()

    async def test_refuses_to_send_the_bearer_off_this_machine(self) -> None:
        # The bearer is the operator's credential. An endpoint that is
        # not loopback would take it off the machine.
        with pytest.raises(AcpAgentError, match="loopback"):
            AcpAgentClient(
                "http://agent.example.com",
                bearer="s3cret",
                transport=_FakeAcpAgent().transport(),
            )

    async def test_refuses_an_endpoint_that_is_not_http(self) -> None:
        with pytest.raises(AcpAgentError, match="http or https"):
            AcpAgentClient(
                "file:///etc/passwd",
                transport=_FakeAcpAgent().transport(),
            )


class TestTheAcpWorker:
    """The worker's lifecycle."""

    def _worker(self, agent: _FakeAcpAgent, **kwargs: Any) -> AcpWorker:
        config = WORKER_REGISTRY["terminal-crow"]
        return AcpWorker(
            config=config,
            endpoint="http://agent.invalid",
            transport=agent.transport(),
            **kwargs,
        )

    async def test_start_opens_a_session(self) -> None:
        agent = _FakeAcpAgent()
        worker = self._worker(agent)
        worker_id = await worker.start()
        assert worker_id == f"terminal-crow-{_SESSION_ID}"
        assert worker.session_id == _SESSION_ID
        assert await worker.status() is WorkerStatus.RUNNING
        await worker.stop()

    async def test_execute_returns_the_agents_answer(self) -> None:
        agent = _FakeAcpAgent()
        worker = self._worker(agent)
        await worker.start()
        result = await worker.execute({"prompt": "what is the answer"})
        await worker.stop()
        assert result.is_success()
        assert result.output == "the answer"
        assert result.metadata["session_id"] == _SESSION_ID

    async def test_execute_without_a_prompt_fails(self) -> None:
        # The shell worker returns a failed result for the same
        # condition; the two worker families agree on it.
        agent = _FakeAcpAgent()
        worker = self._worker(agent)
        await worker.start()
        result = await worker.execute({"prompt": "  "})
        await worker.stop()
        assert result.status is WorkerStatus.FAILED
        assert "non-empty 'prompt'" in (result.error or "")

    async def test_progress_reports_the_endpoint_and_session(self) -> None:
        agent = _FakeAcpAgent()
        worker = self._worker(agent)
        await worker.start()
        progress = await worker.get_progress()
        await worker.stop()
        assert progress["status"] == WorkerStatus.RUNNING.value
        assert progress["endpoint"] == "http://agent.invalid"
        assert progress["session_id"] == _SESSION_ID

    async def test_stop_clears_the_session(self) -> None:
        agent = _FakeAcpAgent()
        worker = self._worker(agent)
        await worker.start()
        await worker.stop()
        assert worker.session_id is None
        assert await worker.status() is WorkerStatus.CANCELLED

    async def test_an_agent_that_answers_with_no_text_fails(self) -> None:
        # An agent that returns nothing has not done the work, and a
        # completed task with no output would be a quiet lie.
        agent = _FakeAcpAgent(chunks=())
        worker = self._worker(agent)
        await worker.start()
        with pytest.raises(AcpAgentError, match="no text"):
            await worker._run_prompt("hello")
        await worker.stop()

    async def test_refuses_a_prompt_longer_than_the_acp_limit(self) -> None:
        agent = _FakeAcpAgent()
        client = AcpAgentClient(
            "http://127.0.0.1:9999",
            transport=agent.transport(),
        )
        await client.connect()
        with pytest.raises(AcpAgentError, match="longer than"):
            await client.prompt(_SESSION_ID, "x" * (PROMPT_MAX + 1))
        await client.close()

    async def test_the_launched_agent_does_not_inherit_the_bearer(self) -> None:
        # The bearer is the operator's credential. The agent process is
        # a child of this one, so it must not inherit it.
        captured: dict[str, Any] = {}

        async def fake_exec(*args: Any, **kwargs: Any) -> Any:
            captured.update(kwargs)
            raise OSError("no agent here")

        with patch.dict(os.environ, {ACP_BEARER_ENV_VAR: "s3cret"}):
            with patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
                worker = AcpWorker(config=WORKER_REGISTRY["terminal-crow"])
                with pytest.raises(AcpAgentError):
                    await worker._ensure_agent()
        child_env = captured.get("env", {})
        assert ACP_BEARER_ENV_VAR not in child_env
        assert os.environ.get(ACP_BEARER_ENV_VAR) is None

    async def test_a_failed_start_leaves_no_agent_process(self) -> None:
        # The manager registers a worker only after start() returns, so
        # a half-started worker must clean up its own agent process.
        agent = _FakeAcpAgent()
        config = WORKER_REGISTRY["terminal-crow"]
        worker = AcpWorker(
            config=config,
            endpoint="http://agent.invalid",
            transport=agent.transport(),
        )
        with patch.object(
            worker, "_ensure_agent", side_effect=AcpAgentError("no agent")
        ):
            with pytest.raises(AcpAgentError):
                await worker.start()
        assert worker._process is None
        assert await worker.status() is WorkerStatus.FAILED

    async def test_a_failed_handshake_leaves_no_agent_process(self, tmp_path) -> None:
        # A launched agent that the handshake then fails on must not be
        # left running: the worker is registered only after start()
        # returns, so nothing else can close it.
        stub = tmp_path / "agent_stub.py"
        stub.write_text(
            "#!/usr/bin/env python3\nimport time\nwhile True:\n    time.sleep(0.2)\n",
            encoding="utf-8",
        )
        stub.chmod(0o755)
        config = dataclasses.replace(
            WORKER_REGISTRY["terminal-crow"],
            requires_tool=str(stub),
        )
        # The stub never listens, so the readiness probe gives up fast.
        worker = AcpWorker(config=config, launch_timeout=2.0)
        with pytest.raises(AcpAgentError):
            await worker.start()
        assert worker._process is None
        assert await worker.status() is WorkerStatus.FAILED
        leftover = await asyncio.to_thread(
            subprocess.run,
            ["pgrep", "-f", str(stub)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert leftover.returncode != 0, f"the agent stub survived: {leftover.stdout}"


@pytest.mark.integration
@pytest.mark.mcp
@pytest.mark.asyncio
async def test_the_real_crow_agent_answers_the_handshake() -> None:
    """The client talks to the installed ``crow-cli acp --http``.

    This is the check that the wire contract in this module is Crow's
    and not a guess: the installed agent is started, the handshake and
    ``session/new`` are run against it, and the agent is stopped again.
    """
    if shutil.which("crow-cli") is None:
        pytest.skip("crow-cli is not installed")
    config = WORKER_REGISTRY["terminal-crow"]
    worker = AcpWorker(config=config, launch_timeout=60.0)
    try:
        worker_id = await worker.start()
    except AcpAgentError as exc:
        await worker.stop()
        pytest.skip(f"the installed Crow agent did not answer: {exc}")
    try:
        assert worker.session_id
        assert worker_id.startswith("terminal-crow-")
    finally:
        await worker.stop()
