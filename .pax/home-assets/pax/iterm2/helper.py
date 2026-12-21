"""iTerm2-side helper for Penny Pax.

Runs one background process that holds an iTerm2 Python API connection and:

- registers the ``Pax`` status-bar component, reading the ``user.pax_*`` session
  variables the ``iterm2`` Pax plugin writes;
- listens on a Unix socket so ``/peek`` can open a floating (or split) pane
  showing a plan, git diff, file, or image.

The plugin spawns this helper when needed; it reconnects if iTerm2 restarts.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import fcntl
import html
import json
import os
from pathlib import Path
import sys
import time
import traceback
from typing import Any

import iterm2

SOCKET_NAME = "helper.sock"
LOCK_NAME = "helper.lock"
STATE_KEYS = (
    "pax_state",
    "pax_model",
    "pax_branch",
    "pax_dir",
    "pax_title",
    "pax_plan",
    "pax_started",
)
_REF_STATE = iterm2.Reference("user.pax_state")
_REF_MODEL = iterm2.Reference("user.pax_model")
_REF_BRANCH = iterm2.Reference("user.pax_branch")
_REF_DIR = iterm2.Reference("user.pax_dir")
_REF_TITLE = iterm2.Reference("user.pax_title")
_REF_PLAN = iterm2.Reference("user.pax_plan")
_REF_STARTED = iterm2.Reference("user.pax_started")
_REF_SESSION_ID = iterm2.Reference("id")

_lock_fd: int | None = None
_connection: iterm2.Connection | None = None
_server: asyncio.AbstractServer | None = None
_open_sessions: list[str] = []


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


def _short_model(name: Any) -> str:
    text = str(name or "").strip()
    if ":" in text:
        text = text.split(":", 1)[1]
    return text[:24]


def hud_variants(
    state: Any,
    model: Any,
    branch: Any,
    directory: Any,
    title: Any,
    plan: Any,
    started: Any,
) -> list[str] | str:
    """Return width-adaptive strings for the iTerm2 status bar, longest first."""
    state_text = str(state or "").strip()
    if not state_text:
        return ""
    labels = {
        "approval": "approval needed",
        "question": "question waiting",
        "working": "working",
        "idle": "idle",
        "done": "done",
        "error": "error",
    }
    label = labels.get(state_text, state_text)
    head = [f"pax {label}"]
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
        candidate = " · ".join([*head, *extras[:count]])
        if candidate not in variants:
            variants.append(candidate)
    variants.append(" · ".join(head))
    return variants


def _popover_html(values: dict[str, Any], *, state: str) -> str:
    def row(label: str, key: str) -> str:
        value = html.escape(str(values.get(key) or ""))
        if not value:
            return ""
        return f"<p><b>{html.escape(label)}:</b> {value}</p>"

    elapsed = ""
    if state in {"working", "approval", "question"}:
        elapsed = _fmt_elapsed(values.get("pax_started"))
    state_line = f"<p><b>State:</b> {html.escape(state)}"
    if elapsed:
        state_line += f" ({elapsed})"
    state_line += "</p>"
    body = "".join(
        part
        for part in (
            state_line,
            row("Model", "pax_model"),
            row("Branch", "pax_branch"),
            row("Directory", "pax_dir"),
            row("Conversation", "pax_title"),
            row("Plan", "pax_plan"),
        )
        if part
    )
    return f"<body style='font-family:-apple-system;font-size:12px'>{body}</body>"


async def _register_status_bar(
    connection: iterm2.Connection,
) -> iterm2.StatusBarComponent:
    component = iterm2.StatusBarComponent(
        short_description="Pax",
        detailed_description="Penny Pax session state from user.pax_* variables",
        knobs=[],
        exemplar="pax working 12s · gpt-6.2-sol · main",
        update_cadence=1.0,
        identifier="com.bodai.penny-pax.hud",
    )

    @iterm2.StatusBarRPC
    async def pax_hud(
        knobs: dict[str, Any],
        state: Any = _REF_STATE,
        model: Any = _REF_MODEL,
        branch: Any = _REF_BRANCH,
        directory: Any = _REF_DIR,
        title: Any = _REF_TITLE,
        plan: Any = _REF_PLAN,
        started: Any = _REF_STARTED,
        _session_id: Any = _REF_SESSION_ID,
    ) -> list[str] | str:
        return hud_variants(state, model, branch, directory, title, plan, started)

    async def _on_click(session_id: str) -> None:
        values: dict[str, Any] = {}
        try:
            app = await iterm2.async_get_app(connection)
            session = app.get_session_by_id(session_id)
            if session is not None:
                for key in STATE_KEYS:
                    try:
                        values[key] = await session.async_get_variable(f"user.{key}")
                    except Exception:  # noqa: BLE001 - a missing variable is expected
                        values[key] = ""
            state = str(values.get("pax_state") or "").strip()
            await component.async_open_popover(
                session_id,
                _popover_html(values, state=state),
                iterm2.Size(360, 220),
            )
        except Exception:  # noqa: BLE001 - the RPC click handler must not break
            traceback.print_exc()

    await component.async_register(connection, pax_hud, onclick=_on_click)
    return component


async def _dispatch(request: dict[str, Any]) -> dict[str, Any]:
    action = request.get("action", "open")
    if action == "ping":
        return {"ok": True, "message": "pong"}
    if action == "close":
        count = await _close_panes()
        return {"ok": True, "message": f"Closed {count} peek pane(s)."}
    if action == "open":
        return await _open_pane(request)
    return {"ok": False, "error": f"Unknown action: {action}"}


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
        except Exception as exc:  # noqa: BLE001 - fall back to a split pane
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
    except Exception as exc:  # noqa: BLE001 - report the pane creation failure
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
    except Exception as exc:  # noqa: BLE001 - turn any request failure into a reply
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


async def _serve_connection(connection: iterm2.Connection) -> None:
    global _connection
    _connection = connection
    try:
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
    print(f"helper listening on {path}", flush=True)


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
        except Exception:  # noqa: BLE001 - reconnect after any connection failure
            traceback.print_exc()
        finally:
            _remove_socket()
        time.sleep(1.0)


if __name__ == "__main__":
    main()
