"""iTerm2-side helper for Penny Pax.

Runs one background process that holds an iTerm2 Python API connection and:

- registers the ``Pax`` status-bar component, reading the ``user.pax_*`` session
  variables the ``iterm2`` Pax plugin writes;
- polls live sessions for cross-tab attention and native unread counts;
- listens on a Unix socket so ``/peek`` can open a floating (or split) pane.

The plugin spawns this helper when needed; it reconnects if iTerm2 restarts.
"""

from __future__ import annotations

# Implements: REQ-ITERM2HUD-001, REQ-ITERM2HUD-002, REQ-ITERM2HUD-003, REQ-ITERM2HUD-005, REQ-ITERM2HUD-006, REQ-ITERM2HUD-007, REQ-ITERM2HUD-008
import asyncio
import base64
import binascii
from contextlib import suppress
import copy
import fcntl
import html
import json
import os
from pathlib import Path
import re
import sys
import time
import traceback
from typing import TYPE_CHECKING, Any

import iterm2

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

SOCKET_NAME = "helper.sock"
LOCK_NAME = "helper.lock"
STATE_KEYS = (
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
_REF_STATE = iterm2.Reference("user.pax_state")
_REF_CALLSIGN = iterm2.Reference("user.pax_callsign")
_REF_STATE_SINCE = iterm2.Reference("user.pax_state_since")
_REF_BLOCKED_SINCE = iterm2.Reference("user.pax_blocked_since")
_REF_BLOCKED = iterm2.Reference("user.pax_blocked")
_REF_BLOCKED_COUNT = iterm2.Reference("user.pax_blocked_count")
_REF_UNREAD = iterm2.Reference("user.pax_unread")
_REF_TOOL = iterm2.Reference("user.pax_tool")
_REF_TOOL_STARTED = iterm2.Reference("user.pax_tool_started")
_REF_TOOL_COUNT = iterm2.Reference("user.pax_tool_count")
_REF_TOOL_ERRORS = iterm2.Reference("user.pax_tool_errors")
_REF_PLAN = iterm2.Reference("user.pax_plan")
_REF_PLAN_BLOCKED = iterm2.Reference("user.pax_plan_blocked")
_REF_PLAN_NEXT = iterm2.Reference("user.pax_plan_next")
_REF_TASKS_COUNT = iterm2.Reference("user.pax_tasks_count")
_REF_TASKS_LABEL = iterm2.Reference("user.pax_tasks_label")
_REF_TASKS_STARTED = iterm2.Reference("user.pax_tasks_started")
_REF_GIT = iterm2.Reference("user.pax_git")
_REF_HOST = iterm2.Reference("user.pax_host")
_REF_FLEET = iterm2.Reference("user.pax_fleet")
_REF_POOL = iterm2.Reference("user.pax_pool")
_REF_MCP = iterm2.Reference("user.pax_mcp")
_REF_MODEL = iterm2.Reference("user.pax_model")
_REF_BRANCH = iterm2.Reference("user.pax_branch")
_REF_DIR = iterm2.Reference("user.pax_dir")
_REF_TITLE = iterm2.Reference("user.pax_title")
_REF_STARTED = iterm2.Reference("user.pax_started")
_REF_HUD_FIELDS = iterm2.Reference("user.pax_hud_fields")
_REF_SESSION_ID = iterm2.Reference("id")
_REF_COLUMNS = iterm2.Reference("columns")
_REF_ROWS = iterm2.Reference("rows")

FALLBACK_FIELDS = (
    {
        "code": "10",
        "label": "Blocked on",
        "group": "attention",
        "order": 10,
        "width": 20,
    },
    {
        "code": "11",
        "label": "Pending count",
        "group": "attention",
        "order": 11,
        "width": 14,
    },
    {
        "code": "12",
        "label": "Unread indicator",
        "group": "attention",
        "order": 12,
        "width": 0,
    },
    {
        "code": "13",
        "label": "Waiting duration",
        "group": "attention",
        "order": 13,
        "width": 12,
    },
    {
        "code": "14",
        "label": "Turn elapsed / idle age",
        "group": "attention",
        "order": 14,
        "width": 16,
    },
    {
        "code": "16",
        "label": "Cross-tab attention",
        "group": "attention",
        "order": 16,
        "width": 18,
    },
    {
        "code": "20",
        "label": "Current tool",
        "group": "activity",
        "order": 20,
        "width": 22,
    },
    {"code": "31", "label": "Plan shape", "group": "plan", "order": 31, "width": 24},
    {"code": "32", "label": "Running tasks", "group": "plan", "order": 32, "width": 22},
    {"code": "40", "label": "Git state", "group": "repo", "order": 40, "width": 18},
    {"code": "62", "label": "Fleet health", "group": "fleet", "order": 62, "width": 11},
    {
        "code": "63",
        "label": "Pool capacity",
        "group": "fleet",
        "order": 63,
        "width": 16,
    },
    {
        "code": "64",
        "label": "Ecosystem tools loaded / total",
        "group": "fleet",
        "order": 64,
        "width": 20,
    },
    {"code": "70", "label": "Terminal size", "group": "host", "order": 70, "width": 16},
)
FALLBACK_WIDTHS = {entry["code"]: entry["width"] for entry in FALLBACK_FIELDS}
FALLBACK_DEFAULT_FIELDS = ("10", "11", "12", "13", "14", "20", "31", "40")
FALLBACK_PRESETS = {
    "standard": list(FALLBACK_DEFAULT_FIELDS),
    "minimal": ["10", "11", "13"],
    "attention": ["10", "11", "12", "13", "14", "16"],
    "fleet": ["40", "62", "63", "64", "70"],
    "none": [],
}
ATTENTION_STATES = {"approval", "question", "sign_in"}
HUD_FONT = "Menlo-Regular 13"
HUD_FONT_SIZE = 13.0
STATUS_FIELD_WIDTH = 20
FIELD_SEPARATOR = " | "
HUD_WIDTH_MARGIN = 2
"""Columns left unused so the HTML component's measured text fits without truncation."""
HUD_CHAR_WIDTH_PT = 7.82666015625
"""Advance width of one Menlo-Regular 13 glyph — the HUD font's character cell."""
HUD_BAR_MARGIN_PT = 28.0
"""Status-bar side margins plus a little slack so the measured text always fits."""
HUD_TRIM_STEPS = 8
"""One-column trims composed below the full width so a slightly narrower frame still fits."""
HUD_FALLBACK_FRACTIONS = (0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2)
"""Fractions of the HUD width composed as extra iTerm2 width-adaptive variants."""
HUD_OK_COLOR = "#2CF54A"
"""Pax theme.SUCCESS under the penny palette — the footer's green."""
HUD_WARN_COLOR = "#D9C152"
"""Pax theme.WARNING under the penny palette — the footer's yellow."""
HUD_ERROR_COLOR = "#FF2424"
"""Pax theme.ERROR under the penny palette — the footer's red."""
HUD_TOOL_COLOR = "#22D3EE"
"""Pax theme.THINKING under the penny palette — the footer's tool-name cyan."""
HUD_MUTED_COLOR = "#9A9086"
"""Pax theme.MUTED under the penny palette — the footer's label and separator grey."""
HUD_FIELD_ORDER = {
    "10": 0,
    "11": 1,
    "12": 2,
    "13": 3,
    "14": 4,
    "16": 5,
    "31": 6,
    "32": 7,
    "40": 8,
    "63": 9,
    "62": 10,
    "64": 11,
    "70": 12,
    "20": 99,
}
"""Pool, fleet, and tools sit together; activity trails at the right end."""
_GIT_TOKEN_RE = re.compile(r"↑\d+|↓\d+|\((?:merging|rebasing|cherry-picking)\)")
_RATIO_RE = re.compile(r"^(\d+)\s*/\s*(\d+)$")
_WORKERS_RE = re.compile(r"^(\d+)\s+workers?$")
_RED_RE = re.compile(
    r"\b(down|unavailable|unreachable|error|fail\w*|offline|stopped|critical|dead)\b"
)
_YELLOW_RE = re.compile(
    r"\b(degrad\w*|warn\w*|partial|starting|initializ\w*|unknown|stale)\b"
)
_GREEN_RE = re.compile(r"\b(ok|healthy|running|ready|active|online|operational|up)\b")
WELCOME_BANNER_MARKER = "for ecosystem health"
"""Text on the welcome panel's hint line; present while the banner is still on screen."""
try:
    _SOURCE_MTIME = Path(__file__).resolve().stat().st_mtime_ns
except OSError:
    _SOURCE_MTIME = 0

_lock_fd: int | None = None
_connection: iterm2.Connection | None = None
_server: asyncio.AbstractServer | None = None
_component: Any = None
_poller_task: asyncio.Task[None] | None = None
_open_sessions: list[str] = []
_attention_cache: list[dict[str, str]] = []
_session_widths: dict[str, int] = {}
_session_heights: dict[str, int] = {}
_session_cell_widths: dict[str, float] = {}
"""Terminal cell width in points per session, measured from its frame and columns."""


def config_dir() -> Path:
    override = os.environ.get("PENNY_ITERM2_DIR")
    return (
        Path(override)
        if override
        else Path.home() / ".config" / "pydantic-ai-pax" / "iterm2"
    )


def socket_path() -> Path:
    return config_dir() / SOCKET_NAME


def lock_path() -> Path:
    return config_dir() / LOCK_NAME


def _ordered_valid(values: Any, codes: Sequence[str]) -> list[str]:
    if isinstance(values, str):
        raw = [part.strip() for part in values.split(",")]
    elif isinstance(values, (list, tuple)):
        raw = [str(item).strip() for item in values]
    else:
        raw = []
    chosen = {part for part in raw if part in codes}
    return [code for code in codes if code in chosen]


def _field_width(value: Any) -> int:
    try:
        return max(0, int(value))
    except TypeError, ValueError:
        return 0


def _fit_field(text: str, width: int) -> str:
    """Center text in a fixed column, splitting odd padding the footer's way."""
    if width <= 0:
        return text
    fitted = text[:width]
    pad = width - len(fitted)
    left = pad // 2
    return " " * left + fitted + " " * (pad - left)


def _load_registry() -> dict[str, Any]:
    path = config_dir() / "fields.json"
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
                    "width": _field_width(
                        item.get("width", FALLBACK_WIDTHS.get(code, 0))
                    ),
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


def _fmt_elapsed(started: Any) -> str:
    text = str(started or "").strip()
    if not text:
        return ""
    try:
        seconds = max(0, int(time.time() - float(text)))
    except TypeError, ValueError:
        return ""
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}"
    return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}"


def _fmt_elapsed_at(started: Any, now: float | None = None) -> str:
    text = str(started or "").strip()
    if not text:
        return ""
    try:
        current = time.time() if now is None else now
        seconds = max(0, int(current - float(text)))
    except TypeError, ValueError:
        return ""
    if seconds >= 24 * 3600:
        return "24h+"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}"
    return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}"


def _short_model(name: Any) -> str:
    text = str(name or "").strip()
    if ":" in text:
        text = text.split(":", 1)[1]
    return text[:24]


def _sanitize(value: Any, limit: int) -> str:
    text = str(value or "")
    cleaned = "".join(
        " " if ch in "\r\n\t" else ch
        for ch in text
        if ch in "\r\n\t"
        or (ord(ch) >= 32 and ord(ch) != 127 and not (0x80 <= ord(ch) <= 0x9F))
    )
    return " ".join(cleaned.split())[:limit].strip()


def hud_variants(
    state: Any,
    model: Any,
    branch: Any,
    directory: Any,
    title: Any,
    plan: Any,
    started: Any,
) -> list[str] | str:
    """Legacy width-adaptive status-bar strings (used when fields is None)."""
    state_text = str(state or "").strip()
    if not state_text:
        return ""
    head = ["Penny Pax"]
    if state_text in {"working", "approval", "question"}:
        elapsed = _fmt_elapsed(started)
        if elapsed:
            head.append(elapsed)
    extras: list[str] = []
    if model:
        extras.append(_short_model(model))
    if branch:
        extras.append(str(branch))
    if plan:
        extras.append(f"plan {plan}")
    variants: list[str] = []
    for count in range(len(extras), 0, -1):
        candidate = FIELD_SEPARATOR.join([*head, *extras[:count]])
        if candidate not in variants:
            variants.append(candidate)
    variants.append(FIELD_SEPARATOR.join(head))
    return variants


def _parse_code_list(raw: Any, codes: Sequence[str] = ()) -> list[str]:
    order = tuple(codes) or _load_registry()["codes"]
    if isinstance(raw, (list, tuple)):
        parts = [str(item).strip() for item in raw]
    else:
        parts = [part.strip() for part in str(raw or "").split(",")]
    chosen = {part for part in parts if part in order}
    return [code for code in order if code in chosen]


def _resolve_fields(hud_fields_var: Any, knob_fields: Any) -> list[str] | None:
    """Return codes, ``[]`` for baseline-only, or ``None`` for legacy."""
    codes = _load_registry()["codes"]
    knob = str(knob_fields or "").strip()
    if knob:
        selected = _parse_code_list(knob, codes)
        if selected:
            return selected
    raw = hud_fields_var
    if raw is None or str(raw).strip() == "":
        return None
    if str(raw).strip().lower() == "none":
        return []
    return _parse_code_list(str(raw), codes)


def _parse_int(value: Any) -> int:
    try:
        return max(0, int(str(value).strip()))
    except TypeError, ValueError:
        return 0


def _prefixed(label: str, text: str) -> str:
    """Render `label: value` from a legacy `label value` string too."""
    if not text:
        return text
    if text == label:
        return f"{label}:"
    for prefix in (f"{label}:", f"{label} "):
        if text.startswith(prefix):
            rest = text[len(prefix) :].strip()
            return f"{label}: {rest}" if rest else f"{label}:"
    return text


def _git_label(text: str) -> str:
    """Put a colon after the branch name: `main: ↑29 (rebasing)`."""
    if not text:
        return text
    branch, sep, rest = text.partition(" ")
    if sep:
        if branch.endswith(":"):
            return text
        return f"{branch}: {rest}"
    if text.endswith(":"):
        return text
    end = len(text)
    for index, char in enumerate(text):
        if char in "↑↓*(":
            end = index
            break
    name, suffix = text[:end], text[end:]
    return f"{name}: {suffix}" if suffix else f"{name}:"


def _state_badge(state_text: str) -> str:
    """The state word shown in the tool slot when no tool is running."""
    labels = {
        "approval": "approval",
        "question": "question",
        "sign_in": "sign-in",
    }
    return labels.get(state_text, state_text)


def _escape_html(text: str) -> str:
    """Escape text for the iTerm2 status bar's minimal HTML parser."""
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def _colored(text: str, color: str | None = None) -> str:
    """Escape text and paint it; uncoloured text takes the footer's muted chrome grey."""
    escaped = _escape_html(text)
    if not text:
        return escaped
    return f'<font color="{color or HUD_MUTED_COLOR}">{escaped}</font>'


def _value_color(value: str) -> str | None:
    """Color for a `label: value` reading, matching the HUD's state mapping."""
    text = value.strip().lower()
    if not text:
        return None
    if match := _RATIO_RE.match(text):
        ok, total = int(match.group(1)), int(match.group(2))
        if total <= 0 or ok <= 0:
            return HUD_ERROR_COLOR
        return HUD_OK_COLOR if ok >= total else HUD_WARN_COLOR
    if match := _WORKERS_RE.match(text):
        return HUD_OK_COLOR if int(match.group(1)) > 0 else HUD_ERROR_COLOR
    if text.startswith(("not ", "no ")) or _RED_RE.search(text):
        return HUD_ERROR_COLOR
    if _YELLOW_RE.search(text):
        return HUD_WARN_COLOR
    if _GREEN_RE.search(text):
        return HUD_OK_COLOR
    return None


def _label_value_html(text: str) -> str:
    """Mute the label and colour its value after the first colon, as the footer does."""
    colon = text.find(":")
    if colon == -1:
        return _colored(text)
    rest = text[colon + 1 :]
    lead_len = len(rest) - len(rest.lstrip(" "))
    core = rest.strip(" ")
    trail = rest[lead_len + len(core) :]
    color = _value_color(core)
    return (
        _colored(text[: colon + 1])
        + _colored(rest[:lead_len])
        + _colored(core, color)
        + _colored(trail)
    )


def _git_field_html(text: str) -> str:
    """Mute the branch and color ahead green, behind red, and in-progress markers yellow."""
    parts: list[str] = []
    cursor = 0
    for match in _GIT_TOKEN_RE.finditer(text):
        if match.start() > cursor:
            parts.append(_colored(text[cursor : match.start()]))
        token = match.group(0)
        if token.startswith("↑"):
            color = HUD_OK_COLOR
        elif token.startswith("↓"):
            color = HUD_ERROR_COLOR
        else:
            color = HUD_WARN_COLOR
        parts.append(_colored(token, color))
        cursor = match.end()
    if cursor < len(text):
        parts.append(_colored(text[cursor:]))
    return "".join(parts)


def _tool_field_html(text: str) -> str:
    """Colour a running tool's name cyan like the footer's activity field; states stay muted."""
    stripped = text.strip()
    if not stripped or stripped.startswith("pax:"):
        return _colored(text)
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()) :]
    name, sep, rest = stripped.partition(": ")
    body = _colored(name, HUD_TOOL_COLOR) + (_colored(f": {rest}") if sep else "")
    return _colored(lead) + body + _colored(trail)


def _hud_field_html(code: str, text: str) -> str:
    """Render one fitted field as HTML; widths are measured on the plain text first."""
    if code == "40":
        return _git_field_html(text)
    if code in {"62", "63", "64"}:
        return _label_value_html(text)
    if code == "20":
        return _tool_field_html(text)
    return _colored(text)


def _hud_column_widths(
    naturals: Sequence[int], weights: Sequence[int], available: int
) -> list[int]:
    """Fixed, width-scaled columns, borrowing from columns with slack so text fits.

    Same allocation the footer uses for its own fixed-width columns, so the
    status bar and footer line up as one layout.
    """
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


def _render_hud_fields(
    fields_in: Sequence[tuple[str, str]],
    widths: Mapping[str, int],
    target_width: int | None,
) -> str | None:
    """Join fields with FIELD_SEPARATOR, expanding them to fill target_width.

    Returns None when target_width is given and the natural text does not fit.
    """
    separator = _colored(FIELD_SEPARATOR)
    weights = [widths.get(code) or STATUS_FIELD_WIDTH for code, _ in fields_in]
    if target_width is None or target_width <= 0:
        fitted = [
            (
                code,
                _fit_field(
                    text,
                    widths.get(code, STATUS_FIELD_WIDTH if code == "head" else 0),
                ),
            )
            for code, text in fields_in
        ]
        if fitted:
            code, last = fitted[-1]
            fitted[-1] = (code, last.rstrip())
        return separator.join(_hud_field_html(code, text) for code, text in fitted)
    sep_total = len(FIELD_SEPARATOR) * max(0, len(fields_in) - 1)
    available = target_width - sep_total
    naturals = [len(text) for _, text in fields_in]
    if available < sum(naturals):
        return None
    field_widths = _hud_column_widths(naturals, weights, available)
    parts = [
        _hud_field_html(code, _fit_field(text, max(1, field_width)))
        for (code, text), field_width in zip(fields_in, field_widths, strict=True)
    ]
    return separator.join(parts)


def compose_hud(
    values: Mapping[str, Any],
    *,
    fields: Sequence[str] | None = None,
    now: float | None = None,
    attention_count: int = 0,
    width: int | None = None,
) -> list[str] | str:
    """Render selected HUD field codes, expanding field widths to fill the terminal."""
    state_text = str(values.get("pax_state") or "").strip()
    if not state_text:
        return ""
    if fields is None:
        variants = hud_variants(
            state_text,
            values.get("pax_model"),
            values.get("pax_branch"),
            values.get("pax_dir"),
            values.get("pax_title"),
            values.get("pax_plan"),
            values.get("pax_started"),
        )
        if isinstance(variants, list):
            return [_colored(variant) for variant in variants]
        return _colored(variants)
    widths = {
        entry["code"]: int(entry.get("width", 0))
        for entry in _load_registry()["fields"]
    }
    selected = set(fields)
    callsign = _sanitize(values.get("pax_callsign"), STATUS_FIELD_WIDTH)
    timestamp = time.time() if now is None else now
    blocked = state_text in ATTENTION_STATES
    baseline = callsign or "Penny Pax"
    head: list[tuple[str, str]] = [("head", baseline)]
    if blocked:
        label = _sanitize(values.get("pax_blocked"), 40) if "10" in selected else ""
        if label:
            head.append(("10", label))
        if "13" in selected:
            waiting = _fmt_elapsed_at(
                values.get("pax_blocked_since") or values.get("pax_state_since"),
                timestamp,
            )
            if waiting:
                head.append(("13", f"waiting {waiting}"))
        if "11" in selected:
            count = _sanitize(values.get("pax_blocked_count"), 48)
            if count:
                head.append(("11", count))
    elif "14" in selected:
        if state_text == "working":
            elapsed = _fmt_elapsed_at(values.get("pax_started"), timestamp)
        else:
            elapsed = _fmt_elapsed_at(values.get("pax_state_since"), timestamp)
        if elapsed:
            head.append(("14", f"elapsed: {elapsed}"))

    fragments: list[tuple[int, str, str]] = []

    def add(code: str, text: str, tier: int) -> None:
        if text:
            fragments.append((tier, code, text))

    if "16" in selected and attention_count > 0:
        text = (
            "1 pax needs input"
            if attention_count == 1
            else f"{attention_count} pax need input"
        )
        add("16", text, 4)
    if "20" in selected:
        tool = _sanitize(values.get("pax_tool"), 24)
        if tool:
            elapsed = _fmt_elapsed_at(values.get("pax_tool_started"), timestamp)
            text = f"{tool}: {elapsed}" if elapsed else tool
        else:
            text = f"pax: {_state_badge(state_text)}"
        add("20", text, 2)
    if "31" in selected:
        plan = _sanitize(values.get("pax_plan"), 20)
        if plan:
            blocked_count = _parse_int(values.get("pax_plan_blocked"))
            text = f"tasks: {plan}"
            if blocked_count:
                text += f" ({blocked_count} blocked)"
            add("31", text, 2)
    if "32" in selected:
        count = _parse_int(values.get("pax_tasks_count"))
        if count:
            label = _sanitize(values.get("pax_tasks_label"), 24)
            elapsed = _fmt_elapsed_at(values.get("pax_tasks_started"), timestamp)
            if count == 1:
                detail = " ".join(part for part in (label, elapsed) if part)
                text = f"1 task ({detail})" if detail else "1 task"
            elif label:
                detail = " ".join(part for part in (label, elapsed) if part)
                text = f"{count} tasks ({detail})"
            else:
                text = f"{count} tasks running"
            add("32", text, 2)
    if "40" in selected:
        add("40", _git_label(_sanitize(values.get("pax_git"), 48)), 3)
    if "62" in selected:
        add("62", _prefixed("fleet", _sanitize(values.get("pax_fleet"), 24)), 3)
    if "63" in selected:
        add("63", _prefixed("pool", _sanitize(values.get("pax_pool"), 24)), 3)
    if "64" in selected:
        mcp = _sanitize(values.get("pax_mcp"), 24)
        if mcp.startswith("mcp ") and mcp.endswith(" tools"):
            mcp = f"tools: {mcp[4:-6]}"
        add("64", mcp, 3)
    if "70" in selected:
        add("70", _sanitize(values.get("pax_size"), 32), 3)

    ordered = sorted(
        fragments, key=lambda item: (HUD_FIELD_ORDER.get(item[1], 50), item[1])
    )
    steps: list[list[tuple[int, str, str]]] = [list(ordered)]
    current = list(ordered)
    for tier in (4, 3, 2):
        filtered = [item for item in current if item[0] != tier]
        if filtered == current:
            continue
        current = filtered
        steps.append(current)
    steps.append([])

    def fields_for(items: list[tuple[int, str, str]]) -> list[tuple[str, str]]:
        return [*head, *((code, text) for _, code, text in items)]

    if width is not None and width > 0:
        for items in steps:
            rendered = _render_hud_fields(fields_for(items), widths, width)
            if rendered is not None:
                return [rendered]
        return [_hud_field_html("head", _fit_field(baseline, width))]

    variants: list[str] = []
    for items in steps:
        candidate = _render_hud_fields(fields_for(items), widths, None) or ""
        if candidate not in variants:
            variants.append(candidate)
    return variants


def hud_width_columns(columns: int, cell_width_pt: float) -> int | None:
    """HUD columns that fill the status bar's point width.

    The status bar lays text out in the HUD font (a fixed point advance), not
    in terminal cells, so the budget scales `columns` by the terminal cell
    width in points. Without a measured cell width it falls back to `columns`.
    """
    if columns <= 0:
        return None
    if cell_width_pt > 0:
        px_width = columns * cell_width_pt
        return max(1, int((px_width - HUD_BAR_MARGIN_PT) / HUD_CHAR_WIDTH_PT))
    return max(1, columns - HUD_WIDTH_MARGIN)


def hud_width_variants(
    values: Mapping[str, Any],
    *,
    fields: Sequence[str] | None,
    attention_count: int,
    width: int | None,
) -> list[str] | str:
    """Compose the HUD at `width` plus progressively narrower variants.

    iTerm2 shows the widest returned variant that fits the component's current
    width, and until its next layout pass that width is the previously drawn
    string's width. A single variant that measures a fraction of a point wider
    than that window fails the fit test and leaves the status bar empty, so a
    ladder of trimmed and reduced-width variants keeps one of them fitting.
    """
    if width is None or width <= 0:
        return compose_hud(
            values, fields=fields, attention_count=attention_count, width=None
        )
    targets: list[int] = [width]
    for step in range(1, HUD_TRIM_STEPS + 1):
        if width - step > 0:
            targets.append(width - step)
    for fraction in HUD_FALLBACK_FRACTIONS:
        candidate = int(width * fraction)
        if candidate > 0 and candidate not in targets:
            targets.append(candidate)
    variants: list[str] = []
    for target in targets:
        rendered = compose_hud(
            values, fields=fields, attention_count=attention_count, width=target
        )
        html = rendered[0] if isinstance(rendered, list) and rendered else rendered
        if isinstance(html, str) and html and html not in variants:
            variants.append(html)
    return variants


def _popover_html(
    values: Mapping[str, Any],
    *,
    state: str,
    attention: Sequence[Mapping[str, str]] = (),
) -> str:
    def row(label: str, key: str) -> str:
        value = html.escape(str(values.get(key) or ""))
        if not value:
            return ""
        return f"<p><b>{html.escape(label)}:</b> {value}</p>"

    elapsed = (
        _fmt_elapsed(values.get("pax_started"))
        if state in {"working", "approval", "question"}
        else ""
    )
    state_line = f"<p><b>State:</b> {html.escape(state)}"
    if elapsed:
        state_line += f" ({elapsed})"
    state_line += "</p>"
    attention_html = ""
    if attention:
        items = "".join(
            "<p>• "
            + html.escape(str(item.get("name") or item.get("session_id") or ""))
            + " — "
            + html.escape(str(item.get("state") or ""))
            + (
                f" ({html.escape(str(item.get('age') or 'age unknown'))})"
                if item.get("age")
                else " (age unknown)"
            )
            + "</p>"
            for item in attention
        )
        attention_html = f"<p><b>Other paused tabs:</b></p>{items}"
    parts = (
        state_line,
        row("Callsign", "pax_callsign"),
        row("Blocked on", "pax_blocked"),
        row("Pending", "pax_blocked_count"),
        attention_html,
        row("Tool", "pax_tool"),
        row("Plan", "pax_plan"),
        row("Plan next", "pax_plan_next"),
        row("Tasks", "pax_tasks_label"),
        row("Git", "pax_git"),
        row("Fleet", "pax_fleet"),
        row("Pool", "pax_pool"),
        row("MCP", "pax_mcp"),
        row("Host", "pax_host"),
        row("Model", "pax_model"),
        row("Branch", "pax_branch"),
        row("Directory", "pax_dir"),
        row("Conversation", "pax_title"),
    )
    body = "".join(part for part in parts if part)
    return f"<body style='font-family:-apple-system;font-size:12px'>{body}</body>"


def _font_size(value: str) -> float:
    text = value.strip()
    if not text:
        return 0.0
    try:
        return float(text.rsplit(" ", 1)[-1])
    except ValueError:
        return 0.0


def _bump_font(value: Any) -> str:
    text = str(value or "").strip()
    if text and _font_size(text) >= HUD_FONT_SIZE:
        return text
    return HUD_FONT


def _layout_has_pax(layout: Any) -> bool:
    if not isinstance(layout, dict):
        return False
    components = layout.get("components")
    if not isinstance(components, list):
        return False
    for component in components:
        if not isinstance(component, dict):
            continue
        configuration = component.get("configuration")
        if not isinstance(configuration, dict):
            continue
        raw = configuration.get("registration request v2")
        if not isinstance(raw, str) or not raw:
            continue
        try:
            decoded = base64.b64decode(raw)
        except binascii.Error, ValueError, TypeError:
            decoded = b""
        if b"pax_hud" in decoded:
            return True
    return False


HUD_TEXT_COLOR: dict[str, Any] = {
    "Red Component": 0.5972345501508293,
    "Green Component": 0.5660595424423387,
    "Blue Component": 0.5298580708014077,
    "Alpha Component": 1.0,
    "Color Space": "P3",
}
"""Footer muted grey #9A9086, converted to Display P3 for the iTerm2 status bar."""

HUD_BACKGROUND_COLOR: dict[str, Any] = {
    "Red Component": 0.0,
    "Green Component": 0.0,
    "Blue Component": 0.0,
    "Alpha Component": 1.0,
    "Color Space": "P3",
}
"""Black status-bar background, matching the component's shared background knob."""


def _updated_hud_layout(layout: Any) -> dict[str, Any] | None:
    if not _layout_has_pax(layout):
        return None
    updated: dict[str, Any] = copy.deepcopy(layout)

    def bump(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in list(node.items()):
                if key == "font" and isinstance(value, str):
                    node[key] = _bump_font(value)
                elif key == "shared font" and isinstance(value, str):
                    if value.strip():
                        node[key] = _bump_font(value)
                elif key == "shared text color" and isinstance(value, dict):
                    node[key] = dict(HUD_TEXT_COLOR)
                else:
                    bump(value)
        elif isinstance(node, list):
            for item in node:
                bump(item)

    bump(updated)
    advanced = updated.setdefault("advanced configuration", {})
    if isinstance(advanced, dict):
        advanced["background color"] = dict(HUD_BACKGROUND_COLOR)
    return updated if updated != layout else None


async def _apply_status_bar_font(connection: iterm2.Connection) -> bool:
    profile_api = getattr(iterm2, "Profile", None)
    if profile_api is None:
        return False
    profiles = await profile_api.async_get(connection)
    changed = False
    for profile in profiles:
        properties = getattr(profile, "all_properties", {}) or {}
        updated = _updated_hud_layout(properties.get("Status Bar Layout"))
        if updated is None:
            continue
        await profile._async_simple_set("Status Bar Layout", updated)
        changed = True
    return changed


async def _register_status_bar(
    connection: iterm2.Connection,
) -> iterm2.StatusBarComponent:
    global _component
    component = iterm2.StatusBarComponent(
        short_description="Pax",
        detailed_description="Penny Pax session state; click for detail",
        knobs=[
            iterm2.StringKnob(
                name="Fields",
                placeholder="10,11,20,40",
                default_value="",
                key="fields",
            )
        ],
        exemplar="Penny Pax | elapsed: 12s | shell: 42s | main*↑2↓1",
        update_cadence=1.0,
        identifier="com.bodai.penny-pax.hud",
        format=iterm2.StatusBarComponent.Format.HTML,
    )

    async def pax_hud(
        knobs: dict[str, Any],
        state: Any = _REF_STATE,
        callsign: Any = _REF_CALLSIGN,
        state_since: Any = _REF_STATE_SINCE,
        blocked_since: Any = _REF_BLOCKED_SINCE,
        blocked: Any = _REF_BLOCKED,
        blocked_count: Any = _REF_BLOCKED_COUNT,
        unread: Any = _REF_UNREAD,
        tool: Any = _REF_TOOL,
        tool_started: Any = _REF_TOOL_STARTED,
        tool_count: Any = _REF_TOOL_COUNT,
        tool_errors: Any = _REF_TOOL_ERRORS,
        plan: Any = _REF_PLAN,
        plan_blocked: Any = _REF_PLAN_BLOCKED,
        plan_next: Any = _REF_PLAN_NEXT,
        tasks_count: Any = _REF_TASKS_COUNT,
        tasks_label: Any = _REF_TASKS_LABEL,
        tasks_started: Any = _REF_TASKS_STARTED,
        git: Any = _REF_GIT,
        host: Any = _REF_HOST,
        fleet: Any = _REF_FLEET,
        pool: Any = _REF_POOL,
        mcp: Any = _REF_MCP,
        model: Any = _REF_MODEL,
        branch: Any = _REF_BRANCH,
        directory: Any = _REF_DIR,
        title: Any = _REF_TITLE,
        started: Any = _REF_STARTED,
        hud_fields: Any = _REF_HUD_FIELDS,
        _session_id: Any = _REF_SESSION_ID,
        session_columns: Any = _REF_COLUMNS,
        session_rows: Any = _REF_ROWS,
    ) -> list[str] | str:
        values = {
            "pax_state": state,
            "pax_callsign": callsign,
            "pax_state_since": state_since,
            "pax_blocked_since": blocked_since,
            "pax_blocked": blocked,
            "pax_blocked_count": blocked_count,
            "pax_unread": unread,
            "pax_tool": tool,
            "pax_tool_started": tool_started,
            "pax_tool_count": tool_count,
            "pax_tool_errors": tool_errors,
            "pax_plan": plan,
            "pax_plan_blocked": plan_blocked,
            "pax_plan_next": plan_next,
            "pax_tasks_count": tasks_count,
            "pax_tasks_label": tasks_label,
            "pax_tasks_started": tasks_started,
            "pax_git": git,
            "pax_host": host,
            "pax_fleet": fleet,
            "pax_pool": pool,
            "pax_mcp": mcp,
            "pax_model": model,
            "pax_branch": branch,
            "pax_dir": directory,
            "pax_title": title,
            "pax_started": started,
            "pax_hud_fields": hud_fields,
        }
        knob = knobs.get("fields") if isinstance(knobs, dict) else None
        selected = _resolve_fields(hud_fields, knob)
        current_id = str(_session_id or "")
        attention_count = sum(
            1 for item in _attention_cache if item.get("session_id") != current_id
        )
        columns_width = _parse_int(session_columns) or _session_widths.get(
            current_id, 0
        )
        rows_height = _parse_int(session_rows) or _session_heights.get(current_id, 0)
        if columns_width and rows_height:
            values["pax_size"] = f"{columns_width}×{rows_height}"
        width = hud_width_columns(
            columns_width, _session_cell_widths.get(current_id, 0.0)
        )
        return hud_width_variants(
            values,
            fields=selected,
            attention_count=attention_count,
            width=width,
        )

    pax_hud = iterm2.StatusBarRPC(pax_hud)

    async def _on_click(session_id: str) -> None:
        values: dict[str, Any] = {}
        try:
            app = await iterm2.async_get_app(connection)
            session = app.get_session_by_id(session_id)
            if session is not None:
                for key in STATE_KEYS:
                    try:
                        values[key] = await session.async_get_variable(f"user.{key}")
                    except Exception:  # noqa: BLE001 - missing var is expected
                        values[key] = ""
            state = str(values.get("pax_state") or "").strip()
            attention = [
                item
                for item in _attention_cache
                if item.get("session_id") != session_id
            ]
            await component.async_open_popover(
                session_id,
                _popover_html(values, state=state, attention=attention),
                iterm2.Size(420, 320),
            )
        except Exception:  # noqa: BLE001 - click handler must not break
            traceback.print_exc()

    await component.async_register(connection, pax_hud, onclick=_on_click)
    _component = component
    return component


async def _dispatch(request: dict[str, Any]) -> dict[str, Any]:
    action = request.get("action", "open")
    if action == "ping":
        return {"ok": True, "message": "pong", "source_mtime": _SOURCE_MTIME}
    if action == "close":
        count = await _close_panes()
        return {"ok": True, "message": f"Closed {count} peek pane(s)."}
    if action == "open":
        return await _open_pane(request)
    if action == "banner":
        return {"ok": True, "present": await _banner_present(request.get("session"))}
    return {"ok": False, "error": f"Unknown action: {action}"}


async def _banner_present(raw_session: Any) -> bool | None:
    """Whether the welcome banner's hint line is still on the visible screen."""
    if _connection is None:
        return None
    raw = str(raw_session or "").strip()
    guid = raw.split(":", 1)[-1] if raw else ""
    app = await iterm2.async_get_app(_connection)
    session = app.get_session_by_id(guid) if guid else None
    if session is None and not guid:
        window = app.current_terminal_window
        if window is not None and window.current_tab is not None:
            session = window.current_tab.current_session
    if session is None:
        return None
    try:
        contents = await session.async_get_screen_contents()
    except Exception:  # noqa: BLE001 - background_task: a screen read never breaks the helper
        return None
    return any(
        WELCOME_BANNER_MARKER in contents.line(index).string()
        for index in range(contents.number_of_lines)
    )


async def _close_panes() -> int:
    global _open_sessions
    if _connection is None:
        _open_sessions = []
        return 0
    app = await iterm2.async_get_app(_connection)
    closed = 0
    for session_id in _open_sessions:
        session = app.get_session_by_id(session_id)
        if session is not None:
            with suppress(Exception):
                await session.async_close()
                closed += 1
    _open_sessions = []
    return closed


async def _open_pane(request: dict[str, Any]) -> dict[str, Any]:
    if _connection is None:
        return {"ok": False, "error": "Not connected to iTerm2."}
    raw_session = str(request.get("session") or "").strip()
    guid = raw_session.split(":", 1)[-1] if raw_session else ""
    app = await iterm2.async_get_app(_connection)
    session = app.get_session_by_id(guid) if guid else None
    if session is None and not guid:
        window = app.current_terminal_window
        if window is not None and window.current_tab is not None:
            session = window.current_tab.current_session
    if session is None:
        return {"ok": False, "error": "Could not find the iTerm2 session."}
    tab = session.tab
    if tab is None:
        return {"ok": False, "error": "The iTerm2 session is not in a tab."}
    command = str(request.get("command") or "").strip()
    if not command:
        return {"ok": False, "error": "No command given."}
    kind = str(request.get("kind") or "text")
    if request.get("replace", True):
        await _close_panes()
    floating_error: Exception | None = None
    if request.get("floating", True):
        try:
            pane = await tab.async_create_floating_session()
            await asyncio.sleep(0.35)
            await pane.async_send_text(command + "\n")
            _open_sessions.append(pane.session_id)
            return {
                "ok": True,
                "message": f"Opened floating {kind} pane.",
                "pane": pane.session_id,
            }
        except Exception as exc:  # noqa: BLE001 - fall back to split pane
            floating_error = exc
    try:
        pane = await session.async_split_pane(vertical=True)
        await asyncio.sleep(0.35)
        await pane.async_send_text(command + "\n")
        _open_sessions.append(pane.session_id)
        return {
            "ok": True,
            "message": f"Opened split {kind} pane.",
            "pane": pane.session_id,
        }
    except Exception as exc:  # noqa: BLE001 - report pane creation failure
        detail = (
            f"floating: {floating_error}; split: {exc}" if floating_error else str(exc)
        )
        return {"ok": False, "error": f"Could not open a pane ({detail})."}


async def _handle_client(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    try:
        line = await asyncio.wait_for(reader.readline(), timeout=5)
        request = json.loads(line)
        if not isinstance(request, dict):
            raise TypeError("request must be a JSON object")
        response = await _dispatch(request)
    except Exception as exc:  # noqa: BLE001 - turn failure into reply
        response = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    try:
        with suppress(Exception):
            writer.write((json.dumps(response) + "\n").encode())
            await writer.drain()
    finally:
        writer.close()
        with suppress(Exception):
            await writer.wait_closed()


def _remove_socket() -> None:
    with suppress(OSError):
        socket_path().unlink()


def _pid_alive(raw: Any) -> bool:
    text = str(raw or "").strip()
    if not text:
        return True
    try:
        pid = int(text)
    except ValueError:
        return True
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _iter_sessions(app: Any) -> list[Any]:
    sessions: list[Any] = []
    seen: set[str] = set()
    for window in getattr(app, "windows", ()) or ():
        for tab in getattr(window, "tabs", ()) or ():
            for session in (
                *(getattr(tab, "sessions", ()) or ()),
                *(getattr(tab, "floating_sessions", ()) or ()),
            ):
                sid = str(getattr(session, "session_id", "") or id(session))
                if sid in seen:
                    continue
                seen.add(sid)
                sessions.append(session)
    return sessions


async def _get_var(session: Any, name: str) -> str:
    try:
        value = await session.async_get_variable(f"user.{name}")
    except Exception:  # noqa: BLE001 - missing var is normal
        return ""
    return str(value or "")


async def _poll_once(connection: iterm2.Connection, now: float | None = None) -> None:
    global _attention_cache
    timestamp = time.time() if now is None else now
    app = await iterm2.async_get_app(connection)
    attention: list[dict[str, str]] = []
    for session in _iter_sessions(app):
        sid = str(getattr(session, "session_id", "") or "")
        size = getattr(session, "grid_size", None)
        width = int(getattr(size, "width", 0) or 0) if size is not None else 0
        height = int(getattr(size, "height", 0) or 0) if size is not None else 0
        if not width:
            try:
                width = _parse_int(await session.async_get_variable("columns"))
            except Exception:  # noqa: BLE001 - terminal width is best effort
                width = 0
        if not height:
            try:
                height = _parse_int(await session.async_get_variable("rows"))
            except Exception:  # noqa: BLE001 - tui_handler: terminal height is best effort
                height = 0
        if sid and width > 0:
            _session_widths[sid] = width
        if sid and height > 0:
            _session_heights[sid] = height
        frame = getattr(session, "frame", None)
        frame_width = int(getattr(getattr(frame, "size", None), "width", 0) or 0)
        if sid and width > 0 and frame_width > 0:
            _session_cell_widths[sid] = frame_width / width
        state = (await _get_var(session, "pax_state")).strip()
        if not state:
            continue
        name = str(getattr(session, "name", "") or sid[:8] or "session")
        fields_raw = await _get_var(session, "pax_hud_fields")
        selected = (
            _parse_code_list(fields_raw)
            if fields_raw and fields_raw.lower() != "none"
            else []
        )
        unread = 0
        if "12" in selected:
            unread = _parse_int(await _get_var(session, "pax_unread"))
        if _component is not None and sid:
            with suppress(Exception):
                await _component.async_set_unread_count(sid, unread)
        if state not in ATTENTION_STATES:
            continue
        if not _pid_alive(await _get_var(session, "pax_pid")):
            continue
        started = await _get_var(session, "pax_blocked_since") or await _get_var(
            session, "pax_state_since"
        )
        attention.append(
            {
                "session_id": sid,
                "name": name,
                "state": state,
                "age": _fmt_elapsed_at(started, timestamp),
            }
        )
    _attention_cache = attention


async def _poll_loop(connection: iterm2.Connection) -> None:
    while True:
        with suppress(Exception):
            await _poll_once(connection)
        await asyncio.sleep(2.0)


async def _serve_connection(connection: iterm2.Connection) -> None:
    global _connection, _poller_task
    _connection = connection
    try:
        await _apply_status_bar_font(connection)
        await _register_status_bar(connection)
        print("status bar component registered", flush=True)
    except Exception:  # noqa: BLE001 - HUD is optional; keep serving /peek
        traceback.print_exc()
    path = socket_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        os.chmod(path.parent, 0o700)
    _remove_socket()
    server = await asyncio.start_unix_server(_handle_client, path=str(path))
    with suppress(OSError):
        os.chmod(path, 0o600)
    globals()["_server"] = server
    _poller_task = asyncio.create_task(_poll_loop(connection))
    print(f"helper listening on {path}", flush=True)


def _shutdown() -> None:
    global _server, _poller_task, _connection, _component
    with suppress(Exception):
        if _poller_task is not None and not _poller_task.done():
            _poller_task.cancel()
    with suppress(Exception):
        if _server is not None:
            _server.close()
    _server = None
    _poller_task = None
    _connection = None
    _component = None
    _attention_cache.clear()
    _session_widths.clear()
    _session_cell_widths.clear()


def _acquire_lock() -> None:
    global _lock_fd
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("helper already running", file=sys.stderr, flush=True)
        os.close(fd)
        sys.exit(0)
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    _lock_fd = fd


def main() -> None:
    _acquire_lock()
    while True:
        try:
            connection = iterm2.Connection()
            connection.run(True, _serve_connection, False)
        except KeyboardInterrupt, SystemExit:
            raise
        except Exception:  # noqa: BLE001 - reconnect after connection failure
            traceback.print_exc()
        finally:
            _shutdown()
            _remove_socket()
        time.sleep(1.0)


if __name__ == "__main__":
    main()
