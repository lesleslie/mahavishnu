"""Advisory execution index derived from the plan corpus.

The package owns the derived, advisory facts about the corpus. Nothing here
dispatches work: the index recommends, it never routes.
"""

from __future__ import annotations

from mahavishnu.plan_execution_index.bundles import (
    Bundle,
    SharedReason,
    detect_bundles,
)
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
from mahavishnu.plan_execution_index.index import ExecutionIndex, build_index
from mahavishnu.plan_execution_index.ranking import (
    PlanRecommendation,
    RankBasis,
    derive_priority,
    rank_plans,
)
from mahavishnu.plan_execution_index.render import render_markdown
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
    "Bundle",
    "ExecutionIndex",
    "ExecutionSurface",
    "PlanFacts",
    "PlanRecommendation",
    "Provenance",
    "RankBasis",
    "RepoRoot",
    "ScopeDecision",
    "SharedReason",
    "SurfaceCatalog",
    "SurfaceRecommendation",
    "advisory_paths",
    "advisory_symbols",
    "blocking_plans",
    "build_dependency_graph",
    "build_index",
    "build_surface_catalog",
    "corpus_from_records",
    "derive_priority",
    "detect_bundles",
    "discover_repo_roots",
    "facts_from_record",
    "is_in_scope",
    "normalize_status",
    "rank_plans",
    "recommend_surface",
    "render_markdown",
    "resolve_blocker",
]
