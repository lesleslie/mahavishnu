"""iTerm2 integration: state-reactive tab chrome, HUD variables, and /peek panes.

Tab colour, badge and user variables are written with iTerm2 escape sequences,
so they need no helper process. The helper (``iterm2/helper.py``) registers the
optional Pax status-bar component and serves ``/peek`` pane requests over a
Unix socket.
"""

from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict
from pydantic_ai.capabilities import AbstractCapability, AgentCapability, on_event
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
    Plugin,
    PluginHost,
    SessionEnd,
    SessionStart,
    TurnEnd,
    TurnStart,
)
from pydantic_ai_pax.plugins.process_plugins import handled_session
from pydantic_ai_pax.ui.terminal_osc import (
    terminal_writable,
    tmux_passthrough,
    write_terminal_osc,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic_ai import RunContext

STATE_COLORS = {
    "working": "4C8DFF",
    "approval": "FFB020",
    "question": "FFC857",
    "done": "38D39F",
    "error": "FF4D4D",
    "idle": "default",
}
STATE_BADGES = {
    "working": "pax working",
    "approval": "pax approval",
    "question": "pax question",
    "done": "pax done",
    "error": "pax error",
    "idle": "",
}
STATE_VARS = (
    "pax_state",
    "pax_model",
    "pax_branch",
    "pax_dir",
    "pax_title",
    "pax_plan",
    "pax_started",
)
PEEK_USAGE = (
    "Usage: /peek [plan | diff [--stat] [path...] | file <path> | image <path> | close]"
)


class Iterm2Settings(BaseModel):
    """Settings for the iTerm2 integration plugin."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    tab_color: bool = True
    badge: bool = True
    attention: bool = True
    hud: bool = True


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


def _request_attention() -> str:
    return _iterm_sequence("RequestAttention=once")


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
        self._last_vars: dict[str, str] = {}
        self._helper_task: asyncio.Task[None] | None = None
        self._iterm = _terminal_is_iterm2() and terminal_writable(host.console)

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        return (RunWaitsCapability(self._waits), _PlanTracker(self))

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
        self._last_vars.clear()
        self._report()
        if self._iterm:
            self._helper_task = asyncio.create_task(self._ensure_helper())

    async def on_session_end(self, event: SessionEnd) -> None:
        task, self._helper_task = self._helper_task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._clear()

    async def on_conversation_changed(self, event: ConversationChanged) -> None:
        if event.conversation_id != self._conversation_id:
            self._conversation_id = event.conversation_id
            self._plan_items = ()
            self._last_outcome = None
        self._title = event.title
        self._branch = _git_branch(self.host.directory)
        self._report()

    async def on_turn_start(self, event: TurnStart) -> None:
        if self._turns == 0:
            self._turn_started = time.time()
            self._last_outcome = None
        self._turns += 1
        self._branch = _git_branch(self.host.directory)
        self._model = await self._model_name()
        self._title = self.host.conversation.title
        self._report()

    async def on_turn_end(self, event: TurnEnd) -> None:
        self._turns = max(self._turns - 1, 0)
        if not self._turns:
            self._last_outcome = event.outcome
            self._turn_started = None
        self._report()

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
        if self._turns:
            return "working"
        if self._last_outcome == "failed":
            return "error"
        if self._last_outcome == "completed":
            return "done"
        return "idle"

    def _plan_text(self) -> str:
        active = [
            item for item in self._plan_items if item.status is not TaskStatus.cancelled
        ]
        if not active:
            return ""
        done = sum(item.status is TaskStatus.completed for item in active)
        return f"{done}/{len(active)}"

    def _desired_vars(self, state: str) -> dict[str, str]:
        started = (
            str(int(self._turn_started))
            if self._turn_started is not None and self._turns
            else ""
        )
        return {
            "pax_state": state,
            "pax_model": self._model,
            "pax_branch": self._branch,
            "pax_dir": self._dir,
            "pax_title": self._title or "",
            "pax_plan": self._plan_text(),
            "pax_started": started,
        }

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
        state = self._state()
        sequences: list[str] = []
        changed = state != self._last_state
        if changed:
            if self.settings.tab_color:
                sequences.append(_set_colors("tab", STATE_COLORS.get(state, "default")))
            if self.settings.badge:
                sequences.append(_set_badge(STATE_BADGES.get(state, "")))
            if self.settings.attention and state in {"approval", "question"}:
                sequences.append(_request_attention())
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
        sequences: list[str] = []
        if self.settings.tab_color:
            sequences.append(_set_colors("tab", "default"))
        if self.settings.badge:
            sequences.append(_set_badge(""))
        if self.settings.hud:
            for key in STATE_VARS:
                sequences.append(_set_user_var(key, ""))
        self._send(sequences)
        self._last_state = None
        self._last_vars.clear()

    def _set_plan_items(self, items: Sequence[PlanItem]) -> None:
        new = tuple(items)
        if new == self._plan_items:
            return
        self._plan_items = new
        self._report()

    async def _ping_helper(self, timeout: float = 0.4) -> bool:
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
            return bool(json.loads(line).get("ok"))
        except Exception:  # noqa: BLE001 - a helper probe never raises
            return False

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

    async def _ensure_helper(self, wait: float = 0.0) -> bool:
        if not self._iterm:
            return False
        if await self._ping_helper():
            return True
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
