"""Outbound A2A client for the agents registered under ``a2a.agents``."""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import TYPE_CHECKING

from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
from a2a.helpers import new_text_message
from a2a.types import a2a_pb2
import httpx

from mahavishnu.core.errors import ErrorCode, MahavishnuError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from a2a.client.client import Client

    from mahavishnu.core.config import A2AAgentEntry

DEFAULT_TIMEOUT_SECONDS = 600.0
_FAILED_STATES = frozenset({"failed", "rejected", "canceled"})


@dataclass(frozen=True)
class A2AResult:
    """Outcome of one outbound A2A task."""

    agent: str
    task_id: str
    context_id: str
    state: str
    text: str


def _auth_headers(entry: A2AAgentEntry) -> dict[str, str]:
    """Resolve the agent's bearer token from its configured env var, if any."""
    if not entry.api_key_env:
        return {}
    token = os.environ.get(entry.api_key_env, "").strip()
    return {"Authorization": f"Bearer {token}"} if token else {}


def _state_name(state: int) -> str:
    """Return the spec state name without its ``TASK_STATE_`` prefix."""
    name = a2a_pb2.TaskState.Name(state)
    return name.removeprefix("TASK_STATE_").lower()


def _message_text(message: a2a_pb2.Message) -> str:
    """Join the text parts of an A2A message."""
    return "".join(part.text for part in message.parts)


def _task_text(task: a2a_pb2.Task) -> str:
    """Join the text parts of every artifact on an A2A task."""
    return "".join(part.text for artifact in task.artifacts for part in artifact.parts)


class A2AClient:
    """Send A2A tasks to the agents configured under ``a2a.agents``."""

    def __init__(
        self,
        agents: Sequence[A2AAgentEntry],
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create a client over the configured agent registry."""
        self._agents = {entry.name: entry for entry in agents}
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    @property
    def agent_names(self) -> list[str]:
        """Return the sorted names of the agents this client can dispatch to."""
        return sorted(self._agents)

    def _entry(self, agent: str) -> A2AAgentEntry:
        entry = self._agents.get(agent)
        if entry is None:
            raise MahavishnuError(
                f"A2A agent {agent!r} is not registered",
                error_code=ErrorCode.A2A_AGENT_NOT_FOUND,
                details={"agent": agent, "known_agents": self.agent_names},
            )
        return entry

    async def send_task(
        self,
        agent: str,
        prompt: str,
        *,
        context_id: str | None = None,
        task_id: str | None = None,
    ) -> A2AResult:
        """Send ``prompt`` to ``agent`` and return its completed A2A task result.

        Raises:
            MahavishnuError: ``A2A_AGENT_NOT_FOUND`` when ``agent`` is not in
                the registry; ``A2A_AGENT_ERROR`` when the remote agent is
                unreachable, returns a failed task, or the stream fails.
        """
        entry = self._entry(agent)
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout_seconds),
                transport=self._transport,
                headers=_auth_headers(entry),
            ) as http:
                card = await A2ACardResolver(http, entry.url).get_agent_card()
                client = ClientFactory(
                    ClientConfig(httpx_client=http, streaming=False)
                ).create(card)
                return await self._send(
                    client,
                    agent,
                    prompt,
                    context_id=context_id,
                    task_id=task_id,
                )
        except MahavishnuError:
            raise
        except Exception as exc:
            raise MahavishnuError(
                f"A2A agent {agent!r} request failed: {exc}",
                error_code=ErrorCode.A2A_AGENT_ERROR,
                details={"agent": agent, "url": entry.url, "error": str(exc)},
            ) from exc

    async def _send(
        self,
        client: Client,
        agent: str,
        prompt: str,
        *,
        context_id: str | None,
        task_id: str | None,
    ) -> A2AResult:
        message = new_text_message(prompt, role=a2a_pb2.ROLE_USER)
        if context_id is not None:
            message.context_id = context_id
        if task_id is not None:
            message.task_id = task_id
        request = a2a_pb2.SendMessageRequest(message=message)
        final_task: a2a_pb2.Task | None = None
        direct_message: a2a_pb2.Message | None = None
        async for event in client.send_message(request):
            kind = event.WhichOneof("payload")
            if kind == "task":
                final_task = event.task
            elif kind == "message":
                direct_message = event.message
        if final_task is not None:
            return self._task_result(agent, final_task)
        if direct_message is not None:
            return A2AResult(
                agent=agent,
                task_id=direct_message.task_id,
                context_id=direct_message.context_id,
                state="completed",
                text=_message_text(direct_message),
            )
        raise MahavishnuError(
            f"A2A agent {agent!r} returned no task or message",
            error_code=ErrorCode.A2A_AGENT_ERROR,
            details={"agent": agent},
        )

    @staticmethod
    def _task_result(agent: str, task: a2a_pb2.Task) -> A2AResult:
        state = _state_name(task.status.state)
        if state in _FAILED_STATES:
            detail = (
                _message_text(task.status.message)
                if task.status.HasField("message")
                else ""
            )
            raise MahavishnuError(
                f"A2A agent {agent!r} task {task.id} {state}: {detail or 'no detail'}",
                error_code=ErrorCode.A2A_AGENT_ERROR,
                details={"agent": agent, "task_id": task.id, "state": state},
            )
        return A2AResult(
            agent=agent,
            task_id=task.id,
            context_id=task.context_id,
            state=state,
            text=_task_text(task),
        )
