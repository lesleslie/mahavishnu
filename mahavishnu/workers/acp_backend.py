"""ACP worker backend: drive a Crow ACP agent over Streamable HTTP.

The ``terminal-crow`` row is an HTTP-ACP worker. It carries no shell
command because the agent is a separate process that speaks the Agent
Client Protocol; the worker owns the launch, the session, and the
prompt/response cycle.

This module is the client-side counterpart of ``mahavishnu/acp/``, which
is the server side: it speaks the same wire shapes
(``mahavishnu/acp/protocol.py``) in the other direction.

Crow's agent is ``crow-cli acp --http --host <host> --port <port>``,
which serves ACP v1 over Streamable HTTP. The worker launches that
process itself unless the registry row names an ``endpoint`` to talk to
instead.

The wire contract is the one Crow's agent implements, and it is not the
obvious one:

- The endpoint is ``<base>/acp``, not the base URL.
- ``initialize`` is the only POST that answers in the response body: it
  returns ``200`` plus an ``Acp-Connection-Id`` response header. Every
  other POST returns ``202`` with an empty body.
- Replies therefore arrive on a GET SSE stream. The connection-scoped
  stream (the connection id header only) carries the ``session/new``
  reply; the session-scoped stream (connection id plus session id)
  carries that session's prompt replies and notifications. Both are
  opened with ``Accept: text/event-stream``.
- A POST for a method that operates on an established session
  (``session/prompt``) must carry the ``Acp-Session-Id`` header.

Embedding Crow's Python API directly is deferred: the decision of
2026-12-14 says "direct Python integration is planned for later"
(``docs/decisions/2026-12-14-pax-only-worker-surfaces.md``).
"""

from __future__ import annotations

import asyncio
from collections import deque
from contextlib import suppress
import importlib.metadata
import json
import os
from pathlib import Path
import re
import signal
import socket
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

import httpx2 as httpx

from mahavishnu.core.errors import ErrorCode, MahavishnuError
from mahavishnu.core.secure_logging import redact_credentials, redact_dict
from mahavishnu.core.status import WorkerStatus
from mahavishnu.workers.base import BaseWorker, WorkerResult

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from mahavishnu.workers.registry import WorkerConfig

#: The path the ACP agent serves on. The base URL is the host and port.
ACP_ENDPOINT_PATH = "/acp"

#: Header carrying the connection id the agent assigned at ``initialize``.
CONNECTION_ID_HEADER = "Acp-Connection-Id"

#: Header naming the session a session-scoped request belongs to.
SESSION_ID_HEADER = "Acp-Session-Id"

#: Environment variable carrying the bearer token for the ACP agent.
#: The agent is left unauthenticated when the variable is unset.
ACP_BEARER_ENV_VAR = "MAHAVISHNU_ACP_BEARER_TOKEN"

#: Default bind address for a locally launched ACP agent.
DEFAULT_ACP_HOST = "127.0.0.1"

#: The Crow executable that serves the ACP agent.
CROW_ACP_EXECUTABLE = "crow-cli"

#: JSON-RPC methods this client uses.
_METHOD_INITIALIZE = "initialize"
_METHOD_SESSION_NEW = "session/new"
_METHOD_SESSION_PROMPT = "session/prompt"

#: Seconds to wait for a locally launched agent to accept connections.
DEFAULT_LAUNCH_TIMEOUT = 60.0

#: Seconds to wait for one prompt to come back with an answer.
DEFAULT_PROMPT_TIMEOUT = 600.0

#: Polling interval while waiting for the agent's port to accept.
_READY_POLL_INTERVAL = 0.25

#: Largest prompt the ACP contract allows (``mahavishnu/acp/protocol.py``).
PROMPT_MAX = 100_000

#: Executable names the worker is willing to launch. The registry's
#: ``requires_tool`` names the binary, and the per-machine overlay can
#: set that field, so the name is checked before it is executed.
_SAFE_EXECUTABLE = re.compile(r"^[A-Za-z0-9._-]+$")


def _client_version() -> str:
    """Return the running package's version for the ACP handshake."""
    try:
        return importlib.metadata.version("mahavishnu")
    except importlib.metadata.PackageNotFoundError:
        return "0.0.0"


def _display_endpoint(endpoint: str) -> str:
    """Return *endpoint* without any userinfo, for messages and details.

    Args:
        endpoint: The URL, which may carry ``user:pass@``.

    Returns:
        The URL with the userinfo stripped.
    """
    parts = urlsplit(endpoint)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


def _is_loopback(host: str) -> bool:
    """Return whether *host* names the local machine.

    Args:
        host: The hostname or IP literal.

    Returns:
        True for the loopback names and addresses.
    """
    return host in {"127.0.0.1", "::1", "localhost"} or host.startswith("127.")


def _validate_endpoint(endpoint: str) -> str:
    """Check an ACP endpoint and return its display form.

    Args:
        endpoint: The endpoint the worker is asked to talk to.

    Returns:
        The endpoint with its userinfo stripped.

    Raises:
        AcpAgentError: If the scheme is not HTTP(S).
    """
    parts = urlsplit(endpoint)
    if parts.scheme not in ("http", "https"):
        raise AcpAgentError(
            f"the ACP endpoint must be http or https, not {parts.scheme!r}",
            details={"endpoint": _display_endpoint(endpoint)},
        )
    if not parts.hostname:
        raise AcpAgentError(
            "the ACP endpoint names no host",
            details={"endpoint": _display_endpoint(endpoint)},
        )
    return _display_endpoint(endpoint)


class AcpAgentError(MahavishnuError):
    """The ACP agent could not be reached, or refused a request.

    Attributes:
        message: Human-readable description of the failure
        error_code: Always ``ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE``
        details: Context (endpoint, method, HTTP status)
    """

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        # The agent's own words end up in operator-facing messages and
        # in WorkerResult.error, so they are redacted like any other
        # credential-shaped text.
        super().__init__(
            redact_credentials(message),
            ErrorCode.EXTERNAL_SERVICE_UNAVAILABLE,
            details=redact_dict(details) if details else details,
        )


#: HTTP failures shared by the SSE stream boundary: transport errors and
#: malformed URLs (``InvalidURL`` is not an ``HTTPError`` subclass).
_HTTPX_ERRORS: tuple[type[Exception], ...] = (httpx.HTTPError, httpx.InvalidURL)

#: Failures the SSE reader handles: transport/stream errors, a closed HTTP
#: client, and a frame the agent sent that is not valid JSON. Anything else is
#: a programming error and propagates out of the reader task.
_STREAM_ERRORS: tuple[type[Exception], ...] = (
    AcpAgentError,
    *_HTTPX_ERRORS,
    OSError,
    RuntimeError,
    ValueError,
)


def _free_port(host: str = DEFAULT_ACP_HOST) -> int:
    """Return a currently free TCP port on *host*.

    The port is released before the agent binds it, so there is a
    narrow race window; a launch that loses it fails loudly at the
    readiness probe rather than hanging.

    Args:
        host: Interface the port is chosen on.

    Returns:
        A port number that was free at the moment of the call.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((host, 0))
        return int(probe.getsockname()[1])


async def _wait_for_port(host: str, port: int, *, timeout: float) -> None:
    """Wait until *host*:*port* accepts a TCP connection.

    Args:
        host: Host the agent binds.
        port: Port the agent binds.
        timeout: Seconds to wait before giving up.

    Raises:
        AcpAgentError: If the port never accepts within *timeout*.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        try:
            _, writer = await asyncio.open_connection(host, port)
        except OSError:
            if loop.time() >= deadline:
                raise AcpAgentError(
                    f"ACP agent did not start listening on {host}:{port} "
                    f"within {timeout:g}s",
                    details={"host": host, "port": port},
                ) from None
            await asyncio.sleep(_READY_POLL_INTERVAL)
            continue
        writer.close()
        with suppress(Exception):
            await writer.wait_closed()
        return


def _resolve_timeout(task: dict[str, Any], config: Any) -> float:
    """Pick the execution timeout from the task, then the worker config.

    Mirrors ``mahavishnu.workers.shell_backend._resolve_timeout`` so both
    worker families honour the same task and registry timeouts.

    Args:
        task: The task mapping; ``timeout`` carries the caller's value.
        config: The registry config, for ``default_timeout``.

    Returns:
        The timeout in seconds.
    """
    for source in (task.get("timeout"), getattr(config, "default_timeout", None)):
        if source is None:
            continue
        try:
            value = float(source)
        except TypeError, ValueError:
            continue
        if value > 0:
            return value
    return float(DEFAULT_PROMPT_TIMEOUT)


class AcpAgentClient:
    """ACP client speaking JSON-RPC 2.0 over Crow's Streamable HTTP.

    One POST carries one request. Only ``initialize`` answers in the
    POST body; every other reply arrives on an SSE stream the client
    opened with a GET, so the client keeps one connection-scoped reader
    and one reader per session.
    """

    def __init__(
        self,
        base_url: str,
        *,
        bearer: str | None = None,
        timeout: float = DEFAULT_PROMPT_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize the client.

        Args:
            base_url: Root URL of the ACP agent (host and port).
            bearer: Optional bearer token sent on every request.
            timeout: Per-request timeout in seconds.
            transport: Optional transport override. Tests use it to
                stand a fake agent in for the real one.
        """
        base = _validate_endpoint(base_url).rstrip("/")
        self._base_url = base
        self._endpoint = f"{base}{ACP_ENDPOINT_PATH}"
        self._bearer = bearer
        if self._bearer and not _is_loopback(urlsplit(base).hostname or ""):
            # The bearer is the operator's credential. It is only ever
            # sent to the agent on this machine.
            raise AcpAgentError(
                "the ACP bearer is only sent to a loopback endpoint",
                details={"endpoint": base},
            )
        self._timeout = timeout
        self._transport = transport
        self._next_id = 0
        self._connection_id: str | None = None
        self._http: httpx.AsyncClient | None = None
        self._inbox: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._readers: list[asyncio.Task[None]] = []

    @property
    def base_url(self) -> str:
        """Return the agent's root URL."""
        return self._base_url

    @property
    def endpoint(self) -> str:
        """Return the URL the ACP agent serves on."""
        return self._endpoint

    @property
    def connection_id(self) -> str | None:
        """Return the connection id the agent assigned, once known."""
        return self._connection_id

    def _next_request_id(self) -> int:
        """Return the next JSON-RPC request id."""
        self._next_id += 1
        return self._next_id

    def _headers(self, *, session_id: str | None = None) -> dict[str, str]:
        """Return the headers for one request.

        Args:
            session_id: Session the request belongs to, for the
                session-scoped methods.

        Returns:
            The header mapping.
        """
        headers = {"Content-Type": "application/json"}
        if self._bearer:
            headers["Authorization"] = f"Bearer {self._bearer}"
        if self._connection_id:
            headers[CONNECTION_ID_HEADER] = self._connection_id
        if session_id:
            headers[SESSION_ID_HEADER] = session_id
        return headers

    async def connect(self) -> Any:
        """Open the connection: initialize, then open the event stream.

        Returns:
            The agent's ``initialize`` result.

        Raises:
            AcpAgentError: If the agent is unreachable, answers with an
                error status, or sends no connection id.
        """
        self._http = httpx.AsyncClient(
            timeout=self._timeout,
            transport=self._transport,
            # A proxy or .netrc would see the bearer and the prompt.
            trust_env=False,
        )
        try:
            result = await self._initialize()
        except Exception:
            await self.close()
            raise
        await self._open_stream()
        return result

    async def _post(
        self,
        payload: dict[str, Any],
        *,
        session_id: str | None = None,
    ) -> httpx.Response:
        """Post one JSON-RPC request to the agent.

        Args:
            payload: The JSON-RPC request.
            session_id: Session the request belongs to.

        Returns:
            The agent's response.

        Raises:
            AcpAgentError: If the agent is unreachable.
        """
        http = self._require_http()
        try:
            return await http.post(
                self._endpoint,
                json=payload,
                headers=self._headers(session_id=session_id),
            )
        except httpx.HTTPError as exc:
            raise AcpAgentError(
                f"the ACP agent at {self._endpoint} is unreachable: {exc}",
                details={"endpoint": self._endpoint},
            ) from exc

    async def _initialize(self) -> Any:
        """Perform the ACP ``initialize`` handshake.

        The agent answers this one in the response body and names the
        connection in a header.

        Returns:
            The agent's ``initialize`` result.

        Raises:
            AcpAgentError: If the handshake fails.
        """
        request_id = self._next_request_id()
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": _METHOD_INITIALIZE,
            "params": {
                "protocolVersion": "1",
                "clientInfo": {"name": "mahavishnu", "version": _client_version()},
                "agentCapabilities": {"loadSession": False},
            },
        }
        response = await self._post(payload)
        if response.status_code != 200:
            raise AcpAgentError(
                f"ACP agent answered HTTP {response.status_code} for "
                f"{_METHOD_INITIALIZE!r}",
                details={
                    "endpoint": self._endpoint,
                    "method": _METHOD_INITIALIZE,
                    "status_code": response.status_code,
                    "body": response.text[:200],
                },
            )
        connection_id = response.headers.get(CONNECTION_ID_HEADER)
        if not connection_id:
            raise AcpAgentError(
                "ACP agent sent no connection id for the initialize handshake",
                details={"endpoint": self._endpoint},
            )
        self._connection_id = connection_id
        body = response.json()
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            raise AcpAgentError(
                f"ACP agent refused {_METHOD_INITIALIZE!r}: "
                f"{error.get('message', 'unknown error')}",
                details={"endpoint": self._endpoint},
            )
        return body.get("result") if isinstance(body, dict) else None

    async def _open_stream(self, session_id: str | None = None) -> None:
        """Open an SSE reader for the connection or a session.

        The agent answers the GET with its status, so the caller waits
        for the reader to see it: a stream the agent refused must
        surface here, not as a hang on the first reply.

        Args:
            session_id: Session to scope the stream to. Without it the
                stream is connection-scoped.

        Raises:
            AcpAgentError: If the agent refuses the stream.
        """
        headers = self._headers(session_id=session_id)
        headers["Accept"] = "text/event-stream"
        ready = asyncio.Event()
        failure: list[BaseException] = []
        task = asyncio.create_task(
            self._read_stream(headers, session_id, ready, failure)
        )
        self._readers.append(task)
        waiter = asyncio.create_task(ready.wait())
        try:
            await asyncio.wait({waiter, task}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            waiter.cancel()
        if failure:
            raise failure[0]
        if not ready.is_set():
            raise AcpAgentError(
                "the ACP agent did not open its event stream",
                details={"endpoint": self._endpoint, "session_id": session_id},
            )

    async def _read_stream(
        self,
        headers: dict[str, str],
        session_id: str | None,
        ready: asyncio.Event,
        failure: list[BaseException],
    ) -> None:
        """Read one SSE stream and feed the inbox with its messages.

        Args:
            headers: Headers for the GET, including the stream scope.
            session_id: Session the stream is scoped to, for errors.
            ready: Set once the agent has accepted the stream.
            failure: Collects the error that ended the stream, if any.
        """
        http = self._require_http()
        try:
            async with http.stream("GET", self._endpoint, headers=headers) as response:
                if response.status_code != 200:
                    body = await response.aread()
                    raise AcpAgentError(
                        f"ACP agent answered HTTP {response.status_code} for the "
                        f"{'session' if session_id else 'connection'} event stream",
                        details={
                            "endpoint": self._endpoint,
                            "status_code": response.status_code,
                            "session_id": session_id,
                            "body": body[:200].decode("utf-8", "replace"),
                        },
                    )
                ready.set()
                async for message in _iter_sse_messages(response):
                    await self._inbox.put(message)
        except asyncio.CancelledError:
            raise
        except _STREAM_ERRORS as exc:  # stream ended — tell the inbox
            # The inbox is told the connection is gone, so a pending
            # reply fails fast instead of waiting out its timeout.
            failure.append(exc)
            await self._inbox.put(None)

    async def _request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
    ) -> int:
        """Post one JSON-RPC request and return its id.

        Args:
            method: JSON-RPC method name.
            params: Optional request params.
            session_id: Session the request belongs to, for the
                session-scoped methods.

        Returns:
            The request id, to correlate the reply on the event stream.

        Raises:
            AcpAgentError: If the agent refuses the request.
        """
        request_id = self._next_request_id()
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        response = await self._post(payload, session_id=session_id)
        if response.status_code != 202:
            raise AcpAgentError(
                f"ACP agent answered HTTP {response.status_code} for {method!r}",
                details={
                    "endpoint": self._endpoint,
                    "method": method,
                    "status_code": response.status_code,
                    "body": response.text[:200],
                },
            )
        return request_id

    async def _await_reply(
        self,
        request_id: int,
        *,
        timeout: float,
    ) -> tuple[Any, list[dict[str, Any]]]:
        """Wait for the reply to *request_id* on the event stream.

        Args:
            request_id: The id of the request being answered.
            timeout: Seconds to wait.

        Returns:
            A ``(result, notifications)`` pair. ``notifications`` holds
            the agent messages that arrived while the reply was pending.

        Raises:
            AcpAgentError: If the agent refuses the request, closes the
                connection, or does not answer in time.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        notifications: list[dict[str, Any]] = []
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise AcpAgentError(
                    f"the ACP agent did not answer request {request_id} "
                    f"within {timeout:g}s",
                    details={"endpoint": self._endpoint, "request_id": request_id},
                )
            try:
                message = await asyncio.wait_for(self._inbox.get(), timeout=remaining)
            except TimeoutError as exc:
                raise AcpAgentError(
                    f"the ACP agent did not answer request {request_id} "
                    f"within {timeout:g}s",
                    details={"endpoint": self._endpoint, "request_id": request_id},
                ) from exc
            if message is None:
                raise AcpAgentError(
                    "the ACP agent closed the connection before answering",
                    details={"endpoint": self._endpoint, "request_id": request_id},
                )
            if message.get("id") != request_id:
                if "method" not in message:
                    # Neither an answer nor a notification: the agent
                    # sent something this client cannot place.
                    raise AcpAgentError(
                        "the ACP agent sent a message that is neither an "
                        f"answer nor a notification for request {request_id}",
                        details={
                            "endpoint": self._endpoint,
                            "request_id": request_id,
                        },
                    )
                notifications.append(message)
                continue
            error = message.get("error")
            if isinstance(error, dict):
                raise AcpAgentError(
                    f"the ACP agent refused request {request_id}: "
                    f"{error.get('message', 'unknown error')}",
                    details={
                        "endpoint": self._endpoint,
                        "request_id": request_id,
                        "jsonrpc_code": error.get("code"),
                    },
                )
            return message.get("result"), notifications

    async def new_session(self, cwd: str | None = None) -> str:
        """Open a new ACP session.

        The reply comes back on the connection-scoped event stream,
        because the client has no session-scoped stream open yet.

        Args:
            cwd: Absolute working directory for the session. The agent
                requires one, and the session's file scope follows it.

        Returns:
            The agent-assigned session id.

        Raises:
            AcpAgentError: If the agent returns no session id.
        """
        request_id = await self._request(
            _METHOD_SESSION_NEW,
            {
                "cwd": str(cwd or Path.cwd()),
                "mcpServers": [],
            },
        )
        result, _ = await self._await_reply(request_id, timeout=self._timeout)
        if not isinstance(result, dict):
            raise AcpAgentError(
                "the ACP agent returned a malformed session/new result",
                details={"endpoint": self._endpoint},
            )
        session_id = result.get("sessionId")
        if not session_id:
            raise AcpAgentError(
                "the ACP agent returned no sessionId from session/new",
                details={"endpoint": self._endpoint},
            )
        # The session-scoped stream carries that session's prompt replies
        # and notifications, so it has to be open before the first
        # prompt is posted.
        await self._open_stream(session_id=str(session_id))
        return str(session_id)

    async def prompt(
        self,
        session_id: str,
        text: str,
        *,
        timeout: float | None = None,
    ) -> tuple[str, Any]:
        """Send a prompt and collect the agent's answer.

        The reply and the session's notifications come back on the
        session-scoped event stream, so that stream has to be open
        before the prompt is posted.

        Args:
            session_id: The session to prompt.
            text: The prompt text.
            timeout: Seconds to wait for the answer.

        Returns:
            A ``(answer, result)`` pair. ``answer`` is the agent's
            concatenated message text; ``result`` is the raw
            ``session/prompt`` response.

        Raises:
            AcpAgentError: If the prompt is too long, the agent refuses
                it, or it answers with no text.
        """
        if len(text) > PROMPT_MAX:
            raise AcpAgentError(
                f"the prompt is longer than the ACP limit of {PROMPT_MAX} characters",
                details={"endpoint": self._endpoint, "length": len(text)},
            )
        request_id = await self._request(
            _METHOD_SESSION_PROMPT,
            {
                "sessionId": session_id,
                "content": [{"type": "text", "text": text}],
            },
            session_id=session_id,
        )
        result, notifications = await self._await_reply(
            request_id,
            timeout=self._timeout if timeout is None else timeout,
        )
        answer = self._collect_text(notifications)
        if not answer.strip():
            # An agent that answers with no text has not done the work.
            # Reporting that as a completed task would be a quiet lie.
            raise AcpAgentError(
                "the ACP agent answered the prompt with no text",
                details={"endpoint": self._endpoint, "session_id": session_id},
            )
        return answer, result

    @staticmethod
    def _collect_text(notifications: list[dict[str, Any]]) -> str:
        """Join the agent's message chunks into one answer.

        Args:
            notifications: The notifications seen during the prompt.

        Returns:
            The concatenated text of every ``agent_message_chunk``.
        """
        chunks: list[str] = []
        for note in notifications:
            params = note.get("params")
            if not isinstance(params, dict):
                continue
            if params.get("sessionUpdate") != "agent_message_chunk":
                continue
            content = params.get("content")
            if isinstance(content, dict):
                text = content.get("text")
                if isinstance(text, str):
                    chunks.append(text)
        return "".join(chunks)

    def _require_http(self) -> httpx.AsyncClient:
        """Return the HTTP client, or fail if it is not open.

        Returns:
            The open :class:`httpx.AsyncClient`.

        Raises:
            AcpAgentError: If the client is not connected.
        """
        if self._http is None:
            raise AcpAgentError(
                "the ACP client is not connected to an agent",
                details={"endpoint": self._endpoint},
            )
        return self._http

    async def close(self) -> None:
        """Close the event streams and tell the agent to drop the connection."""
        for task in self._readers:
            task.cancel()
        self._readers.clear()
        http = self._http
        self._http = None
        if http is None:
            return
        if self._connection_id:
            with suppress(Exception):
                await http.delete(
                    self._endpoint,
                    headers={CONNECTION_ID_HEADER: self._connection_id},
                )
        with suppress(Exception):
            await http.aclose()
        self._connection_id = None


async def _iter_sse_messages(response: httpx.Response) -> AsyncIterator[Any]:
    """Yield the JSON message carried by each SSE frame.

    Args:
        response: The open streaming response.

    Yields:
        One decoded JSON-RPC message per ``data:`` frame.

    Raises:
        AcpAgentError: If a frame body is not valid JSON.
    """
    data_lines: list[str] = []
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            data_lines.append(line[5:].strip())
            continue
        if line.strip() == "" and data_lines:
            body = "\n".join(data_lines)
            data_lines = []
            if body:
                yield _decode_sse_frame(body)
    if data_lines:
        yield _decode_sse_frame("\n".join(data_lines))


def _decode_sse_frame(body: str) -> dict[str, Any]:
    """Decode one SSE frame body into a JSON-RPC message.

    Args:
        body: The frame's ``data:`` payload.

    Returns:
        The decoded JSON-RPC message.

    Raises:
        AcpAgentError: If the frame body is not valid JSON.
    """
    try:
        message = json.loads(body)
    except ValueError as exc:
        raise AcpAgentError(
            "the ACP agent sent an SSE frame that is not JSON",
            details={"body": body[:200]},
        ) from exc
    if not isinstance(message, dict):
        raise AcpAgentError(
            "the ACP agent sent a non-object SSE frame",
            details={"body": body[:200]},
        )
    return message


class AcpWorker(BaseWorker):
    """Worker that drives a Crow ACP agent over Streamable HTTP.

    The agent is either launched by this worker (``crow-cli acp --http``)
    or already running at the endpoint the registry row names. Either
    way the worker owns one ACP session and exchanges prompts with it.
    """

    def __init__(
        self,
        *,
        config: WorkerConfig,
        host: str = DEFAULT_ACP_HOST,
        port: int | None = None,
        endpoint: str | None = None,
        bearer: str | None = None,
        launch_timeout: float = DEFAULT_LAUNCH_TIMEOUT,
        prompt_timeout: float = DEFAULT_PROMPT_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize the worker.

        Args:
            config: The registry ``WorkerConfig`` for this row.
            host: Bind address for a locally launched agent.
            port: Port for a locally launched agent; a free port is
                chosen when omitted.
            endpoint: Base URL of an already running agent. When given,
                no agent process is launched.
            bearer: Bearer token for the agent's auth gate. Read from
                ``MAHAVISHNU_ACP_BEARER_TOKEN`` when omitted.
            launch_timeout: Seconds to wait for the agent to listen.
            prompt_timeout: Seconds to wait for one prompt to answer.
            transport: Optional transport override for the ACP client.
                Tests use it to stand a fake agent in for the real one.
        """
        super().__init__(worker_type=config.worker_type)
        self.config = config
        self._host = host
        self._port = port
        self._endpoint = endpoint or config.endpoint
        # The bearer is read destructively: the agent process is a child
        # of this one and would otherwise inherit it. This is the same
        # rule the ACP server applies to its own bearer.
        self._bearer = (
            bearer if bearer is not None else os.environ.pop(ACP_BEARER_ENV_VAR, None)
        )
        self._launch_timeout = launch_timeout
        self._prompt_timeout = prompt_timeout
        self._transport = transport
        self._process: asyncio.subprocess.Process | None = None
        self._agent_log: deque[str] = deque(maxlen=50)
        self._log_reader: asyncio.Task[None] | None = None
        self._client: AcpAgentClient | None = None
        self._session_id: str | None = None
        self._output: str | None = None
        self._error: str | None = None
        self._started_at: float | None = None

    @property
    def session_id(self) -> str | None:
        """Return the ACP session id, once a session is open."""
        return self._session_id

    def _worker_id(self) -> str:
        """Return the id of this worker instance.

        Returns:
            The worker type and the session id, or ``"unknown"`` when no
            session is open yet.
        """
        return f"{self.worker_type}-{self._session_id or 'unknown'}"

    @property
    def endpoint(self) -> str | None:
        """Return the agent's base URL, once it is known."""
        if self._client is not None:
            return self._client.base_url
        return self._endpoint

    async def start(self, *, prompt: str | None = None) -> str:
        """Start the agent (if needed), open a session, and return an id.

        Args:
            prompt: Optional prompt to send immediately after the
                session opens. The row is not one-shot, so this is
                normally ``None``.

        Returns:
            The worker id.

        Raises:
            AcpAgentError: If the agent cannot be started or reached.
        """
        self._status = WorkerStatus.STARTING
        try:
            base_url = await self._ensure_agent()
            self._client = AcpAgentClient(
                base_url,
                bearer=self._bearer,
                timeout=self._prompt_timeout,
                transport=self._transport,
            )
            await self._client.connect()
            self._session_id = await self._client.new_session()
        except AcpAgentError as exc:
            self._status = WorkerStatus.FAILED
            self._error = exc.message
            # A half-started worker must not leave the agent process
            # running: the manager registers the worker only after
            # start() returns, so nothing else can close it.
            await self._teardown()
            raise
        self._started_at = asyncio.get_running_loop().time()
        self._status = WorkerStatus.RUNNING
        worker_id = self._worker_id()
        if prompt:
            try:
                await self._run_prompt(prompt)
            except AcpAgentError as exc:
                # A prompt that fails is still a failed start: the
                # agent must not be left running behind it.
                self._status = WorkerStatus.FAILED
                self._error = exc.message
                await self._teardown()
                raise
        return worker_id

    async def _ensure_agent(self) -> str:
        """Return the agent's base URL, launching the agent if needed.

        Returns:
            The base URL of the ACP agent.

        Raises:
            AcpAgentError: If the agent cannot be launched or reached.
        """
        if self._endpoint:
            return _validate_endpoint(self._endpoint)
        executable = self.config.requires_tool or CROW_ACP_EXECUTABLE
        if not _SAFE_EXECUTABLE.match(executable):
            raise AcpAgentError(
                f"refusing to launch {executable!r}: that is not a plain "
                "executable name",
                details={"executable": executable},
            )
        # The port is chosen by probing for a free one and handing the
        # number over, so another process can take it in between. The
        # agent then exits without binding, and the launch is retried
        # once on a fresh port rather than waiting out the timeout.
        attempts = 1 if self._port else 2
        last_error: AcpAgentError | None = None
        for attempt in range(attempts):
            try:
                return await self._launch_agent(executable)
            except AcpAgentError as exc:
                last_error = exc
                await self._teardown()
                if attempt + 1 >= attempts:
                    raise
        raise last_error or AcpAgentError(
            "the ACP agent could not be started",
            details={"executable": executable, "host": self._host},
        )

    async def _launch_agent(self, executable: str) -> str:
        """Start the agent on a fresh port and wait for it to listen.

        Args:
            executable: The binary to run.

        Returns:
            The base URL of the ACP agent.

        Raises:
            AcpAgentError: If the agent cannot be launched or reached.
        """
        port = self._port or _free_port(self._host)
        child_env = {
            key: value for key, value in os.environ.items() if key != ACP_BEARER_ENV_VAR
        }
        try:
            self._process = await asyncio.create_subprocess_exec(
                executable,
                "acp",
                "--http",
                "--host",
                self._host,
                "--port",
                str(port),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                env=child_env,
                # Its own process group, so the whole tree can be
                # signalled -- crow-cli may start children of its own.
                start_new_session=True,
            )
        except OSError as exc:
            raise AcpAgentError(
                f"could not launch the ACP agent {executable!r}: {exc}",
                details={
                    "executable": executable,
                    "host": self._host,
                    "port": port,
                },
            ) from exc
        self._log_reader = asyncio.create_task(self._read_agent_log())
        try:
            await _wait_for_port(self._host, port, timeout=self._launch_timeout)
        except AcpAgentError as exc:
            # The agent's own log says why it never listened.
            exc.details["log"] = "".join(self._agent_log)[-500:]
            raise
        if self._process.returncode is not None:
            # The agent exited -- most likely because the port it was
            # given was already taken. Say so rather than talking to
            # whatever is listening there.
            raise AcpAgentError(
                f"the ACP agent exited with code {self._process.returncode} "
                f"before answering",
                details={
                    "executable": executable,
                    "host": self._host,
                    "port": port,
                    "log": "".join(self._agent_log)[-500:],
                },
            )
        return f"http://{self._host}:{port}"

    async def _read_agent_log(self) -> None:
        """Keep the tail of the agent's stderr, for failure messages.

        The agent writes its startup banner and any bind failure to
        stderr; without this, a launch that never listens has no
        diagnosable reason.
        """
        process = self._process
        if process is None or process.stderr is None:
            return
        try:
            async for line in process.stderr:
                self._agent_log.append(line.decode("utf-8", "replace"))
        except ValueError, asyncio.CancelledError:
            return

    async def execute(self, task: dict[str, Any]) -> WorkerResult:
        """Send the task's prompt to the agent and return the answer.

        Args:
            task: Task mapping; ``prompt`` carries the text.

        Returns:
            A :class:`WorkerResult` holding the agent's answer.
        """
        prompt = task.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            # The shell worker returns a failed result for the same
            # condition; the two worker families agree on it.
            return WorkerResult(
                worker_id=self._worker_id(),
                status=WorkerStatus.FAILED,
                error=("AcpWorker.execute requires a non-empty 'prompt' in the task"),
                metadata={"session_id": self._session_id},
            )
        timeout = _resolve_timeout(task, self.config)
        started = asyncio.get_running_loop().time()
        try:
            answer = await self._run_prompt(prompt, timeout=timeout)
        except AcpAgentError as exc:
            self._status = WorkerStatus.FAILED
            self._error = exc.message
            return WorkerResult(
                worker_id=self._worker_id(),
                status=WorkerStatus.FAILED,
                error=exc.message,
                error_code=exc.error_code,
                duration_seconds=asyncio.get_running_loop().time() - started,
                metadata={"session_id": self._session_id},
            )
        return WorkerResult(
            worker_id=self._worker_id(),
            status=WorkerStatus.COMPLETED,
            output=answer,
            duration_seconds=asyncio.get_running_loop().time() - started,
            metadata={"session_id": self._session_id, "endpoint": self.endpoint},
        )

    async def _run_prompt(
        self,
        prompt: str,
        *,
        timeout: float | None = None,
    ) -> str:
        """Send *prompt* on the open session and return the answer.

        Args:
            prompt: The prompt text.
            timeout: Seconds to wait for the answer.

        Returns:
            The agent's answer.

        Raises:
            AcpAgentError: If no session is open or the agent refuses.
        """
        if self._client is None or self._session_id is None:
            raise AcpAgentError(
                f"Worker {self.worker_type!r} has no open ACP session",
                details={"worker_type": self.worker_type},
            )
        answer, _ = await self._client.prompt(
            self._session_id,
            prompt,
            timeout=timeout,
        )
        self._output = answer
        self._error = None
        return answer

    async def _teardown(self) -> None:
        """Close the client and stop the agent process, if any."""
        client = self._client
        self._client = None
        if client is not None:
            with suppress(Exception):
                await client.close()
        reader = self._log_reader
        self._log_reader = None
        if reader is not None:
            reader.cancel()
        process = self._process
        self._process = None
        if process is None or process.returncode is not None:
            return
        # The agent leads its own process group, so the whole tree is
        # signalled -- crow-cli may have started children of its own.
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        try:
            await asyncio.wait_for(process.wait(), timeout=10.0)
        except TimeoutError:
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()

    async def stop(self) -> None:
        """Stop the worker and the agent process it launched."""
        if self._status is not WorkerStatus.FAILED:
            self._status = WorkerStatus.CANCELLED
        self._session_id = None
        await self._teardown()

    async def status(self) -> WorkerStatus:
        """Return the worker's current status.

        The worker owns the agent process, so a dead agent is visible
        here: a worker that claims to be running while its agent has
        exited is a lie the next dispatch would have to discover.
        """
        if (
            self._status is WorkerStatus.RUNNING
            and self._process is not None
            and self._process.returncode is not None
        ):
            self._status = WorkerStatus.FAILED
            self._error = f"the ACP agent exited with code {self._process.returncode}"
        return self._status

    async def get_progress(self) -> dict[str, Any]:
        """Return a progress snapshot.

        Returns:
            A mapping with the status, the agent's endpoint, the
            session id, and the tail of the last answer.
        """
        elapsed = 0.0
        if self._started_at is not None:
            elapsed = asyncio.get_running_loop().time() - self._started_at
        return {
            "status": self._status.value,
            "endpoint": self.endpoint,
            "session_id": self._session_id,
            "output_preview": (self._output or "")[-500:],
            "error": self._error,
            "duration_seconds": elapsed,
        }


__all__ = [
    "ACP_BEARER_ENV_VAR",
    "ACP_ENDPOINT_PATH",
    "CONNECTION_ID_HEADER",
    "CROW_ACP_EXECUTABLE",
    "DEFAULT_ACP_HOST",
    "SESSION_ID_HEADER",
    "AcpAgentClient",
    "AcpAgentError",
    "AcpWorker",
]
