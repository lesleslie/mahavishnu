"""iTerm2 integration: action-reactive tab dot, HUD variables, badge, and /peek panes.

Tab status dot, badge and user variables are written with iTerm2 escape
sequences, so they need no helper process. The badge is off by default; when
enabled it shows a faint PAX watermark just off the terminal background. The native animated tab outline
comes from Pax's built-in ``terminal_status`` plugin (OSC 9;4). The helper
(``iterm2/helper.py``) registers the optional Pax status-bar component and
serves ``/peek`` pane requests over a Unix socket.
"""

from __future__ import annotations

# Implements: REQ-ITERM2HUD-001, REQ-ITERM2HUD-002, REQ-ITERM2HUD-004, REQ-ITERM2HUD-005, REQ-ITERM2HUD-006, REQ-ITERM2HUD-007, REQ-ITERM2HUD-008
import asyncio
import base64
from contextlib import suppress
from dataclasses import dataclass
import getpass
import json
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_ai import DeferredToolRequestsEvent, DeferredToolResultsEvent, RunContext
from pydantic_ai.capabilities import AbstractCapability, AgentCapability, on_event
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai_harness.ask_user import AskUserAnsweredEvent, AskUserRequestedEvent
from pydantic_ai_harness.permissions import permission_requests
from pydantic_ai_harness.planning import (
    PlanCreatedEvent,
    PlanDeletedEvent,
    PlanItem,
    PlanUpdatedEvent,
    TaskStatus,
)
from pydantic_ai_pax.builtin_plugins.planning import run_planning
from pydantic_ai_pax.builtin_plugins.run_waits import RunWaits, RunWaitsCapability
from pydantic_ai_pax.commands import Command
from pydantic_ai_pax.plugins import (
    CommandEnd,
    ConversationChanged,
    FieldRow,
    ModelFieldSource,
    Plugin,
    PluginHost,
    SessionEnd,
    SessionStart,
    SettingsMenu,
    TaskProgress,
    TurnEnd,
    TurnStart,
)
from pydantic_ai_pax.plugins.process_plugins import handled_session
from pydantic_ai_pax.plugins.sign_in import SIGNING_IN
from pydantic_ai_pax.ui.terminal_osc import (
    terminal_writable,
    tmux_passthrough,
    write_terminal_osc,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

STATE_DOT_COLORS = {
    "working": "FF9500",
    "approval": "5F87FF",
    "question": "5F87FF",
    "sign_in": "5F87FF",
    "done": "00D75F",
    "error": "FF3B30",
    "idle": "00D75F",
}
"""Dot colours matching iTerm2's built-in program-status palette."""
TOOL_COLORS = {
    "run_code": "2A55FF",
    "shell": "A06BFF",
    "read_file": "6B93FF",
    "list_files": "6B93FF",
    "grep": "6B93FF",
    "search_conversation_history": "6B93FF",
    "read_pax_docs": "6B93FF",
    "search_pax_docs": "6B93FF",
    "load_capability": "6B93FF",
    "write_file": "38D39F",
    "edit_file": "38D39F",
    "write_plan": "FFC857",
    "update_task_status": "FFC857",
    "update_task_statuses": "FFC857",
    "delegate_task": "FF9500",
    "schedule_timer": "4CC9F0",
}
TOOL_COLOR_FAMILIES = (
    (("shell", "bash", "command", "run_code"), "A06BFF"),
    (
        ("read", "list", "grep", "search", "find", "glob", "docs", "capability"),
        "6B93FF",
    ),
    (("write", "edit", "create", "delete", "rename", "replace"), "38D39F"),
    (("plan", "task", "todo"), "FFC857"),
    (("delegate", "agent", "subagent", "fork"), "FF9500"),
    (("web", "fetch", "http", "browser"), "4CC9F0"),
    (("schedule", "timer"), "4CC9F0"),
)
DEFAULT_TOOL_COLOR = "6B93FF"
BADGE_LIGHTEN = 0.06
"""How far the badge tint moves from the terminal background (watermark faint)."""
BADGE_WORDMARK = "P\u2009A\u2009X"
"""Badge text: the PAX wordmark, thin-spaced like a quiet watermark."""
BADGE_ENV = "PENNY_ITERM2_BADGE"
"""Set to 1/true to show the badge, or 0/false to hide it (debug switch)."""
BADGE_POLL_SECONDS = 0.4
"""Seconds between helper checks while the badge waits for the welcome banner to scroll away."""
BADGE_GRACE_SECONDS = 4.0
"""Seconds to keep waiting when the banner has not been seen yet, so a session without one gets its badge."""
BADGE_WAIT_SECONDS = 30.0
"""Longest wait for the banner check before showing the badge anyway."""
_KIT_CALLSIGN_RE = re.compile(r"""['"]callsign['"]\s*:\s*['"]([^'"]+)['"]""")
_WAKE_PAYLOAD_RE = re.compile(r"""['"]wake['"]\s*:\s*\{""")
_HEX_COLOUR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
STATE_VARS = (
    "pax_state",
    "pax_callsign",
    "pax_state_since",
    "pax_pid",
    "pax_blocked_since",
    "pax_blocked",
    "pax_blocked_count",
    "pax_unread",
    "pax_tool",
    "pax_tool_started",
    "pax_tool_count",
    "pax_tool_errors",
    "pax_plan",
    "pax_plan_blocked",
    "pax_plan_next",
    "pax_tasks_count",
    "pax_tasks_label",
    "pax_tasks_started",
    "pax_git",
    "pax_host",
    "pax_fleet",
    "pax_pool",
    "pax_mcp",
    "pax_fleet_detail",
    "pax_hud_fields",
    "pax_model",
    "pax_branch",
    "pax_dir",
    "pax_title",
    "pax_started",
)
ATTENTION_STATES = {"approval", "question", "sign_in"}
PEEK_USAGE = (
    "Usage: /peek [plan | diff [--stat] [path...] | file <path> | image <path> | close]"
)
FALLBACK_FIELDS = (
    {"code": "10", "label": "Blocked on", "group": "attention", "order": 10},
    {"code": "11", "label": "Pending count", "group": "attention", "order": 11},
    {"code": "12", "label": "Unread indicator", "group": "attention", "order": 12},
    {"code": "13", "label": "Waiting duration", "group": "attention", "order": 13},
    {
        "code": "14",
        "label": "Turn elapsed / idle age",
        "group": "attention",
        "order": 14,
    },
    {"code": "16", "label": "Cross-tab attention", "group": "attention", "order": 16},
    {"code": "20", "label": "Current tool", "group": "activity", "order": 20},
    {"code": "31", "label": "Plan shape", "group": "plan", "order": 31},
    {"code": "32", "label": "Running tasks", "group": "plan", "order": 32},
    {"code": "40", "label": "Git state", "group": "repo", "order": 40},
    {"code": "62", "label": "Fleet health", "group": "fleet", "order": 62},
    {"code": "63", "label": "Pool capacity", "group": "fleet", "order": 63},
    {
        "code": "64",
        "label": "Ecosystem tools loaded / total",
        "group": "fleet",
        "order": 64,
    },
    {"code": "70", "label": "Terminal size", "group": "host", "order": 70},
)
FALLBACK_DEFAULT_FIELDS = ("10", "11", "12", "13", "14", "20", "31", "40")
FALLBACK_PRESETS = {
    "standard": list(FALLBACK_DEFAULT_FIELDS),
    "minimal": ["10", "11", "13"],
    "attention": ["10", "11", "12", "13", "14", "16"],
    "fleet": ["40", "62", "63", "64", "70"],
    "none": [],
}
FLEET_COMPONENTS = (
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
    ("Bodai-Kit", "bodai-kit", "http://127.0.0.1:8111", "BODAI_KIT_HEALTH_URL"),
)
MCP_KEYS = ("mahavishnu", "session-buddy", "akosha", "crackerjack", "oneiric")
_LOGGER = logging.getLogger(__name__)


def _ordered_valid(values: Any, codes: tuple[str, ...]) -> list[str]:
    if isinstance(values, str):
        raw = [part.strip() for part in values.split(",")]
    elif isinstance(values, (list, tuple)):
        raw = [str(item).strip() for item in values]
    else:
        raw = []
    chosen = {part for part in raw if part in codes}
    return [code for code in codes if code in chosen]


def _load_registry() -> dict[str, Any]:
    path = _iter_config_dir() / "fields.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ValueError("unsupported fields.json version")
        fields = data.get("fields")
        if not isinstance(fields, list) or not fields:
            raise ValueError("fields missing")
        specs: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in fields:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code") or "").strip()
            if not code or code in seen:
                continue
            seen.add(code)
            specs.append(
                {
                    "code": code,
                    "label": str(item.get("label") or code),
                    "group": str(item.get("group") or ""),
                    "order": int(item.get("order", len(specs))),
                }
            )
        if not specs:
            raise ValueError("no valid fields")
        specs.sort(key=lambda entry: entry["order"])
        codes = tuple(entry["code"] for entry in specs)
        default = _ordered_valid(
            data.get("default_fields", FALLBACK_DEFAULT_FIELDS), codes
        )
        presets_raw = data.get("presets", {})
        presets: dict[str, list[str]] = {}
        if isinstance(presets_raw, dict):
            for name, values in presets_raw.items():
                if isinstance(values, list):
                    presets[str(name)] = _ordered_valid(values, codes)
        if not presets:
            presets = {
                name: _ordered_valid(v, codes) for name, v in FALLBACK_PRESETS.items()
            }
        return {"codes": codes, "fields": specs, "default": default, "presets": presets}
    except Exception:  # noqa: BLE001 - malformed registry falls back
        specs = [dict(entry) for entry in FALLBACK_FIELDS]
        specs.sort(key=lambda entry: entry["order"])
        codes = tuple(entry["code"] for entry in specs)
        return {
            "codes": codes,
            "fields": specs,
            "default": list(FALLBACK_DEFAULT_FIELDS),
            "presets": {name: list(v) for name, v in FALLBACK_PRESETS.items()},
        }


def _sanitize(value: Any, limit: int) -> str:
    text = str(value or "")
    cleaned = "".join(
        " " if ch in "\r\n\t" else ch
        for ch in text
        if ch in "\r\n\t"
        or (ord(ch) >= 32 and ord(ch) != 127 and not (0x80 <= ord(ch) <= 0x9F))
    )
    return " ".join(cleaned.split())[:limit].strip()


class Iterm2Settings(BaseModel):
    """Settings for the iTerm2 integration plugin."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    dot_color: bool = True
    badge: bool = False
    attention: bool = True
    hud: bool = True
    hud_fields: list[str] = Field(
        default_factory=lambda: list(_load_registry()["default"])
    )
    fleet_probe: bool = True
    fleet_probe_seconds: int = Field(default=60, ge=15, le=300)

    @field_validator("hud_fields", mode="before")
    @classmethod
    def _normalize_hud_fields(cls, value: Any) -> list[str]:
        registry = _load_registry()
        if value is None:
            return list(registry["default"])
        normalized = _ordered_valid(value, registry["codes"])
        if isinstance(value, (list, tuple)) and normalized != list(value):
            _LOGGER.debug("normalized hud_fields from %r to %r", value, normalized)
        return normalized


_BASE_SETTINGS_ROWS = (
    FieldRow(
        key="hud",
        description="Emit HUD variables for the iTerm2 status bar",
        default="true",
        choices=("false", "true"),
        allow_custom=False,
    ),
    FieldRow(
        key="dot_color",
        description="Colour the OSC 21337 tab-status dot",
        default="true",
        choices=("false", "true"),
        allow_custom=False,
    ),
    FieldRow(
        key="badge",
        description="Show the subtle PAX watermark badge",
        default="false",
        choices=("false", "true"),
        allow_custom=False,
    ),
    FieldRow(
        key="attention",
        description="Bounce the Dock when approval or input is needed",
        default="true",
        choices=("false", "true"),
        allow_custom=False,
    ),
    FieldRow(
        key="fleet_probe",
        description="Run cached fleet/pool/MCP probes",
        default="true",
        choices=("false", "true"),
        allow_custom=False,
    ),
    FieldRow(
        key="fleet_probe_seconds",
        description="Fleet probe cache interval in seconds",
        default="60",
    ),
    FieldRow(
        key="hud_fields",
        description="Selected HUD field codes as a JSON list",
        default=json.dumps(list(FALLBACK_DEFAULT_FIELDS)),
    ),
)


class _Iterm2FieldSource(ModelFieldSource[Iterm2Settings]):
    """Settings source with virtual per-field and preset rows."""

    def __init__(self, host: PluginHost[None]) -> None:
        super().__init__(
            host, Iterm2Settings, title="iTerm2 HUD settings", rows=_BASE_SETTINGS_ROWS
        )

    def _field_rows(self) -> tuple[FieldRow, ...]:
        return tuple(
            FieldRow(
                key=f"field.{spec['code']}",
                label=f"{spec['code']}  {spec['label']}",
                description=f"Show HUD field {spec['code']} ({spec['label']})",
                default="false",
                choices=("false", "true"),
                allow_custom=False,
            )
            for spec in _load_registry()["fields"]
        )

    def _preset_row(self) -> FieldRow:
        return FieldRow(
            key="preset",
            description="Apply a HUD field preset",
            default="standard",
            choices=(*_load_registry()["presets"], "custom"),
            allow_custom=False,
        )

    def rows(self):
        return (*super().rows(), *self._field_rows(), self._preset_row())

    def current(self, row: FieldRow) -> str:
        if row.key.startswith("field."):
            code = row.key.split(".", 1)[1]
            return "true" if code in self.settings.hud_fields else "false"
        if row.key == "preset":
            current = list(self.settings.hud_fields)
            for name, values in _load_registry()["presets"].items():
                if values == current:
                    return name
            return "custom"
        return super().current(row)

    def parse(self, row: FieldRow, raw: str) -> Any:
        if row.key.startswith("field.") or row.key == "preset":
            return raw
        return super().parse(row, raw)

    def problem(self, row: FieldRow, text: str) -> str | None:
        if row.key.startswith("field."):
            return (
                None
                if text.strip().lower() in {"true", "false"}
                else "Use true or false"
            )
        if row.key == "preset":
            if text.strip() in _load_registry()["presets"]:
                return None
            return "Choose a preset"
        return super().problem(row, text)

    def apply(self, row: FieldRow, raw: str) -> str:
        if row.key.startswith("field.") or row.key == "preset":
            registry = _load_registry()
            selected = set(self.settings.hud_fields)
            if row.key.startswith("field."):
                code = row.key.split(".", 1)[1]
                if raw.strip().lower() == "true":
                    selected.add(code)
                else:
                    selected.discard(code)
            elif row.key == "preset":
                selected = set(
                    registry["presets"].get(raw.strip(), self.settings.hud_fields)
                )
            ordered = [code for code in registry["codes"] if code in selected]
            self.save(self.settings.model_copy(update={"hud_fields": ordered}))
            return f"Saved {getattr(row, 'label', '') or row.key}."
        return super().apply(row, raw)

    def reset(self, row: FieldRow) -> str:
        if row.key.startswith("field.") or row.key == "preset":
            registry = _load_registry()
            selected = set(registry["default"])
            if row.key.startswith("field."):
                code = row.key.split(".", 1)[1]
                selected = set(self.settings.hud_fields)
                if code in registry["default"]:
                    selected.add(code)
                else:
                    selected.discard(code)
            ordered = [code for code in registry["codes"] if code in selected]
            self.save(self.settings.model_copy(update={"hud_fields": ordered}))
            return f"Reset {getattr(row, 'label', '') or row.key}."
        return super().reset(row)


def _iter_config_dir() -> Path:
    override = os.environ.get("PENNY_ITERM2_DIR")
    return (
        Path(override)
        if override
        else Path.home() / ".config" / "pydantic-ai-pax" / "iterm2"
    )


def _helper_socket() -> Path:
    return _iter_config_dir() / "helper.sock"


def _terminal_is_iterm2() -> bool:
    names = {
        os.environ.get("TERM_PROGRAM", "").lower(),
        os.environ.get("LC_TERMINAL", "").lower(),
        os.environ.get("LC_TERMINAL_PROGRAM", "").lower(),
    }
    return bool(names & {"iterm.app", "iterm2"})


def _iterm_sequence(payload: str) -> str:
    return f"\x1b]1337;{payload}\x1b\\"


def _set_user_var(key: str, value: str) -> str:
    encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
    return _iterm_sequence(f"SetUserVar={key}={encoded}")


def _set_colors(key: str, value: str) -> str:
    return _iterm_sequence(f"SetColors={key}={value}")


def _set_badge(text: str) -> str:
    encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
    return _iterm_sequence(f"SetBadgeFormat={encoded}")


def _badge_enabled(configured: bool) -> bool:
    """The badge setting, overridable for debugging with `PENNY_ITERM2_BADGE`."""
    raw = os.environ.get(BADGE_ENV)
    if raw is not None and raw.strip():
        value = raw.strip().lower()
        if value in {"0", "false", "no", "off"}:
            return False
        if value in {"1", "true", "yes", "on"}:
            return True
    return configured


def _blend_hex(start: str, end: str, weight: float) -> str:
    """Mix two `#RRGGBB` colours; weight 0 gives `start`, 1 gives `end`."""
    channels = zip(
        (int(start[index : index + 2], 16) for index in (1, 3, 5)),
        (int(end[index : index + 2], 16) for index in (1, 3, 5)),
        strict=True,
    )
    return "#" + "".join(f"{round(a + (b - a) * weight):02X}" for a, b in channels)


def _terminal_background() -> str:
    """The terminal's background colour (`#RRGGBB`), as Pax's theme sees it."""
    try:
        from pydantic_ai_pax.ui.rendering import theme
    except Exception:  # noqa: BLE001 - no theme (tests, early startup) falls back
        return "#000000"
    try:
        reported = theme.reported_background()
        if reported:
            return str(reported).upper()
        palette = theme.current()
        if palette is not None:
            background = getattr(palette, "bg", None)
            if background:
                return str(background).upper()
        if theme.light_background() is not None:
            return "#FFFFFF"
    except Exception:  # noqa: BLE001 - a theme read never breaks reporting
        return "#000000"
    return "#000000"


def _badge_colour() -> str:
    """A faint shade just off the terminal background: a little lighter on dark, darker on light."""
    background = _terminal_background()
    if not _HEX_COLOUR_RE.match(background):
        background = "#000000"
    red, green, blue = (int(background[index : index + 2], 16) for index in (1, 3, 5))
    luminance = (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255
    towards = "#000000" if luminance >= 0.7 else "#FFFFFF"
    return _blend_hex(background, towards, BADGE_LIGHTEN)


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


def _latest_callsign(messages: object) -> str:
    """The latest Bodai-Kit session callsign from a wake result in the conversation."""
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
                match = _KIT_CALLSIGN_RE.search(text)
                if match:
                    return match.group(1)
    return ""


def _request_attention() -> str:
    return _iterm_sequence("RequestAttention=once")


def _set_tab_indicator(color: str) -> str:
    """Set iTerm2's OSC 21337 tab-status dot; an empty string clears it."""
    value = f"#{color}" if color else ""
    return f"\x1b]21337;indicator={value}\x1b\\"


def _tool_color(tool_name: str) -> str:
    """Colour for a tool's tab-status dot, matching Penny's tool palette."""
    if tool_name in TOOL_COLORS:
        return TOOL_COLORS[tool_name]
    lowered = tool_name.lower()
    for keywords, color in TOOL_COLOR_FAMILIES:
        if any(keyword in lowered for keyword in keywords):
            return color
    return DEFAULT_TOOL_COLOR


def _git_branch(directory: Path) -> str:
    """Current branch for `directory` (worktrees too), or '' outside a repository."""
    try:
        for folder in (directory, *directory.parents):
            marker = folder / ".git"
            if marker.is_dir():
                git_dir = marker
            elif marker.is_file():
                text = marker.read_text(encoding="utf-8").strip()
                if not text.startswith("gitdir:"):
                    return ""
                target = Path(text.split(":", 1)[1].strip())
                git_dir = (
                    target if target.is_absolute() else (folder / target).resolve()
                )
            else:
                continue
            head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
            if head.startswith("ref:"):
                return head.split(":", 1)[1].strip().removeprefix("refs/heads/")
            return head[:7]
    except OSError:
        return ""
    return ""


def _find_git_dir(directory: Path) -> Path | None:
    try:
        for folder in (directory, *directory.parents):
            marker = folder / ".git"
            if marker.is_dir():
                return marker
            if marker.is_file():
                text = marker.read_text(encoding="utf-8").strip()
                if not text.startswith("gitdir:"):
                    return None
                target = Path(text.split(":", 1)[1].strip())
                return target if target.is_absolute() else (folder / target).resolve()
    except OSError:
        return None
    return None


def _compute_git_state(directory: Path) -> str:
    """Return a bounded display token such as ``main ↑2↓1 (rebasing)`` or ``''``."""
    try:
        proc = subprocess.run(
            [
                "git",
                "--no-pager",
                "-C",
                str(directory),
                "status",
                "--porcelain=v2",
                "--branch",
            ],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except OSError, subprocess.TimeoutExpired:
        return ""
    if proc.returncode != 0:
        return ""
    branch = ""
    oid = ""
    ahead = 0
    behind = 0
    for line in proc.stdout.splitlines():
        if line.startswith("# branch.head "):
            branch = line.split(" ", 2)[2].strip()
        elif line.startswith("# branch.oid "):
            oid = line.split(" ", 2)[2].strip()
        elif line.startswith("# branch.ab "):
            for part in line.split()[2:]:
                if part.startswith("+"):
                    ahead = int(part[1:] or 0)
                elif part.startswith("-"):
                    behind = int(part[1:] or 0)
    if branch == "(detached)":
        branch = oid[:7]
    if not branch:
        return ""
    tail: list[str] = []
    sync = (f"↑{ahead}" if ahead else "") + (f"↓{behind}" if behind else "")
    if sync:
        tail.append(sync)
    git_dir = _find_git_dir(directory)
    if git_dir is not None:
        for marker, label in (
            ("MERGE_HEAD", "(merging)"),
            ("REBASE_HEAD", "(rebasing)"),
            ("CHERRY_PICK_HEAD", "(cherry-picking)"),
        ):
            if (git_dir / marker).exists():
                tail.append(label)
    token = f"{branch}:" if not tail else f"{branch}: {' '.join(tail)}"
    return _sanitize(token, 48)


def _host_label() -> str:
    hostname = socket.gethostname().split(".")[0] or "unknown"
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return _sanitize(f"ssh: {hostname}", 32)
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001 - hostname is still useful
        user = ""
    return _sanitize(f"{user}@{hostname}" if user else hostname, 32)


def _pool_label(text: str) -> str:
    """Render `pool: value` from a legacy `pool value` or bare value."""
    if text.startswith("pool:"):
        return text
    text = text.removeprefix("pool ")
    return f"pool: {text}" if text else "pool:"


def _summarize_pool(data: Any) -> str:
    if isinstance(data, str):
        return _sanitize(_pool_label(data), 24)
    if isinstance(data, dict):
        for key in ("summary", "label", "status"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return _sanitize(_pool_label(value), 24)
        for key in ("available_workers", "total_workers", "workers"):
            value = data.get(key)
            if isinstance(value, int):
                return _sanitize(f"pool: {value} workers", 24)
            if isinstance(value, list):
                return _sanitize(f"pool: {len(value)} workers", 24)
    if isinstance(data, list):
        return _sanitize(f"pool: {len(data)} workers", 24)
    return "pool: ok"


async def _probe_pool() -> str:
    try:
        from fastmcp import Client
    except Exception:  # noqa: BLE001 - pool probe is optional
        return ""
    url = os.environ.get("MAHAVISHNU_MCP_URL", "http://127.0.0.1:8680/mcp")
    try:
        async with asyncio.timeout(2.0):
            async with Client(url) as client:
                result = await client.call_tool("mahavishnu_pool_health", {})
        return _summarize_pool(getattr(result, "data", result))
    except Exception:  # noqa: BLE001 - health probe is best effort
        return ""


def _last_mcp_tool_count(path: Path) -> int:
    """The server's last logged tool count, from its Pax MCP log."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 65536))
            text = handle.read().decode("utf-8", "replace")
    except OSError:
        return 0
    matches = re.findall(r"started with (\d+) tools", text)
    return int(matches[-1]) if matches else 0


def _loaded_mcp_servers(conversation: object) -> set[str]:
    """On-demand MCP servers whose capability the conversation has loaded."""
    try:
        from pydantic_ai._deferred_capabilities import parse_loaded_capabilities
    except ImportError:
        return set()
    try:
        loaded = parse_loaded_capabilities(getattr(conversation, "messages", ()) or ())
    except AttributeError, KeyError, TypeError, ValueError:
        return set()
    return {name.removeprefix("mcp_") for name in loaded if name.startswith("mcp_")}


def _mcp_plugin_servers(host: object) -> Any | None:
    """The Pax MCP plugin's configured-server registry, or None when unavailable."""
    plugins = getattr(host, "plugins", None)
    here = getattr(plugins, "_here", None)
    if callable(here):
        try:
            plugins = here()
        except Exception:  # noqa: BLE001 - health_probe
            return None
    loaded = getattr(plugins, "loaded", None)
    if not callable(loaded):
        return None
    try:
        loaded_plugin = loaded("mcp")
    except Exception:  # noqa: BLE001 - health_probe
        return None
    mcp_plugin = getattr(loaded_plugin, "plugin", None)
    return getattr(mcp_plugin, "servers", None)


def _mcp_server_status(host: object) -> dict[str, str]:
    """Availability of every configured MCP server: ok when enabled and usable."""
    servers = _mcp_plugin_servers(host)
    if servers is None:
        return {}
    try:
        entries = list(servers.entries())
    except Exception:  # noqa: BLE001 - health_probe
        return {}
    status: dict[str, str] = {}
    for entry in entries:
        name = str(getattr(entry, "name", "") or "")
        if not name:
            continue
        try:
            state = str(servers.state(entry))
        except Exception:  # noqa: BLE001 - health_probe
            status[name] = "fail"
            continue
        status[name] = "ok" if state in {"running", "ready"} else "fail"
    return status


def _mcp_tool_summary(host: object) -> str | None:
    """Loaded/total MCP tool counts across every configured server."""
    servers = _mcp_plugin_servers(host)
    if servers is None:
        return None
    loaded_names = _loaded_mcp_servers(getattr(host, "conversation", None))
    loaded_tools = 0
    total_tools = 0
    try:
        entries = list(servers.entries())
    except Exception:  # noqa: BLE001 - health_probe
        return None
    for entry in entries:
        name = str(getattr(entry, "name", "") or "")
        if not name:
            continue
        try:
            tools = tuple(servers.tools(entry) or ())
        except Exception:  # noqa: BLE001 - health_probe
            tools = ()
        count = len(tools)
        if count <= 0:
            try:
                count = _last_mcp_tool_count(servers.log_path(name))
            except Exception:  # noqa: BLE001 - health_probe
                count = 0
        if count <= 0:
            continue
        total_tools += count
        try:
            enabled = bool(servers.enabled(entry))
            state = str(servers.state(entry))
        except Exception:  # noqa: BLE001 - health_probe
            enabled, state = False, ""
        if not enabled:
            continue
        server = getattr(entry, "server", None)
        if getattr(server, "defer_loading", True):
            is_loaded = name in loaded_names and state in {"running", "ready"}
        else:
            is_loaded = state == "running"
        if is_loaded:
            loaded_tools += count
    if total_tools <= 0:
        return None
    return f"tools: {loaded_tools}/{total_tools}"


async def _probe_fleet(
    mcp_tools: str | None = None,
    mcp_servers: dict[str, str] | None = None,
) -> dict[str, str]:
    """Cached-safe one-shot health/pool/MCP probe (no credentials, local only)."""
    try:
        import httpx
    except Exception:  # noqa: BLE001 - optional probe dependency
        return {"fleet": "", "mcp": "", "pool": "", "detail": ""}
    status: dict[str, str] = {}
    mcp_status: dict[str, str] = {}
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:

            async def health(item: tuple[str, str, str, str]) -> tuple[str, str]:
                _name, key, base, env = item
                url = os.environ.get(env) or f"{base}/health"
                try:
                    response = await client.get(url)
                    code = int(getattr(response, "status_code", 500))
                    return key, "ok" if 200 <= code < 400 else "fail"
                except Exception:  # noqa: BLE001 - per-service failures are data
                    return key, "fail"

            async def mcp(item: tuple[str, str, str, str]) -> tuple[str, str]:
                _name, key, base, _env = item
                if key not in MCP_KEYS:
                    return key, ""
                try:
                    response = await client.get(f"{base}/mcp")
                    code = int(getattr(response, "status_code", 500))
                    return key, "ok" if code < 500 else "fail"
                except Exception:  # noqa: BLE001 - per-service failures are data
                    return key, "fail"

            health_results = await asyncio.gather(
                *(health(item) for item in FLEET_COMPONENTS), return_exceptions=True
            )
            mcp_results = await asyncio.gather(
                *(mcp(item) for item in FLEET_COMPONENTS), return_exceptions=True
            )
    except Exception:  # noqa: BLE001 - fleet probe is best effort
        return {"fleet": "", "mcp": "", "pool": "", "detail": ""}
    for result in health_results:
        if isinstance(result, tuple):
            status[result[0]] = result[1]
    for result in mcp_results:
        if isinstance(result, tuple) and result[1]:
            mcp_status[result[0]] = result[1]
    combined = dict(status)
    for name, value in (mcp_servers or {}).items():
        combined.setdefault(name, value)
    ok = sum(1 for value in combined.values() if value == "ok")
    fleet = f"fleet: {ok}/{len(combined)}" if combined else ""
    mcp_ok = sum(1 for value in mcp_status.values() if value == "ok")
    mcp_text = mcp_tools or (f"mcp: {mcp_ok}/{len(MCP_KEYS)}" if mcp_status else "")
    pool = await _probe_pool()
    detail = json.dumps(
        {
            "services": status,
            "mcp": mcp_status,
            "mcp_servers": mcp_servers or {},
            "mcp_tools": mcp_tools or "",
            "pool": pool,
        },
        ensure_ascii=True,
    )[:2000]
    return {"fleet": fleet, "mcp": mcp_text, "pool": pool, "detail": detail}


def _write_temp(text: str, *, suffix: str = ".txt") -> Path:
    fd, name = tempfile.mkstemp(prefix="pax-peek-", suffix=suffix)
    with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as handle:
        handle.write(text)
    return Path(name)


def _less_command(path: Path) -> str:
    return f"exec less -R -- {shlex.quote(str(path))}"


def _image_command(path: Path) -> str:
    imgcat = Path.home() / ".iterm2" / "imgcat"
    tool = str(imgcat) if imgcat.exists() else "imgcat"
    return (
        f"{shlex.quote(tool)} {shlex.quote(str(path))}; "
        "printf '\\nPress Return to close...\\n'; read -r _"
    )


def _pane_line(inner: str) -> str:
    """Run `inner` in POSIX sh from the interactive shell of a peek pane."""
    return f"exec /bin/sh -c {shlex.quote(inner)}"


@dataclass
class _PlanTracker(AbstractCapability[None]):
    """Track the active run's plan items for the HUD and `/peek plan`."""

    plugin: Iterm2

    async def before_run(self, ctx: RunContext[None]) -> None:
        if (
            ctx.conversation_id is not None
            and ctx.conversation_id != self.plugin._conversation_id
        ):
            return
        owner = run_planning(ctx)
        if owner is not None:
            items = tuple(await owner.resolve_store(ctx).get_items())
            self.plugin._set_plan_items(items)

    @on_event(PlanCreatedEvent, PlanUpdatedEvent, PlanDeletedEvent)
    async def _plan_changed(
        self,
        ctx: RunContext[None],
        event: PlanCreatedEvent | PlanUpdatedEvent | PlanDeletedEvent,
    ) -> None:
        if (
            ctx.conversation_id is not None
            and ctx.conversation_id != self.plugin._conversation_id
        ):
            return
        if (owner := run_planning(ctx)) is not None:
            items = tuple(await owner.resolve_store(ctx).get_items())
            self.plugin._set_plan_items(items)


@dataclass
class _WaitTracker(AbstractCapability[None]):
    """Record approval/question labels for the attention-first HUD."""

    plugin: Iterm2

    @on_event(DeferredToolRequestsEvent)
    async def _held(
        self, ctx: RunContext[None], event: DeferredToolRequestsEvent
    ) -> None:
        labels: dict[str, str] = {}
        try:
            requests = permission_requests(event.requests)
        except Exception:  # noqa: BLE001 - malformed metadata is ignored
            requests = []
        for index, request in enumerate(requests):
            call = getattr(request, "call", None)
            name = (
                getattr(call, "tool_name", "")
                or getattr(request, "action", "")
                or "tool"
            )
            call_id = getattr(call, "tool_call_id", "") or str(index)
            labels[str(call_id)] = str(name)
        if not labels:
            for index, call in enumerate(
                getattr(event.requests, "approvals", ()) or ()
            ):
                call_id = getattr(call, "tool_call_id", "") or str(index)
                labels[str(call_id)] = str(getattr(call, "tool_name", "") or "tool")
        self.plugin._set_approval_labels(labels)

    @on_event(DeferredToolResultsEvent)
    async def _decided(
        self, ctx: RunContext[None], event: DeferredToolResultsEvent
    ) -> None:
        self.plugin._clear_approval_labels(event)

    @on_event(AskUserRequestedEvent)
    async def _asked(self, ctx: RunContext[None], event: AskUserRequestedEvent) -> None:
        request = event.request
        question_label = "question"
        questions = getattr(request, "questions", ()) or ()
        if questions:
            first = questions[0]
            question_label = str(
                getattr(first, "prompt", None)
                or getattr(first, "question", None)
                or getattr(first, "text", None)
                or getattr(first, "label", None)
                or "question"
            )
        self.plugin._set_question_label(str(getattr(request, "id", "")), question_label)

    @on_event(AskUserAnsweredEvent)
    async def _answered(
        self, ctx: RunContext[None], event: AskUserAnsweredEvent
    ) -> None:
        self.plugin._clear_question_label(str(getattr(event, "request_id", "")))


@dataclass
class _ToolTracker(AbstractCapability[None]):
    """Track the active tool and per-turn tool count for the HUD and dot."""

    plugin: Iterm2

    async def before_tool_execute(
        self,
        ctx: RunContext[None],
        *,
        call: Any,
        tool_def: Any,
        args: Any,
    ) -> Any:
        self.plugin._set_active_tool(
            getattr(call, "tool_name", "") or "",
            str(getattr(call, "tool_call_id", "") or ""),
        )
        return args

    async def after_tool_execute(
        self,
        ctx: RunContext[None],
        *,
        call: Any,
        tool_def: Any,
        args: Any,
        result: Any,
    ) -> Any:
        self.plugin._clear_active_tool(
            getattr(call, "tool_name", "") or "",
            str(getattr(call, "tool_call_id", "") or ""),
            result,
        )
        return result


class Iterm2(Plugin[Iterm2Settings]):
    """Tab chrome and status-bar state for iTerm2, plus a `/peek` pane."""

    def __init__(self, host: PluginHost[None], settings: Iterm2Settings) -> None:
        super().__init__(host, settings)
        self._waits = RunWaits(on_change=self._report)
        self._turns = 0
        self._turn_started: float | None = None
        self._last_outcome: str | None = None
        self._plan_items: tuple[PlanItem, ...] = ()
        self._conversation_id = host.conversation.conversation_id
        self._title = host.conversation.title
        self._branch = ""
        self._dir = host.directory.name or "/"
        self._model = ""
        self._last_state: str | None = None
        self._last_dot_color: str | None = None
        self._callsign = ""
        self._last_callsign_scan = 0.0
        self._last_badge: str | None = None
        self._last_badge_colour: str | None = None
        self._badge = _badge_enabled(settings.badge)
        self._badge_visible = True
        self._badge_task: asyncio.Task[None] | None = None
        self._active_tools: list[tuple[str, str, float]] = []
        self._last_vars: dict[str, str] = {}
        self._helper_task: asyncio.Task[None] | None = None
        self._helper_watch_task: asyncio.Task[None] | None = None
        self._iterm = _terminal_is_iterm2() and terminal_writable(host.console)
        self._state_since: float | None = None
        self._blocked_since: float | None = None
        self._approval_labels: dict[str, str] = {}
        self._question_labels: dict[str, str] = {}
        self._last_blocked_count = 0
        self._tool_count = 0
        self._tool_errors = 0
        self._task_count = 0
        self._task_label = ""
        self._task_started = 0.0
        self._last_task_refresh = 0.0
        self._git_state = ""
        self._fleet = ""
        self._pool = ""
        self._mcp = ""
        self._fleet_detail = ""
        self._git_task: asyncio.Task[None] | None = None
        self._fleet_task: asyncio.Task[None] | None = None
        self._background_tasks: set[asyncio.Task[Any]] = set()

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        return (
            RunWaitsCapability(self._waits),
            _PlanTracker(self),
            _ToolTracker(self),
            _WaitTracker(self),
        )

    def settings_menu(self) -> SettingsMenu:
        return SettingsMenu(source=_Iterm2FieldSource(self.host))

    def get_commands(self) -> Sequence[Command]:
        return (
            Command(
                name="peek",
                description="Preview a plan, diff, file, or image in an iTerm2 pane",
                handler=self._peek,
                complete=self._complete_peek,
                args_during_turn=True,
            ),
        )

    def _complete_peek(self, args: list[str]) -> tuple[str, ...]:
        if not args:
            return ("plan", "diff", "file", "image", "close")
        return ()

    async def on_session_start(self, event: SessionStart) -> None:
        self._conversation_id = self.host.conversation.conversation_id
        self._title = self.host.conversation.title
        self._branch = _git_branch(self.host.directory)
        self._dir = self.host.directory.name or "/"
        self._model = await self._model_name()
        live = handled_session()
        if live is not None:
            self._turns = int(live.running) + sum(
                fork.status == "running" for fork in live.forks
            )
        if self._turns and self._turn_started is None:
            self._turn_started = time.time()
        self._last_state = None
        self._last_dot_color = None
        self._callsign = ""
        self._last_callsign_scan = 0.0
        self._last_badge = None
        self._last_badge_colour = None
        self._active_tools.clear()
        self._last_vars.clear()
        self._state_since = None
        self._blocked_since = None
        self._approval_labels.clear()
        self._question_labels.clear()
        self._last_blocked_count = 0
        self._tool_count = 0
        self._tool_errors = 0
        self._task_count = 0
        self._task_label = ""
        self._task_started = 0.0
        self._git_state = ""
        self._fleet = ""
        self._pool = ""
        self._mcp = ""
        self._fleet_detail = ""
        if self._iterm:
            sequences = [_set_colors("tab", "default")]
            if self._badge:
                sequences.append(_set_badge(""))
            self._send(sequences)
        self._badge_visible = not (self._badge and self._iterm)
        self._schedule_git()
        self._refresh_tasks()
        self._start_fleet_if_needed()
        self._refresh_callsign(force=True)
        self._report()
        if self._iterm:
            self._helper_task = asyncio.create_task(self._ensure_helper())
            self._helper_watch_task = asyncio.create_task(self._watch_helper())
            if self._badge:
                self._badge_task = asyncio.create_task(
                    self._reveal_badge_after_banner()
                )

    async def on_session_end(self, event: SessionEnd) -> None:
        badge_task, self._badge_task = self._badge_task, None
        if badge_task is not None and not badge_task.done():
            badge_task.cancel()
            with suppress(asyncio.CancelledError):
                await badge_task
        task, self._helper_task = self._helper_task, None
        if task is not None and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        watch, self._helper_watch_task = self._helper_watch_task, None
        if watch is not None and not watch.done():
            watch.cancel()
            with suppress(asyncio.CancelledError):
                await watch
        for background in list(self._background_tasks):
            if not background.done():
                background.cancel()
        self._background_tasks.clear()
        self._cancel_fleet()
        with suppress(Exception):
            if self._git_task is not None and not self._git_task.done():
                self._git_task.cancel()
        self._git_task = None
        self._clear()

    async def on_conversation_changed(self, event: ConversationChanged) -> None:
        if event.conversation_id != self._conversation_id:
            self._conversation_id = event.conversation_id
            self._plan_items = ()
            self._last_outcome = None
            self._callsign = ""
            self._last_callsign_scan = 0.0
            self._last_badge = None
        self._title = event.title
        self._branch = _git_branch(self.host.directory)
        self._schedule_git()
        self._refresh_tasks()
        self._report()

    async def on_turn_start(self, event: TurnStart) -> None:
        if self._turns == 0:
            self._turn_started = time.time()
            self._last_outcome = None
            self._active_tools.clear()
            self._tool_count = 0
            self._tool_errors = 0
        self._turns += 1
        self._branch = _git_branch(self.host.directory)
        self._model = await self._model_name()
        self._title = self.host.conversation.title
        self._schedule_git()
        self._refresh_tasks()
        self._report()

    async def on_turn_end(self, event: TurnEnd) -> None:
        self._turns = max(self._turns - 1, 0)
        if not self._turns:
            self._last_outcome = event.outcome
            self._turn_started = None
            self._active_tools.clear()
            self._approval_labels.clear()
            self._question_labels.clear()
        self._schedule_git()
        self._refresh_tasks()
        self._report()

    async def on_task_progress(self, event: TaskProgress) -> None:
        now = time.monotonic()
        if now - self._last_task_refresh < 0.5:
            return
        self._last_task_refresh = now
        self._refresh_tasks()

    async def on_command_end(self, event: CommandEnd) -> None:
        command = event.text.split(maxsplit=1)[0] if event.text else ""
        if command in {"/model", "/effort"}:
            self._model = await self._model_name()
            self._report()

    async def _model_name(self) -> str:
        try:
            return await self.host.default_model_name() or ""
        except Exception:  # noqa: BLE001 - the HUD model line is best-effort
            return ""

    def _state(self) -> str:
        if self._waits.has_approvals:
            return "approval"
        if self._waits.has_questions:
            return "question"
        live = handled_session()
        if live is not None and getattr(live, "waiting_for", None) == SIGNING_IN:
            return "sign_in"
        if self._turns:
            return "working"
        if self._last_outcome == "failed":
            return "error"
        if self._last_outcome == "completed":
            return "done"
        return "idle"

    def _wait_totals(self, state: str) -> tuple[int, int, int]:
        approvals_map = getattr(self._waits, "approvals", {}) or {}
        questions_map = getattr(self._waits, "questions", {}) or {}
        approvals = len(self._approval_labels) or sum(
            len(values) for values in approvals_map.values()
        )
        questions = len(self._question_labels) or sum(
            len(values) for values in questions_map.values()
        )
        sign_in = 1 if state == "sign_in" else 0
        return approvals, questions, sign_in

    def _blocked_text(self, state: str) -> tuple[str, str, int]:
        approvals, questions, sign_in = self._wait_totals(state)
        if state == "approval":
            label = next(iter(self._approval_labels.values()), "tool")
            blocked = _sanitize(f"approval: {label}", 40)
        elif state == "question":
            label = next(iter(self._question_labels.values()), "question")
            blocked = _sanitize(f"question: {_sanitize(label, 24)}", 40)
        elif state == "sign_in":
            blocked = "sign-in needed"
        else:
            blocked = ""
        parts: list[str] = []
        if approvals:
            parts.append(f"{approvals} approval{'s' if approvals != 1 else ''}")
        if questions:
            parts.append(f"{questions} question{'s' if questions != 1 else ''}")
        if sign_in:
            parts.append("sign-in")
        return blocked, ", ".join(parts), approvals + questions + sign_in

    def _set_approval_labels(self, labels: dict[str, str]) -> None:
        self._approval_labels = dict(labels)
        self._report()

    def _clear_approval_labels(self, event: Any) -> None:
        ids = set(getattr(getattr(event, "results", None), "approvals", ()) or ())
        if ids:
            for key in ids:
                self._approval_labels.pop(str(key), None)
        else:
            self._approval_labels.clear()
        self._report()

    def _set_question_label(self, request_id: str, label: str) -> None:
        self._question_labels[request_id] = label
        self._report()

    def _clear_question_label(self, request_id: str) -> None:
        self._question_labels.pop(request_id, None)
        self._report()

    def _current_tool(self) -> str | None:
        return self._active_tools[-1][1] if self._active_tools else None

    def _current_tool_started(self) -> float | None:
        return self._active_tools[-1][2] if self._active_tools else None

    def _dot_color(self, state: str) -> str:
        tool = self._current_tool()
        if state == "working" and tool is not None:
            return _tool_color(tool)
        return STATE_DOT_COLORS.get(state, STATE_DOT_COLORS["idle"])

    def _set_active_tool(self, tool_name: str, call_id: str = "") -> None:
        if not tool_name:
            return
        self._active_tools.append((call_id or tool_name, tool_name, time.time()))
        self._tool_count += 1
        self._report()

    def _clear_active_tool(
        self, tool_name: str, call_id: str = "", result: Any = None
    ) -> None:
        key = call_id or tool_name
        for index, item in enumerate(self._active_tools):
            if item[0] == key or (not call_id and item[1] == tool_name):
                self._active_tools.pop(index)
                break
        if result is not None and (
            isinstance(result, BaseException)
            or getattr(result, "is_error", False)
            or str(getattr(result, "outcome", "")).lower()
            in {"error", "failed", "failure"}
        ):
            self._tool_errors += 1
        self._report()

    def _plan_text(self) -> str:
        active = [
            item for item in self._plan_items if item.status is not TaskStatus.cancelled
        ]
        if not active:
            return ""
        done = sum(item.status is TaskStatus.completed for item in active)
        return f"{done}/{len(active)}"

    def _plan_blocked_count(self) -> int:
        active = [
            item for item in self._plan_items if item.status is not TaskStatus.cancelled
        ]
        return sum(item.status is TaskStatus.blocked for item in active)

    def _plan_next(self) -> str:
        active = [
            item for item in self._plan_items if item.status is not TaskStatus.cancelled
        ]
        for item in active:
            if item.status is TaskStatus.in_progress:
                return _sanitize(item.active_form or item.content, 40)
        for item in active:
            if item.status is TaskStatus.pending:
                return _sanitize(item.content, 40)
        return ""

    def _refresh_tasks(self) -> None:
        tasks = getattr(self.host, "tasks", None)
        new = (0, "", 0.0)
        if tasks is not None:
            try:
                listing = tasks.listing()
            except Exception:  # noqa: BLE001 - task catalog is best effort
                listing = []
            running = [
                task for task in listing if getattr(task, "status", None) == "running"
            ]
            if running:
                primary = running[-1]
                label = _sanitize(
                    getattr(primary, "agent", "")
                    or getattr(primary, "activity", "")
                    or "task",
                    24,
                )
                started = getattr(primary, "started_at", None)
                timestamp = (
                    started.timestamp() if hasattr(started, "timestamp") else 0.0
                )
                new = (len(running), label, float(timestamp or 0.0))
        if new != (self._task_count, self._task_label, self._task_started):
            self._task_count, self._task_label, self._task_started = new
            self._report()

    def _schedule_git(self) -> None:
        if not self._iterm or not self.settings.hud:
            return
        if self._git_task is not None and not self._git_task.done():
            return
        task = asyncio.create_task(self._refresh_git())
        self._git_task = task
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _refresh_git(self) -> None:
        try:
            state = await asyncio.to_thread(_compute_git_state, self.host.directory)
        except Exception:  # noqa: BLE001 - git state is best effort
            state = ""
        if state != self._git_state:
            self._git_state = state
            self._report()

    def _should_probe_fleet(self) -> bool:
        return bool(
            self._iterm
            and self.settings.hud
            and self.settings.fleet_probe
            and any(code in self.settings.hud_fields for code in ("62", "63", "64"))
        )

    def _start_fleet_if_needed(self) -> None:
        if not self._should_probe_fleet():
            return
        if self._fleet_task is not None and not self._fleet_task.done():
            return
        self._fleet_task = asyncio.create_task(self._fleet_loop())

    def _cancel_fleet(self) -> None:
        task, self._fleet_task = self._fleet_task, None
        if task is not None and not task.done():
            task.cancel()

    async def _fleet_loop(self) -> None:
        interval = max(15, int(self.settings.fleet_probe_seconds))
        while True:
            try:
                data = await _probe_fleet(
                    _mcp_tool_summary(self.host), _mcp_server_status(self.host)
                )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - probe failures keep last value
                data = {}
            if data and (data.get("fleet") or data.get("pool") or data.get("mcp")):
                self._fleet = _sanitize(data.get("fleet", ""), 24)
                self._pool = _sanitize(data.get("pool", ""), 24)
                self._mcp = _sanitize(data.get("mcp", ""), 24)
                self._fleet_detail = str(data.get("detail", ""))[:2000]
                self._report()
            await asyncio.sleep(interval)

    def _desired_vars(self, state: str) -> dict[str, str]:
        started = (
            str(int(self._turn_started))
            if self._turn_started is not None and self._turns
            else ""
        )
        state_since = (
            str(int(self._state_since)) if self._state_since is not None else ""
        )
        blocked_since = (
            str(int(self._blocked_since)) if self._blocked_since is not None else ""
        )
        blocked, blocked_count, unread = self._blocked_text(state)
        tool = self._current_tool() or ""
        tool_started_value = self._current_tool_started()
        tool_started = (
            str(int(tool_started_value)) if tool_started_value is not None else ""
        )
        plan_blocked = self._plan_blocked_count()
        selected = ",".join(self.settings.hud_fields) or "none"
        return {
            "pax_state": state,
            "pax_callsign": _sanitize(self._callsign, 48),
            "pax_state_since": state_since,
            "pax_pid": str(os.getpid()),
            "pax_blocked_since": blocked_since,
            "pax_blocked": blocked,
            "pax_blocked_count": blocked_count,
            "pax_unread": str(unread),
            "pax_tool": tool,
            "pax_tool_started": tool_started,
            "pax_tool_count": str(self._tool_count) if self._tool_count else "",
            "pax_tool_errors": str(self._tool_errors) if self._tool_errors else "",
            "pax_plan": self._plan_text(),
            "pax_plan_blocked": str(plan_blocked) if plan_blocked else "",
            "pax_plan_next": self._plan_next() if self._plan_items else "",
            "pax_tasks_count": str(self._task_count) if self._task_count else "",
            "pax_tasks_label": self._task_label,
            "pax_tasks_started": (
                str(int(self._task_started)) if self._task_started else ""
            ),
            "pax_git": _sanitize(self._git_state, 48),
            "pax_host": "",
            "pax_fleet": self._fleet,
            "pax_pool": self._pool,
            "pax_mcp": self._mcp,
            "pax_fleet_detail": self._fleet_detail,
            "pax_hud_fields": selected,
            "pax_model": self._model,
            "pax_branch": self._branch,
            "pax_dir": self._dir,
            "pax_title": self._title or "",
            "pax_started": started,
        }

    def _badge_format(self) -> str:
        """Badge text: the PAX wordmark, spaced like a faint watermark."""
        return BADGE_WORDMARK

    def _refresh_callsign(self, *, force: bool = False) -> None:
        """Pick up the Bodai-Kit callsign from the latest wake result, throttled while missing."""
        if self._callsign and not force:
            return
        now = time.monotonic()
        if not force and now - self._last_callsign_scan < 1.0:
            return
        self._last_callsign_scan = now
        messages = getattr(self.host.conversation, "messages", ()) or ()
        callsign = _latest_callsign(messages)
        if callsign:
            self._callsign = _sanitize(callsign, 48)

    def _send(self, sequences: Sequence[str]) -> None:
        if not sequences or not self._iterm:
            return
        if os.environ.get("TMUX"):
            data = "".join(tmux_passthrough(sequence) for sequence in sequences)
        else:
            data = "".join(sequences)
        write_terminal_osc(self.host.console, data)

    def _report(self) -> None:
        if not self._iterm:
            return
        self._refresh_callsign()
        now = time.time()
        state = self._state()
        changed = state != self._last_state
        if changed or self._state_since is None:
            self._state_since = now
            if state in ATTENTION_STATES:
                if self._blocked_since is None:
                    self._blocked_since = now
            else:
                self._blocked_since = None
        blocked_total = self._wait_totals(state)[2] if state in ATTENTION_STATES else 0
        sequences: list[str] = []
        if (
            self.settings.attention
            and state in ATTENTION_STATES
            and (changed or blocked_total > self._last_blocked_count)
        ):
            sequences.append(_request_attention())
        self._last_blocked_count = blocked_total
        if self.settings.dot_color:
            dot_color = self._dot_color(state)
            if changed or dot_color != self._last_dot_color:
                sequences.append(_set_tab_indicator(dot_color))
                self._last_dot_color = dot_color
        if self._badge and self._badge_visible:
            badge_colour = _badge_colour()
            if badge_colour != self._last_badge_colour:
                value = badge_colour.removeprefix("#")
                # iTerm2 only takes the @opacity suffix with palette-index colors;
                # the subtlety is baked into the fixed tint instead.
                sequences.append(_set_colors("badge", value))
                self._last_badge_colour = badge_colour
            badge_text = self._badge_format()
            if badge_text != self._last_badge:
                sequences.append(_set_badge(badge_text))
                self._last_badge = badge_text
        desired = self._desired_vars(state)
        if self.settings.hud:
            for key, value in desired.items():
                if self._last_vars.get(key) != value:
                    sequences.append(_set_user_var(key, value))
        self._send(sequences)
        if changed:
            self._last_state = state
        if self.settings.hud:
            self._last_vars.update(desired)

    def _clear(self) -> None:
        if not self._iterm:
            return
        sequences: list[str] = [_set_colors("tab", "default")]
        if self.settings.dot_color:
            sequences.append(_set_tab_indicator(""))
        if self._badge:
            sequences.append(_set_badge(""))
        if self.settings.hud:
            for key in STATE_VARS:
                sequences.append(_set_user_var(key, ""))
        self._send(sequences)
        self._last_state = None
        self._last_dot_color = None
        self._last_badge = None
        self._last_badge_colour = None
        self._active_tools.clear()
        self._last_vars.clear()
        self._state_since = None
        self._blocked_since = None
        self._approval_labels.clear()
        self._question_labels.clear()
        self._last_blocked_count = 0
        self._tool_count = 0
        self._tool_errors = 0
        self._task_count = 0
        self._task_label = ""
        self._task_started = 0.0
        self._git_state = ""
        self._fleet = ""
        self._pool = ""
        self._mcp = ""
        self._fleet_detail = ""

    def _set_plan_items(self, items: Sequence[PlanItem]) -> None:
        new = tuple(items)
        if new == self._plan_items:
            return
        self._plan_items = new
        self._report()

    async def _helper_ping(self, timeout: float = 0.4) -> dict[str, Any] | None:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(_helper_socket())), timeout
            )
            writer.write(b'{"action":"ping"}\n')
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), timeout)
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()
            data = json.loads(line)
            return data if isinstance(data, dict) else None
        except Exception:  # noqa: BLE001 - a helper probe never raises
            return None

    async def _ping_helper(self, timeout: float = 0.4) -> bool:
        data = await self._helper_ping(timeout)
        return bool(data and data.get("ok"))

    def _helper_is_current(self, data: dict[str, Any]) -> bool:
        """Whether the running helper loaded the helper.py currently on disk."""
        script = _iter_config_dir() / "helper.py"
        try:
            current = script.stat().st_mtime_ns
        except OSError:
            return True
        reported = data.get("source_mtime")
        if reported is None:
            return False
        try:
            return int(reported) == current
        except TypeError, ValueError:
            return False

    async def _stop_helper(self) -> None:
        """Stop a helper running older code so a fresh one is spawned."""
        lock = _iter_config_dir() / "helper.lock"
        pid = 0
        with suppress(OSError):
            first = lock.read_text(encoding="utf-8").strip().splitlines()
            if first:
                pid = int(first[0])
        if pid > 0:
            with suppress(ProcessLookupError, PermissionError, OSError):
                os.kill(pid, signal.SIGTERM)
        for _ in range(10):
            if not await self._ping_helper(0.2):
                break
            await asyncio.sleep(0.1)
        if pid > 0 and await self._ping_helper(0.2):
            with suppress(OSError):
                os.kill(pid, signal.SIGKILL)
            await asyncio.sleep(0.1)

    def _spawn_helper(self) -> None:
        directory = _iter_config_dir()
        script = directory / "helper.py"
        if not script.is_file():
            return
        python = directory / "venv" / "bin" / "python"
        if python.is_file():
            command = [str(python), str(script)]
        else:
            uv = shutil.which("uv")
            if uv is None:
                return
            command = [
                uv,
                "run",
                "--no-project",
                "--with",
                "iterm2>=2.33",
                "python",
                str(script),
            ]
        log = directory / "helper.log"
        try:
            if log.exists() and log.stat().st_size > 512 * 1024:
                log.replace(log.with_name(log.name + ".1"))
        except OSError:
            pass
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with log.open("ab") as output:
                subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    close_fds=True,
                    env={**os.environ, "PENNY_ITERM2_DIR": str(directory)},
                )
        except OSError:
            pass

    async def _helper_banner(self) -> bool | None:
        """Whether the welcome banner is still on screen, or None when the helper cannot tell."""
        payload = {
            "action": "banner",
            "session": os.environ.get("ITERM_SESSION_ID", ""),
        }
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(_helper_socket())), 0.4
            )
            writer.write((json.dumps(payload) + "\n").encode())
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), 1.0)
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()
            data = json.loads(line)
        except Exception:  # noqa: BLE001 - background_task: badge gating is best effort
            return None
        if data.get("ok"):
            present = data.get("present")
            return present if isinstance(present, bool) else None
        return None

    async def _reveal_badge_after_banner(self) -> None:
        """Show the PAX badge only once the welcome banner has scrolled off the screen."""
        if not (self._iterm and self._badge):
            self._badge_visible = True
            return
        started = asyncio.get_running_loop().time()
        seen = False
        while True:
            elapsed = asyncio.get_running_loop().time() - started
            if elapsed >= BADGE_WAIT_SECONDS:
                break
            present = await self._helper_banner()
            if present is True:
                seen = True
            elif present is False and (seen or elapsed >= BADGE_GRACE_SECONDS):
                break
            await asyncio.sleep(BADGE_POLL_SECONDS)
        self._badge_visible = True
        self._last_badge = None
        self._last_badge_colour = None
        self._report()

    async def _ensure_helper(self, wait: float = 0.0) -> bool:
        if not self._iterm:
            return False
        data = await self._helper_ping()
        if data is not None and data.get("ok"):
            if self._helper_is_current(data):
                return True
            await self._stop_helper()
        self._spawn_helper()
        if wait <= 0:
            return True
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        while loop.time() < deadline:
            await asyncio.sleep(0.15)
            if await self._ping_helper():
                return True
        return False

    async def _watch_helper(self) -> None:
        """Reload the iTerm2 helper when the published helper.py changes."""
        while True:
            try:
                await asyncio.sleep(10.0)
                await self._ensure_helper()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - helper watch never breaks the session
                _LOGGER.debug("helper watch: %s", exc)

    async def _peek_request(self, payload: dict[str, Any]) -> str:
        if not await self._ensure_helper(wait=5.0):
            return (
                "Peek: the iTerm2 helper is not running; see "
                "~/.config/pydantic-ai-pax/iterm2/helper.log"
            )
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_unix_connection(str(_helper_socket())), 2.0
            )
            writer.write((json.dumps(payload) + "\n").encode())
            await writer.drain()
            line = await asyncio.wait_for(reader.readline(), 8.0)
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()
            data = json.loads(line)
        except Exception as exc:  # noqa: BLE001 - report socket errors to the user
            return f"Peek: {type(exc).__name__}: {exc}"
        if data.get("ok"):
            return str(data.get("message") or "Peek pane opened.")
        return f"Peek: {data.get('error') or 'failed.'}"

    def _resolve_path(self, raw: str) -> Path:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.host.directory / path
        try:
            return path.resolve()
        except OSError:
            return path

    async def _peek(self, args: list[str]) -> str:
        if not args or args[0] in {"help", "-h", "--help", "?"}:
            return PEEK_USAGE
        if not self._iterm:
            return "Peek: needs iTerm2."
        verb, rest = args[0], args[1:]
        if verb == "plan":
            return await self._peek_plan()
        if verb == "diff":
            return await self._peek_diff(rest)
        if verb == "file":
            return await self._peek_file(rest)
        if verb == "image":
            return await self._peek_image(rest)
        if verb == "close":
            return await self._peek_request({"action": "close"})
        return PEEK_USAGE

    async def _peek_plan(self) -> str:
        if not self._plan_items:
            return "Peek: no plan in this conversation."
        title = self._title or self.host.directory.name or "Plan"
        lines = [f"Plan — {title}", ""]
        marks = {
            TaskStatus.completed: "[x]",
            TaskStatus.in_progress: "[~]",
            TaskStatus.cancelled: "[-]",
            TaskStatus.blocked: "[!]",
        }
        for item in self._plan_items:
            mark = marks.get(item.status, "[ ]")
            text = item.content
            if item.status is TaskStatus.in_progress and item.active_form:
                text = f"{text}  ({item.active_form})"
            lines.append(f"{mark} {text}")
        path = _write_temp("\n".join(lines) + "\n", suffix=".md")
        return await self._peek_request(
            {
                "action": "open",
                "session": os.environ.get("ITERM_SESSION_ID", ""),
                "kind": "plan",
                "command": _pane_line(_less_command(path)),
                "floating": True,
            }
        )

    async def _run_git(self, *args: str) -> subprocess.CompletedProcess[str]:
        return await asyncio.to_thread(
            subprocess.run,
            ["git", "--no-pager", "-C", str(self.host.directory), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    async def _peek_diff(self, args: list[str]) -> str:
        stat = False
        paths: list[str] = []
        for arg in args:
            if arg == "--stat":
                stat = True
            else:
                paths.append(arg)
        options: list[str] = ["--color=always"]
        if stat:
            options.append("--stat")
        tail = ["--", *paths] if paths else []
        proc = await self._run_git("diff", *options, "HEAD", *tail)
        if proc.returncode != 0:
            fallback = await self._run_git("diff", *options, *tail)
            if fallback.returncode != 0:
                error = (fallback.stderr or proc.stderr or "").strip()
                return f"Peek: git diff failed: {error[:300] or 'unknown error'}"
            proc = fallback
        if not proc.stdout.strip():
            return "Peek: no diff against HEAD."
        suffix = ".diff" if not stat else ".txt"
        path = _write_temp(proc.stdout, suffix=suffix)
        return await self._peek_request(
            {
                "action": "open",
                "session": os.environ.get("ITERM_SESSION_ID", ""),
                "kind": "diff",
                "command": _pane_line(_less_command(path)),
                "floating": True,
            }
        )

    async def _peek_file(self, args: list[str]) -> str:
        if len(args) != 1:
            return "Usage: /peek file <path>"
        path = self._resolve_path(args[0])
        if not path.is_file():
            return f"Peek: not a file: {args[0]}"
        return await self._peek_request(
            {
                "action": "open",
                "session": os.environ.get("ITERM_SESSION_ID", ""),
                "kind": "file",
                "command": _pane_line(_less_command(path)),
                "floating": True,
            }
        )

    async def _peek_image(self, args: list[str]) -> str:
        if len(args) != 1:
            return "Usage: /peek image <path>"
        path = self._resolve_path(args[0])
        if not path.is_file():
            return f"Peek: not a file: {args[0]}"
        return await self._peek_request(
            {
                "action": "open",
                "session": os.environ.get("ITERM_SESSION_ID", ""),
                "kind": "image",
                "command": _pane_line(_image_command(path)),
                "floating": True,
            }
        )
