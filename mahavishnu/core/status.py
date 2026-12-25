"""Consolidated status enums for Mahavishnu.

This module provides a unified set of status enums to eliminate
duplication and ensure consistent state management across the codebase.

Design Principles:
- Single source of truth for common states
- Consistent naming conventions across domains
- String-based enums for database/API compatibility
- Clear state transition semantics

Migration Guide:
- Replace local status enums with imports from this module
- Use domain-specific enums (TaskStatus, WorkflowStatus, etc.)
- Values are unchanged for backward compatibility

Issue: MHV-008 - Status Enum Consolidation
"""

from enum import StrEnum
from typing import Literal, cast

# =============================================================================
# TASK STATUS FAMILY
# =============================================================================


class TaskStatus(StrEnum):
    """Task lifecycle status.

    Standard lifecycle for discrete work items that can be
    created, worked on, and brought to completion.

    Used by: task_store, dependency_manager
    """

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BLOCKED = "blocked"


class IssueStatus(StrEnum):
    """Issue tracking status.

    Status for tracking issues across repositories.
    Extends task status with resolution states.
    """

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    RESOLVED = "resolved"
    CLOSED = "closed"


class TodoStatus(StrEnum):
    """Todo item status.

    Status for tracking todo items within tasks or issues.
    """

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class CoordinationStatus(StrEnum):
    """Multi-repo coordination status.

    Status for cross-repository coordination operations.
    """

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"


class MigrationStatus(StrEnum):
    """Migration status.

    Status for database and schema migrations.
    """

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"


class WorkerStatus(StrEnum):
    """Worker execution status.

    Status for worker instances in pools.
    """

    PENDING = "pending"
    STARTING = "starting"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    DEGRADED = "degraded"


# =============================================================================
# WORKFLOW STATUS FAMILY
# =============================================================================


class WorkflowStatus(StrEnum):
    """Multi-step workflow status.

    Status for coordinating multiple tasks across repositories.
    """

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


class ExecutionStatus(StrEnum):
    """Execution outcome status.

    Lightweight status for recording execution results.
    """

    SUCCESS = "success"
    FAILURE = "failure"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"


# =============================================================================
# EXECUTION LIFECYCLE (consolidated, Phase 3 task 5)
# =============================================================================


class ExecutionLifecycle(StrEnum):
    """One execution lifecycle vocabulary.

    Carries the union of :class:`WorkflowStatus`, :class:`WorkerStatus`,
    :class:`ExecutionStatus`, :class:`mahavishnu.core.progress_tracker.ProgressState`
    and :class:`mahavishnu.core.repositories.runs.RunStatus`, plus the
    worker-only ``INPUT_REQUIRED`` and ``BLOCKED`` states.

    The workflow store's exact-string vocabulary is :data:`STORE_STATUSES`.
    ``SUCCESS``, ``FAILURE`` and ``PARTIAL`` are outcome-trail vocabulary
    whose persistence mapping is owned by Phase 4 task 4's mapping table.
    Terminal states in :data:`TERMINAL_EXECUTION_STATES` are absorbing.
    """

    PENDING = "pending"
    STARTING = "starting"
    RUNNING = "running"
    DEGRADED = "degraded"
    INPUT_REQUIRED = "input_required"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    SUCCESS = "success"
    FAILURE = "failure"
    PARTIAL = "partial"


# The four surviving store strings: filters match these by exact string
# equality, so a record written as "completed" is never matched by "success".
STORE_STATUSES: tuple[ExecutionLifecycle, ...] = (
    ExecutionLifecycle.PENDING,
    ExecutionLifecycle.RUNNING,
    ExecutionLifecycle.COMPLETED,
    ExecutionLifecycle.FAILED,
)

# Outcome-trail vocabulary; Phase 4 task 4 owns its mapping to the store and
# outcome formats.
OUTCOME_TRAIL_STATUSES: frozenset[ExecutionLifecycle] = frozenset(
    {
        ExecutionLifecycle.SUCCESS,
        ExecutionLifecycle.FAILURE,
        ExecutionLifecycle.PARTIAL,
    }
)

# Terminal states are absorbing: no outbound edge in EXECUTION_TRANSITIONS.
TERMINAL_EXECUTION_STATES: frozenset[ExecutionLifecycle] = frozenset(
    {
        ExecutionLifecycle.COMPLETED,
        ExecutionLifecycle.FAILED,
        ExecutionLifecycle.TIMEOUT,
        ExecutionLifecycle.CANCELLED,
        ExecutionLifecycle.SUCCESS,
        ExecutionLifecycle.FAILURE,
        ExecutionLifecycle.PARTIAL,
    }
)

EXECUTION_TRANSITIONS: dict[ExecutionLifecycle, frozenset[ExecutionLifecycle]] = {
    ExecutionLifecycle.PENDING: frozenset(
        {
            ExecutionLifecycle.STARTING,
            ExecutionLifecycle.RUNNING,
            ExecutionLifecycle.INPUT_REQUIRED,
            ExecutionLifecycle.BLOCKED,
            ExecutionLifecycle.COMPLETED,
            ExecutionLifecycle.FAILED,
            ExecutionLifecycle.TIMEOUT,
            ExecutionLifecycle.CANCELLED,
        }
    ),
    ExecutionLifecycle.STARTING: frozenset(
        {
            ExecutionLifecycle.RUNNING,
            ExecutionLifecycle.DEGRADED,
            ExecutionLifecycle.INPUT_REQUIRED,
            ExecutionLifecycle.BLOCKED,
            ExecutionLifecycle.COMPLETED,
            ExecutionLifecycle.FAILED,
            ExecutionLifecycle.TIMEOUT,
            ExecutionLifecycle.CANCELLED,
        }
    ),
    ExecutionLifecycle.RUNNING: frozenset(
        {
            ExecutionLifecycle.DEGRADED,
            ExecutionLifecycle.INPUT_REQUIRED,
            ExecutionLifecycle.BLOCKED,
            ExecutionLifecycle.COMPLETED,
            ExecutionLifecycle.FAILED,
            ExecutionLifecycle.TIMEOUT,
            ExecutionLifecycle.CANCELLED,
        }
    ),
    ExecutionLifecycle.DEGRADED: frozenset(
        {
            ExecutionLifecycle.RUNNING,
            ExecutionLifecycle.INPUT_REQUIRED,
            ExecutionLifecycle.BLOCKED,
            ExecutionLifecycle.COMPLETED,
            ExecutionLifecycle.FAILED,
            ExecutionLifecycle.TIMEOUT,
            ExecutionLifecycle.CANCELLED,
        }
    ),
    ExecutionLifecycle.INPUT_REQUIRED: frozenset(
        {
            ExecutionLifecycle.RUNNING,
            ExecutionLifecycle.BLOCKED,
            ExecutionLifecycle.COMPLETED,
            ExecutionLifecycle.FAILED,
            ExecutionLifecycle.TIMEOUT,
            ExecutionLifecycle.CANCELLED,
        }
    ),
    ExecutionLifecycle.BLOCKED: frozenset(
        {
            ExecutionLifecycle.RUNNING,
            ExecutionLifecycle.INPUT_REQUIRED,
            ExecutionLifecycle.COMPLETED,
            ExecutionLifecycle.FAILED,
            ExecutionLifecycle.TIMEOUT,
            ExecutionLifecycle.CANCELLED,
        }
    ),
    ExecutionLifecycle.COMPLETED: frozenset(),
    ExecutionLifecycle.FAILED: frozenset(),
    ExecutionLifecycle.TIMEOUT: frozenset(),
    ExecutionLifecycle.CANCELLED: frozenset(),
    ExecutionLifecycle.SUCCESS: frozenset(),
    ExecutionLifecycle.FAILURE: frozenset(),
    ExecutionLifecycle.PARTIAL: frozenset(),
}


def is_terminal(state: ExecutionLifecycle) -> bool:
    """Return whether ``state`` is a terminal execution state."""
    return state in TERMINAL_EXECUTION_STATES


def can_transition(current: ExecutionLifecycle, target: ExecutionLifecycle) -> bool:
    """Return whether ``current -> target`` is a legal lifecycle edge."""
    if current in TERMINAL_EXECUTION_STATES:
        return False
    return target in EXECUTION_TRANSITIONS.get(current, frozenset())


# =============================================================================
# TERMINAL-STATE VOCABULARY MAP (Phase 4 task 4)
# =============================================================================
#
# The MCP surface used to speak three terminal-state vocabularies for one
# workflow: the workflow store's ``completed``/``partial``/``failed``, the
# persisted ``WorkflowOutcome.status`` ``succeeded``/``failed``/``cancelled``,
# and ``WorkflowStatus``.  This is the one mapping table for all three.
# ``ExecutionLifecycle`` (the canonical vocabulary) is the key; every surface
# value is derived from it and every historical alias resolves into it.

#: The canonical terminal-state strings, as serialized on the wire.
TerminalState = Literal[
    "completed",
    "partial",
    "failed",
    "cancelled",
    "timeout",
]

#: The legacy aliases each surface vocabulary used for a canonical state.
TERMINAL_STATE_ALIASES: dict[str, ExecutionLifecycle] = {
    "completed": ExecutionLifecycle.COMPLETED,
    "succeeded": ExecutionLifecycle.COMPLETED,
    "success": ExecutionLifecycle.COMPLETED,
    "partial": ExecutionLifecycle.PARTIAL,
    "failed": ExecutionLifecycle.FAILED,
    "failure": ExecutionLifecycle.FAILED,
    "error": ExecutionLifecycle.FAILED,
    "cancelled": ExecutionLifecycle.CANCELLED,
    "canceled": ExecutionLifecycle.CANCELLED,
    "timeout": ExecutionLifecycle.TIMEOUT,
    "timed_out": ExecutionLifecycle.TIMEOUT,
}

#: canonical terminal state -> the value each speaking surface uses.
#: ``partial`` stays ``partial`` on the store and outcome surfaces and is
#: mapped to ``completed`` on the legacy ``WorkflowStatus`` enum, which has
#: no partial member (a partial run is a finished run with failures, never
#: cancelled).
TERMINAL_STATE_MAP: dict[ExecutionLifecycle, dict[str, str]] = {
    ExecutionLifecycle.COMPLETED: {
        "store": "completed",
        "outcome": "completed",
        "workflow": WorkflowStatus.COMPLETED.value,
    },
    ExecutionLifecycle.PARTIAL: {
        "store": "partial",
        "outcome": "partial",
        "workflow": WorkflowStatus.COMPLETED.value,
    },
    ExecutionLifecycle.FAILED: {
        "store": "failed",
        "outcome": "failed",
        "workflow": WorkflowStatus.FAILED.value,
    },
    ExecutionLifecycle.CANCELLED: {
        "store": "cancelled",
        "outcome": "cancelled",
        "workflow": WorkflowStatus.CANCELLED.value,
    },
    ExecutionLifecycle.TIMEOUT: {
        "store": "timeout",
        "outcome": "timeout",
        "workflow": WorkflowStatus.TIMEOUT.value,
    },
}


def canonical_terminal_state(value: str | ExecutionLifecycle) -> ExecutionLifecycle:
    """Resolve any terminal-state vocabulary string into the canonical state.

    Raises ``ValueError`` for a non-terminal or unknown value: a state that
    is not terminal has no terminal-state mapping.
    """
    if isinstance(value, ExecutionLifecycle):
        state = value
    else:
        state = TERMINAL_STATE_ALIASES.get(str(value).strip().lower())
        if state is None:
            raise ValueError(f"unknown terminal state: {value!r}")
    if state not in TERMINAL_STATE_MAP:
        raise ValueError(f"not a terminal execution state: {state.value!r}")
    return state


def terminal_state_value(value: str | ExecutionLifecycle) -> TerminalState:
    """Return the canonical wire string for a terminal state."""
    return cast("TerminalState", canonical_terminal_state(value).value)


def store_status_for(value: str | ExecutionLifecycle) -> str:
    """The workflow-state store status for a terminal state."""
    return TERMINAL_STATE_MAP[canonical_terminal_state(value)]["store"]


def outcome_status_for(value: str | ExecutionLifecycle) -> str:
    """The persisted ``WorkflowOutcome.status`` value for a terminal state.

    ``partial`` stays ``partial`` -- it is no longer corrupted into
    ``cancelled``.
    """
    return TERMINAL_STATE_MAP[canonical_terminal_state(value)]["outcome"]


def workflow_status_for(value: str | ExecutionLifecycle) -> WorkflowStatus:
    """The legacy ``WorkflowStatus`` member for a terminal state."""
    return WorkflowStatus(
        TERMINAL_STATE_MAP[canonical_terminal_state(value)]["workflow"]
    )


class PlanStatus(StrEnum):
    """Plan/roadmap status.

    Status for planning and roadmap management.
    """

    DRAFT = "draft"
    ACTIVE = "active"
    ON_HOLD = "on_hold"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


# =============================================================================
# RESOURCE STATUS FAMILY
# =============================================================================


class PoolStatus(StrEnum):
    """Pool resource status.

    Status for worker pool lifecycle management.
    """

    PENDING = "pending"
    INITIALIZING = "initializing"
    RUNNING = "running"
    SCALING = "scaling"
    DEGRADED = "degraded"
    STOPPED = "stopped"
    FAILED = "failed"


class DeploymentStatus(StrEnum):
    """Deployment status.

    Status for deployment lifecycle management.
    """

    PENDING = "pending"
    DEPLOYING = "deploying"
    ACTIVE = "active"
    INACTIVE = "inactive"
    FAILED = "failed"
    ROLLING_BACK = "rolling_back"


class DatabaseStatus(StrEnum):
    """Database connection status.

    Status for database connection lifecycle.
    """

    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    ERROR = "error"


# =============================================================================
# HEALTH STATUS FAMILY
# =============================================================================


class HealthStatus(StrEnum):
    """Health check status.

    Status for health assessments.
    """

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"


class ReadinessStatus(StrEnum):
    """Production readiness status.

    Status for production readiness gate evaluations.
    """

    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"


class DependencyStatus(StrEnum):
    """Dependency satisfaction status.

    Status for tracking whether dependencies are met.
    """

    SATISFIED = "satisfied"
    UNSATISFIED = "unsatisfied"
    UNKNOWN = "unknown"
    DEPRECATED = "deprecated"
    PENDING = "pending"
    FAILED = "failed"
    CANCELLED = "cancelled"


# =============================================================================
# SPECIALIZED STATUS
# =============================================================================


class DeadLetterStatus(StrEnum):
    """Dead letter queue item status.

    Status for items in the dead letter queue.
    """

    PENDING = "pending"
    RETRYING = "retrying"
    EXHAUSTED = "exhausted"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class BlockingStatus(StrEnum):
    """Cross-repo blocker status.

    Status for blockers affecting multiple repositories.
    """

    ACTIVE = "active"
    RESOLVED = "resolved"
    ESCALATED = "escalated"


class SyncStatus(StrEnum):
    """Configuration sync status.

    Status for tracking configuration synchronization.
    """

    PENDING = "pending"
    APPROVED = "approved"
    SYNCED = "synced"
    FAILED = "failed"


class OnboardingStatus(StrEnum):
    """Repository onboarding status.

    Status for tracking repository setup progress.
    """

    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    SKIPPED = "skipped"


# =============================================================================
# CONVENIENCE EXPORTS
# =============================================================================

__all__ = [
    "TERMINAL_STATE_ALIASES",
    "TERMINAL_STATE_MAP",
    "BlockingStatus",
    "CoordinationStatus",
    "DatabaseStatus",
    "DeadLetterStatus",
    "DependencyStatus",
    "DeploymentStatus",
    "ExecutionLifecycle",
    "ExecutionStatus",
    "HealthStatus",
    "IssueStatus",
    "MigrationStatus",
    "OnboardingStatus",
    "PlanStatus",
    "PoolStatus",
    "ReadinessStatus",
    "SyncStatus",
    "TaskStatus",
    "TerminalState",
    "TodoStatus",
    "WorkerStatus",
    "WorkflowStatus",
    "canonical_terminal_state",
    "outcome_status_for",
    "store_status_for",
    "terminal_state_value",
    "workflow_status_for",
]
