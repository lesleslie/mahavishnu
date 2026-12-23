"""Shared locked-JSON record-store primitives for cross-process state files.

Both the dead-letter queue state (``${STATE_DIR}/dlq/tasks.json``) and the
workflow state file (``${STATE_DIR}/workflow_state/workflows.json``) are
shared by the CLI, the MCP server and the background sweeper. Every write
is a read-modify-write merged under an exclusive advisory ``flock`` on a
sidecar ``<file>.lock`` so concurrent processes cannot erase each other's
records, and the write itself is atomic (temp file + rename) through
:func:`mahavishnu.core.atomic.atomic_write_text`.

The stores keep records keyed by id in memory and persist only the ids
they changed or removed; the helpers here read the on-disk document into
that keyed form, let the caller merge its dirty ids, and hand the rebuilt
document back to the writer under the lock.

The lock wait is bounded: a stalled holder (a wedged CLI heal or sweeper)
raises :class:`StateLockTimeoutError` instead of blocking every DLQ or
workflow-state operation behind it. An unparsable state file is moved
aside as ``<file>.corrupt-<ns>-<pid>`` before a write replaces it, so a
corrupt file is preserved for inspection instead of silently overwritten.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import time
from typing import TYPE_CHECKING, Any

from mahavishnu.core.errors import TimeoutError as OperationTimeoutError

if TYPE_CHECKING:
    from collections.abc import Generator
    import logging

StateSignature = tuple[int, int, int]
WriteText = Callable[[Path, str], None]
ParseRecords = Callable[[Any], dict[str, Any]]
BuildPayload = Callable[[dict[str, Any]], Any]

#: How long a writer waits for the state-file ``flock`` before giving up.
#: The lock is held for one quick read-modify-write, so a stalled holder
#: must fail fast rather than wedge the store behind it.
STATE_LOCK_TIMEOUT_SECONDS = 10.0
_LOCK_POLL_INTERVAL_SECONDS = 0.05


class StateLockTimeoutError(OperationTimeoutError):
    """Timed out waiting for the cross-process state-file lock."""

    def __init__(self, path: Path, lock_path: Path, timeout_seconds: float) -> None:
        super().__init__(
            "state_file_lock",
            timeout_seconds=timeout_seconds,
            details={"path": str(path), "lock_path": str(lock_path)},
        )


def state_file_signature(
    path: Path, *, logger: logging.Logger, label: str
) -> StateSignature | None:
    """Return the state file's identity, or None when it does not exist."""
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    except OSError:
        logger.exception("Failed to stat %s %s", label, path)
        return None
    return (stat.st_ino, stat.st_mtime_ns, stat.st_size)


@contextmanager
def _locked_state_file(
    path: Path, *, timeout_seconds: float | None = None
) -> Generator[None]:
    """Hold an exclusive ``flock`` on the sidecar lock for ``path``.

    Acquisition retries non-blockingly until ``timeout_seconds`` (default
    :data:`STATE_LOCK_TIMEOUT_SECONDS`) and then raises
    :class:`StateLockTimeoutError` rather than blocking forever.
    """
    timeout = STATE_LOCK_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    flags = os.O_RDWR | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    lock_fd = os.open(lock_path, flags, 0o600)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise StateLockTimeoutError(path, lock_path, timeout) from None
                time.sleep(_LOCK_POLL_INTERVAL_SECONDS)
        try:
            yield
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)


def _read_records(
    path: Path,
    *,
    parse_records: ParseRecords,
    logger: logging.Logger,
    parse_error_message: str,
) -> tuple[dict[str, Any], bool, bool]:
    """Read keyed records; report whether the file existed and was corrupt."""
    file_exists = path.is_file()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    if not text.strip():
        return {}, file_exists, False
    try:
        payload = json.loads(text)
        return parse_records(payload), file_exists, False
    except ValueError, KeyError, TypeError:
        logger.exception(parse_error_message, path)
        return {}, file_exists, True


def _quarantine_corrupt_file(path: Path, *, logger: logging.Logger) -> bool:
    """Move an unparsable state file aside so a rewrite preserves it.

    Returns ``True`` when the file was moved (or already vanished), ``False``
    when it could not be moved and the caller must refuse to overwrite it.
    """
    quarantine = path.with_name(f"{path.name}.corrupt-{time.time_ns()}-{os.getpid()}")
    try:
        os.replace(path, quarantine)
    except FileNotFoundError:
        return True
    except OSError:
        logger.exception("Failed to quarantine corrupt state file %s", path)
        return False
    logger.warning("Quarantined corrupt state file %s as %s", path, quarantine)
    return True


def _prepare_records(
    path: Path,
    *,
    parse_records: ParseRecords,
    logger: logging.Logger,
    parse_error_message: str,
) -> tuple[dict[str, Any], bool]:
    """Read records, quarantining a corrupt file before any write."""
    records, file_exists, corrupt = _read_records(
        path,
        parse_records=parse_records,
        logger=logger,
        parse_error_message=parse_error_message,
    )
    if corrupt and not _quarantine_corrupt_file(path, logger=logger):
        raise OSError(f"Refusing to overwrite corrupt state file {path}")
    return records, file_exists


def merge_records_locked(
    path: Path,
    dirty_payloads: dict[str, Any],
    removed_ids: set[str],
    *,
    parse_records: ParseRecords,
    build_payload: BuildPayload,
    writer: WriteText,
    logger: logging.Logger,
    parse_error_message: str,
    lock_timeout_seconds: float | None = None,
) -> None:
    """Merge local upserts and removals into ``path`` under the lock."""
    with _locked_state_file(path, timeout_seconds=lock_timeout_seconds):
        merged, _file_exists = _prepare_records(
            path,
            parse_records=parse_records,
            logger=logger,
            parse_error_message=parse_error_message,
        )
        for record_id in removed_ids:
            merged.pop(record_id, None)
        for record_id, payload in dirty_payloads.items():
            merged[record_id] = payload
        writer(path, json.dumps(build_payload(merged), indent=2))


def mutate_records_locked[T](
    path: Path,
    modifier: Callable[[dict[str, Any], bool], tuple[dict[str, Any] | None, T]],
    *,
    parse_records: ParseRecords,
    build_payload: BuildPayload,
    writer: WriteText,
    logger: logging.Logger,
    parse_error_message: str,
    lock_timeout_seconds: float | None = None,
) -> tuple[T, bool]:
    """Run ``modifier(records, file_exists)`` under the state-file lock.

    The modifier returns ``(new_records, result)``; when ``new_records`` is
    ``None`` no write happens and the second tuple item is ``False``.
    Otherwise the rebuilt document is written atomically and the second
    tuple item is ``True``.
    """
    with _locked_state_file(path, timeout_seconds=lock_timeout_seconds):
        records, file_exists = _prepare_records(
            path,
            parse_records=parse_records,
            logger=logger,
            parse_error_message=parse_error_message,
        )
        new_records, result = modifier(records, file_exists)
        if new_records is None:
            return result, False
        writer(path, json.dumps(build_payload(new_records), indent=2))
        return result, True


__all__ = [
    "STATE_LOCK_TIMEOUT_SECONDS",
    "StateLockTimeoutError",
    "StateSignature",
    "merge_records_locked",
    "mutate_records_locked",
    "state_file_signature",
]
