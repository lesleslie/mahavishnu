"""PlanRecord — frozen dataclass for plan-index entries.

19 fields per spec §Data Model. kw_only=True prevents positional mistakes.
``lifecycle_state`` uses a Literal; an invalid value raises ValueError
at construction (the type checker catches it statically, the runtime
check is defensive).

``kind``, ``status`` and ``role`` are deliberately plain ``str``, not
Literals: their vocabularies are extensible by design. A Literal plus a
``__post_init__`` check would turn a new kind into a scan-wide
ValueError, because the corpus feed does not pre-check it — and one
document outside the vocabulary would cost the whole corpus, not just
that document.

The status and role vocabularies belong to the layer that owns them —
``mahavishnu/plan_execution_index/scope.py``, whose scope table decides
whether a document is open work and names the reason when it is not. The
corpus feed reports what it read; it does not decide what a status or a
role may say, and it must not drop a document whose status or role it
cannot read before the layer that can judge it has seen it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from mahavishnu.plan_index import PlanId
    from mahavishnu.plan_index.types import RequirementDict

__all__ = ["PlanRecord"]

_LIFECYCLE_VALUES: tuple[str, ...] = ("built", "wired", "adopted")


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanRecord:
    plan_id: PlanId
    path: str
    title: str
    status: str
    role: str
    topic: str
    date: str
    last_reviewed: str
    superseded_by: str | None
    blocks_on: list[PlanId]
    sha: str
    repo: str
    lifecycle_state: Literal["built", "wired", "adopted"] | None = None
    requirements: list[RequirementDict] = field(default_factory=list)
    related_plans: list[str] = field(default_factory=list)
    kind: str = "plan"
    execution_hold: bool = False
    authorization: str = ""
    updated_at_ms: int

    def __post_init__(self) -> None:
        if (
            self.lifecycle_state is not None
            and self.lifecycle_state not in _LIFECYCLE_VALUES
        ):
            raise ValueError(
                f"lifecycle_state must be one of {_LIFECYCLE_VALUES} or None, "
                f"got {self.lifecycle_state!r}"
            )
