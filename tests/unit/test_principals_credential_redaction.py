"""A secret must not reach an error's details.

The principals file holds policy: a declaration names the *environment
variable* that carries a credential, never the credential itself. The
gate that enforces it refuses a value that is not a variable name —
and that refusal is the one place guaranteed to receive the very
secret it is refusing, because a value that fails the name pattern is
exactly what a pasted secret looks like. Every real credential fails
it: the pattern is uppercase and underscores only.

The details of that error are the framework's API-response material.
``MahavishnuError.to_dict`` is documented as "convert error to
dictionary for API responses", and the recovery guidance says "check
logs for more details". So a value echoed into the details is one
refactor away from a response body or a log line — and the caller
that would do it is not the one that has to be trusted.

This pins the property on both paths: the write path's refusal, and
the read path's. The read path matters twice over, because it dumps
the whole entry into the details of every malformed-entry error, so
the value arrives whether or not the credential is what failed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from mahavishnu.core.errors import ConfigurationError
from mahavishnu.core.principals import PrincipalSpec, read_principals, write_principals

#: A stand-in for the credential an operator pastes into a policy file.
SECRET = "sk-live-DO-NOT-LOG-4f2b9c8e"


def _details(exc_info: pytest.ExceptionInfo[ConfigurationError]) -> str:
    """Everything the error carries, as one string.

    The message, the details and the string form are all checked,
    because an error can leak through any of them and a check that
    only looks at one of them proves less than it appears to.

    Args:
        exc_info: The captured exception.

    Returns:
        The message, the details and the string form, joined.
    """
    exc = exc_info.value
    return f"{exc.message} {exc.details} {exc}"


class TestTheWriteRefusal:
    """The write path refuses a credential that is not a variable name."""

    def test_the_rejected_credential_is_not_in_the_error(self, tmp_path: Path) -> None:
        """The refusal must not echo the secret it refused.

        This is the last gate before a secret reaches a policy file,
        so it is the one place a pasted secret is certain to arrive.
        """
        with pytest.raises(ConfigurationError) as exc_info:
            write_principals(
                [
                    PrincipalSpec(
                        user_id="mahavishnu-operator",
                        roles=["admin"],
                        credential_env_var=SECRET,
                    )
                ],
                tmp_path / "principals.yaml",
            )

        assert SECRET not in _details(exc_info)

    def test_the_error_still_names_the_principal(self, tmp_path: Path) -> None:
        """Redaction must not cost the operator the diagnosis.

        The user_id is what an operator needs to find the offending
        declaration, and it is not the secret.
        """
        with pytest.raises(ConfigurationError) as exc_info:
            write_principals(
                [
                    PrincipalSpec(
                        user_id="mahavishnu-operator",
                        roles=["admin"],
                        credential_env_var=SECRET,
                    )
                ],
                tmp_path / "principals.yaml",
            )

        assert "mahavishnu-operator" in _details(exc_info)


class TestTheReadRefusal:
    """The read path refuses the same declaration."""

    def test_the_rejected_credential_is_not_in_the_error(self, tmp_path: Path) -> None:
        """A file holding a pasted secret must not put it in the error."""
        path = tmp_path / "principals.yaml"
        path.write_text(
            "principals:\n"
            "- user_id: alice\n"
            "  roles: [admin]\n"
            f"  credential_env_var: {SECRET}\n",
            encoding="utf-8",
        )

        with pytest.raises(ConfigurationError) as exc_info:
            read_principals(path)

        assert SECRET not in _details(exc_info)

    def test_a_malformed_entry_does_not_dump_the_credential(
        self, tmp_path: Path
    ) -> None:
        """The entry dump carries the value even when the credential is fine.

        Every malformed-entry error reports the whole entry, so a file
        with a pasted secret leaks it through errors that have nothing
        to do with the credential.
        """
        path = tmp_path / "principals.yaml"
        path.write_text(
            "principals:\n"
            "- user_id: alice\n"
            "  roles: not-a-list\n"
            f"  credential_env_var: {SECRET}\n",
            encoding="utf-8",
        )

        with pytest.raises(ConfigurationError) as exc_info:
            read_principals(path)

        assert SECRET not in _details(exc_info)

    def test_a_variable_name_is_still_shown(self, tmp_path: Path) -> None:
        """A name is not a secret, and it is the useful diagnostic.

        Redaction that removes the variable name too would leave the
        operator with nothing to act on.
        """
        path = tmp_path / "principals.yaml"
        path.write_text(
            "principals:\n"
            "- user_id: alice\n"
            "  roles: not-a-list\n"
            "  credential_env_var: MAHAVISHNU_OPERATOR_CREDENTIAL\n",
            encoding="utf-8",
        )

        with pytest.raises(ConfigurationError) as exc_info:
            read_principals(path)

        assert "MAHAVISHNU_OPERATOR_CREDENTIAL" in _details(exc_info)


class TestTheSpecRepr:
    """A spec's repr cannot print a secret."""

    def test_a_pasted_secret_is_not_in_the_repr(self) -> None:
        """A repr reaches logs and tracebacks.

        A spec can hold a value that is not a variable name — that is
        what the write path refuses — so the repr must not print it.
        """
        spec = PrincipalSpec(
            user_id="mahavishnu-operator",
            roles=["admin"],
            credential_env_var=SECRET,
        )

        assert SECRET not in repr(spec)

    def test_a_variable_name_is_still_shown(self) -> None:
        """The name is the useful diagnostic, and it is not the secret."""
        spec = PrincipalSpec(
            user_id="mahavishnu-operator",
            roles=["admin"],
            credential_env_var="MAHAVISHNU_OPERATOR_CREDENTIAL",
        )

        assert "MAHAVISHNU_OPERATOR_CREDENTIAL" in repr(spec)

    def test_an_unbound_credential_still_reads_as_absent(self) -> None:
        """No credential bound is not a redaction.

        ``None`` means the principal is reachable by name only, which
        is a fact an operator needs and not a secret.
        """
        spec = PrincipalSpec(user_id="mahavishnu-operator", roles=["admin"])

        assert "None" in repr(spec)
