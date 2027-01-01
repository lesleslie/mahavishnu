"""Bodai EventBridge subscriber — Mahavishnu-side consumer of Oneiric EventBridge.

Phase 12a (2026-09) reshaped this module's primary role. The one-shot
reader (:func:`read_bodai_events_since`) is the production path used
by the Claude PostToolUse hook and ``/bodai-status`` to surface fresh
Bodai activity. The long-running daemon (:func:`subscribe_to_bodai_events`)
remains available for backward compatibility with any observer script
that wants continuous subscription + local queue-file persistence —
no production Claude hook or CLI invokes it after Task 5's cutover.

The canonical envelope is the Oneiric msgspec ``EventEnvelope``
(``oneiric.runtime.events.EventEnvelope``) — fields are ``topic``,
``payload``, and ``headers``. The headers dictionary carries
``source``, ``event_id``, ``version``, ``timestamp``, and any
component-specific metadata. This module does not modify or re-export
the canonical envelope.

Decoding priority per Redis-stream message:

1. ``envelope=<JSON>`` field → ``decode_oneiric_envelope`` (canonical).
2. Direct ``topic/payload/headers`` triplet → ``create_oneiric_envelope``
   (canonical) using ``headers["source"]`` as the producer source.
3. If canonical decoding fails AND ``MAHAVISHNU_BODAI_ACCEPT_LEGACY_WIRE``
   is enabled, decode the raw blob via the Pydantic
   ``mahavishnu.core.events.envelope.EventEnvelope.from_json`` and hand
   the Pydantic envelope to the callback unchanged.

Phase 5's ``.claude/hooks/mahavishnu-activity-stream.py`` was the
WebSocket-based transition state (Mahavishnu-only) and is also retired.
See ``docs/plans/2026-07-11-phase-6-bodai-observability.md`` and
``docs/decisions/bodai-observability-pattern.md`` for the operational
pattern this module implements.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
import json
import logging
import os
from pathlib import Path
import socket
import time
from typing import TYPE_CHECKING, Any

from mahavishnu.core.atomic import atomic_write_text
from mahavishnu.core.errors import EventEnvelopeConversionError
from mahavishnu.core.events.canonical import (
    create_oneiric_envelope,
    decode_oneiric_envelope,
    parse_event_timestamp,
)
from mahavishnu.core.events.envelope import (
    EventEnvelope as MahavishnuEventEnvelope,
)
from mahavishnu.core.events.observability import (
    aggregate_conversion_logging,
    record_legacy_decoded,
    record_wire_decode_failed,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from oneiric.runtime.events import EventEnvelope

DEFAULT_QUEUE_CAP = 100
DEFAULT_PER_EVENT_TIMEOUT_SECONDS = 30.0
DEFAULT_RECONNECT_BACKOFF_SECONDS = 2.0
DEFAULT_RECONNECT_BACKOFF_MAX_SECONDS = 30.0
DEFAULT_XREADGROUP_BLOCK_MS = 5000
DEFAULT_XREADGROUP_COUNT = 10
STREAM_NAME = "bodai:events"
SOURCE_UNKNOWN = "unknown"
#: Bounds for the paged reverse scan (the activity read). The EventBridge
#: stream is never trimmed and hook/heartbeat traffic dominates its tail, so
#: one XREVRANGE page is not enough to reach a non-hook event, and an
#: unbounded scan would hold the event loop.
DEFAULT_REVERSE_PAGE_SIZE = 500
DEFAULT_REVERSE_MAX_PAGES = 40
DEFAULT_REVERSE_MAX_ENVELOPES = 20_000
DEFAULT_REVERSE_DEADLINE_SECONDS = 4.0
#: Payload keys a flat-field producer may author as the event time.
_FLAT_TIMESTAMP_KEYS: tuple[str, ...] = ("timestamp", "started_at", "completed_at")

_logger = logging.getLogger(__name__)

#: Failures from a redis client call: redis's own error tree (response,
#: connection, timeout) plus socket/OS errors and event-loop runtime errors.
#: redis.asyncio is optional, so the redis error base is added only when the
#: package is importable.
_REDIS_CLIENT_ERRORS: tuple[type[Exception], ...] = (OSError, RuntimeError)
try:
    from redis.exceptions import RedisError
except ImportError:  # pragma: no cover - optional dependency
    pass
else:
    _REDIS_CLIENT_ERRORS = (*_REDIS_CLIENT_ERRORS, RedisError)

#: Closing is best-effort and also falls back for legacy clients: a client
#: without ``aclose`` raises AttributeError, and a non-awaitable ``aclose`` /
#: ``close`` raises TypeError.
_REDIS_CLOSE_ERRORS: tuple[type[Exception], ...] = (
    *_REDIS_CLIENT_ERRORS,
    AttributeError,
    TypeError,
)


def _accept_legacy_wire() -> bool:
    """Return True when the legacy Pydantic wire format should be accepted.

    Controlled by ``MAHAVISHNU_BODAI_ACCEPT_LEGACY_WIRE``. Default: enabled.
    """
    value = os.environ.get(
        "MAHAVISHNU_BODAI_ACCEPT_LEGACY_WIRE",
        "true",
    )
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _default_queue_path() -> Path:
    """Return the default queue-file location under ``~/.mahavishnu/``."""
    override = os.environ.get("MAHAVISHNU_BODAI_QUEUE_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".mahavishnu" / "bodai-event-queue.json"


def _resolve_queue_path(queue_path: Path | str | None) -> Path:
    """Return the effective queue path, defaulting to ``~/.mahavishnu/...``.

    Accepts both ``Path`` objects and ``str`` for caller convenience. Strings
    are converted via ``Path(...)``; ``~`` is expanded.
    """
    if queue_path is None:
        return _default_queue_path()
    if isinstance(queue_path, Path):
        return queue_path.expanduser()
    return Path(queue_path).expanduser()


def _default_consumer_name() -> str:
    """Return a stable per-host consumer name for Redis Streams."""
    try:
        return socket.gethostname()
    except OSError:
        return "mahavishnu-bodai-subscriber"


def _read_queue(path: Path) -> list[dict[str, Any]]:
    """Read the queue file atomically. Returns ``[]`` if the file is missing or unreadable."""
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError, json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return data


def _write_queue_atomic(path: Path, envelopes: list[dict[str, Any]]) -> None:
    """Write the queue file atomically via a uniquely named tmp + rename.

    Mirrors the Phase 5 hook pattern, except that the temp file gets a
    unique name: a fixed one is shared by every writer of the queue, so
    concurrent writers collide and the later renames fail with
    ``FileNotFoundError`` -- which this writer swallows, turning a
    concurrent publish into a silently lost update.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(envelopes))


def append_to_queue(
    envelope_dict: dict[str, Any],
    *,
    queue_path: Path | None = None,
    queue_cap: int = DEFAULT_QUEUE_CAP,
) -> None:
    """Append an envelope dict to the queue file, dropping oldest entries past the cap.

    Atomic write: the queue file is rewritten via tmp + rename so concurrent
    readers (e.g., the Phase 6 PostToolUse hook) never observe a partial file.
    """
    path = _resolve_queue_path(queue_path)
    envelopes = _read_queue(path)
    envelopes.append(envelope_dict)
    if len(envelopes) > queue_cap:
        envelopes = envelopes[-queue_cap:]
    _write_queue_atomic(path, envelopes)


def format_bodai_summary(envelope: EventEnvelope) -> str:
    """Return a one-line ``[source] event_type key=value`` summary.

    The summary format is what Claude Code will surface inline after a tool
    invocation. The component prefix comes from
    ``envelope.headers['source']`` (set by the EventBridge producer) and the
    event_type is ``envelope.topic``. Trailing key=value pairs come from the
    payload dict, sorted for determinism.

    Example outputs:
        ``[mahavishnu] workflow_completed workflow_id=wid_abc``
        ``[akosha] aggregation_completed suite=quality``
        ``[crackerjack] test_run_completed passed=42 failed=0``

    Missing headers or payload fields fall back to ``[unknown] unknown``;
    this function never raises so a malformed envelope cannot abort the
    subscriber loop.
    """
    headers = envelope.headers if isinstance(envelope.headers, dict) else {}
    payload = envelope.payload if isinstance(envelope.payload, dict) else {}

    source = headers.get("source") if isinstance(headers, dict) else None
    source_str = str(source) if source else SOURCE_UNKNOWN
    topic_str = str(envelope.topic) if envelope.topic else SOURCE_UNKNOWN

    parts: list[str] = [f"[{source_str}]", topic_str]
    for key in sorted(payload.keys()):
        value = payload[key]
        if isinstance(value, (bool, int, float, str)):
            parts.append(f"{key}={value}")
        elif value is None:
            parts.append(f"{key}=null")
        else:
            try:
                parts.append(f"{key}={json.dumps(value, sort_keys=True)}")
            except TypeError, ValueError:
                parts.append(f"{key}={value!s}")

    return " ".join(parts)


def _envelope_to_dict(
    envelope: EventEnvelope | MahavishnuEventEnvelope,
) -> dict[str, Any]:
    """Serialize an envelope into the queue's plain-dict shape.

    Accepts both the canonical Oneiric ``EventEnvelope`` (fields:
    ``topic`` / ``payload`` / ``headers``) and the local
    ``MahavishnuEventEnvelope`` (fields: ``event_type`` / ``payload`` /
    ``metadata``). Both envelopes share a ``payload`` field; the
    surrounding metadata keys differ and are mapped to the canonical
    ``topic`` / ``headers`` shape expected downstream.

    Branches on the runtime-importable ``MahavishnuEventEnvelope``
    first so the Oneiric ``EventEnvelope`` (only imported under
    ``TYPE_CHECKING``) doesn't need to resolve at runtime for the
    isinstance call.
    """
    if isinstance(envelope, MahavishnuEventEnvelope):
        topic = envelope.event_type
        payload = envelope.payload
        headers = envelope.metadata
    else:
        # Oneiric EventEnvelope (canonical).
        topic = envelope.topic
        payload = envelope.payload
        headers = envelope.headers
    return {
        "topic": str(topic),
        "payload": dict(payload) if isinstance(payload, dict) else {},
        "headers": dict(headers) if isinstance(headers, dict) else {},
        "received_at": asyncio.get_event_loop().time(),
    }


def _coerce_str(value: Any) -> str | None:
    """Decode bytes/bytearray to UTF-8 str; pass through str; drop everything else."""
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8")
    if isinstance(value, str):
        return value
    return None


def _coerce_json_object(value: Any) -> dict[str, Any] | None:
    """Parse JSON bytes/str into a dict; return ``None`` for any other shape."""
    raw = _coerce_str(value)
    if raw is None:
        return None
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else None


def _decode_legacy_envelope(raw: str | bytes) -> MahavishnuEventEnvelope:
    """Decode a raw envelope blob via the Pydantic legacy decoder."""
    if isinstance(raw, (bytes, bytearray)):
        text = raw.decode("utf-8")
    else:
        text = raw
    return MahavishnuEventEnvelope.from_json(text)


def _decode_canonical_field(envelope_blob: Any) -> EventEnvelope:
    """Decode a canonical ``envelope=<JSON>`` blob."""
    raw = envelope_blob
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except UnicodeError as exc:
            raise EventEnvelopeConversionError(
                direction="decode_oneiric",
                reason="non_utf8_json",
                details={"error": str(exc)},
            ) from exc
    return decode_oneiric_envelope(raw)


def _decode_direct_triplet(
    message_payload: dict[str, Any],
) -> EventEnvelope:
    """Decode a direct ``topic/payload/headers`` triplet."""
    topic = message_payload.get("topic")
    payload_obj = _coerce_json_object(message_payload.get("payload", "{}"))
    headers_obj = _coerce_json_object(message_payload.get("headers", "{}"))
    if not topic or payload_obj is None or headers_obj is None:
        raise EventEnvelopeConversionError(
            direction="decode_oneiric",
            reason="no_envelope_data",
            details={
                "has_topic": bool(topic),
                "has_payload": payload_obj is not None,
                "has_headers": headers_obj is not None,
                "keys": sorted(message_payload.keys()),
            },
        )
    source = headers_obj.get("source") or SOURCE_UNKNOWN
    return create_oneiric_envelope(
        topic=str(topic),
        payload=payload_obj,
        source=str(source),
        extra_headers={k: v for k, v in headers_obj.items() if k != "source"},
    )


def _stream_id_time(message_id: str | None) -> datetime | None:
    """The broker append time encoded in a Redis stream message id, or None.

    A stream id is ``<milliseconds>-<sequence>``: the prefix is the time the
    broker appended the entry. It is an estimate of when the event happened,
    never earlier than the producer's own clock.
    """
    if not message_id:
        return None
    prefix = str(message_id).split("-", 1)[0]
    try:
        millis = int(prefix)
    except ValueError:
        return None
    if millis <= 0:
        return None
    try:
        return datetime.fromtimestamp(millis / 1000, UTC)
    except OverflowError, OSError, ValueError:
        return None


def _authored_flat_timestamp(
    headers: dict[str, Any], payload: dict[str, Any]
) -> datetime | None:
    """The producer-supplied event time of a flat-field record, if usable."""
    for candidate in (
        headers.get("timestamp"),
        *(payload.get(key) for key in _FLAT_TIMESTAMP_KEYS),
    ):
        parsed = parse_event_timestamp(candidate)
        if parsed is not None:
            return parsed
    return None


def _decode_flat_fields(
    message_payload: dict[str, Any],
    *,
    message_id: str | None = None,
) -> EventEnvelope | None:
    """Decode the v1.1 flat-fields XADD shape into a canonical envelope.

    Session-buddy's :class:`BodaiEventsPublisher` writes flat XADD fields
    where ``channel`` is the event type and the rest of the payload sits
    at the top level (no ``envelope`` JSON wrapper, no direct
    ``topic/payload/headers`` triplet). Consumers filter on ``channel``.

    Event time is never fabricated as "now": the producer's authored
    timestamp wins, otherwise the stream id's millisecond prefix estimates
    it, and the header ``timestamp_source`` records which was used. A record
    with no authored time and no stream id is rejected rather than stamped.

    Returns ``None`` when the payload does NOT match the flat shape, so
    the caller can fall through to the canonical/legacy decode paths.
    """
    if (
        "envelope" in message_payload
        or "topic" in message_payload
        or "channel" not in message_payload
    ):
        return None
    channel = message_payload.get("channel", "unknown")
    headers_raw = message_payload.get("headers", "{}")
    headers = json.loads(headers_raw) if headers_raw else {}
    if not isinstance(headers, dict):
        headers = {}
    payload = {
        k: v for k, v in message_payload.items() if k not in {"channel", "headers"}
    }
    timestamp = _authored_flat_timestamp(headers, payload)
    timestamp_source = "producer"
    if timestamp is None:
        timestamp = _stream_id_time(message_id)
        timestamp_source = "stream_id"
    if timestamp is None:
        raise EventEnvelopeConversionError(
            direction="decode_oneiric",
            reason="missing_event_time",
            details={"channel": str(channel)},
        )
    return create_oneiric_envelope(
        topic=channel,
        payload=payload,
        source=headers.get("source", "session-buddy"),
        timestamp=timestamp,
        extra_headers={"timestamp_source": timestamp_source},
    )


def _decode_with_legacy_fallback(
    *,
    canonical_call: Any,
    fallback_blob: Any,
    canonical_failure_reason: str = "canonical_decode_failed",
) -> EventEnvelope | MahavishnuEventEnvelope:
    """Run a canonical decode; fall back to legacy Pydantic on failure."""
    try:
        return canonical_call()
    except EventEnvelopeConversionError as exc:
        details = exc.details if isinstance(exc.details, dict) else {}
        canonical_reason = str(details.get("reason") or canonical_failure_reason)
        if not _accept_legacy_wire():
            record_wire_decode_failed(
                consumer="bodai_subscriber",
                reason=canonical_reason,
            )
            raise
        try:
            record_legacy_decoded(consumer="bodai_subscriber")
            return _decode_legacy_envelope(fallback_blob)
        except (
            Exception
        ) as legacy_exc:  # background task — broad catch is the documented contract
            record_wire_decode_failed(
                consumer="bodai_subscriber",
                reason="legacy_decode_failed",
            )
            raise EventEnvelopeConversionError(
                direction="decode_legacy",
                reason="legacy_decode_failed",
                details={
                    "canonical_reason": canonical_reason,
                    "legacy_error": str(legacy_exc),
                },
            ) from legacy_exc


def _decode_envelope(
    message_payload: dict[str, Any],
    *,
    message_id: str | None = None,
) -> EventEnvelope | MahavishnuEventEnvelope:
    """Decode a Redis-stream message payload into an envelope.

    Canonical-first decoding:

    0. If the v1.1 flat-fields shape is present (``channel`` at top level
       and no ``envelope``/``topic`` fields), synthesize a canonical
       envelope via :func:`_decode_flat_fields`, using the authored
       timestamp or ``message_id``'s stream time (never decode-time now).
    1. If ``envelope=<JSON>`` field is present, call
       :func:`decode_oneiric_envelope`.
    2. Else, if a direct ``topic/payload/headers`` triplet is present, call
       :func:`create_oneiric_envelope` using ``headers["source"]`` as the
       producer source. ``event_type`` is NOT treated as ``topic``.
    3. If canonical decoding fails AND ``MAHAVISHNU_BODAI_ACCEPT_LEGACY_WIRE``
       is enabled, decode the raw ``envelope`` blob via the Pydantic legacy
       decoder. ``record_legacy_decoded`` is emitted exactly once per legacy
       decode.

    Raises:
        EventEnvelopeConversionError: when canonical decoding fails and
            legacy reads are disabled, or when both paths fail.
    """
    flat_envelope = _decode_flat_fields(message_payload, message_id=message_id)
    if flat_envelope is not None:
        return flat_envelope

    envelope_blob = message_payload.get("envelope")

    if envelope_blob is not None and envelope_blob != b"" and envelope_blob != "":
        return _decode_with_legacy_fallback(
            canonical_call=lambda: _decode_canonical_field(envelope_blob),
            fallback_blob=envelope_blob,
        )

    try:
        return _decode_direct_triplet(message_payload)
    except EventEnvelopeConversionError as exc:
        details = exc.details if isinstance(exc.details, dict) else {}
        canonical_reason = str(details.get("reason") or "direct_triplet_failed")
        record_wire_decode_failed(
            consumer="bodai_subscriber",
            reason=canonical_reason,
        )
        if not _accept_legacy_wire():
            raise
        fallback_blob = (
            envelope_blob
            if isinstance(envelope_blob, (str, bytes, bytearray))
            else json.dumps(message_payload)
        )
        try:
            record_legacy_decoded(consumer="bodai_subscriber")
            return _decode_legacy_envelope(fallback_blob)
        except (
            Exception
        ) as legacy_exc:  # background task — broad catch is the documented contract
            raise EventEnvelopeConversionError(
                direction="decode_legacy",
                reason="legacy_decode_failed",
                details={
                    "canonical_reason": canonical_reason,
                    "legacy_error": str(legacy_exc),
                },
            ) from legacy_exc


# ---------------------------------------------------------------------------
# Subscriber helpers (split for pyscn cyclomatic complexity ≤ 10)
# ---------------------------------------------------------------------------


def _create_redis_client(
    redis_url: str,
    client_factory: Callable[..., Any] | None,
) -> Any | None:
    """Return a redis client or ``None`` when redis.asyncio is unavailable.

    A ``None`` return signals the caller to idle until cancellation.
    """
    if client_factory is not None:
        return client_factory(redis_url)
    try:
        import redis.asyncio as aioredis
    except ImportError:
        _logger.warning(
            "bodai.subscriber: redis.asyncio is not installed; "
            "subscriber will idle until cancellation",
        )
        return None
    return aioredis.from_url(redis_url, decode_responses=False)


async def _idle_until_cancelled(
    cancellation_token: asyncio.Event | None,
) -> None:
    """Block until the cancellation token is set (or forever)."""
    if cancellation_token is not None:
        await cancellation_token.wait()
    else:
        await asyncio.Event().wait()


async def _ensure_consumer_group(
    client: Any,
    *,
    stream_name: str,
    consumer_group: str,
) -> None:
    """Idempotently create the consumer group; tolerate ``BUSYGROUP``."""
    try:
        await client.xgroup_create(
            name=stream_name,
            groupname=consumer_group,
            id="$",
            mkstream=True,
        )
    except _REDIS_CLIENT_ERRORS as exc:  # tolerate BUSYGROUP, warn otherwise
        if "BUSYGROUP" in str(exc):
            _logger.debug(
                "bodai.subscriber: consumer group already exists",
                extra={"stream": stream_name, "group": consumer_group},
            )
        else:
            _logger.warning(
                "bodai.subscriber: xgroup_create failed: %s",
                exc,
                extra={"stream": stream_name, "group": consumer_group},
            )


async def _read_stream_batch(
    client: Any,
    *,
    consumer_group: str,
    consumer_name: str,
    stream_name: str,
    block_ms: int,
) -> list[Any]:
    """Single XREADGROUP call against the configured stream."""
    return await client.xreadgroup(
        groupname=consumer_group,
        consumername=consumer_name,
        streams={stream_name: ">"},
        count=DEFAULT_XREADGROUP_COUNT,
        block=block_ms,
    )


async def _wait_for_retry_or_cancellation(
    cancellation_token: asyncio.Event | None,
    *,
    delay: float,
) -> bool:
    """Sleep ``delay`` seconds; return ``True`` when cancellation was observed.

    ``False`` indicates the timer elapsed (we should retry).
    """
    if cancellation_token is None:
        await asyncio.sleep(delay)
        return False
    try:
        await asyncio.wait_for(cancellation_token.wait(), timeout=delay)
    except TimeoutError:
        return False
    return True


def _normalize_stream_entry(
    entry: object,
) -> tuple[str, dict[str, Any]] | None:
    """Return ``(message_id, payload_dict)`` for a valid Redis-stream entry."""
    if not isinstance(entry, (list, tuple)) or len(entry) < 2:
        return None
    raw_id, raw_fields = entry[0], entry[1]
    if not isinstance(raw_fields, dict):
        return None
    message_id = _coerce_str(raw_id) or str(raw_id)
    payload: dict[str, Any] = {}
    for field_key, field_value in raw_fields.items():
        key_str = _coerce_str(field_key) or str(field_key)
        if isinstance(field_value, (bytes, bytearray)):
            try:
                field_value = field_value.decode("utf-8")
            except UnicodeError:
                continue
        payload[key_str] = field_value
    return message_id, payload


async def _invoke_callback(
    callback: Callable[[Any], Awaitable[None]],
    envelope: Any,
    *,
    timeout_seconds: float,
) -> bool:
    """Invoke the callback with timeout. Returns ``True`` when it ran.

    ``False`` indicates the callback timed out — caller must NOT ack.

    Exception ordering: ``CancelledError`` re-raises (terminates the loop),
    ``asyncio.TimeoutError`` returns ``False`` (allow retry), other
    ``Exception`` is logged at WARNING and returns ``True`` so the
    subscription continues with the next message.
    """
    try:
        await asyncio.wait_for(callback(envelope), timeout=timeout_seconds)
    except asyncio.CancelledError:
        raise
    except TimeoutError:
        return False
    except Exception:  # background task — broad catch is the documented contract
        _logger.exception(
            "bodai.subscriber: callback raised; proceeding to next envelope",
        )
        return True
    return True


async def _append_envelope_to_queue(
    envelope: Any,
    *,
    queue_path: Path,
    queue_cap: int,
) -> None:
    """Run the blocking filesystem write through a worker thread."""
    await asyncio.to_thread(
        append_to_queue,
        _envelope_to_dict(envelope),
        queue_path=queue_path,
        queue_cap=queue_cap,
    )


async def _acknowledge_message(
    client: Any,
    *,
    stream_name: str,
    consumer_group: str,
    message_id: str,
) -> None:
    """XACK a single message; log + swallow transport errors so the loop continues."""
    try:
        await client.xack(stream_name, consumer_group, message_id)
    except Exception:  # background task — broad catch is the documented contract
        _logger.exception(
            "bodai.subscriber: xack failed for message_id=%s",
            message_id,
        )


async def _close_redis_client(client: Any) -> None:
    """Close the redis client via ``aclose`` then ``close`` (best-effort)."""
    try:
        await client.aclose()
    except _REDIS_CLOSE_ERRORS:  # fall back to the legacy close method
        try:
            await client.close()
        except _REDIS_CLOSE_ERRORS as e:  # best-effort close — log only
            _logger.debug("Client close error: %s", e)


async def _process_stream_entry(
    client: Any,
    entry: object,
    *,
    callback: Callable[[Any], Awaitable[None]],
    queue_path: Path,
    queue_cap: int,
    per_event_timeout_seconds: float,
    stream_name: str,
    consumer_group: str,
) -> None:
    """Decode → invoke → append → ack a single Redis-stream entry."""
    normalized = _normalize_stream_entry(entry)
    if normalized is None:
        return
    message_id, payload = normalized

    try:
        envelope = _decode_envelope(payload, message_id=message_id)
    except Exception as exc:  # background task — broad catch is the documented contract
        _logger.warning(
            "bodai.subscriber: failed to decode envelope (message not acked for retry): %s",
            exc,
            exc_info=True,
            extra={"message_id": message_id},
        )
        return

    callback_ran = await _invoke_callback(
        callback,
        envelope,
        timeout_seconds=per_event_timeout_seconds,
    )
    if not callback_ran:
        _logger.warning(
            "bodai.subscriber: callback timed out after %.1fs; not acking message_id=%s",
            per_event_timeout_seconds,
            message_id,
        )
        return

    try:
        await _append_envelope_to_queue(
            envelope,
            queue_path=queue_path,
            queue_cap=queue_cap,
        )
    except Exception:  # background task — broad catch is the documented contract
        _logger.exception(
            "bodai.subscriber: failed to append envelope to queue path=%s",
            queue_path,
        )

    await _acknowledge_message(
        client,
        stream_name=stream_name,
        consumer_group=consumer_group,
        message_id=message_id,
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def _process_response(
    response: list[Any],
    *,
    client: Any,
    callback: Callable[[Any], Awaitable[None]],
    queue_path: Path,
    queue_cap: int,
    per_event_timeout_seconds: float,
    stream_name: str,
    consumer_group: str,
) -> None:
    """Decode → invoke → append → ack each entry returned by ``xreadgroup``."""
    for _stream_key, entries in response:
        if not isinstance(entries, list):
            continue
        for entry in entries:
            await _process_stream_entry(
                client,
                entry,
                callback=callback,
                queue_path=queue_path,
                queue_cap=queue_cap,
                per_event_timeout_seconds=per_event_timeout_seconds,
                stream_name=stream_name,
                consumer_group=consumer_group,
            )


async def _run_subscription_loop(
    client: Any,
    *,
    consumer_name: str,
    consumer_group: str,
    stream_name: str,
    xreadgroup_block_ms: int,
    callback: Callable[[Any], Awaitable[None]],
    queue_path: Path,
    queue_cap: int,
    per_event_timeout_seconds: float,
    cancellation_token: asyncio.Event | None,
) -> None:
    """Coordinator loop: cancel → read → retry → iterate → close.

    Owns the loop and backoff; delegates all per-message work to helpers.
    """
    backoff = DEFAULT_RECONNECT_BACKOFF_SECONDS
    while True:
        if cancellation_token is not None and cancellation_token.is_set():
            break

        try:
            response = await _read_stream_batch(
                client,
                consumer_group=consumer_group,
                consumer_name=consumer_name,
                stream_name=stream_name,
                block_ms=xreadgroup_block_ms,
            )
        except asyncio.CancelledError:
            raise
        except (
            Exception
        ) as exc:  # background task — broad catch is the documented contract
            _logger.warning(
                "bodai.subscriber: xreadgroup error: %s",
                exc,
                exc_info=True,
            )
            cancelled = await _wait_for_retry_or_cancellation(
                cancellation_token,
                delay=backoff,
            )
            if cancelled:
                break
            backoff = min(backoff * 2.0, DEFAULT_RECONNECT_BACKOFF_MAX_SECONDS)
            continue

        backoff = DEFAULT_RECONNECT_BACKOFF_SECONDS

        if not response:
            # Yield to the event loop so cancellation_token and other tasks
            # can progress when the transport returns immediately (mock or
            # idle stream). The Redis BLOCK timeout provides the natural
            # yield in production; this explicit sleep covers the
            # always-empty-response case (tests, idle streams).
            await asyncio.sleep(0)
            continue

        await _process_response(
            response,
            client=client,
            callback=callback,
            queue_path=queue_path,
            queue_cap=queue_cap,
            per_event_timeout_seconds=per_event_timeout_seconds,
            stream_name=stream_name,
            consumer_group=consumer_group,
        )


async def subscribe_to_bodai_events(
    callback: Callable[[Any], Awaitable[None]],
    *,
    redis_url: str = "redis://localhost:6379/0",
    consumer_group: str = "mahavishnu-claude-observers",
    consumer_name: str | None = None,
    queue_path: Path | None = None,
    queue_cap: int = DEFAULT_QUEUE_CAP,
    per_event_timeout_seconds: float = DEFAULT_PER_EVENT_TIMEOUT_SECONDS,
    cancellation_token: asyncio.Event | None = None,
    stream_name: str = STREAM_NAME,
    xreadgroup_block_ms: int = DEFAULT_XREADGROUP_BLOCK_MS,
    client_factory: Callable[..., Any] | None = None,
) -> None:
    """Subscribe to the Bodai EventBridge stream and persist each envelope to the queue.

    Blocks until ``cancellation_token`` is set. Mirrors Phase 5's
    loop-until-dry error-trapping: a callback exception never aborts the
    subscription — it is logged at WARNING and the next envelope proceeds.

    The transport is Redis Streams via ``redis.asyncio.client.Redis`` using a
    consumer group. Each message is decoded as an ``EventEnvelope``, the
    caller-supplied ``callback`` is invoked, and the envelope dict is
    appended to the local queue file via :func:`append_to_queue`. Messages
    are acknowledged (XACK) after the callback completes successfully.

    Args:
        callback: Async function invoked for each decoded envelope.
        redis_url: Redis connection URL (defaults to local dev Redis).
        consumer_group: Name of the Redis Streams consumer group to join.
        consumer_name: Name for this consumer within the group. Defaults to
            ``socket.gethostname()``.
        queue_path: Local queue-file path. Defaults to
            ``~/.mahavishnu/bodai-event-queue.json``. Override via the
            ``MAHAVISHNU_BODAI_QUEUE_PATH`` env var when omitted.
        queue_cap: Maximum number of envelopes retained in the queue file.
        per_event_timeout_seconds: Per-callback timeout. The callback is
            awaited with this ceiling; a timeout is logged and the message
            is not acked (so another consumer can retry).
        cancellation_token: Stop signal. Production uses a signal handler;
            tests pass an ``asyncio.Event`` to break the loop deterministically.
        stream_name: Redis stream key (defaults to ``bodai:events``).
        xreadgroup_block_ms: Redis XREADGROUP BLOCK parameter (milliseconds).
            Default 5000ms. Tests typically override with a small value (e.g.
            ``10``) so the loop unblocks quickly when the mock returns no
            data and ``cancellation_token`` is set.
    """
    name = consumer_name or _default_consumer_name()
    client = _create_redis_client(redis_url, client_factory)
    effective_queue_path = _resolve_queue_path(queue_path)
    if client is None:
        await _idle_until_cancelled(cancellation_token)
        return

    try:
        await _ensure_consumer_group(
            client,
            stream_name=stream_name,
            consumer_group=consumer_group,
        )
        await _run_subscription_loop(
            client,
            consumer_name=name,
            consumer_group=consumer_group,
            stream_name=stream_name,
            xreadgroup_block_ms=xreadgroup_block_ms,
            callback=callback,
            queue_path=effective_queue_path,
            queue_cap=queue_cap,
            per_event_timeout_seconds=per_event_timeout_seconds,
            cancellation_token=cancellation_token,
        )
    finally:
        await _close_redis_client(client)


__all__ = [
    "DEFAULT_PER_EVENT_TIMEOUT_SECONDS",
    "DEFAULT_QUEUE_CAP",
    "DEFAULT_REVERSE_DEADLINE_SECONDS",
    "DEFAULT_REVERSE_MAX_ENVELOPES",
    "DEFAULT_REVERSE_MAX_PAGES",
    "DEFAULT_REVERSE_PAGE_SIZE",
    "STREAM_NAME",
    "ReverseReadResult",
    "append_to_queue",
    "format_bodai_summary",
    "read_bodai_events_reverse",
    "read_bodai_events_since",
    "subscribe_to_bodai_events",
]


# ---------------------------------------------------------------------------
# Phase 12a Task 5 — one-shot reader (replaces JSON-queue polling)
# ---------------------------------------------------------------------------


async def read_bodai_events_since(
    *,
    last_id: str | None = None,
    count: int = 100,
    redis_url: str | None = None,
    stream_name: str | None = None,
    client_factory: Callable[..., Any] | None = None,
    newest: bool = False,
) -> list[tuple[str, dict[str, Any]]]:
    """One-shot ``XREAD`` against the Bodai EventBridge stream (no consumer group).

    Phase 12a Task 5 replaces the JSON-queue polling path in
    ``.claude/hooks/bodai-activity-post-tool-use.py``. The Claude hook
    is invoked once per PostToolUse event — it needs to surface
    envelopes that have arrived since the last invocation, but does
    NOT need work-queue coordination across consumers. Plain XREAD
    (no group, no ack) is the right shape.

    Returns ``[(message_id, envelope_dict), ...]`` for entries with
    Redis stream ``message_id`` strictly greater than ``last_id``.
    When ``last_id`` is ``None`` or empty, reads from the start of
    the stream (capped by ``count``). The caller advances its own
    cursor by adopting the last ``message_id`` in the returned list.

    Each ``envelope_dict`` carries the canonical Oneiric envelope
    fields (``topic``, ``payload``, ``headers``) plus the envelope
    schema's extras (``event_id``, ``version``, ``timestamp``,
    ``received_at``). Decoding follows the same priority as the
    daemon: ``envelope=<JSON>`` field → ``decode_oneiric_envelope``
    (canonical), else direct ``topic/payload/headers`` triplet →
    ``create_oneiric_envelope`` (canonical), else legacy Pydantic
    fallback (when ``MAHAVISHNU_BODAI_ACCEPT_LEGACY_WIRE`` is on).

    Args:
        last_id: Redis stream message_id (e.g. ``"1737120000000-0"``).
            Pass the last message_id from the previous call to read
            only fresh envelopes. ``None`` / empty reads from the
            beginning. Ignored when ``newest`` is set.
        count: Maximum envelopes to return. Default 100.
        redis_url: Redis URL. Defaults to ``MAHAVISHNU_BODAI_REDIS_URL``
            env var or ``redis://localhost:6379/0``.
        stream_name: Redis stream key. Defaults to ``STREAM_NAME``.
        client_factory: Test seam. Defaults to
            ``redis.asyncio.from_url``.
        newest: Read the newest ``count`` envelopes instead of the
            oldest. The stream is never trimmed, so the forward read
            (``last_id=None``) returns the OLDEST entries in the
            stream — a caller asking for recent activity would get
            weeks-old history. ``True`` switches the read to XREVRANGE
            and returns the newest entries in ascending arrival order.

    Returns:
        ``[(message_id, envelope_dict), ...]`` ordered by stream
        arrival. Empty list when no new envelopes are available.

    Raises:
        RuntimeError: When ``redis.asyncio`` is unavailable AND no
            ``client_factory`` is supplied. The Claude hook contract
            catches this and exits 0 (the hook never blocks tool
            execution on bus unavailability — spec §4.13.3
            fire-and-forget).
    """
    effective_url = redis_url or os.environ.get(
        "MAHAVISHNU_BODAI_REDIS_URL", "redis://localhost:6379/0"
    )
    effective_stream = stream_name or STREAM_NAME
    start_id = last_id if last_id else "0"

    client = _create_redis_client(effective_url, client_factory)
    if client is None:
        raise RuntimeError(
            "read_bodai_events_since: redis.asyncio is unavailable; "
            "install 'redis' or pass client_factory"
        )

    try:
        # XREAD with block=0 → one-shot read, return immediately if no data.
        # XREADGROUP is NOT used here: there is no work-queue coordination,
        # every consumer (Claude session) wants to see every message.
        #
        # ``newest`` switches to XREVRANGE, which yields the newest
        # ``count`` entries. The stream is never trimmed, so a forward
        # XREAD from "0" returns the OLDEST entries in the stream — weeks
        # of history, not the last few minutes. A caller asking for
        # "recent activity" needs the other end of the stream.
        if newest:
            raw_entries = await client.xrevrange(
                name=effective_stream,
                max="+",
                min="-",
                count=count,
            )
            # XREVRANGE returns descending id order; reverse it so the
            # caller sees the same ascending arrival order a forward
            # read produces.
            entries = list(reversed(raw_entries or []))
        else:
            raw = await client.xread(
                streams={effective_stream: start_id},
                count=count,
                block=0,
            )
            # raw shape: ``[[stream_name, [(message_id, fields), ...]], ...]``
            # — one outer entry per stream. We always pass a single stream
            # key, so the outer list has length 1 (or 0 if Redis returned
            # nothing).
            entries = []
            for stream_entry in raw or []:
                if not isinstance(stream_entry, (list, tuple)) or len(stream_entry) < 2:
                    continue
                candidate = stream_entry[1]
                if not isinstance(candidate, (list, tuple)):
                    continue
                entries = list(candidate)
    finally:
        await _close_redis_client(client)

    result: list[tuple[str, dict[str, Any]]] = []
    for entry in entries:
        normalized = _normalize_stream_entry(entry)
        if normalized is None:
            continue
        message_id, payload = normalized
        try:
            envelope = _decode_envelope(payload, message_id=message_id)
        except (
            Exception
        ) as exc:  # background task — broad catch is the documented contract
            # Per-entry decode failure must NOT poison the whole
            # read. The legacy daemon
            # (``subscribe_to_bodai_events`` → ``_process_stream_entry``)
            # caught this with a log + continue; the one-shot
            # reader dropped that resilience in Phase 12a Task 5.
            # Restoring it so a single malformed envelope on the
            # bus doesn't hide every other recent event.
            _logger.warning(
                "bodai.read: failed to decode envelope; skipping message_id=%s: %s",
                message_id,
                exc,
                exc_info=True,
            )
            continue
        envelope_dict = _envelope_to_dict(envelope)
        result.append((message_id, envelope_dict))
    return result


# ---------------------------------------------------------------------------
# Bounded paged reverse reader (the activity read)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReverseReadResult:
    """The outcome of one bounded reverse scan of the EventBridge stream.

    ``entries`` are the matching envelopes (topic exclusions applied) in
    oldest-first arrival order. ``scanned`` counts the raw envelopes
    inspected, excluded or not. ``truncated`` is true only when a scan
    bound (pages, envelopes, deadline) stopped the read before the stream
    was exhausted and before ``count`` matches were found.
    """

    entries: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    scanned: int = 0
    truncated: bool = False
    pages: int = 0


def _peek_topic(payload: dict[str, Any]) -> str | None:
    """The event topic from the raw fields, before a full decode.

    Topic-prefix exclusion runs on this so excluded envelopes are never
    decoded or counted as wire conversions. Mirrors the decode precedence:
    flat ``channel``, then the canonical ``envelope`` JSON's topic, then the
    direct-triplet ``topic``.
    """
    if "envelope" not in payload and "topic" not in payload and "channel" in payload:
        channel = payload.get("channel")
        return str(channel) if channel else None
    envelope_blob = payload.get("envelope")
    if isinstance(envelope_blob, (str, bytes, bytearray)) and envelope_blob:
        text = _coerce_str(envelope_blob)
        if text:
            try:
                parsed = json.loads(text)
            except ValueError:
                return None
            topic = parsed.get("topic") if isinstance(parsed, dict) else None
            return str(topic) if isinstance(topic, str) and topic else None
    topic = payload.get("topic")
    return str(topic) if topic else None


@dataclass
class _ReverseScanState:
    """Running state of one reverse stream scan."""

    matched: list[tuple[str, dict[str, Any]]]
    cursor: str
    scanned: int = 0
    pages: int = 0
    truncated: bool = False
    exhausted: bool = False
    decode_failures: int = 0


def _reverse_bounds_exhausted(
    state: _ReverseScanState,
    *,
    max_pages: int,
    max_envelopes: int,
    deadline: float,
    monotonic: Callable[[], float],
) -> bool:
    """True when the page, envelope or deadline bound has been reached."""
    return (
        state.pages >= max_pages
        or state.scanned >= max_envelopes
        or monotonic() >= deadline
    )


def _reverse_topic_excluded(payload: dict[str, Any], prefixes: tuple[str, ...]) -> bool:
    """True when the envelope's raw topic matches one of ``prefixes``."""
    topic = _peek_topic(payload)
    return topic is not None and bool(prefixes) and topic.startswith(prefixes)


def _decode_reverse_entry(
    payload: dict[str, Any], message_id: str, state: _ReverseScanState
) -> dict[str, Any] | None:
    """Decode one envelope, counting a malformed one instead of ending the scan."""
    try:
        envelope = _decode_envelope(payload, message_id=message_id)
    # One malformed envelope must not end the scan.
    except Exception:  # noqa: BLE001 - mcp_tool_handler: one malformed envelope must not end the scan
        state.decode_failures += 1
        return None
    return _envelope_to_dict(envelope)


def _scan_reverse_entry(
    entry: Any,
    state: _ReverseScanState,
    *,
    count: int,
    prefixes: tuple[str, ...],
    max_envelopes: int,
    deadline: float,
    monotonic: Callable[[], float],
) -> bool:
    """Scan one stream entry; return True when the scan should stop."""
    if state.scanned >= max_envelopes or monotonic() >= deadline:
        state.truncated = True
        return True
    state.scanned += 1
    normalized = _normalize_stream_entry(entry)
    if normalized is None:
        return False
    message_id, payload = normalized
    state.cursor = f"({message_id}"
    if _reverse_topic_excluded(payload, prefixes):
        return False
    converted = _decode_reverse_entry(payload, message_id, state)
    if converted is None:
        return False
    state.matched.append((message_id, converted))
    return len(state.matched) >= count


async def _scan_reverse_page(
    client: Any,
    state: _ReverseScanState,
    *,
    stream: str,
    page_size: int,
    count: int,
    prefixes: tuple[str, ...],
    max_envelopes: int,
    deadline: float,
    monotonic: Callable[[], float],
) -> bool:
    """Fetch and scan one reverse page; return True when the scan should stop."""
    state.pages += 1
    raw_page = await client.xrevrange(
        name=stream,
        max=state.cursor,
        min="-",
        count=page_size,
    )
    raw_entries = list(raw_page or [])
    if not raw_entries:
        state.exhausted = True
        return True
    for entry in raw_entries:
        if _scan_reverse_entry(
            entry,
            state,
            count=count,
            prefixes=prefixes,
            max_envelopes=max_envelopes,
            deadline=deadline,
            monotonic=monotonic,
        ):
            return True
    if len(raw_entries) < page_size:
        state.exhausted = True
        return True
    return False


async def read_bodai_events_reverse(
    *,
    count: int = 100,
    before_id: str | None = None,
    exclude_topic_prefixes: Sequence[str] = (),
    redis_url: str | None = None,
    stream_name: str | None = None,
    client_factory: Callable[..., Any] | None = None,
    page_size: int = DEFAULT_REVERSE_PAGE_SIZE,
    max_pages: int = DEFAULT_REVERSE_MAX_PAGES,
    max_envelopes: int = DEFAULT_REVERSE_MAX_ENVELOPES,
    deadline_seconds: float = DEFAULT_REVERSE_DEADLINE_SECONDS,
    clock: Callable[[], float] | None = None,
) -> ReverseReadResult:
    """Scan the stream backwards in pages until ``count`` matching events are found.

    One ``XREVRANGE`` page is rarely enough: hook and heartbeat traffic
    dominates the tail of the unfiltered stream. This reader walks the
    stream newest-first with an exclusive ``before_id`` cursor (XREVRANGE's
    ``max`` is inclusive, so the cursor is passed as ``(<id>``), skipping
    envelopes whose raw topic matches ``exclude_topic_prefixes`` before any
    decoding. Page size, page count, raw-envelope count and a monotonic
    deadline bound the work; one Redis client is reused for the whole scan,
    and per-envelope conversion logging is aggregated into one summary line.

    ``count`` is the number of matching (non-excluded) envelopes requested.
    Returns the matches in oldest-first arrival order.
    """
    if count < 1:
        raise ValueError(f"count must be at least 1, got {count}")
    if page_size < 1:
        raise ValueError(f"page_size must be at least 1, got {page_size}")

    effective_url = redis_url or os.environ.get(
        "MAHAVISHNU_BODAI_REDIS_URL", "redis://localhost:6379/0"
    )
    effective_stream = stream_name or STREAM_NAME
    monotonic = clock or time.monotonic
    deadline = monotonic() + deadline_seconds
    prefixes = tuple(prefix for prefix in exclude_topic_prefixes if prefix)

    client = _create_redis_client(effective_url, client_factory)
    if client is None:
        raise RuntimeError(
            "read_bodai_events_reverse: redis.asyncio is unavailable; "
            "install 'redis' or pass client_factory"
        )

    state = _ReverseScanState(
        matched=[],
        cursor=f"({before_id}" if before_id else "+",
    )

    try:
        with aggregate_conversion_logging() as conversion_summary:
            while len(state.matched) < count and not state.exhausted:
                if _reverse_bounds_exhausted(
                    state,
                    max_pages=max_pages,
                    max_envelopes=max_envelopes,
                    deadline=deadline,
                    monotonic=monotonic,
                ):
                    state.truncated = True
                    break
                if await _scan_reverse_page(
                    client,
                    state,
                    stream=effective_stream,
                    page_size=page_size,
                    count=count,
                    prefixes=prefixes,
                    max_envelopes=max_envelopes,
                    deadline=deadline,
                    monotonic=monotonic,
                ):
                    break
    finally:
        await _close_redis_client(client)

    if state.decode_failures:
        _logger.warning(
            "bodai.read.reverse: %d envelopes failed to decode (scanned=%d)",
            state.decode_failures,
            state.scanned,
        )
    _logger.info(
        "bodai.read.reverse: scanned=%d matched=%d pages=%d truncated=%s conversions=%d",
        state.scanned,
        len(state.matched),
        state.pages,
        state.truncated,
        conversion_summary.total,
    )
    return ReverseReadResult(
        entries=list(reversed(state.matched)),
        scanned=state.scanned,
        truncated=state.truncated,
        pages=state.pages,
    )
