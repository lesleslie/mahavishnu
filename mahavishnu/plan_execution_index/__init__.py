"""Advisory execution index derived from the plan corpus.

The package owns the derived, advisory facts about the corpus. Nothing here
dispatches work: the index recommends, it never routes.
"""

from __future__ import annotations

from mahavishnu.plan_execution_index.bundles import (
    Bundle,
    SharedReason,
    detect_bundles,
    implementation_repos,
)
from mahavishnu.plan_execution_index.dependencies import (
    BlockerResolution,
    BlockerState,
    BlockerTarget,
    Corpus,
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
    confidence_for,
    derive_priority,
    rank_plans,
)
from mahavishnu.plan_execution_index.render import render_markdown
from mahavishnu.plan_execution_index.repos import RepoRoot, discover_repo_roots
from mahavishnu.plan_execution_index.scope import (
    ScopeDecision,
    ScopeReason,
    ScopeSummary,
    UnmappedStatusError,
    is_in_scope,
    normalize_status,
    scope_or_raise,
    scope_outcome,
    scope_summary_lines,
    summarize_scope,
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
    "Corpus",
    "ExecutionIndex",
    "ExecutionSurface",
    "PlanFacts",
    "PlanRecommendation",
    "Provenance",
    "RankBasis",
    "RepoRoot",
    "ScopeDecision",
    "ScopeReason",
    "ScopeSummary",
    "SharedReason",
    "SurfaceCatalog",
    "SurfaceRecommendation",
    "UnmappedStatusError",
    "advisory_paths",
    "advisory_symbols",
    "blocking_plans",
    "build_dependency_graph",
    "build_index",
    "build_surface_catalog",
    "confidence_for",
    "corpus_from_records",
    "derive_priority",
    "detect_bundles",
    "discover_repo_roots",
    "facts_from_record",
    "implementation_repos",
    "is_in_scope",
    "normalize_status",
    "rank_plans",
    "recommend_surface",
    "render_markdown",
    "resolve_blocker",
    "scope_or_raise",
    "scope_outcome",
    "scope_summary_lines",
    "summarize_scope",
]
