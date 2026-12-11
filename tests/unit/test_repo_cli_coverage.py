"""Coverage-push tests for the 5 missed lines in mahavishnu/cli/repo_cli.py."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from mahavishnu.cli import repo_cli
from mahavishnu.cli.repo_cli import _load_catalog
from scripts.bodai_paths import resolve_projects_root

#: The projects root -- the directory that holds the fleet checkouts.
#: Resolved through the shared chain so this path is correct on every
#: machine rather than correct on one (see ``scripts/bodai_paths``).
PROJECTS_ROOT = resolve_projects_root()

KNOWN_REPO_PATH = str(PROJECTS_ROOT / "mahavishnu")


@pytest.fixture(autouse=True)
def _populate_catalog() -> None:
    """Seed the module-level catalog so catalog-backed calls succeed."""
    repo_cli._CATALOG.clear()
    repo_cli._CATALOG[KNOWN_REPO_PATH] = "mahavishnu"


def test_load_catalog_returns_empty_when_missing(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_load_catalog returns {} when the manifest does not exist."""
    monkeypatch.setattr(repo_cli, "REPOS_CATALOG_PATH", tmp_path / "missing.yaml")
    assert _load_catalog() == {}


def test_diff_command_echoes_diff_repo_output() -> None:
    """Lines 106-107: the `diff` subcommand calls diff_repo and echoes the result."""
    runner = CliRunner()
    with patch("mahavishnu.cli.repo_cli.diff_repo") as mock_diff:
        mock_diff.return_value = "diff --git a/x b/x\n"
        result = runner.invoke(
            repo_cli.repo_app,
            ["diff", "--path", KNOWN_REPO_PATH, "--ref1", "HEAD", "--ref2", "main"],
        )
    assert result.exit_code == 0
    mock_diff.assert_called_once_with(KNOWN_REPO_PATH, ref1="HEAD", ref2="main")
    assert "diff --git a/x b/x" in result.output


def test_pr_create_command_echoes_pr_url() -> None:
    """Lines 115-116: the `pr-create` subcommand calls create_pr and echoes the URL."""
    runner = CliRunner()
    with patch("mahavishnu.cli.repo_cli.create_pr") as mock_create:
        mock_create.return_value = "https://github.com/owner/repo/pull/1"
        result = runner.invoke(
            repo_cli.repo_app,
            ["pr-create", "--path", KNOWN_REPO_PATH],
        )
    assert result.exit_code == 0
    mock_create.assert_called_once_with(KNOWN_REPO_PATH)
    assert "https://github.com/owner/repo/pull/1" in result.output
