"""CLI module for Mahavishnu orchestrator."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from pathlib import Path
from typing import Any, NoReturn
import uuid

import typer

# Import outbound A2A client CLI
from .cli.a2a_cli import add_a2a_commands

# Import backup and recovery CLI
from .cli.backup_cli import add_backup_commands
from .cli.base import MahavishnuCLI

# Import configuration validation CLI
from .cli.config_validator import (
    add_config_inventory_commands,
    add_config_validation_commands,
)

# Import coordination CLI
from .cli.coordination_cli import add_coordination_commands, add_repo_commands

# Import docs audit CLI
from .cli.docs_cli import add_docs_commands

# Import ecosystem management CLI
from .cli.ecosystem_cli import add_ecosystem_commands

# Import model-evaluation CLI
from .cli.eval_cli import add_eval_commands

# Import events CLI
from .cli.events import add_events_commands

# Import code indexing CLI
from .cli.index_cli import add_index_commands

# Import content ingestion CLI
from .cli.ingestion_cli import add_ingestion_commands

# Import MCP registry CLI group
from .cli.mcp_cli import mcp_app

# Import metrics CLI
from .cli.metrics_cli import add_metrics_commands

# Import monitoring CLI
from .cli.monitoring_cli import add_monitoring_commands

# Import fleet Pax profile CLI
from .cli.pax_cli import add_pax_commands

# Import precommitment CLI (Spec #2)
from .cli.precommit_cli import precommit_app as precommit_app_obj

# Import production readiness CLI
from .cli.production_cli import add_production_commands

# Import quality evaluation CLI
from .cli.quality_cli import add_quality_commands

# Import rollback CLI (audit H8: SLOs/rollback for Plan 1 + Plan 5)
from .cli.rollback_cli import add_rollback_commands

# Import adaptive routing CLI
from .cli.routing_cli import add_routing_commands

# Import scaffold CLI
from .cli.scaffold_cli import app as scaffold_app

# Import settle CLI (wires orphan sync wrappers from mahavishnu/settle/)
from .cli.settle_cli import add_settle_commands

# Import SOP evolution CLI (Spec #7)
from .cli.sop_cli import add_sop_commands

# Import team CLI
from .cli.team_cli import add_team_commands

# Import worktree management CLI
from .cli.worktree_cli import worktree_app
from .core.app import MahavishnuApp
from .core.async_patterns import run_sync
from .core.errors import MahavishnuError
from .core.health import HealthResponse, HealthStatus, ReadyResponse
from .core.metrics_schema import TaskType
from .core.resilience import (
    DEFAULT_HEAL_MAX_DLQ_TASKS,
    DEFAULT_HEAL_MAX_WORKFLOWS,
)
from .core.subscription_auth import MultiAuthHandler
from .core.task_envelope import TaskControlParams, TaskEnvelope, TaskParams

# Import worker capability diagnostics (Task 10)
from .workers.capabilities import (
    WorkerCapabilityReport,
    WorkerCapabilityState,
    evaluate_worker_capabilities,
)
from .workers.registry import (
    ACP_WORKER_TYPES,
    WORKER_REGISTRY,
    RuntimeKind,
    WorkerCategory,
    pool_capable_worker_types,
)

# Import comprehensive help system
# NOTE: help_cli uses Click which is incompatible with Typer's add_typer()
# from .cli.help_cli import help_group

app = MahavishnuCLI(name="mahavishnu")
# click's CliRunner reads ``app.name`` and ``app.main`` directly. typer
# (via the OneiricCLIBase subclass) exposes the program name as
# ``app.info.name`` and dispatches via ``__call__``. Bridge those so
# the click test runner can dispatch the typer app — without this,
# every test that does ``runner.invoke(cli_module.app, ...)`` fails
# with ``AttributeError: 'MahavishnuCLI' object has no attribute 'name'``.
app.name = app.info.name  # ty: ignore[missing-attribute]
app.main = app.__call__  # ty: ignore[missing-attribute]
DEFAULT_MCP_HOST = "127.0.0.1"
DEFAULT_MCP_PORT = 8680
logger = logging.getLogger(__name__)


def _resolve_crow_mcp_client(config: Any) -> Any:
    """Build a crow MCP client when ``terminal.crow_enabled`` is true.

    Returns ``None`` when crow is disabled so the terminal factory falls
    through to the mock adapter (the documented default behavior). When
    crow is enabled, constructs a client pointing at the bundled
    ``bodai-crow`` HTTP server using ``terminal.crow_http_host`` /
    ``terminal.crow_http_port`` (or the ``MAHAVISHNU_CROW_HTTP_HOST`` /
    ``MAHAVISHNU_CROW_HTTP_PORT`` env overrides).

    Symmetric across both ``TerminalManager.create(...)`` call sites
    in this module. See ``docs/followups/2026-06-29-crow-mcp-client-wiring.md``.
    """
    terminal_config = getattr(config, "terminal", None)
    if terminal_config is None:
        return None
    if not getattr(terminal_config, "crow_enabled", False):
        return None
    from .mcp.crow_server import create_crow_mcp_client

    return create_crow_mcp_client(
        host=getattr(terminal_config, "crow_http_host", None),
        port=getattr(terminal_config, "crow_http_port", None),
    )


# Add worktree sub-app
app.add_typer(worktree_app, name="worktree")

# Add configuration validation command
add_config_validation_commands(app)

# Add config inventory commands (list-agents, list-skills, list-mcp-servers, sync, rollback)
add_config_inventory_commands(app)

# Add docs audit commands (docs audit)
add_docs_commands(app)

# Add settle run introspection commands (settle status, settle start)
add_settle_commands(app)

# Add quality evaluation commands (quality check, quality report)
add_quality_commands(app)

# Add comprehensive help system - DISABLED due to Click/Typer incompatibility
# app.add_typer(help_group, name="help")


# ── Workflow sub-app (canonical CLI pathways for top workflows) ──────────

workflows_app = typer.Typer(help="Canonical orchestration workflow commands")
app.add_typer(workflows_app, name="workflow")


@workflows_app.command("sweep")
def workflow_sweep(
    tag: str = typer.Option(..., "--tag", "-t", help="Tag to filter repositories"),
    adapter: str = typer.Option(
        "prefect", "--adapter", "-a", help="Orchestrator adapter"
    ),
):
    """Run an AI code sweep across repositories matching a tag."""
    result = run_sync(_async_sweep(tag, adapter))
    typer.echo(f"Sweep completed with result: {result}")


@workflows_app.command("quality-check")
def workflow_quality_check(
    tag: str = typer.Option(..., "--tag", "-t", help="Tag to filter repositories"),
    adapter: str = typer.Option(
        "prefect", "--adapter", "-a", help="Orchestrator adapter"
    ),
    repos: list[str] | None = typer.Option(
        None, "--repo", "-r", help="Explicit repo list (overrides tag)"
    ),
):
    """Run quality assurance evaluation across repositories."""
    result = run_sync(
        _async_trigger_workflow(
            task_type="quality_check",
            adapter=adapter,
            tag=tag,
            repos=repos,
        )
    )
    typer.echo(f"Quality check completed: {result}")


@workflows_app.command("heal")
def workflow_heal(
    max_workflows: int = typer.Option(
        DEFAULT_HEAL_MAX_WORKFLOWS,
        "--max-workflows",
        min=0,
        help="Maximum eligible failed workflows to heal in this pass",
    ),
    max_dlq_tasks: int = typer.Option(
        DEFAULT_HEAL_MAX_DLQ_TASKS,
        "--max-dlq-tasks",
        min=0,
        help="Maximum eligible pending dead-letter tasks to retry",
    ),
    max_seconds: float | None = typer.Option(
        None,
        "--max-seconds",
        min=0.0,
        help=(
            "Wall-clock budget in seconds for this heal pass "
            "(default: no limit; a single adapter run usually takes minutes)"
        ),
    ),
):
    """Heal failed workflows and drain pending dead-letter queue tasks.

    Prints the human-readable summary to stderr and the structured result
    as JSON to stdout, so callers can parse stdout like sibling commands.
    """
    result = run_sync(
        _async_heal_workflows(
            max_workflows=max_workflows,
            max_dlq_tasks=max_dlq_tasks,
            max_seconds=max_seconds,
        )
    )
    typer.echo(json.dumps(result, indent=2, default=str))


@workflows_app.command("dlq-requeue")
def workflow_dlq_requeue(
    task_id: str = typer.Argument(..., help="Dead-letter task ID to requeue"),
    reset_retries: bool = typer.Option(
        True,
        "--reset-retries/--keep-retries",
        help="Reset the retry counter so the task gets another attempt",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Release a live RETRYING claim held by another healer",
    ),
):
    """Requeue an exhausted or stuck dead-letter task for another heal attempt.

    Operator escape hatch for an EXHAUSTED DLQ task (or a RETRYING claim
    whose healer died). Prints the structured result as JSON on stdout and
    exits non-zero when the task cannot be requeued.
    """
    result = run_sync(
        _async_requeue_dlq_task(task_id, reset_retries=reset_retries, force=force)
    )
    typer.echo(json.dumps(result, indent=2, default=str))
    if not result.get("success"):
        raise typer.Exit(code=1)


@workflows_app.command("fix")
def workflow_fix(
    pool_id: str = typer.Option(..., "--pool", "-p", help="Worker pool ID to use"),
    issue_id: str = typer.Option(
        ..., "--issue", "-i", help="Coordination issue ID to fix"
    ),
    description: str = typer.Option(
        "", "--desc", "-d", help="Issue description for the AI worker"
    ),
    files: list[str] | None = typer.Option(
        None, "--file", "-f", help="Files to include in context"
    ),
):
    """Execute a fix via worker pool with quality gate validation."""
    result = run_sync(
        _async_fix_orchestrate(
            pool_id=pool_id,
            issue_id=issue_id,
            description=description,
            files=files or [],
        )
    )
    typer.echo(json.dumps(result, indent=2, default=str))


@workflows_app.command("review")
def workflow_review(
    scope: str = typer.Option(
        "critical",
        "--scope",
        "-s",
        help="Review scope: critical, security, performance, quality, all",
    ),
    auto_fix: bool = typer.Option(
        False, "--fix", help="Auto-fix safe, deterministic issues"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Preview findings without applying fixes"
    ),
):
    """Run automated code review with optional auto-fix."""
    result = run_sync(_async_review_and_fix(scope, auto_fix, dry_run))
    typer.echo(json.dumps(result, indent=2, default=str))


@workflows_app.command("prefect-list-deployments")
def workflow_prefect_list_deployments(
    flow_name: str | None = typer.Option(
        None, "--flow", "-f", help="Filter by flow name"
    ),
    tags: list[str] | None = typer.Option(
        None, "--tag", "-t", help="Filter by tags (ALL must match)"
    ),
    limit: int = typer.Option(
        100, "--limit", "-n", help="Maximum deployments to return"
    ),
    offset: int = typer.Option(0, "--offset", help="Number of deployments to skip"),
):
    """List Prefect deployments with optional filters via PrefectAdapter.

    Examples:
        mahavishnu workflow prefect-list-deployments
        mahavishnu workflow prefect-list-deployments --flow my-etl-flow
        mahavishnu workflow prefect-list-deployments --tag production --limit 10
    """
    result = run_sync(_async_prefect_list_deployments(flow_name, tags, limit, offset))
    typer.echo(json.dumps(result, indent=2, default=str))


@workflows_app.command("prefect-get-deployment")
def workflow_prefect_get_deployment(
    deployment_id: str = typer.Argument(..., help="Prefect deployment UUID"),
):
    """Fetch a single Prefect deployment by ID.

    Examples:
        mahavishnu workflow prefect-get-deployment dep-123
    """
    result = run_sync(_async_prefect_get_deployment(deployment_id))
    typer.echo(json.dumps(result, indent=2, default=str))


@workflows_app.command("prefect-list-flow-runs")
def workflow_prefect_list_flow_runs(
    deployment_id: str | None = typer.Option(
        None, "--deployment", "-d", help="Filter by deployment ID"
    ),
    state: list[str] | None = typer.Option(
        None,
        "--state",
        "-s",
        help="Filter by state types (COMPLETED, FAILED, RUNNING, etc.)",
    ),
    limit: int = typer.Option(100, "--limit", "-n", help="Maximum flow runs to return"),
    offset: int = typer.Option(0, "--offset", help="Number of flow runs to skip"),
):
    """List Prefect flow runs with optional filters.

    Examples:
        mahavishnu workflow prefect-list-flow-runs
        mahavishnu workflow prefect-list-flow-runs --state FAILED --limit 10
        mahavishnu workflow prefect-list-flow-runs --deployment dep-123
    """
    result = run_sync(
        _async_prefect_list_flow_runs(deployment_id, state, limit, offset)
    )
    typer.echo(json.dumps(result, indent=2, default=str))


@workflows_app.command("prefect-cancel-flow-run")
def workflow_prefect_cancel_flow_run(
    flow_run_id: str = typer.Argument(..., help="Prefect flow run UUID to cancel"),
):
    """Cancel a running Prefect flow run.

    Examples:
        mahavishnu workflow prefect-cancel-flow-run run-123
    """
    result = run_sync(_async_prefect_cancel_flow_run(flow_run_id))
    typer.echo(json.dumps({"flow_run_id": flow_run_id, "cancelled": result}, indent=2))


@workflows_app.command("prefect-list-work-pools")
def workflow_prefect_list_work_pools():
    """List all Prefect work pools.

    Examples:
        mahavishnu workflow prefect-list-work-pools
    """
    result = run_sync(_async_prefect_list_work_pools())
    typer.echo(json.dumps(result, indent=2, default=str))


@workflows_app.command("prefect-clear-schedule")
def workflow_prefect_clear_schedule(
    deployment_id: str = typer.Argument(..., help="Prefect deployment UUID"),
):
    """Remove the schedule from a deployment (manual-trigger only).

    Examples:
        mahavishnu workflow prefect-clear-schedule dep-123
    """
    result = run_sync(_async_prefect_clear_schedule(deployment_id))
    typer.echo(json.dumps(result, indent=2, default=str))


# ── Internal async helpers for workflow commands ─────────────────────────


async def _async_trigger_workflow(
    task_type: str,
    adapter: str,
    tag: str,
    repos: list[str] | None,
) -> dict:
    """Trigger a workflow via the canonical execution path."""
    maha_app = MahavishnuApp()

    all_repos = repos or maha_app.get_repos(tag=tag)

    if not all_repos:
        typer.echo("No repositories found", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"Running {task_type} across {len(all_repos)} repos via {adapter}...")

    # Build the same typed envelope the MCP tool builds. The operation
    # ("quality_check", "ai-sweep", ...) is NOT a routing type — the two
    # vocabularies have zero overlap — so the routing type is named
    # explicitly and the operation stays in the envelope's params.
    #
    # req: REQ-C02
    envelope = TaskEnvelope(
        routing_type=TaskType.AI_TASK,
        id=f"wf_{uuid.uuid4().hex[:8]}_ai_task",
        params=TaskParams(operation=task_type),
        control=TaskControlParams(repos=list(all_repos)),
    )
    task = envelope.for_adapter(adapter)
    result = await maha_app.execute_workflow_parallel(task, adapter, all_repos)
    return result


# Implements: REQ-HEAL-001, REQ-HEAL-002
def _format_heal_summary(result: dict[str, Any]) -> str:
    """Format the heal summary, naming the found and healed tasks."""
    workflows = result.get("workflows") or {}
    dlq_tasks = result.get("dlq_tasks") or {}
    found_ids = [
        *workflows.get("found_ids", []),
        *dlq_tasks.get("found_ids", []),
    ]
    healed_ids = [
        *workflows.get("healed_ids", []),
        *dlq_tasks.get("healed_ids", []),
    ]
    lines = [f"Found {result.get('found', 0)} tasks; healed {result.get('healed', 0)}"]
    if found_ids:
        lines.append(f"Tasks found: {', '.join(str(task_id) for task_id in found_ids)}")
    if healed_ids:
        lines.append(
            f"Tasks healed: {', '.join(str(task_id) for task_id in healed_ids)}"
        )
    deferred = workflows.get("deferred_to_dlq") or 0
    if deferred:
        lines.append(f"Deferred to DLQ: {deferred} failed workflow(s)")
    skipped = dlq_tasks.get("skipped") or {}
    if skipped:
        skipped_text = ", ".join(
            f"{key}={value}" for key, value in sorted(skipped.items())
        )
        lines.append(f"DLQ tasks skipped: {skipped_text}")
        if skipped.get("exhausted"):
            lines.append(
                "Exhausted DLQ tasks need an operator requeue: "
                "mahavishnu workflow dlq-requeue <task-id>"
            )
    if result.get("truncated"):
        lines.append(
            f"Truncated: {result.get('remaining', 0)} eligible tasks remain; "
            "raise --max-workflows, --max-dlq-tasks or --max-seconds to heal more"
        )
    return "\n".join(lines)


# Implements: REQ-HEAL-001, REQ-HEAL-002
async def _teardown_app(maha_app: Any) -> None:
    """Best-effort teardown for a CLI-constructed app."""
    shutdown = getattr(maha_app, "shutdown", None)
    if callable(shutdown):
        try:
            outcome = shutdown()
            if inspect.isawaitable(outcome):
                await outcome
        except AttributeError, OSError, RuntimeError, TypeError, ValueError:
            logger.exception("Failed to tear down MahavishnuApp after CLI command")


# Implements: REQ-HEAL-001, REQ-HEAL-002
async def _async_heal_workflows(
    *,
    max_workflows: int = DEFAULT_HEAL_MAX_WORKFLOWS,
    max_dlq_tasks: int = DEFAULT_HEAL_MAX_DLQ_TASKS,
    max_seconds: float | None = None,
) -> dict[str, Any]:
    """Trigger healing of failed workflows and pending dead-letter tasks.

    Mechanism: persisted read path. The CLI runs in a separate process from
    the MCP server, so it cannot read the server's in-memory ``app.dlq``.
    Instead it builds a ``MahavishnuApp`` whose ``workflow_state_manager``
    and ``dlq`` both read on-disk state under the state dir
    (``workflow_state/workflows.json`` and ``dlq/tasks.json``), then calls the
    same ``ErrorRecoveryManager.monitor_and_heal_workflows()`` implementation
    the MCP tool and sweeper use. This was chosen over calling the MCP tool
    because it works without a running server. The returned dict reports the
    found and healed counts; the pass is bounded by ``max_workflows``,
    ``max_dlq_tasks`` and the optional ``max_seconds`` start deadline
    (``None``, the CLI default, means no deadline; a deadline stops starting
    new heals but lets an in-flight attempt finish) and flags leftover work
    with ``truncated`` and ``remaining``. The human summary goes to stderr;
    the command prints the structured result as JSON on stdout.
    """
    maha_app = MahavishnuApp()
    try:
        result = await maha_app.error_recovery_manager.monitor_and_heal_workflows(
            max_workflows=max_workflows,
            max_dlq_tasks=max_dlq_tasks,
            max_seconds=max_seconds,
        )
        typer.echo(_format_heal_summary(result), err=True)
        return result
    finally:
        await _teardown_app(maha_app)


# Implements: REQ-HEAL-001, REQ-HEAL-002
async def _async_requeue_dlq_task(
    task_id: str, *, reset_retries: bool = True, force: bool = False
) -> dict[str, Any]:
    """Requeue one dead-letter task through the persisted DLQ state path."""
    maha_app = MahavishnuApp()
    try:
        dlq = getattr(maha_app, "dlq", None)
        requeue = getattr(dlq, "requeue_task", None)
        if not callable(requeue):
            return {
                "success": False,
                "task_id": task_id,
                "reason": "dlq_unavailable",
                "message": "Dead letter queue is not configured",
            }
        outcome = requeue(task_id, reset_retries=reset_retries, force=force)
        if inspect.isawaitable(outcome):
            return await outcome
        return outcome
    finally:
        await _teardown_app(maha_app)


async def _async_fix_orchestrate(
    pool_id: str,
    issue_id: str,
    description: str,
    files: list[str],
) -> dict:
    """Execute a fix via the FixOrchestrator canonical path."""
    from .core.fix_orchestrator import FixOrchestrator, FixTask

    prompt_parts = [f"Fix issue {issue_id}"]
    if description:
        prompt_parts.append(f"Description: {description}")
    if files:
        prompt_parts.append(f"Files: {', '.join(files)}")

    task = FixTask(
        issue_id=issue_id,
        pool_type="mahavishnu",
        prompt="\n".join(prompt_parts),
        affected_files=files,
    )

    orchestrator = FixOrchestrator()
    typer.echo(f"Executing fix for {issue_id} on pool {pool_id}...")
    result = await orchestrator.execute_fix(pool_id=pool_id, task=task)
    return {
        "success": result.success,
        "stage": result.stage,
        "quality_gates": result.quality_gates,
        "error_message": result.error_message,
        "changes": result.changes,
        "worker_id": result.worker_id,
        "correlation_id": result.correlation_id,
        "checkpoint_id": result.checkpoint_id,
    }


async def _async_review_and_fix(scope: str, auto_fix: bool, dry_run: bool) -> dict:
    """Run code review with optional auto-fix via the canonical path."""
    from .mcp.tools.self_improvement_tools import ReviewScope, SelfImprovementTools

    maha_app = MahavishnuApp()
    tools = SelfImprovementTools(maha_app)
    typer.echo(
        f"Running {'dry-run ' if dry_run else ''}review (scope={scope}, auto_fix={auto_fix})..."
    )
    result = await tools.review_and_fix(
        scope=ReviewScope(scope),
        auto_fix=auto_fix,
        dry_run=dry_run,
    )
    return result


async def _async_adapter_resolve(
    task_type: str, capabilities: list[str], domain: str
) -> dict:
    """Resolve adapter via the canonical routing path."""
    from .core.task_router import TaskRouter, TaskType

    router = TaskRouter()
    try:
        task = TaskType(task_type)
    except ValueError:
        typer.echo(
            f"Unknown task type: {task_type}. Valid: {', '.join(t.value for t in TaskType)}",
            err=True,
        )
        raise typer.Exit(code=1)

    result = await router.route(
        {
            "task_type": task,
            "additional_capabilities": capabilities,
            "domain": domain,
        }
    )
    return {
        "task_type": task_type,
        "selected_adapter": result.get("adapter")
        if isinstance(result, dict)
        else str(result),
        "confidence": result.get("confidence") if isinstance(result, dict) else None,
    }


# ── Internal async helpers for PrefectAdapter commands ───────────────────


async def _build_prefect_adapter() -> Any:
    """Construct and initialize a PrefectAdapter for CLI use."""
    from .adapters.orchestration.prefect import PrefectAdapter
    from .core.config import PrefectConfig

    adapter = PrefectAdapter(PrefectConfig())
    await adapter.initialize()
    return adapter


async def _async_prefect_list_deployments(
    flow_name: str | None,
    tags: list[str] | None,
    limit: int,
    offset: int,
) -> dict:
    """List Prefect deployments via PrefectAdapter."""
    adapter = await _build_prefect_adapter()
    try:
        deployments = await adapter.list_deployments(
            flow_name=flow_name, tags=tags, limit=limit, offset=offset
        )
        return {
            "count": len(deployments),
            "deployments": [d.model_dump(mode="json") for d in deployments],
        }
    finally:
        await adapter.shutdown()


async def _async_prefect_get_deployment(deployment_id: str) -> dict:
    """Fetch a single Prefect deployment via PrefectAdapter."""
    adapter = await _build_prefect_adapter()
    try:
        deployment = await adapter.get_deployment(deployment_id)
        return deployment.model_dump(mode="json")
    finally:
        await adapter.shutdown()


async def _async_prefect_list_flow_runs(
    deployment_id: str | None,
    state: list[str] | None,
    limit: int,
    offset: int,
) -> dict:
    """List Prefect flow runs via PrefectAdapter."""
    adapter = await _build_prefect_adapter()
    try:
        flow_runs = await adapter.list_flow_runs(
            deployment_id=deployment_id,
            state=state,
            limit=limit,
            offset=offset,
        )
        return {
            "count": len(flow_runs),
            "flow_runs": [fr.model_dump(mode="json") for fr in flow_runs],
        }
    finally:
        await adapter.shutdown()


async def _async_prefect_cancel_flow_run(flow_run_id: str) -> bool:
    """Cancel a Prefect flow run via PrefectAdapter."""
    adapter = await _build_prefect_adapter()
    try:
        return await adapter.cancel_flow_run(flow_run_id)
    finally:
        await adapter.shutdown()


async def _async_prefect_list_work_pools() -> dict:
    """List Prefect work pools via PrefectAdapter."""
    adapter = await _build_prefect_adapter()
    try:
        pools = await adapter.list_work_pools()
        return {
            "count": len(pools),
            "work_pools": [p.model_dump(mode="json") for p in pools],
        }
    finally:
        await adapter.shutdown()


async def _async_prefect_clear_schedule(deployment_id: str) -> dict:
    """Clear a deployment's schedule via PrefectAdapter."""
    adapter = await _build_prefect_adapter()
    try:
        deployment = await adapter.clear_deployment_schedule(deployment_id)
        return deployment.model_dump(mode="json")
    finally:
        await adapter.shutdown()


# ── Legacy sweep command (delegates to workflow sweep) ───────────────────


@app.command()
def sweep(
    tag: str = typer.Option(..., "--tag", "-t", help="Tag to filter repositories"),
    adapter: str = typer.Option(
        "prefect", "--adapter", "-a", help="Orchestrator adapter to use"
    ),
):
    """
    Perform an AI sweep across repositories with a specific tag.

    Prefer: mahavishnu workflow sweep --tag TAG
    """
    # Run the async function synchronously
    result = run_sync(_async_sweep(tag, adapter))
    typer.echo(f"Sweep completed with result: {result}")


def progress_callback(completed: int, total: int, repo: str) -> None:
    """Callback function to report progress during parallel execution."""
    typer.echo(f"Processed {completed}/{total} repos: {repo}", err=True)


async def _async_sweep(tag: str, adapter: str):
    """Internal async function for sweep command."""
    maha_app = MahavishnuApp()

    # Authenticate if enabled
    auth_handler = MultiAuthHandler(maha_app.config)

    # Check if Claude Code subscription is available
    if auth_handler.is_claude_subscribed():
        typer.echo("Using Claude Code subscription authentication")
    elif maha_app.config.auth.enabled and maha_app.config.auth.secret:
        typer.echo("Using JWT authentication")
    else:
        typer.echo("Authentication not configured, proceeding without auth")

    repos = maha_app.get_repos(tag=tag)

    # Get the appropriate adapter from the app
    if adapter not in maha_app.adapters:
        typer.echo(
            f"Adapter '{adapter}' not found. Available: {list(maha_app.adapters.keys())}"
        )
        raise typer.Exit(code=1)

    # The sweep's operation is "ai-sweep"; its routing type is AI_TASK.
    # The operation never reaches the workflow id.
    #
    # req: REQ-C02
    envelope = TaskEnvelope(
        routing_type=TaskType.AI_TASK,
        id=f"wf_{uuid.uuid4().hex[:8]}_ai_task",
        params=TaskParams(operation="ai-sweep"),
        control=TaskControlParams(repos=list(repos)),
    )
    task = envelope.for_adapter(adapter)
    result = await maha_app.execute_workflow_parallel(
        task, adapter, repos, progress_callback=progress_callback
    )

    return result


# MCP server management (group defined in cli/mcp_cli.py; lifecycle
# commands below and registry list/profile/status commands share it)
app.add_typer(mcp_app, name="mcp")

# Ecosystem management
ecosystem_app = typer.Typer(help="Ecosystem configuration and management")
app.add_typer(ecosystem_app, name="ecosystem")

# Content ingestion
add_ingestion_commands()


@mcp_app.command("start")
def mcp_start(
    host: str = typer.Option(
        DEFAULT_MCP_HOST, "--host", "-h", help="Host address to bind to"
    ),
    port: int = typer.Option(
        DEFAULT_MCP_PORT, "--port", "-p", help="Port to listen on"
    ),
):
    """Start the MCP server to expose tools via mcp-common."""

    async def _start():
        from .mcp.server_core import FastMCPServer

        maha_app = MahavishnuApp()

        # Initialize auth handler
        auth_handler = MultiAuthHandler(maha_app.config)

        # Check if Claude Code subscription is available
        if auth_handler.is_claude_subscribed():
            typer.echo("MCP Server: Claude Code subscription authentication enabled")
        elif maha_app.config.auth.enabled and maha_app.config.auth.secret:
            typer.echo("MCP Server: JWT authentication enabled")
        else:
            typer.echo("MCP Server: Authentication not configured")

        # Check if terminal management is enabled
        if maha_app.config.terminal.enabled:
            typer.echo("MCP Server: Terminal management enabled")
            typer.echo(
                f"  - Max concurrent sessions: {maha_app.config.terminal.max_concurrent_sessions}"
            )
            typer.echo(f"  - Adapter: {maha_app.config.terminal.backend_preference}")
        else:
            typer.echo("MCP Server: Terminal management disabled")

        server = FastMCPServer(maha_app)

        try:
            await server.start(host=host, port=port)
        except KeyboardInterrupt:
            typer.echo("\nShutting down MCP server...")
        finally:
            await server.stop()

    run_sync(_start())


@mcp_app.command("stop")
def mcp_stop() -> NoReturn:
    """Stop the MCP server."""
    typer.echo("ERROR: MCP server stop not yet implemented")
    typer.echo("The MCP server runs in the foreground. Use Ctrl+C to stop it.")
    raise typer.Exit(code=1)


@mcp_app.command("restart")
def mcp_restart(
    host: str = typer.Option(
        DEFAULT_MCP_HOST, "--host", "-h", help="Host address to bind to"
    ),
    port: int = typer.Option(
        DEFAULT_MCP_PORT, "--port", "-p", help="Port to listen on"
    ),
) -> NoReturn:
    """Restart the MCP server."""
    typer.echo("ERROR: MCP server restart not yet implemented")
    typer.echo(
        "Use Ctrl+C to stop the server, then run 'mahavishnu mcp start' to restart."
    )
    raise typer.Exit(code=1)


@mcp_app.command("status")
def mcp_status() -> None:
    """Check MCP server status."""

    async def _status():
        from .cli.mcp_cli import echo_registry_status
        from .mcp.server_core import FastMCPServer

        try:
            maha_app = MahavishnuApp()
            # FastMCPServer instantiation for side effects (initialization)
            _ = FastMCPServer(app=maha_app)

            # Check if terminal management is enabled
            terminal_status = (
                "enabled" if maha_app.config.terminal.enabled else "disabled"
            )
            typer.echo(f"Terminal Management: {terminal_status}")

            if maha_app.config.terminal.enabled:
                typer.echo(
                    f"  Max concurrent sessions: {maha_app.config.terminal.max_concurrent_sessions}"
                )
                typer.echo(
                    f"  Default dimensions: {maha_app.config.terminal.default_columns}x{maha_app.config.terminal.default_rows}"
                )
                typer.echo(
                    f"  Adapter preference: {maha_app.config.terminal.backend_preference}"
                )

            # Note: We can't check if the server is actually running without
            # connecting to it, but we can show the configuration status
            typer.echo(
                f"Server will bind to: {DEFAULT_MCP_HOST}:{DEFAULT_MCP_PORT} (configurable)"
            )
            typer.echo("\nTo start the server, run: mahavishnu mcp start")
        except MahavishnuError as exc:
            logger.warning(
                "Legacy MCP server status unavailable: %s",
                exc,
            )
            typer.echo(f"Legacy MCP server status unavailable: {exc}", err=True)

        # Registry health table (read-only; appended to the legacy block so
        # existing status consumers keep their output).
        await echo_registry_status()

    run_sync(_status())


@mcp_app.command("health")
def mcp_health() -> None:
    """Check MCP server health."""

    async def _health():
        host = DEFAULT_MCP_HOST
        port = DEFAULT_MCP_PORT

        try:
            # Try to connect to the MCP server
            _reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=2.0
            )
            writer.close()
            await writer.wait_closed()
            typer.echo("MCP Server: ✓ Running")
            typer.echo(f"Connected to {host}:{port}")
        except TimeoutError, ConnectionRefusedError, OSError:
            typer.echo("MCP Server: ✗ Not running")
            typer.echo(f"Could not connect to {host}:{port}")
        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"MCP Server: ? Unknown status: {e}")

    run_sync(_health())


@mcp_app.command("audit-health")
def mcp_audit_health(
    repos: list[str] | None = typer.Option(
        None,
        "--repos",
        "-r",
        help=(
            "Comma-separated subset of repo names to audit "
            "(mahavishnu, akosha, crackerjack, session-buddy, oneiric). "
            "Names not in the Bodai core set are silently dropped."
        ),
    ),
    all_repos: bool = typer.Option(
        False,
        "--all-repos",
        help=(
            "Audit every entry in the Bodai core set regardless of "
            "settings/ecosystem.yaml. Required for the monthly "
            "operator cadence — the cron job passes --all-repos so "
            "the audit cannot silently skip a missing entry."
        ),
    ),
    timeout: float = typer.Option(
        5.0,
        "--timeout",
        "-t",
        min=1.0,
        max=60.0,
        help="Per-repo HTTP timeout in seconds.",
    ),
    json_output: bool = typer.Option(
        True,
        "--json/--human",
        help=(
            "Emit structured JSON (default) for machine consumption, "
            "or human-readable text for operator eyes."
        ),
    ),
) -> None:
    """Audit /health endpoints across Bodai core MCP servers.

    Phase 2 of mcp /health enrichment (REQ-HC-004). Calls
    GET /health on each Bodai core repo and surfaces the
    silent-degraded case (HTTP 200 + body claims degraded/failed).
    See docs/plans/2026-10-09-mcp-health-check-enrichment.md §5
    Phase 2.

    Examples:

        # Monthly operator cadence (cron): audit all 5 core repos.
        mahavishnu mcp audit-health --all-repos

        # Operator spot-check: just mahavishnu and akosha.
        mahavishnu mcp audit-health --repos mahavishnu,akosha

        # Human-readable output for the on-call runbook.
        mahavishnu mcp audit-health --all-repos --human
    """
    from .mcp.tools.audit_health_tool import audit_health_async

    async def _run() -> dict:
        # Typer parses ``--repos mahavishnu,akosha`` as a single
        # string; split on comma so the user can use either
        # ``--repos mahavishnu --repos akosha`` or the
        # comma-joined form. Whitespace tolerated; empty entries
        # dropped so a trailing comma doesn't surface as an
        # "unknown repo".
        parsed_repos: list[str] | None = None
        if repos is not None:
            split = []
            for entry in repos:
                for piece in entry.split(","):
                    name = piece.strip()
                    if name:
                        split.append(name)
            parsed_repos = split or None
        return await audit_health_async(
            repos=parsed_repos,
            all_repos=all_repos,
            timeout=timeout,
        )

    report = run_sync(_run())

    if json_output:
        typer.echo(json.dumps(report, indent=2, default=str))
        # Exit non-zero when at least one repo is silent-degraded so
        # cron / monitoring can page on the exit code alone, without
        # parsing the body. The M6 refuter concern ("silently
        # degraded 200") is the bug the audit exists to surface; the
        # exit code is the alarm.
        if report.get("silent_degraded_count", 0) > 0:
            raise typer.Exit(code=2)
        return

    # Human-readable summary.
    total = report.get("total", 0)
    silent = report.get("silent_degraded_count", 0)
    healthy = report.get("healthy_count", 0)
    skipped = report.get("skipped_count", 0)
    degraded = report.get("degraded_count", 0)
    typer.echo(
        f"Audited {total} repo(s): healthy={healthy} degraded={degraded} skipped={skipped} silent_degraded={silent}"
    )
    for row in report.get("results", []):
        repo = row.get("repo", "?")
        http_code = row.get("http_code")
        body_status = row.get("body_status")
        if row.get("skipped"):
            typer.echo(f"  - {repo}: SKIPPED ({row.get('reason', 'n/a')})")
        elif row.get("error"):
            typer.echo(f"  - {repo}: ERROR ({row.get('error')})")
        elif row.get("silent_degraded"):
            typer.echo(
                f"  - {repo}: SILENT DEGRADED (http={http_code}, body={body_status})"
            )
        else:
            typer.echo(f"  - {repo}: http={http_code} body={body_status}")

    if silent > 0:
        raise typer.Exit(code=2)


def _health_disabled_payload() -> dict[str, Any]:
    """Build the payload reported when health checks are disabled."""
    return {
        "service": "mahavishnu",
        "status": HealthStatus.UNHEALTHY.value,
        "reason": "Health checks are disabled in configuration",
    }


def _render_health_disabled(section: str | None, json_output: bool) -> None:
    """Render the response for a service whose health endpoint is disabled."""
    if section is not None and section != "status":
        # The endpoint is disabled, so any requested section except
        # the envelope status is unavailable. Surface the envelope
        # itself so the user can still see why.
        typer.echo(
            f"section '{section}' unavailable: health checks are disabled",
            err=True,
        )
        raise typer.Exit(code=1)
    if json_output:
        typer.echo(json.dumps(_health_disabled_payload(), indent=2))
    else:
        typer.echo("Service: ✗ unhealthy")
        typer.echo("Reason: Health checks are disabled in configuration")


def _health_dependency_details(readiness: ReadyResponse) -> dict[str, dict[str, Any]]:
    """Flatten readiness dependency statuses into JSON-safe fragments."""
    return {
        name: {
            "status": dep.status.value,
            "latency_ms": dep.latency_ms,
            "error": dep.error,
            "last_check": dep.last_check.isoformat() if dep.last_check else None,
        }
        for name, dep in readiness.dependencies.items()
    }


def _health_overall_status(
    liveness: HealthResponse, readiness: ReadyResponse
) -> HealthStatus:
    """Derive the overall health status from the dependency statuses."""
    dependency_statuses = [dep.status for dep in readiness.dependencies.values()]
    if any(status == HealthStatus.UNHEALTHY for status in dependency_statuses):
        return HealthStatus.UNHEALTHY
    if any(status == HealthStatus.DEGRADED for status in dependency_statuses):
        return HealthStatus.DEGRADED
    return liveness.status


def _render_health_section(payload: dict[str, Any], section: str) -> None:
    """Render a single requested section of the health payload."""
    if section == "status":
        # ``status`` is a 3-key envelope summary, not a single value
        # even though ``payload["status"]`` is the bare string. The
        # envelope is the operator-friendly "is everything ok?" view.
        typer.echo(
            json.dumps(
                {
                    "service": payload["service"],
                    "version": payload["version"],
                    "status": payload["status"],
                },
                indent=2,
                default=str,
            )
        )
        return
    if section not in payload:
        typer.echo(
            f"unknown section '{section}'. Supported: {', '.join(sorted(payload.keys()))}",
            err=True,
        )
        raise typer.Exit(code=2)
    typer.echo(json.dumps(payload[section], indent=2, default=str))


def _render_health_human(
    payload: dict[str, Any],
    liveness: HealthResponse,
    readiness: ReadyResponse,
    dependency_details: dict[str, dict[str, Any]],
    overall_status: HealthStatus,
) -> None:
    """Render the operator-friendly health summary."""
    status_symbol = {"ok": "✓", "degraded": "!", "unhealthy": "✗"}[overall_status.value]
    typer.echo(f"Service: {status_symbol} {payload['status']}")
    typer.echo(f"Name: {payload['service']}")
    typer.echo(f"Version: {payload['version']}")
    typer.echo(f"Uptime: {liveness.uptime_seconds:.1f}s")
    typer.echo(f"Readiness: {'ready' if readiness.ready else 'not ready'}")
    if dependency_details:
        typer.echo("Dependencies:")
        for name, dep in dependency_details.items():
            line = f"  - {name}: {dep['status']}"
            if dep["latency_ms"] is not None:
                line += f" ({dep['latency_ms']:.1f}ms)"
            if dep["error"]:
                line += f" - {dep['error']}"
            typer.echo(line)


@app.command("health")
def health_command(
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit structured JSON output instead of human-readable text",
    ),
    section: str | None = typer.Option(
        None,
        "--section",
        "-s",
        help=(
            "Print only the named section (e.g. 'merge_driver'). "
            "Combine with --json for machine-readable output. "
            "Supported keys: liveness, readiness, dependencies, merge_driver."
        ),
    ),
) -> None:
    """Check the current Mahavishnu service health."""

    # req: REQ-CX2-003
    async def _health():
        maha_app = MahavishnuApp()
        endpoint = maha_app.health_endpoint

        if endpoint is None:
            _render_health_disabled(section, json_output)
            return

        liveness = await endpoint.liveness()
        readiness = await endpoint.readiness()

        # Section lookup: ``merge_driver`` is sourced from the canonical
        # ``merge_driver_health()`` probe (the same one surfaced on the
        # ``/ready`` HTTP endpoint) rather than the bare ``readiness``
        # method. The other keys come straight from the payload built
        # above. Allowing callers to ask for the merged ``payload`` key
        # shape makes the CLI match what `/health` returns.
        from .core.health import merge_driver_health

        merge_driver_payload: dict[str, object] = merge_driver_health()

        dependency_details = _health_dependency_details(readiness)
        overall_status = _health_overall_status(liveness, readiness)

        payload: dict[str, Any] = {
            "service": readiness.service,
            "version": liveness.version,
            "status": overall_status.value,
            "liveness": liveness.model_dump(),
            "readiness": readiness.model_dump(),
            "dependencies": dependency_details,
            "merge_driver": merge_driver_payload,
        }

        if section is not None:
            _render_health_section(payload, section)
            return

        if json_output:
            typer.echo(json.dumps(payload, indent=2, default=str))
            return

        _render_health_human(
            payload,
            liveness,
            readiness,
            dependency_details,
            overall_status,
        )

    run_sync(_health())


@app.command()
def list_repos(
    tag: str | None = typer.Option(
        None, "--tag", "-t", help="Filter repositories by tag"
    ),
    role: str | None = typer.Option(
        None, "--role", "-r", help="Filter repositories by role"
    ),
) -> None:
    """
    List repositories in ecosystem.yaml.

    Can filter by tag or role (but not both).
    """
    maha_app = MahavishnuApp()

    # Initialize auth handler
    auth_handler = MultiAuthHandler(maha_app.config)

    # Check if Claude Code subscription is available
    if auth_handler.is_claude_subscribed():
        typer.echo("Using Claude Code subscription authentication")
    elif maha_app.config.auth.enabled and maha_app.config.auth.secret:
        typer.echo("Using JWT authentication")
    else:
        typer.echo("Authentication not configured, proceeding without auth")

    # Validate that only one filter is provided
    if tag and role:
        typer.echo("Error: Cannot specify both --tag and --role filters")
        raise typer.Exit(code=1)

    try:
        repos = maha_app.get_repos(tag=tag, role=role)

        if tag:
            typer.echo(f"Repositories with tag '{tag}':")
        elif role:
            typer.echo(f"Repositories with role '{role}':")
        else:
            typer.echo("All repositories:")

        for repo in repos:
            typer.echo(f"  - {repo}")
    except (
        Exception  # noqa: BLE001
    ) as e:  # CLI entry point — broad catch is the documented contract
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(code=1) from None


@app.command()
def list_roles() -> None:
    """
    List all available roles with their descriptions.
    """
    maha_app = MahavishnuApp()

    roles = maha_app.get_roles()

    typer.echo(f"Available roles ({len(roles)}):")
    for role in roles:
        role_name = role.get("name")
        if not isinstance(role_name, str):
            continue
        typer.echo(f"\n  {role_name.upper()}")
        typer.echo(f"  Description: {role.get('description')}")
        if tags := role.get("tags"):
            typer.echo(f"  Tags: {', '.join(tags)}")
        if capabilities := role.get("capabilities"):
            typer.echo(f"  Capabilities: {', '.join(capabilities)}")


@app.command()
def show_role(
    role_name: str = typer.Argument(..., help="Name of the role to display"),
) -> None:
    """
    Show detailed information about a specific role.

    Includes description, duties, capabilities, and repositories with that role.
    """
    maha_app = MahavishnuApp()

    role = maha_app.get_role_by_name(role_name)

    if not role:
        typer.echo(f"Error: Role '{role_name}' not found")
        typer.echo("Use 'mahavishnu list-roles' to see available roles")
        raise typer.Exit(code=1)

    # Display role details
    name_value = role.get("name")
    if not isinstance(name_value, str):
        typer.echo(f"Error: Role '{role_name}' has no name")
        raise typer.Exit(code=1)
    typer.echo(f"\n{name_value.upper()}")
    typer.echo("=" * len(name_value))
    typer.echo(f"\nDescription: {role.get('description')}")

    if tags := role.get("tags"):
        typer.echo("\nTags:")
        for tag in tags:
            typer.echo(f"  - {tag}")

    if duties := role.get("duties"):
        typer.echo("\nDuties:")
        for duty in duties:
            typer.echo(f"  - {duty}")

    if capabilities := role.get("capabilities"):
        typer.echo("\nCapabilities:")
        for capability in capabilities:
            typer.echo(f"  - {capability}")

    # Get repos with this role
    repos = maha_app.get_repos_by_role(role_name)

    typer.echo(f"\nRepositories with this role ({len(repos)}):")
    for repo in repos:
        name = repo.get("name", repo.get("path"))
        nicknames = MahavishnuApp.get_repo_nicknames(repo)
        path = repo.get("path")
        typer.echo(f"  - {name}", nl=False)
        if nicknames:
            label = "nickname" if len(nicknames) == 1 else "nicknames"
            typer.echo(f" ({label}: {', '.join(nicknames)})", nl=False)
        typer.echo(f"\n    Path: {path}")


@app.command()
def list_nicknames() -> None:
    """
    List all repository nicknames.
    """
    maha_app = MahavishnuApp()

    nicknames = maha_app.get_all_nicknames()

    if not nicknames:
        typer.echo("No nicknames configured")
        return

    typer.echo(f"Repository nicknames ({len(nicknames)}):")
    for nickname, full_name in sorted(nicknames.items()):
        typer.echo(f"  {nickname}: {full_name}")


@app.command()
def generate_claude_token(
    user_id: str = typer.Argument(..., help="User ID for the token"),
) -> None:
    """
    Generate a Claude Code subscription token.
    """
    maha_app = MahavishnuApp()

    # Initialize auth handler
    auth_handler = MultiAuthHandler(maha_app.config)

    if not auth_handler.is_claude_subscribed():
        typer.echo("ERROR: Claude Code subscription authentication is not configured")
        typer.echo(
            "Please set subscription_auth_enabled and subscription_auth_secret in config"
        )
        raise typer.Exit(code=1)

    # Generate Claude Code subscription token
    token = auth_handler.create_claude_subscription_token(
        user_id=user_id, scopes=["read", "execute", "workflow_manage"]
    )

    typer.echo(f"Claude Code subscription token generated for user '{user_id}':")
    typer.echo(f"Token: {token}")


@app.command()
def generate_codex_token(
    user_id: str = typer.Argument(..., help="User ID for the token"),
) -> None:
    """
    Generate a Codex subscription token.
    """
    maha_app = MahavishnuApp()

    # Initialize auth handler
    auth_handler = MultiAuthHandler(maha_app.config)

    if not auth_handler.is_codex_subscribed():  # Using same underlying mechanism
        typer.echo("ERROR: Codex subscription authentication is not configured")
        typer.echo(
            "Please set subscription_auth_enabled and subscription_auth_secret in config"
        )
        raise typer.Exit(code=1)

    # Generate Codex subscription token (using same mechanism as Claude but different type)
    token = auth_handler.create_codex_subscription_token(
        user_id=user_id, scopes=["read", "execute", "workflow_manage"]
    )

    typer.echo(f"Codex subscription token generated for user '{user_id}':")
    typer.echo(f"Token: {token}")


# Terminal management commands
terminal_app = typer.Typer(help="Terminal session management commands")
app.add_typer(terminal_app, name="terminal")


@terminal_app.command("launch")
def terminal_launch(
    command: str = typer.Argument(..., help="Command to run in each terminal"),
    count: int = typer.Option(1, "--count", "-c", help="Number of sessions to launch"),
    columns: int = typer.Option(120, "--columns", help="Terminal width"),
    rows: int = typer.Option(40, "--rows", help="Terminal height"),
) -> None:
    """Launch terminal sessions running a command."""

    async def _launch():
        maha_app = MahavishnuApp()

        if not maha_app.config.terminal.enabled:
            typer.echo("ERROR: Terminal management is not enabled")
            typer.echo("Set 'terminal.enabled: true' in settings/mahavishnu.yaml")
            raise typer.Exit(code=1)

        if maha_app.terminal_manager is None:
            typer.echo("ERROR: Terminal manager not initialized")
            typer.echo("Terminal management requires MCP server context")
            typer.echo("Use MCP tools instead: mahavishnu mcp-serve")
            raise typer.Exit(code=1)

        try:
            session_ids = await maha_app.terminal_manager.launch_sessions(
                command,
                count,
                columns,
                rows,
            )
            typer.echo(f"✓ Launched {len(session_ids)} session(s)")
            for sid in session_ids:
                typer.echo(f"  - {sid}")
        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"ERROR: Failed to launch sessions: {e}")
            raise typer.Exit(code=1) from None

    run_sync(_launch())


@terminal_app.command("list")
def terminal_list() -> None:
    """List active terminal sessions."""

    async def _list():
        maha_app = MahavishnuApp()

        if not maha_app.config.terminal.enabled:
            typer.echo("ERROR: Terminal management is not enabled")
            raise typer.Exit(code=1)

        if maha_app.terminal_manager is None:
            typer.echo("ERROR: Terminal manager not initialized")
            raise typer.Exit(code=1)

        try:
            sessions = await maha_app.terminal_manager.list_sessions()
            typer.echo(f"Active sessions: {len(sessions)}")
            for session in sessions:
                typer.echo(f"  - {session}")
        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"ERROR: Failed to list sessions: {e}")
            raise typer.Exit(code=1) from None

    run_sync(_list())


@terminal_app.command("send")
def terminal_send(
    session_id: str = typer.Argument(..., help="Terminal session ID"),
    command: str = typer.Argument(..., help="Command to send"),
) -> None:
    """Send command to a terminal session."""

    async def _send():
        maha_app = MahavishnuApp()

        if not maha_app.config.terminal.enabled:
            typer.echo("ERROR: Terminal management is not enabled")
            raise typer.Exit(code=1)

        if maha_app.terminal_manager is None:
            typer.echo("ERROR: Terminal manager not initialized")
            raise typer.Exit(code=1)

        try:
            await maha_app.terminal_manager.send_command(session_id, command)
            typer.echo(f"✓ Sent command to {session_id}")
        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"ERROR: Failed to send command: {e}")
            raise typer.Exit(code=1) from None

    run_sync(_send())


@terminal_app.command("capture")
def terminal_capture(
    session_id: str = typer.Argument(..., help="Terminal session ID"),
    lines: int = typer.Option(100, "--lines", "-l", help="Number of lines to capture"),
) -> None:
    """Capture output from a terminal session."""

    async def _capture():
        maha_app = MahavishnuApp()

        if not maha_app.config.terminal.enabled:
            typer.echo("ERROR: Terminal management is not enabled")
            raise typer.Exit(code=1)

        if maha_app.terminal_manager is None:
            typer.echo("ERROR: Terminal manager not initialized")
            raise typer.Exit(code=1)

        try:
            output = await maha_app.terminal_manager.capture_output(
                session_id,
                lines,
            )
            typer.echo(output)
        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"ERROR: Failed to capture output: {e}")
            raise typer.Exit(code=1) from None

    run_sync(_capture())


@terminal_app.command("close")
def terminal_close(
    session_id: str = typer.Argument(..., help="Session ID (or 'all' to close all)"),
) -> None:
    """Close terminal session(s)."""

    async def _close():
        maha_app = MahavishnuApp()

        if not maha_app.config.terminal.enabled:
            typer.echo("ERROR: Terminal management is not enabled")
            raise typer.Exit(code=1)

        if maha_app.terminal_manager is None:
            typer.echo("ERROR: Terminal manager not initialized")
            raise typer.Exit(code=1)

        try:
            if session_id.lower() == "all":
                sessions = await maha_app.terminal_manager.list_sessions()
                session_ids = [s.get("id", s.get("terminal_id", "")) for s in sessions]
                if session_ids:
                    await maha_app.terminal_manager.close_all(session_ids)
                    typer.echo(f"✓ Closed {len(session_ids)} session(s)")
                else:
                    typer.echo("No active sessions to close")
            else:
                await maha_app.terminal_manager.close_session(session_id)
                typer.echo(f"✓ Closed session {session_id}")
        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"ERROR: Failed to close session(s): {e}")
            raise typer.Exit(code=1) from None

    run_sync(_close())


# Add production readiness commands
add_production_commands(app)

# Add backup and recovery commands
add_backup_commands(app)

# Add ecosystem management commands
add_ecosystem_commands(ecosystem_app)

# Add monitoring commands
add_monitoring_commands(app)


# Add cross-repository coordination commands
add_coordination_commands(app)

# Add repository data layer commands
add_repo_commands(app)

# Add metrics commands
add_metrics_commands(app)

# Add routing commands
add_routing_commands(app)

# Add team commands
add_team_commands(app)

# Add events commands
add_events_commands(app)
# Add code indexing commands
add_index_commands(app)

# Add fleet Pax profile commands
add_pax_commands(app)

# Add outbound A2A client commands
add_a2a_commands(app)

# Add model-evaluation commands
add_eval_commands(app)

# Add rollback commands (audit H8: bodai-crow + distilled-workflow)
add_rollback_commands(app)

# Add scaffold CLI
app.add_typer(scaffold_app, name="scaffold")

# Repo diff / PR create (Plan 3 Tier 1)
from .cli.repo_cli import repo_app

app.add_typer(repo_app, name="repo")

# Add precommit CLI (Spec #2)
app.add_typer(precommit_app_obj, name="precommit")

# Add executions CLI (C-12) — inspect execution_events history.
from .cli.executions_cli import executions_app

app.add_typer(executions_app, name="executions")

# Add SOP evolution CLI (Spec #7)
add_sop_commands(app)

# Jot inbox CLI (R2) — quick-capture scratchpad for humans and AI agents
from .cli.jot_cli import app as jot_app

app.add_typer(jot_app, name="jot")

# C-11 markdown board CLI — manual management for .mahavishnu/board.md
from .cli.board_cli import board_app

app.add_typer(board_app, name="board")

# === DEMO SUB-COMMANDS (mahavishnu demo <engine|adapter>) ===
# Re-creates the precedent set by commit 55630b45 (Oct 9 2026, since
# reverted in an untraceable merge). Each sub-command runs an opinionated
# scenario for a workflow engine or terminal adapter. Currently ships
# 17 live implementations (tmux, prefect, agno, llamaindex, pydantic_ai,
# crow, hatchet, terminal-pax, terminal-claude, 4 pool demos,
# 4 workflow demos) + 1 stub (mock), plus the `all` sweep command.
#
# Anti-revert grep:    git grep -n 'DEMO SUB' mahavishnu/_main_cli.py
# Anti-revert test:    tests/unit/cli/test_cli_wireup_invariants.py
# Module docstring:    mahavishnu/cli/demo_cli.py also references this block.
from .cli.demo_cli import demo_app

app.add_typer(demo_app, name="demo")

# Plan index CLI (mirror mcp__mahavishnu__plan_* tools)
from .cli.plan_cli import plan_app

app.add_typer(plan_app, name="plan")

# === USER SUB-COMMANDS (mahavishnu user create|list|delete) ===
# Provisions RBAC principals. This replaced the MCP tool
# `mahavishnu_create_user`, which was a privilege-escalation path: it
# carried no auth gate and its only check was skipped when
# `user_id_caller` was omitted, so any client that could reach the
# server could mint itself an `admin`. See
# docs/decisions/2026-12-04-verified-identity-channel.md.
from .cli.user_cli import user_app

app.add_typer(user_app, name="user")

# === IDENTITY CHANNEL (mahavishnu auth status) ===
# Reports which identity the MCP auth gate authorises: a claimed name
# (the default) or a principal a bound credential names. See
# docs/decisions/2026-12-04-verified-identity-channel.md.
from .cli.auth_cli import auth_app

app.add_typer(auth_app, name="auth")

# === LAUNCHD SUB-COMMANDS (mahavishnu launchd <service>) ===
# Opt-in launchd management for substrate servers (Prefect, etc.).
# Single-file CLI mirroring rollback_cli.py precedent — no nested setup/
# package. Anti-revert grep:  git grep -n 'LAUNCHD SUB-COMMANDS' mahavishnu/_main_cli.py
# Anti-revert test:           tests/unit/cli/test_cli_wireup_invariants.py
# Memory-note caveat:          feedback-macos-reboot-launchd-keepalive-cascade.md
from .cli.launchd_cli import launchd_app

app.add_typer(launchd_app, name="launchd")

# === BIFROST SUB-COMMANDS ===
# Wire-up contract (anti-revert): mahavishnu/cli/bifrost_cli.py docstring,
# this marker block, and tests/unit/cli/test_cli_wireup_invariants.py
# must all move together. Consolidates the retired scripts/bifrost* tools.
from .cli.bifrost_cli import bifrost_app

app.add_typer(bifrost_app, name="bifrost")

# Terminal diagnostic — `mahavishnu status` surfaces adapter_precedence,
# tmux binary location, and claude-on-PATH state with
# [ok]/[warn]/[missing]/[error] markers. Lands via the delayed-attach
# pattern in `status_cli.add_status_commands(root_app)` so the
# import graph stays acyclic.
# Anti-revert test: tests/unit/cli/test_status_cli.py (collection-time
# import; runner assertions on `mahavishnu status` succeed when this
# line is wired).
from .cli.status_cli import add_status_commands

add_status_commands(app)

# Worker management
workers_app = typer.Typer(help="Worker orchestration and management")
app.add_typer(workers_app, name="workers")


@workers_app.command("spawn")
def workers_spawn(
    worker_type: str = typer.Option(
        "terminal-claude",
        "--type",
        "-t",
        help="Type of worker (terminal-claude, terminal-crow, terminal-pax, terminal-shepherd)",
    ),
    count: int = typer.Option(
        1, "--count", "-n", min=1, max=50, help="Number of workers to spawn"
    ),
) -> None:
    """Spawn worker instances for task execution.

    Example:
        $ mahavishnu workers spawn --type terminal-claude --count 3
        $ mahavishnu workers spawn -t terminal-claude -n 5
        $ mahavishnu workers spawn -t terminal-claude -n 2
    """

    async def _spawn():
        from .terminal.manager import TerminalManager
        from .workers import WorkerManager

        maha_app = MahavishnuApp()
        crow_client = _resolve_crow_mcp_client(maha_app.config)

        # Check if workers are enabled
        if not getattr(maha_app.config.workers, "enabled", True):
            typer.echo("ERROR: Worker orchestration is disabled", err=True)
            raise typer.Exit(code=1)

        # Create terminal manager (reusing existing infrastructure)
        terminal_mgr = await TerminalManager.create(
            maha_app.config,
            mcp_client=crow_client,
        )

        # Create worker manager
        worker_mgr = WorkerManager(
            terminal_manager=terminal_mgr,
            max_concurrent=getattr(maha_app.config, "max_concurrent_workers", 10),
            session_buddy_client=None,  # Will integrate in Phase 2.5
        )

        # Spawn workers
        try:
            worker_ids = await worker_mgr.spawn_workers(
                worker_type=worker_type,
                count=count,
            )

            typer.echo(f"✅ Spawned {len(worker_ids)} {worker_type} workers")
            typer.echo(f"Worker IDs: {', '.join(worker_ids)}")

            # List workers
            workers_list = await worker_mgr.list_workers()
            typer.echo(f"\nActive workers: {len(workers_list)}")

        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"❌ Failed to spawn workers: {e}", err=True)
            raise typer.Exit(code=1)

    run_sync(_spawn())


#: Capability the worker engine fills. Nodes carrying it are the dispatchable
#: ones -- the ``engine:durable-flow`` node is a planning artifact here, not a
#: substrate call, and Prefect has no business executing a prompt.
TERMINAL_EXECUTION_CAPABILITY = "engine:terminal-execution"

#: Worker types that run an AI agent **on the host**, with the operator's
#: credentials, its filesystem and its sockets, and with no approval gate.
#:
#: Their launch commands in ``workers/registry.py`` set the mode themselves:
#: ``claude --permission-mode acceptEdits`` auto-accepts file edits. A prompt
#: is therefore not merely text handed to a model -- it is an instruction to
#: an agent that can run commands and write files as the operator, unprompted.
#:
#: That makes the prompt a privilege-bearing input. If it can be influenced
#: by anything other than the operator -- repository contents, a task queue, a
#: webhook, an MCP caller -- it is a remote-code-execution primitive.
#:
#: Dispatching to one of these therefore requires explicit acknowledgement.
#: The jailed alternative is ``--type terminal-shepherd`` (Seatbelt/Landlock, fail
#: closed), which runs a bounded command rather than an open-ended agent.
#:
#: Derived from the registry rather than listed, because a hand-written set
#: drifts: an earlier version of this gate named only claude/qwen/codex and
#: silently omitted ``terminal-deepagents`` and ``terminal-clai``, which are
#: equally host-privileged. Any future AI assistant added to the registry is
#: covered the moment it is registered.
#:
#: The ACP rows count too: an ACP agent runs on the host with the
#: operator's credentials and no approval gate, whether it is driven
#: through a shell command or through the Agent Client Protocol.
HOST_PRIVILEGED_AGENT_TYPES: frozenset[str] = frozenset(
    worker_type
    for worker_type, worker_config in WORKER_REGISTRY.items()
    if worker_config.category is WorkerCategory.AI_ASSISTANT
    and (
        worker_config.runtime_kind is RuntimeKind.SHELL
        or worker_type in ACP_WORKER_TYPES
    )
)


async def _dispatch_dag_nodes(
    dag: Any,
    *,
    config: Any,
    prompt: str,
    worker_type: str,
    count: int,
    timeout: int,
    repo: str | None,
) -> None:
    """Run every terminal-execution node in ``dag`` and report the outcome.

    This replaces the old "Per-engine dispatch lands in Phase 4" no-op, which
    printed a DAG and exited 0 having dispatched nothing -- so every caller
    (including ``bifrost verify-gate``) waited on side effects that could not
    occur.

    Two things make it actually work:

    - The adapter is built here, not taken from the candidate list.
      ``load_engine_registrations`` constructs the worker engine with
      ``_make_stub_worker_manager()`` -- a ``SimpleNamespace`` whose
      ``spawn_workers`` returns ``[]``. Dispatching through that would
      succeed and do nothing. Constructing with ``config`` inside the running
      loop defers to ``_ensure_worker_manager``, which builds a real
      ``WorkerManager`` over a real ``TerminalManager``.
    - ``ShellWorker.execute`` used to return ``COMPLETED`` without sending
      anything. It now drives the session and waits for a completion sentinel
      (see ``mahavishnu/workers/shell_backend.py``).

    Raises:
        typer.Exit: code 1 when any dispatched node fails.
    """
    from mahavishnu.adapters.orchestration.worker import WorkerOrchestratorAdapter

    nodes = [n for n in dag.nodes if n.capability_id == TERMINAL_EXECUTION_CAPABILITY]
    if not nodes:
        typer.echo(
            f"WARNING: DAG has no {TERMINAL_EXECUTION_CAPABILITY} node; nothing was dispatched.",
            err=True,
        )
        raise typer.Exit(code=1)

    work_dir = repo or str(Path(__file__).resolve().parent.parent)
    typer.echo(f"\n🚀 Dispatching {len(nodes)} node(s) in {work_dir}")

    task = {
        "worker_type": worker_type,
        "prompt": prompt,
        "count": count,
        "timeout": timeout,
        "task_type": "general",
    }

    failures = 0
    for node in nodes:
        adapter = WorkerOrchestratorAdapter(config)
        try:
            result = await adapter.execute(task, [work_dir])
        except Exception as exc:  # noqa: BLE001 - CLI boundary; report, don't crash
            failures += 1
            typer.echo(
                f"❌ {node.node_id} ({node.engine_id}) raised {type(exc).__name__}: {exc}",
                err=True,
            )
        else:
            typer.echo(json.dumps(result, indent=2, default=str))
            if result.get("status") != "completed":
                failures += 1
        finally:
            manager = adapter.worker_manager
            if manager is not None:
                await manager.close_all()

    if failures:
        typer.echo(f"❌ {failures}/{len(nodes)} dispatch node(s) failed", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"\n✅ {len(nodes)}/{len(nodes)} dispatch node(s) completed")


@workers_app.command("execute")
def workers_execute(
    prompt: str = typer.Option(
        ..., "--prompt", "-p", help="Task prompt for AI workers"
    ),
    count: int = typer.Option(
        3, "--count", "-n", min=1, max=20, help="Number of workers to use"
    ),
    worker_type: str = typer.Option(
        "terminal-claude",
        "--type",
        "-t",
        help="Type of worker (terminal-claude, terminal-crow, terminal-pax, terminal-shepherd)",
    ),
    timeout: int = typer.Option(
        300,
        "--timeout",
        "-T",
        min=30,
        max=3600,
        help="Task timeout in seconds",
    ),
    repo: str = typer.Option(
        None,
        "--repo",
        help="Repo the workers work in. Defaults to the mahavishnu repo root.",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Plan and print the DAG without dispatching any worker.",
    ),
    allow_host_agent: bool = typer.Option(
        False,
        "--allow-host-agent",
        help=(
            "Acknowledge that an AI-assistant worker runs on this host with your "
            "credentials and no approval gate. Required for --type "
            "terminal-claude or terminal-pax."
        ),
    ),
) -> None:
    """Plan and dispatch a task via the capability conductor.

    Example:
        $ mahavishnu workers execute --prompt "Implement a REST API"
        $ mahavishnu workers execute -p "Create a Python class" -t terminal-claude
        $ mahavishnu workers execute -p "Draft migration steps for this API" -t terminal-claude
        $ mahavishnu workers execute -p "Review this patch for regressions" -t terminal-claude
        $ mahavishnu workers execute -p "Notify Slack with a deployment summary" -t terminal-claude

    Notes:
        Migrated in Task 3a.5 from the legacy WorkerManager.batch path to
        the capability-driven Conductor (resolve → plan → dispatch).
        ``worker_type`` selects which engine slot fills the
        terminal-execution node; it does not name a capability.
    """

    async def _execute():
        from mahavishnu.core.capabilities import CapabilitySpec
        from mahavishnu.core.conductor import plan, resolve
        from mahavishnu.engines import load_engine_registrations

        maha_app = MahavishnuApp()

        # Check if workers are enabled
        if not getattr(maha_app.config.workers, "enabled", True):
            typer.echo("ERROR: Worker orchestration is disabled", err=True)
            raise typer.Exit(code=1)

        # ``worker_type`` is a *hint* that selects which engine slot fills
        # the terminal-execution node -- it does not name a capability.
        #
        # This used to build a ``worker:<type>-context`` id by string
        # interpolation. No engine has ever registered a ``worker:*``
        # capability (the worker engine exposes ``engine:terminal-execution``),
        # so ``plan`` raised MHV-009 "no engine provides required capability"
        # for every --type, including the default. The DAG now requires only
        # capabilities that actually exist.
        requires = [
            "engine:durable-flow",
            "engine:terminal-execution",
        ]

        typer.echo(f"🚀 Planning capability DAG for {count}× {worker_type}...")
        spec = CapabilitySpec(
            requires=requires,
            prompt=prompt,
            trace_id="0" * 32,
        )

        engines = load_engine_registrations(maha_app.config)
        candidates = resolve(spec, engines)
        dag = plan(spec, candidates, trace_id=spec.trace_id or "0" * 32)

        typer.echo(
            f"✅ Planned DAG with {len(dag.nodes)} node(s), {len(dag.edges)} edge(s)"
        )
        for n in dag.nodes:
            typer.echo(
                f"   • {n.node_id} → engine={n.engine_id} capability={n.capability_id}"
            )

        if dry_run:
            typer.echo("\n--dry-run: planned only, no worker dispatched.")
            return

        if worker_type in HOST_PRIVILEGED_AGENT_TYPES and not allow_host_agent:
            # The prompt is an instruction to an agent that can run shell
            # commands and write files as the operator, with no approval gate
            # (``--permission-mode acceptEdits``).
            # Make that an explicit choice rather than a default.
            typer.echo(
                f"ERROR: --type {worker_type} runs an AI agent on this host with your "
                "credentials and no approval gate. The prompt is an instruction to that "
                "agent, not just text sent to a model.",
                err=True,
            )
            typer.echo(
                "  Pass --allow-host-agent to accept that, or use --type terminal-shepherd "
                "(Seatbelt/Landlock jail, fail-closed) for a bounded command.",
                err=True,
            )
            raise typer.Exit(code=2)

        await _dispatch_dag_nodes(
            dag,
            config=maha_app.config,
            prompt=prompt,
            worker_type=worker_type,
            count=count,
            timeout=timeout,
            repo=repo,
        )

    run_sync(_execute())


@workers_app.command("list-types")
def workers_list_types(
    ready: bool = typer.Option(False, "--ready", help="Only routable types"),
    all_types: bool = typer.Option(False, "--all", help="All registered types"),
    explain: bool = typer.Option(False, "--explain", help="Include safe reasons"),
    probe: bool = typer.Option(False, "--probe", help="Force live probe"),
) -> None:
    """List worker types with optional capability filtering.

    Examples:
        $ mahavishnu workers list-types --all
        $ mahavishnu workers list-types --ready
        $ mahavishnu workers list-types --ready --explain
    """
    from .core.config import MahavishnuSettings

    settings = MahavishnuSettings()
    rows: list[tuple[str, str, str]] = []
    for worker_type in WORKER_REGISTRY:
        report: WorkerCapabilityReport = evaluate_worker_capabilities(
            worker_type,
            settings=settings,
            force_live=probe,
        )
        if ready and report.state not in {
            WorkerCapabilityState.READY,
            WorkerCapabilityState.AVAILABLE,
        }:
            continue
        reason = report.safe_reason if explain and report.safe_reason else "-"
        rows.append((worker_type, report.state.value, reason))

    headers = ("WORKER", "STATE", "REASON")
    widths = [max(len(headers[i]), *(len(row[i]) for row in rows)) for i in range(3)]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    typer.echo(fmt.format(*headers))
    typer.echo()
    for row in rows:
        typer.echo(fmt.format(*row))


# Pool management
pool_app = typer.Typer(help="Multi-pool orchestration and management")
app.add_typer(pool_app, name="pool")

# `mahavishnu pool reap` — prune WorkerLifecycleState.REAPED
# durable-worker audit rows and stale tmux sockets in
# ~/.mahavishnu/{tmux,worker-sessions}/. Default scope REAPED-only;
# --all expands to live states (destructive); --dry-run / --yes.
# Delayed-attach pattern in `reap_cli.add_reap_commands(pool_app)` —
# same anti-cyclic-import discipline as status_cli.
from mahavishnu.cli.reap_cli import add_reap_commands

add_reap_commands(pool_app)

# ACP server (stdio JSON-RPC 2.0) — Phase 2 of the v1.0 ACP server build.
# Import the sub-app from ``mahavishnu.cli.acp_cli``; commands are
# registered on the sub-app via ``@app.command`` decorators there.
from mahavishnu.cli.acp_cli import app as acp_app
from mahavishnu.cli.executions_cli import executions_app

app.add_typer(acp_app, name="acp")
app.add_typer(executions_app, name="executions")


# `mahavishnu pool spawn --worker-type` allowlist.
#
# Source of truth: `mahavishnu.workers.registry.pool_capable_worker_types()`.
# The set is derived from the worker registry, so a worker type that the
# factory can construct is accepted here without a second hand-maintained
# list to update — the drift that
# docs/followups/2026-10-09-spawn-cli-stale-worker-allowlist.md tracked.
#
# The 2026-09-24 decision (docs/decisions/2026-09-24-legacy-worker-deprecation.md)
# retired the ISOLATED backends — `apple-container` and `e2b-sandbox`, whose
# modules were deleted — and narrowed `_create_isolated_worker` to
# `terminal-shepherd`.
# It did not retire the SHELL AI-CLI workers: `terminal-claude` routes to
# `ShellWorker` and has run live pool tasks ever since. The earlier CLI
# allowlist refused them, which also contradicted the pool-routing refusal
# in `mahavishnu/pools/manager.py`, which tells operators to run exactly
# `pool spawn --worker-type terminal-claude`.
SPAWN_WORKER_TYPE_ALLOWLIST: frozenset[str] = (
    pool_capable_worker_types()
)  # req: REQ-WORKERTYPE-001

SPAWN_WORKER_TYPE_ERROR_HINT: str = (
    "Supported worker types: "
    + ", ".join(sorted(SPAWN_WORKER_TYPE_ALLOWLIST))
    + ". The set is derived from the worker registry: every SHELL-runtime "
    "worker (terminal-claude, terminal-pax) plus terminal-shepherd. The retired "
    "isolated backends "
    "(apple-container, e2b-sandbox, container-executor) are not among them "
    "— see docs/decisions/2026-09-24-legacy-worker-deprecation.md."
)


@pool_app.command("spawn")
def pool_spawn(
    pool_type: str = typer.Option(
        "mahavishnu",
        "--type",
        "-t",
        help="Type of pool (mahavishnu, session-buddy, runpod)",
    ),
    name: str = typer.Option("default", "--name", "-n", help="Pool name"),
    min_workers: int = typer.Option(
        1, "--min", "-m", min=1, max=10, help="Minimum workers"
    ),
    max_workers: int = typer.Option(
        10, "--max", "-M", min=1, max=100, help="Maximum workers"
    ),
    worker_type: str = typer.Option(
        "terminal-shepherd",
        "--worker-type",
        "-w",
        help=(
            "Worker type: terminal-shepherd [default], or the SHELL-runtime AI CLIs "
            "terminal-claude and terminal-pax. The set is derived from the "
            "worker registry; "
            "see docs/decisions/2026-09-24-legacy-worker-deprecation.md for "
            "the retired isolated backends."
        ),
    ),
) -> None:
    """Spawn a new worker pool.

    Architecture: the canonical place for pool state is the live MCP
    server (PoolManager persists in the server's process). The CLI
    from a fresh shell dispatches via JSON-RPC 2.0 over POST /mcp
    to the server's ``mahavishnu_pool_spawn`` tool — the same wire shape the
    SessionStart bootstrap hook uses for ``pool_bootstrap``. If the
    server is unreachable (e.g. running standalone with no MCP
    process), the CLI falls back to a transient in-process
    MahavishnuApp spawn with a clear warning. The transient pool
    dies when the CLI exits, so it is NOT visible to future
    SessionStart bootstraps.

    Example:
        $ mahavishnu pool spawn --type mahavishnu --name local --min 2 --max 5
        $ mahavishnu pool spawn -t session-buddy -n delegated
        $ mahavishnu pool spawn -t mahavishnu -n comms --worker-type terminal-claude
    """

    # Local pre-validation (fail fast before network round-trip).
    # Mirrors the contract the MCP server enforces, so the user
    # gets a quick error message on bad input regardless of which
    # path runs.
    from mahavishnu.pools._registry import canonicalize_pool_type, list_pool_types

    canonical_pool_type = canonicalize_pool_type(pool_type)
    if canonical_pool_type not in list_pool_types():
        typer.echo(f"ERROR: Unsupported pool type: {pool_type!r}", err=True)
        typer.echo(f"Supported types: {', '.join(list_pool_types())}", err=True)
        raise typer.Exit(code=1)
    if min_workers < 1 or max_workers > 100:
        typer.echo("ERROR: Worker count must be 1 <= min <= max <= 100", err=True)
        raise typer.Exit(code=1)
    if min_workers > max_workers:
        typer.echo(
            f"ERROR: min_workers ({min_workers}) exceeds max_workers ({max_workers})",
            err=True,
        )
        raise typer.Exit(code=1)
    if not name or not isinstance(name, str):
        typer.echo("ERROR: Pool name must be a non-empty string", err=True)
        raise typer.Exit(code=1)
    if worker_type not in SPAWN_WORKER_TYPE_ALLOWLIST:
        typer.echo(f"ERROR: Unknown worker type: {worker_type!r}", err=True)
        typer.echo(SPAWN_WORKER_TYPE_ERROR_HINT, err=True)
        raise typer.Exit(code=1)

    # Try to dispatch to the live MCP server. Lazy-import httpx so
    # tests can monkeypatch ``httpx.Client`` before the function
    # body runs.
    try:
        result = _dispatch_pool_spawn_via_mcp(
            name=name,
            canonical_pool_type=canonical_pool_type,
            min_workers=min_workers,
            max_workers=max_workers,
            worker_type=worker_type,
        )
    except _MCPUnreachableError as exc:
        # Fall back to local transient spawn so operators can still
        # bring up a pool without the MCP server. The fallback
        # emits a clear warning so the operator knows the new pool
        # is NOT visible to future SessionStart bootstraps.
        typer.echo(
            f"⚠️  MCP server unreachable at {exc.mcp_url} — "
            "falling back to local transient spawn. The new pool "
            "will NOT be visible to future SessionStart bootstraps.",
            err=True,
        )
        run_sync(
            _spawn_transient(
                name=name,
                canonical_pool_type=canonical_pool_type,
                min_workers=min_workers,
                max_workers=max_workers,
                worker_type=worker_type,
            )
        )
        return
    except (
        Exception  # noqa: BLE001
    ) as exc:  # CLI entry point — broad catch is the documented contract
        typer.echo(f"❌ MCP pool_spawn failed: {exc}", err=True)
        raise typer.Exit(code=1)

    # Render the MCP response to stdout.
    status = result.get("status", "unknown")
    pool_id = result.get("pool_id", "?")
    warning = result.get("warning")
    typer.echo(f"✅ Spawned {canonical_pool_type} pool: {pool_id}")
    typer.echo(f"   Name: {name}")
    typer.echo(f"   Workers: {min_workers}-{max_workers}")
    typer.echo(f"   Worker type: {worker_type}")
    if status == "warning" and warning:
        typer.echo(f"   ⚠️  {warning}")
    if status == "failed":
        typer.echo(f"   ❌ {result.get('error', 'unknown error')}", err=True)
        raise typer.Exit(code=1)


class _MCPUnreachableError(Exception):
    """Raised when the live MCP server cannot be reached for a
    mahavishnu_pool_spawn dispatch. The CLI catches this and falls back to a
    transient in-process spawn. Carries the URL we tried so the
    warning message is actionable.
    """

    def __init__(self, mcp_url: str) -> None:
        super().__init__(f"MCP server unreachable at {mcp_url}")
        self.mcp_url = mcp_url


def _dispatch_pool_spawn_via_mcp(
    *,
    name: str,
    canonical_pool_type: str,
    min_workers: int,
    max_workers: int,
    worker_type: str,
) -> dict[str, Any]:
    """Dispatch mahavishnu_pool_spawn to the live MCP server over JSON-RPC 2.0.

    The MCP server uses FastMCP's streamable-HTTP transport, which
    requires an ``initialize`` JSON-RPC handshake before any
    ``tools/call``. The handshake returns an ``mcp-session-id``
    header; every subsequent call on the logical session must
    echo that header. Skipping the handshake returns HTTP 400
    "Missing session ID" — exactly the failure mode that the
    SessionStart hook's wire helper
    (``.claude/hooks/_bodai_mcp_client.py``) was extracted to
    fix. The CLI's ``_main_cli.py`` lives outside the
    ``.claude/hooks/`` directory so it can't import the sibling
    helper directly; the wire shape is small and stable, so we
    inline it here.

    Lazily imports ``httpx`` so the test suite can monkeypatch
    ``httpx.Client`` before the function body runs. Raises
    :class:`_MCPUnreachableError` when the server cannot be
    reached (so the CLI can fall back) and re-raises other errors
    verbatim for the CLI to surface.
    """
    import json
    import os
    import uuid

    import httpx

    mcp_url = os.environ.get("MAHAVISHNU_MCP_URL", "http://localhost:8680/mcp")
    common_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }

    # Step 1: ``initialize`` handshake. The server returns 200 + a
    # ``mcp-session-id`` header that ALL subsequent calls on this
    # logical session must echo. Skipping this step returns HTTP
    # 400 "Missing session ID" — the bug this commit fixes.
    initialize_body = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "mahavishnu-cli", "version": "0.3.2"},
        },
    }
    try:
        with httpx.Client() as client:
            init_response = client.post(
                mcp_url, json=initialize_body, headers=common_headers, timeout=10.0
            )
            init_response.raise_for_status()
            session_id = init_response.headers.get("mcp-session-id")
            if not session_id:
                # Some FastMCP configurations may not require a
                # session id (e.g. stateless mode). Proceed
                # without it; the tools/call will fail with 400 if
                # the server actually requires one.
                session_id = ""

            # Step 2: ``tools/call`` with the session id echoed.
            body = {
                "jsonrpc": "2.0",
                "id": "cli-pool-spawn",
                "method": "tools/call",
                "params": {
                    "name": "mahavishnu_pool_spawn",
                    "arguments": {
                        "name": name,
                        "pool_type": canonical_pool_type,
                        "min_workers": min_workers,
                        "max_workers": max_workers,
                        "worker_type": worker_type,
                    },
                },
            }
            call_headers = dict(common_headers)
            if session_id:
                call_headers["mcp-session-id"] = session_id
            response = client.post(
                mcp_url, json=body, headers=call_headers, timeout=10.0
            )
            response.raise_for_status()
            # The MCP server returns SSE-shaped responses even for
            # tools/call. Parse the ``data:`` line if present;
            # otherwise treat the whole body as JSON.
            text = response.text
            for line in text.splitlines():
                if line.startswith("data:"):
                    payload = line[len("data:") :].strip()
                    break
            else:
                payload = text.strip()
            data = json.loads(payload)
    except (
        httpx.ConnectError,
        httpx.TimeoutException,
        httpx.RemoteProtocolError,
        ConnectionError,
        OSError,
    ) as exc:
        raise _MCPUnreachableError(mcp_url) from exc

    if "error" in data:
        err = data["error"]
        raise RuntimeError(f"{err.get('code', '?')}: {err.get('message', err)}")

    result = data.get("result", {})
    # FastMCP returns the tool payload under ``structuredContent``;
    # fall back to ``content[0].text`` for older servers.
    payload: dict[str, Any] = {}
    if isinstance(result, dict):
        if "structuredContent" in result and isinstance(
            result["structuredContent"], dict
        ):
            payload = result["structuredContent"]
        else:
            content = result.get("content")
            if isinstance(content, list) and content:
                first = content[0]
                if isinstance(first, dict) and "text" in first:
                    try:
                        payload = json.loads(first["text"])
                    except json.JSONDecodeError, TypeError:
                        payload = {}
    return payload


async def _spawn_transient(
    *,
    name: str,
    canonical_pool_type: str,
    min_workers: int,
    max_workers: int,
    worker_type: str,
) -> None:
    """Legacy fallback: build a transient MahavishnuApp and spawn
    locally. Used only when the live MCP server is unreachable
    (e.g. operator ran the CLI on a host with no launchd plist
    running the server). The transient pool dies when the CLI
    exits — operators relying on SessionStart bootstrap must
    bring the MCP server up first.
    """
    from .pools import PoolConfig, PoolManager
    from .terminal.manager import TerminalManager

    maha_app = MahavishnuApp()

    if not getattr(maha_app.config, "pools_enabled", True):
        typer.echo("ERROR: Pool management is disabled", err=True)
        raise typer.Exit(code=1)

    terminal_mgr = await TerminalManager.create(
        maha_app.config,
        mcp_client=_resolve_crow_mcp_client(maha_app.config),
    )

    from .mcp.protocols.message_bus import MessageBus

    message_bus = MessageBus()
    pool_mgr = PoolManager(
        terminal_manager=terminal_mgr,
        session_buddy_client=maha_app.session_buddy,
        message_bus=message_bus,
        caller_quota=getattr(maha_app.config, "caller_quota", None),
        workflow_state_manager=getattr(maha_app, "workflow_state_manager", None),
    )

    config = PoolConfig(
        name=name,
        pool_type=canonical_pool_type,
        min_workers=min_workers,
        max_workers=max_workers,
        worker_type=worker_type,
    )

    try:
        pool_id = await pool_mgr.spawn_pool(canonical_pool_type, config)
        typer.echo(f"✅ Spawned (transient) {canonical_pool_type} pool: {pool_id}")
        typer.echo(f"   Name: {name}")
        typer.echo(f"   Workers: {min_workers}-{max_workers}")
        typer.echo(f"   Worker type: {worker_type}")
    except (
        Exception  # noqa: BLE001
    ) as e:  # CLI entry point — broad catch is the documented contract
        typer.echo(f"❌ Failed to spawn pool: {e}", err=True)
        raise typer.Exit(code=1)


@pool_app.command("list")
def pool_list() -> None:
    """List all active pools.

    Example:
        $ mahavishnu pool list
    """

    async def _list():
        maha_app = MahavishnuApp()

        if not hasattr(maha_app, "pool_manager") or maha_app.pool_manager is None:
            typer.echo("No pool manager initialized")
            raise typer.Exit(code=1)

        try:
            pools = await maha_app.pool_manager.list_pools()

            if not pools:
                typer.echo("No active pools")
                return

            typer.echo(f"Active pools: {len(pools)}\n")
            for pool in pools:
                typer.echo(f"  📦 {pool['pool_id']}")
                typer.echo(f"     Type: {pool['pool_type']}")
                typer.echo(f"     Name: {pool['name']}")
                typer.echo(f"     Status: {pool['status']}")
                typer.echo(
                    f"     Workers: {pool['workers']} ({pool['min_workers']}-{pool['max_workers']})"
                )
                typer.echo("")

        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"❌ Failed to list pools: {e}", err=True)
            raise typer.Exit(code=1)

    run_sync(_list())


@pool_app.command("execute")
def pool_execute(
    pool_id: str = typer.Argument(..., help="Pool ID to execute on"),
    prompt: str = typer.Option(..., "--prompt", "-p", help="Task prompt"),
    timeout: int = typer.Option(
        300, "--timeout", "-T", min=30, max=3600, help="Timeout in seconds"
    ),
) -> None:
    """Execute task on specific pool.

    Example:
        $ mahavishnu pool execute pool_abc --prompt "Write Python code"
    """

    async def _execute():
        maha_app = MahavishnuApp()

        if not hasattr(maha_app, "pool_manager") or maha_app.pool_manager is None:
            typer.echo("No pool manager initialized")
            raise typer.Exit(code=1)

        try:
            result = await maha_app.pool_manager.execute_on_pool(
                pool_id,
                {"prompt": prompt, "timeout": timeout},
            )

            typer.echo(f"✅ Task completed on pool: {pool_id}")
            typer.echo(f"   Status: {result['status']}")
            if result.get("output"):
                typer.echo(f"   Output:\n{result['output']}")
            if result.get("error"):
                typer.echo(f"   Error: {result['error']}")

        except ValueError as e:
            typer.echo(f"❌ {e}", err=True)
            raise typer.Exit(code=1)
        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"❌ Failed to execute task: {e}", err=True)
            raise typer.Exit(code=1)

    run_sync(_execute())


@pool_app.command("route")
def pool_route(
    prompt: str = typer.Option(..., "--prompt", "-p", help="Task prompt"),
    selector: str = typer.Option(
        "capability_score",
        "--selector",
        "-s",
        help="Conductor selector (capability_score, random, least_loaded, round_robin)",
    ),
    timeout: int = typer.Option(
        300, "--timeout", "-T", min=30, max=3600, help="Timeout in seconds"
    ),
) -> None:
    """Plan and emit a capability DAG (replaces legacy PoolManager.route_task).

    Example:
        $ mahavishnu pool route --prompt "Write tests" --selector capability_score
    """

    async def _route():
        from mahavishnu.core.capabilities import CapabilitySpec, SelectorStrategy
        from mahavishnu.core.conductor import (
            effective_strategy,
            plan,
            resolve_with_report,
        )
        from mahavishnu.core.model_routing import classify_task, resolve_model_id
        from mahavishnu.engines import load_engine_registrations

        maha_app = MahavishnuApp()

        try:
            try:
                selector_strategy = SelectorStrategy(selector)
            except ValueError as exc:
                valid = ", ".join(sorted(s.value for s in SelectorStrategy))
                raise ValueError(
                    f"unknown selector {selector!r}; valid: {valid}"
                ) from exc
            spec = CapabilitySpec(
                requires=["engine:durable-flow"],
                prompt=prompt,
                selector=selector_strategy,
                trace_id="0" * 32,
            )
            engines = load_engine_registrations(maha_app.config)
            candidates, unavailable = resolve_with_report(spec, engines)
            dag = plan(
                spec,
                candidates,
                trace_id=spec.trace_id or "0" * 32,
                unavailable=unavailable,
            )
            effective = effective_strategy(selector_strategy)

            # Report the model each dispatch is routed to, so an operator
            # can see which model will serve a pool route without reading
            # the worker logs.
            category = classify_task(prompt)
            model = resolve_model_id(category)

            typer.echo(
                f"✅ Planned DAG (selector={selector_strategy.value}, "
                f"effective_selector={effective.value}, timeout={timeout}s)"
            )
            typer.echo(f"   Nodes: {len(dag.nodes)}")
            typer.echo(f"   Edges: {len(dag.edges)}")
            for n in dag.nodes:
                node_strategy = n.strategy if n.strategy is not None else effective
                typer.echo(
                    f"   • {n.node_id} → engine={n.engine_id} "
                    f"capability={n.capability_id} "
                    f"strategy={node_strategy.value} model={model}"
                )

        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"❌ Failed to plan capability DAG: {e}", err=True)
            raise typer.Exit(code=1)

    run_sync(_route())


@pool_app.command("scale")
def pool_scale(
    pool_id: str = typer.Argument(..., help="Pool ID to scale"),
    target: int = typer.Option(
        ..., "--target", "-t", min=1, max=100, help="Target worker count"
    ),
) -> None:
    """Scale pool to target worker count.

    Example:
        $ mahavishnu pool scale pool_abc --target 10
    """

    async def _scale():
        maha_app = MahavishnuApp()

        if not hasattr(maha_app, "pool_manager") or maha_app.pool_manager is None:
            typer.echo("No pool manager initialized")
            raise typer.Exit(code=1)

        try:
            pool = maha_app.pool_manager._pools.get(pool_id)
            if not pool:
                typer.echo(f"❌ Pool not found: {pool_id}", err=True)
                raise typer.Exit(code=1)

            await pool.scale(target)
            typer.echo(f"✅ Scaled pool {pool_id} to {target} workers")
            typer.echo(f"   Current workers: {len(pool._workers)}")

        except NotImplementedError as e:
            typer.echo(f"❌ {e}", err=True)
            raise typer.Exit(code=1)
        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"❌ Failed to scale pool: {e}", err=True)
            raise typer.Exit(code=1)

    run_sync(_scale())


@pool_app.command("close")
def pool_close(
    pool_id: str = typer.Argument(..., help="Pool ID to close"),
) -> None:
    """Close a specific pool.

    Example:
        $ mahavishnu pool close pool_abc
    """

    async def _close():
        maha_app = MahavishnuApp()

        if not hasattr(maha_app, "pool_manager") or maha_app.pool_manager is None:
            typer.echo("No pool manager initialized")
            raise typer.Exit(code=1)

        try:
            await maha_app.pool_manager.close_pool(pool_id)
            typer.echo(f"✅ Closed pool: {pool_id}")

        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"❌ Failed to close pool: {e}", err=True)
            raise typer.Exit(code=1)

    run_sync(_close())


@pool_app.command("close-all")
def pool_close_all() -> None:
    """Close all active pools.

    Example:
        $ mahavishnu pool close-all
    """

    async def _close_all():
        maha_app = MahavishnuApp()

        if not hasattr(maha_app, "pool_manager") or maha_app.pool_manager is None:
            typer.echo("No pool manager initialized")
            raise typer.Exit(code=1)

        try:
            await maha_app.pool_manager.close_all()
            typer.echo("✅ All pools closed")

        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"❌ Failed to close pools: {e}", err=True)
            raise typer.Exit(code=1)

    run_sync(_close_all())


@pool_app.command("health")
def pool_health() -> None:
    """Get health status of all pools.

    Example:
        $ mahavishnu pool health
    """

    async def _health():
        maha_app = MahavishnuApp()

        if not hasattr(maha_app, "pool_manager") or maha_app.pool_manager is None:
            typer.echo("No pool manager initialized")
            raise typer.Exit(code=1)

        try:
            health = await maha_app.pool_manager.health_check()

            typer.echo(f"Pool Manager Health: {health['status']}")
            typer.echo(f"Active pools: {health['pools_active']}\n")

            if health.get("pools"):
                for pool in health["pools"]:
                    status_emoji = "✅" if pool["status"] == "running" else "⚠️"
                    typer.echo(f"  {status_emoji} {pool['pool_id']}")
                    typer.echo(f"     Type: {pool['pool_type']}")
                    typer.echo(f"     Workers: {pool['workers']}")
                    typer.echo("")

        except (
            Exception  # noqa: BLE001
        ) as e:  # CLI entry point — broad catch is the documented contract
            typer.echo(f"❌ Failed to get health: {e}", err=True)
            raise typer.Exit(code=1)

    run_sync(_health())


@app.command("shell")
def shell_cmd() -> None:
    """Start the interactive admin shell for debugging and monitoring.

    Provides an IPython environment pre-configured with:
    - Workflow status display (ps, top, errors)
    - Log viewing and filtering
    - Repository inspection
    - Magic commands (%repos, %workflow)

    Example:
        $ mahavishnu shell
        Mahavishnu> ps()              # Show all workflows
        Mahavishnu> top()             # Show active workflows
        Mahavishnu> errors(5)         # Show recent errors
        Mahavishnu> %repos            # List repositories
    """

    async def _shell():
        from .shell import MahavishnuShell

        maha_app = MahavishnuApp()

        # Check if shell is enabled
        if not getattr(maha_app.config, "shell_enabled", True):
            typer.echo("ERROR: Admin shell is disabled")
            raise typer.Exit(code=1)

        # Create and start shell
        shell = MahavishnuShell(maha_app)
        shell.start()

    run_sync(_shell())


@app.command("dashboard")
def dashboard_cmd() -> None:
    """Launch the read-only ecosystem dashboard (Textual TUI).

    Provides twelve screens: Overview, Sweep, Routing, Alerts, Reviews, Session,
    Recovery, Approvals, Files, Events, Agno, Trace.

    Example:
        $ mahavishnu dashboard
    """
    try:
        from mahavishnu.tui.app import DashboardApp
    except ImportError:
        typer.echo("ERROR: textual not installed. Install with: uv sync --group tui")
        raise typer.Exit(code=1) from None

    app = DashboardApp()
    app.run()


if __name__ == "__main__":
    app()
