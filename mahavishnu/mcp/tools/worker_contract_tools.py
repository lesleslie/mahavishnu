"""MCP tools for the durable-worker contract.

Exposes nine FastMCP tools that proxy to a :class:`DurableWorkerManager`:

* ``mahavishnu_launch_worker`` — spawn a worker backed by a tmux session.
* ``mahavishnu_send_input`` — type text into the worker's pane.
* ``mahavishnu_capture_output`` — snapshot the tmux pane buffer.
* ``mahavishnu_worker_status`` — return the durable record plus live pane info.
* ``mahavishnu_wait_for_state`` — poll until a target lifecycle state is reached.
* ``mahavishnu_cancel_worker`` — soft-cancel the worker (with optional SIGKILL fallback).
* ``mahavishnu_worker_revoke`` — mark the worker reaped (optionally with force kill).
* ``mahavishnu_worker_run_with_settle`` — spawn a worker AND register a settle record
  in state=``proposed`` BEFORE any file is written. The settle record is
  persisted to MCP (with dead-letter fallback) prior to launch so a
  process crash cannot leave a worker writing files without an audit trail.
* ``mahavishnu_worker_settle`` — drive a settle run through its lifecycle:
  ``select | apply | release | discard``. ``apply`` shells out to
  ``git merge-file`` (never a hand-rolled algorithm); conflicts surface
  as structured :class:`MergeConflictError` payloads.

The functions are defined at module level (so tests can patch the global
``_durable_manager`` and call them directly), and the
``register_worker_contract_tools`` helper attaches them to a FastMCP app
via ``@app.tool()``.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ...workers.contract.manager import DurableWorkerManager

from mahavishnu.core.errors import ValidationError
from mahavishnu.observability.worker_metrics import WorkerMetrics
from mahavishnu.settle.merge import (
    MergeConflictError,
    MergeDriverUnavailableError,
    MergeFailureError,
    MergeResult,
    MergeStrategy,
    merge_three_way,
)
from mahavishnu.settle.persistence import (
    load_record,
    persist_initial_async,
    persist_transition,
)
from mahavishnu.settle.state_machine import (
    Binding,
    SettleAction,
    SettleRunRecord,
    SettleTransitionError,
    initial_record,
    legal_next,
    transition,
)
from mahavishnu.terminal.manager import resolve_env_allowlist
from mahavishnu.workers.pax_launch import (
    PAX_DATABASE_ENV,
    PAX_HOME_ENV,
    PAX_MCP_PLUGIN,
    PAX_POLICY_PLUGIN,
    PAX_REPO_CONTEXT_PLUGIN,
    PAX_WORKER_TYPE,
    PaxModelResolver,
    require_pax_database,
    require_pax_executable,
    require_pax_home,
    resolve_catalogue_pax_model,
    resolve_pax_model,
)

logger = logging.getLogger(__name__)

# Module-level reference set by ``register_worker_contract_tools`` and
# patchable by tests. Reading from a module global keeps the FastMCP tool
# functions free of bound state, which simplifies test isolation.
_durable_manager: DurableWorkerManager | None = None
_pax_model_resolver: PaxModelResolver | None = None

# Optional MCP backend for settle persistence. May be ``None`` in tests or
# in deployments without MCP configured — in which case the persistence
# helpers fall back to the local dead-letter file (see
# ``mahavishnu.settle.persistence``).
_settle_mcp: Any = None

# Optional WebSocket server for settle transition broadcasts. May be
# ``None`` in tests or in deployments without a websocket server — in
# which case transitions are silently dropped. REQ-CLEAN-006 wired
# ``broadcast_settle_transition`` from the websocket server into the
# settle lifecycle so subscribers on ``settle:`` / ``run:`` rooms see
# every state transition.
_websocket_server: Any = None

# Spec §14 success-criteria instrumentation. Singleton per module; thread-safe.
_metrics = WorkerMetrics()


# Match CSI escape sequences (colors, cursor moves) so we can strip ANSI
# from pane snapshots. Mirrors ``mahavishnu.workers.contract.tmux_adapter``
# without forcing the runtime to import the tmux adapter for callers that
# never capture output.
_ANSI_RE = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")


def _strip_ansi(text: str) -> str:
    """Strip ANSI CSI escape sequences from ``text``."""
    return _ANSI_RE.sub("", text)


def _state_value(state: Any) -> str:
    """Return ``state`` as a plain string, unwrapping Enum ``.value`` when present."""
    if state is None:
        return "missing"
    value = getattr(state, "value", None)
    return value if isinstance(value, str) else str(state)


def _tmux_payload(record: Any) -> dict[str, Any] | None:
    """Return ``record.tmux`` as a dict when present."""
    tmux = getattr(record, "tmux", None)
    if tmux is None:
        return None
    if hasattr(tmux, "model_dump"):
        dumped: Any = tmux.model_dump()
        return dumped if isinstance(dumped, dict) else None
    return tmux if isinstance(tmux, dict) else None


async def _broadcast_settle_transition(
    *,
    run_ref: str,
    worker_id: str,
    from_state: str,
    to_state: str,
    action: str,
    merge: dict[str, Any] | None = None,
) -> None:
    """Fire-and-forget broadcast of a settle-run state transition.

    REQ-CLEAN-006 wired ``broadcast_settle_transition`` from
    ``mahavishnu.websocket.server.MahavishnuWebSocketServer`` into the
    settle lifecycle. The broadcast is fire-and-forget so a websocket
    outage never blocks settle persistence; errors are logged and
    swallowed.

    When ``_websocket_server`` is ``None`` (tests, deployments without
    a websocket server), the broadcast is silently dropped.
    """
    server = _websocket_server
    if server is None:
        return
    broadcast = getattr(server, "broadcast_settle_transition", None)
    if broadcast is None:
        return
    try:
        await broadcast(
            run_ref=run_ref,
            worker_id=worker_id,
            from_state=from_state,
            to_state=to_state,
            action=action,
            merge=merge,
        )
    except Exception:  # broadcast failure is non-fatal — settle is the source of truth
        logger.exception(
            "settle broadcast failed run_ref=%s action=%s", run_ref, action
        )


def _latest_transition(record: Any) -> dict[str, str]:
    """Return the latest transition dict from ``record.transitions``.

    The state machine (:mod:`mahavishnu.settle.state_machine`) appends a
    transition dict with ``from_state`` / ``to_state`` keys on every
    ``transition()`` call. We use the last entry to derive the
    broadcast payload; ``record.state`` is the destination state for
    the most recent action.
    """
    transitions = getattr(record, "transitions", ()) or ()
    if not transitions:
        return {
            "from_state": "unknown",
            "to_state": _state_value(getattr(record, "state", None)),
        }
    last = transitions[-1]
    if not isinstance(last, dict):
        return {
            "from_state": "unknown",
            "to_state": _state_value(getattr(record, "state", None)),
        }
    return {
        "from_state": str(last.get("from_state", "unknown")),
        "to_state": str(
            last.get("to_state", _state_value(getattr(record, "state", None)))
        ),
    }


def _resolve_worker_cwd(cwd: str | None) -> str | None:
    """Validate the requested working directory before anything spawns.

    A relative path would be resolved against the server's directory --
    the very directory the parameter exists to get away from -- so only
    an existing absolute directory is accepted. It is resolved so the
    recorded directory is the real one, not a symlink to it.
    """
    if cwd is None:
        return None
    path = Path(cwd)
    if not cwd or "\x00" in cwd or not path.is_absolute() or not path.is_dir():
        raise ValidationError("cwd must be an existing absolute directory")
    return str(path.resolve())


async def mahavishnu_launch_worker(
    prompt: str,
    *,
    worker_type: str = "terminal-claude",
    backend: str = "claude_tui",
    command: list[str] | None = None,
    worker_id: str | None = None,
    pty: bool = True,
    session_mode: str = "managed_tmux",
    max_wait_ms: int = 30_000,
    model: str | None = None,
    metadata: dict | None = None,
    cwd: str | None = None,
) -> dict:
    """Spawn a durable worker with a tmux-backed session.

    Spec §7.1: ``session_mode`` drives tmux reuse vs. managed session.
    ``current_tmux`` reuses the caller's session (TMUX env var set),
    ``managed_tmux`` creates a private Mahavishnu-owned session, and
    ``no_tmux`` falls back to the legacy PTY/backend path with a sentinel
    return so callers can route accordingly.

    REQ-CLEAN-007: ``current_tmux`` is now honored. When the caller is
    inside a tmux session (``TMUX`` env var set), return
    ``{state: "current_tmux"}`` so the caller can reuse their session
    without spawning a new one. When ``TMUX`` is unset, return
    ``{state: "tmux_unavailable"}`` — the caller must fall back to
    ``managed_tmux`` or ``no_tmux``.

    ``cwd`` is the directory the worker starts in (an existing absolute
    path). Without it the worker starts in the server's directory, so a
    repository-aware worker is handed the server's repository instead of
    the task's. The effective directory is returned as ``cwd`` either
    way, so a canary can record it.

    A ``terminal-pax`` worker inherits only the server variables on the
    terminal manager's Pax allowlist; the service's credentials stay
    behind.
    """
    _metrics.record("mahavishnu_launch_worker")
    if _durable_manager is None:
        return {"worker_id": None, "state": "manager_unconfigured"}

    if session_mode == "no_tmux":
        # Backwards-compatible fallback. Falls through to legacy path.
        return {"worker_id": None, "state": "no_tmux"}

    if session_mode == "current_tmux":
        # REQ-CLEAN-007: only honor the caller's session when the caller
        # is itself running inside a tmux. Without TMUX, there's nothing
        # to reuse and the call would silently fall through to managed
        # mode (the pre-fix behaviour) — surface the failure instead so
        # the caller can pick a sensible fallback.
        if not os.environ.get("TMUX"):
            return {
                "worker_id": None,
                "state": "tmux_unavailable",
                "session_mode": session_mode,
                "pty": pty,
            }
        return {
            "worker_id": None,
            "state": "current_tmux",
            "session_mode": session_mode,
            "pty": pty,
        }

    worker_cwd = _resolve_worker_cwd(cwd)
    worker_env: dict[str, str] = {}
    if worker_type == PAX_WORKER_TYPE:
        if command is not None:
            raise ValidationError("terminal-pax does not accept a command override")
        model = resolve_pax_model(prompt, model, _pax_model_resolver)
        effective_command = [
            require_pax_executable(),
            "--database",
            require_pax_database(),
            "--minimal",
            "-x",
            PAX_REPO_CONTEXT_PLUGIN,
            "-x",
            PAX_MCP_PLUGIN,
            "-x",
            PAX_POLICY_PLUGIN,
        ]
        if model.startswith("minimax:"):
            effective_command.extend(("-x", "minimax"))
        effective_command.extend(("-m", model, f"-p={prompt}"))
        # The profile root is the worker's XDG_CONFIG_HOME, so its MCP server
        # mounts and logs stay its own instead of the operator's. The profile
        # variables go with it, so both launch paths export the same set.
        profile_root = require_pax_home()
        worker_env[PAX_HOME_ENV] = profile_root
        worker_env[PAX_DATABASE_ENV] = require_pax_database()
        worker_env["XDG_CONFIG_HOME"] = profile_root
        if backend == "claude_tui":
            backend = PAX_WORKER_TYPE
    else:
        effective_command = command or ["claude"]
    window_name = (
        metadata.get("window_name", "main") if isinstance(metadata, dict) else "main"
    )
    result = _durable_manager.spawn(
        worker_type=worker_type,
        backend=backend,
        command=effective_command,
        worker_id=worker_id,
        window_name=window_name,
        max_wait_ms=max_wait_ms,
        env=worker_env or None,
        cwd=worker_cwd,
        env_allowlist=resolve_env_allowlist(worker_type),
    )
    return {
        "worker_id": result.worker_id,
        "state": _state_value(result.record.state),
        "tmux": _tmux_payload(result.record),
        "pty": pty,
        "session_mode": session_mode,
        "model": model,
        "metadata": metadata or {},
        "cwd": worker_cwd if worker_cwd is not None else str(Path.cwd()),
    }


async def mahavishnu_send_input(
    worker_id: str, input: str, *, submit: bool = True
) -> dict:
    """Deliver text to the worker's pane. ``accepted=False`` means the worker
    is in a state that cannot accept input (already reaped, missing pane, etc.).
    """
    _metrics.record("mahavishnu_send_input")
    if _durable_manager is None:
        return {"accepted": False, "byte_offset": 0}
    accepted = _durable_manager.send_input(worker_id, input, submit=submit)
    return {"accepted": accepted, "byte_offset": 0}


async def mahavishnu_capture_output(
    worker_id: str,
    *,
    since_offset: int = 0,
    max_bytes: int = 65_536,
    strip_ansi: bool = True,
) -> dict:
    """Return a fresh pane snapshot bounded by ``since_offset`` and ``max_bytes``."""
    _metrics.record("mahavishnu_capture_output")
    if _durable_manager is None:
        return {
            "worker_id": worker_id,
            "text": "",
            "next_offset": since_offset,
            "truncated": False,
            "pane_alive": False,
        }
    result = _durable_manager.capture_output(
        worker_id, since_offset=since_offset, max_bytes=max_bytes
    )
    text = getattr(result, "text", "") or ""
    if strip_ansi and text:
        text = _strip_ansi(text)
    return {
        "worker_id": worker_id,
        "text": text,
        "next_offset": getattr(result, "next_offset", since_offset),
        "truncated": getattr(result, "truncated", False),
        "pane_alive": getattr(result, "pane_alive", False),
    }


async def mahavishnu_worker_status(worker_id: str) -> dict:
    """Return the durable record for ``worker_id`` with live pane metadata.

    ``pane_command`` is fetched via :meth:`DurableWorkerManager.pane_command`
    when available. If the manager does not implement it (e.g. older
    revisions) the field silently falls back to ``None`` rather than crash
    the status call.
    """
    _metrics.record("mahavishnu_worker_status")
    if _durable_manager is None:
        return {"worker_id": worker_id, "state": "manager_unconfigured"}

    record = _durable_manager.status(worker_id)
    if record is None:
        return {"worker_id": worker_id, "state": "not_found"}

    # uptime is best-effort: a malformed record (missing, None, or
    # non-datetime ``last_seen_at`` / ``created_at``) must not crash the
    # status call. The isoformat call below is in the same try block
    # because the same malformed ``last_seen_at`` would also raise
    # there (``str.isoformat()`` doesn't exist). One guard, one
    # fallback path — keeps the contract uniform.
    uptime_seconds = 0
    last_activity_iso: str | None = None
    try:
        delta = record.last_seen_at - record.created_at
        uptime_seconds = int(delta.total_seconds())
        last_activity = getattr(record, "last_seen_at", None)
        last_activity_iso = (
            last_activity.isoformat() if last_activity is not None else None
        )
    except AttributeError, TypeError, ValueError:
        uptime_seconds = 0
        last_activity_iso = None

    pane_command: str | None = None
    pane_fn = getattr(_durable_manager, "pane_command", None)
    if pane_fn is not None and getattr(record, "tmux", None) is not None:
        try:
            pane_command = pane_fn(worker_id)
        except Exception:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            pane_command = None

    return {
        "worker_id": record.worker_id,
        "state": _state_value(record.state),
        "exit_code": getattr(record, "last_exit_code", None),
        "uptime_seconds": uptime_seconds,
        "last_activity_iso": last_activity_iso,
        "pane_command": pane_command,
        "tmux": _tmux_payload(record),
        "claude_session": getattr(record, "claude_session", None),
        "error": None,
    }


async def mahavishnu_wait_for_state(
    worker_id: str,
    until_state: str,
    timeout_ms: int = 30_000,
    poll_interval_ms: int = 250,
    include_output: bool = False,
) -> dict:
    """Poll the durable record until it reaches ``until_state`` or times out.

    When ``include_output`` is True, the response carries incremental pane
    output captured during the wait (``output_during_wait``), matching F9.
    """
    _metrics.record("mahavishnu_wait_for_state")
    if _durable_manager is None:
        return {
            "worker_id": worker_id,
            "state": "manager_unconfigured",
            "elapsed_ms": 0,
        }

    from mahavishnu.workers.contract.state import WorkerLifecycleState

    target = WorkerLifecycleState(until_state)
    loop = asyncio.get_event_loop()
    start = loop.time()
    deadline = start + timeout_ms / 1000.0
    captured = ""
    last_offset = 0
    while loop.time() < deadline:
        record = _durable_manager.status(worker_id)
        if record is None:
            return {"worker_id": worker_id, "state": "missing", "elapsed_ms": 0}
        if include_output:
            out = _durable_manager.capture_output(
                worker_id, since_offset=last_offset, max_bytes=4_096
            )
            new_text = getattr(out, "text", "") or ""
            if new_text:
                captured += new_text
                last_offset = getattr(out, "next_offset", last_offset)
        if record.state == target:
            return {
                "worker_id": worker_id,
                "state": _state_value(record.state),
                "elapsed_ms": int((loop.time() - start) * 1000),
                "output_during_wait": captured if include_output else None,
            }
        await asyncio.sleep(poll_interval_ms / 1000.0)
    record = _durable_manager.status(worker_id)
    return {
        "worker_id": worker_id,
        "state": _state_value(record.state) if record else "missing",
        "elapsed_ms": timeout_ms,
        "timed_out": True,
        "output_during_wait": captured if include_output else None,
    }


async def mahavishnu_cancel_worker(
    worker_id: str, *, signal: str = "soft", grace_ms: int = 5_000
) -> dict:
    """Cancel a worker gracefully. ``signal="SIGKILL"`` escalates after grace.

    The response always carries ``exit_code`` (F10) so callers can
    distinguish a graceful exit from a hard kill.
    """
    _metrics.record("mahavishnu_cancel_worker")
    if _durable_manager is None:
        return {"killed": False, "exit_code": None}
    killed = _durable_manager.cancel(worker_id, signal=signal, grace_ms=grace_ms)
    record = _durable_manager.status(worker_id)
    return {
        "killed": killed,
        "exit_code": getattr(record, "last_exit_code", None) if record else None,
    }


async def mahavishnu_worker_revoke(worker_id: str, *, force: bool = False) -> dict:
    """Reap a durable worker record. With ``force=True`` the underlying
    pane is SIGKILL'd before the record is reaped.

    ``attach_command`` (F16) is returned for operator convenience but is
    NEVER auto-executed by Mahavishnu; the caller must issue the command in
    their own shell.
    """
    _metrics.record("mahavishnu_worker_revoke")
    if _durable_manager is None:
        return {"revoked": False, "force": force, "attach_command": None}
    if force:
        _durable_manager.cancel(worker_id, signal="SIGKILL", grace_ms=1_000)
    else:
        _durable_manager.reap(worker_id)
    record = _durable_manager.status(worker_id)
    attach_command: str | None = None
    if record is not None and getattr(record, "tmux", None) is not None:
        attach_command = getattr(record.tmux, "attach_command", None)
    if attach_command:
        _metrics.record_attach()
    return {
        "revoked": True,
        "force": force,
        "attach_command": attach_command,
    }


def register_worker_contract_tools(
    app: Any,
    durable_manager: DurableWorkerManager | None,
    settle_mcp: Any = None,
    websocket_server: Any = None,
    *,
    pax_model_resolver: PaxModelResolver | None = resolve_catalogue_pax_model,
) -> None:
    """Register the worker-contract tool group on a FastMCP ``app``.

    Each module-level tool function is attached to ``app`` via the
    ``@app.tool()`` decorator. Defining the functions at module scope
    (rather than nested inside this register function) keeps the
    introspection signature intact and lets tests patch ``_durable_manager``
    and call the function directly without going through the FastMCP app.

    ``settle_mcp`` is an optional :class:`MCPStateBackend` used for
    settle-record persistence. When ``None``, settle writes fall through
    to the local dead-letter file at
    ``~/.mahavishnu/settle-dead-letter/{run_ref}.json``.

    ``websocket_server`` is an optional ``MahavishnuWebSocketServer`` for
    broadcasting settle transitions on ``settle:`` / ``run:`` rooms.
    REQ-CLEAN-006 wired ``broadcast_settle_transition`` into the settle
    lifecycle so subscribers see every state transition. When
    ``None``, broadcasts are silently dropped.
    """
    global _durable_manager
    global _pax_model_resolver
    global _settle_mcp
    global _websocket_server
    _durable_manager = durable_manager
    _pax_model_resolver = pax_model_resolver
    _settle_mcp = settle_mcp
    _websocket_server = websocket_server

    app.tool()(mahavishnu_launch_worker)
    app.tool()(mahavishnu_send_input)
    app.tool()(mahavishnu_capture_output)
    app.tool()(mahavishnu_worker_status)
    app.tool()(mahavishnu_wait_for_state)
    app.tool()(mahavishnu_cancel_worker)
    app.tool()(mahavishnu_worker_revoke)
    app.tool()(mahavishnu_worker_run_with_settle)
    app.tool()(mahavishnu_worker_settle)


# ---------------------------------------------------------------------------
# Settle tools (Phase 2)
# ---------------------------------------------------------------------------


def _bindings_from_payload(raw_bindings: list[dict[str, str]]) -> tuple[Binding, ...]:
    """Normalize the JSON-friendly ``bindings`` payload into ``Binding`` tuples."""
    out: list[Binding] = []
    for idx, raw in enumerate(raw_bindings):
        if not isinstance(raw, dict):
            raise TypeError(f"bindings[{idx}] must be a dict, got {type(raw).__name__}")
        path_v = raw.get("path")
        base_v = raw.get("base", "")
        if not isinstance(path_v, str) or not path_v:
            raise TypeError(f"bindings[{idx}].path must be a non-empty string")
        if not isinstance(base_v, str):
            raise TypeError(f"bindings[{idx}].base must be a string")
        out.append(Binding(path=path_v, base=base_v))
    return tuple(out)


async def mahavishnu_worker_run_with_settle(
    task_signature: str,
    bindings: list[dict[str, str]],
    *,
    worker_type: str = "terminal-claude",
    backend: str = "claude_tui",
    command: list[str] | None = None,
    worker_id: str | None = None,
    session_mode: str = "managed_tmux",
    max_wait_ms: int = 30_000,
    model: str | None = None,
    metadata: dict | None = None,
    run_ref: str | None = None,
    cwd: str | None = None,
) -> dict:
    """Spawn a durable worker AND register a settle record BEFORE any file write.

    The settle record (state=``proposed``) is persisted to MCP (with
    local dead-letter fallback) before ``mahavishnu_launch_worker`` is invoked, so
    a process crash cannot leave a worker writing files without an
    audit trail. The returned ``run_ref`` is the durable handle for
    subsequent :func:`mahavishnu_worker_settle` calls.

    ``cwd`` is forwarded to :func:`mahavishnu_launch_worker`.

    The ``bindings`` payload is a JSON-friendly list of ``{"path": str,
    "base": str}`` dicts — ``path`` is the binding's location relative
    to the worker repo, ``base`` is the pre-run content snapshot used
    for the 3-way merge during ``apply``.
    """
    _metrics.record("mahavishnu_worker_run_with_settle")
    if not isinstance(task_signature, str) or not task_signature:
        return {
            "run_ref": None,
            "worker_id": None,
            "state": "manager_unconfigured",
            "error": "task_signature must be a non-empty string",
        }
    if not isinstance(bindings, list) or not bindings:
        return {
            "run_ref": None,
            "worker_id": None,
            "state": "manager_unconfigured",
            "error": "bindings must be a non-empty list",
        }
    if _durable_manager is None:
        return {
            "run_ref": None,
            "worker_id": None,
            "state": "manager_unconfigured",
        }
    try:
        binding_tuple = _bindings_from_payload(bindings)
    except (TypeError, ValidationError) as exc:
        return {
            "run_ref": None,
            "worker_id": None,
            "state": "invalid_bindings",
            "error": str(exc),
        }

    import uuid

    effective_run_ref = run_ref or f"settle-{uuid.uuid4().hex[:12]}"
    record = initial_record(
        run_ref=effective_run_ref,
        worker_id=worker_id or "<pending>",
        task_signature=task_signature,
        bindings=binding_tuple,
    )

    # Persistence BEFORE any worker file write. Mirrors the
    # "persist before file write" contract from
    # ``docs/followups/2026-08-29-dispatch-to-pool-dead-letter-fallback.md``.
    await persist_initial_async(record, mcp=_settle_mcp)

    # REQ-CLEAN-006: announce the proposed transition so subscribers on
    # settle:/run: rooms observe the run lifecycle. Fire-and-forget so
    # a websocket outage never blocks settle persistence.
    asyncio.create_task(
        _broadcast_settle_transition(
            run_ref=record.run_ref,
            worker_id=str(record.worker_id),
            from_state="none",
            to_state=record.state.value,
            action="propose",
        )
    )

    launch_result = await mahavishnu_launch_worker(
        prompt=task_signature,
        worker_type=worker_type,
        backend=backend,
        command=command,
        worker_id=worker_id,
        session_mode=session_mode,
        max_wait_ms=max_wait_ms,
        model=model,
        metadata=metadata,
        cwd=cwd,
    )
    # Re-stamp the record with the actual worker_id if it changed during launch.
    if (
        launch_result.get("worker_id")
        and launch_result["worker_id"] != record.worker_id
    ):
        restamped = SettleRunRecord(
            run_ref=record.run_ref,
            worker_id=str(launch_result["worker_id"]),
            task_signature=record.task_signature,
            bindings=record.bindings,
            state=record.state,
            created_at=record.created_at,
            updated_at=record.updated_at,
            transitions=record.transitions,
        )
        await persist_transition(restamped, mcp=_settle_mcp)
        record = restamped
        # REQ-CLEAN-006: announce the worker_id restamp so subscribers
        # see the actual worker_id that the run is bound to.
        asyncio.create_task(
            _broadcast_settle_transition(
                run_ref=record.run_ref,
                worker_id=record.worker_id,
                from_state=record.state.value,
                to_state=record.state.value,
                action="restamp",
            )
        )

    return {
        "run_ref": record.run_ref,
        "worker_id": record.worker_id,
        "state": record.state.value,
        "bindings": [b.path for b in record.bindings],
        "task_signature": record.task_signature,
        "launch": launch_result,
    }


async def mahavishnu_worker_settle(
    run_ref: str,
    action: str,
    *,
    actor: str = "system",
    bindings_content: dict[str, str] | None = None,
    bindings_theirs: dict[str, str] | None = None,
) -> dict:
    """Drive a settle run through its lifecycle.

    ``action`` is one of ``select | apply | release | discard``. The
    state machine (:mod:`mahavishnu.settle.state_machine`) enforces
    legal transitions and raises :class:`SettleTransitionError` for
    illegal ones.

    For ``apply``, callers must pass ``bindings_content`` — a mapping of
    ``path -> ours`` (the worker's candidate content for each binding).
    Each binding is 3-way merged with ``git merge-file`` against the
    base snapshot captured at ``mahavishnu_worker_run_with_settle`` time. Conflicts
    surface as a structured :class:`MergeConflictError` payload (the
    merged-with-markers text is returned so the caller can decide how
    to proceed).

    ``bindings_theirs`` is an optional mapping of ``path -> theirs`` for
    the 3-way merge. When omitted, ``theirs`` defaults to the binding's
    ``base`` (the "first apply" case — ours is adopted cleanly when it
    differs from base in non-overlapping ways).
    """
    _metrics.record("mahavishnu_worker_settle")
    if not isinstance(run_ref, str) or not run_ref:
        return {
            "run_ref": run_ref,
            "action": action,
            "state": "invalid_run_ref",
            "error": "run_ref must be a non-empty string",
        }
    try:
        action_enum = SettleAction(action)
    except ValueError:
        return {
            "run_ref": run_ref,
            "action": action,
            "state": "invalid_action",
            "error": f"action must be one of {[a.value for a in SettleAction]}",
        }

    record = await load_record(run_ref, mcp=_settle_mcp)
    if record is None:
        return {
            "run_ref": run_ref,
            "action": action,
            "state": "not_found",
            "error": f"no settle record for run_ref={run_ref!r}",
        }

    # ``apply`` is special — it must run git merge-file BEFORE the state
    # transition. We do the merge against a copy so a failed merge
    # leaves the prior state intact.
    merge_payload: dict[str, Any] | None = None
    if action_enum == SettleAction.APPLY:
        if not isinstance(bindings_content, dict) or not bindings_content:
            return {
                "run_ref": run_ref,
                "action": action_enum.value,
                "state": "missing_bindings_content",
                "error": "apply requires bindings_content={path: ours}",
            }
        merge_payload = await _apply_merge(
            record, bindings_content, theirs=bindings_theirs
        )
        if isinstance(merge_payload, dict) and merge_payload.get("error"):
            return {
                "run_ref": run_ref,
                "action": action_enum.value,
                "state": merge_payload["error"],
                **merge_payload,
            }

    try:
        new_record = transition(record, action_enum, actor=actor)
    except SettleTransitionError as exc:
        return {
            "run_ref": run_ref,
            "action": action_enum.value,
            "state": "illegal_transition",
            "error": str(exc),
            "current_state": exc.details.get("current_state"),
        }

    await persist_transition(new_record, mcp=_settle_mcp)

    # REQ-CLEAN-006: announce the transition so subscribers on
    # settle:/run: rooms observe the run lifecycle. Fire-and-forget so
    # a websocket outage never blocks settle persistence.
    latest = _latest_transition(new_record)
    asyncio.create_task(
        _broadcast_settle_transition(
            run_ref=new_record.run_ref,
            worker_id=new_record.worker_id,
            from_state=latest["from_state"],
            to_state=latest["to_state"],
            action=action_enum.value,
            merge=merge_payload,
        )
    )

    response: dict[str, Any] = {
        "run_ref": new_record.run_ref,
        "action": action_enum.value,
        "state": new_record.state.value,
        "transitions": list(new_record.transitions),
        "legal_next": [a.value for a in legal_next(new_record.state)],
    }
    if merge_payload is not None:
        response["merge"] = merge_payload
    return response


async def _apply_merge(
    record: SettleRunRecord,
    bindings_content: dict[str, str],
    *,
    theirs: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run ``git merge-file`` for every binding in the record.

    Returns ``{"merged": {path: merged_content}, "conflict_count": N}``
    on full success. If ANY binding conflicts, returns
    ``{"error": "merge_conflict", "conflicts": [{path, merged, conflict_count}, ...]}``
    so the caller can see which paths failed.

    Note: NO state transition is performed here. The caller
    (:func:`mahavishnu_worker_settle`) decides whether to commit the transition
    after seeing the merge result. This keeps the audit trail honest —
    a failed apply does NOT advance the state machine.

    ``theirs`` is the optional third input to the 3-way merge. When a
    path is missing from ``theirs`` (or ``theirs`` is None), ``theirs``
    defaults to ``binding.base`` — the "first apply" case where ours is
    adopted cleanly when it differs from base in non-overlapping ways.
    Pass ``theirs`` to simulate concurrent edits that diverge from
    base (the canonical conflict scenario).
    """
    merged_results: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    fatal: list[dict[str, Any]] = []

    theirs_map = theirs or {}

    for binding in record.bindings:
        ours = bindings_content.get(binding.path)
        if ours is None:
            fatal.append(
                {
                    "path": binding.path,
                    "error": "missing_ours",
                    "detail": "bindings_content must contain an entry for every binding.path",
                }
            )
            continue
        theirs_content = theirs_map.get(binding.path, binding.base)
        # Per-binding strategy (REQ-SM-004 / Phase 3). The wire format on
        # the binding is ``str | None`` (raw wire value, validated by
        # ``SettleRunRecord.from_dict``). ``MergeStrategy(raw)`` is a no-op
        # because ``StrEnum`` values ARE plain strings — the constructor
        # just confirms the value is a known enum member.
        binding_strategy = (
            MergeStrategy(binding.merge_strategy)
            if binding.merge_strategy is not None
            else None
        )
        try:
            result: MergeResult = await merge_three_way(
                base=binding.base,
                ours=ours,
                theirs=theirs_content,
                label=binding.path,
                strategy=binding_strategy,
            )
        except MergeConflictError as exc:
            conflicts.append(
                {
                    "path": binding.path,
                    "merged": exc.merged,
                    "base": exc.base,
                    "ours": exc.ours,
                    "theirs": exc.theirs,
                }
            )
        except MergeDriverUnavailableError as exc:
            # Loud-failure per REQ-SM-003 / R3 #1: mergiraf required but
            # not on $PATH. Surface as a fatal per-binding error with a
            # stable error_code so the MCP caller can distinguish this
            # from a normal ``MergeFailureError``.
            fatal.append(
                {
                    "path": binding.path,
                    "error": "merge_driver_unavailable",
                    "error_code": "MHV-313",
                    "detail": str(exc),
                }
            )
        except MergeFailureError as exc:
            fatal.append(
                {"path": binding.path, "error": "merge_failure", "detail": str(exc)}
            )
        else:
            merged_results.append({"path": binding.path, "merged": result.merged})

    if fatal:
        return {"error": "merge_failure", "failures": fatal, "conflicts": conflicts}
    if conflicts:
        return {"error": "merge_conflict", "conflicts": conflicts}
    return {
        "merged": {m["path"]: m["merged"] for m in merged_results},
        "conflict_count": 0,
    }
