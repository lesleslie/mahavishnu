"""CLI commands for the fleet Pax worker profile."""

from __future__ import annotations

import typer

pax_app = typer.Typer(help="Fleet Pax worker profile commands")


@pax_app.command("sync-policy")
def sync_policy():
    """Sync the worker policy plugin from the repo into the fleet Pax profile."""
    from mahavishnu.core.errors import ValidationError
    from mahavishnu.core.pax_policy_sync import sync_policy_plugin

    try:
        result = sync_policy_plugin()
    except ValidationError as exc:
        typer.echo(f"Policy sync failed: {exc.message}", err=True)
        raise typer.Exit(code=1) from exc

    if result.status == "up_to_date":
        typer.echo(f"Policy plugin already up to date: {result.destination}")
    elif result.status == "updated":
        typer.echo(f"Policy plugin updated from an older copy: {result.destination}")
    else:
        typer.echo(f"Policy plugin copied to {result.destination}")


def add_pax_commands(app: typer.Typer) -> None:
    """Register pax commands with the main CLI app."""
    app.add_typer(pax_app, name="pax")
