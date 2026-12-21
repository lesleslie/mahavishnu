"""Event transport wrapper for Redis-backed publish/subscribe delivery."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

import httpx as httpx_plain
import httpx2 as httpx

try:
    from oneiric.core.logging import get_logger
except ImportError:
    # See `core/events/__init__.py` module docstring — the `mahavishnu`
    # CLI must start from any CWD so the post-commit git hook installed
    # by `mahavishnu index install-hooks` works in every Bodai repo.
    from logging import (
        getLogger as get_logger,  # noqa: N813 — oneiric exposes get_logger; fallback keeps snake_case binding
    )

try:
    from oneiric.runtime.notifications import NotificationRoute, NotificationRouter
except ImportError:
    # Stub classes so type hints resolve at import time. The actual
    # constructor (line 84: `return NotificationRoute(...)`) only fires
    # when a notification is published; CLI startup, `mahavishnu --help`,
    # and the `mahavishnu index repo --trigger git-event` post-commit
    # hook never reach that line. If a subcommand that actually
    # publishes an event runs without oneiric installed, the user gets
    # a clear AttributeError at the call site.
    class NotificationRoute:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError(
                "oneiric is not importable; cannot construct NotificationRoute. Run from ~/Projects/mahavishnu (or any CWD where the `oneiric` peer directory is on sys.path)."
            )

    class NotificationRouter:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError(
                "oneiric is not importable; cannot construct NotificationRouter."
            )


from mahavishnu.core.dead_letter_queue import DeadLetterQueue, RetryPolicy
from mahavishnu.core.errors import EventEnvelopeConversionError, MahavishnuError
from mahavishnu.core.events.canonical import (
    decode_oneiric_envelope,
    encode_oneiric_envelope,
    to_mahavishnu_envelope,
    to_oneiric_envelope,
)
from mahavishnu.core.events.envelope import EventEnvelope
from mahavishnu.core.events.observability import (
    record_legacy_decoded,
    record_wire_decode_failed,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    PubSubCallback = Callable[[str, bytes], Awaitable[None] | None]
else:
    PubSubCallback = Any

_logger = get_logger("mahavishnu.event_transport")

#: Failures recording best-effort activity telemetry: the context import can
#: fail, and the app hook is optional/pluggable so it can raise domain,
#: runtime, type/value/attribute or I/O errors. Telemetry must never break
#: publish.
_TELEMETRY_ERRORS: tuple[type[Exception], ...] = (
    ImportError,
    MahavishnuError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
    LookupError,
    AttributeError,
)

#: HTTP/URL errors a downstream handler can raise through the repo-standard
#: ``httpx2`` (aliased ``httpx``) or plain ``httpx`` used by some clients.
_HTTP_ERRORS: tuple[type[Exception], ...] = (
    httpx.HTTPError,
    httpx.InvalidURL,
    httpx_plain.HTTPError,
    httpx_plain.InvalidURL,
)

#: Failures from a pluggable envelope handler: catch the concrete families a
#: handler can raise (including lazy imports and HTTP/URL errors) so the retry
#: loop can retry or dead-letter it and re-raise the last error when no DLQ is
#: configured.
_HANDLER_ERRORS: tuple[type[Exception], ...] = (
    *_HTTP_ERRORS,
    MahavishnuError,
    ImportError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
    LookupError,
    AttributeError,
)


@runtime_checkable
class EventEnvelopeHandler(Protocol):
    async def handle(self, envelope: EventEnvelope) -> Any: ...


@dataclass
class CompositeEventEnvelopeHandler:
    """Fan-out handler that invokes multiple envelope handlers in order."""

    handlers: tuple[EventEnvelopeHandler, ...]

    async def handle(self, envelope: EventEnvelope) -> list[Any]:
        try:
            from mahavishnu.core.context import get_app_from_context

            app = get_app_from_context()
            if app is not None and hasattr(app, "record_event_activity"):
                app.record_event_activity(envelope)
        except _TELEMETRY_ERRORS as e:  # best-effort — never break publish
            _logger.debug("Event activity skipped: %s", e)
        results: list[Any] = []
        for handler in self.handlers:
            results.append(await handler.handle(envelope))
        return results


@dataclass
class NotificationEventHandler:
    """Bridge canonical event envelopes into Oneiric notifications."""

    notification_router: NotificationRouter
    route_factory: Any = None
    record_factory: Any = None

    async def handle(self, envelope: EventEnvelope) -> Any:
        route = self._resolve_route(envelope)
        if route is None:
            return None
        record = self._resolve_record(envelope)
        return await self.notification_router.send(record, route)  # ty: ignore[invalid-argument-type, missing-attribute, missing-union-attribute]

    def _resolve_route(self, envelope: EventEnvelope) -> NotificationRoute | None:
        if callable(self.route_factory):
            return self.route_factory(envelope)
        route_data = self._extract_notification_data(envelope)
        if route_data is None:
            return None
        extra_payload = route_data.get("extra_payload")
        return NotificationRoute(
            adapter_key=route_data.get("adapter_key") or route_data.get("adapter"),
            adapter_provider=route_data.get("adapter_provider")
            or route_data.get("provider"),
            target=route_data.get("target"),
            channel=route_data.get("channel"),
            title=route_data.get("title"),
            title_template=route_data.get("title_template"),
            include_context=bool(route_data.get("include_context", True)),
            extra_payload=extra_payload if isinstance(extra_payload, dict) else None,
        )

    def _resolve_record(self, envelope: EventEnvelope) -> dict[str, Any]:
        if callable(self.record_factory):
            record = self.record_factory(envelope)
            if isinstance(record, dict):
                return record
            return dict(record)

        payload = envelope.payload if isinstance(envelope.payload, dict) else {}
        message = str(
            payload.get("message")
            or payload.get("description")
            or envelope.metadata.get("message")
            or envelope.event_type.replace(".", " ")
        ).strip()
        context = payload.get("context")
        if not isinstance(context, dict):
            context = dict(payload)
        built: dict[str, Any] = {
            "message": message,
            "channel": str(
                payload.get("channel")
                or envelope.metadata.get("channel")
                or envelope.event_type
            ),
            "level": str(
                payload.get("level") or envelope.metadata.get("level") or "info"
            ),
            "context": context,
            "source": envelope.source,
            "correlation_id": (
                str(envelope.correlation_id) if envelope.correlation_id else None
            ),
            "causation_id": str(envelope.causation_id)
            if envelope.causation_id
            else None,
        }
        extra_payload = envelope.metadata.get("notification_extra_payload")
        if isinstance(extra_payload, dict):
            built.update(extra_payload)
        return built

    def _extract_notification_data(
        self, envelope: EventEnvelope
    ) -> dict[str, Any] | None:
        for candidate in (envelope.metadata, envelope.payload):
            if not isinstance(candidate, dict):
                continue
            notification_data = candidate.get("notification")
            if isinstance(notification_data, dict):
                return notification_data
        return None


@dataclass
class DLQEventHandler:
    """Persist exhausted event deliveries in the Mahavishnu DLQ."""

    dead_letter_queue: DeadLetterQueue

    async def handle(
        self,
        envelope: EventEnvelope,
        *,
        handler_name: str,
        error: Exception,
        attempts: int,
    ) -> Any:
        task = {
            "event_envelope": envelope.to_dict(),
            "handler_name": handler_name,
            "error": str(error),
            "attempts": attempts,
        }
        metadata = {
            "event_type": envelope.event_type,
            "source": envelope.source,
            "correlation_id": str(envelope.correlation_id)
            if envelope.correlation_id
            else None,
            "causation_id": str(envelope.causation_id)
            if envelope.causation_id
            else None,
            "handler_name": handler_name,
        }
        return await self.dead_letter_queue.enqueue(
            task_id=str(envelope.event_id),
            task=task,
            repos=[],
            error=str(error),
            retry_policy=RetryPolicy.NEVER,
            max_retries=0,
            metadata=metadata,
            error_category="event_handler",
        )


@dataclass
class RetryingEventEnvelopeHandler:
    """Retry an envelope handler and route exhausted failures to the DLQ."""

    handler: EventEnvelopeHandler
    handler_name: str
    max_attempts: int = 3
    retry_delay_seconds: float = 0.0
    dead_letter_handler: DLQEventHandler | None = None

    async def handle(self, envelope: EventEnvelope) -> Any:
        attempts = max(int(self.max_attempts), 1)
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                return await self.handler.handle(envelope)
            except _HANDLER_ERRORS as exc:  # record failure; retry or escalate to DLQ
                last_error = exc
                if attempt < attempts and self.retry_delay_seconds > 0:
                    delay = self.retry_delay_seconds * (2 ** (attempt - 1))
                    await asyncio.sleep(delay)
        if last_error is not None and self.dead_letter_handler is not None:
            return await self.dead_letter_handler.handle(
                envelope,
                handler_name=self.handler_name,
                error=last_error,
                attempts=attempts,
            )
        if last_error is not None:
            raise last_error
        return None


def _build_legacy_record(envelope: EventEnvelope) -> dict[str, str]:
    return {
        "event_type": envelope.event_type,
        "envelope": envelope.to_json(),
    }


def _text_payload(raw: object) -> str:
    """Normalize a stream/pubsub payload to a UTF-8 string for legacy decode."""
    if isinstance(raw, bytes):
        return raw.decode("utf-8")
    if isinstance(raw, str):
        return raw
    raise EventEnvelopeConversionError(
        direction="decode_eventbus",
        reason="invalid_payload_type",
        details={"type": type(raw).__name__},
    )


def _decode_canonical_for_handler(
    raw: object,
    *,
    consumer: str,
) -> EventEnvelope | None:
    try:
        envelope = decode_oneiric_envelope(_text_payload(raw))
        return to_mahavishnu_envelope(envelope)
    except (EventEnvelopeConversionError, KeyError, TypeError, ValueError) as exc:
        reason = (
            str(exc.details.get("reason", "decode_error"))
            if isinstance(exc, EventEnvelopeConversionError)
            else "canonical_conversion_error"
        )
        record_wire_decode_failed(
            consumer=consumer,
            reason=reason,
        )
        _logger.exception("eventbus canonical decode failed")
        return None


def _decode_eventbus_record(
    record: dict[str, Any],
    *,
    accept_legacy_wire: bool,
    consumer: str,
) -> EventEnvelope | None:
    wire_format = record.get("wire_format")
    raw = record.get("envelope")

    if wire_format == "oneiric-v1":
        return _decode_canonical_for_handler(raw, consumer=consumer)
    if wire_format is not None:
        record_wire_decode_failed(
            consumer=consumer,
            reason="unknown_wire_format",
        )
        return None
    if not accept_legacy_wire or raw is None:
        record_wire_decode_failed(
            consumer=consumer,
            reason="legacy_wire_disabled",
        )
        return None

    try:
        envelope = EventEnvelope.from_json(_text_payload(raw))
    except (EventEnvelopeConversionError, TypeError, ValueError) as exc:
        reason = (
            str(exc.details.get("reason", "invalid_legacy_envelope"))
            if isinstance(exc, EventEnvelopeConversionError)
            else "invalid_legacy_envelope"
        )
        record_wire_decode_failed(
            consumer=consumer,
            reason=reason,
        )
        _logger.exception("eventbus legacy decode failed")
        return None
    record_legacy_decoded(consumer=consumer)
    return envelope


@dataclass
class RedisEventTransport:
    """Thin wrapper around a queue adapter with Redis stream + pub/sub support."""

    adapter: Any
    channel_prefix: str = "bodai:events:"
    stream_name: str = "bodai:events"
    wire_format: Literal["legacy", "oneiric-v1"] = "oneiric-v1"
    accept_legacy_wire: bool = True

    def __post_init__(self) -> None:
        if self.wire_format not in {"legacy", "oneiric-v1"}:
            raise EventEnvelopeConversionError(
                direction="redis_publish",
                reason="invalid_wire_format",
                details={"wire_format": str(self.wire_format)},
            )

    async def publish(self, envelope: EventEnvelope) -> EventEnvelope:
        """Publish *envelope* to the Redis stream and the topic pub/sub channel.

        The canonical record is ``{"wire_format": "oneiric-v1", "envelope":
        msgspec_json}``. The legacy record preserves the previous flat shape
        and the Pydantic JSON payload.
        """
        if self.wire_format == "legacy":
            record = _build_legacy_record(envelope)
            topic = envelope.event_type
            encoded = envelope.to_json()
        else:
            canonical = to_oneiric_envelope(envelope)
            encoded = encode_oneiric_envelope(canonical)
            record = {
                "wire_format": "oneiric-v1",
                "envelope": encoded,
            }
            topic = canonical.topic

        await self.adapter.enqueue(record)
        await self.adapter.pubsub_publish(
            f"{self.channel_prefix}{topic}",
            encoded,
        )
        return envelope

    async def subscribe(
        self,
        *,
        channel: str | None = None,
        pattern: str | None = None,
        callback: PubSubCallback,
    ) -> Any:
        return await self.adapter.pubsub_subscribe(
            channel=channel,
            pattern=pattern,
            callback=callback,
        )


@dataclass
class EventBusConsumer:
    """Replay-and-subscribe consumer for Redis event streams."""

    transport: RedisEventTransport
    handler: EventEnvelopeHandler
    stream_count: int = 50
    _subscription_task: Any = None
    _running: bool = False
    _replayed_message_ids: set[str] = field(default_factory=set)

    async def start(self) -> None:
        self._running = True
        await self.replay_pending()
        self._subscription_task = await self.transport.subscribe(
            pattern=f"{self.transport.channel_prefix}*",
            callback=self._on_pubsub_message,
        )

    async def stop(self) -> None:
        self._running = False
        if self._subscription_task:
            self._subscription_task.cancel()
            self._subscription_task = None

    async def replay_pending(self) -> list[EventEnvelope]:
        entries = await self.transport.adapter.read(count=self.stream_count)
        envelopes: list[EventEnvelope] = []
        for entry in entries:
            message_id = entry.get("message_id")
            if message_id and message_id in self._replayed_message_ids:
                continue
            payload = entry.get("payload") or {}
            record = payload if isinstance(payload, dict) else {}
            envelope = _decode_eventbus_record(
                record,
                accept_legacy_wire=self.transport.accept_legacy_wire,
                consumer="event_bus_consumer",
            )
            if envelope is None:
                continue
            envelopes.append(envelope)
            self._replayed_message_ids.add(message_id or str(envelope.event_id))
            await self.handler.handle(envelope)
        return envelopes

    async def _on_pubsub_message(self, channel: str, raw: bytes) -> None:
        if not self._running:
            return
        envelope = _decode_canonical_for_handler(
            raw,
            consumer="event_bus_consumer",
        )
        if envelope is None:
            envelope = _decode_eventbus_record(
                {"envelope": raw},
                accept_legacy_wire=self.transport.accept_legacy_wire,
                consumer="event_bus_consumer",
            )
        if envelope is not None:
            await self.handler.handle(envelope)


@dataclass
class WebSocketEventHandler:
    """Bridge event envelopes into WebSocket rooms."""

    websocket_server: Any

    async def handle(self, envelope: EventEnvelope) -> Any:
        room = self._resolve_room(envelope.event_type, envelope.payload)
        event_payload = {
            "event_type": envelope.event_type,
            "event_id": str(envelope.event_id),
            "source": envelope.source,
            "correlation_id": str(envelope.correlation_id)
            if envelope.correlation_id
            else None,
            "causation_id": str(envelope.causation_id)
            if envelope.causation_id
            else None,
            "payload": envelope.payload,
            "metadata": envelope.metadata,
            "timestamp": envelope.timestamp.isoformat(),
            "version": envelope.version,
        }
        await self.websocket_server.broadcast_to_room(room, event_payload)
        if room.startswith("workflow:"):
            await self.websocket_server.broadcast_to_room("global", event_payload)
        return event_payload

    def _resolve_room(self, event_type: str, payload: dict[str, Any]) -> str:
        if event_type.startswith("workflow.") and payload.get("workflow_id"):
            return f"workflow:{payload['workflow_id']}"
        if event_type.startswith("pool.") and payload.get("pool_id"):
            return f"pool:{payload['pool_id']}"
        if event_type.startswith("worker.") and payload.get("pool_id"):
            return f"pool:{payload['pool_id']}"
        if event_type.startswith("adapter."):
            return "adapters"
        if event_type.startswith(("goal_team.", "goal-teams.")):
            user_id = payload.get("user_id")
            return f"goal-teams:{user_id}" if user_id else "goal-teams"
        if event_type.startswith("code."):
            return "code"
        if event_type.startswith("backup."):
            return "global"
        return "global"
