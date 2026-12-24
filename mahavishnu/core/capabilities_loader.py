"""Load capability + worker registrations from Oneiric-loaded config.

Each `WorkerEntry.provides` becomes one Capability. Multiple worker entries
can provide the same CapabilityId (e.g. 5 workers provide ``worker:ai-context``);
we group by ID so the Conductor can choose between them.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from mahavishnu.core.capabilities import (
    Capability,
    CapabilityKind,
    CapabilityState,
    CostHint,
    TypeSchema,
)

if TYPE_CHECKING:
    from mahavishnu.core.config import MahavishnuSettings, WorkerEntry


def build_worker_capability(cap_id: str, entry: WorkerEntry) -> Capability:
    """Build the Capability described by one ``WorkerEntry.provides`` id."""
    return Capability(
        id=cap_id,
        kind=CapabilityKind.WORKER,
        description=entry.description or entry.name or entry.worker_type,
        io_in=TypeSchema(),
        io_out=TypeSchema(),
        state=(
            CapabilityState.STATELESS if entry.one_shot else CapabilityState.EPHEMERAL
        ),
        cost_hint=CostHint(has_side_effects=True),
        tags=list(entry.tags),
        expires_at=entry.capability_expires_at,
        deprecated_after=entry.capability_deprecated_after,
    )


def load_capabilities_from_settings(
    settings: MahavishnuSettings,
) -> dict[str, list[Capability]]:
    """Convert ``settings.worker_registry.entries`` into a Capability->[Capability] map.

    CapabilityId pattern is enforced at the Pydantic layer (WorkerEntry.provides
    field_validator), so this function trusts the input. A ``one_shot`` worker
    holds no state between calls and therefore produces ``STATELESS``; other
    worker entries produce ``EPHEMERAL``.
    """
    grouped: dict[str, list[Capability]] = defaultdict(list)
    for entry in settings.worker_registry.entries:
        for cap_id in entry.provides:
            grouped[cap_id].append(build_worker_capability(cap_id, entry))
    return dict(grouped)


__all__ = ["build_worker_capability", "load_capabilities_from_settings"]
