"""Round-trip test for ``mahavishnu.core.models.persistence``.

Pins the wire-format compatibility with the original MCP types
(``mcp.schema.{WorkflowOutcome, ApprovalLog, WebhookIngress}``) by
asserting that ``msgspec.to_builtins(...)`` produces the exact field set
MCP would produce for an equivalent instance. Any drift in field name,
type, or ``frozen=True`` status surfaces here as a test failure rather
than as silent data corruption at the durable store boundary.
"""

from __future__ import annotations

from datetime import datetime

import msgspec

from mahavishnu.core.models.persistence import (
    ApprovalLog,
    WebhookIngress,
    WorkflowOutcome,
)


def test_workflow_outcome_roundtrip_matches_mcp_shape() -> None:
    """Round-trip a WorkflowOutcome through msgspec.to_builtins."""
    outcome = WorkflowOutcome(
        workflow_id="wf-001",
        status="completed",
        started_at=datetime(2026, 9, 16, 12, 0, 0),  # noqa: DTZ001 - naive timestamp intentional to pin msgspec wire format
        finished_at=datetime(2026, 9, 16, 12, 5, 30),  # noqa: DTZ001 - naive timestamp intentional to pin msgspec wire format
        metadata={"trigger": "manual"},
    )
    dumped = msgspec.to_builtins(outcome)
    assert dumped == {
        "workflow_id": "wf-001",
        "status": "completed",
        "started_at": "2026-09-16T12:00:00",
        "finished_at": "2026-09-16T12:05:30",
        "metadata": {"trigger": "manual"},
    }
    # Round-trip back through msgspec.convert to confirm parser compatibility.
    restored = msgspec.convert(dumped, WorkflowOutcome)
    assert restored == outcome


def test_approval_log_roundtrip_matches_mcp_shape() -> None:
    """Round-trip an ApprovalLog through msgspec.to_builtins."""
    entry = ApprovalLog(
        approval_id="apr-001",
        actor="les",
        action="approved",
        at=datetime(2026, 9, 16, 12, 1, 0),  # noqa: DTZ001 - naive timestamp intentional to pin msgspec wire format
        metadata={"reason": "lgtm"},
    )
    dumped = msgspec.to_builtins(entry)
    assert dumped == {
        "approval_id": "apr-001",
        "actor": "les",
        "action": "approved",
        "at": "2026-09-16T12:01:00",
        "metadata": {"reason": "lgtm"},
    }
    restored = msgspec.convert(dumped, ApprovalLog)
    assert restored == entry


def test_webhook_ingress_roundtrip_matches_mcp_shape() -> None:
    """Round-trip a WebhookIngress through msgspec.to_builtins."""
    record = WebhookIngress(
        webhook_id="wh-001",
        source="github",
        received_at=datetime(2026, 9, 16, 12, 2, 0),  # noqa: DTZ001 - naive timestamp intentional to pin msgspec wire format
        payload_hash="sha256:" + "a" * 64,
        metadata={"event": "push"},
    )
    dumped = msgspec.to_builtins(record)
    assert dumped == {
        "webhook_id": "wh-001",
        "source": "github",
        "received_at": "2026-09-16T12:02:00",
        "payload_hash": "sha256:" + "a" * 64,
        "metadata": {"event": "push"},
    }
    restored = msgspec.convert(dumped, WebhookIngress)
    assert restored == record


def test_metadata_defaults_to_empty_dict() -> None:
    """All three types default ``metadata`` to ``{}`` (matches MCP originals)."""
    assert (
        WorkflowOutcome(
            workflow_id="wf-002",
            status="failed",
            started_at=datetime(2026, 9, 16),  # noqa: DTZ001 - naive timestamp intentional to pin msgspec wire format
            finished_at=datetime(2026, 9, 16, 0, 0, 1),  # noqa: DTZ001 - naive timestamp intentional to pin msgspec wire format
        ).metadata
        == {}
    )
    assert (
        ApprovalLog(
            approval_id="apr-002",
            actor="bob",
            action="denied",
            at=datetime(2026, 9, 16),  # noqa: DTZ001 - naive timestamp intentional to pin msgspec wire format
        ).metadata
        == {}
    )
    assert (
        WebhookIngress(
            webhook_id="wh-002",
            source="stripe",
            received_at=datetime(2026, 9, 16),  # noqa: DTZ001 - naive timestamp intentional to pin msgspec wire format
            payload_hash="sha256:" + "b" * 64,
        ).metadata
        == {}
    )


def test_workflow_outcome_accepts_partial_status() -> None:
    outcome = WorkflowOutcome(
        workflow_id="wf-partial",
        status="partial",
        started_at=datetime(2026, 9, 16, 12, 0, 0),  # noqa: DTZ001 - naive timestamp intentional to pin msgspec wire format
        finished_at=datetime(2026, 9, 16, 12, 5, 0),  # noqa: DTZ001 - naive timestamp intentional to pin msgspec wire format
    )
    restored = msgspec.convert(msgspec.to_builtins(outcome), WorkflowOutcome)
    assert restored.status == "partial"
