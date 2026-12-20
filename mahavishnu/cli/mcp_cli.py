"""``mahavishnu mcp`` registry commands: list, profile, and status.

Read-only operator surface over ``config/mcp/servers.yaml`` and
``config/mcp/profiles.yaml``. The legacy lifecycle commands
(``start``/``stop``/``restart``/``status``/``health``/``audit-health``)
remain in ``mahavishnu/_main_cli.py`` on the same Typer group; ``status``
keeps its legacy output and appends the registry health table.

# req: REQ-MCP-003, REQ-MCP-007
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import importlib
import json
from pathlib import Path
import shutil
import time
import tomllib
from typing import Any

import httpx2 as httpx
from oneiric.core.logging import get_logger
import typer
import yaml

from mahavishnu.core.errors import MahavishnuError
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
class HarnessDetection:
    """One detected harness config and the MCP servers it names."""

    name: str
    config_paths: tuple[Path, ...]
    configured_servers: frozenset[str]

    def is_configured(self, server: McpServer) -> bool:
        """Whether the harness config names this server."""
        return server.name in self.configured_servers

    def is_enabled(self, server: McpServer) -> bool:
        """Whether the server is enabled for this harness."""
        return (
            self.is_configured(server)
            and server.enabled_by_default
            and server.allowed_in(self.name)
        )


@dataclass(frozen=True)
class ProbeResult:
    """Outcome of one registry health probe."""

    server: str
    transport: str
    target: str
    reachable: bool
    latency_ms: float
    detail: str


def _harness_config_paths(home: Path) -> dict[str, tuple[Path, ...]]:
    return {
        "claude-code": (home / ".claude.json",),
        "codex-cli": (home / ".codex" / "config.toml",),
        "qwen-cli": (home / ".qwen" / "settings.json",),
        "gemini-cli": (home / ".gemini" / "settings.json",),
        "goose": (home / ".config" / "goose" / "config.yaml",),
        "opencode": (home / ".config" / "opencode" / "opencode.json",),
    }


def _mcpm_installed_clients() -> set[str] | None:
    """Ask MCPM's client registry for installed clients, when available."""
    try:
        mcpm_registry = importlib.import_module("mcpm.clients.client_registry")
    except ImportError:
        return None
    lister = getattr(mcpm_registry, "list_clients", None) or getattr(
        mcpm_registry, "get_all_clients", None
    )
    if lister is None:
        return None
    try:
        clients = lister()
    except Exception as exc:
        logger.exception("mcp.harness.mcpm_detection_failed", error=str(exc))
        return None
    names: set[str] = set()
    for client in clients:
        raw_name = getattr(client, "name", client)
        if isinstance(raw_name, str):
            names.add(raw_name.replace("_", "-").lower())
    return names or None


def _server_names_from_mapping(
    data: Any, keys: tuple[str, ...] = ("mcpServers", "servers", "mcp", "extensions")
) -> set[str]:
    if not isinstance(data, dict):
        return set()
    for key in keys:
        section = data.get(key)
        if isinstance(section, dict):
            return {str(name) for name in section}
    return set()


def _read_harness_servers(harness: str, paths: tuple[Path, ...]) -> frozenset[str]:
    names: set[str] = set()
    for path in paths:
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
            if path.suffix == ".toml":
                data = tomllib.loads(text)
                names |= _server_names_from_mapping(data, ("mcp_servers",))
            elif path.suffix in {".yaml", ".yml"}:
                data = yaml.safe_load(text)
                names |= _server_names_from_mapping(data)
            else:
                data = json.loads(text)
                names |= _server_names_from_mapping(data)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            logger.warning(
                "mcp.harness.config_unreadable",
                harness=harness,
                path=str(path),
                error=str(exc),
            )
    return frozenset(names)


def detect_harnesses(
    *,
    home: Path | None = None,
    project_dir: Path | None = None,
) -> list[HarnessDetection]:
    """Detect installed harnesses and the registry servers each configures."""
    home_dir = home if home is not None else Path.home()
    project = project_dir if project_dir is not None else Path.cwd()
    config_paths = _harness_config_paths(home_dir)
    mcpm_clients = _mcpm_installed_clients()
    detections: list[HarnessDetection] = []
    for name, paths in config_paths.items():
        all_paths = list(paths)
        if name == "claude-code":
            project_config = project / ".mcp.json"
            if project_config.is_file():
                all_paths.append(project_config)
        resolved_paths = tuple(all_paths)
        installed = (
            name in mcpm_clients
            if mcpm_clients is not None
            else any(path.is_file() for path in resolved_paths)
        )
        if not installed:
            continue
        configured = _read_harness_servers(name, resolved_paths)
        detections.append(
            HarnessDetection(
                name=name,
                config_paths=resolved_paths,
                configured_servers=configured,
            )
        )
    return detections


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
    )
    return ProbeResult(
        server=server.name,
        transport=server.transport,
        target=_server_target(server),
        reachable=reachable,
        latency_ms=latency_ms,
        detail=detail,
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


def _load_registry_or_exit() -> McpRegistry:
    try:
        return load_registry()
    except MahavishnuError as exc:
        logger.exception("mcp.registry.load_failed", error=str(exc))
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def _enabled_summary(server: McpServer, harnesses: list[HarnessDetection]) -> str:
    if not harnesses:
        return "(no harness detected)"
    return " ".join(
        f"{harness.name}={'yes' if harness.is_enabled(server) else 'no'}"
        for harness in harnesses
    )


@mcp_app.command("list")
def mcp_list() -> None:
    """List registry MCP servers with URL, transport, profiles, and harness state."""
    registry = _load_registry_or_exit()
    harnesses = detect_harnesses()
    typer.echo(
        f"{'NAME':<22} {'TRANSPORT':<9} {'TARGET':<44} {'PROFILES':<20} HARNESSES"
    )
    for server in registry.servers.values():
        profiles = ",".join(registry.profiles_for_server(server.name)) or "-"
        typer.echo(
            f"{server.name:<22} {server.transport:<9} "
            f"{_server_target(server):<44} {profiles:<20} "
            f"{_enabled_summary(server, harnesses)}"
        )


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


def _render_probe_table(
    registry: McpRegistry, results: list[ProbeResult], harnesses: list[HarnessDetection]
) -> None:
    typer.echo("")
    typer.echo("MCP registry health:")
    typer.echo(
        f"{'SERVER':<22} {'REACHABLE':<10} {'LATENCY_MS':<11} "
        f"{'TRANSPORT':<9} {'DETAIL':<24} HARNESSES"
    )
    for result in results:
        server = registry.servers[result.server]
        harness_names = (
            ",".join(
                harness.name for harness in harnesses if harness.is_configured(server)
            )
            or "-"
        )
        reachable_text = "yes" if result.reachable else "no"
        typer.echo(
            f"{result.server:<22} {reachable_text:<10} {result.latency_ms:<11.1f} "
            f"{result.transport:<9} {result.detail:<24} {harness_names}"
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
    _render_probe_table(resolved_registry, results, detect_harnesses())
    return results


__all__ = [
    "HarnessDetection",
    "ProbeResult",
    "detect_harnesses",
    "echo_registry_status",
    "mcp_app",
    "probe_registry",
    "profile_app",
]
