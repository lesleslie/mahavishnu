"""Corpus inclusion table for the advisory execution index.

This module decides **membership**: whether a document counts as open work
that the execution index should rank. The vocabulary it recognises — the
lifecycle statuses, the roles and the kinds — is defined by
``docs/schemas/document-frontmatter-v1.md``. That schema is the authority
for the vocabulary; this module is the authority for who is in.

Inclusion is a function of (status x role x kind); all three must pass. It
is deliberately not a status filter: an open status on its own admits
documents that are merely "approved and in current use" as work items.

The ``docs/feature-tracking/`` store carries its own status axis. It maps
onto the plan lifecycle exactly as the schema specifies, and the unfilled
template placeholder resolves to no lifecycle value at all — it needs human
evidence, never a guess.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "DEFAULT_KIND",
    "FEATURE_TRACKING_MAP",
    "IN_SCOPE_KINDS",
    "IN_SCOPE_ROLES",
    "LIFECYCLE_STATUSES",
    "OPEN_STATUSES",
    "UNRESOLVED_STATUS_MARKERS",
    "ScopeDecision",
    "is_in_scope",
    "normalize_status",
]


class ScopeDecision(StrEnum):
    """Whether a document is open work that the execution index should rank."""

    INCLUDE = "include"
    EXCLUDE = "exclude"
    NEEDS_EVIDENCE = "needs_evidence"


OPEN_STATUSES: Final[frozenset[str]] = frozenset({"draft", "active", "partial"})
IN_SCOPE_ROLES: Final[frozenset[str]] = frozenset(
    {"implementation", "canonical", "umbrella"}
)
IN_SCOPE_KINDS: Final[frozenset[str]] = frozenset({"plan", "spec"})

# The feature-tracking store's own status axis, mapped onto the plan
# lifecycle the way the schema specifies. ``deferred`` stays open: it is
# blocked on a named dependency, and the mapping must not erase that.
FEATURE_TRACKING_MAP: Final[dict[str, str]] = {
    "built": "partial",
    "wired": "complete",
    "adopted": "shipped",
    "deferred": "draft",
}

# The unfilled template placeholder: a status that was never chosen.
UNRESOLVED_STATUS_MARKERS: Final[frozenset[str]] = frozenset({"<built|wired|adopted>"})

# The plan lifecycle vocabulary, read from the schema.
LIFECYCLE_STATUSES: Final[frozenset[str]] = frozenset(
    {"draft", "active", "partial", "shipped", "complete"}
)

# The schema's default kind: an omitted kind means a plan.
DEFAULT_KIND: Final[str] = "plan"


def normalize_status(status: str) -> str | None:
    """Map a raw frontmatter status onto the plan lifecycle vocabulary.

    Returns the mapped lifecycle value, or None when the status is the
    unfilled template placeholder and needs human evidence.

    Total: it never raises and never guesses. A status outside every known
    vocabulary resolves to None.
    """
    if not isinstance(status, str):
        return None
    candidate = status.strip()
    if not candidate or candidate in UNRESOLVED_STATUS_MARKERS:
        return None
    mapped = FEATURE_TRACKING_MAP.get(candidate)
    if mapped is not None:
        return mapped
    if candidate in LIFECYCLE_STATUSES:
        return candidate
    return None


def is_in_scope(record: Mapping[str, object]) -> ScopeDecision:
    """Decide whether a plan record is open work this index should rank.

    INCLUDE  -- open work (draft/active/partial) that is a plan or spec
                (role implementation/canonical/umbrella).
    EXCLUDE  -- finished, historical, superseded, or not a work item.
    NEEDS_EVIDENCE -- the status could not be resolved (unfilled
                placeholder, or a status outside every known vocabulary).
    """
    raw_status = record.get("status")
    status = normalize_status(raw_status) if isinstance(raw_status, str) else None
    if status is None:
        return ScopeDecision.NEEDS_EVIDENCE
    if status not in OPEN_STATUSES:
        return ScopeDecision.EXCLUDE

    role = record.get("role")
    if not isinstance(role, str) or role not in IN_SCOPE_ROLES:
        return ScopeDecision.EXCLUDE

    kind = record.get("kind") or DEFAULT_KIND
    if not isinstance(kind, str) or kind not in IN_SCOPE_KINDS:
        return ScopeDecision.EXCLUDE

    return ScopeDecision.INCLUDE
