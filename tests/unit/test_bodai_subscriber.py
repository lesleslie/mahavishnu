"""Tests for ``mahavishnu.core.events.bodai_subscriber``.

Covers the Bodai EventBridge subscriber (Phase 6A.1 of the Bodai
observability plan). The subscriber consumes Oneiric ``EventEnvelope``
objects from a Redis Streams transport and persists them to a local
queue file.

These tests mock the ``redis.asyncio`` client (no real Redis required)
and use ``InMemoryEventTransport`` only for round-trip envelope
construction in the formatting tests.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from oneiric.runtime.events import EventEnvelope, create_event_envelope
import pytest
from redis.exceptions import ResponseError

from mahavishnu.core.errors import EventEnvelopeConversionError
from mahavishnu.core.events.bodai_subscriber import (
    DEFAULT_QUEUE_CAP,
    STREAM_NAME,
    _accept_legacy_wire,
    _decode_envelope,
    _envelope_to_dict,
    _read_queue,
    _resolve_queue_path,
    _write_queue_atomic,
    append_to_queue,
    format_bodai_summary,
    subscribe_to_bodai_events,
)
from mahavishnu.core.events.canonical import create_oneiric_envelope
from mahavishnu.core.events.envelope import EventEnvelope as MahavishnuEventEnvelope

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# format_bodai_summary
# ---------------------------------------------------------------------------


def test_format_bodai_summary_mahavishnu() -> None:
    envelope = EventEnvelope(
        topic="workflow_completed",
        payload={"workflow_id": "wid_abc"},
        headers={"source": "mahavishnu"},
    )
    assert (
        format_bodai_summary(envelope)
        == "[mahavishnu] workflow_completed workflow_id=wid_abc"
    )


def test_format_bodai_summary_akosha() -> None:
    envelope = EventEnvelope(
        topic="aggregation_completed",
        payload={"suite": "quality"},
        headers={"source": "akosha"},
    )
    assert (
        format_bodai_summary(envelope) == "[akosha] aggregation_completed suite=quality"
    )


def test_format_bodai_summary_missing_keys() -> None:
    envelope = EventEnvelope(topic="", payload={}, headers={})
    assert format_bodai_summary(envelope) == "[unknown] unknown"


def test_format_bodai_summary_mixed_payload_types() -> None:
    envelope = EventEnvelope(
        topic="test_run_completed",
        payload={"passed": 42, "failed": 0, "note": "ok", "tags": ["a", "b"]},
        headers={"source": "crackerjack"},
    )
    summary = format_bodai_summary(envelope)
    assert summary.startswith("[crackerjack] test_run_completed ")
    assert "failed=0" in summary
    assert "passed=42" in summary
    assert "note=ok" in summary
    assert "tags=" in summary  # lists fall through to JSON encoding


def test_format_bodai_summary_via_oneiric_create_event_envelope() -> None:
    """End-to-end: Oneiric ``create_event_envelope`` populates ``source`` in headers."""
    envelope = create_event_envelope(
        topic="workflow_started",
        payload={"workflow_id": "wid_xyz", "stage": "init"},
        source="mahavishnu",
    )

    assert envelope.headers["source"] == "mahavishnu"
    summary = format_bodai_summary(envelope)
    assert summary.startswith("[mahavishnu] workflow_started ")
    assert "workflow_id=wid_xyz" in summary
    assert "stage=init" in summary


# ---------------------------------------------------------------------------
# Queue persistence helpers
# ---------------------------------------------------------------------------


def test_append_to_queue_writes_atomically(tmp_path: Path) -> None:
    queue_path = tmp_path / "bodai-event-queue.json"
    envelope = {"topic": "x", "payload": {"k": 1}, "headers": {"source": "mahavishnu"}}

    append_to_queue(envelope, queue_path=queue_path, queue_cap=10)

    assert queue_path.exists()
    contents = json.loads(queue_path.read_text(encoding="utf-8"))
    assert contents == [envelope]
    # Atomic-write invariant: no leftover tmp sibling of the canonical file
    tmp_siblings = list(queue_path.parent.glob(queue_path.name + ".tmp"))
    assert tmp_siblings == []


def test_append_to_queue_caps_at_100(tmp_path: Path) -> None:
    queue_path = tmp_path / "bodai-event-queue.json"
    seed_count = 150

    for index in range(seed_count):
        append_to_queue(
            {"topic": "x", "payload": {"i": index}, "headers": {"source": "s"}},
            queue_path=queue_path,
            queue_cap=DEFAULT_QUEUE_CAP,
        )

    contents = json.loads(queue_path.read_text(encoding="utf-8"))
    assert len(contents) == DEFAULT_QUEUE_CAP
    # The first 50 should have been dropped; remaining items start at index 50
    assert contents[0]["payload"]["i"] == seed_count - DEFAULT_QUEUE_CAP
    assert contents[-1]["payload"]["i"] == seed_count - 1


def test_append_to_queue_creates_parent_directory(tmp_path: Path) -> None:
    queue_path = tmp_path / ".mahavishnu" / "bodai-event-queue.json"
    assert not queue_path.parent.exists()

    append_to_queue(
        {"topic": "x", "payload": {}, "headers": {}},
        queue_path=queue_path,
        queue_cap=10,
    )

    assert queue_path.exists()
    assert queue_path.parent.is_dir()


def test_read_queue_returns_empty_for_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist.json"
    assert _read_queue(missing) == []


def test_write_queue_atomic_replaces_existing(tmp_path: Path) -> None:
    queue_path = tmp_path / "queue.json"
    _write_queue_atomic(queue_path, [{"a": 1}])
    _write_queue_atomic(queue_path, [{"a": 2}, {"b": 3}])
    contents = json.loads(queue_path.read_text(encoding="utf-8"))
    assert contents == [{"a": 2}, {"b": 3}]


def test_resolve_queue_path_uses_override(tmp_path: Path) -> None:
    explicit = tmp_path / "explicit.json"
    assert _resolve_queue_path(explicit) == explicit


# ---------------------------------------------------------------------------
# Step 1: legacy environment parser
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE"])
def test_legacy_wire_environment_enables_reads(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("MAHAVISHNU_BODAI_ACCEPT_LEGACY_WIRE", value)
    assert _accept_legacy_wire() is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off"])
def test_legacy_wire_environment_disables_reads(
    monkeypatch: pytest.MonkeyPatch,
    value: str,
) -> None:
    monkeypatch.setenv("MAHAVISHNU_BODAI_ACCEPT_LEGACY_WIRE", value)
    assert _accept_legacy_wire() is False


def test_legacy_wire_environment_defaults_to_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MAHAVISHNU_BODAI_ACCEPT_LEGACY_WIRE", raising=False)
    assert _accept_legacy_wire() is True


# ---------------------------------------------------------------------------
# Step 3: canonical and malformed decode
# ---------------------------------------------------------------------------


def _canonical_envelope_json(topic: str, payload: dict[str, Any], source: str) -> str:
    """Build a valid canonical Oneiric envelope JSON for tests."""
    envelope = create_event_envelope(topic=topic, payload=payload, source=source)
    return json.dumps(
        {
            "topic": envelope.topic,
            "payload": dict(envelope.payload),
            "headers": dict(envelope.headers),
        },
        sort_keys=True,
    )


def _legacy_pydantic_json(topic: str, payload: dict[str, Any], source: str) -> str:
    """Build a Pydantic ``EventEnvelope`` JSON (legacy wire format)."""
    pydantic_env = MahavishnuEventEnvelope(
        event_type=topic,
        source=source,
        payload=payload,
    )
    return pydantic_env.to_json()


def test_decode_envelope_canonical_json() -> None:
    """Canonical ``envelope=<JSON>`` field: decoded via canonical decoder."""
    raw = _canonical_envelope_json(
        "workflow_completed",
        {"workflow_id": "wid_abc"},
        "mahavishnu",
    )
    envelope = _decode_envelope({"envelope": raw})
    assert isinstance(envelope, EventEnvelope)
    assert envelope.topic == "workflow_completed"
    assert envelope.payload == {"workflow_id": "wid_abc"}
    assert envelope.headers["source"] == "mahavishnu"


def test_decode_envelope_canonical_precedence_over_direct_triplet() -> None:
    """When both ``envelope`` and direct triplet are present, canonical wins."""
    canonical_raw = _canonical_envelope_json(
        "canonical_topic",
        {"from": "canonical"},
        "mahavishnu",
    )
    direct_payload = {"from": "direct"}
    direct_headers = {"source": "akosha"}
    envelope = _decode_envelope(
        {
            "envelope": canonical_raw,
            "topic": "direct_topic",
            "payload": json.dumps(direct_payload),
            "headers": json.dumps(direct_headers),
        },
    )
    assert envelope.topic == "canonical_topic"
    assert envelope.payload == {"from": "canonical"}
    assert envelope.headers["source"] == "mahavishnu"


def test_decode_envelope_direct_triplet() -> None:
    """Direct ``topic/payload/headers`` triplet builds a canonical envelope."""
    envelope = _decode_envelope(
        {
            "topic": "aggregation_completed",
            "payload": json.dumps({"suite": "quality"}),
            "headers": json.dumps({"source": "akosha"}),
        },
    )
    assert envelope.topic == "aggregation_completed"
    assert envelope.payload == {"suite": "quality"}
    assert envelope.headers["source"] == "akosha"


def test_decode_envelope_direct_triplet_bytes_payload_and_headers() -> None:
    """Bytes payload and headers are decoded as UTF-8 before JSON parse."""
    envelope = _decode_envelope(
        {
            "topic": "test_run_completed",
            "payload": b'{"passed": 7}',
            "headers": b'{"source": "crackerjack"}',
        },
    )
    assert envelope.topic == "test_run_completed"
    assert envelope.payload == {"passed": 7}
    assert envelope.headers["source"] == "crackerjack"


def test_decode_envelope_legacy_allowed_falls_back_to_pydantic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legacy wire path: canonical fails, legacy Pydantic envelope decoded."""
    monkeypatch.setenv("MAHAVISHNU_BODAI_ACCEPT_LEGACY_WIRE", "true")
    legacy_raw = _legacy_pydantic_json(
        "legacy_topic",
        {"k": "v"},
        "mahavishnu",
    )
    envelope = _decode_envelope({"envelope": legacy_raw})
    assert isinstance(envelope, MahavishnuEventEnvelope)
    assert envelope.event_type == "legacy_topic"
    assert envelope.source == "mahavishnu"


def test_decode_envelope_legacy_denied_skips_malformed_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legacy disabled: malformed envelope is rejected (raises)."""
    monkeypatch.setenv("MAHAVISHNU_BODAI_ACCEPT_LEGACY_WIRE", "false")
    legacy_raw = _legacy_pydantic_json("t", {}, "s")
    with pytest.raises(EventEnvelopeConversionError):
        _decode_envelope({"envelope": legacy_raw})


def test_decode_envelope_non_utf8_json_payload() -> None:
    """Non-UTF-8 bytes under ``envelope`` field raises canonical decode error."""
    bad = b"\xff\xfe\xfdnot-utf8"
    with pytest.raises(EventEnvelopeConversionError):
        _decode_envelope({"envelope": bad})


def test_decode_envelope_non_object_json() -> None:
    """JSON array is not an envelope object → canonical decoder rejects."""
    with pytest.raises(EventEnvelopeConversionError):
        _decode_envelope({"envelope": json.dumps([1, 2, 3])})


def test_decode_envelope_missing_topic_in_direct_triplet() -> None:
    """Direct triplet missing topic → canonical decoder rejects."""
    with pytest.raises(EventEnvelopeConversionError):
        _decode_envelope(
            {
                "topic": "",
                "payload": "{}",
                "headers": json.dumps({"source": "akosha"}),
            },
        )


def test_decode_envelope_no_envelope_no_topic_raises() -> None:
    """Empty payload with no envelope or topic fields → canonical rejects."""
    with pytest.raises(EventEnvelopeConversionError):
        _decode_envelope({})


def test_decode_envelope_handles_flat_shape() -> None:
    """v1.1 flat-fields XADDs (channel + payload fields) decode to a synthesized envelope.

    Session-buddy's ``BodaiEventsPublisher`` writes flat XADD fields where
    ``channel`` is the event type and the rest of the payload is at the
    top level (no ``envelope`` JSON wrapper, no direct ``topic/payload/headers``
    triplet). Consumers filter on ``channel``; ``_decode_envelope`` must
    synthesize a canonical envelope for downstream callback/queue code.
    """
    record = {
        "channel": "task.created",
        "task_id": "t-x",
        "actor": "a",
        "headers": '{"source": "session-buddy"}',
    }
    envelope = _decode_envelope(record, message_id="1700000000000-0")
    assert envelope is not None
    assert envelope.topic == "task.created"
    assert envelope.payload["task_id"] == "t-x"
    assert envelope.payload["actor"] == "a"
    assert envelope.headers["source"] == "session-buddy"
    assert envelope.headers["timestamp"] == "2023-11-14T22:13:20+00:00"
    assert envelope.headers["timestamp_source"] == "stream_id"


# ---------------------------------------------------------------------------
# Subscriber loop helpers (mocked redis)
# ---------------------------------------------------------------------------


def _make_envelope_dict(
    source: str, topic: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """Return a Redis-stream message dict with a canonical envelope JSON."""
    return {"envelope": _canonical_envelope_json(topic, payload, source)}


def _make_redis_mock(
    *,
    read_response: list[tuple[Any, list[tuple[Any, dict[str, Any]]]]] | None = None,
    read_side_effect: Any = None,
    xgroup_create_side_effect: Any = None,
) -> MagicMock:
    """Construct an AsyncMock-shaped redis client."""
    client = MagicMock()
    client.xreadgroup = AsyncMock(
        return_value=read_response, side_effect=read_side_effect
    )
    client.xack = AsyncMock(return_value=1)
    client.xgroup_create = AsyncMock(
        return_value=0, side_effect=xgroup_create_side_effect
    )
    client.aclose = AsyncMock(return_value=None)
    client.close = AsyncMock(return_value=None)
    return client


def _redis_factory_for(client: MagicMock) -> Any:
    """Return a callable that produces the supplied client when invoked."""
    return lambda _url: client


async def _drain_for(
    predicate: Any, *, iterations: int = 200, sleep: float = 0.01
) -> None:
    """Yield to the loop until ``predicate()`` is true or the iteration cap is reached."""
    for _ in range(iterations):
        if predicate():
            return
        await asyncio.sleep(sleep)


async def _run_until(
    predicate: Any, *, cancel: asyncio.Event, task: asyncio.Task[Any]
) -> None:
    """Drain until ``predicate()`` is true, then cancel and await task."""
    await _drain_for(predicate)
    cancel.set()
    try:
        await asyncio.wait_for(task, timeout=2.0)
    except TimeoutError:
        task.cancel()
        await task


# ---------------------------------------------------------------------------
# Step 2: subscriber acknowledgement matrix
# ---------------------------------------------------------------------------


async def test_subscriber_decode_failure_does_not_append_or_ack(
    tmp_path: Path,
) -> None:
    """Malformed envelope: log + skip (no append, no ack) + continue."""
    malformed = {"envelope": b"this is not json {{{"}
    good = _make_envelope_dict(
        "mahavishnu",
        "workflow_completed",
        {"workflow_id": "wid_xyz"},
    )

    state = {"emitted_first": False}

    async def fake_xreadgroup(**_kwargs: Any) -> list[Any]:
        await asyncio.sleep(0.01)
        if not state["emitted_first"]:
            state["emitted_first"] = True
            return [
                (STREAM_NAME.encode("utf-8"), [(b"1-0", malformed), (b"1-1", good)])
            ]
        return []

    client = _make_redis_mock()
    client.xreadgroup = AsyncMock(side_effect=fake_xreadgroup)

    queue_path = tmp_path / "queue.json"
    received: list[EventEnvelope] = []

    async def cb(envelope: EventEnvelope) -> None:
        received.append(envelope)

    cancel = asyncio.Event()

    task = asyncio.create_task(
        subscribe_to_bodai_events(
            cb,
            redis_url="redis://localhost:6379/0",
            queue_path=queue_path,
            cancellation_token=cancel,
            xreadgroup_block_ms=10,
            stream_name=STREAM_NAME,
            client_factory=_redis_factory_for(client),
        ),
    )
    await _run_until(lambda: len(received) >= 1, cancel=cancel, task=task)

    # Only the good envelope was processed
    assert len(received) == 1
    assert received[0].topic == "workflow_completed"

    # Exactly one xack (for the good envelope only)
    assert client.xack.await_count == 1
    # Queue file contains only the good envelope
    contents = json.loads(queue_path.read_text(encoding="utf-8"))
    assert len(contents) == 1
    assert contents[0]["topic"] == "workflow_completed"


async def test_subscriber_callback_timeout_does_not_append_or_ack(
    tmp_path: Path,
) -> None:
    """Per-event timeout: do not append, do not ack (allow retry)."""
    slow_envelope = _make_envelope_dict(
        "mahavishnu",
        "workflow_completed",
        {"workflow_id": "wid_slow"},
    )

    state = {"emitted_first": False}

    async def fake_xreadgroup(**_kwargs: Any) -> list[Any]:
        await asyncio.sleep(0.01)
        if not state["emitted_first"]:
            state["emitted_first"] = True
            return [(STREAM_NAME.encode("utf-8"), [(b"1-0", slow_envelope)])]
        return []

    client = _make_redis_mock()
    client.xreadgroup = AsyncMock(side_effect=fake_xreadgroup)

    queue_path = tmp_path / "queue.json"
    received: list[EventEnvelope] = []

    async def slow_cb(envelope: EventEnvelope) -> None:
        received.append(envelope)
        await asyncio.sleep(5.0)

    cancel = asyncio.Event()

    task = asyncio.create_task(
        subscribe_to_bodai_events(
            slow_cb,
            redis_url="redis://localhost:6379/0",
            queue_path=queue_path,
            per_event_timeout_seconds=0.05,
            cancellation_token=cancel,
            xreadgroup_block_ms=10,
            stream_name=STREAM_NAME,
            client_factory=_redis_factory_for(client),
        ),
    )
    # Let the timeout fire
    await asyncio.sleep(0.2)
    cancel.set()
    try:
        await asyncio.wait_for(task, timeout=2.0)
    except TimeoutError:
        task.cancel()
        await task

    assert len(received) == 1
    # Timed-out envelope is NOT acked
    assert client.xack.await_count == 0
    # Queue file is empty for the timed-out envelope
    if queue_path.exists():
        contents = json.loads(queue_path.read_text(encoding="utf-8"))
        assert contents == []


async def test_subscriber_callback_cancelled_error_propagates(
    tmp_path: Path,
) -> None:
    """``asyncio.CancelledError`` inside the callback propagates and stops the loop."""
    cancel_event = {"fired": False}
    good = _make_envelope_dict(
        "mahavishnu", "workflow_completed", {"workflow_id": "wid"}
    )

    async def fake_xreadgroup(**_kwargs: Any) -> list[Any]:
        await asyncio.sleep(0.01)
        if not cancel_event["fired"]:
            cancel_event["fired"] = True
            return [(STREAM_NAME.encode("utf-8"), [(b"1-0", good)])]
        return []

    client = _make_redis_mock()
    client.xreadgroup = AsyncMock(side_effect=fake_xreadgroup)

    queue_path = tmp_path / "queue.json"

    async def cancelling_cb(envelope: EventEnvelope) -> None:
        raise asyncio.CancelledError()

    cancel = asyncio.Event()

    task = asyncio.create_task(
        subscribe_to_bodai_events(
            cancelling_cb,
            redis_url="redis://localhost:6379/0",
            queue_path=queue_path,
            cancellation_token=cancel,
            xreadgroup_block_ms=10,
            stream_name=STREAM_NAME,
            client_factory=_redis_factory_for(client),
        ),
    )
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2.0)

    # Loop exited via cancellation, client closed cleanly
    assert (client.aclose.await_count + client.close.await_count) >= 1


async def test_subscriber_callback_exception_appends_and_acks(
    tmp_path: Path,
) -> None:
    """Callback raises Exception: log + proceed to append + ack."""
    envelope = _make_envelope_dict(
        "mahavishnu",
        "workflow_completed",
        {"workflow_id": "wid_err"},
    )

    state = {"emitted_first": False}

    async def fake_xreadgroup(**_kwargs: Any) -> list[Any]:
        await asyncio.sleep(0.01)
        if not state["emitted_first"]:
            state["emitted_first"] = True
            return [(STREAM_NAME.encode("utf-8"), [(b"1-0", envelope)])]
        return []

    client = _make_redis_mock()
    client.xreadgroup = AsyncMock(side_effect=fake_xreadgroup)

    queue_path = tmp_path / "queue.json"

    async def bad_cb(_envelope: EventEnvelope) -> None:
        raise RuntimeError("intentional callback failure")

    cancel = asyncio.Event()

    task = asyncio.create_task(
        subscribe_to_bodai_events(
            bad_cb,
            redis_url="redis://localhost:6379/0",
            queue_path=queue_path,
            cancellation_token=cancel,
            xreadgroup_block_ms=10,
            stream_name=STREAM_NAME,
            client_factory=_redis_factory_for(client),
        ),
    )
    await _drain_for(lambda: client.xack.await_count >= 1)
    cancel.set()
    try:
        await asyncio.wait_for(task, timeout=2.0)
    except TimeoutError:
        task.cancel()
        await task

    # Even though callback raised, the envelope was appended + acked
    assert client.xack.await_count == 1
    contents = json.loads(queue_path.read_text(encoding="utf-8"))
    assert len(contents) == 1
    assert contents[0]["topic"] == "workflow_completed"


async def test_subscriber_queue_append_failure_still_acks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When ``append_to_queue`` raises, the message is still acked."""
    envelope = _make_envelope_dict(
        "mahavishnu",
        "workflow_completed",
        {"workflow_id": "wid_qfail"},
    )

    state = {"emitted_first": False}

    async def fake_xreadgroup(**_kwargs: Any) -> list[Any]:
        await asyncio.sleep(0.01)
        if not state["emitted_first"]:
            state["emitted_first"] = True
            return [(STREAM_NAME.encode("utf-8"), [(b"1-0", envelope)])]
        return []

    client = _make_redis_mock()
    client.xreadgroup = AsyncMock(side_effect=fake_xreadgroup)

    queue_path = tmp_path / "queue.json"

    async def cb(envelope: EventEnvelope) -> None:
        return None

    cancel = asyncio.Event()

    def _explode(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("intentional queue append failure")

    monkeypatch.setattr(
        "mahavishnu.core.events.bodai_subscriber.append_to_queue",
        _explode,
    )

    task = asyncio.create_task(
        subscribe_to_bodai_events(
            cb,
            redis_url="redis://localhost:6379/0",
            queue_path=queue_path,
            cancellation_token=cancel,
            xreadgroup_block_ms=10,
            stream_name=STREAM_NAME,
            client_factory=_redis_factory_for(client),
        ),
    )
    await _drain_for(lambda: client.xack.await_count >= 1)
    cancel.set()
    try:
        await asyncio.wait_for(task, timeout=2.0)
    except TimeoutError:
        task.cancel()
        await task

    # Message was acked despite append failure
    assert client.xack.await_count == 1


async def test_subscriber_redis_read_failure_backs_off_and_retries(
    tmp_path: Path,
) -> None:
    """xreadgroup raises → loop backs off, retries, processes the next batch."""
    good = _make_envelope_dict(
        "mahavishnu",
        "workflow_completed",
        {"workflow_id": "wid_recovery"},
    )

    state = {"calls": 0}

    async def fake_xreadgroup(**_kwargs: Any) -> list[Any]:
        await asyncio.sleep(0.01)
        state["calls"] += 1
        if state["calls"] == 1:
            raise ConnectionError("redis connection lost")
        if state["calls"] == 2:
            return [(STREAM_NAME.encode("utf-8"), [(b"1-0", good)])]
        return []

    client = _make_redis_mock()
    client.xreadgroup = AsyncMock(side_effect=fake_xreadgroup)

    queue_path = tmp_path / "queue.json"
    received: list[EventEnvelope] = []

    async def cb(envelope: EventEnvelope) -> None:
        received.append(envelope)

    cancel = asyncio.Event()

    task = asyncio.create_task(
        subscribe_to_bodai_events(
            cb,
            redis_url="redis://localhost:6379/0",
            queue_path=queue_path,
            cancellation_token=cancel,
            xreadgroup_block_ms=10,
            stream_name=STREAM_NAME,
            client_factory=_redis_factory_for(client),
        ),
    )
    await _run_until(lambda: len(received) >= 1, cancel=cancel, task=task)

    assert len(received) == 1
    assert received[0].topic == "workflow_completed"
    assert client.xreadgroup.await_count >= 2


async def test_subscriber_cancellation_token_stops_cleanly(
    tmp_path: Path,
) -> None:
    """Cancellation token set before any messages → loop exits + client closed."""
    client = _make_redis_mock()
    client.xreadgroup = AsyncMock(return_value=[])

    queue_path = tmp_path / "queue.json"
    received: list[EventEnvelope] = []

    async def cb(envelope: EventEnvelope) -> None:
        received.append(envelope)

    cancel = asyncio.Event()
    cancel.set()  # pre-set; loop must exit on first iteration check

    await subscribe_to_bodai_events(
        cb,
        redis_url="redis://localhost:6379/0",
        queue_path=queue_path,
        cancellation_token=cancel,
        xreadgroup_block_ms=10,
        stream_name=STREAM_NAME,
        client_factory=_redis_factory_for(client),
    )

    assert received == []
    # Client closed cleanly via the finally branch
    assert (client.aclose.await_count + client.close.await_count) >= 1


async def test_subscriber_all_exit_paths_close_client(
    tmp_path: Path,
) -> None:
    """Every exit path (normal, cancel, exception) closes the redis client."""
    envelope = _make_envelope_dict(
        "mahavishnu",
        "workflow_completed",
        {"workflow_id": "wid"},
    )

    state = {"emitted_first": False}

    async def fake_xreadgroup(**_kwargs: Any) -> list[Any]:
        await asyncio.sleep(0.01)
        if not state["emitted_first"]:
            state["emitted_first"] = True
            return [(STREAM_NAME.encode("utf-8"), [(b"1-0", envelope)])]
        return []

    client = _make_redis_mock()
    client.xreadgroup = AsyncMock(side_effect=fake_xreadgroup)

    queue_path = tmp_path / "queue.json"

    async def cb(envelope: EventEnvelope) -> None:
        return None

    cancel = asyncio.Event()

    task = asyncio.create_task(
        subscribe_to_bodai_events(
            cb,
            redis_url="redis://localhost:6379/0",
            queue_path=queue_path,
            cancellation_token=cancel,
            xreadgroup_block_ms=10,
            stream_name=STREAM_NAME,
            client_factory=_redis_factory_for(client),
        ),
    )
    await _drain_for(lambda: client.xack.await_count >= 1)
    cancel.set()
    try:
        await asyncio.wait_for(task, timeout=2.0)
    except TimeoutError:
        task.cancel()
        await task

    # Client was closed in the finally block
    assert (client.aclose.await_count + client.close.await_count) >= 1


async def test_subscribe_creates_consumer_group_idempotently() -> None:
    """``xgroup_create`` BUSYGROUP branch is hit; only one await occurs."""
    busygroup_error = ResponseError("BUSYGROUP Consumer Group name already exists")
    client = _make_redis_mock()
    client.xgroup_create = AsyncMock(side_effect=[busygroup_error, None])
    client.xreadgroup = AsyncMock(return_value=[])

    queue_path = Path("/tmp/test-subscribe-idempotent.json")
    received: list[EventEnvelope] = []

    async def cb(envelope: EventEnvelope) -> None:
        received.append(envelope)

    cancel = asyncio.Event()
    cancel.set()

    with patch("mahavishnu.core.events.bodai_subscriber._logger.debug") as debug_mock:
        await subscribe_to_bodai_events(
            cb,
            redis_url="redis://localhost:6379/0",
            queue_path=queue_path,
            cancellation_token=cancel,
            xreadgroup_block_ms=10,
            stream_name=STREAM_NAME,
            client_factory=_redis_factory_for(client),
        )

    # Exactly one xgroup_create attempt; the BUSYGROUP debug branch was logged
    assert client.xgroup_create.await_count == 1
    debug_calls = [call.args[0] for call in debug_mock.call_args_list if call.args]
    assert any("consumer group already exists" in str(arg) for arg in debug_calls)
    # No callbacks fired
    assert received == []
    # Client closed cleanly
    assert (client.aclose.await_count + client.close.await_count) >= 1


async def test_subscribe_consumes_and_appends(tmp_path: Path) -> None:
    """Three envelopes arrive via xreadgroup; verify all 3 appended + acked."""
    envelope1 = _make_envelope_dict(
        "mahavishnu",
        "workflow_completed",
        {"workflow_id": "wid_abc"},
    )
    envelope2 = _make_envelope_dict(
        "akosha",
        "aggregation_completed",
        {"suite": "quality"},
    )
    envelope3 = _make_envelope_dict(
        "crackerjack",
        "test_run_completed",
        {"passed": 42, "failed": 0},
    )

    first_batch = [
        (
            STREAM_NAME.encode("utf-8"),
            [
                (b"1-0", envelope1),
                (b"1-1", envelope2),
                (b"1-2", envelope3),
            ],
        )
    ]

    remaining = {"emitted_first": False}

    async def fake_xreadgroup(**_kwargs: Any) -> list[Any]:
        await asyncio.sleep(0.01)
        if not remaining["emitted_first"]:
            remaining["emitted_first"] = True
            return first_batch
        return []

    client = _make_redis_mock()
    client.xreadgroup = AsyncMock(side_effect=fake_xreadgroup)

    queue_path = tmp_path / "queue.json"
    received: list[EventEnvelope] = []

    async def cb(envelope: EventEnvelope) -> None:
        received.append(envelope)

    cancel = asyncio.Event()

    task = asyncio.create_task(
        subscribe_to_bodai_events(
            cb,
            redis_url="redis://localhost:6379/0",
            queue_path=queue_path,
            cancellation_token=cancel,
            xreadgroup_block_ms=10,
            stream_name=STREAM_NAME,
            client_factory=_redis_factory_for(client),
        ),
    )
    await _run_until(lambda: len(received) >= 3, cancel=cancel, task=task)

    assert len(received) == 3
    assert [e.topic for e in received] == [
        "workflow_completed",
        "aggregation_completed",
        "test_run_completed",
    ]

    # All three messages were acked exactly once
    assert client.xack.await_count == 3

    # Queue file contains three entries
    queue_contents = json.loads(queue_path.read_text(encoding="utf-8"))
    assert len(queue_contents) == 3
    assert queue_contents[0]["topic"] == "workflow_completed"
    assert queue_contents[2]["headers"]["source"] == "crackerjack"


# ---------------------------------------------------------------------------
# Internal helpers — envelope conversion
# ---------------------------------------------------------------------------


def test_envelope_to_dict_round_trip() -> None:
    envelope = EventEnvelope(
        topic="workflow_completed",
        payload={"workflow_id": "wid_abc"},
        headers={"source": "mahavishnu"},
    )
    result = _envelope_to_dict(envelope)
    assert result["topic"] == "workflow_completed"
    assert result["payload"] == {"workflow_id": "wid_abc"}
    assert result["headers"] == {"source": "mahavishnu"}
    assert "received_at" in result


def test_create_oneiric_envelope_helper_in_canonical_path() -> None:
    """Sanity check: ``create_oneiric_envelope`` produces required headers."""
    envelope = create_oneiric_envelope(
        topic="sanity_check",
        payload={"k": "v"},
        source="mahavishnu",
    )
    for key in ("event_id", "source", "version", "timestamp"):
        assert key in envelope.headers
    assert envelope.headers["source"] == "mahavishnu"
    assert envelope.topic == "sanity_check"


# ---------------------------------------------------------------------------
# Phase 12a Task 5 — read_bodai_events_since (one-shot XREAD)
# ---------------------------------------------------------------------------


def _make_xread_mock_client(
    xread_response: Any,
    *,
    xread_side_effect: Any = None,
) -> MagicMock:
    """Construct an AsyncMock-shaped redis client for one-shot reads.

    Mirrors :func:`_make_redis_mock` but stubs ``xread`` instead of
    ``xreadgroup`` and omits xack/xgroup_create (the one-shot reader
    has no consumer-group semantics).
    """
    client = MagicMock()
    client.xread = AsyncMock(return_value=xread_response, side_effect=xread_side_effect)
    client.aclose = AsyncMock(return_value=None)
    client.close = AsyncMock(return_value=None)
    return client


def test_read_bodai_events_since_returns_empty_when_no_messages() -> None:
    """When XREAD returns no entries, the function returns an empty list."""
    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_since

    client = _make_xread_mock_client(xread_response=[])
    result = asyncio.run(
        read_bodai_events_since(
            redis_url="redis://localhost:6379/0",
            client_factory=lambda _url: client,
        )
    )
    assert result == []
    client.aclose.assert_awaited_once()


def test_read_bodai_events_since_returns_envelope_dicts_with_message_ids() -> None:
    """XREAD returning two entries yields two (message_id, envelope_dict) tuples."""
    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_since

    canonical_envelope = {
        "topic": "workflow_completed",
        "payload": {"workflow_id": "wid_xyz"},
        "headers": {
            "source": "mahavishnu",
            "event_id": "evt_001",
            "version": "1.0.0",
            "timestamp": "2026-01-15T10:00:00+00:00",
        },
    }
    raw_response = [
        [
            b"bodai:events",
            [
                (
                    b"1737120000000-0",
                    {b"envelope": json.dumps(canonical_envelope).encode("utf-8")},
                ),
                (
                    b"1737120000001-0",
                    {b"envelope": json.dumps(canonical_envelope).encode("utf-8")},
                ),
            ],
        ],
    ]
    client = _make_xread_mock_client(xread_response=raw_response)
    result = asyncio.run(
        read_bodai_events_since(
            redis_url="redis://localhost:6379/0",
            client_factory=lambda _url: client,
        )
    )
    assert len(result) == 2
    assert result[0][0] == "1737120000000-0"
    assert result[1][0] == "1737120000001-0"
    for _msg_id, envelope_dict in result:
        assert envelope_dict["topic"] == "workflow_completed"
        assert envelope_dict["payload"] == {"workflow_id": "wid_xyz"}
        assert envelope_dict["headers"]["source"] == "mahavishnu"
    client.aclose.assert_awaited_once()


def test_read_bodai_events_since_passes_last_id_to_xread() -> None:
    """The ``last_id`` argument is forwarded to XREAD as the stream start position."""
    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_since

    client = _make_xread_mock_client(xread_response=[])
    asyncio.run(
        read_bodai_events_since(
            last_id="1737120000000-0",
            redis_url="redis://localhost:6379/0",
            client_factory=lambda _url: client,
        )
    )
    client.xread.assert_awaited_once()
    kwargs = client.xread.await_args.kwargs
    assert kwargs["streams"] == {"bodai:events": "1737120000000-0"}
    assert kwargs["count"] == 100
    assert kwargs["block"] == 0


def test_read_bodai_events_since_defaults_to_stream_start_when_no_last_id() -> None:
    """When ``last_id`` is None, XREAD starts from stream id ``"0"``."""
    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_since

    client = _make_xread_mock_client(xread_response=[])
    asyncio.run(
        read_bodai_events_since(
            redis_url="redis://localhost:6379/0",
            client_factory=lambda _url: client,
        )
    )
    kwargs = client.xread.await_args.kwargs
    assert kwargs["streams"] == {"bodai:events": "0"}


def _make_xrevrange_mock_client(xrevrange_response: Any) -> MagicMock:
    """Construct an AsyncMock-shaped redis client for a reverse read."""
    client = MagicMock()
    client.xrevrange = AsyncMock(return_value=xrevrange_response)
    client.aclose = AsyncMock(return_value=None)
    client.close = AsyncMock(return_value=None)
    return client


def test_read_bodai_events_since_newest_uses_xrevrange() -> None:
    """``newest=True`` reads the newest window with XREVRANGE.

    The stream is never trimmed, so the forward read returns the oldest
    entries in it. XREVRANGE is the other end of the stream.
    """
    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_since

    client = _make_xrevrange_mock_client(xrevrange_response=[])
    asyncio.run(
        read_bodai_events_since(
            redis_url="redis://localhost:6379/0",
            client_factory=lambda _url: client,
            newest=True,
            count=25,
        )
    )

    client.xrevrange.assert_awaited_once()
    kwargs = client.xrevrange.await_args.kwargs
    assert kwargs["name"] == "bodai:events"
    assert kwargs["max"] == "+"
    assert kwargs["min"] == "-"
    assert kwargs["count"] == 25
    client.xread.assert_not_called()


def test_read_bodai_events_since_newest_returns_ascending_order() -> None:
    """XREVRANGE returns descending ids; the reader reverses them.

    The forward read returns entries in arrival order, and a caller that
    reads the newest window must not have to know that the newest read
    arrives backwards.
    """
    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_since

    def _entry(message_id: bytes, topic: bytes) -> tuple[bytes, dict[bytes, bytes]]:
        return (message_id, {b"topic": topic, b"payload": b"{}", b"headers": b"{}"})

    client = _make_xrevrange_mock_client(
        xrevrange_response=[
            _entry(b"3-0", b"third"),
            _entry(b"2-0", b"second"),
            _entry(b"1-0", b"first"),
        ]
    )
    result = asyncio.run(
        read_bodai_events_since(
            redis_url="redis://localhost:6379/0",
            client_factory=lambda _url: client,
            newest=True,
        )
    )

    assert [message_id for message_id, _envelope in result] == ["1-0", "2-0", "3-0"]


def test_read_bodai_events_since_raises_when_redis_unavailable() -> None:
    """When ``redis.asyncio`` is missing and no ``client_factory`` is supplied,
    the function raises RuntimeError so the Claude hook contract can
    catch it and exit 0 (fire-and-forget per spec §4.13.3).
    """
    from unittest.mock import patch

    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_since

    # Patch _create_redis_client to simulate "redis.asyncio not installed":
    # it returns None when client_factory is None and the import fails.
    # We invoke with client_factory=None so the function tries to import.
    with patch(
        "mahavishnu.core.events.bodai_subscriber._create_redis_client",
        return_value=None,
    ):
        with pytest.raises(RuntimeError, match="redis.asyncio is unavailable"):
            asyncio.run(
                read_bodai_events_since(
                    redis_url="redis://localhost:6379/0",
                    client_factory=None,
                )
            )


def test_read_bodai_events_since_decodes_envelopes_via_canonical_path() -> None:
    """A canonical ``envelope=<JSON>`` field is decoded into the Oneiric shape."""
    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_since

    envelope_blob = {
        "topic": "test_run_completed",
        "payload": {"tests_passed": 42},
        "headers": {
            "source": "crackerjack",
            "event_id": "evt_xyz",
            "version": "1.0.0",
            "timestamp": "2026-01-15T10:00:00+00:00",
        },
    }
    raw_response = [
        [
            b"bodai:events",
            [
                (
                    b"1737120000000-0",
                    {b"envelope": json.dumps(envelope_blob).encode("utf-8")},
                )
            ],
        ],
    ]
    client = _make_xread_mock_client(xread_response=raw_response)
    result = asyncio.run(
        read_bodai_events_since(
            redis_url="redis://localhost:6379/0",
            client_factory=lambda _url: client,
        )
    )
    assert len(result) == 1
    _msg_id, envelope_dict = result[0]
    assert envelope_dict["topic"] == "test_run_completed"
    assert envelope_dict["payload"] == {"tests_passed": 42}
    assert envelope_dict["headers"]["source"] == "crackerjack"


def test_read_bodai_events_since_skips_malformed_entries() -> None:
    """A single malformed entry must NOT poison the whole read.

    Regression: Phase 12a Task 5 introduced the one-shot reader
    (replacing the daemon) and dropped the per-entry ``try/except`` that
    the legacy daemon used. A single bad envelope (e.g. one published
    by a misbehaving producer before the canonical wire format was
    enforced) used to fail the entire ``read_bodai_events_since`` call
    and surface 0 envelopes — masking every other recent event from
    /bodai-status. This test pins the resilience: one bad entry +
    two good ones → 2 good results returned.
    """
    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_since

    good_envelope = {
        "topic": "workflow_completed",
        "payload": {"workflow_id": "wid_good"},
        "headers": {
            "source": "mahavishnu",
            "event_id": "evt_good",
            "version": "1.0.0",
            "timestamp": "2026-01-15T10:00:00+00:00",
        },
    }
    # Malformed: payload is a string instead of an object — fails the
    # `_validate_oneiric_envelope` ``payload must be dict`` check.
    bad_envelope = {
        "topic": "bad_event",
        "payload": "not a dict",
        "headers": {
            "source": "unknown",
            "event_id": "evt_bad",
            "version": "1.0.0",
            "timestamp": "2026-01-15T10:00:00+00:00",
        },
    }
    raw_response = [
        [
            b"bodai:events",
            [
                # Good entry first — must surface.
                (
                    b"1737120000000-0",
                    {b"envelope": json.dumps(good_envelope).encode("utf-8")},
                ),
                # Bad entry second — must be skipped (logged WARNING).
                (
                    b"1737120000001-0",
                    {b"envelope": json.dumps(bad_envelope).encode("utf-8")},
                ),
                # Good entry third — must surface.
                (
                    b"1737120000002-0",
                    {b"envelope": json.dumps(good_envelope).encode("utf-8")},
                ),
            ],
        ],
    ]
    client = _make_xread_mock_client(xread_response=raw_response)
    result = asyncio.run(
        read_bodai_events_since(
            redis_url="redis://localhost:6379/0",
            client_factory=lambda _url: client,
        )
    )
    # Two good entries surface; the bad one is skipped.
    assert len(result) == 2
    assert result[0][0] == "1737120000000-0"
    assert result[1][0] == "1737120000002-0"
    for _msg_id, envelope_dict in result:
        assert envelope_dict["topic"] == "workflow_completed"
        assert envelope_dict["payload"] == {"workflow_id": "wid_good"}


# ---------------------------------------------------------------------------
# Event-time contract (no decode-time "now")
# ---------------------------------------------------------------------------


def test_flat_event_uses_authored_header_timestamp() -> None:
    """The producer's own timestamp wins over the stream id."""
    record = {
        "channel": "task.created",
        "task_id": "t-x",
        "headers": '{"source": "session-buddy", "timestamp": "2026-11-01T08:00:00Z"}',
    }
    envelope = _decode_envelope(record, message_id="1700000000000-0")
    assert envelope.headers["timestamp"] == "2026-11-01T08:00:00+00:00"
    assert envelope.headers["timestamp_source"] == "producer"


def test_flat_event_uses_payload_timestamp_and_normalizes_the_offset() -> None:
    record = {
        "channel": "task.created",
        "timestamp": "2026-11-01T09:00:00+02:00",
        "headers": "{}",
    }
    envelope = _decode_envelope(record, message_id="1700000000000-0")
    assert envelope.headers["timestamp"] == "2026-11-01T07:00:00+00:00"
    assert envelope.headers["timestamp_source"] == "producer"


def test_flat_event_uses_started_at_when_that_is_the_authored_time() -> None:
    record = {
        "channel": "task.created",
        "started_at": "2026-11-01T06:30:00Z",
        "headers": "{}",
    }
    envelope = _decode_envelope(record, message_id="1700000000000-0")
    assert envelope.headers["timestamp"] == "2026-11-01T06:30:00+00:00"


def test_old_flat_event_keeps_its_stream_time_not_decode_now() -> None:
    """An old flat-field event is stamped at its append time, never "now"."""
    record = {"channel": "task.created", "headers": '{"source": "session-buddy"}'}
    envelope = _decode_envelope(record, message_id="1700000000000-0")
    assert envelope.headers["timestamp"] == "2023-11-14T22:13:20+00:00"
    assert envelope.headers["timestamp_source"] == "stream_id"


def test_flat_event_with_naive_authored_time_falls_back_to_stream_time() -> None:
    """A naive timestamp is unusable: reject it and estimate from the stream id."""
    record = {
        "channel": "task.created",
        "timestamp": "2026-11-01T08:00:00",
        "headers": "{}",
    }
    envelope = _decode_envelope(record, message_id="1700000000000-0")
    assert envelope.headers["timestamp"] == "2023-11-14T22:13:20+00:00"
    assert envelope.headers["timestamp_source"] == "stream_id"


def test_flat_event_with_unusable_authored_time_falls_back_to_stream_time() -> None:
    record = {
        "channel": "task.created",
        "timestamp": "yesterday-ish",
        "headers": "{}",
    }
    envelope = _decode_envelope(record, message_id="1700000000000-0")
    assert envelope.headers["timestamp_source"] == "stream_id"


def test_flat_event_with_unknown_time_and_no_stream_id_is_rejected() -> None:
    """Never fabricate "now": a record with no time source is undecodable."""
    record = {"channel": "task.created", "headers": "{}"}
    with pytest.raises(EventEnvelopeConversionError):
        _decode_envelope(record)


def test_flat_event_with_malformed_stream_id_is_rejected() -> None:
    record = {"channel": "task.created", "headers": "{}"}
    with pytest.raises(EventEnvelopeConversionError):
        _decode_envelope(record, message_id="not-a-stream-id")


def test_parse_event_timestamp_normalizes_offsets_and_rejects_naive() -> None:
    from mahavishnu.core.events.canonical import parse_event_timestamp

    plus_two = parse_event_timestamp("2026-11-01T09:00:00+02:00")
    zulu = parse_event_timestamp("2026-11-01T07:00:00Z")
    assert plus_two == zulu == datetime(2026, 11, 1, 7, 0, tzinfo=UTC)
    assert parse_event_timestamp("2026-11-01T07:00:00") is None
    assert parse_event_timestamp("garbage") is None
    assert parse_event_timestamp(None) is None
    assert parse_event_timestamp(12345) is None


def test_mixed_offset_timestamps_sort_without_crashing() -> None:
    """Normalizing to UTC-aware is what lets mixed-offset times be ordered."""
    from mahavishnu.core.events.canonical import parse_event_timestamp

    earlier = parse_event_timestamp("2026-11-01T09:00:00+02:00")
    later = parse_event_timestamp("2026-11-01T06:30:00Z")
    assert earlier is not None and later is not None
    assert sorted([earlier, later]) == [later, earlier]


# ---------------------------------------------------------------------------
# Bounded paged reverse reader
# ---------------------------------------------------------------------------


def _stream_id_key(value: str) -> tuple[int, int]:
    prefix, _, sequence = value.partition("-")
    return int(prefix), int(sequence or 0)


class _PagedReverseClient:
    """A fake Redis client serving descending XREVRANGE pages with a cursor."""

    def __init__(self, entries: list[tuple[bytes, dict[bytes, bytes]]]) -> None:
        self._entries = sorted(
            entries,
            key=lambda item: _stream_id_key(item[0].decode()),
            reverse=True,
        )
        self.calls: list[dict[str, Any]] = []
        self.aclose = AsyncMock(return_value=None)
        self.close = AsyncMock(return_value=None)
        self.closed = False

    async def xrevrange(
        self, *, name: str, max: str, min: str, count: int
    ) -> list[tuple[bytes, dict[bytes, bytes]]]:
        self.calls.append({"name": name, "max": max, "min": min, "count": count})
        pool = self._entries
        if max != "+":
            assert max.startswith("("), "the reverse cursor must be exclusive"
            boundary = _stream_id_key(max[1:])
            pool = [
                entry for entry in pool if _stream_id_key(entry[0].decode()) < boundary
            ]
        return pool[:count]


def _flat_entry(
    millis: int,
    *,
    channel: str = "task.created",
    source: str = "session-buddy",
    timestamp: str | None = None,
    seq: int = 0,
    headers_raw: str | None = None,
) -> tuple[bytes, dict[bytes, bytes]]:
    headers = {"source": source}
    if timestamp is not None:
        headers["timestamp"] = timestamp
    fields: dict[bytes, bytes] = {
        b"channel": channel.encode(),
        b"headers": (
            headers_raw.encode()
            if headers_raw is not None
            else json.dumps(headers).encode()
        ),
    }
    return (f"{millis}-{seq}".encode(), fields)


def _run_reverse(**kwargs: Any) -> Any:
    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_reverse

    return asyncio.run(
        read_bodai_events_reverse(redis_url="redis://localhost:6379/0", **kwargs)
    )


def test_reverse_reader_pages_until_count_with_exclusive_cursor() -> None:
    entries = [_flat_entry(millis) for millis in range(1000, 1005)]
    client = _PagedReverseClient(entries)
    factory_calls: list[str] = []

    def factory(url: str) -> _PagedReverseClient:
        factory_calls.append(url)
        return client

    result = _run_reverse(count=5, page_size=2, client_factory=factory)

    assert [message_id for message_id, _ in result.entries] == [
        "1000-0",
        "1001-0",
        "1002-0",
        "1003-0",
        "1004-0",
    ]
    assert result.scanned == 5
    assert result.pages == 3
    assert result.truncated is False
    assert [call["max"] for call in client.calls] == ["+", "(1003-0", "(1001-0"]
    assert len(factory_calls) == 1, "one Redis client must serve the whole scan"
    client.aclose.assert_awaited_once()


def test_reverse_reader_before_id_cursor_is_exclusive() -> None:
    entries = [_flat_entry(millis) for millis in range(1000, 1006)]
    client = _PagedReverseClient(entries)

    result = _run_reverse(
        count=10, before_id="1005-0", client_factory=lambda _u: client
    )

    assert [message_id for message_id, _ in result.entries] == [
        "1000-0",
        "1001-0",
        "1002-0",
        "1003-0",
        "1004-0",
    ]
    assert client.calls[0]["max"] == "(1005-0"
    assert result.truncated is False


def test_reverse_reader_stops_when_count_is_met_without_truncating() -> None:
    entries = [_flat_entry(millis) for millis in range(1000, 1010)]
    client = _PagedReverseClient(entries)

    result = _run_reverse(count=2, page_size=5, client_factory=lambda _u: client)

    assert [message_id for message_id, _ in result.entries] == ["1008-0", "1009-0"]
    assert result.scanned == 2
    assert result.truncated is False


def test_reverse_reader_returns_empty_when_stream_is_empty() -> None:
    client = _PagedReverseClient([])

    result = _run_reverse(count=10, client_factory=lambda _u: client)

    assert result.entries == []
    assert result.scanned == 0
    assert result.pages == 1
    assert result.truncated is False


def test_reverse_reader_rejects_count_below_one() -> None:
    with pytest.raises(ValueError, match="count"):
        _run_reverse(count=0, client_factory=lambda _u: _PagedReverseClient([]))


def test_reverse_reader_skips_excluded_topics_before_decoding() -> None:
    """Hook entries are excluded on the raw channel, never decoded."""
    entries = [
        # Malformed headers: decoding this record would raise. Excluded
        # pre-decode, it must not be touched.
        _flat_entry(1000, channel="bodai.hooks.post_tool_use", headers_raw="{"),
        _flat_entry(1001, channel="bodai.hooks.post_tool_use", headers_raw="{"),
        _flat_entry(1002, channel="akosha.pattern.detected"),
    ]
    client = _PagedReverseClient(entries)

    result = _run_reverse(
        count=5,
        exclude_topic_prefixes=("bodai.hooks.", "session_buddy.publisher.heartbeat"),
        client_factory=lambda _u: client,
    )

    assert [message_id for message_id, _ in result.entries] == ["1002-0"]
    assert result.scanned == 3
    assert result.truncated is False


def test_reverse_reader_hook_heavy_window_still_returns_real_events() -> None:
    entries = [
        _flat_entry(2000 + index, channel="bodai.hooks.post_tool_use")
        for index in range(500)
    ]
    entries += [
        _flat_entry(
            1000, channel="crackerjack.workflow.completed", source="crackerjack"
        ),
        _flat_entry(1001, channel="akosha.aggregation_finished", source="akosha"),
    ]
    client = _PagedReverseClient(entries)

    result = _run_reverse(
        count=2,
        page_size=200,
        exclude_topic_prefixes=("bodai.hooks.",),
        client_factory=lambda _u: client,
    )

    assert [message_id for message_id, _ in result.entries] == ["1000-0", "1001-0"]
    assert result.scanned == 502
    assert result.pages == 3
    assert result.truncated is False


def test_reverse_reader_heartbeat_heavy_window_still_returns_real_events() -> None:
    entries = [
        _flat_entry(
            3000 + index,
            channel="session_buddy.publisher.heartbeat",
            source="session-buddy",
        )
        for index in range(600)
    ]
    entries.append(_flat_entry(1500, channel="workflow.completed"))
    client = _PagedReverseClient(entries)

    result = _run_reverse(
        count=1,
        page_size=500,
        exclude_topic_prefixes=("session_buddy.publisher.heartbeat",),
        client_factory=lambda _u: client,
    )

    assert [message_id for message_id, _ in result.entries] == ["1500-0"]
    assert result.scanned == 601
    assert result.truncated is False


def test_reverse_reader_all_hook_stream_returns_empty_and_exhausted() -> None:
    entries = [
        _flat_entry(4000 + index, channel="bodai.hooks.post_tool_use")
        for index in range(600)
    ]
    client = _PagedReverseClient(entries)

    result = _run_reverse(
        count=5,
        page_size=500,
        exclude_topic_prefixes=("bodai.hooks.",),
        client_factory=lambda _u: client,
    )

    assert result.entries == []
    assert result.scanned == 600
    assert result.pages == 2
    assert result.truncated is False


def test_reverse_reader_truncates_when_page_bound_stops_it() -> None:
    entries = [_flat_entry(millis) for millis in range(1000, 1010)]
    client = _PagedReverseClient(entries)

    result = _run_reverse(
        count=10, page_size=2, max_pages=2, client_factory=lambda _u: client
    )

    assert result.scanned == 4
    assert len(result.entries) == 4
    assert result.truncated is True


def test_reverse_reader_truncates_when_envelope_bound_stops_it() -> None:
    entries = [_flat_entry(millis) for millis in range(1000, 1010)]
    client = _PagedReverseClient(entries)

    result = _run_reverse(
        count=10, page_size=5, max_envelopes=3, client_factory=lambda _u: client
    )

    assert result.scanned == 3
    assert len(result.entries) == 3
    assert result.truncated is True


def test_reverse_reader_truncates_when_the_deadline_expires() -> None:
    entries = [_flat_entry(millis) for millis in range(1000, 1010)]
    client = _PagedReverseClient(entries)
    ticks = iter([0.0, 0.0, 0.0, 10.0, 10.0, 10.0])

    result = _run_reverse(
        count=10,
        page_size=5,
        deadline_seconds=4.0,
        clock=lambda: next(ticks, 10.0),
        client_factory=lambda _u: client,
    )

    assert result.scanned == 1
    assert len(result.entries) == 1
    assert result.truncated is True


def test_reverse_reader_excludes_canonical_envelope_topics() -> None:
    """A canonical ``envelope=<JSON>`` record is peeked on its topic too."""
    hook_blob = json.dumps(
        {
            "topic": "bodai.hooks.post_tool_use",
            "payload": {"tool": "x"},
            "headers": {
                "event_id": "e-1",
                "source": "hook",
                "version": "1.0.0",
                "timestamp": "2026-11-01T08:00:00Z",
            },
        }
    )
    entries = [
        (b"2000-0", {b"envelope": hook_blob.encode()}),
        (
            b"1999-0",
            {
                b"envelope": json.dumps(
                    {
                        "topic": "workflow.completed",
                        "payload": {"workflow_id": "w-1"},
                        "headers": {
                            "event_id": "e-2",
                            "source": "mahavishnu",
                            "version": "1.0.0",
                            "timestamp": "2026-11-01T07:59:00Z",
                        },
                    }
                ).encode()
            },
        ),
    ]
    client = _PagedReverseClient(entries)

    result = _run_reverse(
        count=5,
        exclude_topic_prefixes=("bodai.hooks.",),
        client_factory=lambda _u: client,
    )

    assert [message_id for message_id, _ in result.entries] == ["1999-0"]
    assert result.scanned == 2


def test_reverse_reader_survives_undecodable_entries() -> None:
    entries = [
        (b"2001-0", {b"envelope": b"not json"}),
        _flat_entry(2000),
    ]
    client = _PagedReverseClient(entries)

    result = _run_reverse(count=5, client_factory=lambda _u: client)

    assert [message_id for message_id, _ in result.entries] == ["2000-0"]
    assert result.scanned == 2


def test_reverse_reader_raises_when_redis_is_unavailable() -> None:
    from mahavishnu.core.events.bodai_subscriber import read_bodai_events_reverse

    with patch(
        "mahavishnu.core.events.bodai_subscriber._create_redis_client",
        return_value=None,
    ):
        with pytest.raises(RuntimeError, match="redis.asyncio is unavailable"):
            asyncio.run(read_bodai_events_reverse(redis_url="redis://localhost:6379/0"))


def test_aggregate_conversion_logging_counts_instead_of_logging() -> None:
    from mahavishnu.core.events.observability import (
        aggregate_conversion_logging,
        record_wire_converted,
    )

    with aggregate_conversion_logging() as summary:
        record_wire_converted(direction="mahavishnu_to_oneiric", source="session-buddy")
        record_wire_converted(direction="mahavishnu_to_oneiric", source="session-buddy")
    assert summary.converted == 2
    assert summary.total == 2
