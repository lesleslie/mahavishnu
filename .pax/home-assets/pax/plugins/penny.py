"""Penny's welcome panel and on-demand Bodai ecosystem health view."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
from pathlib import Path
import random
import re
import sys
from textwrap import indent
import time
from typing import TYPE_CHECKING

import httpx
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai_pax.commands import Command
from pydantic_ai_pax.plugins import (
    ConversationChanged,
    Plugin,
    SessionEnd,
    SessionStart,
    StatusSegment,
)
from rich import box
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from rich.console import Console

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
SWEEP_WIDTH = 7
SWEEP_FRAMES = 18
SWEEP_INTERVAL = 0.05
# A healthy component can be slow when several sessions probe at once:
# Akosha's /health takes ~150-230ms alone and over 2s at five concurrent
# starts. At 0.35s that read as "down" whenever sessions overlapped, so
# the budget must clear the slowest healthy response with headroom.
STARTUP_BUDGET = 3.0
STAR_SECONDS = 5.0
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
    "degraded": "#FFF566",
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


def _row(label: str, status: str) -> Text:
    row = Text(f"{label}  ")
    row.append(status, style=STYLES.get(status, "dim"))
    return row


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


async def _play_splash(
    console: Console,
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

    splash = _load_welcome_splash()
    if (
        splash is not None
        and not console.no_color
        and console.color_system
        and splash[1] <= console.width
        and splash[2] + SPLASH_CHROME_ROWS <= console.height
    ):
        await _play_splash(
            console, splash, video_frame, welcome, health, pending, stars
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
            live.update(welcome(sweep=(start, start + sweep_width)), refresh=True)
        await asyncio.sleep(SWEEP_INTERVAL)
        await _finish_health(health, pending)
        live.update(welcome(), refresh=True)
        await stars(live)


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


# The footer's `branch` and `kit` segments: small, self-contained helpers beside
# (not mixed into) the splash and fleet panel code.
BRANCH_REFRESH_SECONDS = 1.0
KIT_REFRESH_SECONDS = 10.0
KIT_SESSION_RE = re.compile(
    r"""['"]session_id['"]\s*:\s*['"](conv:[A-Za-z0-9_-]+)['"]"""
)
KIT_CALLSIGN_RE = re.compile(r"""['"]callsign['"]\s*:\s*['"]([^'"]+)['"]""")
_WAKE_PAYLOAD_RE = re.compile(r"""['"]wake['"]\s*:\s*\{""")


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


def _wake_identity(messages: object) -> tuple[str, str] | None:
    """Latest `(kit session id, callsign)` from a wake result in the conversation."""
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
                if not session:
                    continue
                callsign = KIT_CALLSIGN_RE.search(text)
                if callsign:
                    return session.group(1), callsign.group(1)
    return None


class Penny(Plugin):
    """One quiet welcome panel, with the canonical fleet snapshot on demand."""

    def __init__(self, host, settings) -> None:
        super().__init__(host, settings)
        self._branch = ""
        self._callsign = ""
        self._kit_session_id: str | None = None
        self._conversation_id: str | None = None
        self._footer_task: asyncio.Task[None] | None = None
        self._footer_stop: asyncio.Event | None = None

    def get_status_segments(self) -> Sequence[StatusSegment]:
        if os.environ.get("PENNY_LAUNCH") != "1":
            return ()
        return (self._branch_segment, self._kit_segment)

    def _branch_segment(self) -> str:
        return self._branch

    def _kit_segment(self) -> str:
        return self._callsign

    async def on_conversation_changed(self, event: ConversationChanged) -> None:
        if event.conversation_id != self._conversation_id:
            self._conversation_id = event.conversation_id
            self._kit_session_id = None
            self._callsign = ""

    async def on_session_end(self, event: SessionEnd) -> None:
        stop, self._footer_stop = self._footer_stop, None
        task, self._footer_task = self._footer_task, None
        if stop is not None:
            stop.set()
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    def _start_footer(self) -> None:
        if self._footer_task is not None:
            return
        stop = asyncio.Event()
        self._footer_stop = stop
        self._footer_task = asyncio.create_task(
            self._watch_footer(stop), name="penny-footer"
        )

    async def _watch_footer(self, stop: asyncio.Event) -> None:
        next_kit = 0.0
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=BRANCH_REFRESH_SECONDS)
                return
            except TimeoutError:
                pass
            try:
                self._branch = await asyncio.to_thread(_git_branch, self.host.directory)
                now = time.monotonic()
                if now >= next_kit:
                    next_kit = now + KIT_REFRESH_SECONDS
                    self._refresh_kit()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("penny footer refresh failed", exc_info=True)

    def _refresh_kit(self) -> None:
        conversation_id = self.host.conversation.conversation_id
        if conversation_id != self._conversation_id:
            self._conversation_id = conversation_id
            self._kit_session_id = None
            self._callsign = ""
        if self._kit_session_id is not None:
            return
        identity = _wake_identity(getattr(self.host.conversation, "messages", ()) or ())
        if identity is not None:
            self._kit_session_id, self._callsign = identity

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
        ]

    async def on_session_start(self, event: SessionStart) -> None:
        if os.environ.get("PENNY_LAUNCH") == "1":
            self._start_footer()
        console = self.host.console
        if os.environ.get("PENNY_LAUNCH") != "1" or not (
            sys.stdin.isatty() and console.is_terminal
        ):
            return
        directory = self.host.directory
        show_snapshot = _is_core_workspace(directory)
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

    async def _show_fleet(self, args: list[str]) -> str:
        if args:
            return "Usage: /fleet"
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
            return f"Fleet: snapshot unavailable ({type(exc).__name__})."
        if not services:
            return "Fleet: Mahavishnu returned no service health data."
        labels = {key: label for label, key, _url, _env in CORE_COMPONENTS}
        ordered = [
            key for _label, key, _url, _env in CORE_COMPONENTS if key in services
        ]
        ordered += sorted(key for key in services if key not in labels)
        console = self.host.console
        console.print(
            Panel(
                Group(*(_row(labels.get(key, key), services[key]) for key in ordered)),
                title=Text("Bodai ecosystem · fleet health", style="bold"),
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
        try:
            data = await _kit_get(
                "/memories/search",
                {"query": query, "limit": 5},
                session_id=self._kit_session_id,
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
        kit_result, sb_result = await asyncio.gather(
            _kit_get(
                "/memories/search",
                {"query": query, "limit": 5},
                session_id=self._kit_session_id,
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
        params: dict[str, object] = {"scope": "work"}
        if self._kit_session_id:
            params["session_id"] = self._kit_session_id
        try:
            data = await _kit_get(
                "/presence/stand",
                params,
                session_id=self._kit_session_id,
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
        kit_result, tasks_result, reminders_result = await asyncio.gather(
            _kit_get(
                "/open-loops/",
                {"state": "open,doing", "limit": 8},
                session_id=self._kit_session_id,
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
