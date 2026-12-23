"""Unit tests for the shared locked-JSON state-store helpers."""

from __future__ import annotations

import fcntl
import json
import logging
import os
from typing import TYPE_CHECKING, Any
from unittest.mock import Mock

import pytest

from mahavishnu.core import locked_state_store
from mahavishnu.core.locked_state_store import (
    StateLockTimeoutError,
    merge_records_locked,
    mutate_records_locked,
    state_file_signature,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit


def _parse_records(payload: Any) -> dict[str, Any]:
    return dict(payload["records"]) if isinstance(payload, dict) else {}


def _build_payload(records: dict[str, Any]) -> dict[str, Any]:
    return {"records": records}


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def _merge(
    path: Path,
    dirty: dict[str, Any] | None = None,
    removed: set[str] | None = None,
    *,
    lock_timeout_seconds: float | None = None,
) -> None:
    merge_records_locked(
        path,
        dirty or {},
        removed or set(),
        parse_records=_parse_records,
        build_payload=_build_payload,
        writer=_write,
        logger=logging.getLogger("test.locked_state_store"),
        parse_error_message="Failed to parse state %s",
        lock_timeout_seconds=lock_timeout_seconds,
    )


def test_state_file_signature_is_none_when_missing(tmp_path: Path) -> None:
    missing = tmp_path / "missing.json"

    assert (
        state_file_signature(
            missing,
            logger=logging.getLogger("test.locked_state_store"),
            label="state",
        )
        is None
    )


def test_state_file_signature_changes_after_write(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text("{}", encoding="utf-8")
    logger = logging.getLogger("test.locked_state_store")

    first = state_file_signature(path, logger=logger, label="state")
    path.write_text('{"records": {}}', encoding="utf-8")
    second = state_file_signature(path, logger=logger, label="state")

    assert first is not None
    assert second is not None
    assert first != second


def test_merge_waits_for_lock_and_times_out(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    lock_path = path.with_name(path.name + ".lock")
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        with pytest.raises(StateLockTimeoutError):
            _merge(path, {"a": {"value": 1}}, lock_timeout_seconds=0.05)
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)

    assert not path.exists()


def test_merge_quarantines_corrupt_file_before_write(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text("{not json", encoding="utf-8")

    _merge(path, {"a": {"value": 1}})

    quarantined = list(tmp_path.glob("state.json.corrupt-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == "{not json"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "records": {"a": {"value": 1}}
    }


def test_merge_refuses_to_overwrite_when_quarantine_fails(
    tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / "state.json"
    path.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(
        locked_state_store.os, "replace", Mock(side_effect=OSError("read-only"))
    )

    with pytest.raises(OSError, match="Refusing to overwrite corrupt state file"):
        _merge(path, {"a": {"value": 1}})

    assert path.read_text(encoding="utf-8") == "{not json"


def test_merge_applies_dirty_and_removed_records(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    _merge(path, {"a": {"value": 1}, "b": {"value": 2}})

    _merge(path, {"c": {"value": 3}}, {"a"})

    assert json.loads(path.read_text(encoding="utf-8")) == {
        "records": {"b": {"value": 2}, "c": {"value": 3}}
    }


def test_mutate_no_write_when_modifier_returns_none(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    _merge(path, {"a": {"value": 1}})

    def _refuse(records: dict[str, Any], file_exists: bool) -> tuple[None, str]:
        return None, "refused"

    result, wrote = mutate_records_locked(
        path,
        _refuse,
        parse_records=_parse_records,
        build_payload=_build_payload,
        writer=_write,
        logger=logging.getLogger("test.locked_state_store"),
        parse_error_message="Failed to parse state %s",
    )

    assert result == "refused"
    assert wrote is False
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "records": {"a": {"value": 1}}
    }


def test_mutate_writes_and_releases_lock(tmp_path: Path) -> None:
    path = tmp_path / "state.json"

    def _add(records: dict[str, Any], file_exists: bool) -> tuple[dict[str, Any], str]:
        records["new"] = {"value": 9}
        return records, "added"

    result, wrote = mutate_records_locked(
        path,
        _add,
        parse_records=_parse_records,
        build_payload=_build_payload,
        writer=_write,
        logger=logging.getLogger("test.locked_state_store"),
        parse_error_message="Failed to parse state %s",
    )

    assert result == "added"
    assert wrote is True
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "records": {"new": {"value": 9}}
    }
    _merge(path, {"after": {"value": 1}})
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "records": {"new": {"value": 9}, "after": {"value": 1}}
    }
