"""Tests for Oneiric-driven capability loader."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from pydantic import ValidationError
import pytest

from mahavishnu.core.capabilities import CapabilityKind, CapabilityState
from mahavishnu.core.capabilities_loader import load_capabilities_from_settings
from mahavishnu.core.config import MahavishnuSettings


def test_load_capabilities_groups_by_id() -> None:
    s = MahavishnuSettings.model_validate(
        {
            "worker_registry": {
                "entries": [
                    {
                        "worker_type": "a",
                        "command_argv": ["x"],
                        "provides": ["worker:ai-context"],
                        "name": "A",
                    },
                    {
                        "worker_type": "b",
                        "command_argv": ["y"],
                        "provides": ["worker:ai-context"],
                        "name": "B",
                    },
                ]
            },
        }
    )
    caps = load_capabilities_from_settings(s)
    # Both A and B provide worker:ai-context — caller must get a list of 2.
    assert "worker:ai-context" in caps
    assert len(caps["worker:ai-context"]) == 2
    assert {c.description for c in caps["worker:ai-context"]} == {"A", "B"}


def test_load_capabilities_includes_kind_and_state() -> None:
    s = MahavishnuSettings.model_validate(
        {
            "worker_registry": {
                "entries": [
                    {
                        "worker_type": "a",
                        "command_argv": ["x"],
                        "provides": ["worker:bash"],
                        "name": "Bash",
                    },
                ]
            },
        }
    )
    caps = load_capabilities_from_settings(s)
    cap = caps["worker:bash"][0]
    assert cap.kind == CapabilityKind.WORKER
    assert cap.state == CapabilityState.EPHEMERAL


def test_load_capabilities_marks_one_shot_workers_stateless() -> None:
    s = MahavishnuSettings.model_validate(
        {
            "worker_registry": {
                "entries": [
                    {
                        "worker_type": "a",
                        "provides": ["worker:oneshot"],
                        "one_shot": True,
                    },
                ]
            },
        }
    )
    caps = load_capabilities_from_settings(s)
    assert caps["worker:oneshot"][0].state == CapabilityState.STATELESS


def test_load_capabilities_propagates_expiry_fields_normalised_to_utc() -> None:
    aware = datetime(2027, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    s = MahavishnuSettings.model_validate(
        {
            "worker_registry": {
                "entries": [
                    {
                        "worker_type": "aa",
                        "provides": ["worker:bash"],
                        "capability_expires_at": aware.isoformat(),
                        "capability_deprecated_after": aware.isoformat(),
                    },
                ]
            },
        }
    )
    cap = load_capabilities_from_settings(s)["worker:bash"][0]
    assert cap.expires_at == datetime(2027, 1, 1, 10, 0, tzinfo=UTC)
    assert cap.deprecated_after == datetime(2027, 1, 1, 10, 0, tzinfo=UTC)


def test_worker_entry_rejects_naive_capability_timestamp() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        MahavishnuSettings.model_validate(
            {
                "worker_registry": {
                    "entries": [
                        {
                            "worker_type": "aa",
                            "provides": ["worker:bash"],
                            "capability_expires_at": "2027-01-01T12:00:00",
                        },
                    ]
                },
            }
        )
