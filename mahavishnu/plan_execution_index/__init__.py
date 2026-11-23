"""Advisory execution index derived from the plan corpus.

The package owns the derived, advisory facts about the corpus. Nothing here
dispatches work: the index recommends, it never routes.
"""

from __future__ import annotations

from mahavishnu.plan_execution_index.facts import (
    PlanFacts,
    Provenance,
    advisory_paths,
    advisory_symbols,
    facts_from_record,
)
from mahavishnu.plan_execution_index.scope import (
    ScopeDecision,
    is_in_scope,
    normalize_status,
)

__all__ = [
    "PlanFacts",
    "Provenance",
    "ScopeDecision",
    "advisory_paths",
    "advisory_symbols",
    "facts_from_record",
    "is_in_scope",
    "normalize_status",
]
