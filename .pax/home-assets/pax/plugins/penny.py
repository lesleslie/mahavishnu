"""Penny's welcome panel and on-demand Bodai ecosystem health view."""

from __future__ import annotations

import asyncio
import os
import sys
from textwrap import indent
from typing import TYPE_CHECKING

import httpx
from pydantic_ai_pax.commands import Command
from pydantic_ai_pax.plugins import Plugin, SessionStart
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.text import Text

if TYPE_CHECKING:
    from rich.console import Console


# Generated with Pyfiglet's soft, slant, and smslant fonts, widest first.
WORDMARKS = (
    r""",------.                                     ,------.
|  .--. ' ,---. ,--,--, ,--,--, ,--. ,--.    |  .--. ' ,--,--.,--.  ,--.
|  '--' || .-. :|      \|      \ \  '  /     |  '--' |' ,-.  | \  `'  /
|  | --' \   --.|  ||  ||  ||  |  \   '      |  | --' \ '-'  | /  /.  \
`--'      `----'`--''--'`--''--'.-'  /       `--'      `--`--''--'  '--'
                                `---'""",
    r"""    ____                            ____
   / __ \___  ____  ____  __  __   / __ \____ __  __
  / /_/ / _ \/ __ \/ __ \/ / / /  / /_/ / __ `/ |/_/
 / ____/  __/ / / / / / / /_/ /  / ____/ /_/ />  <
/_/    \___/_/ /_/_/ /_/\__, /  /_/    \__,_/_/|_|
                       /____/""",
    r"""   ___                       ___
  / _ \___ ___  ___  __ __  / _ \___ ___ __
 / ___/ -_) _ \/ _ \/ // / / ___/ _ `/\ \ /
/_/   \__/_//_/_//_/\_, / /_/   \_,_//_\_\
                   /___/""",
)
BANNER_PADDING = 2
WORDMARK = "#ff4048"
ACCENT = "#4DA6FF"
HIGHLIGHT = "#FFFFFF"
SWEEP_WIDTH = 7
SWEEP_FRAMES = 18
SWEEP_INTERVAL = 0.05
STARTUP_BUDGET = 0.35
REPORT_BUDGET = 7.0
STYLES = {
    "ok": "#4ADE80",
    "degraded": "#FFD75F",
    "unhealthy": "#FF5C5C",
    "disabled": "#7A8B9C",
    "unknown": "#7A8B9C",
}
STATUSES = {
    "healthy": "ok",
    "ok": "ok",
    "degraded": "degraded",
    "unhealthy": "unhealthy",
    "disabled": "disabled",
    "unknown": "unknown",
}


def _status(value: object) -> str:
    return STATUSES.get(value, "unknown") if isinstance(value, str) else "unknown"


def _row(label: str, status: str) -> Text:
    row = Text(f"{label}  ")
    row.append(status, style=STYLES.get(status, "dim"))
    return row


async def _health(client: httpx.AsyncClient, url: str) -> str:
    try:
        async with asyncio.timeout(STARTUP_BUDGET):
            response = await client.get(url)
            if response.status_code not in (200, 503):
                return "unavailable"
            data = response.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TimeoutError):
        return "unavailable"
    if not isinstance(data, dict):
        return "unknown"
    verdict = _status(data.get("canonical_status", data.get("status")))
    return "unknown" if response.status_code == 503 and verdict == "ok" else verdict


async def _startup_health() -> tuple[str, str]:
    async with httpx.AsyncClient(trust_env=False) as client:
        mahavishnu, session_buddy = await asyncio.gather(
            _health(
                client,
                os.environ.get("MAHAVISHNU_HEALTH_URL", "http://127.0.0.1:8680/health"),
            ),
            _health(
                client,
                os.environ.get(
                    "SESSION_BUDDY_HEALTH_URL", "http://127.0.0.1:8678/health"
                ),
            ),
        )
    return mahavishnu, session_buddy


def _pick_wordmark(console: Console) -> tuple[str, int]:
    if console.height >= 20:
        columns = console.width - 2 * BANNER_PADDING
        for wordmark in WORDMARKS:
            width = max(map(len, wordmark.splitlines()))
            if width <= columns:
                return wordmark, width
    return "Penny Pax", 0


def _welcome(
    wordmark: str,
    workspace: str,
    mahavishnu: str,
    session_buddy: str,
    *,
    sweep: tuple[int, int] | None = None,
) -> Group:
    heading = Text(wordmark, style=f"bold {WORDMARK}", no_wrap=True)
    if sweep is not None:
        start, stop = sweep
        offset = 0
        for line in wordmark.splitlines():
            end = min(stop, len(line))
            if start < end:
                heading.stylize(HIGHLIGHT, offset + start, offset + end)
            offset += len(line) + 1
    return Group(
        heading,
        Text(
            f"Workspace: {workspace}",
            style="dim",
            no_wrap=True,
            overflow="ellipsis",
        ),
        Text("\nBodai ecosystem · startup snapshot", style="bold"),
        _row("Mahavishnu", mahavishnu),
        _row("Session-Buddy", session_buddy),
        Text("/constellation for fleet health · /tasks for local agents", style="dim"),
    )


async def _show_welcome(
    console: Console, workspace: str, mahavishnu: str, session_buddy: str
) -> None:
    wordmark, width = _pick_wordmark(console)
    left = max(0, (console.width - (width or len(wordmark))) // 2)
    args = (indent(wordmark, " " * left), workspace, mahavishnu, session_buddy)
    if console.no_color or not console.color_system or not width:
        console.print(_welcome(*args))
        return

    sweep_width = max(SWEEP_WIDTH, (width + SWEEP_FRAMES - 1) // SWEEP_FRAMES)
    with Live(
        _welcome(*args, sweep=(left, left + sweep_width)),
        console=console,
        auto_refresh=False,
        redirect_stdout=False,
        redirect_stderr=False,
    ) as live:
        for frame in range(1, SWEEP_FRAMES):
            await asyncio.sleep(SWEEP_INTERVAL)
            start = left + frame * width // SWEEP_FRAMES
            live.update(
                _welcome(*args, sweep=(start, start + sweep_width)), refresh=True
            )
        await asyncio.sleep(SWEEP_INTERVAL)
        live.update(_welcome(*args))


async def _fleet_status() -> dict[str, str]:
    from fastmcp import Client

    url = os.environ.get("MAHAVISHNU_MCP_URL", "http://127.0.0.1:8680/mcp")
    async with asyncio.timeout(REPORT_BUDGET), Client(url) as client:
        result = await client.call_tool(
            "mahavishnu_ecosystem_status", {"sections": ["services"]}
        )
    services = result.data.get("services") if isinstance(result.data, dict) else None
    if not isinstance(services, dict):
        return {}
    return {
        name: _status(service.get("status"))
        for name, service in services.items()
        if isinstance(name, str) and isinstance(service, dict)
    }


class Penny(Plugin):
    """One quiet welcome panel, with the canonical fleet snapshot on demand."""

    def get_commands(self) -> list[Command]:
        if os.environ.get("PENNY_LAUNCH") != "1":
            return []
        return [
            Command(
                name="constellation",
                description="Show the latest Bodai ecosystem health snapshot",
                handler=self._show_constellation,
                live=True,
            )
        ]

    async def on_session_start(self, event: SessionStart) -> None:
        console = self.host.console
        if os.environ.get("PENNY_LAUNCH") != "1" or not (
            sys.stdin.isatty() and console.is_terminal
        ):
            return
        mahavishnu, session_buddy = await _startup_health()
        await _show_welcome(
            console, self.host.workspace.name or "/", mahavishnu, session_buddy
        )

    async def _show_constellation(self, args: list[str]) -> str:
        if args:
            return "Usage: /constellation"
        from fastmcp.exceptions import FastMCPError
        from mcp import MCPError

        try:
            services = await _fleet_status()
        except (
            FastMCPError,
            MCPError,
            OSError,
            RuntimeError,
            TimeoutError,
            ValueError,
        ) as exc:
            return f"Constellation: fleet snapshot unavailable ({type(exc).__name__})."
        if not services:
            return "Constellation: Mahavishnu returned no service health data."
        console = self.host.console
        console.print(
            Panel(
                Group(
                    *(_row(name, status) for name, status in sorted(services.items()))
                ),
                title="Constellation · fleet health",
                border_style=ACCENT,
                width=min(console.width, 64),
            )
        )
        return ""
