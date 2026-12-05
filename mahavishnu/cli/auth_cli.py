"""`mahavishnu auth` CLI subcommand.

Reports the state of the MCP identity channel.

The identity channel decides what the auth gate authorises:

``claimed``
    The gate authorises the ``user_id`` the caller sent in the
    tool-call arguments. That is a *claim*, not an authentication — any
    client that can reach the server can name an existing principal and
    pass the RBAC lookup.

``verified``
    The gate authorises only the principal a **bound credential**
    names. The caller's ``user_id`` argument is ignored, and a request
    that presents no recognised credential is denied.

This command exists so an operator can answer "what is the gate
actually doing right now?" without a debugger, and so the rollout has a
checkable step: before the mode is flipped, the bindings the operator's
client will present must be visible here.

**Credential values are never printed.** The command reports principal
names, credential *sources* (which environment variable, or which
built-in), and whether a presented credential resolves. The value
itself stays in the environment.

See ``docs/decisions/2026-12-04-verified-identity-channel.md`` for the
rule and ``docs/plans/2026-12-05-verified-identity-channel.md`` for the
rollout.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import typer

from mahavishnu.mcp.identity import (
    MODE_VERIFIED,
    build_credential_bindings,
    identity_mode,
    resolve_credential,
)

if TYPE_CHECKING:
    from mahavishnu.mcp.identity import CredentialBinding

__all__ = ["auth_app"]

auth_app = typer.Typer(help="Inspect the MCP identity channel")


@auth_app.callback()
def _auth() -> None:
    """Inspect the MCP identity channel.

    A callback keeps this a *group* even while it holds one command:
    Typer collapses a single-command app into that command, which would
    make ``mahavishnu auth status`` mean ``mahavishnu auth``.
    """


def _bindings() -> list[CredentialBinding]:
    """Return the credential registry the server would build.

    Returns:
        Every binding the server holds.
    """
    return build_credential_bindings()


def _presented_binding(
    bindings: list[CredentialBinding],
) -> tuple[CredentialBinding | None, str]:
    """Resolve the credential the *operator's own* environment carries.

    The operator's MCP client sends one of the configured fleet
    credentials. This reports which principal that credential names, so
    an operator can see — before flipping the mode — whether the client
    they use will be authorised as the principal they expect.

    Args:
        bindings: The registry to resolve against.

    Returns:
        The binding the presented credential matched, and the name of the
        environment variable it came from.
    """
    for variable in (
        "MAHAVISHNU_OPERATOR_CREDENTIAL",
        "MAHAVISHNU_FLEET_CREDENTIAL",
    ):
        token = os.environ.get(variable, "").strip()
        if not token:
            continue
        binding = resolve_credential(token, bindings)
        return binding, variable
    return None, ""


@auth_app.command("status")
def status() -> None:
    """Report the live identity mode and the bound credentials."""
    try:
        mode = identity_mode()
    except Exception as exc:  # noqa: BLE001, RUF100  # an operator command reports, it does not traceback
        typer.echo(f"ERROR: the identity mode could not be determined: {exc}")
        raise typer.Exit(code=1) from exc
    bindings = _bindings()

    typer.echo(f"identity mode: {mode}")
    if mode == MODE_VERIFIED:
        typer.echo(
            "  the gate authorises only a principal a bound credential "
            "names; a request with no credential is denied"
        )
    else:
        typer.echo(
            "  the gate authorises the user_id the caller sent — a claim, "
            "not an authentication"
        )

    typer.echo("")
    typer.echo("bound credentials:")
    if not bindings:
        typer.echo("  (none)")
    for binding in bindings:
        typer.echo(f"  {binding.principal}\t<- {binding.source}")

    presented, variable = _presented_binding(bindings)
    typer.echo("")
    if variable:
        if presented is None:
            typer.echo(
                f"the credential in {variable} matches no binding — it would "
                "be denied in verified mode"
            )
        else:
            typer.echo(
                f"the credential in {variable} names the principal "
                f"{presented.principal}"
            )
    else:
        typer.echo(
            "no operator credential in this environment "
            "(MAHAVISHNU_OPERATOR_CREDENTIAL or MAHAVISHNU_FLEET_CREDENTIAL)"
        )

    if mode == MODE_VERIFIED and not bindings:
        typer.echo("")
        typer.echo(
            "ERROR: verified mode with no bound credential — every gated "
            "tool would be denied."
        )
        raise typer.Exit(code=1)
