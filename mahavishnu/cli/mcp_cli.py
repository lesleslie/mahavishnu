"""``mahavishnu mcp`` registry commands: list, profile, use, sync, status.

Operator surface over ``config/mcp/servers.yaml`` and
``config/mcp/profiles.yaml``. Read commands inspect the registry and Pax's
MCP configuration (project ``.pax/mcp_servers.json``/``.mcp.json`` and user
``pydantic-ai-pax/mcp.json``); activation commands write Pax's config only.
The legacy lifecycle commands
(``start``/``stop``/``restart``/``status``/``health``/``audit-health``)
remain in ``mahavishnu/_main_cli.py`` on the same Typer group; ``status``
keeps its legacy output and appends the registry health table.

# req: REQ-MCP-003, REQ-MCP-004, REQ-MCP-005, REQ-MCP-006, REQ-MCP-007, REQ-MCP-009
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import time
from typing import Any

import httpx2 as httpx
from oneiric.core.logging import get_logger
import typer

from mahavishnu.core.errors import MahavishnuError
from mahavishnu.hooks.logging_to_stderr import pin_logging_to_stderr
from mahavishnu.mcp.pax_config import (
    PAX_CLIENT,
    VALID_SCOPES,
    ActivationResult,
    activate_profile,
    sync_active_profile,
)
from mahavishnu.mcp.registry import McpRegistry, McpServer, load_registry

logger = get_logger(__name__)

mcp_app = typer.Typer(
    name="mcp",
    help="MCP server lifecycle management",
)
profile_app = typer.Typer(help="Inspect named MCP profiles")
mcp_app.add_typer(profile_app, name="profile")

_DEFAULT_PROBE_TIMEOUT = 2.0


@dataclass(frozen=True)
class PaxConfigState:
    """Detected Pax MCP config files and the registry servers they name."""

    config_paths: tuple[Path, ...]
    existing_paths: tuple[Path, ...]
    configured_servers: frozenset[str]

    def is_configured(self, server: McpServer) -> bool:
        """Whether any Pax config file names this server."""
        return server.name in self.configured_servers


@dataclass(frozen=True)
class ProbeResult:
    """Outcome of one registry health probe."""

    server: str
    transport: str
    target: str
    reachable: bool
    latency_ms: float
    detail: str
    tool_profile: str | None = None


def _pax_config_sources(
    home: Path, project_dir: Path, xdg_config_home: str | None
) -> tuple[tuple[Path, str], ...]:
    if xdg_config_home:
        user_config = Path(xdg_config_home) / "pydantic-ai-pax" / "mcp.json"
    else:
        user_config = home / ".config" / "pydantic-ai-pax" / "mcp.json"
    return (
        (user_config, "servers"),
        (project_dir / ".pax" / "mcp_servers.json", "servers"),
        (project_dir / ".mcp.json", "mcpServers"),
    )


def _pax_server_names(path: Path, section_key: str) -> set[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning(
            "mcp.pax.config_unreadable",
            path=str(path),
            error=str(exc),
        )
        return set()
    if not isinstance(data, dict):
        return set()
    section: Any = data.get(section_key)
    if not isinstance(section, dict):
        return set()
    return {str(name) for name in section}


def detect_pax_config(
    *,
    home: Path | None = None,
    project_dir: Path | None = None,
    xdg_config_home: str | None = None,
) -> PaxConfigState:
    """Detect Pax's MCP config files and the servers each one names."""
    home_dir = home if home is not None else Path.home()
    project = project_dir if project_dir is not None else Path.cwd()
    xdg = (
        xdg_config_home
        if xdg_config_home is not None
        else os.environ.get("XDG_CONFIG_HOME")
    )
    sources = _pax_config_sources(home_dir, project, xdg)
    existing: list[Path] = []
    names: set[str] = set()
    for path, section_key in sources:
        if not path.is_file():
            continue
        existing.append(path)
        names |= _pax_server_names(path, section_key)
    return PaxConfigState(
        config_paths=tuple(path for path, _ in sources),
        existing_paths=tuple(existing),
        configured_servers=frozenset(names),
    )


def _http_reachable(status_code: int, expected: int | None) -> bool:
    if expected is not None:
        return status_code == expected
    return status_code < 500


def _server_target(server: McpServer) -> str:
    if server.transport == "http":
        return server.url or ""
    args = " ".join(server.args)
    return f"{server.command} {args}".strip()


async def _probe_server(
    server: McpServer, client: httpx.AsyncClient, timeout: float
) -> ProbeResult:
    start = time.perf_counter()
    detail = ""
    reachable = False
    if server.transport == "stdio":
        executable = shutil.which(server.command or "")
        reachable = executable is not None
        detail = executable or f"command not found: {server.command}"
    else:
        url = server.health_url or server.url or ""
        try:
            response = await asyncio.wait_for(client.get(url), timeout=timeout)
            reachable = _http_reachable(
                response.status_code, server.expected_health_status
            )
            detail = f"HTTP {response.status_code}"
        except (httpx.HTTPError, OSError, TimeoutError) as exc:
            detail = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "mcp.status.probe_failed",
                server=server.name,
                url=url,
                error=str(exc),
            )
    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    logger.info(
        "mcp.status.probe",
        server=server.name,
        reachable=reachable,
        latency_ms=latency_ms,
        tool_profile=server.tool_profile,
    )
    return ProbeResult(
        server=server.name,
        transport=server.transport,
        target=_server_target(server),
        reachable=reachable,
        latency_ms=latency_ms,
        detail=detail,
        tool_profile=server.tool_profile,
    )


async def probe_registry(
    registry: McpRegistry, *, timeout: float = _DEFAULT_PROBE_TIMEOUT
) -> list[ProbeResult]:
    """Probe every registry entry concurrently and log each result."""
    limits = httpx.Timeout(timeout)
    async with httpx.AsyncClient(timeout=limits, follow_redirects=False) as client:
        results = await asyncio.gather(
            *(
                _probe_server(server, client, timeout)
                for server in registry.servers.values()
            )
        )
    return list(results)


async def _list_tool_count(url: str) -> int:
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with (
        streamable_http_client(url) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()
        result = await session.list_tools()
        return len(result.tools)


async def _probe_tool_count(
    server: McpServer, *, timeout: float = _DEFAULT_PROBE_TIMEOUT
) -> int | None:
    if server.transport != "http" or not server.url:
        return None
    try:
        return await asyncio.wait_for(_list_tool_count(server.url), timeout=timeout)
    except Exception as exc:  # noqa: BLE001  # one server's failure stays local
        logger.warning(
            "mcp.tools.probe_failed",
            server=server.name,
            url=server.url,
            error=str(exc),
        )
        return None


async def probe_tool_counts(
    registry: McpRegistry, *, timeout: float = _DEFAULT_PROBE_TIMEOUT
) -> dict[str, int | None]:
    """Probe live ``tools/list`` counts per server; None when unavailable."""
    names = list(registry.servers)
    counts = await asyncio.gather(
        *(
            _probe_tool_count(server, timeout=timeout)
            for server in registry.servers.values()
        )
    )
    return dict(zip(names, counts, strict=True))


def _load_registry_or_exit() -> McpRegistry:
    try:
        return load_registry()
    except MahavishnuError as exc:
        logger.exception("mcp.registry.load_failed", error=str(exc))
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def _pax_state_label(server: McpServer, pax_state: PaxConfigState) -> str:
    return "yes" if pax_state.is_configured(server) else "no"


@mcp_app.command("list")
def mcp_list(
    tools: bool = typer.Option(
        False, "--tools", help="Probe each http server's live tools/list count"
    ),
) -> None:
    """List registry servers with URL, transport, profiles, tool profile, and Pax."""
    registry = _load_registry_or_exit()
    pax_state = detect_pax_config()
    tool_counts: dict[str, int | None] = {}
    if tools:
        tool_counts = asyncio.run(probe_tool_counts(registry))
    header = (
        f"{'NAME':<22} {'TRANSPORT':<9} {'TARGET':<44} {'PROFILES':<20} "
        f"{'TOOL_PROFILE':<13} "
    )
    if tools:
        header += f"{'TOOLS':<6} "
    header += "PAX"
    typer.echo(header)
    for server in registry.servers.values():
        profiles = ",".join(registry.profiles_for_server(server.name)) or "-"
        profile = server.tool_profile or "-"
        line = (
            f"{server.name:<22} {server.transport:<9} "
            f"{_server_target(server):<44} {profiles:<20} {profile:<13} "
        )
        if tools:
            count = tool_counts.get(server.name)
            count_text = "-" if count is None else str(count)
            line += f"{count_text:<6} "
        line += _pax_state_label(server, pax_state)
        typer.echo(line)


@mcp_app.command("launcher")
def mcp_launcher(
    view: str = typer.Option(
        "ctl", "--view", help="Launcher view: ctl, supervisor, or env"
    ),
    server: str | None = typer.Option(
        None,
        "--server",
        help="Server name or launcher service for the env view",
    ),
) -> None:
    """Emit registry-derived launcher rows for mcp-ctl, the supervisor, or env."""
    pin_logging_to_stderr()
    if view not in {"ctl", "supervisor", "env"}:
        typer.echo(
            f"ERROR: Unknown launcher view {view!r}; expected one of: "
            "ctl, supervisor, env",
            err=True,
        )
        raise typer.Exit(code=1)
    registry = _load_registry_or_exit()
    if view == "env":
        _render_launcher_env(registry, server)
        return
    for entry in registry.servers.values():
        launcher = entry.launcher
        if launcher is None:
            continue
        if view == "ctl":
            typer.echo(
                f"{entry.launcher_service}:{launcher.module}:"
                f"{entry.launcher_port}:{launcher.priority}:"
                f"{launcher.process_type}:{launcher.checkout or ''}"
            )
        else:
            typer.echo(
                f"{entry.launcher_service}:{entry.launcher_port}:"
                f"{launcher.priority}:{entry.tool_profile or '-'}"
            )


def _resolve_launcher_server(registry: McpRegistry, name: str) -> McpServer | None:
    direct = registry.servers.get(name)
    if direct is not None:
        return direct
    for entry in registry.servers.values():
        if entry.launcher is not None and entry.launcher_service == name:
            return entry
    return None


def _render_launcher_env(registry: McpRegistry, server: str | None) -> None:
    if server is None:
        for entry in registry.servers.values():
            if entry.launcher is None:
                continue
            for key, value in entry.env.items():
                typer.echo(f"{entry.launcher_service}:{key}={value}")
        return
    entry = _resolve_launcher_server(registry, server)
    if entry is None:
        typer.echo(f"ERROR: Unknown launcher server: {server}", err=True)
        raise typer.Exit(code=1)
    for key, value in entry.env.items():
        typer.echo(f"{key}={value}")


@profile_app.command("list")
def mcp_profile_list() -> None:
    """List available MCP profiles."""
    registry = _load_registry_or_exit()
    typer.echo(f"{'PROFILE':<16} {'MEMBERS':<8} DESCRIPTION")
    for name, profile in registry.profiles.items():
        typer.echo(f"{name:<16} {len(profile.servers):<8} {profile.description}")


@profile_app.command("show")
def mcp_profile_show(
    name: str = typer.Argument(..., help="Profile name to resolve"),
) -> None:
    """Show the member servers of one MCP profile."""
    registry = _load_registry_or_exit()
    profile = registry.profiles.get(name)
    if profile is None:
        typer.echo(
            f"ERROR: Unknown MCP profile: {name}. "
            f"Known profiles: {', '.join(sorted(registry.profiles))}",
            err=True,
        )
        raise typer.Exit(code=1)
    typer.echo(f"Profile: {name}")
    typer.echo(f"Description: {profile.description}")
    typer.echo(f"Members ({len(profile.servers)}):")
    for server in registry.servers_in_profile(name):
        typer.echo(
            f"  {server.name:<22} {server.transport:<6} {_server_target(server)}"
        )


def _render_activation(result: ActivationResult, *, dry_run: bool) -> None:
    for warning in result.warnings:
        typer.echo(warning, err=True)
    typer.echo(
        f"Target: {result.target} (client={PAX_CLIENT}, profile={result.profile})"
    )
    lines = result.diff.render()
    if lines:
        typer.echo("\n".join(lines))
    else:
        typer.echo("No entry changes.")
    if dry_run:
        typer.echo("Dry run: no files written.")
        return
    if result.changed:
        typer.echo(f"Wrote {result.target}")
        if result.backup_path is not None:
            typer.echo(f"Backup: {result.backup_path}")
        typer.echo(
            "Note: modifying Pax config invalidates digest trust; run "
            "`/mcp trust accept` in Pax if prompted."
        )
    else:
        typer.echo("No config changes; target already matches the profile.")


def _validate_client_and_scope(client: str, scope: str) -> None:
    if client.lower() != PAX_CLIENT:
        typer.echo(
            f"ERROR: Unsupported MCP client {client!r}; only 'pax' is supported.",
            err=True,
        )
        raise typer.Exit(code=1)
    if scope not in VALID_SCOPES:
        typer.echo(
            f"ERROR: Unknown MCP scope {scope!r}; expected one of: "
            f"{', '.join(VALID_SCOPES)}",
            err=True,
        )
        raise typer.Exit(code=1)


def _run_activation(
    *, profile: str | None, client: str, scope: str, dry_run: bool
) -> None:
    _validate_client_and_scope(client, scope)
    registry = _load_registry_or_exit()
    try:
        if profile is None:
            result = sync_active_profile(
                registry=registry,
                scope=scope,
                project_dir=Path.cwd(),
                xdg_config_home=os.environ.get("XDG_CONFIG_HOME"),
                dry_run=dry_run,
            )
        else:
            result = activate_profile(
                profile,
                registry=registry,
                scope=scope,
                project_dir=Path.cwd(),
                xdg_config_home=os.environ.get("XDG_CONFIG_HOME"),
                dry_run=dry_run,
            )
    except MahavishnuError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _render_activation(result, dry_run=dry_run)


@mcp_app.command("use")
def mcp_use(
    profile: str = typer.Argument(..., help="Profile name to activate"),
    client: str = typer.Option("pax", "--client", help="Target client (pax only)"),
    scope: str = typer.Option(
        "project", "--scope", help="Pax config scope: project or user"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print the entry-level diff and write nothing"
    ),
) -> None:
    """Activate a profile in Pax's MCP configuration."""
    _run_activation(profile=profile, client=client, scope=scope, dry_run=dry_run)


@mcp_app.command("sync")
def mcp_sync(
    client: str = typer.Option("pax", "--client", help="Target client (pax only)"),
    scope: str = typer.Option(
        "project", "--scope", help="Pax config scope: project or user"
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print the entry-level diff and write nothing"
    ),
) -> None:
    """Re-apply the active profile to Pax's MCP configuration."""
    _run_activation(profile=None, client=client, scope=scope, dry_run=dry_run)


def _render_probe_table(
    registry: McpRegistry,
    results: list[ProbeResult],
    pax_state: PaxConfigState,
) -> None:
    typer.echo("")
    typer.echo("MCP registry health:")
    typer.echo(
        f"{'SERVER':<22} {'REACHABLE':<10} {'LATENCY_MS':<11} "
        f"{'TRANSPORT':<9} {'TOOL_PROFILE':<13} {'DETAIL':<24} PAX"
    )
    for result in results:
        server = registry.servers[result.server]
        reachable_text = "yes" if result.reachable else "no"
        profile = result.tool_profile or server.tool_profile or "-"
        typer.echo(
            f"{result.server:<22} {reachable_text:<10} {result.latency_ms:<11.1f} "
            f"{result.transport:<9} {profile:<13} {result.detail:<24} "
            f"{_pax_state_label(server, pax_state)}"
        )
    reachable_count = sum(1 for result in results if result.reachable)
    typer.echo(f"Reachable: {reachable_count}/{len(results)}")


async def echo_registry_status(
    *,
    registry: McpRegistry | None = None,
    timeout: float = _DEFAULT_PROBE_TIMEOUT,
) -> list[ProbeResult]:
    """Probe the registry and print the per-server reachability table."""
    resolved_registry = registry if registry is not None else _load_registry_or_exit()
    results = await probe_registry(resolved_registry, timeout=timeout)
    _render_probe_table(resolved_registry, results, detect_pax_config())
    return results


__all__ = [
    "PaxConfigState",
    "ProbeResult",
    "detect_pax_config",
    "echo_registry_status",
    "mcp_app",
    "probe_registry",
    "probe_tool_counts",
    "profile_app",
]
