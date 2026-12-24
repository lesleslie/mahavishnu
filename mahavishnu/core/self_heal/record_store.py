# req: REQ-HEAL-004
"""Durable heal-record store (Phase 3, REQ-HEAL-004).

``self_heal_audit_log`` is still ``sql_blocked`` (no migration creates it),
so the heal loop records each completed heal in a dedicated locked JSON file:
``${STATE_DIR}/self_heal/heal_records.json``.

The file is written through the shared
:mod:`mahavishnu.core.locked_state_store` discipline: an exclusive sidecar
``flock``, an atomic replace through
:func:`mahavishnu.core.atomic.atomic_write_text`, merged read-modify-write so
the CLI, MCP server and background sweeper cannot erase each other's records,
and quarantine of a corrupt file as ``<file>.corrupt-<ns>-<pid>``.

A record carries only whitelisted metadata — task id, task kind, action,
outcome, UTC timestamp, optional attempts, DLQ task id, scrubbed error and
adapter. Raw task payloads are never persisted, and errors are redacted with
:func:`mahavishnu.core.self_heal.l3_rule_store.scrub_message`. Invalid records
already on disk are skipped (and counted) rather than crashing a heal, and
repeated completions dedupe by deterministic ``record_id``.

``HealRecordStore(path=None)`` is an in-memory store that never touches disk,
used by unit tests and managers whose app has no production store.
"""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import logging
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mahavishnu.core.atomic import atomic_write_text
from mahavishnu.core.locked_state_store import (
    StateLockTimeoutError,
    mutate_records_locked,
)
from mahavishnu.core.paths import get_state_path
from mahavishnu.core.self_heal.l3_rule_store import scrub_message

HEAL_RECORD_SCHEMA_VERSION: int = 1
DEFAULT_MAX_HEAL_RECORDS: int = 10_000
HEAL_RECORD_STATE_PATH = get_state_path("self_heal", "heal_records.json")

_TASK_KINDS = Literal["workflow", "dlq_task"]
_ACTIONS = Literal["heal_workflow", "heal_dead_letter"]
_OUTCOMES = Literal["healed", "failed", "exhausted"]

#: Failures a store operation tolerates without aborting a heal: the locked
#: store's read/parse/write failures, a lock timeout, and the atomic writer.
_STORE_ERRORS: tuple[type[Exception], ...] = (
    OSError,
    ValueError,
    TypeError,
    RuntimeError,
    StateLockTimeoutError,
)


class HealRecord(BaseModel):
    """One durable heal record."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    task_kind: _TASK_KINDS
    action: _ACTIONS
    outcome: _OUTCOMES
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    attempts: int | None = Field(default=None, ge=0)
    dlq_task_id: str | None = None
    error: str | None = None
    adapter: str | None = None

    @field_validator("timestamp")
    @classmethod
    def _normalize_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("heal record timestamp must be timezone-aware UTC")
        return value.astimezone(UTC)

    @field_validator("error")
    @classmethod
    def _scrub_error(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return scrub_message(value)


def make_heal_record_id(
    *,
    task_kind: _TASK_KINDS,
    task_id: str,
    action: _ACTIONS,
    outcome: _OUTCOMES,
    dlq_task_id: str | None = None,
) -> str:
    """Return a deterministic id so repeated completions dedupe."""
    payload = "\x00".join(
        [task_kind, task_id, action, outcome, dlq_task_id or ""]
    ).encode()
    return hashlib.sha256(payload).hexdigest()[:16]


def parse_heal_record_payload(payload: Any) -> dict[str, Any]:
    """Validate the file wrapper and return the raw keyed records mapping.

    Individual records are validated on read (and invalid ones skipped), so a
    single malformed entry never crashes a heal or forces a rewrite that drops
    its valid siblings.
    """
    if not isinstance(payload, dict):
        raise TypeError("heal record state must be a JSON object")
    version = payload.get("schema_version")
    if version != HEAL_RECORD_SCHEMA_VERSION:
        raise ValueError(f"unsupported heal record schema_version: {version!r}")
    records = payload.get("records")
    if not isinstance(records, dict):
        raise TypeError("heal record state records must be a JSON object")
    return records


def build_heal_record_payload(records: dict[str, Any]) -> dict[str, Any]:
    """Wrap keyed records in the versioned on-disk document."""
    return {
        "schema_version": HEAL_RECORD_SCHEMA_VERSION,
        "records": records,
    }


class HealRecordStore:
    """Locked JSON heal-record store, or in-memory when ``path`` is None."""

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        max_records: int = DEFAULT_MAX_HEAL_RECORDS,
    ) -> None:
        if max_records < 1:
            raise ValueError(f"max_records must be >= 1, got {max_records}")
        self.path = Path(path) if path is not None else None
        self.max_records = max_records
        self._records: dict[str, HealRecord] = {}
        self.write_failures: int = 0
        self.last_write_error: str | None = None
        self.invalid_records: int = 0
        self._logger = logging.getLogger(__name__)

    def _trim_payload_records(self, records: dict[str, Any]) -> dict[str, Any]:
        """Drop the oldest payload entries beyond ``max_records``."""
        if len(records) <= self.max_records:
            return records
        ordered = sorted(
            records.items(),
            key=lambda item: (
                str(item[1].get("timestamp", "")) if isinstance(item[1], dict) else ""
            ),
        )
        return dict(ordered[-self.max_records :])

    def append(self, record: HealRecord) -> bool:
        """Persist ``record``, refreshing a duplicate id and bounding growth.

        Returns ``True`` when the record is present and ``False`` when the
        write failed; a failed write increments ``write_failures`` and sets
        ``last_write_error`` but never raises. Re-recording the same
        deterministic id refreshes its timestamp/fields rather than adding a
        duplicate row; entries beyond ``max_records`` are dropped oldest-first.
        """
        record = HealRecord.model_validate(record.model_dump())
        if self.path is None:
            self._records[record.record_id] = record
            if len(self._records) > self.max_records:
                oldest = sorted(self._records.values(), key=lambda r: r.timestamp)
                for stale in oldest[: len(self._records) - self.max_records]:
                    del self._records[stale.record_id]
            return True

        payload_record = record.model_dump(mode="json")

        def _modifier(
            records: dict[str, Any], _file_exists: bool
        ) -> tuple[dict[str, Any] | None, bool]:
            records[record.record_id] = payload_record
            return self._trim_payload_records(records), True

        try:
            mutate_records_locked(
                self.path,
                _modifier,
                parse_records=parse_heal_record_payload,
                build_payload=build_heal_record_payload,
                writer=atomic_write_text,
                logger=self._logger,
                parse_error_message="Failed to parse heal record state: %s",
            )
        except _STORE_ERRORS as exc:
            self.write_failures += 1
            self.last_write_error = f"{type(exc).__name__}: {exc}"
            self._logger.error(
                "Failed to write heal record %s to %s: %s",
                record.record_id,
                self.path,
                exc,
            )
            return False
        return True

    def list_records(self) -> list[HealRecord]:
        """Return valid records ordered by timestamp; skip invalid entries."""
        if self.path is None:
            return sorted(self._records.values(), key=lambda r: r.timestamp)
        try:
            raw_records, _wrote = mutate_records_locked(
                self.path,
                lambda records, _file_exists: (None, records),
                parse_records=parse_heal_record_payload,
                build_payload=build_heal_record_payload,
                writer=atomic_write_text,
                logger=self._logger,
                parse_error_message="Failed to parse heal record state: %s",
            )
        except _STORE_ERRORS as exc:
            self._logger.error(
                "Failed to read heal records from %s: %s", self.path, exc
            )
            return []

        validated: list[HealRecord] = []
        invalid = 0
        for record_id, raw in raw_records.items():
            try:
                record = HealRecord.model_validate(raw)
            except ValueError:
                invalid += 1
                self._logger.warning(
                    "Skipping invalid heal record %s in %s", record_id, self.path
                )
                continue
            if record.record_id != record_id:
                invalid += 1
                self._logger.warning(
                    "Skipping heal record with mismatched id key %s in %s",
                    record_id,
                    self.path,
                )
                continue
            validated.append(record)
        self.invalid_records = invalid
        return sorted(validated, key=lambda r: r.timestamp)

    def read(self, record_id: str) -> HealRecord | None:
        """Return the record with ``record_id``, or ``None``."""
        return next((r for r in self.list_records() if r.record_id == record_id), None)

    def count(self) -> int:
        """Number of valid heal records."""
        return len(self.list_records())

    def last_healed_at(self) -> datetime | None:
        """Timestamp of the most recent record whose outcome is healed."""
        healed = [r for r in self.list_records() if r.outcome == "healed"]
        if not healed:
            return None
        return max(r.timestamp for r in healed)


__all__ = [
    "DEFAULT_MAX_HEAL_RECORDS",
    "HEAL_RECORD_SCHEMA_VERSION",
    "HEAL_RECORD_STATE_PATH",
    "HealRecord",
    "HealRecordStore",
    "build_heal_record_payload",
    "make_heal_record_id",
    "parse_heal_record_payload",
]
