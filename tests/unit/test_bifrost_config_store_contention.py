"""Tests for the config-store contention counter.

req: REQ-BIFROST-050

Bifrost's background jobs write to the config store with no busy timeout, so
a writer that cannot take the lock fails immediately. The failure is invisible
from the gateway's own surface -- ``/health`` reports ``db_pings: ok``
because a ping tests connectivity and not contention -- so the fleet reads it
from the gateway's stderr, which is the only place it is recorded.

See ``docs/decisions/2026-11-20-bifrost-config-store-lock-contention.md``.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest

from mahavishnu.bifrost import gateway

if TYPE_CHECKING:
    from pathlib import Path


def _stamp(hours_ago: float) -> str:
    """An ISO-8601 stamp ``hours_ago`` hours in the past.

    The counter compares each line's timestamp against "now minus the
    window", so a hardcoded date silently expires out of the window and the
    test starts passing for the wrong reason. Stamps are therefore relative
    to the moment the test runs.
    """
    when = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return when.isoformat()


def _line(when: str, message: str) -> str:
    return json.dumps({"level": "error", "time": when, "message": message}) + "\n"


@pytest.fixture
def _log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the counter at a scratch log."""
    log = tmp_path / "bifrost.err"
    monkeypatch.setattr(gateway, "LOG_ERR", log)
    return log


def test_a_clean_log_reports_no_contention(_log: Path) -> None:
    """The ordinary case reads as zero, not as an error."""
    _log.write_text(
        _line(_stamp(2), "request completed")
        + _line(_stamp(1), "tracing: transport never handed off"),
        encoding="utf-8",
    )

    assert gateway.config_store_contention() == (0, None)


def test_a_missing_log_reports_no_contention(_log: Path) -> None:
    """A gateway that has not started yet has no contention to report."""
    assert not _log.exists()

    assert gateway.config_store_contention() == (0, None)


def test_the_failures_are_counted_and_the_latest_is_named(_log: Path) -> None:
    """The count answers "how bad", the timestamp answers "is it still happening"."""
    latest = _stamp(1)
    _log.write_text(
        _line(
            _stamp(2),
            "per-user OAuth flow sweep failed: failed to delete expired oauth "
            "flows: database is locked",
        )
        + _line(
            latest,
            "temp-token sweep failed: temptoken: delete expired failed: "
            "database is locked",
        )
        + _line(_stamp(0.5), "request completed"),
        encoding="utf-8",
    )

    count, latest_seen = gateway.config_store_contention()

    assert count == 2
    assert latest_seen == latest


def test_failures_older_than_the_window_are_not_counted(_log: Path) -> None:
    """A failure older than the window is history, not a live condition.

    Without the window the count would only ever grow, and a number that only
    grows is a number nobody reads.
    """
    _log.write_text(
        _line(
            _stamp(40),
            "per-user OAuth flow sweep failed: database is locked",
        ),
        encoding="utf-8",
    )

    assert gateway.config_store_contention(window_hours=24) == (0, None)


def test_a_malformed_line_does_not_break_the_count(_log: Path) -> None:
    """The log carries plain-text lines as well as JSON.

    The launcher's own failure output is not JSON, and the counter reads the
    tail of the file, where a partial line can start.
    """
    _log.write_text(
        "❌ Failed to start Bifrost. Error: spawnSync ... EACCES\n"
        + _line(
            _stamp(1),
            "temp-token sweep failed: database is locked",
        ),
        encoding="utf-8",
    )

    count, _latest = gateway.config_store_contention()

    assert count == 1


def test_the_window_is_honoured(_log: Path) -> None:
    """A wider window counts the older failures too."""
    _log.write_text(
        _line(
            _stamp(40),
            "temp-token sweep failed: database is locked",
        ),
        encoding="utf-8",
    )

    assert gateway.config_store_contention(window_hours=24)[0] == 0
    assert gateway.config_store_contention(window_hours=72)[0] == 1


def test_only_the_tail_of_a_large_log_is_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The log grows without bound, so the counter reads from the end.

    The file here is 12.6 MB and the gateway appends to it for the life of
    the deployment. Reading all of it on every status call would make the
    status command slower the longer the gateway had been up.
    """
    log = tmp_path / "bifrost.err"
    monkeypatch.setattr(gateway, "LOG_ERR", log)
    monkeypatch.setattr(gateway, "CONTENTION_TAIL_BYTES", 4096)

    latest = _stamp(1)
    with log.open("w", encoding="utf-8") as handle:
        for index in range(500):
            handle.write(_line(_stamp(2), f"filler {index}"))
        handle.write(
            _line(
                latest,
                "temp-token sweep failed: database is locked",
            )
        )

    count, latest_seen = gateway.config_store_contention()

    assert count == 1
    assert latest_seen == latest
