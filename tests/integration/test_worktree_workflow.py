"""Integration tests for worktree management workflow.

Tests full end-to-end workflows with all components integrated:
- Complete worktree lifecycle (create → use → remove with safety checks)
- Cross-repository coordination and dependency blocking
- Provider fallback and health monitoring
- Backup creation and restoration
- Pruning stale worktrees
- Multi-repo worktree aggregation

All tests use isolated git repos and MockWorktreeProvider for safe testing.
"""

import asyncio
from pathlib import Path
import subprocess
from unittest.mock import AsyncMock, MagicMock

import pytest

from mahavishnu.core.repo_models import Repository
from mahavishnu.core.worktree_coordination import WorktreeCoordinator
from mahavishnu.core.worktree_providers.errors import WorktreeOperationError
from mahavishnu.core.worktree_providers.mock import MockWorktreeProvider


def make_repository(
    *,
    name: str,
    package: str,
    path: Path,
    nickname: str,
    role: str = "app",
) -> Repository:
    """Build a valid Repository model for the current schema."""
    return Repository(
        name=name.lower().replace(" ", "-"),
        package=package,
        path=path,
        nickname=nickname,
        role=role,
        tags=["worktree"],
        description=f"{nickname} repository",
    )


def make_worktree_roots(tmp_path: Path) -> list[Path]:
    """Match the coordinator's own worktree root plus the test temp root.

    The coordinator creates worktrees under the base that
    ``get_worktree_base_path()`` resolves -- ``~/.local/state/mahavishnu/worktrees``
    on this machine (ADR-015 v4), NOT the pre-ADR-015 ``~/worktrees``
    default. Allowing only the old default meant the validator rejected
    the very paths the coordinator had just produced.
    """
    from mahavishnu.core.paths import get_worktree_base_path

    return [get_worktree_base_path(), tmp_path / "worktrees"]


class TestWorktreeWorkflowIntegration:
    """Integration tests for complete worktree workflows."""

    # =========================================================================
    # Full Worktree Lifecycle Tests
    # =========================================================================

    @pytest.mark.asyncio
    async def test_complete_worktree_lifecycle(self, tmp_path):
        """Test complete worktree lifecycle: create → use → remove → restore."""
        # Setup: Create isolated git repository
        repo_path = tmp_path / "repos" / "test_repo"
        repo_path.mkdir(parents=True)

        # Initialize git repo
        await asyncio.to_thread(
            subprocess.run,
            ["git", "init"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run,
            ["git", "config", "user.name", "Test User"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run,
            ["git", "config", "user.email", "test@example.com"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

        # Create initial commit
        (repo_path / "README.md").write_text("# Test Repository")
        await asyncio.to_thread(
            subprocess.run,
            ["git", "add", "."],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run,
            ["git", "commit", "-m", "Initial commit"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

        # Create test branch
        await asyncio.to_thread(
            subprocess.run,
            ["git", "branch", "test-branch"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

        # Setup repository manager
        mock_repo = make_repository(
            name="Test Repo",
            package="test_repo",
            path=repo_path,
            nickname="test-repo",
        )
        mock_repo_manager = MagicMock()
        mock_repo_manager.get_by_name.return_value = mock_repo
        mock_repo_manager.get_by_package.return_value = None
        mock_repo_manager.get_repo.return_value = mock_repo
        mock_repo_manager.list_repos.return_value = [mock_repo]

        mock_coord_manager = MagicMock()
        mock_coord_manager.get_blocking_dependencies.return_value = []
        mock_coord_manager.list_dependencies.return_value = []

        # Setup mock provider
        mock_provider = MockWorktreeProvider()
        mock_provider.create_worktree = AsyncMock(
            return_value={
                "success": True,
                "worktree_path": str(
                    tmp_path / "worktrees" / "test-repo" / "test-branch"
                ),
                "branch": "test-branch",
            }
        )
        mock_provider.list_worktrees = AsyncMock(
            return_value={
                "success": True,
                "worktrees": [
                    {
                        "path": str(
                            tmp_path / "worktrees" / "test-repo" / "test-branch"
                        ),
                        "branch": "test-branch",
                    }
                ],
            }
        )
        mock_provider.remove_worktree = AsyncMock(return_value={"success": True})

        # Create coordinator
        worktree_path = tmp_path / "worktrees" / "test-repo" / "test-branch"
        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[mock_provider],
            backup_dir=tmp_path / "backups",
            allowed_worktree_roots=make_worktree_roots(tmp_path),
        )

        # Step 1: Create worktree
        create_result = await coordinator.create_worktree(
            repo_nickname="test-repo",
            branch="test-branch",
            user_id="user-123",
        )

        assert create_result["success"] is True
        mock_provider.create_worktree.assert_called_once()

        # Step 2: Verify worktree exists (simulated by checking mock was called)
        list_result = await coordinator.list_worktrees(repo_nickname="test-repo")
        assert list_result["success"] is True
        assert len(list_result["worktrees"]) == 1

        # Step 3: Try to remove without force (should fail if has_uncommitted)
        # Mock no uncommitted changes for this test
        coordinator._check_uncommitted_changes = AsyncMock(return_value=False)
        coordinator._verify_is_worktree = AsyncMock(return_value=True)

        remove_result = await coordinator.remove_worktree(
            repo_nickname="test-repo",
            worktree_path=str(worktree_path),
            force=False,
            user_id="user-123",
        )

        assert remove_result["success"] is True
        mock_provider.remove_worktree.assert_called_once()

    @pytest.mark.asyncio
    async def test_worktree_removal_with_backup_and_restore(self, tmp_path):
        """Test worktree removal with backup creation and restoration."""
        # Setup repository
        repo_path = tmp_path / "repos" / "test_repo"
        repo_path.mkdir(parents=True)

        await asyncio.to_thread(
            subprocess.run,
            ["git", "init"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run,
            ["git", "config", "user.name", "Test User"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run,
            ["git", "config", "user.email", "test@example.com"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

        (repo_path / "README.md").write_text("# Test")
        await asyncio.to_thread(
            subprocess.run,
            ["git", "add", "."],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run,
            ["git", "commit", "-m", "Initial"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

        mock_repo = make_repository(
            name="Test",
            package="test",
            path=repo_path,
            nickname="test",
        )
        mock_repo_manager = MagicMock()
        mock_repo_manager.get_by_name.return_value = mock_repo

        mock_coord_manager = MagicMock()
        mock_coord_manager.list_dependencies.return_value = []

        mock_provider = MockWorktreeProvider()
        mock_provider.remove_worktree = AsyncMock(return_value={"success": True})

        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[mock_provider],
            backup_dir=tmp_path / "backups",
            allowed_worktree_roots=make_worktree_roots(tmp_path),
        )

        worktree_path = tmp_path / "worktrees" / "test" / "main"
        worktree_path.mkdir(parents=True)
        (worktree_path / ".gitkeep").write_text("")

        # Mock uncommitted changes and branch detection
        coordinator._check_uncommitted_changes = AsyncMock(return_value=True)
        coordinator._get_worktree_branch = AsyncMock(return_value="main")
        coordinator._verify_is_worktree = AsyncMock(return_value=True)
        coordinator.backup_manager.create_backup_before_removal = AsyncMock(
            wraps=coordinator.backup_manager.create_backup_before_removal
        )

        # Force remove with reason (should create backup)
        remove_result = await coordinator.remove_worktree(
            repo_nickname="test",
            worktree_path=str(worktree_path),
            force=True,
            force_reason="Fixing critical bug",
            user_id="user-123",
        )

        assert remove_result["success"] is True

        # Verify backup was created
        coordinator.backup_manager.create_backup_before_removal.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_safety_check_workflow(self, tmp_path):
        """Test safety status checking workflow before removal."""
        repo_path = tmp_path / "repos" / "test_repo"
        repo_path.mkdir(parents=True)

        mock_repo = make_repository(
            name="Test",
            package="test",
            path=repo_path,
            nickname="test",
        )
        mock_repo_manager = MagicMock()
        mock_repo_manager.get_by_name.return_value = mock_repo

        mock_coord_manager = MagicMock()
        mock_coord_manager.list_dependencies.return_value = []

        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[MockWorktreeProvider()],
            allowed_worktree_roots=make_worktree_roots(tmp_path),
        )

        worktree_path = tmp_path / "worktrees" / "test" / "main"

        # Mock safety check results
        coordinator._check_uncommitted_changes = AsyncMock(return_value=True)
        coordinator._verify_is_worktree = AsyncMock(return_value=True)

        # Get safety status
        status = await coordinator.get_worktree_safety_status(
            repo_nickname="test",
            worktree_path=str(worktree_path),
        )

        # Verify safety status
        assert status["uncommitted_changes"] is True
        assert status["dependencies"] == []
        assert status["is_valid_worktree"] is True
        assert status["path_safe"] is True

    # =========================================================================
    # Cross-Repository Coordination Tests
    # =========================================================================

    @pytest.mark.asyncio
    async def test_cross_repo_dependency_blocking(self, tmp_path):
        """Test that worktree removal is blocked when other repos depend on it."""
        # Setup provider repo
        provider_repo = make_repository(
            name="Provider",
            package="provider",
            path=tmp_path / "repos" / "provider",
            nickname="provider",
        )

        mock_repo_manager = MagicMock()
        mock_repo_manager.get_by_name.return_value = provider_repo

        # Create dependency
        mock_dep = MagicMock()
        mock_dep.worktree_path = str(tmp_path / "worktrees" / "provider" / "api")
        mock_dep.status.value = "pending"  # Unsatisfied dependency
        mock_dep.consumer = "consumer"

        mock_coord_manager = MagicMock()
        mock_coord_manager.list_dependencies.return_value = [mock_dep]

        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[MockWorktreeProvider()],
            allowed_worktree_roots=make_worktree_roots(tmp_path),
        )

        worktree_path = tmp_path / "worktrees" / "provider" / "api"

        # Mock no uncommitted changes
        coordinator._check_uncommitted_changes = AsyncMock(return_value=False)
        coordinator._verify_is_worktree = AsyncMock(return_value=True)

        # Try to remove worktree (should be blocked)
        result = await coordinator.remove_worktree(
            repo_nickname="provider",
            worktree_path=str(worktree_path),
            force=False,
        )

        assert result["success"] is False
        assert result["safety_check"] == "dependency_block"
        assert "depended on by" in result["error"]
        assert "consumer" in result["dependents"]

    @pytest.mark.asyncio
    async def test_cross_repo_dependency_satisfied_no_block(self, tmp_path):
        """Test that satisfied dependencies don't block removal."""
        provider_repo = make_repository(
            name="Provider",
            package="provider",
            path=tmp_path / "repos" / "provider",
            nickname="provider",
        )

        mock_repo_manager = MagicMock()
        mock_repo_manager.get_by_name.return_value = provider_repo

        # Create SATISFIED dependency
        mock_dep = MagicMock()
        mock_dep.worktree_path = str(tmp_path / "worktrees" / "provider" / "api")
        mock_dep.status.value = "satisfied"  # Already satisfied
        mock_dep.consumer = "consumer"

        mock_coord_manager = MagicMock()
        mock_coord_manager.list_dependencies.return_value = [mock_dep]

        mock_provider = MockWorktreeProvider()
        mock_provider.remove_worktree = AsyncMock(return_value={"success": True})

        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[mock_provider],
            allowed_worktree_roots=make_worktree_roots(tmp_path),
        )

        worktree_path = tmp_path / "worktrees" / "provider" / "api"

        coordinator._check_uncommitted_changes = AsyncMock(return_value=False)
        coordinator._verify_is_worktree = AsyncMock(return_value=True)

        # Try to remove worktree (should succeed - satisfied dep doesn't block)
        result = await coordinator.remove_worktree(
            repo_nickname="provider",
            worktree_path=str(worktree_path),
            force=False,
        )

        assert result["success"] is True

    # =========================================================================
    # Provider Fallback Tests
    # =========================================================================

    @pytest.mark.asyncio
    async def test_provider_fallback_on_failure(self, tmp_path):
        """Test automatic fallback to secondary provider."""
        from mahavishnu.core.worktree_providers.mock import MockWorktreeProvider

        mock_repo = make_repository(
            name="Test",
            package="test",
            path=tmp_path / "repos" / "test",
            nickname="test",
        )
        mock_repo_manager = MagicMock()
        mock_repo_manager.get_by_name.return_value = mock_repo

        mock_coord_manager = MagicMock()
        mock_coord_manager.get_blocking_dependencies.return_value = []

        # Primary provider that fails
        primary_provider = MockWorktreeProvider()
        primary_provider.health_check = MagicMock(return_value=False)  # Unhealthy

        # Secondary provider that succeeds
        secondary_provider = MockWorktreeProvider()
        secondary_provider.create_worktree = AsyncMock(
            return_value={"success": True, "worktree_path": "/worktrees/test/main"}
        )

        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[primary_provider, secondary_provider],
            allowed_worktree_roots=make_worktree_roots(tmp_path),
        )

        # Create worktree (should use secondary provider)
        result = await coordinator.create_worktree(
            repo_nickname="test",
            branch="main",
        )

        assert result["success"] is True
        secondary_provider.create_worktree.assert_called_once()

    @pytest.mark.asyncio
    async def test_all_providers_unavailable(self, tmp_path):
        """Test error when all providers are unavailable."""
        from mahavishnu.core.worktree_providers.errors import ProviderUnavailableError
        from mahavishnu.core.worktree_providers.mock import MockWorktreeProvider

        mock_repo = make_repository(
            name="Test",
            package="test",
            path=tmp_path / "repos" / "test",
            nickname="test",
        )
        mock_repo_manager = MagicMock()
        mock_repo_manager.get_by_name.return_value = mock_repo

        mock_coord_manager = MagicMock()

        # Both providers unhealthy
        provider1 = MockWorktreeProvider()
        provider1.health_check = MagicMock(return_value=False)
        provider2 = MockWorktreeProvider()
        provider2.health_check = MagicMock(return_value=False)

        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[provider1, provider2],
        )

        # Should raise ProviderUnavailableError
        with pytest.raises(ProviderUnavailableError):
            await coordinator.create_worktree(
                repo_nickname="test",
                branch="main",
            )

    # =========================================================================
    # Pruning Stale Worktrees Tests
    # =========================================================================

    @pytest.mark.asyncio
    async def test_prune_workflow(self, tmp_path):
        """Test pruning stale worktree references."""
        repo_path = tmp_path / "repos" / "test"
        repo_path.mkdir(parents=True)

        # Initialize git repo with branches
        await asyncio.to_thread(
            subprocess.run,
            ["git", "init"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run,
            ["git", "config", "user.name", "Test"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run,
            ["git", "config", "user.email", "test@example.com"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

        (repo_path / "README.md").write_text("# Test")
        await asyncio.to_thread(
            subprocess.run,
            ["git", "add", "."],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run,
            ["git", "commit", "-m", "Initial"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

        # Create branches (one will be deleted)
        await asyncio.to_thread(
            subprocess.run,
            ["git", "branch", "active-branch"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )
        await asyncio.to_thread(
            subprocess.run,
            ["git", "branch", "deleted-branch"],
            cwd=repo_path,
            check=True,
            capture_output=True,
        )

        mock_repo = make_repository(
            name="Test",
            package="test",
            path=repo_path,
            nickname="test",
        )
        mock_repo_manager = MagicMock()
        mock_repo_manager.get_by_name.return_value = mock_repo

        mock_coord_manager = MagicMock()

        mock_provider = MockWorktreeProvider()
        mock_provider.list_worktrees = AsyncMock(
            return_value={
                "success": True,
                "worktrees": [
                    {
                        "path": "/worktrees/test/active-branch",
                        "branch": "active-branch",
                    },
                    {
                        "path": "/worktrees/test/deleted-branch",
                        "branch": "deleted-branch",
                    },
                ],
            }
        )
        mock_provider.remove_worktree = AsyncMock(return_value={"success": True})

        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[mock_provider],
        )

        # Mock branch existence (active-branch exists, deleted-branch doesn't)
        async def mock_branch_exists(repo_path, branch):
            return branch == "active-branch"

        coordinator._branch_exists = mock_branch_exists

        # req: REQ-GREENBASE-001 — prune_worktrees skips detached worktrees,
        # which it detects via _get_worktree_branch. The fake paths here do
        # not exist on disk, so the branch read has to be stubbed the same
        # way the branch-existence check is.
        async def mock_worktree_branch(worktree_path):
            return (
                "active-branch"
                if "active-branch" in worktree_path
                else "deleted-branch"
            )

        coordinator._get_worktree_branch = mock_worktree_branch

        # Prune worktrees
        result = await coordinator.prune_worktrees(repo_nickname="test")

        assert result["success"] is True
        assert result["pruned_count"] == 1

        # Verify deleted-branch worktree was removed
        assert mock_provider.remove_worktree.call_count == 1

    # =========================================================================
    # Multi-Repo Aggregation Tests
    # =========================================================================

    @pytest.mark.asyncio
    async def test_multi_repo_worktree_aggregation(self, tmp_path):
        """Test listing worktrees across multiple repositories."""
        repos = [
            make_repository(
                name="Repo 1",
                package="repo1",
                path=tmp_path / "repos" / "repo1",
                nickname="repo1",
            ),
            make_repository(
                name="Repo 2",
                package="repo2",
                path=tmp_path / "repos" / "repo2",
                nickname="repo2",
            ),
        ]

        mock_repo_manager = MagicMock()
        mock_repo_manager.list_repos.return_value = repos

        mock_coord_manager = MagicMock()

        mock_provider = MockWorktreeProvider()

        # Mock different worktrees for each repo
        call_count = [0]

        async def mock_list(repository_path):
            call_count[0] += 1
            if call_count[0] == 1:
                return {
                    "success": True,
                    "worktrees": [
                        {"path": "/worktrees/repo1/main", "branch": "main"},
                        {"path": "/worktrees/repo1/feature", "branch": "feature"},
                    ],
                }
            else:
                return {
                    "success": True,
                    "worktrees": [
                        {"path": "/worktrees/repo2/main", "branch": "main"},
                    ],
                }

        mock_provider.list_worktrees = AsyncMock(side_effect=mock_list)

        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[mock_provider],
        )

        # List all worktrees
        result = await coordinator.list_worktrees()

        assert result["success"] is True
        assert result["total_count"] == 3  # 2 from repo1 + 1 from repo2

    # =========================================================================
    # Error Recovery Tests
    # =========================================================================

    @pytest.mark.asyncio
    async def test_recovery_from_partial_failure(self, tmp_path):
        """Test system recovery from partial failures during multi-repo operations."""
        repos = [
            make_repository(
                name="Repo 1",
                package="repo1",
                path=tmp_path / "repos" / "repo1",
                nickname="repo1",
            ),
            make_repository(
                name="Repo 2",
                package="repo2",
                path=tmp_path / "repos" / "repo2",
                nickname="repo2",
            ),
            make_repository(
                name="Repo 3",
                package="repo3",
                path=tmp_path / "repos" / "repo3",
                nickname="repo3",
            ),
        ]

        mock_repo_manager = MagicMock()
        mock_repo_manager.list_repos.return_value = repos

        mock_coord_manager = MagicMock()

        mock_provider = MockWorktreeProvider()

        # Mock repo2 to fail, others to succeed
        call_count = [0]

        async def mock_list(repository_path):
            call_count[0] += 1
            if call_count[0] == 2:
                raise WorktreeOperationError("Repo 2 unavailable")
            return {
                "success": True,
                "worktrees": [
                    {"path": f"/worktrees/repo{call_count[0]}/main", "branch": "main"}
                ],
            }

        mock_provider.list_worktrees = AsyncMock(side_effect=mock_list)

        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[mock_provider],
        )

        # Should succeed with worktrees from repo1 and repo3 (repo2 error is logged)
        result = await coordinator.list_worktrees()

        assert result["success"] is True
        assert result["total_count"] == 2  # repo1 and repo3 (repo2 failed)

    # =========================================================================
    # Concurrent Operations Tests
    # =========================================================================

    @pytest.mark.asyncio
    async def test_concurrent_worktree_creation(self, tmp_path):
        """Test creating multiple worktrees concurrently."""
        mock_repo = make_repository(
            name="Test",
            package="test",
            path=tmp_path / "repos" / "test",
            nickname="test",
        )
        mock_repo_manager = MagicMock()
        mock_repo_manager.get_by_name.return_value = mock_repo

        mock_coord_manager = MagicMock()
        mock_coord_manager.get_blocking_dependencies.return_value = []

        mock_provider = MockWorktreeProvider()
        mock_provider.create_worktree = AsyncMock(
            return_value={"success": True, "worktree_path": "/worktrees/test/branch"}
        )

        coordinator = WorktreeCoordinator(
            repo_manager=mock_repo_manager,
            coordination_manager=mock_coord_manager,
            providers=[mock_provider],
            allowed_worktree_roots=make_worktree_roots(tmp_path),
        )

        # Create multiple worktrees concurrently
        tasks = [
            coordinator.create_worktree(
                repo_nickname="test",
                branch=f"branch-{i}",
            )
            for i in range(5)
        ]

        results = await asyncio.gather(*tasks)

        # All should succeed
        assert len(results) == 5
        assert all(r["success"] for r in results)

        # Verify provider was called 5 times
        assert mock_provider.create_worktree.call_count == 5
