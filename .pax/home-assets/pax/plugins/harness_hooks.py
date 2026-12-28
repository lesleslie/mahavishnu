"""Pax port of the Claude Code hook set (project and home).

Copies of the Claude hook scripts live in `<repo>/.pax/hooks/` (project) and
`~/.config/pydantic-ai-pax/hooks/` (home), each with a `hooks.json` manifest
listing the event, optional Claude-style tool matcher, command, and timeout.

Pax settings `hooks` only cover the tool/turn events and do not carry
additionalContext back to the model, and Pax has no settings hook for
session start/end. This drop-in runs the manifests as a session-scoped plugin:

- `session_start` / `session_end` -> Plugin.on_session_start / on_session_end
  (session_start setup is synchronous but the hook subprocesses run in a
  background task so plugin loading / banner paint never wait on them; the
  first run and turn start await that task before consuming its context.
  session_end work runs once, only on a real close, not on reload/unload).
  A session that has started a turn leaves a marker under the hook state
  directory (`turn_started: true`); when a later session start finds a marker
  whose process is gone (a killed Pax), the missed-event detector records that
  missed session_end. A session that never started a turn leaves only an
  empty `turn_started: false` marker, which the detector discards: no work
  was done. Hook state lives
  under `~/.config/pydantic-ai-pax/hooks/state` unless
  `PAX_HARNESS_HOOKS_STATE_DIR` overrides it.
- `user_prompt_submit` -> Plugin.on_turn_start (skipped for automated turns;
  exit 2 cancels the turn).
- `before_tool` -> capability `before_tool_execute` (exit 2 blocks the call
  through SkipToolExecution).
- `after_tool` -> capability `after_tool_execute` (additionalContext is
  enqueued into the run, falling back to the next run's instructions).

Tool names are translated to the Claude shape the ported scripts expect
(`shell` -> `Bash`, `write_file` -> `Write`, `edit_file` -> `Edit`,
`{server}_{tool}` -> `mcp__{server}__{tool}`, `load_capability` ->
`ToolSearch`), and write/edit args are given Claude key names
(`old_text`/`new_text` -> `old_string`/`new_string`).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
import fnmatch
import inspect
import json
import os
from pathlib import Path
import sys
from typing import Any
import uuid

from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import SkipToolExecution, UserError
from pydantic_ai.messages import (
    InstructionCapabilityPart,
    ModelRequest,
    ModelResponse,
    OperatorText,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
    UserSource,
)
from pydantic_ai.tools import RunContext
from pydantic_ai_pax.plugins import (
    HistoryReplaced,
    Plugin,
    SessionEnd,
    SessionStart,
    TurnEnd,
    TurnStart,
)
from pydantic_core import to_jsonable_python

DEBUG = bool(os.environ.get("PAX_HARNESS_HOOKS_DEBUG"))
HOME = Path.home()
USER_CONFIG = HOME / ".config" / "pydantic-ai-pax"
HOME_MANIFEST = USER_CONFIG / "hooks" / "hooks.json"
_REAL_CLOSE_MODULE = "pydantic_ai_pax.plugins.loader"
_SESSION_MARKER_DIR = "sessions"
_MISSED_EVENTS_FILE = "missed_session_ends.jsonl"


def _state_dir() -> Path:
    """Directory for hook state (transcripts, session markers, missed events)."""
    override = os.environ.get("PAX_HARNESS_HOOKS_STATE_DIR")
    if override:
        return Path(override).expanduser()
    return USER_CONFIG / "hooks" / "state"


def _safe_session_key(session_id: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in session_id)


def _session_markers_dir() -> Path:
    return _state_dir() / _SESSION_MARKER_DIR


def _session_marker_path(session_id: str) -> Path:
    return _session_markers_dir() / f"{_safe_session_key(session_id)}.json"


def _write_session_marker(
    session_id: str, directory: Path, *, turn_started: bool = True
) -> Path:
    """Record that this session is live so a killed process can be noticed."""
    path = _session_marker_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "session_id": session_id,
        "pid": os.getpid(),
        "directory": str(directory),
        "started_at": datetime.now(UTC).isoformat(),
        "turn_started": turn_started,
    }
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    tmp.replace(path)
    return path


def _clear_session_marker(session_id: str) -> None:
    try:
        _session_marker_path(session_id).unlink()
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    # A reused PID reads as alive and keeps its stale marker for later; that is
    # a known limitation of pid liveness without a process start-time check.
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _record_missed_session_end(entry: dict[str, Any]) -> bool:
    path = _state_dir() / _MISSED_EVENTS_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
            )
    except OSError:
        return False
    return True


def detect_missed_session_ends() -> list[dict[str, Any]]:
    """Record session markers whose process ended without a session_end.

    A Pax killed before ``on_session_end`` never removes its marker. The next
    session start calls this, and each dead-process marker becomes one line in
    ``missed_session_ends.jsonl`` (the missed-event exception) and is removed.
    """
    directory = _session_markers_dir()
    if not directory.is_dir():
        return []
    detected_at = datetime.now(UTC).isoformat()
    missed: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            continue
        if not isinstance(data, dict):
            continue
        pid = data.get("pid")
        if not isinstance(pid, int) or isinstance(pid, bool):
            continue
        if pid == os.getpid() or _pid_alive(pid):
            continue
        if data.get("turn_started") is False:
            # A session that exited before starting a turn did no work; clear
            # the empty marker without recording a missed session_end.
            path.unlink(missing_ok=True)
            continue
        # Claim the dead marker so two starts at once cannot both record it.
        claim = path.with_name(f".{path.name}.detecting.{os.getpid()}")
        try:
            path.replace(claim)
        except OSError:
            continue
        entry = {
            "session_id": str(data.get("session_id") or path.stem),
            "pid": pid,
            "directory": data.get("directory"),
            "started_at": data.get("started_at"),
            "detected_at": detected_at,
            "reason": "missing_session_end",
        }
        if not _record_missed_session_end(entry):
            claim.replace(path)
            continue
        missed.append(entry)
        claim.unlink(missing_ok=True)
    return missed


BUILTIN_TOOLS = {
    "shell": "Bash",
    "run_command": "Bash",
    "start_command": "Bash",
    "read_file": "Read",
    "write_file": "Write",
    "edit_file": "Edit",
    "list_files": "Glob",
    "grep": "Grep",
    "load_capability": "ToolSearch",
    "search_tools": "ToolSearch",
}

RESULT_LIMIT = 4000


@dataclass(kw_only=True)
class HookContextPart(InstructionCapabilityPart, namespace="pax_hooks"):
    """Context a ported hook returned; delivered as the user's, not the operator's."""


def _mcp_server_names(project_root: Path) -> list[str]:
    names: set[str] = set()

    def collect(path: Path, *keys: str) -> None:
        try:
            data = json.loads(path.read_text())
        except OSError, ValueError:
            return
        if not isinstance(data, dict):
            return
        for key in keys:
            servers = data.get(key)
            if isinstance(servers, dict):
                names.update(str(name) for name in servers)

    collect(USER_CONFIG / "mcp.json", "servers")
    collect(project_root / ".pax" / "mcp_servers.json", "servers")
    collect(project_root / ".mcp.json", "mcpServers")
    return sorted(names, key=len, reverse=True)


def _is_mcp_tool(tool: str) -> bool:
    return tool.startswith("mcp__") or "/" in tool or ":" in tool


def _translate_tool_name(tool: str, servers: list[str]) -> str:
    if tool in BUILTIN_TOOLS:
        return BUILTIN_TOOLS[tool]
    if tool.startswith("mcp__"):
        return tool
    for server in servers:
        prefix = f"{server}_"
        if tool.startswith(prefix):
            return f"mcp__{server}__{tool[len(prefix) :]}"
    return tool


def _translate_args(claude_tool: str, args: dict[str, Any]) -> dict[str, Any]:
    if claude_tool == "Bash":
        return {"command": str(args.get("command", ""))}
    if claude_tool == "Write":
        return {
            "file_path": str(args.get("path", "")),
            "content": str(args.get("content", "")),
        }
    if claude_tool == "Edit":
        return {
            "file_path": str(args.get("path", "")),
            "old_string": str(args.get("old_text", "")),
            "new_string": str(args.get("new_text", "")),
        }
    if claude_tool == "Read":
        return {"file_path": str(args.get("path", ""))}
    return dict(args)


def _project_root(start: Path) -> Path:
    for folder in (start, *start.parents):
        if (folder / ".pax" / "hooks" / "hooks.json").is_file():
            return folder
    return start


def _load_manifest(path: Path, root: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text())
    except OSError, ValueError:
        return []
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, list):
        return []
    result: list[dict[str, Any]] = []
    for entry in hooks:
        if not isinstance(entry, dict):
            continue
        event = entry.get("event")
        command = entry.get("command")
        if isinstance(event, str) and isinstance(command, list) and command:
            result.append(
                {
                    "event": event,
                    "tools": entry.get("tools"),
                    "command": [str(token) for token in command],
                    "timeout": float(entry.get("timeout", 60)),
                    "root": root,
                    "source": str(path),
                }
            )
    return result


def _python_for(root: Path, home_root: bool) -> str:
    if not home_root:
        venv = root / ".venv" / "bin" / "python3"
        if venv.is_file():
            return str(venv)
    return sys.executable


def _resolve_command(entry: dict[str, Any]) -> list[str]:
    root: Path = entry["root"]
    home_root = root == HOME
    python = _python_for(root, home_root)
    resolved: list[str] = []
    for token in entry["command"]:
        value = token.replace("{home}", str(HOME)).replace("{root}", str(root))
        value = value.replace("{python}", python)
        if not value.startswith("/") and ("/" in value or value.endswith(".py")):
            value = str(root / value)
        resolved.append(os.path.expanduser(value))
    return resolved


def _parse_context(stdout: str) -> tuple[list[str], bool]:
    """Return (additionalContext pieces, saw_envelope) from a hook's stdout."""
    text = stdout.strip()
    if not text:
        return [], False
    candidates = [text]
    candidates.extend(reversed(text.splitlines()))
    for candidate in candidates:
        candidate = candidate.strip()
        if not candidate.startswith("{"):
            continue
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        specific = data.get("hookSpecificOutput")
        if isinstance(specific, dict):
            context = specific.get("additionalContext")
            if isinstance(context, str) and context.strip():
                return [context.strip()], True
            return [], True
        extra = data.get("additional_context")
        if isinstance(extra, str) and extra.strip():
            return [extra.strip()], True
    return [], False


@dataclass
class HookResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


async def _run_process(
    command: list[str],
    payload: dict[str, Any],
    *,
    cwd: str,
    timeout: float,
    project_root: Path,
) -> HookResult:
    env = dict(os.environ)
    env["PAX_HARNESS"] = "pax"
    env["PAX_PROJECT_DIR"] = str(project_root)
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd if Path(cwd).is_dir() else None,
            env=env,
            start_new_session=True,
        )
        try:
            out, err = await asyncio.wait_for(
                proc.communicate(json.dumps(payload).encode()), timeout=timeout
            )
        except TimeoutError:
            try:
                os.killpg(proc.pid, 9)
            except OSError:
                proc.kill()
            await proc.wait()
            return HookResult(-1, "", f"hook timed out after {timeout:g}s", True)
        return HookResult(
            proc.returncode or 0,
            out.decode("utf-8", "replace"),
            err.decode("utf-8", "replace"),
        )
    except OSError as exc:
        return HookResult(-1, "", str(exc))
    finally:
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass


class HookRunner:
    """Runs the project manifest (if any) and the home manifest for one session."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.project_root = _project_root(directory)
        self.servers = _mcp_server_names(self.project_root)
        project = _load_manifest(
            self.project_root / ".pax" / "hooks" / "hooks.json", self.project_root
        )
        home = _load_manifest(HOME_MANIFEST, HOME)
        self.entries = project + home

    def set_workspace(self, directory: Path) -> None:
        # SessionStart may land before the directory is final; re-read if it moved.
        if directory == self.directory:
            return
        self.__init__(directory)

    def matching(
        self, event: str, claude_tool: str | None = None
    ) -> list[dict[str, Any]]:
        found = []
        for entry in self.entries:
            if entry["event"] != event:
                continue
            patterns = entry.get("tools")
            if claude_tool is not None and patterns:
                if not any(fnmatch.fnmatchcase(claude_tool, str(p)) for p in patterns):
                    continue
            found.append(entry)
        return found

    async def run(
        self, entry: dict[str, Any], payload: dict[str, Any], cwd: str
    ) -> HookResult:
        return await _run_process(
            _resolve_command(entry),
            payload,
            cwd=cwd,
            timeout=entry["timeout"],
            project_root=self.project_root,
        )


def _is_real_close() -> bool:
    """True when on_session_end was reached through Pax's session close.

    Pax also fires ``on_session_end`` when a plugin is unloaded or reloaded,
    and an unload's default reason is ``'exit'`` -- indistinguishable from a
    real close by reason. Only ``SessionPlugins.close`` in Pax's plugin loader
    ends the session, so require that frame rather than any frame named close.
    A close deferred by an in-flight turn fires from ``hold()`` without the
    ``close`` frame; that session keeps its marker, so the next start records
    it as a missed session_end.
    """
    frame = inspect.currentframe()
    try:
        if frame is None:
            return False
        frame = frame.f_back
        while frame is not None:
            if (
                frame.f_code.co_name == "close"
                and frame.f_globals.get("__name__") == _REAL_CLOSE_MODULE
            ):
                return True
            frame = frame.f_back
        return False
    finally:
        del frame


@dataclass(kw_only=True)
class HookContextCapability(AbstractCapability[object]):
    """Delivers hook additionalContext to the model, and runs tool-event hooks."""

    plugin: Any = None
    id: str | None = "pax_harness_hooks"
    _lines: tuple[str, ...] = field(default=(), init=False, repr=False, compare=False)

    async def for_run(self, ctx: RunContext[object]) -> AbstractCapability[object]:
        copy = replace(self)
        await self.plugin.wait_session_start()
        copy._lines = tuple(self.plugin.take_pending())
        return copy

    def get_instructions(self):
        return self._instructions

    async def _instructions(self, ctx: RunContext[object]) -> str | None:
        return "\n\n".join(self._lines) or None

    async def before_tool_execute(
        self,
        ctx: RunContext[object],
        *,
        call: Any,
        tool_def: Any,
        args: dict[str, Any],
    ) -> Any:
        claude_tool = self.plugin.claude_tool(call.tool_name)
        payload = self.plugin.payload(
            "PreToolUse",
            tool_name=claude_tool,
            tool_input=self.plugin.claude_args(claude_tool, args),
        )
        for entry in self.plugin.runner.matching("before_tool", claude_tool):
            result = await self.plugin.runner.run(
                entry, payload, str(self.plugin.host.directory)
            )
            if result.returncode == 2:
                message = (result.stderr or result.stdout).strip() or (
                    f"A before_tool hook blocked {claude_tool}."
                )
                raise SkipToolExecution(message)
            if result.returncode != 0 and DEBUG:
                self.plugin.host.warn(
                    f"hook {entry['source']} failed rc={result.returncode}: {result.stderr.strip()[:300]}"
                )
        return args

    async def after_tool_execute(
        self,
        ctx: RunContext[object],
        *,
        call: Any,
        tool_def: Any,
        args: dict[str, Any],
        result: Any,
    ) -> Any:
        claude_tool = self.plugin.claude_tool(call.tool_name)
        summary = result if isinstance(result, str) else repr(result)
        payload = self.plugin.payload(
            "PostToolUse",
            tool_name=claude_tool,
            tool_input=self.plugin.claude_args(claude_tool, args),
            tool_result=summary[:RESULT_LIMIT],
        )
        for entry in self.plugin.runner.matching("after_tool", claude_tool):
            outcome = await self.plugin.runner.run(
                entry, payload, str(self.plugin.host.directory)
            )
            pieces, _ = _parse_context(outcome.stdout)
            for piece in pieces:
                self.plugin.deliver_live(ctx, piece)
            if outcome.returncode != 0 and DEBUG:
                self.plugin.host.warn(
                    f"hook {entry['source']} failed rc={outcome.returncode}: {outcome.stderr.strip()[:300]}"
                )
        return result


def _text_of(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, (list, tuple)):
        pieces = []
        for item in content:
            if isinstance(item, str):
                pieces.append(item)
            elif hasattr(item, "text"):
                pieces.append(str(item.text))
            elif hasattr(item, "content"):
                pieces.append(_text_of(item.content))
        return "\n".join(piece for piece in pieces if piece)
    if hasattr(content, "text"):
        return str(content.text)
    return str(content)


def _message_stamp(message: Any) -> str | None:
    timestamp = getattr(message, "timestamp", None)
    return timestamp.isoformat() if hasattr(timestamp, "isoformat") else None


class HarnessHooks(Plugin):
    """Run the ported Claude hook manifests for the current Pax session."""

    scope = "session"

    def __init__(self, host, settings):
        super().__init__(host, settings)
        self._pending: list[str] = []
        self._session_key = host.session_id or f"pax-{uuid.uuid4()}"
        self._runner: HookRunner | None = None
        self._session_end_handled = False
        self._marker_turn_started = False
        self._session_start_task: asyncio.Task[None] | None = None

    @property
    def runner(self) -> HookRunner:
        if self._runner is None:
            self._runner = HookRunner(Path(self.host.directory))
        return self._runner

    @property
    def session_id(self) -> str:
        # Stable for the session: host.session_id may be None until the first
        # conversation is saved, and a changing id would lose Kit's wake stamp.
        return self._session_key

    def claude_tool(self, tool: str) -> str:
        return _translate_tool_name(tool, self.runner.servers)

    def claude_args(self, claude_tool: str, args: dict[str, Any]) -> dict[str, Any]:
        # Validated tool args may hold Pydantic models (ask_user_question's
        # Question list, for example); the hook payload is JSON.
        return to_jsonable_python(
            _translate_args(claude_tool, args), serialize_unknown=True
        )

    def payload(self, event_name: str, **fields: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "session_id": self.session_id,
            "cwd": str(self.host.directory),
            "hook_event_name": event_name,
            "transcript_path": "",
        }
        data.update({k: v for k, v in fields.items() if v is not None})
        return data

    def add_pending(self, texts: list[str]) -> None:
        for text in texts:
            if text and text not in self._pending:
                self._pending.append(text)

    def take_pending(self) -> list[str]:
        taken, self._pending = self._pending, []
        return taken

    def deliver_live(self, ctx: RunContext[object], text: str) -> None:
        if not text:
            return
        part = HookContextPart(content=OperatorText(text), source=UserSource())
        try:
            ctx.enqueue(part, priority="asap")
        except UserError:
            # The run has ended, or the text looks like a framework frame.
            # Hold it for the next run's instructions instead.
            self.add_pending([text])

    def get_capabilities(self):
        return [HookContextCapability(plugin=self)]

    async def _run_event(
        self, event: str, payload: dict[str, Any], *, parallel: bool = False
    ) -> list[HookResult]:
        entries = self.runner.matching(event)
        cwd = str(self.host.directory)
        if parallel and len(entries) > 1:
            results = list(
                await asyncio.gather(
                    *(self.runner.run(entry, payload, cwd) for entry in entries)
                )
            )
        else:
            results = []
            for entry in entries:
                results.append(await self.runner.run(entry, payload, cwd))
        for entry, result in zip(entries, results, strict=True):
            if DEBUG and result.returncode not in (0,):
                self.host.warn(
                    f"hook {entry['source']} rc={result.returncode}: {result.stderr.strip()[:300]}"
                )
        return results

    async def on_session_start(self, event: SessionStart) -> None:
        try:
            self.runner.set_workspace(Path(self.host.directory))
            for missed in detect_missed_session_ends():
                self.host.warn(
                    "pax harness hooks: missed session_end for session "
                    f"{missed['session_id']} (pid {missed['pid']})"
                )
        except Exception as exc:  # noqa: BLE001 - background_task: missed-event check must never break startup
            self.host.warn(f"pax harness hooks missed-event check failed: {exc}")
        try:
            _write_session_marker(
                self.session_id, Path(self.host.directory), turn_started=False
            )
        except OSError as exc:
            self.host.warn(f"pax harness hooks session marker failed: {exc}")
        try:
            source = "startup" if event.reason == "startup" else "resume"
            payload = self.payload("SessionStart", source=source)
            self._session_start_task = asyncio.create_task(
                self._run_session_start(payload)
            )
        except Exception as exc:  # noqa: BLE001 - background_task: hook failures must never break Pax startup
            self.host.warn(f"pax harness hooks session_start failed: {exc}")

    async def _run_session_start(self, payload: dict[str, Any]) -> None:
        try:
            for result in await self._run_event(
                "session_start", payload, parallel=True
            ):
                pieces, _ = _parse_context(result.stdout)
                self.add_pending(pieces)
        except Exception as exc:  # noqa: BLE001 - background_task: hook failures must never break Pax startup
            self.host.warn(f"pax harness hooks session_start failed: {exc}")

    async def wait_session_start(self) -> None:
        """Await the background session_start hooks so their context is pending."""
        task = self._session_start_task
        if task is None:
            return
        self._session_start_task = None
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():
                return
            raise
        except Exception as exc:  # noqa: BLE001 - background_task: hook failures must never break a run
            self.host.warn(f"pax harness hooks session_start failed: {exc}")

    async def _cancel_session_start(self) -> None:
        task = self._session_start_task
        if task is None:
            return
        self._session_start_task = None
        if task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001 - background_task: cleanup must never break session end
            self.host.warn(f"pax harness hooks session_start failed: {exc}")

    async def on_turn_start(self, event: TurnStart) -> None:
        if not self._marker_turn_started:
            try:
                _write_session_marker(
                    self.session_id, Path(self.host.directory), turn_started=True
                )
                self._marker_turn_started = True
            except OSError as exc:
                self.host.warn(f"pax harness hooks session marker failed: {exc}")
        if event.automated:
            return
        # session_start context must stay ahead of user_prompt_submit pieces.
        await self.wait_session_start()
        try:
            payload = self.payload("UserPromptSubmit", prompt=event.text)
            for result in await self._run_event("user_prompt_submit", payload):
                if result.returncode == 2:
                    reason = (
                        result.stderr or result.stdout
                    ).strip() or "blocked by hook"
                    event.cancel(reason)
                    return
                pieces, _ = _parse_context(result.stdout)
                self.add_pending(pieces)
        except Exception as exc:  # noqa: BLE001 - background_task: hook handler failure must not block the prompt
            self.host.warn(f"pax harness hooks user_prompt_submit failed: {exc}")

    def write_transcript(self) -> Path:
        """Write the conversation in Claude-Code-shaped JSONL for Kit capture."""
        rows: list[dict[str, Any]] = []
        for message in self.host.conversation.messages:
            stamp = _message_stamp(message)
            if isinstance(message, ModelRequest):
                for part in message.parts:
                    if isinstance(part, UserPromptPart):
                        text = _text_of(part.content)
                        if not text.strip():
                            continue
                        row: dict[str, Any] = {
                            "type": "user",
                            "message": {
                                "role": "user",
                                "content": [{"type": "text", "text": text}],
                            },
                        }
                        part_stamp = getattr(part, "timestamp", None)
                        stamp_value = (
                            part_stamp.isoformat()
                            if hasattr(part_stamp, "isoformat")
                            else stamp
                        )
                    elif isinstance(part, ToolReturnPart):
                        row = {
                            "type": "user",
                            "message": {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "tool_result",
                                        "tool_use_id": str(part.tool_call_id or ""),
                                        "content": _text_of(part.content),
                                    }
                                ],
                            },
                        }
                        part_stamp = getattr(part, "timestamp", None)
                        stamp_value = (
                            part_stamp.isoformat()
                            if hasattr(part_stamp, "isoformat")
                            else stamp
                        )
                    else:
                        continue
                    index = len(rows)
                    row["uuid"] = str(
                        uuid.uuid5(uuid.NAMESPACE_URL, f"pax:{self.session_id}:{index}")
                    )
                    if stamp_value:
                        row["timestamp"] = stamp_value
                    rows.append(row)
            elif isinstance(message, ModelResponse):
                content: list[dict[str, Any]] = []
                for part in message.parts:
                    if isinstance(part, TextPart) and part.content.strip():
                        content.append({"type": "text", "text": part.content})
                    elif isinstance(part, ToolCallPart):
                        args = (
                            part.args
                            if isinstance(part.args, dict)
                            else {"value": part.args}
                        )
                        content.append(
                            {
                                "type": "tool_use",
                                "id": str(part.tool_call_id or ""),
                                "name": part.tool_name,
                                "input": args,
                            }
                        )
                if not content:
                    continue
                row = {
                    "type": "assistant",
                    "message": {
                        "role": "assistant",
                        "model": message.model_name or "",
                        "content": content,
                    },
                }
                index = len(rows)
                row["uuid"] = str(
                    uuid.uuid5(uuid.NAMESPACE_URL, f"pax:{self.session_id}:{index}")
                )
                if stamp:
                    row["timestamp"] = stamp
                rows.append(row)

        directory = _state_dir() / "transcripts"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{_safe_session_key(self.session_id)}.jsonl"
        lines = [
            json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=str)
            + "\n"
            for row in rows
        ]
        path.write_text("".join(lines), encoding="utf-8")
        return path

    async def on_turn_end(self, event: TurnEnd) -> None:
        try:
            transcript_path = self.write_transcript()
            payload = self.payload("Stop", transcript_path=str(transcript_path))
            await self._run_event("turn_end", payload)
        except Exception as exc:  # noqa: BLE001 - background_task: hook handler failure must not break turn end
            self.host.warn(f"pax harness hooks turn_end failed: {exc}")

    async def on_history_replaced(self, event: HistoryReplaced) -> None:
        try:
            transcript_path = self.write_transcript()
            payload = self.payload("PreCompact", transcript_path=str(transcript_path))
            await self._run_event("pre_compact", payload)
        except Exception as exc:  # noqa: BLE001 - background_task: hook handler failure must not break compaction
            self.host.warn(f"pax harness hooks pre_compact failed: {exc}")

    async def on_session_end(self, event: SessionEnd) -> None:
        await self._cancel_session_start()
        if not _is_real_close():
            return
        if self._session_end_handled:
            return
        self._session_end_handled = True
        try:
            transcript_path = self.write_transcript()
            payload = self.payload(
                "SessionEnd", reason=event.reason, transcript_path=str(transcript_path)
            )
            await self._run_event("session_end", payload)
        except Exception as exc:  # noqa: BLE001 - background_task: hook handler failure must not break session end
            self.host.warn(f"pax harness hooks session_end failed: {exc}")
        else:
            # Only a completed session_end clears the marker; a kill or failure
            # during the merge trigger leaves it for the missed-event detector.
            _clear_session_marker(self.session_id)
