"""Tests for the routing-decision corpus extractor."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import gzip
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from extract_routing_corpus import (
    CORPUS_COLUMNS,
    FULL_NAME,
    NO_RULE,
    SHAPES_NAME,
    extract,
)

#: The gateway's own ``logs`` table, reduced to the columns the extractor
#: reads. The column names and types are Bifrost's, not ours -- the
#: extractor selects them by name, so a rename on either side breaks the
#: corpus and this fixture is what says so.
_LOGS_SCHEMA = """
CREATE TABLE logs (
    id varchar(255) PRIMARY KEY,
    provider varchar(255) NOT NULL,
    model varchar(255) NOT NULL,
    server_side_fallback_model varchar(255),
    number_of_retries integer DEFAULT 0,
    fallback_index integer DEFAULT 0,
    attempt_trail text,
    routing_engines_used varchar(255),
    tool_call_names text,
    routing_rule_id varchar(255),
    routing_rule_name varchar(255),
    complexity_tier varchar(50),
    complexity_mechanism varchar(50),
    complexity_score real,
    status varchar(50) NOT NULL,
    stop_reason varchar(50),
    tool_calls text,
    created_at datetime NOT NULL
)
"""


def _timestamp(base: datetime, minutes_ago: float) -> str:
    """An ISO timestamp ``minutes_ago`` before ``base``, in the store's format."""
    return (base - timedelta(minutes=minutes_ago)).strftime(
        "%Y-%m-%d %H:%M:%S.%f+00:00"
    )


#: The fixture's rows sit relative to the moment the store is written.
#: The extractor's window is "the last N days, relative to extraction
#: time", so a row at a fixed calendar date leaves every window once the
#: clock passes it -- the ``days=1`` case below started failing the day
#: after this fixture was written, and the failure looked like a defect
#: in the extractor. The base is captured once per store, so the rows
#: and the assertions that name them agree to the microsecond.
def _rows(base: datetime) -> tuple[tuple[object, ...], ...]:
    """The three-row fixture, timestamped relative to ``base``."""
    return (
        (
            "row-1",
            "minimax-anthropic",
            "DeepSeek-Flash",
            "MiniMax-M3.1-Flash",
            2,
            1,
            "minimax-anthropic->minimax-openai",
            "session-affinity,complexity",
            "bash",
            "route-anthropic-native",
            "Anthropic-Native Claude Code Route",
            "COMPLEX",
            "decision",
            0.87,
            "success",
            "end_turn",
            '[{"name": "bash"}]',
            _timestamp(base, 20),
        ),
        (
            "row-2",
            "minimax-anthropic",
            "MiniMax-M3.1-Flash",
            None,
            0,
            0,
            "minimax-anthropic",
            "complexity",
            None,
            "route-complexity-simple",
            "Simple Tasks → Concise Model",
            "SIMPLE",
            "decision",
            0.12,
            "success",
            "end_turn",
            None,
            _timestamp(base, 15),
        ),
        (
            "row-3",
            "minimax-anthropic",
            "DeepSeek-Flash",
            None,
            0,
            0,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            "success",
            None,
            None,
            _timestamp(base, 10),
        ),
    )


#: How many rows the fixture store holds. The assertions that say "one
#: record per row" count against this, and so does the window case that
#: expects every fixture row to be inside a one-day window. It is
#: counted from the fixture itself, so growing the fixture does not
#: leave a stale number behind.
_ROW_COUNT = len(_rows(datetime.now(UTC)))


def _make_store(path: Path) -> datetime:
    """Write a three-row log store with the gateway's schema.

    Returns the base timestamp the rows were placed against, so a caller
    that names a row's time gets the same instant the store used.
    """
    base = datetime.now(UTC)
    rows = _rows(base)
    connection = sqlite3.connect(path)
    try:
        connection.execute(_LOGS_SCHEMA)
        placeholders = ", ".join("?" * len(rows[0]))
        connection.executemany(
            f"INSERT INTO logs VALUES ({placeholders})",
            rows,
        )
        connection.commit()
    finally:
        connection.close()
    return base


def _read_full(out_dir: Path) -> list[dict]:
    """Read the raw capture -- one object per request."""
    with gzip.open(out_dir / FULL_NAME, "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


def test_extraction_preserves_the_routing_decision(tmp_path: Path) -> None:
    """The corpus must carry the routing decision for every request."""
    db_path = tmp_path / "logs.db"
    _make_store(db_path)
    out_dir = tmp_path / "corpus"

    histogram = extract(db_path, out_dir, days=7)

    records = _read_full(out_dir)
    assert len(records) == _ROW_COUNT
    assert {record["routing_rule_id"] for record in records} == {
        "route-anthropic-native",
        "route-complexity-simple",
        None,
    }
    by_rule = {record["routing_rule_id"]: record for record in records}
    assert by_rule["route-anthropic-native"]["complexity_tier"] == "COMPLEX"
    assert by_rule["route-complexity-simple"]["complexity_tier"] == "SIMPLE"
    assert by_rule["route-anthropic-native"]["number_of_retries"] == 2
    assert by_rule["route-anthropic-native"]["fallback_index"] == 1
    assert by_rule["route-anthropic-native"]["server_side_fallback_model"] == (
        "MiniMax-M3.1-Flash"
    )
    assert by_rule["route-anthropic-native"]["routing_engines_used"] == (
        "session-affinity,complexity"
    )
    assert by_rule["route-anthropic-native"]["complexity_score"] == 0.87
    assert by_rule["route-anthropic-native"]["tool_calls"] == '[{"name": "bash"}]'
    assert by_rule["route-anthropic-native"]["status"] == "success"
    assert by_rule["route-anthropic-native"]["stop_reason"] == "end_turn"
    assert by_rule["route-complexity-simple"]["server_side_fallback_model"] is None

    assert histogram["route-anthropic-native"] == 1
    assert histogram["route-complexity-simple"] == 1
    assert histogram[NO_RULE] == 1


def test_the_corpus_carries_one_object_per_distinct_decision(tmp_path: Path) -> None:
    """The routing table is what the native router has to reproduce."""
    db_path = tmp_path / "logs.db"
    _make_store(db_path)
    out_dir = tmp_path / "corpus"

    extract(db_path, out_dir, days=7)

    shapes = [
        json.loads(line)
        for line in (out_dir / SHAPES_NAME).read_text(encoding="utf-8").splitlines()
    ]
    assert len(shapes) == _ROW_COUNT
    assert {shape["routing_rule_id"] for shape in shapes} == {
        "route-anthropic-native",
        "route-complexity-simple",
        None,
    }
    for shape in shapes:
        assert shape["count"] == 1
        assert shape["first_seen"] == shape["last_seen"]


def test_repeated_decisions_are_counted_not_duplicated(tmp_path: Path) -> None:
    """Two identical decisions collapse into one shape with a count of two."""
    db_path = tmp_path / "logs.db"
    base = _make_store(db_path)
    connection = sqlite3.connect(db_path)
    try:
        row = (
            "row-4",
            "minimax-anthropic",
            "DeepSeek-Flash",
            "MiniMax-M3.1-Flash",
            2,
            1,
            "minimax-anthropic->minimax-openai",
            "session-affinity,complexity",
            "bash",
            "route-anthropic-native",
            "Anthropic-Native Claude Code Route",
            "COMPLEX",
            "decision",
            0.87,
            "success",
            "end_turn",
            '[{"name": "bash"}]',
            _timestamp(base, 0),
        )
        connection.execute(
            "INSERT INTO logs VALUES (" + ", ".join("?" * len(row)) + ")",
            row,
        )
        connection.commit()
    finally:
        connection.close()

    out_dir = tmp_path / "corpus"
    histogram = extract(db_path, out_dir, days=7)

    shapes = [
        json.loads(line)
        for line in (out_dir / SHAPES_NAME).read_text(encoding="utf-8").splitlines()
    ]
    assert len(shapes) == len(_rows(base))
    native = [
        shape
        for shape in shapes
        if shape["routing_rule_id"] == "route-anthropic-native"
    ]
    assert len(native) == 1
    assert native[0]["count"] == 2
    assert native[0]["first_seen"] == _timestamp(base, 20)
    assert native[0]["last_seen"] == _timestamp(base, 0)
    assert histogram["route-anthropic-native"] == 2


def test_every_corpus_column_is_written(tmp_path: Path) -> None:
    """A record carries every column the corpus promises."""
    db_path = tmp_path / "logs.db"
    _make_store(db_path)
    out_dir = tmp_path / "corpus"

    extract(db_path, out_dir, days=7)

    record = json.loads(
        (out_dir / SHAPES_NAME).read_text(encoding="utf-8").splitlines()[0]
    )
    assert set(record) == set(CORPUS_COLUMNS) - {"created_at"} | {
        "count",
        "first_seen",
        "last_seen",
    }

    raw = _read_full(out_dir)[0]
    assert set(raw) == set(CORPUS_COLUMNS)


def test_summary_carries_the_rule_and_tier_histogram(tmp_path: Path) -> None:
    """The summary is the human-readable half of the corpus."""
    db_path = tmp_path / "logs.db"
    _make_store(db_path)
    out_dir = tmp_path / "corpus"

    extract(db_path, out_dir, days=7)

    summary = (out_dir / "corpus-summary.md").read_text(encoding="utf-8")
    assert "route-anthropic-native" in summary
    assert "route-complexity-simple" in summary
    assert "COMPLEX" in summary
    assert "SIMPLE" in summary
    assert "Requests in window: 3" in summary


def test_the_source_store_is_never_mutated(tmp_path: Path) -> None:
    """The extractor opens the store read-only."""
    db_path = tmp_path / "logs.db"
    _make_store(db_path)
    before = db_path.read_bytes()

    extract(db_path, tmp_path / "corpus", days=7)

    assert db_path.read_bytes() == before


def test_a_missing_store_fails_loudly(tmp_path: Path) -> None:
    """A mistyped --db must not create an empty database."""
    from extract_routing_corpus import main

    missing = tmp_path / "nowhere.db"
    assert main(["--db", str(missing), "--out", str(tmp_path / "out")]) == 1
    assert not missing.exists()


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        # A zero-day window starts at now, so the rows written before it are
        # outside it -- the window is relative to now, not to midnight.
        (0, 0),
        (1, _ROW_COUNT),
    ],
)
def test_the_window_is_relative_to_now(
    tmp_path: Path, days: int, expected: int
) -> None:
    """The window slides with the clock, not with the calendar day."""
    db_path = tmp_path / "logs.db"
    _make_store(db_path)

    histogram = extract(db_path, tmp_path / "corpus", days=days)

    assert sum(histogram.values()) == expected
