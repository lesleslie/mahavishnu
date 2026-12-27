"""Pax continuity lifecycle: presence, Session-Buddy hooks, and Kit WIP candidates.

Phase 2 of the Penny / Session-Buddy / Bodai-Kit continuity contract. This
drop-in is deliberately self-contained (it does not import `penny` or
`kit_inbox`) and never changes the Phase 1 read-only surfaces:

- On session start it registers the Pax conversation as a live Bodai-Kit
  presence session (`POST /presence/conversations`) using a deterministic
  conversation token derived from the Pax conversation id. On a real session
  close (or when switching conversations) it closes only the session it
  registered.
- On session start / pre-compact / real session end it calls Session-Buddy's
  own lifecycle tools (`session_buddy_start`, `session_buddy_pre_compact_sync`,
  `session_buddy_end`) through a bounded MCP client. These calls run in the
  background and fail open: one owner's failure never blocks the session or the
  other owner.
- On real session end it writes a redacted, bounded WIP/handoff candidate to
  Kit (`POST /memories/wip`). The record is a candidate for review, never a
  promoted durable memory, and is deduplicated by a content-hash idempotency
  key in a small on-disk ledger.

Every network call has a short timeout; nothing here blocks a turn, compaction,
or session close for longer than one bounded call.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import inspect
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING, Any
import urllib.error
import urllib.request

from pydantic_ai_pax.plugins import (
    ConversationChanged,
    HistoryReplaced,
    Plugin,
    SessionEnd,
    SessionStart,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

logger = logging.getLogger(__name__)

KIT_ENV_FILE = Path.home() / "Library/Application Support/Kit Personal/hooks/pax.env"
KIT_API_URL = "http://127.0.0.1:8111"
SESSION_BUDDY_MCP_URL = "http://localhost:8678/mcp"
CONTINUITY_TIMEOUT = 3.0
WIP_CONTENT_LIMIT = 1800
WIP_TITLE_LIMIT = 120
WIP_MIN_LENGTH = 20
LEDGER_TTL_SECONDS = 30 * 24 * 3600

_WAKE_SESSION_RE = re.compile(
    r"""['"]session_id['"]\s*:\s*['"](conv:[A-Za-z0-9_-]+)['"]"""
)
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|authorization|bearer|"
    r"password|passwd|secret)\b(\s*[:=]\s*|\s+)(\S+)"
)
_SECRET_TOKEN_RE = re.compile(
    r"\b(?:sk|ghp|gho|ghs|github_pat|xox[baprs])[_-][A-Za-z0-9_-]{8,}\b"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+\S+")


class CaptureError(Exception):
    """One owner's lifecycle call could not answer."""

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


def _kit_headers(
    key: str,
    *,
    session_id: str | None = None,
    agent: str | None = None,
    json_body: bool = False,
) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if json_body:
        headers["Content-Type"] = "application/json"
    if session_id:
        headers["X-Kit-Session"] = session_id
    if agent:
        headers["X-Kit-Agent"] = agent
    return headers


def _kit_post_json(
    path: str,
    payload: dict[str, object] | None,
    *,
    session_id: str | None = None,
    agent: str | None = None,
    timeout: float = CONTINUITY_TIMEOUT,
) -> dict[str, object]:
    url, key = _kit_config()
    if not url or not key:
        raise CaptureError("Kit", "auth")
    route = path if path.startswith("/") else "/" + path
    body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    request = urllib.request.Request(
        url + route,
        data=body,
        headers=_kit_headers(
            key, session_id=session_id, agent=agent, json_body=body is not None
        ),
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise CaptureError("Kit", "auth") from None
        raise CaptureError("Kit", f"http-{exc.code}") from None
    except TimeoutError:
        raise CaptureError("Kit", "timeout") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise CaptureError("Kit", "timeout") from None
        raise CaptureError("Kit", "unavailable") from None
    except OSError:
        raise CaptureError("Kit", "unavailable") from None
    except ValueError:
        raise CaptureError("Kit", "unavailable") from None
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {"text": raw}
    return data if isinstance(data, dict) else {"data": data}


async def _kit_post(
    path: str,
    payload: dict[str, object] | None,
    *,
    session_id: str | None = None,
    agent: str | None = None,
    timeout: float = CONTINUITY_TIMEOUT,
) -> dict[str, object]:
    try:
        async with asyncio.timeout(timeout):
            return await asyncio.to_thread(
                _kit_post_json,
                path,
                payload,
                session_id=session_id,
                agent=agent,
                timeout=timeout,
            )
    except TimeoutError:
        raise CaptureError("Kit", "timeout") from None


async def _sb_call(
    tool: str,
    args: dict[str, object] | None = None,
    *,
    timeout: float = CONTINUITY_TIMEOUT,
) -> object:
    """Call one Session-Buddy lifecycle MCP tool with a hard timeout."""
    try:
        from fastmcp import Client
    except ImportError:
        raise CaptureError("Session-Buddy", "unavailable") from None
    url = os.environ.get("SESSION_BUDDY_MCP_URL", SESSION_BUDDY_MCP_URL)
    try:
        async with asyncio.timeout(timeout):
            async with Client(url, timeout=timeout) as client:
                return await client.call_tool(tool, args or {})
    except TimeoutError:
        raise CaptureError("Session-Buddy", "timeout") from None
    except Exception as exc:
        logger.debug("continuity lifecycle failed for %s: %s", tool, type(exc).__name__)
        raise CaptureError("Session-Buddy", "unavailable") from exc


def _state_dir() -> Path:
    override = os.environ.get("PAX_CONTINUITY_STATE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "pydantic-ai-pax" / "state" / "continuity"


def _event_key(conversation_id: str, event: str, detail: str) -> str:
    digest = hashlib.sha256()
    for piece in (conversation_id, event, detail):
        digest.update(piece.encode("utf-8", "replace"))
        digest.update(b"\0")
    return digest.hexdigest()[:32]


def _content_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]


def _claim_event(key: str, metadata: dict[str, object]) -> bool:
    """Create a content-addressed marker; False when this key was already claimed."""
    directory = _state_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        _prune_ledger(directory)
    except OSError:
        logger.debug("continuity ledger directory unavailable", exc_info=True)
        return True
    path = directory / f"{key}.json"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    except OSError:
        logger.debug("continuity ledger marker could not be created", exc_info=True)
        return True
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(
                {"key": key, "claimed_at": time.time(), **metadata},
                handle,
                ensure_ascii=False,
                sort_keys=True,
            )
    except OSError:
        logger.debug("continuity ledger marker could not be written", exc_info=True)
    return True


def _release_event(key: str) -> None:
    """Drop a pending marker after a failed write so an explicit retry is allowed."""
    try:
        (_state_dir() / f"{key}.json").unlink()
    except OSError:
        pass


def _prune_ledger(directory: Path) -> None:
    cutoff = time.time() - LEDGER_TTL_SECONDS
    try:
        entries = list(directory.glob("*.json"))
    except OSError:
        return
    for path in entries:
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue


def _project_name(directory: Path | None) -> str | None:
    """Repository name for the workspace, including inside a git worktree."""
    if directory is None:
        return None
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


def _is_real_close() -> bool:
    """True when `on_session_end` was reached through a session/plugin close.

    Mirrors the guard `harness_hooks.py` uses because Pax also fires
    `on_session_end` when a plugin is unloaded or reloaded.
    """
    return any(frame.function in ("close", "_close") for frame in inspect.stack()[2:])


def _content_strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _content_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _content_strings(item)


def _discover_kit_session_id(messages: object) -> str | None:
    """Latest wake result's Kit session id (`conv:...`) in the conversation."""
    found: str | None = None
    for message in messages or ():
        for part in getattr(message, "parts", ()) or ():
            tool = str(getattr(part, "tool_name", "")).lower()
            text = "\n".join(_content_strings(getattr(part, "content", "")))
            if "wake" not in tool and '"wake"' not in text and "'wake'" not in text:
                continue
            match = _WAKE_SESSION_RE.search(text)
            if match:
                found = match.group(1)
    return found


def _part_text(part: object) -> str:
    content = getattr(part, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, (list, tuple)):
        chunks: list[str] = []
        for item in content:
            if isinstance(item, str):
                chunks.append(item)
            else:
                text = getattr(item, "text", None) or getattr(item, "content", None)
                if isinstance(text, str):
                    chunks.append(text)
        return "\n".join(chunks)
    text = getattr(part, "text", None)
    return text if isinstance(text, str) else ""


def _conversation_excerpt(messages: object) -> tuple[str, str]:
    """Last user prompt and assistant text; tool results are never included."""
    last_user = ""
    last_assistant = ""
    for message in messages or ():
        for part in getattr(message, "parts", ()) or ():
            kind = str(getattr(part, "part_kind", ""))
            name = type(part).__name__
            text = _part_text(part).strip()
            if not text:
                continue
            if kind == "user-prompt" or name == "UserPromptPart":
                last_user = text
            elif kind == "text" or name == "TextPart":
                last_assistant = text
    return last_user, last_assistant


def _redact(text: str) -> str:
    cleaned = "".join(ch for ch in text if ch in "\n\t" or ch.isprintable())
    cleaned = _BEARER_RE.sub("Bearer [redacted]", cleaned)
    cleaned = _SECRET_ASSIGNMENT_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[redacted]", cleaned
    )
    return _SECRET_TOKEN_RE.sub("[redacted]", cleaned)


def _wip_content(messages: object) -> str:
    user, assistant = _conversation_excerpt(messages)
    pieces: list[str] = []
    if user:
        pieces.append("Last request: " + user)
    if assistant:
        pieces.append("Last response: " + assistant)
    if not pieces:
        return ""
    text = _redact("\n\n".join(pieces)).strip()
    if len(text) > WIP_CONTENT_LIMIT:
        text = text[: WIP_CONTENT_LIMIT - 1].rstrip() + "…"
    return text


def _wip_title(project: str | None, kind: str) -> str:
    label = "Pax session handoff" if kind == "handoff" else "Pax checkpoint"
    title = f"{label} — {project}" if project else label
    if len(title) > WIP_TITLE_LIMIT:
        title = title[: WIP_TITLE_LIMIT - 1].rstrip() + "…"
    return title


def _presence_payload(
    conversation_id: str,
    project: str | None,
    kit_session_id: str | None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "source_session_id": conversation_id,
        "surface": "pax",
    }
    if kit_session_id:
        payload["session_id"] = kit_session_id
    else:
        payload["conversation_token"] = conversation_id
    if project:
        payload["project"] = project
    return payload


@dataclass
class _ConversationContext:
    conversation_id: str
    directory: Path | None
    messages: tuple[object, ...]

    @property
    def project(self) -> str | None:
        return _project_name(self.directory)


class ContinuityLifecycle(Plugin):
    """Phase 2 lifecycle orchestration for Kit presence and Session-Buddy hooks."""

    def __init__(self, host: object, settings: object = None) -> None:
        super().__init__(host, settings)
        self._conversation_id: str | None = None
        self._presence_session_id: str | None = None
        self._started: set[str] = set()
        self._ended: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()

    def _context(self) -> _ConversationContext | None:
        conversation_id = getattr(
            getattr(self.host, "conversation", None), "conversation_id", None
        )
        if not isinstance(conversation_id, str) or not conversation_id:
            conversation_id = self._conversation_id
        if not conversation_id:
            return None
        conversation = getattr(self.host, "conversation", None)
        messages = getattr(conversation, "messages", ()) or ()
        directory = getattr(self.host, "directory", None)
        if directory is not None and not isinstance(directory, Path):
            directory = Path(str(directory))
        return _ConversationContext(
            conversation_id=conversation_id,
            directory=directory,
            messages=tuple(messages),
        )

    def _spawn(self, coro: Any) -> asyncio.Task[None]:
        task = asyncio.create_task(coro, name="continuity-lifecycle")
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.debug("continuity lifecycle task failed: %s", error)

    async def _register_presence(self, context: _ConversationContext) -> None:
        # req: REQ-CONTLIFE-002
        kit_session_id = _discover_kit_session_id(context.messages)
        payload = _presence_payload(
            context.conversation_id, context.project, kit_session_id
        )
        try:
            data = await _kit_post("/presence/conversations", payload)
        except CaptureError as exc:
            logger.debug("Kit presence registration failed (%s)", exc.reason)
            return
        returned = data.get("session_id") if isinstance(data, dict) else None
        if isinstance(returned, str) and returned:
            self._presence_session_id = returned
        elif kit_session_id:
            self._presence_session_id = kit_session_id

    async def _close_presence(self, session_id: str | None) -> None:
        # req: REQ-CONTLIFE-002
        if not session_id:
            return
        try:
            await _kit_post("/presence/sessions/close", None, session_id=session_id)
        except CaptureError as exc:
            logger.debug("Kit presence close failed (%s)", exc.reason)

    def _sb_args(self, context: _ConversationContext) -> dict[str, object]:
        args: dict[str, object] = {"session_id": context.conversation_id}
        if context.directory is not None:
            args["working_directory"] = str(context.directory)
        return args

    async def _sb_start(self, context: _ConversationContext) -> None:
        # req: REQ-CONTLIFE-003
        if context.conversation_id in self._started:
            return
        self._started.add(context.conversation_id)
        try:
            await _sb_call("session_buddy_start", self._sb_args(context))
        except CaptureError as exc:
            logger.debug("Session-Buddy start failed (%s)", exc.reason)

    async def _sb_pre_compact(self) -> bool:
        # req: REQ-CONTLIFE-003
        try:
            await _sb_call("session_buddy_pre_compact_sync", {})
        except CaptureError as exc:
            logger.debug("Session-Buddy pre-compact failed (%s)", exc.reason)
            return False
        return True

    async def _sb_end(self, context: _ConversationContext) -> None:
        # req: REQ-CONTLIFE-003
        try:
            await _sb_call("session_buddy_end", self._sb_args(context))
        except CaptureError as exc:
            logger.debug("Session-Buddy end failed (%s)", exc.reason)

    async def _start_conversation(self, context: _ConversationContext) -> None:
        # req: REQ-CONTLIFE-001
        await asyncio.gather(
            self._register_presence(context),
            self._sb_start(context),
            return_exceptions=True,
        )

    async def _write_wip_candidate(
        self,
        context: _ConversationContext,
        *,
        kind: str,
    ) -> bool:
        # req: REQ-CONTLIFE-004
        content = _wip_content(context.messages)
        if len(content) < WIP_MIN_LENGTH:
            return True
        key = _event_key(
            context.conversation_id,
            f"kit_wip:{kind}",
            _content_digest(content),
        )
        metadata = {
            "event": "session_end" if kind == "handoff" else "pre_compact",
            "conversation_id": context.conversation_id,
            "project": context.project,
            "content_hash": _content_digest(content),
        }
        if not _claim_event(key, metadata):
            return True
        session_id = self._presence_session_id or _discover_kit_session_id(
            context.messages
        )
        payload: dict[str, object] = {
            "title": _wip_title(context.project, kind),
            "content": content,
            "surface": "pax",
            "kind": kind,
            "tags": (f"pax,continuity,{kind},source_session:{context.conversation_id}"),
            "written_by": "pax",
        }
        if session_id:
            payload["session_id"] = session_id
        if context.project:
            payload["project"] = context.project
        try:
            await _kit_post(
                "/memories/wip",
                payload,
                session_id=session_id,
                agent="pax",
            )
        except CaptureError as exc:
            _release_event(key)
            logger.debug("Kit WIP candidate failed (%s)", exc.reason)
            return False
        return True

    async def on_session_start(self, event: SessionStart) -> None:
        # req: REQ-CONTLIFE-001
        context = self._context()
        if context is None:
            return
        self._conversation_id = context.conversation_id
        self._spawn(self._start_conversation(context))

    async def on_conversation_changed(self, event: ConversationChanged) -> None:
        # req: REQ-CONTLIFE-002
        if event.conversation_id == self._conversation_id:
            return
        previous_presence = self._presence_session_id
        self._presence_session_id = None
        if previous_presence:
            self._spawn(self._close_presence(previous_presence))
        self._conversation_id = event.conversation_id
        context = self._context()
        if context is not None:
            self._spawn(self._register_presence(context))

    async def on_history_replaced(self, event: HistoryReplaced) -> None:
        # req: REQ-CONTLIFE-001
        context = self._context()
        if context is None:
            return
        user, assistant = _conversation_excerpt(context.messages)
        digest = (
            _content_digest(user + "\0" + assistant)
            if (user or assistant)
            else f"messages:{len(context.messages)}"
        )
        key = _event_key(context.conversation_id, "pre_compact", digest)
        if not _claim_event(
            key,
            {
                "event": "pre_compact",
                "conversation_id": context.conversation_id,
                "project": context.project,
            },
        ):
            return
        self._spawn(self._run_pre_compact(context, key))

    async def _run_pre_compact(self, context: _ConversationContext, key: str) -> None:
        sb_ok = await self._sb_pre_compact()
        wip_ok = True
        if os.environ.get("PAX_CONTINUITY_PRECOMPACT_WIP") == "1":
            wip_ok = await self._write_wip_candidate(context, kind="checkpoint")
        if not sb_ok and not wip_ok:
            _release_event(key)

    async def _end_session(self, context: _ConversationContext) -> None:
        # req: REQ-CONTLIFE-004
        if context.conversation_id in self._ended:
            return
        self._ended.add(context.conversation_id)
        await asyncio.gather(
            self._sb_end(context),
            self._write_wip_candidate(context, kind="handoff"),
            return_exceptions=True,
        )
        presence = self._presence_session_id
        self._presence_session_id = None
        await self._close_presence(presence)

    async def on_session_end(self, event: SessionEnd) -> None:
        # req: REQ-CONTLIFE-006
        if not _is_real_close():
            return
        context = self._context()
        if context is None:
            return
        await self._end_session(context)
