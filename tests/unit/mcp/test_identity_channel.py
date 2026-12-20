"""Tests for the verified identity channel — the credential registry.

The registry is what makes the auth gate a real boundary: a credential
is bound to a principal in a file the *server* holds, so the name the
gate authorises is a name the server chose rather than one the caller
wrote into the tool's arguments.

These tests pin:

* the built-in bindings — the per-process self-call token and the
  fleet credential;
* the declared-principal binding, where the policy file names the
  *environment variable* that holds the credential and never the
  credential itself;
* that an unregistered credential resolves to nothing;
* that the comparison does not stop at the first match, so the time a
  verification takes does not depend on which binding matched;
* that a binding's ``repr`` does not leak the credential.
"""

from __future__ import annotations

import hmac
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from key_value.aio.errors import DeserializationError
import pytest

from mahavishnu.core.errors import ConfigurationError
from mahavishnu.core.principals import PrincipalSpec, write_principals
from mahavishnu.mcp.fleet_auth import PLAN_READER_USER_ID
from mahavishnu.mcp.identity import (
    MIN_CREDENTIAL_LENGTH,
    MODE_CLAIMED,
    MODE_STATE_KEY,
    MODE_VERIFIED,
    CredentialBinding,
    _declared_principals,
    build_credential_bindings,
    identity_mode,
    read_identity_mode,
    resolve_credential,
)
from mahavishnu.mcp.internal_auth import INTERNAL_SERVICE_USER_ID, get_internal_token

if TYPE_CHECKING:
    from pathlib import Path

FLEET_CREDENTIAL_ENV_VAR = "MAHAVISHNU_FLEET_CREDENTIAL"


@pytest.fixture(autouse=True)
def _isolate_the_default_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the default store out of the operator's real home directory.

    The default path is machine-local, so a test that reached it would
    read — and bind — the developer's own declarations.
    """
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MAHAVISHNU_PRINCIPALS_FILE", raising=False)
    monkeypatch.delenv(FLEET_CREDENTIAL_ENV_VAR, raising=False)
    monkeypatch.delenv("MAHAVISHNU_TEST_CREDENTIAL", raising=False)


def _settings(mode: str) -> SimpleNamespace:
    """A settings-shaped object carrying only the identity mode."""
    return SimpleNamespace(identity=SimpleNamespace(mode=mode))


class TestTheBuiltInBindings:
    """The two credentials the server always knows."""

    def test_the_internal_token_names_the_internal_principal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bindings = build_credential_bindings()
        internal = [b for b in bindings if b.source == "internal"]
        assert len(internal) == 1
        assert internal[0].principal == INTERNAL_SERVICE_USER_ID

    def test_the_fleet_credential_names_the_plan_reader(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        credential = "f" * 48
        monkeypatch.setenv(FLEET_CREDENTIAL_ENV_VAR, credential)
        bindings = build_credential_bindings()
        fleet = [b for b in bindings if b.source == "fleet"]
        assert len(fleet) == 1
        assert fleet[0].principal == PLAN_READER_USER_ID

    def test_no_fleet_credential_means_no_fleet_binding(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(FLEET_CREDENTIAL_ENV_VAR, raising=False)
        bindings = build_credential_bindings()
        assert [b for b in bindings if b.source == "fleet"] == []

    def test_a_short_fleet_credential_is_not_a_binding(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A truncated secret must not become a usable credential."""
        monkeypatch.setenv(FLEET_CREDENTIAL_ENV_VAR, "x" * (MIN_CREDENTIAL_LENGTH - 1))
        bindings = build_credential_bindings()
        assert [b for b in bindings if b.source == "fleet"] == []


class TestResolution:
    """A credential resolves to a principal; anything else does not."""

    def test_the_internal_token_resolves(self) -> None:
        binding = resolve_credential(get_internal_token())
        assert binding is not None
        assert binding.principal == INTERNAL_SERVICE_USER_ID

    def test_an_unregistered_credential_resolves_to_nothing(self) -> None:
        assert resolve_credential("not-a-registered-credential") is None

    def test_no_credential_resolves_to_nothing(self) -> None:
        assert resolve_credential(None) is None
        assert resolve_credential("") is None

    def test_the_fleet_credential_resolves_to_the_plan_reader(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        credential = "f" * 48
        monkeypatch.setenv(FLEET_CREDENTIAL_ENV_VAR, credential)
        binding = resolve_credential(credential)
        assert binding is not None
        assert binding.principal == PLAN_READER_USER_ID


class TestTheDeclaredBinding:
    """A declared principal names the credential it speaks with."""

    def test_a_declared_principal_binds_its_credential(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        principals_file = tmp_path / "principals.yaml"
        monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(principals_file))
        monkeypatch.setenv("MAHAVISHNU_TEST_CREDENTIAL", "t" * 48)
        write_principals(
            [
                PrincipalSpec(
                    user_id="mahavishnu-operator",
                    roles=["admin"],
                    credential_env_var="MAHAVISHNU_TEST_CREDENTIAL",
                )
            ],
            principals_file,
        )

        bindings = build_credential_bindings()
        declared = [b for b in bindings if b.source.startswith("declared:")]
        assert len(declared) == 1
        assert declared[0].principal == "mahavishnu-operator"

        binding = resolve_credential("t" * 48)
        assert binding is not None
        assert binding.principal == "mahavishnu-operator"

    def test_a_declared_principal_without_a_credential_is_not_bound(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """No credential env var means the principal stays name-only."""
        principals_file = tmp_path / "principals.yaml"
        monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(principals_file))
        write_principals(
            [PrincipalSpec(user_id="mahavishnu-operator", roles=["admin"])],
            principals_file,
        )
        bindings = build_credential_bindings()
        assert [b for b in bindings if b.principal == "mahavishnu-operator"] == []

    def test_an_unset_credential_variable_means_no_binding(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        principals_file = tmp_path / "principals.yaml"
        monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(principals_file))
        write_principals(
            [
                PrincipalSpec(
                    user_id="mahavishnu-operator",
                    roles=["admin"],
                    credential_env_var="MAHAVISHNU_TEST_CREDENTIAL",
                )
            ],
            principals_file,
        )
        monkeypatch.delenv("MAHAVISHNU_TEST_CREDENTIAL", raising=False)
        bindings = build_credential_bindings()
        assert [b for b in bindings if b.principal == "mahavishnu-operator"] == []


class TestThePolicyFileHoldsPolicy:
    """A secret must not be able to land in the principals file."""

    def test_the_write_refuses_a_credential_that_is_not_a_variable_name(
        self, tmp_path: Path
    ) -> None:
        """The last gate before a secret reaches a policy file.

        The read path already rejects it — a value that is not an
        environment variable name fails the parse, so the declaration
        never binds. The write path refuses it too, so the secret never
        reaches the file at all.
        """
        with pytest.raises(ConfigurationError):
            write_principals(
                [
                    PrincipalSpec(
                        user_id="mahavishnu-operator",
                        roles=["admin"],
                        credential_env_var="hunter2-is-not-a-variable-name",
                    )
                ],
                tmp_path / "principals.yaml",
            )

    def test_the_write_accepts_a_variable_name(self, tmp_path: Path) -> None:
        path = tmp_path / "principals.yaml"
        write_principals(
            [
                PrincipalSpec(
                    user_id="mahavishnu-operator",
                    roles=["admin"],
                    credential_env_var="MAHAVISHNU_OPERATOR_CREDENTIAL",
                )
            ],
            path,
        )
        assert "MAHAVISHNU_OPERATOR_CREDENTIAL" in path.read_text(encoding="utf-8")


class TestTheComparisonDoesNotLeak:
    """The verification compares every candidate, not just until a match."""

    def test_every_candidate_is_compared(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A match on the *first* binding still compares the rest.

        An early exit would make the time a verification takes depend on
        which binding matched, which is an oracle for the credential's
        position in the registry.
        """
        principals_file = tmp_path / "principals.yaml"
        monkeypatch.setenv("MAHAVISHNU_PRINCIPALS_FILE", str(principals_file))
        monkeypatch.setenv(FLEET_CREDENTIAL_ENV_VAR, "f" * 48)
        write_principals(
            [
                PrincipalSpec(
                    user_id="mahavishnu-operator",
                    roles=["admin"],
                    credential_env_var="MAHAVISHNU_TEST_CREDENTIAL",
                )
            ],
            principals_file,
        )
        monkeypatch.setenv("MAHAVISHNU_TEST_CREDENTIAL", "t" * 48)

        bindings = build_credential_bindings()
        assert len(bindings) >= 3

        comparisons: list[bytes] = []
        real_compare = hmac.compare_digest

        def spy(left: bytes, right: bytes) -> bool:
            comparisons.append(left)
            return real_compare(left, right)

        monkeypatch.setattr(hmac, "compare_digest", spy)
        binding = resolve_credential(bindings[0].credential, bindings)

        assert binding is not None
        assert len(comparisons) == len(bindings)


class TestTheBindingDoesNotLeak:
    """A binding is a secret, and a repr reaches logs."""

    def test_the_repr_redacts_the_credential(self) -> None:
        credential = "s" * 48
        binding = CredentialBinding(
            credential=credential, principal="mahavishnu-operator", source="declared:X"
        )
        rendered = repr(binding)
        assert credential not in rendered
        assert "mahavishnu-operator" in rendered
        assert "<redacted>" in rendered


class TestTheMode:
    """The mode is a setting, and the default is the current behaviour."""

    def test_the_mode_comes_from_the_settings(self) -> None:
        assert identity_mode(_settings(MODE_VERIFIED)) == MODE_VERIFIED
        assert identity_mode(_settings(MODE_CLAIMED)) == MODE_CLAIMED

    def test_an_unknown_mode_is_refused(self) -> None:
        """An unusable configuration is loud, not a quiet downgrade.

        ``claimed`` is the *more permissive* channel, so answering an
        unrecognised mode with it would quietly reopen the identity
        channel the operator asked to close.
        """
        with pytest.raises(ConfigurationError):
            identity_mode(_settings("nonsense"))

    def test_settings_without_an_identity_section_are_a_configuration_error(
        self,
    ) -> None:
        """Not configured at all is a question this build cannot answer.

        It used to fall back to ``claimed`` -- the more permissive mode,
        which is the downgrade the unknown-mode branch refuses. The
        function's own contract says "uncertainty must not downgrade",
        so a missing mode raises like an unknown one.
        """
        with pytest.raises(ConfigurationError):
            identity_mode(SimpleNamespace())


class _StateContext:
    """Context stand-in whose state read returns a value or raises."""

    def __init__(self, value: object = None, error: Exception | None = None) -> None:
        self._value = value
        self._error = error

    async def get_state(self, _key: str) -> object:
        if self._error is not None:
            raise self._error
        return self._value


def _raising(error: Exception) -> Any:
    def _raise() -> Any:
        raise error

    return _raise


def _patch_get_context(monkeypatch: pytest.MonkeyPatch, value: Any) -> None:
    from fastmcp.server import dependencies

    monkeypatch.setattr(dependencies, "get_context", value)


class TestDeclaredPrincipalsFailures:
    """A malformed or unreadable policy file must not stop the server."""

    @pytest.mark.parametrize(
        "error",
        [
            ConfigurationError("negative permission grant"),
            OSError("the principals file could not be read"),
        ],
    )
    def test_a_read_failure_degrades_to_no_declared_principals(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        from mahavishnu.core import principals

        monkeypatch.setattr(principals, "read_principals", _raising(error))

        assert _declared_principals() == []

    def test_an_unexpected_failure_propagates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mahavishnu.core import principals

        monkeypatch.setattr(principals, "read_principals", _raising(ValueError("bug")))

        with pytest.raises(ValueError):
            _declared_principals()


class TestReadIdentityModeFailures:
    """Without a readable Context state the middleware's mode is unknown."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error",
        [
            ImportError("fastmcp unavailable"),
            RuntimeError("No active context found."),
        ],
    )
    async def test_context_unavailable_returns_empty(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        _patch_get_context(monkeypatch, _raising(error))

        assert await read_identity_mode() == ""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error",
        [
            RuntimeError("no session"),
            TypeError("bad state"),
            AttributeError("no get_state"),
            DeserializationError("bad state payload"),
        ],
    )
    async def test_state_read_failure_returns_empty(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        _patch_get_context(monkeypatch, lambda: _StateContext(error=error))

        assert await read_identity_mode() == ""

    @pytest.mark.asyncio
    async def test_an_unexpected_failure_propagates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_get_context(monkeypatch, lambda: _StateContext(error=ValueError("bug")))

        with pytest.raises(ValueError):
            await read_identity_mode()

    @pytest.mark.asyncio
    async def test_state_mode_is_returned(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_get_context(monkeypatch, lambda: _StateContext(value=MODE_VERIFIED))

        assert await read_identity_mode() == MODE_VERIFIED
        assert MODE_STATE_KEY == "mahavishnu.identity_mode"
