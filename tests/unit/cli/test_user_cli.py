"""Tests for `mahavishnu.cli.user_cli` and the declared-principals store.

User provisioning used to be the MCP tool ``mahavishnu_create_user``.
That tool was a privilege-escalation path: it carried no auth gate, and
its only check sat inside ``if user_id_caller:`` — a parameter that
defaults to ``None`` — so any client that could reach the server could
mint itself an ``admin`` principal and hold every permission in the
system.

These tests pin the replacement:

* the tool is gone from the registry, the version map and the served
  surface;
* a principal is *declared* in a file, and the server registers the
  declaration on its next start;
* the CLI refuses a role the build does not know.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from mahavishnu.cli.user_cli import user_app
from mahavishnu.core.errors import ConfigurationError
from mahavishnu.core.permissions import RBACManager
from mahavishnu.core.principals import (
    PrincipalSpec,
    read_principals,
    write_principals,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def principals_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the principals store at a scratch file."""
    path = tmp_path / "principals.yaml"
    monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(path))
    return path


class TestTheToolIsGone:
    """The escalation path must not come back."""

    def test_the_registry_does_not_list_it(self) -> None:
        from mahavishnu.mcp.tool_versions import TOOL_VERSIONS

        assert "mahavishnu_create_user" not in TOOL_VERSIONS

    @pytest.mark.parametrize(
        "profile",
        ["minimal", "standard", "full", "full_production"],
    )
    def test_the_served_surface_does_not_carry_it(self, profile: str) -> None:
        path = REPO_ROOT / "tests" / "fixtures" / profile / "tool_names.json"
        names = json.loads(path.read_text(encoding="utf-8"))

        assert "mahavishnu_create_user" not in names

    def test_the_surface_snapshot_does_not_carry_it(self) -> None:
        path = REPO_ROOT / "tests" / "fixtures" / "mcp_surface" / "tools_list.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        names = [tool["name"] for tool in document["servers"]["mahavishnu"]["tools"]]

        assert "mahavishnu_create_user" not in names


class TestThePrincipalsStore:
    def test_a_missing_file_declares_nothing(self, tmp_path: Path) -> None:
        assert read_principals(tmp_path / "absent.yaml") == []

    def test_a_round_trip_preserves_the_declaration(self, tmp_path: Path) -> None:
        path = tmp_path / "principals.yaml"
        write_principals(
            [
                PrincipalSpec("alice", ["admin"], None),
                PrincipalSpec("carol", ["developer"], ["github.com/example/repo"]),
            ],
            path,
        )

        assert read_principals(path) == [
            PrincipalSpec("alice", ["admin"], None),
            PrincipalSpec("carol", ["developer"], ["github.com/example/repo"]),
        ]

    def test_an_empty_file_declares_nothing(self, tmp_path: Path) -> None:
        path = tmp_path / "principals.yaml"
        path.write_text("principals: []\n", encoding="utf-8")

        assert read_principals(path) == []

    def test_a_malformed_file_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "principals.yaml"
        path.write_text("principals: not-a-list\n", encoding="utf-8")

        with pytest.raises(ConfigurationError):
            read_principals(path)

    def test_an_entry_without_a_user_id_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "principals.yaml"
        path.write_text("principals:\n- roles: [admin]\n", encoding="utf-8")

        with pytest.raises(ConfigurationError):
            read_principals(path)


class TestTheServerRegistersDeclaredPrincipals:
    def test_a_declared_principal_is_registered(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from mahavishnu.core.bootstrap import _register_declared_principals

        path = tmp_path / "principals.yaml"
        write_principals([PrincipalSpec("alice", ["admin"], None)], path)
        monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(path))

        manager = RBACManager(SimpleNamespace())
        _register_declared_principals(manager)

        assert "alice" in manager.users
        assert [role.name for role in manager.users["alice"].roles] == ["admin"]

    def test_an_unknown_role_is_skipped(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A role this build does not know is a warning, not a failure."""
        from mahavishnu.core.bootstrap import _register_declared_principals

        path = tmp_path / "principals.yaml"
        write_principals([PrincipalSpec("bob", ["wizard"], None)], path)
        monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(path))

        manager = RBACManager(SimpleNamespace())
        _register_declared_principals(manager)

        assert "bob" not in manager.users

    def test_a_malformed_file_does_not_stop_the_registration(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from mahavishnu.core.bootstrap import _register_declared_principals

        path = tmp_path / "principals.yaml"
        path.write_text("principals: nonsense\n", encoding="utf-8")
        monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(path))

        manager = RBACManager(SimpleNamespace())
        _register_declared_principals(manager)

        assert manager.users == {}


class TestTheCommand:
    def test_create_declares_the_principal(
        self, runner: CliRunner, principals_file: Path
    ) -> None:
        result = runner.invoke(
            user_app, ["create", "alice", "--role", "admin"], catch_exceptions=False
        )

        assert result.exit_code == 0
        assert read_principals(principals_file) == [
            PrincipalSpec("alice", ["admin"], None)
        ]

    def test_create_records_a_repository_scope(
        self, runner: CliRunner, principals_file: Path
    ) -> None:
        result = runner.invoke(
            user_app,
            [
                "create",
                "carol",
                "--role",
                "developer",
                "--repo",
                "github.com/example/repo",
            ],
            catch_exceptions=False,
        )

        assert result.exit_code == 0
        assert read_principals(principals_file) == [
            PrincipalSpec("carol", ["developer"], ["github.com/example/repo"])
        ]

    def test_create_refuses_an_unknown_role(
        self, runner: CliRunner, principals_file: Path
    ) -> None:
        result = runner.invoke(user_app, ["create", "bob", "--role", "wizard"])

        assert result.exit_code == 1
        assert "unknown role" in result.output
        assert read_principals(principals_file) == []

    def test_create_refuses_a_duplicate(
        self, runner: CliRunner, principals_file: Path
    ) -> None:
        runner.invoke(
            user_app, ["create", "alice", "--role", "admin"], catch_exceptions=False
        )
        result = runner.invoke(user_app, ["create", "alice", "--role", "viewer"])

        assert result.exit_code == 1
        assert "already declared" in result.output

    def test_list_shows_the_declared_principals(
        self, runner: CliRunner, principals_file: Path
    ) -> None:
        write_principals([PrincipalSpec("alice", ["admin"], None)], principals_file)

        result = runner.invoke(user_app, ["list"], catch_exceptions=False)

        assert result.exit_code == 0
        assert "alice" in result.output
        assert "admin" in result.output

    def test_list_says_when_there_is_nothing(
        self, runner: CliRunner, principals_file: Path
    ) -> None:
        result = runner.invoke(user_app, ["list"], catch_exceptions=False)

        assert result.exit_code == 0
        assert "No principals declared" in result.output

    def test_delete_removes_the_declaration(
        self, runner: CliRunner, principals_file: Path
    ) -> None:
        write_principals([PrincipalSpec("alice", ["admin"], None)], principals_file)

        result = runner.invoke(user_app, ["delete", "alice"], catch_exceptions=False)

        assert result.exit_code == 0
        assert read_principals(principals_file) == []

    def test_delete_refuses_an_undeclared_principal(
        self, runner: CliRunner, principals_file: Path
    ) -> None:
        result = runner.invoke(user_app, ["delete", "nobody"])

        assert result.exit_code == 1
        assert "not declared" in result.output
