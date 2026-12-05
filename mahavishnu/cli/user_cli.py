"""`mahavishnu user` CLI subcommand.

Provisions RBAC principals.

This used to be the MCP tool ``mahavishnu_create_user``, and that tool
was a privilege-escalation path: it carried no auth gate, and its only
check sat inside ``if user_id_caller:`` — a parameter that defaulted to
``None``. A caller that omitted it reached ``rbac_manager.create_user``
with any role it named, so any client that could reach the server could
mint itself an ``admin`` principal and hold every permission in the
system.

The server's identity channel is still forgeable by name — see
``docs/decisions/2026-12-04-verified-identity-channel.md`` — so a gate
built on a caller-supplied name would not have been a real boundary.
The tool is gone instead, and provisioning happens where the caller
already holds full trust: in the operator's shell.

A declaration is a *declaration*, not a live user. The RBAC user store
is in memory, so the server registers the declared principals on its
next start; a principal that must survive a restart has to be declared
somewhere the server reads at boot.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import typer

from mahavishnu.core.config import MahavishnuSettings
from mahavishnu.core.errors import ConfigurationError
from mahavishnu.core.permissions import RBACManager
from mahavishnu.core.principals import (
    PrincipalSpec,
    default_principals_path,
    read_principals,
    write_principals,
)

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["user_app"]

user_app = typer.Typer(help="Provision RBAC principals")


def _known_roles() -> set[str]:
    """The role names this build knows.

    Returns:
        Every role the RBAC manager defines.
    """
    return set(RBACManager(MahavishnuSettings()).roles)


def _load() -> list[PrincipalSpec]:
    """Read the declared principals, reporting a malformed file plainly.

    Returns:
        The declared principals.

    Raises:
        typer.Exit: The file could not be read.
    """
    try:
        return read_principals()
    except ConfigurationError as exc:
        typer.echo(f"ERROR: {exc.message}")
        raise typer.Exit(code=1) from exc


def _write(principals: list[PrincipalSpec]) -> Path:
    """Write the declarations, reporting a refusal plainly.

    The store holds authorization policy, so the write can refuse a
    location this account cannot trust — a directory other users can
    write to, a symlink, a file somebody else owns. That is a refusal,
    not a crash.

    Args:
        principals: The declarations to write.

    Returns:
        The path written.

    Raises:
        typer.Exit: The file could not be written.
    """
    try:
        return write_principals(principals)
    except ConfigurationError as exc:
        typer.echo(f"ERROR: {exc.message}")
        raise typer.Exit(code=1) from exc


@user_app.command("create")
def create(
    user_id: str = typer.Argument(..., help="The principal's identity."),
    role: list[str] = typer.Option(
        ...,
        "--role",
        help="A role to grant. Repeat the flag for more than one.",
    ),
    repo: list[str] = typer.Option(
        [],
        "--repo",
        help="Scope the principal to a repository. Repeatable. Default: every repository.",
    ),
    credential_env_var: str | None = typer.Option(
        None,
        "--credential-env-var",
        help=(
            "The environment variable that holds this principal's credential. "
            "Names the variable, never the credential itself: the declaration "
            "is policy and the secret belongs in the environment. A principal "
            "bound this way is the one the MCP auth gate authorises when "
            "identity.mode is 'verified'."
        ),
    ),
) -> None:
    """Declare a principal.

    The declaration is written to the principals file; the server
    registers it on its next start.
    """
    known = _known_roles()
    unknown = [name for name in role if name not in known]
    if unknown:
        typer.echo(f"ERROR: unknown role(s): {', '.join(unknown)}")
        typer.echo(f"Known roles: {', '.join(sorted(known))}")
        raise typer.Exit(code=1)

    principals = _load()
    if any(existing.user_id == user_id for existing in principals):
        typer.echo(f"ERROR: {user_id} is already declared.")
        typer.echo("Use 'mahavishnu user delete' first to replace it.")
        raise typer.Exit(code=1)

    principals.append(
        PrincipalSpec(
            user_id=user_id,
            roles=list(role),
            allowed_repos=list(repo) if repo else None,
            credential_env_var=credential_env_var,
        )
    )
    path = _write(principals)
    typer.echo(f"Declared {user_id} with role(s): {', '.join(role)}")
    if credential_env_var:
        typer.echo(f"Bound to the credential in {credential_env_var}")
    typer.echo(f"Written to {path}")
    typer.echo("The server registers declared principals on its next start.")


@user_app.command("list")
def list_principals() -> None:
    """Show the declared principals."""
    principals = _load()
    if not principals:
        typer.echo(f"No principals declared ({default_principals_path()}).")
        return
    for principal in principals:
        scope = (
            ", ".join(principal.allowed_repos)
            if principal.allowed_repos
            else "every repository"
        )
        credential = principal.credential_env_var or "name only"
        typer.echo(
            f"{principal.user_id}\t{', '.join(principal.roles)}\t{scope}\t"
            f"credential: {credential}"
        )


@user_app.command("delete")
def delete(
    user_id: str = typer.Argument(..., help="The principal's identity."),
) -> None:
    """Remove a principal's declaration."""
    principals = _load()
    remaining = [principal for principal in principals if principal.user_id != user_id]
    if len(remaining) == len(principals):
        typer.echo(f"ERROR: {user_id} is not declared.")
        raise typer.Exit(code=1)
    path = _write(remaining)
    typer.echo(f"Removed {user_id} from {path}")
    typer.echo("The server drops it on its next start.")
