"""Tests for the disk-backed ``recall_benchmark`` health feed (REQ-FLEETMEM-001)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from mahavishnu.benchmarks.recall import feed

# req: REQ-FLEETMEM-001


@pytest.fixture(autouse=True)
def _isolated_state_path(tmp_path: Any, monkeypatch: Any) -> None:
    """Point the feed at a temporary state file for every test."""
    monkeypatch.setenv(
        feed.FEED_STATE_PATH_ENV, str(tmp_path / "recall_feed_state.json")
    )


def test_cold_feed_returns_none() -> None:
    """No published baseline means the feed is cold, not degraded."""
    assert feed.get_recall_feed_state() is None


def test_record_publish_writes_state_and_increments_cycles() -> None:
    """Each publish records the row count, floors and cycle counter."""
    feed.record_publish(3, floors={"toy/akosha/R@5": 0.5}, timestamp=100.0)
    first = feed.get_recall_feed_state()

    assert first is not None
    assert first.ok is True
    assert first.entities_count == 3
    assert first.last_updated_timestamp == 100.0
    assert first.cycles_total == 1
    assert first.floors == {"toy/akosha/R@5": 0.5}

    feed.record_publish(4, timestamp=200.0)
    second = feed.get_recall_feed_state()

    assert second is not None
    assert second.entities_count == 4
    assert second.cycles_total == 2
    assert second.last_updated_timestamp == 200.0


def test_state_as_dict_carries_the_four_signals() -> None:
    """The health payload exposes the contract keys, floors and feed name."""
    state = feed.RecallFeedState(
        entities_count=2,
        last_updated_timestamp=50.0,
        cycles_total=1,
        errors_total=0,
        floors={"toy/akosha/R@5": 0.5},
    )

    assert state.as_dict() == {
        "ok": True,
        "status": "healthy",
        "feed": "recall_benchmark",
        "warm": True,
        "feed_entities_count": 2,
        "feed_last_updated_timestamp": 50.0,
        "cycles_total": 1,
        "errors_total": 0,
        "floors": {"toy/akosha/R@5": 0.5},
    }


def test_corrupt_state_reports_degraded() -> None:
    """A corrupt state file is degraded, not cold and not healthy."""
    path = feed.resolve_feed_state_path()
    path.write_text("{not json", encoding="utf-8")

    state = feed.get_recall_feed_state()

    assert state is not None
    assert state.ok is False
    assert state.as_dict()["status"] == "degraded"
    assert state.as_dict()["warm"] is False
    assert state.errors_total == 1


def test_empty_mapping_is_degraded_not_healthy() -> None:
    """A valid-JSON file lacking the contract keys is not a healthy feed."""
    path = feed.resolve_feed_state_path()
    path.write_text("{}", encoding="utf-8")

    state = feed.get_recall_feed_state()

    assert state is not None
    assert state.ok is False


def test_corrupt_read_error_survives_the_next_publish() -> None:
    """errors_total recorded from a corrupt read is not reset to zero."""
    path = feed.resolve_feed_state_path()
    path.write_text("{not json", encoding="utf-8")

    feed.record_publish(1)

    state = feed.get_recall_feed_state()
    assert state is not None
    assert state.ok is True
    assert state.errors_total == 1


def test_reset_removes_state_file() -> None:
    """Reset returns the feed to cold."""
    feed.record_publish(1)
    feed.reset_recall_feed_state()

    assert feed.get_recall_feed_state() is None
    feed.reset_recall_feed_state()  # idempotent


@pytest.mark.asyncio
async def test_component_checks_report_recall_feed() -> None:
    """collect_component_checks surfaces the recall feed warm and cold."""
    from mahavishnu.mcp.bootstrap import collect_component_checks

    server: Any = SimpleNamespace()
    cold = await collect_component_checks(server)
    assert cold["recall_benchmark"]["status"] == "warming_up"
    assert cold["recall_benchmark"]["ok"] is True
    assert cold["recall_benchmark"]["source"]

    feed.record_publish(2, floors={"toy/akosha/R@5": 0.5})
    warm = await collect_component_checks(server)
    check = warm["recall_benchmark"]
    assert check["status"] == "healthy"
    assert check["feed_entities_count"] == 2
    assert check["cycles_total"] == 1
    assert check["floors"] == {"toy/akosha/R@5": 0.5}
    assert check["source"] == "mahavishnu.benchmarks.recall.run.publish"
