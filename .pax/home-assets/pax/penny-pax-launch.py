"""Run installed Pax as Penny Pax, with its wordmark, colours, and ASCII startup splash."""

# Implements: REQ-PAXATTR-001, REQ-PAXATTR-003, REQ-PAXATTR-004

from __future__ import annotations

import base64
from dataclasses import replace
import hashlib
import importlib
from importlib.abc import MetaPathFinder
from importlib.machinery import PathFinder, SourceFileLoader
import json
import marshal
import math
import os
from pathlib import Path
import random
import re
import shlex
import sys
from textwrap import indent
import threading
import time
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from importlib.machinery import ModuleSpec
    from types import ModuleType
    from typing import Any

WELCOME_MODULE = "pydantic_ai_pax.ui.rendering.welcome"
APP_MODULE = "pydantic_ai_pax.app"
THEME_MODULE = "pydantic_ai_pax.ui.rendering.theme"
THEME_NAMES_MODULE = "pydantic_ai_pax.config.theme_names"
TOOL_OUTPUT_MODULE = "pydantic_ai_pax.ui.rendering.tool_output"
COMPACT_TRANSCRIPT_MODULE = "pydantic_ai_pax.ui.rendering.compact_transcript"
COMMAND_SYNTAX_MODULE = "pydantic_ai_pax.ui.rendering.command_syntax"
EXPLORED_GROUP_MODULE = "pydantic_ai_pax.ui.rendering.explored_group"
RENDERING_MODULE = "pydantic_ai_pax.ui.rendering.rendering"
LIVE_PROMPT_MODULE = "pydantic_ai_pax.ui.prompt.live_prompt"
CONTROL_HINTS_MODULE = "pydantic_ai_pax.ui.control_hints"
PROMPT_SURFACE_MODULE = "pydantic_ai_pax.ui.prompt.prompt_surface"
TASKS_MODULE = "pydantic_ai_pax.runtime.tasks"
TASK_VIEW_MODULE = "pydantic_ai_pax.ui.menus.task_view"
TASK_REPORTS_MODULE = "pydantic_ai_pax.ui.rendering.task_reports"
SESSION_RUNTIME_MODULE = "pydantic_ai_pax.runtime.session_runtime"
TERMINAL_STATUS_MODULE = "pydantic_ai_pax.builtin_plugins.terminal_status"
SANDBOX_CALLS_MODULE = "pydantic_ai_pax.runtime.sandbox_calls"
STATUS_MODULE = "pydantic_ai_pax.ui.rendering.status"
SPLASH_MODULE = "pydantic_ai_pax.ui.rendering.splash"
INSTALL_MODULE = "pydantic_ai_pax.cli.install"
DIFF_EVENTS_MODULE = "pydantic_ai_harness.file_system._events"
DIFF_CHANGES_MODULE = "pydantic_ai_harness.file_system._changes"
DIFF_TOOLSET_MODULE = "pydantic_ai_harness.file_system._toolset"
SELF_UPDATE_MODULE = "pydantic_ai_pax.cli.self_update"
SPLASH_FRAMES = (
    Path.home() / ".config" / "pydantic-ai-pax" / "penny-splash" / "frames.json"
)
SPLASH_GIF = Path.home() / ".config" / "pydantic-ai-pax" / "penny-splash" / "splash.gif"
SPLASH_KITTY = (
    Path.home() / ".config" / "pydantic-ai-pax" / "penny-splash" / "splash-kitty.json"
)
COLOR_OVERRIDES_PATH = Path.home() / ".config" / "pydantic-ai-pax" / "penny-colors.json"
"""Persisted `/colors save` slot overrides; `penny-rrt` shares the `penny` key."""
_OVERRIDE_HEX_RE = re.compile(r"\A#[0-9A-Fa-f]{6}\Z")
ITERM_IMAGE_CHUNK = 512 * 1024
ITERM_GIF_DECODE_PER_FRAME = 0.05
"""Seconds budgeted per frame for iTerm2's sandboxed animated-GIF decoder.

Conservative for the 400x224 GIF (~25 ms/frame measured at 400px wide) so a busy
CPU still lets the clip finish before the hold expires.
"""
ITERM_GIF_DECODE_BASE = 0.5
"""Extra seconds for transferring and registering the GIF before its animation clock starts."""
GIF_ONE_SHOT_FINAL_DELAY = 0xFFFF
"""Last-frame delay, in centiseconds (655.35s), so the one-shot splash GIF holds its final frame."""
KITTY_IMAGE_ID = 0x50454E4E
KITTY_CHUNK = 4096
UPDATE_PYTHON = "3.15"
PRELOAD_MODULES = (
    "pydantic_ai.models.openai",
    "pydantic_ai.mcp",
    "pydantic_ai_pax.mcp.client",
    "fastmcp",
    "pydantic_ai_harness.google_workspace",
)
"""Heavy SDKs that enabled plugins import while Pax loads them after the splash.

Pax's own `warm_imports` thread loads these only once the prompt is ready, but plugin
loading runs before it: `minimax` imports the OpenAI SDK, `google_workspace` imports
`pydantic_ai.mcp`, and `logfire_mcp` imports FastMCP. Importing them while the splash
is up moves that work inside the splash's hold instead of after it stops.
"""
_preload_thread: threading.Thread | None = None
_preload_lock = threading.Lock()

# Diff limits, raised from Pax's defaults (8192 event chars, 32768 source chars, 65536
# line pairs) so edits to normal-sized files show their diff instead of "Diff truncated."
# Override each with PENNY_DIFF_EVENT_CHARS, PENNY_DIFF_SOURCE_CHARS, and
# PENNY_DIFF_LINE_PAIRS; sources default to four times the event limit.
DEFAULT_DIFF_EVENT_CHARS = 65_536
DEFAULT_DIFF_LINE_PAIRS = 2_000_000

# Penny's colours: a bright vivid blue accent, bold cyan for information, purple while the
# model thinks, vivid green for success, bold yellow for warnings, vivid red for errors,
# and a warm grey for the quiet chrome around them.
#
# Every role keeps an ANSI slot and a 16-colour code, so a terminal without 24-bit colour still
# tells the roles apart; the light-terminal shades are darkened to stay at or above WCAG AA's
# 4.5:1 on white.
PENNY_ROLES: dict[str, tuple[str, str, int, str, int, bool]] = {
    # base constant: (role constant, hex, 16-colour code, light hex, light 256 index, bold)
    "LITHIUM": ("ACCENT", "#6B93FF", 94, "#2C5BD6", 26, True),
    "AI_CYAN": ("INFO", "#22D3EE", 96, "#147F8F", 30, True),
    "PURPLE": ("THINKING", "#9B77FF", 35, "#5F5FAF", 61, False),
    "AQUA": ("SUCCESS", "#2CF54A", 92, "#0D7A2B", 22, False),
    "AI_YELLOW": ("WARNING", "#D9C152", 93, "#786A12", 95, True),
    "CALCIUM": ("ERROR", "#FF2424", 91, "#C41B1B", 160, False),
    "GREY": ("MUTED", "#9A9086", 90, "#6B635A", 242, False),
    "SUGAR": ("", "#C9D6E2", 97, "#6F767C", 243, False),
}

SHELL_VIOLET = "#A06BFF"
LIGHT_VIOLET = "#6D3FD1"
EDIT_ORANGE = "#FF9E2E"
LIGHT_EDIT_ORANGE = "#9A5310"
RUN_CODE_BLUE = "#3B66FF"
DIFF_ADDITION = "#1D7A3A"
DIFF_DELETION = "#9B2640"

PENNY_PALETTE = "penny"
"""Theme name of the Penny palette offered beside Termflow's bundled palettes."""
PENNY_RRT_PALETTE = "penny-rrt"
"""Second Penny palette name: same chrome, with Pygments `rrt`-hue code highlighting."""
PENNY_THEMES = (PENNY_PALETTE, PENNY_RRT_PALETTE)
"""Palette names that render Penny's chrome: the parity and `_readable` checks cover both."""
PENNY_PALETTE_BG = "#000000"
PENNY_PALETTE_FG = "#BBBBBB"
"""The palette's default background and foreground, matching the terminal's classic default profile."""
PENNY_PALETTE_ANSI = (
    "#36182D",  # 0  dark purple
    "#FF2424",  # 1  ERROR (CALCIUM)      — syntax: variables, constants, errors
    "#2CF54A",  # 2  SUCCESS (AQUA)       — syntax: function and class names, insertions
    "#D9C152",  # 3  WARNING (AI_YELLOW)  — syntax: strings
    "#22D3EE",  # 4  INFO (AI_CYAN)       — syntax: keywords, numbers
    "#A06BFF",  # 5  SHELL_VIOLET         — syntax: word operators, decorators, subheadings
    "#9B77FF",  # 6  THINKING (PURPLE)    — syntax: types, builtins, attributes, namespaces
    "#C9D6E2",  # 7  SUGAR
    "#9A9086",  # 8  MUTED (GREY)
    "#FF5555",  # 9  bright red           — syntax: deletions, generic errors
    "#49353F",  # 10 ELEMENT_PURPLE
    "#FFB347",  # 11 AMBER (SHELL)
    "#6B93FF",  # 12 ACCENT (LITHIUM)     — syntax: tags
    "#FF9E2E",  # 13 EDIT_ORANGE
    "#3B66FF",  # 14 RUN_CODE_BLUE        — the code tool's bold blue accent
    "#F0E0FD",  # 15 light purple
)
"""Penny's 16 ANSI slots, so `/theme penny` resolves every role to the colour it already has.

The slots also serve Pax's syntax map (`ANSI_LIGHT` resolves through the palette): keywords take slot 4
(INFO), types/builtins slot 6 (THINKING), function and class names slot 2 (SUCCESS), strings slot 3
(WARNING), numbers slot 4, variables/constants slot 1 (ERROR), word operators and decorators slot 5
(SHELL_VIOLET) and tags slot 12 (ACCENT).
"""

TOOL_ACCENTS: dict[str, str] = {
    "read_file": "SUCCESS",
    "file_info": "SUCCESS",
    "list_directory": "SUCCESS",
    "list_files": "SUCCESS",
    "find_files": "SUCCESS",
    "search_files": "SUCCESS",
    "grep": "SUCCESS",
    "edit_file": EDIT_ORANGE,
    "write_file": EDIT_ORANGE,
    "run_code": f"bold {RUN_CODE_BLUE}",
    "shell": SHELL_VIOLET,
    "start_command": SHELL_VIOLET,
    "check_command": SHELL_VIOLET,
    "stop_command": SHELL_VIOLET,
    "read_pax_docs": "THINKING",
    "search_pax_docs": "THINKING",
    "load_capability": "THINKING",
}
"""Tool-name accents: a theme role name or a hex colour; other tools keep `ACCENT`."""

# Per-task accents (docs/plans/2026-12-29-pax-task-row-attribution.md).
# Three free hue bands (lime 78-111deg, teal-green 141-174deg, pink 287-329deg) x four hues with
# alternating lightness: >= 12deg from the nearest role hue, 5.0/7.6:1 on black and >= 4.9:1 on
# white, and dimmer than SUCCESS/THINKING/WARNING. Indexed by the task's 8-char id (blake2b).
TASK_ACCENTS: tuple[str, ...] = (
    "#678621",
    "#6EAC2B",
    "#468B23",
    "#40B22C",
    "#238D49",
    "#2CB173",
    "#238B6E",
    "#2BADA0",
    "#BB46DC",
    "#E36EE2",
    "#D832AF",
    "#E578B0",
)
"""Twelve task accents for dark backgrounds (truecolour only)."""
TASK_ACCENTS_LIGHT: tuple[str, ...] = (
    "#5D791C",
    "#4E7C1D",
    "#3D7D1D",
    "#2D801E",
    "#1E8040",
    "#1E7F51",
    "#1D7D62",
    "#1D7D73",
    "#AE34CF",
    "#BC2CBA",
    "#C32E9D",
    "#CA2F7F",
)
"""The same twelve task accents, darkened for light backgrounds."""


def _skip_wordmark(_console: object) -> None:
    """Leave Pax's version and welcome hints to the original renderer."""


def _hide_wordmark(module: ModuleType) -> None:
    """Drop Pax's own wordmark, so Penny's panel is the only banner."""
    namespace = vars(module)
    if callable(namespace.get("print_banner")):
        namespace["print_banner"] = _skip_wordmark


WELCOME_HINT = (
    "/new starts a session; /resume restores one; /input sets up keys; /exit quits. "
    "Esc or Ctrl+C interrupts a turn."
)
WELCOME_COMMANDS = ("/new", "/resume", "/input", "/exit")


def _welcome_hint(theme: ModuleType) -> Any:
    """The welcome hint line with its slash commands painted like `shell`."""
    from rich.text import Text

    muted = theme.color(theme.MUTED)
    command = theme.color(SHELL_VIOLET)
    text = Text()
    position = 0
    for word in WELCOME_COMMANDS:
        start = WELCOME_HINT.find(word, position)
        if start < 0:
            continue
        if start > position:
            text.append(WELCOME_HINT[position:start], style=muted)
        text.append(word, style=command)
        position = start + len(word)
    text.append(WELCOME_HINT[position:], style=muted)
    return text


def _patch_welcome(module: ModuleType) -> None:
    """Drop Pax's own wordmark and colour the welcome hint's slash commands."""
    _hide_wordmark(module)
    namespace = vars(module)
    original = namespace.get("print_welcome")
    if not callable(original):
        return
    theme = module.theme

    def print_welcome(project: Any, console: Any, *, worktree: Any = None) -> None:
        original_print = console.print

        def print(*args: Any, **kwargs: Any) -> Any:
            if len(args) == 1 and args[0] == WELCOME_HINT:
                args = (_welcome_hint(theme),)
                kwargs = {**kwargs, "style": None}
            return original_print(*args, **kwargs)

        console.print = print
        try:
            original(project, console, worktree=worktree)
        finally:
            console.print = original_print

    namespace["print_welcome"] = print_welcome


def _patch_plugin_report(module: ModuleType) -> None:
    """Leave a blank line after the startup plugin lines, setting the first prompt off from them."""
    own = getattr(module, "_report_own_plugins", None)
    project = getattr(module, "_report_project_plugins", None)
    if not callable(own):
        return
    after_project = [False]

    def report(function: Callable[[Any, Any], None], loader: Any, console: Any) -> bool:
        printed = False
        original = console.print

        def print(*args: Any, **kwargs: Any) -> Any:
            nonlocal printed
            printed = True
            return original(*args, **kwargs)

        console.print = print
        try:
            function(loader, console)
        finally:
            console.print = original
        return printed

    def report_own(loader: Any, console: Any) -> None:
        spacer = after_project[0]
        after_project[0] = False
        if report(own, loader, console) or spacer:
            console.print()

    if callable(project):

        def report_project(loader: Any, console: Any) -> None:
            after_project[0] = report(project, loader, console)

        module._report_project_plugins = report_project

    module._report_own_plugins = report_own


def _load_palette_overrides() -> dict[str, dict[int, str]]:
    """Read persisted `/colors save` overrides, ignoring missing or invalid files."""
    try:
        data = json.loads(COLOR_OVERRIDES_PATH.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    overrides: dict[str, dict[int, str]] = {}
    for name, slots in data.items():
        if not isinstance(name, str) or not isinstance(slots, dict):
            continue
        clean: dict[int, str] = {}
        for slot_key, value in slots.items():
            if not isinstance(value, str) or not _OVERRIDE_HEX_RE.match(value.strip()):
                continue
            try:
                slot = int(str(slot_key))
            except ValueError:
                continue
            if 0 <= slot < 16:
                clean[slot] = value.strip().upper()
        if clean:
            overrides[name] = clean
    return overrides


def _apply_palette_overrides(palettes: dict[str, Any]) -> None:
    """Apply persisted `/colors save` overrides to registered Termflow palettes."""
    for name, slots in _load_palette_overrides().items():
        targets = PENNY_THEMES if name == "penny" else (name,)
        for target in targets:
            palette = palettes.get(target)
            if palette is None:
                continue
            ansi = list(palette.ansi)
            for slot, value in slots.items():
                ansi[slot] = value
            palette.ansi = tuple(ansi)


def _register_penny_palette(module: ModuleType | None = None) -> None:
    """Add the `penny` palettes to Termflow's registry, before Pax validates `display.theme`.

    Patched onto `pydantic_ai_pax.config.theme_names`; its `names()` reads `termflow.themes.PALETTES`
    when it runs, so `/theme penny`, `/theme penny-rrt` and a saved `display.theme` all resolve.
    """
    from termflow.themes import PALETTES, TerminalPalette

    for name in PENNY_THEMES:
        if name in PALETTES:
            continue
        PALETTES[name] = TerminalPalette(
            name=name,
            bg=PENNY_PALETTE_BG,
            fg=PENNY_PALETTE_FG,
            ansi=PENNY_PALETTE_ANSI,
        )
    _apply_palette_overrides(PALETTES)


def _penny_prompt_background(theme: ModuleType) -> str | None:
    """The default theme's prompt tint, so `penny` echoes user messages in the same shade."""
    if not theme.truecolor():
        return None
    background = theme.reported_background() or PENNY_PALETTE_BG
    if theme._is_light_colour(background):
        return _blend(background, "#000000", 0.04)
    return _blend(background, "#FFFFFF", 0.12)


_PENNY_RRT_SYNTAX_THEME: Any = None
"""Built on first use by `_penny_rrt_syntax_theme`."""


def _penny_rrt_syntax_theme() -> Any:
    """Rich syntax theme for `penny-rrt`: Pygments `rrt` hues, with Penny fills for rrt's gaps.

    `rrt` styles about a dozen tokens and leaves classes, builtins, decorators and
    attributes at its plain grey; the fills give those Penny's role colours so Python stays
    readable. `rrt`'s red keywords, yellow functions, green comments, sky-blue strings,
    magenta numbers, violet types and aquamarine constants/tags are kept as they are;
    default text is Penny's foreground rather than `rrt`'s lighter grey.
    """
    global _PENNY_RRT_SYNTAX_THEME
    if _PENNY_RRT_SYNTAX_THEME is None:
        from pygments.style import Style as PygmentsStyle
        from pygments.token import (
            Comment,
            Error,
            Generic,
            Keyword,
            Literal,
            Name,
            Operator,
            Token,
        )
        from rich.syntax import PygmentsSyntaxTheme

        class PennyRrtStyle(PygmentsStyle):
            background_color = PENNY_PALETTE_BG
            styles: ClassVar[dict[Any, str]] = {
                Token: PENNY_PALETTE_FG,
                Comment: "#00FF00",
                Comment.Preproc: "#E5E5E5",
                Keyword: "#FF0000",
                Keyword.Type: "#EE82EE",
                Operator.Word: "#FF0000",
                Name.Builtin: "#9B77FF",
                Name.Function: "#FFFF00",
                Name.Class: "#2CF54A",
                Name.Namespace: "#9B77FF",
                Name.Exception: "#9B77FF",
                Name.Decorator: "bold #A06BFF",
                Name.Variable: "#EEDD82",
                Name.Constant: "#7FFFD4",
                Name.Attribute: "#9B77FF",
                Name.Tag: "#7FFFD4",
                Name.Entity: "#EEDD82",
                Literal.String: "#87CEEB",
                Literal.Number: "#FF00FF",
                Generic.Deleted: "#FF5555",
                Generic.Inserted: "#2CF54A",
                Generic.Heading: "bold #FFFF00",
                Generic.Subheading: "bold #FFFF00",
                Generic.Strong: "bold #FFFFFF",
                Generic.Emph: "italic #FFFFFF",
                Generic.Error: "#FF5555",
                Generic.Prompt: "bold #BBBBBB",
                Error: "underline #FF2424",
            }

        _PENNY_RRT_SYNTAX_THEME = PygmentsSyntaxTheme(PennyRrtStyle)
    return _PENNY_RRT_SYNTAX_THEME


def _recolour_theme(module: ModuleType) -> None:
    """Give Pax's roles Penny's colours, keeping the slots and light shades consistent."""
    namespace = vars(module)
    present = {
        constant: namespace[constant]
        for constant in PENNY_ROLES
        if isinstance(namespace.get(constant), str)
    }
    swap = {old: PENNY_ROLES[constant] for constant, old in present.items()}

    if "_SLOTS" in namespace:
        namespace["_SLOTS"] = {
            (swap[colour][1] if colour in swap else colour): slot
            for colour, slot in namespace["_SLOTS"].items()
        }
        # Each Penny colour gets its own slot (matching PENNY_PALETTE_ANSI) so a palette such as
        # `penny` resolves every role to its own colour instead of collapsing pairs onto one slot.
        namespace["_SLOTS"][PENNY_ROLES["AI_CYAN"][1]] = 4
        namespace["_SLOTS"][PENNY_ROLES["AQUA"][1]] = 2
        namespace["_SLOTS"][RUN_CODE_BLUE] = 14
        namespace["_SLOTS"][PENNY_ROLES["PURPLE"][1]] = 6
        namespace["_SLOTS"][SHELL_VIOLET] = 5
        namespace["_SLOTS"][EDIT_ORANGE] = 13
        if isinstance(namespace.get("ELEMENT_PURPLE"), str):
            namespace["_SLOTS"][namespace["ELEMENT_PURPLE"]] = 10
    if "_ON_LIGHT" in namespace:
        namespace["_ON_LIGHT"] = {
            (swap[colour][1] if colour in swap else colour): (
                (swap[colour][3], swap[colour][4]) if colour in swap else (shade, index)
            )
            for colour, (shade, index) in namespace["_ON_LIGHT"].items()
        }
        namespace["_ON_LIGHT"][SHELL_VIOLET] = (LIGHT_VIOLET, 61)
        namespace["_ON_LIGHT"][EDIT_ORANGE] = (LIGHT_EDIT_ORANGE, 94)
    if "_BASIC" in namespace:
        namespace["_BASIC"] = {
            (swap[colour][1] if colour in swap else colour): (
                swap[colour][2] if colour in swap else code
            )
            for colour, code in namespace["_BASIC"].items()
        }
        namespace["_BASIC"][SHELL_VIOLET] = 95
        namespace["_BASIC"][EDIT_ORANGE] = 93
        for accent in (*TASK_ACCENTS, *TASK_ACCENTS_LIGHT):
            namespace["_BASIC"][accent] = 90

    for constant, spec in PENNY_ROLES.items():
        if constant in present:
            namespace[constant] = spec[1]
        role = spec[0]
        if role:
            namespace[role] = f"bold {spec[1]}" if spec[5] else spec[1]

    def task_accent(task_id: object) -> str:
        """The task's accent colour, resolved against this theme when called."""
        return _task_accent_hex(module, task_id)

    module.task_accent = task_accent
    _register_penny_palette()
    # The `penny` palette carries the role hexes verbatim; skip Pax's contrast nudge under it so the
    # palette resolves to the same colours the default theme uses (Penny's light shades cover light terminals).
    if callable(getattr(module, "_readable", None)):
        original_readable = module._readable

        def _readable(colour: str, bg: str, fg: str) -> str:
            if module.name() in PENNY_THEMES:
                return colour
            return original_readable(colour, bg, fg)

        module._readable = _readable
    if callable(getattr(module, "prompt_background", None)):
        original_prompt_background = module.prompt_background

        def prompt_background() -> str | None:
            if module.name() in PENNY_THEMES:
                return _penny_prompt_background(module)
            return original_prompt_background()

        module.prompt_background = prompt_background
    if callable(getattr(module, "syntax_theme", None)):
        original_syntax_theme = module.syntax_theme

        def syntax_theme() -> Any:
            if module.name() == PENNY_RRT_PALETTE:
                return _penny_rrt_syntax_theme()
            return original_syntax_theme()

        module.syntax_theme = syntax_theme
    if isinstance(namespace.get("DIFF_ADDITION"), str):
        namespace["DIFF_ADDITION"] = DIFF_ADDITION
    if isinstance(namespace.get("DIFF_DELETION"), str):
        namespace["DIFF_DELETION"] = DIFF_DELETION
    _patch_plain_diff(module)


def _tool_colour(theme: ModuleType, name: str) -> str:
    """The Rich colour for a tool's name, bold and resolved against the active theme."""
    accent = TOOL_ACCENTS.get(name)
    if accent is None:
        return theme.color(theme.ACCENT)
    if accent.startswith("bold "):
        return theme.color(accent)
    if accent.startswith("#"):
        return theme.color(f"bold {accent}")
    return theme.color(f"bold {getattr(theme, accent)}")


NESTED_INDENT = "  "
"""Two spaces of indent for a tool called from inside `run_code`."""

NESTED_CALL = re.compile(r"\A(?P<parent>.+)__(?:spec_)?\d+\Z")
"""A sandbox child call's id: its parent `run_code` call's id, then `__<n>` or `__spec_<n>`."""


def _parent_call_id(tool_call_id: str | None) -> str | None:
    """The `run_code` call a sandbox child call came from, parsed from its id."""
    if not tool_call_id:
        return None
    match = NESTED_CALL.match(tool_call_id)
    return match.group("parent") if match else None


def _call_indent(tool_call_id: str | None) -> str:
    """Two spaces of indent for a tool called from inside a shown `run_code`, otherwise empty."""
    parent = _parent_call_id(tool_call_id)
    return NESTED_INDENT if parent and parent in _SHOWN_RUN_CODES else ""


_SHOWN_RUN_CODES: set[str] = set()
"""`run_code` calls Pax kept a header for, so their sandbox children indent under them."""


def _remember_shown_run_code(tool_call_id: str) -> None:
    """Record a `run_code` call whose header Pax kept, for its sandbox children to indent."""
    _SHOWN_RUN_CODES.add(tool_call_id)
    if len(_SHOWN_RUN_CODES) > 256:
        _SHOWN_RUN_CODES.pop()


class _RoleOverride:
    """A view of the theme module that paints some roles as others."""

    def __init__(self, theme: ModuleType, overrides: dict[str, str]) -> None:
        self._theme = theme
        self._overrides = overrides

    def __getattr__(self, name: str) -> Any:
        return getattr(self._theme, name)

    def color(self, role: str) -> str:
        replacement = self._overrides.get(role)
        return self._theme.color(replacement if replacement is not None else role)


DOT_PULSE_PERIOD = 1.8
"""Seconds for one fade in and out of a running tool-call dot."""

_DOT_SETTLED = {"ok": "SUCCESS", "error": "ERROR", "cancelled": "WARNING"}
_DOT_RANK = {"running": 0, "ok": 1, "cancelled": 2, "error": 3}


class _DotState:
    """A tool-call dot's live state: its accent colour, outcome, and rendered block."""

    def __init__(self, *, colour: str, indent: str = "") -> None:
        self.colour = colour
        self.indent = indent
        self.status = "running"
        self.failed = False
        self.block: Any = None


_DOT_STATES: dict[str, _DotState] = {}
"""Live tool-call header dots by tool call id."""
_EXPLORED_STATES: dict[int, _DotState] = {}
"""Live explored-group dots by their `ExploredGroup` instance's id."""
_CALL_GROUPS: dict[str, _DotState] = {}
"""Explored groups by a call they count, so a failure settles the group's dot too."""
_EXPLORED_STATE: _DotState | None = None
"""The explored-group state being rendered, while its bound renderer runs."""


def _blend(start: str, end: str, weight: float) -> str:
    """Mix two `#RRGGBB` colours; weight 0 gives `start`, 1 gives `end`."""
    channels = zip(
        (int(start[index : index + 2], 16) for index in (1, 3, 5)),
        (int(end[index : index + 2], 16) for index in (1, 3, 5)),
        strict=True,
    )
    return "#" + "".join(f"{round(a + (b - a) * weight):02X}" for a, b in channels)


def _dot_background(theme: ModuleType) -> str:
    """The colour a running dot fades towards: the terminal's background."""
    palette = theme.current()
    if palette is not None:
        return palette.bg.upper()
    if theme.light_background() is not None:
        return "#FFFFFF"
    return "#000000"


def _dot_style(theme: ModuleType, colour: str, status: str) -> str:
    """A Rich style for a tool-call dot: fading in and out while running, solid on outcome."""
    settled = _DOT_SETTLED.get(status)
    if settled is not None:
        return theme.color(getattr(theme, settled))
    base = theme.color(colour).removeprefix("bold ").upper()
    pulse = 0.5 + 0.5 * math.sin(time.monotonic() * math.tau / DOT_PULSE_PERIOD)
    if len(base) == 7 and base.startswith("#"):
        # Never quite the background, so the dot stays visible at the bottom of the fade.
        return _blend(_dot_background(theme), base, 0.28 + 0.72 * pulse)
    return base if pulse >= 0.5 else theme.MUTED


def _pulse_dots() -> None:
    """Invalidate running dot blocks, so the next frame redraws their fading colour."""
    states = (*tuple(_DOT_STATES.values()), *tuple(_EXPLORED_STATES.values()))
    for state in states:
        if state.status == "running" and state.block is not None:
            state.block.invalidate()


def _settle_dot(state: _DotState, status: str) -> None:
    """Give a dot its outcome colour and repaint it once; a worse outcome is never undone."""
    if state.status == status or _DOT_RANK[status] < _DOT_RANK.get(state.status, 0):
        return
    state.status = status
    if state.block is not None:
        state.block.invalidate()


def _settle_call(tool_call_id: str, *, failed: bool) -> None:
    """Settle a finished call's header dot, and its explored group's dot when the call failed."""
    state = _DOT_STATES.get(tool_call_id)
    if state is not None:
        _settle_dot(state, "error" if failed else "ok")
    group = _CALL_GROUPS.pop(tool_call_id, None)
    if group is not None and failed:
        group.failed = True
        _settle_dot(group, "error")


def _patch_sandbox_calls(module: ModuleType) -> None:
    """Remember which `run_code` headers Pax keeps, so hidden eager wrappers do not indent children."""
    original = module.SandboxCallOrder.tool_events

    def tool_events(self: Any, event: Any) -> Any:
        events = original(self, event)
        if (
            events is None
            and isinstance(event, module.FunctionToolCallEvent)
            and event.part.tool_name == "run_code"
            and event.part.tool_call_id
        ):
            _remember_shown_run_code(event.part.tool_call_id)
        return events

    module.SandboxCallOrder.tool_events = tool_events


_SHELL_SGR = re.compile(r"\x1b\[[0-9;]*m")
_SHELL_READERS = ("cat", "head", "tail", "less", "more", "bat", "sed", "awk")
_SHELL_PASSTHROUGH = frozenset(
    (
        *_SHELL_READERS,
        "sort",
        "uniq",
        "nl",
        "cut",
        "paste",
        "tr",
        "grep",
        "rg",
        "column",
        "fold",
        "fmt",
        "tee",
    )
)
_SHELL_READER_VALUE_OPTIONS = {
    "head": frozenset(("-n", "-c", "--lines", "--bytes")),
    "tail": frozenset(("-n", "-c", "--lines", "--bytes")),
    "sed": frozenset(("-e", "-f", "-l", "--expression", "--file", "--line-length")),
    "awk": frozenset(("-F", "-v", "-f", "--field-separator", "--assign", "--file")),
    "bat": frozenset(
        (
            "-l",
            "-r",
            "--language",
            "--line-range",
            "--theme",
            "--style",
            "--color",
            "--paging",
            "--decorations",
            "--tabs",
            "--wrap",
            "--terminal-width",
            "--highlight-line",
        )
    ),
}
_SHELL_GIT_VALUE_OPTIONS = frozenset(
    ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env")
)


def _shell_output_syntax_enabled() -> bool:
    """Whether expanded shell output is syntax-highlighted (`PENNY_SHELL_OUTPUT_SYNTAX=0` disables)."""
    return os.environ.get("PENNY_SHELL_OUTPUT_SYNTAX") != "0"


def _expanded_output_lines(output: str) -> list[str]:
    """The displayed lines of `output`, matching Pax's `print_expanded_shell` split."""
    return [line.removesuffix("\r") for line in output.removesuffix("\n").split("\n")]


def _logical_shell_lines(text: str) -> list[str]:
    """Split shell text on newlines outside quotes."""
    lines: list[str] = []
    buffer: list[str] = []
    quote: str | None = None
    escape = False
    for char in text:
        buffer.append(char)
        if escape:
            escape = False
        elif char == "\\" and quote != "'":
            escape = True
        elif quote is not None:
            if char == quote:
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == "\n":
            lines.append("".join(buffer))
            buffer = []
    if buffer:
        lines.append("".join(buffer))
    return lines


def _shell_tokens(line: str) -> list[str]:
    """Tokenize one shell command line, keeping operators as separate tokens."""
    try:
        lexer = shlex.shlex(line, posix=True, punctuation_chars="|;&<>()")
        lexer.whitespace_split = True
        return list(lexer)
    except ValueError:
        return line.split()


def _shell_stages(line: str) -> list[list[str]]:
    """Split a command line into pipeline stages."""
    stages: list[list[str]] = []
    stage: list[str] = []
    for token in _shell_tokens(line):
        if token in ("|", "||", "&&", ";", "&"):
            if stage:
                stages.append(stage)
                stage = []
        else:
            stage.append(token)
    if stage:
        stages.append(stage)
    return stages


def _shell_stage_words(stage: list[str]) -> list[str]:
    """A shell stage's words with redirections and leading wrappers removed."""
    words: list[str] = []
    skip = False
    for word in stage:
        if skip:
            skip = False
            continue
        if re.fullmatch(r"\d*[<>]+|&[<>]+|<<?-?", word) or word in (
            "<",
            ">",
            ">>",
            "2>",
            "2>>",
            "&>",
            "&>>",
        ):
            skip = True
            continue
        if word.startswith(("<", ">")) or (word[:1].isdigit() and ">" in word):
            continue
        words.append(word)
    while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
        words.pop(0)
    while words and words[0] in ("env", "sudo", "command", "time", "nice"):
        words.pop(0)
        while words and (
            words[0].startswith("-") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0])
        ):
            words.pop(0)
    return words


def _reader_output_language(
    name: str, args: list[str], *, syntax: ModuleType
) -> str | None:
    """The language of the file a reader prints, when its path has a known extension."""
    value_options = _SHELL_READER_VALUE_OPTIONS.get(name, frozenset())
    explicit_program = name not in ("sed", "awk") or any(
        arg in ("-e", "-f", "--expression", "--file") for arg in args
    )
    files: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--":
            files.extend(args[index + 1 :])
            break
        if arg.startswith("-"):
            index += 2 if arg in value_options else 1
            continue
        files.append(arg)
        index += 1
    if name in ("sed", "awk") and not explicit_program and files:
        files.pop(0)
    language = None
    for path in files:
        candidate = syntax._extension_language(path)
        if candidate is not None:
            language = candidate
    return language


def _command_output_language(
    command: str, *, syntax: ModuleType | None = None
) -> str | None:
    """The language a shell command's stdout is likely to be written in."""
    if syntax is None:
        try:
            syntax = importlib.import_module(
                "pydantic_ai_pax.ui.rendering.command_syntax"
            )
        except Exception:  # noqa: BLE001 -- fall back to content sniffing
            return None
    try:
        segments = syntax.command_segments(command)
    except Exception:  # noqa: BLE001 -- malformed command text gets no hint
        return None
    current: str | None = None
    for segment in segments:
        if getattr(segment, "language", None) != "bash":
            continue
        for line in _logical_shell_lines(segment.text):
            for stage in _shell_stages(line):
                words = _shell_stage_words(stage)
                if not words:
                    continue
                name = syntax._command_name(words[0])
                args = words[1:]
                if name == "jq":
                    current = "json"
                    continue
                if name in syntax._INTERPRETERS:
                    current = None
                    if name in ("python", "pypy", "ipython"):
                        for index, arg in enumerate(args[:-1]):
                            if (
                                arg in ("-m", "--module")
                                and args[index + 1] == "json.tool"
                            ):
                                current = "json"
                                break
                    continue
                if name == "diff":
                    current = "diff"
                    continue
                if name == "git":
                    rest = list(args)
                    while rest and rest[0].startswith("-"):
                        option = rest.pop(0)
                        if option in _SHELL_GIT_VALUE_OPTIONS and rest:
                            rest.pop(0)
                    subcommand = rest.pop(0) if rest else ""
                    if subcommand == "diff" or (
                        subcommand == "show"
                        and any(
                            arg in ("-p", "--patch")
                            or (
                                arg.startswith("-")
                                and not arg.startswith("--")
                                and "p" in arg[1:]
                            )
                            for arg in rest
                        )
                    ):
                        current = "diff"
                    else:
                        current = None
                    continue
                if name in _SHELL_READERS:
                    language = _reader_output_language(name, args, syntax=syntax)
                    if language is not None:
                        current = language
                    continue
                if name in _SHELL_PASSTHROUGH:
                    continue
                current = None
    return current


def _sniff_output_language(output: str) -> str | None:
    """Recognize JSON or a unified diff in output with no command hint."""
    text = output.strip()
    if not text:
        return None
    if text[0] in "[{" and len(text) <= 1_000_000:
        try:
            json.loads(text)
        except ValueError:
            pass
        else:
            return "json"
    lines = text.splitlines()
    if any(line.startswith("diff --git ") for line in lines):
        return "diff"
    if (
        any(line.startswith("@@ ") for line in lines)
        and any(line.startswith("--- ") for line in lines)
        and any(line.startswith("+++ ") for line in lines)
    ):
        return "diff"
    return None


def _output_language(
    command: str | None, output: str, *, syntax: ModuleType | None = None
) -> str | None:
    """Pick the lexer for shell output: command hint first, then JSON/diff sniff."""
    if command:
        language = _command_output_language(command, syntax=syntax)
        if language is not None:
            return language
    return _sniff_output_language(output)


def _highlight_output_lines(
    lines: list[str],
    language: str,
    *,
    theme: ModuleType,
    terminal_text: Callable[[str], str],
) -> list[Any] | None:
    """Highlight whole `lines` as `language`, split back into per-line `Text`.

    Returns `None` when the output already has SGR colour or the highlighter fails.
    """
    if not lines:
        return []
    source = "\n".join(lines)
    if _SHELL_SGR.search(source):
        return None
    safe = terminal_text(source)
    try:
        highlighter = theme.diff_renderer().highlighter
        ansi = highlighter.highlight_block(safe, language)
        from rich.text import Text

        highlighted = Text.from_ansi(ansi)
    except Exception:  # noqa: BLE001 -- a failing lexer falls back to plain output
        return None
    if not safe.endswith("\n") and highlighted.plain.endswith("\n"):
        highlighted.right_crop(1)
    parts = highlighted.split("\n")
    if not parts:
        parts = [Text()]
    while len(parts) < len(lines):
        parts.append(Text())
    if len(parts) != len(lines):
        return None
    return parts


def _patch_command_syntax(module: ModuleType) -> None:
    """Highlight shell commands with the diff palette at full brightness.

    Pax's command header uses dimmed ANSI syntax colours; the diff view uses
    Termflow's true-colour highlighter. Reuse that highlighter so shell code
    reads as bright as code in an ``edit_file`` diff.
    """
    from rich.style import Style
    from rich.text import Text

    theme = module.theme

    def _lex(code: str, *, language: str, syntax_theme: object) -> Text:
        highlighter = theme.diff_renderer().highlighter
        highlighted = Text.from_ansi(highlighter.highlight_block(code, language))
        if not code.endswith("\n") and highlighted.plain.endswith("\n"):
            highlighted.right_crop(1)
        return highlighted

    module._lex = _lex
    module._SECONDARY = Style(underline=False)


def _patch_tool_output(module: ModuleType) -> None:
    """Colour tool headers by name, with fading dots that settle on outcome, and green exit-0 rows."""
    from functools import partial

    from rich.ansi import AnsiDecoder
    from rich.console import Group
    from rich.text import Text

    theme = module.theme
    terminal_text = module.terminal_text
    shell_commands: dict[str, str] = {}

    def remember_shell_command(tool_call_id: str | None, command: str | None) -> None:
        if tool_call_id is None or not command:
            return
        shell_commands[tool_call_id] = command
        while len(shell_commands) > 256:
            shell_commands.pop(next(iter(shell_commands)))

    def penny_print_expanded(
        console: Any,
        output: str,
        *,
        limit: int | None = None,
        language: str | None = None,
        command: str | None = None,
        indent: str = "    ",
    ) -> None:
        """`tool_output.print_expanded_shell` with syntax highlighting when a lexer is known."""
        lines = _expanded_output_lines(output)
        shown = lines if limit is None else lines[:limit]
        muted = theme.color(theme.MUTED)
        resolved = language if _shell_output_syntax_enabled() else None
        if resolved is None and _shell_output_syntax_enabled():
            resolved = _output_language(command, output)
        highlighted: list[Any] | None = None
        if resolved is not None and shown and not _SHELL_SGR.search("\n".join(shown)):
            highlighted = _highlight_output_lines(
                shown, resolved, theme=theme, terminal_text=terminal_text
            )
        decoder = AnsiDecoder()
        if highlighted is None:
            for line in shown:
                console.print(
                    Text(indent) + module.shell_text(line, decoder),
                    style=muted,
                    no_wrap=True,
                    overflow="ignore",
                    crop=False,
                )
        else:
            for line in highlighted:
                console.print(
                    Text(indent) + line,
                    style=muted,
                    no_wrap=True,
                    overflow="ignore",
                    crop=False,
                )
        if limit is not None and len(lines) > limit:
            console.print(
                Text(f"{indent}… +{len(lines) - limit} more lines", style=muted),
                no_wrap=True,
            )

    def print_expanded_shell(
        console: Any,
        output: str,
        *,
        limit: int | None = None,
        language: str | None = None,
        command: str | None = None,
    ) -> None:
        penny_print_expanded(
            console, output, limit=limit, language=language, command=command
        )

    module.print_expanded_shell = print_expanded_shell
    module._penny_print_expanded_shell = penny_print_expanded

    def header_group(
        *, name: str, argument: str | Text = "", dot_style: str, indent: str = ""
    ) -> Group:
        text = Text(f"{indent}● ", style=dot_style, overflow="ellipsis", no_wrap=True)
        text.append(terminal_text(name, keep=""), style=_tool_colour(theme, name))
        if isinstance(argument, Text):
            if argument:
                text.append(" ")
                text.append_text(argument)
        elif argument:
            text.append(
                f" {terminal_text(argument, keep='')}",
                style=theme.color(theme.MUTED),
            )
        return Group(text)

    def tool_header(*, name: str, argument: str | Text = "") -> Group:
        return header_group(
            name=name, argument=argument, dot_style=theme.color(theme.MUTED)
        )

    module.tool_header = tool_header

    def draw_shell_header(
        console: Any, command: str, *, dot_style: str, indent: str = ""
    ) -> None:
        """Pax's shell header rows, with the dot styled by the caller."""
        muted = theme.color(theme.MUTED)
        if not command.strip():
            console.print(
                header_group(name="shell", dot_style=dot_style, indent=indent)
            )
            return
        head = Text.assemble(
            (f"{indent}● ", dot_style),
            ("shell ", theme.color(f"bold {SHELL_VIOLET}")),
        )
        padding = Text(" " * head.cell_len)
        width = max(console.width - head.cell_len, 1)
        command = terminal_text(command.strip("\n"))
        shown = len("\n".join(command.split("\n")[: module.SHELL_COMMAND_ROWS]))
        end = min(shown, (module.SHELL_COMMAND_ROWS + 1) * width)
        rows = module.highlight_command(command, end=end).wrap(
            console, width, overflow="fold"
        )
        total = len(Text(command).wrap(console, width, overflow="fold"))
        for index, row in enumerate(rows[: module.SHELL_COMMAND_ROWS]):
            row.rstrip()
            console.print(
                (head if index == 0 else padding) + row,
                overflow="ellipsis",
                no_wrap=True,
            )
        if total > module.SHELL_COMMAND_ROWS:
            console.print(
                padding
                + Text(f"… +{total - module.SHELL_COMMAND_ROWS} lines", style=muted),
                no_wrap=True,
            )

    def _print_shell_header(console: Any, command: str) -> None:
        draw_shell_header(console, command, dot_style=theme.color(theme.MUTED))

    module._print_shell_header = _print_shell_header

    def header_ansi(
        *,
        source: str,
        width: int,
        colors: Any,
        name: str,
        argument: str | Text,
        state: _DotState,
        indent: str = "",
    ) -> str:
        style = _dot_style(theme, state.colour, state.status)

        def draw(console: Any) -> None:
            console.print(
                header_group(
                    name=name, argument=argument, dot_style=style, indent=indent
                ),
                overflow="ellipsis",
                no_wrap=True,
            )

        return module.render_to_ansi(draw, width=width, colors=colors)

    def shell_header_ansi(
        *,
        source: str,
        width: int,
        colors: Any,
        state: _DotState,
        indent: str = "",
    ) -> str:
        style = _dot_style(theme, state.colour, state.status)

        def draw(console: Any) -> None:
            draw_shell_header(console, source, dot_style=style, indent=indent)

        return module.render_to_ansi(draw, width=width, colors=colors)

    original_header = module.ToolOutput.header

    def header(
        self: Any, tool_call_id: str | None, *, name: str, argument: str | Text = ""
    ) -> None:
        if (
            name == "shell"
            and isinstance(argument, str)
            and tool_call_id is not None
            and not str(tool_call_id).startswith("bg:")
        ):
            remember_shell_command(tool_call_id, argument)
        state = _DOT_STATES.get(tool_call_id) if tool_call_id is not None else None
        if state is None:
            state = _DotState(colour=_tool_colour(theme, name))
            if tool_call_id is not None:
                _DOT_STATES[tool_call_id] = state
        indent = _call_indent(tool_call_id)
        surface = self.console.file
        if not (self.console.is_terminal and isinstance(surface, module.PromptSurface)):
            if not indent:
                original_header(self, tool_call_id, name=name, argument=argument)
                return
            self.separate()
            muted = theme.color(theme.MUTED)
            if name == "shell" and isinstance(argument, str):
                draw_shell_header(
                    self.console, argument, dot_style=muted, indent=indent
                )
                label = argument.strip().split("\n", 1)[0]
            else:
                self.console.print(
                    header_group(
                        name=name, argument=argument, dot_style=muted, indent=indent
                    )
                )
                label = (
                    f"{name} {argument.plain if isinstance(argument, Text) else argument}"
                ).rstrip()
            self._labels[tool_call_id] = label
            self._owed = tool_call_id
            self._blank_owed = True
            return
        self.separate()
        colors = module.color_system(self.console)
        width = self.console.width
        if name == "shell" and isinstance(argument, str):
            render = partial(
                shell_header_ansi, colors=colors, state=state, indent=indent
            )
            block = surface.markdown(render=render, width=width, expanded=render)
            block.extend(argument)
            block.write(render(source=argument, width=width))
            label = argument.strip().split("\n", 1)[0]
        else:
            render = partial(
                header_ansi,
                colors=colors,
                name=name,
                argument=argument,
                state=state,
                indent=indent,
            )
            block = surface.markdown(render=render, width=width, expanded=render)
            block.write(render(source="", width=width))
            label = (
                f"{name} {argument.plain if isinstance(argument, Text) else argument}"
            ).rstrip()
        state.block = block
        self._labels[tool_call_id] = label
        self._owed = tool_call_id
        self._blank_owed = True

    module.ToolOutput.header = header

    original_discard = module.ToolOutput.discard_call

    def discard_call(self: Any, tool_call_id: str) -> None:
        _DOT_STATES.pop(tool_call_id, None)
        original_discard(self, tool_call_id)
        shell_commands.pop(tool_call_id, None)

    module.ToolOutput.discard_call = discard_call

    original_render = module.ToolOutput.render

    def render(self: Any, event: Any) -> bool:
        handled = original_render(self, event)
        finished = getattr(module, "CommandFinishedEvent", None)
        if (
            handled
            and finished is not None
            and isinstance(event, finished)
            and event.exit_code not in (None, 0)
        ):
            state = _DOT_STATES.get(event.tool_call_id)
            if state is not None:
                _settle_dot(state, "error")
        return handled

    module.ToolOutput.render = render

    original_abort = module.ToolOutput.abort

    def abort(self: Any) -> None:
        for state in (
            *tuple(_DOT_STATES.values()),
            *tuple(_EXPLORED_STATES.values()),
        ):
            if state.status == "running":
                _settle_dot(state, "cancelled")
        _DOT_STATES.clear()
        shell_commands.clear()
        original_abort(self)

    module.ToolOutput.abort = abort

    original_result_row = module.draw_result_row

    def draw_result_row(
        console: Any,
        *,
        text: str,
        role: str,
        label: str = "",
        log: str | None = None,
        hint: bool = False,
        indent: bool = False,
    ) -> None:
        if role == theme.MUTED and text.startswith("exit 0"):
            role = theme.SUCCESS
        if not indent:
            original_result_row(
                console, text=text, role=role, label=label, log=log, hint=hint
            )
            return
        muted = theme.color(theme.MUTED)
        row = Text("    " + "  ⎿ ", style=muted)
        row.append(terminal_text(text, keep=""), style=theme.color(role))
        if label:
            row.append(f" · {terminal_text(label, keep='')}", style=muted)
        expand_hint = getattr(module, "EXPAND_HINT", "ctrl+o to expand")
        if hint and row.cell_len + len(expand_hint) + 3 <= console.width:
            row.append(f" · {expand_hint}", style=muted)
        if log is None:
            console.print(row, overflow="ellipsis", no_wrap=True)
        else:
            row.truncate(console.width, overflow="ellipsis")
            console.print(
                row
                + Text(
                    f" · log {terminal_text(log, keep='')}",
                    style=muted,
                )
            )

    module.draw_result_row = draw_result_row

    original_row = getattr(module.ToolOutput, "_row", None)
    if callable(original_row) and callable(getattr(module, "_row_ansi", None)):

        def _row(
            self: Any,
            tool_call_id: str | None,
            text: str,
            *,
            role: str,
            log: str | None = None,
            name: str = "",
            expandable: bool = False,
        ) -> Any:
            under_header = (
                self._blank_owed
                and tool_call_id is not None
                and self._owed == tool_call_id
            )
            if not under_header:
                self.separate()
            label = "" if under_header else self._labels.get(tool_call_id, name)
            draw = partial(
                draw_result_row,
                text=text,
                role=role,
                label=label,
                log=log,
                indent=bool(_call_indent(tool_call_id)),
            )
            self._blank_owed = False
            self._owed = None
            surface = self.console.file
            if not (
                expandable
                and self.console.is_terminal
                and isinstance(surface, module.PromptSurface)
            ):
                draw(self.console, hint=False)
                return None
            colors = module.color_system(self.console)
            collapsed = partial(
                module._row_ansi, draw=draw, colors=colors, expanded=False
            )
            command = (
                shell_commands.get(tool_call_id) if tool_call_id is not None else None
            )
            expanded = partial(
                module._row_ansi,
                draw=draw,
                colors=colors,
                expanded=True,
                command=command,
            )
            block = surface.markdown(
                render=collapsed, width=self.console.width, expanded=expanded
            )
            block.write(collapsed(source="", width=self.console.width))
            return block

        module.ToolOutput._row = _row

    original_shell_started = getattr(module.ToolOutput, "_shell_started", None)
    if callable(original_shell_started):

        def _shell_started(self: Any, event: Any) -> None:
            remember_shell_command(
                getattr(event, "tool_call_id", None),
                getattr(event, "command", None),
            )
            original_shell_started(self, event)

        module.ToolOutput._shell_started = _shell_started

    if callable(getattr(module, "_row_ansi", None)):

        def row_ansi(
            *,
            source: str,
            width: int,
            draw: Any,
            colors: Any,
            expanded: bool,
            command: str | None = None,
        ) -> str:
            def draw_row(console: Any) -> None:
                draw(console, hint=not expanded and bool(source))
                if expanded and source:
                    print_expanded_shell(console, source, command=command)

            return module.render_to_ansi(draw_row, width=width, colors=colors)

        module._row_ansi = row_ansi


def _patch_compact_transcript(module: ModuleType) -> None:
    """Pass each expanded shell command's language to the highlighted output renderer."""
    tool_output = importlib.import_module("pydantic_ai_pax.ui.rendering.tool_output")
    original = getattr(module, "_render_expanded_shell", None)
    if not callable(original):
        return
    current: dict[str, str | None] = {"command": None}

    def print_expanded_shell(
        console: Any, output: str, *, limit: int | None = None
    ) -> None:
        tool_output.print_expanded_shell(
            console, output, limit=limit, command=current["command"]
        )

    def _render_expanded_shell(console: Any, entry: Any, *, shell_lines: int) -> None:
        previous = current["command"]
        current["command"] = getattr(entry, "argument", None)
        try:
            original(console, entry, shell_lines=shell_lines)
        finally:
            current["command"] = previous

    module.print_expanded_shell = print_expanded_shell
    module._render_expanded_shell = _render_expanded_shell


def _patch_explored_group(module: ModuleType) -> None:
    """Paint the `● Explored …` line and its call names green, with a fading dot that settles on outcome."""
    theme = module.theme
    module.theme = _RoleOverride(theme, {theme.ACCENT: theme.SUCCESS})

    def explored_ansi(*, source: str, width: int, colors: Any, expanded: bool) -> str:
        calls = [line.partition("\t")[::2] for line in source.splitlines() if line]
        counts = module.Counter(module.GATHERING_NOUNS[name] for name, _ in calls)
        summary = ", ".join(
            f"{count} {one if count == 1 else many}"
            for (one, many), count in counts.items()
        )
        role_theme = module.theme
        muted = role_theme.color(role_theme.MUTED)
        accent = role_theme.color(role_theme.ACCENT)
        state = _EXPLORED_STATE
        dot = (
            theme.color(theme.SUCCESS)
            if state is None
            else _dot_style(theme, state.colour, state.status)
        )
        indent = "" if state is None else state.indent
        head = module.Text.assemble(
            (f"{indent}● ", dot), ("Explored", accent), (f" {summary}", muted)
        )
        if not expanded and head.cell_len + len(module.EXPAND_HINT) + 3 <= width:
            head.append(f" · {module.EXPAND_HINT}", style=muted)

        def draw(console: Any) -> None:
            console.print(head, overflow="ellipsis", no_wrap=True)
            if expanded:
                for index, (name, argument) in enumerate(calls):
                    row = module._call_row(name, argument, first=index == 0)
                    console.print(
                        module.Text(indent) + row if indent else row,
                        no_wrap=True,
                        overflow="ignore",
                        crop=False,
                    )
            if source.endswith("\n\n"):
                console.print()

        return module.render_to_ansi(draw, width=width, colors=colors)

    module.explored_ansi = explored_ansi

    def bound(render: Any, state: _DotState) -> Any:
        def bound_render(*, source: str, width: int) -> str:
            global _EXPLORED_STATE
            previous = _EXPLORED_STATE
            _EXPLORED_STATE = state
            try:
                return render(source=source, width=width)
            finally:
                _EXPLORED_STATE = previous

        return bound_render

    original_add = module.ExploredGroup.add
    original_close = module.ExploredGroup.close

    def add(self: Any, part: Any, *, grep_shown: bool, arg_chars: int) -> bool:
        added = original_add(self, part, grep_shown=grep_shown, arg_chars=arg_chars)
        if not added:
            return False
        state = _EXPLORED_STATES.get(id(self))
        if state is None:
            state = _DotState(
                colour=theme.SUCCESS, indent=_call_indent(part.tool_call_id)
            )
            state.block = self._block
            self._block._render = bound(self._block._render, state)
            self._block.expanded = bound(self._block.expanded, state)
            _EXPLORED_STATES[id(self)] = state
        _CALL_GROUPS[part.tool_call_id] = state
        return True

    def close(self: Any) -> None:
        state = _EXPLORED_STATES.get(id(self))
        original_close(self)
        if state is not None:
            _EXPLORED_STATES.pop(id(self), None)
            _settle_dot(state, "error" if state.failed else "ok")

    module.ExploredGroup.add = add
    module.ExploredGroup.close = close


def _patch_markdown_style(module: ModuleType) -> None:
    """Paint Markdown borders, bullets and numbers orange, inline code purple; prompt marker green."""
    from dataclasses import replace

    from rich.style import Style
    from rich.text import Text

    original = module.markdown_style
    theme = module.theme

    def markdown_style() -> Any:
        style = original()
        palette = theme.current()
        if palette is not None:
            if palette.name in PENNY_THEMES:
                # Parity with the default theme: palette mode computes these two from ANSI slots
                # (head from slot 10, error from slot 9) instead of Penny's THINKING and ERROR.
                return replace(
                    style,
                    head=theme.color(theme.THINKING),
                    error=theme.color(theme.ERROR),
                )
            return style
        return replace(style, symbol=theme.color(EDIT_ORANGE))

    module.markdown_style = markdown_style

    inline = getattr(getattr(module, "MarkdownRenderer", None), "_format_inline", None)
    if callable(inline):

        def _format_inline(self: Any, text: str) -> str:
            formatted = inline(self, text)
            colour = theme.sgr(theme.THINKING)
            enclosing = getattr(self, "_enclosing", "")
            formatted = module._CODE_SPAN_SGR_RE.sub(
                lambda code: f"{colour}{code[1]}\x1b[39m{enclosing}",
                formatted,
            )
            if theme.current() is None and theme.light_background() is not None:
                formatted = formatted.replace(theme.sgr(theme.MUTED), colour)
            return formatted

        module.MarkdownRenderer._format_inline = _format_inline

    def prompt_line(text: str) -> Any:
        background = theme.prompt_background()
        on = "" if background is None else f" on {background}"
        marker = f"bold {theme.SUCCESS}"
        return Text.assemble(
            (module.PROMPT_MARKER, theme.color(marker) + on),
            (module.terminal_text(text), "bold" + on),
        )

    module.prompt_line = prompt_line

    def print_prompt_rows(console: Any, text: str) -> None:
        """Echo the prompt on tinted rows padded to the full width, as diff rows are drawn."""
        marker, body = prompt_line(text).divide([len(module.PROMPT_MARKER)])
        background = theme.prompt_background()
        indent = Text(" " * marker.cell_len, style=Style(bgcolor=background))
        width = console.width
        for index, row in enumerate(
            body.wrap(console, max(width - marker.cell_len, 1))
        ):
            row.rstrip()
            line = (marker if index == 0 else indent) + row
            if background is not None and line.cell_len < width:
                line.append_text(
                    Text(" " * (width - line.cell_len), style=Style(bgcolor=background))
                )
            console.print(line, highlight=False, no_wrap=True)

    if callable(getattr(module, "_print_prompt_rows", None)):
        module._print_prompt_rows = print_prompt_rows

    renderer = getattr(module, "StreamRenderer", None)
    original_result = getattr(renderer, "_render_result", None)
    if callable(original_result):

        def _render_result(self: Any, event: Any) -> None:
            part = event.part
            _settle_call(part.tool_call_id, failed=part.outcome != "success")
            original_result(self, event)

        renderer._render_result = _render_result

    with_plugins = getattr(renderer, "_render_with_plugins", None)
    if callable(with_plugins):
        from functools import partial

        from pydantic_ai_pax.ui.rendering.tool_output import render_to_ansi

        def header_render(
            *, source: str, width: int, colors: Any, renderable: Any, state: _DotState
        ) -> str:
            renderable.dot_style = _dot_style(theme, state.colour, state.status)
            return render_to_ansi(
                lambda console: console.print(renderable), width=width, colors=colors
            )

        def live_header_eligible(self: Any, event: Any, renderable: Any) -> bool:
            """Whether a plugin renderable is a tool header we draw with a live dot."""
            return (
                isinstance(event, module.FunctionToolCallEvent)
                and getattr(renderable, "_penny_header", False)
                and self.console.is_terminal
                and isinstance(self.console.file, module.PromptSurface)
            )

        def render_live_header(self: Any, event: Any, renderable: Any) -> None:
            """Write a plugin header as a live dot block; the caller checks eligibility."""
            state = _DotState(colour=_tool_colour(theme, renderable.name))
            _DOT_STATES[event.part.tool_call_id] = state
            colors = module.color_system(self.console)
            width = self.console.width
            render = partial(
                header_render, colors=colors, renderable=renderable, state=state
            )
            block = self.console.file.markdown(
                render=render, width=width, expanded=render
            )
            block.write(render(source="", width=width))
            state.block = block

        renderer._penny_live_header_eligible = live_header_eligible
        renderer._penny_render_live_header = render_live_header

        async def _render_with_plugins(self: Any, event: Any) -> bool:
            for plugin_renderer in self._renderers:
                renderable = plugin_renderer(event)
                if renderable is None:
                    continue
                await self._before_plugin_renderable(event)
                if self._penny_live_header_eligible(event, renderable):
                    await self.finish()
                    self.stop_loading()
                    self._penny_render_live_header(event, renderable)
                    self.console.print()
                    return True
                await self.print_renderable(renderable)
                return True
            return False

        renderer._render_with_plugins = _render_with_plugins


def _truecolour(colour: str, *, bold: bool = False) -> str:
    red, green, blue = (int(colour[index : index + 2], 16) for index in (1, 3, 5))
    return f"\x1b[{'1;' if bold else ''}38;2;{red};{green};{blue}m"


_BASIC_HEX = {
    SHELL_VIOLET: 95,
    LIGHT_VIOLET: 95,
    EDIT_ORANGE: 93,
    LIGHT_EDIT_ORANGE: 93,
    RUN_CODE_BLUE: 94,
    "#FFFFFF": 97,
    "#3A3A3A": 90,
    **dict.fromkeys((*TASK_ACCENTS, *TASK_ACCENTS_LIGHT), 90),
}


def _style_sgr(theme: ModuleType, colour: str) -> str:
    """ANSI SGR for a role or hex colour, safe on terminals without 24-bit colour."""
    resolved = theme.color(colour)
    bold = resolved.startswith("bold ")
    hexcolour = resolved.removeprefix("bold ")
    if theme.truecolor() and len(hexcolour) == 7 and hexcolour.startswith("#"):
        return _truecolour(hexcolour.upper(), bold=bold)
    code = _BASIC_HEX.get(hexcolour.upper())
    if code is not None:
        return f"\x1b[{'1;' if bold else ''}{code}m"
    try:
        return theme.sgr(colour)
    except KeyError:
        return f"\x1b[{'1;' if bold else ''}97m"


def _rule_style(theme: ModuleType) -> str:
    """Bold white for the prompt's rules, kept readable on light terminals and palettes."""
    palette = theme.current()
    if palette is not None:
        if palette.name in PENNY_THEMES:
            return _style_sgr(theme, "bold #FFFFFF")
        return _style_sgr(theme, f"bold {palette.fg}")
    if theme.light_background() is not None:
        return _style_sgr(theme, "bold #3A3A3A")
    return _style_sgr(theme, "bold #FFFFFF")


# Implements: REQ-PAXHINTS-001, REQ-PAXHINTS-002, REQ-PAXHINTS-003, REQ-PAXHINTS-004
_KEY_SHORT_FORMS: dict[str, str] = {
    "Alt+Shift+Enter": "⌥⇧⏎",
    "Option+Shift+Return": "⌥⇧⏎",
    "Alt+Shift+Return": "⌥⇧⏎",
    "Option+Shift+Enter": "⌥⇧⏎",
    "Shift+Return": "⇧⏎",
    "Shift+Enter": "⇧⏎",
    "Alt+Return": "⌥⏎",
    "Alt+Enter": "⌥⏎",
    "Option+Return": "⌥⏎",
    "Option+Enter": "⌥⏎",
    "Ctrl+Enter": "⌃⏎",
    "Ctrl+Return": "⌃⏎",
    "ctrl-enter": "⌃⏎",
    "Ctrl+J": "⌃J",
    "Ctrl+S": "⌃S",
    "Ctrl+T": "⌃T",
    "Return": "⏎",
    "Enter": "⏎",
    "F2": "F2",
    "F3": "F3",
    "F4": "F4",
    "Esc": "Esc",
}


def _prompt_hints_enabled() -> bool:
    """Whether the compact key legend and top-rule scroll hint are drawn (`PENNY_PROMPT_HINTS=0` disables)."""
    return os.environ.get("PENNY_PROMPT_HINTS") != "0"


def _compact_hint_fragment(fragment: str) -> str:
    """Compact a stock input_hint fragment's key label, leaving its wording intact."""
    if ": " in fragment:
        label, rest = fragment.split(": ", 1)
        short = _KEY_SHORT_FORMS.get(label)
        if short is not None:
            return f"{short} {rest}"
        return fragment
    if " " in fragment:
        label, rest = fragment.split(" ", 1)
        short = _KEY_SHORT_FORMS.get(label)
        if short is not None:
            return f"{short} {rest}"
    return fragment


def _compact_input_hints(prompt: Any) -> list[str]:
    """Compact the prompt's full stock input_hint() fragments; state selection stays upstream's."""
    hint_fn = getattr(prompt, "input_hint", None)
    if not callable(hint_fn):
        return []
    raw = hint_fn()
    if not raw:
        return []
    key_label = getattr(prompt, "key_label", None)
    queue_label = key_label("queue") if callable(key_label) else None
    fragments: list[str] = []
    for fragment in raw.split(" - "):
        if queue_label is not None and fragment == f"{queue_label} Delivery":
            continue
        fragments.append(_compact_hint_fragment(fragment))
    return fragments


def _bottom_bar_with_hint(
    status: str,
    hint: str,
    width: int,
    *,
    rule: str,
    muted: str,
    reset: str,
    visible_length: Any,
) -> str:
    """The input bottom rule with the status left and an optional hint floated right."""
    left = f"{status} " if status else ""
    if hint and visible_length(left) + visible_length(hint) + 4 <= width:
        gap = width - visible_length(left) - visible_length(hint) - 1
        return f"{rule}{left}{rule}{'─' * gap}{reset} {muted}{hint}{reset}"
    return f"{rule}{status}{'─' * max(0, width - visible_length(status))}{reset}"


def _fit_bottom_bar_hint(
    status: str,
    fragments: list[str],
    width: int,
    *,
    rule: str,
    muted: str,
    reset: str,
    visible_length: Any,
) -> str:
    """Embed as many compact hint fragments as fit in the bottom rule."""
    shown = list(fragments)
    while shown:
        hint = " · ".join(shown)
        left = f"{status} " if status else ""
        if visible_length(left) + visible_length(hint) + 4 <= width:
            return _bottom_bar_with_hint(
                status,
                hint,
                width,
                rule=rule,
                muted=muted,
                reset=reset,
                visible_length=visible_length,
            )
        drop = next(
            (
                index
                for index in range(len(shown) - 1, -1, -1)
                if not shown[index].startswith("/input")
            ),
            len(shown) - 1,
        )
        shown.pop(drop)
    return _bottom_bar_with_hint(
        status,
        "",
        width,
        rule=rule,
        muted=muted,
        reset=reset,
        visible_length=visible_length,
    )


_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _bottom_rule_status(row: str) -> str:
    """Plain status text from the stock bottom-rule row, preserving its truncation."""
    return _ANSI_ESCAPE.sub("", row).rstrip("─")


def _take_hint_rows(rows: list[str], hint: str) -> bool:
    """Remove every composer hint row matching `hint`, styled or plain."""
    if not hint:
        return False
    kept = [row for row in rows if _ANSI_ESCAPE.sub("", row).strip() != hint]
    if len(kept) == len(rows):
        return False
    rows[:] = kept
    return True


def _remove_stock_hint_row(
    rows: list[str],
    prompt: Any,
    width: int,
    *,
    muted: str,
    reset: str,
) -> None:
    """Drop the stock separate hint row now that its legend lives in the bottom rule."""
    hint_fn = getattr(prompt, "input_hint", None)
    if not callable(hint_fn):
        return
    try:
        stock_hint = hint_fn(width=width)
    except TypeError:
        stock_hint = hint_fn()
    if stock_hint:
        _take_hint_rows(rows, stock_hint)
        return
    eligible = False
    input_changed = getattr(prompt, "input_changed", None)
    if callable(input_changed) and input_changed():
        eligible = True
    questions = getattr(prompt, "questions", None)
    if questions is not None and getattr(questions, "menu", None) is not None:
        eligible = True
    if not eligible:
        return
    blank = f"{muted}{reset}"
    for index, row in enumerate(rows):
        if row == blank:
            del rows[index]
            return


def _task_name_colour(theme: ModuleType, name: str) -> str:
    """General-purpose tasks are white; other agents use the accent, matching tool calls."""
    if name in ("self", "general-purpose"):
        palette = theme.current()
        if palette is not None:
            if palette.name in PENNY_THEMES:
                return "bold #FFFFFF"
            return f"bold {palette.fg}"
        if theme.light_background() is not None:
            return "bold #3A3A3A"
        return "bold #FFFFFF"
    return theme.color(theme.ACCENT)


def _task_attribution_enabled() -> bool:
    """Whether task [id] tags and accents are drawn (`PENNY_TASK_ATTRIBUTION=0` disables)."""
    return os.environ.get("PENNY_TASK_ATTRIBUTION") != "0"


def _task_accent_index(task_id: object) -> int:
    """Stable index into the task-accent palette, hashed from the canonical 8-char tag."""
    tag = str(task_id)[:8]
    return hashlib.blake2b(tag.encode(), digest_size=1).digest()[0] % len(TASK_ACCENTS)


def _hex_luminance(colour: str) -> float:
    """A `#RRGGBB` colour's perceived brightness (the rule the plain-diff pair uses)."""
    value = colour.removeprefix("#")
    if len(value) != 6:
        return 0.0
    try:
        red, green, blue = (int(value[index : index + 2], 16) for index in (0, 2, 4))
    except ValueError:
        return 0.0
    return 0.299 * red + 0.587 * green + 0.114 * blue


def _task_accent_hex(theme_module: ModuleType, task_id: object) -> str:
    """A task's accent colour on the active theme: light/dark palette, muted without truecolour."""
    truecolor = getattr(theme_module, "truecolor", None)
    if callable(truecolor) and not truecolor():
        return theme_module.color(theme_module.MUTED)
    current = getattr(theme_module, "current", None)
    palette = current() if callable(current) else None
    if palette is not None:
        light = _hex_luminance(str(getattr(palette, "bg", "") or "")) > 128
    else:
        light_background = getattr(theme_module, "light_background", None)
        light = (light_background() if callable(light_background) else None) is not None
    palette_choice = TASK_ACCENTS_LIGHT if light else TASK_ACCENTS
    return palette_choice[_task_accent_index(task_id)]


def _task_accent_sgr(theme_module: ModuleType, task_id: object) -> str:
    """SGR for a task id on raw-ANSI surfaces: accent only in truecolour, else today's muted."""
    accent = getattr(theme_module, "task_accent", None)
    truecolor = getattr(theme_module, "truecolor", None)
    if (
        not callable(accent)
        or not _task_attribution_enabled()
        or not (callable(truecolor) and truecolor())
    ):
        return theme_module.sgr(theme_module.MUTED)
    return _style_sgr(theme_module, accent(task_id))


def _activity_colour(theme: ModuleType, activity: str) -> str:
    """The colour a working spinner takes for the session's current activity."""
    if activity == "thinking":
        return theme.THINKING
    if activity.startswith(("tool: ", "running: ")):
        _, _, tool = activity.partition(": ")
        return _tool_colour(theme, tool)
    return theme.ACCENT


def _shimmer_label(word: str, theme: ModuleType, now: float) -> str:
    """Sweep a violet glint across `word` over the accent colour."""
    position = (now * 4.0) % (len(word) + 2.0) - 1.0
    base = theme.color(theme.ACCENT).removeprefix("bold ")
    high = theme.color(SHELL_VIOLET).removeprefix("bold ")
    blendable = (
        theme.truecolor()
        and len(base) == 7
        and base.startswith("#")
        and len(high) == 7
        and high.startswith("#")
    )
    fallback_base = _style_sgr(theme, theme.ACCENT)
    fallback_high = _style_sgr(theme, f"bold {SHELL_VIOLET}")
    out: list[str] = []
    for index, char in enumerate(word):
        weight = min(1.0, max(0.0, 1.0 - abs(index - position) / 1.6))
        if blendable:
            out.append(_truecolour(_blend(base, high, weight), bold=True) + char)
        else:
            out.append((fallback_high if weight >= 0.5 else fallback_base) + char)
    return "".join(out)


def _patch_session_runtime(module: ModuleType) -> None:
    """Give the editor the shown session's status, so the working spinner can follow it."""
    runtime = getattr(module, "SessionRuntime", None)
    original = getattr(runtime, "_attach_editor", None)
    if not callable(original):
        return

    def _attach_editor(self: Any, editor: Any) -> None:
        editor._penny_status = self.status
        original(self, editor)

    runtime._attach_editor = _attach_editor


CAT_GLYPH = "🐈"
DOG_GLYPH = "🐕"
COW_GLYPH = "🐄"
MUSHROOM_GLYPH = "🍄"
YARN_GLYPH = "🧶"
UFO_GLYPH = "🛸"
BUTTERFLY_GLYPH = "🦋"
HUMMINGBIRD_GLYPH = "🐦"
HORSE_GLYPH = "🏇"
LLAMA_GLYPH = "🦙"
CAMEL_GLYPH = "🐪"
CRITTER_GLYPHS = ("🧙", "🐻", "🧚", "👽")
MOO_TEXT = "moo"
PET_WIDTH = 2
"""Prompt pets: idle scenes on the empty prompt row — a cat (with a chasing dog or a yarn ball), a mooing cow, a mushroom thief, a UFO flying across, a butterfly or a flock of them fluttering across, a hummingbird hovering on through, a horse race galloping left, a pack of llamas ambling left, or a rare caravan of camels plodding left. Animals drawn facing one way (cat, dog, cow, horse, llama, camel) only travel the way their glyph faces — enter from the right edge and leave at the left — while forward-facing glyphs may enter and leave from either edge."""
ANIMAL_FACING = -1
"""Which way the prompt-pet animal glyphs face: left, as emoji draw them. A facing-right glyph would use 1."""
CAT_APPEAR_SECONDS = (20.0, 75.0)
CAT_SCENE_CHANCE = 0.3
YARN_SCENE_CHANCE = 0.11
COW_SCENE_CHANCE = 0.11
UFO_SCENE_CHANCE = 0.07
BUTTERFLY_SCENE_CHANCE = 0.07
FLOCK_SCENE_CHANCE = 0.09
HUMMINGBIRD_SCENE_CHANCE = 0.05
RACE_SCENE_CHANCE = 0.08
CAT_WALK_SECONDS = (0.07, 0.14)
CAT_PAUSE_SECONDS = (0.5, 1.8)
CAT_PAUSE_CHANCE = 0.1
CAT_BACK_CHANCE = 0.08
"""Chance a cat's step is a small hop back toward its tail rather than forward, before carrying on left."""
CHASE_SECONDS = 0.08
DOG_STEP = 2
DOG_BACK_CHANCE = 0.05
"""Chance the chasing dog checks its step with a small hop back before carrying on left."""
DOG_APPEAR_SECONDS = (3.0, 10.0)
DOG_CHANCE = 0.55
CAT_BAT_SECONDS = 0.25
YARN_ROLL_SECONDS = 0.05
YARN_ROLL_CELLS = (3, 7)
YARN_CAT_ARRIVE_SECONDS = (0.4, 1.2)
COW_STEP_SECONDS = 0.4
COW_BACK_CHANCE = 0.08
"""Chance a cow's step is a small hop back before it carries on left."""
COW_STAND_SECONDS = (6.0, 12.0)
COW_MOO_SECONDS = 1.6
COW_MOO_GAP = (2.2, 4.0)
CRITTER_ARRIVE_SECONDS = (0.7, 1.8)
CRITTER_STEP_SECONDS = (0.12, 0.2)
CRITTER_GRAB_SECONDS = 0.45
CRITTER_RETURN_CHANCE = 0.35
UFO_STEP = 2
UFO_FLY_SECONDS = (0.05, 0.12)
UFO_START_SECONDS = (0.1, 0.4)
BUTTERFLY_FLUTTER_SECONDS = (0.05, 0.12)
BUTTERFLY_PAUSE_SECONDS = (0.12, 0.35)
BUTTERFLY_PAUSE_CHANCE = 0.25
BUTTERFLY_BACK_CHANCE = 0.1
BUTTERFLY_START_SECONDS = (0.1, 0.4)
FLOCK_SIZE = (3, 5)
HUMMINGBIRD_DART_STEP = 2
HUMMINGBIRD_DART_SECONDS = (0.04, 0.08)
HUMMINGBIRD_HOVER_BEAT = 0.1
HUMMINGBIRD_HOVER_SECONDS = (1.6, 3.2)
HUMMINGBIRD_START_SECONDS = (0.1, 0.4)
RACE_SIZE = (3, 4)
RACE_SPACING = 5
RACE_GALLOP_SECONDS = (0.05, 0.1)
RACE_SURGE_CHANCE = 0.25
RACE_PACE_RANGE = (0.85, 1.2)
LLAMA_SCENE_CHANCE = 0.04
LLAMA_PACK_SIZE = (2, 4)
LLAMA_SPACING = 4
LLAMA_STEP_SECONDS = (0.35, 0.65)
LLAMA_GRAZE_CHANCE = 0.08
LLAMA_GRAZE_SECONDS = (0.8, 1.8)
LLAMA_PACE_RANGE = (0.85, 1.25)
CAMEL_SCENE_CHANCE = 0.02
CAMEL_CARAVAN_SIZE = (3, 5)
CAMEL_SPACING = 4
CAMEL_MAX_GAP = 5
"""Widest gap (cells) between adjacent camels before the caravan waits for the trailing one."""
CAMEL_MIN_GAP = 3
"""Smallest gap (cells) a camel keeps behind the one ahead."""
CAMEL_STEP_SECONDS = (0.55, 0.95)
CAMEL_PAUSE_CHANCE = 0.05
CAMEL_PAUSE_SECONDS = (0.6, 1.4)
CAMEL_PACE_RANGE = (0.95, 1.08)
PET_GAP = 1
PET_LEAVE_SECONDS = 0.05
PET_LEAVE_STEP = 3


class _Flutter:
    """One actor in a group scene (butterfly, horse, llama, camel): where it is, its pace, and when it next moves."""

    __slots__ = ("next_step", "pace", "x")

    def __init__(self, x: int, next_step: float, pace: float = 1.0) -> None:
        self.x = x
        self.next_step = next_step
        self.pace = pace


class _PetsState:
    """Where the current idle prompt scene's actors are, and when they next move or a scene starts."""

    __slots__ = (
        "butterfly_direction",
        "butterfly_leaving",
        "butterfly_next_step",
        "butterfly_x",
        "camels",
        "cow_direction",
        "cow_leaving",
        "cow_mode",
        "cow_moo_until",
        "cow_next_moo",
        "cow_next_step",
        "cow_stand_until",
        "cow_target",
        "cow_x",
        "critter_arrive_at",
        "critter_carrying",
        "critter_direction",
        "critter_glyph",
        "critter_leaving",
        "critter_next_step",
        "critter_pause_until",
        "critter_x",
        "direction",
        "dog_appear_at",
        "dog_direction",
        "dog_enabled",
        "dog_next_step",
        "dog_x",
        "flock",
        "flock_direction",
        "flock_leaving",
        "hummingbird_direction",
        "hummingbird_hover_until",
        "hummingbird_leaving",
        "hummingbird_mode",
        "hummingbird_next_step",
        "hummingbird_target",
        "hummingbird_x",
        "leaving",
        "llamas",
        "mushroom_x",
        "next_appear",
        "next_step",
        "race",
        "rng",
        "scene",
        "ufo_direction",
        "ufo_leaving",
        "ufo_next_step",
        "ufo_x",
        "visible",
        "x",
        "yarn_arrive_at",
        "yarn_bat_until",
        "yarn_direction",
        "yarn_leaving",
        "yarn_next_step",
        "yarn_roll_left",
        "yarn_x",
    )

    def __init__(self) -> None:
        self.scene: str | None = None
        """The active idle scene: `cat`, `yarn`, `cow`, `mushroom`, `ufo`, `butterfly`, `butterflies`, `hummingbird`, `race`, `llamas`, `camels`, or None between scenes."""
        self.next_appear: float | None = None
        self.dog_enabled = os.environ.get("PENNY_DOG") != "0"
        seed = os.environ.get("PENNY_CAT_SEED")
        self.rng = (
            random.Random(int(seed))
            if seed and seed.lstrip("-").isdigit()
            else random.Random()
        )
        # Cat scene (and its chasing dog).
        self.visible = False
        self.leaving = False
        self.x = 0
        """Draft-column of the cat's left cell, counted from the input field's start (after `❯ `)."""
        self.direction = 1
        self.next_step = 0.0
        self.dog_x: int | None = None
        """Draft-column of the dog's left cell, or None while no dog is on the prompt."""
        self.dog_direction = -1
        self.dog_next_step = 0.0
        self.dog_appear_at: float | None = None
        # Yarn scene (a cat batting a ball of yarn).
        self.yarn_x: int | None = None
        self.yarn_direction = 1
        self.yarn_roll_left = 0
        self.yarn_bat_until = 0.0
        self.yarn_leaving = False
        self.yarn_next_step = 0.0
        self.yarn_arrive_at: float | None = None
        # Cow scene.
        self.cow_x: int | None = None
        self.cow_mode = "walk"
        self.cow_direction = 1
        self.cow_target = 0
        self.cow_next_step = 0.0
        self.cow_stand_until = 0.0
        self.cow_next_moo = 0.0
        self.cow_moo_until = 0.0
        self.cow_leaving = False
        # Mushroom-and-thief scene.
        self.mushroom_x: int | None = None
        self.critter_x: int | None = None
        self.critter_glyph = CRITTER_GLYPHS[0]
        self.critter_direction = 1
        self.critter_next_step = 0.0
        self.critter_carrying = False
        self.critter_leaving = False
        self.critter_pause_until = 0.0
        self.critter_arrive_at: float | None = None
        # UFO scene.
        self.ufo_x: int | None = None
        self.ufo_direction = 1
        self.ufo_next_step = 0.0
        self.ufo_leaving = False
        # Solo butterfly scene.
        self.butterfly_x: int | None = None
        self.butterfly_direction = 1
        self.butterfly_next_step = 0.0
        self.butterfly_leaving = False
        # Flock-of-butterflies scene.
        self.flock: list[_Flutter] = []
        self.flock_direction = 1
        self.flock_leaving = False
        # Hummingbird scene.
        self.hummingbird_x: int | None = None
        self.hummingbird_direction = 1
        self.hummingbird_next_step = 0.0
        self.hummingbird_target = 0
        self.hummingbird_hover_until = 0.0
        self.hummingbird_mode = "enter"
        self.hummingbird_leaving = False
        # Horse-race scene.
        self.race: list[_Flutter] = []
        # Llama-pack scene.
        self.llamas: list[_Flutter] = []
        # Camel-caravan scene.
        self.camels: list[_Flutter] = []


def _pets_state(prompt: Any) -> _PetsState:
    state = getattr(prompt, "_penny_pets", None)
    if state is None:
        state = _PetsState()
        prompt._penny_pets = state
    return state


def _pets_questions(prompt: Any) -> bool:
    questions = getattr(prompt, "questions", None)
    return bool(questions is not None and (questions.focused or questions.routing))


def _pets_idle(prompt: Any) -> bool:
    """Whether the prompt waits for keyboard input: no draft, no editing, no menu holding the keys.

    A running turn does not end idle: the pets play while the working spinner spins as long as
    nobody is typing.
    """
    return (
        not prompt.buffer.text
        and getattr(prompt, "_editing", None) is None
        and getattr(prompt, "_suspended", 0) == 0
        and not _pets_questions(prompt)
    )


def _pets_typing(prompt: Any) -> bool:
    """Whether the user is entering text into an otherwise available prompt (a running turn included)."""
    return (
        bool(prompt.buffer.text)
        and getattr(prompt, "_editing", None) is None
        and getattr(prompt, "_suspended", 0) == 0
    )


def _pets_on_screen(state: _PetsState) -> bool:
    """Whether any prompt pet or scene prop is currently drawn."""
    return (
        state.visible
        or state.dog_x is not None
        or state.yarn_x is not None
        or state.cow_x is not None
        or state.mushroom_x is not None
        or state.critter_x is not None
        or state.ufo_x is not None
        or state.butterfly_x is not None
        or bool(state.flock)
        or state.hummingbird_x is not None
        or bool(state.race)
        or bool(state.llamas)
        or bool(state.camels)
    )


def _pets_clear(state: _PetsState) -> None:
    """Hide every prompt actor and return to the between-scenes idle state."""
    state.scene = None
    state.visible = False
    state.leaving = False
    state.dog_x = None
    state.dog_appear_at = None
    state.yarn_x = None
    state.yarn_roll_left = 0
    state.yarn_bat_until = 0.0
    state.yarn_leaving = False
    state.yarn_arrive_at = None
    state.cow_x = None
    state.cow_leaving = False
    state.mushroom_x = None
    state.critter_x = None
    state.critter_carrying = False
    state.critter_leaving = False
    state.critter_arrive_at = None
    state.ufo_x = None
    state.ufo_leaving = False
    state.butterfly_x = None
    state.butterfly_leaving = False
    state.flock = []
    state.flock_leaving = False
    state.race = []
    state.llamas = []
    state.camels = []
    state.hummingbird_x = None
    state.hummingbird_mode = "enter"
    state.hummingbird_hover_until = 0.0
    state.hummingbird_leaving = False
    state.next_appear = None


def _pet_style(module: ModuleType) -> str:
    return _style_sgr(module.theme, module.theme.WARNING)


def _pet_glyph(module: ModuleType, glyph: str) -> str:
    return f"{_pet_style(module)}{glyph}\x1b[0m"


def _pets_due(state: _PetsState, now: float) -> float | None:
    """When the prompt pets next need a tick, given the current clock."""
    times: list[float] = []
    if state.visible:
        times.append(state.next_step)
    if state.dog_x is not None and (state.leaving or not state.visible):
        times.append(state.dog_next_step)
    if state.visible and state.dog_appear_at is not None:
        times.append(state.dog_appear_at)
    if state.yarn_arrive_at is not None:
        times.append(state.yarn_arrive_at)
    if state.yarn_x is not None and (state.yarn_leaving or state.yarn_roll_left > 0):
        times.append(state.yarn_next_step)
    if state.yarn_bat_until > 0.0:
        times.append(state.yarn_bat_until)
    if state.cow_x is not None:
        if state.cow_leaving or state.cow_mode != "stand":
            times.append(state.cow_next_step)
        else:
            times.append(state.cow_stand_until)
            times.append(state.cow_next_moo)
            if state.cow_moo_until > 0.0:
                times.append(state.cow_moo_until)
    if (
        state.mushroom_x is not None
        and state.critter_x is None
        and state.critter_arrive_at is not None
    ):
        times.append(state.critter_arrive_at)
    if state.critter_x is not None:
        times.append(
            state.critter_pause_until
            if state.critter_pause_until > 0.0
            else state.critter_next_step
        )
    if state.ufo_x is not None:
        times.append(state.ufo_next_step)
    if state.butterfly_x is not None:
        times.append(state.butterfly_next_step)
    for flutter in state.flock:
        times.append(flutter.next_step)
    for horse in state.race:
        times.append(horse.next_step)
    for llama in state.llamas:
        times.append(llama.next_step)
    for camel in state.camels:
        times.append(camel.next_step)
    if state.hummingbird_x is not None:
        times.append(state.hummingbird_next_step)
        if state.hummingbird_mode == "hover":
            times.append(state.hummingbird_hover_until)
    if state.next_appear is not None:
        times.append(state.next_appear)
    future = [time for time in times if time > now]
    return min(future) if future else None


def _spawn_cat(state: _PetsState, now: float, width: int) -> None:
    rightmost = width - 2 - PET_WIDTH
    state.scene = "cat"
    state.next_appear = None
    state.visible = True
    state.leaving = False
    state.direction = ANIMAL_FACING
    state.x = rightmost
    state.next_step = now + state.rng.uniform(0.2, 0.6)
    state.dog_x = None
    state.dog_appear_at = (
        now + state.rng.uniform(*DOG_APPEAR_SECONDS)
        if state.dog_enabled and state.rng.random() < DOG_CHANCE
        else None
    )


def _spawn_cow(state: _PetsState, now: float, width: int) -> None:
    rightmost = width - 2 - PET_WIDTH
    low = max(3, rightmost // 4)
    high = max(low + 1, rightmost // 2)
    state.scene = "cow"
    state.next_appear = None
    state.cow_leaving = False
    state.cow_mode = "walk"
    state.cow_moo_until = 0.0
    state.cow_next_step = now + COW_STEP_SECONDS
    state.cow_x = rightmost
    state.cow_direction = ANIMAL_FACING
    state.cow_target = state.rng.randint(low, high)


def _spawn_mushroom(state: _PetsState, now: float, width: int) -> None:
    rightmost = width - 2 - PET_WIDTH
    margin = 6
    state.scene = "mushroom"
    state.next_appear = None
    state.mushroom_x = state.rng.randint(margin, max(margin, rightmost - margin))
    state.critter_x = None
    state.critter_glyph = state.rng.choice(CRITTER_GLYPHS)
    state.critter_direction = 1
    state.critter_carrying = False
    state.critter_leaving = False
    state.critter_pause_until = 0.0
    state.critter_next_step = 0.0
    state.critter_arrive_at = now + state.rng.uniform(*CRITTER_ARRIVE_SECONDS)


def _spawn_yarn(state: _PetsState, now: float, width: int) -> None:
    rightmost = width - 2 - PET_WIDTH
    margin = 5
    state.scene = "yarn"
    state.next_appear = None
    state.yarn_x = state.rng.randint(margin, max(margin, rightmost - margin))
    state.yarn_direction = 1
    state.yarn_roll_left = 0
    state.yarn_bat_until = 0.0
    state.yarn_leaving = False
    state.yarn_next_step = 0.0
    state.yarn_arrive_at = now + state.rng.uniform(*YARN_CAT_ARRIVE_SECONDS)
    state.visible = False
    state.leaving = False


def _spawn_ufo(state: _PetsState, now: float, width: int) -> None:
    """A UFO enters from one edge of the prompt and flies across it."""
    rightmost = width - 2 - PET_WIDTH
    state.scene = "ufo"
    state.next_appear = None
    state.ufo_leaving = False
    state.ufo_direction = 1 if state.rng.random() < 0.5 else -1
    state.ufo_x = 0 if state.ufo_direction > 0 else rightmost
    state.ufo_next_step = now + state.rng.uniform(*UFO_START_SECONDS)


def _spawn_butterfly(state: _PetsState, now: float, width: int) -> None:
    """One butterfly enters from one edge of the prompt and flutters across it."""
    rightmost = width - 2 - PET_WIDTH
    state.scene = "butterfly"
    state.next_appear = None
    state.butterfly_leaving = False
    state.butterfly_direction = 1 if state.rng.random() < 0.5 else -1
    state.butterfly_x = 0 if state.butterfly_direction > 0 else rightmost
    state.butterfly_next_step = now + state.rng.uniform(*BUTTERFLY_START_SECONDS)


def _spawn_flock(state: _PetsState, now: float, width: int) -> None:
    """A small flock of butterflies trails in from one edge, staggered behind the leader."""
    rightmost = width - 2 - PET_WIDTH
    spacing = PET_WIDTH + PET_GAP
    state.scene = "butterflies"
    state.next_appear = None
    state.flock_leaving = False
    state.flock_direction = 1 if state.rng.random() < 0.5 else -1
    count = state.rng.randint(*FLOCK_SIZE)
    state.flock = [
        _Flutter(
            (
                -spacing * index
                if state.flock_direction > 0
                else rightmost + spacing * index
            ),
            now + state.rng.uniform(*BUTTERFLY_START_SECONDS) + 0.12 * index,
        )
        for index in range(count)
    ]


def _spawn_hummingbird(state: _PetsState, now: float, width: int) -> None:
    """A hummingbird darts in from one edge, hovers mid-row, and zips on out the far side."""
    rightmost = width - 2 - PET_WIDTH
    low = max(2, rightmost // 5)
    high = max(low + 1, rightmost - 3)
    state.scene = "hummingbird"
    state.next_appear = None
    state.hummingbird_leaving = False
    state.hummingbird_mode = "enter"
    state.hummingbird_hover_until = 0.0
    state.hummingbird_direction = 1 if state.rng.random() < 0.5 else -1
    state.hummingbird_x = 0 if state.hummingbird_direction > 0 else rightmost
    state.hummingbird_target = state.rng.randint(low, high)
    state.hummingbird_next_step = now + state.rng.uniform(*HUMMINGBIRD_START_SECONDS)


def _spawn_race(state: _PetsState, now: float, width: int) -> None:
    """A pack of horses races across the prompt leftward, the way their glyph faces."""
    rightmost = width - 2 - PET_WIDTH
    state.scene = "race"
    state.next_appear = None
    count = state.rng.randint(*RACE_SIZE)
    state.race = [
        _Flutter(
            rightmost + RACE_SPACING * index,
            now + state.rng.uniform(0.05, 0.5) + 0.1 * index,
            state.rng.uniform(*RACE_PACE_RANGE),
        )
        for index in range(count)
    ]


def _spawn_llamas(state: _PetsState, now: float, width: int) -> None:
    """A small pack of llamas ambles in from the right edge and walks slowly left across the prompt."""
    rightmost = width - 2 - PET_WIDTH
    state.scene = "llamas"
    state.next_appear = None
    state.llamas = [
        _Flutter(
            rightmost + LLAMA_SPACING * index,
            now + state.rng.uniform(0.2, 0.6) + 0.35 * index,
            state.rng.uniform(*LLAMA_PACE_RANGE),
        )
        for index in range(state.rng.randint(*LLAMA_PACK_SIZE))
    ]


def _spawn_camels(state: _PetsState, now: float, width: int) -> None:
    """A slow caravan of camels enters from the right edge, bunched close together, and plods left."""
    rightmost = width - 2 - PET_WIDTH
    state.scene = "camels"
    state.next_appear = None
    state.camels = [
        _Flutter(
            rightmost + CAMEL_SPACING * index,
            now + state.rng.uniform(0.2, 0.6) + 0.25 * index,
            state.rng.uniform(*CAMEL_PACE_RANGE),
        )
        for index in range(state.rng.randint(*CAMEL_CARAVAN_SIZE))
    ]


def _start_scene(state: _PetsState, now: float, width: int) -> None:
    """Pick the next idle prompt scene; cats are the most frequent, then the rest in share."""
    if width < 16:
        _spawn_cat(state, now, width)
        return
    roll = state.rng.random()
    bounds = (
        (CAT_SCENE_CHANCE, _spawn_cat),
        (YARN_SCENE_CHANCE, _spawn_yarn),
        (COW_SCENE_CHANCE, _spawn_cow),
        (UFO_SCENE_CHANCE, _spawn_ufo),
        (BUTTERFLY_SCENE_CHANCE, _spawn_butterfly),
        (FLOCK_SCENE_CHANCE, _spawn_flock),
        (HUMMINGBIRD_SCENE_CHANCE, _spawn_hummingbird),
        (RACE_SCENE_CHANCE, _spawn_race),
        (LLAMA_SCENE_CHANCE, _spawn_llamas),
        (CAMEL_SCENE_CHANCE, _spawn_camels),
    )
    limit = 0.0
    for chance, spawn in bounds:
        limit += chance
        if roll < limit:
            spawn(state, now, width)
            return
    _spawn_mushroom(state, now, width)


def _pets_flee_right(state: _PetsState, now: float) -> None:
    """Typing sends forward-facing actors running right ahead of the text, and ends the left-facing animals' scenes."""
    if state.scene == "cat" or state.visible or state.dog_x is not None:
        # Cats and dogs only move the way they face (left), so typing ends the scene.
        state.visible = False
        state.dog_x = None
        state.dog_appear_at = None
        state.leaving = False
    if state.cow_x is not None:
        # Cows only walk the way they face (left), so typing ends the scene.
        state.cow_x = None
        state.cow_moo_until = 0.0
    if state.yarn_x is not None or state.scene == "yarn":
        # The yarn cat only walks the way it faces (left), so typing ends the scene.
        state.visible = False
        state.yarn_x = None
        state.yarn_roll_left = 0
        state.yarn_bat_until = 0.0
        state.yarn_arrive_at = None
        state.leaving = False
    if state.ufo_x is not None and not state.ufo_leaving:
        state.ufo_leaving = True
        state.ufo_direction = 1
        state.ufo_next_step = min(state.ufo_next_step, now)
    if state.butterfly_x is not None and not state.butterfly_leaving:
        state.butterfly_leaving = True
        state.butterfly_direction = 1
        state.butterfly_next_step = min(state.butterfly_next_step, now)
    if state.flock and not state.flock_leaving:
        state.flock_leaving = True
        state.flock_direction = 1
        for flutter in state.flock:
            flutter.next_step = min(flutter.next_step, now)
    if state.hummingbird_x is not None and not state.hummingbird_leaving:
        state.hummingbird_leaving = True
        state.hummingbird_direction = 1
        state.hummingbird_mode = "leave"
        state.hummingbird_next_step = min(state.hummingbird_next_step, now)
    if state.race:
        # Horses only run the way they face (leftward), so typing makes the race vanish
        # rather than driving them back the other way.
        state.race = []
    if state.llamas:
        # Llamas only walk the way they face (leftward), so typing makes the pack vanish.
        state.llamas = []
    if state.camels:
        # Camels only walk the way they face (leftward), so typing makes the caravan vanish.
        state.camels = []
    if (
        state.scene == "mushroom"
        or state.critter_x is not None
        or state.mushroom_x is not None
    ):
        if state.critter_x is not None:
            if state.mushroom_x is not None:
                state.critter_carrying = True
                state.mushroom_x = None
            if not state.critter_leaving:
                state.critter_leaving = True
                state.critter_direction = 1
                state.critter_pause_until = 0.0
                state.critter_next_step = min(state.critter_next_step, now)
        elif state.mushroom_x is not None:
            # Typing spooks a lone mushroom back underground before anyone arrives for it.
            state.mushroom_x = None
            state.critter_arrive_at = None
            state.scene = None
            state.next_appear = None


def _backing_step(x: int, rightmost: int, rng: Any, chance: float) -> bool:
    """Whether a left-facing animal hops one cell back toward its tail this tick, never off the right edge."""
    return x < rightmost and rng.random() < chance


def _advance_cat(state: _PetsState, now: float, width: int) -> bool:
    """The cat and its chasing dog walk left only — the way their glyphs face — with the odd small hop back."""
    rightmost = width - 2 - PET_WIDTH
    if not state.visible:
        if state.dog_x is not None:
            if now >= state.dog_next_step:
                state.dog_direction = ANIMAL_FACING
                state.dog_x += DOG_STEP * state.dog_direction
                state.dog_next_step = now + CHASE_SECONDS
                if state.dog_x <= 0:
                    state.dog_x = None
            if state.dog_x is None:
                _pets_clear(state)
                return False
            return True
        _pets_clear(state)
        return False
    if state.dog_x is not None:
        if now >= state.next_step:
            state.direction = ANIMAL_FACING
            state.dog_direction = ANIMAL_FACING
            room = state.dog_x >= state.x + 1 + PET_WIDTH + PET_GAP
            state.x += (
                1
                if room
                and _backing_step(state.x, rightmost, state.rng, CAT_BACK_CHANCE)
                else -1
            )
            if state.x <= 0:
                state.visible = False
            if state.visible:
                if _backing_step(state.dog_x, rightmost, state.rng, DOG_BACK_CHANCE):
                    state.dog_x += 1
                else:
                    state.dog_x = max(
                        state.dog_x - DOG_STEP, state.x + PET_WIDTH + PET_GAP
                    )
                state.dog_x = min(state.dog_x, rightmost)
            else:
                state.dog_x -= DOG_STEP
            state.next_step = now + CHASE_SECONDS
            state.dog_next_step = state.next_step
            if state.dog_x <= 0:
                state.dog_x = None
            if not state.visible and state.dog_x is None:
                _pets_clear(state)
                return False
        return True
    if state.dog_appear_at is not None and now >= state.dog_appear_at:
        if state.x + PET_WIDTH + PET_GAP <= rightmost:
            state.dog_appear_at = None
            state.dog_x = rightmost
            state.dog_direction = ANIMAL_FACING
            state.next_step = now + 0.15
            return True
    if now < state.next_step:
        return True
    if state.rng.random() < CAT_PAUSE_CHANCE:
        state.next_step = now + state.rng.uniform(*CAT_PAUSE_SECONDS)
        return True
    state.direction = ANIMAL_FACING
    state.x += (
        1 if _backing_step(state.x, rightmost, state.rng, CAT_BACK_CHANCE) else -1
    )
    state.next_step = now + state.rng.uniform(*CAT_WALK_SECONDS)
    if state.x <= 0:
        state.visible = False
    if not state.visible and state.dog_x is None:
        _pets_clear(state)
        return False
    return True


def _advance_cow(state: _PetsState, now: float, width: int) -> bool:
    """The cow walks left only — the way its glyph faces — with the odd small hop back, stands to moo, then leaves left."""
    rightmost = width - 2 - PET_WIDTH
    if state.cow_x is None:
        _pets_clear(state)
        return False
    if state.cow_mode == "walk":
        if now >= state.cow_next_step:
            state.cow_next_step = now + COW_STEP_SECONDS
            if (
                state.cow_x > state.cow_target
                and state.cow_x < rightmost
                and state.rng.random() < COW_BACK_CHANCE
            ):
                state.cow_x += 1
            elif state.cow_x != state.cow_target:
                state.cow_direction = ANIMAL_FACING
                state.cow_x += state.cow_direction
            if state.cow_x == state.cow_target:
                state.cow_mode = "stand"
                state.cow_stand_until = now + state.rng.uniform(*COW_STAND_SECONDS)
                state.cow_next_moo = now + 0.5
        return True
    if state.cow_mode == "stand":
        if state.cow_moo_until and now >= state.cow_moo_until:
            state.cow_moo_until = 0.0
        if now >= state.cow_next_moo:
            state.cow_moo_until = now + COW_MOO_SECONDS
            state.cow_next_moo = now + state.rng.uniform(*COW_MOO_GAP)
        if now >= state.cow_stand_until:
            state.cow_mode = "leave"
            state.cow_direction = ANIMAL_FACING
            state.cow_next_step = now + COW_STEP_SECONDS
            state.cow_moo_until = 0.0
        return True
    if now >= state.cow_next_step:
        state.cow_next_step = now + COW_STEP_SECONDS
        if state.cow_x < rightmost and state.rng.random() < COW_BACK_CHANCE:
            state.cow_x += 1
        else:
            state.cow_direction = ANIMAL_FACING
            state.cow_x += state.cow_direction
        if state.cow_x <= 0:
            _pets_clear(state)
            return False
    return True


def _advance_mushroom(state: _PetsState, now: float, width: int) -> bool:
    if state.mushroom_x is not None and state.critter_x is None:
        if state.critter_arrive_at is not None and now >= state.critter_arrive_at:
            state.critter_arrive_at = None
            rightmost = width - 2 - PET_WIDTH
            if state.mushroom_x < rightmost / 2:
                state.critter_x = 0
                state.critter_direction = 1
            else:
                state.critter_x = rightmost
                state.critter_direction = -1
            state.critter_next_step = now + 0.05
        return True
    if state.critter_x is None:
        _pets_clear(state)
        return False
    if state.critter_leaving:
        if now >= state.critter_next_step:
            state.critter_next_step = now + PET_LEAVE_SECONDS
            state.critter_x += PET_LEAVE_STEP
            if 2 + state.critter_x >= width:
                _pets_clear(state)
                return False
        return True
    if state.critter_pause_until > 0.0:
        if now >= state.critter_pause_until:
            state.critter_pause_until = 0.0
            state.critter_carrying = True
            state.mushroom_x = None
            if state.rng.random() < CRITTER_RETURN_CHANCE:
                # Sometimes the picker turns back and exits the way it came in.
                state.critter_direction = -state.critter_direction
            state.critter_next_step = now + 0.08
        return True
    if now < state.critter_next_step:
        return True
    if not state.critter_carrying:
        if state.mushroom_x is None:
            _pets_clear(state)
            return False
        target = (
            state.mushroom_x - PET_WIDTH - PET_GAP
            if state.critter_direction > 0
            else state.mushroom_x + PET_WIDTH + PET_GAP
        )
        if state.critter_x != target:
            state.critter_x += state.critter_direction
            state.critter_next_step = now + state.rng.uniform(*CRITTER_STEP_SECONDS)
        if state.critter_x == target:
            state.critter_pause_until = now + CRITTER_GRAB_SECONDS
        return True
    state.critter_x += state.critter_direction
    state.critter_next_step = now + state.rng.uniform(*CRITTER_STEP_SECONDS)
    if (state.critter_direction < 0 and state.critter_x <= 0) or (
        state.critter_direction > 0 and 2 + state.critter_x >= width
    ):
        _pets_clear(state)
        return False
    return True


def _advance_ufo(state: _PetsState, now: float, width: int) -> bool:
    if state.ufo_x is None:
        _pets_clear(state)
        return False
    if now < state.ufo_next_step:
        return True
    if state.ufo_leaving:
        state.ufo_next_step = now + PET_LEAVE_SECONDS
        state.ufo_x += PET_LEAVE_STEP
        if 2 + state.ufo_x >= width:
            _pets_clear(state)
            return False
        return True
    state.ufo_x += state.ufo_direction * UFO_STEP
    state.ufo_next_step = now + state.rng.uniform(*UFO_FLY_SECONDS)
    if (state.ufo_direction < 0 and state.ufo_x <= 0) or (
        state.ufo_direction > 0 and 2 + state.ufo_x >= width
    ):
        _pets_clear(state)
        return False
    return True


def _flutter_beat(x: int, direction: int, rng: Any, now: float) -> tuple[int, float]:
    """One butterfly beat: a cell onward, a flutter in place, or a cell of wander back."""
    if rng.random() < BUTTERFLY_PAUSE_CHANCE:
        return x, now + rng.uniform(*BUTTERFLY_PAUSE_SECONDS)
    if rng.random() < BUTTERFLY_BACK_CHANCE:
        return x - direction, now + rng.uniform(*BUTTERFLY_FLUTTER_SECONDS)
    return x + direction, now + rng.uniform(*BUTTERFLY_FLUTTER_SECONDS)


def _advance_butterfly(state: _PetsState, now: float, width: int) -> bool:
    if state.butterfly_x is None:
        _pets_clear(state)
        return False
    if now < state.butterfly_next_step:
        return True
    if state.butterfly_leaving:
        state.butterfly_next_step = now + PET_LEAVE_SECONDS
        state.butterfly_x += PET_LEAVE_STEP
        if 2 + state.butterfly_x >= width:
            _pets_clear(state)
            return False
        return True
    state.butterfly_x, state.butterfly_next_step = _flutter_beat(
        state.butterfly_x,
        state.butterfly_direction,
        state.rng,
        now,
    )
    if (state.butterfly_direction < 0 and state.butterfly_x <= 0) or (
        state.butterfly_direction > 0 and 2 + state.butterfly_x >= width
    ):
        _pets_clear(state)
        return False
    return True


def _advance_flock(state: _PetsState, now: float, width: int) -> bool:
    if not state.flock:
        _pets_clear(state)
        return False
    if state.flock_leaving:
        for flutter in state.flock:
            if now >= flutter.next_step:
                flutter.next_step = now + PET_LEAVE_SECONDS
                flutter.x += PET_LEAVE_STEP
        state.flock = [flutter for flutter in state.flock if 2 + flutter.x < width]
        if not state.flock:
            _pets_clear(state)
            return False
        return True
    remaining: list[_Flutter] = []
    for flutter in state.flock:
        if now >= flutter.next_step:
            flutter.x, flutter.next_step = _flutter_beat(
                flutter.x, state.flock_direction, state.rng, now
            )
        if (state.flock_direction < 0 and flutter.x <= 0) or (
            state.flock_direction > 0 and 2 + flutter.x >= width
        ):
            continue
        remaining.append(flutter)
    state.flock = remaining
    if not state.flock:
        _pets_clear(state)
        return False
    return True


def _advance_hummingbird(state: _PetsState, now: float, width: int) -> bool:
    if state.hummingbird_x is None:
        _pets_clear(state)
        return False
    if now < state.hummingbird_next_step:
        return True
    if state.hummingbird_leaving:
        state.hummingbird_next_step = now + PET_LEAVE_SECONDS
        state.hummingbird_x += PET_LEAVE_STEP
        if 2 + state.hummingbird_x >= width:
            _pets_clear(state)
            return False
        return True
    if state.hummingbird_mode == "hover":
        if now >= state.hummingbird_hover_until:
            state.hummingbird_mode = "leave"
            state.hummingbird_x = state.hummingbird_target
            state.hummingbird_next_step = now + state.rng.uniform(
                *HUMMINGBIRD_DART_SECONDS
            )
            return True
        # Hold station with one cell of wing hum back and forth.
        twin = (
            state.hummingbird_target + 1
            if 2 + state.hummingbird_target + 1 < width
            else state.hummingbird_target - 1
        )
        state.hummingbird_x = (
            twin
            if state.hummingbird_x == state.hummingbird_target
            else state.hummingbird_target
        )
        state.hummingbird_next_step = now + HUMMINGBIRD_HOVER_BEAT
        return True
    state.hummingbird_x += state.hummingbird_direction * HUMMINGBIRD_DART_STEP
    state.hummingbird_next_step = now + state.rng.uniform(*HUMMINGBIRD_DART_SECONDS)
    if state.hummingbird_mode == "enter" and (
        (
            state.hummingbird_direction > 0
            and state.hummingbird_x >= state.hummingbird_target
        )
        or (
            state.hummingbird_direction < 0
            and state.hummingbird_x <= state.hummingbird_target
        )
    ):
        state.hummingbird_x = state.hummingbird_target
        state.hummingbird_mode = "hover"
        state.hummingbird_hover_until = now + state.rng.uniform(
            *HUMMINGBIRD_HOVER_SECONDS
        )
        state.hummingbird_next_step = now + HUMMINGBIRD_HOVER_BEAT
        return True
    if (state.hummingbird_direction < 0 and state.hummingbird_x <= 0) or (
        state.hummingbird_direction > 0 and 2 + state.hummingbird_x >= width
    ):
        _pets_clear(state)
        return False
    return True


def _advance_race(state: _PetsState, now: float, width: int) -> bool:
    """The horses gallop left only — the way their glyph faces — and leave off the left edge."""
    if not state.race:
        _pets_clear(state)
        return False
    remaining: list[_Flutter] = []
    for horse in state.race:
        if now >= horse.next_step:
            step = 2 if state.rng.random() < RACE_SURGE_CHANCE else 1
            horse.x -= step
            horse.next_step = now + state.rng.uniform(*RACE_GALLOP_SECONDS) * horse.pace
        if horse.x <= 0:
            continue
        remaining.append(horse)
    state.race = remaining
    if not state.race:
        _pets_clear(state)
        return False
    return True


def _advance_llamas(state: _PetsState, now: float, width: int) -> bool:
    """The llamas amble left only — the way their glyph faces — pausing now and then to graze."""
    if not state.llamas:
        _pets_clear(state)
        return False
    remaining: list[_Flutter] = []
    for llama in state.llamas:
        if now >= llama.next_step:
            if state.rng.random() < LLAMA_GRAZE_CHANCE:
                llama.next_step = (
                    now + state.rng.uniform(*LLAMA_GRAZE_SECONDS) * llama.pace
                )
            else:
                llama.x -= 1
                llama.next_step = (
                    now + state.rng.uniform(*LLAMA_STEP_SECONDS) * llama.pace
                )
        if llama.x <= 0:
            continue
        remaining.append(llama)
    state.llamas = remaining
    if not state.llamas:
        _pets_clear(state)
        return False
    return True


def _advance_camels(state: _PetsState, now: float, width: int) -> bool:
    """The caravan plods left only — the way the camels face — keeping close together as it pauses now and then."""
    if not state.camels:
        _pets_clear(state)
        return False
    ordered = sorted(state.camels, key=lambda one: one.x)
    ahead_of = {
        id(camel): ordered[index - 1]
        for index, camel in enumerate(ordered)
        if index > 0
    }
    behind_of = {
        id(camel): ordered[index + 1]
        for index, camel in enumerate(ordered)
        if index + 1 < len(ordered)
    }
    remaining: list[_Flutter] = []
    for camel in state.camels:
        if now >= camel.next_step:
            ahead = ahead_of.get(id(camel))
            behind = behind_of.get(id(camel))
            ahead_gap = camel.x - ahead.x if ahead is not None else 0
            behind_gap = behind.x - camel.x if behind is not None else 0
            too_close = ahead is not None and ahead_gap <= CAMEL_MIN_GAP
            straggling = ahead is not None and ahead_gap >= CAMEL_MAX_GAP
            behind_waits = behind is not None and behind_gap >= CAMEL_MAX_GAP
            if too_close or behind_waits:
                # Hold this tick so the caravan closes up instead of drifting apart.
                camel.next_step = (
                    now + state.rng.uniform(*CAMEL_STEP_SECONDS) * camel.pace
                )
            elif not straggling and state.rng.random() < CAMEL_PAUSE_CHANCE:
                camel.next_step = (
                    now + state.rng.uniform(*CAMEL_PAUSE_SECONDS) * camel.pace
                )
            else:
                camel.x -= 1
                camel.next_step = (
                    now + state.rng.uniform(*CAMEL_STEP_SECONDS) * camel.pace
                )
        if camel.x <= 0:
            continue
        remaining.append(camel)
    state.camels = remaining
    if not state.camels:
        _pets_clear(state)
        return False
    return True


def _advance_yarn(state: _PetsState, now: float, width: int) -> bool:
    """The yarn cat enters from the right, facing left, and bats the ball leftward until both leave."""
    rightmost = width - 2 - PET_WIDTH
    if state.yarn_x is None and not state.visible:
        _pets_clear(state)
        return False
    if not state.visible:
        if (
            state.yarn_x is not None
            and state.yarn_arrive_at is not None
            and now >= state.yarn_arrive_at
        ):
            state.yarn_arrive_at = None
            state.x = rightmost
            state.direction = ANIMAL_FACING
            state.visible = True
            state.leaving = False
            state.next_step = now + 0.1
        return state.visible or state.yarn_x is not None
    if state.yarn_x is None:
        # The ball rolled off the left edge; the cat trots after it and leaves the same side.
        if now >= state.next_step:
            state.next_step = now + state.rng.uniform(*CAT_WALK_SECONDS)
            state.direction = ANIMAL_FACING
            state.x += (
                1
                if _backing_step(state.x, rightmost, state.rng, CAT_BACK_CHANCE)
                else -1
            )
            if state.x <= 0:
                _pets_clear(state)
                return False
        return True
    if state.yarn_bat_until > 0.0:
        if now >= state.yarn_bat_until:
            state.yarn_bat_until = 0.0
            state.yarn_direction = 1 if state.yarn_x > state.x else -1
            state.yarn_roll_left = state.rng.randint(*YARN_ROLL_CELLS)
            state.yarn_next_step = now + YARN_ROLL_SECONDS
        return True
    if state.yarn_roll_left > 0:
        if now >= state.yarn_next_step:
            state.yarn_next_step = now + YARN_ROLL_SECONDS
            state.yarn_x += state.yarn_direction
            state.yarn_roll_left -= 1
            if (state.yarn_direction < 0 and state.yarn_x <= 0) or (
                state.yarn_direction > 0 and 2 + state.yarn_x >= width
            ):
                state.yarn_x = None
                state.direction = ANIMAL_FACING
                state.next_step = now + state.rng.uniform(*CAT_WALK_SECONDS)
        return True
    if now < state.next_step:
        return True
    if state.x > state.yarn_x:
        if state.x - state.yarn_x <= PET_WIDTH + PET_GAP:
            state.yarn_bat_until = now + CAT_BAT_SECONDS
            state.next_step = state.yarn_bat_until
        else:
            state.direction = ANIMAL_FACING
            state.x += (
                1
                if _backing_step(state.x, rightmost, state.rng, CAT_BACK_CHANCE)
                else -1
            )
            state.next_step = now + state.rng.uniform(*CAT_WALK_SECONDS)
    elif state.yarn_x - state.x <= PET_WIDTH + PET_GAP:
        state.yarn_bat_until = now + CAT_BAT_SECONDS
        state.next_step = state.yarn_bat_until
    else:
        # A cat past the yarn still heads left, the way its glyph faces.
        state.direction = ANIMAL_FACING
        state.x -= 1
        if state.x <= 0:
            _pets_clear(state)
            return False
        state.next_step = now + state.rng.uniform(*CAT_WALK_SECONDS)
    return True


def _pets_advance(prompt: Any, module: ModuleType) -> bool:
    """Move the idle prompt scene's actors on the editor's tick, returning whether anything is on screen."""
    state = _pets_state(prompt)
    now = prompt.clock()
    width = max(1, prompt.console.size[0])
    idle = _pets_idle(prompt)
    typing = _pets_typing(prompt)
    if not idle and not typing:
        if state.scene is not None or _pets_on_screen(state):
            _pets_clear(state)
        state.next_appear = None
        return False
    if typing:
        _pets_flee_right(state, now)
    if state.scene == "yarn":
        return _advance_yarn(state, now, width)
    if state.scene == "cow":
        return _advance_cow(state, now, width)
    if state.scene == "mushroom":
        return _advance_mushroom(state, now, width)
    if state.scene == "ufo":
        return _advance_ufo(state, now, width)
    if state.scene == "butterfly":
        return _advance_butterfly(state, now, width)
    if state.scene == "butterflies":
        return _advance_flock(state, now, width)
    if state.scene == "hummingbird":
        return _advance_hummingbird(state, now, width)
    if state.scene == "race":
        return _advance_race(state, now, width)
    if state.scene == "llamas":
        return _advance_llamas(state, now, width)
    if state.scene == "camels":
        return _advance_camels(state, now, width)
    if state.scene == "cat":
        return _advance_cat(state, now, width)
    if not idle:
        state.next_appear = None
        return False
    if state.next_appear is None:
        state.next_appear = now + state.rng.uniform(*CAT_APPEAR_SECONDS)
    if now >= state.next_appear and width >= 12:
        state.next_appear = None
        _start_scene(state, now, width)
    return _pets_on_screen(state)


def _pets_overlay(
    prompt: Any,
    module: ModuleType,
    row: str,
    marker: str,
    width: int,
) -> str:
    """Draw the prompt scene's actors on the draft row, running ahead of any text just typed."""
    state = getattr(prompt, "_penny_pets", None)
    if state is None or not _pets_on_screen(state):
        return row
    if (
        getattr(prompt, "_suspended", 0)
        or getattr(prompt, "_editing", None) is not None
    ):
        return row
    typing = _pets_typing(prompt)
    if not typing and not _pets_idle(prompt):
        return row
    now = prompt.clock()
    row_visible = module.visible_length(row)
    ahead = row_visible - 1 if typing else 0

    # Bring the running state in line with text entered since the last tick.
    if state.scene == "cow":
        if state.cow_x is not None and typing:
            # Cows only walk the way they face (left); typing ends the scene on the spot.
            state.cow_x = None
            state.cow_moo_until = 0.0
            return row
    elif state.scene == "cat":
        if typing:
            # Cats and dogs only move the way they face (left); typing ends the scene on the spot.
            state.visible = False
            state.dog_x = None
            state.dog_appear_at = None
            return row
    elif state.scene == "mushroom":
        if typing and state.critter_x is None:
            return row
        if state.critter_x is not None and (state.critter_leaving or typing):
            state.critter_leaving = True
            state.critter_direction = 1
            if state.mushroom_x is not None:
                state.critter_carrying = True
                state.mushroom_x = None
            if typing:
                state.critter_next_step = min(state.critter_next_step, now)
            state.critter_x = max(state.critter_x, ahead)
    elif state.scene == "yarn":
        if typing:
            # The yarn cat only walks the way it faces (left); typing ends the scene on the spot.
            state.visible = False
            state.yarn_x = None
            state.yarn_roll_left = 0
            state.yarn_bat_until = 0.0
            state.yarn_arrive_at = None
            return row
    elif state.scene == "ufo":
        if state.ufo_x is not None and (state.ufo_leaving or typing):
            state.ufo_leaving = True
            state.ufo_direction = 1
            if typing:
                state.ufo_next_step = min(state.ufo_next_step, now)
            state.ufo_x = max(state.ufo_x, ahead)
    elif state.scene == "butterfly":
        if state.butterfly_x is not None and (state.butterfly_leaving or typing):
            state.butterfly_leaving = True
            state.butterfly_direction = 1
            if typing:
                state.butterfly_next_step = min(state.butterfly_next_step, now)
            state.butterfly_x = max(state.butterfly_x, ahead)
    elif state.scene == "butterflies":
        if state.flock and (state.flock_leaving or typing):
            state.flock_leaving = True
            state.flock_direction = 1
            for flutter in state.flock:
                if typing:
                    flutter.next_step = min(flutter.next_step, now)
            if typing:
                # Shift the whole flock so even the trailing butterfly leads the text.
                shift = max(0, ahead - min(flutter.x for flutter in state.flock))
                for flutter in state.flock:
                    flutter.x += shift
    elif state.scene == "hummingbird":
        if state.hummingbird_x is not None and (state.hummingbird_leaving or typing):
            state.hummingbird_leaving = True
            state.hummingbird_direction = 1
            state.hummingbird_mode = "leave"
            if typing:
                state.hummingbird_next_step = min(state.hummingbird_next_step, now)
            state.hummingbird_x = max(state.hummingbird_x, ahead)
    elif state.scene == "race" and typing:
        # Horses only run the way they face; typing ends the race on the spot.
        state.race = []
        return row
    elif state.scene == "llamas" and typing:
        # Llamas only walk the way they face; typing ends the walk on the spot.
        state.llamas = []
        return row
    elif state.scene == "camels" and typing:
        # Camels only walk the way they face; typing ends the caravan on the spot.
        state.camels = []
        return row

    style = _pet_style(module)

    def glyph(ch: str) -> str:
        return f"{style}{ch}\x1b[0m"

    items: list[tuple[int, str]] = []
    loose: list[tuple[int, str]] = []
    if state.visible:
        items.append((state.x, glyph(CAT_GLYPH)))
    if state.dog_x is not None:
        items.append((state.dog_x, glyph(DOG_GLYPH)))
    if state.yarn_x is not None:
        items.append((state.yarn_x, glyph(YARN_GLYPH)))
    if state.cow_x is not None:
        items.append((state.cow_x, glyph(COW_GLYPH)))
        if not state.cow_leaving and now < state.cow_moo_until:
            if state.cow_x >= 4:
                loose.append((state.cow_x - 4, glyph(MOO_TEXT)))
            else:
                loose.append((state.cow_x + PET_WIDTH + 1, glyph(MOO_TEXT)))
    if state.scene == "mushroom":
        if state.critter_x is not None:
            critter = glyph(state.critter_glyph)
            if state.critter_carrying:
                mushroom = glyph(MUSHROOM_GLYPH)
                if state.critter_direction < 0:
                    items.append((state.critter_x - PET_WIDTH, mushroom + critter))
                else:
                    items.append((state.critter_x, critter + mushroom))
            else:
                items.append((state.critter_x, critter))
        if state.mushroom_x is not None:
            items.append((state.mushroom_x, glyph(MUSHROOM_GLYPH)))
    if state.ufo_x is not None:
        items.append((state.ufo_x, glyph(UFO_GLYPH)))
    if state.butterfly_x is not None:
        items.append((state.butterfly_x, glyph(BUTTERFLY_GLYPH)))
    if state.scene == "butterflies":
        for flutter in sorted(state.flock, key=lambda one: one.x):
            items.append((flutter.x, glyph(BUTTERFLY_GLYPH)))
    if state.hummingbird_x is not None:
        items.append((state.hummingbird_x, glyph(HUMMINGBIRD_GLYPH)))
    if state.scene == "race":
        for horse in sorted(state.race, key=lambda one: one.x):
            items.append((horse.x, glyph(HORSE_GLYPH)))
    if state.scene == "llamas":
        for llama in sorted(state.llamas, key=lambda one: one.x):
            items.append((llama.x, glyph(LLAMA_GLYPH)))
    if state.scene == "camels":
        for camel in sorted(state.camels, key=lambda one: one.x):
            items.append((camel.x, glyph(CAMEL_GLYPH)))
    items.sort()
    if not items:
        return row
    if items[0][0] <= 0:
        # A glyph at the field's first column takes the cursor's cell.
        composed, col = f"{marker}\x1b[0m ", 2
    else:
        composed, col = row, row_visible
    spans: list[tuple[int, int]] = []
    placements: list[tuple[int, str, int]] = []
    for x, text in items:
        glyph_width = module.visible_length(text)
        target = 2 + x
        if x < 0 or target < col or target >= width:
            continue
        spans.append((target, target + glyph_width))
        placements.append((target, text, glyph_width))
    for x, text in sorted(loose):
        glyph_width = module.visible_length(text)
        target = 2 + x
        if x < 0 or target < col or target >= width:
            continue
        if any(target < end and start < target + glyph_width for start, end in spans):
            continue
        spans.append((target, target + glyph_width))
        placements.append((target, text, glyph_width))
    placements.sort()
    for target, text, glyph_width in placements:
        if target < col or target >= width:
            continue
        composed += " " * (target - col) + text
        col = target + glyph_width
    return module.truncate(composed, width)


FOOTER_FIELD_WEIGHTS: dict[str, int] = {
    "model": 16,
    "workspace": 24,
    "permissions": 14,
    "context": 16,
    "output": 12,
    "cost": 8,
    "activity": 18,
    "plugins": 28,
    "updates": 10,
    "live": 10,
    "queued": 12,
    "assistant_age": 12,
}
FOOTER_FIELD_DEFAULT_WEIGHT = 12


def _footer_column_widths(
    naturals: list[int], weights: list[int], available: int
) -> list[int]:
    """Fixed, terminal-scaled columns, borrowing from columns with slack so text fits."""
    if not naturals:
        return []
    total_weight = max(1, sum(weights))
    widths = [
        max(natural, available * weight // total_weight)
        for natural, weight in zip(naturals, weights, strict=True)
    ]
    excess = sum(widths) - available
    while excess > 0:
        donors = [
            (width - natural, index)
            for index, (width, natural) in enumerate(zip(widths, naturals, strict=True))
            if width > natural
        ]
        if not donors:
            break
        donors.sort(reverse=True)
        room, index = donors[0]
        take = min(room, excess)
        widths[index] -= take
        excess -= take
    deficit = available - sum(widths)
    for index in range(len(widths)):
        if deficit <= 0:
            break
        widths[index] += 1
        deficit -= 1
    return widths


def _centered_field(
    module: ModuleType, fragments: list[tuple[str, str]], width: int
) -> list[tuple[str, str]]:
    """Center a field's styled fragments inside its fixed column width."""
    text_len = sum(module.cell_len(text) for _, text in fragments)
    pad = max(0, width - text_len)
    left = pad // 2
    right = pad - left
    row: list[tuple[str, str]] = []
    if left:
        row.append((module.theme.MUTED, " " * left))
    row.extend(fragments)
    if right:
        row.append((module.theme.MUTED, " " * right))
    return row


def _fixed_footer_row(
    module: ModuleType,
    fields: dict[str, list[tuple[str, str]]],
    order: list[str],
    width: int,
    fallback: list[tuple[str, str]],
) -> list[tuple[str, str]]:
    """Fill the footer width with centered fixed-fraction columns, ` | ` separated."""
    visible: list[tuple[str, list[tuple[str, str]]]] = []
    for name in order:
        fragments = [(role, text) for role, text in fields[name] if text]
        if fragments:
            visible.append((name, fragments))
    if not visible:
        return fallback
    separators = 3 * (len(visible) - 1)
    available = width - separators
    naturals = [
        sum(module.cell_len(text) for _, text in fragments) for _, fragments in visible
    ]
    if available < sum(naturals):
        return fallback
    weights = [
        FOOTER_FIELD_WEIGHTS.get(name, FOOTER_FIELD_DEFAULT_WEIGHT)
        for name, _ in visible
    ]
    widths = _footer_column_widths(naturals, weights, available)
    row: list[tuple[str, str]] = []
    for index, ((_, fragments), column) in enumerate(zip(visible, widths, strict=True)):
        if index:
            row.append((module.theme.MUTED, " | "))
        row.extend(_centered_field(module, fragments, column))
    return row


def _patch_status(module: ModuleType) -> None:
    """Shorten the footer token labels and lay its fields out as fixed-width columns."""
    original_fields = module.Status._fields

    def _fields(self: Any) -> Any:
        fields, shorter = original_fields(self)
        context = fields.get("context")
        if context:
            fields["context"] = [
                fragment
                for fragment in context
                if not (
                    fragment[0] == module.theme.MUTED
                    and fragment[1].strip() == "tokens"
                )
            ]
        output = fields.get("output")
        if output:
            fields["output"] = [
                (module.theme.MUTED, "streamed: "),
                output[0],
            ]
        return fields, shorter

    original_toolbar = module.Status.toolbar

    def toolbar(self: Any, *, width: int | None = None) -> Any:
        if width is None:
            return original_toolbar(self, width=None)
        (fields, shorter), order = self._fields(), self.fields()
        row = module._join(fields, order)
        for step, name in module.Status.FIT_STEPS:
            if sum(module.cell_len(text) for _, text in row) <= width:
                break
            fields[name] = shorter[name] if step == "shorten" else []
            row = module._join(fields, order)
        return _fixed_footer_row(module, fields, order, width, row)

    module.Status._fields = _fields
    module.Status.toolbar = toolbar


def _patch_control_hints(module: ModuleType) -> None:
    """Label newline with its configured binding (Shift+Enter by default) instead of always naming Ctrl+J."""
    hints = getattr(module, "ControlHints", None)
    if not callable(getattr(hints, "_composer_key", None)):
        return

    def _composer_key(self: Any, action: Any) -> Any:
        if action == "steer" and self.ctrl_enter_steers:
            return "ctrl-enter"
        return module.canonical_key(self.bindings.key(action))

    hints._composer_key = _composer_key


def _patch_live_prompt(module: ModuleType) -> None:
    """Working title coloured by activity, white prompt rules (top and bottom), green prompt marker, and idle prompt pets.

    The compact key legend rides the bottom rule's right edge; the stock separate hint row is removed
    (`PENNY_PROMPT_HINTS=0` restores it).
    """
    theme = module.theme
    prompt = getattr(module, "LivePrompt", None)
    original_title = getattr(prompt, "_working_title", None)
    original_frame = getattr(prompt, "frame", None)

    if callable(original_title):

        def _working_title(self: Any, width: int, *, muted: str) -> str:
            title = original_title(self, width, muted=muted)
            head = "─ Working "
            if not title.startswith(head):
                return title
            glyph_style = _style_sgr(theme, theme.MUTED)
            rule = _rule_style(theme)
            tail = title[len(head) :]
            accent = theme.sgr(theme.ACCENT)
            tail = tail.removeprefix(accent)
            split = "\x1b[0m" + muted
            if split in tail:
                glyph_part, rest = tail.split(split, 1)
                return f"{rule}─ Working {glyph_style}{glyph_part}\x1b[0m{rule}{rest}{rule}"
            return f"{rule}─ Working {glyph_style}{tail}{rule}"

        prompt._working_title = _working_title

    original_bottom = getattr(prompt, "_bottom_rule", None)

    if callable(original_bottom):

        def _bottom_rule(
            self: Any,
            width: int,
            *,
            shell_mode: bool,
            interactive: bool,
            rule_color: str,
            muted: str,
        ) -> str:
            row = original_bottom(
                self,
                width,
                shell_mode=shell_mode,
                interactive=interactive,
                rule_color=rule_color,
                muted=muted,
            )
            if shell_mode:
                return row
            rule = _rule_style(theme)
            if rule and muted and row.startswith(muted):
                white_row = rule + row[len(muted) :]
            else:
                white_row = row
            if not _prompt_hints_enabled():
                return white_row
            fragments = _compact_input_hints(self)
            if not fragments:
                return white_row
            return _fit_bottom_bar_hint(
                _bottom_rule_status(row),
                fragments,
                width,
                rule=rule or "",
                muted=muted,
                reset="\x1b[0m",
                visible_length=module.visible_length,
            )

        prompt._bottom_rule = _bottom_rule

    pets_enabled = os.environ.get("PENNY_CAT") != "0"

    if callable(original_frame):

        def frame(self: Any) -> tuple[str, ...]:
            rows = list(original_frame(self))
            width = max(1, self.console.size[0])
            muted = theme.sgr(theme.MUTED)
            reset = "\x1b[0m"
            rule = _rule_style(theme)
            marker_prefix = f"{theme.sgr(theme.ACCENT)}❯"
            prompt_marker = f"{_style_sgr(theme, f'bold {theme.SUCCESS}')}❯"
            shell_prefix = f"{theme.sgr(theme.ACCENT)}!"
            shell_marker = f"{_style_sgr(theme, f'bold {SHELL_VIOLET}')}!"
            draft_index: int | None = None
            draft_marker = ""
            shell_mode = False
            shell_prefix_fn = getattr(module, "_shell_prefix", None)
            if callable(shell_prefix_fn):
                buffer = getattr(self, "buffer", None)
                if buffer is not None:
                    try:
                        prefix = shell_prefix_fn(buffer.text)
                        shell_mode = bool(
                            prefix[0] if isinstance(prefix, tuple) else prefix
                        )
                    except AttributeError, TypeError:
                        shell_mode = False
            for index, row in enumerate(rows):
                if not self.interrupts.active and row == f"{muted}{'─' * width}{reset}":
                    rows[index] = f"{rule}{'─' * width}{reset}"
                elif row.startswith(marker_prefix):
                    rows[index] = prompt_marker + row[len(marker_prefix) :]
                    draft_index, draft_marker = index, prompt_marker
                elif row.startswith(shell_prefix):
                    shell_mode = True
                    rows[index] = shell_marker + row[len(shell_prefix) :]
                    draft_index, draft_marker = index, shell_marker
            if pets_enabled and draft_index is not None:
                rows[draft_index] = _pets_overlay(
                    self, module, rows[draft_index], draft_marker, width
                )
            if _prompt_hints_enabled() and not shell_mode:
                _remove_stock_hint_row(rows, self, width, muted=muted, reset=reset)
            return tuple(rows)

        prompt.frame = frame

    original_tick = getattr(prompt, "tick", None)
    if callable(original_tick):

        def tick(self: Any) -> float:
            _pulse_dots()
            state = getattr(self, "_penny_pets", None)
            was_visible = bool(
                pets_enabled and state is not None and _pets_on_screen(state)
            )
            shown = pets_enabled and _pets_advance(self, module)
            if was_visible or shown:
                self._animated_at = self.clock()
            wait = original_tick(self)
            state = getattr(self, "_penny_pets", None)
            if pets_enabled and state is not None:
                due = _pets_due(state, self.clock())
                if due is not None:
                    # Hit the pets' next step (or the end of a pause) exactly, instead of on the 0.1 s repaint.
                    wait = min(wait, max(0.02, due - self.clock()))
            return wait

        prompt.tick = tick


def _patch_terminal_status(module: ModuleType) -> None:
    """Report working as indeterminate so iTerm2 animates the tab ring instead of filling it solid."""
    if callable(getattr(module, "_plan_progress_percent", None)):
        module._plan_progress_percent = lambda _items: None


def _patch_prompt_surface(module: ModuleType) -> None:
    """Paint the transcript scroll hint on the composer's top rule in the rule colour."""
    original = getattr(module, "_show_scrolled_hint", None)
    if not callable(original):
        return
    theme = module.theme

    def _paint(frame: Any, y: int, text: str, x: int) -> None:
        hint = f"{_rule_style(theme)}{text}\x1b[0m"
        frame.region(module.Rect(0, y, frame.width, 1)).ansi(x, 0, hint)

    def _fallback(frame: Any, *, top: int, keyboard: Any) -> bool:
        rules = [
            y
            for y in range(top, frame.height)
            if frame.row_text(y) == "─" * frame.width
        ]
        y = rules[-1] if rules else top - 1
        text = module.scrolled_hint(width=frame.width, keyboard=keyboard)
        if not text:
            return False
        _paint(frame, y, text, max(0, frame.width - module.visible_length(text)))
        return y < top

    def _show_scrolled_hint(frame: Any, *, top: int, keyboard: Any) -> bool:
        if not _prompt_hints_enabled():
            return _fallback(frame, top=top, keyboard=keyboard)
        rule_y: int | None = None
        for y in range(frame.height - 1, top, -1):
            row = frame.row_text(y)
            if not row.startswith(("❯ ", "! ", "!! ")):
                continue
            if y - 1 >= top and frame.row_text(y - 1).startswith("─"):
                rule_y = y - 1
                break
        if rule_y is None:
            return _fallback(frame, top=top, keyboard=keyboard)
        title_row = frame.row_text(rule_y).rstrip("─").rstrip()
        title_len = module.visible_length(title_row)
        max_hint = frame.width - title_len - 3
        if max_hint < 1:
            return False
        text = module.scrolled_hint(width=max_hint + 2, keyboard=keyboard)
        trimmed = text.strip()
        if not trimmed:
            return False
        length = module.visible_length(trimmed)
        if length > max_hint:
            return False
        x = frame.width - length - 1
        if x < 0:
            return False
        _paint(frame, rule_y, f" {trimmed}", x)
        return False

    module._show_scrolled_hint = _show_scrolled_hint


TASK_SUMMARY_CHARS = 160
_TASK_PURPOSE_RE = re.compile(
    r"^[ \t]*(?:#[ \t]*)?(?:purpose|goal|summary|title|task|question)[ \t]*[:\-–—][ \t]*(.+?)[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _task_summary(task: str, *, limit: int = TASK_SUMMARY_CHARS) -> str:
    """A task's first `Purpose:` line, or else its first sentence, cleaned and clipped."""
    match = _TASK_PURPOSE_RE.search(task)
    if match is not None:
        summary = " ".join(match.group(1).split())
    else:
        flat = " ".join(task.split())
        summary = re.split(r"(?<=[.!?])\s", flat, maxsplit=1)[0]
    if len(summary) > limit:
        summary = f"{summary[: limit - 1].rstrip()}…"
    return summary


def _task_display_name(module: ModuleType, agent_name: str) -> str:
    """Display name for a task's agent, across Pax versions that renamed its helper."""
    display = getattr(module, "_display_name", None)
    if callable(display):
        return display(agent_name)
    report = getattr(module, "task_report_agent", None)
    if callable(report):
        return report(agent_name)
    if agent_name == "self":
        return "general-purpose"
    return module.terminal_text(agent_name, keep="")


TOKEN_CACHE_TTL_SECONDS = 2.0
"""How long a running task's cached token total is reused between live-panel paints."""


def _format_tokens(total: object) -> str:
    """Compact token count, or ``''`` for zero/unknown.

    ``< 1000`` -> ``{N} tok``, ``< 1_000_000`` -> ``{X.Y}k tok`` (one decimal
    place), otherwise ``{X.Y}m tok``. One helper for both /tasks rows.
    """
    if isinstance(total, bool) or not isinstance(total, (int, float)):
        return ""
    if total <= 0:
        return ""
    if total < 1000:
        return f"{int(total)} tok"
    if total < 1_000_000:
        return f"{total / 1000:.1f}k tok"
    return f"{total / 1_000_000:.1f}m tok"


def _usage_total(usage: object) -> int | None:
    """``RunUsage.total_tokens`` as an int, or ``None`` when unavailable."""
    total = getattr(usage, "total_tokens", None)
    if isinstance(total, bool) or not isinstance(total, (int, float)):
        return None
    return int(total)


def _read_task_tokens(module: ModuleType, tasks: Any, record: Any) -> int | None:
    """One guarded read of a task's token total from the task catalog."""
    usage: object = None
    usage_reader = getattr(tasks, "_usage", None)
    if callable(usage_reader):
        try:
            usage = usage_reader(record)
        except AttributeError, KeyError, TypeError, ValueError:
            usage = None
    if usage is None:
        info_reader = getattr(tasks, "info", None)
        if callable(info_reader):
            try:
                info = info_reader(record)
            except AttributeError, KeyError, TypeError, ValueError:
                info = None
            usage = getattr(info, "usage", None) if info is not None else None
    if usage is None:
        usage = getattr(record, "usage", None)
    return _usage_total(usage)


def _task_usage_total(module: ModuleType, tasks: Any, record: Any) -> int | None:
    """Cached token total for a task, keyed by id and generation.

    ``_panel_row`` runs on every live-panel paint; for a running task the
    catalog's usage read walks the record's message history. The total is
    cached per ``(id, generation)``; a settled task's value is kept, a
    running task's is refreshed at most every ``TOKEN_CACHE_TTL_SECONDS``.
    A generation change clears the stale entry. Missing attributes yield
    ``None`` so the token suffix is simply omitted.
    """
    ident = getattr(record, "id", None)
    if not isinstance(ident, str):
        return None
    generation = getattr(record, "generation", 0)
    cache = getattr(tasks, "_penny_token_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        try:
            tasks._penny_token_cache = cache
        except AttributeError:
            return _read_task_tokens(module, tasks, record)
    key = (ident, generation)
    for existing in [k for k in cache if k[0] == ident and k != key]:
        cache.pop(existing, None)
    running = getattr(record, "status", None) == "running"
    cached = cache.get(key)
    if cached is not None and (
        not running or time.monotonic() - cached[0] < TOKEN_CACHE_TTL_SECONDS
    ):
        return cached[1]
    total = _read_task_tokens(module, tasks, record)
    if total is not None:
        cache[key] = (time.monotonic(), total)
    return total


def _cell_len(module: ModuleType, text: str) -> int:
    """Terminal cell width of ``text`` (Pax's helper if exposed, else rich.cells)."""
    measure = getattr(module, "cell_len", None)
    if callable(measure):
        return int(measure(text))
    from rich.cells import cell_len

    return cell_len(text)


def _patch_tasks(module: ModuleType) -> None:
    """Colour task rows, summarise task briefs, add a spacer below the panel, and colour background tools."""
    theme = module.theme
    tasks = getattr(module, "Tasks", None)

    original_rows = getattr(tasks, "rows", None)
    if callable(original_rows):

        def rows(self: Any, glyph: str) -> tuple[str, ...]:
            panel_rows = original_rows(self, glyph)
            return (*panel_rows, "") if panel_rows else panel_rows

        tasks.rows = rows

    if callable(getattr(tasks, "_panel_row", None)):

        def _panel_row(
            self: Any, record: Any, records: Any, *, depth: int, now: float, glyph: str
        ) -> str:
            descendants = sum(self._descends(child, record.id) for child in records)
            activity = self.progress.get(
                record.id, module.Status(activity="starting")
            ).activity
            state = activity.removeprefix("running: ").removeprefix("tool: ")
            state = state if record.status == "running" else record.outcome
            end = now if record.finished_at is None else record.finished_at
            elapsed = module.format_duration(
                end - record.started_at, started_at=record.started_at
            )
            name = _task_display_name(module, record.agent_name)
            mode = "background" if record.background else "foreground"
            suffix = f" · {descendants} descendants" if descendants else ""
            if record.status == "running":
                state_style = _style_sgr(theme, _activity_colour(theme, activity))
            else:
                role = (
                    theme.WARNING
                    if record.outcome in ("cancelled", "interrupted")
                    else theme.ERROR
                )
                state_style = _style_sgr(theme, role)
            muted = theme.sgr(theme.MUTED)
            marker = glyph if record.status == "running" else "!"
            marker_style = muted if record.status == "running" else state_style
            id_style = _task_accent_sgr(theme, record.id)
            if id_style == muted:
                id_part = f"{muted}[{record.id[:8]}] "
            else:
                # Brackets stay chrome; only the id takes the task accent.
                id_part = f"\x1b[22m{muted}[{id_style}{record.id[:8]}{muted}] "
            name_style = _style_sgr(theme, _task_name_colour(theme, name))
            tokens = _format_tokens(_task_usage_total(module, self, record))
            token_segment = f" · {tokens}" if tokens else ""
            return (
                f"{'  ' * depth}{marker_style}{marker} {name_style}{name} "
                f"{id_part}{elapsed} · {mode}{token_segment} · "
                f"{state_style}{module.terminal_text(state or '')}{muted}{suffix}\x1b[0m"
            )

        tasks._panel_row = _panel_row

    if callable(getattr(tasks, "_tool_panel_row", None)):

        def _tool_panel_row(self: Any, call: Any, *, glyph: str) -> str:
            style = _style_sgr(theme, _tool_colour(theme, call.tool_name))
            muted = theme.sgr(theme.MUTED)
            clean_name = module.terminal_text(call.tool_name, keep="")
            clean_id = module.terminal_text(call.call_id[:8], keep="")
            return (
                f"{muted}{glyph} {style}{clean_name} "
                f"{muted}[{clean_id}] · background\x1b[0m"
            )

        tasks._tool_panel_row = _tool_panel_row

    if callable(getattr(tasks, "_panel_hint", None)):

        def _panel_hint(
            self: Any, *, has_tasks: bool = True, hint_tools: Any = ()
        ) -> str:
            key = _style_sgr(theme, f"bold {SHELL_VIOLET}")
            muted = theme.sgr(theme.MUTED)
            can_background = bool(hint_tools) or any(
                record.backgroundable for record in self._foreground_tasks()
            )
            if not has_tasks:
                target = (
                    f" {module.terminal_text(hint_tools[0].tool_name, keep='')}"
                    if len(hint_tools) == 1
                    else ""
                )
                return f"{key}Ctrl+B{muted} background{target}\x1b[0m"
            hint = f"{key}/tasks{muted} inspect"
            if can_background:
                hint += f" · {key}Ctrl+B{muted} background"
            return hint + "\x1b[0m"

        tasks._panel_hint = _panel_hint

    original_task_row = getattr(module, "task_row", None)
    if callable(original_task_row):

        def task_row(
            event: Any,
            *,
            model_name: str | None = None,
            show_model: bool = True,
            started_at: float | None = None,
        ) -> Any:
            started = getattr(module, "DelegationStartedEvent", None)
            shown = event
            if started is not None and isinstance(event, started):
                summary = _task_summary(event.task)
                if summary:
                    shown = replace(event, task=f"· {summary}")
            row = original_task_row(
                shown,
                model_name=model_name,
                show_model=show_model,
                started_at=started_at,
            )
            if row is not None and started is not None and isinstance(event, started):
                name = _task_display_name(module, event.agent_name)
                if name == "general-purpose":
                    row.stylize(_task_name_colour(theme, name), 2, 2 + len(name))
                task_id = getattr(event, "task_id", None) or ""
                accent = getattr(theme, "task_accent", None)
                start = len(name) + 4
                id_len = min(len(task_id), 8) if isinstance(task_id, str) else 0
                if (
                    _task_attribution_enabled()
                    and callable(accent)
                    and id_len
                    and start + id_len <= len(row.plain)
                ):
                    row.stylize(accent(task_id), start, start + id_len)
            return row

        module.task_row = task_row

    original_question_row = getattr(module, "question_row", None)
    asked = getattr(module, "TaskQuestionAskedEvent", None)
    if callable(original_question_row) and asked is not None:

        def _style_question_row(row: Any, event: Any) -> Any:
            if row is None:
                return row
            task_id = getattr(event, "task_id", None) or ""
            accent = getattr(theme, "task_accent", None)
            if (
                not _task_attribution_enabled()
                or not callable(accent)
                or not isinstance(task_id, str)
                or not task_id
            ):
                return row
            name = _task_display_name(module, event.agent_name)
            start = len(name) + 4
            id_len = min(len(task_id), 8)
            if start + id_len <= len(row.plain):
                row.stylize(accent(task_id), start, start + id_len)
            return row

        def question_row(event: Any) -> Any:
            if not isinstance(event, asked):
                return original_question_row(event)
            summary = _task_summary(event.question)
            if not summary:
                return _style_question_row(original_question_row(event), event)
            return _style_question_row(
                original_question_row(replace(event, question=summary)), event
            )

        module.question_row = question_row


def _patch_task_view(module: ModuleType) -> None:
    """Colour `/tasks` rows by task type, with general-purpose and shell handled.

    Note: this patch replaces its targets unconditionally (it is not guarded
    like `_patch_tasks`); the new usage reads use guarded `getattr` access so
    a Pax change that drops a field omits the token suffix instead of failing.
    """
    theme = module.theme

    def _row_lines(
        row: Any, *, selected: bool, frame: str, width: int
    ) -> tuple[str, str]:
        if isinstance(row, module.ToolRow):
            return _tool_row_lines(
                row.tool, selected=selected, frame=frame, width=width
            )
        info = row.info
        running = info.status == "running"
        if running:
            glyph = frame
            colour_style = _style_sgr(theme, _activity_colour(theme, info.activity))
            glyph_style = theme.sgr(theme.MUTED)
            state_style = colour_style
        else:
            glyph, role = module._SETTLED.get(info.outcome or "", ("✗", theme.ERROR))
            glyph_style = _style_sgr(theme, role)
            state_style = glyph_style
        indent = "  " * row.depth
        marker = (
            f"{_style_sgr(theme, theme.ACCENT)}❯{module._RESET}" if selected else " "
        )
        age = module.format_duration(
            (
                (info.finished_at or module.datetime.now(module.UTC)) - info.started_at
            ).total_seconds(),
            started_at=info.started_at.timestamp(),
        )
        name = module.terminal_text(f"{info.agent} {info.id[:8]}", keep="")
        gap = " " * max(1, width - len(indent) - len(name) - len(age) - 4)
        name_style = _style_sgr(theme, _task_name_colour(theme, info.agent))
        muted_gap = theme.sgr(theme.MUTED)
        id_style = _task_accent_sgr(theme, info.id)
        if id_style == muted_gap:
            head_name = f"{name_style}{name}"
        else:
            agent_text = module.terminal_text(info.agent, keep="")
            id_text = module.terminal_text(info.id[:8], keep="")
            # The name may be bold; reset intensity so the id keeps the plain accent.
            head_name = f"{name_style}{agent_text} \x1b[22m{id_style}{id_text}"
        head = (
            f"{marker}{indent} {glyph_style}{glyph} {head_name}"
            f"{muted_gap}{gap}{age}{module._RESET}"
        )
        state = info.activity if running else info.outcome or info.status
        mode = " · bg" if running and info.background else ""
        safe_state = module.terminal_text(state, keep="")
        tokens = _format_tokens(_usage_total(getattr(info, "usage", None)))
        token_suffix = f" · {tokens}" if tokens else ""
        too_long = (
            _cell_len(module, f"{indent}    {safe_state}{mode}{token_suffix}") > width
        )
        if token_suffix and too_long:
            # The 34-column sidebar wins: omit the suffix before overflowing it.
            token_suffix = ""
        muted = theme.sgr(theme.MUTED) if token_suffix else ""
        return (
            head,
            (
                f"{indent}    {state_style}{safe_state}{mode}"
                f"{muted}{token_suffix}{module._RESET}"
            ),
        )

    def _tool_row_lines(
        tool: Any, *, selected: bool, frame: str, width: int
    ) -> tuple[str, str]:
        running = tool.status == "running"
        family_style = _style_sgr(theme, _tool_colour(theme, tool.tool_name))
        if running:
            glyph = frame
            glyph_style = theme.sgr(theme.MUTED)
            state_style = family_style
        else:
            glyph, role = module._SETTLED.get(tool.outcome or "", ("✗", theme.ERROR))
            glyph_style = _style_sgr(theme, role)
            state_style = glyph_style
        marker = (
            f"{_style_sgr(theme, theme.ACCENT)}❯{module._RESET}" if selected else " "
        )
        age = module.format_duration(
            (tool.finished_at or module.time.time()) - tool.started_at,
            started_at=tool.started_at,
        )
        name = module.terminal_text(f"{tool.tool_name} {tool.id[:8]}", keep="")
        gap = " " * max(1, width - len(name) - len(age) - 4)
        head = (
            f"{marker} {glyph_style}{glyph} {family_style}{name}"
            f"{theme.sgr(theme.MUTED)}{gap}{age}{module._RESET}"
        )
        state = "tool · bg" if running else f"tool · {tool.outcome or tool.status}"
        return (
            head,
            f"    {state_style}{module.terminal_text(state, keep='')}{module._RESET}",
        )

    module._row_lines = _row_lines
    module._tool_row_lines = _tool_row_lines


def _patch_task_reports(module: ModuleType) -> None:
    """Colour the task [id] in a single delivered report's header line with the task accent."""
    theme = module.theme
    original = getattr(module, "_header_line", None)
    if not callable(original):
        return

    def _header_line(
        reports: Any, *, width: int, interactive: bool, expanded: bool
    ) -> Any:
        row = original(reports, width=width, interactive=interactive, expanded=expanded)
        if row is None or len(reports) != 1 or not _task_attribution_enabled():
            return row
        state = reports[0]
        task_id = getattr(state, "task_id", None) or ""
        accent = getattr(theme, "task_accent", None)
        if not isinstance(task_id, str) or not task_id or not callable(accent):
            return row
        agent = getattr(state, "agent", None) or ""
        start = 2 + len(agent) + 2
        end = start + len(task_id)
        if row.plain[start:end] != task_id:
            return row
        row.stylize(accent(task_id), start, end)
        return row

    module._header_line = _header_line


def _patch_plain_diff(module: ModuleType) -> None:
    """Draw diffs on near-black rows: bold + / -, syntax text, removed lines dimmed."""
    from termflow.ansi.color import bg_color, fg_color
    from termflow.ansi.utils import visible, visible_length
    from termflow.diff.renderer import ANSI_SGR_RE, BOLD_ON, RESET, DiffRenderer

    theme = module
    dark_delete, dark_add = "#1A1416", "#1E2620"
    light_delete, light_add = "#F7ECEC", "#E9F3EA"

    def pair() -> tuple[str, str]:
        palette = theme.current()
        if palette is not None:
            try:
                red, green, blue = (
                    int(palette.bg[index : index + 2], 16) for index in (1, 3, 5)
                )
                if 0.299 * red + 0.587 * green + 0.114 * blue > 128:
                    return light_delete, light_add
            except AttributeError, TypeError, ValueError:
                pass
            return dark_delete, dark_add
        if theme.light_background() is not None:
            return light_delete, light_add
        return dark_delete, dark_add

    class PlainDiffRenderer(DiffRenderer):
        def __init__(self, *, highlighter: Any, width: int | None = None) -> None:
            super().__init__(highlighter=highlighter)
            self.width = width

        def _paint(self, ansi_text: str, background: str) -> str:
            bg = bg_color(background)
            reasserted = ANSI_SGR_RE.sub(lambda match: match.group(0) + bg, ansi_text)
            painted = f"{bg}{reasserted}{RESET}"
            if self.width:
                cells = visible_length(visible(painted).expandtabs())
                padding = " " * (-cells % self.width)
                if padding:
                    painted = f"{painted}{bg}{padding}{RESET}"
            return painted

        def render_line(self, line: Any, language: str = "text") -> str | None:
            if line.kind == "header":
                if not self.show_headers:
                    return None
                return f"\x1b[2m{line.raw}{RESET}"
            if not line.raw:
                return ""
            delete_bg, add_bg = pair()
            if line.kind == "add":
                marker = f"{BOLD_ON}{fg_color(theme.color(theme.SUCCESS))}+ {RESET}"
                return self._paint(marker + self._highlight(line, language), add_bg)
            if line.kind == "remove":
                marker = f"{BOLD_ON}{fg_color(theme.color(theme.ERROR))}- {RESET}"
                dim = "\x1b[2m"
                text = ANSI_SGR_RE.sub(
                    lambda match: match.group(0) + dim,
                    self._highlight(line, language),
                )
                return self._paint(marker + dim + text, delete_bg)
            return f"  {self._highlight(line, language)}"

    original = module.diff_renderer

    def diff_renderer(*, width: int | None = None) -> Any:
        rendered = original(width=width)
        return PlainDiffRenderer(highlighter=rendered.highlighter, width=width)

    module.diff_renderer = diff_renderer


def _load_splash() -> tuple[list[str], int, int, float] | None:
    """Read pre-rendered ASCII splash frames, or None to keep Pax's own splash."""
    if os.environ.get("PENNY_SPLASH_VIDEO") == "0":
        return None
    source = os.environ.get("PENNY_SPLASH_FRAMES") or os.environ.get(
        "PENNY_WELCOME_FRAMES"
    )
    path = Path(source or SPLASH_FRAMES).expanduser()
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
    return frames, cols, rows, float(fps)


def _env_int(name: str, default: int) -> int:
    """A positive integer from `name`, or `default` when unset or invalid."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def _diff_limits() -> tuple[int, int, int]:
    """Diff event chars, source chars, and line pairs, from the environment or the defaults."""
    event_chars = _env_int("PENNY_DIFF_EVENT_CHARS", DEFAULT_DIFF_EVENT_CHARS)
    source_chars = _env_int("PENNY_DIFF_SOURCE_CHARS", 4 * event_chars)
    line_pairs = _env_int("PENNY_DIFF_LINE_PAIRS", DEFAULT_DIFF_LINE_PAIRS)
    return event_chars, source_chars, line_pairs


def _patch_diff_events(module: ModuleType) -> None:
    """Raise the file-system event diff limits, so a normal file edit is not cut or skipped."""
    event_chars, source_chars, _ = _diff_limits()
    module.MAX_EVENT_DIFF_CHARS = event_chars
    module.MAX_DIFF_SOURCE_CHARS = source_chars


def _patch_diff_changes(module: ModuleType) -> None:
    """Raise the limits read by `unified_diff`, including its line-pair guard."""
    event_chars, source_chars, line_pairs = _diff_limits()
    module.MAX_EVENT_DIFF_CHARS = event_chars
    module.MAX_DIFF_SOURCE_CHARS = source_chars
    module._MAX_DIFF_LINE_PAIRS = line_pairs


def _patch_diff_toolset(module: ModuleType) -> None:
    """Raise the byte cap above which the old file text is not decoded for a diff."""
    _, source_chars, _ = _diff_limits()
    if hasattr(module, "MAX_DIFF_SOURCE_CHARS"):
        module.MAX_DIFF_SOURCE_CHARS = source_chars
    module._DIFF_SOURCE_BYTES = 4 * source_chars


def _iterm_terminal() -> bool:
    """Whether the terminal speaks iTerm2's inline image protocol."""
    return (
        os.environ.get("TERM_PROGRAM") == "iTerm.app"
        or os.environ.get("LC_TERMINAL") == "iTerm2"
    )


def _load_splash_gif() -> tuple[str, int, int, int, int] | None:
    """Read Penny's animated-GIF splash as base64, or None to keep the text frames.

    iTerm2 decodes an animated GIF lazily in a sandboxed worker, roughly 25ms per
    frame at 400px wide; the hold budgets 50ms per frame for headroom. iTerm2
    draws Kitty graphics still images but ignores Kitty animation frames, so the
    pixel GIF plays on iTerm2 by default; PENNY_SPLASH_GIF=0 leaves the
    lightweight colored frames, `1` uses the active option's splash.gif, and any
    other value is a path.
    """
    source = os.environ.get("PENNY_SPLASH_GIF")
    if (
        os.environ.get("PENNY_SPLASH_VIDEO") == "0"
        or source == "0"
        or not _iterm_terminal()
    ):
        return None
    path = Path(SPLASH_GIF if source in (None, "", "1") else source).expanduser()
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) < 13 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return None
    width = int.from_bytes(data[6:8], "little")
    height = int.from_bytes(data[8:10], "little")
    if width <= 0 or height <= 0:
        return None
    encoded = base64.b64encode(data).decode("ascii")
    return encoded, len(data), width, height, _gif_stats(data)[1]


def _kitty_terminal() -> bool:
    """Whether the terminal animates Kitty graphics frames (Kitty and Ghostty)."""
    program = os.environ.get("TERM_PROGRAM", "")
    return program in ("kitty", "ghostty") or os.environ.get("TERM") in (
        "xterm-kitty",
        "xterm-ghostty",
    )


def _load_splash_kitty() -> tuple[list[str], int, int, int] | None:
    """Read Penny's Kitty graphics splash frames, or None to keep the text frames."""
    if (
        os.environ.get("PENNY_SPLASH_VIDEO") == "0"
        or os.environ.get("PENNY_SPLASH_KITTY") == "0"
        or not _kitty_terminal()
    ):
        return None
    source = os.environ.get("PENNY_SPLASH_KITTY")
    path = Path(source or SPLASH_KITTY).expanduser()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(data, dict):
        return None
    frames = data.get("frames")
    width = data.get("width")
    height = data.get("height")
    fps = data.get("fps", 10.0)
    if (
        not isinstance(frames, list)
        or not frames
        or not all(isinstance(frame, str) for frame in frames)
        or not isinstance(width, int)
        or isinstance(width, bool)
        or width <= 0
        or not isinstance(height, int)
        or isinstance(height, bool)
        or height <= 0
    ):
        return None
    if not isinstance(fps, (int, float)) or isinstance(fps, bool) or fps <= 0:
        fps = 10.0
    gap_ms = max(1, round(1000 / fps))
    return frames, width, height, gap_ms


def _kitty_transmit(metadata: str, payload: str) -> str:
    """Chunk one Kitty graphics command into APC G escape codes."""
    if not payload:
        return f"\x1b_G{metadata}\x1b\\"
    chunks = [
        payload[start : start + KITTY_CHUNK]
        for start in range(0, len(payload), KITTY_CHUNK)
    ]
    last = len(chunks) - 1
    parts: list[str] = []
    for index, chunk in enumerate(chunks):
        more = 0 if index == last else 1
        if index == 0:
            head = f"{metadata},m={more}"
        elif metadata.startswith("a=f,"):
            head = f"a=f,m={more},q=2"
        else:
            head = f"m={more},q=2"
        parts.append(f"\x1b_G{head};{chunk}\x1b\\")
    return "".join(parts)


def _kitty_splash_sequence(frames: list[str], image_id: int, gap_ms: int) -> str:
    """The Kitty graphics sequences that upload and loop the splash animation."""
    parts = [
        _kitty_transmit(f"a=t,f=100,i={image_id},q=2", frames[0]),
    ]
    for frame in frames[1:]:
        parts.append(
            _kitty_transmit(f"a=f,f=100,i={image_id},z={gap_ms},X=1,q=2", frame)
        )
    parts.append(f"\x1b_Ga=a,i={image_id},r=1,z={gap_ms},q=2\x1b\\")
    parts.append(f"\x1b_Ga=a,i={image_id},s=3,v=1,q=2\x1b\\")
    return "".join(parts)


def _splash_gif_sequence(encoded: str, data_size: int, cols: int, rows: int) -> str:
    """An iTerm2 MultipartFile sequence drawing the GIF in a cols×rows box."""
    parts = [
        (
            "\x1b]1337;MultipartFile="
            f"inline=1;size={data_size};width={cols};height={rows}\x07"
        )
    ]
    for start in range(0, len(encoded), ITERM_IMAGE_CHUNK):
        chunk = encoded[start : start + ITERM_IMAGE_CHUNK]
        parts.append(f"\x1b]1337;FilePart={chunk}\x07")
    parts.append("\x1b]1337;FileEnd\x07")
    return "".join(parts)


def _splash_box(
    size: Any, preferred_cols: int, width: int, height: int
) -> tuple[int, int] | None:
    """Fit the GIF's aspect ratio into the terminal, in cells."""
    cols = min(preferred_cols or 100, size.columns)
    rows = max(1, round(cols * height / width * 0.5))
    if rows > size.lines:
        rows = size.lines
        cols = max(1, round(rows * 2 * width / height))
    if cols < 8 or rows < 2 or cols > size.columns or rows > size.lines:
        return None
    return cols, rows


def _splash_frame_wait(elapsed: float, fps: float) -> float:
    """Seconds to sleep until the next splash frame is due, capped for stop()."""
    next_frame = (int(elapsed * fps) + 1) / fps
    return min(max(next_frame - elapsed, 0.001), 0.05)


def _gif_clip_seconds(seconds: float, frames: int) -> float:
    """The GIF's displayed length plus its decoder/transfer budget."""
    return seconds + frames * ITERM_GIF_DECODE_PER_FRAME + ITERM_GIF_DECODE_BASE


def _splash_hold_seconds(clip_seconds: float) -> float:
    """Minimum seconds the splash stays up: PENNY_SPLASH_HOLD, or the clip length."""
    raw = os.environ.get("PENNY_SPLASH_HOLD")
    if raw is None or raw == "" or raw.lower() == "auto":
        hold = clip_seconds
    else:
        try:
            hold = float(raw)
        except ValueError:
            hold = clip_seconds
    if not hold > 0:
        return 0.0
    return min(hold, 300.0)


def _splash_log(message: str) -> None:
    """Append a startup-splash note to /tmp/penny-splash-debug.log when PENNY_SPLASH_DEBUG=1."""
    if os.environ.get("PENNY_SPLASH_DEBUG") != "1":
        return
    try:
        with open("/tmp/penny-splash-debug.log", "a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%H:%M:%S')} pid={os.getpid()} {message}\n")
    except OSError:
        pass


def _preload_modules() -> None:
    """Import the plugins' heavy SDKs on a background thread while the splash is up."""
    started = time.monotonic()
    _splash_log(f"preload start: {', '.join(PRELOAD_MODULES)}")
    for name in PRELOAD_MODULES:
        module_started = time.monotonic()
        try:
            importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001 -- an optional dependency may be absent; Pax reports it on load
            _splash_log(
                f"preload {name} failed in {time.monotonic() - module_started:.2f}s: {exc}"
            )
        else:
            _splash_log(f"preload {name} in {time.monotonic() - module_started:.2f}s")
    _splash_log(f"preload finished in {time.monotonic() - started:.2f}s")


def _start_preload() -> None:
    """Start the background preload once, before the splash stops on the real screen."""
    global _preload_thread
    with _preload_lock:
        if _preload_thread is not None:
            return
        _preload_thread = threading.Thread(
            target=_preload_modules, name="penny-pax-preload"
        )
        _preload_thread.start()


def _gif_stats(data: bytes) -> tuple[float, int]:
    """Animated-GIF duration in seconds and frame count, from its frame delays."""
    if len(data) < 13 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return 0.0, 0
    packed = data[10]
    pos = 13
    if packed & 0x80:
        pos += 3 * (1 << ((packed & 0x07) + 1))
    total = 0
    frames = 0
    delay = 0
    while pos < len(data):
        marker = data[pos]
        pos += 1
        if marker == 0x3B:
            break
        if marker == 0x21:
            if pos >= len(data):
                break
            label = data[pos]
            pos += 1
            if label == 0xF9 and pos + 5 <= len(data) and data[pos] == 4:
                delay = int.from_bytes(data[pos + 2 : pos + 4], "little")
            while pos < len(data):
                size = data[pos]
                pos += 1 + size
                if size == 0:
                    break
        elif marker == 0x2C:
            if pos + 9 > len(data):
                break
            image_packed = data[pos + 8]
            pos += 9
            if image_packed & 0x80:
                pos += 3 * (1 << ((image_packed & 0x07) + 1))
            if pos >= len(data):
                break
            pos += 1
            while pos < len(data):
                size = data[pos]
                pos += 1 + size
                if size == 0:
                    break
            total += delay or 10
            frames += 1
            delay = 0
        else:
            break
    return total / 100.0, frames


def _gif_play_once(data: bytes) -> bytes:
    """Return `data` so the animated GIF plays once and rests on its last frame.

    iTerm2 ignores a GIF's loop count and repeats frames on its final cumulative
    delay (`iTermAnimatedImageInfo`), so extend the last frame's delay to the
    16-bit ceiling and drop the NETSCAPE loop extension. Static GIFs are left
    untouched.
    """
    if len(data) < 13 or data[:6] not in (b"GIF87a", b"GIF89a"):
        return data
    packed = data[10]
    pos = 13
    if packed & 0x80:
        pos += 3 * (1 << ((packed & 0x07) + 1))
    frames = 0
    pending_delay: int | None = None
    final_delay: int | None = None
    loop_extension: tuple[int, int] | None = None
    while pos < len(data):
        marker = data[pos]
        pos += 1
        if marker == 0x3B:
            break
        if marker == 0x21 and pos < len(data):
            label = data[pos]
            pos += 1
            start = pos - 2
            if label == 0xF9 and pos + 5 <= len(data) and data[pos] == 4:
                pending_delay = pos + 2
            elif (
                label == 0xFF
                and pos + 12 <= len(data)
                and data[pos] == 0x0B
                and data[pos + 1 : pos + 12] == b"NETSCAPE2.0"
            ):
                end = pos
                while end < len(data):
                    size = data[end]
                    end += 1 + size
                    if size == 0:
                        break
                loop_extension = (start, end)
            while pos < len(data):
                size = data[pos]
                pos += 1 + size
                if size == 0:
                    break
        elif marker == 0x2C:
            if pos + 9 > len(data):
                break
            final_delay = pending_delay
            pending_delay = None
            image_packed = data[pos + 8]
            pos += 9
            if image_packed & 0x80:
                pos += 3 * (1 << ((image_packed & 0x07) + 1))
            if pos >= len(data):
                break
            pos += 1
            while pos < len(data):
                size = data[pos]
                pos += 1 + size
                if size == 0:
                    break
            frames += 1
        else:
            break
    if frames < 2 or final_delay is None:
        return data
    out = bytearray(data)
    out[final_delay : final_delay + 2] = GIF_ONE_SHOT_FINAL_DELAY.to_bytes(2, "little")
    if loop_extension is not None:
        start, end = loop_extension
        del out[start:end]
    return bytes(out)


def _gif_seconds(data: bytes) -> float:
    """Animated-GIF duration in seconds, from its graphic-control frame delays."""
    return _gif_stats(data)[0]


def _patch_splash_frames(
    module: ModuleType,
    splash: tuple[list[str], int, int, float],
    original_frame: Callable[..., str],
    original_run: Callable[..., None],
) -> None:
    """Replay Penny's pre-rendered ASCII frames in Pax's Splash."""
    frames, cols, rows, fps = splash

    def render(self: Any, index: int) -> str:
        size = self._size
        left = max(0, (size.columns - cols) // 2)
        top = max(1, (size.lines - rows) // 2 + 1)
        return f"\x1b[{top};1H" + indent(frames[index], " " * left)

    def frame(self: Any, phase: int) -> str:
        size = self._size
        if cols > size.columns or rows > size.lines:
            return original_frame(self, phase)
        started = getattr(self, "_penny_splash_started", None)
        if started is None:
            started = time.monotonic()
            self._penny_splash_started = started
        index = int((time.monotonic() - started) * fps) % len(frames)
        return render(self, index)

    def run(self: Any) -> None:
        size = self._size
        if cols > size.columns or rows > size.lines:
            original_run(self)
            return
        try:
            self._stream.write("\x1b[?1049h\x1b[?25l\x1b[2J")
            started = time.monotonic()
            self._penny_splash_started = started
            index = -1
            while not self._stop.is_set():
                elapsed = time.monotonic() - started
                current = int(elapsed * fps) % len(frames)
                if current != index:
                    index = current
                    self._stream.write(
                        "\x1b[?2026h" + render(self, index) + "\x1b[?2026l"
                    )
                    self._stream.flush()
                # Sleep to the next frame boundary (bounded so stop() stays responsive),
                # so the animation advances on time instead of on a fixed poll interval.
                self._stop.wait(_splash_frame_wait(time.monotonic() - started, fps))
        except OSError:
            pass

    module.Splash.frame = frame
    module.Splash._run = run


def _patch_splash_gif(
    module: ModuleType,
    gif: tuple[str, int, int, int],
    preferred_cols: int,
    original_run: Callable[..., None],
) -> None:
    """Draw Penny's one-shot GIF inline (iTerm2), with the text frames as fallback."""
    encoded, data_size, width, height, _frames = gif
    raw = base64.b64decode(encoded)
    one_shot = _gif_play_once(raw)
    if one_shot is not raw:
        encoded = base64.b64encode(one_shot).decode("ascii")
        data_size = len(one_shot)

    def run(self: Any) -> None:
        size = self._size
        box = _splash_box(size, preferred_cols, width, height)
        if box is None:
            original_run(self)
            return
        cols, rows = box
        left = max(0, (size.columns - cols) // 2)
        top = max(1, (size.lines - rows) // 2 + 1)
        try:
            self._penny_splash_started = time.monotonic()
            self._stream.write(
                "\x1b[?1049h\x1b[?25l\x1b[2J"
                "\x1b[?2026h"
                f"\x1b[{top};{left + 1}H"
                + _splash_gif_sequence(encoded, data_size, cols, rows)
                + "\x1b[?2026l"
            )
            self._stream.flush()
            while not self._stop.is_set():
                self._stop.wait(0.05)
        except OSError:
            pass

    module.Splash._run = run


def _patch_splash_kitty(
    module: ModuleType,
    kitty: tuple[list[str], int, int, int],
    preferred_cols: int,
    original_run: Callable[..., None],
) -> None:
    """Loop Penny's Kitty graphics animation, with the text frames as fallback."""
    frames, width, height, gap_ms = kitty
    sequence = _kitty_splash_sequence(frames, KITTY_IMAGE_ID, gap_ms)

    def run(self: Any) -> None:
        size = self._size
        box = _splash_box(size, preferred_cols, width, height)
        if box is None:
            original_run(self)
            return
        cols, rows = box
        left = max(0, (size.columns - cols) // 2)
        top = max(1, (size.lines - rows) // 2 + 1)
        place = (
            f"\x1b[{top};{left + 1}H"
            f"\x1b_Ga=p,i={KITTY_IMAGE_ID},c={cols},r={rows},C=1,q=2\x1b\\"
        )
        remove = f"\x1b_Ga=d,d=I,i={KITTY_IMAGE_ID},q=2\x1b\\"
        try:
            self._penny_splash_started = time.monotonic()
            self._stream.write("\x1b[?1049h\x1b[?25l\x1b[2J\x1b[?2026h")
            self._stream.write(sequence + place + "\x1b[?2026l")
            self._stream.flush()
            while not self._stop.is_set():
                self._stop.wait(0.05)
            self._stream.write(remove)
            self._stream.flush()
        except OSError:
            pass

    module.Splash._run = run


def _patch_splash(module: ModuleType) -> None:
    """Replace the startup splash with Penny's GIF, Kitty animation, or frames."""
    splash = _load_splash()
    gif = _load_splash_gif()
    kitty = _load_splash_kitty()
    if splash is None and gif is None and kitty is None:
        return
    original_frame = getattr(module.Splash, "frame", None)
    original_run = getattr(module.Splash, "_run", None)
    if not callable(original_frame) or not callable(original_run):
        return
    fallback_run = original_run
    preferred_cols = 0
    if splash is not None:
        preferred_cols = splash[1]
        _patch_splash_frames(module, splash, original_frame, original_run)
        fallback_run = module.Splash._run
    if gif is not None:
        _patch_splash_gif(module, gif, preferred_cols, fallback_run)
    elif kitty is not None:
        _patch_splash_kitty(module, kitty, preferred_cols, fallback_run)
    clip_seconds = 0.0
    if gif is not None:
        seconds, frames = _gif_stats(base64.b64decode(gif[0]))
        clip_seconds = _gif_clip_seconds(seconds, frames)
    elif kitty is not None:
        clip_seconds = len(kitty[0]) * kitty[3] / 1000
    elif splash is not None:
        clip_seconds = len(splash[0]) / splash[3]
    original_start = getattr(module.Splash, "start", None)
    if callable(original_start):

        def start(self: Any) -> None:
            original_start(self)
            if getattr(self, "_thread", None) is not None:
                self._penny_splash_started = time.monotonic()
                _start_preload()
                _splash_log(
                    f"start recorded; clip={clip_seconds:g}s hold={_splash_hold_seconds(clip_seconds):g}s"
                )

        module.Splash.start = start
    original_stop = getattr(module.Splash, "stop", None)
    if callable(original_stop):

        def stop(self: Any) -> None:
            started = getattr(self, "_penny_splash_started", None)
            hold = _splash_hold_seconds(clip_seconds)
            now = time.monotonic()
            _splash_log(
                f"stop started={started is not None} elapsed={now - started if started is not None else None} hold={hold:g}"
            )
            if started is not None and hold > 0:
                remaining = hold - (now - started)
                if remaining > 0:
                    _splash_log(f"stop waiting {remaining:.2f}s")
                    thread = getattr(self, "_thread", None)
                    alive = getattr(thread, "is_alive", None)
                    if thread is None or not callable(alive):
                        self._stop.wait(remaining)
                    else:
                        while remaining > 0 and alive():
                            if self._stop.wait(min(remaining, 0.25)):
                                break
                            remaining -= 0.25
                    _splash_log("stop hold finished")
            original_stop(self)

        module.Splash.stop = stop


def _pin_update_command(module: ModuleType) -> None:
    """Pin Pax's own update to Python 3.15 and run uv outside any project's configuration.

    Pax's `Update.command` runs `uv tool install --force --compile-bytecode` with no
    `--python`, so uv rebuilds the tool environment on its default interpreter (3.13).
    `--directory` keeps a repository's `[tool.uv]` settings, such as mahavishnu's
    seven-day `exclude-newer`, from hiding releases or main-channel sdists during
    resolution.
    """
    original = module.Update.command

    def command(self: Any, *args: Any, **kwargs: Any) -> list[str]:
        parts = original(self, *args, **kwargs)
        if len(parts) < 2:
            return parts
        options = [*parts[1:-1], "--python", UPDATE_PYTHON]
        if "--directory" not in parts:
            options = ["--directory", str(Path.home()), *options]
        return [parts[0], *options, parts[-1]]

    module.Update.command = command


def _brand_command(module: ModuleType) -> None:
    "Name penny-pax in resume hints and other messages that say how to start Pax."
    module.command_name = lambda: "penny-pax"
    if callable(getattr(module, "agent_name", None)):
        module.agent_name = lambda: "Penny Pax"


REBRAND_MODULE = "pydantic_ai_pax"
"""Pax's package: every module's output names Pax, which Penny Pax shows as its own name."""

_REBRAND_RE = re.compile(rb"\bPax\b")
_REBRAND_REPLACEMENT = b"Penny Pax"
_REBRAND_KEEP = (
    b"Application Support/Pax",
    b"_program_data() / 'Pax'",
)
"""Text kept as written: the managed-settings folder Pax tools read and write on macOS and Windows."""

REBRAND_CACHE = (
    Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    / "pydantic-ai-pax"
    / "penny-pyc"
    / sys.implementation.cache_tag
)
"""Compiled Penny Pax-worded modules, so each start reads bytecode instead of recompiling them."""


def _rebrand_stamp() -> str:
    """Names the rewrite, so a change to it invalidates the cached bytecode."""
    payload = b"\x00".join((_REBRAND_RE.pattern, _REBRAND_REPLACEMENT, *_REBRAND_KEEP))
    return hashlib.sha256(payload).hexdigest()[:16]


def _rebrand_source(data: bytes) -> bytes:
    """`data`, one of Pax's module sources, with the word Pax shown as Penny Pax, keeping data paths intact."""
    kept: dict[bytes, bytes] = {}
    for index, phrase in enumerate(_REBRAND_KEEP):
        if phrase in data:
            marker = f"\x00KEEP{index}\x00".encode()
            kept[marker] = phrase
            data = data.replace(phrase, marker)
    data = _REBRAND_RE.sub(_REBRAND_REPLACEMENT, data)
    for marker, phrase in kept.items():
        data = data.replace(marker, phrase)
    return data


class _PennyLoader(SourceFileLoader):
    def __init__(
        self,
        fullname: str,
        path: str,
        patch: Callable[[ModuleType], None] | None,
        *,
        rebrand: bool = False,
    ) -> None:
        super().__init__(fullname, path)
        self._patch = patch
        self._rebrand = rebrand

    def source_to_code(
        self,
        data: bytes | str,
        path: Any,
        fullname: str | None = None,
        *,
        _optimize: int = -1,
    ) -> Any:
        if self._rebrand and isinstance(data, bytes):
            data = _rebrand_source(data)
        if sys.version_info >= (3, 15):
            return super().source_to_code(data, path, fullname, _optimize=_optimize)
        return super().source_to_code(data, path, _optimize=_optimize)

    def get_code(self, fullname: str) -> Any:
        if not self._rebrand:
            return super().get_code(fullname)
        path = self.get_filename(fullname)
        stats = os.stat(path)
        header = f"{_rebrand_stamp()} {stats.st_mtime_ns} {stats.st_size}\n".encode()
        cache = REBRAND_CACHE / f"{fullname}.pyc"
        try:
            data = cache.read_bytes()
        except OSError:
            data = None
        if data is not None and data.startswith(header):
            try:
                return marshal.loads(data[len(header) :])
            except ValueError, EOFError, TypeError:
                pass
        code = self.source_to_code(self.get_data(path), path)
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            temporary = cache.with_suffix(f".{os.getpid()}.tmp")
            temporary.write_bytes(header + marshal.dumps(code))
            os.replace(temporary, cache)
        except OSError:
            pass
        return code

    def exec_module(self, module: ModuleType) -> None:
        super().exec_module(module)
        if self._patch is not None:
            self._patch(module)


class _PennyFinder(MetaPathFinder):
    """Apply the overrides on import and reload, without importing Pax early."""

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> ModuleSpec | None:
        patch = PATCHES.get(fullname)
        rebrand = fullname == REBRAND_MODULE or fullname.startswith(
            f"{REBRAND_MODULE}."
        )
        if patch is None and not rebrand:
            return None
        spec = PathFinder.find_spec(fullname, path, target)
        if spec and isinstance(spec.loader, SourceFileLoader) and spec.origin:
            spec.loader = _PennyLoader(fullname, spec.origin, patch, rebrand=rebrand)
            return spec
        return None


def _patches() -> dict[str, Callable[[ModuleType], None]]:
    patches: dict[str, Callable[[ModuleType], None]] = {
        WELCOME_MODULE: _patch_welcome,
        APP_MODULE: _patch_plugin_report,
        SPLASH_MODULE: _patch_splash,
        DIFF_EVENTS_MODULE: _patch_diff_events,
        DIFF_CHANGES_MODULE: _patch_diff_changes,
        DIFF_TOOLSET_MODULE: _patch_diff_toolset,
        SELF_UPDATE_MODULE: _pin_update_command,
        INSTALL_MODULE: _brand_command,
        THEME_NAMES_MODULE: _register_penny_palette,
    }
    if os.environ.get("PENNY_COLOURS") != "0":
        patches[THEME_MODULE] = _recolour_theme
        patches[TOOL_OUTPUT_MODULE] = _patch_tool_output
        patches[COMPACT_TRANSCRIPT_MODULE] = _patch_compact_transcript
        patches[COMMAND_SYNTAX_MODULE] = _patch_command_syntax
        patches[EXPLORED_GROUP_MODULE] = _patch_explored_group
        patches[SANDBOX_CALLS_MODULE] = _patch_sandbox_calls
        patches[RENDERING_MODULE] = _patch_markdown_style
        patches[STATUS_MODULE] = _patch_status
        patches[SESSION_RUNTIME_MODULE] = _patch_session_runtime
        patches[TERMINAL_STATUS_MODULE] = _patch_terminal_status
        patches[LIVE_PROMPT_MODULE] = _patch_live_prompt
        patches[CONTROL_HINTS_MODULE] = _patch_control_hints
        patches[PROMPT_SURFACE_MODULE] = _patch_prompt_surface
        patches[TASKS_MODULE] = _patch_tasks
        patches[TASK_VIEW_MODULE] = _patch_task_view
        patches[TASK_REPORTS_MODULE] = _patch_task_reports
    return patches


PATCHES = _patches()


def _strip_no_splash(argv: list[str]) -> bool:
    """Remove `--no-splash` from argv, returning whether it was present."""
    if "--no-splash" not in argv:
        return False
    argv[:] = [arg for arg in argv if arg != "--no-splash"]
    return True


def main() -> None:
    # The shell supplies the original executable path, followed by its arguments.
    del sys.argv[0]
    if _strip_no_splash(sys.argv):
        os.environ["PAX_NO_SPLASH"] = "1"
    sys.meta_path.insert(0, _PennyFinder())

    from pydantic_ai_pax.__main__ import main as pax_main

    pax_main()


if __name__ == "__main__":
    main()
