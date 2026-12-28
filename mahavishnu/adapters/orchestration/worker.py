"""Worker orchestrator adapter for task execution."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from oneiric.adapters.metadata import AdapterMetadata

from ...core.adapters_contract.base import (
    AdapterCapabilities,
    AdapterType,
    OrchestratorAdapter,
)
from ...core.capabilities import (
    Capability,
    CapabilityKind,
    CapabilityState,
    TypeSchema,
)
from ...core.task_envelope import MAX_COUNT
from ...workers.manager import WorkerManager
from ...workers.registry import get_worker_config, resolve_worker_type

logger = logging.getLogger(__name__)


def _is_one_shot(worker_type: str) -> bool:
    """Does this worker type take its prompt with the launch command?

    A one-shot worker is launched with the prompt already in place (it
    rides the command line), so it must be started that way. An
    interactive worker is started empty and has the prompt typed into it
    afterwards.
    """
    config = get_worker_config(worker_type)
    return bool(config and config.one_shot)


def _build_worker_tasks(
    count: int,
    repos: list[str],
    *,
    prompt: str,
    timeout: Any,
    task_type: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build the per-worker task specs and prompts."""
    tasks: list[dict[str, Any]] = []
    prompts: list[str] = []
    for i in range(count):
        repo = repos[i % len(repos)] if repos else None
        worker_prompt = f"Working in {repo}. {prompt}" if repo else str(prompt)
        prompts.append(worker_prompt)
        tasks.append(
            {
                "prompt": worker_prompt,
                "timeout": timeout,
                "repo": repo,
                "task_type": task_type,
            }
        )
    return tasks, prompts


async def _spawn_workers(
    worker_manager: WorkerManager,
    worker_type: str,
    count: int,
    prompts: list[str],
    permission_mode: Any,
) -> list[str]:
    """Spawn one-shot or interactive workers, re-raising spawn failures."""
    try:
        if _is_one_shot(worker_type):
            worker_ids = await worker_manager.submit_workers(
                worker_type,
                prompts,
                permission_mode=permission_mode,
            )
        else:
            worker_ids = await worker_manager.spawn_workers(
                worker_type=worker_type,
                count=count,
                permission_mode=permission_mode,
            )
        logger.info(f"Spawned {len(worker_ids)} workers: {', '.join(worker_ids)}")
        return worker_ids
    except Exception as e:  # Worker spawn logs and re-raises so the caller can surface the orchestrator error
        logger.error(f"Failed to spawn workers: {e}")
        raise


async def _execute_batch(
    worker_manager: WorkerManager,
    worker_ids: list[str],
    tasks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run the batch, falling back to partial collection on ValueError."""
    try:
        return await worker_manager.execute_batch(worker_ids, tasks)
    # Batch execution failed — collect any partial results before returning.
    except ValueError as e:
        logger.error(f"Failed to execute tasks: {e}")
        # Partial results may exist
        return await worker_manager.collect_results(worker_ids)


def _aggregate_exit_code(results: dict[str, Any]) -> int | None:
    """Return the first nonzero exit code, or 0 when all workers reported."""
    exit_codes = [
        code
        for code in (getattr(r, "exit_code", None) for r in results.values())
        if code is not None
    ]
    nonzero_exit = next((code for code in exit_codes if code != 0), None)
    if nonzero_exit is not None:
        return nonzero_exit
    if results and len(exit_codes) == len(results):
        return 0
    return None


def _serialize_worker_result(result: Any) -> dict[str, Any]:
    """Return the per-worker result payload exposed by ``execute``."""
    output = result.output
    if output and len(output) > 200:
        output = output[:200] + "..."
    return {
        "status": result.status.value,
        "exit_code": getattr(result, "exit_code", None),
        "output": output,
        "duration": result.duration_seconds,
        "has_output": result.has_output(),
    }


class WorkerOrchestratorAdapter(OrchestratorAdapter):
    """Orchestrator adapter for worker-based task execution.

    Implements the OrchestratorAdapter interface to integrate
    worker execution into Mahavishnu's orchestration layer.

    This adapter enables Mahavishnu to spawn and manage headless AI workers
    (Claude Code) for executing tasks across multiple repositories.

    Args:
        worker_manager: WorkerManager instance for lifecycle management

    Example:
        >>> adapter = WorkerOrchestratorAdapter(worker_manager)
        >>> task = {
        ...     "type": "code_generation",
        ...     "worker_type": "terminal-claude",
        ...     "prompt": "Implement a REST API",
        ...     "count": 3,
        ... }
        >>> result = await adapter.execute(task, ["/path/to/repo"])
    """

    def __init__(
        self, config: Any = None, worker_manager: WorkerManager | None = None
    ) -> None:
        """Initialize worker orchestrator adapter.

        Args:
            config: Mahavishnu settings (used when worker_manager is not provided)
            worker_manager: Optional pre-built WorkerManager instance
        """
        self._config = config
        self._needs_lazy_init = False

        if worker_manager is None and isinstance(config, WorkerManager):
            worker_manager = config

        if worker_manager is not None:
            self.worker_manager = worker_manager
            self._config = None
            return

        if config is None:
            raise ValueError("Either config or worker_manager must be provided")

        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if running_loop and running_loop.is_running():
            self.worker_manager = None
            self._needs_lazy_init = True
            return

        self.worker_manager = asyncio.run(self._build_worker_manager(config))

    async def _build_worker_manager(self, config: Any) -> WorkerManager:
        """Build a worker manager from adapter config."""
        from ...terminal.manager import TerminalManager

        terminal_mgr = await TerminalManager.create(
            config,
            mcp_client=None,  # Session-Buddy integration remains optional
        )
        max_concurrent = getattr(getattr(config, "workers", None), "max_concurrent", 10)

        return WorkerManager(
            terminal_manager=terminal_mgr,
            max_concurrent=max_concurrent,
            session_buddy_client=None,
            # The settings carry ``workers.enabled``, which the capability
            # evaluator reads. Without them the manager evaluates every
            # worker as "workers disabled by config" and refuses to spawn.
            settings=config if hasattr(config, "workers") else None,
        )

    async def _ensure_worker_manager(self) -> WorkerManager:
        """Ensure a worker manager exists, building it lazily if needed."""
        if self.worker_manager is not None:
            return self.worker_manager

        if self._config is None:
            raise RuntimeError("Worker manager configuration is unavailable")

        self.worker_manager = await self._build_worker_manager(self._config)
        self._needs_lazy_init = False
        return self.worker_manager

    @property
    def adapter_type(self) -> AdapterType:
        """Return adapter type enum."""
        return AdapterType.WORKER

    @property
    def name(self) -> str:
        """Return adapter name."""
        return "worker"

    @property
    def capabilities(self) -> AdapterCapabilities:
        """Return adapter capabilities."""
        return AdapterCapabilities(
            can_deploy_flows=False,
            can_monitor_execution=True,
            can_cancel_workflows=True,
            can_sync_state=True,
            supports_batch_execution=True,
            has_cloud_ui=False,
            supports_multi_agent=False,
        )

    @property
    def provides(self) -> list[Capability]:
        """Capabilities this engine exposes to the conductor.

        Surfaces ``engine:terminal-execution`` so the worker-registry-capability-refactor
        conductor (Phase 3a) can route terminal/worker-pool execution here.
        """
        return [
            Capability(
                id="engine:terminal-execution",
                kind=CapabilityKind.ENGINE,
                description="Spawn headless AI workers in terminals and execute prompts",
                io_in=TypeSchema(),
                io_out=TypeSchema(),
                state=CapabilityState.INTERACTIVE,
            ),
        ]

    async def initialize(self) -> None:
        """Initialize the worker adapter."""
        if self.worker_manager is None and self._config is not None:
            await self._ensure_worker_manager()

    async def cleanup(self) -> None:
        """Cleanup worker resources."""

    async def execute(
        self,
        task: dict[str, Any],
        repos: list[str],
    ) -> dict[str, Any]:
        """Execute task using worker pool.

        Spawns workers, distributes tasks across them, and collects results.

        Args:
            task: Task specification with keys:
                - worker_type: Type of worker to spawn ("terminal-claude",
                    "terminal-pax", "terminal-shepherd")
                - prompt: Task prompt for AI workers
                - count: Number of workers to spawn
                - timeout: Task timeout in seconds (default: 300)
                - task_type: Optional task type identifier
            repos: List of repository paths for context

        Returns:
            Execution results with:
                - status: Overall execution status
                - worker_count: Number of workers spawned
                - results: Dictionary mapping worker_id -> result
                - total_duration: Total execution time

        Raises:
            ValueError: If task parameters are invalid
        """
        start_time = time.time()
        worker_manager = await self._ensure_worker_manager()

        # Extract task parameters
        requested_worker_type = task.get("worker_type", "terminal-claude")
        # The count is capped here, at the point where the workers are
        # actually minted, because this is the only place that sees how
        # many workers one dispatch is about to create. The envelope's
        # projection bounds the count it supplies, but this adapter is
        # also reachable directly with a raw task -- and the fallback
        # (``len(repos)``) is derived from a caller-controlled repo list,
        # so an unbounded scope would spawn an unbounded fleet of
        # one-shot agents.
        count = min(task.get("count", len(repos)), MAX_COUNT)
        prompt = task.get("prompt", "")
        timeout = task.get("timeout", 300)
        task_type = task.get("task_type", "general")
        # The envelope's server-derived permission mode. It reaches the
        # agent's command line through the worker factory; without it the
        # registry default applies, and terminal-claude's registry default
        # is "acceptEdits" -- auto-accept file edits.
        permission_mode = task.get("permission_mode")
        worker_type = resolve_worker_type(
            requested_worker_type, task_type=task_type, prompt=prompt
        )

        # Validate parameters
        if not prompt:
            raise ValueError("Task must include 'prompt' field")

        if count < 1:
            raise ValueError("Worker count must be at least 1")

        logger.info(
            f"Executing {task_type} task with {count} {worker_type} workers "
            f"across {len(repos)} repos"
        )

        # Build the per-worker task specs FIRST. A one-shot worker receives
        # its prompt with the launch command (it rides the command line),
        # so the prompt has to be known before the worker starts.
        tasks, prompts = _build_worker_tasks(
            count,
            repos,
            prompt=prompt,
            timeout=timeout,
            task_type=task_type,
        )
        worker_ids = await _spawn_workers(
            worker_manager, worker_type, count, prompts, permission_mode
        )
        results = await _execute_batch(worker_manager, worker_ids, tasks)

        # Aggregate results
        total_duration = time.time() - start_time
        successful = sum(1 for r in results.values() if r.is_success())
        failed = len(results) - successful
        aggregate_exit_code = _aggregate_exit_code(results)

        logger.info(
            f"Task execution complete: {successful} successful, {failed} failed, "
            f"{total_duration:.2f}s total"
        )

        return {
            "status": "completed" if failed == 0 else "partial",
            "worker_count": len(worker_ids),
            "requested_worker_type": requested_worker_type,
            "resolved_worker_type": worker_type,
            "permission_mode": permission_mode,
            "successful": successful,
            "failed": failed,
            "exit_code": aggregate_exit_code,
            "total_duration": total_duration,
            "results": {
                wid: _serialize_worker_result(result) for wid, result in results.items()
            },
        }

    async def get_health(self) -> dict[str, Any]:
        """Get worker system health.

        Returns:
            Health status with:
                - status: Overall health status ("healthy", "degraded", "unhealthy")
                - workers_active: Number of active workers
                - max_concurrent: Maximum concurrent workers
                - details: Additional health details
        """
        worker_manager = await self._ensure_worker_manager()
        health = await worker_manager.health_check()

        # Map to orchestrator adapter format
        workers_active = health.get("workers_active", 0)
        max_concurrent = health.get("max_concurrent", 10)

        status = (
            "healthy"
            if workers_active == 0 or workers_active < max_concurrent
            else "degraded"
        )

        return {
            "status": status,
            "adapter_type": "worker",
            "workers_active": workers_active,
            "max_concurrent": max_concurrent,
            "details": health,
        }


# =============================================================================
# Entry Point for Hybrid Adapter Registry
# =============================================================================


def worker_adapter_entries() -> list[AdapterMetadata]:
    """Entry point for Worker adapter registration.

    This function is called by Oneiric's plugin discovery
    (``oneiric.adapters`` entry-point group) to register the Worker
    adapter. The returned ``AdapterMetadata`` instances are consumed by
    ``oneiric.plugins._normalize_candidates`` and turned into
    ``Candidate`` records on the resolver.
    """
    return [
        AdapterMetadata(
            category="orchestration",
            provider="worker",
            factory="mahavishnu.adapters.orchestration.worker.WorkerOrchestratorAdapter",
            description="Worker-based task execution for AI workers",
            capabilities=[
                "task_execution",
                "worker_pool",
                "parallel_execution",
                "terminal_workers",
            ],
            priority=75,
        )
    ]


__all__ = ["WorkerOrchestratorAdapter", "worker_adapter_entries"]
