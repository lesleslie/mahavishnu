"""The single dispatch edge from the Bodai task system to the workflow lane.

This module exposes the ``mahavishnu_tasks_handoff_to_workflow`` MCP tool. It is the
only dispatch edge in the task system: every other task tool (create /
update / complete / list / get) talks to session-buddy directly; this one
talks to session-buddy *and* to mahavishnu's durable workflow lane in
sequence. The dispatch goes through the injected ``workflow_dispatch_fn``
(bound to ``mahavishnu_trigger_workflow`` / ``dispatch_workflow_async``),
NOT the pool lane's ``mahavishnu_pool_route_execute``: the handoff contract
depends on the workflow lane's repo fan-out, outcome store and durable
state that the typed ``MHV-102 / WorkflowNotReturnedError`` contract and
the ``task.handoff_orphan`` sweeper rely on.

The flow is three sequential steps wrapped in try/finally so that a
disconnect between steps 2 and 3 emits ``task.handoff_orphan`` before
re-raising:

    1. session-buddy.tasks_get(task_id)         # load the task
    2. workflow_dispatch_fn(...)                # durable workflow dispatch
    3. session-buddy.tasks_update(workflow_id)  # back-link

The back-link records WHICH workflow a task runs under. The OUTCOME --
how that workflow went -- is written back separately, when the workflow
reaches a terminal status: :func:`write_back_workflow_outcome` is
registered as a workflow-completion hook and closes the task with
session-buddy's ``tasks_complete`` / ``tasks_update``. Without it a
handed-off task stays ``open`` with a workflow id and no result.

Mahavishnu owns its own copies of :class:`HandoffParams` and
:class:`HandoffResult` (per spec — to avoid runtime cross-repo imports).
T1's ``session_buddy.mcp.tools.tasks_models`` is the source-of-truth;
the :func:`tasks_handoff_to_workflow_available` gate (T16) verifies the
shapes still match at registration time.

Registration is T18's responsibility. This module is consumed by
``mahavishnu/mcp/tools/profiles.py`` via
``register_tasks_handoff_tools(mcp, ...)``.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import logging
import re
import time
from typing import TYPE_CHECKING, Annotated, Any, Literal, NamedTuple

import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.exceptions import MCPServerError
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from mahavishnu.core.workflow_execution import register_workflow_completion_hook
from mahavishnu.mcp.tools.tasks_handoff_gate import (
    tasks_handoff_to_workflow_available,
)
from mahavishnu.mcp.tools.tasks_session_buddy_client import SessionBuddyToolError

if TYPE_CHECKING:
    from mcp_common.fastmcp import FastMCP


logger = logging.getLogger(__name__)


#: Errors that mean "the event publisher is not available".
#:
#: Held in a constant rather than written inline. ruff-format on Python
#: 3.14 rewrites ``except (A, B):`` into the unparenthesised PEP 758
#: form, which splits the clause over three lines and leaves the
#: ``noqa`` on the closing parenthesis -- a line ruff does not report
#: the diagnostic on, so the suppression stops applying and BLE001
#: fires anyway. The same pattern is used in
#: ``mahavishnu/bifrost/cache_headers.py``.
_PUBLISHER_ERRORS = (Exception,)


# ---------------------------------------------------------------------------
# Inline copies of T1 contract types (source-of-truth: session-buddy PR #1)
# ---------------------------------------------------------------------------
#
# We DO NOT import from ``session_buddy.mcp.tools.tasks_models`` at module
# load time. Mahavishnu owns its own copies so a session-buddy upgrade
# cannot break the tool signature mid-flight. The T16 gate validates at
# registration that the upstream source-of-truth still ships the matching
# shapes.

TASK_ID_PATTERN = r"^t-[0-9a-f]{32}$"

_ADAPTER = Literal["prefect", "llamaindex", "agno"]


class HandoffParams(BaseModel):
    """Typed parameters for dispatch. Replaces free-form ``dict`` so the
    MCP schema advertises valid values to clients.

    ``repo`` scopes the dispatch to ONE repository. It is required
    (directly or via the task's ``metadata["repo"]``): a durable
    workflow with no repo scope fans out over the whole repository
    catalog, which for a single task dispatch is a fleet-wide run.
    """

    model_config = ConfigDict(extra="forbid", frozen=False)

    timeout_seconds: int | None = None
    repo: str | None = None
    idempotency_key: str | None = None
    extra_metadata: dict[str, JsonValue] = Field(default_factory=dict)


class HandoffResult(BaseModel):
    """Result envelope returned by ``mahavishnu_tasks_handoff_to_workflow`` after
    step 2 (dispatch) succeeds.

    ``workflow_id`` is the identifier of the durable mahavishnu workflow
    the task was dispatched to; step 3 stores it on the task through
    session-buddy's ``tasks_link_workflow`` tool (the dedicated typed
    channel — NOT ``UpdateTaskRequest.metadata``).

    ``pool_name`` was dropped when the dispatch edge moved from the pool
    router to the durable-workflow path: a durable workflow has no pool.
    ``status`` and ``repos_processed`` are the fields that path returns.
    See ``docs/specs/2026-10-30-task-workflow-backlink-design.md``.
    """

    model_config = ConfigDict(extra="forbid", frozen=False)

    task_id: Annotated[str, Field(pattern=TASK_ID_PATTERN)]
    workflow_id: str
    adapter: _ADAPTER
    started_at: datetime
    status: str = "running"
    repos_processed: int = 0


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class TaskNotFoundError(Exception):
    """Raised when session-buddy has no record of ``task_id`` (or the caller
    cannot see it). Carries code ``MHV-101`` per the task-system spec.

    Deliberately does NOT inherit from :class:`mahavishnu.core.errors.MahavishnuError`
    because the upstream enum maps ``MHV-101`` to ``TASK_CREATION_FAILED``;
    this tool reuses the code for a ``not-found`` surface per the brief.
    The code is exposed as a plain string attribute so test assertions and
    FastMCP error envelopes can branch on it without coupling to the
    mahavishnu error taxonomy.
    """

    code: str = "MHV-101"

    def __init__(self, task_id: str, details: dict[str, Any] | None = None) -> None:
        self.task_id = str(task_id)
        self.details = {"task_id": self.task_id, **(details or {})}
        super().__init__(f"[MHV-101] Task not found: {self.task_id}")


class WorkflowNotReturnedError(Exception):
    """Raised when the dispatch succeeded but did not return a
    ``workflow_id``. The v1.1 sweeper would chase a phantom orphan if we
    emitted one here, so this surfaces as a typed caller-visible failure
    instead. Carries the raw dispatch envelope for diagnostics.
    """

    code: str = "MHV-102"

    def __init__(
        self,
        task_id: str,
        dispatch_result: dict[str, Any],
        details: dict[str, Any] | None = None,
    ) -> None:
        self.task_id = str(task_id)
        self.dispatch_result = dict(dispatch_result)
        self.details = {
            "task_id": self.task_id,
            "dispatch_keys": sorted(dispatch_result.keys()),
            **(details or {}),
        }
        super().__init__(
            f"[MHV-102] the dispatch did not return a workflow_id "
            f"for task {self.task_id}: {self.dispatch_result!r}"
        )


class NoRepoScopeError(Exception):
    """Raised when the handoff cannot scope the dispatch to a repository.

    A durable workflow with no repository scope runs over EVERY
    repository in the catalog. For a single task dispatch that is a
    fleet-wide run, so the handoff refuses rather than fanning out.

    The scope comes from ``params.repo`` or the task's
    ``metadata["repo"]``.
    """

    code: str = "MHV-103"

    def __init__(self, task_id: str, details: dict[str, Any] | None = None) -> None:
        self.task_id = str(task_id)
        self.details = {"task_id": self.task_id, **(details or {})}
        super().__init__(
            f"[MHV-103] Task {self.task_id} has no repository scope. Pass "
            f"params.repo, or set metadata['repo'] on the task -- an unscoped "
            f"dispatch would run over every repository in the catalog."
        )


# Canonical orphan reasons (per Fix Round 1). Keep these as module-level
# constants rather than an Enum so the upstream task_events literal type
# stays string-typed and avoids a cross-package import.
_ORPHAN_REASON_STEP_3_UPDATE_FAILED = "step_3_update_failed"
_ORPHAN_REASON_STEP_2_DISPATCH_FAILED = "step_2_dispatch_failed"
_ORPHAN_REASON_UNEXPECTED = "unexpected_error"


# ---------------------------------------------------------------------------
# Content validation (mirrors session-buddy's sanitizer so dispatch-time
# validation rejects the same set of malformed payloads without depending
# on session-buddy's stub publisher).
# ---------------------------------------------------------------------------

# Strip every ASCII control char except tab (\x09) and newline (\x0a).
# \x7f (DEL) is also in the strip set.
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

# 4 KiB cap mirrors session-buddy's _MAX_FIELD_BYTES.
_MAX_CONTENT_BYTES = 4096


def _validate_task_content_for_dispatch(content: str) -> str:
    """Reject malformed task content BEFORE we hit the pool router.

    Returns the sanitized content (control chars stripped, length-capped).
    Raises :class:`ValueError` (caught at the MCP boundary and surfaced as
    a validation envelope) when the input cannot be made dispatch-safe.
    """
    if not content:
        raise ValueError("task content is empty")
    sanitized = _CONTROL_CHARS.sub("", content)
    encoded = sanitized.encode("utf-8")[:_MAX_CONTENT_BYTES]
    truncated = encoded.decode("utf-8", errors="replace")
    if encoded != sanitized.encode("utf-8"):
        # Lost bytes during cap — refuse rather than silently truncate.
        raise ValueError(
            f"task content exceeds {_MAX_CONTENT_BYTES} bytes after sanitization"
        )
    return truncated


# ---------------------------------------------------------------------------
# Rate limiter (10/min per caller — spec §Input Limits)
# ---------------------------------------------------------------------------
#
# Simple in-process sliding-window limiter. The MCP server is single-process
# in current deployments; if it becomes multi-process this needs a backing
# store (Redis INCR with EXPIRE) but that is out of scope for T17.

_RATE_LIMIT_PER_MINUTE = 10


class _HandoffRateLimiter:
    """Per-caller sliding-window limiter, ``limit`` requests per 60 s."""

    def __init__(
        self, limit: int = _RATE_LIMIT_PER_MINUTE, window_seconds: int = 60
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._requests: dict[str, list[float]] = {}

    def _evict(self, key: str, now: float) -> None:
        cutoff = now - self.window_seconds
        self._requests[key] = [t for t in self._requests.get(key, []) if t > cutoff]

    def check(self, key: str) -> None:
        """Raise :class:`RateLimitError` if ``key`` is over the limit.

        Otherwise record this call and return. Tests can monkeypatch
        :func:`_derive_caller_key` to drive the limiter deterministically.
        """
        now = time.monotonic()
        self._evict(key, now)
        history = self._requests.setdefault(key, [])
        if len(history) >= self.limit:
            retry_after = int(self.window_seconds - (now - history[0])) + 1
            raise RateLimitError(
                f"tasks_handoff_to_workflow rate limit exceeded for caller {key!r}",
                retry_after_seconds=retry_after,
            )
        history.append(now)


class RateLimitError(Exception):
    """Raised by :class:`_HandoffRateLimiter` when a caller exceeds the
    per-minute cap. Carries ``retry_after_seconds`` for caller backoff."""

    def __init__(self, message: str, retry_after_seconds: int) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


_HANDOFF_RATE_LIMITER = _HandoffRateLimiter()


def _derive_caller_key() -> str:
    """Derive the per-caller identity used by the rate limiter.

    In production this is wired up by T18 from the FastMCP request
    context (auth subject + caller_kind). For now we expose a single
    module-level hook so tests can monkeypatch the key deterministically
    without forcing a FastMCP context fixture.
    """
    return "default"


# ---------------------------------------------------------------------------
# Publisher — mahavishnu publishes its own task.* events
# ---------------------------------------------------------------------------
#
# These events used to be published through session-buddy's
# ``publish_task_event_raw``, which writes through a module-level
# publisher singleton that is assigned in EXACTLY one place in the fleet:
# inside the session-buddy server process. From mahavishnu it was
# therefore a silent no-op — every ``task.handoff_orphan`` event was
# never written, so the sweeper had nothing to consume and the v1.1
# error-handling matrix never ran.
#
# Mahavishnu now publishes onto the same ``bodai:events`` Redis stream
# itself, in the flat-fields XADD shape the stream adapter expects and
# the sweeper filters on (``payload["channel"]``).


#: The Redis Stream the task system's events live on. The same stream
#: the orphan sweeper consumes.
_BODAI_EVENTS_STREAM = "bodai:events"

_PUBLISHER_ADAPTER: Any | None = None


def _get_publisher_adapter() -> Any:
    """Return the process-wide Redis Streams publisher adapter."""
    global _PUBLISHER_ADAPTER
    if _PUBLISHER_ADAPTER is None:
        from oneiric.adapters.queue.redis_streams import (
            RedisStreamsQueueAdapter,
            RedisStreamsQueueSettings,
        )

        _PUBLISHER_ADAPTER = RedisStreamsQueueAdapter(
            settings=RedisStreamsQueueSettings(stream=_BODAI_EVENTS_STREAM),
        )
    return _PUBLISHER_ADAPTER


def _task_event_publish_errors() -> tuple[type[Exception], ...]:
    """Return the concrete errors a task-event publish can raise.

    The Oneiric adapter raises ``LifecycleError`` when its client is missing,
    while ``coredis.exceptions.RedisError`` is an optional cache-group
    dependency. Both are named only when importable so a minimal install
    still narrows to the concrete runtime/IO/payload errors.
    """
    from oneiric.core.lifecycle import LifecycleError

    errors: list[type[Exception]] = [
        LifecycleError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        ExceptionGroup,
    ]
    try:
        from coredis.exceptions import RedisError
    except ImportError:  # pragma: no cover - coredis absent, no Redis client
        return tuple(errors)
    errors.append(RedisError)
    return tuple(errors)


async def _publish_task_event(event_type: str, payload: dict[str, Any]) -> None:
    """Publish a ``task.*`` event onto the ``bodai:events`` stream.

    Best-effort: a failed audit publish must never block the caller.
    The event carries a ``channel`` field — the stream adapter writes
    flat fields, and consumers filter on ``payload["channel"]``.
    """
    try:
        adapter = _get_publisher_adapter()
    except _PUBLISHER_ERRORS as exc:  # publisher unavailable — best-effort audit event
        logger.warning("tasks_handoff: no event publisher available: %s", exc)
        return
    try:
        await adapter.enqueue({"channel": event_type, **payload})
    except _task_event_publish_errors() as exc:
        logger.warning("tasks_handoff: publish %s failed: %s", event_type, exc)


def _publish_task_handoff_started(task_id: str, actor: str) -> None:
    payload = {
        "task_id": task_id,
        "actor": actor,
        "started_at": datetime.now(UTC).isoformat(),
    }
    # Awaitable shim — we deliberately do not block on this in the hot path.
    asyncio.create_task(_publish_task_event("task.handoff_started", payload))


def _publish_task_handoff_completed(
    task_id: str,
    workflow_id: str,
    adapter: str,
    actor: str,
) -> None:
    payload = {
        "task_id": task_id,
        "workflow_id": workflow_id,
        "actor": actor,
        "completed_at": datetime.now(UTC).isoformat(),
    }
    asyncio.create_task(_publish_task_event("task.handoff_completed", payload))


def _publish_task_handoff_orphan(
    task_id: str, reason: str, workflow_id: str = ""
) -> None:
    payload: dict[str, Any] = {
        "task_id": task_id,
        "actor": _derive_caller_key(),
        "reason": reason,
        "orphaned_at": datetime.now(UTC).isoformat(),
    }
    if workflow_id:
        payload["workflow_id"] = workflow_id
    asyncio.create_task(_publish_task_event("task.handoff_orphan", payload))


# ---------------------------------------------------------------------------
# Session-buddy + durable workflow dispatch call sites — module-level so tests
# can monkeypatch them at the boundary.
# ---------------------------------------------------------------------------


async def _session_buddy_get_task(task_id: str) -> dict[str, Any]:
    """Call session-buddy's ``tasks_get`` MCP tool. Module-level so tests
    can monkeypatch it. The return shape mirrors the canonical Task
    envelope (``id``, ``content``, ``owner``, ``metadata``, ...)."""
    raise NotImplementedError(
        "tasks_handoff: no session_buddy_client bound — pass one via "
        "register_tasks_handoff_tools(..., session_buddy_client=...)"
    )


async def _session_buddy_link_workflow(
    task_id: str,
    workflow_id: str,
) -> dict[str, Any]:
    """Call session-buddy's ``tasks_link_workflow`` MCP tool.

    This is the ONLY channel that writes ``Task.workflow_id``. The
    generic ``tasks_update`` metadata bag cannot reach the field — a
    metadata dict is caller-supplied content whatever key it carries.
    """
    raise NotImplementedError(
        "tasks_handoff: no session_buddy_client bound — pass one via "
        "register_tasks_handoff_tools(..., session_buddy_client=...)"
    )


async def _dispatch_workflow(
    prompt: str,
    *,
    adapter: str = "prefect",
    repo: str | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Start a durable workflow for ``prompt`` and return immediately.

    Module-level so tests can monkeypatch it. Returns the dispatch
    envelope (``workflow_id``, ``status``, ``repos_processed``, ...).

    The workflow is FIRE-AND-FORGET: the call returns while the workflow
    is still running. That is what makes the orphan case meaningful — a
    failure to record the binding leaves a workflow that is alive but
    unlinked, which the sweeper can recover.
    """
    raise NotImplementedError(
        "tasks_handoff: no workflow_dispatch_fn bound — pass one via "
        "register_tasks_handoff_tools(..., workflow_dispatch_fn=...)"
    )


# ---------------------------------------------------------------------------
# Outcome write-back — the other half of the channel
# ---------------------------------------------------------------------------
#
# The back-link is written at DISPATCH. The OUTCOME is written when the
# workflow finishes. Two different moments, two different facts:
#
#   * the back-link says "this task runs under that workflow";
#   * the outcome says "that workflow finished, and here is how".
#
# Without the second, a task handed off stays ``status: open`` with a
# ``workflow_id`` and no result — forever, because nothing else in the
# fleet observes a task's workflow.
#
# The seam is the workflow-completion hook in
# ``mahavishnu.core.workflow_execution``: a workflow that reaches a
# terminal status notifies every registered hook. This module registers
# :func:`write_back_workflow_outcome` when the handoff tool is
# registered, so the observer exists exactly when the edge does.

#: The wire names of the session-buddy task tools the write-back uses.
#: The live server registers its task tools under these names (the
#: session-buddy functions are ``session_buddy_tasks_complete`` and
#: ``session_buddy_tasks_update``); the bare ``tasks_*`` spellings are
#: not served.
_TASK_TOOL_COMPLETE = "session_buddy_tasks_complete"
_TASK_TOOL_UPDATE = "session_buddy_tasks_update"

#: The public adapter method that fronts each wire tool, when the bound
#: client exposes one. Preferred over the generic call path so the
#: write-back keeps working if the adapter's internals move.
_TASK_TOOL_METHOD = {
    _TASK_TOOL_COMPLETE: "tasks_complete",
    _TASK_TOOL_UPDATE: "tasks_update",
}

#: session-buddy caps ``result_notes`` at 4096 characters. The summary
#: is truncated to fit rather than rejected.
_MAX_RESULT_NOTES = 4000


class _TaskDispatch(NamedTuple):
    """The task a workflow was dispatched for, and the client that did it.

    The client travels with the record because the write-back must use
    the SAME session-buddy connection the dispatch used — a second
    connection would be a second MCP session to the same server.
    """

    task_id: str
    client: Any


#: The session-buddy task a workflow was dispatched for, keyed by
#: workflow id. Process-local by construction: the workflow completes in
#: the process that dispatched it.
#:
#: The entry is dropped the moment the outcome is written back. That is
#: what makes the write-back idempotent — a workflow observed complete
#: twice writes once — and it also keeps this map from growing without
#: bound. A write that FAILS keeps its entry, so a later observation
#: can retry it.
_TASK_DISPATCHES: dict[str, _TaskDispatch] = {}


def remember_task_dispatch(workflow_id: str, task_id: str, client: Any) -> None:
    """Record the task a workflow was dispatched for.

    Called as soon as the dispatch produces a workflow id — BEFORE the
    back-link is attempted — so a workflow whose link failed still gets
    its outcome written back. The sweeper recovers the link; the outcome
    is a separate record and must not wait on it.
    """
    _TASK_DISPATCHES[workflow_id] = _TaskDispatch(task_id=task_id, client=client)


def _summarize_workflow_outcome(
    workflow_id: str,
    status: str,
    outcome: dict[str, Any],
) -> str:
    """Render a workflow outcome as one bounded, human-readable note.

    The note lands in the task's ``result_notes``. It is a summary, not
    a dump: the per-repo results stay in mahavishnu's workflow state,
    and the task carries the headline plus enough detail to act on.
    """
    parts = [f"workflow {workflow_id} {status}"]
    adapter = outcome.get("adapter")
    if adapter:
        parts.append(f"adapter={adapter}")
    repos = outcome.get("repos_processed")
    if isinstance(repos, int):
        failed = outcome.get("failed_repos")
        detail = f"{repos} repo(s) processed"
        if isinstance(failed, int):
            detail += f", {failed} failed"
        parts.append(detail)
    seconds = outcome.get("execution_time_seconds")
    if isinstance(seconds, int | float):
        parts.append(f"{seconds:.2f}s")
    error = outcome.get("error")
    if error:
        parts.append(f"error: {error}")
    errors = outcome.get("errors")
    if isinstance(errors, list) and errors:
        rendered = "; ".join(
            str(entry.get("error", entry)) if isinstance(entry, dict) else str(entry)
            for entry in errors
        )
        parts.append(f"repo errors: {rendered}")
    return " | ".join(parts)[:_MAX_RESULT_NOTES]


async def _call_session_buddy_task_tool(
    client: Any,
    tool: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Call one session-buddy task tool through the bound client.

    The bound client is the SAME session-buddy connection the handoff
    edge already holds; the write-back must not open a second one.

    A public adapter method (``tasks_complete`` / ``tasks_update``) is
    preferred when the client exposes one. Otherwise the adapter's
    generic ``_call`` path is used — the same path ``tasks_get`` and
    ``tasks_link_workflow`` take.
    """
    method_name = _TASK_TOOL_METHOD.get(tool)
    method = getattr(client, method_name, None) if method_name else None
    if callable(method):
        return await method(**arguments)
    generic = getattr(client, "_call", None)
    if not callable(generic):
        raise TypeError(
            f"tasks_handoff: the bound session-buddy client cannot call "
            f"{tool!r} — it exposes neither a public task method nor the "
            "generic _call path"
        )
    return await generic(tool, arguments)


async def _write_outcome_to_task(
    dispatch: _TaskDispatch,
    status: str,
    summary: str,
) -> None:
    """Apply a workflow outcome to its task through session-buddy.

    A completed workflow closes the task (``tasks_complete``). A failed
    or partial one leaves it actionable (``tasks_update`` with
    ``status='blocked'``) rather than marking work done that did not
    happen.

    Neither path carries a ``workflow_id``: the field is server-set by
    ``tasks_link_workflow`` alone, and a caller-supplied value could
    never reach it anyway (REQ-TASKLINK-005). The ``metadata`` bag is
    not used either — ``tasks_update`` REPLACES that bag, so writing
    the outcome into it would erase the task's own metadata.

    Each outcome calls the client's PUBLIC method directly. The narrow
    adapter grew ``tasks_complete`` / ``tasks_update`` for this
    write-back, so a real client always exposes them, and a direct
    attribute call is what makes the wiring legible: a name resolved
    through a dispatch table is invisible to a reader and to a static
    analyser alike, so the method reads as unwired even though the
    call site is right there. A client that exposes only the generic
    ``_call`` path still works — it falls back to the same wire name
    the public method sends.
    """
    client = dispatch.client
    task_id = dispatch.task_id
    if status == "completed":
        if callable(getattr(client, "tasks_complete", None)):
            await client.tasks_complete(task_id=task_id, result_notes=summary)
            return
        await _call_session_buddy_task_tool(
            client,
            _TASK_TOOL_COMPLETE,
            {"task_id": task_id, "result_notes": summary},
        )
        return
    request = {"status": "blocked", "result_notes": summary}
    if callable(getattr(client, "tasks_update", None)):
        await client.tasks_update(task_id=task_id, request=request)
        return
    await _call_session_buddy_task_tool(
        client,
        _TASK_TOOL_UPDATE,
        {"task_id": task_id, "request": request},
    )


#: Failures of writing a workflow outcome back to session-buddy: the narrow
#: adapter's typed ``SessionBuddyToolError``, MCP client errors
#: (``MCPServerError``/``MCPError``), HTTP/socket failures
#: (``httpx.HTTPError``/``OSError``), session-setup ``RuntimeError``,
#: malformed payload/response handling (``ValueError``/``TypeError``/
#: ``LookupError``/``AttributeError``), and the anyio ``ExceptionGroup`` on a
#: failed transport task group. Unexpected errors propagate.
_TASK_OUTCOME_WRITE_ERRORS: tuple[type[Exception], ...] = (
    SessionBuddyToolError,
    MCPServerError,
    MCPError,
    httpx.HTTPError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    ExceptionGroup,
)


async def write_back_workflow_outcome(  # req: REQ-TASKLINK-010
    workflow_id: str,
    status: str,
    outcome: dict[str, Any],
) -> None:
    """Write a finished workflow's outcome back to the task that dispatched it.

    Idempotent: the dispatch record is dropped as soon as the write
    succeeds, so a workflow observed complete twice writes once. A write
    that FAILS keeps its record so a later observation can retry it,
    and the failure is logged loudly — a task that silently never learns
    how its workflow ended is exactly the gap this closes.

    Implements: REQ-TASKLINK-010
    """
    dispatch = _TASK_DISPATCHES.get(workflow_id)
    if dispatch is None:
        # Either this workflow was not dispatched through the task edge,
        # or its outcome was already written back.
        return
    summary = _summarize_workflow_outcome(workflow_id, status, outcome)
    try:
        await _write_outcome_to_task(dispatch, status, summary)
    except _TASK_OUTCOME_WRITE_ERRORS:
        logger.exception(
            "tasks_handoff: outcome write-back FAILED for workflow %s "
            "(task %s) — the task keeps its previous state and no outcome "
            "was recorded",
            workflow_id,
            dispatch.task_id,
        )
        return
    _TASK_DISPATCHES.pop(workflow_id, None)
    logger.info(
        "tasks_handoff: wrote workflow %s outcome (%s) back to task %s",
        workflow_id,
        status,
        dispatch.task_id,
    )


# ---------------------------------------------------------------------------
# Handoff step helpers
# ---------------------------------------------------------------------------
#
# The tool body below owns the rate-limit gate and delegates the
# three-step flow to :func:`_execute_handoff`. Each helper here owns ONE
# decision (dependency binding, repo scope, timeout, one orphan reason),
# so the flow stays readable and every function stays under the pyscn
# complexity ceiling.


def _resolve_handoff_dependencies(
    session_buddy_client: Any | None,
    workflow_dispatch_fn: Any | None,
) -> tuple[Any, Any, Any, Any]:
    """Bind the injected dependencies (if any) at call time.

    A registration-time miss must not blow up test discovery, so the
    unbound case falls back to the module-level stubs that raise a clear
    ``NotImplementedError``.

    The client itself is returned alongside its methods: the outcome
    write-back travels with the dispatch record so it reuses the SAME
    session-buddy connection this edge already holds.
    """
    get_task = (
        session_buddy_client.tasks_get
        if session_buddy_client is not None
        else _session_buddy_get_task
    )
    link_workflow = (
        session_buddy_client.tasks_link_workflow
        if session_buddy_client is not None
        else _session_buddy_link_workflow
    )
    dispatch = (
        workflow_dispatch_fn if workflow_dispatch_fn is not None else _dispatch_workflow
    )
    return get_task, link_workflow, dispatch, session_buddy_client


def _normalize_repo_scope(value: Any) -> str | None:
    """Return a usable repo scope, or ``None`` when there is none.

    An empty or whitespace-only value is no scope at all.
    """
    if not isinstance(value, str):
        return None
    return value.strip() or None


def _task_repo_scope(task: dict[str, Any]) -> str | None:
    """Return the repo scope named by the task's metadata, if any."""
    task_metadata = task.get("metadata")
    candidate = task_metadata.get("repo") if isinstance(task_metadata, dict) else None
    if isinstance(candidate, str) and candidate.strip():
        return candidate.strip()
    return None


def _resolve_repo_scope(
    params: HandoffParams | None,
    task: dict[str, Any],
    task_id: str,
) -> str:
    """Resolve the repository scope, or refuse the dispatch.

    The scope is normalised here, once, because the call site turns a
    falsy repo into ``repos=None`` -- the *unrestricted* dispatch this
    check exists to refuse. An empty or whitespace-only value is no
    scope at all, so it falls back to the task's metadata and is refused
    if the metadata does not name one either.
    """
    repo = _normalize_repo_scope(params.repo if params else None)
    if not repo:
        repo = _task_repo_scope(task)
    if not repo:
        raise NoRepoScopeError(task_id)
    return repo


def _resolve_dispatch_timeout(
    params: HandoffParams | None,
    timeout: int | None,
) -> float | None:
    """Resolve the dispatch timeout: ``params`` first, then the argument."""
    dispatch_timeout = (
        params.timeout_seconds
        if (params and params.timeout_seconds is not None)
        else timeout
    )
    return float(dispatch_timeout) if dispatch_timeout is not None else None


def _raise_if_workflow_id_missing(
    task_id: str,
    workflow_id: str,
    dispatch_result: dict[str, Any],
) -> None:
    """Refuse a dispatch that came back without a usable workflow id.

    The dispatch succeeded but didn't give us a usable ``workflow_id``.
    Don't emit an orphan -- the sweeper would chase a phantom (Fix
    Round 1 #5). Surface as a typed caller-visible error instead.

    ``"unknown"`` is the literal the durable path returns when the
    adapter produced no id, so it has to be rejected here or every task
    would end up bound to a workflow called "unknown".
    """
    if not workflow_id or workflow_id == "unknown":
        raise WorkflowNotReturnedError(
            task_id=task_id,
            dispatch_result=dispatch_result,
        )


def _emit_step2_dispatch_orphan(task_id: str) -> None:
    """Emit the step-2 orphan marker (no workflow exists yet).

    Step 2 dispatch failure -- no workflow exists, so emit an orphan
    with ``workflow_id=""`` so the v1.1 sweeper can tell step-2 from
    step-3 failures (Fix Round 1 #4).
    """
    _publish_task_handoff_orphan(
        task_id=task_id,
        reason=_ORPHAN_REASON_STEP_2_DISPATCH_FAILED,
        workflow_id="",
    )


def _emit_step3_update_orphan(task_id: str, workflow_id: str) -> None:
    """Emit the step-3 orphan marker (the workflow is alive, unlinked).

    Workflow is running, task not linked -> orphan with the canonical
    step-3 reason (Fix Round 1 #4).
    """
    _publish_task_handoff_orphan(
        task_id=task_id,
        reason=_ORPHAN_REASON_STEP_3_UPDATE_FAILED,
        workflow_id=workflow_id,
    )


def _emit_caller_disconnected_orphan(
    task_id: str,
    workflow_id: str | None,
) -> None:
    """Emit the cancellation orphan marker (the caller vanished mid-flight).

    Caller disconnected between step 2 and step 3 -- workflow is
    running, task not updated. Emit orphan so v1.1 sweeper can re-link,
    then the caller sees the cancellation.
    """
    _publish_task_handoff_orphan(
        task_id=task_id,
        reason="caller_disconnected",
        workflow_id=workflow_id or "",
    )


def _emit_unexpected_orphan(task_id: str, workflow_id: str) -> None:
    """Emit the unexpected-failure orphan marker.

    Catch-all for anything the inner branches didn't tag. If step 2
    returned a workflow_id but the failure happened AFTER (e.g. step 3
    fault OR a downstream consumer error), tag the orphan with the
    unexpected_error reason so the v1.1 sweeper can disambiguate.
    """
    _publish_task_handoff_orphan(
        task_id=task_id,
        reason=_ORPHAN_REASON_UNEXPECTED,
        workflow_id=workflow_id,
    )


async def _execute_handoff(
    task_id: str,
    adapter: _ADAPTER,
    params: HandoffParams | None,
    timeout: int | None,
    caller_key: str,
    session_buddy_client: Any | None,
    workflow_dispatch_fn: Any | None,
) -> HandoffResult:
    """Run the three-step handoff and return the result envelope.

    Step 1 loads the task, step 2 dispatches the durable workflow, step
    3 binds the resulting ``workflow_id`` back to the task. Steps 2 + 3
    live in one try/except so a disconnect between them emits
    ``task.handoff_orphan`` before re-raising.
    """
    get_task, link_workflow, dispatch, task_client = _resolve_handoff_dependencies(
        session_buddy_client,
        workflow_dispatch_fn,
    )

    # ---- Step 1: lookup ----
    try:
        task = await get_task(task_id=task_id)
    except SessionBuddyToolError:
        # A REFUSED CALL is not a MISSING TASK. The adapter raises this
        # when the wire name is wrong or the server rejected the
        # request; reporting that as "task not found" would send the
        # operator hunting for a task that is sitting right there.
        raise
    except Exception as exc:  # session-buddy lookup — broad catch re-raises typed TaskNotFoundError regardless of underlying session-buddy exception
        raise TaskNotFoundError(task_id, details={"cause": type(exc).__name__}) from exc

    # Content must be dispatch-safe (mirrors session-buddy's sanitizer).
    task_content = _validate_task_content_for_dispatch(str(task.get("content", "")))

    # Repo scope. A durable workflow with no scope runs over every
    # repository in the catalog, so an unscoped dispatch is refused
    # rather than fanned out.
    repo = _resolve_repo_scope(params, task, task_id)

    # ---- Event: handoff_started ----
    started_at = datetime.now(UTC)
    _publish_task_handoff_started(task_id=task_id, actor=caller_key)

    # ---- Steps 2 + 3 in try/finally so orphan is emitted on disconnect ----
    workflow_id: str | None = None
    dispatch_status = "running"
    repos_processed = 0
    # Set to True by any inner ``except`` that has already emitted an
    # orphan event. The outer ``except Exception`` checks this flag
    # to avoid double-emission when step 3's failure bubbles up.
    orphan_handled = False
    try:
        dispatch_timeout = _resolve_dispatch_timeout(params, timeout)

        try:
            dispatch_result = await dispatch(
                prompt=task_content,
                adapter=adapter,
                repo=repo,
                timeout=dispatch_timeout,
            )
        except Exception:  # step-2 dispatch failure — broad catch to emit orphan marker then re-raise as typed HandoffError
            _emit_step2_dispatch_orphan(task_id)
            orphan_handled = True
            raise

        workflow_id = str(dispatch_result.get("workflow_id", "") or "")
        dispatch_status = str(dispatch_result.get("status", "running") or "running")
        repos_processed = int(dispatch_result.get("repos_processed", 0) or 0)

        _raise_if_workflow_id_missing(task_id, workflow_id, dispatch_result)

        # Remember the dispatch BEFORE the back-link: the outcome
        # write-back must also happen for a workflow whose link failed
        # (the sweeper recovers the link; the outcome is separate).
        remember_task_dispatch(workflow_id, task_id, task_client)

        # ---- Step 3: bind the workflow to the task ----
        # req: REQ-TASKLINK-006, REQ-TASKLINK-001
        try:
            await link_workflow(
                task_id=task_id,
                workflow_id=workflow_id,
            )
        except Exception:  # step-3 back-link failure — broad catch to emit orphan marker then re-raise (workflow is alive, just task not updated)
            _emit_step3_update_orphan(task_id, workflow_id)
            orphan_handled = True
            raise

        # ---- Event: handoff_completed ----
        _publish_task_handoff_completed(
            task_id=task_id,
            workflow_id=workflow_id,
            adapter=adapter,
            actor=caller_key,
        )

        return HandoffResult(
            task_id=task_id,
            workflow_id=workflow_id,
            adapter=adapter,
            started_at=started_at,
            status=dispatch_status,
            repos_processed=repos_processed,
        )
    except asyncio.CancelledError:
        if not orphan_handled:
            _emit_caller_disconnected_orphan(task_id, workflow_id)
        raise
    except WorkflowNotReturnedError:
        # Already typed — never emitted an orphan. Re-raise as-is.
        raise
    except Exception:  # MCP tool error handler — broad catch tags unexpected failure as orphan (workflow_id unknown) then re-raises
        if workflow_id and not orphan_handled:
            _emit_unexpected_orphan(task_id, workflow_id)
        raise


# ---------------------------------------------------------------------------
# Tool registration
# ---------------------------------------------------------------------------


def register_tasks_handoff_tools(
    mcp: FastMCP,
    *,
    session_buddy_client: Any | None = None,
    workflow_dispatch_fn: Any | None = None,
) -> bool:
    """Register ``mahavishnu_tasks_handoff_to_workflow`` with the FastMCP server.

    Args:
        mcp: FastMCP server instance (T18 wires this via profiles.py).
        session_buddy_client: Optional object exposing ``tasks_get`` and
            ``tasks_link_workflow`` awaitables (any duck-type —
            typically the session-buddy MCP client wired through
            MahavishnuSettings). When ``None``, the tool body raises a
            clear ``NotImplementedError`` rather than crashing on import.
            The same client is used for the outcome write-back, so the
            edge never opens a second session-buddy connection.
        workflow_dispatch_fn: Optional callable that starts a durable
            workflow and returns its dispatch envelope. When ``None``,
            the tool body raises a clear ``NotImplementedError``.

    Both arguments are intentionally optional so this module can be
    imported by test suites that exercise just the validation /
    rate-limit / event-publish branches without binding the upstream
    clients.

    Registration also installs the workflow-completion hook that writes
    a finished workflow's outcome back to the task that dispatched it.

    Returns:
        ``True`` when the tool was registered, ``False`` when the
        installed session-buddy does not provide a usable task-system
        contract (missing, outdated, or failing to import).

        This does NOT raise on a contract mismatch. The registration
        runs inside ``FastMCPServer.__init__``, so raising here would
        take the WHOLE mahavishnu MCP server down over one missing
        tool. A version skew should cost the fleet the handoff edge, not
        the orchestrator.
    """
    # Registration-time gate (Fix Round 1 #2): surface session-buddy
    # absence once, at registration, not on every call.
    if not tasks_handoff_to_workflow_available():
        logger.warning(
            "mahavishnu_tasks_handoff_to_workflow NOT registered — the installed "
            "session-buddy does not provide a usable task-system "
            "contract (missing, outdated, or failing to import)"
        )
        return False

    # The observer for the workflow's OUTCOME. Registered here, not at
    # import time, so it exists exactly when the edge does: a server
    # whose contract gate is closed has no handoff, and therefore no
    # dispatch to write an outcome back for.
    register_workflow_completion_hook(write_back_workflow_outcome)

    # req: REQ-CX2-001
    @mcp.tool()
    async def mahavishnu_tasks_handoff_to_workflow(  # req: REQ-TASKLINK-007
        task_id: Annotated[str, Field(pattern=TASK_ID_PATTERN)],
        adapter: _ADAPTER = "prefect",
        params: HandoffParams | None = None,
        timeout: int | None = None,
    ) -> HandoffResult:
        """Dispatch a session-buddy task to a Mahavishnu workflow.

        Single dispatch edge: looks up the task, starts a durable
        workflow, then binds the resulting ``workflow_id`` to the task
        through session-buddy's ``tasks_link_workflow``. The workflow
        runs FIRE-AND-FORGET, so the task is bound to a workflow that is
        still running; a failure between steps 2 and 3 emits
        ``task.handoff_orphan`` so the sweeper can re-link later.

        The tool returns at DISPATCH. The workflow's OUTCOME is written
        back to the task separately, when the workflow reaches a
        terminal status: the task is closed with the outcome summary
        (or marked blocked, for a failure), so a handed-off task never
        stays ``open`` with a workflow id and no result.

        The dispatch is scoped to ONE repository. Without an explicit
        scope the durable path fans out over the whole repository
        catalog, which for a single task is a fleet-wide run — so the
        scope comes from ``params.repo`` or the task's
        ``metadata["repo"]``, and a task with neither is refused.

        Rate limit: 10 calls/minute per caller.
        """
        caller_key = _derive_caller_key()
        try:
            _HANDOFF_RATE_LIMITER.check(caller_key)
        except RateLimitError as exc:
            # Always raises (by contract — see helper). No fallback path.
            _raise_rate_limited(exc)
            # ``_raise_rate_limited`` is contract-bound to raise. The
            # bare ``raise`` below is a defensive ``NoReturn`` hint for
            # ty / mypy: if the helper ever stops raising, re-raise
            # ``RateLimitError`` rather than silently falling through.
            raise

        # Bind the injected dependencies (if any) at call time so a
        # registration-time miss doesn't blow up test discovery, then
        # run the three-step flow.
        return await _execute_handoff(
            task_id=task_id,
            adapter=adapter,
            params=params,
            timeout=timeout,
            caller_key=caller_key,
            session_buddy_client=session_buddy_client,
            workflow_dispatch_fn=workflow_dispatch_fn,
        )

    # The tool is registered. Returning ``True`` is the contract the caller
    # checks; without it the function falls off the end and implicitly
    # returns ``None``, which is not assignable to the declared ``bool``.
    return True


def _raise_rate_limited(exc: RateLimitError) -> None:
    """Log + re-raise :class:`RateLimitError`.

    Renamed from ``_rate_limited_envelope`` (Fix Round 1 #3): the helper
    has always raised — it never returned a :class:`HandoffResult`
    placeholder. The name now matches the behavior at the call site.

    Raising (not returning) keeps the :class:`HandoffResult` envelope
    contract honest: a rate-limit denial has no workflow yet, so the
    contract forbids returning one. FastMCP translates the raised
    exception into a structured error envelope upstream.
    """
    logger.warning("mahavishnu_tasks_handoff_to_workflow rate-limited: %s", exc)
    raise exc
