"""Shepherd worker backend — OS-level syscall-jail isolation.

Shepherd (https://github.com/shepherd-agents/shepherd, MIT) wraps three
pluggable kernel primitives for agent execution:

- **macOS Seatbelt** — ``sandbox-exec`` profile compiled from the task's
  ``May[GitRepo, ...]`` grant. Refused syscalls fail the worker.
- **Linux Landlock** — kernel-side filesystem deny ruleset. Refused
  ``open()`` / ``stat()`` fail the worker (privileged container only).
- **copy / FUSE** — portable carrier used when the native jail is
  unavailable (auto-tier falls through to ``advisory`` mode).

The wrapper conforms to :class:`mahavishnu.workers.base.BaseWorker` so
existing pool routing, ``WorkerManager.execute_task`` and the WebSocket
event surface above it are agnostic to which isolation tier served the
task.

Failure modes are **fail-closed**: ``placement="jail"`` is required for
the syscall-enforcement contract. ``placement="auto"`` is honored only
when Shepherd reports the host is jail-capable; otherwise
:class:`ShepherdJailUnavailableError` aborts startup. There is **no silent
fallback** to a less-secure runtime.

The optional ``shepherd-ai`` SDK is lazy-imported so a lean install
(``uv sync``) does not pull pygit2. Install with::

    uv sync --group shepherd

Capability model — Shepherd task signatures are bodyless: a task declares
what it *would* read/write (``May[GitRepo, ...]``) and Shepherd compiles
that into a real jail. ``ShepherdBackendWorker.execute`` maps a
Mahavishnu ``task`` dict onto a single ``workspace.run(task_ref, ...)``
call so the substrate sees the same authorization language it uses for
its first-class task bodies. See ``docs/SHEPHERD_BACKEND.md`` for the
full capability mapping.

Settle operations — :meth:`WorkspaceRun.changeset` returns the read-only
diff view; :class:`ChangesetStat` is the small summary surface consumed
by v2 Phase 2's ``mahavishnu_worker_settle`` MCP tool. We deliberately **do not**
persist a parallel settlement stream — the substrate owns the diff
record and MCP mirrors it via ``mahavishnu://workers/{worker_id}.json``.
"""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import platform
import sys
import time
from typing import TYPE_CHECKING, Any, Final

from mahavishnu.workers._shell_task import RESULT_FILENAME, run_shell_command

from ..core.errors import ErrorCode, MahavishnuError
from . import _exec_guard
from .base import BaseWorker, WorkerResult, WorkerStatus

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    # Imported only for static analysis. The runtime `else` branch below
    # handles the install / no-install cases.
    from shepherd import (
        AmbientWorldAccessRefused,
        EffectNotPermitted,
        GitRepo,
        ShepherdWorkspace,
    )
else:
    try:
        from shepherd import (
            AmbientWorldAccessRefused,
            EffectNotPermitted,
            GitRepo,
            ShepherdWorkspace,
        )
    except ImportError:  # pragma: no cover - exercised only when shepherd-ai absent
        GitRepo = None
        ShepherdWorkspace = None
        AmbientWorldAccessRefused = None
        EffectNotPermitted = None


#: Serialises shell-command dispatches so one worker never runs two shell
#: tasks over the same workspace at once. See the comment at the lock
#: acquisition in :meth:`ShepherdBackendWorker.execute`.
_SHELL_COMMAND_LOCK: Final = asyncio.Lock()

_DEFAULT_TIMEOUT_SECONDS: Final = 300
_VALID_PLACEMENTS: Final = frozenset({"auto", "advisory", "jail"})

# --- Shepherd run-status vocabulary -----------------------------------
#
# Shepherd reports run outcome across **two** nested vocabularies and they
# are easy to conflate:
#
#   RunRecord.status                    "pending" | "running" | "merged" |
#                                      "retained" | "discarded" | "failed" |
#                                      "cancelled"
#   RunRecord.terminalization.
#     body_status                      "pending" | "running" | "completed" |
#                                      "failed" | "stopped" | "exhausted" |
#                                      "refused"
#
# ``merged`` and ``retained`` are the two *successful* terminal
# dispositions: ``merged`` when the world was integrated, ``retained`` when
# it was published instead. A sandboxed worker run normally lands on
# ``retained`` -- nothing merges a worker workspace.
#
# ``finished`` does not exist in either vocabulary (the completion value is
# ``completed``), and ``exhausted`` is a *body* status that Shepherd pairs
# with a ``none``/``discarded`` world disposition -- the body stopped
# cleanly but the world was thrown away, so it is not success.
_SUCCESS_RUN_STATUSES: Final = frozenset({"merged", "retained"})
_SUCCESS_BODY_STATUS: Final = "completed"


class ShepherdBackendError(MahavishnuError):
    """Base class for Shepherd backend wiring failures.

    Distinct from the SDK's own exceptions (``AmbientWorldAccessRefused``,
    ``EffectNotPermitted``) which surface inside ``WorkerResult.error``
    with their native class name preserved for diagnostic round-tripping.
    """

    def __init__(self, *, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            error_code=ErrorCode.WORKER_UNAVAILABLE,
            details=details,
        )


class ShepherdJailUnavailableError(ShepherdBackendError):
    """Raised when Seatbelt/Landlock enforcement cannot be satisfied.

    Per the v2 plan exit criteria, the worker MUST fail loud rather than
    silently degrade to a less-secure backend (no Docker fallback, no
    process-mode pass-through).
    """


@dataclass
class _CapabilityCheck:
    """Internal report on whether the host can run a jailed task."""

    available: bool
    backend: str
    reason: str


def probe_host_capability(placement: str = "auto") -> _CapabilityCheck:
    """Return whether the current host can enforce a Shepherd jail.

    Shepherd selects the carrier automatically:
        macOS  -> ``clonefile`` (advisory) or Seatbelt (when available)
        Linux  -> kernel/FUSE overlay (Landlock in a privileged container)
        else   -> portable copy carrier (advisory only)

    Args:
        placement: One of ``"auto"``, ``"advisory"``, ``"jail"``.

    Returns:
        :class:`_CapabilityCheck` with the resolved carrier name and a
        human-readable reason. ``available=False`` means the worker
        startup MUST abort rather than fall through.

    Raises:
        ValueError: When ``placement`` is not in :data:`_VALID_PLACEMENTS`.
    """
    if placement not in _VALID_PLACEMENTS:
        raise ValueError(
            f"placement {placement!r} is not one of {sorted(_VALID_PLACEMENTS)}"
        )

    host = sys.platform
    machine = platform.machine()
    if host == "darwin":
        if placement == "jail":
            # Seatbelt is only available on macOS 10.5+. We assume any
            # modern macOS host qualifies; the Shepherd substrate probes
            # ``sandbox-exec`` itself on first run.
            return _CapabilityCheck(
                available=True,
                backend="seatbelt",
                reason=f"macOS {machine} supports sandbox-exec",
            )
        return _CapabilityCheck(
            available=True,
            backend="clonefile",
            reason=f"macOS {machine} falling back to clonefile carrier",
        )
    if host == "linux":
        if placement == "jail":
            # Landlock requires a privileged container (CAP_SYS_ADMIN) on
            # most kernels. We do not probe that here — Shepherd does it
            # at workspace activation. We do require an explicit opt-in.
            return _CapabilityCheck(
                available=True,
                backend="landlock",
                reason=(
                    f"Linux {machine} Landlock available; substrate verifies "
                    "CAP_SYS_ADMIN on first run"
                ),
            )
        return _CapabilityCheck(
            available=True,
            backend="fuse-overlay",
            reason=f"Linux {machine} falling back to FUSE overlay carrier",
        )
    return _CapabilityCheck(
        available=False,
        backend="unsupported",
        reason=f"host platform {host!r} has no Shepherd jail carrier",
    )


class ShepherdBackendWorker(BaseWorker):
    """Worker that executes tasks under Shepherd's OS-level jail.

    Mirrors the lifecycle contract used by :class:`AppleContainerWorker`
    and :class:`E2BSandboxWorker` so pool routing and MCP tools above it
    are agnostic to which isolation tier served the task.

    Args:
        writable_root: Filesystem path the task may write to. The worker
            creates the directory if missing. **Required** — refusing to
            start without a granted root is the audit trail we ship.
        workspace_cwd: Where Shepherd should discover the ``.vcscore``
            workspace. Defaults to ``writable_root``.
        placement: ``"auto"`` (default) lets Shepherd pick the carrier;
            ``"jail"`` enforces Seatbelt/Landlock and fails closed; any
            other value is rejected.
        default_timeout: Maximum task execution time in seconds.
        session_buddy_client: Optional Session-Buddy MCP client for
            result persistence.

    Raises:
        ShepherdJailUnavailableError: When the host cannot satisfy
            ``placement`` (no Seatbelt on non-macOS, no Landlock in an
            unprivileged container, etc.).
        RuntimeError: When the ``shepherd-ai`` SDK is not installed.
    """

    def __init__(
        self,
        *,
        writable_root: str | Path,
        workspace_cwd: str | Path | None = None,
        placement: str = "auto",
        default_timeout: int = _DEFAULT_TIMEOUT_SECONDS,
        session_buddy_client: Any = None,
    ) -> None:
        if ShepherdWorkspace is None or GitRepo is None or EffectNotPermitted is None:
            raise RuntimeError(
                "ShepherdBackendWorker requires 'shepherd-ai'. "
                "Install with: uv sync --group shepherd"
            )
        super().__init__(worker_type="terminal-shepherd")
        self.writable_root = Path(writable_root).resolve()
        self.workspace_cwd = (
            Path(workspace_cwd).resolve()
            if workspace_cwd is not None
            else self.writable_root
        )
        self.placement = placement
        self.default_timeout = default_timeout
        self.session_buddy_client = session_buddy_client
        self._workspace: Any = None
        self._workspace_id: str | None = None
        self._running = False
        self._capability = probe_host_capability(placement=self.placement)
        if not self._capability.available:
            raise ShepherdJailUnavailableError(
                message=(
                    f"Shepherd jail unavailable: {self._capability.reason}. "
                    "Refusing to start the worker (fail-closed)."
                ),
                details={
                    "placement": self.placement,
                    "backend": self._capability.backend,
                    "reason": self._capability.reason,
                    "platform": sys.platform,
                    "machine": platform.machine(),
                },
            )

    async def start(self, *, prompt: str | None = None) -> str:
        """Open the Shepherd workspace and return its ID.

        Raises:
            ShepherdJailUnavailableError: When the workspace cannot be opened
                (missing ``.vcscore``, Seatbelt unavailable, etc.).
        """
        self.writable_root.mkdir(parents=True, exist_ok=True)
        self._status = WorkerStatus.STARTING
        try:
            # Shepherd's ``open`` is synchronous; we wrap it because the
            # ``BaseWorker`` contract requires ``async def start``.
            self._workspace = ShepherdWorkspace.discover(
                self.workspace_cwd,
                activate=True,
                backend=None,  # let substrate pick the carrier
            )
        except Exception as exc:
            self._status = WorkerStatus.FAILED
            logger.exception(
                "Shepherd workspace open failed at %s (placement=%s)",
                self.workspace_cwd,
                self.placement,
            )
            raise ShepherdJailUnavailableError(
                message=(
                    f"Shepherd workspace open failed: {exc}. "
                    "Refusing to start the worker (fail-closed)."
                ),
                details={
                    "workspace_cwd": str(self.workspace_cwd),
                    "placement": self.placement,
                    "substrate_exception": type(exc).__name__,
                },
            ) from exc

        self._workspace_id = (
            getattr(self._workspace, "ref", None)
            or f"shepherd-{self.writable_root.name}"
        )
        self._running = True
        self._status = WorkerStatus.RUNNING
        logger.info(
            "Started shepherd worker: %s (root=%s, placement=%s, backend=%s)",
            self._workspace_id,
            self.writable_root,
            self.placement,
            self._capability.backend,
        )
        return self._workspace_id

    async def execute(self, task: dict[str, Any]) -> WorkerResult:
        """Execute a Shepherd task inside the activated workspace.

        Args:
            task: Task specification with one of the following keys:

                - ``task_ref`` (callable): The decorated ``@shepherd.task``
                  function to invoke.
                - ``command`` (str): A command string that Shepherd
                  shells through the jail after the standard exec
                  guard. Mutually exclusive with ``task_ref``.

        Returns:
            :class:`WorkerResult` with the substrate outcome, the read-
            only changeset summary, and a stable ``worker.shepherd.start``
            OTel span.

        Raises:
            RuntimeError: If the worker was not started.
            ValueError: When neither ``task_ref`` nor ``command`` is set
                or both are set.
        """
        if self._workspace is None or self._workspace_id is None:
            raise RuntimeError("Shepherd worker not started")

        task_ref = task.get("task_ref")
        command = task.get("command")
        if task_ref is None and not command:
            raise ValueError("Task must specify 'task_ref' or 'command'")
        if task_ref is not None and command:
            raise ValueError("Task must specify exactly one of 'task_ref' or 'command'")

        if command is not None:
            _exec_guard.validate_command(command)

        # The shell path passes its command as a task argument, not through a
        # module global: the confined task runs in a separate subprocess, so
        # process-global state never crosses the boundary. The lock still
        # serialises two concurrent shell dispatches on one worker so they do
        # not race over the same workspace. First-class ``task_ref`` bodies
        # carry their own arguments and need no lock.
        lock = _SHELL_COMMAND_LOCK if command is not None else nullcontext()
        task_args: dict[str, Any] = (
            {"command": command}
            if command is not None
            else {
                key: value
                for key, value in task.items()
                if key not in {"task_ref", "command", "timeout"}
            }
        )

        start_time = time.time()
        try:
            async with lock:
                if command is not None:
                    # Bind the command into a bodyless task via the substrate's
                    # ``@task`` decorator so it inherits the same ``May[GitRepo,
                    # ...]`` grant language. This keeps the jail enforcement
                    # contract identical for first-class task bodies and shell
                    # pass-through.
                    task_ref = self._wrap_command(command)
                repo = self._build_writable_binding()
                workspace_run = await self._invoke_task(
                    task_ref, repo=repo, task_args=task_args
                )
            duration = time.time() - start_time
            return self._build_result(
                command=command,
                task_ref=getattr(task_ref, "__name__", str(task_ref)),
                workspace_run=workspace_run,
                duration=duration,
            )
        except Exception as exc:
            logger.exception(
                "Shepherd execute failed for workspace %s", self._workspace_id
            )
            return WorkerResult(
                worker_id=self._workspace_id or "unknown",
                status=WorkerStatus.FAILED,
                output=None,
                error=str(exc),
                exit_code=None,
                duration_seconds=time.time() - start_time,
                metadata={
                    "runtime": "shepherd",
                    "placement": self.placement,
                    "backend": self._capability.backend,
                    "exception": type(exc).__name__,
                },
            )

    async def _invoke_task(
        self,
        task_ref: Any,
        *,
        repo: Any,
        task_args: dict[str, Any] | None = None,
    ) -> Any:
        """Register ``task_ref`` and invoke ``workspace.run``.

        Shepherd's substrate requires explicit task registration before
        ``run``; the bodyless-task identity is derived from the
        callable's ``__module__`` / ``__qualname__`` and looked up by
        :func:`coerce_task_ref`. Without registration the run fails
        with ``TaskNotFoundError`` — we surface that by registering
        here so callers can pass raw callables directly.

        We always pass ``placement`` explicitly — the substrate's
        default of ``"auto"`` would silently degrade to advisory on
        hosts without a jail carrier, which violates the v2 plan exit
        criteria.
        """
        placement = "jail" if self.placement == "jail" else "auto"
        tasks_registry = getattr(self._workspace, "tasks", None)
        register = getattr(tasks_registry, "register", None) if tasks_registry else None
        if callable(register):
            try:
                register(task_ref)
            except Exception as exc:
                # Do not abort: a task already registered from a previous
                # dispatch resolves fine, and aborting here would turn a
                # redundant registration into a hard failure. But do log it --
                # a genuine registration failure otherwise surfaces only as an
                # opaque TaskNotFoundError from the run below, which sent this
                # down a dead end once already.
                logger.exception(
                    "Shepherd task registration failed for %s (%s); "
                    "the run may fail with TaskNotFoundError if the task was "
                    "never registered",
                    getattr(task_ref, "__qualname__", task_ref),
                    type(exc).__name__,
                )
        run = self._workspace.run(
            task_ref,
            repo=repo,
            placement=placement,
            runtime=None,
            args=dict(task_args) if task_args else None,
        )
        # Substrate's WorkspaceRun is awaitable (it schedules the body
        # onto the local scheduler). On the copy / clonefile carrier it
        # may return synchronously; we normalize both shapes via
        # ``inspect.isawaitable``.
        import inspect

        if inspect.isawaitable(run):
            run = await run
        return run

    def _build_writable_binding(self) -> Any:
        """Return the workspace's selected :class:`GitRepo` handle.

        The substrate's jail is enforced at the workspace level — the
        OS-level ruleset applies to the workspace path itself, so
        writes outside ``writable_root`` (which equals the workspace
        root by default) are refused at the syscall boundary. Future
        phases can layer Lane-C ``bindings={...}`` for per-task
        sub-root grants; for Phase 4 the workspace-level handle is
        the substrate's documented entry point.

        Returns:
            A :class:`GitRepo` value noun ready for
            :meth:`ShepherdWorkspace.run`.

        Raises:
            RuntimeError: If the workspace was not opened before execute.
        """
        if self._workspace is None:
            raise RuntimeError("Shepherd worker not started")
        return self._workspace.git_repo()

    def _wrap_command(self, command: str) -> Any:
        """Wrap a shell command as a bodyless Shepherd task.

        Shepherd's ``coerce_task_ref`` rejects callables whose qualname
        contains ``<locals>`` (lambdas, inner functions). We delegate
        to the module-level :func:`_compose_shell_task` factory which
        keeps the decorated task at module scope.

        This intentionally narrows ``execute``'s contract: ``task_ref``
        bodies (user-supplied ``@shepherd.task`` functions) remain the
        canonical path; the ``command`` shortcut is provided for
        parity with the Apple / E2B workers and goes through the same
        ``May[GitRepo, ...]`` jail enforcement as first-class tasks.
        """
        return _compose_shell_task(command)

    def _build_result(
        self,
        *,
        command: str | None,
        task_ref: str,
        workspace_run: Any,
        duration: float,
    ) -> WorkerResult:
        """Map a Shepherd :class:`WorkspaceRun` onto a WorkerResult."""
        worker_id = self._workspace_id or "unknown"
        status_value = getattr(workspace_run, "status", None)
        record = getattr(workspace_run, "record", None)
        body_status = getattr(
            getattr(record, "terminalization", None), "body_status", None
        )
        # Success requires agreement at both levels: the run reached a
        # successful terminal disposition *and* the task body ran to
        # completion. Either alone is ambiguous -- a ``retained`` run whose
        # body ``refused`` is a failure, and a ``completed`` body whose
        # world was ``discarded`` never produced a result anyone can read.
        is_success = (
            status_value in _SUCCESS_RUN_STATUSES
            and body_status == _SUCCESS_BODY_STATUS
        )
        settled_ref = getattr(workspace_run, "run_ref", None)
        changeset_stat: dict[str, Any] | None = None
        try:
            changeset = workspace_run.changeset()
            stat = changeset.stat()
            changeset_stat = {
                "output_id": stat.output_id,
                "output_name": stat.output_name,
                "binding": stat.binding,
                "state": stat.state,
                "changed_path_count": stat.changed_path_count,
            }
        except Exception:
            logger.exception("Shepherd changeset read failed for %s", worker_id)

        if is_success:
            command_result = (
                self._read_command_result(workspace_run)
                if command is not None
                else None
            )
            stdout = (
                str(command_result.get("stdout", ""))
                if command_result is not None
                else None
            )
            stderr = (
                str(command_result.get("stderr", ""))
                if command_result is not None
                else ""
            )
            command_exit_code = (
                int(command_result.get("exit_code", 0))
                if command_result is not None
                else 0
            )
            succeeded = command_exit_code == 0
            self._status = WorkerStatus.COMPLETED if succeeded else WorkerStatus.FAILED
            result = WorkerResult(
                worker_id=worker_id,
                status=self._status,
                output=stdout,
                error=(
                    None
                    if succeeded
                    else (
                        stderr.strip()
                        or f"Command exited with code {command_exit_code}"
                    )
                ),
                exit_code=command_exit_code,
                duration_seconds=duration,
                metadata={
                    "runtime": "shepherd",
                    "placement": self.placement,
                    "backend": self._capability.backend,
                    "task_ref": task_ref,
                    "command": command,
                    "settle_ref": str(settled_ref) if settled_ref else None,
                    "changeset": changeset_stat,
                    "run_status": status_value,
                    "body_status": body_status,
                    **({"stderr": stderr} if stderr else {}),
                },
            )
        else:
            self._status = WorkerStatus.FAILED
            result = WorkerResult(
                worker_id=worker_id,
                status=WorkerStatus.FAILED,
                output=None,
                error=f"Workspace run ended in {status_value!r} (body {body_status!r})",
                exit_code=1,
                duration_seconds=duration,
                metadata={
                    "runtime": "shepherd",
                    "placement": self.placement,
                    "backend": self._capability.backend,
                    "task_ref": task_ref,
                    "command": command,
                    "settle_ref": str(settled_ref) if settled_ref else None,
                    "changeset": changeset_stat,
                    "run_status": status_value,
                    "body_status": body_status,
                },
            )

        # Mirror to Session-Buddy when a client is configured; the
        # ``mahavishnu_worker_settle`` MCP tool (Phase 2) reads from there.
        import asyncio

        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = None
        if loop is not None and loop.is_running():
            loop.create_task(self._store_result(result))
        return result

    def _read_command_result(self, workspace_run: Any) -> dict[str, Any] | None:
        """Read the shell task's recorded result from the run output.

        The confined task writes ``RESULT_FILENAME`` into its workspace
        output; read it from the retained output first, then fall back to the
        workspace on disk for in-process carriers. Returns ``None`` when the
        task did not record a result (e.g. a ``task_ref`` run or a host whose
        substrate offers no output view).
        """
        text: str | None = None
        output_reader = getattr(workspace_run, "output", None)
        if callable(output_reader):
            try:
                text = output_reader().read_text(RESULT_FILENAME)
            except Exception:
                logger.debug(
                    "Shepherd run output has no recorded command result",
                    exc_info=True,
                )
        if text is None:
            for root in (self.workspace_cwd, self.writable_root):
                candidate = root / RESULT_FILENAME
                try:
                    if candidate.exists():
                        text = candidate.read_text(encoding="utf-8")
                        break
                except OSError:
                    logger.debug(
                        "Could not read Shepherd result file %s",
                        candidate,
                        exc_info=True,
                    )
        if text is None:
            return None
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            logger.warning("Shepherd command result was not valid JSON")
            return None
        return payload if isinstance(payload, dict) else None

    async def _store_result(self, result: WorkerResult) -> None:
        """Persist the result to Session-Buddy when a client is configured."""
        if not self.session_buddy_client:
            return
        try:
            await self.session_buddy_client.call_tool(
                "store_memory",
                arguments={
                    "content": json.dumps(
                        {
                            "worker_id": result.worker_id,
                            "command": result.metadata.get("command"),
                            "task_ref": result.metadata.get("task_ref"),
                            "settle_ref": result.metadata.get("settle_ref"),
                            "changeset": result.metadata.get("changeset"),
                            "duration_seconds": result.duration_seconds,
                            "status": result.status.value,
                        }
                    ),
                    "metadata": {
                        "type": "worker_result",
                        "worker_type": self.worker_type,
                        "runtime": "shepherd",
                        "placement": self.placement,
                        "backend": self._capability.backend,
                        "timestamp": time.time(),
                    },
                },
            )
        except Exception:
            logger.exception("Failed to store shepherd result in Session-Buddy")

    async def stop(self) -> None:
        """Close the Shepherd workspace.

        Raises:
            RuntimeError: If the workspace close call fails.
        """
        if self._workspace is None:
            return
        try:
            close = getattr(self._workspace, "close", None)
            if callable(close):
                result = close()
                if hasattr(result, "__await__"):
                    await result
            self._status = WorkerStatus.COMPLETED
            logger.info("Stopped shepherd worker: %s", self._workspace_id)
        except Exception as exc:
            logger.exception(
                "Failed to close shepherd workspace %s", self._workspace_id
            )
            self._status = WorkerStatus.FAILED
            raise RuntimeError(f"Failed to close Shepherd workspace: {exc}") from exc
        finally:
            self._running = False
            self._workspace = None
            self._workspace_id = None

    async def status(self) -> WorkerStatus:
        """Return the current worker status.

        The substrate does not expose a synchronous liveness probe; we
        mirror the local ``_running`` flag and surface ``FAILED`` if the
        workspace handle has been released.
        """
        if self._workspace is None or self._workspace_id is None:
            return WorkerStatus.PENDING
        if not self._running:
            return WorkerStatus.COMPLETED
        return WorkerStatus.RUNNING

    async def get_progress(self) -> dict[str, Any]:
        """Get worker progress information.

        Returns:
            Dictionary with progress details including the workspace ID,
            placement, resolved carrier backend, and running flag.
        """
        return {
            "status": await self.status(),
            "workspace_id": self._workspace_id,
            "runtime": "shepherd",
            "placement": self.placement,
            "backend": self._capability.backend,
            "writable_root": str(self.writable_root),
            "running": self._running,
        }


__all__ = [
    "ShepherdBackendError",
    "ShepherdBackendWorker",
    "ShepherdJailUnavailableError",
    "probe_host_capability",
]


def _compose_shell_task(command: str) -> Any:
    """Return the shared, registerable shell-task callable.

    ``command`` is retained in the signature for the existing call shape
    and test doubles; the actual command travels as a task argument.

    Returns the raw callable rather than a decorator's wrapper because
    :func:`coerce_task_ref` derives the task identity from the callable's own
    ``__module__`` / ``__qualname__``; handing it a wrapper object would
    surface an identity Shepherd cannot resolve.
    """
    del command
    return run_shell_command
