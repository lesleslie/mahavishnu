"""Quality management CLI commands for Mahavishnu."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

from oneiric.core.logging import get_logger
import typer

from mahavishnu.tui import FallbackRichFormatter, get_console

logger = get_logger(__name__)
quality_app = typer.Typer(help="Quality management commands")


def _find_betterleaks_config(start: Path) -> Path | None:
    """Return the nearest ``.betterleaks.toml`` at or above ``start``."""
    current = start.resolve()
    if current.is_file():
        current = current.parent
    for directory in (current, *current.parents):
        candidate = directory / ".betterleaks.toml"
        if candidate.is_file():
            return candidate
    return None


def add_quality_commands(parent_app: typer.Typer) -> None:
    """Register quality sub-typer on a parent Typer application."""
    parent_app.add_typer(quality_app, name="quality")


@quality_app.command(name="check")
def quality_check(
    path: Path = typer.Argument(Path(), help="Path to check (file or directory)"),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Enable verbose output"
    ),
) -> None:
    """Run quality checks on a path with Rich-formatted output."""
    console = get_console()
    formatter = FallbackRichFormatter(console=console)

    console.print(f"\n[bold cyan]Quality Check:[/bold cyan] {path}\n")

    if verbose:
        console.print("[dim]Verbose output enabled[/dim]")

    # Crackerjack deliberately does not auto-load a target repo's betterleaks
    # config; point its secrets hook at this repo's allowlist unless the
    # operator already supplied an explicit override. This keeps
    # `mahavishnu quality check` clean even when direnv did not reload .envrc
    # (for example inside a long-lived agent session).
    betterleaks_config = _find_betterleaks_config(path)
    if betterleaks_config is not None:
        os.environ.setdefault("BETTERLEAKS_CONFIG", str(betterleaks_config))

    try:
        import crackerjack

        result = crackerjack.run_quality_checks(project_path=path)
    except ImportError:
        console.print(
            "[yellow]crackerjack not installed.[/yellow] Install: [cyan]uv add crackerjack[/cyan]"
        )
        return
    except (  # CLI entry point — broad catch is the documented contract
        Exception  # noqa: BLE001, RUF100
    ) as e:
        logger.warning("Quality check failed: %s", e)
        formatter.format_dict(
            {"status": "[red]ERROR[/red]", "error": str(e)},
            title="Quality Check Failed",
        )
        return

    color = "green" if result.success else "red"
    status = "PASS" if result.success else "FAIL"
    formatter.format_dict(
        {
            "result": f"[{color}]{status}[/]",
            "fast_hooks": (
                f"[{'green' if result.fast_hooks_passed else 'red'}]"
                f"{'PASS' if result.fast_hooks_passed else 'FAIL'}[/]"
            ),
            "comprehensive_hooks": (
                f"[{'green' if result.comprehensive_hooks_passed else 'red'}]"
                f"{'PASS' if result.comprehensive_hooks_passed else 'FAIL'}[/]"
            ),
            "duration_s": f"{result.duration:.2f}",
            "errors": len(result.errors),
            "warnings": len(result.warnings),
        },
        title="Quality Results",
    )

    if result.errors:
        formatter.format_list(
            [{"message": e} for e in result.errors],
            columns=["message"],
            title="Errors",
        )

    if verbose and result.warnings:
        formatter.format_list(
            [{"message": w} for w in result.warnings],
            columns=["message"],
            title="Warnings",
        )


@quality_app.command(name="fix")
def quality_fix(
    path: Path = typer.Argument(Path(), help="Path to fix (file or directory)"),
    auto: bool = typer.Option(False, "--auto", "-a", help="Automatically apply fixes"),
) -> None:
    """Fix quality issues in a path."""
    typer.echo(f"Quality fix for {path}")
    if auto:
        typer.echo("Auto-fixing issues")
        path_str = str(path)
        subprocess.run(["ruff", "check", "--fix", path_str], check=False)
        subprocess.run(["ruff", "format", path_str], check=False)
        subprocess.run(["ruff", "check", path_str], check=False)
    typer.echo("Quality fix complete")


@quality_app.command(name="gate-drift")
def quality_gate_drift(
    repo: Path = typer.Option(
        Path(), "--repo", "-r", help="Repository to scan (default: cwd)"
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit the findings as JSON"),
) -> None:
    """Report tracked files the merge gate's formatters would rewrite."""
    from mahavishnu.core.gate_format_drift import main as gate_drift_main

    argv = ["--repo", str(repo)]
    if json_output:
        argv.append("--json")
    raise typer.Exit(code=gate_drift_main(argv))
