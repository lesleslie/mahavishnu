"""Unit tests for ``mahavishnu.core.events.eventbridge_publisher``.

The publisher bridges ``publisher.publish(envelope)`` (the API the
publisher module expects) and ``EventBridge.emit(topic, payload, headers)``
(the API Oneiric's EventBridge exposes).

Mirrors the parallel ``tests/unit/test_eventbridge_publisher.py`` in
Crackerjack and Akosha.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from oneiric.runtime.events import EventEnvelope

from mahavishnu.core.events.eventbridge_publisher import EventBridgePublisher


def test_publisher_publish_calls_emit_with_envelope_fields() -> None:
    """publish() unpacks the envelope and forwards to bridge.emit()."""
    bridge = MagicMock()
    bridge.emit = AsyncMock()
    publisher = EventBridgePublisher(bridge)
    envelope = EventEnvelope(
        topic="workflow.started",
        payload={"workflow_id": "wf-1", "metadata": {"adapter": "prefect"}},
        headers={"source": "mahavishnu", "event_id": "abc-123"},
    )

    asyncio.run(publisher.publish(envelope))

    bridge.emit.assert_awaited_once_with(
        "workflow.started",
        {"workflow_id": "wf-1", "metadata": {"adapter": "prefect"}},
        {"source": "mahavishnu", "event_id": "abc-123"},
    )


def test_publisher_does_not_mutate_envelope() -> None:
    """EventBridgePublisher.publish does not mutate the caller's envelope."""
    bridge = MagicMock()
    bridge.emit = AsyncMock()
    publisher = EventBridgePublisher(bridge)
    envelope = EventEnvelope(
        topic="workflow.started",
        payload={"workflow_id": "wf-1"},
        headers={"source": "mahavishnu", "event_id": "event-1"},
    )
    original_payload = dict(envelope.payload)
    original_headers = dict(envelope.headers)

    asyncio.run(publisher.publish(envelope))

    assert envelope.payload == original_payload
    assert envelope.headers == original_headers
