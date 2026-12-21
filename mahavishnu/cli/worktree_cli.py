"""CLI commands for worktree management."""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any, Literal

import typer
import yaml

from mahavishnu.core.async_patterns import run_sync

from ..core.app import MahavishnuApp
from ..core.config import MahavishnuSettings
from ..core.errors import MahavishnuError
from ..core.worktree_prune_merged import (
    WorktreePruner,
    WorktreePruneResult,
    classify_merge_status,
    find_merged_worktrees,
    owning_repo_path,
)
from ..core.worktree_scan import scan_worktrees_with_status
from ..core.worktree_session_registry import SessionWorktreeRegistry

__all__ = [
    "WorktreePruneResult",
    "WorktreePruner",
    "classify_merge_status",
    "find_merged_worktrees",
    "worktree_app",
]

worktree_app = typer.Typer(help="Manage git worktrees across the ecosystem")

#: Failures while pruning one repo's worktree metadata: config lookup
#: (``MahavishnuError``), filesystem/subprocess I/O (``OSError``), and
#: malformed paths or process results (``RuntimeError``/``ValueError``).
_PRUNE_ERRORS: tuple[type[Exception], ...] = (
    MahavishnuError,
    OSError,
    RuntimeError,
    ValueError,
)


def _run_async(coro):
    """Run async coroutine.

    Args:
        coro: Async coroutine to execute

    Returns:
        Result of the coroutine execution
    """
    return run_sync(coro)


@worktree_app.command("create")
def create_worktree(
    repo_nickname: str = typer.Argument(..., help="Repository nickname"),
    branch: str = typer.Argument(..., help="Branch name"),
    name: str = typer.Option(None, "--name", "-n", help="Custom worktree name"),
    create_branch: bool = typer.Option(
        False, "--create-branch", "-b", help="Create branch if doesn't exist"
    ),
):
    """Create a new worktree with safety checks."""

    async def _create():
        app = MahavishnuApp.load()

        # Initialize worktree coordinator
        await app.initialize_worktree_coordinator()

        if not app.worktree_coordinator:
            typer.echo("❌ WorktreeCoordinator not available")
            raise typer.Exit(code=1)

        result = await app.worktree_coordinator.create_worktree(
            repo_nickname=repo_nickname,
            branch=branch,
            worktree_name=name,
            create_branch=create_branch,
            user_id=None,  # CLI user
        )

        if result.get("success"):
            typer.echo(f"✅ Created worktree: {result.get('worktree_path', 'N/A')}")
        else:
            typer.echo(f"❌ Failed: {result.get('error', 'Unknown error')}", err=True)
            raise typer.Exit(code=1)

    _run_async(_create())


@worktree_app.command("remove")
def remove_worktree(
    repo_nickname: str = typer.Argument(..., help="Repository nickname"),
    worktree_path: str = typer.Argument(..., help="Path to worktree"),
    force: bool = typer.Option(False, "--force", "-f", help="Skip safety checks"),
    force_reason: str = typer.Option(
        None,
        "--force-reason",
        "-r",
        help="Required reason when using --force with uncommitted changes",
    ),
):
    """Remove a worktree with safety validation."""

    async def _remove():
        app = MahavishnuApp.load()

        # Initialize worktree coordinator
        await app.initialize_worktree_coordinator()

        if not app.worktree_coordinator:
            typer.echo("❌ WorktreeCoordinator not available")
            raise typer.Exit(code=1)

        # Show safety status first
        status = await app.worktree_coordinator.get_worktree_safety_status(
            repo_nickname=repo_nickname,
            worktree_path=worktree_path,
        )

        if not force:
            if status.get("uncommitted_changes"):
                typer.echo("⚠️  Worktree has uncommitted changes!")
                if not typer.confirm("Continue anyway?"):
                    typer.echo("Removal cancelled")
                    raise typer.Exit()

            if status.get("dependencies"):
                dependents = status["dependencies"]
                typer.echo(f"⚠️  {len(dependents)} repos depend on this worktree:")
                for dep in dependents:
                    typer.echo(f"  - {dep}")
                if not typer.confirm("Remove anyway?"):
                    typer.echo("Removal cancelled")
                    raise typer.Exit()

        result = await app.worktree_coordinator.remove_worktree(
            repo_nickname=repo_nickname,
            worktree_path=worktree_path,
            force=force,
            force_reason=force_reason,
            user_id=None,  # CLI user
        )

        if result.get("success"):
            typer.echo(f"✅ Removed worktree: {worktree_path}")
            if result.get("backup_path"):
                typer.echo(f"💾 Backup created: {result['backup_path']}")
        else:
            error = result.get("error", "Unknown error")
            typer.echo(f"❌ Failed: {error}", err=True)
            raise typer.Exit(code=1)

    _run_async(_remove())


@worktree_app.command("list")
def list_worktrees(
    repo: str = typer.Option(None, "--repo", "-r", help="Filter by repository"),
):
    """List worktrees across ecosystem."""

    async def _list():
        app = MahavishnuApp.load()

        # Initialize worktree coordinator
        await app.initialize_worktree_coordinator()

        if not app.worktree_coordinator:
            typer.echo("❌ WorktreeCoordinator not available")
            raise typer.Exit(code=1)

        result = await app.worktree_coordinator.list_worktrees(repo_nickname=repo)

        if result.get("success"):
            worktrees = result.get("worktrees", [])
            total = result.get("total_count", len(worktrees))
            typer.echo(f"📋 Worktrees ({total} total):")
            for wt in worktrees:
                # The existence is read from the PATH, not from an
                # ``exists`` field on the entry: no provider supplies
                # one, so ``wt.get("exists")`` was always None and
                # every worktree was marked ❌. That went unnoticed
                # while the listing was always empty -- the provider's
                # porcelain parser matched nothing git emits, so the
                # command reported "0 total" and the loop never ran.
                status_icon = "✅" if Path(wt["path"]).exists() else "❌"
                # A detached worktree reports no branch (None), the
                # convention ``worktree_scan`` already uses.
                branch = wt.get("branch") or "(detached)"
                typer.echo(f"  {status_icon} {wt['path']} ({branch})")
        else:
            typer.echo(f"❌ Failed: {result.get('error', 'Unknown error')}", err=True)
            raise typer.Exit(code=1)

    _run_async(_list())


@worktree_app.command("prune")
def prune_worktrees(
    repo_nickname: str = typer.Argument(..., help="Repository nickname"),
):
    """Prune stale worktree references."""

    async def _prune():
        app = MahavishnuApp.load()

        # Initialize worktree coordinator
        await app.initialize_worktree_coordinator()

        if not app.worktree_coordinator:
            typer.echo("❌ WorktreeCoordinator not available")
            raise typer.Exit(code=1)

        result = await app.worktree_coordinator.prune_worktrees(repo_nickname)

        if result.get("success"):
            count = result.get("pruned_count", 0)
            typer.echo(f"✅ Pruned {count} stale worktrees")
        else:
            typer.echo(f"❌ Failed: {result.get('error', 'Unknown error')}", err=True)
            raise typer.Exit(code=1)

    _run_async(_prune())


@worktree_app.command("safety-status")
def safety_status(
    repo_nickname: str = typer.Argument(..., help="Repository nickname"),
    worktree_path: str = typer.Argument(..., help="Path to worktree"),
):
    """Get safety status for a worktree before removal."""

    async def _status():
        app = MahavishnuApp.load()

        # Initialize worktree coordinator
        await app.initialize_worktree_coordinator()

        if not app.worktree_coordinator:
            typer.echo("❌ WorktreeCoordinator not available")
            raise typer.Exit(code=1)

        status = await app.worktree_coordinator.get_worktree_safety_status(
            repo_nickname=repo_nickname,
            worktree_path=worktree_path,
        )

        typer.echo(f"🔍 Safety Status for {worktree_path}:")
        typer.echo(
            f"   Uncommitted changes: {'⚠️ Yes' if status.get('uncommitted_changes') else '✅ No'}"
        )
        typer.echo(
            f"   Is valid worktree: {'✅ Yes' if status.get('is_valid_worktree') else '❌ No'}"
        )
        typer.echo(
            f"   Path is safe: {'✅ Yes' if status.get('path_safe') else '❌ No'}"
        )

        dependencies = status.get("dependencies", [])
        if dependencies:
            typer.echo(f"   Dependencies found: {len(dependencies)}")
            for dep in dependencies:
                typer.echo(f"     - {dep}")
        else:
            typer.echo("   ✅ No blocking dependencies")

    _run_async(_status())


@worktree_app.command("provider-health")
def provider_health():
    """Check health of all worktree providers."""

    async def _health():
        app = MahavishnuApp.load()

        # Initialize worktree coordinator
        await app.initialize_worktree_coordinator()

        if not app.worktree_coordinator:
            typer.echo("❌ WorktreeCoordinator not available")
            raise typer.Exit(code=1)

        health_status = await app.worktree_coordinator.get_provider_health()

        typer.echo("🏥 Worktree Provider Health:")
        for provider_name, status in health_status.items():
            if status.get("healthy"):
                typer.echo(f"  ✅ {provider_name}: Healthy")
            else:
                typer.echo(f"  ❌ {provider_name}: Unhealthy")
                if status.get("error"):
                    typer.echo(f"     Error: {status['error']}")

    _run_async(_health())


def _worktree_repo_manager(app):
    """Resolve the repository manager across app compatibility surfaces."""
    direct = getattr(app, "repo_manager", None)
    if direct is not None:
        return direct
    coordinator = getattr(app, "worktree_coordinator", None)
    return getattr(coordinator, "repo_manager", None)


def _configured_repos(repo_manager):
    """List configured repositories across manager API versions."""
    list_repos = getattr(repo_manager, "list_repos", None)
    if callable(list_repos):
        return list_repos()
    filter_repos = getattr(repo_manager, "filter", None)
    if callable(filter_repos):
        return filter_repos()
    return []


# ---------------------------------------------------------------------------
# prune-merged command decomposition.
# req: REQ-CX-003
#
# Each helper owns one step of the prune sweep: resolve the repos, scan
# them for candidates, and render either the dry-run preview or the
# outcome.
# ---------------------------------------------------------------------------


def _resolve_prune_repos(repo, repo_manager):
    """Resolve the repositories to scan for merged worktrees.

    Returns the single named repo when ``--repo`` was given, otherwise
    every configured repo. Exits with code 1 when the named repo is
    unknown.
    """
    if repo is not None:
        resolved = repo_manager.get_repo(repo)
        if resolved is None:
            typer.echo(f"Repo not found: {repo}", err=True)
            raise typer.Exit(code=1)
        return [resolved]
    return list(_configured_repos(repo_manager))


async def _scan_prune_candidates(
    repos,
    coordinator,
    include_dirty: bool,
    ttl_days: int,
    json_output: bool,
    only_path: Path | None = None,
):
    """Collect merged-worktree candidates across the selected repos.

    A repo whose scan raises is reported on stderr (unless JSON output
    was requested) and skipped, so one bad repo does not abort the whole
    sweep. A repo without a canonical nickname is fatal -- but only for
    a repo this sweep actually has to scan.

    ``only_path`` names ONE worktree. The repos that cannot contain it
    are skipped entirely, and the repository that does contain it is
    scanned for that path alone. Scanning is where the cost is: a
    worktree costs a handful of git subprocesses to classify
    (``git status`` alone measured 0.26 s), so a fleet-wide sweep that
    is later filtered down to one path still paid for every worktree in
    every repository. Measured: 83.9 s for a fleet-wide dry run, 39.5 s
    with the path filter applied afterwards, against roughly a second
    once the scan itself is scoped.

    Under ``--path`` the leniency is withdrawn, because the whole
    result rests on ONE repository's scan: a scan that raises is an
    unknown answer, not "there is nothing to do", and the run exits
    non-zero. The same applies to a ``--path`` that no repository owns
    -- an ERROR, not an empty result. The merge cycle's cleanup treats
    a zero return code as ``cleanup_performed: true``; a silent no-op
    would have the merge report a cleanup that never happened while the
    worktree stayed on disk.
    """
    registry = SessionWorktreeRegistry()

    def registry_lookup(worktree_path: str) -> str | None:
        wanted = Path(worktree_path).resolve()
        for entry in registry.list_active(state=None):
            recorded = entry.get("worktree_path")
            if not recorded:
                continue
            # RESOLVED on both sides: the candidate's path is resolved
            # and the registry records its own spelling, and the TTL
            # guard must not degrade to a no-op over two spellings of
            # one path.
            if Path(recorded).resolve() == wanted:
                return entry.get("last_seen_at") or entry.get("abandoned_at")
        return None

    # The owner is loop-invariant: the worktree does not change hands
    # between repositories, and the owner is asked of GIT rather than
    # inferred from the path -- a worktree lives outside its
    # repository's directory, so the path's parents say nothing.
    owner: Path | None = None
    if only_path is not None:
        resolved_owner = owning_repo_path(only_path)
        if resolved_owner is None:
            typer.echo(f"No repository owns the worktree at {only_path}", err=True)
            raise typer.Exit(code=1)
        owner = resolved_owner

    candidates = []
    owner_scanned = False
    for repo_info in repos:
        if only_path is not None:
            # Only the repository that OWNS the worktree can hold it.
            if owner is None or Path(repo_info.path).resolve() != owner:
                continue
            owner_scanned = True
        if not getattr(repo_info, "nickname", None):
            typer.echo(f"Repo has no canonical nickname: {repo_info.name}", err=True)
            raise typer.Exit(code=1)
        try:
            found = find_merged_worktrees(
                Path(repo_info.path),
                repo_nickname=repo_info.nickname,
                coordinator=coordinator,
                include_dirty=include_dirty,
                ttl_days=ttl_days,
                registry_lookup=registry_lookup,
                only_path=only_path,
            )
            candidates.extend(await found if inspect.isawaitable(found) else found)
        except Exception as exc:  # CLI entry point — broad catch is the documented contract  # noqa: BLE001, RUF100
            if only_path is not None:
                # Under --path the whole result rests on ONE
                # repository's scan, and this is the OWNING
                # repository: a failure here means the answer is
                # unknown, not that there is nothing to do. The
                # merge cycle reads a zero exit code as "cleanup
                # performed", so the run has to fail -- and the
                # diagnostic is emitted even under --json, because
                # the JSON payload would otherwise be the only
                # thing on stdout and it would look like an empty
                # sweep.
                typer.echo(f"Error scanning {repo_info.nickname}: {exc}", err=True)
                raise typer.Exit(code=1)
            # The fleet sweep stays LENIENT -- one unreadable
            # repository does not abort the other twenty-five -- but
            # the diagnostic is emitted in BOTH modes. stderr cannot
            # corrupt the JSON stdout contract, and suppressing the
            # message made a --json fleet sweep read as "this
            # repository has no worktrees": a short candidate list
            # with no explanation anywhere.
            typer.echo(f"Error scanning {repo_info.nickname}: {exc}", err=True)
    if only_path is not None and not owner_scanned:
        typer.echo(
            f"No configured repository owns the worktree at {only_path} "
            f"(git reports {owner})",
            err=True,
        )
        raise typer.Exit(code=1)
    return candidates


def _emit_prune_dry_run(candidates, json_output: bool) -> None:
    """Print the dry-run preview of the worktrees that would be removed."""
    payload = {
        "candidates": [
            {
                "branch": c.branch,
                "repo_nickname": c.repo_nickname,
                "worktree_path": str(c.worktree_path),
                "behind": c.behind,
                "merge_status": c.merge_status,
                "dirty_status": c.dirty_status,
                "last_touched_at": c.last_touched_at,
            }
            for c in candidates
        ],
        "would_remove": len(candidates),
    }
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
        return
    typer.echo(f"Would remove {len(candidates)} merged worktree(s):")
    for candidate in candidates:
        typer.echo(
            f"  {'✅' if candidate.is_clean else '⚠️'} {candidate.branch}  {candidate.worktree_path}  behind={candidate.behind}"
        )


def _emit_prune_results(results, json_output: bool) -> None:
    """Print the outcome of the prune operation."""
    if json_output:
        typer.echo(
            json.dumps(
                {
                    "removed_count": sum(result.success for result in results),
                    "failed_count": sum(not result.success for result in results),
                    "results": [
                        {
                            "branch": result.candidate.branch,
                            "worktree_path": str(result.candidate.worktree_path),
                            "success": result.success,
                            "backup_path": result.backup_path,
                            "error": result.error,
                            "escalated": result.escalated,
                        }
                        for result in results
                    ],
                },
                indent=2,
            )
        )
        return
    for result in results:
        typer.echo(
            f"{'✅' if result.success else '❌'} {result.candidate.branch}  {result.candidate.worktree_path}"
        )
        if result.backup_path:
            typer.echo(f"   Backup: {result.backup_path}")
        if result.error:
            typer.echo(f"   Error: {result.error}")
    typer.echo(
        f"Removed {sum(result.success for result in results)}/{len(results)} worktree(s)."
    )


@worktree_app.command("prune-merged")
def prune_merged_worktrees(
    repo: str | None = typer.Option(
        None,
        "--repo",
        "-r",
        help="Limit to one repo nickname (default: all configured repos)",
    ),
    ttl_days: int = typer.Option(
        0, "--ttl-days", min=0, help="Only consider worktrees last touched > N days ago"
    ),
    only_path: str | None = typer.Option(
        None,
        "--path",
        help="Only consider this one worktree path (used by the merge cycle)",
    ),
    include_dirty: bool = typer.Option(
        False,
        "--include-dirty",
        help="Also remove merged worktrees with working-tree noise",
    ),
    force_reason: str | None = typer.Option(
        None,
        "--force-reason",
        help="Required when --include-dirty is set; logged to audit trail",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="List candidates without removing anything"
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Emit machine-readable JSON"
    ),
    trigger: str = typer.Option("cli", "--trigger", hidden=True),
) -> None:
    """Prune worktrees whose branch is fully merged into main."""

    async def _run() -> None:
        app = MahavishnuApp.load()
        await app.initialize_worktree_coordinator()
        coordinator = app.worktree_coordinator
        if coordinator is None:
            typer.echo("WorktreeCoordinator not available", err=True)
            raise typer.Exit(code=1)

        repo_manager = _worktree_repo_manager(app)
        if repo_manager is None:
            typer.echo("Repository manager not available", err=True)
            raise typer.Exit(code=1)
        if include_dirty and not force_reason:
            typer.echo("force_reason is required when --include-dirty is set", err=True)
            raise typer.Exit(code=1)

        repos = _resolve_prune_repos(repo, repo_manager)
        resolved_only_path = (
            Path(only_path).expanduser().resolve() if only_path is not None else None
        )
        if resolved_only_path is not None and not resolved_only_path.exists():
            # Nothing to do: the worktree is not there, so the desired
            # end state is already reached. This is the ONE answer
            # that may exit zero. A path that EXISTS but that git
            # cannot attribute is a different case -- an unknown
            # answer -- and is still an error below.
            typer.echo(
                json.dumps({"candidates": [], "would_remove": 0})
                if json_output
                else f"No worktree at {resolved_only_path}; nothing to remove."
            )
            return
        candidates = await _scan_prune_candidates(
            repos,
            coordinator,
            include_dirty,
            ttl_days,
            json_output,
            only_path=resolved_only_path,
        )

        if not candidates:
            if (
                resolved_only_path is not None
                and not dry_run
                and resolved_only_path.exists()
            ):
                # The third unknown answer. The scan ran and SUCCEEDED,
                # but it produced no candidate for the one worktree
                # that was named -- the worktree is still on disk and
                # was not removed. That is not "there was nothing to
                # do": the caller asked for a removal that did not
                # happen. A dry run is exempt, because there the
                # answer to "what would you remove?" is legitimately
                # "nothing".
                typer.echo(
                    f"No removal candidate for {resolved_only_path}: it still "
                    f"exists, but the classifier did not mark it as a "
                    f"merged, clean worktree.",
                    err=True,
                )
                raise typer.Exit(code=1)
            typer.echo(
                json.dumps({"candidates": [], "would_remove": 0})
                if json_output
                else "No merged worktrees to remove."
            )
            return
        if dry_run:
            _emit_prune_dry_run(candidates, json_output)
            return

        results = await WorktreePruner(coordinator=coordinator).remove(
            candidates,
            force_reason=force_reason,
            trigger=trigger,
            ttl_days=ttl_days,
            include_dirty=include_dirty,
        )
        _emit_prune_results(results, json_output)
        if any(not result.success for result in results):
            raise typer.Exit(code=1)

    _run_async(_run())


async def _prune_stale_metadata_for_repos(
    coordinator: Any,
    repos: list[Any],
    dry_run: bool,
) -> list[dict[str, Any]]:
    """Prune stale worktree metadata across the selected repos.

    A repo whose prune raises is reported on stderr and skipped, so one
    bad repo does not abort the whole sweep. A repo without a canonical
    nickname is reported and skipped.
    """
    all_results: list[dict[str, Any]] = []
    for repo_info in repos:
        if not getattr(repo_info, "nickname", None):
            typer.echo(
                f"Repo has no canonical nickname: {repo_info.name}",
                err=True,
            )
            continue
        try:
            result = await coordinator.prune_stale_metadata(
                repo_info.nickname,
                dry_run=dry_run,
            )
        except _PRUNE_ERRORS as exc:  # report this repo and continue sweep
            typer.echo(
                f"Error pruning stale metadata for {repo_info.nickname}: {exc}",
                err=True,
            )
            continue
        all_results.append(result)
    return all_results


def _render_prune_stale_results(
    all_results: list[dict[str, Any]],
    dry_run: bool,
    json_output: bool,
) -> None:
    """Print the outcome of the stale-metadata prune."""
    if json_output:
        typer.echo(
            json.dumps(
                {
                    "dry_run": dry_run,
                    "results": all_results,
                    "total_removed": sum(
                        r.get("removed_count", 0) for r in all_results
                    ),
                },
                indent=2,
            )
        )
        return

    total_removed = sum(r.get("removed_count", 0) for r in all_results)
    total_locked = sum(len(r.get("skipped_locked", [])) for r in all_results)
    prefix = "[DRY-RUN] " if dry_run else ""
    typer.echo(
        f"{prefix}stale-metadata prune: removed={total_removed} "
        f"locked={total_locked} repos={len(all_results)}"
    )
    for r in all_results:
        typer.echo(
            f"  {r['repo_nickname']}: removed={r['removed_count']} "
            f"locked_skipped={len(r.get('skipped_locked', []))}"
        )
        for entry in r.get("removed", []):
            typer.echo(
                f"    - {entry['metadata']}  "
                f"worktree={entry['worktree_path']}  "
                f"branch={entry['branch']}"
            )
        for locked in r.get("skipped_locked", []):
            typer.echo(f"    ! skipped (locked): {locked}")


@worktree_app.command("prune-stale-metadata")
def prune_stale_metadata(
    repo: str | None = typer.Option(
        None,
        "--repo",
        "-r",
        help="Limit to one repo nickname (default: all configured repos)",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="List candidates without removing anything"
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Emit machine-readable JSON"
    ),
):
    """Remove worktree metadata whose working tree is missing on disk.

    Closes the gap left by ``git worktree prune``: when a worktree
    directory is deleted out-of-band (e.g., operator ``rm -rf``) but
    ``.git/worktrees/<name>/`` survives, plain prune leaves the entry
    in place. This command walks the metadata directory, removes the
    entries whose working-tree path is missing, and force-deletes the
    matching branch ref.

    Locked entries (those with a ``<name>/locked`` file) are skipped —
    operators must ``git worktree unlock`` first.
    """

    async def _run() -> None:
        app = MahavishnuApp.load()
        await app.initialize_worktree_coordinator()
        coordinator = app.worktree_coordinator
        if coordinator is None:
            typer.echo("WorktreeCoordinator not available", err=True)
            raise typer.Exit(code=1)

        repo_manager = _worktree_repo_manager(app)
        if repo_manager is None:
            typer.echo("Repository manager not available", err=True)
            raise typer.Exit(code=1)

        repos = _resolve_prune_repos(repo, repo_manager)

        all_results = await _prune_stale_metadata_for_repos(
            coordinator,
            repos,
            dry_run,
        )
        _render_prune_stale_results(all_results, dry_run, json_output)

    _run_async(_run())


@worktree_app.command("list-sessions")
def list_sessions(
    state: str = typer.Option(
        "active",
        "--state",
        help="Filter by state: active|abandoned (or 'all' for no filter)",
    ),
    older_than_days: int = typer.Option(
        None,
        "--older-than-days",
        help="Only show entries older than N days (by last_seen_at or abandoned_at)",
    ),
    registry_path: str = typer.Option(
        None,
        "--registry-path",
        help="Override the registry file location (default: XDG state path)",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit machine-readable JSON instead of the human-readable table",
    ),
):
    """List Claude sessions with their associated worktrees.

    Reads the SessionWorktreeRegistry (the ``session_id → worktree_path``
    map populated by ``.claude/hooks/worktree-session-isolation.py``).

    Useful for cleaning up orphaned worktrees after long sessions
    accumulate; pair with ``worktree prune-abandoned`` to actually
    remove the on-disk worktrees (always explicit, never automatic).
    """
    from pathlib import Path

    path = Path(registry_path) if registry_path else None
    registry = SessionWorktreeRegistry(path=path)

    state_filter: str | None = None if state == "all" else state
    entries = registry.list_active(
        state=state_filter,
        older_than_days=older_than_days,
    )

    if json_output:
        typer.echo(
            json.dumps(
                {
                    "filter": {"state": state, "older_than_days": older_than_days},
                    "count": len(entries),
                    "entries": entries,
                },
                indent=2,
                sort_keys=True,
                default=str,
            )
        )
        return

    if not entries:
        typer.echo(
            f"No sessions found (state={state}, older_than_days={older_than_days})"
        )
        return

    typer.echo(f"📋 Sessions ({len(entries)}):")
    for entry in entries:
        sid = entry["session_id_short"]
        wt = entry["worktree_path"]
        branch = entry["branch"]
        st = entry["state"]
        last_seen = entry.get("last_seen_at", "?")
        abandoned_at = entry.get("abandoned_at") or "—"
        icon = "✅" if st == "active" else "💤"
        typer.echo(f"  {icon} {sid}  {wt}  branch={branch}  state={st}")
        typer.echo(f"      last_seen={last_seen}  abandoned_at={abandoned_at}")


@worktree_app.command("prune-abandoned")
def prune_abandoned(
    older_than_days: int = typer.Option(
        7,
        "--older-than-days",
        help="Only prune entries abandoned at least N days ago",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Show what would be pruned without removing anything",
    ),
    registry_path: str = typer.Option(
        None,
        "--registry-path",
        help="Override the registry file location",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit machine-readable JSON instead of the human-readable summary",
    ),
):
    """Remove abandoned worktree entries from the registry.

    SAFETY: This command NEVER removes the actual git worktree on disk.
    It only removes the registry entry that tracks the worktree. To
    delete the worktree itself, run::

        mahavishnu worktree remove <repo_nickname> <worktree_path>

    Use ``--dry-run`` to preview.

    Required by the never-auto-remove safety policy (4-lens plan,
    2026-07-16) — abandoned worktrees must be explicitly cleaned up.
    """
    from pathlib import Path

    path = Path(registry_path) if registry_path else None
    registry = SessionWorktreeRegistry(path=path)

    abandoned = registry.list_active(state="abandoned", older_than_days=older_than_days)

    if json_output:
        # For --json, always do the actual remove (no --dry-run semantics
        # in machine-readable mode; the caller is responsible for dry-run
        # semantics by passing --older-than-days=large-enough).
        removed: list[str] = []
        if not dry_run:
            for entry in abandoned:
                registry.remove(entry["session_id_short"])
                removed.append(entry["session_id_short"])
        typer.echo(
            json.dumps(
                {
                    "filter": {"older_than_days": older_than_days, "dry_run": dry_run},
                    "would_remove_count": len(abandoned),
                    "removed_count": len(removed) if not dry_run else 0,
                    "removed_sessions": removed,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return

    if not abandoned:
        typer.echo(f"No abandoned sessions older than {older_than_days} days")
        return

    typer.echo(f"🧹 Found {len(abandoned)} abandoned session(s):")
    for entry in abandoned:
        sid = entry["session_id_short"]
        wt = entry["worktree_path"]
        abandoned_at = entry.get("abandoned_at", "?")
        typer.echo(f"  - {sid}  {wt}  abandoned_at={abandoned_at}")

    if dry_run:
        typer.echo("🔍 Dry run: no changes made. Re-run without --dry-run to apply.")
        return

    for entry in abandoned:
        registry.remove(entry["session_id_short"])
    typer.echo(f"✅ Removed {len(abandoned)} abandoned session(s) from the registry.")
    typer.echo(
        "⚠️  The git worktrees themselves are still on disk. To remove them, run:\n"
        "    mahavishnu worktree remove <repo_nickname> <worktree_path>"
    )


@worktree_app.command("scan")
def scan_worktrees_cli(
    repo: str = typer.Option(
        "ALL", "--repo", help="ALL or path to a single repo to scan"
    ),
    output_format: str = typer.Option(
        "text",
        "--format",
        case_sensitive=False,
        help="Output format: text or json",
    ),
    age_threshold_days: str = typer.Option(
        "30,9",
        "--age-threshold-days",
        help="Two comma-separated values: Tier A minimum, Tier C minimum",
    ),
) -> None:
    """Scan Bodai repos for stale worktrees; emit a tier-grouped report.

    Per-function cyclomatic complexity is kept under the project gate by
    delegating each phase to a focused helper (validation, manifest load,
    repo resolution, output emission).
    """
    try:
        a_thresh, c_thresh = _scan_parse_age_thresholds(age_threshold_days)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from None

    repos_path = _scan_resolve_repos_path()
    if repos_path is None:
        raise typer.Exit(code=2)

    manifest = _scan_load_manifest(repos_path)
    if manifest is None:
        raise typer.Exit(code=2)

    repo_paths, failed_repos = _scan_resolve_repo_paths(manifest.get("repos", []), repo)
    for path, reason in failed_repos:
        typer.echo(
            f"mahavishnu.worktree_scan.failed_repo: {path} ({reason})",
            err=True,
        )

    typed_format = _scan_validate_output_format(output_format)
    if typed_format is None:
        typer.echo(
            f"mahavishnu.worktree_scan.config: invalid --format: {output_format!r} "
            "(expected text|json)",
            err=True,
        )
        raise typer.Exit(code=2)

    report, driver_failed_repos = scan_worktrees_with_status(
        repo_paths=repo_paths,
        classify_merge_status_fn=classify_merge_status,
        output_format=typed_format,
        age_threshold_a=a_thresh,
        age_threshold_c=c_thresh,
    )
    _scan_emit_result(report, driver_failed_repos)
    raise typer.Exit(code=1 if (failed_repos or driver_failed_repos) else 0)


def _scan_parse_age_thresholds(raw: str) -> tuple[float, float]:
    """Parse '30,9' → (30.0, 9.0). Raises ValueError with the canonical stderr message."""
    try:
        a_str, c_str = raw.split(",", 1)
        return float(a_str), float(c_str)
    except ValueError:
        raise ValueError(
            f"mahavishnu.worktree_scan.config: invalid --age-threshold-days: {raw}"
        ) from None


def _scan_resolve_repos_path() -> Path | None:
    """Resolve the manifest path via MahavishnuSettings.

    Emits the canonical stderr message and returns None when it does not
    exist. ``settings/repos.yaml`` was retired on 2026-11-22 and is not a
    fallback.

    # Implements: REQ-FLEETREG-001
    """
    cfg = MahavishnuSettings()
    repos_path = Path(cfg.repos_path)
    if repos_path.exists():
        return repos_path
    typer.echo(
        f"mahavishnu.worktree_scan.config: {repos_path} missing",
        err=True,
    )
    return None


def _scan_load_manifest(path: Path) -> dict | None:
    """Parse the YAML manifest, emitting stderr on parse/schema error; None on failure."""
    try:
        with path.open() as f:
            manifest = yaml.safe_load(f)
    except yaml.YAMLError as exc:
        typer.echo(
            f"mahavishnu.worktree_scan.config: {path} parse error: {exc}",
            err=True,
        )
        return None
    if not isinstance(manifest, dict) or not isinstance(manifest.get("repos"), list):
        typer.echo(
            f"mahavishnu.worktree_scan.config: {path} has invalid schema (repos must be a list)",
            err=True,
        )
        return None
    return manifest


def _scan_resolve_repo_paths(
    entries: list[dict],
    repo_override: str,
) -> tuple[list[Path], list[tuple[Path, str]]]:
    """Pick which repos to scan; split into existing vs. missing-with-reason."""
    all_repos = (
        [Path(repo_override)]
        if repo_override != "ALL"
        else [Path(entry["path"]) for entry in entries]
    )
    existing: list[Path] = []
    failed: list[tuple[Path, str]] = []
    for candidate in all_repos:
        if candidate.exists():
            existing.append(candidate)
        else:
            failed.append((candidate, "path does not exist"))
    return existing, failed


def _scan_validate_output_format(raw: str) -> Literal["text", "json"] | None:
    """Coerce the CLI string (case-insensitive) into the typed literal; None if invalid.

    Uses explicit equality rather than a tuple-membership `in` check so both
    ty and mypy narrow the return type to the literal without an explicit
    `cast()` (which ty reports as redundant after the narrowing).
    """
    lowered = raw.lower()
    if lowered == "text":
        return "text"
    if lowered == "json":
        return "json"
    return None


def _scan_emit_result(report: str, driver_failed_repos: list[dict]) -> None:
    """Print driver-level failures to stderr, then the report body to stdout."""
    for failure in driver_failed_repos:
        typer.echo(
            f"mahavishnu.worktree_scan.driver_failure: {failure['path']}: {failure['reason']}",
            err=True,
        )
    typer.echo(report)


if __name__ == "__main__":
    worktree_app()
