"""Mahavishnu's inbound A2A server, built on the official ``a2a-sdk``.

The server exposes the JSON-RPC A2A interface (spec 1.0 with 0.3
compatibility): an agent card at ``/.well-known/agent-card.json`` and task
operations at ``/`` (``message/send``, ``message/stream``, ``tasks/get``,
``tasks/cancel``, ``tasks/resubscribe``). Inbound tasks are dispatched
through the ``execute_fn`` callback the bootstrap block supplies, which fans
them out to the first available worker.
"""

from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, Any

from a2a.helpers import new_task, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import a2a_pb2
from a2a.utils.constants import PROTOCOL_VERSION_1_0
from oneiric.core.logging import get_logger
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import Response

from mahavishnu.a2a.push import (
    allow_local_or_public_push_url,
    build_push_notifications,
)
from mahavishnu.core.status import WorkerStatus

if TYPE_CHECKING:
    from a2a.server.events import EventQueue
    from starlette.types import ASGIApp, Receive, Scope, Send

    from mahavishnu.core.config import A2ASettings

logger = get_logger(__name__)

AGENT_CARD_URL = "/.well-known/agent-card.json"
RPC_PATH = "/"
PUBLIC_PATHS = frozenset({AGENT_CARD_URL})
EMPTY_PROMPT_MESSAGE = "A2A message has no text to act on."
TIMEOUT_MESSAGE = "Task execution timed out"
FAILURE_MESSAGE = "Task execution failed"


# ─── auth middleware ──────────────────────────────────────────────────────────


class _A2ABearerMiddleware:
    """Pure ASGI Bearer-token guard for A2A task endpoints.

    ``/.well-known/agent-card.json`` is intentionally public (A2A spec
    requirement). All other routes require ``Authorization: Bearer <token>``.
    Uses pure ASGI (not BaseHTTPMiddleware) so the JSON-RPC streaming response
    is unaffected.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        auth_token: str,
        public_paths: frozenset[str] = PUBLIC_PATHS,
    ) -> None:
        self.app = app
        self._token = auth_token
        self._public_paths = public_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path") not in self._public_paths:
            headers = {k.lower(): v for k, v in scope.get("headers", [])}
            auth = headers.get(b"authorization", b"").decode()
            expected = f"Bearer {self._token}"
            # Use ``secrets.compare_digest`` for constant-time comparison —
            # plain ``!=`` is timing-attack-vulnerable. Phase 1.5 fix:
            # the A2A Bearer middleware used ``!=`` which is forbidden.
            # (This same fix lives in ``mahavishnu/acp/auth.py``; the two
            # implementations converge via ``build_execute_fn``.)
            if not secrets.compare_digest(auth.encode(), expected.encode()):
                response = Response(
                    '{"error":"Unauthorized"}',
                    status_code=401,
                    media_type="application/json",
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


# ─── helpers ──────────────────────────────────────────────────────────────────


def _get_version() -> str:
    try:
        from importlib.metadata import version

        return version("mahavishnu")
    except ImportError, KeyError, ValueError, OSError:  # missing or unparsable metadata
        return "0.0.0"


def _build_agent_card(settings: A2ASettings, base_url: str) -> a2a_pb2.AgentCard:
    """Build the A2A agent card advertised at the well-known route."""
    card = settings.card
    return a2a_pb2.AgentCard(
        name=card.name,
        description=card.description,
        version=card.version or _get_version(),
        supported_interfaces=[
            a2a_pb2.AgentInterface(
                url=f"{base_url.rstrip('/')}{RPC_PATH}",
                protocol_binding="JSONRPC",
                protocol_version=PROTOCOL_VERSION_1_0,
            )
        ],
        capabilities=a2a_pb2.AgentCapabilities(
            streaming=card.capabilities.streaming,
            push_notifications=card.capabilities.pushNotifications,
        ),
        default_input_modes=["text/plain"],
        default_output_modes=["text/plain"],
        skills=[
            a2a_pb2.AgentSkill(
                id=skill["id"],
                name=skill["name"],
                description=skill["description"],
                tags=[skill["id"]],
            )
            for skill in card.skills
        ],
    )


async def _finish(updater: TaskUpdater, method: str, text: str) -> None:
    """Publish a terminal status update without masking an already-terminal task."""
    message = updater.new_agent_message([new_text_part(text)])
    try:
        await getattr(updater, method)(message=message)
    except RuntimeError:
        logger.debug("A2A task %s was already terminal", updater.task_id)


# ─── executor ─────────────────────────────────────────────────────────────────


class _WorkerAgentExecutor(AgentExecutor):
    """Dispatch inbound A2A tasks through Mahavishnu's worker ``execute_fn``."""

    def __init__(self, execute_fn: Any, *, timeout_seconds: float = 600.0) -> None:
        self._execute_fn = execute_fn
        self._timeout_seconds = timeout_seconds

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        """Run the prompt through ``execute_fn`` and publish A2A task updates."""
        task_id = context.task_id or ""
        context_id = context.context_id or ""
        updater = TaskUpdater(event_queue, task_id, context_id)
        history = [context.message] if context.message is not None else []
        await event_queue.enqueue_event(
            new_task(task_id, context_id, a2a_pb2.TASK_STATE_SUBMITTED, history=history)
        )
        prompt = context.get_user_input().strip()
        if not prompt:
            await _finish(updater, "reject", EMPTY_PROMPT_MESSAGE)
            return
        await updater.start_work()
        try:
            async with asyncio.timeout(self._timeout_seconds):
                result = await self._execute_fn({"prompt": prompt})
        except TimeoutError:
            logger.warning(
                "A2A task timed out (%.0fs) for task_id=%s",
                self._timeout_seconds,
                task_id,
            )
            await _finish(updater, "failed", TIMEOUT_MESSAGE)
            return
        except asyncio.CancelledError:
            raise
        except Exception:  # HTTP handler — every task failure surfaces as a structured A2A failed response, never a stack trace
            logger.exception("A2A task handler error")
            await _finish(updater, "failed", FAILURE_MESSAGE)
            return
        if result.status == WorkerStatus.COMPLETED:
            try:
                await updater.add_artifact(
                    [new_text_part(result.output or "")],
                    name="response",
                    last_chunk=True,
                )
                await updater.complete()
            except RuntimeError:
                logger.debug("A2A task %s was already terminal", task_id)
            return
        await _finish(updater, "failed", result.error or "Worker failed")

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        """Mark the task canceled; the framework cancels the running execute."""
        updater = TaskUpdater(
            event_queue, context.task_id or "", context.context_id or ""
        )
        try:
            await updater.cancel()
        except RuntimeError:
            logger.debug("A2A task %s was already terminal", context.task_id)


# ─── public factory ───────────────────────────────────────────────────────────


def build_a2a_router(
    settings: A2ASettings,
    execute_fn: Any,
    auth_token: str | None = None,
) -> Starlette:
    """Build a Starlette sub-application exposing the A2A JSON-RPC interface.

    When ``settings.require_auth`` is True and ``auth_token`` is provided,
    ``message/send`` and ``message/stream`` (and the other task operations)
    require ``Authorization: Bearer <token>``. ``/.well-known/agent-card.json``
    is always public per the A2A spec.
    """
    card = _build_agent_card(settings, settings.base_url)
    push_store, push_sender = build_push_notifications()
    handler = DefaultRequestHandler(
        agent_executor=_WorkerAgentExecutor(
            execute_fn, timeout_seconds=settings.task_timeout_seconds
        ),
        task_store=InMemoryTaskStore(),
        agent_card=card,
        push_config_store=push_store,
        push_sender=push_sender,
        push_url_validator=allow_local_or_public_push_url,
    )
    routes = [
        *create_agent_card_routes(card),
        *create_jsonrpc_routes(handler, rpc_url=RPC_PATH, enable_v0_3_compat=True),
    ]
    middleware: list[Middleware] = []
    if settings.require_auth:
        if auth_token:
            middleware = [Middleware(_A2ABearerMiddleware, auth_token=auth_token)]
        else:
            logger.warning(
                "A2A server: require_auth=True but no auth_token available — "
                "task endpoints are UNPROTECTED. Set auth.enabled + auth.secret to fix."
            )
    return Starlette(routes=routes, middleware=middleware)
