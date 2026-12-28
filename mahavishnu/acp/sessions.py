"""JSONL persistence for ACP sessions (v1.5.1).

Each session is an append-only JSON Lines file at
``~/.mahavishnu/acp-sessions/<sessionId>.jsonl`` (override with
``MAHAVISHNU_ACP_SESSIONS_DIR`` for tests or operator relocation). The first
line is a session header; later lines record prompt, response, error, mode,
and close events.

The directory is created mode ``0700`` and session files mode ``0600`` because
they contain prompt text. Session ids must be canonical UUID strings: that is
the protocol contract and it keeps a client-supplied id from naming a path
outside the sessions directory.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
import json
import logging
import os
from pathlib import Path
from typing import Any
import uuid

logger = logging.getLogger("mahavishnu.acp.sessions")

SESSIONS_DIR_ENV = "MAHAVISHNU_ACP_SESSIONS_DIR"
_DEFAULT_DIR = Path(".mahavishnu") / "acp-sessions"


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


def default_sessions_dir() -> Path:
    """Return the configured sessions directory (``~/.mahavishnu/acp-sessions``)."""
    override = os.environ.get(SESSIONS_DIR_ENV)
    if override:
        return Path(override).expanduser()
    return Path.home() / _DEFAULT_DIR


def is_valid_session_id(session_id: str) -> bool:
    """True when *session_id* is a canonical UUID string (no path separators)."""
    try:
        return str(uuid.UUID(session_id)) == session_id
    except AttributeError, TypeError, ValueError:
        return False


@dataclass
class SessionSummary:
    """Summary of one persisted session."""

    session_id: str
    created_at: str
    updated_at: str
    message_count: int
    mode: str | None = None


@dataclass
class LoadedSession:
    """A session reconstructed from its JSONL file."""

    session_id: str
    created_at: str
    updated_at: str
    message_count: int
    mode: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)


class ACPSessionStore:
    """Append-only JSONL store for ACP sessions."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = (root or default_sessions_dir()).expanduser()

    @property
    def root(self) -> Path:
        """The directory holding session JSONL files."""
        return self._root

    def _ensure_root(self) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, session_id: str) -> Path:
        if not is_valid_session_id(session_id):
            raise ValueError(f"invalid session id: {session_id!r}")
        return self._root / f"{session_id}.jsonl"

    def _append(self, session_id: str, record: dict[str, Any]) -> None:
        path = self._path(session_id)
        self._ensure_root()
        line = json.dumps(record, default=str, separators=(",", ":")) + "\n"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            handle.write(line)

    def create(self, session_id: str, *, created_at: str | None = None) -> None:
        """Write the session header line for a newly created session."""
        timestamp = created_at or utc_now_iso()
        self._append(
            session_id,
            {
                "type": "session",
                "sessionId": session_id,
                "createdAt": timestamp,
            },
        )

    def append_event(
        self,
        session_id: str,
        event_type: str,
        *,
        timestamp: str | None = None,
        **fields: Any,
    ) -> None:
        """Append one event record to the session's JSONL file."""
        record: dict[str, Any] = {
            "type": event_type,
            "timestamp": timestamp or utc_now_iso(),
            **fields,
        }
        self._append(session_id, record)

    def exists(self, session_id: str) -> bool:
        """True when a persisted file exists for *session_id*."""
        try:
            return self._path(session_id).is_file()
        except ValueError:
            return False

    def load(self, session_id: str) -> LoadedSession | None:
        """Read and reconstruct a session, or return ``None`` when absent/corrupt."""
        try:
            path = self._path(session_id)
        except ValueError:
            return None
        if not path.is_file():
            return None
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            logger.exception("acp.sessions_read_failed session_id=%s", session_id)
            return None
        return self._parse_session(session_id, lines)

    def _parse_session(self, session_id: str, lines: list[str]) -> LoadedSession | None:
        created_at: str | None = None
        updated_at: str | None = None
        mode: str | None = None
        message_count = 0
        events: list[dict[str, Any]] = []
        for line in lines:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("acp.sessions_malformed_line session_id=%s", session_id)
                continue
            if not isinstance(record, dict):
                continue
            record_type = record.get("type")
            if record_type == "session":
                if record.get("sessionId") != session_id:
                    return None
                created_at = str(record.get("createdAt") or "")
                updated_at = created_at
                continue
            timestamp = record.get("timestamp")
            if isinstance(timestamp, str) and timestamp:
                updated_at = timestamp
            if record_type == "prompt":
                message_count += 1
            elif record_type == "mode":
                candidate = record.get("mode")
                mode = candidate if isinstance(candidate, str) else mode
            events.append(record)
        if not created_at:
            return None
        return LoadedSession(
            session_id=session_id,
            created_at=created_at,
            updated_at=updated_at or created_at,
            message_count=message_count,
            mode=mode,
            events=events,
        )

    def list_sessions(self) -> list[SessionSummary]:
        """List persisted sessions, newest-updated first."""
        if not self._root.is_dir():
            return []
        summaries: list[SessionSummary] = []
        for path in sorted(self._root.glob("*.jsonl")):
            session_id = path.stem
            loaded = self.load(session_id)
            if loaded is None:
                continue
            summaries.append(
                SessionSummary(
                    session_id=loaded.session_id,
                    created_at=loaded.created_at,
                    updated_at=loaded.updated_at,
                    message_count=loaded.message_count,
                    mode=loaded.mode,
                )
            )
        summaries.sort(
            key=lambda item: (item.updated_at, item.session_id), reverse=True
        )
        return summaries

    def delete(self, session_id: str) -> bool:
        """Delete a persisted session file. Returns True iff a file was removed."""
        try:
            self._path(session_id).unlink()
        except FileNotFoundError:
            return False
        except OSError, ValueError:
            logger.exception("acp.sessions_delete_failed session_id=%s", session_id)
            return False
        return True
