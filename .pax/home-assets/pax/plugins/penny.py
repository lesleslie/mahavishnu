"""Penny's welcome panel and on-demand Bodai ecosystem health view."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import colorsys
from contextlib import contextmanager, nullcontext
import dataclasses
from dataclasses import dataclass, field
from datetime import UTC, datetime
import json
import logging
import math
import os
from pathlib import Path
import random
import re
import shlex
import shutil
import subprocess
import sys
from textwrap import indent
import time
from typing import TYPE_CHECKING

from fastmcp.exceptions import FastMCPError, ToolError
import httpx2
from mcp import MCPError
import httpx
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai_pax.commands import Command
from pydantic_ai_pax.plugins import (
    ConversationChanged,
    Plugin,
    SessionStart,
)
from rich import box
from rich.cells import cell_len
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator, Sequence
    from typing import Any

logger = logging.getLogger(__name__)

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
SHELL_VIOLET = "#A06BFF"
EDIT_ORANGE = "#FF9E2E"

_PENNY_PALETTE_NAMES = ("penny", "penny-rrt")
_COLOR_SLOT_META: dict[int, tuple[str, str, str]] = {
    0: ("DARK_PURPLE", "", "dark purple / ANSI dark"),
    1: ("CALCIUM", "ERROR", "variables, constants, errors"),
    2: ("AQUA", "SUCCESS", "functions/classes, insertions"),
    3: ("AI_YELLOW", "WARNING", "strings"),
    4: ("AI_CYAN", "INFO", "keywords, numbers"),
    5: ("SHELL_VIOLET", "", "shell/command accents; operators, decorators"),
    6: ("PURPLE", "THINKING", "types, builtins; inline code, headings"),
    7: ("SUGAR", "", "plain body chrome"),
    8: ("GREY", "MUTED", "quiet chrome"),
    9: ("", "", "bright red: deletions, generic errors"),
    10: ("ELEMENT_PURPLE", "", "element/menu accent"),
    11: ("AMBER", "SHELL", "shell role"),
    12: ("LITHIUM", "ACCENT", "tags / bright accent"),
    13: ("EDIT_ORANGE", "", "edit/write accent"),
    14: ("RUN_CODE_BLUE", "", "run_code accent"),
    15: ("LIGHT_PURPLE", "", "light purple"),
}
_COLOR_USAGE = (
    "Usage: /colors | /colors <slot|constant|role> <#rrggbb> | "
    "/colors reset [slot|constant|role] | /colors save | "
    "/colors unsave [slot|constant|role] | "
    "/colors pick [selector] [--save] [--picker TOOL]"
)
_COLOR_HEX_RE = re.compile(r"\A#?([0-9a-fA-F]{6})\Z")
_COLOR_OVERRIDES_PATH = (
    Path.home() / ".config" / "pydantic-ai-pax" / "penny-colors.json"
)


def _color_slot_label(
    slot: int, meta: Mapping[int, tuple[str, str, str]] | None
) -> str:
    constant, role, _use = (meta or {}).get(slot, ("", "", ""))
    names = [name for name in (constant, role) if name]
    return f"slot {slot} ({'/'.join(names)})" if names else f"slot {slot}"


def _color_row(
    slot: int, hexv: str, meta: Mapping[int, tuple[str, str, str]] | None
) -> tuple[str, str, str, str, str]:
    constant, role, use = (meta or {}).get(slot, ("", "", ""))
    return str(slot), hexv, constant or "—", role or "—", use


def _colors_plain(
    name: str, palette: Any, meta: Mapping[int, tuple[str, str, str]] | None
) -> str:
    header = ("Slot", "Hex", "Constant", "Role", "Use")
    rows = [_color_row(slot, hexv, meta) for slot, hexv in enumerate(palette.ansi)]
    table = [header, *rows]
    widths = [max(cell_len(row[index]) for row in table) for index in range(5)]
    lines = [
        "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip()
        for row in table
    ]
    return "\n".join(
        [
            f"theme {name} · 16 ANSI slots",
            f"bg {palette.bg} · fg {palette.fg}",
            *lines,
        ]
    )


def _print_colors(
    console: Any,
    name: str,
    palette: Any,
    meta: Mapping[int, tuple[str, str, str]] | None,
) -> None:
    table = Table(
        title=f"theme {name} · 16 ANSI slots",
        title_justify="left",
        box=box.ROUNDED,
    )
    for heading, justify in (
        ("Slot", "right"),
        ("Hex", "left"),
        ("Constant", "left"),
        ("Role", "left"),
        ("Use", "left"),
    ):
        table.add_column(heading, justify=justify, no_wrap=True)
    for slot, hexv in enumerate(palette.ansi):
        label, hex_cell, constant, role, use = _color_row(slot, hexv, meta)
        table.add_row(
            label,
            Text(hex_cell, style=hexv),
            Text(constant, style=hexv if constant != "—" else "dim"),
            Text(role, style=hexv if role != "—" else "dim"),
            Text(use, style="dim"),
        )
    console.print(table)
    console.print(
        Text(
            f"bg {palette.bg} · fg {palette.fg} · "
            "/colors <slot|constant|role> <#rrggbb> sets live; "
            "/colors reset restores",
            style="dim",
        )
    )


def _resolve_color_slot(
    selector: str,
    ansi: tuple[str, ...],
    meta: Mapping[int, tuple[str, str, str]] | None,
) -> int | None:
    token = selector.strip()
    if token.isdigit():
        slot = int(token)
        return slot if 0 <= slot < len(ansi) else None
    if hexv := _COLOR_HEX_RE.match(token):
        wanted = f"#{hexv.group(1).upper()}"
        return next(
            (i for i, colour in enumerate(ansi) if colour.upper() == wanted), None
        )
    if meta:
        wanted = token.replace("-", "_").upper()
        for slot, (constant, role, _use) in meta.items():
            if constant == wanted or role == wanted:
                return slot
    return None


def _apply_live_palette(theme_module: Any, name: str, host: Any) -> None:
    console = getattr(host, "console", None)
    if not getattr(console, "is_terminal", False):
        return
    output = getattr(console, "file", None)
    if output is None:
        return
    try:
        theme_module.apply(name, output=output)
    except Exception:  # OSC repaint failure must not break the command
        logger.debug("penny: live palette apply failed", exc_info=True)


def _color_override_key(name: str) -> str:
    return "penny" if name in _PENNY_PALETTE_NAMES else name


def _read_color_overrides() -> dict[str, dict[str, str]]:
    try:
        data = json.loads(_COLOR_OVERRIDES_PATH.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    overrides: dict[str, dict[str, str]] = {}
    for name, slots in data.items():
        if not isinstance(name, str) or not isinstance(slots, dict):
            continue
        clean: dict[str, str] = {}
        for slot_key, value in slots.items():
            if not isinstance(value, str):
                continue
            match = _COLOR_HEX_RE.match(value.strip())
            slot_text = str(slot_key)
            if match is None or not slot_text.isdigit():
                continue
            slot = int(slot_text)
            if 0 <= slot < 16:
                clean[str(slot)] = f"#{match.group(1).upper()}"
        if clean:
            overrides[name] = clean
    return overrides


def _write_color_overrides(overrides: dict[str, dict[str, str]]) -> None:
    _COLOR_OVERRIDES_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(overrides, indent=2, sort_keys=True) + "\n"
    tmp = _COLOR_OVERRIDES_PATH.with_name(_COLOR_OVERRIDES_PATH.name + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(_COLOR_OVERRIDES_PATH)


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _hex_to_rgb(hexv: str) -> tuple[int, int, int]:
    value = hexv.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _rgb_to_hex(red: int, green: int, blue: int) -> str:
    return f"#{red:02X}{green:02X}{blue:02X}"


def _rgb_to_hsv(red: int, green: int, blue: int) -> tuple[int, int, int]:
    hue, sat, val = colorsys.rgb_to_hsv(red / 255, green / 255, blue / 255)
    return round(hue * 360) % 360, round(sat * 100), round(val * 100)


def _hsv_to_rgb(hue: int, sat: int, val: int) -> tuple[int, int, int]:
    red, green, blue = colorsys.hsv_to_rgb((hue % 360) / 360, sat / 100, val / 100)
    return round(red * 255), round(green * 255), round(blue * 255)


@dataclass
class _ColorPickerState:
    red: int
    green: int
    blue: int
    hue: int
    sat: int
    val: int
    hex_buffer: str | None = None

    @classmethod
    def from_hex(cls, hexv: str) -> _ColorPickerState:
        red, green, blue = _hex_to_rgb(hexv)
        hue, sat, val = _rgb_to_hsv(red, green, blue)
        return cls(red, green, blue, hue, sat, val)

    @property
    def hex(self) -> str:
        return _rgb_to_hex(self.red, self.green, self.blue)

    def set_rgb(self, red: int, green: int, blue: int) -> None:
        self.red, self.green, self.blue = red, green, blue
        self.hue, self.sat, self.val = _rgb_to_hsv(red, green, blue)

    def set_hsv(self, hue: int, sat: int, val: int) -> None:
        self.hue, self.sat, self.val = hue % 360, sat, val
        self.red, self.green, self.blue = _hsv_to_rgb(self.hue, self.sat, self.val)

    def adjust(self, field: str, direction: int) -> bool:
        step = 8 if field in ("r", "g", "b") else 5
        if field == "r":
            self.set_rgb(
                _clamp(self.red + direction * step, 0, 255), self.green, self.blue
            )
        elif field == "g":
            self.set_rgb(
                self.red, _clamp(self.green + direction * step, 0, 255), self.blue
            )
        elif field == "b":
            self.set_rgb(
                self.red, self.green, _clamp(self.blue + direction * step, 0, 255)
            )
        elif field == "h":
            self.set_hsv(self.hue + direction * step, self.sat, self.val)
        elif field == "s":
            self.set_hsv(
                self.hue, _clamp(self.sat + direction * step, 0, 100), self.val
            )
        elif field == "v":
            self.set_hsv(
                self.hue, self.sat, _clamp(self.val + direction * step, 0, 100)
            )
        else:
            return False
        self.hex_buffer = None
        return True

    def type_hex_digit(self, digit: str) -> bool:
        if digit not in "0123456789abcdefABCDEF":
            return False
        buffer = self.hex_buffer or ""
        if len(buffer) >= 6:
            buffer = ""
        buffer += digit.upper()
        self.hex_buffer = buffer
        if len(buffer) == 6:
            red, green, blue = _hex_to_rgb("#" + buffer)
            self.set_rgb(red, green, blue)
        return True

    def backspace_hex(self) -> bool:
        if self.hex_buffer is None:
            return False
        self.hex_buffer = self.hex_buffer[:-1] or None
        return True


def _slider(value: int, maximum: int, width: int = 10) -> str:
    filled = round(value / maximum * width) if maximum > 0 else 0
    filled = _clamp(filled, 0, width)
    return "█" * filled + "·" * (width - filled)


def _picker_rows(state: _ColorPickerState) -> list[tuple[str, str]]:
    def row(label: str, value: int, maximum: int) -> str:
        return f"{label} {value:3d} {_slider(value, maximum)}"

    hex_text = f"#{state.hex_buffer}" if state.hex_buffer is not None else state.hex
    return [
        (row("R", state.red, 255), "r"),
        (row("G", state.green, 255), "g"),
        (row("B", state.blue, 255), "b"),
        (row("H", state.hue, 359), "h"),
        (row("S", state.sat, 100), "s"),
        (row("V", state.val, 100), "v"),
        (f"Hex {hex_text}", "hex"),
    ]


def _color_preview(hexv: str, *, width: int = 28) -> str:
    from io import StringIO

    from rich.console import Console
    from rich.style import Style
    from rich.text import Text

    red, green, blue = _hex_to_rgb(hexv)
    hue, sat, val = _rgb_to_hsv(red, green, blue)
    output = StringIO()
    console = Console(
        file=output,
        width=max(20, width),
        force_terminal=True,
        color_system="truecolor",
        highlight=False,
    )
    console.print(Text(" " * max(8, width - 2), style=Style(bgcolor=hexv)))
    console.print(Text("Sample text", style=Style(color=hexv, bold=True)))
    console.print(Text(hexv, style=Style(color=hexv)))
    console.print(Text(f"rgb({red}, {green}, {blue})"))
    console.print(Text(f"hsv({hue}°, {sat}%, {val}%)"))
    return output.getvalue().rstrip("\n")


def _preview_width() -> int:
    try:
        from termflow.tui.terminal import terminal_size
    except ImportError:
        return 28
    columns, _rows = terminal_size()
    return max(16, min(40, columns - 36))


def _build_color_picker_menu(current_hex: str, *, title: str) -> Any:
    from termflow.tui import MenuBuilder, MenuItem
    from termflow.tui.keys import Key
    from termflow.tui.menu import MenuResult

    state = _ColorPickerState.from_hex(current_hex)

    def items() -> list[Any]:
        return [MenuItem(label, value=value) for label, value in _picker_rows(state)]

    def refresh(menu: Any) -> None:
        menu.replace_items(items())

    def adjust(direction: int) -> Any:
        def handler(menu: Any, item: Any) -> None:
            if state.adjust(str(item.value), direction):
                refresh(menu)

        return handler

    def type_digit(digit: str) -> Any:
        def handler(menu: Any, item: Any) -> None:
            if item.value == "hex" and state.type_hex_digit(digit):
                refresh(menu)

        return handler

    def backspace(menu: Any, item: Any) -> None:
        if item.value == "hex" and state.backspace_hex():
            refresh(menu)

    def apply(menu: Any, item: Any) -> Any:
        choice = MenuItem(state.hex, value=state.hex)
        return MenuResult(item=choice, items=[choice])

    builder = (
        MenuBuilder(title)
        .items(items())
        .page_size(7)
        .list_width(30)
        .footer_hint(
            "↑/↓ field · ←/→ adjust · type hex on Hex · Enter apply · Esc cancel"
        )
        .preview(lambda _item: _color_preview(state.hex, width=_preview_width()))
        .on_key(Key.LEFT, adjust(-1))
        .on_key(Key.RIGHT, adjust(1))
        .on_key(Key.ENTER, apply)
        .on_key(Key.BACKSPACE, backspace)
    )
    for digit in "0123456789abcdefABCDEF":
        builder = builder.on_key(digit, type_digit(digit))
    return builder


def _build_slot_picker_menu(
    slots: tuple[str, ...], meta: Mapping[int, tuple[str, str, str]] | None
) -> Any:
    from termflow.tui import MenuBuilder, MenuItem

    items = []
    for slot, hexv in enumerate(slots):
        constant, role, _use = (meta or {}).get(slot, ("", "", ""))
        label = f"{slot:>2}  {hexv}  {constant or '—'}"
        if role:
            label += f" / {role}"
        items.append(MenuItem(label, value=slot))
    return (
        MenuBuilder("Pick a colour slot")
        .items(items)
        .list_width(40)
        .preview(
            lambda item: _color_preview(slots[int(item.value)], width=_preview_width())
        )
        .footer_hint("↑/↓ slot · Enter pick colour · Esc cancel")
    )


async def _run_picker_menu(builder: Any) -> Any:
    from pydantic_ai_pax.ui.menus.menu_worker import menu_key, run_worker

    menu = builder.key_source(menu_key).build()
    return await run_worker(menu.run)


def _parse_pick_args(args: list[str]) -> tuple[str | None, bool, str | None] | None:
    selector: str | None = None
    save = False
    external: str | None = None
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--save":
            save = True
            index += 1
        elif token == "--external":
            external = os.environ.get("PENNY_COLOR_PICKER", "termpicker")
            index += 1
        elif token == "--picker":
            if index + 1 >= len(args):
                return None
            external = args[index + 1]
            index += 2
        elif token.startswith("--picker="):
            external = token.split("=", 1)[1] or os.environ.get(
                "PENNY_COLOR_PICKER", "termpicker"
            )
            index += 1
        elif selector is None and not token.startswith("--"):
            selector = token
            index += 1
        else:
            return None
    return selector, save, external


def _external_picker_command(tool: str) -> list[str] | None:
    spec = tool.strip() or os.environ.get("PENNY_COLOR_PICKER", "termpicker")
    parts = shlex.split(spec)
    if not parts:
        return None
    executable = shutil.which(parts[0])
    if executable is None:
        return None
    parts[0] = executable
    if Path(executable).name == "termpicker" and "--oneshot" not in parts:
        parts.append("--oneshot")
    return parts


def _parse_external_color(text: str) -> str | None:
    match = re.search(r"#([0-9A-Fa-f]{6})\b", text)
    if match:
        return f"#{match.group(1).upper()}"
    rgb = re.search(
        r"rgb\s*\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)",
        text,
        re.IGNORECASE,
    )
    if rgb is None:
        return None
    values = tuple(int(value) for value in rgb.groups())
    if any(not 0 <= value <= 255 for value in values):
        return None
    return _rgb_to_hex(values[0], values[1], values[2])


def _full_terminal_scope() -> Any:
    try:
        from pydantic_ai_pax.ui.menus.menu_worker import full_terminal
    except ImportError:
        return nullcontext()
    return full_terminal()


async def _run_external_picker(command: list[str]) -> str | None:
    with _full_terminal_scope():
        result = await asyncio.to_thread(
            subprocess.run,
            command,
            stdout=subprocess.PIPE,
            text=True,
            check=False,
        )
    if result.returncode != 0:
        return None
    return _parse_external_color(result.stdout)


SWEEP_WIDTH = 7
SWEEP_FRAMES = 18
SWEEP_INTERVAL = 0.05
# A healthy component can be slow when several sessions probe at once:
# Akosha's /health takes ~150-230ms alone and over 2s at five concurrent
# starts. At 0.35s that read as "down" whenever sessions overlapped, so
# the budget must clear the slowest healthy response with headroom.
STARTUP_BUDGET = 3.0
STAR_SECONDS = 4.2
STAR_PAUSE = 0.35
STAR_INTERVAL = 0.1
STAR_DENSITY = 0.05
STAR_COLOURS = (HIGHLIGHT, ACCENT, "#9A9086")
SPLASH_PATH = (
    Path.home() / ".config" / "pydantic-ai-pax" / "penny-splash" / "frames.json"
)
SPLASH_CHROME_ROWS = 10
REPORT_BUDGET = 7.0
STYLES = {
    "ok": "#2CF54A",
    "degraded": "#D9C152",
    "unhealthy": "#FF2424",
    "disabled": "#9A9086",
    "unknown": "#9A9086",
}
STATUSES = {
    "healthy": "ok",
    "ok": "ok",
    "degraded": "degraded",
    "warming_up": "degraded",
    "unhealthy": "unhealthy",
    "failed": "unhealthy",
    "disabled": "disabled",
    "unknown": "unknown",
}
STATUS_LABELS = {
    "degraded": "warn",
    "unhealthy": "fail",
    "disabled": "off",
    "unknown": "unk",
    "unavailable": "down",
    "checking": "check",
}
WORST_STATUS_WIDTH = max(len(label) for label in ("ok", *STATUS_LABELS.values()))
CELL_GAP = 2
# Constellation layout (docs/specs/2026-12-20-pax-constellation-layout-design.md).
# The footer repaints about ten times a second: every fragment reads only the
# in-process snapshot below, never the network.
SNAPSHOT_STALE_SECONDS = 90.0
REFRESH_INTERVAL_SECONDS = 30.0
FLEET_FRAGMENT_MAX = 22
LAST_FRAGMENT_MAX = 24
FLEET_READ_BUDGET = 10.0
FLEET_SECTION_TIMEOUT_MS = 6000
ACTIVITY_READ_BUDGET = 7.0
ACTIVITY_COUNT = 100
ACTIVITY_EXCLUDED_TOPICS = ("bodai.hooks.", "session_buddy.publisher.heartbeat")
ACTIVITY_ROW_LIMIT = 8
ACTIVITY_VALUE_MAX = 32
ACTIVITY_PAYLOAD_KEYS = (
    "status",
    "workflow_id",
    "stage",
    "passed",
    "failed",
    "suite",
    "tool_name",
)
_SECRET_KEY_RE = re.compile(
    r"(credential|secret|token|password|api[_-]?key)", re.IGNORECASE
)
_FLEET_COLOURS = {
    "ok": "ok",
    "warn": "degraded",
    "fail": "unhealthy",
    "off": "disabled",
    "unk": "unknown",
    "down": "unavailable",
}
CORE_COMPONENTS = (
    ("Mahavishnu", "mahavishnu", "http://127.0.0.1:8680", "MAHAVISHNU_HEALTH_URL"),
    (
        "Session-Buddy",
        "session-buddy",
        "http://127.0.0.1:8678",
        "SESSION_BUDDY_HEALTH_URL",
    ),
    ("Akosha", "akosha", "http://127.0.0.1:8682", "AKOSHA_HEALTH_URL"),
    ("Crackerjack", "crackerjack", "http://127.0.0.1:8676", "CRACKERJACK_HEALTH_URL"),
    ("Oneiric", "oneiric", "http://127.0.0.1:8681", "ONEIRIC_HEALTH_URL"),
    (
        "Bodai-Kit",
        "bodai-kit",
        "http://127.0.0.1:8111",
        "BODAI_KIT_HEALTH_URL",
    ),
)
HEALTH_ONLY_COMPONENTS = frozenset({"bodai-kit"})
FLEET_LABELS = {key: label for label, key, _url, _env in CORE_COMPONENTS}
# Repo directory names for the core components above. The startup snapshot is
# only relevant when Penny runs inside one of their checkouts (or worktrees).
CORE_WORKSPACES = frozenset(
    {key for _name, key, _url, _env in CORE_COMPONENTS} | {"bodai"}
)
AUTH_ENV = {"mahavishnu": "MAHAVISHNU_OPERATOR_CREDENTIAL"}
MCP_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "penny", "version": "1"},
    },
}


def _status(value: object) -> str:
    return STATUSES.get(value, "unknown") if isinstance(value, str) else "unknown"


def _status_label(status: str) -> str:
    return STATUS_LABELS.get(status, status)


def _component_text(
    name: str, statuses: Sequence[str], name_width: int, status_width: int
) -> Text:
    mcp, health = statuses
    row = Text(no_wrap=True)
    row.append(f"{name:<{name_width}}  ")
    row.append(_status_label(mcp).rjust(status_width), style=STYLES.get(mcp, "dim"))
    row.append(" / ", style="dim")
    row.append(
        _status_label(health).ljust(status_width), style=STYLES.get(health, "dim")
    )
    return row


def _muted_style() -> str:
    """Theme muted grey, legible on dark terminals; `dim` is too faint."""
    try:
        from pydantic_ai_pax.ui.rendering import theme

        return theme.color(theme.MUTED)
    except ImportError, AttributeError:
        return "#8F888E"


def _is_core_workspace(directory: Path) -> bool:
    """Whether the workspace lives inside a core Bodai component checkout."""
    return any(part in CORE_WORKSPACES for part in directory.parts)


def _workspace_text(workspace: str) -> Text:
    try:
        from pydantic_ai_pax.ui.rendering import theme

        name_style = theme.color(EDIT_ORANGE)
    except ImportError, AttributeError:
        name_style = EDIT_ORANGE
    text = Text(no_wrap=True, overflow="ellipsis")
    text.append("Workspace: ", style=_muted_style())
    text.append(workspace, style=name_style)
    return text


def _hint_text() -> Text:
    try:
        from pydantic_ai_pax.ui.rendering import theme

        command_style = theme.color(SHELL_VIOLET)
    except ImportError, AttributeError:
        command_style = SHELL_VIOLET
    muted_style = _muted_style()
    hint = Text()
    for chunk, is_command in (
        ("/fleet", True),
        (" for ecosystem health · ", False),
        ("/tasks", True),
        (" for local agents", False),
    ):
        hint.append(chunk, style=command_style if is_command else muted_style)
    return hint


async def _health(client: httpx.AsyncClient, url: str) -> str:
    try:
        async with asyncio.timeout(STARTUP_BUDGET):
            response = await client.get(url)
            if response.status_code not in (200, 503):
                return "unavailable"
            data = response.json()
    except httpx.HTTPError, httpx.InvalidURL, ValueError, TimeoutError:
        return "unavailable"
    if not isinstance(data, dict):
        return "unknown"
    verdict = _status(data.get("canonical_status", data.get("status")))
    return "unknown" if response.status_code == 503 and verdict == "ok" else verdict


def _mcp_headers(key: str) -> dict[str, str]:
    headers = {"Accept": "application/json, text/event-stream"}
    env = AUTH_ENV.get(key)
    token = os.environ.get(env) if env else None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _mcp_status(response: httpx.Response) -> str:
    if response.status_code >= 500:
        return "unhealthy"
    if response.status_code >= 400:
        return "degraded"
    if '"result"' not in response.text:
        return "degraded"
    return "ok"


async def _mcp(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> str:
    session_id: str | None = None
    try:
        async with asyncio.timeout(STARTUP_BUDGET):
            response = await client.post(url, json=MCP_INITIALIZE, headers=headers)
            session_id = response.headers.get("mcp-session-id")
            status = _mcp_status(response)
    except httpx.HTTPError, httpx.InvalidURL, ValueError, TimeoutError:
        return "unavailable"
    if session_id:
        try:
            async with asyncio.timeout(STARTUP_BUDGET):
                await client.delete(
                    url, headers={**headers, "Mcp-Session-Id": session_id}
                )
        except httpx.HTTPError, httpx.InvalidURL, ValueError, TimeoutError:
            pass
    return status


async def _component_health(
    client: httpx.AsyncClient,
    key: str,
    base_url: str,
    health_env: str,
) -> tuple[str, str]:
    health_url = (
        os.environ.get(health_env) or f"{base_url.rstrip('/')}/health"
    ).rstrip("/")
    mcp_base = health_url.removesuffix("/health")
    if key in HEALTH_ONLY_COMPONENTS:
        # The Kit serves MCP over stdio, so its HTTP surface exposes health
        # only; probing an HTTP MCP endpoint would report a false failure.
        return "n/a", await _health(client, health_url)
    mcp, health = await asyncio.gather(
        _mcp(client, f"{mcp_base}/mcp", _mcp_headers(key)),
        _health(client, health_url),
    )
    return mcp, health


async def _startup_health() -> list[tuple[str, str]]:
    async with httpx.AsyncClient(trust_env=False) as client:
        return list(
            await asyncio.gather(
                *(
                    _component_health(client, key, base_url, health_env)
                    for _name, key, base_url, health_env in CORE_COMPONENTS
                )
            )
        )


# Read-only continuity surface: Bodai-Kit over HTTP and Session-Buddy over MCP.
# Phase 1 never writes to either store.

CONTINUITY_BUDGET = 3.0
CONTINUITY_BRIEF_BUDGET = 3.0
KIT_ENV_FILE = (
    Path.home()
    / "Library"
    / "Application Support"
    / "Kit Personal"
    / "hooks"
    / "pax.env"
)
KIT_API_URL = "http://127.0.0.1:8111"
SESSION_BUDDY_MCP_URL = "http://localhost:8678/mcp"
SESSION_BUDDY_READ_TOOLS = frozenset(
    {
        "session_buddy_session_welcome",
        "session_buddy_status",
        "session_buddy_get_context_insights",
        "session_buddy_list_due_reminders",
        "session_buddy_tasks_list",
        "session_buddy_search_errors",
        "session_buddy_search_by_file",
        "session_buddy_search_conversations",
        "session_buddy_quick_search",
        "session_buddy_search_code_graph",
        "session_buddy_code_impact_analysis",
        "session_buddy_code_call_chain",
    }
)


class ContinuityReadError(Exception):
    """A read-only continuity source could not answer."""

    def __init__(self, service: str, reason: str) -> None:
        super().__init__(f"{service}: {reason}")
        self.service = service
        self.reason = reason


def _read_env_file(path: Path) -> dict[str, str]:
    try:
        text = path.expanduser().read_text(encoding="utf-8")
    except OSError:
        return {}
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        values[name.strip()] = value.strip().strip('"').strip("'")
    return values


def _kit_config() -> tuple[str, str]:
    """Kit API URL and key from the environment, a key file, or `pax.env`."""
    url = os.environ.get("KIT_API_URL", "").rstrip("/")
    key = os.environ.get("KIT_API_KEY", "")
    key_file = os.environ.get("KIT_API_KEY_FILE", "")
    if not (url and key):
        values = _read_env_file(KIT_ENV_FILE)
        url = url or values.get("KIT_API_URL", "").rstrip("/")
        key = key or values.get("KIT_API_KEY", "")
        key_file = key_file or values.get("KIT_API_KEY_FILE", "")
    if not key and key_file:
        try:
            key = Path(key_file).expanduser().read_text(encoding="utf-8").strip()
        except OSError:
            key = ""
    return url or KIT_API_URL, key


def _kit_headers(key: str, session_id: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if session_id:
        headers["X-Kit-Session"] = session_id
    return headers


async def _kit_get(
    path: str,
    params: dict[str, object] | None = None,
    *,
    session_id: str | None = None,
    timeout: float = CONTINUITY_BUDGET,
) -> object:
    """GET a Kit read route; never sends a write method."""
    # req: REQ-CONT-001
    url, key = _kit_config()
    if not key:
        raise ContinuityReadError("Kit", "auth")
    route = path if path.startswith("/") else "/" + path
    try:
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(trust_env=False) as client:
                response = await client.get(
                    url + route,
                    params=params,
                    headers=_kit_headers(key, session_id),
                    timeout=timeout,
                )
    except TimeoutError:
        raise ContinuityReadError("Kit", "timeout") from None
    except httpx.TimeoutException:
        raise ContinuityReadError("Kit", "timeout") from None
    except httpx.HTTPError:
        raise ContinuityReadError("Kit", "unavailable") from None
    except OSError:
        raise ContinuityReadError("Kit", "unavailable") from None
    except ValueError:
        raise ContinuityReadError("Kit", "unavailable") from None
    if response.status_code in (401, 403):
        raise ContinuityReadError("Kit", "auth")
    if response.status_code >= 400:
        raise ContinuityReadError("Kit", f"http-{response.status_code}")
    try:
        return response.json()
    except ValueError:
        return response.text


def _sb_result_value(result: object) -> object:
    parts: list[str] = []
    for item in getattr(result, "content", None) or ():
        text = getattr(item, "text", None)
        if isinstance(text, str) and text:
            parts.append(text)
    content_text = "\n".join(parts)
    data = getattr(result, "data", None)
    if data is None:
        return content_text
    dump = getattr(data, "model_dump", None)
    if callable(dump):
        value: object = dump()
    elif isinstance(data, (str, int, float, bool, list, dict)):
        value = data
    else:
        value = str(data)
    if (
        value is None or value == "" or (isinstance(value, (dict, list)) and not value)
    ) and content_text:
        return content_text
    return value


async def _sb_call(
    tool: str,
    args: dict[str, object] | None = None,
    *,
    timeout: float = CONTINUITY_BUDGET,
) -> object:
    """Call a Session-Buddy read-only MCP tool and normalize its result."""
    # req: REQ-CONT-001
    if tool not in SESSION_BUDDY_READ_TOOLS:
        raise ValueError(f"Session-Buddy read-only tool required: {tool}")
    try:
        from fastmcp import Client
    except ImportError:
        raise ContinuityReadError("Session-Buddy", "unavailable") from None
    url = os.environ.get("SESSION_BUDDY_MCP_URL", SESSION_BUDDY_MCP_URL)
    try:
        async with asyncio.timeout(timeout):
            async with Client(url, timeout=timeout) as client:
                result = await client.call_tool(tool, args or {})
    except TimeoutError:
        raise ContinuityReadError("Session-Buddy", "timeout") from None
    except Exception as exc:
        logger.debug("continuity read failed for %s: %s", tool, type(exc).__name__)
        raise ContinuityReadError("Session-Buddy", "unavailable") from exc
    return _sb_result_value(result)


def _one_line(value: object, limit: int = 120) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _result_text(value: object, *, limit: int = 2400) -> str:
    if isinstance(value, str):
        text = value.strip()
    elif isinstance(value, (dict, list)):
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except TypeError:
            text = str(value)
        except ValueError:
            text = str(value)
    elif value is None:
        text = ""
    else:
        text = str(value)
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _memory_item(item: object) -> dict[str, object] | None:
    if not isinstance(item, dict):
        return None
    memory = item.get("memory")
    if isinstance(memory, dict):
        return memory
    return item if isinstance(item.get("title"), str) else None


def _memory_ref(memory: dict[str, object]) -> str:
    ref = memory.get("ref") or memory.get("id")
    if ref is None:
        return ""
    text = str(ref)
    return text if text.startswith("m#") else f"m#{text}"


def _format_models(data: object) -> str:
    if not isinstance(data, dict):
        return "Kit · models returned an unexpected response."
    models = data.get("models")
    if not isinstance(models, list) or not models:
        return "Kit · no models listed."
    lines = ["Kit · models (read-only; no credentials)"]
    for item in models[:20]:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        label = item.get("label") or model_id or "(unknown)"
        details: list[str] = []
        for key in ("surface", "family"):
            value = item.get(key)
            if isinstance(value, str) and value:
                details.append(value)
        available = item.get("available")
        if available is False:
            details.append("unavailable")
        suffix = f" ({' · '.join(details)})" if details else ""
        model_ref = f" [{model_id}]" if isinstance(model_id, str) and model_id else ""
        lines.append(f"- {_one_line(str(label), 80)}{model_ref}{suffix}")
    return "\n".join(lines)


def _format_recall(data: object, query: str, *, include_personal: bool = False) -> str:
    if not isinstance(data, list):
        return f"Kit · recall '{query}' returned an unexpected response."
    rows: list[str] = []
    for item in data:
        memory = _memory_item(item)
        if memory is None:
            continue
        if not include_personal and memory.get("scope") == "personal":
            continue
        title = _one_line(
            memory.get("title") or memory.get("content") or "(untitled)", 120
        )
        details: list[str] = []
        ref = _memory_ref(memory)
        if ref:
            details.append(ref)
        for key in ("project", "scope"):
            value = memory.get(key)
            if isinstance(value, str) and value:
                details.append(value)
        source = memory.get("source_session") or memory.get("author_session_id")
        if isinstance(source, str) and source:
            details.append(f"source {_one_line(source, 48)}")
        paths = memory.get("source_paths")
        if isinstance(paths, list) and paths and isinstance(paths[0], str):
            details.append(_one_line(paths[0], 60))
        suffix = f" ({' · '.join(details)})" if details else ""
        rows.append(f"- {title}{suffix}")
        if len(rows) >= 5:
            break
    if not rows:
        return f"Kit · no work-scope memories found for '{query}'."
    return "\n".join([f"Kit · recall '{query}'", *rows])


def _format_stand(data: object) -> str:
    if not isinstance(data, dict):
        return "Kit · stand returned an unexpected response."
    if data.get("readable") is False:
        return "Kit · stand unavailable for work scope."
    entries = data.get("stand")
    if not isinstance(entries, list):
        entries = data.get("sessions") if isinstance(data.get("sessions"), list) else []
    rows: list[str] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        title = _one_line(
            item.get("title") or item.get("names") or item.get("tool") or "session",
            70,
        )
        state = _one_line(item.get("state_words") or item.get("state") or "", 40)
        work = _one_line(item.get("work") or item.get("newest") or "", 90)
        bits = [part for part in (state, work) if part]
        suffix = f" — {' · '.join(bits)}" if bits else ""
        rows.append(f"- {title}{suffix}")
        if len(rows) >= 5:
            break
    if not rows:
        return "Kit · no active sessions in work scope."
    return "\n".join(["Kit · where things stand (work)", *rows])


def _format_noticed(data: object, *, include_personal: bool = False) -> str:
    if not isinstance(data, dict):
        return "Kit · noticed returned an unexpected response."
    items = data.get("items")
    if not isinstance(items, list):
        return "Kit · noticed returned an unexpected response."
    rows: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if not include_personal and item.get("personal"):
            continue
        line = _one_line(item.get("line") or "", 160)
        if not line:
            continue
        kind = _one_line(item.get("kind_words") or item.get("kind") or "", 40)
        suffix = f" [{kind}]" if kind else ""
        rows.append(f"- {line}{suffix}")
        if len(rows) >= 5:
            break
    total = data.get("total")
    header = "Kit · noticed" + (f" ({total})" if isinstance(total, int) else "")
    if not rows:
        return "Kit · nothing new noticed."
    return "\n".join([header, *rows])


def _format_kit_loops(data: object, *, include_personal: bool = False) -> str:
    if not isinstance(data, dict) or not isinstance(data.get("loops"), list):
        return "Kit · open loops returned an unexpected response."
    loops = [
        loop
        for loop in data["loops"]
        if isinstance(loop, dict)
        and (include_personal or loop.get("scope") != "personal")
    ]
    total = data.get("total")
    header = "Kit · open loops" + (f" ({total})" if isinstance(total, int) else "")
    rows: list[str] = []
    for loop in loops:
        title = _one_line(loop.get("title") or loop.get("content") or "(untitled)", 100)
        details: list[str] = []
        ref = _memory_ref(loop)
        if ref:
            details.append(ref)
        state = loop.get("state")
        if isinstance(state, str) and state:
            details.append(state)
        if loop.get("overdue"):
            details.append("overdue")
        project = loop.get("project")
        if isinstance(project, str) and project:
            details.append(project)
        suffix = f" ({' · '.join(details)})" if details else ""
        rows.append(f"- {title}{suffix}")
        if len(rows) >= 8:
            break
    if not rows:
        return header + "\n- none"
    return "\n".join([header, *rows])


def _task_list(value: object) -> tuple[list[dict[str, object]], int] | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if isinstance(value, dict):
        items = value.get("items", value.get("tasks"))
        total = value.get("total")
    elif isinstance(value, list):
        items, total = value, None
    else:
        return None
    if not isinstance(items, list):
        return None
    rows = [item for item in items if isinstance(item, dict)]
    count = total if isinstance(total, int) else len(rows)
    return rows, count


def _format_sb_tasks(value: object) -> str:
    parsed = _task_list(value)
    if parsed is None:
        return "Session-Buddy · tasks returned an unexpected response."
    items, total = parsed
    header = f"Session-Buddy · open tasks ({total})"
    rows: list[str] = []
    for item in items:
        title = _one_line(
            item.get("content") or item.get("title") or item.get("id") or "(untitled)",
            100,
        )
        details: list[str] = []
        task_id = item.get("id")
        if isinstance(task_id, str) and task_id:
            details.append(task_id)
        status = item.get("status")
        if isinstance(status, str) and status:
            details.append(status)
        priority = item.get("priority")
        if isinstance(priority, str) and priority and priority != "normal":
            details.append(priority)
        suffix = f" ({' · '.join(details)})" if details else ""
        rows.append(f"- {title}{suffix}")
        if len(rows) >= 5:
            break
    if not rows:
        return header + "\n- none"
    return "\n".join([header, *rows])


def _reminder_count(value: object) -> int | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if isinstance(value, list):
        return len(value)
    if isinstance(value, dict):
        for key in ("reminders", "items", "due"):
            entries = value.get(key)
            if isinstance(entries, list):
                return len(entries)
        count = value.get("count")
        if isinstance(count, int):
            return count
    return None


def _format_sb_reminders(value: object) -> str:
    count = _reminder_count(value)
    if count is None:
        return "Session-Buddy · reminders returned an unexpected response."
    return f"Session-Buddy · due reminders ({count})"


def _format_impact(value: object, symbol: str) -> str:
    if not isinstance(value, dict):
        return f"Session-Buddy · impact for {symbol}\n{_result_text(value)}"
    error = value.get("error")
    if isinstance(error, str) and error:
        return f"Session-Buddy · impact for {symbol}: {error}"
    lines = [f"Session-Buddy · impact · {symbol}"]
    risk = value.get("risk_level")
    blast = value.get("blast_radius")
    if risk or blast:
        lines.append(f"risk: {risk or 'unknown'} · blast radius: {blast or 'unknown'}")
    affected = value.get("affected_files")
    if isinstance(affected, list):
        names = ", ".join(_one_line(item, 60) for item in affected[:5])
        lines.append(
            f"affected files: {len(affected)}" + (f" ({names})" if names else "")
        )
    for key in ("direct_dependents", "indirect_dependents"):
        entries = value.get(key)
        if isinstance(entries, list):
            label = key.replace("_", " ")
            lines.append(f"{label}: {len(entries)}")
    if len(lines) == 1:
        lines.append(_result_text(value))
    return "\n".join(lines)


def _project_name(directory: Path) -> str | None:
    """Repository name for the workspace, including inside a git worktree."""
    try:
        for folder in (directory, *directory.parents):
            marker = folder / ".git"
            if marker.is_dir():
                return folder.name or None
            if marker.is_file():
                text = marker.read_text(encoding="utf-8").strip()
                if not text.startswith("gitdir:"):
                    return folder.name or None
                gitdir = Path(text.split(":", 1)[1].strip())
                if not gitdir.is_absolute():
                    gitdir = (folder / gitdir).resolve()
                for part in gitdir.parents:
                    if part.name == ".git":
                        return part.parent.name or None
                return folder.name or None
    except OSError:
        pass
    return directory.name or None


async def _kit_brief_line(*, timeout: float = CONTINUITY_BRIEF_BUDGET) -> str | None:
    try:
        data = await _kit_get("/kit/left-off", {"scope": "work"}, timeout=timeout)
    except ContinuityReadError:
        return None
    if isinstance(data, dict):
        line = data.get("line") or data.get("topic") or ""
        if isinstance(line, str) and line.strip():
            return "Kit · " + _one_line(line, 110)
    return None


async def _sb_brief_line(*, timeout: float = CONTINUITY_BRIEF_BUDGET) -> str | None:
    reminders, tasks = await asyncio.gather(
        _sb_call("session_buddy_list_due_reminders", {}, timeout=timeout),
        _sb_call(
            "session_buddy_tasks_list",
            {"status": "open", "include_legacy": False, "k": 1},
            timeout=timeout,
        ),
        return_exceptions=True,
    )
    parts: list[str] = []
    answered = False
    if not isinstance(reminders, BaseException):
        count = _reminder_count(reminders)
        if count is not None:
            answered = True
            parts.append(f"{count} due reminder" + ("s" if count != 1 else ""))
    if not isinstance(tasks, BaseException):
        parsed = _task_list(tasks)
        if parsed is not None:
            answered = True
            total = parsed[1]
            parts.append(f"{total} open task" + ("s" if total != 1 else ""))
    if not answered:
        return None
    if not parts:
        return "Session-Buddy · clear"
    return "Session-Buddy · " + ", ".join(parts)


async def _continuity_brief(
    timeout: float = CONTINUITY_BRIEF_BUDGET,
) -> list[str]:
    """One read-only owner-labelled line from Kit and one from Session-Buddy."""
    # req: REQ-CONT-004
    lines = await asyncio.gather(
        _kit_brief_line(timeout=timeout), _sb_brief_line(timeout=timeout)
    )
    return [line for line in lines if line]


def _pending_statuses() -> list[list[str]]:
    return [
        ["n/a", "checking"]
        if key in HEALTH_ONLY_COMPONENTS
        else ["checking", "checking"]
        for _name, key, _url, _env in CORE_COMPONENTS
    ]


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
    source = os.environ.get("PENNY_WELCOME_FRAMES") or os.environ.get(
        "PENNY_SPLASH_FRAMES"
    )
    path = Path(source or SPLASH_PATH).expanduser()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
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


def _column_groups(count: int, columns: int) -> list[list[int]]:
    base, extra = divmod(count, columns)
    groups: list[list[int]] = []
    start = 0
    for index in range(columns):
        size = base + (1 if index < extra else 0)
        if size:
            groups.append(list(range(start, start + size)))
            start += size
    return groups


def _snapshot_grid(statuses: Sequence[Sequence[str]], groups: list[list[int]]) -> Table:
    status_width = max(
        (len(_status_label(status)) for pair in statuses for status in pair),
        default=2,
    )
    columns: list[Table] = []
    for group in groups:
        name_width = max(len(CORE_COMPONENTS[index][0]) for index in group)
        column = Table.grid()
        for index in group:
            column.add_row(
                _component_text(
                    CORE_COMPONENTS[index][0],
                    statuses[index],
                    name_width,
                    status_width,
                )
            )
        columns.append(column)
    grid = Table.grid(padding=(0, CELL_GAP), expand=True)
    for _column in columns:
        grid.add_column()
    grid.add_row(*columns)
    return grid


def _snapshot_panel(console: Console, statuses: Sequence[Sequence[str]]) -> Panel:
    groups = _column_groups(len(CORE_COMPONENTS), 1)
    for columns in (3, 2, 1):
        candidate = _column_groups(len(CORE_COMPONENTS), columns)
        widths = [
            max(len(CORE_COMPONENTS[index][0]) for index in group)
            + 2
            + 2 * WORST_STATUS_WIDTH
            + 3
            for group in candidate
        ]
        content_width = sum(widths) + CELL_GAP * (len(candidate) - 1)
        groups = candidate
        if content_width + 4 <= console.width or columns == 1:
            break
    return Panel(
        _snapshot_grid(statuses, groups),
        title=Text("Bodai ecosystem · startup snapshot", style="bold"),
        title_align="left",
        subtitle=Text("mcp / health", style=_muted_style()),
        subtitle_align="right",
        box=box.ROUNDED,
        border_style=ACCENT,
        padding=(0, 1),
    )


def _welcome_panel(
    console: Console,
    heading: Text,
    workspace: str,
    statuses: Sequence[Sequence[str]],
    *,
    show_snapshot: bool = True,
    top_padding: int = BANNER_TOP_PADDING,
    bottom_padding: int = BANNER_BOTTOM_PADDING,
    brief: Sequence[str] = (),
) -> Group:
    body = [
        *(Text("") for _ in range(top_padding)),
        heading,
        *(Text("") for _ in range(bottom_padding)),
        _workspace_text(workspace),
    ]
    if brief:
        body.append(Text(""))
        body.extend(
            Text(line, style=_muted_style(), no_wrap=True, overflow="ellipsis")
            for line in brief
        )
    if show_snapshot:
        body.extend((Text(""), _snapshot_panel(console, statuses)))
    body.extend((_hint_text(), Text("")))
    return Group(*body)


def _welcome(
    console: Console,
    wordmark: str,
    workspace: str,
    statuses: Sequence[Sequence[str]],
    *,
    sweep: tuple[int, int] | None = None,
    show_snapshot: bool = True,
    brief: Sequence[str] = (),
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
    return _welcome_panel(
        console,
        heading,
        workspace,
        statuses,
        show_snapshot=show_snapshot,
        brief=brief,
    )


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
    for side, quota in zip(sides, quotas, strict=True):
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
        heading.append_text(_star_segment(row_cells, left + width, right, elapsed))
    return heading


def _store_statuses(pending: list[list[str]], results: list[tuple[str, str]]) -> None:
    for slot, (mcp, health) in zip(pending, results, strict=True):
        slot[0], slot[1] = mcp, health


def _apply_health(
    health: asyncio.Task[list[tuple[str, str]]] | None, pending: list[list[str]]
) -> None:
    if health is None or not health.done():
        return
    try:
        results = health.result()
    except asyncio.CancelledError:
        raise
    except httpx.HTTPError, OSError, TimeoutError, ValueError:
        results = [("unavailable", "unavailable") for _ in pending]
    _store_statuses(pending, results)


async def _finish_health(
    health: asyncio.Task[list[tuple[str, str]]] | None, pending: list[list[str]]
) -> None:
    if health is None:
        return
    _apply_health(health, pending)
    if health.done():
        return
    try:
        results = await health
    except asyncio.CancelledError:
        raise
    except httpx.HTTPError, OSError, TimeoutError, ValueError:
        results = [("unavailable", "unavailable") for _ in pending]
    _store_statuses(pending, results)


async def _twinkle(
    console: Console,
    live: Live,
    *,
    wordmark: str,
    width: int,
    left: int,
    workspace: str,
    statuses: list[list[str]],
    health: asyncio.Task[list[tuple[str, str]]] | None,
    settle: Callable[[], Group],
    show_snapshot: bool = True,
    brief: list[str] | None = None,
    sync_brief: Callable[[], None] | None = None,
) -> None:
    """Twinkle stars around the banner, then restore the settled panel."""
    stars_seconds = _stars_seconds()
    if not width or stars_seconds <= 0:
        return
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
        _apply_health(health, statuses)
        if sync_brief is not None:
            sync_brief()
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
                console,
                heading,
                workspace,
                statuses,
                show_snapshot=show_snapshot,
                top_padding=0,
                bottom_padding=0,
                brief=brief or (),
            ),
            refresh=True,
        )
        await asyncio.sleep(STAR_INTERVAL)
    live.update(settle(), refresh=True)


@contextmanager
def _welcome_live_console(console: Console) -> Iterator[Console]:
    """A console for Rich Live frames that keeps them out of Pax's prompt transcript.

    Pax's PromptSurface forwards cursor controls to the terminal but records every
    character written as transcript text. Live redraws through it would therefore
    publish one copy of the welcome panel per animation frame, all printed when the
    prompt paints. When the console writes to a PromptSurface, animate on its raw
    terminal output with the prompt surface held and its paints paused; the caller
    prints the settled panel once afterwards.
    """
    surface = getattr(console, "file", None)
    raw = getattr(surface, "output", None)
    if raw is None:
        yield console
        return
    live_console = Console(
        file=raw,
        width=console.width,
        height=console.height,
        color_system=console.color_system,
        force_terminal=console.is_terminal,
        force_interactive=console.is_interactive,
        no_color=console.no_color,
        legacy_windows=console.legacy_windows,
        highlight=False,
    )
    held = getattr(surface, "held", None)
    if not callable(held):
        # Pax wraps terminal output in a TranscriptOutput during session-start
        # hooks; animate on its raw stream so frames stay out of the transcript,
        # while the caller's final console.print records the settled panel once.
        yield live_console
        return
    original_paint = surface.paint
    with held(leave_screen=True):
        surface.paint = lambda *args, **kwargs: None  # ty: ignore[invalid-assignment]
        try:
            yield live_console
        finally:
            surface.paint = original_paint


async def _play_splash(
    console: Console,
    live_console: Console,
    splash: tuple[list[str], int, int, float],
    frame_panel: Callable[[str], Group],
    settle: Callable[[], Group],
    health: asyncio.Task[list[tuple[str, str]]] | None,
    pending: list[list[str]],
    stars: Callable[[Live], Awaitable[None]] | None = None,
) -> None:
    frames, _cols, _rows, interval = splash

    with Live(
        frame_panel(frames[0]),
        console=live_console,
        auto_refresh=False,
        redirect_stdout=False,
        redirect_stderr=False,
        transient=True,
    ) as live:
        for frame in frames[1:]:
            await asyncio.sleep(interval)
            _apply_health(health, pending)
            live.update(frame_panel(frame), refresh=True)
        await asyncio.sleep(interval)
        await _finish_health(health, pending)
        live.update(settle(), refresh=True)
        if stars is not None:
            await stars(live)


async def _show_welcome(
    console: Console,
    workspace: str,
    health: asyncio.Task[list[tuple[str, str]]] | None,
    *,
    show_snapshot: bool = True,
    brief: asyncio.Task[list[str]] | None = None,
) -> None:
    wordmark, width = _pick_wordmark(console)
    left = max(0, (console.width - (width or len(wordmark))) // 2)
    pending = _pending_statuses()
    brief_state: list[str] = []

    def sync_brief() -> None:
        if brief is None or not brief.done() or brief.cancelled():
            return
        try:
            lines = brief.result()
        except (
            asyncio.CancelledError,
            ContinuityReadError,
            TimeoutError,
            OSError,
            ValueError,
            RuntimeError,
        ):
            return
        if isinstance(lines, list):
            brief_state[:] = [line for line in lines if isinstance(line, str)]

    def welcome(*, sweep: tuple[int, int] | None = None) -> Group:
        sync_brief()
        return _welcome(
            console,
            indent(wordmark, " " * left),
            workspace,
            pending,
            sweep=sweep,
            show_snapshot=show_snapshot,
            brief=brief_state,
        )

    def video_frame(frame: str) -> Group:
        sync_brief()
        heading = Text.from_ansi(indent(frame, " " * left), no_wrap=True)
        return _welcome_panel(
            console,
            heading,
            workspace,
            pending,
            show_snapshot=show_snapshot,
            brief=brief_state,
        )

    def stars(live: Live) -> Awaitable[None]:
        return _twinkle(
            console,
            live,
            wordmark=wordmark,
            width=width,
            left=left,
            workspace=workspace,
            statuses=pending,
            health=health,
            settle=welcome,
            show_snapshot=show_snapshot,
            brief=brief_state,
            sync_brief=sync_brief,
        )

    if console.no_color or not console.color_system or not width:
        await _finish_health(health, pending)
        console.print(welcome())
        return

    splash = _load_welcome_splash()
    with _welcome_live_console(console) as live_console:
        if (
            splash is not None
            and splash[1] <= console.width
            and splash[2] + SPLASH_CHROME_ROWS <= console.height
        ):
            await _play_splash(
                console,
                live_console,
                splash,
                video_frame,
                welcome,
                health,
                pending,
                stars,
            )
        else:
            sweep_width = max(SWEEP_WIDTH, (width + SWEEP_FRAMES - 1) // SWEEP_FRAMES)
            with Live(
                welcome(sweep=(left, left + sweep_width)),
                console=live_console,
                auto_refresh=False,
                redirect_stdout=False,
                redirect_stderr=False,
                transient=True,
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
                await stars(live)
        console.print(welcome())


# ---------------------------------------------------------------------------
# Constellation layout: session-local fleet/activity snapshot, bounded MCP
# readers, and the pure formatting helpers the footer and command panels share.
# See docs/specs/2026-12-20-pax-constellation-layout-design.md.
# ---------------------------------------------------------------------------


class _ReadError(Exception):
    """A bounded MCP read failed; the message is redacted (type + reason only)."""


@dataclass
class _FleetRead:
    """One parsed ``mahavishnu_ecosystem_status`` services/errors read."""

    services: dict[str, tuple[str, bool]]
    configured_services: tuple[str, ...]
    errors: list[object]
    complete: bool


@dataclass
class _ActivityRead:
    """One parsed ``mahavishnu_get_bodai_status`` read."""

    sources: list[dict[str, object]]
    events: list[dict[str, object]]
    bus_reachable: bool
    scanned: int
    truncated: bool


@dataclass
class _Snapshot:
    """Penny's session-local fleet/activity cache — no disk, no daemon.

    ``fleet_at`` / ``event_at`` are monotonic timestamps of the last
    successful read for each slice (freshness, not event time). Each slice
    has a generation: a read applies only if no newer read started after it,
    so an older in-flight read cannot overwrite a newer live read.
    """

    services: dict[str, tuple[str, bool]] = field(default_factory=dict)
    configured_services: tuple[str, ...] = ()
    service_errors: list[object] = field(default_factory=list)
    services_complete: bool = False
    fleet_at: float | None = None
    fleet_error: str | None = None
    fleet_started: float | None = None
    fleet_generation: int = 0
    last_event: dict[str, object] | None = None
    event_at: float | None = None
    bus_reachable: bool | None = None
    activity_truncated: bool | None = None
    activity_scanned: int | None = None
    activity_error: str | None = None
    activity_started: float | None = None
    activity_generation: int = 0
    last_error: str | None = None

    def begin_fleet(self, now: float) -> int:
        """Start a fleet read; returns the generation its result must match."""
        self.fleet_generation += 1
        self.fleet_started = now
        return self.fleet_generation

    def begin_activity(self, now: float) -> int:
        """Start an activity read; returns the generation its result must match."""
        self.activity_generation += 1
        self.activity_started = now
        return self.activity_generation

    def apply_fleet(self, generation: int, read: _FleetRead, now: float) -> bool:
        """Store a fleet read if it is still the newest one for the slice."""
        if generation != self.fleet_generation:
            return False
        self.services = dict(read.services)
        self.configured_services = read.configured_services
        self.service_errors = list(read.errors)
        self.services_complete = read.complete
        self.fleet_at = now
        self.fleet_error = None
        self.fleet_started = None
        return True

    def fail_fleet(self, generation: int, message: str, now: float) -> bool:
        if generation != self.fleet_generation:
            return False
        self.services_complete = False
        self.fleet_error = message
        self.fleet_started = None
        self.last_error = message
        return True

    def apply_activity(
        self,
        generation: int,
        read: _ActivityRead,
        event: dict[str, object] | None,
        now: float,
    ) -> bool:
        """Store an activity read if it is still the newest one for the slice."""
        if generation != self.activity_generation:
            return False
        self.bus_reachable = read.bus_reachable
        self.activity_truncated = read.truncated
        self.activity_scanned = read.scanned
        self.activity_error = None
        self.activity_started = None
        if read.bus_reachable and event is not None:
            self.last_event = event
            self.event_at = now
        else:
            self.last_event = None
            self.event_at = None
        return True

    def fail_activity(self, generation: int, message: str, now: float) -> bool:
        if generation != self.activity_generation:
            return False
        self.activity_error = message
        self.activity_started = None
        self.last_error = message
        return True


def _to_plain(value: object) -> object:
    """Plain mapping/list copy of a FastMCP result (``Root``/``Root_2`` dataclasses)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    if isinstance(value, Mapping):
        return {key: _to_plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_plain(item) for item in value]
    return value


def _normalize_client_result(
    result: object, *, check_status: bool = True
) -> dict[str, object]:
    """The tool's mapping result, or a ``_ReadError`` for any failure shape.

    ``is_error``, ``data is None``, a non-mapping payload and a truthy
    ``error_code`` are always errors. ``status`` is a denial field on the
    activity tool, while the ecosystem report's ``status`` is its overall
    health verdict — so only the activity read treats a truthy ``status`` as
    denial (``check_status=True``); the fleet read only rejects ``"error"``.
    """
    if getattr(result, "is_error", False):
        raise _ReadError("tool returned an error")
    data = getattr(result, "data", None)
    if data is None:
        data = getattr(result, "structured_content", None)
    if data is None:
        raise _ReadError("empty result")
    plain = _to_plain(data)
    if not isinstance(plain, Mapping):
        raise _ReadError("unexpected result shape")
    normalized = dict(plain)
    if normalized.get("error_code"):
        raise _ReadError(
            f"denied (error_code={_sanitize(normalized['error_code'])[:40]})"
        )
    status = normalized.get("status")
    if check_status and status:
        raise _ReadError(f"denied (status={_sanitize(status)[:40]})")
    if not check_status and status == "error":
        raise _ReadError("denied (status=error)")
    return normalized


def _parse_service_entry(entry: object) -> tuple[str, bool] | None:
    """``(normalized status, reachable)`` for a valid entry, else ``None``."""
    if not isinstance(entry, Mapping):
        return None
    raw_status = entry.get("status")
    reachable = entry.get("reachable")
    if not isinstance(raw_status, str) or raw_status.lower() not in STATUSES:
        return None
    if not isinstance(reachable, bool):
        return None
    return _status(raw_status), reachable


def parse_fleet_read(data: Mapping[str, object]) -> _FleetRead:
    """Parse a services/errors mapping into a typed :class:`_FleetRead`.

    ``complete`` requires no errors, a present non-empty ``configured_services``
    list, every expected service in the map, and every entry parseable with a
    valid status and boolean reachability — key presence alone is not enough.
    """
    services_raw = data.get("services")
    if not isinstance(services_raw, Mapping):
        raise _ReadError("missing services map")
    errors_raw = data.get("errors", [])
    if errors_raw is None:
        errors_raw = []
    if not isinstance(errors_raw, list):
        raise _ReadError("errors is not a list")
    services: dict[str, tuple[str, bool]] = {}
    invalid = False
    for name, entry in services_raw.items():
        if not isinstance(name, str) or not name:
            invalid = True
            continue
        parsed = _parse_service_entry(entry)
        if parsed is None:
            invalid = True
            services[name] = ("unknown", False)
        else:
            services[name] = parsed
    configured_raw = data.get("configured_services")
    configured_present = (
        isinstance(configured_raw, list)
        and bool(configured_raw)
        and all(isinstance(item, str) and bool(item) for item in configured_raw)
    )
    if configured_present:
        configured = tuple(str(item) for item in configured_raw)
        complete = (
            not errors_raw
            and not invalid
            and bool(services)
            and all(name in services for name in configured)
        )
    else:
        # An older server: fall back to returned map order, mark incomplete.
        configured = tuple(services)
        complete = False
    return _FleetRead(
        services=services,
        configured_services=configured,
        errors=list(errors_raw),
        complete=complete,
    )


def parse_activity_read(data: Mapping[str, object]) -> _ActivityRead:
    """Parse a ``mahavishnu_get_bodai_status`` mapping into a typed read."""
    sources_raw = data.get("sources")
    if not isinstance(sources_raw, list):
        raise _ReadError("missing sources list")
    bus_reachable = data.get("bus_reachable")
    if not isinstance(bus_reachable, bool):
        raise _ReadError("missing bus_reachable")
    scanned_raw = data.get("scanned", 0)
    truncated_raw = data.get("truncated", False)
    if not isinstance(scanned_raw, int) or isinstance(scanned_raw, bool):
        raise _ReadError("invalid scanned")
    if not isinstance(truncated_raw, bool):
        raise _ReadError("invalid truncated")
    sources: list[dict[str, object]] = []
    events: list[dict[str, object]] = []
    for item in sources_raw:
        if not isinstance(item, Mapping):
            raise _ReadError("invalid source entry")
        source_name = item.get("source")
        raw_events = item.get("events")
        if not isinstance(source_name, str) or not isinstance(raw_events, list):
            raise _ReadError("invalid source entry")
        kept: list[dict[str, object]] = []
        for event in raw_events:
            if not isinstance(event, Mapping):
                raise _ReadError("invalid event entry")
            topic = event.get("topic")
            event_source = event.get("source", source_name)
            message_id = event.get("message_id", "")
            timestamp = event.get("timestamp", "unknown")
            payload = event.get("payload", {})
            if not isinstance(topic, str) or not isinstance(event_source, str):
                raise _ReadError("invalid event entry")
            if not isinstance(message_id, str) or not isinstance(timestamp, str):
                raise _ReadError("invalid event entry")
            if not isinstance(payload, Mapping):
                raise _ReadError("invalid event entry")
            kept.append(
                {
                    "message_id": message_id,
                    "topic": topic,
                    "timestamp": timestamp,
                    "source": event_source,
                    "payload": dict(payload),
                }
            )
        sources.append({"source": source_name, "events": kept})
        events.extend(kept)
    return _ActivityRead(
        sources=sources,
        events=events,
        bus_reachable=bus_reachable,
        scanned=scanned_raw,
        truncated=truncated_raw,
    )


def _mcp_url() -> str:
    return os.environ.get("MAHAVISHNU_MCP_URL", "http://127.0.0.1:8680/mcp")


def _client_auth() -> str | None:
    """The operator credential for the MCP client, or ``None``.

    Read at call time and never stored, logged, or included in error text.
    """
    token = os.environ.get("MAHAVISHNU_OPERATOR_CREDENTIAL", "").strip()
    return token or None


def _redact(text: str) -> str:
    token = os.environ.get("MAHAVISHNU_OPERATOR_CREDENTIAL", "").strip()
    if token:
        text = text.replace(token, "<redacted>")
    return text


_CLIENT_ERROR_TYPES: tuple[type[Exception], ...] = (
    FastMCPError,
    ToolError,
    MCPError,
    httpx2.HTTPError,
    httpx2.HTTPStatusError,
    _ReadError,
    OSError,
    RuntimeError,
    TimeoutError,
    ValueError,
    AttributeError,
    TypeError,
)


async def _read_fleet(*, timeout: float = FLEET_READ_BUDGET) -> _FleetRead:
    """Bounded fleet read: the configured-order services map plus errors."""
    from fastmcp import Client

    args = {
        "sections": ["services", "errors"],
        "timeout_per_section_ms": FLEET_SECTION_TIMEOUT_MS,
    }
    async with asyncio.timeout(timeout):
        async with Client(_mcp_url(), auth=_client_auth()) as client:
            result = await client.call_tool("mahavishnu_ecosystem_status", args)
    return parse_fleet_read(_normalize_client_result(result, check_status=False))


async def _read_activity(*, timeout: float = ACTIVITY_READ_BUDGET) -> _ActivityRead:
    """Bounded activity read: recent non-hook, non-heartbeat events."""
    from fastmcp import Client

    args = {
        "count": ACTIVITY_COUNT,
        "exclude_topic_prefixes": list(ACTIVITY_EXCLUDED_TOPICS),
    }
    async with asyncio.timeout(timeout):
        async with Client(_mcp_url(), auth=_client_auth()) as client:
            result = await client.call_tool("mahavishnu_get_bodai_status", args)
    return parse_activity_read(_normalize_client_result(result))


def _sanitize(value: object) -> str:
    """Terminal-safe, single-line text for a server- or bus-derived string."""
    text = str(value).replace("\r", " ").replace("\n", " ").replace("\t", " ")
    try:
        from pydantic_ai_pax.ui.rendering.tool_output import terminal_text
    except ImportError:  # stub/test environments without the Pax module
        cleaned = "".join(
            char if char.isprintable() else f"\\x{ord(char):02x}" for char in text
        )
    else:
        cleaned = terminal_text(text, keep="")
    return " ".join(cleaned.split())


def _redacted_error(slice_name: str, exc: BaseException) -> str:
    """A short redacted error: slice name, exception type, bounded reason."""
    detail = _sanitize(_redact(str(exc)))[:80]
    reason = type(exc).__name__
    return f"{slice_name}: {reason}: {detail}" if detail else f"{slice_name}: {reason}"


def _display_status(status: str, reachable: bool) -> str:
    """The display label for one service entry.

    ``disabled`` -> ``off`` regardless of reachability; a non-disabled entry
    with ``reachable is False`` -> ``down``; otherwise the normalized alias
    maps: ok -> ok, degraded/warming_up -> warn, unhealthy/failed -> fail,
    unknown/unrecognized -> unk.
    """
    canonical = _status(status)
    if canonical == "disabled":
        return "off"
    if not reachable:
        return "down"
    if canonical == "ok":
        return "ok"
    return STATUS_LABELS.get(canonical, "unk")


def _truncate_cells(text: str, limit: int) -> str:
    """Cap ``text`` at ``limit`` terminal cells, marking a cut with an ellipsis."""
    if limit <= 0:
        return ""
    if cell_len(text) <= limit:
        return text
    if limit == 1:
        return "…"
    out: list[str] = []
    used = 0
    for char in text:
        width = cell_len(char)
        if used + width > limit - 1:
            break
        out.append(char)
        used += width
    return "".join(out).rstrip() + "…"


def _fit_fleet_fragment(text: str, limit: int = FLEET_FRAGMENT_MAX) -> str:
    """Fit the fleet fragment at ``limit`` cells, preserving a ``+N`` suffix."""
    if cell_len(text) <= limit:
        return text
    head, sep, tail = text.partition("!")
    if not sep:
        return _truncate_cells(text, limit)
    suffix = ""
    name_part = tail
    match = re.search(r"(\+\d+)$", name_part)
    if match:
        suffix = match.group(1)
        name_part = name_part[: match.start()]
    room = limit - cell_len(head) - cell_len(sep) - cell_len(suffix)
    if room < 1:
        return _truncate_cells(text, limit)
    return f"{head}{sep}{_truncate_cells(name_part, room)}{suffix}"


def _fleet_label(name: str) -> str:
    return FLEET_LABELS.get(name, _sanitize(name))


def fleet_fragment(snapshot: _Snapshot, now: float | None = None) -> str:
    """The footer fleet aggregate; ``fleet ?`` when stale, partial, or unread."""
    current = time.monotonic() if now is None else now
    if (
        snapshot.fleet_at is None
        or snapshot.fleet_error is not None
        or not snapshot.services_complete
        or current - snapshot.fleet_at > SNAPSHOT_STALE_SECONDS
    ):
        return "fleet ?"
    configured = snapshot.configured_services
    if not configured:
        return "fleet ?"
    healthy = 0
    disabled = 0
    failures: list[str] = []
    for name in configured:
        entry = snapshot.services.get(name)
        if entry is None:
            return "fleet ?"
        status, reachable = entry
        display = _display_status(status, reachable)
        if display == "ok":
            healthy += 1
        elif display == "off":
            disabled += 1
        else:
            failures.append(_fleet_label(name))
    base = f"fleet {healthy}/{len(configured)}"
    if failures:
        suffix = f"+{len(failures) - 1}" if len(failures) > 1 else ""
        text = f"{base} !{failures[0]}{suffix}"
    elif disabled:
        text = f"{base} off"
    else:
        text = base
    return _fit_fleet_fragment(text)


def _parse_event_time(value: object) -> datetime | None:
    """A UTC-aware producer timestamp, or ``None`` for unusable/naive values."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def _stream_id_time(message_id: object) -> datetime | None:
    """The broker append time in a Redis stream id's millisecond prefix."""
    if not isinstance(message_id, str) or "-" not in message_id:
        return None
    prefix = message_id.split("-", 1)[0]
    try:
        millis = int(prefix)
    except ValueError:
        return None
    if millis <= 0:
        return None
    try:
        return datetime.fromtimestamp(millis / 1000, UTC)
    except OverflowError, OSError, ValueError:
        return None


def event_time(event: Mapping[str, object]) -> datetime | None:
    """Normalized UTC event time: producer timestamp, else stream-id estimate."""
    parsed = _parse_event_time(event.get("timestamp"))
    if parsed is not None:
        return parsed
    return _stream_id_time(event.get("message_id"))


def _is_excluded_topic(topic: str) -> bool:
    return topic.startswith(ACTIVITY_EXCLUDED_TOPICS)


def newest_usable_event(
    events: Sequence[Mapping[str, object]],
) -> dict[str, object] | None:
    """The newest event by normalized event time, skipping hook/heartbeat/bad."""
    best: tuple[datetime, str, str] | None = None
    chosen: dict[str, object] | None = None
    for event in events:
        topic = event.get("topic")
        source = event.get("source")
        message_id = event.get("message_id", "")
        if not isinstance(topic, str) or not topic or _is_excluded_topic(topic):
            continue
        if not isinstance(source, str) or not source:
            continue
        when = event_time(event)
        if when is None:
            continue
        key = (when, source, str(message_id))
        if best is None or key > best:
            best = key
            chosen = dict(event)
    return chosen


def last_fragment(snapshot: _Snapshot, now: float | None = None) -> str:
    """The footer activity fragment: ``last HH:MM source topic``, or ``''``."""
    current = time.monotonic() if now is None else now
    if (
        snapshot.last_event is None
        or snapshot.event_at is None
        or snapshot.activity_error is not None
        or current - snapshot.event_at > SNAPSHOT_STALE_SECONDS
    ):
        return ""
    event = snapshot.last_event
    when = event_time(event)
    topic = event.get("topic")
    source = event.get("source")
    if when is None or not isinstance(topic, str) or not isinstance(source, str):
        return ""
    if not topic or not source or _is_excluded_topic(topic):
        return ""
    stamp = when.astimezone().strftime("%H:%M")
    text = f"last {stamp} {_sanitize(source)} {_sanitize(topic)}"
    return _truncate_cells(text, LAST_FRAGMENT_MAX)


def fleet_rows(read: _FleetRead) -> list[tuple[str, str]]:
    """``(label, display status)`` rows in canonical order, Bodai-Kit last.

    Configured order is the authority; a configured-but-missing service is
    ``unk`` (never ``ok``), extra server entries sit before Bodai-Kit, and
    Bodai-Kit is forced last when present.
    """
    ordered: list[str] = []
    for name in read.configured_services:
        if name not in ordered and name != "bodai-kit":
            ordered.append(name)
    extras = sorted(
        name for name in read.services if name not in ordered and name != "bodai-kit"
    )
    ordered.extend(extras)
    if "bodai-kit" in read.services or "bodai-kit" in read.configured_services:
        ordered.append("bodai-kit")
    rows: list[tuple[str, str]] = []
    for name in ordered:
        label = _fleet_label(name)
        entry = read.services.get(name)
        if entry is None:
            rows.append((label, "unk"))
        else:
            status, reachable = entry
            rows.append((label, _display_status(status, reachable)))
    return rows


def _activity_summary(payload: Mapping[str, object]) -> str:
    """Compact allowlisted payload summary; secret-like keys are redacted."""
    parts: list[str] = []
    for key in ACTIVITY_PAYLOAD_KEYS:
        if key not in payload or _SECRET_KEY_RE.search(key):
            continue
        value = payload.get(key)
        if value is None or not isinstance(value, (str, int, float, bool)):
            continue
        text = _sanitize(value)
        if not text:
            continue
        parts.append(f"{key}={_truncate_cells(text, ACTIVITY_VALUE_MAX)}")
    return " ".join(parts)


def activity_rows(read: _ActivityRead) -> list[tuple[str, str, str, str]]:
    """Newest-first ``(time, source, topic, summary)`` rows, at most eight."""
    usable: list[tuple[datetime, str, str, dict[str, object]]] = []
    for event in read.events:
        topic = event.get("topic")
        source = event.get("source")
        message_id = event.get("message_id", "")
        if not isinstance(topic, str) or not topic or _is_excluded_topic(topic):
            continue
        if not isinstance(source, str) or not source:
            continue
        when = event_time(event)
        if when is None:
            continue
        usable.append((when, source, str(message_id), event))
    usable.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    rows: list[tuple[str, str, str, str]] = []
    for when, source, _message_id, event in usable[:ACTIVITY_ROW_LIMIT]:
        payload = event.get("payload")
        summary = _activity_summary(payload) if isinstance(payload, Mapping) else ""
        rows.append(
            (
                when.astimezone().strftime("%H:%M"),
                _sanitize(source),
                _sanitize(event.get("topic", "")),
                summary,
            )
        )
    return rows


def activity_text_lines(rows: Sequence[tuple[str, str, str, str]]) -> list[str]:
    """Plain aligned rows for the non-terminal (web) rendering."""
    if not rows:
        return []
    source_width = max(cell_len(row[1]) for row in rows)
    topic_width = max(cell_len(row[2]) for row in rows)
    lines: list[str] = []
    for when, source, topic, summary in rows:
        line = (
            f"{when}  {source}{' ' * (source_width - cell_len(source))}  "
            f"{topic}{' ' * (topic_width - cell_len(topic))}"
        )
        if summary:
            line = f"{line}  {summary}"
        lines.append(line.rstrip())
    return lines


# Kit session-id discovery for the read-only continuity commands: small,
# self-contained helpers beside (not mixed into) the splash and fleet panel code.
KIT_SESSION_RE = re.compile(
    r"""['"]session_id['"]\s*:\s*['"](conv:[A-Za-z0-9_-]+)['"]"""
)
_WAKE_PAYLOAD_RE = re.compile(r"""['"]wake['"]\s*:\s*\{""")


def _content_texts(content: object) -> list[str]:
    """Raw strings nested in a tool result (dicts such as `{"output": ...}` or lists)."""
    if isinstance(content, str):
        return [content]
    if isinstance(content, dict):
        texts: list[str] = []
        for value in content.values():
            texts.extend(_content_texts(value))
        texts.append(json.dumps(content, default=str))
        return texts
    if isinstance(content, (list, tuple)):
        texts = []
        for item in content:
            texts.extend(_content_texts(item))
        return texts
    return [str(content)]


def _call_args_text(part: object) -> str:
    """A tool call's arguments as text, for spotting a wake call inside run_code."""
    args = getattr(part, "args", None)
    if isinstance(args, str):
        return args
    if args is None:
        return ""
    try:
        return json.dumps(args, default=str)
    except TypeError, ValueError:
        return str(args)


def _wake_call_ids(messages: object) -> set[str]:
    """Tool-call ids of calls that invoke a Kit wake (directly or inside run_code)."""
    ids: set[str] = set()
    for message in messages or ():
        for part in getattr(message, "parts", ()) or ():
            if isinstance(part, ToolReturnPart):
                continue
            call_id = getattr(part, "tool_call_id", None)
            if not call_id:
                continue
            tool = str(getattr(part, "tool_name", "")).lower()
            if "wake" in tool or "bodai_kit_wake" in _call_args_text(part).lower():
                ids.add(str(call_id))
    return ids


def _wake_session_id(messages: object) -> str | None:
    """Latest Kit session id from a wake result in the conversation."""
    call_ids = _wake_call_ids(messages)
    for message in reversed(tuple(messages or ())):
        for part in getattr(message, "parts", ()) or ():
            if not isinstance(part, ToolReturnPart):
                continue
            tool = str(getattr(part, "tool_name", "")).lower()
            call_id = str(getattr(part, "tool_call_id", ""))
            direct = "wake" in tool
            if not direct and call_id not in call_ids:
                continue
            for text in _content_texts(getattr(part, "content", "")):
                if not direct and not _WAKE_PAYLOAD_RE.search(text):
                    continue
                session = KIT_SESSION_RE.search(text)
                if session:
                    return session.group(1)
    return None


class Penny(Plugin):
    """One quiet welcome panel, with the canonical fleet snapshot on demand."""

    scope = "session"

    def __init__(self, host, settings) -> None:
        super().__init__(host, settings)
        self._kit_session_id: str | None = None
        self._conversation_id: str | None = None
        self._snapshot = _Snapshot()
        self._refresh_task: asyncio.Task[None] | None = None
        self._refresh_in_flight = False
        self._warned_errors: set[str] = set()
        self._color_baselines: dict[str, tuple[str, ...]] = {}

    def _interactive(self) -> bool:
        """The one interactive predicate: launcher, TTY stdin, terminal console."""
        console = getattr(self.host, "console", None)
        return (
            os.environ.get("PENNY_LAUNCH") == "1"
            and sys.stdin.isatty()
            and bool(getattr(console, "is_terminal", False))
        )

    def get_status_segments(self) -> list[Callable[[], str]]:
        """Two cheap footer fragments reading only the in-process snapshot.

        Pax calls this once at plugin load and repaints by calling the
        returned callables; each catches its own errors and returns its safe
        fallback. Registered only for an interactive launcher session.
        """
        if not self._interactive():
            return []
        snapshot = self._snapshot

        def fleet_segment() -> str:
            try:
                return fleet_fragment(snapshot)
            except Exception:  # noqa: BLE001 - tui_handler: a segment never raises into Pax
                logger.debug("penny: fleet segment failed", exc_info=True)
                return "fleet ?"

        def last_segment() -> str:
            try:
                return last_fragment(snapshot)
            except Exception:  # noqa: BLE001 - tui_handler: a segment never raises into Pax
                logger.debug("penny: last segment failed", exc_info=True)
                return ""

        return [fleet_segment, last_segment]

    def _start_refresh(self) -> asyncio.Task[None] | None:
        """Start the session's one refresh task; idempotent on reload."""
        if not self._interactive():
            return None
        task = self._refresh_task
        if task is not None and not task.done():
            return task
        task = asyncio.create_task(self._refresh_loop(), name="penny-fleet-activity")
        self._refresh_task = task
        return task

    async def on_session_end(self, event: object = None) -> None:
        """Cancel and await the refresh task; never leak it or its errors."""
        task = self._refresh_task
        self._refresh_task = None
        if task is None:
            return
        if not task.done():
            task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001 - background_task: recorded, never raised at session end
            self._warn_once(_redacted_error("refresh", exc))

    async def _refresh_loop(self) -> None:
        while True:
            try:
                await self.refresh_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - background_task: recorded, never escapes the task
                self._warn_once(_redacted_error("refresh", exc))
            try:
                await asyncio.sleep(REFRESH_INTERVAL_SECONDS)
            except asyncio.CancelledError:
                raise

    async def refresh_once(self) -> None:
        """One bounded refresh of both slices; never stacks while in flight."""
        if self._refresh_in_flight:
            return
        self._refresh_in_flight = True
        try:
            await asyncio.gather(self._refresh_fleet(), self._refresh_activity())
        finally:
            self._refresh_in_flight = False

    async def _refresh_fleet(self) -> None:
        snapshot = self._snapshot
        generation = snapshot.begin_fleet(time.monotonic())
        try:
            read = await _read_fleet()
        except _CLIENT_ERROR_TYPES as exc:
            self._record_slice_error("fleet", generation, exc)
            return
        snapshot.apply_fleet(generation, read, time.monotonic())

    async def _refresh_activity(self) -> None:
        snapshot = self._snapshot
        generation = snapshot.begin_activity(time.monotonic())
        try:
            read = await _read_activity()
        except _CLIENT_ERROR_TYPES as exc:
            self._record_slice_error("activity", generation, exc)
            return
        event = newest_usable_event(read.events) if read.bus_reachable else None
        snapshot.apply_activity(generation, read, event, time.monotonic())

    def _record_slice_error(
        self, slice_name: str, generation: int, exc: BaseException
    ) -> None:
        message = _redacted_error(slice_name, exc)
        now = time.monotonic()
        snapshot = self._snapshot
        applied = (
            snapshot.fail_fleet(generation, message, now)
            if slice_name == "fleet"
            else snapshot.fail_activity(generation, message, now)
        )
        if applied:
            self._warn_once(message)

    def _warn_once(self, message: str) -> None:
        if message in self._warned_errors:
            return
        self._warned_errors.add(message)
        warn = getattr(self.host, "warn", None)
        if callable(warn):
            try:
                warn(message)
            except Exception:  # noqa: BLE001 - tui_handler: a warning sink must not break the session
                logger.debug("penny: host.warn failed", exc_info=True)

    async def on_conversation_changed(self, event: ConversationChanged) -> None:
        if event.conversation_id != self._conversation_id:
            self._conversation_id = event.conversation_id
            self._kit_session_id = None

    def _current_kit_session_id(self) -> str | None:
        """Resolve the conversation's Kit session id from wake history on demand."""
        conversation = getattr(self.host, "conversation", None)
        conversation_id = getattr(conversation, "conversation_id", None)
        if conversation_id != self._conversation_id:
            self._conversation_id = conversation_id
            self._kit_session_id = None
        if self._kit_session_id is None:
            messages = getattr(conversation, "messages", ()) or ()
            self._kit_session_id = _wake_session_id(messages)
        return self._kit_session_id

    def get_commands(self) -> list[Command]:
        if os.environ.get("PENNY_LAUNCH") != "1":
            return []
        return [
            Command(
                name="fleet",
                description="Show the latest Bodai ecosystem health snapshot",
                handler=self._show_fleet,
                live=True,
            ),
            Command(
                name="activity",
                description="Show recent non-hook Bodai activity",
                handler=self._show_activity,
                live=True,
            ),
            Command(
                name="recall",
                description="Recall work-scope Bodai-Kit memories (read-only)",
                handler=self._cmd_recall,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="recall-all",
                description=(
                    "Recall work-scope Kit memories and Session-Buddy evidence (read-only)"
                ),
                handler=self._cmd_recall_all,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="models",
                description="List Kit model registry entries (read-only; no credentials)",
                handler=self._cmd_models,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="stand",
                description="Show where things stand from Bodai-Kit (read-only)",
                handler=self._cmd_stand,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="noticed",
                description="Show recent Bodai-Kit notices (read-only)",
                handler=self._cmd_noticed,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="errors",
                description="Search Session-Buddy error history (read-only)",
                handler=self._cmd_errors,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="file",
                description="Search Session-Buddy for a file's history (read-only)",
                handler=self._cmd_file,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="convo",
                description="Search Session-Buddy conversations (read-only)",
                handler=self._cmd_convo,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="impact",
                description="Show Session-Buddy code-graph impact for a symbol (read-only)",
                handler=self._cmd_impact,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="continuity",
                description="Show read-only work loops, tasks, and reminders",
                handler=self._cmd_continuity,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="colors",
                description=(
                    "Show the current theme's 16 colour slots, or set one live "
                    "(/colors <slot|constant|role> <#rrggbb>)"
                ),
                handler=self._cmd_colors,
                complete=self._complete_colors,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="palette",
                description="Alias for /colors: show the current theme's 16 colour slots",
                handler=self._cmd_colors,
                complete=self._complete_colors,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
        ]

    async def on_session_start(self, event: SessionStart) -> None:
        console = self.host.console
        if not self._interactive():
            return
        directory = self.host.directory
        show_snapshot = _is_core_workspace(directory)
        self._start_refresh()
        health = asyncio.create_task(_startup_health()) if show_snapshot else None
        brief = asyncio.create_task(_continuity_brief())
        try:
            await _show_welcome(
                console,
                directory.name or "/",
                health,
                show_snapshot=show_snapshot,
                brief=brief,
            )
        finally:
            for task in (health, brief):
                if task is None:
                    continue
                if task.done():
                    if not task.cancelled():
                        task.exception()
                else:
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass

    def _complete_colors(self, args: list[str]) -> tuple[str, ...]:
        selectors = tuple(str(slot) for slot in range(16)) + tuple(
            name
            for constant, role, _use in _COLOR_SLOT_META.values()
            for name in (constant, role)
            if name
        )
        if not args:
            return ("list", "set", "reset", "save", "unsave", "pick", *selectors)
        verb = args[0].lower()
        if len(args) == 1 and verb in ("set", "reset", "unsave"):
            return selectors
        if verb == "pick" and len(args) <= 2:
            return ("--save", "--external", "--picker", *selectors)
        return ()

    async def _cmd_colors(self, args: list[str]) -> str:
        try:
            from pydantic_ai_pax.ui.rendering import theme
        except ImportError:
            return "Colors: the Pax theme module is unavailable."
        name = str(theme.name())
        palette = theme.current()
        if palette is None:
            return (
                "Colors: current theme is default; choose a palette with /theme "
                "(for example /theme penny)."
            )
        meta = _COLOR_SLOT_META if name in _PENNY_PALETTE_NAMES else None
        tokens = [arg for arg in args if arg.strip()]
        if tokens and tokens[0].lower() == "list":
            tokens = tokens[1:]
        if not tokens:
            return self._render_colors(name, palette, meta)
        verb = tokens[0].lower()
        if verb == "reset":
            return self._reset_colors(theme, name, palette, tokens[1:], meta)
        if verb == "save":
            if len(tokens) > 1:
                return _COLOR_USAGE
            return self._save_colors(name, palette)
        if verb == "unsave":
            return self._unsave_colors(name, palette, tokens[1:], meta)
        if verb == "pick":
            return await self._pick_colors(theme, name, palette, tokens[1:], meta)
        if verb == "set":
            tokens = tokens[1:]
        if len(tokens) != 2:
            return _COLOR_USAGE
        return self._set_colors(theme, name, palette, tokens[0], tokens[1], meta)

    def _render_colors(
        self, name: str, palette: Any, meta: Mapping[int, tuple[str, str, str]] | None
    ) -> str:
        console = getattr(self.host, "console", None)
        if not getattr(console, "is_terminal", False):
            return _colors_plain(name, palette, meta)
        _print_colors(console, name, palette, meta)
        return ""

    def _set_colors(
        self,
        theme: Any,
        name: str,
        palette: Any,
        selector: str,
        value: str,
        meta: Mapping[int, tuple[str, str, str]] | None,
    ) -> str:
        match = _COLOR_HEX_RE.match(value.strip())
        if match is None:
            return f"Colors: {value!r} is not a hex colour (#RRGGBB)."
        hexv = f"#{match.group(1).upper()}"
        slot = _resolve_color_slot(selector, tuple(palette.ansi), meta)
        if slot is None:
            return (
                f"Colors: unknown slot, constant or role {selector!r}.\n{_COLOR_USAGE}"
            )
        ansi = list(palette.ansi)
        old = ansi[slot]
        if old.upper() == hexv:
            return f"Colors: {_color_slot_label(slot, meta)} is already {hexv}."
        self._color_baselines.setdefault(name, tuple(palette.ansi))
        ansi[slot] = hexv
        palette.ansi = tuple(ansi)
        _apply_live_palette(theme, name, self.host)
        label = _color_slot_label(slot, meta)
        return (
            f"Colors: {label} {old} → {hexv} "
            "(live this session; /colors reset restores)."
        )

    def _reset_colors(
        self,
        theme: Any,
        name: str,
        palette: Any,
        args: list[str],
        meta: Mapping[int, tuple[str, str, str]] | None,
    ) -> str:
        if len(args) > 1:
            return _COLOR_USAGE
        baseline = self._color_baselines.get(name)
        if baseline is None:
            return "Colors: no live colour changes to reset."
        ansi = list(palette.ansi)
        if args:
            slot = _resolve_color_slot(args[0], tuple(palette.ansi), meta)
            if slot is None:
                return f"Colors: unknown slot, constant or role {args[0]!r}."
            ansi[slot] = baseline[slot]
            message = (
                f"Colors: restored {_color_slot_label(slot, meta)} to {baseline[slot]}."
            )
        else:
            ansi = list(baseline)
            message = "Colors: restored all 16 slots to the session baseline."
        palette.ansi = tuple(ansi)
        _apply_live_palette(theme, name, self.host)
        return message

    def _save_colors(self, name: str, palette: Any) -> str:
        baseline = self._color_baselines.get(name)
        if baseline is None:
            return "Colors: no live colour changes to save."
        changed = {
            str(slot): ansi
            for slot, (ansi, base) in enumerate(
                zip(palette.ansi, baseline, strict=True)
            )
            if ansi != base
        }
        if not changed:
            return "Colors: no live colour changes to save."
        key = _color_override_key(name)
        try:
            overrides = _read_color_overrides()
            overrides.setdefault(key, {}).update(changed)
            _write_color_overrides(overrides)
        except OSError as exc:
            return f"Colors: could not save overrides ({type(exc).__name__})."
        return (
            f"Colors: saved {len(changed)} slot override(s) for {key} "
            f"to {_COLOR_OVERRIDES_PATH}."
        )

    def _unsave_colors(
        self,
        name: str,
        palette: Any,
        args: list[str],
        meta: Mapping[int, tuple[str, str, str]] | None,
    ) -> str:
        if len(args) > 1:
            return _COLOR_USAGE
        key = _color_override_key(name)
        overrides = _read_color_overrides()
        saved = overrides.get(key, {})
        if not saved:
            return f"Colors: no saved overrides for {key}."
        if args:
            slot = _resolve_color_slot(args[0], tuple(palette.ansi), meta)
            if slot is None:
                return f"Colors: unknown slot, constant or role {args[0]!r}."
            if str(slot) not in saved:
                return f"Colors: no saved override for {_color_slot_label(slot, meta)}."
            del saved[str(slot)]
            message = (
                f"Colors: removed saved override for {_color_slot_label(slot, meta)} "
                f"({key}); takes effect next launch."
            )
        else:
            saved = {}
            message = (
                f"Colors: removed all saved overrides for {key}; "
                "takes effect next launch."
            )
        if saved:
            overrides[key] = saved
        else:
            overrides.pop(key, None)
        try:
            _write_color_overrides(overrides)
        except OSError as exc:
            return f"Colors: could not save overrides ({type(exc).__name__})."
        return message

    async def _pick_colors(
        self,
        theme: Any,
        name: str,
        palette: Any,
        args: list[str],
        meta: Mapping[int, tuple[str, str, str]] | None,
    ) -> str:
        parsed = _parse_pick_args(args)
        if parsed is None:
            return _COLOR_USAGE
        selector, save, external = parsed
        console = getattr(self.host, "console", None)
        if not getattr(console, "is_terminal", False):
            return (
                "Colors: picker needs a terminal; "
                "use /colors <slot|constant|role> <#rrggbb>."
            )
        if selector is None:
            try:
                slot = await self._choose_color_slot(palette, meta)
            except ImportError:
                return (
                    "Colors: interactive picker unavailable (Termflow menus missing)."
                )
            if slot is None:
                return "Colors: picker cancelled."
        else:
            slot = _resolve_color_slot(selector, tuple(palette.ansi), meta)
            if slot is None:
                return f"Colors: unknown slot, constant or role {selector!r}."
        if external is not None:
            command = _external_picker_command(external)
            if command is None:
                return f"Colors: external picker not found: {external!r}."
            try:
                chosen = await _run_external_picker(command)
            except OSError as exc:
                return f"Colors: external picker failed ({type(exc).__name__})."
            if chosen is None:
                return "Colors: external picker cancelled or returned no colour."
        else:
            try:
                builder = _build_color_picker_menu(
                    palette.ansi[slot],
                    title=f"Colour picker · {_color_slot_label(slot, meta)}",
                )
                result = await _run_picker_menu(builder)
            except ImportError:
                return (
                    "Colors: interactive picker unavailable (Termflow menus missing)."
                )
            if result.cancelled or result.item is None:
                return "Colors: picker cancelled."
            chosen = str(result.item.value)
        message = self._set_colors(theme, name, palette, str(slot), chosen, meta)
        if save:
            return f"{message}\n{self._save_colors(name, palette)}"
        return message

    async def _choose_color_slot(
        self,
        palette: Any,
        meta: Mapping[int, tuple[str, str, str]] | None,
    ) -> int | None:
        builder = _build_slot_picker_menu(tuple(palette.ansi), meta)
        result = await _run_picker_menu(builder)
        if result.cancelled or result.item is None:
            return None
        return int(result.item.value)

    async def _show_fleet(self, args: list[str]) -> str:
        if args:
            return "Usage: /fleet"
        try:
            read = await _read_fleet()
        except _CLIENT_ERROR_TYPES as exc:
            generation = self._snapshot.begin_fleet(time.monotonic())
            self._record_slice_error("fleet", generation, exc)
            return f"Fleet: snapshot unavailable ({type(exc).__name__})."
        generation = self._snapshot.begin_fleet(time.monotonic())
        self._snapshot.apply_fleet(generation, read, time.monotonic())
        if not read.services and not read.configured_services:
            return "Fleet: Mahavishnu returned no service health data."
        rows = fleet_rows(read)
        label_width = max((cell_len(label) for label, _display in rows), default=0)
        note = ""
        if read.errors or not read.complete:
            if read.errors:
                note = f"Incomplete snapshot: {len(read.errors)} section error(s)."
            else:
                note = "Incomplete snapshot: the fleet report was incomplete."
        console = getattr(self.host, "console", None)
        if not getattr(console, "is_terminal", False):
            lines = ["Bodai ecosystem · fleet health"]
            lines.extend(
                f"{label}{' ' * (label_width - cell_len(label))}  {display}"
                for label, display in rows
            )
            if note:
                lines.append(note)
            return "\n".join(lines)
        body: list[Text] = []
        for label, display in rows:
            line = Text(no_wrap=True)
            line.append(f"{label}{' ' * (label_width - cell_len(label))}  ")
            colour = _FLEET_COLOURS.get(display, "unknown")
            line.append(display, style=STYLES.get(colour, "dim"))
            body.append(line)
        if note:
            body.append(Text(note, style="dim"))
        console.print(
            Panel(
                Group(*body),
                title=Text("Bodai ecosystem · fleet health", style="bold"),
                title_align="left",
                box=box.ROUNDED,
                border_style=ACCENT,
            )
        )
        return ""

    async def _show_activity(self, args: list[str]) -> str:
        if args:
            return "Usage: /activity"
        try:
            read = await _read_activity()
        except _CLIENT_ERROR_TYPES as exc:
            generation = self._snapshot.begin_activity(time.monotonic())
            self._record_slice_error("activity", generation, exc)
            if _client_auth() is None:
                return (
                    "Activity unavailable: configuration error — set "
                    "MAHAVISHNU_OPERATOR_CREDENTIAL and run the server in "
                    f"verified identity mode ({type(exc).__name__})."
                )
            return (
                "Activity unavailable: configuration or client error "
                f"({type(exc).__name__})."
            )
        generation = self._snapshot.begin_activity(time.monotonic())
        event = newest_usable_event(read.events) if read.bus_reachable else None
        self._snapshot.apply_activity(generation, read, event, time.monotonic())
        if not read.bus_reachable:
            return "Activity: event bus unavailable."
        rows = activity_rows(read)
        if not rows:
            if read.scanned == 0:
                return "Activity: no recent events."
            if read.truncated:
                return "Activity: no recent non-hook events (scanned window truncated)."
            return "Activity: no recent non-hook events."
        lines = activity_text_lines(rows)
        console = getattr(self.host, "console", None)
        if not getattr(console, "is_terminal", False):
            return "\n".join(["Bodai ecosystem · recent activity", *lines])
        body = [Text(line, no_wrap=True) for line in lines]
        console.print(
            Panel(
                Group(*body),
                title=Text("Bodai ecosystem · recent activity", style="bold"),
                title_align="left",
                box=box.ROUNDED,
                border_style=ACCENT,
            )
        )
        return ""

    def _project(self) -> str | None:
        directory = getattr(self.host, "directory", None)
        return _project_name(directory) if isinstance(directory, Path) else None

    async def _cmd_recall(self, args: list[str]) -> str:
        # req: REQ-CONT-002
        query = " ".join(args).strip()
        if not query:
            return "Usage: /recall <query>"
        session_id = self._current_kit_session_id()
        try:
            data = await _kit_get(
                "/memories/search",
                {"query": query, "limit": 5},
                session_id=session_id,
            )
        except ContinuityReadError as exc:
            return f"Kit · recall unavailable ({exc.reason})."
        return _format_recall(data, query)

    async def _cmd_recall_all(self, args: list[str]) -> str:
        # req: REQ-CONTRECALL-001 REQ-CONTRECALL-002
        query = " ".join(args).strip()
        if not query:
            return "Usage: /recall-all <query>"
        sb_args: dict[str, object] = {"query": query, "limit": 5}
        project = self._project()
        if project:
            sb_args["project"] = project
        session_id = self._current_kit_session_id()
        kit_result, sb_result = await asyncio.gather(
            _kit_get(
                "/memories/search",
                {"query": query, "limit": 5},
                session_id=session_id,
            ),
            _sb_call("session_buddy_search_conversations", sb_args),
            return_exceptions=True,
        )
        lines: list[str] = []
        if isinstance(kit_result, ContinuityReadError):
            lines.append(f"Kit · recall unavailable ({kit_result.reason}).")
        elif isinstance(kit_result, BaseException):
            lines.append("Kit · recall unavailable.")
        else:
            lines.append(_format_recall(kit_result, query))
        if isinstance(sb_result, ContinuityReadError):
            lines.append(
                f"Session-Buddy · conversations unavailable ({sb_result.reason})."
            )
        elif isinstance(sb_result, BaseException):
            lines.append("Session-Buddy · conversations unavailable.")
        else:
            lines.append("Session-Buddy · conversations")
            lines.append(_result_text(sb_result) or "No result.")
        return "\n".join(lines)

    async def _cmd_models(self, args: list[str]) -> str:
        # req: REQ-CONTMODEL-001 REQ-CONTMODEL-002
        if args:
            return "Usage: /models"
        try:
            data = await _kit_get("/models")
        except ContinuityReadError as exc:
            return f"Kit · models unavailable ({exc.reason})."
        return _format_models(data)

    async def _cmd_stand(self, args: list[str]) -> str:
        # req: REQ-CONT-002
        if args:
            return "Usage: /stand"
        session_id = self._current_kit_session_id()
        params: dict[str, object] = {"scope": "work"}
        if session_id:
            params["session_id"] = session_id
        try:
            data = await _kit_get(
                "/presence/stand",
                params,
                session_id=session_id,
            )
        except ContinuityReadError as exc:
            return f"Kit · stand unavailable ({exc.reason})."
        return _format_stand(data)

    async def _cmd_noticed(self, args: list[str]) -> str:
        # req: REQ-CONT-002
        limit = 5
        if args:
            if len(args) != 1 or not args[0].isdigit():
                return "Usage: /noticed [1-10]"
            limit = max(1, min(10, int(args[0])))
        try:
            data = await _kit_get("/noticed", {"limit": limit, "personal": False})
        except ContinuityReadError as exc:
            return f"Kit · noticed unavailable ({exc.reason})."
        return _format_noticed(data)

    async def _cmd_errors(self, args: list[str]) -> str:
        # req: REQ-CONT-003
        query = " ".join(args).strip()
        if not query:
            return "Usage: /errors <query>"
        call_args: dict[str, object] = {"query": query, "limit": 5}
        project = self._project()
        if project:
            call_args["project"] = project
        try:
            value = await _sb_call("session_buddy_search_errors", call_args)
        except ContinuityReadError as exc:
            return f"Session-Buddy · errors unavailable ({exc.reason})."
        return "Session-Buddy · error history\n" + (_result_text(value) or "No result.")

    async def _cmd_file(self, args: list[str]) -> str:
        # req: REQ-CONT-003
        file_path = " ".join(args).strip()
        if not file_path:
            return "Usage: /file <path>"
        call_args: dict[str, object] = {"file_path": file_path, "limit": 5}
        project = self._project()
        if project:
            call_args["project"] = project
        try:
            value = await _sb_call("session_buddy_search_by_file", call_args)
        except ContinuityReadError as exc:
            return f"Session-Buddy · file unavailable ({exc.reason})."
        return "Session-Buddy · conversations about file\n" + (
            _result_text(value) or "No result."
        )

    async def _cmd_convo(self, args: list[str]) -> str:
        # req: REQ-CONT-003
        query = " ".join(args).strip()
        if not query:
            return "Usage: /convo <query>"
        call_args: dict[str, object] = {"query": query, "limit": 5}
        project = self._project()
        if project:
            call_args["project"] = project
        try:
            value = await _sb_call("session_buddy_search_conversations", call_args)
        except ContinuityReadError as exc:
            return f"Session-Buddy · convo unavailable ({exc.reason})."
        return "Session-Buddy · conversations\n" + (_result_text(value) or "No result.")

    async def _cmd_impact(self, args: list[str]) -> str:
        # req: REQ-CONT-003
        symbol = " ".join(args).strip()
        if not symbol:
            return "Usage: /impact <symbol>"
        try:
            value = await _sb_call(
                "session_buddy_code_impact_analysis", {"symbol_name": symbol}
            )
        except ContinuityReadError as exc:
            return f"Session-Buddy · impact unavailable ({exc.reason})."
        return _format_impact(value, symbol)

    async def _cmd_continuity(self, args: list[str]) -> str:
        # req: REQ-CONT-005
        if args:
            return "Usage: /continuity"
        session_id = self._current_kit_session_id()
        kit_result, tasks_result, reminders_result = await asyncio.gather(
            _kit_get(
                "/open-loops/",
                {"state": "open,doing", "limit": 8},
                session_id=session_id,
            ),
            _sb_call(
                "session_buddy_tasks_list",
                {"status": "open", "include_legacy": False, "k": 5},
            ),
            _sb_call("session_buddy_list_due_reminders", {}),
            return_exceptions=True,
        )
        lines = ["Continuity (read-only)"]
        if isinstance(kit_result, ContinuityReadError):
            lines.append(f"Kit · open loops unavailable ({kit_result.reason}).")
        elif isinstance(kit_result, BaseException):
            lines.append("Kit · open loops unavailable.")
        else:
            lines.append(_format_kit_loops(kit_result))
        if isinstance(tasks_result, ContinuityReadError):
            lines.append(f"Session-Buddy · tasks unavailable ({tasks_result.reason}).")
        elif isinstance(tasks_result, BaseException):
            lines.append("Session-Buddy · tasks unavailable.")
        else:
            lines.append(_format_sb_tasks(tasks_result))
        if isinstance(reminders_result, ContinuityReadError):
            lines.append(
                f"Session-Buddy · reminders unavailable ({reminders_result.reason})."
            )
        elif isinstance(reminders_result, BaseException):
            lines.append("Session-Buddy · reminders unavailable.")
        else:
            lines.append(_format_sb_reminders(reminders_result))
        return "\n".join(lines)
