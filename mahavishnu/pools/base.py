"""Base pool abstraction for all pool types."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from mahavishnu.core.status import PoolStatus


@dataclass
class PoolConfig:
    """Base configuration for all pool types.

    Attributes:
        name: Human-readable pool name
        pool_type: Type identifier ("mahavishnu", "session-buddy", "runpod")
        min_workers: Minimum number of workers (default: 1)
        max_workers: Maximum number of workers (default: 10)
        worker_type: Type of workers to spawn (default: "terminal-shepherd")
            — the post-2026-09-24 default for the isolated substrate.
            See ``docs/decisions/2026-09-24-legacy-worker-deprecation.md``.
            The accepted set is
            ``mahavishnu.workers.registry.pool_capable_worker_types()``:
            every SHELL-runtime worker (``terminal-claude``,
            ``terminal-pax``), plus ``terminal-shepherd``.
            The retired backends are ``apple-container``,
            ``e2b-sandbox`` and ``container-executor`` — their modules
            are deleted, so they are not in the set.
        auto_scale: Enable automatic scaling (default: False)
        memory_enabled: Enable memory aggregation (default: True)
        writable_root: Default filesystem path the ShepherdBackendWorker
            may write to. When None, ``MahavishnuPool.__init__`` falls
            back to a sensible default under
            ``~/.local/state/mahavishnu/worktrees/<pool_name>/workspace``
            (matches the worktree preference in AGENTS.md). Operators
            running ephemeral / serverless workers can set this to a
            ``/tmp/...`` path; the value must be a single filesystem
            path (the ShepherdBackendWorker only accepts one
            ``writable_root`` today).
    """

    name: str
    pool_type: str
    min_workers: int = 1
    max_workers: int = 10
    worker_type: str = "terminal-shepherd"
    auto_scale: bool = False
    memory_enabled: bool = True
    writable_root: str | None = None

    # Additional pool-specific configuration
    extra_config: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        """Get extra configuration value.

        Args:
            key: Configuration key
            default: Default value if key not found

        Returns:
            Configuration value or default
        """
        return self.extra_config.get(key, default)


@dataclass
class PoolMetrics:
    """Real-time pool metrics.

    Attributes:
        pool_id: Unique pool identifier
        status: Current pool status
        active_workers: Number of currently active workers
        total_workers: Total number of workers in pool
        tasks_completed: Total tasks completed by pool
        tasks_failed: Total tasks failed by pool
        avg_task_duration: Average task duration in seconds
        memory_usage_mb: Memory usage in MB
        wait_time_estimate: Optional M/M/c predicted wait time in
            seconds. Set by the :class:`~mahavishnu.pools.queueing.scorer.QueueingScorer`
            when queueing is enabled for the pool (Tier 1 Phase 2,
            REQ-002). ``None`` when the scorer is in warmup or
            queueing is disabled.
        queueing_model: Optional reference to the fitted
            :class:`~mahavishnu.pools.queueing.mmc.MmcQueue` for
            the pool. ``None`` when no model has been fit yet.
    """

    pool_id: str
    status: PoolStatus
    active_workers: int
    total_workers: int
    tasks_completed: int = 0
    tasks_failed: int = 0
    avg_task_duration: float = 0.0
    memory_usage_mb: float = 0.0
    # Tier 1 Phase 2 fields (REQ-002, REQ-003):
    wait_time_estimate: float | None = None
    queueing_model: object | None = None  # MmcQueue | None; avoid runtime import cycle


class BasePool(ABC):
    """Abstract base class for all pool types.

    All pools must implement:
    - Pool lifecycle (start, stop, scale)
    - Task execution (execute_task, execute_batch)
    - Health monitoring (health_check, get_metrics)
    - Memory aggregation (collect_memory)

    Example:
        ```python
        class MyPool(BasePool):
            async def start(self) -> str:
                # Initialize pool
                return self.pool_id

            async def execute_task(self, task: dict) -> dict:
                # Execute task on pool
                return {"status": "completed", "output": "..."}
        ```
    """

    def __init__(self, config: PoolConfig, pool_id: str | None = None):
        """Initialize pool.

        Args:
            config: Pool configuration
            pool_id: Optional pool ID (auto-generated if not provided)
        """
        self.config = config
        self.pool_id = pool_id or f"{config.pool_type}_{id(self)}"
        self._status = PoolStatus.PENDING
        self._workers: dict[str, Any] = {}

    @property
    def supports_working_directory(self) -> bool:
        """Whether this pool can start a task in a specific directory.

        A task carrying ``task["cwd"]`` names the directory its worker
        session must start in. A pool whose workers are already running
        somewhere else cannot honour that: the session exists, and it
        exists where it was launched. Worktree isolation depends on the
        worker actually running inside the worktree — a pool that
        ignores the directory protects nothing, and the caller cannot
        tell that it ignored it.

        Routing uses this to keep a task that names a directory away
        from pools that cannot honour it, instead of handing the task
        over and finding out afterwards.

        The default is ``False``: a pool must opt in by saying it can.
        """
        return False

    @abstractmethod
    async def start(self) -> str:
        """Initialize pool and spawn initial workers.

        Returns:
            pool_id: Unique pool identifier
        """

    @abstractmethod
    async def execute_task(self, task: dict[str, Any]) -> dict[str, Any]:
        """Execute task on pool (auto-selects worker).

        Args:
            task: Task specification with pool-specific parameters
                Common fields: prompt, timeout, command, etc.

        Returns:
            Execution result with keys:
                - pool_id: Pool identifier
                - worker_id: Worker that executed the task
                - status: Execution status ("completed", "failed", "timeout")
                - output: Task output (if successful)
                - error: Error message (if failed)
                - duration: Execution duration in seconds
        """

    @abstractmethod
    async def execute_batch(
        self, tasks: list[dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """Execute multiple tasks concurrently.

        Args:
            tasks: List of task specifications

        Returns:
            Dictionary mapping task_id -> execution result
        """

    @abstractmethod
    async def scale(self, target_worker_count: int) -> None:
        """Scale pool to target worker count.

        Args:
            target_worker_count: Desired number of workers

        Raises:
            ValueError: If target outside [min_workers, max_workers]
            NotImplementedError: If pool doesn't support scaling
        """

    @abstractmethod
    async def health_check(self) -> dict[str, Any]:
        """Check pool health and worker status.

        Returns:
            Health status dictionary:
                - pool_id: Pool identifier
                - pool_type: Type of pool
                - status: "healthy", "degraded", or "unhealthy"
                - workers_active: Number of active workers
                - worker_health: Detailed worker health info (optional)
        """

    @abstractmethod
    async def get_metrics(self) -> PoolMetrics:
        """Get real-time pool metrics.

        Returns:
            PoolMetrics with current statistics
        """

    @abstractmethod
    async def collect_memory(self) -> list[dict[str, Any]]:
        """Collect worker results and pool context.

        Returns:
            List of memory dictionaries for Session-Buddy storage.
            Each memory dict should have:
                - content: Text content to store
                - metadata: Dict with metadata including:
                    - type: "pool_worker_execution"
                    - pool_id: Pool identifier
                    - pool_type: Type of pool
                    - worker_id: Worker identifier
                    - status: Execution status
                    - timestamp: Execution timestamp
        """

    @abstractmethod
    async def stop(self) -> None:
        """Gracefully shutdown pool and all workers."""

    async def status(self) -> PoolStatus:
        """Get current pool status.

        Returns:
            Current PoolStatus
        """
        return self._status

    def dispatch_states(self) -> dict[str, dict[str, Any]]:
        """Return per-dispatch state snapshots, keyed by dispatch id.

        Pools that own dispatch records (``MahavishnuPool``) override this
        so ``aggregate_results`` can surface each dispatch's state and
        enforce settled-is-final. Pools without dispatch records return an
        empty mapping.
        """
        return {}
