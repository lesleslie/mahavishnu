"""CLI commands for the outbound A2A client (``mahavishnu a2a``)."""

from __future__ import annotations

import typer

from mahavishnu.core.async_patterns import run_sync
from mahavishnu.core.config import get_settings
from mahavishnu.core.errors import MahavishnuError

a2a_app = typer.Typer(help="A2A remote-agent commands")


@a2a_app.command("agents")
def list_agents() -> None:
    """List the A2A agents configured under ``a2a.agents``."""
    settings = get_settings()
    agents = settings.a2a.agents if settings.a2a is not None else []
    if not agents:
        typer.echo("No A2A agents registered (configure a2a.agents).")
        return
    for entry in agents:
        typer.echo(f"{entry.name}\t{entry.url}\t{entry.description}")


@a2a_app.command("send")
def send(
    agent: str = typer.Argument(..., help="Registered A2A agent name"),
    prompt: str = typer.Argument(..., help="Task prompt to send"),
    context_id: str | None = typer.Option(None, "--context-id", help="A2A context id"),
    timeout_seconds: float = typer.Option(
        600.0, "--timeout", min=1.0, help="Request timeout in seconds"
    ),
) -> None:
    """Send a task to a registered A2A agent and print its answer."""
    from mahavishnu.a2a.client import A2AClient

    settings = get_settings()
    agents = settings.a2a.agents if settings.a2a is not None else []
    client = A2AClient(agents, timeout_seconds=timeout_seconds)
    try:
        result = run_sync(client.send_task(agent, prompt, context_id=context_id))
    except MahavishnuError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(result.text)


def add_a2a_commands(app: typer.Typer) -> None:
    """Register A2A client commands with the main CLI app."""
    app.add_typer(a2a_app, name="a2a")
