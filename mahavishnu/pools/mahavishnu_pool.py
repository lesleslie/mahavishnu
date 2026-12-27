"""Direct worker management by Mahavishnu.

Wraps existing WorkerManager to provide pool abstraction.

Substrate-wrapper rationale (Plan v3 §10 #5 analysis, 2026-09-25):
This pool is a leaf substrate wrapper, not a child of PoolManager.
It wraps WorkerManager the same way SessionBuddyPool wraps
CommonMCPClient and RunPodPool wraps ``runpod.Endpoint``. Do NOT
rewrite execute_task to call pool_manager.route_task — that would
create a circular dependency and double-enforce the per-CallerKind
quota. See docs/POOL_ARCHITECTURE.md "Why pool types wrap substrates,
not delegate to PoolManager.route_task" for the full rationale.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import time
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from ..core.status import ExecutionLifecycle, WorkerStatus
from ..workers import validate_command
from ..workers.manager import WorkerManager
from ..workers.pax_launch import (
    PAX_WORKER_TYPE,
    PaxModelResolver,
    resolve_catalogue_pax_model,
    resolve_pax_model,
)
from ..workers.registry import RuntimeKind, get_worker_config
from .base import BasePool, PoolConfig, PoolMetrics, PoolStatus
from .dispatch_record import DispatchRecord

# Implements: REQ-C08 -- pool-owned dispatch records; settled is final.

if TYPE_CHECKING:
    from collections.abc import Callable

    from ..terminal.manager import TerminalManager

logger = logging.getLogger(__name__)

#: Failures initializing a Shepherd workspace: the inner ``vcs_core``
#: import (``ImportError``), filesystem setup (``OSError``), and store
#: validation/creation errors. ``WorkspaceInitError`` subclasses
#: ``RuntimeError``, and invalid baseline adoption raises ``ValueError``.
_SHEPHERD_INIT_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    OSError,
    RuntimeError,
    ValueError,
)

#: Failures loading project settings, aligned with the sibling settings
#: tuples in ``pool_tools``/``manager``: Oneiric import (``ImportError``),
#: unreadable config or path (``OSError``), an unresolvable path
#: (``RuntimeError``), pydantic validation/settings errors (``ValueError``),
#: and a partially wired settings object (``AttributeError``/``TypeError``).
_SETTINGS_LOAD_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    ImportError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)

#: Map a worker's own reported outcome onto the consolidated Phase 3
#: execution vocabulary (the dispatch record never defines a second enum).
_WORKER_TO_EXECUTION_STATE: dict[WorkerStatus, ExecutionLifecycle] = {
    WorkerStatus.PENDING: ExecutionLifecycle.PENDING,
    WorkerStatus.STARTING: ExecutionLifecycle.STARTING,
    WorkerStatus.RUNNING: ExecutionLifecycle.RUNNING,
    WorkerStatus.COMPLETED: ExecutionLifecycle.COMPLETED,
    WorkerStatus.FAILED: ExecutionLifecycle.FAILED,
    WorkerStatus.TIMEOUT: ExecutionLifecycle.TIMEOUT,
    WorkerStatus.CANCELLED: ExecutionLifecycle.CANCELLED,
    WorkerStatus.DEGRADED: ExecutionLifecycle.DEGRADED,
}

#: Bound on retained dispatch records per pool; settled records are pruned
#: oldest-first when the bound is exceeded.
_MAX_DISPATCH_RECORDS = 1024


def _terminal_state_for(status: WorkerStatus) -> ExecutionLifecycle:
    """Return the terminal lifecycle state for a worker's final status."""
    mapped = _WORKER_TO_EXECUTION_STATE.get(status, ExecutionLifecycle.FAILED)
    if mapped is ExecutionLifecycle.PENDING or mapped is ExecutionLifecycle.RUNNING:
        return ExecutionLifecycle.FAILED
    if mapped is ExecutionLifecycle.STARTING:
        return ExecutionLifecycle.FAILED
    if mapped is ExecutionLifecycle.DEGRADED:
        return ExecutionLifecycle.FAILED
    return mapped


def _initialize_shepherd_workspace(path: Path) -> bool:
    """Create the Shepherd workspace inside ``path``.

    A pool workspace is a Shepherd workspace, and a Shepherd workspace is a
    git-backed store (``.vcscore``) that lives INSIDE the workspace
    directory -- not the directory itself. Creating the directory alone
    left every Shepherd worker failing closed with MHV-312 ("not a
    Shepherd workspace. Run `sp init` first"), which put an invisible
    operator step between "spawn a pool" and "it works": the failure
    surfaced only as a worker that never started, with the real cause
    buried in the pool's logs.

    ``initialize_workspace`` is Shepherd's own bootstrap -- the same call
    ``sp init`` makes -- so there is one implementation rather than two,
    and no dependency on the ``sp`` executable being on the server's PATH
    (it is not: it lives in the venv's ``bin/``, which launchd does not
    put on PATH).

    Args:
        path: The workspace directory to initialize.

    Returns:
        True when the workspace is ready to be discovered.
    """
    try:
        from shepherd_dialect import initialize_workspace
    except ImportError:
        logger.exception(
            "Cannot auto-initialize the Shepherd workspace at %s. "
            "Install the 'shepherd-ai' extra, or run `sp init %s` by hand.",
            path,
            path,
        )
        return False
    try:
        initialize_workspace(path, adopt="none")
    except _SHEPHERD_INIT_ERRORS:  # workspace init failed -> report, no raise
        logger.exception(
            "Failed to auto-initialize the Shepherd workspace at %s. "
            "Run `sp init %s` by hand.",
            path,
            path,
        )
        return False
    logger.info(
        "Auto-initialized the Shepherd workspace at %s. The pool owns "
        "initializing it — a Shepherd worker there would otherwise fail "
        "closed with MHV-312.",
        path,
    )
    return True


def _resolve_settings() -> Any:
    """Return the project settings, or ``None`` when they cannot be loaded.

    The settings carry ``workers.enabled``, which the worker capability
    check reads before it will spawn anything. Loading them is best
    effort: a pool that cannot read the settings still runs, and the
    capability check then reports what it can.
    """
    from ..core.config import get_settings

    try:
        return get_settings()
    except _SETTINGS_LOAD_ERRORS as exc:  # settings unavailable -> None
        logger.warning(f"Could not load settings for the pool: {exc}")
        return None


class MahavishnuPool(BasePool):
    """Direct worker management by Mahavishnu.

    Wraps existing WorkerManager to provide pool abstraction.
    Workers run locally in Mahavishnu's process context.

    Use Cases:
    - Local development and testing
    - Low-latency task execution
    - Debugging and monitoring
    - CI/CD pipeline automation

    Architecture:
    ┌─────────────────────────────────────┐
    │         MahavishnuPool              │
    │  ┌───────────────────────────────┐  │
    │  │    WorkerManager (EXISTING)   │  │
    │  │  • spawn_workers()            │  │
    │  │  • execute_task()             │  │
    │  │  • execute_batch()            │  │
    │  │  • monitor_workers()          │  │
    │  └───────────────────────────────┘  │
    │           │                          │
    │           ↓                          │
    │  ┌───────────────────────────────┐  │
    │  │      Local Workers            │  │
    │  │  • GenericShellWorker (Claude) │  │
    │  │  • terminal-shepherd (OS jail) │  │
    │  └───────────────────────────────┘  │
    └─────────────────────────────────────┘

    Note: After Plan v3 Phase 4.5b (legacy-worker-deprecation), only
    `shepherd_backend` remains as the isolated-worker backend. The
    prior AppleContainer / E2B microVM tiers were removed 2026-09-25 —
    see `docs/decisions/2026-09-24-legacy-worker-deprecation.md`.
    """

    def __init__(
        self,
        config: PoolConfig,
        terminal_manager: TerminalManager,
        session_buddy_client: Any = None,
        settings: Any = None,
        *,
        pax_model_resolver: PaxModelResolver | None = resolve_catalogue_pax_model,
    ):
        """Initialize MahavishnuPool.

        Args:
            config: Pool configuration
            terminal_manager: TerminalManager for terminal control
            session_buddy_client: Optional Session-Buddy MCP client
            settings: Settings used for the worker capability check.
                Resolved from the project when not supplied.
            pax_model_resolver: Route lookup handed to terminal-pax workers
                that receive no explicit model. Defaults to the catalogue
                resolver; ``None`` makes such workers refuse.
        """
        super().__init__(config)
        self.terminal_manager = terminal_manager
        self.session_buddy_client = session_buddy_client

        # The WorkerManager evaluates a worker's capability against the
        # settings before it will spawn one, and the first thing it reads
        # is ``workers.enabled``. With no settings object at all that
        # lookup resolves to None, which reads as False -- so every
        # dispatch was refused with "workers disabled by config" and
        # "missing_requirements: workers.enabled", whatever the YAML
        # actually said.
        if settings is None:
            settings = _resolve_settings()
        self.settings = settings
        self._pax_model_resolver = pax_model_resolver
        # A one-shot CLI harness takes its prompt with the launch command
        # and the CLI exits when it is done, so the pool launches one
        # session per task instead of holding a pool of idle sessions.
        #
        # Only the SHELL-runtime one-shot workers qualify. The other
        # one-shot type (terminal-shepherd) is an isolated worker with its own
        # lifecycle, and it does not consume a prompt at all -- it takes
        # a command or a task ref.
        worker_config = get_worker_config(config.worker_type)
        self._is_one_shot = bool(
            worker_config
            and worker_config.one_shot
            and worker_config.runtime_kind is RuntimeKind.SHELL
        )
        # Remembered for the task-shape adapter in ``execute_task``: a SHELL
        # worker consumes a prompt, an isolated worker does not. The
        # comment above says so; this attribute lets the pool act on it.
        self._worker_runtime_kind = (
            worker_config.runtime_kind if worker_config is not None else None
        )

        # Resolve writable_root for ShepherdBackendWorker (the post-2026-09-24
        # default worker substrate; see docs/decisions/2026-09-24-
        # legacy-worker-deprecation.md). Falls back to a per-pool subdir
        # of $XDG_DATA_HOME/mahavishnu/pools/ when the config doesn't
        # specify one, so the spawn no longer raises MHV-312.
        # Resolution order (first existing/writable wins):
        #   1. config.writable_root (if set on PoolConfig)
        #   2. ~/.local/state/mahavishnu/worktrees/<pool_name>/workspace
        #      (matches the worktree preference in AGENTS.md; persistent
        #      across reboots)
        #   3. user_data_dir/mahavishnu/pools/<pool_name>/workspace
        #      (XDG-style; per-OS default)
        #   4. /tmp/mahavishnu-ephemeral/<pool_name>/workspace
        #      (last-resort for serverless / ephemeral workers; lost on
        #      reboot but always writable in containerized contexts)
        config_writable_root = getattr(config, "writable_root", None)
        if config_writable_root:
            self.writable_root = Path(config_writable_root).resolve()
            self.writable_root.mkdir(parents=True, exist_ok=True)
        else:
            candidates = [
                Path.home()
                / ".local"
                / "state"
                / "mahavishnu"
                / "worktrees"
                / config.name
                / "workspace",
            ]
            try:
                from platformdirs import user_data_dir

                base = Path(
                    user_data_dir("mahavishnu", "BodaiEcosystem", roaming=False)
                )
                candidates.append(base / "pools" / config.name / "workspace")
            except ImportError, OSError:
                logger.exception(
                    "platformdirs unavailable or user_data_dir failed; skipping platform candidate"
                )
            candidates.append(
                Path("/tmp") / "mahavishnu-ephemeral" / config.name / "workspace"
            )

            chosen: Path | None = None
            for candidate in candidates:
                try:
                    candidate.mkdir(parents=True, exist_ok=True)
                    if candidate.resolve().exists():
                        chosen = candidate.resolve()
                        break
                except OSError, PermissionError:
                    continue
            if chosen is None:
                # Last-resort: use the first candidate and let the worker's
                # own mkdir surface the error downstream if creation still
                # fails. Better than refusing to spawn at the pool level.
                chosen = candidates[0].resolve()
            self.writable_root = chosen

        # Whether the workspace directory is empty decides whether the pool
        # initializes the Shepherd workspace inside it.
        #
        # An EMPTY directory is the pool's to fill: it is either one the
        # pool just created or an empty leftover from an earlier run, and
        # a Shepherd pool needs a Shepherd workspace in it. That is what
        # makes the fix reach pools that were created before it existed --
        # their workspace directory is there but uninitialized.
        #
        # A directory with CONTENT in it belongs to the operator, and a
        # missing Shepherd workspace there is a misconfiguration to report
        # rather than to paper over: initializing it would drop a
        # ``.vcscore`` store into somebody's directory without asking.
        if self._workspace_is_empty():
            _initialize_shepherd_workspace(self.writable_root)

        # Wrap existing WorkerManager
        self.worker_manager = WorkerManager(
            terminal_manager=terminal_manager,
            max_concurrent=config.max_workers,
            session_buddy_client=session_buddy_client,
            writable_root=self.writable_root,
            settings=self.settings,
        )

        # Track task statistics for metrics
        self._tasks_completed = 0
        self._tasks_failed = 0
        self._task_durations: list[float] = []
        # Pool-owned dispatch records, keyed by dispatch_id. The pool is the
        # single writer of a dispatch's state; a settled record is final.
        self._dispatches: dict[str, DispatchRecord] = {}

    def _workspace_is_empty(self) -> bool:
        """Whether the workspace directory holds nothing.

        True for a directory that does not exist yet, and for one with no
        entries. An unreadable directory counts as NOT empty: the safe
        answer is the one that does not mutate somebody's files.
        """
        try:
            if not self.writable_root.exists():
                return True
            return not any(self.writable_root.iterdir())
        except OSError:
            return False

    @property
    def supports_working_directory(self) -> bool:
        """Whether this pool can start a task in a specific directory.

        Only the one-shot path can: it launches the session per task,
        so the session starts in the directory the task names. The
        pre-spawned path cannot — those sessions already exist, in
        the directory they were launched in — and ``execute_task``
        refuses such a task rather than running it somewhere else.
        """
        return self._is_one_shot

    async def start(self) -> str:
        """Initialize pool and spawn initial workers.

        Returns:
            pool_id: Unique pool identifier

        Raises:
            RuntimeError: If terminal_manager is not available, or if the
                worker_type's ``requires_tool`` is missing from ``PATH``.
                The tool check runs first so callers see a clear, named
                ``requires_tool`` error before the generic terminal_manager
                unavailability error.
        """
        self._status = PoolStatus.INITIALIZING

        # Reject early with a clear message when the worker_type's declared
        # ``requires_tool`` is missing from PATH. Without this check, the
        # underlying shell machinery raises an opaque error (e.g.
        # ``Command failed`` / ``AttributeError: 'NoneType' object has no
        # attribute 'X'``) far away from the actual misconfiguration.
        worker_type = getattr(self.config, "worker_type", None)
        if worker_type:
            import shutil

            from ..core.errors import ErrorCode, MahavishnuError
            from ..workers.registry import get_worker_entry

            try:
                entry = get_worker_entry(worker_type)
            except MahavishnuError as exc:
                if exc.error_code is not ErrorCode.RESOURCE_NOT_FOUND:
                    raise
            else:
                required_tool = entry.requires_tool
                if required_tool and shutil.which(required_tool) is None:
                    self._status = PoolStatus.FAILED
                    raise RuntimeError(
                        f"Worker {worker_type!r} requires tool "
                        f"{required_tool!r} which is not on PATH"
                    )

        # Verify terminal_manager is available before spawning workers
        if self.terminal_manager is None:
            self._status = PoolStatus.FAILED
            raise RuntimeError(
                "Cannot spawn pool: terminal_manager is not available. "
                "Ensure terminal management is enabled and the adapter is properly initialized. "
                "Check logs for terminal manager initialization errors."
            )

        # Spawn minimum workers (writable_root is the ShepherdBackendWorker's
        # required kwarg; we set it on WorkerManager.__init__ above, but pass
        # per-call here so future per-spawn overrides are easy to add).
        #
        # A one-shot CLI is the exception: it reads its prompt from the
        # launch command, so a session spawned now would have no prompt
        # and the CLI would exit immediately. Those sessions are launched
        # per task instead -- see ``_execute_one_shot_task``.
        if self._is_one_shot:
            self._workers = {}
        else:
            worker_ids = await self.worker_manager.spawn_workers(
                worker_type=self.config.worker_type,
                count=self.config.min_workers,
                writable_root=self.writable_root,
            )
            self._workers = {wid: f"worker_{wid}" for wid in worker_ids}
        self._status = PoolStatus.RUNNING

        logger.info(
            f"MahavishnuPool {self.pool_id} started with {len(self._workers)} "
            f"pre-spawned workers (one_shot={self._is_one_shot})"
        )

        return self.pool_id

    def _adapt_task_for_worker(self, task: dict[str, Any]) -> dict[str, Any]:
        """Map the pool-level task shape onto the worker's own contract.

        The pool-level protocol is prompt-shaped -- ``{"prompt": ...}`` --
        and it is what every caller in the ecosystem builds:
        ``pool_route_execute``, the coordination executor, the fix
        orchestrator, and ``docs/pools/POOL_ARCHITECTURE.md`` all use it.
        Worker families disagree about what they accept:

        - a **SHELL** worker types the prompt into a live session, so it
          reads ``prompt`` (``workers/shell_backend.py``);
        - an **isolated** worker runs a bodyless ``task_ref`` XOR a
          ``command`` inside the jail and has no prompt channel at all
          (``workers/shepherd_backend.py``).

        The pool owns its workers, so the pool is where the two shapes
        meet. Without this adapter the prompt-shaped task reached the
        isolated worker unchanged and every dispatch died with
        ``ValueError: Task must specify 'task_ref' or 'command'`` --
        before the task ever reached the substrate.

        A task that names ``task_ref`` is already substrate-shaped and
        passes through untouched. Otherwise the task's text is the
        command for a MahavishnuPool -- the same reading
        ``cli/demo_cli.py::_task_payload`` applies on the caller side.

        **The command is validated here, at the boundary that creates the
        shell-text interpretation, and the pool fails closed.** The
        isolated substrate executes commands inside an OS-level jail, and
        ``workers/_exec_guard.py`` is the policy for what may run there.
        The pool must not hand the substrate a command that policy has not
        approved -- reinterpreting caller-supplied data as executable text
        is exactly the step that needs the guard's verdict *before* the
        value travels, not only after it arrives.

        The other task keys (``timeout`` and friends) are preserved: the
        worker manager reads ``timeout`` off the task it is handed.
        """
        if self._worker_runtime_kind is RuntimeKind.SHELL:
            return task
        if "task_ref" in task:
            return task
        command = task.get("command")
        if command is None:
            prompt = task.get("prompt")
            if not isinstance(prompt, str) or not prompt.strip():
                return task
            command = prompt
        try:
            validate_command(command)
        except ValueError as exc:
            raise ValueError(
                f"Pool {self.pool_id!r} (worker_type "
                f"{self.config.worker_type!r}) refused the task: {exc}"
            ) from exc
        return {**task, "command": command}

    def _new_dispatch(self, task: dict[str, Any]) -> DispatchRecord:
        """Create and remember the pool-owned dispatch record for ``task``."""
        prompt = task.get("prompt")
        prompt_bytes: int | None = None
        prompt_sha256: str | None = None
        if isinstance(prompt, str):
            encoded = prompt.encode("utf-8")
            prompt_bytes = len(encoded)
            prompt_sha256 = hashlib.sha256(encoded).hexdigest()
        workflow_id = task.get("workflow_id")
        dispatch = DispatchRecord(
            dispatch_id=f"disp_{uuid4().hex[:16]}",
            pool_id=self.pool_id,
            workflow_id=workflow_id if isinstance(workflow_id, str) else None,
            prompt_bytes=prompt_bytes,
            prompt_sha256=prompt_sha256,
            metadata={
                "task_class": str(
                    task.get("category") or task.get("type") or "unknown"
                ),
            },
        )
        dispatch.mark_dispatched()
        self._dispatches[dispatch.dispatch_id] = dispatch
        while len(self._dispatches) > _MAX_DISPATCH_RECORDS:
            oldest = next(
                (key for key, rec in self._dispatches.items() if rec.settled),
                None,
            )
            if oldest is None:
                break
            del self._dispatches[oldest]
        return dispatch

    def _dispatch_observer(
        self, dispatch: DispatchRecord
    ) -> Callable[[str, dict[str, Any]], None]:
        """Build the callback a worker uses to report readiness events."""

        def observer(event: str, payload: dict[str, Any]) -> None:
            if event == "ready":
                dispatch.mark_ready(
                    prompt_bytes=payload.get("expected_prompt_bytes"),
                    ready_latency_seconds=payload.get("ready_latency_seconds"),
                    prompt_sha256=payload.get("prompt_sha256"),
                    launcher_prompt_bytes=payload.get(
                        "launcher_prompt_bytes", payload.get("prompt_bytes")
                    ),
                    launcher_prompt_sha256=payload.get("launcher_prompt_sha256"),
                    delivery_fidelity=payload.get("delivery_fidelity"),
                )
            elif event == "fidelity":
                dispatch.record_fidelity(
                    prompt_bytes=payload.get("prompt_bytes"),
                    prompt_sha256=payload.get("prompt_sha256"),
                    launcher_prompt_bytes=payload.get("launcher_prompt_bytes"),
                    launcher_prompt_sha256=payload.get("launcher_prompt_sha256"),
                    delivery_fidelity=payload.get("delivery_fidelity"),
                )

        return observer

    def _settle_dispatch(
        self,
        dispatch: DispatchRecord,
        result: Any,
        duration_seconds: float,
    ) -> ExecutionLifecycle:
        """Settle ``dispatch`` from a WorkerResult; settled stays final."""
        terminal = _terminal_state_for(result.status)
        metadata = result.metadata if isinstance(result.metadata, dict) else {}
        fidelity = metadata.get("delivery_fidelity")
        if isinstance(fidelity, str) or metadata.get("prompt_sha256") is not None:
            dispatch.record_fidelity(
                prompt_bytes=(
                    metadata.get("prompt_bytes")
                    if isinstance(metadata.get("prompt_bytes"), int)
                    else None
                ),
                prompt_sha256=(
                    metadata.get("prompt_sha256")
                    if isinstance(metadata.get("prompt_sha256"), str)
                    else None
                ),
                launcher_prompt_bytes=(
                    metadata.get("launcher_prompt_bytes")
                    if isinstance(metadata.get("launcher_prompt_bytes"), int)
                    else None
                ),
                launcher_prompt_sha256=(
                    metadata.get("launcher_prompt_sha256")
                    if isinstance(metadata.get("launcher_prompt_sha256"), str)
                    else None
                ),
                delivery_fidelity=fidelity if isinstance(fidelity, str) else None,
            )
        readiness_error = bool(metadata.get("readiness_error"))
        if not dispatch.settled and not readiness_error and dispatch.ready_at is None:
            # A worker without a readiness callback (pre-spawned or a test
            # double) still gets its ready event before settling, so the
            # observability rule "settled implies ready was observed" holds.
            dispatch.mark_ready(
                prompt_bytes=dispatch.prompt_bytes,
                ready_latency_seconds=(
                    metadata.get("ready_latency_seconds")
                    if isinstance(metadata.get("ready_latency_seconds"), int | float)
                    else 0.0
                ),
                prompt_sha256=dispatch.prompt_sha256,
                launcher_prompt_bytes=dispatch.launcher_prompt_bytes,
                launcher_prompt_sha256=dispatch.launcher_prompt_sha256,
                delivery_fidelity=dispatch.delivery_fidelity or "unverified",
            )
        dispatch.settle(
            terminal,
            exit_code=result.exit_code,
            duration_seconds=duration_seconds,
            error=result.error,
            metadata={
                "task_class": dispatch.metadata.get("task_class"),
                "result_status": result.status.value,
            },
        )
        return terminal

    def dispatch_states(self) -> dict[str, dict[str, Any]]:
        """Return a snapshot of every retained dispatch record."""
        return {
            dispatch_id: record.summary()
            for dispatch_id, record in self._dispatches.items()
        }

    def dispatch_record(self, dispatch_id: str) -> DispatchRecord | None:
        """Return one retained dispatch record by id, or ``None``."""
        return self._dispatches.get(dispatch_id)

    async def execute_task(self, task: dict[str, Any]) -> dict[str, Any]:
        """Execute task on available worker (auto-select).

        Args:
            task: Task specification with pool-specific parameters
                Common fields: prompt, timeout, command, etc.

        Returns:
            Execution result with worker_id, output, status
        """
        if self._is_one_shot:
            return await self._execute_one_shot_task(task)

        # A cwd names the directory the worker session must start in. A
        # pre-spawned session is already running somewhere else, so the
        # request cannot be honoured. Failing loudly beats running the
        # worker in the wrong directory — that is the exact failure the
        # worktree isolation path exists to prevent.
        if task.get("cwd"):
            raise ValueError(
                f"Pool {self.pool_id!r} runs a pre-spawned worker and cannot "
                f"honour task['cwd']={task['cwd']!r}. Worktree isolation "
                f"requires a one-shot worker whose session is launched in "
                f"the target directory."
            )

        # Get first available worker
        if not self._workers:
            raise RuntimeError("No workers available in pool")

        worker_id = next(iter(self._workers.keys()))

        dispatch = self._new_dispatch(task)
        dispatch.worker_id = worker_id
        # A pre-spawned session has no launcher handshake: its prompt is
        # typed into a live session, so the dispatch is running as soon as
        # execute begins and delivery fidelity is honestly unverified.
        dispatch.mark_ready(
            prompt_bytes=dispatch.prompt_bytes,
            ready_latency_seconds=0.0,
            prompt_sha256=dispatch.prompt_sha256,
            delivery_fidelity="unverified",
        )
        start_time = time.time()
        try:
            result = await self.worker_manager.execute_task(
                worker_id, self._adapt_task_for_worker(task)
            )
        except BaseException as exc:
            duration = time.time() - start_time
            dispatch.settle(
                ExecutionLifecycle.FAILED,
                duration_seconds=duration,
                error=str(exc),
            )
            raise
        duration = time.time() - start_time
        terminal = self._settle_dispatch(dispatch, result, duration)

        # Track statistics
        if result.status.value == "completed":
            self._tasks_completed += 1
        else:
            self._tasks_failed += 1
        self._task_durations.append(duration)

        return {
            "pool_id": self.pool_id,
            "worker_id": result.worker_id,
            "status": result.status.value,
            "output": result.output,
            "error": result.error,
            "duration": duration,
            "exit_code": result.exit_code,
            "dispatch_id": dispatch.dispatch_id,
            "dispatch_state": terminal.value,
            "delivery_fidelity": dispatch.delivery_fidelity,
            "metadata": result.metadata,
        }

    async def _execute_one_shot_task(self, task: dict[str, Any]) -> dict[str, Any]:
        """Run one task on a freshly launched one-shot worker.

        A one-shot CLI takes its prompt with the launch command -- it
        rides the command line as ``MAHAVISHNU_PROMPT`` -- so the session
        has to be started *after* the prompt is known. A pool that
        pre-spawned workers could only deliver the prompt by typing it
        into the CLI's TUI over tmux keystrokes, which depends on the
        CLI being ready to read it and on its Enter semantics: both are
        outside this codebase's control, and both have gone wrong. The
        prompt sat unsubmitted in the input buffer and the dispatch ran
        out its timeout with the CLI idle.

        Launching per task costs one session per dispatch, which is the
        price of the contract: the session exists to run one prompt, and
        the CLI exits when it is done.
        """
        prompt = task.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError(
                f"Pool {self.pool_id!r} runs the one-shot worker "
                f"{self.config.worker_type!r}, which needs a non-empty 'prompt'."
            )

        dispatch = self._new_dispatch(task)
        start_time = time.time()
        # The dispatch may name the directory the worker must run in — the
        # worktree isolation path sets task["cwd"]. It is applied when the
        # session is launched, so it travels through the worker factory
        # kwargs rather than through execute(). Without a cwd the call
        # shape is unchanged, so the default session start is untouched.
        cwd = task.get("cwd")
        runtime_kwargs = {"cwd": str(cwd)} if cwd else {}
        if self.config.worker_type == PAX_WORKER_TYPE:
            runtime_kwargs["model"] = resolve_pax_model(
                prompt, task.get("model"), self._pax_model_resolver
            )
        try:
            if runtime_kwargs:
                worker_ids = await self.worker_manager.submit_workers(
                    self.config.worker_type,
                    [prompt],
                    runtime_kwargs=runtime_kwargs,
                )
            else:
                worker_ids = await self.worker_manager.submit_workers(
                    self.config.worker_type,
                    [prompt],
                )
        except BaseException as exc:
            dispatch.settle(
                ExecutionLifecycle.FAILED,
                duration_seconds=time.time() - start_time,
                error=str(exc),
            )
            raise
        worker_id = worker_ids[0]
        dispatch.worker_id = worker_id
        observer_setter = getattr(
            self.worker_manager, "set_worker_dispatch_observer", None
        )
        if callable(observer_setter):
            observer_setter(worker_id, self._dispatch_observer(dispatch))
        try:
            try:
                results = await self.worker_manager.execute_batch(worker_ids, [task])
            finally:
                await self.worker_manager.close_worker(worker_id)
        except BaseException as exc:
            dispatch.settle(
                ExecutionLifecycle.FAILED,
                duration_seconds=time.time() - start_time,
                error=str(exc),
            )
            raise

        result = results.get(worker_id)
        if result is None:
            error = f"Pool {self.pool_id!r}: worker {worker_id} produced no result"
            dispatch.settle(
                ExecutionLifecycle.FAILED,
                duration_seconds=time.time() - start_time,
                error=error,
            )
            raise RuntimeError(error)

        duration = time.time() - start_time
        terminal = self._settle_dispatch(dispatch, result, duration)
        if result.status.value == "completed":
            self._tasks_completed += 1
        else:
            self._tasks_failed += 1
        self._task_durations.append(duration)

        return {
            "pool_id": self.pool_id,
            "worker_id": result.worker_id,
            "status": result.status.value,
            "output": result.output,
            "error": result.error,
            "exit_code": result.exit_code,
            "duration": duration,
            "dispatch_id": dispatch.dispatch_id,
            "dispatch_state": terminal.value,
            "delivery_fidelity": dispatch.delivery_fidelity,
            "prompt_sha256": dispatch.prompt_sha256,
            "prompt_bytes": dispatch.prompt_bytes,
            "metadata": result.metadata,
        }

    async def execute_batch(
        self, tasks: list[dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """Execute tasks across all workers.

        Args:
            tasks: List of task specifications

        Returns:
            Dictionary mapping task_id -> result
        """
        if not self._workers:
            raise RuntimeError("No workers available in pool")

        worker_ids = list(self._workers.keys())

        # Round-robin task assignment
        worker_tasks = [
            (worker_ids[i % len(worker_ids)], task) for i, task in enumerate(tasks)
        ]

        start_time = time.time()
        results = await self.worker_manager.execute_batch(
            worker_ids=[wt[0] for wt in worker_tasks],
            tasks=[wt[1] for wt in worker_tasks],
        )
        total_duration = time.time() - start_time

        # Track statistics
        for result in results.values():
            if result.status.value == "completed":
                self._tasks_completed += 1
            else:
                self._tasks_failed += 1
            self._task_durations.append(result.duration_seconds)

        # Map task IDs to results
        task_results: dict[str, dict[str, Any]] = {}
        for task_id, (_, result) in enumerate(
            zip(tasks, results.values(), strict=False)
        ):
            task_results[str(task_id)] = {
                "pool_id": self.pool_id,
                "worker_id": result.worker_id,
                "status": result.status.value,
                "output": result.output,
            }

        logger.info(
            f"MahavishnuPool {self.pool_id} executed {len(tasks)} tasks in {total_duration:.2f}s"
        )

        return task_results

    async def scale(self, target_worker_count: int) -> None:
        """Scale pool to target worker count.

        Args:
            target_worker_count: Desired number of workers

        Raises:
            ValueError: If target outside [min_workers, max_workers]
        """
        if not (
            self.config.min_workers <= target_worker_count <= self.config.max_workers
        ):
            raise ValueError(
                f"Target {target_worker_count} outside range "
                f"[{self.config.min_workers}, {self.config.max_workers}]"
            )

        self._status = PoolStatus.SCALING

        current_count = len(self._workers)

        if target_worker_count > current_count:
            # Scale up
            logger.info(
                f"Scaling up MahavishnuPool {self.pool_id}: {current_count} → {target_worker_count}"
            )
            new_workers = await self.worker_manager.spawn_workers(
                worker_type=self.config.worker_type,
                count=target_worker_count - current_count,
            )
            for wid in new_workers:
                self._workers[wid] = f"worker_{wid}"

        elif target_worker_count < current_count:
            # Scale down
            logger.info(
                f"Scaling down MahavishnuPool {self.pool_id}: "
                f"{current_count} → {target_worker_count}"
            )
            workers_to_remove = list(self._workers.keys())[target_worker_count:]
            for wid in workers_to_remove:
                await self.worker_manager.close_worker(wid)
                del self._workers[wid]

        self._status = PoolStatus.RUNNING

    async def health_check(self) -> dict[str, Any]:
        """Check pool health via WorkerManager.

        Returns:
            Health status with degraded/unhealthy indicators
        """
        health = await self.worker_manager.health_check()

        # Determine overall health
        if (
            health.get("status") == "healthy"
            and len(self._workers) >= self.config.min_workers
        ):
            pool_status = "healthy"
        elif len(self._workers) > 0:
            pool_status = "degraded"
        else:
            pool_status = "unhealthy"

        return {
            "pool_id": self.pool_id,
            "pool_type": "mahavishnu",
            "status": pool_status,
            "workers_active": len(self._workers),
            "worker_health": health,
            "tasks_completed": self._tasks_completed,
            "tasks_failed": self._tasks_failed,
        }

    async def get_metrics(self) -> PoolMetrics:
        """Get real-time pool metrics.

        Returns:
            PoolMetrics with current stats
        """
        await self.health_check()

        # Calculate average task duration
        avg_duration = (
            sum(self._task_durations) / len(self._task_durations)
            if self._task_durations
            else 0.0
        )

        return PoolMetrics(
            pool_id=self.pool_id,
            status=self._status,
            active_workers=len(self._workers),
            total_workers=len(self._workers),
            tasks_completed=self._tasks_completed,
            tasks_failed=self._tasks_failed,
            avg_task_duration=avg_duration,
            memory_usage_mb=0.0,  # Track via psutil if needed
        )

    async def collect_memory(self) -> list[dict[str, Any]]:
        """Collect worker results for Session-Buddy.

        Returns:
            List of memory dictionaries for Session-Buddy storage
        """
        results = await self.worker_manager.collect_results()

        # Transform WorkerResults to memory format
        memory_items = []
        for result in results.values():
            memory_items.append(
                {
                    "content": result.output or "",
                    "metadata": {
                        "type": "pool_worker_execution",
                        "pool_id": self.pool_id,
                        "pool_type": "mahavishnu",
                        "worker_id": result.worker_id,
                        "status": result.status.value,
                        "duration_seconds": result.duration_seconds,
                        "exit_code": result.exit_code,
                        "error": result.error,
                        "timestamp": time.time(),
                    },
                }
            )

        logger.info(
            f"Collected {len(memory_items)} memory items from pool {self.pool_id}"
        )

        return memory_items

    async def stop(self) -> None:
        """Shutdown pool and all workers."""
        logger.info(f"Stopping MahavishnuPool {self.pool_id}...")
        await self.worker_manager.close_all()
        self._status = PoolStatus.STOPPED
        logger.info(f"MahavishnuPool {self.pool_id} stopped")


# Registry integration: factory consumes kwargs forwarded by PoolManager.spawn_pool.
# The MahavishnuPool constructor needs terminal_manager and session_buddy_client from
# the enclosing PoolManager instance.
def _build_mahavishnu_pool(
    config: PoolConfig,
    *,
    terminal_manager: TerminalManager,
    session_buddy_client: Any = None,
) -> MahavishnuPool:
    return MahavishnuPool(
        config=config,
        terminal_manager=terminal_manager,
        session_buddy_client=session_buddy_client,
        pax_model_resolver=resolve_catalogue_pax_model,
    )


from ._registry import register_pool_type

register_pool_type("mahavishnu", _build_mahavishnu_pool)
