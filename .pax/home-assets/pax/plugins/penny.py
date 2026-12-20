"""Penny's welcome panel and on-demand Bodai ecosystem health view."""

from __future__ import annotations

import asyncio
import json
import math
import os
from pathlib import Path
import random
import sys
from textwrap import indent
import time
from typing import TYPE_CHECKING

import httpx
from pydantic_ai_pax.commands import Command
from pydantic_ai_pax.plugins import Plugin, SessionStart
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.text import Text

if TYPE_CHECKING:
    from collections.abc import Callable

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
BANNER_TOP_PADDING = 1
BANNER_BOTTOM_PADDING = 1
WORDMARK = "#FF2424"
ACCENT = "#6B93FF"
HIGHLIGHT = "#FFFFFF"
SWEEP_WIDTH = 7
SWEEP_FRAMES = 18
SWEEP_INTERVAL = 0.05
STARTUP_BUDGET = 0.35
STAR_SECONDS = 5.0
STAR_PAUSE = 0.35
STAR_INTERVAL = 0.1
STAR_DENSITY = 0.05
STAR_COLOURS = (HIGHLIGHT, ACCENT, "#9A9086")
SPLASH_PATH = Path.home() / ".config" / "pydantic-ai-pax" / "penny-splash" / "frames.json"
SPLASH_CHROME_ROWS = 9
REPORT_BUDGET = 7.0
STYLES = {
    "ok": "#2CF54A",
    "degraded": "#FFF566",
    "unhealthy": "#FF2424",
    "disabled": "#9A9086",
    "unknown": "#9A9086",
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


def _load_welcome_splash() -> tuple[list[str], int, int, float] | None:
    """Read video frames for the welcome panel when the opted-in mode is on."""
    if (
        os.environ.get("PENNY_WELCOME_VIDEO") != "1"
        or os.environ.get("PENNY_SPLASH_VIDEO") == "0"
    ):
        return None
    path = Path(os.environ.get("PENNY_SPLASH_FRAMES", SPLASH_PATH)).expanduser()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    frames = data.get("frames")
    cols = data.get("cols")
    rows = data.get("rows")
    fps = data.get("fps", 12.0)
    if (
        not isinstance(frames, list)
        or not frames
        or not all(isinstance(frame, str) for frame in frames)
        or not isinstance(cols, int)
        or isinstance(cols, bool)
        or not isinstance(rows, int)
        or isinstance(rows, bool)
        or cols <= 0
        or rows <= 0
    ):
        return None
    if not isinstance(fps, (int, float)) or isinstance(fps, bool) or fps <= 0:
        fps = 12.0
    return frames, cols, rows, max(0.02, min(1.0 / fps, 0.25))


def _welcome_panel(
    heading: Text,
    workspace: str,
    mahavishnu: str,
    session_buddy: str,
    *,
    top_padding: int = BANNER_TOP_PADDING,
    bottom_padding: int = BANNER_BOTTOM_PADDING,
) -> Group:
    return Group(
        *(Text("") for _ in range(top_padding)),
        heading,
        *(Text("") for _ in range(bottom_padding)),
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
    return _welcome_panel(heading, workspace, mahavishnu, session_buddy)


def _stars_seconds() -> float:
    raw = os.environ.get("PENNY_STARS_SECONDS", str(STAR_SECONDS))
    try:
        seconds = float(raw)
    except ValueError:
        return STAR_SECONDS
    return max(0.0, min(seconds, 15.0))


def _star_rng() -> random.Random:
    """Fresh star placement every start, or a repeatable one from `PENNY_STAR_SEED`."""
    seed = os.environ.get("PENNY_STAR_SEED")
    return random.Random(seed) if seed is not None else random.Random()


def _star_sides(
    *, rows: int, left: int, width: int, right: int
) -> list[list[tuple[int, int]]]:
    """Star cells around each side of the banner: above, below, left and right."""
    middle = range(1, rows - 1)
    sides = [
        [(0, col) for col in range(right)],
        [(rows - 1, col) for col in range(right)],
        [(row, col) for row in middle for col in range(left)],
        [(row, col) for row in middle for col in range(left + width, right)],
    ]
    return [side for side in sides if side]


def _star_cells(
    *, rows: int, left: int, width: int, right: int
) -> dict[int, dict[int, tuple[float, float, str]]]:
    sides = _star_sides(rows=rows, left=left, width=width, right=right)
    rng = _star_rng()
    total = sum(len(side) for side in sides)
    count = max(8, min(36, round(total * STAR_DENSITY)))
    count = min(count, total)
    # Deal stars round-robin across sides, so every side with room gets its share, then
    # drop each side's stars at random cells within it.
    rng.shuffle(sides)
    quotas = [0] * len(sides)
    remaining = count
    while remaining:
        progressed = False
        for index, side in enumerate(sides):
            if remaining and quotas[index] < len(side):
                quotas[index] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break
    cells: dict[int, dict[int, tuple[float, float, str]]] = {}
    for side, quota in zip(sides, quotas):
        for row, col in rng.sample(side, quota):
            phase = rng.uniform(0.0, math.tau)
            speed = rng.uniform(1.4, 3.2)
            colour = rng.choices(STAR_COLOURS, weights=(5, 3, 2))[0]
            cells.setdefault(row, {})[col] = (phase, speed, colour)
    return cells


def _star_glyph(phase: float, speed: float, elapsed: float) -> tuple[str, float]:
    level = (math.sin(elapsed * speed + phase) + 1.0) / 2.0
    if level > 0.86:
        return "✦", level
    if level > 0.66:
        return "✧", level
    if level > 0.46:
        return "*", level
    if level > 0.26:
        return "·", level
    return " ", level


def _star_segment(
    row_cells: dict[int, tuple[float, float, str]],
    start: int,
    end: int,
    elapsed: float,
) -> Text:
    segment = Text(no_wrap=True)
    for col in range(start, end):
        spec = row_cells.get(col)
        if spec is None:
            segment.append(" ")
            continue
        phase, speed, colour = spec
        glyph, level = _star_glyph(phase, speed, elapsed)
        style = f"bold {colour}" if level > 0.86 else colour
        segment.append(glyph, style=style)
    return segment


def _star_heading(
    lines: list[str],
    *,
    width: int,
    left: int,
    right: int,
    cells: dict[int, dict[int, tuple[float, float, str]]],
    elapsed: float,
) -> Text:
    heading = Text(no_wrap=True)
    rows = len(lines) + 2
    for row in range(rows):
        if row:
            heading.append("\n")
        row_cells = cells.get(row, {})
        if row in (0, rows - 1):
            heading.append_text(_star_segment(row_cells, 0, right, elapsed))
            continue
        line = lines[row - 1]
        heading.append_text(_star_segment(row_cells, 0, left, elapsed))
        heading.append(line, style=f"bold {WORDMARK}")
        if len(line) < width:
            heading.append(" " * (width - len(line)))
        heading.append_text(
            _star_segment(row_cells, left + width, right, elapsed)
        )
    return heading


def _apply_health(
    health: asyncio.Task[tuple[str, str]], pending: list[str]
) -> None:
    if not health.done():
        return
    try:
        pending[0], pending[1] = health.result()
    except asyncio.CancelledError:
        raise
    except (httpx.HTTPError, OSError, TimeoutError, ValueError):
        pending[0], pending[1] = ("unavailable", "unavailable")


async def _finish_health(
    health: asyncio.Task[tuple[str, str]], pending: list[str]
) -> None:
    _apply_health(health, pending)
    if health.done():
        return
    try:
        pending[0], pending[1] = await health
    except asyncio.CancelledError:
        raise
    except (httpx.HTTPError, OSError, TimeoutError, ValueError):
        pending[0], pending[1] = ("unavailable", "unavailable")


async def _play_splash(
    console: Console,
    splash: tuple[list[str], int, int, float],
    frame_panel: Callable[[str], Group],
    settle: Callable[[], Group],
    health: asyncio.Task[tuple[str, str]],
    pending: list[str],
) -> None:
    frames, _cols, _rows, interval = splash

    with Live(
        frame_panel(frames[0]),
        console=console,
        auto_refresh=False,
        redirect_stdout=False,
        redirect_stderr=False,
    ) as live:
        for frame in frames[1:]:
            await asyncio.sleep(interval)
            _apply_health(health, pending)
            live.update(frame_panel(frame), refresh=True)
        await asyncio.sleep(interval)
        await _finish_health(health, pending)
        live.update(settle(), refresh=True)


async def _show_welcome(
    console: Console,
    workspace: str,
    health: asyncio.Task[tuple[str, str]],
) -> None:
    wordmark, width = _pick_wordmark(console)
    left = max(0, (console.width - (width or len(wordmark))) // 2)
    pending = ["checking", "checking"]

    def welcome(*, sweep: tuple[int, int] | None = None) -> Group:
        return _welcome(
            indent(wordmark, " " * left),
            workspace,
            pending[0],
            pending[1],
            sweep=sweep,
        )

    def video_frame(frame: str) -> Group:
        heading = Text.from_ansi(indent(frame, " " * left), no_wrap=True)
        return _welcome_panel(heading, workspace, pending[0], pending[1])

    splash = _load_welcome_splash()
    if (
        splash is not None
        and not console.no_color
        and console.color_system
        and splash[1] <= console.width
        and splash[2] + SPLASH_CHROME_ROWS <= console.height
    ):
        await _play_splash(
            console, splash, video_frame, welcome, health, pending
        )
        return
    if console.no_color or not console.color_system or not width:
        await _finish_health(health, pending)
        console.print(welcome())
        return

    sweep_width = max(SWEEP_WIDTH, (width + SWEEP_FRAMES - 1) // SWEEP_FRAMES)
    with Live(
        welcome(sweep=(left, left + sweep_width)),
        console=console,
        auto_refresh=False,
        redirect_stdout=False,
        redirect_stderr=False,
    ) as live:
        for frame in range(1, SWEEP_FRAMES):
            await asyncio.sleep(SWEEP_INTERVAL)
            _apply_health(health, pending)
            start = left + frame * width // SWEEP_FRAMES
            live.update(
                welcome(sweep=(start, start + sweep_width)), refresh=True
            )
        await asyncio.sleep(SWEEP_INTERVAL)
        await _finish_health(health, pending)
        live.update(welcome(), refresh=True)
        stars_seconds = _stars_seconds()
        if width and stars_seconds > 0:
            lines = wordmark.splitlines()
            cells = _star_cells(
                rows=len(lines) + 2,
                left=left,
                width=width,
                right=console.width - 1,
            )
            await asyncio.sleep(STAR_PAUSE)
            started = time.monotonic()
            while (elapsed := time.monotonic() - started) < stars_seconds:
                _apply_health(health, pending)
                heading = _star_heading(
                    lines,
                    width=width,
                    left=left,
                    right=console.width - 1,
                    cells=cells,
                    elapsed=elapsed,
                )
                live.update(
                    _welcome_panel(
                        heading,
                        workspace,
                        pending[0],
                        pending[1],
                        top_padding=0,
                        bottom_padding=0,
                    ),
                    refresh=True,
                )
                await asyncio.sleep(STAR_INTERVAL)
            live.update(welcome(), refresh=True)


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
        health = asyncio.create_task(_startup_health())
        try:
            await _show_welcome(console, self.host.workspace.name or "/", health)
        finally:
            if health.done():
                if not health.cancelled():
                    health.exception()
            else:
                health.cancel()
                try:
                    await health
                except asyncio.CancelledError:
                    pass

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
