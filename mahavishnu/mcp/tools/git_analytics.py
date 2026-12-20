"""MCP tools for Git analytics and cross-project aggregation.

This module provides tools for symbiotic ecosystem integration, aggregating
data from Crackerjack (git metrics), Session-Buddy (workflow performance),
and providing cross-project intelligence.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import httpx2 as httpx
from mcp.shared.exceptions import MCPError
from mcp_common.auth.permissions import Permission
from mcp_common.exceptions import MCPServerError

from ...mcp.auth import require_mcp_auth

if TYPE_CHECKING:
    from ...core.permissions import RBACManager

#: Failures the optional Session-Buddy integration boundary can raise: the
#: lazy import (``ImportError``), an integration object without the requested
#: method (``AttributeError``), client construction or session setup
#: (``RuntimeError``), MCP/HTTP transport errors (``MCPServerError``/
#: ``MCPError``/``httpx.HTTPError``/``ExceptionGroup``), socket I/O
#: (``OSError``), and malformed payloads (``ValueError``/``TypeError``/
#: ``LookupError``). A programming error outside this set propagates.
_SESSION_BUDDY_ERRORS: tuple[type[Exception], ...] = (
    MCPServerError,
    MCPError,
    httpx.HTTPError,
    ExceptionGroup,
    ImportError,
    AttributeError,
    RuntimeError,
    OSError,
    ValueError,
    TypeError,
    LookupError,
)


def register_git_analytics_tools(
    server, mcp_client, rbac_manager: RBACManager | None = None
):
    """Register Git analytics tools with MCP server.

    Structural C901 suppression: FastMCP's ``@server.tool()`` decorator
    requires each tool function to be defined inline so it can introspect
    the function name and signature for the MCP tool schema. The tools
    registered here are intentionally kept inline; the complexity is the
    cost of the FastMCP API contract, not bad code.

    Args:
        server: FastMCP server instance
        mcp_client: MCP client for cross-service communication
        rbac_manager: Optional RBAC manager for authorization
    """

    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=Permission.READ,
        require_repo_param="repo_path",
    )
    async def mahavishnu_get_git_velocity_dashboard(
        repo_paths: list[str],
        days_back: int = 30,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Get git velocity dashboard across multiple repositories."""
        try:
            # Query MCP for git metrics (time-series data)
            from ...core.mcp_adapter import MCPAdapter

            app = getattr(server, "app", None)
            if not app:
                return {
                    "status": "error",
                    "error": "App instance not available in server context",
                }

            mcp = MCPAdapter(app.mcp_url)

            # Calculate date threshold
            threshold_date = datetime.now(UTC) - timedelta(days=days_back)

            results = {}
            total_commits = 0
            total_branch_switches = 0
            total_merge_conflicts = 0

            for repo_path in repo_paths:
                # Query time-series metrics for this repository
                metrics = await mcp.query_time_series(
                    metric_type="git_velocity",
                    entity_id=repo_path,
                    start_date=threshold_date.isoformat(),
                )

                repo_name = repo_path.split("/")[-1]

                # Aggregate metrics for this repo
                repo_commits = sum(m.get("commits", 0) for m in metrics)
                repo_branches = sum(m.get("branch_switches", 0) for m in metrics)
                repo_conflicts = sum(m.get("merge_conflicts", 0) for m in metrics)

                results[repo_name] = {
                    "commits_per_day": repo_commits / max(days_back, 1),
                    "branch_switches_per_day": repo_branches / max(days_back, 1),
                    "merge_conflicts_per_day": repo_conflicts / max(days_back, 1),
                    "trend": "increasing" if repo_commits > 0 else "stable",
                }

                total_commits += repo_commits
                total_branch_switches += repo_branches
                total_merge_conflicts += repo_conflicts

            # Calculate aggregated metrics
            avg_velocity = total_commits / max(len(repo_paths) * days_back, 1)
            active_projects = len(
                [r for r in results.values() if r["trend"] == "increasing"]
            )

            return {
                "status": "success",
                "result": {
                    "repositories": results,
                    "aggregated": {
                        "average_velocity": round(avg_velocity, 2),
                        "active_projects": active_projects,
                        "total_projects": len(repo_paths),
                        "analysis_period_days": days_back,
                    },
                    "generated_at": datetime.now(UTC).isoformat(),
                },
            }

        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {
                "status": "error",
                "error": f"Failed to get git velocity dashboard: {e!s}",
            }

    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=Permission.READ,
        require_repo_param="repo_path",
    )
    async def mahavishnu_get_repository_health(
        repo_path: str,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Get repository health metrics including PRs and branches."""
        try:
            from ...core.mcp_adapter import MCPAdapter

            app = getattr(server, "app", None)
            if not app:
                return {
                    "status": "error",
                    "error": "App instance not available in server context",
                }

            mcp = MCPAdapter(app.mcp_url)
            repo_name = repo_path.split("/")[-1]

            # Query git metrics from MCP
            git_metrics = await mcp.query_time_series(
                metric_type="repository_health",
                entity_id=repo_path,
                limit=100,
            )

            # Extract health indicators
            stale_prs = sum(m.get("stale_prs", 0) for m in git_metrics)
            stale_branches = sum(m.get("stale_branches", 0) for m in git_metrics)
            open_prs = sum(m.get("open_prs", 0) for m in git_metrics)

            # Query Session-Buddy for workflow performance
            workflow_health = await _query_session_buddy_metrics(app, repo_path)

            # Calculate overall health score (0-100)
            health_score = _calculate_health_score(
                stale_prs, stale_branches, workflow_health
            )

            return {
                "status": "success",
                "result": {
                    "repository": repo_name,
                    "path": repo_path,
                    "pull_requests": {
                        "open": open_prs,
                        "stale": stale_prs,
                        "stale_threshold_days": 7,
                    },
                    "branches": {
                        "stale": stale_branches,
                        "stale_threshold_days": 30,
                    },
                    "workflow_performance": workflow_health,
                    "health_score": health_score,
                    "health_status": _get_health_status(health_score),
                    "assessed_at": datetime.now(UTC).isoformat(),
                },
            }

        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {
                "status": "error",
                "error": f"Failed to get repository health: {e!s}",
            }

    @server.tool()
    @require_mcp_auth(
        rbac_manager=rbac_manager,
        required_permission=Permission.READ,
    )
    async def mahavishnu_get_cross_project_patterns(
        days_back: int = 90,
        min_occurrences: int = 3,
        detect_until_dry: bool = False,
        k_empty_rounds: int = 2,
        max_iterations: int = 5,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Detect patterns across all repositories in the ecosystem.

        Phase 2 (Task 2.3 of
        docs/plans/2026-07-11-ultracode-integration-wiring.md): when
        ``detect_until_dry`` is True, the underlying scan is wrapped with
        :func:`mahavishnu.core.loop_helpers.detect_until_dry` and re-runs
        until ``k_empty_rounds`` consecutive iterations surface no new
        findings (deduplicated by ``(source, type, name, repository,
        severity)``) or ``max_iterations`` is reached. The response carries
        a ``run_metadata`` field with ``iterations``, ``empty_rounds``,
        ``stopped_reason`` (``"converged" | "max_iterations" | "error"``),
        and any captured ``error`` string. When the flag is False (the
        default), behavior is unchanged: a single scan and a single
        correlated result set, with no ``run_metadata`` field.
        """
        try:
            from ...core.mcp_adapter import MCPAdapter

            app = getattr(server, "app", None)
            if not app:
                return {
                    "status": "error",
                    "error": "App instance not available in server context",
                }

            mcp = MCPAdapter(app.mcp_url)

            # Query all metrics for the analysis period
            threshold_date = (datetime.now(UTC) - timedelta(days=days_back)).isoformat()

            async def _single_scan() -> tuple[
                list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]
            ]:
                """One pass over the three pattern sources.

                Returns the git / workflow / quality pattern lists in a
                fixed-shape tuple so both the single-pass and loop-until-dry
                paths can analyze the same data after dedup/merge.
                """
                git_patterns = await mcp.aggregate_patterns(
                    start_date=threshold_date,
                    min_occurrences=min_occurrences,
                )
                workflow_patterns = await _query_session_buddy_patterns(app, days_back)
                quality_patterns = await _query_quality_patterns(app, days_back)
                return (
                    list(git_patterns),
                    list(workflow_patterns),
                    list(quality_patterns),
                )

            run_metadata: dict[str, Any] | None = None

            if detect_until_dry:
                from ...core.loop_helpers import (
                    detect_until_dry as _run_detect_until_dry,
                )

                def _pattern_dedup_key(finding: Any) -> tuple[str, str, str, str, str]:
                    """Stable dedup key for a cross-source pattern tuple.

                    Each entry is ``(source, pattern_dict)``. The pattern
                    dict keys are read defensively so a missing field never
                    raises — that would abort the loop with
                    ``stopped_reason="error"`` per the helper contract.
                    """
                    if not isinstance(finding, tuple) or len(finding) != 2:
                        return ("__other__", "", "", "", str(id(finding)))
                    source, pattern = finding
                    if not isinstance(pattern, dict):
                        return (
                            str(source),
                            "",
                            "",
                            "",
                            f"{type(pattern).__name__}:{id(pattern)}",
                        )
                    return (
                        str(source),
                        str(pattern.get("type") or pattern.get("kind") or ""),
                        str(pattern.get("name") or ""),
                        str(pattern.get("repository") or ""),
                        str(pattern.get("severity") or ""),
                    )

                async def _dry_run_scan() -> list[tuple[str, dict[str, Any]]]:
                    """One tagged pass: each finding is ``(source, pattern)``."""
                    git_p, workflow_p, quality_p = await _single_scan()
                    return (
                        [("git", p) for p in git_p]
                        + [("workflow", p) for p in workflow_p]
                        + [("quality", p) for p in quality_p]
                    )

                merged_tagged, raw_metadata = await _run_detect_until_dry(
                    _dry_run_scan,
                    k_empty_rounds=k_empty_rounds,
                    max_iterations=max_iterations,
                    dedup_key=_pattern_dedup_key,
                )
                git_patterns = [p for src, p in merged_tagged if src == "git"]
                workflow_patterns = [p for src, p in merged_tagged if src == "workflow"]
                quality_patterns = [p for src, p in merged_tagged if src == "quality"]
                # ``exception`` is a BaseException instance — non-JSON-serializable.
                # Strip it from the wire payload; it remains in logs via the helper.
                run_metadata = {
                    key: value
                    for key, value in raw_metadata.items()
                    if key != "exception"
                }
            else:
                git_patterns, workflow_patterns, quality_patterns = await _single_scan()

            # Analyze correlations on the (possibly merged) patterns
            correlations = _analyze_correlations(
                git_patterns, workflow_patterns, quality_patterns
            )

            result: dict[str, Any] = {
                "analysis_period": f"P{days_back} days",
                "git_patterns": git_patterns,
                "workflow_patterns": workflow_patterns,
                "quality_patterns": quality_patterns,
                "correlations": correlations,
                "insights": _generate_insights(
                    git_patterns, workflow_patterns, correlations
                ),
                "generated_at": datetime.now(UTC).isoformat(),
            }
            if run_metadata is not None:
                result["run_metadata"] = run_metadata

            return {"status": "success", "result": result}

        except Exception as e:  # MCP tool error handler — broad catch is the documented contract  # noqa: BLE001, RUF100
            return {
                "status": "error",
                "error": f"Failed to get cross-project patterns: {e!s}",
            }

    async def _query_session_buddy_metrics(app, repo_path: str) -> dict[str, Any]:
        """Query Session-Buddy for workflow performance metrics.

        Args:
            app: Mahavishnu app instance
            repo_path: Repository path

        Returns:
            Workflow performance metrics
        """
        try:
            from ...session_buddy.integration import SessionBuddyIntegration

            integration = SessionBuddyIntegration(app)
            return cast(
                "dict[str, Any]",
                await cast("Any", integration).get_workflow_metrics(repo_path),
            )
        except _SESSION_BUDDY_ERRORS:  # Session-Buddy might not be configured
            return {"status": "unavailable", "metrics": {}}

    async def _query_session_buddy_patterns(app, days_back: int) -> list[dict]:
        """Query Session-Buddy for workflow patterns.

        Args:
            app: Mahavishnu app instance
            days_back: Days to analyze

        Returns:
            List of workflow patterns
        """
        try:
            from ...session_buddy.integration import SessionBuddyIntegration

            integration = SessionBuddyIntegration(app)
            return cast(
                "list[dict[str, Any]]",
                await cast("Any", integration).detect_patterns(days_back),
            )
        except _SESSION_BUDDY_ERRORS:  # Session-Buddy unavailable → no patterns
            return []

    async def _query_quality_patterns(app, days_back: int) -> list[dict]:
        """Query Session-Buddy for quality patterns.

        Args:
            app: Mahavishnu app instance
            days_back: Days to analyze

        Returns:
            List of quality patterns
        """
        try:
            from ...session_buddy.integration import SessionBuddyIntegration

            integration = SessionBuddyIntegration(app)
            return cast(
                "list[dict[str, Any]]",
                await cast("Any", integration).get_quality_patterns(days_back),
            )
        except _SESSION_BUDDY_ERRORS:  # Session-Buddy unavailable → no patterns
            return []

    def _calculate_health_score(
        stale_prs: int, stale_branches: int, workflow_health: dict
    ) -> int:
        """Calculate overall repository health score.

        Score components:
        - Stale PRs (weight: 30%)
        - Stale branches (weight: 20%)
        - Workflow success rate (weight: 50%)

        Args:
            stale_prs: Number of stale pull requests
            stale_branches: Number of stale branches
            workflow_health: Workflow performance metrics

        Returns:
            Health score from 0-100
        """
        # Base score starts at 100
        score = 100

        # Penalize for stale PRs (5 points each)
        score -= min(stale_prs * 5, 30)

        # Penalize for stale branches (3 points each)
        score -= min(stale_branches * 3, 20)

        # Factor in workflow success rate (50% weight)
        workflow_score = workflow_health.get("success_rate", 100)
        score -= (100 - workflow_score) * 0.5

        return max(0, min(100, int(score)))

    def _get_health_status(score: int) -> str:
        """Convert health score to status category.

        Args:
            score: Health score (0-100)

        Returns:
            Status category
        """
        if score >= 90:
            return "excellent"
        elif score >= 75:
            return "good"
        elif score >= 60:
            return "fair"
        elif score >= 40:
            return "poor"
        else:
            return "critical"

    def _analyze_correlations(
        git_patterns: list[dict],
        workflow_patterns: list[dict],
        quality_patterns: list[dict],
    ) -> list[dict[str, Any]]:
        """Analyze correlations between different pattern types.

        Args:
            git_patterns: Git activity patterns
            workflow_patterns: Workflow execution patterns
            quality_patterns: Code quality patterns

        Returns:
            Correlation analysis results
        """
        correlations = []

        # Analyze velocity vs quality
        high_velocity_repos = {
            p.get("repository", "")
            for p in git_patterns
            if p.get("type") == "high_velocity"
        }

        quality_issues = [
            q
            for q in quality_patterns
            if q.get("severity") == "high"
            and q.get("repository") in high_velocity_repos
        ]

        if quality_issues:
            correlations.append(
                {
                    "type": "velocity_quality_correlation",
                    "description": "High velocity correlates with quality issues",
                    "severity": "warning" if len(quality_issues) < 5 else "high",
                    "affected_repositories": list(high_velocity_repos),
                }
            )

        # Analyze workflow failures
        failing_workflows = [
            w for w in workflow_patterns if w.get("success_rate", 100) < 80
        ]

        if failing_workflows:
            correlations.append(
                {
                    "type": "workflow_failure_pattern",
                    "description": "Recurring workflow failures detected",
                    "severity": "high" if len(failing_workflows) > 5 else "warning",
                    "workflows": [w.get("name") for w in failing_workflows],
                }
            )

        return correlations

    def _generate_insights(
        git_patterns: list[dict],
        workflow_patterns: list[dict],
        correlations: list[dict],
    ) -> list[str]:
        """Generate actionable insights from pattern analysis.

        Args:
            git_patterns: Git activity patterns
            workflow_patterns: Workflow execution patterns
            correlations: Correlation analysis results

        Returns:
            List of actionable insights
        """
        insights = []

        # Identify high-velocity projects
        high_velocity = [p for p in git_patterns if p.get("type") == "high_velocity"]
        if high_velocity:
            insights.append(
                f"🚀 {len(high_velocity)} projects showing high commit velocity - "
                f"consider code review practices to maintain quality"
            )

        # Identify quality concerns
        high_correlations = [c for c in correlations if c.get("severity") == "high"]
        if high_correlations:
            insights.append(
                f"⚠️  {len(high_correlations)} high-severity correlations detected - "
                f"investigate process and tooling issues"
            )

        # Identify workflow improvements
        failed_workflows = [
            w for w in workflow_patterns if w.get("success_rate", 100) < 80
        ]
        if failed_workflows:
            insights.append(
                f"🔄 {len(failed_workflows)} workflows with low success rate - "
                f"consider workflow redesign or resource allocation"
            )

        if not insights:
            insights.append("✅ No significant issues detected - ecosystem is healthy")

        return insights

    print("✅ Registered 3 Git analytics tools with MCP server (with authorization)")
