#!/usr/bin/env python3
"""Session-Buddy checkpoint at Pax ``session_end`` (the Claude Code ``Stop`` hook, moved).

Calls Session-Buddy's ``session_buddy_checkpoint`` MCP tool for the session's
working directory so the quality/reflection/cross-repo accounting pass runs
when a Pax session closes. The tool accepts ``explicit_files``: on the main
checkout Session-Buddy refuses to stage without them, so this hook passes the
paths the turn-end auto-commit baseline still sees as changed (read from the
sibling ``auto-commit-turn.py`` state), when there are any.

The call runs detached: Pax closing is never held open by a Session-Buddy
checkpoint, and the hook always exits 0. Configure with ``PAX_SB_URL`` (default
``http://localhost:8678``); disable with ``PAX_SB_CHECKPOINT_DISABLE=1``.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request

STATE_DIR = Path(
    os.environ.get("PAX_AUTO_COMMIT_STATE_DIR")
    or Path.home() / ".config" / "pydantic-ai-pax" / "hooks" / "state" / "auto-commit"
)
"""The auto-commit hook's state dir, read for the changed-path list."""

LOG_FILE = STATE_DIR / "sb-checkpoint.log"
"""Where checkpoint calls are logged."""

SB_URL = os.environ.get("PAX_SB_URL", "http://localhost:8678").rstrip("/")
"""Session-Buddy base URL (the MCP endpoint is ``/mcp``)."""

HEALTH_TIMEOUT = 1.5
CALL_TIMEOUT = 120.0


def _log(message: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {message}\n")
    except OSError:
        pass


def _server_is_up() -> bool:
    try:
        with urllib.request.urlopen(f"{SB_URL}/health", timeout=HEALTH_TIMEOUT):
            return True
    except OSError, urllib.error.URLError, ValueError:
        return False


def _parse_body(body: str) -> object | None:
    """Parse a plain JSON-RPC body or the SSE-wrapped ``data:`` line FastMCP sends."""
    if not body.strip():
        return None
    try:
        return json.loads(body)
    except ValueError:
        pass
    for line in reversed(body.splitlines()):
        if line.startswith("data:"):
            try:
                return json.loads(line[5:].strip())
            except ValueError:
                continue
    return None


def _post(
    url: str,
    payload: dict[str, object],
    *,
    session_id: str | None = None,
    timeout: float,
) -> tuple[object | None, str | None]:
    """POST one JSON-RPC message; return `(parsed_body, mcp_session_id)`."""
    data = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if session_id:
        headers["mcp-session-id"] = session_id
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8", "replace")
        return _parse_body(body), response.headers.get("mcp-session-id")


def call_tool(
    name: str, arguments: dict[str, object], *, timeout: float = CALL_TIMEOUT
) -> object | None:
    """Initialize a Session-Buddy MCP session and call tool `name`."""
    url = f"{SB_URL}/mcp"
    _, session_id = _post(
        url,
        {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pax-session-end-hook", "version": "1.0"},
            },
        },
        timeout=timeout,
    )
    body, _ = _post(
        url,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        session_id=session_id,
        timeout=timeout,
    )
    return body


def _auto_commit_module() -> object | None:
    """Load the sibling auto-commit hook module, or `None` when missing."""
    path = Path(__file__).with_name("auto-commit-turn.py")
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("pax_auto_commit_turn", path)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001 - a missing helper only costs the explicit list
        return None


def explicit_files(cwd: str, session_id: str) -> list[str] | None:
    """Paths the turn-end baseline still sees as changed, or `None`."""
    module = _auto_commit_module()
    if module is None:
        return None
    try:
        repo = module.repo_root(cwd)
        if repo is None:
            return None
        state = module._load_state(module._state_file(session_id, cwd))
        if state is None or state.get("repo") != str(repo):
            return None
        paths = module.changed_paths(
            module._baseline_paths(state), module.status_map(repo)
        )
        return paths or None
    except Exception:  # noqa: BLE001 - best effort; checkpoint still runs without it
        return None


def _worker(payload: dict[str, object]) -> None:
    cwd = payload.get("cwd")
    cwd = cwd if isinstance(cwd, str) and cwd and Path(cwd).is_dir() else os.getcwd()
    session_id = payload.get("session_id")
    session_id = session_id if isinstance(session_id, str) else ""
    if not _server_is_up():
        _log("session-buddy not running; skipped")
        return
    arguments: dict[str, object] = {"working_directory": cwd}
    paths = explicit_files(cwd, session_id)
    if paths:
        arguments["explicit_files"] = paths
    try:
        call_tool("session_buddy_checkpoint", arguments)
        _log(f"checkpoint requested ({Path(cwd).name}); explicit={len(paths or [])}")
    except Exception as exc:  # noqa: BLE001 - a hook must never break session end
        _log(f"checkpoint failed: {type(exc).__name__}: {exc}")


def _spawn_worker(payload: dict[str, object]) -> None:
    """Run the MCP call in a detached process so Pax close never waits on it."""
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode(
        "ascii"
    )
    try:
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--worker", encoded],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        _log(f"spawn failed: {exc}")


def main(argv: list[str] | None = None) -> int:
    """Read the hook payload, then run the checkpoint detached; always returns 0."""
    args = list(sys.argv[1:] if argv is None else argv)
    if os.environ.get("PAX_SB_CHECKPOINT_DISABLE") == "1":
        return 0
    if len(args) >= 2 and args[0] == "--worker":
        try:
            payload = json.loads(base64.urlsafe_b64decode(args[1]).decode("utf-8"))
            _worker(payload if isinstance(payload, dict) else {})
        except Exception as exc:  # noqa: BLE001 - worker logs and exits
            _log(f"worker error: {type(exc).__name__}: {exc}")
        return 0
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        event = str(payload.get("hook_event_name") or "SessionEnd")
        if event != "SessionEnd":
            return 0
        if os.environ.get("PAX_SB_CHECKPOINT_FOREGROUND") == "1":
            _worker(payload)
        else:
            _spawn_worker(payload)
    except Exception as exc:  # noqa: BLE001 - a hook must never break session end
        _log(f"hook error: {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
