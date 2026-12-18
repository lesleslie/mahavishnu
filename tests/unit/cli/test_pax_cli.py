"""Tests for ``mahavishnu pax sync-policy`` and its core sync logic.

Every test builds its own throwaway profile; none touches the real fleet
profile under ``~/.config``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from mahavishnu._main_cli import app as main_app
from mahavishnu.core.errors import ValidationError
from mahavishnu.core.pax_policy_sync import REPO_POLICY_SOURCE, sync_policy_plugin
from mahavishnu.workers.pax_launch import (
    PAX_DATABASE_ENV,
    PAX_HOME_ENV,
    PAX_POLICY_PLUGIN,
)

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()

pytestmark = pytest.mark.unit


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A profile laid out as docs/llm-routing.md describes; returns its plugins dir."""
    home = tmp_path / "pax-fleet"
    config = home / "pydantic-ai-pax"
    plugins = config / "plugins"
    plugins.mkdir(parents=True)
    (config / "config.db").write_bytes(b"")
    monkeypatch.setenv(PAX_HOME_ENV, str(home))
    monkeypatch.setenv(PAX_DATABASE_ENV, str(config / "config.db"))
    return plugins


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "policy_source.py"
    path.write_text("# policy v1\n")
    return path


class TestSyncPolicyPlugin:
    def test_repo_source_exists(self) -> None:
        assert REPO_POLICY_SOURCE.is_file()

    def test_copies_when_absent(self, profile: Path, source: Path) -> None:
        result = sync_policy_plugin(source)

        destination = profile / f"{PAX_POLICY_PLUGIN}.py"
        assert result.status == "copied"
        assert result.destination == destination.resolve()
        assert destination.read_text() == "# policy v1\n"

    def test_second_run_is_a_noop(self, profile: Path, source: Path) -> None:
        sync_policy_plugin(source)
        destination = profile / f"{PAX_POLICY_PLUGIN}.py"
        before = destination.stat().st_mtime_ns

        result = sync_policy_plugin(source)

        assert result.status == "up_to_date"
        assert destination.stat().st_mtime_ns == before

    def test_updates_a_drifted_copy(self, profile: Path, source: Path) -> None:
        destination = profile / f"{PAX_POLICY_PLUGIN}.py"
        destination.write_text("# stale policy\n")

        result = sync_policy_plugin(source)

        assert result.status == "updated"
        assert destination.read_text() == "# policy v1\n"

    def test_leaves_no_temp_files_and_other_plugins_alone(
        self, profile: Path, source: Path
    ) -> None:
        (profile / "minimax.py").write_text("# provider\n")

        sync_policy_plugin(source)

        assert sorted(p.name for p in profile.iterdir()) == [
            f"{PAX_POLICY_PLUGIN}.py",
            "minimax.py",
        ]

    def test_refuses_a_symlinked_destination(
        self, profile: Path, source: Path, tmp_path: Path
    ) -> None:
        outside = tmp_path / "outside.py"
        outside.write_text("# elsewhere\n")
        (profile / f"{PAX_POLICY_PLUGIN}.py").symlink_to(outside)

        with pytest.raises(ValidationError, match="regular file"):
            sync_policy_plugin(source)
        assert outside.read_text() == "# elsewhere\n"

    def test_refuses_when_home_unset(
        self, monkeypatch: pytest.MonkeyPatch, source: Path
    ) -> None:
        monkeypatch.delenv(PAX_HOME_ENV, raising=False)

        with pytest.raises(ValidationError, match=PAX_HOME_ENV):
            sync_policy_plugin(source)

    def test_refuses_when_home_missing(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, source: Path
    ) -> None:
        monkeypatch.setenv(PAX_HOME_ENV, str(tmp_path / "absent"))

        with pytest.raises(ValidationError, match=PAX_HOME_ENV):
            sync_policy_plugin(source)

    def test_refuses_database_outside_home(
        self,
        profile: Path,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        source: Path,
    ) -> None:
        stray = tmp_path / "stray.db"
        stray.write_bytes(b"")
        monkeypatch.setenv(PAX_DATABASE_ENV, str(stray))

        with pytest.raises(ValidationError, match="inside"):
            sync_policy_plugin(source)
        assert not (tmp_path / "plugins").exists()

    def test_refuses_when_database_unset(
        self, profile: Path, monkeypatch: pytest.MonkeyPatch, source: Path
    ) -> None:
        monkeypatch.delenv(PAX_DATABASE_ENV)

        with pytest.raises(ValidationError, match=PAX_DATABASE_ENV):
            sync_policy_plugin(source)

    def test_refuses_missing_source(self, profile: Path, tmp_path: Path) -> None:
        with pytest.raises(ValidationError, match="source not found"):
            sync_policy_plugin(tmp_path / "nope.py")


class TestSyncPolicyCommand:
    def test_registered_on_main_cli(self) -> None:
        result = runner.invoke(main_app, ["pax", "sync-policy", "--help"])

        assert result.exit_code == 0
        assert "policy" in result.output.lower()

    def test_reports_copy_then_noop(self, profile: Path) -> None:
        first = runner.invoke(main_app, ["pax", "sync-policy"])
        second = runner.invoke(main_app, ["pax", "sync-policy"])

        destination = profile / f"{PAX_POLICY_PLUGIN}.py"
        assert first.exit_code == 0
        assert "copied" in first.output
        assert second.exit_code == 0
        assert "already up to date" in second.output
        assert destination.read_bytes() == REPO_POLICY_SOURCE.read_bytes()

    def test_fails_closed_without_profile(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(PAX_HOME_ENV, raising=False)

        result = runner.invoke(main_app, ["pax", "sync-policy"])

        assert result.exit_code == 1
        assert PAX_HOME_ENV in result.output
