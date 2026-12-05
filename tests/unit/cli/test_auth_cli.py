"""Tests for `mahavishnu auth status`.

The command is the operator's window into the identity channel: which
mode the gate is running in, which credentials are bound to which
principals, and whether the credential in the operator's own
environment resolves.

Two properties matter and are pinned here:

* the command never prints a credential value — a binding is a secret,
  and this output lands in a terminal and in scrollback;
* verified mode with no bound credential is reported as a failure,
  because that configuration denies every gated tool.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from mahavishnu.cli.auth_cli import auth_app
from mahavishnu.core.principals import PrincipalSpec, write_principals
from mahavishnu.mcp.identity import MODE_CLAIMED, MODE_VERIFIED

FLEET_CREDENTIAL_ENV_VAR = "MAHAVISHNU_FLEET_CREDENTIAL"
OPERATOR_CREDENTIAL_ENV_VAR = "MAHAVISHNU_OPERATOR_CREDENTIAL"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the command off the operator's real declarations."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MAHAVISHNU_PRINCIPALS_FILE", raising=False)
    monkeypatch.delenv(FLEET_CREDENTIAL_ENV_VAR, raising=False)
    monkeypatch.delenv(OPERATOR_CREDENTIAL_ENV_VAR, raising=False)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def _pin_mode(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setattr("mahavishnu.cli.auth_cli.identity_mode", lambda *a, **k: mode)


class TestStatus:
    """The command reports the mode and the bindings."""

    def test_it_reports_the_claimed_mode(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pin_mode(monkeypatch, MODE_CLAIMED)
        result = runner.invoke(auth_app, ["status"])
        assert result.exit_code == 0
        assert "identity mode: claimed" in result.stdout

    def test_it_reports_the_verified_mode(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pin_mode(monkeypatch, MODE_VERIFIED)
        result = runner.invoke(auth_app, ["status"])
        assert result.exit_code == 0
        assert "identity mode: verified" in result.stdout

    def test_it_lists_the_built_in_bindings(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pin_mode(monkeypatch, MODE_CLAIMED)
        monkeypatch.setenv(FLEET_CREDENTIAL_ENV_VAR, "f" * 48)
        result = runner.invoke(auth_app, ["status"])
        assert "mahavishnu-internal" in result.stdout
        assert "mahavishnu-plan-reader" in result.stdout

    def test_it_lists_a_declared_binding(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        principals_file = tmp_path / "principals.yaml"
        monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(principals_file))
        monkeypatch.setenv(OPERATOR_CREDENTIAL_ENV_VAR, "o" * 48)
        write_principals(
            [
                PrincipalSpec(
                    user_id="mahavishnu-operator",
                    roles=["admin"],
                    credential_env_var=OPERATOR_CREDENTIAL_ENV_VAR,
                )
            ],
            principals_file,
        )
        result = runner.invoke(auth_app, ["status"])
        assert "mahavishnu-operator" in result.stdout
        assert "declared:MAHAVISHNU_OPERATOR_CREDENTIAL" in result.stdout

    def test_it_reports_the_principal_the_operator_credential_names(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pin_mode(monkeypatch, MODE_VERIFIED)
        monkeypatch.setenv(OPERATOR_CREDENTIAL_ENV_VAR, "o" * 48)
        result = runner.invoke(auth_app, ["status"])
        # No declared principal binds it, so it matches nothing — and the
        # command says so rather than pretending it resolved.
        assert "matches no binding" in result.stdout


class TestTheCredentialIsNeverPrinted:
    """A binding is a secret, and this output lands in scrollback."""

    def test_no_credential_value_appears(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        credential = "z" * 48
        principals_file = tmp_path / "principals.yaml"
        monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(principals_file))
        monkeypatch.setenv(OPERATOR_CREDENTIAL_ENV_VAR, credential)
        write_principals(
            [
                PrincipalSpec(
                    user_id="mahavishnu-operator",
                    roles=["admin"],
                    credential_env_var=OPERATOR_CREDENTIAL_ENV_VAR,
                )
            ],
            principals_file,
        )
        result = runner.invoke(auth_app, ["status"])
        assert credential not in result.stdout
        assert "mahavishnu-operator" in result.stdout

    def test_the_fleet_credential_value_never_appears(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        credential = "q" * 48
        monkeypatch.setenv(FLEET_CREDENTIAL_ENV_VAR, credential)
        result = runner.invoke(auth_app, ["status"])
        assert credential not in result.stdout


class TestVerifiedModeWithNoBinding:
    """That configuration denies every gated tool, so it is a failure."""

    def test_it_exits_nonzero(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pin_mode(monkeypatch, MODE_VERIFIED)
        monkeypatch.setattr(
            "mahavishnu.cli.auth_cli.build_credential_bindings", lambda: []
        )
        result = runner.invoke(auth_app, ["status"])
        assert result.exit_code == 1
        assert "every gated tool would be denied" in result.stdout

    def test_it_exits_zero_when_a_binding_exists(
        self, runner: CliRunner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pin_mode(monkeypatch, MODE_VERIFIED)
        result = runner.invoke(auth_app, ["status"])
        assert result.exit_code == 0
