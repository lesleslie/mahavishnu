"""Per-engine ``emit_node`` dispatch tables.

Six engines — Prefect, LlamaIndex, Agno, Hatchet, pydantic_ai, worker — each
with a thin dispatcher function ``emit_<engine>_node(spec, mcp) -> NodeHandle``.
The dispatchers share ``_dispatch_with_envelope`` so the body that persists the
``CapabilityEnvelope`` is written once (the only per-engine difference is the
``task`` dict shape and the ``flow_run_id`` field name).

The dispatch table is registered into ``mahavishnu.core.conductor._EMIT_NODE_DISPATCH``
on import. Tests pass a fresh adapter registry to ``register(...)`` per test
(not module-level) — see the ``feedback-workflow-parallel-same-repo-no-isolation``
and test-coverage-review rule on shared mutable state.

Lazy import of :mod:`mahavishnu.agents.pydantic_ai` is required
because the ``ai`` PEP 735 dependency group is optional
(see AGENTS.md "Optional Dependency Groups (PEP 735)").
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
import logging
import threading
from typing import TYPE_CHECKING, Any
import uuid
import weakref

from mahavishnu.core.capabilities import (
    CapabilityEnvelope,
    EnvelopeId,
)
from mahavishnu.core.conductor import _EMIT_NODE_DISPATCH
from mahavishnu.core.conductor_types import NodeHandle, NodeSpec
from mahavishnu.core.envelopes import write_envelope
from mahavishnu.core.errors import MahavishnuError
from mahavishnu.core.task_envelope import worker_task_projection

if TYPE_CHECKING:
    from mahavishnu.core.adapters_contract.base import OrchestratorAdapter
    from mahavishnu.core.mcp_bridge import MCPClient

logger = logging.getLogger(__name__)

#: Typed failures an engine adapter's ``execute`` raises as part of its
#: contract: ``PrefectError``, ``AgnoError``, ``PydanticAIAdapterError``,
#: ``AdapterInitializationError`` and the LlamaIndex adapter errors are all
#: ``MahavishnuError`` subclasses.
_ADAPTER_EXECUTE_ERRORS: tuple[type[Exception], ...] = (MahavishnuError,)

#: The worker adapter validates its task with ``ValueError``
#: (``adapters/orchestration/worker.py`` -- missing prompt, count < 1), so a contract
#: failure from that adapter is persisted as a failed envelope. Scoped to the
#: worker emitter so an unrelated engine's ``ValueError`` still propagates.
_WORKER_ADAPTER_EXECUTE_ERRORS: tuple[type[Exception], ...] = (
    MahavishnuError,
    ValueError,
)


# Registry of live OrchestratorAdapter instances — populated by ``register()``.
# Tests inject mocks; production code calls ``register()`` from the wiring site.
_REGISTRY: dict[str, OrchestratorAdapter] = {}


def _lookup(engine_id: str) -> OrchestratorAdapter | None:
    """Return the registered adapter for ``engine_id`` (None if absent)."""
    return _REGISTRY.get(engine_id)


def _new_envelope_id() -> EnvelopeId:
    """Generate a fresh UUIDv4 envelope id.

    ``EnvelopeId`` is ``Annotated[str, StringConstraints(...)]`` — a UUIDv4
    format-validated newtype that resolves to ``str``. We skip runtime
    validation here because we just synthesized the UUID with ``uuid.uuid4()``,
    which by construction yields a v4 string matching the EnvelopeId pattern.
    The type annotation widens the return to ``EnvelopeId`` for callers.
    """
    return str(uuid.uuid4())


#: Config-loading failures that fail closed (no broad ``Exception`` needed).
_CONFIG_LOAD_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    ImportError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)

#: Contract failures a pydantic_ai adapter initialize may raise.
_PYDANTICAI_INIT_ERRORS: tuple[type[Exception], ...] = (
    MahavishnuError,
    ImportError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
    ExceptionGroup,
)

#: Serialises pydantic_ai adapter construction/binding/initialization across
#: concurrent DAG nodes sharing the process-global adapter registry. One lock
#: per event loop: a contended asyncio.Lock binds to its loop, so a shared
#: instance would break the next loop that contends on it.
_PYDANTICAI_LOCKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, asyncio.Lock
] = weakref.WeakKeyDictionary()
_PYDANTICAI_LOCKS_GUARD = threading.Lock()

#: One shared in-memory fallback DLQ for dispatch outside an app; never opens
#: the shared DLQ state file, so it is neither a second writer nor sync I/O.
_FALLBACK_DLQ: Any | None = None

#: Last initialization failure per engine id, so later nodes do not re-run
#: initialize() and build a fresh DLQ.
_PYDANTICAI_INIT_FAILURES: dict[str, str] = {}


def _pydanticai_lock() -> asyncio.Lock:
    """Return the pydantic-ai dispatch lock for the running event loop."""
    loop = asyncio.get_running_loop()
    lock = _PYDANTICAI_LOCKS.get(loop)
    if lock is None:
        with _PYDANTICAI_LOCKS_GUARD:
            lock = _PYDANTICAI_LOCKS.get(loop)
            if lock is None:
                lock = asyncio.Lock()
                _PYDANTICAI_LOCKS[loop] = lock
    return lock


def _fallback_dlq() -> Any:
    """Return the process-wide in-memory DLQ used when no app DLQ exists."""
    global _FALLBACK_DLQ
    if _FALLBACK_DLQ is None:
        from mahavishnu.core.dead_letter_queue import DeadLetterQueue

        _FALLBACK_DLQ = DeadLetterQueue()
    return _FALLBACK_DLQ


def _pydanticai_runtime() -> tuple[Any, Any]:
    """Return the app-owned DLQ and pool broadcaster for the pydantic-ai adapter.

    Reuses ``app.dlq`` when the app context exposes one so tool failures reach
    the same OpenSearch client and metrics as the rest of the failure paths;
    outside an app a shared in-memory DLQ is used instead of opening the
    shared state file from the async dispatch path.
    """
    from mahavishnu.core.context import get_app_from_context, get_websocket_server
    from mahavishnu.pools.websocket import create_broadcaster

    app = get_app_from_context()
    dlq = getattr(app, "dlq", None) if app is not None else None
    if dlq is None:
        dlq = _fallback_dlq()
    return dlq, create_broadcaster(get_websocket_server())


async def _failed_pydanticai_handle(
    spec: NodeSpec, mcp: MCPClient, message: str
) -> NodeHandle:
    """Persist a failed envelope for a pydantic_ai node and return its handle."""
    envelope = _build_envelope(
        spec,
        io_out={"error": message},
        parent_envelope_ids=spec.parent_envelope_ids,
    )
    await write_envelope(envelope, mcp=mcp)
    return NodeHandle(
        envelope_id=envelope.envelope_id,
        engine_id=spec.engine_id,
        status="failed",
        error=message,
        output=None,
        stage_index=spec.stage_index,
        stage_count=spec.stage_count,
        derived_input=spec.derived_input,
        permission_mode=spec.permission_mode,
        permission_mode_opt_in=spec.permission_mode_opt_in,
        workflow_id=spec.workflow_id,
    )


async def _failed_pydanticai_init(
    spec: NodeSpec, mcp: MCPClient, exc: Exception
) -> NodeHandle:
    """Record and persist an initialization failure for one engine id."""
    message = f"pydantic_ai adapter initialization failed: {exc}"
    logger.exception("pydantic_ai adapter initialization failed")
    _PYDANTICAI_INIT_FAILURES[spec.engine_id] = message
    return await _failed_pydanticai_handle(spec, mcp, message)


async def _ensure_pydanticai_adapter(
    spec: NodeSpec, mcp: MCPClient
) -> tuple[Any | None, NodeHandle | None]:
    """Return an initialized pydantic_ai adapter or a failed NodeHandle."""
    from mahavishnu.agents.pydantic_ai import (
        PydanticAIAdapter,
        PydanticAISettings,
        default_primary_model_config,
    )
    from mahavishnu.core.config import get_settings

    adapter = _lookup(spec.engine_id)
    if adapter is not None and getattr(adapter, "_initialized", True):
        return adapter, None

    prior_failure = _PYDANTICAI_INIT_FAILURES.get(spec.engine_id)
    if prior_failure is not None:
        return None, await _failed_pydanticai_handle(spec, mcp, prior_failure)

    try:
        settings = get_settings()
    except _CONFIG_LOAD_ERRORS:
        settings = None
        enabled = False
    else:
        enabled = settings.adapters.pydantic_ai_enabled

    if adapter is None:
        if not enabled:
            return None, await _failed_pydanticai_handle(
                spec,
                mcp,
                "pydantic_ai adapter disabled; set adapters.pydantic_ai_enabled=true",
            )
        primary_model = default_primary_model_config()
        dead_letter_queue, event_broadcaster = _pydanticai_runtime()
        adapter = PydanticAIAdapter(
            PydanticAISettings(primary_model=primary_model),
            dead_letter_queue=dead_letter_queue,
            event_broadcaster=event_broadcaster,
        )
        try:
            await adapter.initialize()
        except _PYDANTICAI_INIT_ERRORS as exc:
            return None, await _failed_pydanticai_init(spec, mcp, exc)
        _PYDANTICAI_INIT_FAILURES.pop(spec.engine_id, None)
        _REGISTRY[spec.engine_id] = adapter
        return adapter, None

    if isinstance(adapter, PydanticAIAdapter):
        dead_letter_queue, event_broadcaster = _pydanticai_runtime()
        adapter.bind_runtime(
            dead_letter_queue=dead_letter_queue,
            event_broadcaster=event_broadcaster,
        )
        try:
            await adapter.initialize()
        except _PYDANTICAI_INIT_ERRORS as exc:
            return None, await _failed_pydanticai_init(spec, mcp, exc)
        _PYDANTICAI_INIT_FAILURES.pop(spec.engine_id, None)
    return adapter, None


def _build_envelope(
    spec: NodeSpec,
    *,
    io_out: dict[str, str],
    parent_envelope_ids: tuple[EnvelopeId, ...],
) -> CapabilityEnvelope:
    """Assemble a ``CapabilityEnvelope`` from a ``NodeSpec`` + adapter response."""
    return CapabilityEnvelope(
        envelope_id=_new_envelope_id(),
        capability_id=spec.capability_id,
        engine_id=spec.engine_id,
        io_out=io_out,
        produced_at=datetime.now(UTC),
        trace_id=spec.trace_id,
        parent_envelope_ids=list(parent_envelope_ids),
        sensitivity="internal",
        workflow_id=spec.workflow_id,
        stage_index=spec.stage_index,
        stage_count=spec.stage_count,
        permission_mode=spec.permission_mode,
        permission_mode_opt_in=spec.permission_mode_opt_in,
        derived_input=spec.derived_input,
    )


def _extract_output_text(response: Any) -> str | None:
    """Extract the stage's plain-text output from an adapter response.

    The adapters report results in three shapes: a top-level ``output``, a
    list of per-repo result dicts (Prefect) whose ``result`` payload is the
    engine's output, and a mapping of worker-id -> result dict whose
    ``output`` is the worker's answer. A response with none of those has no
    output, and a stage with no output is a failed stage (never a silent
    empty string folded into the next stage).
    """
    if not isinstance(response, dict):
        return None
    direct = response.get("output")
    if isinstance(direct, str) and direct.strip():
        return direct
    results = response.get("results")
    if isinstance(results, dict):
        items: list[Any] = list(results.values())
    elif isinstance(results, list):
        items = results
    else:
        items = []
    pieces: list[str] = []
    for item in items:
        if isinstance(item, dict):
            output = item.get("output")
            if isinstance(output, str) and output.strip():
                pieces.append(output)
                continue
            nested = item.get("result")
            if isinstance(nested, dict):
                nested_output = nested.get("output")
                if isinstance(nested_output, str) and nested_output.strip():
                    pieces.append(nested_output)
                else:
                    pieces.append(json.dumps(nested, default=str))
        elif isinstance(item, str) and item.strip():
            pieces.append(item)
    if pieces:
        return "\n".join(pieces)
    for key in ("message", "detail"):
        value = response.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _redact_response_io(results: list[Any] | dict[str, Any]) -> dict[str, str]:
    """Flatten a per-repo result list or per-worker mapping into ``io_out``.

    The ``CapabilityEnvelope.io_out`` field is ``dict[str, str]`` (string-only
    after redaction; see :mod:`mahavishnu.core.capabilities`). A list gets one
    entry per result keyed ``result_{i}``; a mapping (the worker adapter keys
    results by worker id) gets one entry per key keyed ``result_{worker_id}``.
    """
    if isinstance(results, dict):
        entries: list[tuple[str, Any]] = [
            (f"result_{key}", item) for key, item in results.items()
        ]
    else:
        entries = [(f"result_{i}", item) for i, item in enumerate(results)]
    io_out: dict[str, str] = {}
    for key, item in entries:
        if isinstance(item, dict):
            value = ", ".join(f"{k}={v!r}" for k, v in item.items())
        else:
            value = str(item)
        io_out[key] = value
    return io_out


async def _dispatch_with_envelope(
    spec: NodeSpec,
    *,
    mcp: MCPClient,
    adapter: OrchestratorAdapter,
    task: dict[str, Any],
    flow_run_id_field: str | None = None,
    execute_errors: tuple[type[Exception], ...] = _ADAPTER_EXECUTE_ERRORS,
) -> NodeHandle:
    """Persist a ``CapabilityEnvelope`` after ``adapter.execute(task, repos)``.

    On exception the envelope is still persisted, carrying the error in
    ``io_out["error"]`` (the returned ``NodeHandle`` has ``status="failed"``),
    so the failure is observable via
    :func:`mahavishnu.core.envelopes.list_envelopes`.
    ``execute_errors`` defaults to the shared typed contract errors; the worker
    emitter extends it with ``ValueError``.
    """
    repos_list = list(spec.repos)
    try:
        response = await adapter.execute(task=task, repos=repos_list)
    except execute_errors as exc:
        envelope_id = _new_envelope_id()
        envelope = CapabilityEnvelope(
            envelope_id=envelope_id,
            capability_id=spec.capability_id,
            engine_id=spec.engine_id,
            io_out={"error": str(exc)},
            produced_at=datetime.now(UTC),
            trace_id=spec.trace_id,
            parent_envelope_ids=list(spec.parent_envelope_ids),
            sensitivity="internal",
            workflow_id=spec.workflow_id,
            stage_index=spec.stage_index,
            stage_count=spec.stage_count,
            permission_mode=spec.permission_mode,
            permission_mode_opt_in=spec.permission_mode_opt_in,
            derived_input=spec.derived_input,
        )
        await write_envelope(envelope, mcp=mcp)
        return NodeHandle(
            envelope_id=envelope_id,
            engine_id=spec.engine_id,
            status="failed",
            flow_run_id=None,
            error=str(exc),
            output=None,
            stage_index=spec.stage_index,
            stage_count=spec.stage_count,
            derived_input=spec.derived_input,
            permission_mode=spec.permission_mode,
            permission_mode_opt_in=spec.permission_mode_opt_in,
            workflow_id=spec.workflow_id,
        )

    status = (
        response.get("status", "failed") if isinstance(response, dict) else "failed"
    )
    raw_results = response.get("results", []) if isinstance(response, dict) else []
    if isinstance(raw_results, (list, dict)):
        io_out = _redact_response_io(raw_results)
    else:
        io_out = {}
    output_text = _extract_output_text(response)
    if output_text is not None:
        io_out["output"] = output_text
    error = response.get("error") if isinstance(response, dict) else None
    if error:
        io_out["error"] = str(error)

    envelope = _build_envelope(
        spec,
        io_out=io_out,
        parent_envelope_ids=spec.parent_envelope_ids,
    )
    await write_envelope(envelope, mcp=mcp)

    flow_run_id: str | None = None
    if flow_run_id_field and isinstance(response, dict):
        candidate = response.get(flow_run_id_field)
        if candidate is not None:
            flow_run_id = str(candidate)

    return NodeHandle(
        envelope_id=envelope.envelope_id,
        engine_id=spec.engine_id,
        status=status,
        flow_run_id=flow_run_id,
        error=str(error) if error else None,
        output=output_text,
        stage_index=spec.stage_index,
        stage_count=spec.stage_count,
        derived_input=spec.derived_input,
        permission_mode=spec.permission_mode,
        permission_mode_opt_in=spec.permission_mode_opt_in,
        workflow_id=spec.workflow_id,
    )


# ---------------------------------------------------------------------------
# Per-engine dispatcher functions
# ---------------------------------------------------------------------------


async def emit_prefect_node(spec: NodeSpec, mcp: MCPClient) -> NodeHandle:
    """Dispatch a Prefect node.

    Task shape mirrors :func:`mahavishnu.adapters.orchestration.prefect.PrefectAdapter.execute`:
    ``{"type", "id", "prompt", "trace_id", "parent_envelope_ids"}``. The engine
    returns ``flow_run_id`` on completion.
    """
    adapter = _lookup(spec.engine_id)
    if adapter is None:
        raise NotImplementedError(
            f"per-engine emit_node dispatch registered but no adapter instance wired for engine_id={spec.engine_id!r}"
        )
    task = {
        "type": "code_sweep",
        "id": spec.node_id,
        "prompt": spec.prompt,
        "trace_id": str(spec.trace_id),
        "parent_envelope_ids": [str(p) for p in spec.parent_envelope_ids],
    }
    return await _dispatch_with_envelope(
        spec, mcp=mcp, adapter=adapter, task=task, flow_run_id_field="flow_run_id"
    )


async def emit_llamaindex_node(spec: NodeSpec, mcp: MCPClient) -> NodeHandle:
    """Dispatch a LlamaIndex node.

    Task shape mirrors :func:`mahavishnu.engines.llamaindex.LlamaIndexAdapter.execute`:
    ``{"type", "id", "params": {"prompt", "trace_id"}}``. Defaults to ``type="ingest"``
    until ``CapabilitySpec.io_in`` exposes a downstream query hint.
    """
    adapter = _lookup(spec.engine_id)
    if adapter is None:
        raise NotImplementedError(
            f"per-engine emit_node dispatch registered but no adapter instance wired for engine_id={spec.engine_id!r}"
        )
    task = {
        "type": "ingest",
        "id": spec.node_id,
        "params": {
            "prompt": spec.prompt,
            "trace_id": str(spec.trace_id),
        },
    }
    return await _dispatch_with_envelope(spec, mcp=mcp, adapter=adapter, task=task)


async def emit_agno_node(spec: NodeSpec, mcp: MCPClient) -> NodeHandle:
    """Dispatch an Agno node.

    Task shape mirrors :func:`mahavishnu.adapters.orchestration.agno.AgnoAdapter.execute`:
    ``{"type", "id", "prompt"}``. The engine accepts ``task.get("type")``
    falling back to ``"default"``; we pick ``"agent_run"`` for explicitness.
    """
    adapter = _lookup(spec.engine_id)
    if adapter is None:
        raise NotImplementedError(
            f"per-engine emit_node dispatch registered but no adapter instance wired for engine_id={spec.engine_id!r}"
        )
    task = {
        "type": "agent_run",
        "id": spec.node_id,
        "prompt": spec.prompt,
    }
    return await _dispatch_with_envelope(spec, mcp=mcp, adapter=adapter, task=task)


async def emit_hatchet_node(spec: NodeSpec, mcp: MCPClient) -> NodeHandle:
    """Dispatch a Hatchet node.

    Task shape mirrors :func:`mahavishnu.engines.hatchet.HatchetAdapterImpl.execute`:
    ``{"prompt", "workflow_name", "timeout"}``. The engine returns ``run_id``
    on completion.
    """
    adapter = _lookup(spec.engine_id)
    if adapter is None:
        raise NotImplementedError(
            f"per-engine emit_node dispatch registered but no adapter instance wired for engine_id={spec.engine_id!r}"
        )
    # Strip the "engine:" prefix from the capability id so the engine receives
    # the bare workflow name (matches the Hatchet engine's existing convention).
    workflow_name = (
        spec.capability_id.split(":", 1)[1]
        if ":" in spec.capability_id
        else "agent-loop"
    )
    task = {
        "prompt": spec.prompt,
        "workflow_name": workflow_name or "agent-loop",
        "timeout": spec.timeout_seconds,
    }
    return await _dispatch_with_envelope(
        spec, mcp=mcp, adapter=adapter, task=task, flow_run_id_field="run_id"
    )


async def emit_pydanticai_node(spec: NodeSpec, mcp: MCPClient) -> NodeHandle:
    """Dispatch a pydantic_ai node.

    The pydantic_ai adapter lives behind the optional ``ai`` PEP 735 dependency
    group (see AGENTS.md "Optional Dependency Groups"). We lazy-import the
    class on dispatch to preserve that property — if the group isn't installed
    we still return a ``failed`` ``NodeHandle`` AFTER persisting an envelope
    whose ``io_out`` carries the error, so the failure is observable via the
    event list.
    """
    try:
        from mahavishnu.agents.pydantic_ai import (
            PydanticAIAdapter,
        )
    except ImportError as exc:
        envelope = _build_envelope(
            spec,
            io_out={"error": "pydantic-ai dependency group not installed"},
            parent_envelope_ids=spec.parent_envelope_ids,
        )
        await write_envelope(envelope, mcp=mcp)
        return NodeHandle(
            envelope_id=envelope.envelope_id,
            engine_id=spec.engine_id,
            status="failed",
            error=(
                "pydantic-ai dependency group not installed; run `uv sync --group ai`"
                f" (cause: {exc})"
            ),
            output=None,
            stage_index=spec.stage_index,
            stage_count=spec.stage_count,
            derived_input=spec.derived_input,
            permission_mode=spec.permission_mode,
            permission_mode_opt_in=spec.permission_mode_opt_in,
            workflow_id=spec.workflow_id,
        )

    # The bootstrap-created adapter is registered before it is initialized
    # (and before app.dlq exists), so both the construction and the
    # registered-but-uninitialized paths go through the serialised helper.
    adapter = _lookup(spec.engine_id)
    if adapter is None or (
        isinstance(adapter, PydanticAIAdapter)
        and not getattr(adapter, "_initialized", False)
    ):
        async with _pydanticai_lock():
            adapter, failure = await _ensure_pydanticai_adapter(spec, mcp)
            if failure is not None:
                return failure
    if adapter is None:
        raise NotImplementedError(
            f"per-engine emit_node dispatch registered but no adapter instance wired for engine_id={spec.engine_id!r}"
        )

    task: dict[str, Any] = {
        "prompt": spec.prompt,
        "context": {
            "trace_id": str(spec.trace_id),
            "parent_envelope_ids": [str(p) for p in spec.parent_envelope_ids],
        },
        "timeout_seconds": spec.timeout_seconds,
    }
    return await _dispatch_with_envelope(spec, mcp=mcp, adapter=adapter, task=task)


async def emit_worker_node(spec: NodeSpec, mcp: MCPClient) -> NodeHandle:
    """Dispatch a worker node.

    The task comes from
    :func:`mahavishnu.core.task_envelope.worker_task_projection`, the same
    projection :meth:`TaskEnvelope.for_adapter` uses for the ``worker``
    adapter: it supplies every top-level key
    :func:`mahavishnu.adapters.orchestration.worker.WorkerOrchestratorAdapter.execute`
    reads (``prompt``, ``count``, ``timeout``, ``worker_type``, ``task_type``
    and the server-derived ``permission_mode``). ``count`` resolves to 1 when
    ``repos`` is empty, because the adapter's own fallback (``len(repos)``)
    would be 0 and raise ``ValueError``.
    """
    # Implements: REQ-CAPSTATE-002
    adapter = _lookup(spec.engine_id) or _lookup("worker")
    if adapter is None:
        raise NotImplementedError(
            f"per-engine emit_node dispatch registered but no adapter instance wired for engine_id={spec.engine_id!r}"
        )
    resolved_worker_type = spec.worker_type
    if resolved_worker_type is None and spec.engine_id != "worker":
        from mahavishnu.workers.registry import get_worker_config

        if get_worker_config(spec.engine_id) is not None:
            resolved_worker_type = spec.engine_id
    task = worker_task_projection(
        spec.prompt,
        repos=spec.repos,
        timeout=spec.timeout_seconds,
        worker_type=resolved_worker_type,
        permission_mode=spec.permission_mode,
    )
    return await _dispatch_with_envelope(
        spec,
        mcp=mcp,
        adapter=adapter,
        task=task,
        execute_errors=_WORKER_ADAPTER_EXECUTE_ERRORS,
    )


# ---------------------------------------------------------------------------
# Dispatch table + registration
# ---------------------------------------------------------------------------


_EMIT_TABLE: dict[str, Any] = {
    "prefect": emit_prefect_node,
    "llamaindex": emit_llamaindex_node,
    "agno": emit_agno_node,
    "hatchet": emit_hatchet_node,
    "pydantic_ai": emit_pydanticai_node,
    "worker": emit_worker_node,
}


def register(adapters: dict[str, OrchestratorAdapter]) -> None:
    """Replace the global adapter registry and (re)populate the dispatch table.

    Production wiring (in :mod:`mahavishnu.core.app`) constructs the real
    adapter instances and calls this once at startup. Tests pass mocks per
    test — ``register()`` is global state but the test seam is the
    ``adapters`` dict (not the dispatcher functions), so concurrent
    test classes can flush and re-register without rewriting module code.
    """
    _REGISTRY.clear()
    _REGISTRY.update(adapters)
    _PYDANTICAI_INIT_FAILURES.clear()
    _EMIT_NODE_DISPATCH.clear()
    for engine_id, func in _EMIT_TABLE.items():
        _EMIT_NODE_DISPATCH[engine_id] = func
    if not adapters:
        logger.warning(
            "emit_node dispatch registered with no live adapters — DAG runs will fail until wiring is populated"
        )


__all__ = [
    "_EMIT_TABLE",
    "_REGISTRY",
    "emit_agno_node",
    "emit_hatchet_node",
    "emit_llamaindex_node",
    "emit_prefect_node",
    "emit_pydanticai_node",
    "emit_worker_node",
    "register",
]
