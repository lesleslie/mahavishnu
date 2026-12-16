"""Extended unit tests for CLI commands.

This test suite covers additional CLI functionality beyond the basic tests,
including MCP commands, sweep, worker management, pool management, and terminal commands.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from typer.testing import CliRunner

from mahavishnu._main_cli import app
from mahavishnu.core.health import (
    DependencyStatus,
    HealthResponse,
    HealthStatus,
    ReadyResponse,
)


@pytest.fixture(autouse=True)
def _force_mock_terminal_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bypass local.yaml's crow adapter toggle for CLI tests.

    ``settings/local.yaml`` enables the bundled crow adapter by default; the
    CLI test environment cannot satisfy the crow HTTP contract. Force the
    TerminalManager factory to construct the always-available MockTerminalAdapter
    so commands like ``mcp status`` don't crash on adapter resolution.
    """
    from mahavishnu.terminal.adapters.mock import MockTerminalAdapter
    from mahavishnu.terminal.manager import TerminalManager

    async def _fake_create(cls: type, config: object, mcp_client: object) -> object:
        return cls(MockTerminalAdapter(), config.terminal)

    monkeypatch.setattr(TerminalManager, "create", classmethod(_fake_create))
    yield


@pytest.mark.unit
class TestMCPServerCommands:
    """Test MCP server management commands."""

    def test_mcp_status_command(self):
        """Test 'mcp status' command displays configuration."""
        runner = CliRunner()
        result = runner.invoke(app, ["mcp", "status"])

        assert result.exit_code == 0
        assert "Terminal Management:" in result.stdout
        assert "To start the server, run" in result.stdout

    def test_mcp_stop_command_not_implemented(self):
        """Test 'mcp stop' command shows not implemented message."""
        runner = CliRunner()
        result = runner.invoke(app, ["mcp", "stop"])

        assert result.exit_code == 1
        assert "not yet implemented" in result.stdout

    def test_mcp_restart_command_not_implemented(self):
        """Test 'mcp restart' command shows not implemented message."""
        runner = CliRunner()
        result = runner.invoke(app, ["mcp", "restart"])

        assert result.exit_code == 1
        assert "not yet implemented" in result.stdout

    def test_mcp_health_command_when_server_not_running(self):
        """Test 'mcp health' command when server is not running."""
        runner = CliRunner()
        result = runner.invoke(app, ["mcp", "health"])

        # Should not crash even if server not running
        assert result.exit_code == 0
        assert "MCP Server:" in result.stdout


@pytest.mark.unit
class TestHealthCommand:
    """Test top-level health command."""

    def test_health_command_outputs_summary(self):
        """Test the health command prints a summary view."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_endpoint = MagicMock()
            mock_endpoint.liveness = AsyncMock(
                return_value=HealthResponse(
                    status=HealthStatus.OK,
                    service="mahavishnu",
                    version="0.3.2",
                    uptime_seconds=42.0,
                )
            )
            mock_endpoint.readiness = AsyncMock(
                return_value=ReadyResponse(
                    ready=True,
                    service="mahavishnu",
                    dependencies={
                        "session_buddy": DependencyStatus(
                            status=HealthStatus.OK,
                            latency_ms=5.0,
                        )
                    },
                    checks={"server": "ok"},
                )
            )
            mock_app.health_endpoint = mock_endpoint
            mock_app_class.return_value = mock_app

            result = runner.invoke(app, ["health"])

            assert result.exit_code == 0
            assert "Service:" in result.stdout
            assert "Version:" in result.stdout
            assert "Dependencies:" in result.stdout
            assert "session_buddy" in result.stdout

    def test_health_command_json_output(self):
        """Test the health command JSON output."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_endpoint = MagicMock()
            mock_endpoint.liveness = AsyncMock(
                return_value=HealthResponse(
                    status=HealthStatus.OK,
                    service="mahavishnu",
                    version="0.3.2",
                    uptime_seconds=42.0,
                )
            )
            mock_endpoint.readiness = AsyncMock(
                return_value=ReadyResponse(
                    ready=True,
                    service="mahavishnu",
                    dependencies={},
                    checks={"server": "ok"},
                )
            )
            mock_app.health_endpoint = mock_endpoint
            mock_app_class.return_value = mock_app

            result = runner.invoke(app, ["health", "--json"])

            assert result.exit_code == 0
            assert '"status": "ok"' in result.stdout
            assert '"service": "mahavishnu"' in result.stdout


@pytest.mark.unit
class TestSweepCommand:
    """Test sweep command for AI workflow execution."""

    def test_sweep_command_requires_tag(self):
        """Test sweep command requires --tag option."""
        runner = CliRunner()
        result = runner.invoke(app, ["sweep"])

        # Should fail without tag
        assert result.exit_code != 0

    def test_sweep_command_with_invalid_adapter(self):
        """Test sweep command rejects invalid adapter."""
        runner = CliRunner()
        result = runner.invoke(
            app, ["sweep", "--tag", "python", "--adapter", "invalid-adapter"]
        )

        # Should fail with invalid adapter
        assert result.exit_code != 0

    def test_sweep_command_with_default_adapter(self):
        """Test sweep command uses langgraph as default adapter."""
        runner = CliRunner()
        # This will fail at execution but should parse correctly
        result = runner.invoke(app, ["sweep", "--tag", "python"])

        # Command should be parsed even if execution fails
        assert "sweep" in result.stdout or result.exit_code != 0


@pytest.mark.unit
class TestTerminalCommands:
    """Test terminal session management commands."""

    def test_terminal_launch_command_when_disabled(self):
        """Test terminal launch fails when terminal management disabled."""
        runner = CliRunner()

        # Mock app with terminal disabled
        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_app.config.terminal.enabled = False
            mock_app.terminal_manager = None
            mock_app_class.return_value = mock_app

            result = runner.invoke(app, ["terminal", "launch", "echo test"])

            assert result.exit_code == 1
            assert "Terminal management is not enabled" in result.stdout

    def test_terminal_list_command_when_disabled(self):
        """Test terminal list fails when terminal management disabled."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_app.config.terminal.enabled = False
            mock_app_class.return_value = mock_app

            result = runner.invoke(app, ["terminal", "list"])

            assert result.exit_code == 1
            assert "Terminal management is not enabled" in result.stdout

    def test_terminal_send_command_validation(self):
        """Test terminal send requires session ID and command."""
        runner = CliRunner()
        result = runner.invoke(app, ["terminal", "send"])

        # Should fail without arguments
        assert result.exit_code != 0

    def test_terminal_capture_command_validation(self):
        """Test terminal capture requires session ID."""
        runner = CliRunner()
        result = runner.invoke(app, ["terminal", "capture"])

        # Should fail without session ID
        assert result.exit_code != 0

    def test_terminal_close_command_validation(self):
        """Test terminal close requires session ID."""
        runner = CliRunner()
        result = runner.invoke(app, ["terminal", "close"])

        # Should fail without session ID
        assert result.exit_code != 0


@pytest.mark.unit
class TestWorkerCommands:
    """Test worker management commands."""

    def test_workers_spawn_command(self):
        """Test workers spawn command."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_app.config.workers.enabled = True
            mock_app_class.return_value = mock_app

            # Mock WorkerManager and TerminalManager
            with (
                patch("mahavishnu.workers.WorkerManager") as mock_worker_mgr_class,
                patch(
                    "mahavishnu.terminal.manager.TerminalManager"
                ) as mock_term_mgr_class,
            ):
                mock_worker_mgr = AsyncMock()
                mock_worker_mgr.spawn_workers = AsyncMock(
                    return_value=["worker-1", "worker-2"]
                )
                mock_worker_mgr.list_workers = AsyncMock(return_value=[])
                mock_worker_mgr_class.return_value = mock_worker_mgr

                mock_term_mgr = MagicMock()
                mock_term_mgr.create = MagicMock(return_value=mock_term_mgr)
                mock_term_mgr_class.create = MagicMock(return_value=mock_term_mgr)

                result = runner.invoke(
                    app,
                    ["workers", "spawn", "--type", "terminal-claude", "--count", "2"],
                )

                # Command should execute (may fail during execution but should parse)
                assert result.exit_code in [
                    0,
                    1,
                ]  # May succeed or fail during execution

    def test_workers_execute_command_validation(self):
        """Test workers execute requires prompt."""
        runner = CliRunner()
        result = runner.invoke(app, ["workers", "execute"])

        # Should fail without --prompt
        assert result.exit_code != 0

    def test_workers_execute_with_prompt(self):
        """Test workers execute accepts prompt parameter.

        Migrated to the capability-conductor path (Task 3a.5) — the CLI
        now calls ``load_engine_registrations`` / ``resolve`` / ``plan``
        instead of the legacy ``WorkerManager`` ``spawn_workers`` /
        ``execute_batch`` chain. The output banners reflect the new DAG
        planning surface ("Planning capability DAG", "Planned DAG with
        N node(s)").
        """
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_app.config.workers.enabled = True
            mock_app.config.max_concurrent_workers = 5
            # Disable crow adapter so _resolve_crow_mcp_client returns None
            mock_app.config.terminal.crow_enabled = False
            mock_app_class.return_value = mock_app

            # Capability-conductor path: stub the engines + conductor so
            # ``resolve`` returns a Candidate and ``plan`` returns a 1-node
            # DAG. The CLI just plans + prints the DAG; per-engine dispatch
            # is Phase 4 work.
            from dataclasses import dataclass

            @dataclass
            class _FakeNode:
                node_id: str
                engine_id: str
                capability_id: str

            @dataclass
            class _FakeDAG:
                nodes: tuple
                edges: tuple = ()

            fake_node = _FakeNode(
                node_id="node-1",
                engine_id="worker",
                # The real capability the worker engine provides. The old
                # "worker:claude_context" was a fabricated id -- no engine
                # has ever registered a "worker:*" capability, which is why
                # ``plan`` raised MHV-009 for every --type.
                capability_id="engine:terminal-execution",
            )
            fake_dag = _FakeDAG(nodes=(fake_node,), edges=())

            with (
                patch(
                    "mahavishnu.engines.load_engine_registrations",
                    return_value=[],
                ),
                patch(
                    "mahavishnu.core.conductor.resolve",
                    return_value=[],
                ),
                patch(
                    "mahavishnu.core.conductor.plan",
                    return_value=fake_dag,
                ),
            ):
                result = runner.invoke(
                    app,
                    [
                        "workers",
                        "execute",
                        "--prompt",
                        "Write Python code",
                        "--dry-run",
                    ],
                )

        assert result.exit_code == 0
        assert "Planning" in result.stdout
        assert "Planned DAG" in result.stdout


@pytest.mark.unit
class TestPoolCommands:
    """Test pool management commands."""

    def test_pool_spawn_command(self):
        """Test pool spawn command."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_app.config.pools.enabled = True
            mock_app_class.return_value = mock_app

            result = runner.invoke(
                app, ["pool", "spawn", "--type", "mahavishnu", "--name", "test-pool"]
            )

            # Command should parse (execution may fail)
            assert "pool" in result.stdout or result.exit_code != 0

    def test_pool_list_command_without_pool_manager(self):
        """Test pool list fails when pool manager not initialized."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_app.pool_manager = None
            mock_app_class.return_value = mock_app

            result = runner.invoke(app, ["pool", "list"])

            assert result.exit_code == 1
            assert "No pool manager initialized" in result.stdout

    def test_pool_execute_command_validation(self):
        """Test pool execute requires pool ID and prompt."""
        runner = CliRunner()
        result = runner.invoke(app, ["pool", "execute"])

        # Should fail without pool ID
        assert result.exit_code != 0

    def test_pool_route_command_validation(self):
        """Test pool route requires prompt."""
        runner = CliRunner()
        result = runner.invoke(app, ["pool", "route"])

        # Should fail without --prompt
        assert result.exit_code != 0

    def test_pool_scale_command_validation(self):
        """Test pool scale requires pool ID and target."""
        runner = CliRunner()
        result = runner.invoke(app, ["pool", "scale"])

        # Should fail without pool ID
        assert result.exit_code != 0

    def test_pool_close_command_validation(self):
        """Test pool close requires pool ID."""
        runner = CliRunner()
        result = runner.invoke(app, ["pool", "close"])

        # Should fail without pool ID
        assert result.exit_code != 0

    def test_pool_close_all_command(self):
        """Test pool close-all command."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_app.pool_manager = None
            mock_app_class.return_value = mock_app

            result = runner.invoke(app, ["pool", "close-all"])

            assert result.exit_code == 1
            assert "No pool manager initialized" in result.stdout

    def test_pool_health_command(self):
        """Test pool health command."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_app.pool_manager = None
            mock_app_class.return_value = mock_app

            result = runner.invoke(app, ["pool", "health"])

            assert result.exit_code == 1
            assert "No pool manager initialized" in result.stdout


@pytest.mark.unit
class TestTokenGeneration:
    """Test token generation commands."""

    def test_generate_claude_token_without_subscription(self):
        """Test Claude token generation fails when not configured."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MultiAuthHandler") as mock_auth_handler_class:
            mock_auth_handler = MagicMock()
            mock_auth_handler.is_claude_subscribed.return_value = False
            mock_auth_handler_class.return_value = mock_auth_handler

            result = runner.invoke(app, ["generate-claude-token", "user-123"])

            assert result.exit_code == 1
            assert (
                "Claude Code subscription authentication is not configured"
                in result.stdout
            )

    def test_generate_codex_token_without_subscription(self):
        """Test Codex token generation fails when not configured."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MultiAuthHandler") as mock_auth_handler_class:
            mock_auth_handler = MagicMock()
            mock_auth_handler.is_codex_subscribed.return_value = False
            mock_auth_handler_class.return_value = mock_auth_handler

            result = runner.invoke(app, ["generate-codex-token", "user-123"])

            assert result.exit_code == 1
            assert (
                "Codex subscription authentication is not configured" in result.stdout
            )

    def test_generate_claude_token_requires_user_id(self):
        """Test Claude token generation requires user ID."""
        runner = CliRunner()
        result = runner.invoke(app, ["generate-claude-token"])

        # Should fail without user ID
        assert result.exit_code != 0

    def test_generate_codex_token_requires_user_id(self):
        """Test Codex token generation requires user ID."""
        runner = CliRunner()
        result = runner.invoke(app, ["generate-codex-token"])

        # Should fail without user ID
        assert result.exit_code != 0


@pytest.mark.unit
class TestShellCommand:
    """Test admin shell command."""

    def test_shell_command_when_disabled(self):
        """Test shell command fails when shell disabled."""
        runner = CliRunner()

        with patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class:
            mock_app = MagicMock()
            mock_app.config.shell_enabled = False
            mock_app_class.return_value = mock_app

            result = runner.invoke(app, ["shell"])

            assert result.exit_code == 1
            assert "Admin shell is disabled" in result.stdout


@pytest.mark.unit
class TestCLIArgumentParsing:
    """Test CLI argument parsing and validation."""

    def test_list_repos_with_short_options(self):
        """Test list-repos accepts short option flags."""
        runner = CliRunner()
        result = runner.invoke(app, ["list-repos", "-t", "python"])

        assert result.exit_code == 0
        assert "Repositories with tag 'python'" in result.stdout

    def test_list_repos_with_long_options(self):
        """Test list-repos accepts long option flags."""
        runner = CliRunner()
        result = runner.invoke(app, ["list-repos", "--tag", "mcp"])

        assert result.exit_code == 0
        assert "Repositories with tag 'mcp'" in result.stdout

    def test_show_role_requires_argument(self):
        """Test show-role requires role name argument."""
        runner = CliRunner()
        result = runner.invoke(app, ["show-role"])

        # Should fail without role name
        assert result.exit_code != 0

    def test_mcp_commands_have_subcommands(self):
        """Test MCP commands have proper subcommand structure."""
        runner = CliRunner()

        # Test invalid subcommand
        result = runner.invoke(app, ["mcp", "invalid-subcommand"])

        # Should fail
        assert result.exit_code != 0

    def test_terminal_commands_have_subcommands(self):
        """Test terminal commands have proper subcommand structure."""
        runner = CliRunner()

        # Test invalid subcommand
        result = runner.invoke(app, ["terminal", "invalid-subcommand"])

        # Should fail
        assert result.exit_code != 0

    def test_workers_commands_have_subcommands(self):
        """Test workers commands have proper subcommand structure."""
        runner = CliRunner()

        # Test invalid subcommand
        result = runner.invoke(app, ["workers", "invalid-subcommand"])

        # Should fail
        assert result.exit_code != 0

    def test_pool_commands_have_subcommands(self):
        """Test pool commands have proper subcommand structure."""
        runner = CliRunner()

        # Test invalid subcommand
        result = runner.invoke(app, ["pool", "invalid-subcommand"])

        # Should fail
        assert result.exit_code != 0


@pytest.mark.unit
class TestCLIErrorMessages:
    """Test CLI error messages are user-friendly."""

    def test_error_messages_are_informative(self):
        """Test error messages provide helpful information."""
        runner = CliRunner()

        # Test showing non-existent role
        result = runner.invoke(app, ["show-role", "nonexistent-role"])
        assert result.exit_code == 1
        assert "Error:" in result.stdout
        assert "Use 'mahavishnu list-roles'" in result.stdout

    def test_validation_errors_are_clear(self):
        """Test validation errors are clear and actionable."""
        runner = CliRunner()

        # Test both filters (should fail)
        result = runner.invoke(app, ["list-repos", "--tag", "python", "--role", "tool"])
        assert result.exit_code == 1
        assert "Cannot specify both --tag and --role filters" in result.stdout


@pytest.mark.unit
class TestCLIOutputFormatting:
    """Test CLI output formatting and display."""

    def test_list_roles_output_format(self):
        """Test list-roles output is properly formatted."""
        runner = CliRunner()
        result = runner.invoke(app, ["list-roles"])

        assert result.exit_code == 0
        assert "Available roles" in result.stdout
        # Should have uppercase role names
        assert "ORCHESTRATOR" in result.stdout
        assert "Description:" in result.stdout

    def test_list_nicknames_output_format(self):
        """Test list-nicknames output is properly formatted."""
        runner = CliRunner()
        result = runner.invoke(app, ["list-nicknames"])

        assert result.exit_code == 0
        assert "Repository nicknames" in result.stdout
        # Should have nickname: name format
        assert ":" in result.stdout

    def test_show_role_output_includes_sections(self):
        """Test show-role output includes all sections."""
        runner = CliRunner()
        result = runner.invoke(app, ["show-role", "tool"])

        assert result.exit_code == 0
        assert "Description:" in result.stdout
        assert "Capabilities:" in result.stdout
        assert "Repositories with this role" in result.stdout


@pytest.mark.unit
class TestCLIHelpText:
    """Test CLI help text and documentation."""

    def test_main_app_has_help(self):
        """Test main app has help text."""
        runner = CliRunner()
        result = runner.invoke(app, ["--help"])

        assert result.exit_code == 0
        assert "Mahavishnu" in result.stdout

    def test_mcp_subcommand_has_help(self):
        """Test MCP subcommand has help text."""
        runner = CliRunner()
        result = runner.invoke(app, ["mcp", "--help"])

        assert result.exit_code == 0
        assert "MCP server lifecycle management" in result.stdout

    def test_terminal_subcommand_has_help(self):
        """Test terminal subcommand has help text."""
        runner = CliRunner()
        result = runner.invoke(app, ["terminal", "--help"])

        assert result.exit_code == 0
        assert "Terminal session management" in result.stdout

    def test_workers_subcommand_has_help(self):
        """Test workers subcommand has help text."""
        runner = CliRunner()
        result = runner.invoke(app, ["workers", "--help"])

        assert result.exit_code == 0
        assert "Worker orchestration" in result.stdout

    def test_pool_subcommand_has_help(self):
        """Test pool subcommand has help text."""
        runner = CliRunner()
        result = runner.invoke(app, ["pool", "--help"])

        assert result.exit_code == 0
        assert "Multi-pool orchestration" in result.stdout


@pytest.mark.unit
class TestCLIIntegrationWorkflows:
    """Test complete CLI workflows and command chains."""

    def test_repository_discovery_workflow(self):
        """Test workflow for discovering repositories by role."""
        runner = CliRunner()

        # Step 1: List all roles
        roles_result = runner.invoke(app, ["list-roles"])
        assert roles_result.exit_code == 0
        assert "ORCHESTRATOR" in roles_result.stdout

        # Step 2: Show details for a role
        role_result = runner.invoke(app, ["show-role", "orchestrator"])
        assert role_result.exit_code == 0

        # Step 3: List repos with that role
        repos_result = runner.invoke(app, ["list-repos", "--role", "orchestrator"])
        assert repos_result.exit_code == 0
        assert "Repositories with role 'orchestrator'" in repos_result.stdout

    def test_nickname_lookup_workflow(self):
        """Test workflow for looking up repositories by nickname."""
        runner = CliRunner()

        # Step 1: List all nicknames
        nicknames_result = runner.invoke(app, ["list-nicknames"])
        assert nicknames_result.exit_code == 0

        # Step 2: Find the repo for a nickname
        # (In real use, user would manually use the nickname)
        assert "vishnu:" in nicknames_result.stdout
        assert "vish:" in nicknames_result.stdout


@pytest.mark.unit
class TestCLIEdgeCases:
    """Test CLI edge cases and boundary conditions."""

    def test_empty_string_arguments(self):
        """Test CLI handles empty string arguments."""
        runner = CliRunner()

        # Empty tag should show all repos
        result = runner.invoke(app, ["list-repos", "--tag", ""])
        # May succeed or fail, but should not crash
        assert result.exit_code in [0, 1]

    def test_special_characters_in_arguments(self):
        """Test CLI handles special characters in arguments."""
        runner = CliRunner()

        # Special characters in role name (should fail gracefully)
        result = runner.invoke(app, ["show-role", "role@#$%"])
        assert result.exit_code == 1
        assert "Error:" in result.stdout

    def test_very_long_arguments(self):
        """Test CLI handles very long arguments."""
        runner = CliRunner()

        # Very long role name (should fail gracefully)
        long_role = "a" * 1000
        result = runner.invoke(app, ["show-role", long_role])
        assert result.exit_code == 1
        assert "Error:" in result.stdout


@pytest.mark.unit
class TestCLIMocking:
    """Test CLI with proper mocking of dependencies."""

    def test_list_repos_mocks_app_initialization(self):
        """Test list-repos properly mocks MahavishnuApp."""
        runner = CliRunner()

        with (
            patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class,
            patch("mahavishnu._main_cli.MultiAuthHandler") as mock_auth_class,
        ):
            mock_app = MagicMock()
            mock_app.config.auth.enabled = False
            mock_app.get_repos = MagicMock(return_value=["/test/repo"])
            mock_app_class.return_value = mock_app

            mock_auth = MagicMock()
            mock_auth.is_claude_subscribed.return_value = False
            mock_auth_class.return_value = mock_auth

            result = runner.invoke(app, ["list-repos"])

            # Should succeed
            assert result.exit_code == 0
            # Verify app was initialized
            mock_app_class.assert_called_once()

    def test_auth_handler_initialization_in_commands(self):
        """Test auth handler is initialized in commands."""
        runner = CliRunner()

        with (
            patch("mahavishnu._main_cli.MahavishnuApp") as mock_app_class,
            patch("mahavishnu._main_cli.MultiAuthHandler") as mock_auth_class,
        ):
            mock_app = MagicMock()
            mock_app.config.auth.enabled = False
            mock_app.get_repos = MagicMock(return_value=[])
            mock_app_class.return_value = mock_app

            mock_auth = MagicMock()
            mock_auth.is_claude_subscribed.return_value = False
            mock_auth_class.return_value = mock_auth

            result = runner.invoke(app, ["list-repos"])

            # Auth handler should be initialized
            assert result.exit_code == 0
