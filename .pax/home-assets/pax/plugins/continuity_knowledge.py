"""Pax continuity knowledge commands: reviewable Kit candidates and SB fixes.

Phase 3 of the Penny / Session-Buddy / Bodai-Kit continuity contract. This
drop-in adds explicit, operator-invoked write-assisted commands only:

- `/candidate [text]` submits a bounded session excerpt or typed text to Kit's
  `/ingest/session` endpoint, which extracts reviewable drafts. It never
  approves a draft or promotes memory; review stays in Kit.
- `/candidates` lists Kit's reviewable drafts read-only.
- `/fixes <error>` queries Session-Buddy for similar errors and fixes.
- `/fix <error> :: <fix> [:: <code changes>]` explicitly records a successful
  fix via Session-Buddy, after a narrow local secret/length guard and a
  content-addressed dedupe ledger.
- `/loop <id> <close|doing|drop|keep|reopen> [note]` explicitly moves a
  work-scope Kit open loop; `/task add <content>` and `/task done <id>
  [result notes]` explicitly create or complete a Session-Buddy task;
  `/remind <when> :: <title> [:: <description>]` and `/unremind <id>`
  explicitly create or cancel a Session-Buddy scheduled reminder.

The plugin is self-contained (it does not import `penny` or
`continuity_lifecycle`) and fails open with owner-labelled unavailable text.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING
import urllib.error
import urllib.parse
import urllib.request

from pydantic_ai_pax.commands import Command
from pydantic_ai_pax.plugins import Plugin

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = logging.getLogger(__name__)

KIT_ENV_FILE = Path.home() / "Library/Application Support/Kit Personal/hooks/pax.env"
KIT_API_URL = "http://127.0.0.1:8111"
SESSION_BUDDY_MCP_URL = "http://localhost:8678/mcp"
KNOWLEDGE_TIMEOUT = 3.0
INGEST_TIMEOUT = 15.0
CANDIDATE_MIN_LENGTH = 20
CANDIDATE_MAX_LENGTH = 4000
FIX_MIN_LENGTH = 8
FIX_MAX_LENGTH = 2000
ACTION_MIN_LENGTH = 4
ACTION_MAX_LENGTH = 2000
LOOP_ACTIONS = ("close", "doing", "drop", "keep", "reopen")
LEDGER_TTL_SECONDS = 30 * 24 * 3600

_SECRET_PATTERNS = (
    re.compile(
        r"(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|secret[_-]?key|"
        r"password|passwd)\b\s*[:=]\s*\S+"
    ),
    re.compile(r"(?i)\bBearer\s+\S+"),
    re.compile(r"\b(?:sk|ghp|gho|ghs|github_pat|xox[baprs])[_-][A-Za-z0-9_-]{8,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


class KnowledgeError(Exception):
    """One owner's knowledge command could not answer."""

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


def _kit_headers(key: str, *, json_body: bool = False) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if json_body:
        headers["Content-Type"] = "application/json"
    return headers


def _kit_request_json(
    method: str,
    path: str,
    payload: dict[str, object] | None = None,
    *,
    params: dict[str, object] | None = None,
    timeout: float = KNOWLEDGE_TIMEOUT,
) -> object:
    url, key = _kit_config()
    if not url or not key:
        raise KnowledgeError("Kit", "auth")
    route = path if path.startswith("/") else "/" + path
    if params:
        route = f"{route}?{urllib.parse.urlencode(params)}"
    body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    request = urllib.request.Request(
        url + route,
        data=body,
        headers=_kit_headers(key, json_body=body is not None),
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise KnowledgeError("Kit", "auth") from None
        raise KnowledgeError("Kit", f"http-{exc.code}") from None
    except TimeoutError:
        raise KnowledgeError("Kit", "timeout") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise KnowledgeError("Kit", "timeout") from None
        raise KnowledgeError("Kit", "unavailable") from None
    except OSError:
        raise KnowledgeError("Kit", "unavailable") from None
    except ValueError:
        raise KnowledgeError("Kit", "unavailable") from None
    if not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        return {"text": raw}


async def _kit_get(
    path: str,
    params: dict[str, object] | None = None,
    *,
    timeout: float = KNOWLEDGE_TIMEOUT,
) -> object:
    try:
        async with asyncio.timeout(timeout):
            return await asyncio.to_thread(
                _kit_request_json,
                "GET",
                path,
                None,
                params=params,
                timeout=timeout,
            )
    except TimeoutError:
        raise KnowledgeError("Kit", "timeout") from None


async def _kit_post(
    path: str,
    payload: dict[str, object],
    *,
    timeout: float = KNOWLEDGE_TIMEOUT,
) -> object:
    try:
        async with asyncio.timeout(timeout):
            return await asyncio.to_thread(
                _kit_request_json,
                "POST",
                path,
                payload,
                timeout=timeout,
            )
    except TimeoutError:
        raise KnowledgeError("Kit", "timeout") from None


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
    timeout: float = KNOWLEDGE_TIMEOUT,
) -> object:
    try:
        from fastmcp import Client
    except ImportError:
        raise KnowledgeError("Session-Buddy", "unavailable") from None
    url = os.environ.get("SESSION_BUDDY_MCP_URL", SESSION_BUDDY_MCP_URL)
    try:
        async with asyncio.timeout(timeout):
            async with Client(url, timeout=timeout) as client:
                result = await client.call_tool(tool, args or {})
    except TimeoutError:
        raise KnowledgeError("Session-Buddy", "timeout") from None
    except Exception as exc:
        logger.debug(
            "continuity knowledge call failed for %s: %s", tool, type(exc).__name__
        )
        raise KnowledgeError("Session-Buddy", "unavailable") from exc
    return _sb_result_value(result)


def _state_dir() -> Path:
    override = os.environ.get("PAX_CONTINUITY_STATE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "pydantic-ai-pax" / "state" / "continuity"


def _content_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]


def _event_key(identity: str, event: str, detail: str) -> str:
    digest = hashlib.sha256()
    for piece in (identity, event, detail):
        digest.update(piece.encode("utf-8", "replace"))
        digest.update(b"\0")
    return digest.hexdigest()[:32]


def _claim_event(key: str, metadata: dict[str, object]) -> bool:
    directory = _state_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        _prune_ledger(directory)
    except OSError:
        return True
    path = directory / f"{key}.json"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    except OSError:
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


def _clean(text: str) -> str:
    return "".join(ch for ch in text if ch in "\n\t" or ch.isprintable()).strip()


def _excerpt_text(messages: object) -> str:
    user, assistant = _conversation_excerpt(messages)
    pieces: list[str] = []
    if user:
        pieces.append("Last request: " + user)
    if assistant:
        pieces.append("Last response: " + assistant)
    return _clean("\n\n".join(pieces))


def _secret_reason(text: str) -> str | None:
    for pattern in _SECRET_PATTERNS:
        if pattern.search(text):
            return "possible secret or credential; remove it before writing"
    return None


def _guard_reason(
    text: str,
    *,
    min_length: int,
    max_length: int,
) -> str | None:
    cleaned = text.strip()
    if len(cleaned) < min_length:
        return f"too short (minimum {min_length} characters)"
    if len(cleaned) > max_length:
        return f"too long (maximum {max_length} characters)"
    return _secret_reason(cleaned)


def _one_line(value: object, limit: int = 120) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _parse_fix(args: list[str]) -> tuple[str, str, str | None] | None:
    text = " ".join(args).strip()
    if not text:
        return None
    sep = "::" if "::" in text else "=>" if "=>" in text else None
    if sep is None:
        return None
    parts = [part.strip() for part in text.split(sep, 2)]
    if len(parts) < 2 or not parts[0] or not parts[1]:
        return None
    changes = parts[2] if len(parts) == 3 and parts[2] else None
    return parts[0], parts[1], changes


def _format_drafts(data: object) -> str:
    if not isinstance(data, list):
        return "Kit · drafts returned an unexpected response."
    rows: list[str] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        draft_id = item.get("id")
        title = _one_line(item.get("title") or item.get("content") or "(untitled)", 100)
        project = item.get("project")
        tags = item.get("tags")
        details: list[str] = []
        if isinstance(project, str) and project:
            details.append(project)
        if isinstance(tags, list) and "draft" in tags:
            details.append("draft")
        source = item.get("source_session") or item.get("author_session_id")
        if isinstance(source, str) and source:
            details.append(f"source {_one_line(source, 48)}")
        suffix = f" ({' · '.join(details)})" if details else ""
        prefix = f"#{draft_id} " if draft_id is not None else ""
        rows.append(f"- {prefix}{title}{suffix}")
        if len(rows) >= 10:
            break
    if not rows:
        return "Kit · no reviewable drafts."
    return "\n".join(
        ["Kit · reviewable drafts (approve in Kit; nothing promoted by Pax)", *rows]
    )


def _format_ingest_result(data: object) -> str:
    if not isinstance(data, dict):
        return "Kit · candidate ingest returned an unexpected response."
    created = data.get("drafts_created")
    skipped = data.get("drafts_skipped_as_duplicate")
    header = (
        "Kit · candidate drafts "
        f"({created if created is not None else '?'} created, "
        f"{skipped if skipped is not None else '?'} duplicate skipped; "
        "review in Kit — not promoted)"
    )
    session_id = data.get("session_id")
    if isinstance(session_id, str) and session_id:
        header += f" · source {_one_line(session_id, 48)}"
    lines = [header]
    drafts = data.get("drafts")
    if isinstance(drafts, list):
        for item in drafts[:5]:
            if not isinstance(item, dict):
                continue
            draft_id = item.get("id")
            title = _one_line(
                item.get("title") or item.get("content") or "(untitled)", 100
            )
            prefix = f"#{draft_id} " if draft_id is not None else ""
            near = item.get("near_duplicate_of")
            suffix = (
                " (near duplicate of " + ", ".join(f"#{value}" for value in near) + ")"
                if isinstance(near, list) and near
                else ""
            )
            lines.append(f"- {prefix}{title}{suffix}")
    return "\n".join(lines)


def _format_similar_errors(value: object) -> str:
    if not isinstance(value, dict):
        text = str(value).strip() if value is not None else ""
        return "Session-Buddy · " + (text or "no similar errors found.")
    if not value.get("found_similar"):
        return "Session-Buddy · no similar errors found."
    suggestions = value.get("similar_errors")
    if not isinstance(suggestions, list) or not suggestions:
        return "Session-Buddy · no similar errors found."
    lines = ["Session-Buddy · similar prior errors and fixes"]
    for item in suggestions[:3]:
        if not isinstance(item, dict):
            continue
        similarity = item.get("similarity")
        error = _one_line(item.get("error_message") or "(unknown error)", 80)
        fix = _one_line(item.get("suggested_fix") or "(no fix recorded)", 140)
        prefix = f"{similarity} · " if similarity else ""
        lines.append(f"- {prefix}{error} -> {fix}")
    return "\n".join(lines)


def _format_loop_add(data: object) -> str:
    if isinstance(data, dict) and (
        data.get("ok") is False or data.get("status") in ("error", "failed")
    ):
        message = data.get("message") or data.get("detail") or "request failed"
        return f"Kit · loop add failed ({_one_line(message, 120)})."
    if isinstance(data, dict):
        loop_id = data.get("id") or data.get("memory_id") or data.get("loop_id")
        title = data.get("title")
        details: list[str] = []
        if loop_id is not None:
            details.append(f"#{loop_id}")
        if isinstance(title, str) and title:
            details.append(_one_line(title, 90))
        suffix = f" ({' · '.join(details)})" if details else ""
        return f"Kit · open loop created{suffix}."
    return "Kit · open loop created."


def _format_loop_action(action: str, loop_id: int, data: object) -> str:
    if isinstance(data, dict) and (
        data.get("ok") is False or data.get("status") in ("error", "failed")
    ):
        message = data.get("message") or data.get("detail") or "request failed"
        return f"Kit · loop #{loop_id} {action} failed ({_one_line(message, 120)})."
    if isinstance(data, dict):
        title = data.get("title")
        if isinstance(title, str) and title:
            return f"Kit · loop #{loop_id} {action} recorded ({_one_line(title, 80)})."
    return f"Kit · loop #{loop_id} {action} recorded."


def _value_dict(value: object) -> dict[str, object] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _format_reminder_created(value: object) -> str:
    data = _value_dict(value)
    if data is None or data.get("reminder_id") is None:
        text = _one_line(value, 160) if value else "no reminder id returned"
        return f"Session-Buddy · reminder not created ({text})."
    reminder_id = data.get("reminder_id")
    title = data.get("title")
    details = [str(reminder_id)]
    if isinstance(title, str) and title:
        details.append(_one_line(title, 80))
    return f"Session-Buddy · reminder created ({' · '.join(details)})."


def _format_reminder_cancelled(value: object, reminder_id: str) -> str:
    data = _value_dict(value)
    if data is not None and data.get("cancelled") is False:
        return f"Session-Buddy · reminder {reminder_id} was not cancelled."
    return f"Session-Buddy · reminder {reminder_id} cancelled."


def _format_task_action(action: str, value: object) -> str:
    if isinstance(value, dict):
        if value.get("success") is False or value.get("status") in ("error", "failed"):
            message = value.get("error") or value.get("message") or "request failed"
            return f"Session-Buddy · task {action} failed ({_one_line(message, 120)})."
        task = value.get("task")
        item = task if isinstance(task, dict) else value
        task_id = item.get("id") or item.get("task_id") or value.get("task_id")
        content = item.get("content") or value.get("content")
        details: list[str] = []
        if task_id is not None:
            details.append(f"{task_id}")
        if isinstance(content, str) and content:
            details.append(_one_line(content, 90))
        suffix = f" ({' · '.join(details)})" if details else ""
        return f"Session-Buddy · task {action} recorded{suffix}."
    return f"Session-Buddy · task {action} recorded."


def _format_fix_record(value: object) -> str:
    if isinstance(value, dict):
        if value.get("success") is False:
            return "Session-Buddy · fix writeback failed."
        fix_id = value.get("fix_id")
        error_id = value.get("error_id")
        details = ", ".join(
            part
            for part in (
                f"fix {fix_id}" if fix_id is not None else "",
                f"error {error_id}" if error_id is not None else "",
            )
            if part
        )
        suffix = f" ({details})" if details else ""
        return f"Session-Buddy · fix recorded{suffix}."
    return "Session-Buddy · fix recorded."


class ContinuityKnowledge(Plugin):
    """Explicit continuity knowledge commands for reviewable candidates and fixes."""

    def __init__(self, host: object, settings: object = None) -> None:
        super().__init__(host, settings)

    def get_commands(self) -> Sequence[Command]:
        if os.environ.get("PENNY_LAUNCH") != "1":
            return ()
        return (
            Command(
                name="candidates",
                description="List Kit reviewable candidate drafts (read-only)",
                handler=self._cmd_candidates,
                live=True,
            ),
            Command(
                name="candidate",
                description=(
                    "Submit text or the session excerpt to Kit as reviewable drafts "
                    "(optionally lint a reflection first)"
                ),
                handler=self._cmd_candidate,
                live=True,
                args_during_turn=False,
            ),
            Command(
                name="loop",
                description="Create, close, or move a work-scope Kit open loop (explicit, deduped)",
                handler=self._cmd_loop,
                live=True,
                args_during_turn=False,
            ),
            Command(
                name="task",
                description="Create or complete a Session-Buddy task (explicit, deduped)",
                handler=self._cmd_task,
                live=True,
                args_during_turn=False,
            ),
            Command(
                name="remind",
                description="Create a Session-Buddy scheduled reminder (explicit, deduped)",
                handler=self._cmd_remind,
                live=True,
                args_during_turn=False,
            ),
            Command(
                name="unremind",
                description="Cancel a Session-Buddy scheduled reminder (explicit, deduped)",
                handler=self._cmd_unremind,
                live=True,
                args_during_turn=False,
            ),
            Command(
                name="fixes",
                description="Find similar Session-Buddy errors and fixes (read-only)",
                handler=self._cmd_fixes,
                live=True,
                during_turn=True,
                args_during_turn=True,
            ),
            Command(
                name="fix",
                description="Record a successful Session-Buddy fix (explicit, deduped)",
                handler=self._cmd_fix,
                live=True,
            ),
        )

    def _directory(self) -> Path | None:
        value = getattr(self.host, "directory", None)
        if value is None:
            return None
        return value if isinstance(value, Path) else Path(str(value))

    def _actual_conversation_id(self) -> str | None:
        value = getattr(
            getattr(self.host, "conversation", None), "conversation_id", None
        )
        return value if isinstance(value, str) and value else None

    def _conversation_identity(self) -> str:
        conversation_id = self._actual_conversation_id()
        if conversation_id:
            return conversation_id
        directory = self._directory()
        return (
            f"workspace:{directory}" if directory is not None else "workspace:unknown"
        )

    def _messages(self) -> object:
        return getattr(getattr(self.host, "conversation", None), "messages", ()) or ()

    async def _cmd_candidates(self, args: list[str]) -> str:
        # req: REQ-CONTKNOW-002
        if args:
            return "Usage: /candidates"
        try:
            data = await _kit_get("/ingest/drafts", {"limit": 10})
        except KnowledgeError as exc:
            return f"Kit · drafts unavailable ({exc.reason})."
        return _format_drafts(data)

    async def _lint_reflection(
        self, reflection_id: str, *, target: str = "candidate"
    ) -> str | None:
        # req: REQ-CONTGUARD-001 REQ-CONTGUARD-002
        try:
            raw = await _sb_call(
                "session_buddy_lint_memory",
                {"reflection_id": reflection_id},
            )
        except KnowledgeError as exc:
            return (
                f"Session-Buddy · lint unavailable for reflection {reflection_id} "
                f"({exc.reason}); {target} not submitted."
            )
        issues: object = raw
        if isinstance(issues, str):
            try:
                issues = json.loads(issues)
            except ValueError:
                issues = None
        if not isinstance(issues, list):
            return (
                f"Session-Buddy · lint returned an unexpected response for reflection "
                f"{reflection_id}; {target} not submitted."
            )
        if not issues:
            return None
        details: list[str] = []
        for item in issues[:3]:
            if not isinstance(item, dict):
                continue
            kind = _one_line(item.get("kind") or "issue", 40)
            position = item.get("position")
            evidence = _one_line(item.get("evidence") or "", 80)
            prefix = f"{kind} at {position}" if position is not None else kind
            details.append(f"{prefix}: {evidence}" if evidence else prefix)
        summary = "; ".join(details) if details else "see Session-Buddy lint output"
        return (
            f"Session-Buddy · lint found {len(issues)} issue(s) for reflection "
            f"{reflection_id} ({summary}); {target} refused."
        )

    async def _cmd_candidate(self, args: list[str]) -> str:
        # req: REQ-CONTKNOW-001 REQ-CONTGUARD-001 REQ-CONTGUARD-002
        args = list(args)
        reflection_id = ""
        if args and args[0] in ("--reflection", "--reflection-id"):
            if len(args) < 2 or not args[1].strip():
                return "Usage: /candidate [--reflection <id>] [text]"
            reflection_id = args[1].strip()
            args = args[2:]
        elif args and (
            args[0].startswith("--reflection=")
            or args[0].startswith("--reflection-id=")
        ):
            reflection_id = args[0].split("=", 1)[1].strip()
            if not reflection_id:
                return "Usage: /candidate [--reflection <id>] [text]"
            args = args[1:]
        if reflection_id and (
            len(reflection_id) > 200 or any(ch.isspace() for ch in reflection_id)
        ):
            return "Kit · candidate refused (invalid reflection id)."
        text = " ".join(args).strip()
        if not text:
            text = _excerpt_text(self._messages())
        if not text:
            return "Usage: /candidate [--reflection <id>] <text> (or run after a session excerpt exists)"
        reason = _guard_reason(
            text,
            min_length=CANDIDATE_MIN_LENGTH,
            max_length=CANDIDATE_MAX_LENGTH,
        )
        if reason is not None:
            return f"Kit · candidate refused ({reason})."
        if reflection_id:
            refusal = await self._lint_reflection(reflection_id)
            if refusal is not None:
                return refusal
        identity = self._conversation_identity()
        conversation_id = self._actual_conversation_id()
        digest = _content_digest(text)
        key = _event_key(identity, "kit_candidate", digest)
        if not _claim_event(
            key,
            {
                "event": "kit_candidate",
                "conversation_id": conversation_id or "",
                "content_hash": digest,
            },
        ):
            return "Kit · candidate already submitted for review (deduped)."
        directory = self._directory()
        project = _project_name(directory)
        surface_meta: dict[str, object] = {"surface": "pax"}
        if reflection_id:
            surface_meta["source_reflection_id"] = reflection_id
        if conversation_id:
            surface_meta["pax_conversation_id"] = conversation_id
        if project:
            surface_meta["project"] = project
        if directory is not None:
            surface_meta["cwd"] = str(directory)
        payload: dict[str, object] = {
            "transcript": text,
            "source": "pax",
            "scope": "work",
            "max_drafts": 3,
            "session_timestamp": datetime.now(UTC).isoformat(),
            "surface_meta": surface_meta,
        }
        if conversation_id:
            payload["session_id"] = conversation_id
        if project:
            payload["project"] = project
        if directory is not None:
            payload["cwd"] = str(directory)
        try:
            data = await _kit_post("/ingest/session", payload, timeout=INGEST_TIMEOUT)
        except KnowledgeError as exc:
            _release_event(key)
            return f"Kit · candidate ingest unavailable ({exc.reason})."
        return _format_ingest_result(data)

    async def _cmd_loop(self, args: list[str]) -> str:
        # req: REQ-CONTACT-001 REQ-CONTACT-005
        usage = (
            "Usage: /loop <id> <close|doing|drop|keep|reopen> [note] | "
            "/loop add [--reflection <id>] <title> [:: <content>]"
        )
        if args and args[0].lower() == "add":
            add_args = list(args[1:])
            reflection_id = ""
            add_usage = "Usage: /loop add [--reflection <id>] <title> [:: <content>]"
            if add_args and add_args[0] in ("--reflection", "--reflection-id"):
                if len(add_args) < 2 or not add_args[1].strip():
                    return add_usage
                reflection_id = add_args[1].strip()
                add_args = add_args[2:]
            elif add_args and (
                add_args[0].startswith("--reflection=")
                or add_args[0].startswith("--reflection-id=")
            ):
                reflection_id = add_args[0].split("=", 1)[1].strip()
                if not reflection_id:
                    return add_usage
                add_args = add_args[1:]
            if reflection_id and (
                len(reflection_id) > 200 or any(ch.isspace() for ch in reflection_id)
            ):
                return "Kit · loop add refused (invalid reflection id)."
            rest = " ".join(add_args).strip()
            if not rest:
                return add_usage
            title, _, content = rest.partition("::")
            title = title.strip()
            content = content.strip()
            if not title:
                return add_usage
            title_reason = _guard_reason(
                title,
                min_length=ACTION_MIN_LENGTH,
                max_length=200,
            )
            if title_reason is not None:
                return f"Kit · loop add refused (title: {title_reason})."
            if content:
                content_reason = _guard_reason(
                    content,
                    min_length=ACTION_MIN_LENGTH,
                    max_length=CANDIDATE_MAX_LENGTH,
                )
                if content_reason is not None:
                    return f"Kit · loop add refused (content: {content_reason})."
            if reflection_id:
                refusal = await self._lint_reflection(reflection_id, target="loop")
                if refusal is not None:
                    return refusal
            identity = self._conversation_identity()
            conversation_id = self._actual_conversation_id()
            digest = _content_digest(f"{title}\0{content}")
            key = _event_key(identity, "kit_loop_add", digest)
            if not _claim_event(
                key,
                {
                    "event": "kit_loop_add",
                    "conversation_id": conversation_id or "",
                    "content_hash": digest,
                },
            ):
                return "Kit · loop add already submitted (deduped)."
            payload: dict[str, object] = {
                "title": title,
                "scope": "work",
                "via": "pax",
                "surface": "pax",
            }
            if content:
                payload["content"] = content
            project = _project_name(self._directory())
            if project:
                payload["project"] = project
            external_ref: dict[str, object] = {"source": "pax"}
            if reflection_id:
                external_ref["source_reflection_id"] = reflection_id
            if conversation_id:
                external_ref["conversation_id"] = conversation_id
            if project:
                external_ref["project"] = project
            payload["external_ref"] = external_ref
            try:
                data = await _kit_post("/open-loops/", payload)
            except KnowledgeError as exc:
                _release_event(key)
                return f"Kit · loop add unavailable ({exc.reason})."
            return _format_loop_add(data)
        if (
            len(args) < 2
            or not args[0].isdigit()
            or args[1].lower() not in LOOP_ACTIONS
        ):
            return usage
        loop_id = int(args[0])
        action = args[1].lower()
        note = " ".join(args[2:]).strip()
        if action == "close" and not note:
            return "Kit · loop close needs an evidence note (<note>)."
        if note:
            reason = _guard_reason(
                note,
                min_length=ACTION_MIN_LENGTH,
                max_length=ACTION_MAX_LENGTH,
            )
            if reason is not None:
                return f"Kit · loop action refused (note: {reason})."
        try:
            loop = await _kit_get(f"/open-loops/{loop_id}")
        except KnowledgeError as exc:
            return f"Kit · loop lookup unavailable ({exc.reason})."
        if not isinstance(loop, dict):
            return "Kit · loop lookup returned an unexpected response."
        if loop.get("scope") == "personal":
            return "Kit · loop action refused (personal scope is not permitted implicitly)."
        identity = self._conversation_identity()
        conversation_id = self._actual_conversation_id()
        digest = _content_digest(f"{loop_id}:{action}:{note}")
        key = _event_key(identity, "kit_loop_action", digest)
        if not _claim_event(
            key,
            {
                "event": "kit_loop_action",
                "conversation_id": conversation_id or "",
                "content_hash": digest,
                "loop_id": loop_id,
                "action": action,
            },
        ):
            return f"Kit · loop #{loop_id} {action} already submitted (deduped)."
        payload: dict[str, object] = {"via": "pax"}
        if action == "close":
            payload["note"] = note
        elif note:
            payload["reason"] = note
        try:
            data = await _kit_post(f"/open-loops/{loop_id}/{action}", payload)
        except KnowledgeError as exc:
            _release_event(key)
            return f"Kit · loop {action} unavailable ({exc.reason})."
        return _format_loop_action(action, loop_id, data)

    async def _cmd_task(self, args: list[str]) -> str:
        # req: REQ-CONTACT-002
        usage = "Usage: /task add <content> | /task done <id> [result notes]"
        if not args:
            return usage
        action = args[0].lower()
        identity = self._conversation_identity()
        conversation_id = self._actual_conversation_id()
        if action == "add":
            content = " ".join(args[1:]).strip()
            if not content:
                return "Usage: /task add <content>"
            reason = _guard_reason(
                content,
                min_length=FIX_MIN_LENGTH,
                max_length=ACTION_MAX_LENGTH,
            )
            if reason is not None:
                return f"Session-Buddy · task add refused ({reason})."
            digest = _content_digest(content)
            key = _event_key(identity, "sb_task_add", digest)
            if not _claim_event(
                key,
                {
                    "event": "sb_task_add",
                    "conversation_id": conversation_id or "",
                    "content_hash": digest,
                },
            ):
                return "Session-Buddy · task add already submitted (deduped)."
            call_args: dict[str, object] = {"content": content, "tags": ["pax"]}
            metadata: dict[str, object] = {"source": "pax"}
            if conversation_id:
                metadata["conversation_id"] = conversation_id
            project = _project_name(self._directory())
            if project:
                metadata["project"] = project
            call_args["metadata"] = metadata
            try:
                value = await _sb_call("session_buddy_tasks_create", call_args)
            except KnowledgeError as exc:
                _release_event(key)
                return f"Session-Buddy · task add unavailable ({exc.reason})."
            return _format_task_action("add", value)
        if action in ("done", "complete"):
            if len(args) < 2:
                return usage
            task_id = args[1]
            notes = " ".join(args[2:]).strip()
            if notes:
                reason = _guard_reason(
                    notes,
                    min_length=ACTION_MIN_LENGTH,
                    max_length=ACTION_MAX_LENGTH,
                )
                if reason is not None:
                    return f"Session-Buddy · task done refused (notes: {reason})."
            digest = _content_digest(f"{task_id}:{notes}")
            key = _event_key(identity, "sb_task_done", digest)
            if not _claim_event(
                key,
                {
                    "event": "sb_task_done",
                    "conversation_id": conversation_id or "",
                    "content_hash": digest,
                },
            ):
                return f"Session-Buddy · task {task_id} already marked done (deduped)."
            call_args: dict[str, object] = {"task_id": task_id}
            if notes:
                call_args["result_notes"] = notes
            try:
                value = await _sb_call("session_buddy_tasks_complete", call_args)
            except KnowledgeError as exc:
                _release_event(key)
                return f"Session-Buddy · task done unavailable ({exc.reason})."
            return _format_task_action("done", value)
        return usage

    async def _cmd_remind(self, args: list[str]) -> str:
        # req: REQ-CONTACT-006
        usage = "Usage: /remind <when> :: <title> [:: <description>]"
        text = " ".join(args).strip()
        if "::" not in text:
            return usage
        when, _, rest = text.partition("::")
        when = when.strip()
        title, _, description = rest.partition("::")
        title = title.strip()
        description = description.strip()
        if not when or not title:
            return usage
        for label, value, limit in (
            ("when", when, 120),
            ("title", title, 200),
            ("description", description, ACTION_MAX_LENGTH),
        ):
            if not value:
                continue
            reason = _guard_reason(
                value,
                min_length=ACTION_MIN_LENGTH,
                max_length=limit,
            )
            if reason is not None:
                return f"Session-Buddy · reminder refused ({label}: {reason})."
        identity = self._conversation_identity()
        conversation_id = self._actual_conversation_id()
        digest = _content_digest(f"{when}\0{title}\0{description}")
        key = _event_key(identity, "sb_remind", digest)
        if not _claim_event(
            key,
            {
                "event": "sb_remind",
                "conversation_id": conversation_id or "",
                "content_hash": digest,
            },
        ):
            return "Session-Buddy · reminder already scheduled (deduped)."
        call_args: dict[str, object] = {
            "title": title,
            "time_expression": when,
        }
        if description:
            call_args["description"] = description
        project = _project_name(self._directory())
        if project:
            call_args["project_id"] = project
        try:
            value = await _sb_call("session_buddy_create_reminder", call_args)
        except KnowledgeError as exc:
            _release_event(key)
            return f"Session-Buddy · reminder create unavailable ({exc.reason})."
        return _format_reminder_created(value)

    async def _cmd_unremind(self, args: list[str]) -> str:
        # req: REQ-CONTACT-006
        usage = "Usage: /unremind <reminder_id>"
        if len(args) != 1 or not args[0].strip():
            return usage
        reminder_id = args[0].strip()
        reason = _guard_reason(
            reminder_id,
            min_length=1,
            max_length=120,
        )
        if reason is not None:
            return f"Session-Buddy · reminder cancel refused ({reason})."
        identity = self._conversation_identity()
        conversation_id = self._actual_conversation_id()
        digest = _content_digest(reminder_id)
        key = _event_key(identity, "sb_unremind", digest)
        if not _claim_event(
            key,
            {
                "event": "sb_unremind",
                "conversation_id": conversation_id or "",
                "content_hash": digest,
            },
        ):
            return f"Session-Buddy · reminder {reminder_id} cancel already submitted (deduped)."
        try:
            value = await _sb_call(
                "session_buddy_cancel_reminder",
                {"reminder_id": reminder_id},
            )
        except KnowledgeError as exc:
            _release_event(key)
            return f"Session-Buddy · reminder cancel unavailable ({exc.reason})."
        return _format_reminder_cancelled(value, reminder_id)

    async def _cmd_fixes(self, args: list[str]) -> str:
        # req: REQ-CONTKNOW-003
        query = " ".join(args).strip()
        if not query:
            return "Usage: /fixes <error query>"
        try:
            value = await _sb_call(
                "session_buddy_query_similar_errors",
                {"error_message": query, "limit": 3},
            )
        except KnowledgeError as exc:
            return f"Session-Buddy · similar errors unavailable ({exc.reason})."
        return _format_similar_errors(value)

    async def _cmd_fix(self, args: list[str]) -> str:
        # req: REQ-CONTKNOW-003
        parsed = _parse_fix(args)
        if parsed is None:
            return "Usage: /fix <error> :: <fix> [:: <code changes>]"
        error_message, action_taken, code_changes = parsed
        for label, text in (
            ("error", error_message),
            ("fix", action_taken),
            ("code changes", code_changes or ""),
        ):
            if label == "code changes" and not text:
                continue
            reason = _guard_reason(
                text,
                min_length=FIX_MIN_LENGTH,
                max_length=FIX_MAX_LENGTH,
            )
            if reason is not None:
                return f"Session-Buddy · fix refused ({label}: {reason})."
        identity = self._conversation_identity()
        conversation_id = self._actual_conversation_id()
        digest = _content_digest(
            "\0".join((error_message, action_taken, code_changes or ""))
        )
        key = _event_key(identity, "sb_fix", digest)
        if not _claim_event(
            key,
            {
                "event": "sb_fix",
                "conversation_id": conversation_id or "",
                "content_hash": digest,
            },
        ):
            return "Session-Buddy · fix already recorded for this content (deduped)."
        call_args: dict[str, object] = {
            "error_message": error_message,
            "action_taken": action_taken,
            "error_type": "pax-explicit",
        }
        if code_changes:
            call_args["code_changes"] = code_changes
        try:
            value = await _sb_call("session_buddy_record_fix_success", call_args)
        except KnowledgeError as exc:
            _release_event(key)
            return f"Session-Buddy · fix writeback unavailable ({exc.reason})."
        return _format_fix_record(value)
