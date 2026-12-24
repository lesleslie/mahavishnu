"""Tests for the durable heal-record store (REQ-HEAL-004)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta, timezone
import json
from typing import Literal

from pydantic import ValidationError
import pytest

from mahavishnu.core.self_heal.l3_rule_store import scrub_message
from mahavishnu.core.self_heal.record_store import (
    HEAL_RECORD_SCHEMA_VERSION,
    HealRecord,
    HealRecordStore,
    build_heal_record_payload,
    make_heal_record_id,
    parse_heal_record_payload,
)


def _record(
    record_id: str = "rec_1",
    *,
    task_id: str = "wf_1",
    task_kind: Literal["workflow", "dlq_task"] = "workflow",
    action: Literal["heal_workflow", "heal_dead_letter"] = "heal_workflow",
    outcome: Literal["healed", "failed", "exhausted"] = "healed",
    timestamp: datetime | None = None,
    attempts: int | None = 1,
    dlq_task_id: str | None = None,
    error: str | None = None,
    adapter: str | None = "prefect",
) -> HealRecord:
    return HealRecord(
        record_id=record_id,
        task_id=task_id,
        task_kind=task_kind,
        action=action,
        outcome=outcome,
        timestamp=timestamp or datetime(2026, 12, 24, 12, 0, tzinfo=UTC),
        attempts=attempts,
        dlq_task_id=dlq_task_id,
        error=error,
        adapter=adapter,
    )


@pytest.mark.req(["REQ-HEAL-004"])
def test_record_model_is_frozen_forbids_extra_and_normalizes_utc():
    record = _record(
        timestamp=datetime(2026, 12, 24, 14, 0, tzinfo=timezone(timedelta(hours=2)))
    )
    assert record.timestamp.tzinfo == UTC
    assert record.timestamp.hour == 12

    with pytest.raises(ValidationError):
        HealRecord.model_validate(
            {
                "record_id": "rec_extra",
                "task_id": "wf_extra",
                "task_kind": "workflow",
                "action": "heal_workflow",
                "outcome": "healed",
                "token": "ghp_1234567890abcdef1234567890abcdef1234",
            }
        )

    with pytest.raises(ValidationError):
        _record(timestamp=datetime.fromisoformat("2026-12-24T12:00:00"))

    with pytest.raises(ValidationError):
        record.__setattr__("outcome", "failed")


@pytest.mark.req(["REQ-HEAL-004"])
def test_record_scrubs_credentials_and_caps_error():
    secret = "ghp_1234567890abcdef1234567890abcdef1234"
    message = f"failed token=supersecret password=hunter2 {secret} " + "x" * 2000

    record = _record(outcome="failed", error=message)

    assert record.error is not None
    assert "supersecret" not in record.error
    assert "hunter2" not in record.error
    assert secret not in record.error
    assert "[REDACTED]" in record.error
    assert len(record.error) <= 1024
    assert record.error.endswith("...")
    assert scrub_message(message) == record.error


@pytest.mark.req(["REQ-HEAL-004"])
def test_payload_helpers_validate_schema_version_and_records():
    record = _record()
    payload = build_heal_record_payload(
        {record.record_id: record.model_dump(mode="json")}
    )

    assert payload["schema_version"] == HEAL_RECORD_SCHEMA_VERSION == 1
    assert parse_heal_record_payload(payload) == {
        record.record_id: record.model_dump(mode="json")
    }
    with pytest.raises(ValueError, match="schema_version"):
        parse_heal_record_payload({"schema_version": 2, "records": {}})
    with pytest.raises(TypeError, match="records"):
        parse_heal_record_payload({"schema_version": 1, "records": []})


@pytest.mark.req(["REQ-HEAL-004"])
def test_in_memory_store_never_writes_disk_and_dedupes():
    store = HealRecordStore()
    healed = _record("rec_healed", outcome="healed")
    failed = _record("rec_failed", task_id="wf_2", outcome="failed")

    assert store.path is None
    assert store.append(healed) is True
    assert store.append(healed) is True
    assert store.append(failed) is True

    assert store.count() == 2
    assert store.read("rec_healed") == healed
    assert store.last_healed_at() == healed.timestamp
    assert store.write_failures == 0


@pytest.mark.req(["REQ-HEAL-004"])
def test_file_store_round_trip_and_cross_instance_visibility(tmp_path):
    path = tmp_path / "self_heal" / "heal_records.json"
    first = HealRecordStore(path)
    healed = _record("rec_cross", task_id="wf_cross", outcome="healed")
    later_failed = _record(
        "rec_failed",
        task_id="wf_other",
        outcome="failed",
        timestamp=healed.timestamp + timedelta(minutes=5),
    )

    assert first.append(healed) is True
    assert first.append(later_failed) is True

    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk["schema_version"] == 1
    assert set(on_disk["records"]) == {"rec_cross", "rec_failed"}

    fresh = HealRecordStore(path)
    records = fresh.list_records()
    assert [record.record_id for record in records] == ["rec_cross", "rec_failed"]
    assert fresh.count() == 2
    assert fresh.read("rec_cross") == healed
    assert fresh.last_healed_at() == healed.timestamp
    assert fresh.invalid_records == 0


@pytest.mark.req(["REQ-HEAL-004"])
def test_invalid_records_are_skipped_and_flagged(tmp_path):
    path = tmp_path / "heal_records.json"
    good = _record("rec_good")
    payload = build_heal_record_payload(
        {
            "rec_good": good.model_dump(mode="json"),
            "rec_bad": {"record_id": "rec_bad", "task_id": "wf_bad"},
            "rec_not_dict": "not-a-record",
        }
    )
    path.write_text(json.dumps(payload), encoding="utf-8")

    store = HealRecordStore(path)
    records = store.list_records()

    assert [record.record_id for record in records] == ["rec_good"]
    assert store.invalid_records == 2
    assert store.count() == 1


@pytest.mark.req(["REQ-HEAL-004"])
def test_corrupt_file_is_quarantined_and_tolerated(tmp_path):
    path = tmp_path / "heal_records.json"
    path.write_text("{not-json", encoding="utf-8")
    store = HealRecordStore(path)

    assert store.list_records() == []
    quarantined = list(tmp_path.glob("heal_records.json.corrupt-*"))
    assert len(quarantined) == 1
    assert not path.exists()

    record = _record("rec_after_corrupt")
    assert store.append(record) is True
    assert store.count() == 1
    assert json.loads(path.read_text(encoding="utf-8"))["records"]["rec_after_corrupt"]


@pytest.mark.req(["REQ-HEAL-004"])
def test_concurrent_locked_writers_keep_both_records(tmp_path):
    path = tmp_path / "heal_records.json"
    first = HealRecordStore(path)
    second = HealRecordStore(path)
    first_records = [_record(f"rec_a_{i}", task_id=f"wf_a_{i}") for i in range(3)]
    second_records = [_record(f"rec_b_{i}", task_id=f"wf_b_{i}") for i in range(3)]

    async def _append_all(store: HealRecordStore, records: list[HealRecord]) -> None:
        for record in records:
            await asyncio.to_thread(store.append, record)

    async def _run() -> None:
        await asyncio.gather(
            _append_all(first, first_records),
            _append_all(second, second_records),
        )

    asyncio.run(_run())

    reader = HealRecordStore(path)
    assert {record.record_id for record in reader.list_records()} == {
        *(record.record_id for record in first_records),
        *(record.record_id for record in second_records),
    }


@pytest.mark.req(["REQ-HEAL-004"])
def test_failed_write_returns_false_without_raising(tmp_path):
    path = tmp_path / "heal_records.json"
    path.mkdir()
    store = HealRecordStore(path)

    assert store.append(_record("rec_fail_write")) is False
    assert store.write_failures == 1
    assert store.last_write_error is not None
    assert store.list_records() == []


@pytest.mark.req(["REQ-HEAL-004"])
def test_duplicate_record_refreshes_timestamp_on_disk_and_in_memory(tmp_path):
    path = tmp_path / "heal_records.json"
    base = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    first = _record("rec_same", timestamp=base)
    newer = _record("rec_same", timestamp=base + timedelta(minutes=5))
    store = HealRecordStore(path)

    assert store.append(first) is True
    assert store.append(newer) is True

    fresh = HealRecordStore(path)
    assert fresh.count() == 1
    assert fresh.read("rec_same") == newer
    assert fresh.last_healed_at() == newer.timestamp

    memory = HealRecordStore()
    assert memory.append(first) is True
    assert memory.append(newer) is True
    assert memory.count() == 1
    assert memory.read("rec_same") == newer


@pytest.mark.req(["REQ-HEAL-004"])
def test_store_prunes_oldest_beyond_max_records(tmp_path):
    path = tmp_path / "heal_records.json"
    base = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    store = HealRecordStore(path, max_records=2)
    records = [
        _record(f"rec_{i}", timestamp=base + timedelta(minutes=i)) for i in range(3)
    ]

    for record in records:
        assert store.append(record) is True

    fresh = HealRecordStore(path, max_records=2)
    assert [record.record_id for record in fresh.list_records()] == [
        "rec_1",
        "rec_2",
    ]
    memory = HealRecordStore(max_records=2)
    for record in records:
        assert memory.append(record) is True
    assert [record.record_id for record in memory.list_records()] == [
        "rec_1",
        "rec_2",
    ]
    with pytest.raises(ValueError, match="max_records"):
        HealRecordStore(max_records=0)


@pytest.mark.req(["REQ-HEAL-004"])
def test_make_heal_record_id_is_deterministic_and_outcome_sensitive():
    first = make_heal_record_id(
        task_kind="workflow",
        task_id="wf_1",
        action="heal_workflow",
        outcome="healed",
    )
    second = make_heal_record_id(
        task_kind="workflow",
        task_id="wf_1",
        action="heal_workflow",
        outcome="healed",
    )
    failed = make_heal_record_id(
        task_kind="workflow",
        task_id="wf_1",
        action="heal_workflow",
        outcome="failed",
    )

    assert first == second
    assert first != failed
