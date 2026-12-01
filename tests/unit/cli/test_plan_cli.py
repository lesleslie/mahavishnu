"""Tests for `mahavishnu.cli.plan_cli` (Task 10)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mahavishnu.cli.plan_cli import plan_app

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def corpus_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the CLI's corpus-root resolution at this checkout.

    ``resolve_project_root`` honours ``MAHAVISHNU_PROJECT_ROOT`` -- the
    same override the MCP tool's root provider honours -- so the
    terminal and the agent rank the same corpus here, without either
    chdir-ing.
    """
    monkeypatch.setenv("MAHAVISHNU_PROJECT_ROOT", str(REPO_ROOT))


def _ranked_rows(output: str) -> list[str]:
    """The body rows of the rendered ranked-plans table."""
    rows: list[str] = []
    in_table = False
    for line in output.splitlines():
        if line.startswith("## Ranked plans"):
            in_table = True
            continue
        if not in_table:
            continue
        if not line.strip():
            # A blank line separates the heading from the table, and the
            # table from the next section. Neither ends the table.
            continue
        if not line.startswith("|"):
            break
        if line.startswith(("|---", "| Order")):
            continue
        rows.append(line)
    return rows


class TestPlanCLI:
    def test_help_renders(self, runner: CliRunner) -> None:
        result = runner.invoke(plan_app, ["--help"])
        assert result.exit_code == 0
        assert "list" in result.stdout
        assert "show" in result.stdout
        assert "vitals" in result.stdout
        assert "purge" in result.stdout

    def test_list_runs_against_fake_mcp(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        runner: CliRunner,
    ) -> None:
        # Ensure dev path is exercised (no MAHAVISHNU_MCP_URL set).
        monkeypatch.delenv("MAHAVISHNU_MCP_URL", raising=False)
        monkeypatch.setenv("HOME", str(tmp_path))
        result = runner.invoke(plan_app, ["list"])
        assert result.exit_code == 0


class TestPlanExecutionCLI:
    """``mahavishnu plan execution`` -- the ranking, from a terminal."""

    def test_execution_prints_ranked_rows(
        self, corpus_root: None, runner: CliRunner
    ) -> None:
        """The command prints rows, and every row states its surface and need."""
        result = runner.invoke(plan_app, ["execution", "--limit", "3"])

        assert result.exit_code == 0
        assert "Surface" in result.output
        assert "Needs" in result.output
        assert len(_ranked_rows(result.output)) == 3

    def test_execution_json_emits_the_payload(
        self, corpus_root: None, runner: CliRunner
    ) -> None:
        """``--json`` emits the same payload the MCP tool returns."""
        result = runner.invoke(plan_app, ["execution", "--limit", "3", "--json"])

        assert result.exit_code == 0
        payload = json.loads(result.output)
        assert payload["status"] == "ok"
        assert payload["corpus"]["available"] is True
        assert len(payload["ranked"]) == 3
        assert all(row["needs"] for row in payload["ranked"])

    def test_execution_json_is_the_api_payload(
        self, corpus_root: None, runner: CliRunner
    ) -> None:
        """The CLI's payload IS the API's payload.

        Three callers, one implementation: the generator, the MCP tool
        and the CLI must not be able to drift apart. The MCP tool is
        pinned to the API by the e2e test; this pins the third caller.
        """
        from mahavishnu.plan_execution_index.api import (
            build_execution_index,
            execution_payload,
        )

        result = runner.invoke(plan_app, ["execution", "--limit", "3", "--json"])

        expected = execution_payload(build_execution_index(REPO_ROOT, limit=3))
        assert json.loads(result.output) == json.loads(
            json.dumps(expected, default=str)
        )

    def test_execution_json_and_markdown_are_mutually_exclusive(
        self, corpus_root: None, runner: CliRunner
    ) -> None:
        """Two output formats, one answer: asking for both is a mistake."""
        result = runner.invoke(plan_app, ["execution", "--json", "--markdown"])

        assert result.exit_code == 2
        assert "mutually exclusive" in result.output

    def test_an_unreadable_corpus_is_reported_and_exits_non_zero(
        self,
        monkeypatch: pytest.MonkeyPatch,
        runner: CliRunner,
    ) -> None:
        """An empty ranking and "no corpus" must not look alike.

        So the command says which one it is, and an unreadable corpus
        is a failure rather than an empty table.
        """
        monkeypatch.setenv("MAHAVISHNU_PROJECT_ROOT", "/nonexistent/corpus/root")

        result = runner.invoke(plan_app, ["execution", "--limit", "3"])

        assert result.exit_code == 1
        assert "corpus unavailable" in result.output
        assert "repository root not found" in result.output

    def test_the_command_is_reachable_from_the_root_cli(
        self, corpus_root: None, runner: CliRunner
    ) -> None:
        """``mahavishnu plan execution`` -- reachable from the operator shell."""
        from mahavishnu._main_cli import app

        result = runner.invoke(app, ["plan", "execution", "--limit", "1"])

        assert result.exit_code == 0
        assert len(_ranked_rows(result.output)) == 1
