"""Advisory execution index derived from the plan corpus.

The package owns the derived, advisory facts about the corpus. Nothing here
dispatches work: the index recommends, it never routes.
"""

from __future__ import annotations

from mahavishnu.plan_execution_index.dependencies import (
    BlockerResolution,
    BlockerState,
    BlockerTarget,
    blocking_plans,
    build_dependency_graph,
    corpus_from_records,
    resolve_blocker,
)
from mahavishnu.plan_execution_index.facts import (
    PlanFacts,
    Provenance,
    advisory_paths,
    advisory_symbols,
    facts_from_record,
)
from mahavishnu.plan_execution_index.repos import RepoRoot, discover_repo_roots
from mahavishnu.plan_execution_index.scope import (
    ScopeDecision,
    is_in_scope,
    normalize_status,
)
from mahavishnu.plan_execution_index.surfaces import (
    ExecutionSurface,
    SurfaceCatalog,
    SurfaceRecommendation,
    build_surface_catalog,
    recommend_surface,
)

__all__ = [
    "BlockerResolution",
    "BlockerState",
    "BlockerTarget",
    "ExecutionSurface",
    "PlanFacts",
    "Provenance",
    "RepoRoot",
    "ScopeDecision",
    "SurfaceCatalog",
    "SurfaceRecommendation",
    "advisory_paths",
    "advisory_symbols",
    "blocking_plans",
    "build_dependency_graph",
    "build_surface_catalog",
    "corpus_from_records",
    "discover_repo_roots",
    "facts_from_record",
    "is_in_scope",
    "normalize_status",
    "recommend_surface",
    "resolve_blocker",
]
